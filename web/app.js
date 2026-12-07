import { BleClient, ConnectionState } from "./ble-client.js";
import { createStore, initialAppState } from "./state.js";
import { Updater } from "./updater.js";
import { APP_VERSION } from "./app-version.js";

export function formatVersion(value) {
  return `${value.version} · WIP ${value.build}`;
}
import {
  alertClass,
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
} from "./ui-model.js";

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function storedUnit(storage, key, allowed, fallback) {
  try {
    const value = storage.getItem(key);
    return allowed.includes(value) ? value : fallback;
  } catch (error) {
    return fallback;
  }
}

export class App {
  constructor({ documentRef = globalThis.document, storage = globalThis.localStorage } = {}) {
    this.document = documentRef;
    this.storage = storage;
    this.store = createStore(initialAppState());
    this.pressureUnit = storedUnit(storage, "tpms_unit_p", ["PSI", "BAR", "KPA"], "PSI");
    this.tempUnit = storedUnit(storage, "tpms_unit_t", ["C", "F"], "C");
    this.targetProfileId = null;
    this.pendingHubId = null;
    this.thresholdDirty = false;
    this.lastTelemetry = null;
    this.lastLayoutSignature = "";
    this.cardElements = new Map();
    this.toastTimer = null;
    this.updater = null;
    this.client = new BleClient({
      onStateChange: (state, detail) => {
        this.store.set({ connection: state, connectionDetail: detail });
        this.renderConnection();
      },
      onTelemetry: (message) => {
        this.store.set({ telemetry: message, lastTelemetryAt: Date.now() });
        this.renderTelemetry(message);
      },
      onProtocolError: (error) => this.notify(`Protocol: ${error.code || error.message}`),
    });
  }

  init() {
    this.bind("btn-ble", () => this.toggleConnection());
    this.bind("btn-mode-toggle", () => this.toggleMode());
    this.bind("pill-mode", () => this.toggleMode());
    this.bind("btn-menu-open", () => this.openModal("modal-menu"));
    this.bind("menu-btn-close", () => this.closeModals());
    this.bind("btn-close-sensor-info", () => this.closeModals());
    this.bind("menu-btn-profiles", () => this.openProfiles());
    this.bind("btn-close-prof", () => this.openModal("modal-menu"));
    this.bind("btn-create-prof-open", () => this.openCreateProfile());
    this.bind("btn-create-prof-cancel", () => this.openProfiles());
    this.bind("btn-create-prof-save", () => this.createProfile());
    this.bind("hub-btn-close", () => this.openProfiles());
    this.bind("hub-btn-save-thresholds", () => this.saveThresholds());
    this.bind("hub-btn-delete-prof", () => this.deleteProfile());
    this.bind("btn-close-rot", () => this.openProfileHub(this.targetProfileId));
    this.bind("btn-close-manual-bind", () => this.openProfileHub(this.targetProfileId));
    this.bind("btn-save-manual-bind", () => this.saveManualBind());
    this.bind("btn-detect", () => this.requestDetect());
    this.bind("btn-wiz-cancel", () => this.wizardCancel());
    this.bind("menu-btn-units", () => this.openUnits());
    this.bind("btn-close-units", () => this.closeUnits());
    this.bindUnitPills("unit-pills-p", "pressureUnit");
    this.bindUnitPills("unit-pills-t", "tempUnit");
    for (const id of ["hub-th-target", "hub-th-low", "hub-th-offroad", "hub-th-floor"]) {
      const input = this.document.getElementById(id);
      if (input) input.addEventListener("input", () => { this.thresholdDirty = true; });
    }
    this.renderConnection();
    this.renderUnits();
    this.initUpdater();
  }

  async initUpdater() {
    // The header shows the version of the code that is running, which is the
    // version baked into app-version.js, not the published version.json.
    const versionNode = this.document.getElementById("app-version");
    if (versionNode) versionNode.textContent = formatVersion(APP_VERSION);
    let registration = null;
    const container = "serviceWorker" in navigator ? navigator.serviceWorker : null;
    if (container) {
      try {
        registration = await container.register("sw.js");
      } catch (error) {
        // The app still runs without offline update support.
      }
    }
    this.updater = new Updater({
      runningVersion: APP_VERSION,
      remoteVersionUrl: "version.json",
      serviceWorkerRegistration: registration,
      serviceWorkerContainer: container,
      canReload: () => (
        this.client.state === ConnectionState.IDLE
        && !this.thresholdDirty
        && !this.pendingHubId
        && !this.document.querySelector(".modal.active")
      ),
      onStatus: (result) => {
        if (result.status === "deferred") this.notify("Update ready; will apply when disconnected");
        if (["update_failed", "not_installed", "activation_failed"].includes(result.status)) {
          this.notify("Update did not install; keeping this version");
        }
      },
    });
    await this.updater.checkForUpdates();
  }

