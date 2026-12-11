import json
import unittest
from pathlib import Path
from unittest import mock

from daemon.radio_lab import RadioLabError
from daemon.tpms_protocol import encode_message
from scripts.build_web import collect_assets
from tests.daemon_loader import load_daemon

REPO = Path(__file__).resolve().parents[2]


class FakeRadioLab:
    def __init__(self):
        self.calls = []

    def start(self):
        self.calls.append(("start",))
        return {"state": "RECORDING", "session_id": "lab-1", "sensors": {}}

    def stop(self):
        self.calls.append(("stop",))
        return {"state": "COMPLETE", "session_id": "lab-1", "sensors": {}}

    def status(self):
        self.calls.append(("status",))
        return {"state": "IDLE", "session_id": None, "sensors": {}}

    def select_sensor(self, session_id, sensor_id):
        self.calls.append(("select", session_id, sensor_id))
        if sensor_id == "BAD":
            raise RadioLabError("UNKNOWN_SENSOR", "sensor_id has not been heard")
        return {"session_id": session_id, "selected_sensor": sensor_id}

    def recent(self, session_id, after_seq, limit):
        self.calls.append(("recent", session_id, after_seq, limit))
        return {"session_id": session_id, "last_seq": after_seq, "gap": False, "rows": []}


class RadioLabCommandTests(unittest.TestCase):
    def setUp(self):
        self.daemon = load_daemon()
        self.daemon.config_data = {"profiles": {}, "active_profile": None}
        self.daemon.config_status = "ok"
        self.daemon.config_revision = 0
        self.lab = FakeRadioLab()
        self.daemon.radio_lab = self.lab

    def test_start_and_stop_commands(self):
        started = self.daemon.execute_command("radio_lab.start", {}, "lab-start")
        stopped = self.daemon.execute_command("radio_lab.stop", {}, "lab-stop")
        self.assertTrue(started["ok"])
        self.assertEqual(started["result"]["state"], "RECORDING")
        self.assertTrue(stopped["ok"])
        self.assertEqual(stopped["result"]["state"], "COMPLETE")

    def test_select_passes_session_and_sensor(self):
        response = self.daemon.execute_command(
            "radio_lab.select",
            {"session_id": "lab-1", "sensor_id": "A1B2C3D4"},
            "lab-select",
        )
        self.assertTrue(response["ok"])
        self.assertEqual(response["result"]["selected_sensor"], "A1B2C3D4")
        self.assertIn(("select", "lab-1", "A1B2C3D4"), self.lab.calls)

    def test_select_error_uses_protocol_error(self):
        response = self.daemon.execute_command(
            "radio_lab.select",
            {"session_id": "lab-1", "sensor_id": "BAD"},
            "lab-select-bad",
        )
        self.assertFalse(response["ok"])
        self.assertEqual(response["error"]["code"], "UNKNOWN_SENSOR")

    def test_recent_passes_bounded_arguments(self):
        response = self.daemon.execute_command(
            "radio_lab.recent",
            {"session_id": "lab-1", "after_seq": 4, "limit": 7},
            "lab-recent",
        )
        self.assertTrue(response["ok"])
        self.assertIn(("recent", "lab-1", 4, 7), self.lab.calls)

    def test_status_and_recent_are_read_only(self):
        for command in ("radio_lab.status", "radio_lab.recent"):
            frame = encode_message({
                "v": self.daemon.PROTOCOL_VERSION,
                "id": f"{command}-id",
                "command": command,
                "payload": {"session_id": "lab-1"},
            })
            with mock.patch.object(self.daemon, "send_payload"), mock.patch.object(
                self.daemon, "execute_command", wraps=self.daemon.execute_command
            ) as execute:
                framer = self.daemon.CommandFramer()
                self.daemon.handle_protocol_frame(frame, framer)
                self.daemon.handle_protocol_frame(frame, framer)
            self.assertEqual(execute.call_count, 2, command)

    def test_lab_page_is_self_contained_and_cached(self):
        page = (REPO / "web" / "bench" / "radio-lab.html").read_text(encoding="utf-8")
        self.assertIn('register("../sw.js")', page)
        for command in (
            "radio_lab.start",
            "radio_lab.stop",
            "radio_lab.status",
            "radio_lab.select",
            "radio_lab.recent",
        ):
            self.assertIn(command, page)
        self.assertNotIn("0.0.0.0", page)
        self.assertIn("bench/radio-lab.html", collect_assets(REPO / "web"))

    def test_page_does_not_embed_real_sensor_ids(self):
        page = (REPO / "web" / "bench" / "radio-lab.html").read_text(encoding="utf-8")
        self.assertNotIn("A1B2C3D4", page)
        self.assertNotIn("DEADBEEF", page)


if __name__ == "__main__":
    unittest.main()