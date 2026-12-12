import test from "node:test";
import assert from "node:assert/strict";

import { App } from "../../web/app.js";
import { ConnectionState } from "../../web/ble-client.js";
import { PROTOCOL_VERSION } from "../../web/protocol.js";
import { APP_VERSION } from "../../web/app-version.js";

class FakeClassList {
  constructor() {
    this.names = new Set();
  }

  add(...names) {
    for (const name of names) this.names.add(name);
  }

  remove(...names) {
    for (const name of names) this.names.delete(name);
  }

  contains(name) {
    return this.names.has(name);
  }

  toggle(name, force) {
    if (force === undefined) {
      if (this.names.has(name)) this.names.delete(name);
      else this.names.add(name);
    } else if (force) {
      this.names.add(name);
    } else {
      this.names.delete(name);
    }
    return this.names.has(name);
  }
}

class FakeElement {
  constructor(tag) {
    this.tagName = tag;
    this.children = [];
    this.dataset = {};
    this.style = {};
    this.classList = new FakeClassList();
    this.attributes = {};
    this._className = "";
    this._text = "";
    this.value = "";
    this.disabled = false;
    this.onclick = null;
  }

  set className(value) {
    this._className = String(value);
  }

  get className() {
    return this._className;
  }

  set textContent(value) {
    this._text = String(value);
  }

  get textContent() {
    return this._text;
  }

  append(...nodes) {
    this.children.push(...nodes);
  }

  replaceChildren(...nodes) {
    this.children = [...nodes];
  }

  setAttribute(name, value) {
    this.attributes[name] = String(value);
  }

  getAttribute(name) {
    return this.attributes[name] ?? null;
  }

  querySelectorAll() {
    return [];
  }
}

class FakeDocument {
  constructor(ids) {
    this.elements = new Map();
    for (const id of ids) {
      const node = new FakeElement("div");
      node.id = id;
      this.elements.set(id, node);
    }
  }

  createElement(tag) {
    return new FakeElement(tag);
  }

  getElementById(id) {
    return this.elements.get(id) || null;
  }

  querySelector() {
    return null;
  }

  querySelectorAll() {
    return [];
  }
}

const IDS = [
  "ble-badge", "btn-ble", "config-banner", "source-badge", "brand-lbl", "pill-mode",
  "chassis-img", "canvas-grid", "modal-wiz", "modal-profiles", "modal-profile-hub",
  "modal-sensor-info", "profile-list", "wiz-profile-title", "wiz-step-name",
  "btn-detect", "wiz-hint", "hub-profile-name", "hub-sensor-list", "hub-th-target",
  "wiz-candidate", "btn-wiz-confirm", "btn-wiz-skip",
  "wiz-candidate-details", "wiz-radio-status",
  "hub-th-check", "hub-th-low", "hub-th-offroad", "hub-th-floor", "toast",
  "info-wheel-title", "info-sensor-id", "info-psi", "info-temp", "info-bat",
  "info-rssi", "info-last-seen", "info-reasons", "app-version",
];

const HUB_ACTIONS = [
  "hub-btn-activate", "hub-btn-wizard", "hub-btn-rotate", "hub-btn-manual-bind",
  "hub-btn-save-thresholds", "hub-btn-delete-prof",
];

// app.js creates nodes through the global document (its element() helper), and
// reads them through the injected documentRef. Both must be the fake here.
let previousDocument;

test.beforeEach(() => {
  previousDocument = globalThis.document;
});

test.afterEach(() => {
  if (previousDocument === undefined) delete globalThis.document;
  else globalThis.document = previousDocument;
});

function setup() {
  const document = new FakeDocument([...IDS, ...HUB_ACTIONS]);
  globalThis.document = document;
  const storage = { getItem: () => null, setItem: () => {} };
  const app = new App({ documentRef: document, storage });
  return { app, document };
}

function monitorMessage(tires) {
  return {
    v: PROTOCOL_VERSION,
    state: "MONITOR",
    config_status: "ok",
    config_save_status: "ok",
    config_revision: 1,
    source: "simulated",
    wizard_error: null,
    wizard_error_seq: 0,
    mode: "HIGHWAY",
    active_profile: "prado_150",
    name: "Land Cruiser 150",
    asset: "lc150_2015",
    layout: "4W",
    wheels: ["FL", "FR"],
    thresholds: {},
    tires,
  };
}

function tire(primary = "OK") {
  return {
    psi: 35.0,
    temp: 24,
    sensor_id: "04D3C1",
    battery: "OK",
    rssi: -65,
    last_seen_sec: 1,
    reasons: [primary],
    primary,
  };
}

