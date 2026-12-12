"""Versioned LC150 TPMS configuration, validation and persistence.

Runtime state is never used as a source of defaults. The built-in defaults are
schema-shaped sample profiles used only when no user configuration exists.
"""

import copy
import hashlib
import json
import logging
import math
import os
import re
import subprocess
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

if __package__:
    from .tpms_limits import (
        PRESSURE_MAX_PSI,
        PRESSURE_MIN_PSI,
        TEMPERATURE_MAX_C,
        TEMPERATURE_MIN_C,
    )
else:  # Direct script execution from the daemon directory.
    from tpms_limits import (
        PRESSURE_MAX_PSI,
        PRESSURE_MIN_PSI,
        TEMPERATURE_MAX_C,
        TEMPERATURE_MIN_C,
    )

SCHEMA_VERSION = 3
MAX_CONFIG_BYTES = 1024 * 1024
DEFAULT_MONITORING = {"stale_after_sec": 10.0}
DEFAULT_RADIO = {
    "enabled": False,
    "device": "0",
    "frequency_hz": 433920000,
    "sample_rate": 250000,
    "protocols": [88],
    "gain": None,
    "rtl_433_path": "rtl_433",
    "min_sightings": 2,
    "sighting_window_sec": 150,
    "candidate_limit": 8,
}

# Asset and wheel order per layout, matching the reverted live-SDR branch
# (commit c4837fd, daemon/tpms_core.py LAYOUTS). Used only to convert that
# branch's schema_version 2 files, which omit "asset" and "wheels".
LIVE_SDR_V2_LAYOUTS = {
    "5W": {"asset": "lc150_2015", "wheels": ["FL", "FR", "RR", "RL", "SP"]},
    "4W": {"asset": "sedan", "wheels": ["FL", "FR", "RR", "RL"]},
    "2W_MOTO": {"asset": "motocross", "wheels": ["FRONT", "REAR"]},
    "2W_TRAILER": {"asset": "trailer", "wheels": ["LEFT", "RIGHT"]},
}
LIVE_SDR_V2_PROFILE_KEYS = {"name", "layout", "sensors", "thresholds"}
PROFILE_ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
SENSOR_ID_PATTERN = re.compile(r"^[0-9A-F]{6,8}$")
ASSET_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")

# Caps that keep every protocol message under MAX_NOTIFICATION_BYTES
# (tpms_protocol.py): profile.list carries every profile's id, name and layout,
# and telemetry carries the active profile's name. Raising either requires the
# Stage 5 contract test, which builds the largest allowed config, to still pass.
MAX_PROFILES = 12
# Counted in Unicode code points; each takes at most 4 bytes in UTF-8.
MAX_PROFILE_NAME_CHARS = 24

LAYOUT_WHEELS = {
    "5W": {"FL", "FR", "RR", "RL", "SP"},
    "4W": {"FL", "FR", "RR", "RL"},
    "2W_MOTO": {"FRONT", "REAR"},
    "2W_TRAILER": {"LEFT", "RIGHT"},
}

REQUIRED_THRESHOLDS = ("target_psi", "highway_low_psi", "highway_check_psi")
OPTIONAL_THRESHOLD_DEFAULTS = {
    "offroad_enabled": False,
    "offroad_target_psi": 0.0,
    "offroad_enter_psi": 0.0,
    "offroad_exit_psi": 0.0,
    "trail_min_safe_psi": 0.0,
    "trail_max_delta": 0.0,
    "temp_warn_c": 75.0,
}
NUMERIC_THRESHOLDS = set(REQUIRED_THRESHOLDS) | {
    "offroad_target_psi",
    "offroad_enter_psi",
    "offroad_exit_psi",
    "trail_min_safe_psi",
    "trail_max_delta",
    "temp_warn_c",
}
KNOWN_THRESHOLDS = set(REQUIRED_THRESHOLDS) | set(OPTIONAL_THRESHOLD_DEFAULTS) | NUMERIC_THRESHOLDS


