export function createStore(initialState = {}) {
  let state = { ...initialState };
  const listeners = new Set();
  return {
    get() {
      return state;
    },
    set(patch) {
      state = { ...state, ...patch };
      for (const listener of listeners) listener(state);
      return state;
    },
    subscribe(listener) {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
  };
}

export function initialAppState() {
  return {
    connection: "IDLE",
    telemetry: null,
    telemetryStale: true,
    lastTelemetryAt: null,
    protocolInfo: null,
    pendingCommands: 0,
  };
}
