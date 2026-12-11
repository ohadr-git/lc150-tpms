"""Versioned line-delimited JSON protocol for the LC150 TPMS daemon."""

import hashlib
import json
import re
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass

# Carried in "v" on every command, response and telemetry message. Must equal
# PROTOCOL_VERSION in web/protocol.js; a contract test compares them.
PROTOCOL_VERSION = 2
# Longest command line accepted from a phone. web/protocol.js refuses to send a
# longer one (MAX_COMMAND_BYTES there; a contract test compares them).
MAX_COMMAND_BYTES = 4096
# Longest message the daemon sends. The web notification framer drops longer
# lines (MAX_NOTIFICATION_BYTES in web/protocol.js). The config caps in
# tpms_config keep every message below it; a contract test builds the largest
# allowed config and checks every message kind against this value.
MAX_NOTIFICATION_BYTES = 8192
# Longest error text sent to a phone, in characters. Config validation errors
# for a large config are long; cutting them keeps a response under
# MAX_NOTIFICATION_BYTES.
MAX_ERROR_MESSAGE_CHARS = 120
COMMAND_ID_PATTERN = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")
COMMAND_NAME_PATTERN = re.compile(r"^[a-z][a-z0-9_.-]{0,63}$")
READ_ONLY_COMMANDS = frozenset({
    "ping",
    "hello",
    "profile.list",
    "profile.get",
    "radio_lab.status",
    "radio_lab.recent",
})


def is_read_only_command(command):
    return command in READ_ONLY_COMMANDS


class ProtocolError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class CommandEnvelope:
    id: str
    command: str
    payload: dict


def _reject_constant(value):
    raise ValueError(f"non-finite JSON number: {value}")


def _no_duplicate_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def encode_message(message):
    return (json.dumps(message, ensure_ascii=False, allow_nan=False, separators=(",", ":")) + "\n").encode("utf-8")


def encode_notification(message):
    """Encode a message for the phone, refusing one the client would drop."""
    data = encode_message(message)
    if len(data) > MAX_NOTIFICATION_BYTES:
        raise ProtocolError(
            "MESSAGE_TOO_LARGE",
            f"notification of {len(data)} bytes exceeds {MAX_NOTIFICATION_BYTES}",
        )
    return data


def bounded_text(text, limit=MAX_ERROR_MESSAGE_CHARS):
    """Cut error text sent to a phone to at most limit characters."""
    text = str(text)
    if len(text) <= limit:
        return text
    return text[: limit - 1] + "…"


def decode_json_line(line):
    try:
        text = line.decode("utf-8")
        return json.loads(text, object_pairs_hook=_no_duplicate_keys, parse_constant=_reject_constant)
    except (UnicodeDecodeError, ValueError) as error:
        raise ProtocolError("INVALID_JSON", f"invalid JSON message: {error}") from error


def decode_command(line):
    message = decode_json_line(line)
    if not isinstance(message, dict):
        raise ProtocolError("INVALID_ENVELOPE", "command must be a JSON object")
    if message.get("v") != PROTOCOL_VERSION:
        raise ProtocolError("UNSUPPORTED_VERSION", "unsupported protocol version")
    command_id = message.get("id")
    if not isinstance(command_id, str) or not COMMAND_ID_PATTERN.fullmatch(command_id):
        raise ProtocolError("INVALID_COMMAND_ID", "command id is missing or invalid")
    command = message.get("command")
    if not isinstance(command, str) or not COMMAND_NAME_PATTERN.fullmatch(command):
        raise ProtocolError("INVALID_COMMAND", "command name is missing or invalid")
    payload = message.get("payload", {})
    if not isinstance(payload, dict):
        raise ProtocolError("INVALID_PAYLOAD", "payload must be an object")
    return CommandEnvelope(command_id, command, payload)


def success_response(command_id, result, config_revision, config_status):
    return {
        "v": PROTOCOL_VERSION,
        "id": command_id,
        "ok": True,
        "result": result,
        "config_revision": config_revision,
        "config_status": config_status,
    }


def error_response(command_id, code, message, config_revision, config_status):
    return {
        "v": PROTOCOL_VERSION,
        "id": command_id,
        "ok": False,
        "error": {"code": code, "message": bounded_text(message)},
        "config_revision": config_revision,
        "config_status": config_status,
    }


