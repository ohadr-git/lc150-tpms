import {
  CommandFramer,
  ProtocolError,
  UART_RX,
  UART_SVC,
  UART_TX,
  encodeCommand,
} from "./protocol.js";

export const ConnectionState = Object.freeze({
  IDLE: "IDLE",
  REQUESTING: "REQUESTING",
  CONNECTING: "CONNECTING",
  DISCOVERING: "DISCOVERING",
  SUBSCRIBING: "SUBSCRIBING",
  READY: "READY",
  RECONNECT_WAIT: "RECONNECT_WAIT",
  DISCONNECTING: "DISCONNECTING",
  ERROR: "ERROR",
});

export class BleError extends Error {
  constructor(code, message, outcome = "not_sent") {
    super(message);
    this.name = "BleError";
    this.code = code;
    this.outcome = outcome;
  }
}

export class WebBluetoothAdapter {
  isAvailable() {
    return Boolean(globalThis.navigator && navigator.bluetooth);
  }

  async requestDevice() {
    if (!this.isAvailable()) throw new BleError("UNAVAILABLE", "Web Bluetooth is not available");
    return navigator.bluetooth.requestDevice({
      filters: [{ name: "LC150-TPMS" }],
      optionalServices: [UART_SVC],
    });
  }

  async getDevices() {
    if (!this.isAvailable() || !navigator.bluetooth.getDevices) return [];
    return navigator.bluetooth.getDevices();
  }

  async connect(device) {
    return device.gatt.connect();
  }
}

export class BleClient {
  constructor(options = {}) {
    this.adapter = options.adapter || new WebBluetoothAdapter();
    this.onStateChange = options.onStateChange || (() => {});
    this.onTelemetry = options.onTelemetry || (() => {});
    this.onProtocolError = options.onProtocolError || (() => {});
    this.timers = options.timers || {
      setTimeout: (callback, delay) => globalThis.setTimeout(callback, delay),
      clearTimeout: (handle) => globalThis.clearTimeout(handle),
    };
    this.reconnectDelays = options.reconnectDelays || [1000, 2000, 5000, 10000];
    this.ackTimeoutMs = options.ackTimeoutMs || 5000;
    this.maxQueue = options.maxQueue || 32;
    this.idPrefix = options.idPrefix || "web";
    this.state = ConnectionState.IDLE;
    this.device = null;
    this.server = null;
    this.rx = null;
    this.tx = null;
    this.framer = null;
    this.shouldConnect = false;
    this.reconnectAttempts = 0;
    this.reconnectTimer = null;
    this.commandCounter = 0;
    this.pending = new Map();
    this.queue = [];
    this.processing = false;
    this.protocolInfo = null;
    this.lastError = null;
    this._notificationHandler = null;
    this._disconnectHandler = null;
  }

  get pendingCount() {
    return this.pending.size + this.queue.length;
  }

  _setState(state, detail = {}) {
    this.state = state;
    this.onStateChange(state, detail);
  }

  _clearReconnect() {
    if (this.reconnectTimer !== null) {
      this.timers.clearTimeout(this.reconnectTimer);
      this.reconnectTimer = null;
    }
  }

  async connect({ userInitiated = true } = {}) {
    if (this.state === ConnectionState.READY) return true;
    this.shouldConnect = true;
    this._clearReconnect();
    try {
      if (!this.device) {
        if (userInitiated) {
          this._setState(ConnectionState.REQUESTING);
          this.device = await this.adapter.requestDevice();
        } else {
          const devices = await this.adapter.getDevices();
          this.device = devices[0] || null;
          if (!this.device) {
            this.shouldConnect = false;
            this._setState(ConnectionState.IDLE, { reason: "no_permitted_device" });
            return false;
          }
        }
      }
      return await this._open();
    } catch (error) {
      this.shouldConnect = false;
      const cancelled = error && error.name === "NotFoundError";
      this._setState(cancelled ? ConnectionState.IDLE : ConnectionState.ERROR, {
        reason: cancelled ? "cancelled" : "connect_failed",
        error,
      });
      return false;
    }
  }

