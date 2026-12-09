import {
  PRESSURE_MAX_PSI,
  PRESSURE_MIN_PSI,
  TEMPERATURE_MAX_C,
  TEMPERATURE_MIN_C,
} from "./limits.js";

export {
  PRESSURE_MAX_PSI,
  PRESSURE_MIN_PSI,
  TEMPERATURE_MAX_C,
  TEMPERATURE_MIN_C,
};

export const LAYOUTS = Object.freeze({
  "5W": { asset: "lc150_2015", wheels: ["FL", "FR", "RR", "RL", "SP"], label: "5-Wheel (4 Wheels + Spare)" },
  "4W": { asset: "sedan", wheels: ["FL", "FR", "RR", "RL"], label: "4-Wheel (Standard Passenger)" },
  "2W_MOTO": { asset: "motocross", wheels: ["FRONT", "REAR"], label: "2-Wheel (Motorcycle / Dirt Bike)" },
  "2W_TRAILER": { asset: "trailer", wheels: ["LEFT", "RIGHT"], label: "2-Wheel (Axle Trailer)" },
});

const ROTATIONS = {
  front_back: { FL: "RL", RL: "FL", FR: "RR", RR: "FR" },
  x_cross: { FL: "RR", RR: "FL", FR: "RL", RL: "FR" },
  spare: { SP: "FR", FR: "RR", RR: "RL", RL: "FL", FL: "SP" },
};

const REASON_LABELS = {
  OK: "OK",
  CHECK_PRESSURE: "CHECK PRESSURE",
  HIGH_TEMPERATURE: "HIGH TEMPERATURE",
  LOW_PRESSURE: "LOW PRESSURE",
  UNPAIRED: "UNPAIRED",
  STALE: "STALE",
  NO_DATA: "NO DATA",
  RECEIVER_FAULT: "RECEIVER FAULT",
};

const SOURCE_LABELS = {
  none: "NO RECEIVER",
  simulated: "SIMULATED",
  replay: "REPLAY",
  live: "LIVE",
};

export function sanitizeProfileId(name, existingIds = []) {
  const base = String(name || "")
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "_")
    .replace(/^_+|_+$/g, "") || "vehicle";
  const existing = new Set(existingIds);
  if (!existing.has(base)) return base;
  let suffix = 2;
  while (existing.has(`${base}_${suffix}`)) suffix += 1;
  return `${base}_${suffix}`;
}

export function createProfilePayload({ id, name, layout, targetPsi }) {
  if (!LAYOUTS[layout]) throw new Error("unknown layout");
  if (!Number.isFinite(targetPsi) || targetPsi <= 0) throw new Error("target pressure must be positive");
  const definition = LAYOUTS[layout];
  return {
    id,
    name: String(name).trim(),
    layout,
    asset: definition.asset,
    wheels: [...definition.wheels],
    sensors: {},
    thresholds: {
      target_psi: targetPsi,
      highway_check_psi: Number((targetPsi * 0.9).toFixed(1)),
      highway_low_psi: Number((targetPsi * 0.8).toFixed(1)),
      offroad_enabled: layout === "5W",
      offroad_target_psi: 18.0,
      offroad_enter_psi: 24.0,
      offroad_exit_psi: 29.0,
      trail_min_safe_psi: 12.0,
      trail_max_delta: 5.0,
      temp_warn_c: 75.0,
    },
  };
}

export function rotationOptions(layout) {
  if (layout === "5W") {
    return [
      { id: "front_back", label: "FRONT ⇄ REAR SWAP" },
      { id: "x_cross", label: "X-PATTERN CROSS SWAP" },
      { id: "spare", label: "5-WHEEL SPARE ROTATION" },
    ];
  }
  if (layout === "4W") {
    return [
      { id: "front_back", label: "FRONT ⇄ REAR SWAP" },
      { id: "x_cross", label: "X-PATTERN CROSS SWAP" },
    ];
  }
  return [];
}

export function rotationSwapMap(action) {
  if (!ROTATIONS[action]) throw new Error(`unknown rotation ${action}`);
  return { ...ROTATIONS[action] };
}

