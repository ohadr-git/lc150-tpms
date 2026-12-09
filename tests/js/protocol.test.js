import test from "node:test";
import assert from "node:assert/strict";

import {
  CommandFramer,
  MAX_WRITE_BYTES,
  PROTOCOL_VERSION,
  ProtocolError,
  encodeCommand,
  parseLine,
  splitCommandWrites,
} from "../../web/protocol.js";
import { createProfilePayload } from "../../web/ui-model.js";

const encoder = new TextEncoder();

test("encodeCommand creates a valid envelope", () => {
  const bytes = encodeCommand("c-1", "ping", {});
  const message = parseLine(bytes.subarray(0, bytes.length - 1));
  assert.equal(message.v, PROTOCOL_VERSION);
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

const telemetry = (seq) => encoder.encode(JSON.stringify({ v: PROTOCOL_VERSION, state: "MONITOR", seq, tires: {} }) + "\n");

test("framer rejects oversized messages", () => {
  const framer = new CommandFramer(8);
  assert.deepEqual(framer.feed(encoder.encode('{"v":1,"id":"x"}')), []);
  assert.deepEqual(framer.popErrors().map((error) => error.code), ["MESSAGE_TOO_LARGE"]);
  assert.equal(framer.buffer.length, 0);
  assert.deepEqual(framer.popErrors(), []);
});

test("invalid JSON is rejected", () => {
  const framer = new CommandFramer();
  assert.deepEqual(framer.feed(encoder.encode("not-json\n")), []);
  assert.deepEqual(framer.popErrors().map((error) => error.code), ["INVALID_JSON"]);
});

test("a truncated first line is skipped and the next line is delivered", () => {
  // The bench failure: the first notification line was the tail of a frame.
  const framer = new CommandFramer();
  const tail = encoder.encode('5W","asset":"lc150_2015","tires":{}}\n');
  const messages = framer.feed(new Uint8Array([...tail, ...telemetry(2)]));
  assert.deepEqual(messages.map((message) => message.seq), [2]);
  assert.deepEqual(framer.popErrors().map((error) => error.code), ["INVALID_JSON"]);
});

test("the framer keeps working after a bad line in an earlier chunk", () => {
  const framer = new CommandFramer();
  assert.deepEqual(framer.feed(encoder.encode('5W","tires":{}}\n')), []);
  assert.equal(framer.popErrors().length, 1);
  assert.deepEqual(framer.feed(telemetry(3)).map((message) => message.seq), [3]);
  assert.deepEqual(framer.feed(telemetry(4)).map((message) => message.seq), [4]);
  assert.deepEqual(framer.popErrors(), []);
});

test("a bad line split across chunks is skipped once", () => {
  const framer = new CommandFramer();
  assert.deepEqual(framer.feed(encoder.encode('5W","as')), []);
  assert.deepEqual(framer.feed(new Uint8Array([...encoder.encode('set":"x"}\n'), ...telemetry(5)])).map((m) => m.seq), [5]);
  assert.equal(framer.popErrors().length, 1);
});

test("an oversize line is skipped up to its newline, then framing resumes", () => {
  const framer = new CommandFramer(64);
  assert.deepEqual(framer.feed(encoder.encode("x".repeat(100))), []);
  assert.deepEqual(framer.feed(new Uint8Array([...encoder.encode("yyy\n"), ...telemetry(6)])).map((m) => m.seq), [6]);
  assert.deepEqual(framer.popErrors().map((error) => error.code), ["MESSAGE_TOO_LARGE"]);
});

test("good lines around a bad line in one chunk are all delivered", () => {
  const framer = new CommandFramer();
  const bytes = new Uint8Array([...telemetry(7), ...encoder.encode("garbage\n"), ...telemetry(8)]);
  assert.deepEqual(framer.feed(bytes).map((message) => message.seq), [7, 8]);
  assert.equal(framer.popErrors().length, 1);
});

test("split UTF-8 is decoded correctly", () => {
  const framer = new CommandFramer();
  const bytes = encoder.encode(JSON.stringify({ v: PROTOCOL_VERSION, state: "MONITOR", name: "KTM ☃", tires: {} }) + "\n");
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

test("non-finite payload numbers are refused instead of sent as null", () => {
  for (const value of [Infinity, -Infinity, NaN]) {
    assert.throws(
      () => encodeCommand("c", "profile.thresholds", { thresholds: { target_psi: value } }),
      (error) => error.code === "INVALID_PAYLOAD",
    );
  }
});

test("a message with an overflowing number is rejected", () => {
  const line = encoder.encode(`{"v":${PROTOCOL_VERSION},"state":"MONITOR","tires":{"FL":{"psi":1e400}}}`);
  assert.throws(() => parseLine(line), (error) => error.code === "INVALID_JSON");
});

test("splitCommandWrites keeps every byte in pieces of at most MAX_WRITE_BYTES", () => {
  const bytes = encodeCommand("c", "ping", { pad: "é".repeat(MAX_WRITE_BYTES) });
  const pieces = splitCommandWrites(bytes);
  assert.ok(pieces.length > 1);
  for (const piece of pieces) assert.ok(piece.length <= MAX_WRITE_BYTES);
  const joined = new Uint8Array(pieces.reduce((total, piece) => total + piece.length, 0));
  let offset = 0;
  for (const piece of pieces) {
    joined.set(piece, offset);
    offset += piece.length;
  }
  assert.deepEqual(joined, bytes);
});

test("a short command is one write", () => {
  const bytes = encodeCommand("c", "ping", {});
  assert.equal(splitCommandWrites(bytes).length, 1);
});

test("the largest profile the UI can create fits the command limit in 512-byte writes", () => {
  const payload = createProfilePayload({
    id: "new_profile",
    name: "🚙".repeat(24),
    layout: "5W",
    targetPsi: 35.123456789012345,
  });
  const bytes = encodeCommand("c", "profile.create", payload);
  assert.ok(bytes.length > MAX_WRITE_BYTES, `only ${bytes.length} bytes`);
  const pieces = splitCommandWrites(bytes);
  for (const piece of pieces) assert.ok(piece.length <= MAX_WRITE_BYTES);
  const joined = new Uint8Array(pieces.reduce((total, piece) => total + piece.length, 0));
  let offset = 0;
  for (const piece of pieces) {
    joined.set(piece, offset);
    offset += piece.length;
  }
  assert.deepEqual(joined, bytes);
});
