// Runs the generated web/sw.js in a VM context with fake service worker
// globals, so these tests exercise the shipped worker code itself.
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";

const SOURCE = readFileSync(new URL("../../web/sw.js", import.meta.url), "utf8");
const SCOPE = "https://example.test/lc150-tpms/";
const CACHE_NAME = SOURCE.match(/const CACHE_NAME = "([^"]+)"/)[1];

function key(input) {
  const url = new URL(typeof input === "string" ? input : input.url, SCOPE);
  url.search = "";
  return url.toString();
}

class FakeCache {
  constructor(label) {
    this.label = label;
    this.entries = new Map();
  }

  async addAll(paths) {
    for (const path of paths) this.entries.set(key(path), { from: this.label, url: key(path) });
  }

  async match(input) {
    return this.entries.get(key(input));
  }
}

class FakeCacheStorage {
  constructor() {
    this.caches = new Map();
  }

  async open(name) {
    if (!this.caches.has(name)) this.caches.set(name, new FakeCache(name));
    return this.caches.get(name);
  }

  async keys() {
    return [...this.caches.keys()];
  }

  async delete(name) {
    return this.caches.delete(name);
  }

  async match(input) {
    for (const cache of this.caches.values()) {
      const hit = await cache.match(input);
      if (hit) return hit;
    }
    return undefined;
  }
}

function loadWorker({ online = true } = {}) {
  const handlers = {};
  const calls = { skipWaiting: 0, claim: 0, fetch: [] };
  const caches = new FakeCacheStorage();
  const self = {
    location: new URL("sw.js", SCOPE),
    addEventListener: (type, handler) => { handlers[type] = handler; },
    skipWaiting: () => { calls.skipWaiting += 1; return Promise.resolve(); },
    clients: { claim: () => { calls.claim += 1; return Promise.resolve(); } },
  };
  const fetch = async (request, options) => {
    calls.fetch.push({ url: key(request), options });
    if (!online) throw new TypeError("offline");
    return { from: "network", url: key(request) };
  };
  vm.runInNewContext(SOURCE, { self, caches, fetch, URL, Promise, console });
  return { handlers, calls, caches };
}

async function dispatch(handler, extra) {
  let pending = Promise.resolve();
  let response;
  const event = {
    ...extra,
    waitUntil: (promise) => { pending = promise; },
    respondWith: (promise) => { response = promise; },
  };
  handler(event);
  await pending;
  return response ? await response : undefined;
}

const request = (path, mode = "no-cors") => ({ method: "GET", url: new URL(path, SCOPE).toString(), mode });

test("install caches the app, including the baked version, without taking over", async () => {
  const worker = loadWorker();
  await dispatch(worker.handlers.install, {});
  const cache = await worker.caches.open(CACHE_NAME);
  assert.ok(cache.entries.has(key("./app-version.js")));
  assert.ok(cache.entries.has(key("./index.html")));
  assert.equal(worker.calls.skipWaiting, 0);
});

test("SKIP_WAITING is the only way the new worker takes over", async () => {
  const worker = loadWorker();
  worker.handlers.message({ data: { type: "OTHER" } });
  assert.equal(worker.calls.skipWaiting, 0);
  worker.handlers.message({ data: { type: "SKIP_WAITING" } });
  assert.equal(worker.calls.skipWaiting, 1);
});

test("activate removes older app caches only, then claims clients", async () => {
  const worker = loadWorker();
  await worker.caches.open("lc150-tpms-v1-b1-old");
  await worker.caches.open("unrelated-cache");
  await worker.caches.open(CACHE_NAME);
  await dispatch(worker.handlers.activate, {});
  assert.deepEqual((await worker.caches.keys()).sort(), [CACHE_NAME, "unrelated-cache"].sort());
  assert.equal(worker.calls.claim, 1);
});

test("navigation is served from this worker's cache even when online", async () => {
  const worker = loadWorker({ online: true });
  await dispatch(worker.handlers.install, {});
  const response = await dispatch(worker.handlers.fetch, { request: request("./", "navigate") });
  assert.equal(response.from, CACHE_NAME);
  const withQuery = await dispatch(worker.handlers.fetch, { request: request("./index.html?x=1", "navigate") });
  assert.equal(withQuery.from, CACHE_NAME);
  assert.equal(worker.calls.fetch.length, 0);
});

test("navigation falls back to the network before anything is cached", async () => {
  const worker = loadWorker({ online: true });
  const response = await dispatch(worker.handlers.fetch, { request: request("./", "navigate") });
  assert.equal(response.from, "network");
});

test("modules come from this worker's cache generation, not an older one", async () => {
  const worker = loadWorker();
  const older = await worker.caches.open("lc150-tpms-v1-b1-old");
  older.entries.set(key("./app.js"), { from: "old-generation" });
  await dispatch(worker.handlers.install, {});
  const response = await dispatch(worker.handlers.fetch, { request: request("./app.js") });
  assert.equal(response.from, CACHE_NAME);
});

test("version.json comes from the network without the HTTP cache", async () => {
  const worker = loadWorker({ online: true });
  await dispatch(worker.handlers.install, {});
  const response = await dispatch(worker.handlers.fetch, { request: request("./version.json?probe=1") });
  assert.equal(response.from, "network");
  assert.equal(worker.calls.fetch[0].options.cache, "no-store");
});

test("version.json falls back to the cache when offline", async () => {
  const worker = loadWorker({ online: false });
  await dispatch(worker.handlers.install, {});
  const response = await dispatch(worker.handlers.fetch, { request: request("./version.json") });
  assert.equal(response.from, CACHE_NAME);
});
