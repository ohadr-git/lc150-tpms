import json
import tempfile
import threading
import time
import unittest
from pathlib import Path

from daemon.radio_lab import (
    MAX_STATUS_SENSORS,
    RadioLabConfig,
    RadioLabController,
    RadioLabError,
    normalize_reading,
)


class FakeStream:
    def __init__(self):
        self._lines = []
        self._condition = threading.Condition()
        self._closed = False

    def push(self, line):
        with self._condition:
            self._lines.append(line)
            self._condition.notify_all()

    def close(self):
        with self._condition:
            self._closed = True
            self._condition.notify_all()

    def __iter__(self):
        return self

    def __next__(self):
        with self._condition:
            while not self._lines and not self._closed:
                self._condition.wait(0.2)
            if self._lines:
                return self._lines.pop(0)
            raise StopIteration


class FakeProcess:
    next_pid = 4100

    def __init__(self):
        self.stdout = FakeStream()
        self.stderr = FakeStream()
        self.pid = FakeProcess.next_pid
        FakeProcess.next_pid += 1
        self.returncode = None

    def poll(self):
        return self.returncode

    def terminate(self):
        self.returncode = 0
        self.stdout.close()
        self.stderr.close()

    def kill(self):
        self.terminate()

    def wait(self, timeout=None):
        self.terminate()
        return self.returncode


class FakePopen:
    def __init__(self):
        self.calls = []
        self.processes = []

    def __call__(self, args, **kwargs):
        process = FakeProcess()
        self.calls.append((args, kwargs))
        self.processes.append(process)
        return process


