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

class FakeRequest {
  constructor(url, options = {}) {
    this.url = new URL(url, SCOPE).toString();
    this.cache = options.cache || "default";
  }
}

class FakeCache {
  constructor(label, fetchImpl) {
    this.label = label;
    this.fetchImpl = fetchImpl;
    this.entries = new Map();
  }

  async addAll(requests) {
    for (const request of requests) {
      const response = await this.fetchImpl(request);
      this.entries.set(key(request), { from: this.label, url: key(request), response });
    }
  }

  async match(input) {
    return this.entries.get(key(input));
  }
}

class FakeCacheStorage {
  constructor(fetchImpl) {
    this.fetchImpl = fetchImpl;
    this.caches = new Map();
  }

  async open(name) {
    if (!this.caches.has(name)) this.caches.set(name, new FakeCache(name, this.fetchImpl));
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

const BUILD_MATCH = SOURCE.match(/const BUILD = (\d+)/);
const VERSION_MATCH = SOURCE.match(/const VERSION = (".*?")/);
const WORKER_BUILD = BUILD_MATCH ? Number(BUILD_MATCH[1]) : 1;
const WORKER_VERSION = VERSION_MATCH ? JSON.parse(VERSION_MATCH[1]) : "v1.1-offline";

function loadWorker({ online = true, published = null } = {}) {
  const handlers = {};
  const calls = { skipWaiting: 0, claim: 0, fetch: [] };
  const version = published || { version: WORKER_VERSION, build: WORKER_BUILD };

  async function fetch(request, options) {
    const req = typeof request === "string" ? new FakeRequest(request, options) : request;
    const cacheMode = req.cache !== undefined ? req.cache : options?.cache;
    calls.fetch.push({ url: key(req), options: { cache: cacheMode } });
    if (!online) throw new TypeError("offline");
    if (key(req).endsWith("/version.json")) {
      return { ok: true, from: "network", json: async () => version };
    }
    return { from: "network", url: key(req) };
  }

  const caches = new FakeCacheStorage(fetch);
  const self = {
    location: new URL("sw.js", SCOPE),
    addEventListener: (type, handler) => { handlers[type] = handler; },
    skipWaiting: () => { calls.skipWaiting += 1; return Promise.resolve(); },
    clients: { claim: () => { calls.claim += 1; return Promise.resolve(); } },
  };
  vm.runInNewContext(SOURCE, { self, caches, fetch, URL, Promise, console, Request: FakeRequest });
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
  worker.calls.fetch.length = 0;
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
  const cache = await worker.caches.open(CACHE_NAME);
  cache.entries.set(key("./version.json"), { from: CACHE_NAME, url: key("./version.json") });
  const response = await dispatch(worker.handlers.fetch, { request: request("./version.json") });
  assert.equal(response.from, CACHE_NAME);
});

test("install reads metadata without the HTTP cache and assets with reload", async () => {
  const worker = loadWorker();
  await dispatch(worker.handlers.install, {});
  const metadata = worker.calls.fetch.find((call) => call.url.endsWith("/version.json"));
  assert.equal(metadata.options.cache, "no-store");
  const assets = worker.calls.fetch.filter((call) => !call.url.endsWith("/version.json"));
  assert.ok(assets.length > 1);
  for (const call of assets) assert.equal(call.options.cache, "reload", call.url);
});

test("install refuses a worker whose build metadata does not match the published build", async () => {
  const worker = loadWorker({
    published: { version: WORKER_VERSION, build: WORKER_BUILD + 1 },
  });
  await assert.rejects(dispatch(worker.handlers.install, {}), /build metadata mismatch/);
  const cache = await worker.caches.open(CACHE_NAME);
  assert.equal(cache.entries.size, 0);
});

test("install refuses a worker whose version string does not match the published version", async () => {
  const worker = loadWorker({
    published: { version: `${WORKER_VERSION}-other`, build: WORKER_BUILD },
  });
  await assert.rejects(dispatch(worker.handlers.install, {}), /build metadata mismatch/);
});
