# Stage 5 — Web BLE client

## Changes

- Added `web/protocol.js`: versioned command encoding, response validation, bounded newline framing and UTF-8 handling.
- Added `web/ble-client.js`: injectable Web Bluetooth adapter, explicit connection state machine, listener-before-subscribe, real disconnect, bounded reconnect, serial command queue and acknowledgement handling.
- Ack timeouts report `unknown` outcomes. Offline commands fail immediately. Disconnect rejects both in-flight and queued commands.
- Added `web/state.js` and a phone test page at `web/bench/stage5.html`.
- Added the daemon `hello` command for protocol/source negotiation.
- Added Node tests with fake BLE devices and clocks; no browser or npm packages are required.
- **Bench round 2:** the web framer skips a line that fails to parse or is oversize, reports it through `popErrors()`, and keeps every other line. Before, the first bad line stayed at the front of the buffer and blocked the stream, so the `hello` response never arrived and the connect attempt ended in a handshake failure. The client reports each skipped line through `onProtocolError` and stays connected.
- The bench page prints the browser user agent and, after a failed connect, a hint to open the Pi's pairing window.
- `HARDWARE.md` covers the WIP Pages deploy, reusing the existing bond, ten reconnects with no `INVALID_JSON`, and the default-receiver check carried over from Stage 4.
- **Round 4 (bench round 3 failed here with every telemetry line rejected as `UNSUPPORTED_VERSION`):**
  - Telemetry carries `v` like every other message. All daemon messages go through `send_payload()`, which refuses any message longer than the client accepts. The unused raw-text send path is removed.
  - Protocol version 2. Periodic telemetry no longer lists every profile; `profile.list` and `profile.get` return them. Telemetry size now depends on the active profile only.
  - Separate limits: commands 4096 bytes, daemon messages 8192 bytes. Config caps: 12 profiles, names of at most 24 characters, asset names of at most 64. Error text sent to the phone is cut to 120 characters. Threshold fields this version does not know stay in the config but are not sent. A non-numeric signal strength or battery value is stored as unavailable.
  - `tests/contract/test_stage5_contract.py` runs real daemon messages through the real web client (`tests/js/contract-check.mjs`), checks the shared constants, builds the largest allowed config, and checks that the longest reply wait fits the client's timeouts.
  - Pages deploys for phone checks use one branch per stage.

## Gate

Run `python3 tests/run_stage.py --stage 5`, then complete the phone checks in `HARDWARE.md` using the bench page. The production UI is rewritten in Stage 6A.
