import json
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "daemon"))
import tpms_core
import tuning

VERSION_JS = os.path.join(os.path.dirname(__file__), "..", "web", "version.js")


class TestProtocolV2(unittest.TestCase):
    def test_proto_matches_version_js(self):
        with open(VERSION_JS, "r", encoding="utf-8") as f:
            txt = f.read()
        m = re.search(r"APP_PROTO\s*=\s*(\d+)", txt)
        self.assertIsNotNone(m)
        self.assertEqual(int(m.group(1)), tpms_core.PROTO)

    def test_message_shapes_and_state_size(self):
        cfg = tpms_core.default_config()
        cfg["profiles"]["lc150"]["sensors"] = {
            "FB0A43E1": "FL", "FB0A43E2": "FR", "FB0A43E3": "RR", "FB0A43E4": "RL", "FB0A43E5": "SP"
        }
        eng = tpms_core.TpmsEngine(config_data=cfg, build_id="abc1234")
        for idx, sid in enumerate(["FB0A43E1", "FB0A43E2", "FB0A43E3", "FB0A43E4", "FB0A43E5"]):
            eng.on_tpms_frame({"type": "TPMS", "model": "Toyota", "id": sid, "pressure_PSI": 35.0, "temperature_C": 25.0, "rssi": -55.0, "status": 128}, now=100.0 + idx)

        cmsg = eng.build_config_message()
        self.assertEqual(cmsg["t"], "config")
        self.assertEqual(cmsg["proto"], 2)
        self.assertIn("layouts", cmsg)
        self.assertIn("profiles", cmsg)

        smsg = eng.build_state_message(now=110.0)
        self.assertEqual(smsg["t"], "state")
        self.assertEqual(smsg["proto"], 2)
        self.assertEqual(smsg["seq"], 1)
        encoded = (json.dumps(smsg, separators=(",", ":")) + "\n").encode("utf-8")
        self.assertLessEqual(len(encoded), tuning.STATE_MSG_MAX_BYTES)

        hmsg = eng.build_heard_message(now=110.0)
        self.assertEqual(hmsg["t"], "heard")
        self.assertEqual(hmsg["proto"], 2)

        eng.handle_command("PROFILE:WIZARD:START:lc150", now=111.0)
        wmsg = eng.build_wizard_message(now=112.0)
        self.assertEqual(wmsg["t"], "wizard")
        self.assertEqual(wmsg["proto"], 2)
        self.assertNotIn("sdr", wmsg)


if __name__ == "__main__":
    unittest.main()
