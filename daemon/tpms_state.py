"""Pure monitoring-state helpers for readings, freshness and alerts."""

import math

try:
    from .tpms_config import PRESSURE_MAX_PSI, PRESSURE_MIN_PSI
except ImportError:
    from tpms_config import PRESSURE_MAX_PSI, PRESSURE_MIN_PSI

# The only battery values the system carries, from receiver to phone. A
# receiver that reports anything else is recorded as unavailable (None).
BATTERY_STATES = frozenset({"OK", "LOW"})


def normalize_battery(value):
    return value if value in BATTERY_STATES else None


REASON_PRIORITY = {
    "OK": 0,
    "CHECK_PRESSURE": 1,
    "HIGH_TEMPERATURE": 2,
    "LOW_PRESSURE": 3,
    "UNPAIRED": 4,
    "STALE": 5,
    "NO_DATA": 6,
    "RECEIVER_FAULT": 7,
}


def new_tire_state(sensor_id="UNPAIRED"):
    return {
        "psi": None,
        "temp": None,
        "sensor_id": sensor_id,
        "rssi": None,
        "battery": None,
        "last_seen": None,
        "last_seen_mono": None,
    }


def primary_reason(reasons):
    return max(reasons, key=lambda reason: REASON_PRIORITY.get(reason, 0))


def compute_reasons(tire, thresholds, mode, source, receiver_status, now_mono, stale_after):
    reasons = []
    if source == "none":
        reasons.append("NO_DATA")
    if receiver_status in {"fault", "error"}:
        reasons.append("RECEIVER_FAULT")

    sensor_id = tire.get("sensor_id", "UNPAIRED")
    if sensor_id == "UNPAIRED":
        reasons.append("UNPAIRED")

    last_seen_mono = tire.get("last_seen_mono")
    psi = tire.get("psi")
    temp = tire.get("temp")
    if last_seen_mono is None:
        reasons.append("NO_DATA")
    else:
        if now_mono - last_seen_mono > stale_after:
            reasons.append("STALE")
        if isinstance(psi, (int, float)) and not isinstance(psi, bool) and math.isfinite(psi):
            # Off-road thresholds apply only while the profile enables them;
            # otherwise the highway thresholds stay in force.
            if mode == "OFFROAD" and thresholds.get("offroad_enabled"):
                if psi <= thresholds.get("trail_min_safe_psi", 0):
                    reasons.append("LOW_PRESSURE")
            else:
                if psi <= thresholds.get("highway_low_psi", 0):
                    reasons.append("LOW_PRESSURE")
                elif psi <= thresholds.get("highway_check_psi", 0):
                    reasons.append("CHECK_PRESSURE")
        if isinstance(temp, (int, float)) and not isinstance(temp, bool) and math.isfinite(temp):
            if temp >= thresholds.get("temp_warn_c", 75.0):
                reasons.append("HIGH_TEMPERATURE")

    if not reasons:
        reasons.append("OK")
    unique = []
    for reason in reasons:
        if reason not in unique:
            unique.append(reason)
    return unique


def snapshot_tires(tires, config, mode, source, receiver_status, now_wall, now_mono, stale_after):
    profile = config.get("profiles", {}).get(config.get("active_profile"), {})
    thresholds = profile.get("thresholds", {})
    snapshot = {}
    for wheel, tire in tires.items():
        reasons = compute_reasons(
            tire,
            thresholds,
            mode,
            source,
            receiver_status,
            now_mono,
            stale_after,
        )
        last_seen = tire.get("last_seen")
        snapshot[wheel] = {
            "psi": tire.get("psi"),
            "temp": tire.get("temp"),
            "sensor_id": tire.get("sensor_id", "UNPAIRED"),
            "battery": tire.get("battery"),
            "rssi": tire.get("rssi"),
            "last_seen_sec": int(max(0, now_wall - last_seen)) if last_seen is not None else None,
            "reasons": reasons,
            "primary": primary_reason(reasons),
        }
    return snapshot


def _finite_or_none(value):
    if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value):
        return value
    return None


def apply_reading(tires, config, sensor_id, psi, temp_c=None, rssi=None, battery=None, now_wall=0.0, now_mono=0.0):
    if not isinstance(sensor_id, str):
        return False
    normalized_id = sensor_id.upper()
    if (
        not isinstance(psi, (int, float))
        or isinstance(psi, bool)
        or not math.isfinite(psi)
        or not PRESSURE_MIN_PSI <= psi <= PRESSURE_MAX_PSI
    ):
        return False
    if temp_c is not None and (
        not isinstance(temp_c, (int, float)) or isinstance(temp_c, bool) or not math.isfinite(temp_c)
    ):
        return False
    # Signal strength and battery are optional. Signal strength that is not a
    # finite number, and battery outside BATTERY_STATES, are stored as
    # unavailable rather than passed on to telemetry, whose size the protocol
    # limits.
    rssi = _finite_or_none(rssi)
    profile = config.get("profiles", {}).get(config.get("active_profile"), {})
    wheels = [wheel for sid, wheel in profile.get("sensors", {}).items() if sid == normalized_id]
    if not wheels:
        return False
    for wheel in wheels:
        tire = tires.get(wheel, new_tire_state(normalized_id))
        tire.update({
            "psi": float(psi),
            "temp": float(temp_c) if temp_c is not None else None,
            "sensor_id": normalized_id,
            "rssi": rssi,
            "battery": normalize_battery(battery),
            "last_seen": now_wall,
            "last_seen_mono": now_mono,
        })
        tires[wheel] = tire
    return True


def new_tires_for_profile(config):
    profile = config.get("profiles", {}).get(config.get("active_profile"), {})
    reverse = {wheel: sensor_id for sensor_id, wheel in profile.get("sensors", {}).items()}
    return {
        wheel: new_tire_state(reverse.get(wheel, "UNPAIRED"))
        for wheel in profile.get("wheels", [])
    }


def stale_after_seconds(config):
    return config.get("monitoring", {}).get("stale_after_sec", 10.0)
