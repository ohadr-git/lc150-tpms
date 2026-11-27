import logging
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "daemon"))
import tpms_core
import tuning


class TestHeardRegistry(unittest.TestCase):
    def _frame(self, sid="FB0A43E7", psi=35.0, temp=25.0, rssi=-50.0, now=100.0):
        return tpms_core.normalize_tpms_frame(
            {"type": "TPMS", "model": "Toyota", "id": sid, "pressure_PSI": psi, "temperature_C": temp, "rssi": rssi},
            now=now,
        )

    def test_duplicate_within_window_ignored(self):
        reg = tpms_core.HeardRegistry()
        is_dup1, _ = reg.record(self._frame(now=100.0), now=100.0)
        is_dup2, _ = reg.record(self._frame(now=100.5), now=100.5)
        self.assertFalse(is_dup1)
        self.assertTrue(is_dup2)
        self.assertEqual(reg.entries["FB0A43E7"]["frames"], 1)

    def test_pruned_after_ttl(self):
        reg = tpms_core.HeardRegistry()
        reg.record(self._frame(now=100.0), now=100.0)
        reg.prune(100.0 + tuning.HEARD_TTL_S + 1)
        self.assertNotIn("FB0A43E7", reg.entries)

    def test_unpaired_recorded_and_logged(self):
        reg = tpms_core.HeardRegistry()
        with self.assertLogs(level=logging.INFO) as cm:
            reg.record(self._frame(sid="AABBCCDD", now=100.0), now=100.0, wheel_label=None)
        self.assertIn("AABBCCDD", reg.entries)
        self.assertTrue(any("HEARD id=AABBCCDD" in line and "wheel=unpaired" in line for line in cm.output))


if __name__ == "__main__":
    unittest.main()
