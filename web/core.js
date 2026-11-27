// Read by linkState in web/core.js and the 1s link monitor in web/index.html.
// Increase if BLE notifications pause longer than three heartbeats; decrease to flag link loss sooner.
const LINK_TIMEOUT_MS = 15000;

const EXPECTED_PROTO = typeof APP_PROTO !== "undefined" ? APP_PROTO : 2;

function createLineDecoder() {
  const decoder = new TextDecoder("utf-8");
  let buffer = "";
  return {
    push(chunk) {
      buffer += decoder.decode(chunk, { stream: true });
      const lines = [];
      let idx;
      while ((idx = buffer.indexOf("\n")) >= 0) {
        const line = buffer.slice(0, idx).trim();
        buffer = buffer.slice(idx + 1);
        if (line) lines.push(line);
      }
      return lines;
    },
    reset() {
      buffer = "";
    }
  };
}

function routeMessage(msg) {
  if (!msg || typeof msg !== "object") return "invalid";
  if (!msg.t) return "proto1";
  if (msg.t === "config" || msg.t === "state" || msg.t === "wizard" || msg.t === "heard" || msg.t === "ack") {
    return msg.t;
  }
  return "unknown";
}

function checkProto(proto, appProto) {
  const expected = typeof appProto === "number" ? appProto : EXPECTED_PROTO;
  const p = typeof proto === "number" ? proto : 1;
  if (p === expected) return "ok";
  if (p < expected) return "pi_older";
  return "app_older";
}

function formatPressure(psi, pressureUnit) {
  if (psi === null || psi === undefined || isNaN(psi)) return "--";
  if (pressureUnit === "BAR") return (psi * 0.0689476).toFixed(2);
  if (pressureUnit === "KPA") return Math.round(psi * 6.89476);
  return Number(psi).toFixed(1);
}

function formatTemp(c, tempUnit) {
  if (c === null || c === undefined || isNaN(c)) return "--";
  if (tempUnit === "F") return Math.round((c * 9 / 5) + 32);
  return Math.round(c);
}

function statusToCardClass(status, mode) {
  switch (status) {
    case "ALERT":
      return "alert";
    case "WARN":
      return "warn";
    case "STALE":
      return "stale";
    case "NO_THRESHOLD":
      return "nothreshold";
    case "NO_SIGNAL":
      return "nosignal";
    case "UNPAIRED":
      return "unpaired";
    case "OK":
      return mode === "OFFROAD" ? "offroad" : "ok";
    default:
      return "nosignal";
  }
}

function linkState(lastMsgAt, now, connected) {
  if (!connected) return "nolink";
  if (lastMsgAt === null || lastMsgAt === undefined) return "nolink";
  return (now - lastMsgAt) > LINK_TIMEOUT_MS ? "nolink" : "live";
}

if (typeof module !== "undefined") {
  module.exports = {
    LINK_TIMEOUT_MS,
    createLineDecoder,
    routeMessage,
    checkProto,
    formatPressure,
    formatTemp,
    statusToCardClass,
    linkState
  };
}
