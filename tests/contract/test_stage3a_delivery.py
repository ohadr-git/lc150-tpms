"""Stage 3A: notifications reach a subscriber as whole newline-delimited messages.

The bench found that a phone subscribing while a frame was being written
received the tail of that frame as its first line. These tests drive the real
NotificationSender and the real daemon StartNotify / emit_chunk path. State
changes are made from inside the write callback at a chosen chunk, so the
interleaving is deterministic rather than timing-dependent.
"""

import copy
import json
import threading
import types
import unittest

from daemon.tpms_protocol import PROTOCOL_VERSION, CommandFramer
from daemon.tpms_transport import NotificationSender
from tests.daemon_loader import load_daemon

MESSAGE = b'{"seq":1,"pad":"' + b"x" * 60 + b'"}\n'
OTHER = b'{"seq":2,"pad":"' + b"y" * 60 + b'"}\n'


def lines(data):
    return [line for line in data.split(b"\n") if line]


class Recorder:
    """Write callback that records chunks and can run a hook before chunk N."""

    def __init__(self):
        self.chunks = []
        self.lock = threading.Lock()
        self.hooks = {}

    def __call__(self, chunk):
        with self.lock:
            index = len(self.chunks)
        hook = self.hooks.pop(index, None)
        if hook:
            hook()
        with self.lock:
            self.chunks.append(bytes(chunk))

    def data(self):
        with self.lock:
            return b"".join(self.chunks)


class SenderSessionTests(unittest.TestCase):
    def make(self, recorder, **kwargs):
        sender = NotificationSender(recorder, chunk_size=8, chunk_delay=0, **kwargs)
        self.addCleanup(sender.close)
        return sender

    def test_nothing_is_queued_or_written_while_unsubscribed(self):
        recorder = Recorder()
        sender = self.make(recorder)
        self.assertFalse(sender.enqueue(MESSAGE, telemetry=True))
        self.assertFalse(sender.enqueue(MESSAGE, telemetry=False))
        self.assertEqual(sender.pending, 0)
        self.assertTrue(sender.wait_idle(1))
        self.assertEqual(recorder.data(), b"")

    def test_unsubscribe_mid_message_stops_writing(self):
        recorder = Recorder()
        sender = self.make(recorder, subscribed=True)
        recorder.hooks[3] = sender.unsubscribe
        self.assertTrue(sender.enqueue(MESSAGE, telemetry=False))
        self.assertTrue(sender.wait_idle(2))
        # Chunks 0-2 were written before the hook; chunk 3 is still written
        # because the hook runs inside that write, then the sender stops.
        self.assertEqual(len(recorder.chunks), 4)

    def test_second_subscribe_does_not_cut_the_current_message(self):
        recorder = Recorder()
        sender = self.make(recorder, subscribed=True)
        recorder.hooks[2] = lambda: self.assertFalse(sender.subscribe())
        self.assertTrue(sender.enqueue(MESSAGE, telemetry=False))
        self.assertTrue(sender.wait_idle(2))
        self.assertEqual(recorder.data(), MESSAGE)

    def test_stop_and_restart_within_a_message_abandons_it(self):
        recorder = Recorder()
        sender = self.make(recorder, subscribed=True)

        def restart():
            sender.unsubscribe()
            self.assertTrue(sender.subscribe())
            sender.enqueue(OTHER, telemetry=False)

        recorder.hooks[2] = restart
        self.assertTrue(sender.enqueue(MESSAGE, telemetry=False))
        self.assertTrue(sender.wait_idle(2))
        data = recorder.data()
        first = MESSAGE[: 3 * 8]
        self.assertTrue(data.startswith(first))
        # The new session sees only whole messages: OTHER follows the
        # abandoned prefix, and the rest of MESSAGE is never written.
        self.assertEqual(data[len(first):], OTHER)

    def test_new_session_drops_responses_from_the_previous_session(self):
        recorder = Recorder()
        gate = threading.Event()
        started = threading.Event()

        def blocking(chunk):
            if not started.is_set():
                started.set()
                gate.wait(2)
            recorder(chunk)

        sender = NotificationSender(blocking, chunk_size=64, chunk_delay=0, subscribed=True)
        self.addCleanup(sender.close)
        sender.enqueue(MESSAGE, telemetry=False)
        self.assertTrue(started.wait(1))
        sender.enqueue(b'{"stale":true}\n', telemetry=False)
        sender.unsubscribe()
        self.assertTrue(sender.subscribe())
        sender.enqueue(OTHER, telemetry=False)
        gate.set()
        self.assertTrue(sender.wait_idle(2))
        self.assertNotIn(b"stale", recorder.data())
        self.assertTrue(recorder.data().endswith(OTHER))