export function applyRotation(sensors, layout, action) {
  const allowed = rotationOptions(layout).some((option) => option.id === action);
  if (!allowed) throw new Error(`rotation ${action} is not supported for ${layout}`);
  const mapping = ROTATIONS[action];
  const wheels = new Set(LAYOUTS[layout].wheels);
  const result = {};
  for (const [sensorId, position] of Object.entries(sensors || {})) {
    const next = mapping[position] || position;
    if (!wheels.has(next)) throw new Error(`invalid wheel ${next}`);
    result[sensorId] = next;
  }
  return result;
}

export function normalizeSensorId(value) {
  let id = String(value || "").trim().toUpperCase();
  if (id.startsWith("0X")) id = id.slice(2);
  return id;
}

export function validateSensorId(value) {
  return /^[0-9A-F]{6,8}$/.test(normalizeSensorId(value));
}

export function formatPressure(psi, unit) {
  if (!Number.isFinite(psi)) return "—";
  if (unit === "BAR") return (psi * 0.0689476).toFixed(2);
  if (unit === "KPA") return String(Math.round(psi * 6.89476));
  return psi.toFixed(1);
}

export function formatTemp(celsius, unit) {
  if (!Number.isFinite(celsius)) return "—";
  if (unit === "F") return String(Math.round((celsius * 9) / 5 + 32));
  return String(Math.round(celsius));
}

export function pressureUnitLabel(unit) {
  return unit === "KPA" ? "kPa" : unit;
}

export function reasonLabel(reason) {
  return REASON_LABELS[reason] || reason;
}

export function sourceLabel(source) {
  return SOURCE_LABELS[source] || String(source || "UNKNOWN").toUpperCase();
}

export function alertClass(primary) {
  if (primary === "OK") return "ok";
  if (primary === "CHECK_PRESSURE") return "warn";
  if (primary === "LOW_PRESSURE" || primary === "HIGH_TEMPERATURE") return "alert";
  if (primary === "STALE" || primary === "UNPAIRED" || primary === "NO_DATA" || primary === "RECEIVER_FAULT") return "stale";
  // A code this version does not know is never shown as healthy.
  return "warn";
}

const CONFIG_STATUS_BANNERS = {
  missing: "NO SAVED CONFIG: RUNNING ON DEFAULTS",
  corrupt: "SAVED CONFIG IS DAMAGED: RUNNING ON DEFAULTS",
  invalid: "SAVED CONFIG IS INVALID: RUNNING ON DEFAULTS",
  unsupported_schema: "SAVED CONFIG IS FROM A NEWER VERSION: RUNNING ON DEFAULTS",
  io_error: "SAVED CONFIG CANNOT BE READ: RUNNING ON DEFAULTS",
  save_failed: "LAST CHANGE WAS NOT SAVED",
};

// Banner text for the config load status, or null when the daemon runs on the
// saved config ("ok", or "legacy", which is a saved config in an older format).
function configLoadBanner(status) {
  if (status === "ok" || status === "legacy") return null;
  return CONFIG_STATUS_BANNERS[status] || `CONFIG STATUS: ${String(status || "UNKNOWN").toUpperCase()}`;
}

// The load fault and the last save outcome are separate daemon fields. Show the
// load fault first: it is the fact that the daemon is running on defaults.
export function configStatusBanner(status, saveStatus) {
  const parts = [];
  const load = configLoadBanner(status);
  if (load) parts.push(load);
  if (saveStatus === "save_failed") parts.push(CONFIG_STATUS_BANNERS.save_failed);
  return parts.length ? parts.join(" · ") : null;
}

// True when the display must not present its values as live.
export function isTelemetryStale(connection, telemetryStale) {
  return connection !== "READY" || telemetryStale !== false;
}

export function batteryLabel(value) {
  return value === "OK" || value === "LOW" ? value : "—";
}

