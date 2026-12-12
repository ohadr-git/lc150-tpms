"""Production RTL-SDR receiver, live candidate policy and wizard integration."""

import copy
import json
import tempfile
import threading
import time
import unittest
from collections import deque
from pathlib import Path
from unittest import mock

from daemon import tpms_config
from daemon.tpms_receiver import (
    MAX_LIVE_LINE_BYTES,
    LiveReceiver,
    ReceiverError,
    normalize_live_frame,
)
from daemon.tpms_wizard import LiveLearnPolicy, PairingWizard
from tests.daemon_loader import load_daemon

PROTOCOL = 88


def radio_config(**overrides):
    config = {
        "enabled": False,
        "device": "0",
        "frequency_hz": 433920000,
        "sample_rate": 250000,
        "protocols": [PROTOCOL],
        "gain": None,
        "rtl_433_path": "rtl_433",
        "min_sightings": 2,
        "sighting_window_sec": 150,
        "candidate_limit": 8,
    }
    config.update(overrides)
    return config


def tpms_frame(sensor_id="A1B2C3", **overrides):
    frame = {
        "time": 1760000000,
        "model": "Synthetic",
        "type": "TPMS",
        "protocol": PROTOCOL,
        "id": sensor_id,
        "pressure_PSI": 35.5,
        "temperature_C": 25,
        "rssi": -42.5,
        "battery_ok": 1,
    }
    frame.update(overrides)
    return frame


def live_reading(sensor_id, received_mono, rssi=-50.0, protocol=PROTOCOL):
    return {
        "sensor_id": sensor_id,
        "psi": 35.0,
        "temp_c": 24,
        "rssi": rssi,
        "battery": "OK",
        "protocol": protocol,
        "received_mono": received_mono,
    }


def wait_until(predicate, timeout=2.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.005)
    return predicate()


class FakeStream:
    def __init__(self):
        self._chunks = deque()
        self._current = None
        self._closed = False
        self._condition = threading.Condition()

    def push(self, chunk):
        with self._condition:
            self._chunks.append(chunk)
            self._condition.notify_all()

    def close(self):
        with self._condition:
            self._closed = True
            self._condition.notify_all()

    def readline(self, size=-1):
        with self._condition:
            while self._current is None and not self._chunks and not self._closed:
                self._condition.wait(0.1)
            if self._current is None and self._chunks:
                self._current = self._chunks.popleft()
            if self._current is None:
                return b"" if self._closed else b""
            if size is not None and size >= 0 and len(self._current) > size:
                result = self._current[:size]
                self._current = self._current[size:]
                return result
            result = self._current
            self._current = None
            return result


class FakeProcess:
    next_pid = 5000

    def __init__(self, lines=(), stderr_lines=(), running=True):
        self.stdout = FakeStream()
        self.stderr = FakeStream()
        for line in lines:
            self.stdout.push(line)
        for line in stderr_lines:
            self.stderr.push(line)
        if not running:
            self.returncode = 0
            self.stdout.close()
            self.stderr.close()
        else:
            self.returncode = None
        self.pid = FakeProcess.next_pid
        FakeProcess.next_pid += 1
        self.terminated = False
        self.killed = False

    def poll(self):
        return self.returncode

    def terminate(self):
        self.terminated = True
        self.returncode = 0
        self.stdout.close()
        self.stderr.close()

    def kill(self):
        self.killed = True
        self.terminate()

    def wait(self, timeout=None):
        if self.returncode is None:
            self.returncode = 0
        self.stdout.close()
        self.stderr.close()
        return self.returncode


class FakePopen:
    def __init__(self, processes=(), error=None):
        self.processes = list(processes)
        self.error = error
        self.calls = []

    def __call__(self, args, **kwargs):
        self.calls.append((args, kwargs))
        if self.error is not None:
            raise self.error
        if not self.processes:
            raise OSError("no fake process")
        return self.processes.pop(0)


