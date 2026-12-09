"""Explicit, reportable repairs for legacy configuration files.

The canonical validator in tpms_config.py stays strict. This module is for the
conversion path only: it repairs shapes written by older UIs, reports every
change, and then runs the strict validator on the result. It never writes a
file and never receives runtime state.

Limits that belong to a later schema are passed by the caller, so this module
has no dependency on the stage that introduces them.
"""

import copy
import hashlib
import math
import re
import unicodedata

try:
    from .tpms_config import (
        LAYOUT_WHEELS,
        PROFILE_ID_PATTERN,
        SENSOR_ID_PATTERN,
        ConfigError,
        _validate_thresholds,
        decode_config,
        normalize_sensor_id,
        upgrade_raw,
        validate_config,
    )
except ImportError:
    from tpms_config import (
        LAYOUT_WHEELS,
        PROFILE_ID_PATTERN,
        SENSOR_ID_PATTERN,
        ConfigError,
        _validate_thresholds,
        decode_config,
        normalize_sensor_id,
        upgrade_raw,
        validate_config,
    )

_MAX_PROFILE_ID_CHARS = 64
_SLUG_CHARS = 48


def _is_finite_number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def _slug_base(name):
    normalized = unicodedata.normalize("NFKD", name)
    ascii_text = normalized.encode("ascii", "ignore").decode("ascii").lower()
    slug = re.sub(r"[^a-z0-9]+", "_", ascii_text).strip("_-")
    slug = slug[:_SLUG_CHARS].strip("_-")
    if slug:
        return slug
    digest = hashlib.sha256(name.encode("utf-8", "surrogatepass")).hexdigest()[:10]
    return f"profile_{digest}"


def _unique_profile_id(base, used):
    candidate = base[:_MAX_PROFILE_ID_CHARS]
    suffix_number = 2
    while candidate in used:
        suffix = f"_{suffix_number}"
        candidate = f"{base[:_MAX_PROFILE_ID_CHARS - len(suffix)]}{suffix}"
        suffix_number += 1
    return candidate


def _normalize_sensor_id(value):
    if not isinstance(value, str):
        return None
    return normalize_sensor_id(value)


def _repair_offroad_thresholds(profile_id, thresholds, changes):
    """Disable off-road when its thresholds cannot validate.

    Missing or unordered off-road values are never filled in from elsewhere:
    that would invent a vehicle's numbers. Disabling off-road keeps the
    highway alerts in force, so the repair only makes alerting stricter.
    """
    if thresholds.get("offroad_enabled") is not True:
        return
    errors = []
    _validate_thresholds(thresholds, errors, profile_id)
    if not errors:
        return
    thresholds["offroad_enabled"] = False
    changes.append({
        "profile": profile_id,
        "field": "offroad_enabled",
        "from": True,
        "to": False,
        "reason": "; ".join(errors),
    })


def _repair_highway_thresholds(profile_id, thresholds, changes):
    low = thresholds.get("highway_low_psi")
    check = thresholds.get("highway_check_psi")
    target = thresholds.get("target_psi")
    if not all(_is_finite_number(value) for value in (low, check, target)):
        return
    if low <= check <= target:
        return
    repaired_check = max(check, low)
    repaired_target = max(target, repaired_check)
    if repaired_check != check:
        thresholds["highway_check_psi"] = repaired_check
        changes.append({
            "profile": profile_id,
            "field": "highway_check_psi",
            "from": check,
            "to": repaired_check,
        })
    if repaired_target != target:
        thresholds["target_psi"] = repaired_target
        changes.append({
            "profile": profile_id,
            "field": "target_psi",
            "from": target,
            "to": repaired_target,
        })


