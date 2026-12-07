# Stage 5 — Web BLE client

## Changes

- Added `web/protocol.js`: versioned command encoding, response validation, bounded newline framing and UTF-8 handling.
- Added `web/ble-client.js`: injectable Web Bluetooth adapter, explicit connection state machine, listener-before-subscribe, real disconnect, bounded reconnect, serial command queue and acknowledgement handling.
- Ack timeouts report `unknown` outcomes. Offline commands fail immediately. Disconnect rejects both in-flight and queued commands.
- Added `web/state.js` and a phone test page at `web/bench/stage5.html`.
- Added the daemon `hello` command for protocol/source negotiation.
- Added Node tests with fake BLE devices and clocks; no browser or npm packages are required.

## Gate

Run `python3 tests/run_stage.py --stage 5`, then complete the phone checks in `HARDWARE.md` using the bench page. The production UI is rewritten in Stage 6A.
