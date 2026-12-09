"""Stage 4 health-gate, replay-isolation and legacy-repair tests."""

import importlib.util
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from daemon.tpms_config import ConfigStore, decode_config, validate_config
from daemon.tpms_config_repair import repair_config
from daemon.tpms_receiver import ReplayFixture

REPO = Path(__file__).resolve().parents[2]
HARDWARE = REPO / "tests" / "hardware"
FIXTURES = REPO / "tests" / "fixtures"


def load_hardware_script(name):
    spec = importlib.util.spec_from_file_location(f"{name}_under_test", HARDWARE / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class ServiceHealthMarkerTests(unittest.TestCase):
    def setUp(self):
        self.health = load_hardware_script("service_health")

    def test_daemon_error_level_line_is_a_failure(self):
        journal = "2026-12-08 10:00:00,000 [ERROR] Config io_error: permission denied\n"
        self.assertEqual(len(self.health.failure_lines(journal)), 1)

    def test_critical_traceback_and_bluez_error_are_failures(self):
        journal = "\n".join([
            "2026-12-08 10:00:00,000 [CRITICAL] fatal",
            "Traceback (most recent call last):",
            "2026-12-08 10:00:00,000 [INFO] GATT Error: org.bluez.Error.Failed",
        ])
        self.assertEqual(len(self.health.failure_lines(journal)), 3)

    def test_healthy_journal_has_no_failures(self):
        journal = "\n".join([
            "2026-12-08 10:00:00,000 [INFO] GATT application registered",
            "2026-12-08 10:00:00,000 [INFO] BLE Advertising Active",
            "2026-12-08 10:00:00,000 [WARNING] Rejected BLE write from an unpaired or unknown device",
        ])
        self.assertEqual(self.health.failure_lines(journal), [])


class ReplayIsolationTests(unittest.TestCase):
    def setUp(self):
        self.verify = load_hardware_script("stage4_verify")
        self.temp_dir = Path(tempfile.mkdtemp(prefix="lc150-stage4-fixes-"))
        self.addCleanup(shutil.rmtree, self.temp_dir, True)

    def test_isolated_config_is_written_in_the_given_directory(self):
        path = self.verify.isolated_config_path(self.temp_dir)
        self.assertEqual(path.parent, self.temp_dir)
        self.assertEqual(ConfigStore(path).load().status, "ok")

    def test_expected_wheels_come_from_config_and_fixture(self):
        config = ConfigStore(self.verify.isolated_config_path(self.temp_dir)).load().config
        fixture = ReplayFixture.load(FIXTURES / "replay_normal.jsonl")
        active = config["profiles"][config["active_profile"]]
        wanted = sorted({
            active["sensors"][event.sensor_id]
            for event in fixture.events
            if event.sensor_id in active["sensors"]
        })
        self.assertEqual(self.verify.expected_wheels(config, fixture), wanted)
        self.assertTrue(wanted)

    def test_expected_wheels_follow_a_non_default_layout(self):
        config = ConfigStore(self.verify.isolated_config_path(self.temp_dir)).load().config
        config["active_profile"] = "moto_dirt"
        moto_ids = list(config["profiles"]["moto_dirt"]["sensors"])
        fixture_path = self.temp_dir / "moto.jsonl"
        fixture_path.write_text(
            "\n".join(
                json.dumps({"offset": float(index), "sensor_id": sensor_id, "psi": 15.0})
                for index, sensor_id in enumerate(moto_ids)
            ) + "\n",
            encoding="utf-8",
        )
        fixture = ReplayFixture.load(fixture_path)
        self.assertEqual(
            self.verify.expected_wheels(config, fixture),
            sorted(config["profiles"]["moto_dirt"]["sensors"].values()),
        )


class LegacyD87e3dfRepairTests(unittest.TestCase):
    """The config the original deploy installed must convert, not be rejected."""

    def setUp(self):
        self.raw = decode_config((FIXTURES / "legacy_d87e3df_config.json").read_bytes())

    def test_strict_validator_still_rejects_it(self):
        with self.assertRaises(Exception):
            validate_config(self.raw)

    def test_repair_produces_a_valid_config_and_reports_the_change(self):
        repaired, changes = repair_config(self.raw)
        validate_config(repaired)
        prado = repaired["profiles"]["prado_150"]["thresholds"]
        self.assertIs(prado["offroad_enabled"], False)
        self.assertIn(
            {"profile": "prado_150", "field": "offroad_enabled", "from": True, "to": False},
            [{key: change[key] for key in ("profile", "field", "from", "to")} for change in changes
             if change["field"] == "offroad_enabled"],
        )

    def test_repair_keeps_every_vehicle_and_sensor(self):
        repaired, _ = repair_config(self.raw)
        self.assertEqual(set(repaired["profiles"]), set(self.raw["profiles"]))
        for profile_id, profile in self.raw["profiles"].items():
            self.assertEqual(
                set(repaired["profiles"][profile_id]["sensors"]),
                {sensor_id.upper() for sensor_id in profile["sensors"]},
            )

    def test_repair_does_not_loosen_highway_thresholds(self):
        repaired, _ = repair_config(self.raw)
        for profile_id, profile in self.raw["profiles"].items():
            for key in ("target_psi", "highway_low_psi", "highway_check_psi"):
                self.assertEqual(
                    repaired["profiles"][profile_id]["thresholds"][key],
                    profile["thresholds"][key],
                )


if __name__ == "__main__":
    unittest.main()
