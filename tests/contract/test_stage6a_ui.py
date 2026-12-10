"""Stage 6A production UI integration checks."""

import copy
import unittest
from unittest import mock

from daemon.tpms_protocol import PROTOCOL_VERSION, encode_message
from daemon.tpms_transport import NotificationSender
from tests.daemon_loader import load_daemon


class Stage6AUiTests(unittest.TestCase):
    def test_index_uses_inline_module_bootstrap(self):
        html = (self.repo / "web" / "index.html").read_text(encoding="utf-8")
        self.assertIn('type="module"', html)
        self.assertIn('from "./app.js"', html)
        self.assertNotIn("<script src=", html)
        self.assertIn('id="source-badge"', html)
        self.assertIn('id="info-reasons"', html)

    def test_app_avoids_html_string_rendering(self):
        app = (self.repo / "web" / "app.js").read_text(encoding="utf-8")
        self.assertNotIn("innerHTML", app)
        self.assertIn("renderTires", app)
        self.assertIn("thresholdDirty", app)

    def test_wizard_ui_uses_receiver_driven_detect(self):
        html = (self.repo / "web" / "index.html").read_text(encoding="utf-8")
        app = (self.repo / "web" / "app.js").read_text(encoding="utf-8")
        self.assertNotIn("wizard.simulate", app)
        self.assertNotIn("btn-sim-step", html + app)
        self.assertIn('"wizard.request_detect"', app)
        self.assertIn('"wizard.confirm"', app)
        self.assertIn('"wizard.skip"', app)
        self.assertIn("detect_supported", app)
        self.assertIn("wizard_candidate", app)
        self.assertRegex(html, r'id="btn-detect"[^>]*display:none')
        self.assertRegex(html, r'id="btn-wiz-confirm"[^>]*disabled')

    def test_daemon_wizard_payload_reports_detect_support(self):
        daemon = load_daemon()
        daemon.config_data = copy.deepcopy(daemon.DEFAULT_CONFIG)
        sent = []
        daemon.tx_characteristic = object()
        # Telemetry is built only while a phone is subscribed (Stage 4).
        sender = NotificationSender(lambda chunk: None, chunk_delay=0, subscribed=True)
        self.addCleanup(sender.close)
        daemon.notification_sender = sender
        with mock.patch.object(daemon, "send_payload", side_effect=lambda payload, telemetry: sent.append(payload)), \
             mock.patch.object(daemon, "persist_config", return_value=True):
            daemon.configure_receiver("simulated")
            self.addCleanup(daemon.receiver.stop)
            # The BLE path: the response is queued, then telemetry follows it.
            line = encode_message({
                "v": PROTOCOL_VERSION,
                "id": "w1",
                "command": "profile.wizard_start",
                "payload": {"id": "moto_dirt"},
            })
            daemon.handle_protocol_frame(line, daemon.CommandFramer())
        wizard_payloads = [payload for payload in sent if payload.get("state") == "WIZARD"]
        self.assertTrue(wizard_payloads)
        self.assertTrue(wizard_payloads[-1]["detect_supported"])
        self.assertEqual(wizard_payloads[-1]["wizard_policy"], "first_unassigned")

    def test_offroad_mode_rejected_for_disabled_profile(self):
        daemon = load_daemon()
        daemon.config_data = copy.deepcopy(daemon.DEFAULT_CONFIG)
        daemon.config_data["active_profile"] = "subaru_sedan"
        daemon.receiver_source = "none"
        daemon.tires = {}
        with mock.patch.object(daemon, "persist_config", return_value=True), \
             mock.patch.object(daemon, "broadcast_telemetry"):
            response = daemon.execute_command("mode.toggle", {}, "mode-1")
        self.assertFalse(response["ok"])
        self.assertEqual(response["error"]["code"], "OFFROAD_DISABLED")
        self.assertEqual(daemon.SYSTEM_MODE, "HIGHWAY")

    @property
    def repo(self):
        from pathlib import Path
        return Path(__file__).resolve().parents[2]


if __name__ == "__main__":
    unittest.main()