  async _open() {
    this._setState(ConnectionState.CONNECTING);
    try {
      this.server = await this.adapter.connect(this.device);
      this._setState(ConnectionState.DISCOVERING);
      const service = await this.server.getPrimaryService(UART_SVC);
      this.rx = await service.getCharacteristic(UART_RX);
      this.tx = await service.getCharacteristic(UART_TX);
      this.framer = new CommandFramer();
      this._notificationHandler = (event) => this._handleNotification(event);
      this._disconnectHandler = () => this._handleDisconnect();
      this.tx.addEventListener("characteristicvaluechanged", this._notificationHandler);
      this.device.addEventListener("gattserverdisconnected", this._disconnectHandler);
      this._setState(ConnectionState.SUBSCRIBING);
      await this.tx.startNotifications();
      this._setState(ConnectionState.READY);
      try {
        this.protocolInfo = await this.sendCommand("hello", {}, { timeoutMs: 3000 });
      } catch (error) {
        this.lastError = error;
        this.shouldConnect = false;
        this._teardown();
        this._rejectAll("HANDSHAKE_FAILED", false);
        this._setState(ConnectionState.ERROR, { reason: "handshake", error });
        return false;
      }
      this.reconnectAttempts = 0;
      return true;
    } catch (error) {
      this.lastError = error;
      this._recover();
      return false;
    }
  }

  _teardown() {
    if (this.tx && this._notificationHandler) {
      this.tx.removeEventListener("characteristicvaluechanged", this._notificationHandler);
    }
    if (this.device && this._disconnectHandler) {
      this.device.removeEventListener("gattserverdisconnected", this._disconnectHandler);
    }
    if (this.tx && this.tx.stopNotifications) {
      try {
        const result = this.tx.stopNotifications();
        if (result && result.catch) result.catch(() => {});
      } catch (error) {
        // Ignore teardown errors.
      }
    }
    if (this.device && this.device.gatt && this.device.gatt.connected) {
      this.device.gatt.disconnect();
    }
    this.rx = null;
    this.tx = null;
    this.server = null;
    this.framer = null;
    this._notificationHandler = null;
    this._disconnectHandler = null;
  }

  _recover() {
    this._teardown();
    this._rejectAll("DISCONNECTED", true);
    if (this.shouldConnect) this._scheduleReconnect();
    else this._setState(ConnectionState.IDLE);
  }

  _handleDisconnect() {
    if (this.state === ConnectionState.DISCONNECTING || this.state === ConnectionState.IDLE) return;
    this._recover();
  }

  _scheduleReconnect() {
    if (!this.shouldConnect || this.reconnectTimer !== null) return;
    const index = Math.min(this.reconnectAttempts, this.reconnectDelays.length - 1);
    const delay = this.reconnectDelays[index];
    this.reconnectAttempts += 1;
    this._setState(ConnectionState.RECONNECT_WAIT, { delay });
    this.reconnectTimer = this.timers.setTimeout(() => {
      this.reconnectTimer = null;
      this._reconnect();
    }, delay);
  }

  async _reconnect() {
    if (!this.shouldConnect) return;
    if (!this.device) {
      const devices = await this.adapter.getDevices();
      this.device = devices[0] || null;
      if (!this.device) {
        this.shouldConnect = false;
        this._setState(ConnectionState.IDLE, { reason: "no_permitted_device" });
        return;
      }
    }
    await this._open();
  }

  async disconnect() {
    this.shouldConnect = false;
    this._clearReconnect();
    if (this.state === ConnectionState.IDLE) return;
    this._setState(ConnectionState.DISCONNECTING);
    this._teardown();
    this._rejectAll("DISCONNECTED", false);
    this._setState(ConnectionState.IDLE);
  }