  bind(id, handler) {
    const node = this.document.getElementById(id);
    if (node) node.onclick = handler;
  }

  bindUnitPills(id, property) {
    const root = this.document.getElementById(id);
    if (!root) return;
    for (const pill of root.querySelectorAll(".pill-opt")) {
      pill.onclick = () => {
        for (const other of root.querySelectorAll(".pill-opt")) other.classList.remove("selected");
        pill.classList.add("selected");
        this[property] = pill.getAttribute("data-unit");
      };
    }
  }

  notify(message) {
    const toast = this.document.getElementById("toast");
    if (!toast) return;
    toast.textContent = message;
    toast.classList.add("visible");
    if (this.toastTimer) clearTimeout(this.toastTimer);
    this.toastTimer = setTimeout(() => toast.classList.remove("visible"), 4000);
  }

  async toggleConnection() {
    if ([
      ConnectionState.READY,
      ConnectionState.CONNECTING,
      ConnectionState.DISCOVERING,
      ConnectionState.SUBSCRIBING,
      ConnectionState.RECONNECT_WAIT,
      ConnectionState.REQUESTING,
    ].includes(this.client.state)) {
      await this.client.disconnect();
      return;
    }
    await this.client.connect({ userInitiated: true });
  }

  async toggleMode() {
    await this.runCommand("mode.toggle", {});
  }

  async runCommand(command, payload) {
    try {
      return await this.client.sendCommand(command, payload);
    } catch (error) {
      this.notify(`${error.code || "ERROR"}: ${error.message}`);
      throw error;
    }
  }

  openModal(id) {
    this.closeModals();
    const modal = this.document.getElementById(id);
    if (modal) modal.classList.add("active");
  }

  closeModals() {
    for (const modal of this.document.querySelectorAll(".modal")) modal.classList.remove("active");
  }

  openProfiles() {
    this.renderProfiles();
    this.openModal("modal-profiles");
  }

  openCreateProfile() {
    this.document.getElementById("new-prof-name").value = "";
    this.document.getElementById("new-prof-target").value = "35";
    this.openModal("modal-create-prof");
  }

  async createProfile() {
    const name = this.document.getElementById("new-prof-name").value.trim();
    const layout = this.document.getElementById("new-prof-layout").value;
    const target = Number.parseFloat(this.document.getElementById("new-prof-target").value);
    if (!name || !Number.isFinite(target) || target <= 0) {
      this.notify("Enter a name and a positive target pressure");
      return;
    }
    const profiles = this.lastTelemetry?.profiles || [];
    const id = sanitizeProfileId(name, profiles.map((profile) => profile.id));
    const payload = createProfilePayload({ id, name, layout, targetPsi: target });
    try {
      await this.runCommand("profile.create", payload);
      this.pendingHubId = id;
      this.openProfileHub(id);
    } catch (error) {
      // runCommand already surfaced the error.
    }
  }

  openProfileHub(profileId) {
    if (!profileId) return;
    this.targetProfileId = profileId;
    this.thresholdDirty = false;
    this.renderHub(true);
    this.openModal("modal-profile-hub");
  }

  currentProfile() {
    return (this.lastTelemetry?.profiles || []).find((profile) => profile.id === this.targetProfileId) || null;
  }

