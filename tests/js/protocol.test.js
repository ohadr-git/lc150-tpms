import test from "node:test";
import assert from "node:assert/strict";

import { CommandFramer, ProtocolError, encodeCommand, parseLine } from "../../web/protocol.js";

const encoder = new TextEncoder();

test("encodeCommand creates a valid envelope", () => {
  const bytes = encodeCommand("c-1", "ping", {});
  const message = parseLine(bytes.subarray(0, bytes.length - 1));
  assert.equal(message.v, 1);
  assert.equal(message.id, "c-1");
  assert.equal(message.command, "ping");
  assert.deepEqual(message.payload, {});
});

test("framer handles fragmented and coalesced messages", () => {
  const framer = new CommandFramer();
  const first = encodeCommand("a", "ping", {});
  const second = encodeCommand("b", "ping", {});
  assert.deepEqual(framer.feed(first.subarray(0, 4)), []);
  const messages = framer.feed(new Uint8Array([...first.subarray(4), ...second]));
  assert.deepEqual(messages.map((message) => message.id), ["a", "b"]);
});

test("framer rejects oversized messages", () => {
  const framer = new CommandFramer(8);
  assert.throws(() => framer.feed(encoder.encode('{"v":1,"id":"x"}')), (error) => error.code === "MESSAGE_TOO_LARGE");
  assert.equal(framer.buffer.length, 0);
});

test("invalid JSON is rejected", () => {
  const framer = new CommandFramer();
  assert.throws(() => framer.feed(encoder.encode("not-json\n")), (error) => error.code === "INVALID_JSON");
});

test("split UTF-8 is decoded correctly", () => {
  const framer = new CommandFramer();
  const bytes = encoder.encode(JSON.stringify({ v: 1, state: "MONITOR", name: "KTM ☃", tires: {} }) + "\n");
  const index = bytes.findIndex((byte, position) =>
    byte === 0xe2 && bytes[position + 1] === 0x98 && bytes[position + 2] === 0x83);
  assert.ok(index >= 0);
  assert.deepEqual(framer.feed(bytes.subarray(0, index + 1)), []);
  const messages = framer.feed(bytes.subarray(index + 1));
  assert.equal(messages[0].name, "KTM ☃");
});

test("invalid command id and payload are rejected", () => {
  assert.throws(() => encodeCommand("", "ping", {}), (error) => error.code === "INVALID_COMMAND_ID");
  assert.throws(() => encodeCommand("c", "PING", {}), (error) => error.code === "INVALID_COMMAND");
  assert.throws(() => encodeCommand("c", "ping", []), (error) => error.code === "INVALID_PAYLOAD");
});

test("ProtocolError carries a code", () => {
  const error = new ProtocolError("X", "x");
  assert.equal(error.code, "X");
});
