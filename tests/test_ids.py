import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "daemon"))
import tpms_core


class TestIds(unittest.TestCase):
    def test_hebrew_names_and_no_overwrite(self):
        existing = set()
        id1 = tpms_core.make_profile_id("לנד קרוזר", existing)
        existing.add(id1)
        id2 = tpms_core.make_profile_id("רכב שני", existing)
        self.assertEqual(id1, "vehicle")
        self.assertEqual(id2, "vehicle_2")

    def test_manual_bind_validation(self):
        eng = tpms_core.TpmsEngine()
        bad, _ = eng.handle_command('PROFILE:SENSOR:MANUAL_BIND:{"id":"lc150","wheel":"FL","sensor_id":"ZZZZZZ"}', now=10.0)
        self.assertFalse(bad["ok"])
        good, _ = eng.handle_command('PROFILE:SENSOR:MANUAL_BIND:{"id":"lc150","wheel":"FL","sensor_id":"f0d5aee3"}', now=11.0)
        self.assertTrue(good["ok"])
        self.assertEqual(eng.config["profiles"]["lc150"]["sensors"]["F0D5AEE3"], "FL")


if __name__ == "__main__":
    unittest.main()
