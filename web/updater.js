// PWA updater. On launch it checks the published app's version.json. If two
// reads inside DEFAULT_TIMEOUT_MS agree on a build newer than the running one,
// it installs the new service worker and, once the app is idle, activates it and
// reloads. Otherwise the running app is kept.
//
// The running version is the one baked into the code (app-version.js, cached by
// the service worker with the rest of the app), never the network version.json.

// Requirement: the startup check gives up after 5 s and keeps the current app.
export const DEFAULT_TIMEOUT_MS = 5000;
// How long to wait for a new service worker to finish installing its cache.
export const INSTALL_TIMEOUT_MS = 15000;
// How long to wait for the new worker to take control after SKIP_WAITING.
export const ACTIVATE_TIMEOUT_MS = 5000;
// Update attempts per target build. A CDN that briefly serves a new version.json
// with an old sw.js costs one attempt; the cap stops a reload loop. A newer
// build resets the count.
export const MAX_UPDATE_ATTEMPTS = 2;

const ATTEMPT_KEY = "tpms_update_attempts";

export function validVersion(value) {
  return Boolean(value)
    && typeof value.version === "string"
    && value.version.length > 0
    && Number.isInteger(value.build)
    && value.build > 0;
}

function sameVersion(left, right) {
  return left.version === right.version && left.build === right.build;
}

function memoryStorage() {
  const values = new Map();
  return {
    getItem: (key) => (values.has(key) ? values.get(key) : null),
    setItem: (key, value) => values.set(key, String(value)),
  };
}

const defaultTimers = {
  setTimeout: (callback, delay) => globalThis.setTimeout(callback, delay),
  clearTimeout: (handle) => globalThis.clearTimeout(handle),
};

// Resolves with the installed (waiting) worker, or null if none finishes
// installing before the deadline.
export function waitForWaitingWorker(registration, timers, timeoutMs = INSTALL_TIMEOUT_MS) {
  if (!registration) return Promise.resolve(null);
  if (registration.waiting) return Promise.resolve(registration.waiting);
  return new Promise((resolve) => {
    let settled = false;
    const finish = (worker) => {
      if (settled) return;
      settled = true;
      timers.clearTimeout(timer);
      resolve(worker);
    };
    const timer = timers.setTimeout(() => finish(null), timeoutMs);
    const track = (worker) => {
      if (!worker) return;
      const check = () => {
        if (worker.state === "installed") finish(registration.waiting || worker);
        else if (worker.state === "redundant") finish(null);
      };
      worker.addEventListener("statechange", check);
      check();
    };
    track(registration.installing);
    if (registration.addEventListener) {
      registration.addEventListener("updatefound", () => track(registration.installing));
    }
  });
}

// Asks a waiting worker to take over. Resolves true once it controls the page.
export function activateWorker(container, worker, timers, timeoutMs = ACTIVATE_TIMEOUT_MS) {
  if (!container || !worker) return Promise.resolve(false);
  return new Promise((resolve) => {
    let settled = false;
    const finish = (value) => {
      if (settled) return;
      settled = true;
      timers.clearTimeout(timer);
      resolve(value);
    };
    const timer = timers.setTimeout(() => finish(false), timeoutMs);
    container.addEventListener("controllerchange", () => finish(true), { once: true });
    worker.postMessage({ type: "SKIP_WAITING" });
  });
}

export class Updater {
  constructor(options = {}) {
    if (!validVersion(options.runningVersion)) {
      throw new TypeError("runningVersion must be the baked APP_VERSION");
    }
    this.runningVersion = options.runningVersion;
    this.fetchImpl = options.fetchImpl || globalThis.fetch.bind(globalThis);
    this.timers = options.timers || defaultTimers;
    this.remoteVersionUrl = options.remoteVersionUrl || "version.json";
    this.registration = options.serviceWorkerRegistration || null;
    this.container = options.serviceWorkerContainer || null;
    this.canReload = options.canReload || (() => true);
    this.reload = options.reload || (() => globalThis.location.reload());
    this.storage = options.storage || memoryStorage();
    this.onStatus = options.onStatus || (() => {});
    this.timeoutMs = options.timeoutMs || DEFAULT_TIMEOUT_MS;
    this.installTimeoutMs = options.installTimeoutMs || INSTALL_TIMEOUT_MS;
    this.activateTimeoutMs = options.activateTimeoutMs || ACTIVATE_TIMEOUT_MS;
    this.pending = null;
  }

