"""Pure TPMS domain logic, protocol v2 builders, and state engine.

No D-Bus, GLib, or wall-clock time.time() calls are permitted in this module.
"""

import copy
import json
import logging
import re
import statistics

try:
    from . import tuning
except ImportError:
    import tuning

PROTO = 2

LAYOUTS = {
    "5W": {
        "label": "5-Wheel (4 + Spare)",
        "asset": "lc150_2015",
        "wheels": ["FL", "FR", "RR", "RL", "SP"],
        "non_rotating": ["SP"],
        "offroad_capable": True,
        "rotations": {
            "FRONT_REAR": {"FL": "RL", "RL": "FL", "FR": "RR", "RR": "FR"},
            "X_CROSS": {"FL": "RR", "RR": "FL", "FR": "RL", "RL": "FR"},
            "FIVE_WHEEL": {"SP": "FR", "FR": "RR", "RR": "RL", "RL": "FL", "FL": "SP"},
        },
    },
    "4W": {
        "label": "4-Wheel (Standard Passenger)",
        "asset": "sedan",
        "wheels": ["FL", "FR", "RR", "RL"],
        "non_rotating": [],
        "offroad_capable": False,
        "rotations": {
            "FRONT_REAR": {"FL": "RL", "RL": "FL", "FR": "RR", "RR": "FR"},
            "X_CROSS": {"FL": "RR", "RR": "FL", "FR": "RL", "RL": "FR"},
        },
    },
    "2W_MOTO": {
        "label": "2-Wheel (Motorcycle / Dirt Bike)",
        "asset": "motocross",
        "wheels": ["FRONT", "REAR"],
        "non_rotating": [],
        "offroad_capable": False,
        "rotations": {},
    },
    "2W_TRAILER": {
        "label": "2-Wheel (Axle Trailer)",
        "asset": "trailer",
        "wheels": ["LEFT", "RIGHT"],
        "non_rotating": [],
        "offroad_capable": False,
        "rotations": {},
    },
}

DEFAULT_LC150_THRESHOLDS = {
    "target_psi": 35.0,
    "highway_check_psi": 31.0,
    "highway_low_psi": 28.0,
    "temp_warn_c": 75.0,
    "offroad_enabled": True,
    "offroad_target_psi": 18.0,
    "offroad_enter_psi": 24.0,
    "offroad_exit_psi": 29.0,
    "trail_min_safe_psi": 12.0,
    "trail_max_delta": 5.0,
}

_MANUAL_ID_RE = re.compile(r"^[0-9A-F]{6,8}$")

_SEVERITY = {
    "OK": 0,
    "STALE": 1,
    "NO_THRESHOLD": 2,
    "WARN": 3,
    "ALERT": 4,
}


def default_thresholds(layout, target_psi):
    """Build default thresholds for a new profile."""
    target = float(target_psi)
    offroad_capable = bool(LAYOUTS.get(layout, LAYOUTS["5W"])["offroad_capable"])
    if offroad_capable:
        return {
            "target_psi": target,
            "highway_check_psi": round(0.9 * target, 1),
            "highway_low_psi": round(0.8 * target, 1),
            "temp_warn_c": 75.0,
            "offroad_enabled": True,
            "offroad_target_psi": DEFAULT_LC150_THRESHOLDS["offroad_target_psi"],
            "offroad_enter_psi": DEFAULT_LC150_THRESHOLDS["offroad_enter_psi"],
            "offroad_exit_psi": DEFAULT_LC150_THRESHOLDS["offroad_exit_psi"],
            "trail_min_safe_psi": DEFAULT_LC150_THRESHOLDS["trail_min_safe_psi"],
            "trail_max_delta": DEFAULT_LC150_THRESHOLDS["trail_max_delta"],
        }
    return {
        "target_psi": target,
        "highway_check_psi": round(0.9 * target, 1),
        "highway_low_psi": round(0.8 * target, 1),
        "temp_warn_c": 75.0,
        "offroad_enabled": False,
        "offroad_target_psi": 0.0,
        "offroad_enter_psi": 0.0,
        "offroad_exit_psi": 0.0,
        "trail_min_safe_psi": 0.0,
        "trail_max_delta": 0.0,
    }


def validate_thresholds(t, layout=None):
    """Validate a threshold dict; returns a list of error strings (empty if valid)."""
    errors = []
    if not isinstance(t, dict):
        return ["thresholds must be an object"]

    def _num(key):
        val = t.get(key)
        if val is None or isinstance(val, bool):
            return None
        try:
            return float(val)
        except (TypeError, ValueError):
            return None

    target = _num("target_psi")
    check = _num("highway_check_psi")
    low = _num("highway_low_psi")
    temp_warn = _num("temp_warn_c")

    if target is None or target <= 0:
        errors.append("target_psi must be > 0")
    if low is None or check is None or target is None or not (0 < low < check < target):
        errors.append("must satisfy 0 < highway_low_psi < highway_check_psi < target_psi")
    if temp_warn is None or temp_warn <= 0:
        errors.append("temp_warn_c must be > 0")

    offroad_enabled = bool(t.get("offroad_enabled", False))
    if offroad_enabled:
        if layout is not None and not LAYOUTS.get(layout, {}).get("offroad_capable", False):
            errors.append(f"offroad_enabled is not supported for layout {layout}")
        floor = _num("trail_min_safe_psi")
        or_target = _num("offroad_target_psi")
        or_enter = _num("offroad_enter_psi")
        or_exit = _num("offroad_exit_psi")
        max_delta = _num("trail_max_delta")

        if floor is None or or_target is None or not (0 < floor < or_target):
            errors.append("must satisfy 0 < trail_min_safe_psi < offroad_target_psi")
        if or_enter is None or or_exit is None or not (or_enter < or_exit):
            errors.append("must satisfy offroad_enter_psi < offroad_exit_psi")
        if max_delta is None or max_delta < 0:
            errors.append("trail_max_delta must be >= 0")

    return errors


