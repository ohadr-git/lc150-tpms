"""HTML-controlled radio lab.

The controller owns one ``rtl_433`` child process and records its JSON output.
It is deliberately separate from the production receiver boundary so the lab
cannot change monitoring, pairing, or stored vehicle configuration.
"""

from __future__ import annotations

import json
import logging
import math
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

try:
    from .tpms_config import PRESSURE_MAX_PSI, PRESSURE_MIN_PSI
except ImportError:
    from tpms_config import PRESSURE_MAX_PSI, PRESSURE_MIN_PSI

SCHEMA_VERSION = 1
DEFAULT_FREQUENCY_HZ = 433_920_000
DEFAULT_SAMPLE_RATE = 250_000
DEFAULT_MIN_FREE_BYTES = 16 * 1024 * 1024
MAX_RECENT_ROWS = 200
MAX_RECENT_LIMIT = 25
MAX_STATUS_SENSORS = 24
MAX_TRACKED_SENSORS = 64
MAX_RAW_LINE_BYTES = 64 * 1024
KPA_PER_PSI = 6.894757293
SENSOR_ID_PATTERN = re.compile(r"^[0-9A-F]{6,8}$")


class RadioLabError(Exception):
    """A radio-lab failure that can be returned through protocol v2."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _reject_constant(value):
    raise ValueError(f"non-finite JSON number: {value}")


def _finite_float(value):
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"non-finite JSON number: {value}")
    return number


def _env_int(name, default, minimum, maximum):
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = int(raw)
    except ValueError as error:
        raise ValueError(f"{name} must be an integer") from error
    if not minimum <= value <= maximum:
        raise ValueError(f"{name} must be between {minimum} and {maximum}")
    return value


def _env_protocols(name):
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return ()
    protocols = []
    for item in raw.split(","):
        item = item.strip()
        if not item:
            continue
        try:
            protocol = int(item)
        except ValueError as error:
            raise ValueError(f"{name} must contain comma-separated integers") from error
        if not 0 <= protocol <= 999:
            raise ValueError(f"{name} contains an invalid protocol number")
        protocols.append(protocol)
    return tuple(protocols)


def default_state_dir():
    configured = os.environ.get("TPMS_RADIO_LAB_DIR")
    if configured:
        return Path(configured)
    config_path = Path(os.environ.get("TPMS_CONFIG_FILE", "/var/lib/lc150-tpms/tpms_config.json"))
    return config_path.parent / "radio-lab"


@dataclass(frozen=True)
class RadioLabConfig:
    state_dir: Path
    rtl_433_path: str = "rtl_433"
    device: str = "0"
    frequency_hz: int = DEFAULT_FREQUENCY_HZ
    sample_rate: int = DEFAULT_SAMPLE_RATE
    protocols: tuple = ()
    gain: str | None = None
    min_free_bytes: int = DEFAULT_MIN_FREE_BYTES

    @classmethod
    def from_env(cls):
        gain = os.environ.get("TPMS_RADIO_LAB_GAIN")
        if gain is not None:
            gain = gain.strip()
            if not gain:
                gain = None
            else:
                try:
                    float(gain)
                except ValueError as error:
                    raise ValueError("TPMS_RADIO_LAB_GAIN must be numeric") from error
        return cls(
            state_dir=default_state_dir(),
            rtl_433_path=os.environ.get("TPMS_RTL_433", "rtl_433"),
            device=os.environ.get("TPMS_RADIO_LAB_DEVICE", "0"),
            frequency_hz=_env_int(
                "TPMS_RADIO_LAB_FREQUENCY_HZ", DEFAULT_FREQUENCY_HZ, 1_000_000, 2_000_000_000
            ),
            sample_rate=_env_int("TPMS_RADIO_LAB_SAMPLE_RATE", DEFAULT_SAMPLE_RATE, 1, 3_200_000),
            protocols=_env_protocols("TPMS_RADIO_LAB_PROTOCOLS"),
            gain=gain,
            min_free_bytes=_env_int(
                "TPMS_RADIO_LAB_MIN_FREE_BYTES", DEFAULT_MIN_FREE_BYTES, 0, 1024 * 1024 * 1024
            ),
        )


def _atomic_json_write(path, payload):
    path = Path(path)
    fd, temporary = tempfile.mkstemp(prefix=".radio-lab-", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, allow_nan=False, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temporary, 0o640)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def _sensor_id(value):
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        candidate = f"{value:X}"
    elif isinstance(value, str):
        candidate = value.strip().upper()
        if candidate.startswith("0X"):
            candidate = candidate[2:]
    else:
        return None
    return candidate if SENSOR_ID_PATTERN.fullmatch(candidate) else None


def normalize_reading(raw):
    """Return the display fields while preserving the complete raw frame."""
    if not isinstance(raw, dict):
        return None
    psi = raw.get("pressure_PSI")
    if _number(psi) and PRESSURE_MIN_PSI <= psi <= PRESSURE_MAX_PSI:
        psi = float(psi)
    else:
        kpa = raw.get("pressure_kPa")
        if _number(kpa):
            converted = float(kpa) / KPA_PER_PSI
            psi = converted if PRESSURE_MIN_PSI <= converted <= PRESSURE_MAX_PSI else None
        else:
            psi = None
    temp_c = raw.get("temperature_C")
    temp_c = float(temp_c) if _number(temp_c) else None
    rssi = raw.get("rssi")
    rssi = float(rssi) if _number(rssi) else None
    battery = None
    if raw.get("battery_ok") in (0, 1, False, True):
        battery = "OK" if raw.get("battery_ok") in (1, True) else "LOW"
    protocol = raw.get("protocol")
    model = raw.get("model")
    return {
        "tpms": raw.get("type") == "TPMS",
        "sensor_id": _sensor_id(raw.get("id")),
        "model": model[:64] if isinstance(model, str) else None,
        "protocol": protocol if isinstance(protocol, int) and not isinstance(protocol, bool) else None,
        "psi": psi,
        "temp_c": temp_c,
        "rssi": rssi,
        "battery": battery,
        "raw": raw,
    }


def _display_record(record):
    """The bounded subset the HTML needs; full raw frames stay on the Pi."""
    return {
        key: record.get(key)
        for key in (
            "seq",
            "received_utc",
            "tpms",
            "sensor_id",
            "model",
            "protocol",
            "psi",
            "temp_c",
            "rssi",
            "battery",
        )
    }


class SessionStore:
    """Append-only session files with atomic metadata updates."""

    def __init__(self, root, session_id, metadata):
        self.session_id = session_id
        self.directory = Path(root) / session_id
        self.directory.mkdir(parents=True, mode=0o750, exist_ok=False)
        self.metadata_path = self.directory / "session.json"
        self.readings_path = self.directory / "readings.jsonl"
        self.events_path = self.directory / "events.jsonl"
        self.raw_path = self.directory / "raw.log"
        self.radio_log_path = self.directory / "radio.log"
        self._lock = threading.RLock()
        self._metadata = dict(metadata)
        self._counts = {"readings": 0, "tpms": 0}
        _atomic_json_write(self.metadata_path, self._metadata)
        self.append_event("session_created")

    def _append_line(self, path, line):
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o640)
        with os.fdopen(descriptor, "a", encoding="utf-8") as handle:
            handle.write(line)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())

    def append_raw(self, line):
        with self._lock:
            self._append_line(self.raw_path, line)

    def append_radio_log(self, line):
        with self._lock:
            self._append_line(self.radio_log_path, line)

    def append_reading(self, record):
        with self._lock:
            self._append_line(
                self.readings_path,
                json.dumps(record, ensure_ascii=False, allow_nan=False, separators=(",", ":")),
            )
            self._counts["readings"] += 1
            if record.get("tpms"):
                self._counts["tpms"] += 1

    def append_event(self, kind, **fields):
        event = {"at_utc": utc_now(), "type": kind, **fields}
        with self._lock:
            self._append_line(
                self.events_path,
                json.dumps(event, ensure_ascii=False, allow_nan=False, separators=(",", ":")),
            )

    def update_metadata(self, **fields):
        with self._lock:
            self._metadata.update(fields)
            _atomic_json_write(self.metadata_path, self._metadata)

    def metadata(self):
        with self._lock:
            return dict(self._metadata)

    def counts(self):
        with self._lock:
            return dict(self._counts)

    def close(self, state, error=None):
        counts = self.counts()
        self.update_metadata(
            state=state,
            stopped_utc=utc_now(),
            reading_count=counts["readings"],
            tpms_count=counts["tpms"],
            last_error=error,
        )
        self.append_event("session_finished", state=state, error=error)


class RadioLabController:
    """Own the lab radio process, session files, and display cache."""

    def __init__(self, config=None, popen=None, clock=time.monotonic, utc_clock=utc_now):
        self.config_error = None
        if config is None:
            try:
                config = RadioLabConfig.from_env()
            except ValueError as error:
                self.config_error = str(error)
                config = RadioLabConfig(state_dir=default_state_dir())
        self.config = config
        self._popen = popen or subprocess.Popen
        self._clock = clock
        self._utc = utc_clock
        self._lock = threading.RLock()
        self._finalize_lock = threading.Lock()
        self._process = None
        self._session = None
        self._session_finalized = False
        self._state = "IDLE"
        self._last_error = None
        self._selected_sensor = None
        self._stop_event = threading.Event()
        self._reader_thread = None
        self._stderr_thread = None
        self._recent = deque(maxlen=MAX_RECENT_ROWS)
        self._seen = {}
        self._seq = 0
        self._tpms_count = 0

    def build_args(self):
        args = [
            self.config.rtl_433_path,
            "-d",
            self.config.device,
            "-f",
            str(self.config.frequency_hz),
            "-s",
            str(self.config.sample_rate),
            "-M",
            "time:unix",
            "-M",
            "level",
            "-M",
            "protocol",
            "-F",
            "json",
        ]
        for protocol in self.config.protocols:
            args.extend(["-R", str(protocol)])
        if self.config.gain is not None:
            args.extend(["-g", self.config.gain])
        return args

    def start(self):
        if self.config_error:
            raise RadioLabError("CONFIG_ERROR", self.config_error)
        with self._lock:
            if self._state in {"STARTING", "RECORDING"}:
                if self._process is not None and self._process.poll() is None:
                    return self.status()
                if self._state == "STARTING":
                    raise RadioLabError("BUSY", "radio start is already in progress")
                self._finalize_session("error", self._last_error or "radio process exited")
            if self._state == "STOPPING":
                raise RadioLabError("BUSY", "radio stop is still in progress")
            self._state = "STARTING"
            self._last_error = None
            self._selected_sensor = None
            self._stop_event.clear()
            self._recent.clear()
            self._seen.clear()
            self._seq = 0
            self._tpms_count = 0
            self._session_finalized = False
            self._session = None
            self._process = None
            store = None
            process = None
            try:
                self.config.state_dir.mkdir(parents=True, mode=0o750, exist_ok=True)
                free = shutil.disk_usage(self.config.state_dir).free
                if free < self.config.min_free_bytes:
                    raise RadioLabError(
                        "STORAGE_FULL",
                        f"only {free} bytes free in the radio-lab state directory",
                    )
                self._recover_interrupted_sessions()
                session_id = f"{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}-{uuid.uuid4().hex[:8]}"
                metadata = {
                    "schema_version": SCHEMA_VERSION,
                    "session_id": session_id,
                    "state": "starting",
                    "started_utc": self._utc(),
                    "settings": {
                        "frequency_hz": self.config.frequency_hz,
                        "sample_rate": self.config.sample_rate,
                        "protocols": list(self.config.protocols),
                        "device": self.config.device,
                        "gain": self.config.gain,
                    },
                }
                store = SessionStore(self.config.state_dir, session_id, metadata)
                self._session = store
                args = self.build_args()
                process = self._popen(
                    args,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    bufsize=1,
                )
                self._process = process
                store.update_metadata(state="recording", pid=process.pid, command=args)
                self._state = "RECORDING"
                self._reader_thread = threading.Thread(
                    target=self._reader_loop,
                    args=(process,),
                    name="radio-lab-stdout",
                    daemon=True,
                )
                self._stderr_thread = threading.Thread(
                    target=self._stderr_loop,
                    args=(process,),
                    name="radio-lab-stderr",
                    daemon=True,
                )
                self._reader_thread.start()
                self._stderr_thread.start()
                store.append_event("radio_started", pid=process.pid)
                return self.status()
            except RadioLabError as error:
                self._state = "ERROR"
                self._last_error = error.message
                if store is not None:
                    self._finalize_session("error", error.message)
                if process is not None and process.poll() is None:
                    self._terminate_process(process)
                raise
            except Exception as error:
                message = str(error) or error.__class__.__name__
                self._state = "ERROR"
                self._last_error = message
                if store is not None:
                    self._finalize_session("error", message)
                if process is not None and process.poll() is None:
                    self._terminate_process(process)
                raise RadioLabError("RADIO_START_FAILED", message) from error

    def _recover_interrupted_sessions(self):
        if not self.config.state_dir.is_dir():
            return
        for metadata_path in self.config.state_dir.glob("*/session.json"):
            try:
                metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
                if metadata.get("state") != "recording":
                    continue
                readings_path = metadata_path.parent / "readings.jsonl"
                count = 0
                if readings_path.exists():
                    with readings_path.open("r", encoding="utf-8", errors="replace") as handle:
                        count = sum(1 for _ in handle)
                metadata.update(
                    state="interrupted",
                    stopped_utc=self._utc(),
                    reading_count=count,
                    last_error="daemon stopped while the session was recording",
                )
                _atomic_json_write(metadata_path, metadata)
            except (OSError, ValueError, TypeError):
                logging.exception("Could not recover radio-lab session %s", metadata_path)

    def _ingest_line(self, line, store):
        if not line:
            return
        if len(line) > MAX_RAW_LINE_BYTES:
            store.append_event("raw_line_too_long", length=len(line))
            return
        store.append_raw(line)
        try:
            raw = json.loads(line, parse_constant=_reject_constant, parse_float=_finite_float)
        except ValueError:
            store.append_event("invalid_json", preview=line[:200])
            return
        record = normalize_reading(raw)
        if record is None:
            store.append_event("invalid_reading", preview=line[:200])
            return
        with self._lock:
            self._seq += 1
            record = {
                "seq": self._seq,
                "received_utc": self._utc(),
                "received_mono": self._clock(),
                **record,
            }
            self._recent.append(record)
            sensor_id = record["sensor_id"]
            if record["tpms"] and sensor_id:
                self._tpms_count += 1
                if sensor_id not in self._seen and len(self._seen) >= MAX_TRACKED_SENSORS:
                    store.append_event("sensor_limit_reached", limit=MAX_TRACKED_SENSORS)
                else:
                    previous = self._seen.get(sensor_id, {})
                    self._seen[sensor_id] = {
                        "model": record["model"],
                        "protocol": record["protocol"],
                        "psi": record["psi"],
                        "temp_c": record["temp_c"],
                        "rssi": record["rssi"],
                        "battery": record["battery"],
                        "count": previous.get("count", 0) + 1,
                        "last_seq": record["seq"],
                        "last_utc": record["received_utc"],
                    }
        store.append_reading(record)

    def _reader_loop(self, process):
        store = self._session
        try:
            for line in process.stdout:
                if self._stop_event.is_set():
                    break
                self._ingest_line(line.rstrip("\r\n"), store)
        except Exception as error:
            logging.exception("Radio-lab reader failed")
            with self._lock:
                self._state = "ERROR"
                self._last_error = str(error) or error.__class__.__name__
            try:
                store.append_event("reader_error", message=self._last_error)
            except OSError:
                pass
            self._terminate_process(process)
        finally:
            returncode = process.wait()
            with self._lock:
                stopping = self._stop_event.is_set() or self._state == "STOPPING"
                if not stopping:
                    self._state = "ERROR"
                    self._last_error = f"rtl_433 exited with status {returncode}"
            if not stopping:
                self._finalize_session("error", self._last_error)

    def _stderr_loop(self, process):
        store = self._session
        try:
            for line in process.stderr:
                text = line.rstrip("\r\n")
                if text:
                    logging.warning("rtl_433: %s", text)
                    store.append_radio_log(text)
        except Exception:
            logging.exception("Radio-lab stderr reader failed")

    def _terminate_process(self, process):
        if process.poll() is not None:
            return
        process.terminate()
        try:
            process.wait(timeout=2)
        except Exception:
            process.kill()
            try:
                process.wait(timeout=2)
            except Exception:
                pass

    def _finalize_session(self, state, error=None):
        with self._finalize_lock:
            if self._session is None or self._session_finalized:
                return
            try:
                self._session.close(state, error)
            except OSError:
                logging.exception("Could not finalize radio-lab session")
                return
            self._session_finalized = True

    def select_sensor(self, session_id, sensor_id):
        if not isinstance(sensor_id, str):
            raise RadioLabError("INVALID_PAYLOAD", "sensor_id must be a string")
        sensor_id = sensor_id.strip().upper()
        if sensor_id.startswith("0X"):
            sensor_id = sensor_id[2:]
        if not SENSOR_ID_PATTERN.fullmatch(sensor_id):
            raise RadioLabError("INVALID_SENSOR", "sensor_id must be 6 to 8 hex digits")
        with self._lock:
            if self._session is None or self._state != "RECORDING":
                raise RadioLabError("NO_ACTIVE_SESSION", "no radio-lab session is recording")
            if session_id != self._session.session_id:
                raise RadioLabError("NO_SESSION", "session_id does not match the active session")
            if sensor_id not in self._seen:
                raise RadioLabError("UNKNOWN_SENSOR", "sensor_id has not been heard in this session")
            self._selected_sensor = sensor_id
            store = self._session
        try:
            store.append_event("sensor_selected", sensor_id=sensor_id)
            store.update_metadata(selected_sensor=sensor_id, selected_utc=self._utc())
        except OSError as error:
            raise RadioLabError("STORAGE_ERROR", str(error)) from error
        return {"session_id": store.session_id, "selected_sensor": sensor_id}

    def recent(self, session_id, after_seq=0, limit=20):
        if not isinstance(session_id, str) or not session_id:
            raise RadioLabError("INVALID_PAYLOAD", "session_id is required")
        if not isinstance(after_seq, int) or isinstance(after_seq, bool) or after_seq < 0:
            raise RadioLabError("INVALID_PAYLOAD", "after_seq must be a non-negative integer")
        if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= MAX_RECENT_LIMIT:
            raise RadioLabError("INVALID_PAYLOAD", f"limit must be between 1 and {MAX_RECENT_LIMIT}")
        with self._lock:
            if self._session is None or session_id != self._session.session_id:
                raise RadioLabError("NO_SESSION", "session_id does not match the current session")
            rows = [record for record in self._recent if record["seq"] > after_seq]
            gap = False
            if len(rows) > limit:
                rows = rows[-limit:]
                gap = True
            if self._recent and after_seq < self._recent[0]["seq"] - 1:
                gap = True
            return {
                "session_id": session_id,
                "last_seq": self._seq,
                "gap": gap,
                "rows": [_display_record(record) for record in rows],
            }

    def status(self):
        with self._lock:
            process = self._process
            store = self._session
            metadata = store.metadata() if store is not None else {}
            running = process is not None and process.poll() is None
            sensors = sorted(
                self._seen.items(),
                key=lambda item: item[1]["last_seq"],
                reverse=True,
            )[:MAX_STATUS_SENSORS]
            return {
                "state": self._state,
                "session_id": store.session_id if store is not None else None,
                "selected_sensor": self._selected_sensor,
                "reading_count": metadata.get("reading_count", self._seq),
                "tpms_count": metadata.get("tpms_count", self._tpms_count),
                "last_seq": self._seq,
                "started_utc": metadata.get("started_utc"),
                "stopped_utc": metadata.get("stopped_utc"),
                "last_error": self._last_error[:120] if self._last_error else None,
                "radio": {
                    "running": running,
                    "pid": process.pid if process is not None else None,
                    "returncode": process.poll() if process is not None else None,
                },
                "settings": {
                    "frequency_hz": self.config.frequency_hz,
                    "sample_rate": self.config.sample_rate,
                    "protocols": list(self.config.protocols),
                    "device": self.config.device,
                    "gain": self.config.gain,
                },
                "sensors": {sensor_id: dict(summary) for sensor_id, summary in sensors},
            }

    def stop(self):
        with self._lock:
            store = self._session
            process = self._process
            if store is None:
                self._state = "IDLE"
                return self.status()
            if self._state in {"COMPLETE", "ERROR"} and (
                process is None or process.poll() is not None
            ):
                return self.status()
            self._state = "STOPPING"
            self._stop_event.set()
        if process is not None:
            self._terminate_process(process)
        for thread in (self._reader_thread, self._stderr_thread):
            if thread is not None and thread.is_alive():
                thread.join(timeout=2)
        with self._lock:
            if self._state != "ERROR":
                self._state = "COMPLETE"
            self._process = None
            final_state = "error" if self._last_error else "complete"
        self._finalize_session(final_state, self._last_error)
        return self.status()

    def shutdown(self):
        try:
            self.stop()
        except Exception:
            logging.exception("Radio-lab shutdown failed")