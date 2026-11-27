import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "daemon"))
import tpms_core


class TestMonitor(unittest.TestCase):
    def test_paired_and_non_active_and_profile_select_prefill(self):
        cfg = tpms_core.default_config()
        cfg["profiles"]["lc150"]["sensors"] = {"FB0A43E7": "FL"}
        cfg["profiles"]["sedan"] = {
            "name": "Sedan",
            "layout": "4W",
            "sensors": {"11223344": "FR"},
            "thresholds": tpms_core.default_thresholds("4W", 33.0),
        }
        eng = tpms_core.TpmsEngine(config_data=cfg)

        # Active profile sensor updates FL
        res = eng.on_tpms_frame({"type": "TPMS", "id": "fb0a43e7", "pressure_PSI": 35.5, "temperature_C": 22.0, "rssi": -55.0}, now=100.0)
        self.assertTrue(res["state"])
        self.assertAlmostEqual(eng.tires["FL"]["psi"], 35.5)

        # Non-active profile sensor does not touch active tires, but is recorded in heard
        res2 = eng.on_tpms_frame({"type": "TPMS", "id": "11223344", "pressure_PSI": 33.0, "temperature_C": 20.0, "rssi": -60.0}, now=105.0)
        self.assertFalse(res2["state"])
        self.assertIsNone(eng.tires["FR"]["psi"])

        # Selecting sedan pre-fills FR from heard registry
        ack, _ = eng.handle_command("PROFILE:SELECT:sedan", now=110.0)
        self.assertTrue(ack["ok"])
        self.assertAlmostEqual(eng.tires["FR"]["psi"], 33.0)


if __name__ == "__main__":
    unittest.main()
