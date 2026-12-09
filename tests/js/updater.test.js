import test from "node:test";
import assert from "node:assert/strict";

import {
  ACTIVATE_TIMEOUT_MS,
  DEFAULT_TIMEOUT_MS,
  INSTALL_TIMEOUT_MS,
  MAX_UPDATE_ATTEMPTS,
  Updater,
} from "../../web/updater.js";
import { FakeClock, flush } from "./fakes.js";

const RUNNING = Object.freeze({ version: "v1", build: 5 });

function jsonResponse(value) {
  return { ok: true, status: 200, json: async () => value };
}

function storage(initial = {}) {
  const values = new Map(Object.entries(initial));
  return {
    values,
    getItem: (key) => (values.has(key) ? values.get(key) : null),
    setItem: (key, value) => values.set(key, String(value)),
  };
}

class FakeWorker extends EventTarget {
  constructor(container, { honoursSkipWaiting = true } = {}) {
    super();
    this.state = "installing";
    this.messages = [];
    this.container = container;
    this.honoursSkipWaiting = honoursSkipWaiting;
  }

  setState(state) {
    this.state = state;
    this.dispatchEvent(new Event("statechange"));
  }

  postMessage(message) {
    this.messages.push(message);
    if (message?.type === "SKIP_WAITING" && this.honoursSkipWaiting) {
      queueMicrotask(() => {
        this.setState("activated");
        this.container.dispatchEvent(new Event("controllerchange"));
      });
    }
  }
}

// Models ServiceWorkerRegistration: update() fetches sw.js and, when it
// changed, a new worker installs and then waits.
class FakeRegistration extends EventTarget {
  constructor(container, { installs = true, honoursSkipWaiting = true } = {}) {
    super();
    this.container = container;
    this.installs = installs;
    this.honoursSkipWaiting = honoursSkipWaiting;
    this.installing = null;
    this.waiting = null;
    this.updates = 0;
  }

  async update() {
    this.updates += 1;
    if (!this.installs) return;
    const worker = new FakeWorker(this.container, { honoursSkipWaiting: this.honoursSkipWaiting });
    this.installing = worker;
    this.dispatchEvent(new Event("updatefound"));
    queueMicrotask(() => {
      this.installing = null;
      this.waiting = worker;
      worker.setState("installed");
    });
  }
}

function versionFetch(...responses) {
  const calls = [];
  const fetchImpl = async (url, options) => {
    calls.push({ url, options });
    const next = responses.length > 1 ? responses.shift() : responses[0];
    if (next instanceof Error) throw next;
    if (typeof next === "function") return next(url, options);
    return jsonResponse(next);
  };
  return { fetchImpl, calls };
}

function makeUpdater({ remote, registrationOptions, ...options } = {}) {
  const clock = new FakeClock();
  const container = new EventTarget();
  const registration = new FakeRegistration(container, registrationOptions);
  const fetcher = versionFetch(...(Array.isArray(remote) ? remote : [remote]));
  const store = options.storage || storage();
  let reloads = 0;
  const statuses = [];
  const updater = new Updater({
    runningVersion: RUNNING,
    timers: clock,
    fetchImpl: fetcher.fetchImpl,
    serviceWorkerRegistration: registration,
    serviceWorkerContainer: container,
    canReload: () => true,
    reload: () => { reloads += 1; },
    storage: store,
    onStatus: (result) => statuses.push(result.status),
    ...options,
  });
  return {
    updater,
    clock,
    registration,
    calls: fetcher.calls,
    store,
    statuses,
    get reloads() { return reloads; },
  };
}

test("the constructor requires the baked running version", () => {
  assert.throws(() => new Updater({}), TypeError);
  assert.throws(() => new Updater({ runningVersion: { version: "v1", build: 0 } }), TypeError);
});

test("the probe reads the published version.json without the HTTP cache", async () => {
  const env = makeUpdater({ remote: { version: "v1", build: 5 } });
  await env.updater.checkForUpdates();
  assert.equal(env.calls.length, 2);
  for (const call of env.calls) {
    const url = new URL(call.url);
    assert.equal(url.pathname, "/version.json");
    assert.ok(url.searchParams.get("probe"));
    assert.equal(call.options.cache, "no-store");
  }
});

test("a stable newer published build installs, activates and reloads once", async () => {
  const env = makeUpdater({ remote: { version: "v1", build: 6 } });
  const result = await env.updater.checkForUpdates();
  assert.equal(result.status, "reloaded");
  assert.equal(env.registration.updates, 1);
  assert.deepEqual(env.registration.waiting.messages, [{ type: "SKIP_WAITING" }]);
  assert.equal(env.reloads, 1);
});

