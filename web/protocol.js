export const UART_SVC = "6e400001-b5a3-f393-e0a9-e50e24dcca9e";
export const UART_RX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e";
export const UART_TX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e";
// These must equal PROTOCOL_VERSION, MAX_COMMAND_BYTES and MAX_NOTIFICATION_BYTES
// in daemon/tpms_protocol.py; tests/contract/test_stage5_contract.py compares them.
export const PROTOCOL_VERSION = 2;
// Longest command the client sends; the daemon drops longer command lines.
export const MAX_COMMAND_BYTES = 4096;
// Longest message line the client accepts from the daemon.
export const MAX_NOTIFICATION_BYTES = 8192;
// Longest single Web Bluetooth characteristic write.
export const MAX_WRITE_BYTES = 512;

const encoder = new TextEncoder();
const decoder = new TextDecoder();
const ID_PATTERN = /^[A-Za-z0-9_.:-]{1,64}$/;
const COMMAND_PATTERN = /^[a-z][a-z0-9_.-]{0,63}$/;

function assertFiniteNumbers(value, code) {
  if (typeof value === "number") {
    if (!Number.isFinite(value)) throw new ProtocolError(code, "non-finite number");
    return;
  }
  if (Array.isArray(value)) {
    for (const item of value) assertFiniteNumbers(item, code);
    return;
  }
  if (value && typeof value === "object") {
    for (const item of Object.values(value)) assertFiniteNumbers(item, code);
  }
}

export function splitCommandWrites(bytes) {
  const chunks = [];
  for (let offset = 0; offset < bytes.length; offset += MAX_WRITE_BYTES) {
    chunks.push(bytes.slice(offset, offset + MAX_WRITE_BYTES));
  }
  return chunks;
}

export class ProtocolError extends Error {
  constructor(code, message) {
    super(message);
    this.name = "ProtocolError";
    this.code = code;
  }
}

export function encodeCommand(id, command, payload = {}) {
  if (!ID_PATTERN.test(id)) throw new ProtocolError("INVALID_COMMAND_ID", "invalid command id");
  if (!COMMAND_PATTERN.test(command)) throw new ProtocolError("INVALID_COMMAND", "invalid command");
  if (!payload || typeof payload !== "object" || Array.isArray(payload)) {
    throw new ProtocolError("INVALID_PAYLOAD", "payload must be an object");
  }
  assertFiniteNumbers(payload, "INVALID_PAYLOAD");
  const text = JSON.stringify({ v: PROTOCOL_VERSION, id, command, payload }) + "\n";
  const bytes = encoder.encode(text);
  if (bytes.length > MAX_COMMAND_BYTES) throw new ProtocolError("MESSAGE_TOO_LARGE", "command is too large");
  return bytes;
}

function validateMessage(message) {
  if (!message || typeof message !== "object" || Array.isArray(message)) {
    throw new ProtocolError("INVALID_JSON", "message must be an object");
  }
  assertFiniteNumbers(message, "INVALID_JSON");
  if (message.v !== PROTOCOL_VERSION) {
    throw new ProtocolError("UNSUPPORTED_VERSION", "unsupported protocol version");
  }
  if (Object.prototype.hasOwnProperty.call(message, "ok")) {
    if (typeof message.ok !== "boolean") throw new ProtocolError("INVALID_RESPONSE", "ok must be boolean");
    if (message.id !== null && typeof message.id !== "string") {
      throw new ProtocolError("INVALID_RESPONSE", "response id must be a string or null");
    }
    if (typeof message.config_revision !== "number" || typeof message.config_status !== "string") {
      throw new ProtocolError("INVALID_RESPONSE", "missing config revision/status");
    }
    if (message.ok && (!message.result || typeof message.result !== "object")) {
      throw new ProtocolError("INVALID_RESPONSE", "success response is missing result");
    }
    if (!message.ok && (!message.error || typeof message.error.code !== "string")) {
      throw new ProtocolError("INVALID_RESPONSE", "error response is missing error code");
    }
  }
  return message;
}

export function parseLine(line) {
  let message;
  try {
    message = JSON.parse(decoder.decode(line));
  } catch (error) {
    throw new ProtocolError("INVALID_JSON", error.message);
  }
  return validateMessage(message);
}

// Splits the notification stream into newline-delimited messages. A line that
// fails to parse or validate, or is longer than maxBytes, is skipped and
// reported through popErrors(); every other line is still returned. The daemon
// can legitimately deliver the tail of a message as a phone's first line (see
// docs/PROTOCOL.md, Notifications), so one bad line must never stop the stream.
export class CommandFramer {
  constructor(maxBytes = MAX_NOTIFICATION_BYTES) {
    this.maxBytes = maxBytes;
    this.buffer = new Uint8Array(0);
    this.discarding = false;
    this.errors = [];
  }

  feed(chunk) {
    const incoming = chunk instanceof Uint8Array ? chunk : new Uint8Array(chunk);
    const merged = new Uint8Array(this.buffer.length + incoming.length);
    merged.set(this.buffer, 0);
    merged.set(incoming, this.buffer.length);
    this.buffer = merged;

    const messages = [];
    let start = 0;
    for (let index = 0; index < this.buffer.length; index += 1) {
      if (this.buffer[index] !== 0x0a) continue;
      const line = this.buffer.slice(start, index);
      start = index + 1;
      if (this.discarding) {
        // Tail of a line already reported as oversize.
        this.discarding = false;
        continue;
      }
      if (line.length > this.maxBytes) {
        this.errors.push(new ProtocolError("MESSAGE_TOO_LARGE", "message exceeds size limit"));
        continue;
      }
      if (!line.length) continue;
      try {
        messages.push(parseLine(line));
      } catch (error) {
        this.errors.push(error);
      }
    }
    this.buffer = this.buffer.slice(start);
    if (this.buffer.length > this.maxBytes) {
      if (!this.discarding) {
        this.errors.push(new ProtocolError("MESSAGE_TOO_LARGE", "message exceeds size limit"));
        this.discarding = true;
      }
      this.buffer = new Uint8Array(0);
    }
    return messages;
  }

  popErrors() {
    const errors = this.errors;
    this.errors = [];
    return errors;
  }

  reset() {
    this.buffer = new Uint8Array(0);
    this.discarding = false;
    this.errors = [];
  }
}

export function commandId(prefix, counter) {
  return `${prefix}-${counter}`;
}
