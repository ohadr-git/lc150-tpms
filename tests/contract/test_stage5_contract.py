"""The daemon and the web client tested against each other.

Every message here is built by the daemon's own code (telemetry builder,
command handling, response and error builders, the send path) and parsed by
the web client's own code (protocol.js framer and validation, BleClient
routing) through tests/js/contract-check.mjs. Nothing on either side is a
hand-written copy of the other. The bytes go to the client in
NOTIFICATION_CHUNK_BYTES pieces, as BLE delivers them.
"""

import base64
import copy
import json
import math
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from daemon import tpms_config, tpms_protocol, tpms_state, tpms_tuning
from tests.daemon_loader import load_daemon

REPO = Path(__file__).resolve().parents[2]
BRIDGE = REPO / "tests" / "js" / "contract-check.mjs"

# Web Bluetooth rejects a characteristic write longer than 512 bytes
# (WriteCharacteristicValue in the Web Bluetooth specification).
WEB_BLUETOOTH_MAX_WRITE_BYTES = 512

# The worst-case reply wait may use at most this share of a client timeout.
# NOTIFICATION_CHUNK_DELAY_SEC is the only time counted below; the D-Bus call
# per chunk and radio scheduling add an amount this test cannot measure, so
# the rest of the timeout is kept for them.
TIMEOUT_SHARE = 0.75


class CapturingSender:
    """Stands in for NotificationSender: subscribed, and keeps every message."""

    subscribed = True

    def __init__(self):
        self.messages = []

    def enqueue(self, data, telemetry=False):
        self.messages.append(bytes(data))
        return True


def node():
    path = shutil.which("node")
    if path is None:
        raise AssertionError("node is required for the daemon/web contract tests")
    return path


def run_bridge(*args):
    result = subprocess.run(
        [node(), str(BRIDGE), *map(str, args)],
        cwd=REPO, text=True, capture_output=True, timeout=60, check=False,
    )
    if result.returncode != 0:
        raise AssertionError(f"contract bridge failed: {result.stderr.strip()}")
    return json.loads(result.stdout)


def largest_allowed_config(daemon, tpms_config):
    """A config at every cap: profile count, id and name length, 4-byte characters."""
    base = copy.deepcopy(daemon.DEFAULT_CONFIG)
    template = next(p for p in base["profiles"].values() if p["layout"] == "5W")
    thresholds = {
        "target_psi": 35 + 1 / 3,
        "highway_check_psi": 31 + 1 / 3,
        "highway_low_psi": 28 + 1 / 3,
        "offroad_enabled": True,
        "offroad_target_psi": 18 + 1 / 3,
        "offroad_enter_psi": 24 + 1 / 3,
        "offroad_exit_psi": 29 + 1 / 3,
        "trail_min_safe_psi": 12 + 1 / 3,
        "trail_max_delta": 5 + 1 / 3,
        "temp_warn_c": 75 + 1 / 3,
    }
    profiles = {}
    for index in range(tpms_config.MAX_PROFILES):
        profile_id = (f"p{index:02d}" + "x" * 64)[:64]
        profile = copy.deepcopy(template)
        profile["name"] = "🚙" * tpms_config.MAX_PROFILE_NAME_CHARS
        profile["asset"] = ("a" * 64)[:64]
        profile["sensors"] = {f"{index:02X}{w:06X}": wheel for w, wheel in enumerate(profile["wheels"])}
        profile["thresholds"] = dict(thresholds)
        profiles[profile_id] = profile
    base["profiles"] = profiles
    base["active_profile"] = next(iter(profiles))
    return tpms_config.validate_config(base)


class DaemonWebContractTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = Path(tempfile.mkdtemp(prefix="lc150-contract-"))
        self.addCleanup(shutil.rmtree, self.temp_dir, True)
        self.daemon = load_daemon()
        self.config_module = tpms_config
        self.protocol_module = tpms_protocol
        self.tuning = tpms_tuning
        d = self.daemon
        d.config_data = copy.deepcopy(d.DEFAULT_CONFIG)
        d.config_status = "ok"
        d.config_revision = 0
        d.APP_STATE = "MONITOR"
        d.SYSTEM_MODE = "HIGHWAY"
        d.wizard = None
        d.wizard_error = None
        d.receiver = None
        d.receiver_source = "none"
        d.receiver_status = "not_configured"
        d.persist_config = lambda: True
        d.tx_characteristic = object()
        self.sender = CapturingSender()
        d.notification_sender = self.sender
        d.idempotency_cache = d.IdempotencyCache()
        d.reset_readings()

    def send_command(self, command_id, command, payload=None):
        line = self.protocol_module.encode_message({
            "v": self.protocol_module.PROTOCOL_VERSION,
            "id": command_id,
            "command": command,
            "payload": payload or {},
        })
        self.daemon.handle_protocol_frame(line, self.daemon.CommandFramer())

    def stream(self):
        path = self.temp_dir / "stream.bin"
        path.write_bytes(b"".join(self.sender.messages))
        return run_bridge("stream", path, self.tuning.NOTIFICATION_CHUNK_BYTES)

    def exercise_every_message_kind(self):
        """Telemetry in both states, success and error responses, the profile reads."""
        d = self.daemon
        first_profile = next(iter(d.config_data["profiles"]))
        d.broadcast_telemetry()
        self.send_command("c-ping", "ping")
        self.send_command("c-hello", "hello")
        self.send_command("c-list", "profile.list")
        self.send_command("c-get", "profile.get", {"id": first_profile})
        self.send_command("c-missing", "profile.get", {"id": "no_such_profile"})
        self.send_command("c-wizard", "profile.wizard_start", {"id": first_profile})
        self.send_command("c-cancel", "wizard.cancel")

    def test_web_constants_match_the_daemon(self):
        web = run_bridge("constants")
        self.assertEqual(web["PROTOCOL_VERSION"], self.protocol_module.PROTOCOL_VERSION)
        self.assertEqual(web["MAX_COMMAND_BYTES"], self.protocol_module.MAX_COMMAND_BYTES)
        self.assertEqual(web["MAX_NOTIFICATION_BYTES"], self.protocol_module.MAX_NOTIFICATION_BYTES)
        self.assertEqual(web["UART_SVC"], self.daemon.UART_SVC_UUID)
        self.assertEqual(web["UART_RX"], self.daemon.UART_RX_UUID)
        self.assertEqual(web["UART_TX"], self.daemon.UART_TX_UUID)
        self.assertEqual(web["MAX_WRITE_BYTES"], WEB_BLUETOOTH_MAX_WRITE_BYTES)

    def test_hello_reports_the_daemon_telemetry_interval(self):
        self.send_command("c-hello", "hello")
        result = self.stream()
        hello = next(r for r in result["responses"] if r["id"] == "c-hello")
        self.assertEqual(
            hello["result"]["telemetry_interval_ms"],
            int(self.tuning.TELEMETRY_INTERVAL_SEC * 1000),
        )

    def test_telemetry_carries_save_status_and_wizard_error_sequence(self):
        d = self.daemon
        first_profile = next(iter(d.config_data["profiles"]))
        d.broadcast_telemetry()
        self.send_command("c-wizard", "profile.wizard_start", {"id": first_profile})
        result = self.stream()
        states = {message["state"]: message for message in result["telemetry_messages"]}
        for state in ("MONITOR", "WIZARD"):
            self.assertIn("config_save_status", states[state], state)
            self.assertIn("wizard_error_seq", states[state], state)

    def test_replayed_battery_reaches_the_web_client(self):
        d = self.daemon
        active = d.config_data["profiles"][d.config_data["active_profile"]]
        sensor_id = next(iter(active["sensors"]))
        fixture = self.temp_dir / "battery.jsonl"
        fixture.write_text(json.dumps({
            "offset": 0.0, "sensor_id": sensor_id, "psi": 35.0, "battery": "LOW",
        }) + "\n", encoding="utf-8")
        d.configure_receiver("replay", replay_file=fixture)
        self.addCleanup(d.receiver.stop)
        d.receiver.run_due(d.on_receiver_reading, elapsed=0.0)
        result = self.stream()
        wheel = active["sensors"][sensor_id]
        self.assertEqual(result["errors"], [])
        self.assertEqual(result["telemetry_messages"][-1]["tires"][wheel]["battery"], "LOW")

    def test_long_command_is_split_into_web_writes_and_reassembled(self):
        d = self.daemon
        payload = copy.deepcopy(d.DEFAULT_CONFIG["profiles"]["prado_150"])
        payload["id"] = "long_create"
        payload["name"] = "🚙" * self.config_module.MAX_PROFILE_NAME_CHARS
        request = self.temp_dir / "command.json"
        request.write_text(json.dumps({"command": "profile.create", "payload": payload}), encoding="utf-8")
        writes = [base64.b64decode(item) for item in run_bridge("write-chunks", request)["writes"]]
        self.assertGreater(len(writes), 1, [len(w) for w in writes])
        for write in writes:
            self.assertLessEqual(len(write), WEB_BLUETOOTH_MAX_WRITE_BYTES)
        framer = self.protocol_module.CommandFramer()
        lines = []
        for write in writes:
            lines.extend(framer.feed(write))
        self.assertEqual(framer.pop_errors(), [])
        self.assertEqual(len(lines), 1)
        envelope = self.protocol_module.decode_command(lines[0])
        self.assertEqual(envelope.command, "profile.create")
        self.assertEqual(envelope.payload, payload)

    def test_every_daemon_message_is_accepted_by_the_web_client(self):
        self.exercise_every_message_kind()
        result = self.stream()
        self.assertEqual(result["errors"], [])
        self.assertIn("MONITOR", result["telemetry"])
        self.assertIn("WIZARD", result["telemetry"])
        by_id = {response["id"]: response for response in result["responses"]}
        for command_id in ("c-ping", "c-hello", "c-list", "c-get", "c-wizard", "c-cancel"):
            self.assertTrue(by_id[command_id]["ok"], command_id)
        self.assertEqual(by_id["c-missing"]["code"], "PROFILE_NOT_FOUND")

    def test_periodic_telemetry_does_not_list_profiles(self):
        self.daemon.broadcast_telemetry()
        message = json.loads(self.sender.messages[-1])
        self.assertEqual(message["state"], "MONITOR")
        self.assertNotIn("profiles", message)
        self.assertEqual(message["v"], self.protocol_module.PROTOCOL_VERSION)

    def test_largest_allowed_config_fits_the_notification_limit(self):
        d = self.daemon
        d.config_data = largest_allowed_config(d, self.config_module)
        d.reset_readings()
        self.fill_worst_case_state()
        self.exercise_every_message_kind()
        too_long = "😀" * (3 * self.protocol_module.MAX_ERROR_MESSAGE_CHARS)
        d.send_payload(d.error_response("c-long", "INVALID_PAYLOAD", too_long, 0, "ok"), telemetry=False)
        limit = self.protocol_module.MAX_NOTIFICATION_BYTES
        sizes = [len(message) for message in self.sender.messages]
        # One telemetry message, then a response and a telemetry message per
        # command, then the long error: nothing may have been refused.
        self.assertEqual(len(sizes), 16, sizes)
        self.assertLessEqual(max(sizes), limit, sizes)
        result = self.stream()
        self.assertEqual(result["errors"], [])

    def fill_worst_case_state(self):
        """Every telemetry field at its longest: readings, reasons and the wizard error."""
        d = self.daemon
        profile = d.config_data["profiles"][d.config_data["active_profile"]]
        for sensor_id in profile["sensors"]:
            tpms_state.apply_reading(
                d.tires, d.config_data, sensor_id, 1 / 3, 99 + 1 / 3, -1 / 3,
                max(tpms_state.BATTERY_STATES, key=len),
                now_wall=0.0, now_mono=0.0,
            )
        d.receiver_source = "simulated"
        d.receiver_status = "fault"
        d.wizard_error = self.protocol_module.bounded_text("😀" * 1000)
        d.wizard_error_seq = 10 ** 9

    def test_configs_over_the_caps_are_rejected(self):
        tpms_config = self.config_module
        config = largest_allowed_config(self.daemon, tpms_config)
        extra = copy.deepcopy(next(iter(config["profiles"].values())))
        too_many = copy.deepcopy(config)
        too_many["profiles"]["one_more"] = extra
        with self.assertRaises(tpms_config.ConfigError):
            tpms_config.validate_config(too_many)
        long_name = copy.deepcopy(config)
        first = next(iter(long_name["profiles"]))
        long_name["profiles"][first]["name"] = "a" * (tpms_config.MAX_PROFILE_NAME_CHARS + 1)
        with self.assertRaises(tpms_config.ConfigError):
            tpms_config.validate_config(long_name)

    def test_daemon_refuses_a_message_the_client_would_drop(self):
        d = self.daemon
        huge = {"v": self.protocol_module.PROTOCOL_VERSION, "state": "MONITOR",
                "padding": "x" * self.protocol_module.MAX_NOTIFICATION_BYTES}
        with self.assertLogs(level="ERROR") as logs:
            d.send_payload(huge, telemetry=True)
        self.assertEqual(self.sender.messages, [])
        self.assertIn("exceeds", "\n".join(logs.output))

    def test_worst_reply_wait_fits_the_client_timeouts(self):
        d = self.daemon
        d.config_data = largest_allowed_config(d, self.config_module)
        d.reset_readings()
        self.fill_worst_case_state()
        d.broadcast_telemetry()
        monitor = max(len(m) for m in self.sender.messages)
        self.sender.messages.clear()
        self.exercise_every_message_kind()
        responses = [m for m in self.sender.messages if b'"ok":' in m]
        hello = max(len(m) for m in responses if b'"id":"c-hello"' in m)
        largest_response = max(len(m) for m in responses)

        def airtime(size):
            chunks = math.ceil(size / self.tuning.NOTIFICATION_CHUNK_BYTES)
            return chunks * self.tuning.NOTIFICATION_CHUNK_DELAY_SEC

        web = run_bridge("constants")
        # A reply can wait behind at most one telemetry message already being
        # written: responses go first between messages, and the client sends
        # one command at a time.
        hello_wait = airtime(monitor) + airtime(hello)
        command_wait = airtime(monitor) + airtime(largest_response)
        detail = {
            "monitor_bytes": monitor, "largest_response_bytes": largest_response,
            "hello_wait_s": round(hello_wait, 3), "command_wait_s": round(command_wait, 3),
        }
        self.assertLessEqual(hello_wait, TIMEOUT_SHARE * web["HELLO_TIMEOUT_MS"] / 1000, detail)
        self.assertLessEqual(command_wait, TIMEOUT_SHARE * web["ACK_TIMEOUT_MS"] / 1000, detail)
        # Telemetry alone must leave the link idle part of each interval.
        self.assertLess(airtime(monitor), self.tuning.TELEMETRY_INTERVAL_SEC, detail)


if __name__ == "__main__":
    unittest.main()