  _url(url, probe) {
    const base = globalThis.location?.href || "http://localhost/";
    const parsed = new URL(url, base);
    parsed.searchParams.set("probe", String(probe));
    return parsed.toString();
  }

  async fetchVersion(url, signal) {
    const response = await this.fetchImpl(this._url(url, `${Date.now()}-${Math.random()}`), {
      cache: "no-store",
      signal,
    });
    if (!response.ok) throw new Error(`version fetch failed: ${response.status}`);
    const data = await response.json();
    if (!validVersion(data)) throw new Error("invalid version manifest");
    return { version: data.version, build: data.build };
  }

  // Two reads within the deadline must agree before the connection counts as stable.
  async probeStable() {
    const controller = new AbortController();
    const timer = this.timers.setTimeout(() => controller.abort(), this.timeoutMs);
    try {
      const first = await this.fetchVersion(this.remoteVersionUrl, controller.signal);
      const second = await this.fetchVersion(this.remoteVersionUrl, controller.signal);
      if (!sameVersion(first, second)) return { status: "unstable", first, second };
      return { status: "stable", remote: first };
    } catch (error) {
      return { status: error?.name === "AbortError" ? "timeout" : "offline", error };
    } finally {
      this.timers.clearTimeout(timer);
    }
  }

  attemptsFor(remote) {
    try {
      const record = JSON.parse(this.storage.getItem(ATTEMPT_KEY) || "null");
      return record && record.build === remote.build ? record.count : 0;
    } catch (error) {
      return 0;
    }
  }

  recordAttempt(remote) {
    const count = this.attemptsFor(remote) + 1;
    try {
      this.storage.setItem(ATTEMPT_KEY, JSON.stringify({ build: remote.build, count }));
    } catch (error) {
      // Storage can be unavailable; the update must still proceed.
    }
    return count;
  }

  _report(result) {
    this.onStatus(result);
    return result;
  }

  async apply(remote) {
    if (!this.canReload()) {
      this.pending = remote;
      return this._report({ status: "deferred", remote });
    }
    if (this.attemptsFor(remote) >= MAX_UPDATE_ATTEMPTS) {
      this.pending = null;
      return this._report({ status: "gave_up", remote });
    }
    if (!this.registration || !this.container) {
      this.pending = null;
      return this._report({ status: "no_service_worker", remote });
    }
    this.recordAttempt(remote);
    try {
      if (this.registration.update) await this.registration.update();
    } catch (error) {
      this.pending = null;
      return this._report({ status: "update_failed", remote, error });
    }
    const worker = await waitForWaitingWorker(this.registration, this.timers, this.installTimeoutMs);
    if (!worker) {
      this.pending = null;
      return this._report({ status: "not_installed", remote });
    }
    if (!this.canReload()) {
      // Installed but the app became busy; the worker stays waiting.
      this.pending = remote;
      return this._report({ status: "deferred", remote });
    }
    const activated = await activateWorker(this.container, worker, this.timers, this.activateTimeoutMs);
    if (!activated) {
      this.pending = null;
      return this._report({ status: "activation_failed", remote });
    }
    this.pending = null;
    this.reload();
    return this._report({ status: "reloaded", remote });
  }

  async checkForUpdates() {
    if (this.pending) return this.retryPending();
    const probe = await this.probeStable();
    if (probe.status !== "stable") return this._report({ status: probe.status });
    const remote = probe.remote;
    if (remote.build <= this.runningVersion.build) return this._report({ status: "current", remote });
    return this.apply(remote);
  }

  async retryPending() {
    if (!this.pending) return { status: "idle" };
    if (!this.canReload()) return { status: "deferred", remote: this.pending };
    return this.apply(this.pending);
  }
}