function hubProfile(id) {
  return {
    id,
    name: `Profile ${id}`,
    layout: "4W",
    asset: "sedan",
    wheels: ["FL", "FR"],
    sensors: { "04D3C1": "FL" },
    thresholds: {
      target_psi: 35.0,
      highway_check_psi: 31.0,
      highway_low_psi: 28.0,
      offroad_enabled: false,
      offroad_target_psi: 0.0,
      offroad_enter_psi: 0.0,
      offroad_exit_psi: 0.0,
      trail_min_safe_psi: 0.0,
      trail_max_delta: 0.0,
      temp_warn_c: 75.0,
    },
  };
}

test("a wheel missing from telemetry is shown as NO_DATA", () => {
  const { app } = setup();
  app.client.state = ConnectionState.READY;
  app.client.telemetryStale = false;
  app.renderTires(monitorMessage({ FL: tire(), FR: tire() }));
  assert.equal(app.cardElements.get("FR").card.dataset.primary, "OK");
  app.renderTires(monitorMessage({ FL: tire() }));
  const { card, number, sensor } = app.cardElements.get("FR");
  assert.equal(card.dataset.primary, "NO_DATA");
  assert.equal(card.className, "tire-card stale");
  assert.equal(number.textContent, "—");
  assert.equal(sensor.textContent, "ID: —");
});

test("cards show values on telemetry and go stale when the link watchdog fires", () => {
  const { app, document } = setup();
  app.client.state = ConnectionState.READY;
  app.client.telemetryStale = false;
  const message = monitorMessage({ FL: tire(), FR: tire() });
  app.renderTires(message);
  const { card: fl, number } = app.cardElements.get("FL");
  assert.equal(number.textContent, "35.0");
  assert.match(fl.className, /ok/);

  // The client sets its flag, then calls onStale, as BleClient._setStale does.
  app.client.telemetryStale = true;
  app.client.onStale(true);
  assert.equal(fl.className, "tire-card stale");
  assert.equal(number.textContent, "—");
  assert.equal(fl.dataset.primary, "STALE");

  app.client.telemetryStale = false;
  app.client.onStale(false);
  app.renderTires(message);
  assert.equal(number.textContent, "35.0");
  assert.match(fl.className, /ok/);
});

test("leaving READY marks cards stale and the badge", () => {
  const { app, document } = setup();
  app.client.state = ConnectionState.READY;
  app.client.telemetryStale = false;
  app.renderTires(monitorMessage({ FL: tire(), FR: tire() }));
  app.client.state = ConnectionState.RECONNECT_WAIT;
  app.client.telemetryStale = true;
  app.renderConnection();
  assert.equal(document.getElementById("ble-badge").textContent, "RECONNECT WAIT");
  assert.equal(app.cardElements.get("FL").card.className, "tire-card stale");

  app.client.state = ConnectionState.READY;
  app.client.telemetryStale = true;
  app.renderConnection();
  assert.equal(document.getElementById("ble-badge").textContent, "STALE");

  app.client.telemetryStale = false;
  app.renderConnection();
  assert.equal(document.getElementById("ble-badge").textContent, "LIVE");
});

test("the config banner shows the load fault and the save outcome", () => {
  const { app, document } = setup();
  app.renderConfigStatus("corrupt", "save_failed");
  const banner = document.getElementById("config-banner");
  assert.match(banner.textContent, /SAVED CONFIG IS DAMAGED/);
  assert.match(banner.textContent, /LAST CHANGE WAS NOT SAVED/);
  app.renderConfigStatus("ok", "ok");
  assert.equal(banner.textContent, "");
  assert.equal(banner.style.display, "none");
});

test("wizard errors toast once per sequence on the initiating phone", () => {
  const { app } = setup();
  const toasts = [];
  app.notify = (message) => toasts.push(message);
  app.wizardActiveLocally = true;
  app.handleWizardError({ state: "WIZARD", wizard_error: null, wizard_error_seq: 1 });
  app.handleWizardError({ state: "MONITOR", wizard_error: "SAVE_FAILED", wizard_error_seq: 2 });
  assert.deepEqual(toasts, ["Pairing failed: SAVE_FAILED"]);

  // The same message arrives every 2 seconds: no repeat.
  app.handleWizardError({ state: "MONITOR", wizard_error: "SAVE_FAILED", wizard_error_seq: 2 });
  assert.equal(toasts.length, 1);

  // A retry fails the same way: the new sequence is announced.
  app.wizardActiveLocally = true;
  app.handleWizardError({ state: "WIZARD", wizard_error: null, wizard_error_seq: 3 });
  app.handleWizardError({ state: "MONITOR", wizard_error: "SAVE_FAILED", wizard_error_seq: 4 });
  assert.deepEqual(toasts, ["Pairing failed: SAVE_FAILED", "Pairing failed: SAVE_FAILED"]);
});