def default_config():
    """Return a fresh deep copy of the v2 default config."""
    return copy.deepcopy({
        "schema_version": 2,
        "active_profile": "lc150",
        "profiles": {
            "lc150": {
                "name": "Land Cruiser 150",
                "layout": "5W",
                "sensors": {},
                "thresholds": copy.deepcopy(DEFAULT_LC150_THRESHOLDS),
            }
        },
    })


def normalize_id(raw):
    """Normalize a sensor id to uppercase hex without leading 0X."""
    if raw is None:
        return None
    s = str(raw).strip().upper()
    if s.startswith("0X"):
        s = s[2:]
    return s if s else None


def is_valid_manual_id(raw):
    """Return True if raw normalizes to a 6-8 character hex string."""
    nid = normalize_id(raw)
    return bool(nid and _MANUAL_ID_RE.match(nid))


def make_profile_id(name, existing_ids):
    """Generate a unique ASCII profile id from a vehicle name."""
    existing = set(existing_ids or ())
    base = re.sub(r"[^a-z0-9]+", "_", str(name or "").lower()).strip("_")
    if not base:
        base = "vehicle"
    if base not in existing:
        return base
    n = 2
    while f"{base}_{n}" in existing:
        n += 1
    return f"{base}_{n}"


def migrate_config(raw):
    """Migrate a parsed config dict to schema_version 2 and return (config, config_error)."""
    if not isinstance(raw, dict) or not isinstance(raw.get("profiles"), dict) or not raw["profiles"]:
        return default_config(), "config missing profiles; using defaults"

    cfg = copy.deepcopy(raw)
    cfg["schema_version"] = 2
    errors = []

    migrated_profiles = {}
    for pid, prof in cfg["profiles"].items():
        if not isinstance(prof, dict):
            continue
        layout = prof.get("layout") or "5W"
        if layout not in LAYOUTS:
            layout = "5W"
        name = str(prof.get("name") or pid)

        # Normalize sensors
        norm_sensors = {}
        for s_raw, wheel in (prof.get("sensors") or {}).items():
            nid = normalize_id(s_raw)
            if nid and wheel in LAYOUTS[layout]["wheels"]:
                norm_sensors[nid] = wheel

        # Fill missing threshold keys from default_thresholds
        raw_th = prof.get("thresholds") if isinstance(prof.get("thresholds"), dict) else {}
        target_seed = raw_th.get("target_psi", 35.0)
        try:
            target_seed = float(target_seed)
            if target_seed <= 0:
                target_seed = 35.0
        except (TypeError, ValueError):
            target_seed = 35.0

        base_th = default_thresholds(layout, target_seed)
        merged_th = dict(base_th)
        merged_th.update(raw_th)

        th_errs = validate_thresholds(merged_th, layout=layout)
        if th_errs:
            errors.append(f"{pid}: {'; '.join(th_errs)}")

        migrated_profiles[pid] = {
            "name": name,
            "layout": layout,
            "sensors": norm_sensors,
            "thresholds": merged_th,
        }

    if not migrated_profiles:
        return default_config(), "no valid profiles found; using defaults"

    cfg["profiles"] = migrated_profiles
    if cfg.get("active_profile") not in migrated_profiles:
        cfg["active_profile"] = next(iter(migrated_profiles.keys()))

    config_error = "; ".join(errors) if errors else None
    return cfg, config_error


def load_config_file(path, exists_fn, read_fn, write_fn, rename_corrupt_fn, utc_stamp):
    """Load, migrate, or recover a config file.

    Returns (config_dict, config_error_or_None).
    On corrupt JSON, renames the file and returns an in-memory default without writing.
    """
    if not exists_fn(path):
        cfg = default_config()
        write_fn(cfg)
        return cfg, None

    try:
        raw_text = read_fn(path)
        parsed = json.loads(raw_text)
    except Exception:
        corrupt_path = f"{path}.corrupt-{utc_stamp}"
        rename_corrupt_fn(path, corrupt_path)
        return default_config(), f"Corrupt config saved to {corrupt_path}; using defaults"

    return migrate_config(parsed)


def normalize_tpms_frame(raw, now):
    """Normalize a raw rtl_433 JSON dict into an internal TPMS frame."""
    if not isinstance(raw, dict) or raw.get("type") != "TPMS":
        return None
    sensor_id = normalize_id(raw.get("id"))
    if not sensor_id:
        return None

    if "pressure_kPa" in raw and raw["pressure_kPa"] is not None:
        psi = float(raw["pressure_kPa"]) / 6.89476
    elif "pressure_PSI" in raw and raw["pressure_PSI"] is not None:
        psi = float(raw["pressure_PSI"])
    elif "pressure_bar" in raw and raw["pressure_bar"] is not None:
        psi = float(raw["pressure_bar"]) * 14.5038
    else:
        return None

    temp = float(raw["temperature_C"]) if raw.get("temperature_C") is not None else None
    rssi = float(raw["rssi"]) if raw.get("rssi") is not None else None

    if "battery_ok" not in raw or raw["battery_ok"] is None:
        battery = "UNKNOWN"
    elif raw["battery_ok"] in (1, True):
        battery = "OK"
    elif raw["battery_ok"] in (0, False):
        battery = "LOW"
    else:
        battery = "UNKNOWN"

    return {
        "id": sensor_id,
        "model": raw.get("model"),
        "psi": psi,
        "temp": temp,
        "rssi": rssi,
        "battery": battery,
        "sensor_status": raw.get("status"),
        "t": now,
    }


