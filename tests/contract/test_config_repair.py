"""Tests for the explicit legacy-config repair path."""

import copy
import unittest

from daemon.tpms_config import (
    PROFILE_ID_PATTERN,
    ConfigError,
    default_config,
    validate_config,
)
from daemon.tpms_config_repair import repair_config


class ConfigRepairTests(unittest.TestCase):
    def setUp(self):
        self.raw = default_config()

    def test_clean_config_needs_no_changes(self):
        repaired, changes = repair_config(self.raw)
        self.assertEqual(changes, [])
        self.assertEqual(validate_config(repaired), validate_config(self.raw))

    def test_non_latin_name_gets_deterministic_hashed_id(self):
        profile = self.raw["profiles"].pop("prado_150")
        profile["name"] = "טויוטה"
        self.raw["profiles"]["______"] = profile
        self.raw["active_profile"] = "______"
        before = copy.deepcopy(self.raw)

        repaired, changes = repair_config(self.raw)
        repaired_again, _ = repair_config(self.raw)

        new_id = repaired["active_profile"]
        self.assertNotEqual(new_id, "______")
        self.assertRegex(new_id, PROFILE_ID_PATTERN)
        self.assertTrue(new_id.startswith("profile_"))
        self.assertEqual(new_id, repaired_again["active_profile"])
        self.assertIn(new_id, repaired["profiles"])
        self.assertNotIn("______", repaired["profiles"])
        self.assertTrue(any(change["field"] == "id" for change in changes))
        self.assertEqual(self.raw, before)
        validate_config(repaired)

    def test_ascii_name_becomes_slug_and_collisions_get_suffixes(self):
        profile = self.raw["profiles"].pop("subaru_sedan")
        profile["name"] = "Daily Sedan"
        self.raw["profiles"]["daily_sedan"] = profile
        duplicate = copy.deepcopy(profile)
        self.raw["profiles"]["______"] = duplicate

        repaired, _ = repair_config(self.raw)

        self.assertIn("daily_sedan_2", repaired["profiles"])
        self.assertNotIn("______", repaired["profiles"])

    def test_name_limit_is_supplied_by_caller(self):
        self.raw["profiles"]["prado_150"]["name"] = "x" * 40
        repaired, changes = repair_config(self.raw, max_name_chars=24)
        self.assertEqual(repaired["profiles"]["prado_150"]["name"], "x" * 24)
        self.assertTrue(any(change["field"] == "name" for change in changes))

    def test_profile_limit_refuses_and_lists_the_profiles(self):
        with self.assertRaises(ConfigError) as raised:
            repair_config(self.raw, max_profiles=3)
        message = str(raised.exception)
        self.assertIn("found 4", message)
        for profile_id in self.raw["profiles"]:
            self.assertIn(profile_id, message)

    def test_sensor_repair_normalizes_valid_ids_and_drops_bad_mappings(self):
        self.raw["profiles"]["prado_150"]["sensors"] = {
            "0x04d3c1": "FL",
            "bad": "FR",
            "04D3C2": "FL",
            "04D3C3": "NOPE",
            "04D3C4": "FR",
            "04D3C5": "FR",
        }
        repaired, changes = repair_config(self.raw)
        self.assertEqual(
            repaired["profiles"]["prado_150"]["sensors"],
            {"04D3C1": "FL", "04D3C4": "FR"},
        )
        self.assertTrue(any("UNPAIRED" in change["change"] for change in changes))

    def test_non_object_sensor_map_becomes_empty(self):
        self.raw["profiles"]["prado_150"]["sensors"] = "not-a-map"
        repaired, changes = repair_config(self.raw)
        self.assertEqual(repaired["profiles"]["prado_150"]["sensors"], {})
        self.assertTrue(any(change["field"] == "sensors" for change in changes))

    def test_highway_ordering_is_only_made_stricter(self):
        thresholds = self.raw["profiles"]["prado_150"]["thresholds"]
        thresholds["highway_low_psi"] = 36.0
        thresholds["highway_check_psi"] = 31.0
        thresholds["target_psi"] = 35.0

        repaired, changes = repair_config(self.raw)

        repaired_thresholds = repaired["profiles"]["prado_150"]["thresholds"]
        self.assertEqual(repaired_thresholds["highway_low_psi"], 36.0)
        self.assertEqual(repaired_thresholds["highway_check_psi"], 36.0)
        self.assertEqual(repaired_thresholds["target_psi"], 36.0)
        self.assertEqual(
            {change["field"] for change in changes},
            {"highway_check_psi", "target_psi"},
        )

    def test_unknown_fields_are_preserved(self):
        self.raw["future_top_level"] = {"keep": True}
        self.raw["profiles"]["prado_150"]["future_profile_field"] = "keep"
        repaired, _ = repair_config(self.raw)
        self.assertEqual(repaired["future_top_level"], {"keep": True})
        self.assertEqual(
            repaired["profiles"]["prado_150"]["future_profile_field"],
            "keep",
        )


if __name__ == "__main__":
    unittest.main()