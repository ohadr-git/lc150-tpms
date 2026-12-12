"""Receiver boundary for simulated, replayed and live TPMS input.

The live receiver supervises one ``rtl_433`` child and emits normalized readings.
It never writes vehicle configuration and never transmits.
"""

import json
import logging
import math
import random
import re
import subprocess
import threading
import time
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

try:
    from .tpms_config import DEFAULT_RADIO, PRESSURE_MAX_PSI, PRESSURE_MIN_PSI
    from .tpms_limits import TEMPERATURE_MAX_C, TEMPERATURE_MIN_C
    from .tpms_state import BATTERY_STATES
except ImportError:
    from tpms_config import DEFAULT_RADIO, PRESSURE_MAX_PSI, PRESSURE_MIN_PSI
    from tpms_limits import TEMPERATURE_MAX_C, TEMPERATURE_MIN_C
    from tpms_state import BATTERY_STATES

SENSOR_ID_PATTERN = re.compile(r"^[0-9A-F]{6,8}$")
MAX_FIXTURE_BYTES = 1024 * 1024
MAX_LIVE_LINE_BYTES = 64 * 1024
MAX_STDERR_LINES = 40
MAX_STDERR_LINE_CHARS = 500
KPA_PER_PSI = 6.894757293
BAR_PER_PSI = 0.06894757293
DEFAULT_BACKOFF_SECONDS = (0.5, 1.0, 2.0, 5.0, 10.0, 30.0)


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


def _reject_constant(value):
    raise ValueError(f"non-finite JSON number: {value}")


