"""Stage 3B pairing-window, bond and local-control tests."""

import json
import shutil
import socket
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.daemon_loader import FAKES, load_daemon

if str(FAKES) not in sys.path:
    sys.path.insert(0, str(FAKES))

from daemon.tpms_security import BlueZAgent, LocalControlServer, SecurityController


class FakeProperties:
    def __init__(self, values=None):
        self.values = values or {}
        self.writes = []

    def Set(self, interface, name, value):
        self.values[name] = value
        self.writes.append((interface, name, value))

    def Get(self, interface, name):
        if name not in self.values:
            raise KeyError(name)
        return self.values[name]


class FakeService:
    path = "/org/bluez/service0"

    def get_path(self):
        return self.path


class FakeController:
    def __init__(self):
        self.calls = []
        self.open = False

    def open_pairing_window(self, seconds):
        self.calls.append(("pair", seconds))
        self.open = True
        return {"open": True, "seconds_remaining": seconds}

    def close_pairing_window(self):
        self.calls.append(("close",))
        self.open = False
        return {"open": False, "seconds_remaining": 0}

    def status(self):
        return {"open": self.open, "seconds_remaining": 60 if self.open else 0}


class Stage3BSecurityTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = Path(tempfile.mkdtemp(prefix="lc150-stage3b-"))
        self.addCleanup(shutil.rmtree, self.temp_dir, True)

    def test_pairing_window_is_bounded(self):
        now = [1000.0]
        adapter = FakeProperties()
        controller = SecurityController(adapter_properties=adapter, clock=lambda: now[0])
        status = controller.open_pairing_window(60)
        self.assertTrue(status["open"])
        self.assertEqual(status["seconds_remaining"], 60)
        self.assertIn(("org.bluez.Adapter1", "Pairable", True), adapter.writes)
        now[0] += 61
        self.assertFalse(controller.is_pairing_window_open())
        self.assertFalse(controller.status()["open"])

    def test_pairing_window_rejects_invalid_duration(self):
        controller = SecurityController(adapter_properties=FakeProperties())
        with self.assertRaises(ValueError):
            controller.open_pairing_window(0)
        with self.assertRaises(ValueError):
            controller.open_pairing_window(301)
        with self.assertRaises(ValueError):
            controller.open_pairing_window(True)

    def test_close_pairing_window(self):
        adapter = FakeProperties()
        controller = SecurityController(adapter_properties=adapter)
        controller.open_pairing_window(60)
        controller.close_pairing_window()
        self.assertFalse(controller.status()["open"])
        self.assertIn(("org.bluez.Adapter1", "Pairable", False), adapter.writes)

    def test_authorize_device_requires_paired_and_bonded(self):
        properties = FakeProperties({"Paired": True, "Bonded": True})
        controller = SecurityController(device_lookup=lambda path: properties)
        self.assertTrue(controller.authorize_device("/org/bluez/hci0/dev_test"))
        properties.values["Bonded"] = False
        self.assertFalse(controller.authorize_device("/org/bluez/hci0/dev_test"))
        self.assertFalse(controller.authorize_device(None))

    def test_agent_rejects_confirmation_outside_window(self):
        class Controller:
            def __init__(self, allowed):
                self.allowed = allowed

            def pairing_allowed(self, device):
                return self.allowed

        closed = BlueZAgent(None, "/test/agent", Controller(False))
        with self.assertRaises(Exception):
            closed.RequestConfirmation("/dev", 123456)
        opened = BlueZAgent(None, "/test/agent", Controller(True))
        self.assertIsNone(opened.RequestConfirmation("/dev", 123456))

    def test_local_control_server(self):
        controller = FakeController()
        socket_path = self.temp_dir / "control.sock"
        server = LocalControlServer(socket_path, controller)
        server.start()
        self.addCleanup(server.stop)
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
            client.settimeout(2)
            client.connect(str(socket_path))
            client.sendall(b"pair 30\n")
            response = client.recv(4096).decode("utf-8").strip()
        self.assertTrue(response.startswith("OK "))
        payload = json.loads(response[3:])
        self.assertTrue(payload["open"])
        self.assertEqual(controller.calls[-1], ("pair", 30))
        self.assertEqual(oct(socket_path.stat().st_mode & 0o777), "0o600")

    def test_local_control_rejects_unknown_command(self):
        controller = FakeController()
        server = LocalControlServer(self.temp_dir / "control.sock", controller)
        self.assertEqual(server.handle("unknown"), "ERR expected: pair <5-300> | close | status")

    def test_characteristics_require_encryption(self):
        daemon = load_daemon()
        service = FakeService()
        tx = daemon.UartTxCharacteristic(None, 0, service)
        rx = daemon.UartRxCharacteristic(None, 1, service)
        tx_flags = tx.get_properties()[daemon.GATT_CHRC_IFACE]["Flags"]
        rx_flags = rx.get_properties()[daemon.GATT_CHRC_IFACE]["Flags"]
        self.assertIn("encrypt-notify", tx_flags)
        self.assertIn("encrypt-write", rx_flags)

    def test_write_requires_authorized_device(self):
        daemon = load_daemon()
        daemon.security_controller = None
        service = FakeService()
        rx = daemon.UartRxCharacteristic(None, 1, service)
        with mock.patch.object(daemon, "handle_protocol_frame") as handler:
            rx.WriteValue(b"x\n", {})
            handler.assert_not_called()

        class Allowed:
            def authorize_device(self, device_path):
                return True

        daemon.security_controller = Allowed()
        with mock.patch.object(daemon, "handle_protocol_frame") as handler:
            rx.WriteValue(b"x\n", {"device": "/org/bluez/hci0/dev_test"})
            handler.assert_called_once()


if __name__ == "__main__":
    unittest.main()