def wait_until(predicate, timeout=2.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return predicate()


def tpms_frame(sensor_id="A1B2C3D4", **overrides):
    frame = {
        "time": 1760000000,
        "model": "Toyota",
        "type": "TPMS",
        "protocol": 88,
        "id": sensor_id,
        "pressure_PSI": 35.5,
        "temperature_C": 25,
        "rssi": -50,
        "battery_ok": 1,
    }
    frame.update(overrides)
    return frame


class NormalizeTests(unittest.TestCase):
    def test_pressure_units_and_battery(self):
        direct = normalize_reading(tpms_frame())
        self.assertEqual(direct["psi"], 35.5)
        self.assertEqual(direct["battery"], "OK")
        converted = normalize_reading(tpms_frame(pressure_kPa=244.79, pressure_PSI=None, battery_ok=0))
        self.assertAlmostEqual(converted["psi"], 35.5, places=2)
        self.assertEqual(converted["battery"], "LOW")

    def test_non_tpms_frame_is_not_a_sensor_candidate(self):
        record = normalize_reading({
            "model": "Regency-Remote",
            "id": 9,
            "channel": 9,
            "command": "light_delay",
        })
        self.assertFalse(record["tpms"])
        self.assertIsNone(record["sensor_id"])
        self.assertIsNone(record["psi"])


class RadioLabControllerTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(prefix="lc150-radio-lab-")
        self.addCleanup(self.temp_dir.cleanup)
        self.root = Path(self.temp_dir.name) / "radio-lab"
        self.config = RadioLabConfig(
            state_dir=self.root,
            protocols=(88, 110),
            min_free_bytes=0,
        )
        self.popen = FakePopen()
        self.controller = RadioLabController(config=self.config, popen=self.popen)
        self.addCleanup(self.controller.shutdown)

    def test_build_args_use_explicit_argument_list(self):
        args = self.controller.build_args()
        self.assertEqual(args[:7], ["rtl_433", "-d", "0", "-f", "433920000", "-s", "250000"])
        self.assertIn("json", args)
        self.assertEqual(args[args.index("-R"):], ["-R", "88", "-R", "110"])
        self.assertNotIn("shell", " ".join(args))

    def test_start_is_idempotent(self):
        first = self.controller.start()
        second = self.controller.start()
        self.assertEqual(first["session_id"], second["session_id"])
        self.assertEqual(len(self.popen.calls), 1)

    def test_select_and_record_sensor_over_time(self):
        started = self.controller.start()
        process = self.popen.processes[0]
        process.stdout.push(json.dumps(tpms_frame()) + "\n")
        self.assertTrue(wait_until(lambda: self.controller.status()["reading_count"] == 1))
        process.stdout.push(json.dumps(tpms_frame(pressure_PSI=34.75)) + "\n")
        self.assertTrue(wait_until(lambda: self.controller.status()["reading_count"] == 2))

        selected = self.controller.select_sensor(started["session_id"], "a1b2c3d4")
        self.assertEqual(selected["selected_sensor"], "A1B2C3D4")
        recent = self.controller.recent(started["session_id"], after_seq=0, limit=10)
        self.assertEqual(len(recent["rows"]), 2)
        self.assertNotIn("raw", recent["rows"][0])
        self.assertEqual(recent["rows"][-1]["psi"], 34.75)

        stopped = self.controller.stop()
        self.assertEqual(stopped["state"], "COMPLETE")
        session_dir = self.root / started["session_id"]
        metadata = json.loads((session_dir / "session.json").read_text(encoding="utf-8"))
        self.assertEqual(metadata["state"], "complete")
        self.assertEqual(metadata["selected_sensor"], "A1B2C3D4")
        lines = (session_dir / "readings.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 2)
        self.assertEqual(json.loads(lines[0])["raw"]["id"], "A1B2C3D4")
        events = (session_dir / "events.jsonl").read_text(encoding="utf-8")
        self.assertIn("sensor_selected", events)
        self.assertEqual(self.controller.stop()["state"], "COMPLETE")

    def test_malformed_json_is_preserved_in_raw_log(self):
        started = self.controller.start()
        self.popen.processes[0].stdout.push("not-json\n")
        session_dir = self.root / started["session_id"]
        self.assertTrue(wait_until(lambda: (session_dir / "events.jsonl").exists()))
        self.assertTrue(wait_until(lambda: "invalid_json" in (session_dir / "events.jsonl").read_text(encoding="utf-8")))
        self.assertIn("not-json", (session_dir / "raw.log").read_text(encoding="utf-8"))
        self.assertEqual(self.controller.status()["reading_count"], 0)

    def test_unknown_sensor_cannot_be_selected(self):
        started = self.controller.start()
        with self.assertRaises(RadioLabError) as raised:
            self.controller.select_sensor(started["session_id"], "DEADBEEF")
        self.assertEqual(raised.exception.code, "UNKNOWN_SENSOR")

    def test_non_tpms_frame_is_recorded_but_not_offered_for_selection(self):
        started = self.controller.start()
        self.popen.processes[0].stdout.push(json.dumps({
            "model": "Regency-Remote",
            "id": 9,
            "channel": 9,
            "command": "light_delay",
        }) + "\n")
        self.assertTrue(wait_until(lambda: self.controller.status()["reading_count"] == 1))
        status = self.controller.status()
        self.assertEqual(status["tpms_count"], 0)
        self.assertEqual(status["sensors"], {})
        session_dir = self.root / started["session_id"]
        self.assertIn("Regency-Remote", (session_dir / "readings.jsonl").read_text(encoding="utf-8"))

    def test_status_sensor_list_is_bounded(self):
        started = self.controller.start()
        process = self.popen.processes[0]
        for index in range(MAX_STATUS_SENSORS + 10):
            process.stdout.push(json.dumps(tpms_frame(f"{index:08X}")) + "\n")
        self.assertTrue(wait_until(lambda: self.controller.status()["reading_count"] == MAX_STATUS_SENSORS + 10))
        status = self.controller.status()
        self.assertLessEqual(len(status["sensors"]), MAX_STATUS_SENSORS)
        self.assertLess(len(json.dumps(status)), 8192)

    def test_interrupted_session_is_recovered_before_new_start(self):
        first = self.controller.start()
        first_dir = self.root / first["session_id"]
        second = RadioLabController(
            config=self.config,
            popen=FakePopen(),
        )
        self.addCleanup(second.shutdown)
        second.start()
        metadata = json.loads((first_dir / "session.json").read_text(encoding="utf-8"))
        self.assertEqual(metadata["state"], "interrupted")
        self.assertIn("daemon stopped", metadata["last_error"])
        self.popen.processes[0].terminate()

    def test_recent_limit_is_bounded(self):
        started = self.controller.start()
        with self.assertRaises(RadioLabError) as raised:
            self.controller.recent(started["session_id"], after_seq=0, limit=1000)
        self.assertEqual(raised.exception.code, "INVALID_PAYLOAD")


if __name__ == "__main__":
    unittest.main()