class LiveFrameTests(unittest.TestCase):
    def test_valid_tpms_frame_is_normalized(self):
        reading = normalize_live_frame(tpms_frame("0xa1b2c3"), [PROTOCOL])
        self.assertEqual(reading["sensor_id"], "A1B2C3")
        self.assertEqual(reading["psi"], 35.5)
        self.assertEqual(reading["temp_c"], 25)
        self.assertEqual(reading["rssi"], -42.5)
        self.assertEqual(reading["battery"], "OK")
        self.assertEqual(reading["protocol"], PROTOCOL)
        self.assertNotIn("raw", reading)

    def test_pressure_units_and_battery_are_normalized(self):
        kpa = normalize_live_frame(
            tpms_frame(pressure_PSI=None, pressure_kPa=244.79, battery_ok=0),
            [PROTOCOL],
        )
        self.assertAlmostEqual(kpa["psi"], 35.5, places=1)
        self.assertEqual(kpa["battery"], "LOW")
        bar = normalize_live_frame(
            tpms_frame(pressure_PSI=None, pressure_bar=2.4479),
            [PROTOCOL],
        )
        self.assertAlmostEqual(bar["psi"], 35.5, places=1)

    def test_non_tpms_and_wrong_protocol_are_rejected(self):
        with self.assertRaises(ReceiverError):
            normalize_live_frame(tpms_frame(type="REMOTE"), [PROTOCOL])
        with self.assertRaises(ReceiverError):
            normalize_live_frame(tpms_frame(protocol=99), [PROTOCOL])

    def test_bad_integrity_id_pressure_and_temperature_are_rejected(self):
        bad_frames = [
            tpms_frame(mic="CRC-BAD"),
            tpms_frame(id="not-a-sensor"),
            tpms_frame(pressure_PSI=500),
            tpms_frame(temperature_C=501),
            tpms_frame(rssi=float("inf")),
        ]
        for frame in bad_frames:
            with self.subTest(frame=frame):
                with self.assertRaises(ReceiverError):
                    normalize_live_frame(frame, [PROTOCOL])

    def test_receiver_rejects_duplicate_keys_nonfinite_and_oversized_json(self):
        receiver = LiveReceiver(radio_config())
        duplicate = b'{"type":"TPMS","protocol":88,"id":"A1B2C3","id":"D4E5F6"}\n'
        with self.assertRaises(ReceiverError):
            receiver._decode_line(duplicate)
        nonfinite = b'{"type":"TPMS","protocol":88,"id":"A1B2C3","pressure_PSI":1e999}\n'
        with self.assertRaises(ReceiverError):
            receiver._decode_line(nonfinite)
        with self.assertRaises(ReceiverError):
            receiver._decode_line(b" " * (MAX_LIVE_LINE_BYTES + 2))

    def test_build_args_use_config_and_explicit_arguments(self):
        receiver = LiveReceiver(radio_config(protocols=[88, 110], gain=32))
        args = receiver.build_args()
        self.assertEqual(args[:7], ["rtl_433", "-d", "0", "-f", "433920000", "-s", "250000"])
        self.assertIn("json", args)
        self.assertEqual(args[args.index("-R"):args.index("-R") + 4], ["-R", "88", "-R", "110"])
        self.assertEqual(args[-2:], ["-g", "32"])
        self.assertNotIn("shell", " ".join(args))


