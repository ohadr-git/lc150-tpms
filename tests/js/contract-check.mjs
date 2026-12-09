// Bridge for tests/contract/test_stage5_contract.py. It runs the real web
// client code on bytes the real daemon produced, so the two sides are tested
// against each other rather than against hand-written copies.
//
//   node contract-check.mjs constants
//     Prints the web side's protocol constants as JSON.
//   node contract-check.mjs stream <file> <chunk-bytes>
//     Feeds <file> to BleClient's notification handler in <chunk-bytes>
//     pieces, as BLE notifications would arrive, and prints what the client
//     made of it: telemetry states, responses and protocol errors.

import { readFileSync } from "node:fs";

// Namespace imports: a constant missing from either module shows up as null in
// the constants output (and fails the Python comparison) instead of stopping
// the bridge before it can report anything.
import * as bleClient from "../../web/ble-client.js";
import * as protocol from "../../web/protocol.js";

const { BleClient } = bleClient;
const { CommandFramer } = protocol;
const [mode, path, chunkArg] = process.argv.slice(2);

if (mode === "constants") {
  const value = (module, name) => (name in module ? module[name] : null);
  console.log(JSON.stringify({
    PROTOCOL_VERSION: value(protocol, "PROTOCOL_VERSION"),
    MAX_COMMAND_BYTES: value(protocol, "MAX_COMMAND_BYTES"),
    MAX_NOTIFICATION_BYTES: value(protocol, "MAX_NOTIFICATION_BYTES"),
    MAX_WRITE_BYTES: value(protocol, "MAX_WRITE_BYTES"),
    UART_SVC: value(protocol, "UART_SVC"),
    UART_RX: value(protocol, "UART_RX"),
    UART_TX: value(protocol, "UART_TX"),
    HELLO_TIMEOUT_MS: value(bleClient, "HELLO_TIMEOUT_MS"),
    ACK_TIMEOUT_MS: value(bleClient, "ACK_TIMEOUT_MS"),
  }));
} else if (mode === "stream") {
  const data = readFileSync(path);
  const chunkBytes = Number(chunkArg);
  if (!Number.isInteger(chunkBytes) || chunkBytes <= 0) throw new Error("chunk size must be a positive integer");
  const telemetry = [];
  const telemetryMessages = [];
  const responses = [];
  const errors = [];
  const client = new BleClient({
    adapter: {},
    onTelemetry: (message) => {
      telemetry.push(message.state);
      telemetryMessages.push(message);
    },
    onProtocolError: (error) => errors.push(error.code || error.message),
  });
  client.framer = new CommandFramer();
  // Record each response, then let the client's own handler process it.
  const handleResponse = client._handleResponse.bind(client);
  client._handleResponse = (message) => {
    responses.push({
      id: message.id,
      ok: message.ok,
      code: message.ok ? null : message.error.code,
      result: message.ok ? message.result : null,
    });
    handleResponse(message);
  };
  for (let offset = 0; offset < data.length; offset += chunkBytes) {
    const piece = data.subarray(offset, offset + chunkBytes);
    // Web Bluetooth delivers each notification value as a DataView.
    client._handleNotification({ target: { value: new DataView(piece.buffer, piece.byteOffset, piece.byteLength) } });
  }
  console.log(JSON.stringify({ telemetry, telemetry_messages: telemetryMessages, responses, errors }));
} else if (mode === "write-chunks") {
  // node contract-check.mjs write-chunks <file>
  //   <file> holds {"command": ..., "payload": ...}. Sends it through the real
  //   BleClient and prints each characteristic write, base64-encoded.
  const { command, payload } = JSON.parse(readFileSync(path, "utf-8"));
  const writes = [];
  const client = new BleClient({
    adapter: {},
    idPrefix: "contract",
    // No response comes back here; keep the acknowledgement timer inert.
    timers: { setTimeout: () => 0, clearTimeout: () => {} },
  });
  client.state = bleClient.ConnectionState.READY;
  client.rx = {
    writeValueWithResponse: async (data) => {
      writes.push(Buffer.from(data).toString("base64"));
    },
  };
  client.sendCommand(command, payload).catch(() => {});
  // _pump awaits each write; let those microtasks and immediates run.
  for (let round = 0; round < 1000 && client.processing && !client.pending.values().next().value?.sent; round += 1) {
    await new Promise((resolve) => setImmediate(resolve));
  }
  console.log(JSON.stringify({ writes }));
} else {
  throw new Error(`unknown mode: ${mode}`);
}
