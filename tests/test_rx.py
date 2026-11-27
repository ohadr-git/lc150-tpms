import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "daemon"))
import tpms_core


class TestRxLineBuffer(unittest.TestCase):
    def test_hebrew_split_at_every_offset(self):
        line = 'PROFILE:CREATE:{"name":"לנד קרוזר 150","layout":"5W","target_psi":35}'
        raw = (line + "\n").encode("utf-8")
        for step in range(1, 21):
            buf = tpms_core.RxLineBuffer()
            out = []
            for i in range(0, len(raw), step):
                out.extend(buf.feed(raw[i : i + step]))
            self.assertEqual(out, [line], f"failed at chunk size {step}")

    def test_overflow_discards(self):
        buf = tpms_core.RxLineBuffer(max_bytes=32)
        self.assertEqual(buf.feed(b"A" * 40), [])
        self.assertEqual(buf.feed(b"PING\n"), ["PING"])


if __name__ == "__main__":
    unittest.main()