class LiveLearnPolicyTests(unittest.TestCase):
    def setUp(self):
        self.clock = [0.0]
        self.policy = LiveLearnPolicy(
            min_sightings=2,
            sighting_window_sec=150,
            candidate_limit=8,
            protocols=[PROTOCOL],
            clock=lambda: self.clock[0],
        )
        self.wizard = PairingWizard(
            "p",
            ["FL", "FR"],
            {"A1B2C3", "D4E5F6"},
            self.policy,
            existing_sensors={"A1B2C3": "FL", "D4E5F6": "FR"},
        )

    def test_two_sightings_across_90_seconds_are_required(self):
        self.assertIsNone(self.wizard.offer(live_reading("A1B2C3", 0)))
        self.assertEqual(self.wizard.offer(live_reading("A1B2C3", 90)), "A1B2C3")
        self.assertEqual(self.wizard.candidate_details["sightings"], 2)

    def test_stale_sightings_do_not_qualify(self):
        self.assertIsNone(self.wizard.offer(live_reading("A1B2C3", 0)))
        self.assertIsNone(self.wizard.offer(live_reading("A1B2C3", 151)))

    def test_sensor_saved_on_other_wheel_is_not_offered(self):
        self.assertIsNone(self.wizard.offer(live_reading("D4E5F6", 0)))
        self.assertIsNone(self.wizard.offer(live_reading("D4E5F6", 10)))

    def test_sensor_confirmed_earlier_in_session_is_not_offered_again(self):
        self.wizard.offer(live_reading("A1B2C3", 0))
        self.wizard.offer(live_reading("A1B2C3", 90))
        self.wizard.confirm(0)
        self.assertIsNone(self.wizard.offer(live_reading("A1B2C3", 100)))
        self.assertIsNone(self.wizard.offer(live_reading("A1B2C3", 110)))

    def test_better_repeated_candidate_replaces_the_one_on_screen(self):
        wizard = PairingWizard("p", ["FL"], set(), self.policy)
        wizard.offer(live_reading("A1B2C3", 0, rssi=-70))
        wizard.offer(live_reading("A1B2C3", 1, rssi=-70))
        self.assertEqual(wizard.candidate, "A1B2C3")
        wizard.offer(live_reading("D4E5F6", 2, rssi=-40))
        wizard.offer(live_reading("D4E5F6", 3, rssi=-40))
        self.assertEqual(wizard.candidate, "D4E5F6")
        self.assertEqual(wizard.candidate_details["sightings"], 2)

    def test_candidate_tracking_is_bounded(self):
        policy = LiveLearnPolicy(
            min_sightings=2,
            sighting_window_sec=150,
            candidate_limit=2,
            protocols=[PROTOCOL],
            clock=lambda: self.clock[0],
        )
        wizard = PairingWizard("p", ["FL"], set(), policy)
        wizard.offer(live_reading("A1B2C3", 0, rssi=-70))
        wizard.offer(live_reading("D4E5F6", 1, rssi=-60))
        wizard.offer(live_reading("123ABC", 2, rssi=-20))
        self.assertLessEqual(len(policy._tracked), 2)

    def test_session_id_is_random_and_confirm_clears_candidate_details(self):
        other = PairingWizard("p", ["FL"], set(), self.policy)
        self.assertNotEqual(self.wizard.session_id, other.session_id)
        self.wizard.offer(live_reading("A1B2C3", 0))
        self.wizard.offer(live_reading("A1B2C3", 90))
        self.assertIsNotNone(self.wizard.candidate_details)
        self.wizard.confirm(0)
        self.assertIsNone(self.wizard.candidate_details)


class LiveReceiverSupervisionTests(unittest.TestCase):
    def test_child_output_reaches_callback_and_stop_reaps_process(self):
        process = FakeProcess(running=True)
        popen = FakePopen([process])
        receiver = LiveReceiver(radio_config(), popen=popen, backoff=(0.01,))
        seen = []
        thread = threading.Thread(target=receiver.run, args=(seen.append,), daemon=True)
        thread.start()
        self.assertTrue(wait_until(lambda: receiver.pid == process.pid))
        process.stdout.push((json.dumps(tpms_frame()) + "\n").encode())
        self.assertTrue(wait_until(lambda: len(seen) == 1))
        self.assertEqual(seen[0]["sensor_id"], "A1B2C3")
        receiver.stop()
        thread.join(2)
        self.assertFalse(thread.is_alive())
        self.assertTrue(process.terminated)
        self.assertEqual(receiver.health, "stopped")

    def test_unexpected_exit_records_code_and_waits_before_restart(self):
        process = FakeProcess(running=False)
        receiver = LiveReceiver(radio_config(), popen=FakePopen([process]), backoff=(1.0,))
        thread = threading.Thread(target=receiver.run, args=(lambda _reading: None,), daemon=True)
        thread.start()
        self.assertTrue(wait_until(lambda: receiver.last_exit_code == 0))
        self.assertEqual(receiver.health, "fault")
        self.assertEqual(receiver.restarts, 1)
        receiver.stop()
        thread.join(2)
        self.assertFalse(thread.is_alive())

    def test_start_failure_is_fault_not_a_tight_loop(self):
        popen = FakePopen(error=OSError("SDR missing"))
        receiver = LiveReceiver(radio_config(), popen=popen, backoff=(1.0,))
        thread = threading.Thread(target=receiver.run, args=(lambda _reading: None,), daemon=True)
        thread.start()
        self.assertTrue(wait_until(lambda: receiver.health == "fault"))
        self.assertIn("SDR missing", receiver.last_error)
        self.assertEqual(len(popen.calls), 1)
        receiver.stop()
        thread.join(2)
        self.assertFalse(thread.is_alive())

    def test_malformed_and_oversized_lines_are_counted_not_emitted(self):
        process = FakeProcess(running=True)
        receiver = LiveReceiver(radio_config(), popen=FakePopen([process]), backoff=(0.01,))
        seen = []
        thread = threading.Thread(target=receiver.run, args=(seen.append,), daemon=True)
        thread.start()
        self.assertTrue(wait_until(lambda: receiver.pid == process.pid))
        process.stdout.push(b"not-json\n")
        process.stdout.push(b" " * (MAX_LIVE_LINE_BYTES + 20) + b"\n")
        self.assertTrue(wait_until(lambda: receiver.invalid_frames >= 2))
        self.assertEqual(seen, [])
        receiver.stop()
        thread.join(2)

    def test_stderr_tail_is_bounded(self):
        process = FakeProcess(
            stderr_lines=[f"line-{index}\n".encode() for index in range(60)],
            running=True,
        )
        receiver = LiveReceiver(radio_config(), popen=FakePopen([process]), backoff=(0.01,))
        thread = threading.Thread(target=receiver.run, args=(lambda _reading: None,), daemon=True)
        thread.start()
        self.assertTrue(wait_until(lambda: len(receiver.stderr_tail) == 40))
        self.assertEqual(receiver.stderr_tail[0], "line-20")
        receiver.stop()
        thread.join(2)


class DaemonLiveIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.daemon = load_daemon()
        self.daemon.config_data = copy.deepcopy(self.daemon.DEFAULT_CONFIG)
        self.daemon.config_data["radio"] = tpms_config.validate_config(
            self.daemon.config_data
        )["radio"]
        self.daemon.config_data["radio"].update({
            "enabled": False,
            "protocols": [PROTOCOL],
            "min_sightings": 2,
            "sighting_window_sec": 150,
        })
        self.daemon.config_status = "ok"
        self.daemon.APP_STATE = "MONITOR"
        self.persist = mock.patch.object(self.daemon, "persist_config", return_value=True).start()
        self.broadcast = mock.patch.object(self.daemon, "broadcast_telemetry").start()
        self.addCleanup(mock.patch.stopall)

    def configure_live(self):
        receiver = self.daemon.configure_receiver("live")
        self.addCleanup(receiver.stop)
        return receiver

    def start(self, profile_id="moto_dirt"):
        response = self.daemon.execute_command("profile.wizard_start", {"id": profile_id}, "start")
        self.assertTrue(response["ok"], response)
        return response["result"]

    def test_live_source_uses_live_receiver_and_policy(self):
        receiver = self.configure_live()
        self.assertIsInstance(receiver, LiveReceiver)
        self.assertEqual(self.daemon.receiver_source, "live")
        self.assertIsInstance(self.daemon.make_learn_policy(), LiveLearnPolicy)

    def test_radio_enabled_config_selects_live_by_default(self):
        self.daemon.config_data["radio"]["enabled"] = True
        with mock.patch.dict("os.environ", {}, clear=False):
            import os
            os.environ.pop("TPMS_RECEIVER", None)
            receiver = self.daemon.configure_receiver()
        self.addCleanup(receiver.stop)
        self.assertIsInstance(receiver, LiveReceiver)

    def test_unknown_radio_traffic_is_ignored_outside_wizard(self):
        self.configure_live()
        self.daemon.on_receiver_reading(live_reading("C0FFEE", time.monotonic()))
        self.broadcast.assert_not_called()
        self.assertTrue(all(tire["psi"] is None for tire in self.daemon.tires.values()))

    def test_live_candidate_requires_repeat_and_confirm_requires_session(self):
        self.configure_live()
        self.daemon.config_data["profiles"]["moto_dirt"]["sensors"] = {}
        started = self.start()
        self.assertIn("session", started)
        self.daemon.on_receiver_reading(live_reading("C0FFEE", time.monotonic()))
        self.assertIsNone(self.daemon.wizard.candidate)
        self.daemon.on_receiver_reading(live_reading("C0FFEE", time.monotonic()))
        self.assertEqual(self.daemon.wizard.candidate, "C0FFEE")

        missing = self.daemon.execute_command("wizard.confirm", {"step": 0}, "missing")
        self.assertEqual(missing["error"]["code"], "STALE_SESSION")
        wrong = self.daemon.execute_command(
            "wizard.confirm", {"step": 0, "session": "old-session"}, "wrong"
        )
        self.assertEqual(wrong["error"]["code"], "STALE_SESSION")
        telemetry = self.daemon.build_telemetry_payload()
        self.assertEqual(telemetry["wizard_session"], started["session"])
        self.assertEqual(telemetry["wizard_candidate"], "C0FFEE")
        self.assertEqual(telemetry["wizard_candidate_protocol"], PROTOCOL)
        self.assertEqual(telemetry["wizard_candidate_sightings"], 2)

        confirmed = self.daemon.execute_command(
            "wizard.confirm", {"step": 0, "session": started["session"]}, "confirm"
        )
        self.assertTrue(confirmed["ok"], confirmed)
        self.assertEqual(self.daemon.wizard.current_wheel, "REAR")
        self.assertIsNone(self.daemon.wizard.candidate)

    def test_confirm_and_skip_merge_saved_sensors(self):
        self.configure_live()
        self.daemon.config_data["profiles"]["moto_dirt"]["sensors"] = {
            "A1B2C3": "FRONT",
            "D4E5F6": "REAR",
        }
        started = self.start()
        self.daemon.on_receiver_reading(live_reading("C0FFEE", time.monotonic()))
        self.daemon.on_receiver_reading(live_reading("C0FFEE", time.monotonic()))
        self.daemon.execute_command(
            "wizard.confirm", {"step": 0, "session": started["session"]}, "confirm"
        )
        self.daemon.execute_command(
            "wizard.skip", {"step": 1, "session": started["session"]}, "skip"
        )
        self.assertEqual(
            self.daemon.config_data["profiles"]["moto_dirt"]["sensors"],
            {"D4E5F6": "REAR", "C0FFEE": "FRONT"},
        )
        self.persist.assert_called_once_with()

    def test_telemetry_candidate_age_uses_monotonic_clock(self):
        self.configure_live()
        self.daemon.config_data["profiles"]["moto_dirt"]["sensors"] = {}
        self.start()
        now = time.monotonic()
        self.daemon.on_receiver_reading(live_reading("C0FFEE", now - 5))
        self.daemon.on_receiver_reading(live_reading("C0FFEE", now - 1))
        telemetry = self.daemon.build_telemetry_payload()
        self.assertEqual(telemetry["wizard_candidate_last_seen_sec"], 1)


