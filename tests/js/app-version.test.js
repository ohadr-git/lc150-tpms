// The header must show the version of the running code (app-version.js), even
// when the published version.json already names a newer build.
import test from "node:test";
import assert from "node:assert/strict";

import { App, formatVersion } from "../../web/app.js";
import { APP_VERSION } from "../../web/app-version.js";

function fakeDocument() {
  const nodes = new Map();
  return {
    nodes,
    getElementById: (id) => {
      if (!nodes.has(id)) nodes.set(id, { id, textContent: "" });
      return nodes.get(id);
    },
    querySelector: () => null,
  };
}

function memoryStorage() {
  const values = new Map();
  return {
    getItem: (name) => (values.has(name) ? values.get(name) : null),
    setItem: (name, value) => values.set(name, String(value)),
  };
}

test("the header shows the baked version, not the newer published one", async (t) => {
  const published = { version: APP_VERSION.version, build: APP_VERSION.build + 40 };
  const realFetch = globalThis.fetch;
  const fetched = [];
  globalThis.fetch = async (url) => {
    fetched.push(String(url));
    return { ok: true, status: 200, json: async () => published };
  };
  t.after(() => { globalThis.fetch = realFetch; });

  const documentRef = fakeDocument();
  const app = new App({ documentRef, storage: memoryStorage() });
  app.notify = () => {};
  await app.initUpdater();

  assert.equal(documentRef.nodes.get("app-version").textContent, formatVersion(APP_VERSION));
  assert.notEqual(documentRef.nodes.get("app-version").textContent, formatVersion(published));
  assert.ok(fetched.length > 0 && fetched.every((url) => new URL(url).pathname.endsWith("/version.json")));
  assert.equal(app.updater.runningVersion, APP_VERSION);
});
