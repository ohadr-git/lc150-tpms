"""Stage 3A serialized notification transport tests."""

import threading
import unittest

from daemon.tpms_transport import NotificationSender, TransportBusy


class NotificationSenderTests(unittest.TestCase):
    def test_responses_are_contiguous_and_telemetry_coalesces(self):
        chunks = []
        lock = threading.Lock()
        gate = threading.Event()
        writing = threading.Event()

        def writer(chunk):
            if not writing.is_set():
                writing.set()
                gate.wait(2)
            with lock:
                chunks.append(bytes(chunk))

        sender = NotificationSender(writer, chunk_size=2, chunk_delay=0, max_responses=4, subscribed=True)
        self.addCleanup(sender.close)
        sender.enqueue(b"response", telemetry=False)
        self.assertTrue(writing.wait(1))
        sender.enqueue(b"old-telemetry", telemetry=True)
        sender.enqueue(b"new-telemetry", telemetry=True)
        gate.set()
        self.assertTrue(sender.wait_idle(2))
        with lock:
            data = b"".join(chunks)
        self.assertEqual(data, b"responsenew-telemetry")

    def test_responses_keep_order(self):
        chunks = []
        sender = NotificationSender(
            lambda chunk: chunks.append(bytes(chunk)), chunk_size=3, chunk_delay=0, subscribed=True
        )
        self.addCleanup(sender.close)
        sender.enqueue(b"first", telemetry=False)
        sender.enqueue(b"second", telemetry=False)
        self.assertTrue(sender.wait_idle(2))
        self.assertEqual(b"".join(chunks), b"firstsecond")

    def test_response_queue_limit(self):
        gate = threading.Event()
        writing = threading.Event()

        def writer(chunk):
            if not writing.is_set():
                writing.set()
                gate.wait(2)

        sender = NotificationSender(writer, chunk_size=1, chunk_delay=0, max_responses=1, subscribed=True)
        self.addCleanup(sender.close)
        sender.enqueue(b"a", telemetry=False)
        self.assertTrue(writing.wait(1))
        sender.enqueue(b"b", telemetry=False)
        with self.assertRaises(TransportBusy):
            sender.enqueue(b"c", telemetry=False)
        gate.set()
        self.assertTrue(sender.wait_idle(2))

    def test_writer_error_does_not_stop_sender(self):
        chunks = []
        calls = {"count": 0}

        def writer(chunk):
            calls["count"] += 1
            if calls["count"] == 1:
                raise RuntimeError("simulated write failure")
            chunks.append(bytes(chunk))

        sender = NotificationSender(writer, chunk_size=2, chunk_delay=0, subscribed=True)
        self.addCleanup(sender.close)
        sender.enqueue(b"bad", telemetry=False)
        self.assertTrue(sender.wait_idle(2))
        sender.enqueue(b"good", telemetry=False)
        self.assertTrue(sender.wait_idle(2))
        self.assertEqual(b"".join(chunks), b"good")


if __name__ == "__main__":
    unittest.main()