def _no_duplicate_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def _ensure_finite_json(value):
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError("non-finite JSON number")
    if isinstance(value, dict):
        for key, item in value.items():
            _ensure_finite_json(key)
            _ensure_finite_json(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _ensure_finite_json(item)


def _normalize_live_sensor_id(value):
    if not isinstance(value, str):
        return None
    sensor_id = value.strip().upper()
    if sensor_id.startswith("0X"):
        sensor_id = sensor_id[2:]
    return sensor_id if SENSOR_ID_PATTERN.fullmatch(sensor_id) else None


def _pressure_psi(raw):
    for key, scale in (
        ("pressure_PSI", 1.0),
        ("pressure_kPa", 1.0 / KPA_PER_PSI),
        ("pressure_bar", 1.0 / BAR_PER_PSI),
    ):
        if key not in raw or raw[key] is None:
            continue
        value = raw[key]
        if not _number(value):
            raise ReceiverError(f"{key} must be a finite number")
        psi = float(value) * scale
        if not PRESSURE_MIN_PSI <= psi <= PRESSURE_MAX_PSI:
            raise ReceiverError(f"{key} is outside the pressure limits")
        return psi
    raise ReceiverError("TPMS frame has no pressure")


def _temperature_c(raw):
    if raw.get("temperature_C") is not None:
        value = raw["temperature_C"]
        if not _number(value):
            raise ReceiverError("temperature_C must be a finite number")
        celsius = float(value)
    elif raw.get("temperature_F") is not None:
        value = raw["temperature_F"]
        if not _number(value):
            raise ReceiverError("temperature_F must be a finite number")
        celsius = (float(value) - 32.0) * 5.0 / 9.0
    else:
        return None
    if not TEMPERATURE_MIN_C <= celsius <= TEMPERATURE_MAX_C:
        raise ReceiverError("temperature is outside the configured limits")
    return celsius


def _integrity_valid(raw):
    for key in ("crc_ok", "checksum_ok", "mic_valid"):
        if key in raw and raw[key] is not True:
            return False
    for key in ("crc", "checksum", "mic"):
        if key not in raw:
            continue
        value = raw[key]
        if isinstance(value, bool) and not value:
            return False
        if isinstance(value, str):
            normalized = value.strip().upper()
            if (
                normalized in {"0", "BAD", "FAIL", "FAILED", "FALSE", "INVALID", "NO", "NONE"}
                or "BAD" in normalized
                or "FAIL" in normalized
            ):
                return False
    return True


def _battery(raw):
    if raw.get("battery_ok") in (0, 1, False, True):
        return "OK" if raw.get("battery_ok") in (1, True) else "LOW"
    value = raw.get("battery")
    return value if value in BATTERY_STATES else None


def normalize_rtl433_frame(raw, allowed_protocols, now_mono=None, now_wall=None, received_utc=None):
    """Validate one decoded rtl_433 object and return a production reading.

    ``raw`` must already be decoded JSON. Invalid frames raise ReceiverError;
    callers count and discard them without exposing them as candidates.
    """
    if not isinstance(raw, dict):
        raise ReceiverError("frame must be an object")
    if raw.get("tpms") is not True and raw.get("type") != "TPMS":
        raise ReceiverError("frame is not TPMS")
    protocol = raw.get("protocol")
    if isinstance(protocol, bool) or not isinstance(protocol, int) or protocol not in set(allowed_protocols):
        raise ReceiverError("frame protocol is not allowed")
    sensor_id = _normalize_live_sensor_id(raw.get("id"))
    if sensor_id is None:
        raise ReceiverError("frame sensor id is invalid")
    if not _integrity_valid(raw):
        raise ReceiverError("frame integrity check failed")

    psi = _pressure_psi(raw)
    temp_c = _temperature_c(raw)
    rssi = raw.get("rssi")
    if rssi is not None:
        if not _number(rssi):
            raise ReceiverError("rssi must be a finite number")
        rssi = float(rssi)
    model = raw.get("model")
    if model is not None and not isinstance(model, str):
        raise ReceiverError("model must be a string")
    return {
        "sensor_id": sensor_id,
        "psi": psi,
        "temp_c": temp_c,
        "rssi": rssi,
        "battery": _battery(raw),
        "protocol": protocol,
        "model": model[:64] if isinstance(model, str) else None,
        "received_mono": time.monotonic() if now_mono is None else now_mono,
        "received_wall": time.time() if now_wall is None else now_wall,
        "received_utc": received_utc
        or datetime.now(timezone.utc).isoformat(),
    }


# A descriptive alias for callers that do not know the decoder name.
normalize_live_frame = normalize_rtl433_frame


def _bounded_preview(line):
    if isinstance(line, bytes):
        text = line.decode("utf-8", errors="replace")
    else:
        text = str(line)
    text = text[:MAX_STDERR_LINE_CHARS]
    return re.sub(r'(?i)("id"\s*:\s*")[^"]*', r'\1[redacted]', text)


class LiveReceiver:
    """Supervise one rtl_433 child and emit validated TPMS readings."""

    source = "live"

    def __init__(
        self,
        config=None,
        popen=None,
        clock=time.monotonic,
        wall_clock=time.time,
        utc_clock=None,
        backoff=DEFAULT_BACKOFF_SECONDS,
    ):
        merged = dict(DEFAULT_RADIO)
        merged.update(config or {})
        self.config = merged
        self.protocols = tuple(merged["protocols"])
        self.health = "stopped"
        self.stop_event = threading.Event()
        self.invalid_frames = 0
        self.valid_frames = 0
        self.last_exit_code = None
        self.last_error = None
        self.last_invalid_preview = None
        self.restarts = 0
        self._popen = popen or subprocess.Popen
        self._clock = clock
        self._wall_clock = wall_clock
        self._utc_clock = utc_clock or (lambda: datetime.now(timezone.utc).isoformat())
        self._backoff = tuple(backoff) or DEFAULT_BACKOFF_SECONDS
        self._stderr = deque(maxlen=MAX_STDERR_LINES)
        self._process = None
        self._process_lock = threading.RLock()
        self._terminate_lock = threading.Lock()

    @property
    def stderr_tail(self):
        return list(self._stderr)

    @property
    def pid(self):
        process = self._process
        return getattr(process, "pid", None) if process is not None else None

    def build_args(self):
        args = [
            str(self.config["rtl_433_path"]),
            "-d",
            str(self.config["device"]),
            "-f",
            str(self.config["frequency_hz"]),
            "-s",
            str(self.config["sample_rate"]),
            "-M",
            "time:unix",
            "-M",
            "level",
            "-M",
            "protocol",
            "-F",
            "json",
        ]
        for protocol in self.protocols:
            args.extend(["-R", str(protocol)])
        if self.config.get("gain") is not None:
            args.extend(["-g", str(self.config["gain"])])
        return args

    def _decode_line(self, line):
        if isinstance(line, bytes):
            if len(line) > MAX_LIVE_LINE_BYTES + 1:
                raise ReceiverError("JSON line exceeds size limit")
            try:
                text = line.decode("utf-8")
            except UnicodeDecodeError as error:
                raise ReceiverError("JSON line is not UTF-8") from error
        else:
            text = str(line)
            if len(text.encode("utf-8", errors="replace")) > MAX_LIVE_LINE_BYTES + 1:
                raise ReceiverError("JSON line exceeds size limit")
        text = text.rstrip("\r\n")
        try:
            raw = json.loads(
                text,
                object_pairs_hook=_no_duplicate_keys,
                parse_constant=_reject_constant,
            )
            _ensure_finite_json(raw)
        except (TypeError, ValueError) as error:
            raise ReceiverError(f"invalid JSON: {error}") from error
        return normalize_rtl433_frame(
            raw,
            self.protocols,
            now_mono=self._clock(),
            now_wall=self._wall_clock(),
            received_utc=self._utc_clock(),
        )

    def _record_invalid(self, reason, line=None):
        self.invalid_frames += 1
        self.last_error = reason
        if line is not None:
            self.last_invalid_preview = _bounded_preview(line)
        if self.health in {"starting", "running"}:
            self.health = "degraded"
        logging.warning("Discarded RTL-SDR frame: %s", reason)

    def _consume_stdout(self, process, callback):
        stream = process.stdout
        while not self.stop_event.is_set():
            try:
                line = stream.readline(MAX_LIVE_LINE_BYTES + 2)
            except (OSError, ValueError):
                break
            if not line:
                break
            newline = b"\n" if isinstance(line, bytes) else "\n"
            too_long = (
                len(line) > MAX_LIVE_LINE_BYTES + 1
                and not line.endswith(newline)
            )
            if too_long:
                # Drain the rest of this bounded read before the next frame.
                while line and not line.endswith(newline):
                    try:
                        line = stream.readline(MAX_LIVE_LINE_BYTES + 2)
                    except (OSError, ValueError):
                        line = b"" if isinstance(line, bytes) else ""
                self._record_invalid("JSON line exceeds size limit")
                continue
            try:
                reading = self._decode_line(line)
            except ReceiverError as error:
                self._record_invalid(str(error), line)
                continue
            self.valid_frames += 1
            self.health = "running"
            try:
                callback(reading)
            except Exception:
                logging.exception("Live receiver callback failed")
        # The reader is also the reaper for a child that exited on its own.
        try:
            process.wait(timeout=0)
        except Exception:
            pass

    def _consume_stderr(self, process):
        stream = process.stderr
        if stream is None:
            return
        while True:
            try:
                line = stream.readline(MAX_STDERR_LINE_CHARS + 2)
            except (OSError, ValueError):
                break
            if not line:
                break
            if isinstance(line, bytes):
                text = line.decode("utf-8", errors="replace")
            else:
                text = str(line)
            text = text.rstrip("\r\n")
            if len(text) > MAX_STDERR_LINE_CHARS:
                text = text[:MAX_STDERR_LINE_CHARS] + "..."
            if text:
                self._stderr.append(text)

    def _wait_backoff(self, index):
        delay = self._backoff[min(index, len(self._backoff) - 1)]
        return self.stop_event.wait(delay)

    def _terminate_process(self, process):
        with self._terminate_lock:
            if process.poll() is None:
                try:
                    process.terminate()
                except OSError:
                    pass
                try:
                    process.wait(timeout=2)
                except Exception:
                    try:
                        process.kill()
                    except Exception:
                        pass
                    try:
                        process.wait(timeout=2)
                    except Exception:
                        pass
            else:
                try:
                    process.wait(timeout=0)
                except Exception:
                    pass
            return process.poll() is not None

    def run(self, callback):
        self.stop_event.clear()
        attempt = 0
        while not self.stop_event.is_set():
            self.health = "starting"
            try:
                process = self._popen(
                    self.build_args(),
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    bufsize=0,
                )
            except (OSError, ValueError) as error:
                self.last_exit_code = None
                self.last_error = str(error) or error.__class__.__name__
                self.health = "fault"
                if self._wait_backoff(attempt):
                    break
                attempt += 1
                self.restarts += 1
                continue

            with self._process_lock:
                if self.stop_event.is_set():
                    process_to_stop = process
                    self._process = None
                else:
                    process_to_stop = None
                    self._process = process
            if process_to_stop is not None:
                self._terminate_process(process_to_stop)
                break

            self.last_exit_code = None
            self.last_error = None
            self.health = "running"
            stdout_thread = threading.Thread(
                target=self._consume_stdout,
                args=(process, callback),
                name="tpms-rtl433-stdout",
                daemon=True,
            )
            stderr_thread = threading.Thread(
                target=self._consume_stderr,
                args=(process,),
                name="tpms-rtl433-stderr",
                daemon=True,
            )
            stdout_thread.start()
            stderr_thread.start()

            while not self.stop_event.is_set() and process.poll() is None:
                self.stop_event.wait(0.1)
            reaped = True
            if self.stop_event.is_set():
                reaped = self._terminate_process(process)
            else:
                try:
                    process.wait(timeout=0.5)
                except Exception:
                    pass
                if process.poll() is None:
                    reaped = self._terminate_process(process)
                    if not reaped:
                        self.last_error = "rtl_433 did not exit"
                        self.health = "fault"
                        break
            if stdout_thread is not threading.current_thread():
                stdout_thread.join(timeout=2)
            if stderr_thread is not threading.current_thread():
                stderr_thread.join(timeout=2)

            returncode = process.poll()
            with self._process_lock:
                if self._process is process:
                    self._process = None
            if self.stop_event.is_set():
                if not reaped or returncode is None:
                    self.last_error = "rtl_433 did not stop cleanly"
                    self.health = "fault"
                break
            self.last_exit_code = returncode
            self.last_error = f"rtl_433 exited with status {returncode}"
            self.health = "fault"
            self.restarts += 1
            if self._wait_backoff(attempt):
                break
            attempt += 1
        self.health = "stopped" if self._process is None else "fault"

    def stop(self):
        self.stop_event.set()
        with self._process_lock:
            process = self._process
        reaped = True
        if process is not None:
            reaped = self._terminate_process(process)
        self.health = "stopped" if reaped else "fault"
