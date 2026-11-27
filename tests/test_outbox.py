import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "daemon"))
import tpms_core
import tuning


class TestOutbox(unittest.TestCase):
    def test_built_at_send_time_and_order(self):
        idle_q = []
        timeout_q = []
        sent_chunks = []

        val = {"n": 1}
        builders = {
            "config": lambda: {"t": "config", "proto": 2},
            "wizard": lambda: {"t": "wizard", "proto": 2},
            "state": lambda: {"t": "state", "proto": 2, "n": val["n"]},
            "heard": lambda: {"t": "heard", "proto": 2},
        }
        ob = tpms_core.Outbox(
            send_chunk_fn=lambda c: (sent_chunks.append(c) or True),
            schedule_idle_fn=lambda fn: idle_q.append(fn),
            schedule_timeout_fn=lambda ms, fn: timeout_q.append(fn),
            builders=builders,
            chunk_bytes=20,
        )

        ob.post_heard()
        ob.post_state()
        ob.post_wizard()
        ob.post_config()
        ob.post_ack("PING", True)
        # Mutate state before pump runs
        val["n"] = 42

        while idle_q or timeout_q:
            if idle_q:
                idle_q.pop(0)()
            elif timeout_q:
                timeout_q.pop(0)()

        raw = b"".join(sent_chunks).decode("utf-8")
        msgs = [json.loads(line) for line in raw.strip().split("\n")]
        self.assertEqual([m["t"] for m in msgs], ["ack", "config", "wizard", "state", "heard"])
        self.assertEqual(msgs[3]["n"], 42)


    def test_update_mtu_caps_at_max(self):
        ob = tpms_core.Outbox(
            send_chunk_fn=lambda c: True,
            schedule_idle_fn=lambda fn: None,
            schedule_timeout_fn=lambda ms, fn: None,
            builders={},
        )
        ob.update_mtu(517)
        self.assertEqual(ob.chunk_bytes, tuning.CHUNK_BYTES_MAX)


if __name__ == "__main__":
    unittest.main()