def known_thresholds(thresholds):
    """The thresholds this version understands, for sending to a phone.

    Unknown fields stay in the stored config for newer versions, but are not
    sent: their size is not bounded by any cap.
    """
    return {key: value for key, value in (thresholds or {}).items() if key in KNOWN_THRESHOLDS}

BASE_DEFAULT_CONFIG = {
    "schema_version": SCHEMA_VERSION,
    "active_profile": "prado_150",
    "monitoring": {"stale_after_sec": 10.0},
    "radio": copy.deepcopy(DEFAULT_RADIO),
    "profiles": {
        "prado_150": {
            "name": "Land Cruiser 150",
            "layout": "5W",
            "asset": "lc150_2015",
            "wheels": ["FL", "FR", "RR", "RL", "SP"],
            "sensors": {"04D3C1": "FL", "04D3C2": "FR", "04D3C3": "RR", "04D3C4": "RL", "04D3C5": "SP"},
            "thresholds": {
                "target_psi": 35.0,
                "highway_low_psi": 28.0,
                "highway_check_psi": 31.0,
                "offroad_enabled": True,
                "offroad_target_psi": 18.0,
                "offroad_enter_psi": 24.0,
                "offroad_exit_psi": 29.0,
                "trail_min_safe_psi": 12.0,
                "trail_max_delta": 5.0,
                "temp_warn_c": 75.0,
            },
        },
        "subaru_sedan": {
            "name": "Daily Sedan",
            "layout": "4W",
            "asset": "sedan",
            "wheels": ["FL", "FR", "RR", "RL"],
            "sensors": {"01A1B1": "FL", "01A1B2": "FR", "01A1B3": "RR", "01A1B4": "RL"},
            "thresholds": {
                "target_psi": 33.0,
                "highway_low_psi": 27.0,
                "highway_check_psi": 30.0,
                "offroad_enabled": False,
                "offroad_target_psi": 0.0,
                "offroad_enter_psi": 0.0,
                "offroad_exit_psi": 0.0,
                "trail_min_safe_psi": 0.0,
                "trail_max_delta": 0.0,
                "temp_warn_c": 75.0,
            },
        },
        "moto_dirt": {
            "name": "KTM 450 Motocross",
            "layout": "2W_MOTO",
            "asset": "motocross",
            "wheels": ["FRONT", "REAR"],
            "sensors": {"02B2C1": "FRONT", "02B2C2": "REAR"},
            "thresholds": {
                "target_psi": 15.0,
                "highway_low_psi": 11.0,
                "highway_check_psi": 13.0,
                "offroad_enabled": False,
                "offroad_target_psi": 0.0,
                "offroad_enter_psi": 0.0,
                "offroad_exit_psi": 0.0,
                "trail_min_safe_psi": 0.0,
                "trail_max_delta": 0.0,
                "temp_warn_c": 75.0,
            },
        },
        "box_trailer": {
            "name": "Utility Trailer",
            "layout": "2W_TRAILER",
            "asset": "trailer",
            "wheels": ["LEFT", "RIGHT"],
            "sensors": {"03C3D1": "LEFT", "03C3D2": "RIGHT"},
            "thresholds": {
                "target_psi": 50.0,
                "highway_low_psi": 42.0,
                "highway_check_psi": 46.0,
                "offroad_enabled": False,
                "offroad_target_psi": 0.0,
                "offroad_enter_psi": 0.0,
                "offroad_exit_psi": 0.0,
                "trail_min_safe_psi": 0.0,
                "trail_max_delta": 0.0,
                "temp_warn_c": 75.0,
            },
        },
    },
}


class ConfigError(Exception):
    pass


@dataclass
class LoadResult:
    status: str
    config: dict
    message: str = ""
    path: str = ""


@dataclass
class SaveResult:
    path: str
    previous_path: str = ""


def default_config():
    return copy.deepcopy(BASE_DEFAULT_CONFIG)


def default_config_path():
    override = os.environ.get("TPMS_CONFIG_FILE")
    if override:
        return Path(override)
    boot = Path("/boot/firmware") if Path("/boot/firmware").is_dir() else Path("/boot")
    return boot / "tpms_config.json"


