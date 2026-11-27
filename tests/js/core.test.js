const test = require("node:test");
const assert = require("node:assert/strict");
const core = require("../../web/core.js");

test("createLineDecoder handles Hebrew line split at every byte offset", () => {
  const line = '{"t":"config","name":"לנד קרוזר 150"}';
  const bytes = new TextEncoder().encode(line + "\n");
  for (let step = 1; step <= 20; step++) {
    const dec = core.createLineDecoder();
    const out = [];
    for (let i = 0; i < bytes.length; i += step) {
      out.push(...dec.push(bytes.slice(i, i + step)));
    }
    assert.deepEqual(out, [line]);
  }
});

test("checkProto returns all three outcomes", () => {
  assert.equal(core.checkProto(2, 2), "ok");
  assert.equal(core.checkProto(1, 2), "pi_older");
  assert.equal(core.checkProto(3, 2), "app_older");
});

test("routeMessage treats message without t as proto1", () => {
  assert.equal(core.routeMessage({ state: "MONITOR" }), "proto1");
  assert.equal(core.routeMessage({ t: "state", proto: 2 }), "state");
});

test("linkState switches at LINK_TIMEOUT_MS", () => {
  assert.equal(core.linkState(1000, 1000 + core.LINK_TIMEOUT_MS, true), "live");
  assert.equal(core.linkState(1000, 1000 + core.LINK_TIMEOUT_MS + 1, true), "nolink");
  assert.equal(core.linkState(1000, 1000, false), "nolink");
});

test("statusToCardClass covers every status", () => {
  assert.equal(core.statusToCardClass("ALERT", "HIGHWAY"), "alert");
  assert.equal(core.statusToCardClass("WARN", "HIGHWAY"), "warn");
  assert.equal(core.statusToCardClass("STALE", "HIGHWAY"), "stale");
  assert.equal(core.statusToCardClass("NO_THRESHOLD", "HIGHWAY"), "nothreshold");
  assert.equal(core.statusToCardClass("NO_SIGNAL", "HIGHWAY"), "nosignal");
  assert.equal(core.statusToCardClass("UNPAIRED", "HIGHWAY"), "unpaired");
  assert.equal(core.statusToCardClass("OK", "HIGHWAY"), "ok");
  assert.equal(core.statusToCardClass("OK", "OFFROAD"), "offroad");
});