test("the same or an older published build keeps the running app", async () => {
  for (const build of [5, 4]) {
    const env = makeUpdater({ remote: { version: "v1", build } });
    assert.equal((await env.updater.checkForUpdates()).status, "current");
    assert.equal(env.registration.updates, 0);
    assert.equal(env.reloads, 0);
  }
});

test("probes that disagree keep the running app", async () => {
  const env = makeUpdater({ remote: [{ version: "v1", build: 6 }, { version: "v1", build: 7 }] });
  assert.equal((await env.updater.checkForUpdates()).status, "unstable");
  assert.equal(env.registration.updates, 0);
});

test("a network failure keeps the running app", async () => {
  const env = makeUpdater({ remote: new Error("offline") });
  assert.equal((await env.updater.checkForUpdates()).status, "offline");
  assert.equal(env.reloads, 0);
});

test("a probe slower than the deadline keeps the running app", async () => {
  const hanging = (url, options) => new Promise((resolve, reject) => {
    options.signal.addEventListener("abort", () => {
      const error = new Error("aborted");
      error.name = "AbortError";
      reject(error);
    });
  });
  const env = makeUpdater({ remote: hanging });
  const pending = env.updater.checkForUpdates();
  await flush();
  await env.clock.tick(DEFAULT_TIMEOUT_MS);
  assert.equal((await pending).status, "timeout");
  assert.equal(env.registration.updates, 0);
});

test("a busy app defers without installing, then applies when idle", async () => {
  let busy = true;
  const env = makeUpdater({ remote: { version: "v1", build: 6 }, canReload: () => !busy });
  assert.equal((await env.updater.checkForUpdates()).status, "deferred");
  assert.equal(env.registration.updates, 0);
  assert.equal(env.reloads, 0);
  busy = false;
  assert.equal((await env.updater.retryPending()).status, "reloaded");
  assert.equal(env.reloads, 1);
});

test("an app that becomes busy during install keeps the new worker waiting", async () => {
  let calls = 0;
  const env = makeUpdater({
    remote: { version: "v1", build: 6 },
    canReload: () => { calls += 1; return calls === 1; },
  });
  assert.equal((await env.updater.checkForUpdates()).status, "deferred");
  assert.equal(env.registration.waiting.state, "installed");
  assert.deepEqual(env.registration.waiting.messages, []);
  assert.equal(env.reloads, 0);
});

test("no reload when no new worker installs, and the attempt is counted", async () => {
  const env = makeUpdater({ remote: { version: "v1", build: 6 }, registrationOptions: { installs: false } });
  const pending = env.updater.checkForUpdates();
  await flush();
  await env.clock.tick(INSTALL_TIMEOUT_MS);
  assert.equal((await pending).status, "not_installed");
  assert.equal(env.reloads, 0);
  assert.equal(env.updater.attemptsFor({ build: 6 }), 1);
});

test("no reload when the new worker does not take control", async () => {
  const env = makeUpdater({
    remote: { version: "v1", build: 6 },
    registrationOptions: { honoursSkipWaiting: false },
  });
  const pending = env.updater.checkForUpdates();
  await flush();
  await env.clock.tick(ACTIVATE_TIMEOUT_MS);
  assert.equal((await pending).status, "activation_failed");
  assert.equal(env.reloads, 0);
});

test("the attempt cap stops retries for one build and a newer build resets it", async () => {
  const store = storage({ tpms_update_attempts: JSON.stringify({ build: 6, count: MAX_UPDATE_ATTEMPTS }) });
  const capped = makeUpdater({ remote: { version: "v1", build: 6 }, storage: store });
  assert.equal((await capped.updater.checkForUpdates()).status, "gave_up");
  assert.equal(capped.registration.updates, 0);
  const newer = makeUpdater({ remote: { version: "v1", build: 7 }, storage: store });
  assert.equal((await newer.updater.checkForUpdates()).status, "reloaded");
});

test("without a service worker the running app is kept", async () => {
  const env = makeUpdater({ remote: { version: "v1", build: 6 }, serviceWorkerRegistration: null });
  assert.equal((await env.updater.checkForUpdates()).status, "no_service_worker");
  assert.equal(env.reloads, 0);
});

test("unavailable storage does not stop an update", async () => {
  const broken = {
    getItem: () => { throw new Error("storage denied"); },
    setItem: () => { throw new Error("storage denied"); },
  };
  const env = makeUpdater({ remote: { version: "v1", build: 6 }, storage: broken });
  const result = await env.updater.checkForUpdates();
  assert.equal(result.status, "reloaded");
  assert.equal(env.reloads, 1);
});
