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

import dbus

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


class PairableSequence(FakeProperties):
    def __init__(self, reads):
        super().__init__()
        self.reads = list(reads)
        self.read_count = 0

    def Get(self, interface, name):
        if name == "Pairable":
            self.read_count += 1
            if len(self.reads) == 1:
                return self.reads[0]
            return self.reads.pop(0)
        return super().Get(interface, name)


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


class FlakyController(FakeController):
    def __init__(self):
        super().__init__()
        self.fail_next = True

    def open_pairing_window(self, seconds):
        if self.fail_next:
            self.fail_next = False
            raise dbus.exceptions.DBusException("simulated D-Bus failure")
        return super().open_pairing_window(seconds)


class FakeAdvertising:
    def __init__(self):
        self.calls = []

    def set_discoverable(self, seconds):
        self.calls.append(("discoverable", seconds))

    def clear_discoverable(self):
        self.calls.append(("clear",))


class FakeAdManager:
    """Records BlueZ advertising calls and the properties BlueZ would read."""

    def __init__(self, advertisement, fail_unregister=False):
        self.advertisement = advertisement
        self.fail_unregister = fail_unregister
        self.calls = []

    def RegisterAdvertisement(self, path, options, reply_handler, error_handler):
        self.calls.append(("register", path, dict(self.advertisement.GetAll("org.bluez.LEAdvertisement1"))))
        reply_handler()

    def UnregisterAdvertisement(self, path, reply_handler, error_handler):
        self.calls.append(("unregister", path))
        if self.fail_unregister:
            error_handler(Exception("simulated unregister failure"))
        else:
            reply_handler()