  renderHub(force = false) {
    const profile = this.currentProfile();
    const title = this.document.getElementById("hub-profile-name");
    if (!profile) {
      title.textContent = "WAITING FOR PROFILE…";
      return;
    }
    title.textContent = `MANAGE: ${profile.name.toUpperCase()}`;
    const activate = this.document.getElementById("hub-btn-activate");
    const active = profile.id === this.lastTelemetry.active_profile;
    activate.disabled = active;
    activate.textContent = active ? "CURRENTLY ACTIVE" : "ACTIVATE THIS PROFILE";
    activate.style.background = active ? "var(--offroad)" : "var(--ok)";
    activate.onclick = async () => {
      try {
        await this.runCommand("profile.select", { id: profile.id });
        this.closeModals();
      } catch (error) {
        // surfaced
      }
    };

    const sensors = profile.sensors || {};
    const reverse = {};
    for (const [sensorId, wheel] of Object.entries(sensors)) reverse[wheel] = sensorId;
    const list = this.document.getElementById("hub-sensor-list");
    const signature = JSON.stringify([profile.wheels, sensors]);
    if (list.dataset.signature !== signature) {
      list.dataset.signature = signature;
      list.replaceChildren();
      for (const wheel of profile.wheels || []) {
        const row = element("div", "sensor-item");
        row.append(element("strong", "", wheel));
        row.append(element("span", reverse[wheel] ? "sensor-bound" : "sensor-unpaired", reverse[wheel] || "UNPAIRED"));
        list.append(row);
      }
    }

    if (force || !this.thresholdDirty) {
      const thresholds = profile.thresholds || {};
      this.document.getElementById("hub-th-target").value = thresholds.target_psi ?? 35;
      this.document.getElementById("hub-th-low").value = thresholds.highway_low_psi ?? 28;
      this.document.getElementById("hub-th-offroad").value = thresholds.offroad_target_psi ?? 18;
      this.document.getElementById("hub-th-floor").value = thresholds.trail_min_safe_psi ?? 12;
      this.thresholdDirty = false;
    }

    this.document.getElementById("hub-btn-wizard").onclick = async () => {
      try {
        await this.runCommand("profile.wizard_start", { id: profile.id });
        this.closeModals();
      } catch (error) {
        // surfaced
      }
    };
    this.document.getElementById("hub-btn-rotate").onclick = () => this.openRotation(profile);
    this.document.getElementById("hub-btn-manual-bind").onclick = () => this.openManualBind(profile);
    const deleteButton = this.document.getElementById("hub-btn-delete-prof");
    const count = (this.lastTelemetry?.profiles || []).length;
    deleteButton.disabled = count <= 1;
    deleteButton.onclick = () => this.deleteProfile();
  }

  async saveThresholds() {
    const profile = this.currentProfile();
    if (!profile) return;
    const draft = {
      target: Number.parseFloat(this.document.getElementById("hub-th-target").value),
      low: Number.parseFloat(this.document.getElementById("hub-th-low").value),
      offroad: Number.parseFloat(this.document.getElementById("hub-th-offroad").value),
      floor: Number.parseFloat(this.document.getElementById("hub-th-floor").value),
    };
    const errors = validateThresholdDraft(draft);
    if (errors.length) {
      this.notify(errors.join("; "));
      return;
    }
    const payload = {
      id: profile.id,
      thresholds: {
        target_psi: draft.target,
        highway_check_psi: Number((draft.target * 0.9).toFixed(1)),
        highway_low_psi: draft.low,
        offroad_target_psi: draft.offroad,
        trail_min_safe_psi: draft.floor,
      },
    };
    try {
      await this.runCommand("profile.thresholds", payload);
      this.thresholdDirty = false;
      this.notify("Thresholds saved");
    } catch (error) {
      // Keep the form dirty so the next telemetry does not overwrite it.
    }
  }

  async deleteProfile() {
    const profile = this.currentProfile();
    if (!profile) return;
    if (!confirm(`Delete profile '${profile.name}'?`)) return;
    try {
      await this.runCommand("profile.delete", { id: profile.id });
      this.targetProfileId = null;
      this.closeModals();
    } catch (error) {
      // surfaced
    }
  }

  openRotation(profile) {
    const container = this.document.getElementById("rot-actions");
    container.replaceChildren();
    this.document.getElementById("rot-profile-title").textContent = `ROTATE: ${profile.name.toUpperCase()}`;
    const options = rotationOptions(profile.layout);
    if (!options.length) {
      container.append(element("p", "hint", "No rotation patterns for this layout."));
    }
    for (const option of options) {
      const button = element("button", "", option.label);
      button.onclick = async () => {
        try {
          await this.runCommand("profile.rotate", {
            id: profile.id,
            swap_map: rotationSwapMap(option.id),
          });
          this.openProfileHub(profile.id);
        } catch (error) {
          // surfaced
        }
      };
      container.append(button);
    }
    this.openModal("modal-rotation");
  }

  openManualBind(profile) {
    const select = this.document.getElementById("bind-wheel-select");
    select.replaceChildren();
    for (const wheel of profile.wheels || []) {
      const option = element("option", "", wheel);
      option.value = wheel;
      select.append(option);
    }
    this.document.getElementById("bind-sensor-hex").value = "";
    this.openModal("modal-manual-bind");
  }

