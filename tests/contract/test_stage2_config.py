"""Stage 2 versioned configuration and persistence tests."""

import copy
import json
import shutil
import tempfile
import unittest
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from daemon.tpms_config import (
    SCHEMA_VERSION,
    ConfigError,
    ConfigStore,
    default_config,
)


class RecordingMount:
    def __init__(self, fail=False):
        self.events = []
        self.fail = fail

    @contextmanager
    def writable(self):
        self.events.append("enter")
        if self.fail:
            raise OSError("simulated mount failure")
        try:
            yield
        finally:
            self.events.append("exit")


class Stage2ConfigTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = Path(tempfile.mkdtemp(prefix="lc150-stage2-"))
        self.addCleanup(shutil.rmtree, self.temp_dir, True)
        self.path = self.temp_dir / "tpms_config.json"
        self.mount = RecordingMount()
        self.clock = lambda: datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
        self.store = ConfigStore(self.path, mount_controller=self.mount, clock=self.clock)

    def write_raw(self, text):
        self.path.write_text(text, encoding="utf-8")

    def write_config(self, config):
        self.path.write_text(json.dumps(config), encoding="utf-8")

    def test_missing_load_is_read_only(self):
        result = self.store.load()
        self.assertEqual(result.status, "missing")
        self.assertIn("profiles", result.config)
        self.assertFalse(self.path.exists())
        self.assertEqual(self.mount.events, [])

    def test_ensure_initialized_writes_versioned_defaults(self):
        self.store.ensure_initialized()
        self.assertTrue(self.path.is_file())
        result = self.store.load()
        self.assertEqual(result.status, "ok")
        self.assertEqual(result.config["schema_version"], SCHEMA_VERSION)
        self.assertEqual(self.mount.events, ["enter", "exit"])

    def test_legacy_load_normalizes_without_writing(self):
        legacy = default_config()
        del legacy["schema_version"]
        legacy["profiles"]["prado_150"]["sensors"] = {"04d3c1": "FL"}
        self.write_config(legacy)
        before = self.path.read_bytes()
        result = self.store.load()
        self.assertEqual(result.status, "legacy")
        self.assertEqual(result.config["schema_version"], SCHEMA_VERSION)
        self.assertIn("04D3C1", result.config["profiles"]["prado_150"]["sensors"])
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(self.mount.events, [])

    def test_malformed_load_preserves_file_until_recovery(self):
        self.write_raw("{not json")
        result = self.store.load()
        self.assertEqual(result.status, "corrupt")
        self.assertTrue(self.path.exists())
        preserved = self.store.preserve_damaged(result.status)
        self.assertFalse(self.path.exists())
        self.assertIn(".corrupt-20260102T030405Z-", preserved.name)
        self.assertEqual(preserved.read_text(encoding="utf-8"), "{not json")

    def test_invalid_structure_is_not_merged_into_validity(self):
        self.write_config({"schema_version": 1, "profiles": []})
        result = self.store.load()
        self.assertEqual(result.status, "invalid")
        self.assertIn("profiles", result.config)
        self.assertTrue(self.path.exists())
        preserved = self.store.preserve_damaged(result.status)
        self.assertIn(".invalid-", preserved.name)

    def test_future_schema_is_preserved_not_overwritten(self):
        self.write_config({"schema_version": 999, "profiles": {}})
        result = self.store.load()
        self.assertEqual(result.status, "unsupported_schema")
        self.assertTrue(self.path.exists())
        with self.assertRaises(ConfigError):
            self.store.save(default_config())
        self.assertTrue(self.path.exists())

    def test_duplicate_json_keys_are_rejected(self):
        self.write_raw('{"schema_version": 1, "schema_version": 1}')
        self.assertEqual(self.store.load().status, "corrupt")

    def test_non_finite_numbers_are_rejected(self):
        self.write_raw('{"schema_version": 1, "value": NaN}')
        self.assertEqual(self.store.load().status, "corrupt")

    def test_sensor_case_collision_is_rejected(self):
        config = default_config()
        config["profiles"]["prado_150"]["sensors"] = {"04d3c1": "FL", "04D3C1": "FR"}
        self.write_config(config)
        self.assertEqual(self.store.load().status, "invalid")

    def test_invalid_sensor_id_is_rejected(self):
        config = default_config()
        config["profiles"]["prado_150"]["sensors"] = {"XYZ": "FL"}
        self.write_config(config)
        self.assertEqual(self.store.load().status, "invalid")

    def test_sensor_wheel_must_exist_in_layout(self):
        config = default_config()
        config["profiles"]["prado_150"]["sensors"] = {"04D3C1": "FRONT"}
        self.write_config(config)
        self.assertEqual(self.store.load().status, "invalid")

    def test_threshold_relationships_are_enforced(self):
        config = default_config()
        config["profiles"]["prado_150"]["thresholds"]["highway_low_psi"] = 34.0
        self.write_config(config)
        self.assertEqual(self.store.load().status, "invalid")

    def test_save_round_trip_and_previous_generation(self):
        self.store.ensure_initialized()
        original = self.path.read_bytes()
        config = default_config()
        config["profiles"]["prado_150"]["thresholds"]["target_psi"] = 36.0
        result = self.store.save(config)
        self.assertTrue(result.previous_path)
        self.assertEqual(Path(result.previous_path).read_bytes(), original)
        loaded = self.store.load()
        self.assertEqual(loaded.status, "ok")
        self.assertEqual(loaded.config["profiles"]["prado_150"]["thresholds"]["target_psi"], 36.0)
        self.assertEqual(self.mount.events, ["enter", "exit", "enter", "exit"])

    def test_save_refuses_to_overwrite_invalid_existing(self):
        self.write_raw("{broken")
        with self.assertRaises(ConfigError):
            self.store.save(default_config())
        self.assertEqual(self.path.read_text(encoding="utf-8"), "{broken")

    def test_save_leaves_no_temporary_files(self):
        self.store.save(default_config())
        self.assertEqual(list(self.temp_dir.glob("*.tmp")), [])

    def test_fallback_defaults_are_not_mutated(self):
        first = self.store.load().config
        first["profiles"].clear()
        second = self.store.load().config
        self.assertIn("prado_150", second["profiles"])

    def test_unknown_fields_survive_save_and_load(self):
        config = default_config()
        config["future_top_level"] = {"keep": True}
        config["profiles"]["prado_150"]["future_profile_field"] = "keep"
        config["profiles"]["prado_150"]["thresholds"]["future_threshold"] = 1.25
        self.store.save(config)
        loaded = self.store.load().config
        self.assertEqual(loaded["future_top_level"], {"keep": True})
        self.assertEqual(loaded["profiles"]["prado_150"]["future_profile_field"], "keep")
        self.assertEqual(loaded["profiles"]["prado_150"]["thresholds"]["future_threshold"], 1.25)

    def test_mount_failure_does_not_replace_existing_config(self):
        self.store.ensure_initialized()
        before = self.path.read_bytes()
        failing = ConfigStore(self.path, mount_controller=RecordingMount(fail=True), clock=self.clock)
        config = default_config()
        config["profiles"]["prado_150"]["thresholds"]["target_psi"] = 36.0
        with self.assertRaises(OSError):
            failing.save(config)
        self.assertEqual(self.path.read_bytes(), before)

    def test_example_config_is_valid_current_schema(self):
        example_path = Path(__file__).resolve().parents[2] / "config" / "tpms_config.example.json"
        example = json.loads(example_path.read_text(encoding="utf-8"))
        validated = self.store.save(example)
        self.assertTrue(Path(validated.path).is_file())
        self.assertEqual(self.store.load().status, "ok")


if __name__ == "__main__":
    unittest.main()
