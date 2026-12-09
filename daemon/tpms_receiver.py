"""Receiver boundary for simulated, replayed and future live TPMS input.

`live` is intentionally not implemented. No RF protocol is inferred here.
"""

import json
import logging
import math
import random
import re
import threading
import time
from dataclasses import dataclass
from pathlib import Path

try:
    from .tpms_config import PRESSURE_MAX_PSI, PRESSURE_MIN_PSI
    from .tpms_state import BATTERY_STATES
except ImportError:
    from tpms_config import PRESSURE_MAX_PSI, PRESSURE_MIN_PSI
    from tpms_state import BATTERY_STATES

SENSOR_ID_PATTERN = re.compile(r"^[0-9A-F]{6,8}$")
MAX_FIXTURE_BYTES = 1024 * 1024


class ReceiverError(Exception):
    pass


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


@dataclass(frozen=True)
class ReplayEvent:
    offset: float
    sensor_id: str
    psi: float
    temp_c: float = None
    rssi: float = None
    battery: str = None

    def as_reading(self):
        return {
            "sensor_id": self.sensor_id,
            "psi": self.psi,
            "temp_c": self.temp_c,
            "rssi": self.rssi,
            "battery": self.battery,
        }


class ReplayFixture:
    def __init__(self, events):
        self.events = tuple(events)

    @classmethod
    def load(cls, path):
        path = Path(path)
        if path.stat().st_size > MAX_FIXTURE_BYTES:
            raise ReceiverError("replay fixture exceeds size limit")
        events = []
        previous_offset = 0.0
        with path.open("r", encoding="utf-8") as handle:
            for line_number, line in enumerate(handle, start=1):
                if not line.strip():
                    continue
                try:
                    record = json.loads(line, parse_constant=lambda value: (_ for _ in ()).throw(ValueError(value)))
                except ValueError as error:
                    raise ReceiverError(f"line {line_number}: invalid JSON: {error}") from error
                if not isinstance(record, dict):
                    raise ReceiverError(f"line {line_number}: record must be an object")
                for field in ("offset", "sensor_id", "psi"):
                    if field not in record:
                        raise ReceiverError(f"line {line_number}: missing {field}")
                offset = record["offset"]
                if not _number(offset) or offset < 0 or offset < previous_offset:
                    raise ReceiverError(f"line {line_number}: offsets must be finite, non-negative and ordered")
                sensor_id = record["sensor_id"]
                if not isinstance(sensor_id, str) or not SENSOR_ID_PATTERN.fullmatch(sensor_id.upper()):
                    raise ReceiverError(f"line {line_number}: invalid sensor_id")
                psi = record["psi"]
                if not _number(psi) or not PRESSURE_MIN_PSI <= psi <= PRESSURE_MAX_PSI:
                    raise ReceiverError(f"line {line_number}: invalid psi")
                temp_c = record.get("temp_c")
                if temp_c is not None and not _number(temp_c):
                    raise ReceiverError(f"line {line_number}: invalid temp_c")
                rssi = record.get("rssi")
                if rssi is not None and not _number(rssi):
                    raise ReceiverError(f"line {line_number}: invalid rssi")
                battery = record.get("battery")
                if battery is not None and battery not in BATTERY_STATES:
                    raise ReceiverError(f"line {line_number}: invalid battery")
                events.append(ReplayEvent(float(offset), sensor_id.upper(), float(psi), temp_c, rssi, battery))
                previous_offset = float(offset)
        return cls(events)


class NoneReceiver:
    source = "none"
    health = "not_configured"

    def __init__(self):
        self.stop_event = threading.Event()

    def run(self, callback):
        self.stop_event.wait()

    def stop(self):
        self.stop_event.set()