const REQUIRED_THRESHOLDS = ["target_psi", "highway_low_psi", "highway_check_psi"];
const NUMERIC_THRESHOLDS = [
  ...REQUIRED_THRESHOLDS,
  "offroad_target_psi",
  "offroad_enter_psi",
  "offroad_exit_psi",
  "trail_min_safe_psi",
  "trail_max_delta",
  "temp_warn_c",
];

function isNumber(value) {
  return typeof value === "number" && Number.isFinite(value);
}

// The daemon's threshold rules (_validate_thresholds in daemon/tpms_config.py)
// for a complete threshold set, which is what the profile hub validates:
// the stored thresholds from profile.get with the edited fields applied.
// tests/fixtures/threshold_cases.json is checked against both validators.
export function validateThresholds(thresholds) {
  const t = thresholds || {};
  const errors = [];
  for (const key of REQUIRED_THRESHOLDS) {
    if (!(key in t)) errors.push(`missing threshold ${key}`);
  }
  for (const key of NUMERIC_THRESHOLDS) {
    if (!(key in t)) continue;
    if (!isNumber(t[key])) {
      errors.push(`${key} must be a finite number`);
    } else if (key === "temp_warn_c") {
      if (t[key] < TEMPERATURE_MIN_C || t[key] > TEMPERATURE_MAX_C) {
        errors.push(`${key} must be between ${TEMPERATURE_MIN_C} and ${TEMPERATURE_MAX_C}`);
      }
    } else if (t[key] < PRESSURE_MIN_PSI || t[key] > PRESSURE_MAX_PSI) {
      errors.push(`${key} must be between ${PRESSURE_MIN_PSI} and ${PRESSURE_MAX_PSI}`);
    }
  }
  if (errors.length) return errors;
  if (t.target_psi <= 0) errors.push("target must be positive");
  if (!(t.highway_low_psi >= 0 && t.highway_low_psi <= t.highway_check_psi && t.highway_check_psi <= t.target_psi)) {
    errors.push("thresholds must satisfy 0 <= low <= check <= target");
  }
  const enabled = "offroad_enabled" in t ? t.offroad_enabled : false;
  if (typeof enabled !== "boolean") {
    errors.push("offroad_enabled must be true or false");
  } else if (enabled) {
    const offroad = t.offroad_target_psi;
    const floor = t.trail_min_safe_psi;
    const exit = t.offroad_exit_psi;
    if (![offroad, floor, exit, t.offroad_enter_psi, t.trail_max_delta].every(isNumber)) {
      errors.push("enabled off-road thresholds must all be numbers");
    } else {
      if (offroad <= 0 || floor <= 0) errors.push("enabled off-road thresholds must be positive");
      if (!(floor <= offroad && offroad <= exit)) errors.push("off-road thresholds must satisfy floor <= target <= exit");
      if (t.offroad_enter_psi < 0 || t.trail_max_delta < 0) errors.push("off-road limits must not be negative");
    }
  }
  return errors;
}

// Form values for the hub's threshold inputs. A missing value is left empty
// rather than replaced by an invented default.
export function thresholdFormValues(thresholds) {
  const t = thresholds || {};
  const value = (key) => (isNumber(t[key]) ? t[key] : "");
  return {
    target: value("target_psi"),
    check: value("highway_check_psi"),
    low: value("highway_low_psi"),
    offroad: value("offroad_target_psi"),
    floor: value("trail_min_safe_psi"),
  };
}

// One row per wheel of a profile from profile.get, in wheel order, with the
// sensor bound to it or null.
export function hubSensorRows(profile) {
  const byWheel = {};
  for (const [sensorId, wheel] of Object.entries(profile?.sensors || {})) byWheel[wheel] = sensorId;
  return (profile?.wheels || []).map((wheel) => ({ wheel, sensorId: byWheel[wheel] || null }));
}

// Rows for the profile list from a profile.list result.
export function profileRows(listResult) {
  const active = listResult?.active_profile ?? null;
  return (listResult?.profiles || []).map((profile) => ({
    id: profile.id,
    label: `${profile.name}${profile.id === active ? " (ACTIVE)" : ""}`,
    active: profile.id === active,
  }));
}
