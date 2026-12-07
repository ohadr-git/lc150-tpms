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

    def start(self, source):
        daemon = load_daemon()
        with mock.patch.dict(os.environ, {"TPMS_RECEIVER": source}):
            daemon.main()
        self.addCleanup(daemon.security_controller.stop)
        self.addCleanup(daemon.receiver.stop)
        return daemon

    def test_main_starts_with_default_receiver(self):
        os.environ.pop("TPMS_RECEIVER", None)
        daemon = load_daemon()
        daemon.main()
        self.addCleanup(daemon.security_controller.stop)
        self.addCleanup(daemon.receiver.stop)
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
