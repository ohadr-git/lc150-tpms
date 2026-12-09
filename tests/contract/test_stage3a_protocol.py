"""Stage 3A protocol framing, envelope and idempotency tests."""

import json
import unittest

from daemon.tpms_protocol import (
    PROTOCOL_VERSION,
    CommandFramer,
    IdempotencyCache,
    ProtocolError,
    decode_command,
    encode_message,
    parse_legacy_command,
)

V = PROTOCOL_VERSION


def command_line(**fields):
    return json.dumps(fields, separators=(",", ":")).encode("utf-8")


class ProtocolTests(unittest.TestCase):
    def test_encode_decode_round_trip(self):
        line = encode_message({"v": V, "id": "c-1", "command": "ping", "payload": {}})
        self.assertTrue(line.endswith(b"\n"))
        command = decode_command(line.strip())
        self.assertEqual(command.id, "c-1")
        self.assertEqual(command.command, "ping")
        self.assertEqual(command.payload, {})

    def test_framer_handles_fragmentation_and_coalescing(self):
        framer = CommandFramer()
        first = encode_message({"v": V, "id": "a", "command": "ping", "payload": {}})
        second = encode_message({"v": V, "id": "b", "command": "ping", "payload": {}})
        self.assertEqual(framer.feed(first[:5]), [])
        messages = framer.feed(first[5:] + second)
        self.assertEqual([decode_command(line).id for line in messages], ["a", "b"])

    def test_framer_reassembles_twenty_byte_writes(self):
        framer = CommandFramer()
        line = encode_message({
            "v": 1,
            "id": "chunked",
            "command": "profile.create",
            "payload": {"id": "chunked", "name": "x" * 600},
        })
        messages = []
        for offset in range(0, len(line), 20):
            messages.extend(framer.feed(line[offset:offset + 20]))
        self.assertEqual(messages, [line.strip()])

    def test_framer_rejects_oversize_message(self):
        framer = CommandFramer(max_bytes=8)
        self.assertEqual(framer.feed(b'{"v":1,"id":"x"}'), [])
        errors = framer.pop_errors()
        self.assertEqual([error.code for error in errors], ["MESSAGE_TOO_LARGE"])
        self.assertEqual(bytes(framer.buffer), b"")
        self.assertEqual(framer.pop_errors(), [])

    def test_framer_skips_rest_of_oversize_line_then_resumes(self):
        framer = CommandFramer(max_bytes=8)
        self.assertEqual(framer.feed(b"0123456789"), [])
        self.assertEqual(framer.feed(b"tail\nok\n"), [b"ok"])
        self.assertEqual([error.code for error in framer.pop_errors()], ["MESSAGE_TOO_LARGE"])

    def test_framer_keeps_commands_around_an_oversize_line(self):
        framer = CommandFramer(max_bytes=8)
        self.assertEqual(framer.feed(b"a\n0123456789\nb\n"), [b"a", b"b"])
        self.assertEqual([error.code for error in framer.pop_errors()], ["MESSAGE_TOO_LARGE"])

    def test_command_validation(self):
        with self.assertRaises(ProtocolError):
            decode_command(command_line(v=V + 1, id="x", command="ping", payload={}))
        with self.assertRaises(ProtocolError):
            decode_command(command_line(v=V, id="", command="ping", payload={}))
        with self.assertRaises(ProtocolError):
            decode_command(command_line(v=V, id="x", command="PING", payload={}))
        with self.assertRaises(ProtocolError):
            decode_command(command_line(v=V, id="x", command="ping", payload=[]))

    def test_duplicate_keys_are_rejected(self):
        with self.assertRaises(ProtocolError):
            decode_command(b'{"v":1,"v":1,"id":"x","command":"ping","payload":{}}')

    def test_idempotency_returns_same_response(self):
        clock = [100.0]
        cache = IdempotencyCache(ttl_seconds=10, clock=lambda: clock[0])
        fingerprint = IdempotencyCache.fingerprint("ping", {})
        response = {"v": 1, "id": "c", "ok": True}
        self.assertIsNone(cache.get("c", fingerprint))
        cache.put("c", fingerprint, response)
        self.assertEqual(cache.get("c", fingerprint), response)
        self.assertEqual(cache.get("c", "different"), "conflict")
        clock[0] += 11
        self.assertIsNone(cache.get("c", fingerprint))

    def test_idempotency_evicts_oldest(self):
        cache = IdempotencyCache(max_entries=1)
        first = IdempotencyCache.fingerprint("ping", {})
        second = IdempotencyCache.fingerprint("mode.toggle", {})
        cache.put("first", first, {"ok": True})
        cache.put("second", second, {"ok": True})
        self.assertIsNone(cache.get("first", first))
        self.assertIsNotNone(cache.get("second", second))

    def test_legacy_translation(self):
        self.assertEqual(parse_legacy_command("PING"), ("ping", {}))
        self.assertEqual(
            parse_legacy_command("PROFILE:SELECT:prado_150"),
            ("profile.select", {"id": "prado_150"}),
        )
        command, payload = parse_legacy_command('PROFILE:THRESHOLDS:{"id":"prado_150","thresholds":{}}')
        self.assertEqual(command, "profile.thresholds")
        self.assertEqual(payload["id"], "prado_150")
        with self.assertRaises(ProtocolError):
            parse_legacy_command("UNKNOWN")


if __name__ == "__main__":
    unittest.main()
