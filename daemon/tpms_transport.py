"""Serialized BLE notification writer.

Telemetry is coalesced to the newest snapshot. Command responses are kept in
order and are never discarded behind telemetry.

A message is delivered whole or not at all. The sender owns the subscription
state: nothing is queued or written while nobody is subscribed, and a message
whose subscription session ends while it is being written is abandoned at the
next chunk boundary. A session is one unsubscribed-to-subscribed transition;
BlueZ calls StartNotify once per phone that subscribes and StopNotify only when
the last one leaves, so repeated subscribe() calls do not start a new session.
"""

import logging
import threading
import time
from collections import deque

try:
    from tpms_tuning import (
        NOTIFICATION_CHUNK_BYTES,
        NOTIFICATION_CHUNK_DELAY_SEC,
        NOTIFICATION_MAX_RESPONSES,
    )
except ImportError:  # imported as daemon.tpms_transport by the test suite
    from daemon.tpms_tuning import (
        NOTIFICATION_CHUNK_BYTES,
        NOTIFICATION_CHUNK_DELAY_SEC,
        NOTIFICATION_MAX_RESPONSES,
    )


class TransportBusy(Exception):
    pass


class NotificationSender:
    def __init__(
        self,
        write_chunk,
        chunk_size=NOTIFICATION_CHUNK_BYTES,
        chunk_delay=NOTIFICATION_CHUNK_DELAY_SEC,
        max_responses=NOTIFICATION_MAX_RESPONSES,
        subscribed=False,
    ):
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
        self._subscribed = bool(subscribed)
        self._session = 1 if self._subscribed else 0
        self._thread = threading.Thread(target=self._run, name="tpms-notify", daemon=True)
        self._thread.start()

    @property
    def subscribed(self):
        with self._condition:
            return self._subscribed

    def subscribe(self):
        """Record a StartNotify. Returns True when this starts a new session."""
        with self._condition:
            if self._subscribed:
                return False
            self._subscribed = True
            self._session += 1
            # Responses queued for an earlier session answer commands the new
            # subscriber never sent.
            self._responses.clear()
            self._telemetry = None
            self._condition.notify_all()
            return True

    def unsubscribe(self):
        """Record a StopNotify, which BlueZ sends after the last subscriber leaves."""
        with self._condition:
            self._subscribed = False
            self._responses.clear()
            self._telemetry = None
            self._condition.notify_all()

    def enqueue(self, data, telemetry=False):
        """Queue one complete message. Returns False when nobody is subscribed."""
        if not isinstance(data, (bytes, bytearray)):
            raise TypeError("notification data must be bytes")
        with self._condition:
            if self._closed:
                raise TransportBusy("notification sender is closed")
            if not self._subscribed:
                return False
            if telemetry:
                self._telemetry = bytes(data)
            else:
                if len(self._responses) >= self.max_responses:
                    raise TransportBusy("response queue is full")
                self._responses.append(bytes(data))
            self._condition.notify_all()
            return True

    def _next(self):
        with self._condition:
            while not self._closed and not self._responses and self._telemetry is None:
                self._condition.wait()
            if self._closed:
                return None, None
            if self._responses:
                data = self._responses.popleft()
            else:
                data = self._telemetry
                self._telemetry = None
            self._writing = True
            return data, self._session

    def _session_active(self, session):
        with self._condition:
            return not self._closed and self._subscribed and self._session == session

    def _run(self):
        while True:
            data, session = self._next()
            if data is None:
                return
            try:
                for offset in range(0, len(data), self.chunk_size):
                    if not self._session_active(session):
                        logging.debug("Notification abandoned: subscription session ended")
                        break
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