def evaluate_tires(profile, tires, mode, now):
    """Evaluate status and reasons for every wheel in profile."""
    layout_info = LAYOUTS[profile["layout"]]
    non_rotating = set(layout_info["non_rotating"])
    th = profile.get("thresholds") or {}
    rev_sensors = {w: sid for sid, w in (profile.get("sensors") or {}).items()}

    results = {}
    fresh_road_psi = {}

    for wheel in layout_info["wheels"]:
        sid = rev_sensors.get(wheel)
        if not sid:
            results[wheel] = {"status": "UNPAIRED", "reasons": []}
            continue

        td = tires.get(wheel) or {}
        if td.get("last_seen") is None or td.get("psi") is None:
            results[wheel] = {"status": "NO_SIGNAL", "reasons": []}
            continue

        psi = td["psi"]
        temp = td.get("temp")
        last_seen = td["last_seen"]
        reasons = []
        status = "OK"

        def _escalate(new_status):
            nonlocal status
            if _SEVERITY[new_status] > _SEVERITY[status]:
                status = new_status

        if mode == "OFFROAD":
            floor = th.get("trail_min_safe_psi")
            if floor is None or floor <= 0:
                _escalate("NO_THRESHOLD")
            elif psi <= floor:
                _escalate("ALERT")
                reasons.append("BELOW_FLOOR")
        else:
            low = th.get("highway_low_psi")
            check = th.get("highway_check_psi")
            if low is None or low <= 0 or check is None or check <= 0:
                _escalate("NO_THRESHOLD")
            elif psi <= low:
                _escalate("ALERT")
                reasons.append("LOW")
            elif psi <= check:
                _escalate("WARN")
                reasons.append("CHECK")

        temp_warn = th.get("temp_warn_c")
        if temp_warn is None or temp_warn <= 0:
            reasons.append("NO_TEMP_THRESHOLD")
        elif temp is not None and temp >= temp_warn:
            _escalate("ALERT")
            reasons.append("HOT")

        is_stale = (wheel not in non_rotating) and ((now - last_seen) > tuning.STALE_AFTER_S)
        if is_stale:
            _escalate("STALE")
            reasons.append("STALE")
        elif wheel not in non_rotating:
            fresh_road_psi[wheel] = psi

        results[wheel] = {"status": status, "reasons": reasons}

    # Off-road spread warning (D4) among fresh, non-stale road wheels
    if mode == "OFFROAD" and len(fresh_road_psi) >= 2:
        max_delta = th.get("trail_max_delta")
        if max_delta is not None and max_delta > 0:
            min_psi = min(fresh_road_psi.values())
            max_psi = max(fresh_road_psi.values())
            if (max_psi - min_psi) > max_delta:
                for wheel, psi in fresh_road_psi.items():
                    if psi == min_psi or psi == max_psi:
                        if _SEVERITY["WARN"] > _SEVERITY[results[wheel]["status"]]:
                            results[wheel]["status"] = "WARN"
                        if "SPREAD" not in results[wheel]["reasons"]:
                            results[wheel]["reasons"].append("SPREAD")

    return results


class HeardRegistry:
    """Tracks all TPMS sensors heard over RF, whether paired or not."""

    def __init__(self):
        self.entries = {}
        self._last_sent_at = None
        self._dirty = False

    def prune(self, now):
        expired = [
            sid for sid, e in self.entries.items()
            if (now - e["last_seen"]) > tuning.HEARD_TTL_S
        ]
        for sid in expired:
            del self.entries[sid]
            self._dirty = True

    def record(self, frame, now, wheel_label=None):
        """Record a normalized frame.

        Returns (is_duplicate, prev_last_seen).
        """
        self.prune(now)
        sid = frame["id"]
        existing = self.entries.get(sid)
        prev_last_seen = existing["last_seen"] if existing else None

        if existing is not None:
            within_dup = (now - existing["last_seen"]) <= tuning.DUP_WINDOW_S
            same_psi = existing["psi"] == frame["psi"]
            same_temp = existing["temp"] == frame["temp"]
            if within_dup and same_psi and same_temp:
                existing["last_seen"] = now
                if frame["rssi"] is not None:
                    existing["rssi"] = frame["rssi"]
                return True, prev_last_seen

            existing["model"] = frame["model"]
            existing["psi"] = frame["psi"]
            existing["temp"] = frame["temp"]
            existing["rssi"] = frame["rssi"]
            existing["battery"] = frame["battery"]
            existing["sensor_status"] = frame["sensor_status"]
            existing["last_seen"] = now
            existing["frames"] += 1
        else:
            self.entries[sid] = {
                "model": frame["model"],
                "psi": frame["psi"],
                "temp": frame["temp"],
                "rssi": frame["rssi"],
                "battery": frame["battery"],
                "sensor_status": frame["sensor_status"],
                "first_seen": now,
                "last_seen": now,
                "frames": 1,
            }

        self._dirty = True
        temp_str = f"{frame['temp']:.1f}" if frame["temp"] is not None else "None"
        rssi_str = f"{frame['rssi']:.1f}" if frame["rssi"] is not None else "None"
        logging.info(
            "HEARD id=%s model=%s psi=%.2f temp=%s rssi=%s wheel=%s",
            sid,
            frame["model"],
            frame["psi"],
            temp_str,
            rssi_str,
            wheel_label or "unpaired",
        )
        return False, prev_last_seen

    def should_send(self, now):
        if not self._dirty:
            return False
        if self._last_sent_at is not None and (now - self._last_sent_at) < tuning.HEARD_MIN_INTERVAL_S:
            return False
        return True

    def build_message(self, now, active_profile):
        self.prune(now)
        sensors_map = (active_profile or {}).get("sensors") or {}
        ordered = sorted(
            self.entries.items(),
            key=lambda kv: kv[1]["last_seen"],
            reverse=True,
        )[: tuning.HEARD_MAX_SENT]

        sensors_out = []
        for sid, e in ordered:
            sensors_out.append({
                "sensor_id": sid,
                "model": e["model"],
                "psi": round(e["psi"], 2),
                "temp": round(e["temp"], 1) if e["temp"] is not None else None,
                "rssi": round(e["rssi"], 1) if e["rssi"] is not None else None,
                "battery": e["battery"],
                "age_sec": int(max(0, now - e["last_seen"])),
                "wheel": sensors_map.get(sid),
            })

        self._last_sent_at = now
        self._dirty = False
        return {"t": "heard", "proto": PROTO, "sensors": sensors_out}


