"""Durable invariants for the two configuration sources."""

import json
import unittest
from pathlib import Path

from tests.daemon_loader import load_daemon

REPO = Path(__file__).resolve().parents[2]


class ConfigContractTests(unittest.TestCase):
    def setUp(self):
        self.daemon = load_daemon()
        with (REPO / "config" / "tpms_config.example.json").open(encoding="utf-8") as handle:
            self.example = json.load(handle)

    def test_profile_ids_match(self):
        self.assertEqual(
            set(self.daemon.DEFAULT_CONFIG["profiles"]),
            set(self.example["profiles"]),
        )

    def test_sensor_mappings_match_case_insensitively(self):
        for profile_id, default_profile in self.daemon.DEFAULT_CONFIG["profiles"].items():
            example_profile = self.example["profiles"][profile_id]
            default_sensors = {key.upper(): value for key, value in default_profile["sensors"].items()}
            example_sensors = {key.upper(): value for key, value in example_profile["sensors"].items()}
            self.assertEqual(default_sensors, example_sensors, profile_id)

    def test_sensor_positions_are_wheels_in_the_profile(self):
        for source in (self.daemon.DEFAULT_CONFIG, self.example):
            for profile_id, profile in source["profiles"].items():
                wheels = set(profile["wheels"])
                for position in profile["sensors"].values():
                    self.assertIn(position, wheels, f"{profile_id}: {position}")

    def test_active_profile_exists(self):
        self.assertIn(
            self.daemon.DEFAULT_CONFIG["active_profile"],
            self.daemon.DEFAULT_CONFIG["profiles"],
        )
        self.assertIn(self.example["active_profile"], self.example["profiles"])


if __name__ == "__main__":
    unittest.main()