def repair_config(raw, *, max_profiles=None, max_name_chars=None):
    """Return (repaired_config, changes) or raise ConfigError.

    Only defects the conversion path can resolve without guessing are
    repaired. Profile ids, names, sensor mappings and highway threshold
    ordering are handled here; later stages extend the same entry point for
    fields they introduce. The input is never mutated.
    """
    if max_profiles is not None and (
        isinstance(max_profiles, bool)
        or not isinstance(max_profiles, int)
        or max_profiles < 1
    ):
        raise ValueError("max_profiles must be a positive integer")
    if max_name_chars is not None and (
        isinstance(max_name_chars, bool)
        or not isinstance(max_name_chars, int)
        or max_name_chars < 1
    ):
        raise ValueError("max_name_chars must be a positive integer")
    if not isinstance(raw, dict):
        raise ConfigError("configuration root must be an object")
    source_profiles = raw.get("profiles")
    if not isinstance(source_profiles, dict) or not source_profiles:
        raise ConfigError("profiles must be a non-empty object")
    if max_profiles is not None and len(source_profiles) > max_profiles:
        profile_ids = ", ".join(str(profile_id) for profile_id in source_profiles)
        raise ConfigError(
            f"at most {max_profiles} profiles are allowed, "
            f"found {len(source_profiles)}: {profile_ids}"
        )

    config = copy.deepcopy(raw)
    config["profiles"] = {}
    changes = []
    used_ids = set()
    active = raw.get("active_profile")
    repaired_active = active

    for old_id, source_profile in source_profiles.items():
        if isinstance(old_id, str) and PROFILE_ID_PATTERN.fullmatch(old_id):
            new_id = old_id
        else:
            name_for_id = source_profile.get("name") if isinstance(source_profile, dict) else None
            seed = name_for_id if isinstance(name_for_id, str) else repr(old_id)
            new_id = _unique_profile_id(_slug_base(seed), used_ids)
            changes.append({
                "profile": old_id,
                "field": "id",
                "from": old_id,
                "to": new_id,
            })
        used_ids.add(new_id)
        if active == old_id:
            repaired_active = new_id

        if not isinstance(source_profile, dict):
            config["profiles"][new_id] = copy.deepcopy(source_profile)
            continue
        profile = copy.deepcopy(source_profile)

        name = profile.get("name")
        if not isinstance(name, str) or not name.strip():
            profile["name"] = new_id
            changes.append({
                "profile": new_id,
                "field": "name",
                "change": "replaced an empty or non-string name with the profile id",
            })
        elif max_name_chars is not None and len(name) > max_name_chars:
            trimmed = name[:max_name_chars].rstrip()
            if not trimmed:
                trimmed = new_id
            profile["name"] = trimmed
            changes.append({
                "profile": new_id,
                "field": "name",
                "from_length": len(name),
                "to_length": len(trimmed),
            })

        layout = profile.get("layout")
        wheels = LAYOUT_WHEELS.get(layout)
        sensors = profile.get("sensors")
        if not isinstance(sensors, dict):
            profile["sensors"] = {}
            changes.append({
                "profile": new_id,
                "field": "sensors",
                "change": "replaced a missing or non-object sensor map with an empty map",
            })
        elif wheels is not None:
            repaired_sensors = {}
            used_wheels = set()
            for sensor_id, position in sensors.items():
                normalized = _normalize_sensor_id(sensor_id)
                if normalized is None or not SENSOR_ID_PATTERN.fullmatch(normalized):
                    changes.append({
                        "profile": new_id,
                        "field": "sensors",
                        "sensor": sensor_id,
                        "change": "dropped invalid sensor id; wheel is UNPAIRED",
                    })
                    continue
                if normalized in repaired_sensors:
                    changes.append({
                        "profile": new_id,
                        "field": "sensors",
                        "sensor": normalized,
                        "change": "dropped duplicate sensor id; wheel is UNPAIRED",
                    })
                    continue
                if not isinstance(position, str) or position not in wheels:
                    changes.append({
                        "profile": new_id,
                        "field": "sensors",
                        "sensor": normalized,
                        "change": "dropped invalid wheel assignment; wheel is UNPAIRED",
                    })
                    continue
                if position in used_wheels:
                    changes.append({
                        "profile": new_id,
                        "field": "sensors",
                        "sensor": normalized,
                        "change": "dropped duplicate wheel assignment; wheel is UNPAIRED",
                    })
                    continue
                repaired_sensors[normalized] = position
                used_wheels.add(position)
            profile["sensors"] = repaired_sensors

        thresholds = profile.get("thresholds")
        if isinstance(thresholds, dict):
            _repair_highway_thresholds(new_id, thresholds, changes)
            _repair_offroad_thresholds(new_id, thresholds, changes)
        config["profiles"][new_id] = profile

    config["active_profile"] = repaired_active
    validated = validate_config(config)
    return validated, changes


def repair_legacy(data, *, max_profiles=None, max_name_chars=None):
    """Decode, upgrade and repair a legacy config in memory.

    Returns (repaired_config, changes, source_format). The caller owns the
    final profile/name caps, so this remains usable before the stage that
    introduces them.
    """
    raw = decode_config(data)
    upgraded, source_format = upgrade_raw(raw)
    repaired, changes = repair_config(
        upgraded,
        max_profiles=max_profiles,
        max_name_chars=max_name_chars,
    )
    return repaired, changes, source_format


def repair_report(changes):
    """Project repair details without sensor ids or threshold values.

    The conversion CLIs keep their existing promise to show what changed per
    profile without printing sensor identifiers or vehicle threshold numbers.
    """
    report = []
    for change in changes:
        field = change.get("field")
        item = {"profile": change.get("profile"), "field": field}
        if "change" in change:
            item["change"] = change["change"]
        elif field == "offroad_enabled":
            item["from"] = change.get("from")
            item["to"] = change.get("to")
        elif field == "id":
            item["change"] = "normalized profile id"
        elif field in {"target_psi", "highway_low_psi", "highway_check_psi"}:
            item["change"] = "adjusted to preserve threshold ordering"
        else:
            item["change"] = "updated"
        if "from_length" in change:
            item["from_length"] = change["from_length"]
        if "to_length" in change:
            item["to_length"] = change["to_length"]
        if "reason" in change:
            item["reason"] = change["reason"]
        report.append(item)
    return report