class PairingWizard:
    """Wake-aware, confirmation-based pairing wizard."""

    def __init__(self):
        self.active = False
        self.profile_id = None
        self.wheels = []
        self.step = 0
        self.bonded = {}
        self.rejected = set()
        self.last_activity = 0.0
        self._frames = {}  # sid -> list of (t, psi, rssi, woke_from_silence)

    def start(self, profile_id, layout, now):
        self.active = True
        self.profile_id = profile_id
        self.wheels = list(LAYOUTS[layout]["wheels"])
        self.step = 0
        self.bonded = {}
        self.rejected = set()
        self.last_activity = now
        self._frames = {}

    def on_frame(self, frame, prev_last_seen, now):
        if not self.active:
            return
        sid = frame["id"]
        hist = self._frames.setdefault(sid, [])
        cutoff = now - tuning.WIZARD_CANDIDATE_LOOKBACK_S
        hist[:] = [item for item in hist if item[0] >= cutoff]

        if not hist:
            woke = (prev_last_seen is None) or ((now - prev_last_seen) > tuning.WIZARD_QUIET_BEFORE_S)
        else:
            woke = hist[0][3]

        hist.append((now, frame["psi"], frame["rssi"], woke))

    def confirm(self, sensor_id, now):
        if not self.active:
            return False, "wizard not active"
        nid = normalize_id(sensor_id)
        if not nid:
            return False, "invalid sensor id"
        if self.step >= len(self.wheels):
            return False, "wizard already complete"
        wheel = self.wheels[self.step]
        self.bonded[nid] = wheel
        self.step += 1
        self.last_activity = now
        completed = self.step >= len(self.wheels)
        return True, completed

    def reject(self, sensor_id, now):
        if not self.active:
            return False, "wizard not active"
        nid = normalize_id(sensor_id)
        if not nid:
            return False, "invalid sensor id"
        self.rejected.add(nid)
        self.last_activity = now
        return True, None

    def skip(self, now):
        if not self.active:
            return False, "wizard not active"
        self.step += 1
        self.last_activity = now
        completed = self.step >= len(self.wheels)
        return True, completed

    def cancel(self, reason="cancelled"):
        was_active = self.active
        self.active = False
        self.profile_id = None
        self.wheels = []
        self.step = 0
        self.bonded = {}
        self.rejected = set()
        self._frames = {}
        if was_active:
            logging.info("Wizard cancelled (%s)", reason)
        return was_active

    def tick(self, now):
        if self.active and (now - self.last_activity) >= tuning.WIZARD_IDLE_TIMEOUT_S:
            self.cancel("idle_timeout")
            return True
        return False

    def candidates(self, now):
        if not self.active:
            return []
        cutoff = now - tuning.WIZARD_CANDIDATE_LOOKBACK_S
        qualified_list = []
        unqualified_list = []

        for sid, hist in list(self._frames.items()):
            hist[:] = [item for item in hist if item[0] >= cutoff]
            if not hist:
                del self._frames[sid]
                continue
            if sid in self.bonded or sid in self.rejected:
                continue

            first_psi = hist[0][1]
            last_psi = hist[-1][1]
            min_psi = min(item[1] for item in hist)
            drop_psi = first_psi - min_psi
            rssis = [item[2] for item in hist if item[2] is not None]
            med_rssi = statistics.median(rssis) if rssis else None
            age_sec = int(max(0, now - hist[-1][0]))
            woke = bool(hist[0][3])
            frames_cnt = len(hist)

            qualified = (frames_cnt >= tuning.WIZARD_MIN_FRAMES) and (
                (drop_psi >= tuning.WIZARD_MIN_DROP_PSI) or woke
            )

            entry = {
                "sensor_id": sid,
                "frames": frames_cnt,
                "first_psi": round(first_psi, 2),
                "min_psi": round(min_psi, 2),
                "last_psi": round(last_psi, 2),
                "drop_psi": round(drop_psi, 2),
                "rssi": round(med_rssi, 1) if med_rssi is not None else None,
                "age_sec": age_sec,
                "woke_from_silence": woke,
                "qualified": qualified,
                "proposed": False,
                "_sort_drop": drop_psi,
                "_sort_rssi": med_rssi if med_rssi is not None else -999.0,
            }
            if qualified:
                qualified_list.append(entry)
            else:
                unqualified_list.append(entry)

        qualified_list.sort(key=lambda x: (x["_sort_drop"], x["_sort_rssi"]), reverse=True)
        unqualified_list.sort(key=lambda x: (x["_sort_drop"], x["_sort_rssi"]), reverse=True)

        if qualified_list:
            qualified_list[0]["proposed"] = True

        combined = qualified_list + unqualified_list
        for item in combined:
            del item["_sort_drop"]
            del item["_sort_rssi"]
        return combined


