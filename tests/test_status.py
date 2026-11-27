import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "daemon"))
import tpms_core
import tuning


class TestTireStatus(unittest.TestCase):
    def _profile(self, sensors=None, thresholds=None):
        prof = {
            "name": "LC150",
            "layout": "5W",
            "sensors": sensors or {},
            "thresholds": thresholds if thresholds is not None else dict(tpms_core.DEFAULT_LC150_THRESHOLDS),
        }
        return prof

    def test_unpaired_and_no_signal_and_ok_and_warn_and_alert(self):
        prof = self._profile(sensors={"A1": "FL", "A2": "FR", "A3": "RR", "A4": "RL"})
        tires = {
            "FL": {"psi": None, "temp": None, "last_seen": None},
            "FR": {"psi": 35.0, "temp": 25.0, "last_seen": 100.0},
            "RR": {"psi": 30.0, "temp": 25.0, "last_seen": 100.0},
            "RL": {"psi": 27.0, "temp": 25.0, "last_seen": 100.0},
            "SP": {"psi": None, "temp": None, "last_seen": None},
        }
        res = tpms_core.evaluate_tires(prof, tires, "HIGHWAY", now=110.0)
        self.assertEqual(res["SP"]["status"], "UNPAIRED")
        self.assertEqual(res["FL"]["status"], "NO_SIGNAL")
        self.assertEqual(res["FR"]["status"], "OK")
        self.assertEqual(res["RR"]["status"], "WARN")
        self.assertIn("CHECK", res["RR"]["reasons"])
        self.assertEqual(res["RL"]["status"], "ALERT")
        self.assertIn("LOW", res["RL"]["reasons"])

    def test_zero_or_missing_thresholds_never_ok(self):
        prof = self._profile(
            sensors={"A1": "FL"},
            thresholds={"highway_low_psi": 0, "highway_check_psi": 0, "trail_min_safe_psi": 0, "temp_warn_c": 0},
        )
        tires = {"FL": {"psi": 35.0, "temp": 25.0, "last_seen": 100.0}}
        res_hw = tpms_core.evaluate_tires(prof, tires, "HIGHWAY", now=110.0)
        res_or = tpms_core.evaluate_tires(prof, tires, "OFFROAD", now=110.0)
        self.assertEqual(res_hw["FL"]["status"], "NO_THRESHOLD")
        self.assertIn("NO_TEMP_THRESHOLD", res_hw["FL"]["reasons"])
        self.assertEqual(res_or["FL"]["status"], "NO_THRESHOLD")

    def test_spare_never_stale_and_road_wheel_stale(self):
        prof = self._profile(sensors={"A1": "FL", "A5": "SP"})
        tires = {
            "FL": {"psi": 35.0, "temp": 25.0, "last_seen": 100.0},
            "SP": {"psi": 35.0, "temp": 25.0, "last_seen": 100.0},
        }
        now = 100.0 + tuning.STALE_AFTER_S + 10
        res = tpms_core.evaluate_tires(prof, tires, "HIGHWAY", now=now)
        self.assertEqual(res["FL"]["status"], "STALE")
        self.assertIn("STALE", res["FL"]["reasons"])
        self.assertEqual(res["SP"]["status"], "OK")

    def test_offroad_spread_and_severity_order(self):
        prof = self._profile(sensors={"A1": "FL", "A2": "FR", "A3": "RR", "A4": "RL"})
        tires = {
            "FL": {"psi": 15.0, "temp": 25.0, "last_seen": 100.0},
            "FR": {"psi": 22.0, "temp": 25.0, "last_seen": 100.0},
            "RR": {"psi": 18.0, "temp": 80.0, "last_seen": 100.0},
            "RL": {"psi": 18.0, "temp": 25.0, "last_seen": 100.0},
        }
        res = tpms_core.evaluate_tires(prof, tires, "OFFROAD", now=110.0)
        self.assertEqual(res["FL"]["status"], "WARN")
        self.assertIn("SPREAD", res["FL"]["reasons"])
        self.assertEqual(res["FR"]["status"], "WARN")
        self.assertIn("SPREAD", res["FR"]["reasons"])
        self.assertEqual(res["RL"]["status"], "OK")
        self.assertEqual(res["RR"]["status"], "ALERT")
        self.assertIn("HOT", res["RR"]["reasons"])


if __name__ == "__main__":
    unittest.main()