  async saveManualBind() {
    const profile = this.currentProfile();
    if (!profile) return;
    const wheel = this.document.getElementById("bind-wheel-select").value;
    const sensorId = normalizeSensorId(this.document.getElementById("bind-sensor-hex").value);
    if (!validateSensorId(sensorId)) {
      this.notify("Sensor ID must be 6-8 hexadecimal characters");
      return;
    }
    try {
      await this.runCommand("profile.bind", { id: profile.id, wheel, sensor_id: sensorId });
      this.openProfileHub(profile.id);
    } catch (error) {
      // surfaced
    }
  }

  // MOCK-SDR:detect-request
  async requestDetect() {
    try {
      await this.runCommand("wizard.request_detect", {});
    } catch (error) {
      // surfaced
    }
  }

  async wizardCancel() {
    try {
      await this.runCommand("wizard.cancel", {});
      this.closeModals();
    } catch (error) {
      // surfaced
    }
  }

  openUnits() {
    this.renderUnits();
    this.openModal("modal-units");
  }

  closeUnits() {
    try {
      this.storage.setItem("tpms_unit_p", this.pressureUnit);
      this.storage.setItem("tpms_unit_t", this.tempUnit);
    } catch (error) {
      // Storage can be unavailable in private browsing.
    }
    this.closeModals();
    if (this.lastTelemetry) this.renderTelemetry(this.lastTelemetry);
  }

  renderUnits() {
    for (const [id, value] of [["unit-pills-p", this.pressureUnit], ["unit-pills-t", this.tempUnit]]) {
      const root = this.document.getElementById(id);
      if (!root) continue;
      for (const pill of root.querySelectorAll(".pill-opt")) {
        pill.classList.toggle("selected", pill.getAttribute("data-unit") === value);
      }
    }
  }

  renderConnection() {
    const badge = this.document.getElementById("ble-badge");
    const button = this.document.getElementById("btn-ble");
    const connected = this.client.state === ConnectionState.READY;
    badge.textContent = connected ? "LIVE" : this.client.state.replace("_", " ");
    badge.className = `status-badge ${connected ? "status-connected" : "status-disconnected"}`;
    button.textContent = [
      ConnectionState.READY,
      ConnectionState.CONNECTING,
      ConnectionState.DISCOVERING,
      ConnectionState.SUBSCRIBING,
      ConnectionState.REQUESTING,
      ConnectionState.RECONNECT_WAIT,
    ].includes(this.client.state) ? "DISCONNECT" : "CONNECT";
    if (this.client.state === ConnectionState.IDLE && this.updater) {
      this.updater.retryPending();
    }
  }

  renderTelemetry(message) {
    if (!message) return;
    if (message.state === "WIZARD") {
      this.document.getElementById("wiz-profile-title").textContent =
        `${String(message.wizard_profile_name || "Vehicle").toUpperCase()} CALIBRATION`;
      this.document.getElementById("wiz-step-name").textContent =
        `STEP ${message.step_num}/${message.total_steps}: ${message.step}`;
      const detect = this.document.getElementById("btn-detect");
      if (detect) detect.style.display = message.detect_supported ? "" : "none";
      const hint = this.document.getElementById("wiz-hint");
      if (hint) {
        hint.textContent = message.detect_supported
          ? "Simulated source: send a detect frame for this wheel."
          : "Waiting for sensor…";
      }
      if (!this.document.getElementById("modal-wiz").classList.contains("active")) {
        this.openModal("modal-wiz");
      }
      return;
    }
    this.closeWizardIfOpen();
    if (message.wizard_error && message.wizard_error !== this.lastTelemetry?.wizard_error) {
      this.notify(`Pairing failed: ${message.wizard_error}`);
    }
    this.lastTelemetry = message;
    const source = message.source || "none";
    const sourceBadge = this.document.getElementById("source-badge");
    sourceBadge.textContent = sourceLabel(source);
    sourceBadge.className = `source-badge source-${source}`;
    this.document.getElementById("brand-lbl").textContent = String(message.name || "Vehicle").toUpperCase();
    const mode = this.document.getElementById("pill-mode");
    mode.textContent = message.mode || "HIGHWAY";
    mode.className = message.mode === "OFFROAD" ? "mode-pill offroad" : "mode-pill";
    if (message.asset) this.document.getElementById("chassis-img").src = `assets/${message.asset}.svg`;
    this.renderTires(message);
    if (this.document.getElementById("modal-profiles").classList.contains("active")) this.renderProfiles();
    if (this.document.getElementById("modal-profile-hub").classList.contains("active")) this.renderHub(false);
    if (this.pendingHubId) {
      const profile = (message.profiles || []).find((item) => item.id === this.pendingHubId);
      if (profile) {
        const pending = this.pendingHubId;
        this.pendingHubId = null;
        this.openProfileHub(pending);
      }
    }
  }

