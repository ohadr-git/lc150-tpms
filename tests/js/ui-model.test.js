import test from "node:test";
import assert from "node:assert/strict";

import {
  alertClass,
  applyRotation,
  createProfilePayload,
  formatPressure,
  formatTemp,
  pressureUnitLabel,
  reasonLabel,
  rotationOptions,
  rotationSwapMap,
  sanitizeProfileId,
  sourceLabel,
  normalizeSensorId,
  validateSensorId,
  validateThresholdDraft,
} from "../../web/ui-model.js";

test("profile ids are sanitized and collision-free", () => {
  assert.equal(sanitizeProfileId("My Car", ["my_car"]), "my_car_2");
  assert.equal(sanitizeProfileId("My Car", ["my_car", "my_car_2"]), "my_car_3");
  assert.equal(sanitizeProfileId("!!!"), "vehicle");
  assert.equal(sanitizeProfileId("עברית"), "vehicle");
});

test("profile payload respects layout", () => {
  const four = createProfilePayload({ id: "car", name: "Car", layout: "4W", targetPsi: 33 });
  assert.deepEqual(four.wheels, ["FL", "FR", "RR", "RL"]);
  assert.equal(four.asset, "sedan");
  assert.equal(four.thresholds.offroad_enabled, false);
  const five = createProfilePayload({ id: "lc", name: "LC", layout: "5W", targetPsi: 35 });
  assert.deepEqual(five.wheels, ["FL", "FR", "RR", "RL", "SP"]);
  assert.equal(five.thresholds.offroad_enabled, true);
});

test("rotation options are layout-aware", () => {
  assert.deepEqual(rotationOptions("2W_MOTO"), []);
  assert.deepEqual(rotationOptions("4W").map((option) => option.id), ["front_back", "x_cross"]);
  assert.deepEqual(rotationOptions("5W").map((option) => option.id), ["front_back", "x_cross", "spare"]);
  assert.throws(() => rotationSwapMap("unknown"), /unknown rotation/);
  assert.equal(rotationSwapMap("spare").SP, "FR");
  assert.deepEqual(rotationSwapMap("front_back"), { FL: "RL", RL: "FL", FR: "RR", RR: "FR" });
});

test("spare rotation only applies to five-wheel profiles", () => {
  const sensors = { "04D3C1": "FL", "04D3C2": "FR", "04D3C3": "RR", "04D3C4": "RL", "04D3C5": "SP" };
  const rotated = applyRotation(sensors, "5W", "spare");
  assert.equal(rotated["04D3C1"], "SP");
  assert.equal(rotated["04D3C5"], "FR");
  assert.throws(() => applyRotation(sensors, "4W", "spare"), /not supported/);
});

test("sensor id validation matches the daemon: 6-8 hex, optional 0x", () => {
  assert.equal(validateSensorId("04d3c1"), true);
  assert.equal(validateSensorId("04D3C1A"), true);
  assert.equal(validateSensorId("04D3C1A2"), true);
  assert.equal(validateSensorId("0x04d3c1"), true);
  assert.equal(normalizeSensorId(" 0x04d3c1 "), "04D3C1");
  assert.equal(validateSensorId("XYZ"), false);
  assert.equal(validateSensorId("04D3C"), false);
  assert.equal(validateSensorId("04D3C1A2B"), false);
});

test("formatting handles missing values and units", () => {
  assert.equal(formatPressure(null, "PSI"), "—");
  assert.equal(formatPressure(35, "PSI"), "35.0");
  assert.equal(formatPressure(35, "BAR"), "2.41");
  assert.equal(formatPressure(35, "KPA"), "241");
  assert.equal(pressureUnitLabel("KPA"), "kPa");
  assert.equal(formatTemp(null, "C"), "—");
  assert.equal(formatTemp(24, "C"), "24");
  assert.equal(formatTemp(24, "F"), "75");
});

test("alert and source labels are explicit", () => {
  assert.equal(alertClass("LOW_PRESSURE"), "alert");
  assert.equal(alertClass("STALE"), "stale");
  assert.equal(reasonLabel("NO_DATA"), "NO DATA");
  assert.equal(sourceLabel("none"), "NO RECEIVER");
  assert.equal(sourceLabel("simulated"), "SIMULATED");
});

test("threshold draft validation catches invalid values", () => {
  assert.deepEqual(validateThresholdDraft({ target: 35, low: 28, offroad: 18, floor: 12 }), []);
  assert.ok(validateThresholdDraft({ target: 35, low: 40, offroad: 18, floor: 12 }).length > 0);
  assert.ok(validateThresholdDraft({ target: Number.NaN, low: 28, offroad: 18, floor: 12 }).length > 0);
});
