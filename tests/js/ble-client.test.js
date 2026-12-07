import test from "node:test";
import assert from "node:assert/strict";

import { BleClient, ConnectionState } from "../../web/ble-client.js";
import {
  FakeAdapter,
  FakeCharacteristic,
  FakeClock,
  FakeDevice,
  autoRespond,
  encodeMessage,
  encodeResponse,
  flush,
} from "./fakes.js";

function setup(options = {}) {
  const tx = new FakeCharacteristic();
  const rx = new FakeCharacteristic();
  const device = new FakeDevice(tx, rx);
  const adapter = new FakeAdapter(device);
  const clock = new FakeClock();
  const telemetry = [];
  const errors = [];
  const states = [];
  autoRespond(rx, tx);
  const client = new BleClient({
    adapter,
    timers: clock,
    reconnectDelays: [1000],
    ackTimeoutMs: 5000,
    onTelemetry: (message) => telemetry.push(message),
    onProtocolError: (error) => errors.push(error),
    onStateChange: (state, detail) => states.push({ state, detail }),
    ...options,
  });
  return { client, tx, rx, device, adapter, clock, telemetry, errors, states };
}

test("connect subscribes before startNotifications and reaches ready", async () => {
  const { client, tx, adapter } = setup();
  assert.equal(await client.connect({ userInitiated: true }), true);
  assert.equal(client.state, ConnectionState.READY);
  assert.equal(adapter.requestCalls, 1);
  const listenIndex = tx.order.findIndex((entry) => entry.startsWith("listen:characteristicvaluechanged"));
  const startIndex = tx.order.indexOf("start");
  assert.ok(listenIndex >= 0 && startIndex > listenIndex, tx.order.join(","));
  await client.disconnect();
});

test("offline commands fail immediately", async () => {
  const { client } = setup();
  await assert.rejects(client.sendCommand("ping"), (error) => error.code === "OFFLINE");
});

test("fragmented and coalesced telemetry is reassembled", async () => {
  const { client, tx, telemetry } = setup();
  await client.connect({ userInitiated: true });
  const first = encodeMessage({ v: 1, state: "MONITOR", source: "none", receiver_status: "not_configured", tires: {} });
  const second = encodeMessage({ v: 1, state: "MONITOR", source: "none", receiver_status: "not_configured", tires: { FL: { primary: "NO_DATA" } } });
  tx.emitBytes(first.subarray(0, 5));
  assert.equal(telemetry.length, 0);
  tx.emitBytes(new Uint8Array([...first.subarray(5), ...second]));
  assert.equal(telemetry.length, 2);
  assert.equal(telemetry[1].tires.FL.primary, "NO_DATA");
  await client.disconnect();
});

test("split UTF-8 telemetry is decoded", async () => {
  const { client, tx, telemetry } = setup();
  await client.connect({ userInitiated: true });
  const bytes = new TextEncoder().encode(JSON.stringify({ v: 1, state: "MONITOR", name: "KTM ☃", tires: {} }) + "\n");
  const index = bytes.findIndex((byte, position) =>
    byte === 0xe2 && bytes[position + 1] === 0x98 && bytes[position + 2] === 0x83);
  tx.emitBytes(bytes.subarray(0, index + 1));
  tx.emitBytes(bytes.subarray(index + 1));
  assert.equal(telemetry[0].name, "KTM ☃");
  await client.disconnect();
});

test("malformed notifications report protocol errors", async () => {
  const { client, tx, errors } = setup();
  await client.connect({ userInitiated: true });
  tx.emitBytes(new TextEncoder().encode("bad-json\n"));
  assert.equal(errors[0].code, "INVALID_JSON");
  await client.disconnect();
});

