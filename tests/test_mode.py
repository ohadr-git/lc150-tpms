import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "daemon"))
import tpms_core
import tuning


class TestDriveMode(unittest.TestCase):
    def test_auto_hysteresis_and_stale_ignored(self):
        cfg = tpms_core.default_config()
        cfg["profiles"]["lc150"]["sensors"] = {"A1": "FL", "A2": "FR"}
        eng = tpms_core.TpmsEngine(config_data=cfg)

        eng.on_tpms_frame({"type": "TPMS", "id": "A1", "pressure_PSI": 20.0}, now=100.0)
        self.assertEqual(eng.mode, "OFFROAD")

        # Stale FL at 20.0 should be ignored when FR reports 32.0 much later
        t_later = 100.0 + tuning.STALE_AFTER_S + 20.0
        eng.on_tpms_frame({"type": "TPMS", "id": "A2", "pressure_PSI": 32.0}, now=t_later)
        self.assertEqual(eng.mode, "HIGHWAY")

    def test_manual_not_overridden_and_refused_when_disabled_and_select_resets(self):
        eng = tpms_core.TpmsEngine()
        eng.handle_command('PROFILE:CREATE:{"name":"Sedan","layout":"4W","target_psi":33}', now=100.0)
        ack, _ = eng.handle_command("MODE:SET:OFFROAD", now=101.0)
        self.assertFalse(ack["ok"])

        eng.handle_command("PROFILE:SELECT:lc150", now=102.0)
        self.assertEqual(eng.mode, "HIGHWAY")
        self.assertEqual(eng.mode_source, "AUTO")

        ack2, _ = eng.handle_command("MODE:SET:OFFROAD", now=103.0)
        self.assertTrue(ack2["ok"])
        self.assertEqual(eng.mode, "OFFROAD")
        self.assertEqual(eng.mode_source, "MANUAL")

        # High pressure frame must not override MANUAL
        eng.config["profiles"]["lc150"]["sensors"] = {"A1": "FL"}
        eng.reset_tires()
        eng.on_tpms_frame({"type": "TPMS", "id": "A1", "pressure_PSI": 36.0}, now=104.0)
        self.assertEqual(eng.mode, "OFFROAD")

        # MODE:AUTO switches back to HIGHWAY
        eng.handle_command("MODE:AUTO", now=105.0)
        self.assertEqual(eng.mode_source, "AUTO")
        self.assertEqual(eng.mode, "HIGHWAY")


if __name__ == "__main__":
    unittest.main()
