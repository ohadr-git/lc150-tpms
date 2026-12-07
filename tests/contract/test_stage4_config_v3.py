"""Config schema 3 and upgrades from every earlier format."""

import copy
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from daemon.tpms_config import (
    SCHEMA_VERSION,
    ConfigError,
    ConfigStore,
    classify_v2,
    default_config,
    upgrade_raw,
    validate_config,
)

# Shape written by the live-SDR branch's default_config()/migrate_config():
# profiles carry only name, layout, sensors and thresholds.
LIVE_SDR_V2 = {
    "schema_version": 2,
    "active_profile": "lc150",
    "profiles": {
        "lc150": {
            "name": "Land Cruiser 150",
            "layout": "5W",
            "sensors": {"0x04d3c1": "FL", "04D3C2": "FR"},
            "thresholds": {
                "target_psi": 35.0,
                "highway_check_psi": 31.0,
                "highway_low_psi": 28.0,
                "temp_warn_c": 75.0,
                "offroad_enabled": True,
                "offroad_target_psi": 18.0,
                "offroad_enter_psi": 24.0,
                "offroad_exit_psi": 29.0,
                "trail_min_safe_psi": 12.0,
                "trail_max_delta": 5.0,
            },
        },
        "bike": {
            "name": "Bike",
            "layout": "2W_MOTO",
            "sensors": {"1234567": "FRONT"},
            "thresholds": {
                "target_psi": 15.0,
                "highway_check_psi": 13.5,
                "highway_low_psi": 12.0,
                "temp_warn_c": 75.0,
                "offroad_enabled": False,
            },
        },
    },
}


class ConfigV3Tests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = Path(tempfile.mkdtemp(prefix="lc150-v3-"))
        self.addCleanup(shutil.rmtree, self.temp_dir, True)

    def test_current_version_is_three(self):
        self.assertEqual(SCHEMA_VERSION, 3)
        self.assertEqual(default_config()["schema_version"], 3)

    def test_live_sdr_v2_is_converted(self):
        config = validate_config(LIVE_SDR_V2)
        self.assertEqual(config["schema_version"], 3)
        lc = config["profiles"]["lc150"]
        self.assertEqual(lc["asset"], "lc150_2015")
        self.assertEqual(lc["wheels"], ["FL", "FR", "RR", "RL", "SP"])
        self.assertEqual(lc["sensors"], {"04D3C1": "FL", "04D3C2": "FR"})
        bike = config["profiles"]["bike"]
        self.assertEqual(bike["asset"], "motocross")
        self.assertEqual(bike["sensors"], {"1234567": "FRONT"})
        self.assertEqual(config["monitoring"]["stale_after_sec"], 10.0)

    def test_live_sdr_v2_input_is_not_mutated(self):
        original = copy.deepcopy(LIVE_SDR_V2)
        validate_config(LIVE_SDR_V2)
        self.assertEqual(LIVE_SDR_V2, original)

    def test_stage4_v2_passes_through(self):
        stage4 = default_config()
        stage4["schema_version"] = 2
        _raw, source = upgrade_raw(stage4)
        self.assertEqual(source, "v2")
        self.assertEqual(validate_config(stage4)["schema_version"], 3)

    def test_unknown_v2_shape_is_rejected(self):
        mixed = copy.deepcopy(LIVE_SDR_V2)
        mixed["profiles"]["lc150"]["unexpected"] = True
        with self.assertRaises(ConfigError):
            classify_v2(mixed)
        mixed_kinds = copy.deepcopy(LIVE_SDR_V2)
        mixed_kinds["profiles"]["extra"] = default_config()["profiles"]["prado_150"]
        with self.assertRaises(ConfigError):
            validate_config(mixed_kinds)

    def test_v1_and_unversioned_upgrade(self):
        v1 = default_config()
        v1["schema_version"] = 1
        del v1["monitoring"]
        self.assertEqual(validate_config(v1)["schema_version"], 3)
        legacy = copy.deepcopy(v1)
        del legacy["schema_version"]
        self.assertEqual(validate_config(legacy)["schema_version"], 3)

    def test_future_version_rejected(self):
        future = default_config()
        future["schema_version"] = 4
        with self.assertRaises(ConfigError):
            validate_config(future)

    def test_store_reports_legacy_for_live_sdr_file_without_writing(self):
        path = self.temp_dir / "tpms_config.json"
        path.write_text(json.dumps(LIVE_SDR_V2), encoding="utf-8")
        before = path.read_bytes()
        result = ConfigStore(path).load()
        self.assertEqual(result.status, "legacy")
        self.assertEqual(path.read_bytes(), before)
        ConfigStore(path).save(result.config)
        self.assertEqual(ConfigStore(path).load().status, "ok")

    def test_example_config_is_current(self):
        example = Path(__file__).resolve().parents[2] / "config" / "tpms_config.example.json"
        data = json.loads(example.read_text(encoding="utf-8"))
        self.assertEqual(data["schema_version"], 3)
        validate_config(data)


if __name__ == "__main__":
    unittest.main()


class ConvertConfigScriptTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = Path(tempfile.mkdtemp(prefix="lc150-conv-"))
        self.addCleanup(shutil.rmtree, self.temp_dir, True)

    def run_script(self, *args):
        import subprocess
        import sys
        script = Path(__file__).resolve().parents[2] / "scripts" / "convert_config.py"
        return subprocess.run([sys.executable, str(script), *map(str, args)],
                              text=True, capture_output=True, timeout=30, check=False)

    def test_summary_does_not_print_sensor_ids_and_does_not_write(self):
        source = self.temp_dir / "backup.json"
        source.write_text(json.dumps(LIVE_SDR_V2), encoding="utf-8")
        before = source.read_bytes()
        result = self.run_script(source)
        self.assertEqual(result.returncode, 0, result.stderr)
        summary = json.loads(result.stdout)
        self.assertEqual(summary["source_format"], "live_sdr_v2")
        self.assertEqual(summary["profiles"]["lc150"]["sensor_count"], 2)
        self.assertNotIn("04D3C1", result.stdout)
        self.assertEqual(source.read_bytes(), before)

    def test_write_to_saves_current_schema(self):
        source = self.temp_dir / "backup.json"
        source.write_text(json.dumps(LIVE_SDR_V2), encoding="utf-8")
        target = self.temp_dir / "out" / "tpms_config.json"
        result = self.run_script(source, "--write-to", target)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(ConfigStore(target).load().status, "ok")

    def test_refuses_to_overwrite_source(self):
        source = self.temp_dir / "backup.json"
        source.write_text(json.dumps(LIVE_SDR_V2), encoding="utf-8")
        result = self.run_script(source, "--write-to", source)
        self.assertEqual(result.returncode, 2)