class RxLineBuffer:
    """Byte-safe newline-delimited BLE RX buffer."""

    def __init__(self, max_bytes=None):
        self.max_bytes = max_bytes if max_bytes is not None else tuning.RX_BUFFER_MAX_BYTES
        self._buf = bytearray()

    def feed(self, chunk):
        """Append raw bytes and return a list of decoded UTF-8 lines."""
        self._buf.extend(chunk)
        lines = []
        while True:
            idx = self._buf.find(b"\n")
            if idx < 0:
                if len(self._buf) > self.max_bytes:
                    logging.warning("BLE RX buffer exceeded %d bytes without newline; discarding", self.max_bytes)
                    self._buf.clear()
                break
            raw_line = bytes(self._buf[:idx])
            del self._buf[: idx + 1]
            line = raw_line.decode("utf-8", errors="replace").strip()
            if line:
                lines.append(line)
        return lines


class Outbox:
    """Single-sender main-loop outbox that builds messages at send time."""

    def __init__(self, send_chunk_fn, schedule_idle_fn, schedule_timeout_fn, builders, chunk_bytes=None):
        self._send_chunk = send_chunk_fn
        self._schedule_idle = schedule_idle_fn
        self._schedule_timeout = schedule_timeout_fn
        self._builders = builders
        self.chunk_bytes = chunk_bytes or tuning.CHUNK_BYTES_DEFAULT
        self._dirty_config = False
        self._dirty_wizard = False
        self._dirty_state = False
        self._dirty_heard = False
        self._acks = []
        self._idle_scheduled = False
        self._sending = False
        self._current_bytes = b""
        self._offset = 0
        self._mtu_logged = False

    def update_mtu(self, mtu):
        new_chunk = max(tuning.CHUNK_BYTES_DEFAULT, min(tuning.CHUNK_BYTES_MAX, int(mtu) - 3))
        if not self._mtu_logged or new_chunk != self.chunk_bytes:
            self.chunk_bytes = new_chunk
            self._mtu_logged = True
            logging.info("BLE notification chunk size set to %d bytes (mtu=%s)", self.chunk_bytes, mtu)

    def _request_pump(self):
        if not self._idle_scheduled and not self._sending:
            self._idle_scheduled = True
            self._schedule_idle(self._pump)

    def post_ack(self, cmd, ok, error=None, **extra):
        msg = {"t": "ack", "proto": PROTO, "cmd": cmd, "ok": bool(ok), "error": error}
        msg.update(extra)
        self._acks.append(msg)
        self._request_pump()

    def post_config(self):
        self._dirty_config = True
        self._request_pump()

    def post_wizard(self):
        self._dirty_wizard = True
        self._request_pump()

    def post_state(self):
        self._dirty_state = True
        self._request_pump()

    def post_heard(self):
        self._dirty_heard = True
        self._request_pump()

    def _next_message(self):
        if self._acks:
            return self._acks.pop(0)
        if self._dirty_config:
            self._dirty_config = False
            return self._builders["config"]()
        if self._dirty_wizard:
            self._dirty_wizard = False
            return self._builders["wizard"]()
        if self._dirty_state:
            self._dirty_state = False
            return self._builders["state"]()
        if self._dirty_heard:
            self._dirty_heard = False
            return self._builders["heard"]()
        return None

    def _pump(self):
        self._idle_scheduled = False
        if self._sending:
            return False
        msg = self._next_message()
        if msg is None:
            return False
        payload = (json.dumps(msg, separators=(",", ":"), ensure_ascii=False) + "\n").encode("utf-8")
        self._current_bytes = payload
        self._offset = 0
        self._sending = True
        self._send_next_chunk()
        return False

    def _send_next_chunk(self):
        if self._offset >= len(self._current_bytes):
            self._sending = False
            self._current_bytes = b""
            self._offset = 0
            if self._acks or self._dirty_config or self._dirty_wizard or self._dirty_state or self._dirty_heard:
                self._request_pump()
            return False
        chunk = self._current_bytes[self._offset : self._offset + self.chunk_bytes]
        self._offset += self.chunk_bytes
        ok = self._send_chunk(chunk)
        if ok is False:
            self._sending = False
            self._current_bytes = b""
            self._offset = 0
            return False
        if self._offset < len(self._current_bytes):
            self._schedule_timeout(tuning.CHUNK_INTERVAL_MS, self._send_next_chunk)
        else:
            self._sending = False
            self._current_bytes = b""
            self._offset = 0
            if self._acks or self._dirty_config or self._dirty_wizard or self._dirty_state or self._dirty_heard:
                self._request_pump()
        return False


