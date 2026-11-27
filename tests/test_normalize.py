import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "daemon"))
import tpms_core

FIXTURE = os.path.join(os.path.dirname(__file__), "fixtures", "rtl433_frames.jsonl")


class TestNormalize(unittest.TestCase):
    def test_rtl433_fixtures(self):
        with open(FIXTURE, "r", encoding="utf-8") as f:
            lines = [json.loads(line) for line in f if line.strip()]

        self.assertEqual(len(lines), 5)

        f0 = tpms_core.normalize_tpms_frame(lines[0], now=100.0)
        f1 = tpms_core.normalize_tpms_frame(lines[1], now=101.0)
        f2 = tpms_core.normalize_tpms_frame(lines[2], now=102.0)
        f3 = tpms_core.normalize_tpms_frame(lines[3], now=103.0)
        f4 = tpms_core.normalize_tpms_frame(lines[4], now=104.0)

        self.assertEqual(f0["id"], "FB0A43E7")
        self.assertEqual(f1["id"], "F0D5AEE3")
        self.assertEqual(f2["id"], "FB0A43E7")
        self.assertEqual(f3["id"], "F0D5AEE3")

        self.assertAlmostEqual(f0["psi"], 36.75, delta=0.01)
        self.assertAlmostEqual(f2["psi"], 36.75, delta=0.01)
        self.assertAlmostEqual(f1["psi"], 34.25, delta=0.01)
        self.assertAlmostEqual(f3["psi"], 34.25, delta=0.01)

        for frame in (f0, f1, f2, f3):
            self.assertEqual(frame["battery"], "UNKNOWN")
            self.assertEqual(frame["sensor_status"], 128)

        self.assertIsNone(f4)


if __name__ == "__main__":
    unittest.main()