test("a wizard error is not announced on another phone or after reconnect", () => {
  const { app } = setup();
  const toasts = [];
  app.notify = (message) => toasts.push(message);
  app.wizardActiveLocally = false;
  app.handleWizardError({ state: "WIZARD", wizard_error: null, wizard_error_seq: 10 });
  app.handleWizardError({ state: "MONITOR", wizard_error: "SAVE_FAILED", wizard_error_seq: 11 });
  assert.deepEqual(toasts, []);

  app.lastWizardErrorSeq = null;
  app.handleWizardError({ state: "MONITOR", wizard_error: "SAVE_FAILED", wizard_error_seq: 11 });
  assert.deepEqual(toasts, []);
});

test("the hub disables every action while another profile loads", () => {
  const { app, document } = setup();
  app.profileList = { profiles: [{ id: "a" }, { id: "b" }], active_profile: "a" };
  app.hubProfile = hubProfile("a");
  app.targetProfileId = "a";
  app.renderHub(true);
  for (const id of HUB_ACTIONS) {
    assert.equal(typeof document.getElementById(id).onclick, "function", id);
  }

  app.loadHubProfile = () => {};
  app.openProfileHub("b");
  for (const id of HUB_ACTIONS) {
    assert.equal(document.getElementById(id).disabled, true, id);
    assert.equal(document.getElementById(id).onclick, null, id);
  }

  app.hubProfile = hubProfile("b");
  app.renderHub(true);
  for (const id of HUB_ACTIONS) {
    assert.equal(document.getElementById(id).disabled, false, id);
    assert.equal(typeof document.getElementById(id).onclick, "function", id);
  }

  // Clearing must not leave SAVE THRESHOLDS dead once the profile has loaded.
  let saved = 0;
  app.saveThresholds = () => { saved += 1; };
  document.getElementById("hub-btn-save-thresholds").onclick();
  assert.equal(saved, 1);
});

test("sensor details show the battery state or an em dash", () => {
  const { app, document } = setup();
  app.lastTelemetry = {
    tires: {
      FL: { ...tire(), battery: "LOW" },
    },
  };
  app.openSensorInfo("FL");
  assert.equal(document.getElementById("info-bat").textContent, "LOW");
  app.lastTelemetry.tires.FL.battery = null;
  app.openSensorInfo("FL");
  assert.equal(document.getElementById("info-bat").textContent, "—");
});

function wizardMessage(overrides = {}) {
  return {
    v: PROTOCOL_VERSION,
    state: "WIZARD",
    config_status: "ok",
    config_save_status: "ok",
    config_revision: 1,
    source: "live",
    receiver_status: "running",
    wizard_profile_id: "moto_dirt",
    wizard_profile_name: "Moto",
    wizard_policy: "live_repeated",
    wizard_error: null,
    wizard_error_seq: 0,
    wizard_session: "session-1",
    wizard_candidate: "C0FFEE",
    wizard_candidate_protocol: 88,
    wizard_candidate_rssi: -42.5,
    wizard_candidate_sightings: 2,
    wizard_candidate_last_seen_sec: 3,
    wizard_saved_sensor: "A1B2C3",
    detect_supported: false,
    step: "FRONT",
    step_num: 1,
    total_steps: 2,
    asset: "motocross",
    layout: "2W_MOTO",
    ...overrides,
  };
}

test("live wizard shows candidate details and radio faults", () => {
  const { app, document } = setup();
  app.renderTelemetry(wizardMessage());
  assert.equal(document.getElementById("wiz-candidate").textContent, "Candidate sensor: C0FFEE");
  assert.match(document.getElementById("wiz-candidate-details").textContent, /Protocol 88/);
  assert.match(document.getElementById("wiz-candidate-details").textContent, /2 sightings/);
  assert.match(document.getElementById("wiz-candidate-details").textContent, /3s ago/);
  assert.equal(document.getElementById("btn-wiz-confirm").disabled, false);
  assert.equal(document.getElementById("wiz-radio-status").textContent, "");

  app.renderTelemetry(wizardMessage({ receiver_status: "fault" }));
  assert.match(document.getElementById("wiz-radio-status").textContent, /Radio fault/);
});

test("wizard commands carry the session token", async () => {
  const { app } = setup();
  const sent = [];
  app.client.sendCommand = async (command, payload) => {
    sent.push({ command, payload });
    return { ok: true };
  };
  app.wizardStep = 0;
  app.wizardSession = "session-1";
  await app.sendWizardStep("wizard.confirm");
  assert.deepEqual(sent, [{
    command: "wizard.confirm",
    payload: { step: 0, session: "session-1" },
  }]);

  app.wizardSession = null;
  await app.sendWizardStep("wizard.skip");
  assert.equal(sent.length, 1);
});

test("the updater uses the app's persistent storage", async () => {
  const { app } = setup();
  const previousFetch = globalThis.fetch;
  globalThis.fetch = async () => ({
    ok: true,
    json: async () => ({ version: APP_VERSION.version, build: APP_VERSION.build }),
  });
  try {
    await app.initUpdater();
  } finally {
    globalThis.fetch = previousFetch;
  }
  assert.equal(app.updater.storage, app.storage);
});