class Stage3BSecurityTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = Path(tempfile.mkdtemp(prefix="lc150-stage3b-"))
        self.addCleanup(shutil.rmtree, self.temp_dir, True)

    def advertising_under_test(self, now, fail_unregister=False):
        daemon = load_daemon()
        advertisement = daemon.BleAdvertisement(None, 0, clock=lambda: now[0])
        manager = FakeAdManager(advertisement, fail_unregister=fail_unregister)
        return daemon.AdvertisementController(manager, advertisement), manager

    def test_pairing_window_makes_advertisement_discoverable(self):
        advertising = FakeAdvertising()
        controller = SecurityController(adapter_properties=FakeProperties(), advertising=advertising)
        controller.open_pairing_window(60)
        self.assertEqual(advertising.calls, [("discoverable", 60)])
        controller.close_pairing_window()
        self.assertEqual(advertising.calls, [("discoverable", 60), ("clear",)])

    def test_advertisement_is_not_discoverable_outside_a_window(self):
        now = [100.0]
        controller, manager = self.advertising_under_test(now)
        controller.register()
        properties = manager.calls[0][2]
        self.assertNotIn("Discoverable", properties)
        self.assertNotIn("DiscoverableTimeout", properties)
        self.assertEqual(properties["LocalName"], "LC150-TPMS")

    def test_open_window_reregisters_with_discoverable_and_timeout(self):
        now = [100.0]
        controller, manager = self.advertising_under_test(now)
        controller.register()
        controller.set_discoverable(60)
        self.assertEqual([call[0] for call in manager.calls], ["register", "unregister", "register"])
        properties = manager.calls[-1][2]
        self.assertIs(properties["Discoverable"], True)
        self.assertEqual(properties["DiscoverableTimeout"], 60)

    def test_early_close_reregisters_without_discoverable(self):
        now = [100.0]
        controller, manager = self.advertising_under_test(now)
        controller.register()
        controller.set_discoverable(60)
        now[0] += 10
        controller.clear_discoverable()
        self.assertEqual(
            [call[0] for call in manager.calls],
            ["register", "unregister", "register", "unregister", "register"],
        )
        self.assertNotIn("Discoverable", manager.calls[-1][2])

    def test_close_after_expiry_does_not_reregister(self):
        now = [100.0]
        controller, manager = self.advertising_under_test(now)
        controller.register()
        controller.set_discoverable(60)
        now[0] += 61
        controller.clear_discoverable()
        self.assertEqual([call[0] for call in manager.calls], ["register", "unregister", "register"])

    def test_discoverable_before_registration_only_records_state(self):
        now = [100.0]
        controller, manager = self.advertising_under_test(now)
        controller.set_discoverable(60)
        self.assertEqual(manager.calls, [])
        controller.register()
        self.assertIs(manager.calls[0][2]["Discoverable"], True)

    def test_failed_unregister_still_registers_again(self):
        now = [100.0]
        controller, manager = self.advertising_under_test(now, fail_unregister=True)
        controller.register()
        with self.assertLogs(level="WARNING"):
            controller.set_discoverable(60)
        self.assertEqual([call[0] for call in manager.calls], ["register", "unregister", "register"])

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
        self.assertIn(("org.bluez.Adapter1", "Discoverable", False), adapter.writes)
        self.assertIn(("org.bluez.Adapter1", "DiscoverableTimeout", 0), adapter.writes)

    def test_pairing_window_makes_adapter_discoverable(self):
        adapter = FakeProperties()
        controller = SecurityController(adapter_properties=adapter)
        controller.open_pairing_window(60)
        self.assertIn(("org.bluez.Adapter1", "DiscoverableTimeout", 60), adapter.writes)
        self.assertIn(("org.bluez.Adapter1", "Discoverable", True), adapter.writes)

    def test_close_pairing_window_reads_until_pairable_false(self):
        now = [0.0]

        def advance(seconds):
            now[0] += seconds

        adapter = PairableSequence([True, False])
        controller = SecurityController(
            adapter_properties=adapter,
            sleeper=advance,
            verify_clock=lambda: now[0],
        )
        status = controller.close_pairing_window()
        self.assertIs(status["pairable"], False)
        self.assertIs(status["pairable_stable"], True)
        self.assertGreaterEqual(adapter.read_count, 2)

    def test_pairable_must_stay_false_after_a_late_true_read(self):
        now = [0.0]

        def advance(seconds):
            now[0] += seconds

        adapter = PairableSequence([False, True])
        controller = SecurityController(
            adapter_properties=adapter,
            sleeper=advance,
            verify_clock=lambda: now[0],
        )
        with self.assertLogs(level="ERROR"):
            status = controller.close_pairing_window()
        self.assertIs(status["pairable"], True)
        self.assertIs(status["pairable_stable"], False)
        self.assertGreaterEqual(adapter.read_count, 3)

    def test_pairable_timeout_is_reported(self):
        now = [0.0]

        def advance(seconds):
            now[0] += seconds

        adapter = PairableSequence([True])
        controller = SecurityController(
            adapter_properties=adapter,
            sleeper=advance,
            verify_clock=lambda: now[0],
        )
        with self.assertLogs(level="ERROR") as logs:
            status = controller.close_pairing_window()
        self.assertIs(status["pairable"], True)
        self.assertIn("Pairable is True", "\n".join(logs.output))

    def test_start_fails_closed_when_adapter_stays_pairable(self):
        now = [0.0]

        def advance(seconds):
            now[0] += seconds

        adapter = PairableSequence([True])
        controller = SecurityController(
            adapter_properties=adapter,
            sleeper=advance,
            verify_clock=lambda: now[0],
        )
        with self.assertLogs(level="ERROR"):
            with self.assertRaises(RuntimeError):
                controller.start()

    def test_control_server_survives_dbus_exception(self):
        controller = FlakyController()
        socket_path = self.temp_dir / "control.sock"
        server = LocalControlServer(socket_path, controller)
        server.start()
        self.addCleanup(server.stop)

        def request(text):
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
                client.settimeout(2)
                client.connect(str(socket_path))
                client.sendall((text + "\n").encode("utf-8"))
                return client.recv(4096).decode("utf-8").strip()

        first = request("pair 30")
        second = request("pair 30")
        self.assertTrue(first.startswith("ERR "))
        self.assertTrue(second.startswith("OK "))
        self.assertEqual(controller.calls[-1], ("pair", 30))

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
