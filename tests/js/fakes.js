import { PROTOCOL_VERSION } from "../../web/protocol.js";

const encoder = new TextEncoder();
const decoder = new TextDecoder();

export function encodeMessage(message) {
  return encoder.encode(JSON.stringify(message) + "\n");
}

export function encodeResponse(id, result = {}, ok = true) {
  const message = {
    v: PROTOCOL_VERSION,
    id,
    ok,
    config_revision: 0,
    config_status: "ok",
  };
  if (ok) message.result = result;
  else message.error = result;
  return encodeMessage(message);
}

export class FakeCharacteristic extends EventTarget {
  constructor() {
    super();
    this.notifying = false;
    this.writes = [];
    this.onWrite = null;
    this.order = [];
    this.value = null;
  }

  addEventListener(type, listener, options) {
    this.order.push(`listen:${type}`);
    super.addEventListener(type, listener, options);
  }

  async startNotifications() {
    this.order.push("start");
    this.notifying = true;
  }

  async stopNotifications() {
    this.notifying = false;
  }

  async writeValueWithResponse(data) {
    const bytes = new Uint8Array(data);
    this.writes.push(bytes);
    if (this.onWrite) return this.onWrite(bytes);
    return undefined;
  }

  async writeValue(data) {
    return this.writeValueWithResponse(data);
  }

  emitBytes(bytes) {
    const copy = Uint8Array.from(bytes);
    this.value = new DataView(copy.buffer);
    this.dispatchEvent(new Event("characteristicvaluechanged"));
  }
}

export class FakeDevice extends EventTarget {
  constructor(tx, rx) {
    super();
    this.name = "LC150-TPMS";
    this.tx = tx;
    this.rx = rx;
    const service = {
      getCharacteristic: async (uuid) => {
        if (uuid.endsWith("0003-b5a3-f393-e0a9-e50e24dcca9e")) return this.tx;
        return this.rx;
      },
    };
    const server = {
      getPrimaryService: async () => service,
    };
    this.gatt = {
      connected: false,
      connect: async () => {
        this.gatt.connected = true;
        return server;
      },
      disconnect: () => {
        this.gatt.connected = false;
      },
    };
  }

  drop() {
    this.gatt.connected = false;
    this.dispatchEvent(new Event("gattserverdisconnected"));
  }
}

export class FakeAdapter {
  constructor(device) {
    this.device = device;
    this.requestCalls = 0;
    this.devices = device ? [device] : [];
  }

  async requestDevice() {
    this.requestCalls += 1;
    return this.device;
  }

  async getDevices() {
    return this.devices;
  }

  async connect(device) {
    return device.gatt.connect();
  }
}

// The hello result the fake daemon sends. Tests compare protocolInfo with it.
export const FAKE_HELLO = Object.freeze({
  protocol: PROTOCOL_VERSION,
  source: "none",
  telemetry_interval_ms: 2000,
});

// Answers each complete command line. Writes are buffered until a newline,
// as the daemon's framer does, so commands split over several writes work.
export function autoRespond(rx, tx) {
  let buffer = new Uint8Array(0);
  rx.onWrite = (bytes) => {
    const merged = new Uint8Array(buffer.length + bytes.length);
    merged.set(buffer, 0);
    merged.set(bytes, buffer.length);
    buffer = merged;
    let newline = buffer.indexOf(0x0a);
    while (newline >= 0) {
      const line = buffer.slice(0, newline);
      buffer = buffer.slice(newline + 1);
      const message = JSON.parse(decoder.decode(line));
      const result = message.command === "hello"
        ? { ...FAKE_HELLO }
        : message.command === "ping"
          ? { pong: true }
          : {};
      tx.emitBytes(encodeResponse(message.id, result));
      newline = buffer.indexOf(0x0a);
    }
  };
}

export class FakeClock {
  constructor() {
    this.now = 0;
    this.tasks = new Map();
    this.nextId = 1;
  }

  setTimeout = (callback, delay) => {
    const id = this.nextId++;
    this.tasks.set(id, { at: this.now + delay, callback });
    return id;
  };

  clearTimeout = (id) => {
    this.tasks.delete(id);
  };

  async tick(milliseconds) {
    const target = this.now + milliseconds;
    while (true) {
      let chosenId = null;
      let chosen = null;
      for (const [id, task] of this.tasks) {
        if (task.at <= target && (chosen === null || task.at < chosen.at)) {
          chosenId = id;
          chosen = task;
        }
      }
      if (chosen === null) break;
      this.tasks.delete(chosenId);
      this.now = chosen.at;
      chosen.callback();
      await flush();
    }
    this.now = target;
    await flush();
  }
}

export function flush() {
  return new Promise((resolve) => setImmediate(resolve));
}