class DaemonSubscribeMidFrameTests(unittest.TestCase):
    """A phone subscribing while telemetry is flowing gets valid JSON first."""

    def setUp(self):
        self.daemon = load_daemon()
        self.daemon.config_data = copy.deepcopy(self.daemon.DEFAULT_CONFIG)
        self.daemon.config_revision = 1
        self.daemon.config_status = "ok"
        self.daemon.APP_STATE = "MONITOR"
        service = types.SimpleNamespace(path="/org/bluez/test_service0", get_path=lambda: "/org/bluez/test_service0")
        self.tx = self.daemon.UartTxCharacteristic(None, 0, service)
        self.delivered = []
        self.tx.PropertiesChanged = lambda interface, changed, invalidated: self.delivered.append(
            bytes(changed["Value"])
        )
        self.daemon.tx_characteristic = self.tx

    def tearDown(self):
        sender = self.daemon.notification_sender
        if sender is not None:
            sender.close()

    def test_sending_never_creates_a_second_sender(self):
        # Concurrent first sends from several threads must not each create a
        # writer thread; only start_notification_sender() creates one.
        self.daemon.notification_sender = None
        barrier = threading.Barrier(4)

        def first_send():
            barrier.wait(1)
            self.daemon.send_payload({"v": 1, "state": "MONITOR"}, telemetry=True)

        threads = [threading.Thread(target=first_send) for _ in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(2)
        self.assertIsNone(self.daemon.notification_sender)
        sender = self.daemon.start_notification_sender()
        self.assertIs(self.daemon.get_notification_sender(), sender)
        with self.assertRaises(RuntimeError):
            self.daemon.start_notification_sender()

    def test_first_line_after_subscribe_is_complete_json(self):
        writes = {"count": 0}
        subscribed = {"done": False}
        emit = self.tx.emit_chunk

        def emit_and_subscribe_mid_frame(chunk):
            writes["count"] += 1
            if writes["count"] == 3 and not subscribed["done"]:
                subscribed["done"] = True
                self.tx.StartNotify()
            emit(chunk)

        self.daemon.notification_sender = NotificationSender(emit_and_subscribe_mid_frame, chunk_size=20, chunk_delay=0)
        self.daemon.broadcast_telemetry()
        self.assertTrue(self.daemon.notification_sender.wait_idle(2))
        if not subscribed["done"]:
            subscribed["done"] = True
            self.tx.StartNotify()
        self.assertTrue(self.daemon.notification_sender.wait_idle(2))

        received = lines(b"".join(self.delivered))
        self.assertTrue(received, "subscriber received nothing")
        first = json.loads(received[0])
        self.assertEqual(first["state"], "MONITOR")


class ResponseOrderingLockTests(unittest.TestCase):
    def test_response_is_queued_while_state_lock_is_held(self):
        daemon = load_daemon()
        daemon.config_data = copy.deepcopy(daemon.DEFAULT_CONFIG)
        daemon.config_revision = 7
        daemon.config_status = "ok"
        daemon.tx_characteristic = object()

        class LockCheckingSender:
            def __init__(self):
                self.subscribed = True
                self.events = []

            def enqueue(self, data, telemetry=False):
                lock = daemon.state_lock
                held = lock._is_owned() if hasattr(lock, "_is_owned") else False
                self.events.append((telemetry, held))
                return True

        sender = LockCheckingSender()
        daemon.notification_sender = sender
        frame = json.dumps({
            "v": PROTOCOL_VERSION,
            "id": "lock-1",
            "command": "ping",
            "payload": {},
        }).encode("utf-8") + b"\n"
        daemon.handle_protocol_frame(frame, CommandFramer())
        self.assertEqual([telemetry for telemetry, _held in sender.events], [False, True])
        self.assertTrue(sender.events[0][1], "response was not queued under state_lock")
        self.assertFalse(sender.events[1][1], "telemetry must be queued after state_lock is released")


if __name__ == "__main__":
    unittest.main()