  sendCommand(command, payload = {}, options = {}) {
    if (this.state !== ConnectionState.READY) {
      return Promise.reject(new BleError("OFFLINE", "BLE client is not connected"));
    }
    const id = options.id || `${this.idPrefix}-${++this.commandCounter}`;
    if (this.pending.has(id) || this.queue.some((item) => item.id === id)) {
      return Promise.reject(new BleError("ID_CONFLICT", "command id is already pending"));
    }
    if (this.pending.size + this.queue.length >= this.maxQueue) {
      return Promise.reject(new BleError("BUSY", "command queue is full"));
    }
    const timeoutMs = options.timeoutMs || this.ackTimeoutMs;
    return new Promise((resolve, reject) => {
      this.queue.push({ id, command, payload, timeoutMs, resolve, reject, sent: false, timer: null });
      this._pump();
    });
  }

  async _pump() {
    if (this.processing) return;
    const item = this.queue.shift();
    if (!item) return;
    this.processing = true;
    this.pending.set(item.id, item);
    let data;
    try {
      data = encodeCommand(item.id, item.command, item.payload);
    } catch (error) {
      this.pending.delete(item.id);
      this.processing = false;
      item.reject(error);
      this._pump();
      return;
    }
    try {
      if (this.rx.writeValueWithResponse) await this.rx.writeValueWithResponse(data);
      else await this.rx.writeValue(data);
      item.sent = true;
      if (this.pending.has(item.id)) {
        item.timer = this.timers.setTimeout(() => this._ackTimeout(item), item.timeoutMs);
      }
    } catch (error) {
      this.pending.delete(item.id);
      if (item.timer !== null) this.timers.clearTimeout(item.timer);
      this.processing = false;
      item.reject(new BleError("WRITE_FAILED", error.message || String(error)));
      this._pump();
    }
  }

  _ackTimeout(item) {
    if (!this.pending.has(item.id)) return;
    this.pending.delete(item.id);
    this.processing = false;
    item.reject(new BleError("ACK_TIMEOUT", "command acknowledgement timed out", item.sent ? "unknown" : "not_sent"));
    this._pump();
  }

  _handleResponse(message) {
    if (message.id === null) {
      this.onProtocolError(new ProtocolError(message.error?.code || "PROTOCOL_ERROR", message.error?.message || "protocol error"));
      return;
    }
    const item = this.pending.get(message.id);
    if (!item) return;
    this.pending.delete(message.id);
    this.timers.clearTimeout(item.timer);
    this.processing = false;
    if (message.ok) item.resolve(message.result);
    else item.reject(new BleError(message.error.code, message.error.message));
    this._pump();
  }

  _handleNotification(event) {
    try {
      const value = event.target.value;
      let bytes;
      if (value instanceof ArrayBuffer) bytes = new Uint8Array(value);
      else if (ArrayBuffer.isView(value)) bytes = new Uint8Array(value.buffer, value.byteOffset, value.byteLength);
      else bytes = new Uint8Array(value);
      const messages = this.framer.feed(bytes);
      for (const error of this.framer.popErrors()) this.onProtocolError(error);
      for (const message of messages) {
        if (Object.prototype.hasOwnProperty.call(message, "ok")) this._handleResponse(message);
        else if (typeof message.state === "string") this.onTelemetry(message);
        else this.onProtocolError(new ProtocolError("UNEXPECTED_MESSAGE", "unexpected message"));
      }
    } catch (error) {
      this.onProtocolError(error);
    }
  }

  _rejectAll(code, includeSent) {
    const pending = Array.from(this.pending.values());
    const queued = this.queue;
    this.pending.clear();
    this.queue = [];
    this.processing = false;
    for (const item of pending) {
      this.timers.clearTimeout(item.timer);
      const outcome = includeSent && item.sent ? "unknown" : "not_sent";
      item.reject(new BleError(code, "BLE connection closed", outcome));
    }
    for (const item of queued) {
      item.reject(new BleError(code, "BLE connection closed", "not_sent"));
    }
  }
}