def _reject_constant(value):
    raise ValueError(f"non-finite JSON number: {value}")


def _no_duplicate_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def decode_config(data):
    if len(data) > MAX_CONFIG_BYTES:
        raise ConfigError("configuration exceeds size limit")
    try:
        text = data.decode("utf-8")
        parsed = json.loads(text, object_pairs_hook=_no_duplicate_keys, parse_constant=_reject_constant)
        _ensure_json_encodable(parsed)
        return parsed
    except (UnicodeDecodeError, ValueError) as error:
        raise ConfigError(f"invalid JSON: {error}") from error


def _ensure_json_encodable(value):
    """Reject values that validate but cannot be written back as JSON/UTF-8."""
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("JSON number is outside the finite float range")
    elif isinstance(value, str):
        try:
            value.encode("utf-8")
        except UnicodeEncodeError as error:
            raise ValueError("string contains an unpaired surrogate") from error
    elif isinstance(value, dict):
        for key, item in value.items():
            _ensure_json_encodable(key)
            _ensure_json_encodable(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _ensure_json_encodable(item)


def _is_number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def _validate_thresholds(thresholds, errors, profile_id):
    if not isinstance(thresholds, dict):
        errors.append(f"{profile_id}: thresholds must be an object")
        return {}
    merged = dict(OPTIONAL_THRESHOLD_DEFAULTS)
    merged.update(copy.deepcopy(thresholds))
    for key in REQUIRED_THRESHOLDS:
        if key not in thresholds:
            errors.append(f"{profile_id}: missing threshold {key}")
    for key in NUMERIC_THRESHOLDS:
        value = merged.get(key)
        if not _is_number(value):
            errors.append(f"{profile_id}: {key} must be a finite number")
        elif key == "temp_warn_c":
            if not TEMPERATURE_MIN_C <= value <= TEMPERATURE_MAX_C:
                errors.append(
                    f"{profile_id}: temp_warn_c must be between "
                    f"{TEMPERATURE_MIN_C} and {TEMPERATURE_MAX_C}"
                )
        elif not PRESSURE_MIN_PSI <= value <= PRESSURE_MAX_PSI:
            errors.append(
                f"{profile_id}: {key} must be between "
                f"{PRESSURE_MIN_PSI} and {PRESSURE_MAX_PSI}"
            )
    if errors:
        return merged
    if merged["target_psi"] <= 0:
        errors.append(f"{profile_id}: target_psi must be positive")
    if not (0 <= merged["highway_low_psi"] <= merged["highway_check_psi"] <= merged["target_psi"]):
        errors.append(f"{profile_id}: thresholds must satisfy low <= check <= target")
    if not isinstance(merged["offroad_enabled"], bool):
        errors.append(f"{profile_id}: offroad_enabled must be boolean")
    elif merged["offroad_enabled"]:
        if merged["offroad_target_psi"] <= 0 or merged["trail_min_safe_psi"] <= 0:
            errors.append(f"{profile_id}: enabled off-road thresholds must be positive")
        if not (
            merged["trail_min_safe_psi"]
            <= merged["offroad_target_psi"]
            <= merged["offroad_exit_psi"]
        ):
            errors.append(f"{profile_id}: off-road thresholds are not ordered")
        if merged["offroad_enter_psi"] < 0 or merged["trail_max_delta"] < 0:
            errors.append(f"{profile_id}: off-road limits must be non-negative")
    return merged


def normalize_sensor_id(raw):
    """Uppercase a sensor id and strip an optional 0x prefix."""
    if not isinstance(raw, str):
        return raw
    value = raw.strip().upper()
    if value.startswith("0X"):
        value = value[2:]
    return value


def classify_v2(raw):
    """Return "current" or "live_sdr" for a schema_version 2 file, or raise.

    Two different formats used version 2: this project's Stage 4 format
    (profiles carry "asset" and "wheels") and the live-SDR format (profiles
    carry only name, layout, sensors and thresholds). Anything else is not
    guessed at.
    """
    profiles = raw.get("profiles")
    if not isinstance(profiles, dict) or not profiles:
        raise ConfigError("schema_version 2 file has no profiles")
    shapes = set()
    for profile in profiles.values():
        if not isinstance(profile, dict):
            raise ConfigError("schema_version 2 profile must be an object")
        keys = set(profile)
        if {"asset", "wheels"} <= keys:
            shapes.add("current")
        elif keys <= LIVE_SDR_V2_PROFILE_KEYS and "layout" in keys:
            shapes.add("live_sdr")
        else:
            shapes.add("unknown")
    if len(shapes) != 1 or "unknown" in shapes:
        raise ConfigError("schema_version 2 file does not match a known format")
    return shapes.pop()


def convert_live_sdr_v2(raw):
    """Fill asset and wheels for a live-SDR schema_version 2 file."""
    config = copy.deepcopy(raw)
    for profile_id, profile in config["profiles"].items():
        layout = profile.get("layout")
        definition = LIVE_SDR_V2_LAYOUTS.get(layout)
        if definition is None:
            raise ConfigError(f"{profile_id}: unknown layout {layout!r}")
        profile["asset"] = definition["asset"]
        profile["wheels"] = list(definition["wheels"])
        profile.setdefault("sensors", {})
    config.setdefault("monitoring", copy.deepcopy(DEFAULT_MONITORING))
    return config


def upgrade_raw(raw):
    """Return (raw_in_current_shape, source_format) without validating."""
    if not isinstance(raw, dict):
        raise ConfigError("configuration root must be an object")
    version = raw.get("schema_version", 0)
    if not isinstance(version, int) or isinstance(version, bool):
        raise ConfigError("schema_version must be an integer")
    if version < 0:
        raise ConfigError("schema_version must not be negative")
    if version > SCHEMA_VERSION:
        raise ConfigError(f"unsupported schema_version {version}")
    if version == 2:
        shape = classify_v2(raw)
        if shape == "live_sdr":
            return convert_live_sdr_v2(raw), "live_sdr_v2"
        return copy.deepcopy(raw), "v2"
    return copy.deepcopy(raw), f"v{version}"


def _validate_radio(radio, errors):
    if not isinstance(radio, dict):
        errors.append("radio must be an object")
        return copy.deepcopy(DEFAULT_RADIO)
    merged = copy.deepcopy(DEFAULT_RADIO)
    merged.update(copy.deepcopy(radio))

    if not isinstance(merged.get("enabled"), bool):
        errors.append("radio.enabled must be boolean")

    device = merged.get("device")
    if not isinstance(device, str) or not device.strip() or len(device) > 64:
        errors.append("radio.device must be a non-empty string of at most 64 characters")

    frequency = merged.get("frequency_hz")
    if isinstance(frequency, bool) or not isinstance(frequency, int) or not 1_000_000 <= frequency <= 2_000_000_000:
        errors.append("radio.frequency_hz must be an integer between 1000000 and 2000000000")

    sample_rate = merged.get("sample_rate")
    if isinstance(sample_rate, bool) or not isinstance(sample_rate, int) or not 1 <= sample_rate <= 3_200_000:
        errors.append("radio.sample_rate must be an integer between 1 and 3200000")

    protocols = merged.get("protocols")
    if (
        not isinstance(protocols, list)
        or not protocols
        or any(isinstance(protocol, bool) or not isinstance(protocol, int) or not 1 <= protocol <= 999 for protocol in protocols)
        or len(set(protocols)) != len(protocols)
    ):
        errors.append("radio.protocols must be a non-empty list of unique integers between 1 and 999")

    gain = merged.get("gain")
    if gain is not None and (not _is_number(gain) or not -100 <= gain <= 100):
        errors.append("radio.gain must be null or a finite number between -100 and 100")

    rtl_433_path = merged.get("rtl_433_path")
    if (
        not isinstance(rtl_433_path, str)
        or not rtl_433_path.strip()
        or len(rtl_433_path) > 256
        or "\x00" in rtl_433_path
    ):
        errors.append("radio.rtl_433_path must be a non-empty path of at most 256 characters")

    min_sightings = merged.get("min_sightings")
    if (
        isinstance(min_sightings, bool)
        or not isinstance(min_sightings, int)
        or not 1 <= min_sightings <= 20
    ):
        errors.append("radio.min_sightings must be an integer between 1 and 20")

    sighting_window = merged.get("sighting_window_sec")
    if not _is_number(sighting_window) or not 1 <= sighting_window <= 3600:
        errors.append("radio.sighting_window_sec must be between 1 and 3600")

    candidate_limit = merged.get("candidate_limit")
    if (
        isinstance(candidate_limit, bool)
        or not isinstance(candidate_limit, int)
        or not 1 <= candidate_limit <= 64
    ):
        errors.append("radio.candidate_limit must be an integer between 1 and 64")
    return merged


def validate_config(raw):
    """Return a normalized config or raise ConfigError.

    Unknown fields are preserved. Structural vehicle/sensor data is never
    invented; only documented optional threshold fields receive defaults.
    Older versions are upgraded through upgrade_raw first.
    """
    config, _source = upgrade_raw(raw)
    config["schema_version"] = SCHEMA_VERSION
    errors = []

    profiles = config.get("profiles")
    if not isinstance(profiles, dict) or not profiles:
        errors.append("profiles must be a non-empty object")
        profiles = {}
    if len(profiles) > MAX_PROFILES:
        errors.append(f"at most {MAX_PROFILES} profiles are allowed, found {len(profiles)}")
    active = config.get("active_profile")
    if not isinstance(active, str) or active not in profiles:
        errors.append("active_profile must name an existing profile")

    monitoring = config.get("monitoring", {})
    if not isinstance(monitoring, dict):
        errors.append("monitoring must be an object")
    else:
        merged_monitoring = {"stale_after_sec": 10.0}
        merged_monitoring.update(copy.deepcopy(monitoring))
        stale_after = merged_monitoring.get("stale_after_sec")
        if (
            not _is_number(stale_after)
            or not 0.1 <= stale_after <= 3600
        ):
            errors.append("monitoring.stale_after_sec must be between 0.1 and 3600")
        config["monitoring"] = merged_monitoring

    radio = config.get("radio", {})
    config["radio"] = _validate_radio(radio, errors)

    normalized_profiles = {}
    for profile_id, profile in profiles.items():
        if not isinstance(profile_id, str) or not PROFILE_ID_PATTERN.fullmatch(profile_id):
            errors.append(f"invalid profile id: {profile_id!r}")
            continue
        if not isinstance(profile, dict):
            errors.append(f"{profile_id}: profile must be an object")
            continue
        normalized = copy.deepcopy(profile)
        if not isinstance(profile.get("name"), str) or not profile["name"].strip():
            errors.append(f"{profile_id}: name must be a non-empty string")
        elif len(profile["name"]) > MAX_PROFILE_NAME_CHARS:
            errors.append(f"{profile_id}: name is longer than {MAX_PROFILE_NAME_CHARS} characters")
        layout = profile.get("layout")
        if layout not in LAYOUT_WHEELS:
            errors.append(f"{profile_id}: unknown layout {layout!r}")
            continue
        asset = profile.get("asset")
        if not isinstance(asset, str) or not ASSET_PATTERN.fullmatch(asset):
            errors.append(f"{profile_id}: invalid asset")
        wheels = profile.get("wheels")
        if (
            not isinstance(wheels, list)
            or any(not isinstance(wheel, str) for wheel in wheels)
            or len(set(wheels)) != len(wheels)
            or set(wheels) != LAYOUT_WHEELS[layout]
        ):
            errors.append(f"{profile_id}: wheels do not match layout {layout}")
        sensors = profile.get("sensors")
        if not isinstance(sensors, dict):
            errors.append(f"{profile_id}: sensors must be an object")
            sensors = {}
        normalized_sensors = {}
        used_wheels = set()
        for sensor_id, position in sensors.items():
            if not isinstance(sensor_id, str):
                errors.append(f"{profile_id}: sensor id must be a string")
                continue
            normalized_id = normalize_sensor_id(sensor_id)
            if not SENSOR_ID_PATTERN.fullmatch(normalized_id):
                errors.append(f"{profile_id}: invalid sensor id {sensor_id!r}")
                continue
            if normalized_id in normalized_sensors:
                errors.append(f"{profile_id}: duplicate sensor id after case normalization")
                continue
            if not isinstance(position, str) or position not in LAYOUT_WHEELS[layout]:
                errors.append(f"{profile_id}: sensor {sensor_id!r} has invalid wheel {position!r}")
                continue
            if position in used_wheels:
                errors.append(f"{profile_id}: multiple sensors assigned to {position}")
                continue
            normalized_sensors[normalized_id] = position
            used_wheels.add(position)
        normalized["sensors"] = normalized_sensors
        normalized["thresholds"] = _validate_thresholds(profile.get("thresholds"), errors, profile_id)
        normalized_profiles[profile_id] = normalized

    config["profiles"] = normalized_profiles
    try:
        _ensure_json_encodable(config)
    except ValueError as error:
        errors.append(str(error))
    if errors:
        raise ConfigError("; ".join(errors))
    return config


class NullMountController:
    @contextmanager
    def writable(self):
        yield


def _decode_mount_field(field):
    # /proc/self/mounts writes space, tab, newline and backslash as \ooo octal.
    return re.sub(r"\\([0-7]{3})", lambda match: chr(int(match.group(1), 8)), field)


def _read_proc_mounts():
    with open("/proc/self/mounts", encoding="utf-8") as handle:
        return handle.read()


class BootMountController:
    """Makes a read-only boot partition writable for the duration of a write.

    The partition is remounted read-write only when it is currently mounted
    read-only, and only in that case remounted read-only afterwards, so a
    partition the operator left writable stays writable. A failed read-write
    remount raises OSError before anything is written. A failed read-only
    remount after the write is logged; the write itself has already completed.
    """

    def __init__(self, boot_dir, mounts_reader=_read_proc_mounts, runner=subprocess.run):
        self.boot_dir = str(boot_dir)
        self.mounts_reader = mounts_reader
        self.runner = runner

    def _mount_options(self):
        """Options of the visible mount at boot_dir, or None if it is not a mount point."""
        options = None
        for line in self.mounts_reader().splitlines():
            fields = line.split()
            if len(fields) >= 4 and _decode_mount_field(fields[1]) == self.boot_dir:
                # A later line for the same mount point covers the earlier ones.
                options = fields[3].split(",")
        return options

    def _remount(self, mode):
        return self.runner(
            ["mount", "-o", f"remount,{mode}", self.boot_dir],
            check=False,
            capture_output=True,
            text=True,
        )

    @contextmanager
    def writable(self):
        options = self._mount_options()
        was_read_only = options is not None and "ro" in options
        if was_read_only:
            result = self._remount("rw")
            if result.returncode != 0:
                detail = (result.stderr or "").strip()
                raise OSError(f"could not remount {self.boot_dir} read-write: {detail}")
        try:
            yield
        finally:
            if was_read_only:
                result = self._remount("ro")
                if result.returncode != 0:
                    detail = (result.stderr or "").strip()
                    logging.error("Could not remount %s read-only: %s", self.boot_dir, detail)


class ConfigStore:
    def __init__(self, path=None, mount_controller=None, clock=None):
        self.path = Path(path) if path is not None else default_config_path()
        if mount_controller is not None:
            self.mount = mount_controller
        elif str(self.path).startswith("/boot/"):
            self.mount = BootMountController(self.path.parent)
        else:
            self.mount = NullMountController()
        self.clock = clock or (lambda: datetime.now(timezone.utc))

    def _read_bytes(self):
        return self.path.read_bytes()

    def _decode_and_validate(self, data):
        raw = decode_config(data)
        config = validate_config(raw)
        return config

    def load(self):
        if not self.path.exists():
            return LoadResult("missing", default_config(), "configuration does not exist", str(self.path))
        try:
            data = self._read_bytes()
        except OSError as error:
            return LoadResult("io_error", default_config(), str(error), str(self.path))
        try:
            raw = decode_config(data)
        except ConfigError as error:
            return LoadResult("corrupt", default_config(), str(error), str(self.path))
        version = raw.get("schema_version", 0) if isinstance(raw, dict) else None
        if isinstance(version, int) and not isinstance(version, bool) and version > SCHEMA_VERSION:
            return LoadResult(
                "unsupported_schema",
                default_config(),
                f"unsupported schema_version {version}",
                str(self.path),
            )
        try:
            config = validate_config(raw)
        except ConfigError as error:
            return LoadResult("invalid", default_config(), str(error), str(self.path))
        status = "ok" if version == SCHEMA_VERSION else "legacy"
        return LoadResult(status, config, "", str(self.path))

    def _fsync_directory(self):
        flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
        try:
            descriptor = os.open(self.path.parent, flags)
        except OSError:
            return
        try:
            os.fsync(descriptor)
        except OSError:
            pass
        finally:
            os.close(descriptor)

    def _atomic_write(self, path, data):
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
        if temporary.exists():
            temporary.unlink()
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, path)
            self._fsync_directory()
        finally:
            if temporary.exists():
                temporary.unlink()

    def _valid_existing_bytes(self):
        data = self._read_bytes()
        raw = decode_config(data)
        if not isinstance(raw, dict):
            raise ConfigError("existing configuration is not an object")
        version = raw.get("schema_version", 0)
        if isinstance(version, int) and not isinstance(version, bool) and version > SCHEMA_VERSION:
            raise ConfigError(f"existing configuration uses schema_version {version}")
        validate_config(raw)
        return data

    def save(self, config):
        validated = validate_config(config)
        try:
            payload = (json.dumps(validated, indent=2, ensure_ascii=False, allow_nan=False) + "\n").encode("utf-8")
        except (TypeError, ValueError) as error:
            raise ConfigError(f"configuration cannot be encoded: {error}") from error
        previous_path = ""
        with self.mount.writable():
            if self.path.exists():
                try:
                    previous = self._valid_existing_bytes()
                except (ConfigError, OSError) as error:
                    raise ConfigError(f"refusing to overwrite an invalid existing config: {error}") from error
                previous_target = self.path.with_name(self.path.name + ".previous")
                self._atomic_write(previous_target, previous)
                previous_path = str(previous_target)
            self._atomic_write(self.path, payload)
        return SaveResult(str(self.path), previous_path)

    def ensure_initialized(self):
        if self.path.exists():
            return None
        return self.save(default_config())

    def preserve_damaged(self, status):
        """Keep a copy of a damaged configuration and leave the original in place.

        The original stays where it is, so every later load reports the same
        fault and save() keeps refusing to overwrite it; moving it away would
        make the next start see a missing file and write the defaults. The copy
        is named <name>.<label>-<first-seen UTC time>-<content hash>. Content
        that already has a copy is not copied again, so restarts add no files.
        Returns the copy's path, or None when there is no file to preserve.
        """
        if not self.path.is_file():
            return None
        data = self._read_bytes()
        label = {
            "corrupt": "corrupt",
            "invalid": "invalid",
            "unsupported_schema": "future",
            "io_error": "unreadable",
        }.get(status, "damaged")
        digest = hashlib.sha256(data).hexdigest()[:16]
        for existing in sorted(self.path.parent.glob(f"{self.path.name}.{label}-*-{digest}")):
            if existing.is_file() and existing.read_bytes() == data:
                return existing
        timestamp = self.clock().strftime("%Y%m%dT%H%M%SZ")
        destination = self.path.with_name(f"{self.path.name}.{label}-{timestamp}-{digest}")
        with self.mount.writable():
            self._atomic_write(destination, data)
        return destination
