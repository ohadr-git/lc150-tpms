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
  return "ok";
}

export function validateThresholdDraft({ target, low, offroad, floor }) {
  const errors = [];
  const values = { target, low, offroad, floor };
  for (const [name, value] of Object.entries(values)) {
    if (!Number.isFinite(value)) errors.push(`${name} must be a number`);
  }
  if (errors.length) return errors;
  if (target <= 0) errors.push("target must be positive");
  if (low < 0 || low > target) errors.push("low must be between 0 and target");
  if (offroad < 0) errors.push("off-road target must not be negative");
  if (floor < 0) errors.push("trail floor must not be negative");
  return errors;
}
