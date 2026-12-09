"""Stage 4 receiver boundary, replay and simulation tests."""

import copy
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from daemon.tpms_config import SCHEMA_VERSION, default_config
from daemon.tpms_receiver import (
    NoneReceiver,
    ReceiverError,
    ReplayFixture,
    ReplayReceiver,
    SimulatedReceiver,
)
from tests.daemon_loader import load_daemon


class Stage4ReceiverTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = Path(tempfile.mkdtemp(prefix="lc150-stage4-"))
        self.addCleanup(shutil.rmtree, self.temp_dir, True)

    def write_fixture(self, records, name="replay.jsonl"):
        path = self.temp_dir / name
        path.write_text("\n".join(json.dumps(record) for record in records) + "\n", encoding="utf-8")
        return path

    def test_config_schema_and_stale_default(self):
        config = default_config()
        self.assertEqual(config["schema_version"], SCHEMA_VERSION)
        self.assertEqual(config["monitoring"]["stale_after_sec"], 10.0)

    def test_none_receiver_health(self):
        receiver = NoneReceiver()
        self.assertEqual(receiver.source, "none")
        self.assertEqual(receiver.health, "not_configured")

    def test_replay_fixture_loads_and_runs_in_order(self):
        path = self.write_fixture([
            {"offset": 0.0, "sensor_id": "04d3c1", "psi": 35.0, "temp_c": 24},
            {"offset": 0.5, "sensor_id": "04D3C2", "psi": 34.5, "temp_c": 25},
            {"offset": 1.0, "sensor_id": "04D3C3", "psi": 33.0},
        ])
        fixture = ReplayFixture.load(path)
        self.assertEqual([event.sensor_id for event in fixture.events], ["04D3C1", "04D3C2", "04D3C3"])
        clock = [0.0]
        receiver = ReplayReceiver(fixture, clock=lambda: clock[0])
        readings = []
        self.assertEqual(receiver.run_due(readings.append, elapsed=0.0), 1)
        self.assertEqual(receiver.run_due(readings.append, elapsed=0.5), 1)
        self.assertEqual(receiver.run_due(readings.append, elapsed=1.0), 1)
        self.assertEqual(receiver.health, "finished")
        self.assertEqual([reading["psi"] for reading in readings], [35.0, 34.5, 33.0])

    def test_replay_rejects_bad_records(self):
        bad_cases = [
            [{"offset": 0.0, "sensor_id": "XYZ", "psi": 35.0}],
            [{"offset": 0.0, "sensor_id": "04D3C1", "psi": -1.0}],
            [{"offset": 0.0, "sensor_id": "04D3C1", "psi": 50.1}],
            [{"offset": 1.0, "sensor_id": "04D3C1", "psi": 35.0},
             {"offset": 0.5, "sensor_id": "04D3C2", "psi": 35.0}],
            [{"offset": 0.0, "sensor_id": "04D3C1"}],
        ]
        for index, records in enumerate(bad_cases):
            path = self.write_fixture(records, f"bad-{index}.jsonl")
            with self.assertRaises(ReceiverError):
                ReplayFixture.load(path)

    def test_replay_rejects_battery_outside_the_enum(self):
        path = self.write_fixture([
            {"offset": 0.0, "sensor_id": "04D3C1", "psi": 35.0, "battery": "flat"},
        ])
        with self.assertRaises(ReceiverError):
            ReplayFixture.load(path)

    def test_replay_battery_reaches_daemon_tires(self):
        daemon = load_daemon()
        daemon.config_data = copy.deepcopy(daemon.DEFAULT_CONFIG)
        path = self.write_fixture([
            {"offset": 0.0, "sensor_id": "04D3C1", "psi": 35.0, "battery": "LOW"},
        ])
        daemon.configure_receiver("replay", replay_file=path)
        self.addCleanup(daemon.receiver.stop)
        with mock.patch.object(daemon, "broadcast_telemetry"):
            daemon.receiver.run_due(daemon.on_receiver_reading, elapsed=0.0)
        self.assertEqual(daemon.tires["FL"]["battery"], "LOW")

    def test_simulated_receiver_battery_survives_state(self):
        daemon = load_daemon()
        daemon.config_data = copy.deepcopy(daemon.DEFAULT_CONFIG)
        daemon.configure_receiver("simulated")
        self.addCleanup(daemon.receiver.stop)
        with mock.patch.object(daemon, "broadcast_telemetry"):
            daemon.receiver.emit_once(daemon.on_receiver_reading)
        self.assertEqual(daemon.tires["FL"]["battery"], "OK")

    def test_simulated_receiver_recovers_after_transient_error(self):
        config = default_config()
        receiver = SimulatedReceiver(lambda: config, lambda: "HIGHWAY", interval=0)
        calls = []

        def callback(reading):
            calls.append(reading)
            if len(calls) == 1:
                raise RuntimeError("transient")
            if len(calls) >= 7:
                receiver.stop()

        with self.assertLogs(level="ERROR"):
            receiver.run(callback)
        self.assertNotEqual(receiver.health, "fault")

    def test_raising_receiver_is_reported_as_fault(self):
        daemon = load_daemon()

        class Raising:
            health = "running"

            def run(self, callback):
                raise RuntimeError("receiver crashed")

        daemon.receiver = Raising()
        with self.assertLogs(level="ERROR"):
            daemon.receiver_loop()
        self.assertEqual(daemon.receiver_status, "fault")
        self.assertEqual(daemon.receiver.health, "fault")

    def test_simulated_receiver_emits_mapped_sensors(self):
        config = default_config()
        receiver = SimulatedReceiver(lambda: config, lambda: "HIGHWAY")
        readings = []
        count = receiver.emit_once(readings.append)
        self.assertEqual(count, 5)
        self.assertEqual({reading["sensor_id"] for reading in readings}, set(config["profiles"]["prado_150"]["sensors"]))
        self.assertTrue(all(reading["temp_c"] == 24 for reading in readings))

    def test_daemon_receiver_defaults_to_none(self):
        daemon = load_daemon()
        daemon.config_data = copy.deepcopy(daemon.DEFAULT_CONFIG)
        self.assertEqual(daemon.receiver_source, "none")
        daemon.configure_receiver("none")
        self.assertEqual(daemon.receiver_source, "none")
        self.assertIsNone(daemon.tires["FL"]["psi"])
        self.assertEqual(daemon.tires["FL"]["sensor_id"], "04D3C1")

    def test_daemon_simulated_receiver_populates_tires(self):
        daemon = load_daemon()
        daemon.config_data = copy.deepcopy(daemon.DEFAULT_CONFIG)
        daemon.configure_receiver("simulated")
        self.addCleanup(daemon.receiver.stop)
        self.assertEqual(daemon.receiver_source, "simulated")
        self.assertIsNone(daemon.tires["FL"]["psi"], "the daemon must not fabricate values")
        with mock.patch.object(daemon, "broadcast_telemetry"):
            daemon.receiver.emit_once(daemon.on_receiver_reading)
        self.assertIsNotNone(daemon.tires["FL"]["psi"])
        daemon.configure_receiver("none")
        self.assertIsNone(daemon.tires["FL"]["psi"])

    def test_daemon_replay_receiver_uses_fixture(self):
        daemon = load_daemon()
        daemon.config_data = copy.deepcopy(daemon.DEFAULT_CONFIG)
        path = self.write_fixture([
            {"offset": 0.0, "sensor_id": "04D3C1", "psi": 35.0, "temp_c": 24},
        ])
        daemon.configure_receiver("replay", replay_file=path)
        self.addCleanup(daemon.receiver.stop)
        self.assertEqual(daemon.receiver_source, "replay")
        self.assertEqual(daemon.receiver.run_due(lambda reading: daemon.on_receiver_reading(reading), elapsed=0.0), 1)
        self.assertEqual(daemon.tires["FL"]["psi"], 35.0)


if __name__ == "__main__":
    unittest.main()