# MOCK-SDR:simulated-receiver
class SimulatedReceiver:
    """Generates fake readings for the active profile's mapped sensors.

    Development and test use only. Also emits a fake "learn" frame with a new
    sensor id on request, so the pairing wizard can be exercised without a
    radio.
    """

    source = "simulated"
    supports_learn_request = True

    def __init__(self, config_getter, mode_getter, interval=2.0, clock=time.monotonic):
        self.config_getter = config_getter
        self.mode_getter = mode_getter
        self.interval = interval
        self.clock = clock
        self.stop_event = threading.Event()
        self.wake_event = threading.Event()
        self.learn_lock = threading.Lock()
        self.pending_learn = 0
        self.issued_ids = set()
        self.health = "stopped"

    def _readings(self):
        config = self.config_getter()
        profile = config.get("profiles", {}).get(config.get("active_profile"), {})
        thresholds = profile.get("thresholds", {})
        offroad = self.mode_getter() == "OFFROAD"
        readings = []
        for sensor_id, wheel in profile.get("sensors", {}).items():
            if offroad and wheel != "SP":
                base = thresholds.get("offroad_target_psi", 18.0)
            else:
                base = thresholds.get("target_psi", 35.0)
            readings.append({
                "sensor_id": sensor_id,
                "psi": round(base + random.uniform(-0.1, 0.1), 1),
                "temp_c": 24,
                "rssi": -65,
                "battery": "OK",
            })
        return readings

    def _new_sensor_id(self):
        config = self.config_getter()
        known = set(self.issued_ids)
        for profile in config.get("profiles", {}).values():
            known.update(sensor_id.upper() for sensor_id in profile.get("sensors", {}))
        while True:
            candidate = f"{random.randint(0, 0xFFFFFF):06X}"
            if candidate not in known:
                self.issued_ids.add(candidate)
                return candidate

    def request_learn(self):
        """Queue one fake learn frame; it is emitted by the run loop."""
        with self.learn_lock:
            self.pending_learn += 1
        self.wake_event.set()

    def _take_learn(self):
        with self.learn_lock:
            count = self.pending_learn
            self.pending_learn = 0
        return count

    def learn_readings(self, count):
        config = self.config_getter()
        profile = config.get("profiles", {}).get(config.get("active_profile"), {})
        target = profile.get("thresholds", {}).get("target_psi", 35.0)
        return [
            {"sensor_id": self._new_sensor_id(), "psi": target, "temp_c": 24, "rssi": -60, "battery": "OK"}
            for _ in range(count)
        ]

    def emit_once(self, callback):
        readings = self.learn_readings(self._take_learn()) + self._readings()
        for reading in readings:
            callback(reading)
        return len(readings)

    def run(self, callback):
        self.health = "running"
        while not self.stop_event.is_set():
            try:
                self.emit_once(callback)
            except Exception as error:
                self.health = "fault"
                logging.error("Simulated receiver error: %s", error)
            else:
                # A fault describes the current state, not history: one
                # failed pass must not mark every tyre faulty once readings
                # flow again.
                self.health = "running"
            self.wake_event.wait(self.interval)
            self.wake_event.clear()
        if self.health != "fault":
            self.health = "stopped"

    def stop(self):
        self.stop_event.set()
        self.wake_event.set()


# MOCK-SDR:replay-receiver
class ReplayReceiver:
    source = "replay"

    def __init__(self, fixture, clock=time.monotonic):
        self.fixture = fixture
        self.clock = clock
        self.stop_event = threading.Event()
        self.health = "loaded"
        self.start_time = None
        self.index = 0

    def start(self):
        self.start_time = self.clock()
        self.health = "running"

    def run_due(self, callback, elapsed=None):
        if self.start_time is None:
            self.start()
        if elapsed is None:
            elapsed = self.clock() - self.start_time
        emitted = 0
        while self.index < len(self.fixture.events):
            event = self.fixture.events[self.index]
            if event.offset > elapsed:
                break
            callback(event.as_reading())
            self.index += 1
            emitted += 1
        if self.index >= len(self.fixture.events):
            self.health = "finished"
        return emitted

    def run(self, callback):
        self.start()
        while not self.stop_event.is_set() and self.health != "finished":
            try:
                self.run_due(callback)
            except Exception as error:
                self.health = "fault"
                logging.error("Replay receiver error: %s", error)
                return
            self.stop_event.wait(0.02)
        if self.health != "fault":
            self.health = "stopped" if self.stop_event.is_set() else "finished"

    def stop(self):
        self.stop_event.set()
