import json
import tempfile
import unittest
from pathlib import Path

from daemon import tpms_config, tpms_limits


class SharedLimitsTests(unittest.TestCase):
    def test_python_limits_come_from_shared_json(self):
        payload = json.loads(tpms_limits.LIMITS_PATH.read_text(encoding="utf-8"))
        self.assertEqual(tpms_limits.PRESSURE_MIN_PSI, payload["pressure"]["min_psi"])
        self.assertEqual(tpms_limits.PRESSURE_MAX_PSI, payload["pressure"]["max_psi"])
        self.assertEqual(tpms_limits.TEMPERATURE_MIN_C, payload["temperature"]["min_c"])
        self.assertEqual(tpms_limits.TEMPERATURE_MAX_C, payload["temperature"]["max_c"])
        self.assertEqual(
            (
                tpms_limits.PRESSURE_MIN_PSI,
                tpms_limits.PRESSURE_MAX_PSI,
                tpms_limits.TEMPERATURE_MIN_C,
                tpms_limits.TEMPERATURE_MAX_C,
            ),
            (0.0, 50.0, -100.0, 500.0),
        )

    def test_config_module_reexports_shared_limits(self):
        self.assertEqual(tpms_config.PRESSURE_MIN_PSI, tpms_limits.PRESSURE_MIN_PSI)
        self.assertEqual(tpms_config.PRESSURE_MAX_PSI, tpms_limits.PRESSURE_MAX_PSI)
        self.assertEqual(tpms_config.TEMPERATURE_MIN_C, tpms_limits.TEMPERATURE_MIN_C)
        self.assertEqual(tpms_config.TEMPERATURE_MAX_C, tpms_limits.TEMPERATURE_MAX_C)

    def test_loader_reads_the_selected_file(self):
        payload = {
            "schema_version": 1,
            "pressure": {"min_psi": 1.0, "max_psi": 45.0},
            "temperature": {"min_c": -20.0, "max_c": 120.0},
        }
        with tempfile.TemporaryDirectory(prefix="lc150-limits-") as directory:
            path = Path(directory) / "limits.json"
            path.write_text(json.dumps(payload), encoding="utf-8")
            limits = tpms_limits.load_limits(path)
        self.assertEqual(limits.pressure_max_psi, 45.0)
        self.assertEqual(limits.temperature_max_c, 120.0)


if __name__ == "__main__":
    unittest.main()
