"""Start the real daemon main() against offline fakes.

The D-Bus fakes accept any call, so this catches Python-level startup errors
(missing names, wrong arguments to local functions, import problems). It does
not prove that the BlueZ API is called correctly; the Pi service-health check
covers that.
"""

import os
import shutil
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from tests.daemon_loader import load_daemon


class FakeBlueZ:
    """Bus, managers and main loop that answer registrations like BlueZ would.

    Replies are delivered synchronously. owner_during_loop is passed to the
    name-owner watch while the main loop runs ("" means bluetoothd left).
    """

    def __init__(self, fail_gatt=False, fail_advertisement=False, owner_during_loop=None, removed_during_loop=None):
        self.fail_gatt = fail_gatt
        self.fail_advertisement = fail_advertisement
        self.registered = []
        self.watchers = []
        self.signal_receivers = []
        fake = self

        class Bus:
            def get_object(self, name, path):
                return (name, path)

            def watch_name_owner(self, name, callback):
                fake.watchers.append((name, callback))

            def add_signal_receiver(self, handler, signal_name=None, dbus_interface=None, bus_name=None, **kwargs):
                fake.signal_receivers.append((signal_name, handler))

        class Loop:
            def __init__(self):
                self.ran = False
                self.quit_called = False

            def run(self):
                self.ran = True
                if owner_during_loop is not None:
                    for name, callback in fake.watchers:
                        if name == "org.bluez":
                            callback(owner_during_loop)
                if removed_during_loop is not None:
                    for signal_name, handler in fake.signal_receivers:
                        if signal_name == "InterfacesRemoved":
                            handler(*removed_during_loop)

            def quit(self):
                self.quit_called = True

        self.bus = Bus()
        self.loop = Loop()

    def interface(self, obj, interface_name):
        fake = self

        class Manager:
            def Set(self, *args):
                return None

            def Get(self, interface, name):
                # An idle adapter after the daemon closed the pairing window.
                return False if name == "Pairable" else None

            def RegisterAgent(self, *args):
                return None

            def RequestDefaultAgent(self, *args):
                return None

            def UnregisterAgent(self, *args):
                return None

            def RegisterApplication(self, path, options, reply_handler, error_handler):
                if fake.fail_gatt:
                    error_handler(Exception("simulated GATT failure"))
                else:
                    fake.registered.append("application")
                    reply_handler()

            def RegisterAdvertisement(self, path, options, reply_handler, error_handler):
                if fake.fail_advertisement:
                    error_handler(Exception("simulated advertising failure"))
                else:
                    fake.registered.append("advertisement")
                    reply_handler()

            def UnregisterAdvertisement(self, path, reply_handler, error_handler):
                reply_handler()

        return Manager()


class DaemonStartupTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = Path(tempfile.mkdtemp(prefix="lc150s-"))
        self.addCleanup(shutil.rmtree, self.temp_dir, True)
        self.env = mock.patch.dict(os.environ, {
            "TPMS_CONFIG_FILE": str(self.temp_dir / "tpms_config.json"),
            "TPMS_CONTROL_SOCKET": str(self.temp_dir / "c.sock"),
        })
        self.env.start()
        self.addCleanup(self.env.stop)

    def run_main(self, daemon):
        # FakeBlueZ answers like an idle adapter (Pairable reads False), which
        # the security controller requires before it starts.
        bluez = FakeBlueZ()
        with mock.patch.object(daemon.dbus, "SystemBus", return_value=bluez.bus), \
                mock.patch.object(daemon.dbus, "Interface", side_effect=bluez.interface), \
                mock.patch.object(daemon.GLib, "MainLoop", return_value=bluez.loop):
            daemon.main()
        self.addCleanup(daemon.security_controller.stop)
        self.addCleanup(daemon.receiver.stop)
        return daemon

    def start(self, source):
        daemon = load_daemon()
        with mock.patch.dict(os.environ, {"TPMS_RECEIVER": source}):
            return self.run_main(daemon)

    def test_main_starts_with_default_receiver(self):
        os.environ.pop("TPMS_RECEIVER", None)
        daemon = self.run_main(load_daemon())
        self.assertEqual(daemon.receiver_source, "none")
        self.assertTrue(daemon.receiver_thread.is_alive())
        self.assertTrue((self.temp_dir / "tpms_config.json").is_file())

    def test_main_starts_with_simulated_receiver(self):
        daemon = self.start("simulated")
        self.assertEqual(daemon.receiver_source, "simulated")
        self.assertTrue(daemon.receiver_thread.is_alive())

    def test_main_starts_telemetry_thread(self):
        self.start("none")
        names = {thread.name for thread in threading.enumerate()}
        self.assertIn("tpms-telemetry", names)
        self.assertIn("tpms-receiver", names)

    def start_with_bluez(self, bluez):
        """Run main() with a fake bus and managers; return (daemon, exit code or None)."""
        daemon = load_daemon()
        code = None
        with mock.patch.object(daemon.dbus, "SystemBus", return_value=bluez.bus), \
                mock.patch.object(daemon.dbus, "Interface", side_effect=bluez.interface), \
                mock.patch.object(daemon.GLib, "MainLoop", return_value=bluez.loop), \
                mock.patch.dict(os.environ, {"TPMS_RECEIVER": "none"}):
            try:
                daemon.main()
            except SystemExit as exit_:
                code = exit_.code
        self.addCleanup(daemon.security_controller.stop)
        self.addCleanup(daemon.receiver.stop)
        return daemon, code

    def test_gatt_registration_failure_exits_non_zero(self):
        bluez = FakeBlueZ(fail_gatt=True)
        with self.assertLogs(level="ERROR") as logs:
            _, code = self.start_with_bluez(bluez)
        self.assertEqual(code, 1)
        self.assertIn("GATT Error", "\n".join(logs.output))
        self.assertFalse(bluez.loop.ran)

    def test_advertisement_registration_failure_exits_non_zero(self):
        bluez = FakeBlueZ(fail_advertisement=True)
        with self.assertLogs(level="ERROR") as logs:
            _, code = self.start_with_bluez(bluez)
        self.assertEqual(code, 1)
        self.assertIn("Ad Error", "\n".join(logs.output))

    def test_bluez_leaving_the_bus_stops_the_daemon(self):
        bluez = FakeBlueZ(owner_during_loop="")
        with self.assertLogs(level="ERROR") as logs:
            _, code = self.start_with_bluez(bluez)
        self.assertTrue(bluez.loop.ran)
        self.assertTrue(bluez.loop.quit_called)
        self.assertEqual(code, 1)
        self.assertIn("BlueZ is not on the system bus", "\n".join(logs.output))

    def test_adapter_removal_stops_the_daemon(self):
        bluez = FakeBlueZ(removed_during_loop=("/org/bluez/hci0", ["org.bluez.Adapter1"]))
        with self.assertLogs(level="ERROR") as logs:
            _, code = self.start_with_bluez(bluez)
        self.assertEqual(code, 1)
        self.assertTrue(bluez.loop.quit_called)
        self.assertIn("Bluetooth adapter was removed", "\n".join(logs.output))

    def test_unrelated_interface_removal_keeps_running(self):
        bluez = FakeBlueZ(removed_during_loop=("/org/bluez/hci0/dev_AA", ["org.bluez.Device1"]))
        _, code = self.start_with_bluez(bluez)
        self.assertIsNone(code)
        self.assertFalse(bluez.loop.quit_called)

    def test_advertisement_release_stops_the_daemon(self):
        daemon = load_daemon()
        reasons = []
        advertisement = daemon.BleAdvertisement(None, 0, on_release=reasons.append)
        advertisement.Release()
        self.assertEqual(reasons, ["BlueZ released the advertisement"])

    def test_successful_registration_keeps_running(self):
        bluez = FakeBlueZ(owner_during_loop=":1.7")
        _, code = self.start_with_bluez(bluez)
        self.assertIsNone(code)
        self.assertTrue(bluez.loop.ran)
        self.assertFalse(bluez.loop.quit_called)
        self.assertEqual(bluez.registered, ["application", "advertisement"])

    def test_telemetry_loop_broadcasts_until_stopped(self):
        daemon = load_daemon()
        stop = threading.Event()
        calls = []

        def broadcast():
            calls.append(1)
            if len(calls) >= 2:
                stop.set()

        with mock.patch.object(daemon, "broadcast_telemetry", side_effect=broadcast):
            daemon.telemetry_loop(stop_event=stop, interval=0.01)
        self.assertGreaterEqual(len(calls), 2)

    def test_telemetry_loop_survives_broadcast_error(self):
        daemon = load_daemon()
        stop = threading.Event()
        calls = []

        def broadcast():
            calls.append(1)
            if len(calls) == 1:
                raise RuntimeError("simulated broadcast failure")
            stop.set()

        with mock.patch.object(daemon, "broadcast_telemetry", side_effect=broadcast):
            daemon.telemetry_loop(stop_event=stop, interval=0.01)
        self.assertEqual(len(calls), 2)


if __name__ == "__main__":
    unittest.main()
