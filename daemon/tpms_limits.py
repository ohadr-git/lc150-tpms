"""Release-level validation limits shared by the daemon and the phone UI.

The values live in shared/tpms_limits.json. They are not vehicle settings and
are deliberately not read from the user's runtime configuration.
"""

import json
import math
from dataclasses import dataclass
from pathlib import Path

LIMITS_PATH = Path(__file__).resolve().parents[1] / "shared" / "tpms_limits.json"


@dataclass(frozen=True)
class Limits:
    pressure_min_psi: float
    pressure_max_psi: float
    temperature_min_c: float
    temperature_max_c: float


def _section(raw, name):
    value = raw.get(name)
    if not isinstance(value, dict):
        raise ValueError(f"limits {name} must be an object")
    return value


def _number(section, key, label):
    value = section.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"limits {label} must be a number")
    value = float(value)
    if not math.isfinite(value):
        raise ValueError(f"limits {label} must be finite")
    return value


def load_limits(path=None):
    """Read and validate the shared limits file."""
    source = Path(path) if path is not None else LIMITS_PATH
    with source.open(encoding="utf-8") as handle:
        raw = json.load(handle)
    if not isinstance(raw, dict) or raw.get("schema_version") != 1:
        raise ValueError("limits schema_version must be 1")
    pressure = _section(raw, "pressure")
    temperature = _section(raw, "temperature")
    limits = Limits(
        pressure_min_psi=_number(pressure, "min_psi", "pressure.min_psi"),
        pressure_max_psi=_number(pressure, "max_psi", "pressure.max_psi"),
        temperature_min_c=_number(temperature, "min_c", "temperature.min_c"),
        temperature_max_c=_number(temperature, "max_c", "temperature.max_c"),
    )
    if limits.pressure_min_psi > limits.pressure_max_psi:
        raise ValueError("pressure limits are reversed")
    if limits.temperature_min_c > limits.temperature_max_c:
        raise ValueError("temperature limits are reversed")
    return limits


LIMITS = load_limits()
PRESSURE_MIN_PSI = LIMITS.pressure_min_psi
PRESSURE_MAX_PSI = LIMITS.pressure_max_psi
TEMPERATURE_MIN_C = LIMITS.temperature_min_c
TEMPERATURE_MAX_C = LIMITS.temperature_max_c
