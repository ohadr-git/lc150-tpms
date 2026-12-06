"""Stage 3A daemon command, rollback and idempotency integration tests."""

import copy
import unittest
from unittest import mock

from daemon.tpms_protocol import IdempotencyCache, encode_message
from tests.daemon_loader import load_daemon


class Stage3ACommandTests(unittest.TestCase):
    def setUp(self):
        self.daemon = load_daemon()
        self.daemon.config_data = copy.deepcopy(self.daemon.DEFAULT_CONFIG)
        self.daemon.config_revision = 7
        self.daemon.config_status = "ok"
        self.daemon.APP_STATE = "MONITOR"
        self.daemon.SYSTEM_MODE = "HIGHWAY"
        self.daemon.tx_characteristic = None
        self.daemon.notification_sender = None
        self.daemon.idempotency_cache = IdempotencyCache()
        self.persist = mock.patch.object(self.daemon, "persist_config", return_value=True).start()
        self.broadcast = mock.patch.object(self.daemon, "broadcast_telemetry").start()
        self.addCleanup(mock.patch.stopall)

    def test_profile_select(self):
        response = self.daemon.execute_command("profile.select", {"id": "subaru_sedan"}, "c1")
        self.assertTrue(response["ok"])
        self.assertEqual(self.daemon.config_data["active_profile"], "subaru_sedan")
        self.persist.assert_called_once_with()

    def test_profile_create_and_duplicate(self):
        payload = copy.deepcopy(self.daemon.DEFAULT_CONFIG["profiles"]["prado_150"])
        payload["id"] = "test_5w"
        payload["name"] = "Test Vehicle"
        response = self.daemon.execute_command("profile.create", payload, "create-1")
        self.assertTrue(response["ok"])
        self.assertIn("test_5w", self.daemon.config_data["profiles"])
        duplicate = self.daemon.execute_command("profile.create", payload, "create-2")
        self.assertFalse(duplicate["ok"])
        self.assertEqual(duplicate["error"]["code"], "PROFILE_EXISTS")

    def test_invalid_thresholds_leave_config_unchanged(self):
        before = copy.deepcopy(self.daemon.config_data)
        response = self.daemon.execute_command(
            "profile.thresholds",
            {"id": "prado_150", "thresholds": {"highway_low_psi": 34.0}},
            "bad-thresholds",
        )
        self.assertFalse(response["ok"])
        self.assertEqual(response["error"]["code"], "INVALID_PAYLOAD")
        self.assertEqual(self.daemon.config_data, before)
        self.persist.assert_not_called()

    def test_invalid_rotation_is_rejected(self):
        before = copy.deepcopy(self.daemon.config_data)
        response = self.daemon.execute_command(
            "profile.rotate",
            {"id": "subaru_sedan", "swap_map": {"FL": "SP"}},
            "bad-rotation",
        )
        self.assertFalse(response["ok"])
        self.assertEqual(self.daemon.config_data, before)

    def test_invalid_manual_bind_is_rejected(self):
        response = self.daemon.execute_command(
            "profile.bind",
            {"id": "prado_150", "wheel": "FL", "sensor_id": "XYZ"},
            "bad-bind",
        )
        self.assertFalse(response["ok"])
        self.assertEqual(response["error"]["code"], "INVALID_PAYLOAD")

    def test_save_failure_rolls_back(self):
        self.persist.return_value = False
        response = self.daemon.execute_command("profile.select", {"id": "subaru_sedan"}, "save-fail")
        self.assertFalse(response["ok"])
        self.assertEqual(response["error"]["code"], "SAVE_FAILED")
        self.assertEqual(self.daemon.config_data["active_profile"], "prado_150")

    def test_protocol_frame_reassembly_and_idempotency(self):
        frame = encode_message({"v": 1, "id": "same-id", "command": "ping", "payload": {}})
        framer = self.daemon.CommandFramer()
        with mock.patch.object(self.daemon, "send_payload") as send:
            with mock.patch.object(self.daemon, "execute_command", wraps=self.daemon.execute_command) as execute:
                self.daemon.handle_protocol_frame(frame[:4], framer)
                self.assertEqual(send.call_count, 0)
                self.daemon.handle_protocol_frame(frame[4:], framer)
                self.assertEqual(send.call_count, 1)
                self.daemon.handle_protocol_frame(frame, framer)
                self.assertEqual(send.call_count, 2)
                self.assertEqual(execute.call_count, 1)
                self.assertTrue(send.call_args_list[0].args[0]["ok"])

    def test_protocol_id_conflict(self):
        first = encode_message({"v": 1, "id": "same", "command": "ping", "payload": {}})
        second = encode_message({"v": 1, "id": "same", "command": "mode.toggle", "payload": {}})
        framer = self.daemon.CommandFramer()
        with mock.patch.object(self.daemon, "send_payload") as send:
            self.daemon.handle_protocol_frame(first, framer)
            self.daemon.handle_protocol_frame(second, framer)
        response = send.call_args_list[-1].args[0]
        self.assertFalse(response["ok"])
        self.assertEqual(response["error"]["code"], "ID_CONFLICT")

    def test_invalid_protocol_frame_returns_error(self):
        framer = self.daemon.CommandFramer()
        with mock.patch.object(self.daemon, "send_payload") as send:
            self.daemon.handle_protocol_frame(b"not-json\n", framer)
        response = send.call_args.args[0]
        self.assertFalse(response["ok"])
        self.assertEqual(response["error"]["code"], "INVALID_JSON")


if __name__ == "__main__":
    unittest.main()
