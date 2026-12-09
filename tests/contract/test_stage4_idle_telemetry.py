"""Stage 4: the periodic telemetry broadcast does no work while nobody is subscribed."""

import copy
import types
import unittest
from unittest import mock

from daemon.tpms_transport import NotificationSender
from tests.daemon_loader import load_daemon


class IdleTelemetryTests(unittest.TestCase):
    def setUp(self):
        self.daemon = load_daemon()
        self.daemon.config_data = copy.deepcopy(self.daemon.DEFAULT_CONFIG)
        self.daemon.config_revision = 1
        self.daemon.config_status = "ok"
        service = types.SimpleNamespace(path="/org/bluez/test_service0", get_path=lambda: "/org/bluez/test_service0")
        self.daemon.tx_characteristic = self.daemon.UartTxCharacteristic(None, 0, service)
        self.written = []
        self.sender = NotificationSender(self.written.append, chunk_delay=0)
        self.addCleanup(self.sender.close)
        self.daemon.notification_sender = self.sender

    def test_no_payload_is_built_without_a_subscriber(self):
        with mock.patch.object(self.daemon, "send_payload") as send:
            self.daemon.broadcast_telemetry()
        send.assert_not_called()
        self.assertEqual(self.written, [])

    def test_payload_is_sent_once_subscribed(self):
        self.assertTrue(self.sender.subscribe())
        with mock.patch.object(self.daemon, "send_payload") as send:
            self.daemon.broadcast_telemetry()
        send.assert_called_once()
        self.assertIs(send.call_args.kwargs["telemetry"], True)


if __name__ == "__main__":
    unittest.main()