class CommandFramer:
    """Reassemble newline-delimited commands from arbitrary write boundaries.

    An oversize line is skipped up to its terminating newline and reported
    through pop_errors(); lines before and after it are still returned, so one
    bad line never discards other commands in the same write.
    """

    def __init__(self, max_bytes=MAX_COMMAND_BYTES):
        self.max_bytes = max_bytes
        self.buffer = bytearray()
        self._discarding = False
        self._errors = []

    def feed(self, data):
        if not isinstance(data, (bytes, bytearray)):
            raise ProtocolError("INVALID_FRAME", "frame must be bytes")
        self.buffer.extend(data)
        messages = []
        while True:
            newline = self.buffer.find(b"\n")
            if newline < 0:
                break
            line = bytes(self.buffer[:newline])
            del self.buffer[: newline + 1]
            if self._discarding:
                # Tail of a line already reported as oversize.
                self._discarding = False
                continue
            if len(line) > self.max_bytes:
                self._errors.append(ProtocolError("MESSAGE_TOO_LARGE", "command exceeds size limit"))
                continue
            if line.strip():
                messages.append(line)
        if len(self.buffer) > self.max_bytes:
            if not self._discarding:
                self._errors.append(ProtocolError("MESSAGE_TOO_LARGE", "command exceeds size limit"))
                self._discarding = True
            self.buffer.clear()
        return messages

    def pop_errors(self):
        """Return and clear the framing errors found since the last call."""
        errors, self._errors = self._errors, []
        return errors


class IdempotencyCache:
    def __init__(self, max_entries=128, ttl_seconds=300, clock=time.monotonic):
        self.max_entries = max_entries
        self.ttl_seconds = ttl_seconds
        self.clock = clock
        self._entries = OrderedDict()
        self._lock = threading.Lock()

    @staticmethod
    def fingerprint(command, payload):
        encoded = json.dumps(
            {"command": command, "payload": payload},
            sort_keys=True,
            ensure_ascii=False,
            allow_nan=False,
            separators=(",", ":"),
        ).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest()

    def get(self, command_id, fingerprint, client_id=None):
        key = (client_id, command_id)
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                return None
            stored_fingerprint, response, created = entry
            if self.clock() - created > self.ttl_seconds:
                del self._entries[key]
                return None
            if stored_fingerprint != fingerprint:
                return "conflict"
            self._entries.move_to_end(key)
            return response

    def put(self, command_id, fingerprint, response, client_id=None):
        key = (client_id, command_id)
        with self._lock:
            self._entries[key] = (fingerprint, response, self.clock())
            self._entries.move_to_end(key)
            while len(self._entries) > self.max_entries:
                self._entries.popitem(last=False)


def parse_legacy_command(command):
    """Translate the baseline test/legacy command shape into protocol commands."""
    if command == "PING":
        return "ping", {}
    prefixes = {
        "PROFILE:SELECT:": "profile.select",
        "PROFILE:DELETE:": "profile.delete",
        "PROFILE:WIZARD:START:": "profile.wizard_start",
    }
    for prefix, name in prefixes.items():
        if command.startswith(prefix):
            return name, {"id": command[len(prefix):]}
    json_prefixes = {
        "PROFILE:CREATE:": "profile.create",
        "PROFILE:THRESHOLDS:": "profile.thresholds",
        "PROFILE:TIRES:ROTATE:": "profile.rotate",
        "PROFILE:SENSOR:MANUAL_BIND:": "profile.bind",
    }
    for prefix, name in json_prefixes.items():
        if command.startswith(prefix):
            try:
                payload = json.loads(command[len(prefix):])
            except ValueError as error:
                raise ProtocolError("INVALID_PAYLOAD", f"invalid legacy payload: {error}") from error
            if not isinstance(payload, dict):
                raise ProtocolError("INVALID_PAYLOAD", "legacy payload must be an object")
            return name, payload
    if command == "WIZARD:CANCEL":
        return "wizard.cancel", {}
    raise ProtocolError("UNKNOWN_COMMAND", f"unknown command: {command[:40]}")