class RadioConfigTests(unittest.TestCase):
    def test_missing_radio_section_gets_defaults(self):
        raw = tpms_config.default_config()
        del raw["radio"]
        validated = tpms_config.validate_config(raw)
        self.assertEqual(validated["radio"], tpms_config.DEFAULT_RADIO)

    def test_unknown_radio_fields_are_preserved(self):
        raw = tpms_config.default_config()
        raw["radio"]["future_field"] = {"keep": True}
        validated = tpms_config.validate_config(raw)
        self.assertEqual(validated["radio"]["future_field"], {"keep": True})

    def test_invalid_radio_values_are_rejected(self):
        cases = [
            ("enabled", "yes"),
            ("device", ""),
            ("frequency_hz", 0),
            ("sample_rate", 0),
            ("protocols", []),
            ("protocols", [PROTOCOL, PROTOCOL]),
            ("protocols", [0]),
            ("gain", "high"),
            ("rtl_433_path", ""),
            ("min_sightings", 0),
            ("sighting_window_sec", 0),
            ("candidate_limit", 0),
        ]
        for key, value in cases:
            with self.subTest(key=key):
                raw = tpms_config.default_config()
                raw["radio"][key] = value
                with self.assertRaises(tpms_config.ConfigError):
                    tpms_config.validate_config(raw)


if __name__ == "__main__":
    unittest.main()