class TpmsEngine:
    """Core state machine for profiles, monitoring, drive mode, wizard, and protocol v2."""

    def __init__(self, config_data=None, config_error=None, build_id="unknown", persist_fn=None):
        self.config = config_data if config_data is not None else default_config()
        self.config_error = config_error
        self.build_id = build_id
        self._persist_fn = persist_fn
        self.mode = "HIGHWAY"
        self.mode_source = "AUTO"
        self.heard = HeardRegistry()
        self.wizard = PairingWizard()
        self.tires = {}
        self.seq = 0
        self.sdr_healthy = False
        self.sdr_last_output_at = None
        self.sdr_last_error = None
        self.reset_tires()

    @property
    def app_state(self):
        return "WIZARD" if self.wizard.active else "MONITOR"

    def active_profile_id(self):
        return self.config["active_profile"]

    def active_profile(self):
        return self.config["profiles"][self.config["active_profile"]]

    def _persist(self):
        if self._persist_fn:
            self._persist_fn(self.config)

    def reset_tires(self):
        prof = self.active_profile()
        layout_info = LAYOUTS[prof["layout"]]
        rev_sensors = {w: sid for sid, w in (prof.get("sensors") or {}).items()}
        self.tires = {}
        for w in layout_info["wheels"]:
            sid = rev_sensors.get(w)
            entry = self.heard.entries.get(sid) if sid else None
            if entry:
                self.tires[w] = {
                    "psi": entry["psi"],
                    "temp": entry["temp"],
                    "sensor_id": sid,
                    "rssi": entry["rssi"],
                    "battery": entry["battery"],
                    "sensor_status": entry["sensor_status"],
                    "last_seen": entry["last_seen"],
                }
            else:
                self.tires[w] = {
                    "psi": None,
                    "temp": None,
                    "sensor_id": sid,
                    "rssi": None,
                    "battery": "UNKNOWN",
                    "sensor_status": None,
                    "last_seen": None,
                }

    def _update_auto_mode(self, now):
        if self.mode_source != "AUTO":
            return False
        prof = self.active_profile()
        th = prof.get("thresholds") or {}
        if not th.get("offroad_enabled", False):
            return False
        non_rotating = set(LAYOUTS[prof["layout"]]["non_rotating"])
        fresh_road = []
        for w, td in self.tires.items():
            if w in non_rotating:
                continue
            if td["psi"] is not None and td["last_seen"] is not None:
                if (now - td["last_seen"]) <= tuning.STALE_AFTER_S:
                    fresh_road.append(td["psi"])
        if not fresh_road:
            return False
        avg_psi = sum(fresh_road) / len(fresh_road)
        enter_psi = th.get("offroad_enter_psi", 24.0)
        exit_psi = th.get("offroad_exit_psi", 29.0)
        if self.mode == "HIGHWAY" and avg_psi <= enter_psi:
            self.mode = "OFFROAD"
            return True
        if self.mode == "OFFROAD" and avg_psi >= exit_psi:
            self.mode = "HIGHWAY"
            return True
        return False

    def on_tpms_frame(self, raw, now):
        """Process a raw rtl_433 dict. Returns dict of flags: state, wizard, heard."""
        frame = normalize_tpms_frame(raw, now)
        if frame is None:
            return {"state": False, "wizard": False, "heard": False}

        prof = self.active_profile()
        wheel = (prof.get("sensors") or {}).get(frame["id"])
        is_dup, prev_last_seen = self.heard.record(frame, now, wheel_label=wheel)
        if is_dup:
            return {"state": False, "wizard": False, "heard": False}

        state_changed = False
        wizard_changed = False

        if wheel and wheel in self.tires:
            self.tires[wheel] = {
                "psi": frame["psi"],
                "temp": frame["temp"],
                "sensor_id": frame["id"],
                "rssi": frame["rssi"],
                "battery": frame["battery"],
                "sensor_status": frame["sensor_status"],
                "last_seen": now,
            }
            self._update_auto_mode(now)
            state_changed = True

        if self.wizard.active:
            self.wizard.on_frame(frame, prev_last_seen, now)
            wizard_changed = True

        heard_changed = self.heard.should_send(now)
        return {"state": state_changed, "wizard": wizard_changed, "heard": heard_changed}

    def _complete_wizard(self):
        pid = self.wizard.profile_id
        bonded = dict(self.wizard.bonded)
        self.wizard.cancel("completed")
        if pid in self.config["profiles"]:
            prof = self.config["profiles"][pid]
            sensors = dict(prof.get("sensors") or {})
            for new_sid, new_wheel in bonded.items():
                sensors = {
                    k: v for k, v in sensors.items()
                    if k != new_sid and v != new_wheel
                }
                sensors[new_sid] = new_wheel
            prof["sensors"] = sensors
            self._persist()
            if pid == self.active_profile_id():
                self.reset_tires()

    def tick(self, now):
        """Run periodic wizard idle check. Returns True if wizard timed out."""
        return self.wizard.tick(now)

    def handle_command(self, line, now):
        """Execute a protocol v2 command.

        Returns (ack_dict, effects_dict) where effects_dict has bool keys:
        config, state, wizard.
        """
        cmd_name = line.split(":", 2)[0]
        if ":" in line:
            parts = line.split(":")
            if len(parts) >= 2:
                cmd_name = ":".join(parts[:2])
            if len(parts) >= 3 and parts[0] == "PROFILE" and parts[1] in ("TIRES", "SENSOR", "WIZARD"):
                cmd_name = ":".join(parts[:3])

        effects = {"config": False, "state": False, "wizard": False}

        def _ok(**extra):
            ack = {"cmd": cmd_name, "ok": True, "error": None}
            ack.update(extra)
            return ack, effects

        def _err(msg):
            return {"cmd": cmd_name, "ok": False, "error": msg}, effects

        if line == "PING":
            effects["config"] = True
            effects["state"] = True
            if self.wizard.active:
                effects["wizard"] = True
            return _ok()

        if line.startswith("PROFILE:SELECT:"):
            pid = line[len("PROFILE:SELECT:"):].strip()
            if pid not in self.config["profiles"]:
                return _err("profile not found")
            self.config["active_profile"] = pid
            self.mode = "HIGHWAY"
            self.mode_source = "AUTO"
            self.reset_tires()
            self._persist()
            effects["config"] = True
            effects["state"] = True
            return _ok()

        if line.startswith("PROFILE:CREATE:"):
            try:
                payload = json.loads(line[len("PROFILE:CREATE:"):])
            except Exception as e:
                return _err(f"invalid json: {e}")
            name = str(payload.get("name") or "").strip()
            layout = payload.get("layout")
            if not name:
                return _err("name is required")
            if layout not in LAYOUTS:
                return _err("invalid layout")
            try:
                target_psi = float(payload.get("target_psi", 35.0))
            except (TypeError, ValueError):
                return _err("invalid target_psi")
            if target_psi <= 0:
                return _err("target_psi must be > 0")

            pid = make_profile_id(name, self.config["profiles"].keys())
            self.config["profiles"][pid] = {
                "name": name,
                "layout": layout,
                "sensors": {},
                "thresholds": default_thresholds(layout, target_psi),
            }
            self.config["active_profile"] = pid
            self.mode = "HIGHWAY"
            self.mode_source = "AUTO"
            self.reset_tires()
            self._persist()
            effects["config"] = True
            effects["state"] = True
            return _ok(id=pid)

        if line.startswith("PROFILE:DELETE:"):
            pid = line[len("PROFILE:DELETE:"):].strip()
            if pid not in self.config["profiles"]:
                return _err("profile not found")
            if len(self.config["profiles"]) <= 1:
                return _err("cannot delete last profile")
            del self.config["profiles"][pid]
            if self.wizard.active and self.wizard.profile_id == pid:
                self.wizard.cancel("target_profile_deleted")
            if self.config["active_profile"] == pid:
                self.config["active_profile"] = next(iter(self.config["profiles"].keys()))
                self.mode = "HIGHWAY"
                self.mode_source = "AUTO"
                self.reset_tires()
            self._persist()
            effects["config"] = True
            effects["state"] = True
            return _ok()

        if line.startswith("PROFILE:THRESHOLDS:"):
            try:
                payload = json.loads(line[len("PROFILE:THRESHOLDS:"):])
            except Exception as e:
                return _err(f"invalid json: {e}")
            pid = payload.get("id") or self.active_profile_id()
            if pid not in self.config["profiles"]:
                return _err("profile not found")
            prof = self.config["profiles"][pid]
            merged = dict(prof.get("thresholds") or {})
            merged.update(payload.get("thresholds") or {})
            errs = validate_thresholds(merged, layout=prof["layout"])
            if errs:
                return _err("; ".join(errs))
            prof["thresholds"] = merged
            self._persist()
            effects["config"] = True
            effects["state"] = True
            return _ok()

        if line.startswith("PROFILE:TIRES:ROTATE:"):
            try:
                payload = json.loads(line[len("PROFILE:TIRES:ROTATE:"):])
            except Exception as e:
                return _err(f"invalid json: {e}")
            pid = payload.get("id") or self.active_profile_id()
            pattern = payload.get("pattern")
            if pid not in self.config["profiles"]:
                return _err("profile not found")
            prof = self.config["profiles"][pid]
            rotations = LAYOUTS[prof["layout"]]["rotations"]
            if pattern not in rotations:
                return _err("invalid rotation pattern")
            swap_map = rotations[pattern]
            prof["sensors"] = {
                sid: swap_map.get(pos, pos)
                for sid, pos in (prof.get("sensors") or {}).items()
            }
            self._persist()
            if pid == self.active_profile_id():
                self.reset_tires()
            effects["config"] = True
            effects["state"] = True
            return _ok()

        if line.startswith("PROFILE:SENSOR:MANUAL_BIND:"):
            try:
                payload = json.loads(line[len("PROFILE:SENSOR:MANUAL_BIND:"):])
            except Exception as e:
                return _err(f"invalid json: {e}")
            pid = payload.get("id") or self.active_profile_id()
            wheel = payload.get("wheel")
            raw_sid = payload.get("sensor_id")
            if pid not in self.config["profiles"]:
                return _err("profile not found")
            prof = self.config["profiles"][pid]
            if wheel not in LAYOUTS[prof["layout"]]["wheels"]:
                return _err("invalid wheel")
            if not is_valid_manual_id(raw_sid):
                return _err("sensor_id must be 6-8 hex characters")
            sid = normalize_id(raw_sid)
            prof["sensors"] = {
                k: v for k, v in (prof.get("sensors") or {}).items()
                if k != sid and v != wheel
            }
            prof["sensors"][sid] = wheel
            self._persist()
            if pid == self.active_profile_id():
                self.reset_tires()
            effects["config"] = True
            effects["state"] = True
            return _ok()

        if line.startswith("PROFILE:WIZARD:START:"):
            pid = line[len("PROFILE:WIZARD:START:"):].strip()
            if pid not in self.config["profiles"]:
                return _err("profile not found")
            prof = self.config["profiles"][pid]
            self.wizard.start(pid, prof["layout"], now)
            effects["wizard"] = True
            effects["state"] = True
            return _ok()

        if line.startswith("WIZARD:CONFIRM:"):
            sid = line[len("WIZARD:CONFIRM:"):].strip()
            ok, result = self.wizard.confirm(sid, now)
            if not ok:
                return _err(result)
            if result is True:
                self._complete_wizard()
                effects["config"] = True
            else:
                effects["wizard"] = True
            effects["state"] = True
            return _ok()

        if line.startswith("WIZARD:REJECT:"):
            sid = line[len("WIZARD:REJECT:"):].strip()
            ok, err = self.wizard.reject(sid, now)
            if not ok:
                return _err(err)
            effects["wizard"] = True
            effects["state"] = True
            return _ok()

        if line == "WIZARD:SKIP":
            ok, result = self.wizard.skip(now)
            if not ok:
                return _err(result)
            if result is True:
                self._complete_wizard()
                effects["config"] = True
            else:
                effects["wizard"] = True
            effects["state"] = True
            return _ok()

        if line == "WIZARD:CANCEL":
            self.wizard.cancel("user_cancelled")
            effects["state"] = True
            return _ok()

        if line == "MODE:SET:HIGHWAY":
            self.mode = "HIGHWAY"
            self.mode_source = "MANUAL"
            effects["state"] = True
            return _ok()

        if line == "MODE:SET:OFFROAD":
            prof = self.active_profile()
            if not (prof.get("thresholds") or {}).get("offroad_enabled", False):
                return _err("offroad mode is disabled for this profile")
            self.mode = "OFFROAD"
            self.mode_source = "MANUAL"
            effects["state"] = True
            return _ok()

        if line == "MODE:AUTO":
            self.mode_source = "AUTO"
            self._update_auto_mode(now)
            effects["state"] = True
            return _ok()

        return _err("unknown command")

    def build_config_message(self):
        profiles_out = []
        for pid, prof in self.config["profiles"].items():
            layout_info = LAYOUTS[prof["layout"]]
            profiles_out.append({
                "id": pid,
                "name": prof["name"],
                "layout": prof["layout"],
                "asset": layout_info["asset"],
                "wheels": list(layout_info["wheels"]),
                "sensors": dict(prof.get("sensors") or {}),
                "thresholds": dict(prof.get("thresholds") or {}),
            })
        return {
            "t": "config",
            "proto": PROTO,
            "build": self.build_id,
            "config_error": self.config_error,
            "layouts": copy.deepcopy(LAYOUTS),
            "active_profile": self.active_profile_id(),
            "profiles": profiles_out,
        }

    def build_state_message(self, now):
        self.seq += 1
        prof = self.active_profile()
        evals = evaluate_tires(prof, self.tires, self.mode, now)
        tires_out = {}
        for w, td in self.tires.items():
            ev = evals[w]
            tires_out[w] = {
                "psi": round(td["psi"], 2) if td["psi"] is not None else None,
                "temp": round(td["temp"], 1) if td["temp"] is not None else None,
                "sensor_id": td["sensor_id"],
                "rssi": round(td["rssi"], 1) if td["rssi"] is not None else None,
                "battery": td["battery"],
                "sensor_status": td["sensor_status"],
                "last_seen_sec": int(max(0, now - td["last_seen"])) if td["last_seen"] is not None else None,
                "status": ev["status"],
                "reasons": ev["reasons"],
            }
        last_out_sec = (
            int(max(0, now - self.sdr_last_output_at))
            if self.sdr_last_output_at is not None
            else None
        )
        return {
            "t": "state",
            "proto": PROTO,
            "seq": self.seq,
            "app_state": self.app_state,
            "active_profile": self.active_profile_id(),
            "mode": self.mode,
            "mode_source": self.mode_source,
            "sdr": {
                "healthy": self.sdr_healthy,
                "last_output_sec": last_out_sec,
                "last_error": self.sdr_last_error,
            },
            "tires": tires_out,
        }

    def build_wizard_message(self, now):
        if not self.wizard.active:
            return None
        prof = self.config["profiles"][self.wizard.profile_id]
        layout_info = LAYOUTS[prof["layout"]]
        step_wheel = (
            self.wizard.wheels[self.wizard.step]
            if self.wizard.step < len(self.wizard.wheels)
            else None
        )
        idle_rem = int(max(0, tuning.WIZARD_IDLE_TIMEOUT_S - (now - self.wizard.last_activity)))
        return {
            "t": "wizard",
            "proto": PROTO,
            "profile_id": self.wizard.profile_id,
            "profile_name": prof["name"],
            "asset": layout_info["asset"],
            "layout": prof["layout"],
            "step_wheel": step_wheel,
            "step_num": self.wizard.step + 1,
            "total_steps": len(self.wizard.wheels),
            "idle_timeout_sec": idle_rem,
            "bonded": dict(self.wizard.bonded),
            "candidates": self.wizard.candidates(now),
        }

    def build_heard_message(self, now):
        return self.heard.build_message(now, self.active_profile())
