import { BleClient, ConnectionState } from "./ble-client.js";
import { createStore, initialAppState } from "./state.js";
import { Updater } from "./updater.js";
import { APP_VERSION } from "./app-version.js";

export function formatVersion(value) {
  return `${value.version} · WIP ${value.build}`;
}
import {
  alertClass,
  batteryLabel,
  configStatusBanner,
  createProfilePayload,
  formatPressure,
  formatTemp,
  hubSensorRows,
  isTelemetryStale,
  pressureUnitLabel,
  profileRows,
  reasonLabel,
  rotationOptions,
  rotationSwapMap,
  sanitizeProfileId,
  sourceLabel,
  normalizeSensorId,
  thresholdFormValues,
  validateSensorId,
  validateThresholds,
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

const HUB_ACTION_IDS = [
  "hub-btn-activate",
  "hub-btn-wizard",
  "hub-btn-rotate",
  "hub-btn-manual-bind",
  "hub-btn-save-thresholds",
  "hub-btn-delete-prof",
];

export class App {
  constructor({ documentRef = globalThis.document, storage = globalThis.localStorage } = {}) {
    this.document = documentRef;
    this.storage = storage;
    this.store = createStore(initialAppState());
    this.pressureUnit = storedUnit(storage, "tpms_unit_p", ["PSI", "BAR", "KPA"], "PSI");
    this.tempUnit = storedUnit(storage, "tpms_unit_t", ["C", "F"], "C");
    this.targetProfileId = null;
    // Profile id whose profile.get is in flight, so the hub is still loading.
    this.pendingHubId = null;
    this.thresholdDirty = false;
    this.lastTelemetry = null;
    // Set only after this phone starts a wizard, so a pairing error from
    // another phone (or an old one) is not announced as our own.
    this.wizardActiveLocally = false;
    this.lastWizardErrorSeq = null;
    this.wizardStep = null;
    this.wizardCandidate = null;
    this.wizardSession = null;
    this.wizardCandidateDetails = null;
    // Telemetry no longer lists profiles; these hold the last profile.list and
    // profile.get results and the config_revision they were read at.
    this.profileList = null;
    this.profileListRevision = null;
    this.hubProfile = null;
    this.hubRevision = null;
    this.loadingProfiles = false;
    this.lastLayoutSignature = "";
    this.cardElements = new Map();
    this.toastTimer = null;
    this.updater = null;
    this.client = new BleClient({
      onStateChange: (state, detail) => {
        this.store.set({ connection: state, connectionDetail: detail });
        if (state !== ConnectionState.READY) {
          // A reconnect must not replay an error from the previous session.
          this.lastWizardErrorSeq = null;
          this.wizardActiveLocally = false;
          this.wizardSession = null;
        }
        this.renderConnection();
      },
      onTelemetry: (message) => {
        this.store.set({ telemetry: message, lastTelemetryAt: Date.now() });
        this.renderTelemetry(message);
      },
      onStale: (stale) => {
        this.store.set({ telemetryStale: stale });
        this.renderLinkState();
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
    this.bind("btn-wiz-confirm", () => this.wizardConfirm());
    this.bind("btn-wiz-skip", () => this.wizardSkip());
    this.bind("menu-btn-units", () => this.openUnits());
    this.bind("btn-close-units", () => this.closeUnits());
    this.bindUnitPills("unit-pills-p", "pressureUnit");
    this.bindUnitPills("unit-pills-t", "tempUnit");
    for (const id of ["hub-th-target", "hub-th-check", "hub-th-low", "hub-th-offroad", "hub-th-floor"]) {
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
      storage: (
        this.storage
        && typeof this.storage.getItem === "function"
        && typeof this.storage.setItem === "function"
      ) ? this.storage : undefined,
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
    this.loadProfiles();
  }

  // Reads the profile list from the daemon. Returns true when it was read.
  async loadProfiles() {
    if (this.loadingProfiles) return false;
    this.loadingProfiles = true;
    const revision = this.lastTelemetry?.config_revision ?? null;
    try {
      this.profileList = await this.runCommand("profile.list", {});
      this.profileListRevision = revision;
      if (this.document.getElementById("modal-profiles").classList.contains("active")) this.renderProfiles();
      return true;
    } catch (error) {
      // runCommand already surfaced the error.
      return false;
    } finally {
      this.loadingProfiles = false;
    }
  }

  // Reads one profile for the hub. The form keeps unsaved edits.
  async loadHubProfile(profileId) {
    const revision = this.lastTelemetry?.config_revision ?? null;
    this.pendingHubId = profileId;
    try {
      const result = await this.runCommand("profile.get", { id: profileId });
      if (this.targetProfileId !== profileId) return;
      this.hubProfile = result.profile;
      this.hubRevision = revision;
      this.renderHub(false);
    } catch (error) {
      // runCommand already surfaced the error.
    } finally {
      if (this.pendingHubId === profileId) this.pendingHubId = null;
    }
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
    // The id must not collide with an existing profile, so read the list now.
    if (!(await this.loadProfiles()) && !this.profileList) return;
    const profiles = this.profileList?.profiles || [];
    const id = sanitizeProfileId(name, profiles.map((profile) => profile.id));
    const payload = createProfilePayload({ id, name, layout, targetPsi: target });
    try {
      await this.runCommand("profile.create", payload);
      this.openProfileHub(id);
    } catch (error) {
      // runCommand already surfaced the error.
    }
  }

  openProfileHub(profileId) {
    if (!profileId) return;
    if (this.targetProfileId !== profileId) this.hubProfile = null;
    this.targetProfileId = profileId;
    this.thresholdDirty = false;
    this.renderHub(true);
    this.openModal("modal-profile-hub");
    this.loadHubProfile(profileId);
  }

  currentProfile() {
    return this.hubProfile && this.hubProfile.id === this.targetProfileId ? this.hubProfile : null;
  }

  renderHub(force = false) {
    const profile = this.currentProfile();
    const title = this.document.getElementById("hub-profile-name");
    if (!profile) {
      title.textContent = "LOADING PROFILE…";
      // The profile that was open before this one must not be actionable.
      this.clearHubActions();
      return;
    }
    title.textContent = `MANAGE: ${profile.name.toUpperCase()}`;
    const activate = this.document.getElementById("hub-btn-activate");
    const active = profile.id === this.lastTelemetry?.active_profile;
    activate.disabled = active;
    activate.textContent = active ? "CURRENTLY ACTIVE" : "ACTIVATE THIS PROFILE";
    activate.style.background = active ? "var(--offroad)" : "var(--ok)";
    activate.onclick = async () => {
      const current = this.currentProfile();
      if (!current) return;
      try {
        await this.runCommand("profile.select", { id: current.id });
        this.closeModals();
      } catch (error) {
        // surfaced
      }
    };

    const rows = hubSensorRows(profile);
    const list = this.document.getElementById("hub-sensor-list");
    const signature = JSON.stringify(rows);
    if (list.dataset.signature !== signature) {
      list.dataset.signature = signature;
      list.replaceChildren();
      for (const { wheel, sensorId } of rows) {
        const row = element("div", "sensor-item");
        row.append(element("strong", "", wheel));
        row.append(element("span", sensorId ? "sensor-bound" : "sensor-unpaired", sensorId || "UNPAIRED"));
        list.append(row);
      }
    }

    if (force || !this.thresholdDirty) {
      const values = thresholdFormValues(profile.thresholds);
      this.document.getElementById("hub-th-target").value = values.target;
      this.document.getElementById("hub-th-check").value = values.check;
      this.document.getElementById("hub-th-low").value = values.low;
      this.document.getElementById("hub-th-offroad").value = values.offroad;
      this.document.getElementById("hub-th-floor").value = values.floor;
      this.thresholdDirty = false;
    }

    const wizardButton = this.document.getElementById("hub-btn-wizard");
    wizardButton.disabled = false;
    wizardButton.onclick = async () => {
      const current = this.currentProfile();
      if (!current) return;
      this.wizardActiveLocally = true;
      try {
        const result = await this.runCommand("profile.wizard_start", { id: current.id });
        if (result && typeof result.session === "string") this.wizardSession = result.session;
        this.closeModals();
      } catch (error) {
        this.wizardActiveLocally = false;
        // surfaced
      }
    };
    const rotateButton = this.document.getElementById("hub-btn-rotate");
    rotateButton.disabled = false;
    rotateButton.onclick = () => {
      const current = this.currentProfile();
      if (current) this.openRotation(current);
    };
    const bindButton = this.document.getElementById("hub-btn-manual-bind");
    bindButton.disabled = false;
    bindButton.onclick = () => {
      const current = this.currentProfile();
      if (current) this.openManualBind(current);
    };
    // clearHubActions() removes every hub handler, so each one is attached
    // again here, including the ones init() bound once.
    const saveButton = this.document.getElementById("hub-btn-save-thresholds");
    saveButton.disabled = false;
    saveButton.onclick = () => this.saveThresholds();
    const deleteButton = this.document.getElementById("hub-btn-delete-prof");
    // Unknown until the list is read; the daemon also refuses LAST_PROFILE.
    const count = this.profileList?.profiles?.length ?? 0;
    deleteButton.disabled = count <= 1;
    deleteButton.onclick = () => this.deleteProfile();
  }

  async saveThresholds() {
    const profile = this.currentProfile();
    if (!profile) return;
    const read = (id) => Number.parseFloat(this.document.getElementById(id).value);
    const edited = {
      target_psi: read("hub-th-target"),
      highway_check_psi: read("hub-th-check"),
      highway_low_psi: read("hub-th-low"),
      offroad_target_psi: read("hub-th-offroad"),
      trail_min_safe_psi: read("hub-th-floor"),
    };
    // Validate the thresholds the daemon will end up with: the stored ones
    // with the edited fields applied, under the daemon's own rules.
    const errors = validateThresholds({ ...(profile.thresholds || {}), ...edited });
    if (errors.length) {
      this.notify(errors.join("; "));
      return;
    }
    const payload = { id: profile.id, thresholds: edited };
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

  async wizardConfirm() {
    await this.sendWizardStep("wizard.confirm");
  }

  async wizardSkip() {
    await this.sendWizardStep("wizard.skip");
  }

  async sendWizardStep(command) {
    if (!Number.isInteger(this.wizardStep) || typeof this.wizardSession !== "string") return;
    try {
      await this.runCommand(command, { step: this.wizardStep, session: this.wizardSession });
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

  isTelemetryStale() {
    return isTelemetryStale(this.client.state, this.client.telemetryStale);
  }

  // Cards show stale values only when the connection and the telemetry
  // watchdog both say the link is healthy. Called on state and stale changes.
  renderLinkState() {
    this.renderConnection();
  }

  renderLinkTires() {
    if (!this.isTelemetryStale()) return;
    for (const refs of this.cardElements.values()) {
      refs.number.textContent = "—";
      refs.card.className = "tire-card stale";
      refs.card.dataset.primary = "STALE";
    }
  }

  // Wizard failures are broadcast in every monitor message. A sequence number
  // tells a new failure from the same one, including two identical failures in
  // a row. Only the phone that started the wizard announces it.
  handleWizardError(message) {
    const seq = message.wizard_error_seq;
    if (!Number.isInteger(seq)) return;
    if (message.state === "WIZARD") {
      this.lastWizardErrorSeq = seq;
      return;
    }
    if (this.lastWizardErrorSeq === null) {
      this.lastWizardErrorSeq = seq;
      return;
    }
    if (seq === this.lastWizardErrorSeq) return;
    this.lastWizardErrorSeq = seq;
    if (this.wizardActiveLocally && message.wizard_error) {
      this.notify(`Pairing failed: ${message.wizard_error}`);
    }
    this.wizardActiveLocally = false;
  }

  // While a profile is loading (or its load failed), no hub button may act on
  // the profile that was open before it.
  clearHubActions() {
    for (const id of HUB_ACTION_IDS) {
      const node = this.document.getElementById(id);
      if (node) {
        node.disabled = true;
        node.onclick = null;
      }
    }
  }

  renderConnection() {
    const badge = this.document.getElementById("ble-badge");
    const button = this.document.getElementById("btn-ble");
    const ready = this.client.state === ConnectionState.READY;
    const stale = this.isTelemetryStale();
    badge.textContent = ready ? (stale ? "STALE" : "LIVE") : this.client.state.replace("_", " ");
    badge.className = `status-badge ${ready && !stale ? "status-connected" : "status-disconnected"}`;
    button.textContent = [
      ConnectionState.READY,
      ConnectionState.CONNECTING,
      ConnectionState.DISCOVERING,
      ConnectionState.SUBSCRIBING,
      ConnectionState.REQUESTING,
      ConnectionState.RECONNECT_WAIT,
    ].includes(this.client.state) ? "DISCONNECT" : "CONNECT";
    this.renderLinkTires();
    if (this.client.state === ConnectionState.IDLE && this.updater) {
      this.updater.retryPending();
    }
  }

  renderTelemetry(message) {
    if (!message) return;
    this.lastTelemetry = message;
    this.renderConfigStatus(message.config_status, message.config_save_status);
    this.handleWizardError(message);
    if (message.state === "WIZARD") {
      this.document.getElementById("wiz-profile-title").textContent =
        `${String(message.wizard_profile_name || "Vehicle").toUpperCase()} CALIBRATION`;
      this.document.getElementById("wiz-step-name").textContent =
        `STEP ${message.step_num}/${message.total_steps}: ${message.step}`;
      this.wizardStep = Number.isInteger(message.step_num) ? message.step_num - 1 : null;
      this.wizardSession = typeof message.wizard_session === "string" ? message.wizard_session : null;
      this.wizardCandidate = message.wizard_candidate || null;
      this.wizardCandidateDetails = {
        protocol: message.wizard_candidate_protocol,
        rssi: message.wizard_candidate_rssi,
        sightings: message.wizard_candidate_sightings,
        lastSeen: message.wizard_candidate_last_seen_sec,
      };
      const candidateNode = this.document.getElementById("wiz-candidate");
      if (candidateNode) {
        candidateNode.textContent = this.wizardCandidate
          ? `Candidate sensor: ${this.wizardCandidate}`
          : "No candidate yet.";
      }
      const detailsNode = this.document.getElementById("wiz-candidate-details");
      if (detailsNode) {
        const details = [];
        if (Number.isInteger(this.wizardCandidateDetails.protocol)) {
          details.push(`Protocol ${this.wizardCandidateDetails.protocol}`);
        }
        if (Number.isFinite(this.wizardCandidateDetails.rssi)) {
          details.push(`RSSI ${this.wizardCandidateDetails.rssi} dB`);
        }
        if (Number.isInteger(this.wizardCandidateDetails.sightings)) {
          const count = this.wizardCandidateDetails.sightings;
          details.push(`${count} sighting${count === 1 ? "" : "s"}`);
        }
        if (Number.isInteger(this.wizardCandidateDetails.lastSeen)) {
          details.push(`seen ${this.wizardCandidateDetails.lastSeen}s ago`);
        }
        detailsNode.textContent = this.wizardCandidate ? details.join(" · ") : "";
      }
      const radioNode = this.document.getElementById("wiz-radio-status");
      if (radioNode) {
        if (message.receiver_status === "fault") {
          radioNode.textContent = "Radio fault: check the RTL-SDR.";
        } else if (message.receiver_status === "degraded") {
          radioNode.textContent = "Radio is receiving invalid frames.";
        } else if (message.receiver_status === "starting") {
          radioNode.textContent = "Starting radio…";
        } else {
          radioNode.textContent = "";
        }
      }
      const confirm = this.document.getElementById("btn-wiz-confirm");
      if (confirm) confirm.disabled = !this.wizardCandidate;
      const skip = this.document.getElementById("btn-wiz-skip");
      if (skip) skip.disabled = false;
      const detect = this.document.getElementById("btn-detect");
      if (detect) {
        detect.style.display = message.detect_supported ? "" : "none";
        detect.disabled = Boolean(this.wizardCandidate);
      }
      const saved = message.wizard_saved_sensor;
      const hint = this.document.getElementById("wiz-hint");
      if (hint) {
        if (this.wizardCandidate) {
          hint.textContent = "Confirm this sensor, or skip to keep the saved one.";
        } else if (saved) {
          hint.textContent = `Saved sensor: ${saved}. Skip keeps it.`;
        } else {
          hint.textContent = message.detect_supported
            ? "Request a detect frame for this wheel."
            : "Waiting for sensor. Skip keeps this wheel unchanged.";
        }
      }
      if (!this.document.getElementById("modal-wiz").classList.contains("active")) {
        this.openModal("modal-wiz");
      }
      return;
    }
    this.closeWizardIfOpen();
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
    // A new config_revision means a profile changed: read the open screens again.
    const revision = message.config_revision ?? null;
    if (this.document.getElementById("modal-profiles").classList.contains("active")) {
      if (revision !== this.profileListRevision) this.loadProfiles();
      else this.renderProfiles();
    }
    if (this.document.getElementById("modal-profile-hub").classList.contains("active")) {
      if (revision !== this.hubRevision && !this.thresholdDirty && !this.pendingHubId && this.targetProfileId) {
        this.loadHubProfile(this.targetProfileId);
      } else {
        this.renderHub(false);
      }
    }
  }

  renderConfigStatus(status, saveStatus) {
    const banner = this.document.getElementById("config-banner");
    if (!banner) return;
    const text = configStatusBanner(status, saveStatus);
    banner.textContent = text || "";
    banner.style.display = text ? "" : "none";
  }

  closeWizardIfOpen() {
    const wizard = this.document.getElementById("modal-wiz");
    if (wizard) wizard.classList.remove("active");
    this.wizardSession = null;
    this.wizardStep = null;
    this.wizardCandidate = null;
    this.wizardCandidateDetails = null;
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
      const tire = (message.tires || {})[wheel] || {
        psi: null,
        temp: null,
        sensor_id: "—",
        primary: "NO_DATA",
      };
      refs.number.textContent = formatPressure(tire.psi, this.pressureUnit);
      refs.unit.textContent = pressureUnitLabel(this.pressureUnit);
      refs.temp.textContent = `${formatTemp(tire.temp, this.tempUnit)}°${this.tempUnit}`;
      refs.sensor.textContent = `ID: ${tire.sensor_id}`;
      refs.card.className = `tire-card ${alertClass(tire.primary)}`;
      refs.card.dataset.primary = tire.primary;
      refs.card.dataset.source = message.source;
    }
    this.renderLinkTires();
  }

  renderProfiles() {
    const list = this.document.getElementById("profile-list");
    list.replaceChildren();
    const rows = profileRows(this.profileList);
    if (!rows.length) {
      list.append(element("p", "hint", this.profileList ? "No profiles." : "Connect to load profiles."));
      return;
    }
    for (const row of rows) {
      const button = element("button", "profile-row");
      button.classList.toggle("active", row.active);
      button.append(element("span", "", row.label));
      button.append(element("span", "profile-manage", "MANAGE"));
      button.onclick = () => this.openProfileHub(row.id);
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
    this.document.getElementById("info-bat").textContent = batteryLabel(tire.battery);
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
