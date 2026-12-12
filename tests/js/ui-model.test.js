import test from "node:test";
import assert from "node:assert/strict";

import {
  alertClass,
  applyRotation,
  batteryLabel,
  createProfilePayload,
  formatPressure,
  formatTemp,
  isTelemetryStale,
  pressureUnitLabel,
  reasonLabel,
  rotationOptions,
  rotationSwapMap,
  sanitizeProfileId,
  sourceLabel,
  normalizeSensorId,
  validateSensorId,
  configStatusBanner,
  hubSensorRows,
  profileRows,
  thresholdFormValues,
  validateThresholds,
  PRESSURE_MAX_PSI,
  TEMPERATURE_MAX_C,
  TEMPERATURE_MIN_C,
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
  assert.equal(sourceLabel("live"), "LIVE");
});

test("threshold validation catches invalid values", () => {
  const valid = createProfilePayload({ id: "lc", name: "LC", layout: "5W", targetPsi: 35 }).thresholds;
  assert.deepEqual(validateThresholds(valid), []);
  assert.ok(validateThresholds({ ...valid, highway_low_psi: 40 }).length > 0);
  assert.ok(validateThresholds({ ...valid, target_psi: Number.NaN }).length > 0);
});

test("the check threshold must sit between low and target", () => {
  const valid = createProfilePayload({ id: "lc", name: "LC", layout: "5W", targetPsi: 35 }).thresholds;
  // Low 33 with check 31.5 passed the old form and was then refused by the daemon.
  assert.ok(validateThresholds({ ...valid, target_psi: 35, highway_low_psi: 33, highway_check_psi: 31.5 }).length > 0);
  assert.deepEqual(validateThresholds({ ...valid, target_psi: 35, highway_low_psi: 33, highway_check_psi: 34 }), []);
});

test("an unknown alert code is not shown as healthy", () => {
  assert.equal(alertClass("SOME_FUTURE_CODE"), "warn");
  assert.equal(alertClass(undefined), "warn");
  assert.equal(alertClass("OK"), "ok");
});

test("config status banner shows the load fault first, then the save outcome", () => {
  assert.equal(configStatusBanner("ok"), null);
  assert.equal(configStatusBanner("ok", "ok"), null);
  assert.equal(configStatusBanner("legacy", null), null);
  assert.match(configStatusBanner("corrupt", "save_failed"), /SAVED CONFIG IS DAMAGED/);
  assert.match(configStatusBanner("corrupt", "save_failed"), /LAST CHANGE WAS NOT SAVED/);
  assert.ok(
    configStatusBanner("corrupt", "save_failed").indexOf("DAMAGED")
      < configStatusBanner("corrupt", "save_failed").indexOf("LAST CHANGE"),
  );
  assert.equal(configStatusBanner("ok", "save_failed"), "LAST CHANGE WAS NOT SAVED");
  for (const status of ["missing", "corrupt", "invalid", "unsupported_schema", "io_error", "save_failed"]) {
    assert.ok(configStatusBanner(status), status);
  }
  assert.match(configStatusBanner("something_new"), /SOMETHING_NEW/);
});

test("telemetry is stale unless the client is ready and the watchdog is fed", () => {
  assert.equal(isTelemetryStale("READY", false), false);
  assert.equal(isTelemetryStale("READY", true), true);
  assert.equal(isTelemetryStale("RECONNECT_WAIT", false), true);
  assert.equal(isTelemetryStale("ERROR", false), true);
  assert.equal(isTelemetryStale("IDLE", false), true);
});

test("battery label shows only the values the daemon sends", () => {
  assert.equal(batteryLabel("OK"), "OK");
  assert.equal(batteryLabel("LOW"), "LOW");
  assert.equal(batteryLabel(null), "—");
  assert.equal(batteryLabel(undefined), "—");
  assert.equal(batteryLabel(0.3333333333333333), "—");
  assert.equal(batteryLabel("flat"), "—");
});

test("hub helpers read a profile.get result", () => {
  const profile = { wheels: ["FL", "FR"], sensors: { "04D3C1": "FR" }, thresholds: { target_psi: 30, highway_low_psi: 25 } };
  assert.deepEqual(hubSensorRows(profile), [{ wheel: "FL", sensorId: null }, { wheel: "FR", sensorId: "04D3C1" }]);
  assert.deepEqual(thresholdFormValues(profile.thresholds), { target: 30, check: "", low: 25, offroad: "", floor: "" });
  const rows = profileRows({ profiles: [{ id: "a", name: "A" }, { id: "b", name: "B" }], active_profile: "b" });
  assert.deepEqual(rows.map((row) => [row.id, row.active]), [["a", false], ["b", true]]);
});

test("threshold sanity bounds match the daemon", () => {
  const valid = createProfilePayload({ id: "lc", name: "LC", layout: "5W", targetPsi: 35 }).thresholds;
  for (const key of ["target_psi", "highway_check_psi", "highway_low_psi", "offroad_target_psi",
    "offroad_enter_psi", "offroad_exit_psi", "trail_min_safe_psi", "trail_max_delta"]) {
    assert.ok(validateThresholds({ ...valid, [key]: PRESSURE_MAX_PSI + 1 }).length > 0, key);
  }
  assert.ok(validateThresholds({ ...valid, temp_warn_c: TEMPERATURE_MAX_C + 1 }).length > 0);
  assert.ok(validateThresholds({ ...valid, temp_warn_c: TEMPERATURE_MIN_C - 1 }).length > 0);
  assert.deepEqual(validateThresholds({ ...valid, temp_warn_c: TEMPERATURE_MAX_C }), []);
});