  closeWizardIfOpen() {
    const wizard = this.document.getElementById("modal-wiz");
    if (wizard) wizard.classList.remove("active");
  }

  renderTires(message) {
    const grid = this.document.getElementById("canvas-grid");
    const wheels = message.wheels || [];
    const signature = `${message.layout}|${wheels.join(",")}`;
    if (signature !== this.lastLayoutSignature) {
      this.lastLayoutSignature = signature;
      this.cardElements.clear();
      grid.replaceChildren();
      grid.className = `grid-canvas layout-${message.layout}`;
      for (const wheel of wheels) {
        const card = element("div", "tire-card");
        card.id = `card-${wheel}`;
        const header = element("div", "card-hdr", wheel.replace("_", " "));
        const value = element("div", "card-val");
        const number = element("span", "", "—");
        const unit = element("span", "card-unit", this.pressureUnit);
        value.append(number, unit);
        const footer = element("div", "card-ftr");
        const temp = element("span", "", "—");
        const sensor = element("span", "", "ID: —");
        footer.append(temp, sensor);
        card.append(header, value, footer);
        card.onclick = () => this.openSensorInfo(wheel);
        grid.append(card);
        this.cardElements.set(wheel, { card, number, unit, temp, sensor });
      }
    }
    for (const [wheel, refs] of this.cardElements) {
      const tire = (message.tires || {})[wheel];
      if (!tire) continue;
      refs.number.textContent = formatPressure(tire.psi, this.pressureUnit);
      refs.unit.textContent = pressureUnitLabel(this.pressureUnit);
      refs.temp.textContent = `${formatTemp(tire.temp, this.tempUnit)}°${this.tempUnit}`;
      refs.sensor.textContent = `ID: ${tire.sensor_id}`;
      refs.card.className = `tire-card ${alertClass(tire.primary)}`;
      refs.card.dataset.primary = tire.primary;
      refs.card.dataset.source = message.source;
    }
  }

  renderProfiles() {
    const list = this.document.getElementById("profile-list");
    list.replaceChildren();
    const profiles = this.lastTelemetry?.profiles || [];
    if (!profiles.length) {
      list.append(element("p", "hint", "Connect to load profiles."));
      return;
    }
    for (const profile of profiles) {
      const button = element("button", "profile-row");
      const active = profile.id === this.lastTelemetry.active_profile;
      button.classList.toggle("active", active);
      button.append(element("span", "", `${profile.name}${active ? " (ACTIVE)" : ""}`));
      button.append(element("span", "profile-manage", "MANAGE"));
      button.onclick = () => this.openProfileHub(profile.id);
      list.append(button);
    }
  }

  openSensorInfo(wheel) {
    const tire = this.lastTelemetry?.tires?.[wheel];
    if (!tire) return;
    this.document.getElementById("info-wheel-title").textContent = `${wheel.replace("_", " ")} TELEMETRY`;
    this.document.getElementById("info-sensor-id").textContent = tire.sensor_id;
    this.document.getElementById("info-psi").textContent = `${formatPressure(tire.psi, this.pressureUnit)} ${pressureUnitLabel(this.pressureUnit)}`;
    this.document.getElementById("info-temp").textContent = `${formatTemp(tire.temp, this.tempUnit)} °${this.tempUnit}`;
    this.document.getElementById("info-bat").textContent = tire.battery ?? "—";
    this.document.getElementById("info-rssi").textContent = tire.rssi === null || tire.rssi === undefined ? "—" : `${tire.rssi} dBm`;
    this.document.getElementById("info-last-seen").textContent = tire.last_seen_sec === null || tire.last_seen_sec === undefined ? "—" : `${tire.last_seen_sec}s ago`;
    this.document.getElementById("info-reasons").textContent = (tire.reasons || []).map(reasonLabel).join(", ");
    this.openModal("modal-sensor-info");
  }
}

export function startApp() {
  const app = new App();
  app.init();
  return app;
}