test("a truncated first notification does not stop the handshake", async () => {
  // Bench round 2: the phone subscribed while a frame was being sent and its
  // first line was the tail of that frame. The client must skip that line,
  // still receive the hello response and reach READY.
  const { client, tx, telemetry, errors } = setup();
  const start = tx.startNotifications.bind(tx);
  tx.startNotifications = async () => {
    await start();
    tx.emitBytes(new TextEncoder().encode('5W","asset":"lc150_2015","tires":{}}\n'));
    tx.emitBytes(encodeMessage({ v: 1, state: "MONITOR", source: "none", receiver_status: "not_configured", tires: {} }));
  };
  assert.equal(await client.connect({ userInitiated: true }), true);
  assert.equal(client.state, ConnectionState.READY);
  assert.deepEqual(client.protocolInfo, { protocol: 1, source: "none" });
  assert.equal(telemetry.length, 1);
  assert.equal(telemetry[0].source, "none");
  assert.deepEqual(errors.map((error) => error.code), ["INVALID_JSON"]);
  await client.disconnect();
});

test("a bad line between good ones keeps later responses flowing", async () => {
  const { client, tx, errors } = setup();
  await client.connect({ userInitiated: true });
  tx.emitBytes(new TextEncoder().encode("garbage\n"));
  assert.deepEqual(await client.sendCommand("ping"), { pong: true });
  assert.equal(client.state, ConnectionState.READY);
  assert.equal(errors.length, 1);
  await client.disconnect();
});

test("manual disconnect does not reconnect and rejects pending commands", async () => {
  const { client, tx, rx, clock } = setup();
  await client.connect({ userInitiated: true });
  rx.onWrite = () => {};
  const pending = client.sendCommand("mode.toggle", {}, { id: "pending" });
  const rejection = assert.rejects(pending, (error) => error.code === "DISCONNECTED");
  await flush();
  await client.disconnect();
  await rejection;
  assert.equal(client.state, ConnectionState.IDLE);
  await clock.tick(10000);
  assert.equal(client.state, ConnectionState.IDLE);
});

test("unexpected disconnect reconnects without another device chooser", async () => {
  const { client, device, adapter, clock } = setup();
  await client.connect({ userInitiated: true });
  device.drop();
  assert.equal(client.state, ConnectionState.RECONNECT_WAIT);
  await clock.tick(1000);
  assert.equal(client.state, ConnectionState.READY);
  assert.equal(adapter.requestCalls, 1);
  await client.disconnect();
});

test("reconnect without a permitted device returns to idle", async () => {
  const { client, device, adapter, clock } = setup();
  await client.connect({ userInitiated: true });
  adapter.devices = [];
  client.device = null;
  device.drop();
  await clock.tick(1000);
  assert.equal(client.state, ConnectionState.IDLE);
  assert.equal(adapter.requestCalls, 1);
});

test("acknowledgement timeout reports unknown outcome", async () => {
  const { client, tx, rx, clock } = setup();
  await client.connect({ userInitiated: true });
  rx.onWrite = () => {};
  const pending = client.sendCommand("ping", {}, { id: "late" });
  const rejection = assert.rejects(pending, (error) =>
    error.code === "ACK_TIMEOUT" && error.outcome === "unknown");
  await flush();
  await clock.tick(5000);
  await rejection;
  tx.emitBytes(encodeResponse("late", { pong: true }));
  await flush();
});

test("write failure is reported and the next command runs", async () => {
  const { client, tx, rx } = setup();
  await client.connect({ userInitiated: true });
  rx.onWrite = () => { throw new Error("boom"); };
  await assert.rejects(client.sendCommand("ping"), (error) => error.code === "WRITE_FAILED");
  autoRespond(rx, tx);
  const result = await client.sendCommand("ping");
  assert.deepEqual(result, { pong: true });
  await client.disconnect();
});

test("queue limit rejects excess commands and disconnect rejects queued work", async () => {
  const { client, tx, rx } = setup();
  await client.connect({ userInitiated: true });
  client.maxQueue = 2;
  rx.onWrite = () => new Promise(() => {});
  const first = client.sendCommand("ping");
  const second = client.sendCommand("ping");
  await assert.rejects(client.sendCommand("ping"), (error) => error.code === "BUSY");
  const firstRejection = assert.rejects(first, (error) => error.code === "DISCONNECTED");
  const secondRejection = assert.rejects(second, (error) => error.code === "DISCONNECTED");
  await client.disconnect();
  await firstRejection;
  await secondRejection;
});
