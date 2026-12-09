"""Stage 3A daemon command, rollback and idempotency integration tests."""

import copy
import json
import unittest
from unittest import mock

from daemon.tpms_protocol import PROTOCOL_VERSION, IdempotencyCache, encode_message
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
        frame = encode_message({"v": PROTOCOL_VERSION, "id": "same-id", "command": "mode.toggle", "payload": {}})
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
        first = encode_message({
            "v": PROTOCOL_VERSION,
            "id": "same",
            "command": "profile.select",
            "payload": {"id": "subaru_sedan"},
        })
        second = encode_message({"v": PROTOCOL_VERSION, "id": "same", "command": "mode.toggle", "payload": {}})
        framer = self.daemon.CommandFramer()
        with mock.patch.object(self.daemon, "send_payload") as send:
            self.daemon.handle_protocol_frame(first, framer)
            self.daemon.handle_protocol_frame(second, framer)
        response = send.call_args_list[-1].args[0]
        self.assertFalse(response["ok"])
        self.assertEqual(response["error"]["code"], "ID_CONFLICT")

    def test_read_only_commands_are_not_cached(self):
        frame = encode_message({"v": PROTOCOL_VERSION, "id": "ping-id", "command": "ping", "payload": {}})
        framer = self.daemon.CommandFramer()
        with mock.patch.object(self.daemon, "send_payload"), mock.patch.object(
            self.daemon, "execute_command", wraps=self.daemon.execute_command
        ) as execute:
            self.daemon.handle_protocol_frame(frame, framer)
            self.daemon.handle_protocol_frame(frame, framer)
        self.assertEqual(execute.call_count, 2)

    def test_idempotency_is_scoped_to_connection(self):
        frame = encode_message({
            "v": PROTOCOL_VERSION,
            "id": "shared-id",
            "command": "profile.select",
            "payload": {"id": "subaru_sedan"},
        })
        first_framer = self.daemon.CommandFramer()
        second_framer = self.daemon.CommandFramer()
        with mock.patch.object(self.daemon, "send_payload"), mock.patch.object(
            self.daemon, "execute_command", wraps=self.daemon.execute_command
        ) as execute:
            self.daemon.handle_protocol_frame(frame, first_framer)
            self.daemon.handle_protocol_frame(frame, second_framer)
            self.daemon.handle_protocol_frame(frame, first_framer)
        self.assertEqual(execute.call_count, 2)

    def test_save_failure_restores_runtime_side_effects(self):
        self.persist.return_value = False
        self.daemon.tires = {"sentinel": {"psi": 1.0}}
        self.daemon.SYSTEM_MODE = "OFFROAD"
        self.daemon.APP_STATE = "WIZARD"
        before_tires = copy.deepcopy(self.daemon.tires)

        response = self.daemon.execute_command(
            "profile.select", {"id": "subaru_sedan"}, "save-fail-effects"
        )

        self.assertFalse(response["ok"])
        self.assertEqual(response["error"]["code"], "SAVE_FAILED")
        self.assertEqual(self.daemon.config_data["active_profile"], "prado_150")
        self.assertEqual(self.daemon.tires, before_tires)
        self.assertEqual(self.daemon.SYSTEM_MODE, "OFFROAD")
        self.assertEqual(self.daemon.APP_STATE, "WIZARD")

    def test_response_is_queued_before_telemetry(self):
        frame = encode_message({"v": PROTOCOL_VERSION, "id": "order", "command": "ping", "payload": {}})
        calls = []
        with mock.patch.object(
            self.daemon,
            "send_payload",
            side_effect=lambda payload, telemetry: calls.append("response"),
        ), mock.patch.object(
            self.daemon,
            "broadcast_telemetry",
            side_effect=lambda: calls.append("telemetry"),
        ):
            self.daemon.handle_protocol_frame(frame, self.daemon.CommandFramer())
        self.assertEqual(calls, ["response", "telemetry"])

    def test_unencodable_payload_does_not_drop_later_commands(self):
        bad = (
            b'{"v":' + str(PROTOCOL_VERSION).encode() + b',"id":"bad","command":"profile.thresholds",'
            b'"payload":{"id":"prado_150","thresholds":{"target_psi":1e400}}}\n'
        )
        good = encode_message({"v": PROTOCOL_VERSION, "id": "good", "command": "ping", "payload": {}})
        with mock.patch.object(self.daemon, "send_payload") as send:
            self.daemon.handle_protocol_frame(bad + good, self.daemon.CommandFramer())
        responses = [call.args[0] for call in send.call_args_list]
        self.assertEqual(len(responses), 2)
        self.assertEqual(responses[0]["id"], "bad")
        self.assertEqual(responses[0]["error"]["code"], "INVALID_PAYLOAD")
        self.assertEqual(responses[1]["id"], "good")
        self.assertTrue(responses[1]["ok"])

    def test_surrogate_payload_does_not_drop_later_commands(self):
        bad = json.dumps({
            "v": PROTOCOL_VERSION,
            "id": "bad",
            "command": "profile.create",
            "payload": {"id": "x", "name": "\ud800"},
        }).encode("ascii") + b"\n"
        good = encode_message({"v": PROTOCOL_VERSION, "id": "good", "command": "ping", "payload": {}})
        with mock.patch.object(self.daemon, "send_payload") as send:
            self.daemon.handle_protocol_frame(bad + good, self.daemon.CommandFramer())
        responses = [call.args[0] for call in send.call_args_list]
        self.assertEqual(len(responses), 2)
        self.assertEqual(responses[0]["error"]["code"], "INVALID_PAYLOAD")
        self.assertEqual(responses[1]["id"], "good")

    def test_per_line_internal_error_does_not_drop_later_commands(self):
        first = encode_message({"v": PROTOCOL_VERSION, "id": "one", "command": "ping", "payload": {}})
        second = encode_message({"v": PROTOCOL_VERSION, "id": "two", "command": "ping", "payload": {}})
        replacement = {"v": PROTOCOL_VERSION, "id": "two", "ok": True, "result": {}}
        with mock.patch.object(
            self.daemon,
            "execute_command",
            side_effect=[RuntimeError("boom"), replacement],
        ), mock.patch.object(self.daemon, "send_payload") as send:
            self.daemon.handle_protocol_frame(first + second, self.daemon.CommandFramer())
        responses = [call.args[0] for call in send.call_args_list]
        self.assertEqual(responses[0]["error"]["code"], "INTERNAL")
        self.assertEqual(responses[1]["id"], "two")

    def test_invalid_protocol_frame_returns_error(self):
        framer = self.daemon.CommandFramer()
        with mock.patch.object(self.daemon, "send_payload") as send:
            self.daemon.handle_protocol_frame(b"not-json\n", framer)
        response = send.call_args.args[0]
        self.assertFalse(response["ok"])
        self.assertEqual(response["error"]["code"], "INVALID_JSON")


if __name__ == "__main__":
    unittest.main()
