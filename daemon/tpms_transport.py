"""Serialized BLE notification writer.

Telemetry is coalesced to the newest snapshot. Command responses are kept in
order and are never discarded behind telemetry.
"""

import logging
import threading
import time
from collections import deque


class TransportBusy(Exception):
    pass


class NotificationSender:
    def __init__(self, write_chunk, chunk_size=20, chunk_delay=0.012, max_responses=64):
        if chunk_size < 1:
            raise ValueError("chunk_size must be positive")
        self._write_chunk = write_chunk
        self.chunk_size = chunk_size
        self.chunk_delay = chunk_delay
        self.max_responses = max_responses
        self._condition = threading.Condition()
        self._responses = deque()
        self._telemetry = None
        self._writing = False
        self._closed = False
        self._thread = threading.Thread(target=self._run, name="tpms-notify", daemon=True)
        self._thread.start()

    def enqueue(self, data, telemetry=False):
        if not isinstance(data, (bytes, bytearray)):
            raise TypeError("notification data must be bytes")
        with self._condition:
            if self._closed:
                raise TransportBusy("notification sender is closed")
            if telemetry:
                self._telemetry = bytes(data)
            else:
                if len(self._responses) >= self.max_responses:
                    raise TransportBusy("response queue is full")
                self._responses.append(bytes(data))
            self._condition.notify_all()

    def _next(self):
        with self._condition:
            while not self._closed and not self._responses and self._telemetry is None:
                self._condition.wait()
            if self._responses:
                return self._responses.popleft()
            if self._telemetry is not None:
                data = self._telemetry
                self._telemetry = None
                return data
            return None

    def _run(self):
        while True:
            data = self._next()
            if data is None:
                return
            with self._condition:
                self._writing = True
            try:
                for offset in range(0, len(data), self.chunk_size):
                    self._write_chunk(data[offset:offset + self.chunk_size])
                    if self.chunk_delay:
                        time.sleep(self.chunk_delay)
            except Exception as error:
                logging.error("BLE notification write failed: %s", error)
            finally:
                with self._condition:
                    self._writing = False
                    self._condition.notify_all()

    def wait_idle(self, timeout=2.0):
        deadline = time.monotonic() + timeout
        with self._condition:
            while self._responses or self._telemetry is not None or self._writing:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                self._condition.wait(remaining)
            return True

    @property
    def pending(self):
        with self._condition:
            return len(self._responses) + (1 if self._telemetry is not None else 0)

    def close(self):
        with self._condition:
            self._closed = True
            self._condition.notify_all()
        self._thread.join(timeout=2.0)
