# SDR integration handoff (WIP)

## Status

Infrastructure baseline before radio integration. No RF receiver exists. Displayed data is `none` (no data), `simulated` or `replay`, and is labeled as such. The daemon itself never fabricates readings; only receivers produce them.

## Proven by automated tests

- Config schema 3: validation, upgrades from unversioned, v1, this project's v2 and the live-SDR v2 format, atomic save, damaged-file preservation.
- Protocol v2: framing, envelopes on every message including telemetry, idempotency, stable errors, rollback on save failure, `profile.list` and `profile.get`.
- Serialized notifications: responses ordered, telemetry coalesced.
- Daemon and web client tested against each other: real daemon messages through the real web parser, shared constants, and the largest config the caps allow (12 profiles, 24-character names) fitting the 8192-byte message limit and the client's reply timeouts.
- Daemon `main()` starts against fakes with every receiver source.
- Pairing window, bond checks and encrypted characteristic flags (against fakes).
- Monitoring states: thresholds, staleness, receiver fault, no-data.
- Receiver-driven pairing wizard with a pluggable learn policy.
- Every mock spot is listed in `docs/MOCK_INVENTORY.md`, enforced by a test.
- Web BLE client lifecycle, UI model, updater and deterministic PWA build.
- Non-root unit rendering, D-Bus policy and config migration.

## Not proven until the live test passes

- BlueZ accepting the non-root daemon and the encrypted characteristics on the target Pi (`ble_flags_verify.py`).
- Phone pairing, bond persistence and reconnect behavior.
- PWA update and offline behavior on the target phone.

## Known limitations

- Headless `NoInputNoOutput` pairing encrypts the link but does not authenticate a nearby active attacker.
- Web Bluetooth support depends on the phone browser.
- No real sensor or RF protocol has been verified.
- The pairing wizard treats sensor IDs already bound in any profile as known, so it cannot re-learn the same physical sensor without first clearing it. A live learn policy may need to relax this.
- A config holds at most 12 profiles with names of at most 24 characters, so every message fits the BLE message limit and the client's reply timeouts at 20-byte notification pieces. Raising a cap, adding telemetry fields, or changing `NOTIFICATION_CHUNK_DELAY_SEC` requires `tests/contract/test_stage5_contract.py` to pass again.
- A live receiver's signal strength reaches telemetry only as a finite number; anything else is shown as unavailable. Battery is `"OK"` or `"LOW"` (`BATTERY_STATES` in `daemon/tpms_state.py`), or null when the reading had none or reported another value. `health` is `stopped`, `running` or `fault`.

## Integration points

### 1. Receiver

Implement `LiveReceiver` in `daemon/tpms_receiver.py` with the same contract as `SimulatedReceiver` and `ReplayReceiver`:

- `source = "live"`
- `health`: one of `stopped`, `running`, `fault`
- `run(callback)`: blocks until `stop()`; calls `callback(reading)` per decoded frame
- `stop()`
- reading: `{"sensor_id": "<6-8 hex>", "psi": <float>, "temp_c": <float|None>, "rssi": <float|None>, "battery": <"OK"|"LOW"|None>}`
- An exception escaping `run()` is caught by the receiver loop, which marks the receiver and `receiver_status` as `fault`. A successful simulated emit returns health to `running`; a clean stop sets `stopped`.
- Do not set `supports_learn_request`; detect frames come from real tyres.

Add the `live` branch to `configure_receiver()` in `daemon/tpms_ble_daemon.py`. The callback must not block or write to BLE; it hands readings to the state engine and the wizard.

### 2. Pairing policy

A real radio hears sensors on nearby vehicles, so the mock "first unassigned ID" policy must not be used live. Implement a `LearnPolicy` subclass in `daemon/tpms_wizard.py`:

- `name`: short identifier, reported in wizard telemetry as `wizard_policy`.
- `accept(reading, context)`: pure; return True only when the reading is from the tyre being paired. `context` has `profile_id`, `wheel`, `step`, `total_steps`, `assigned_ids` (bound in any profile) and `session_ids` (bound so far in this run).
- Typical evidence: a deliberate pressure drop on the target tyre, strongest signal, and several repeated frames. The policy may keep its own per-run state.

Return it from `make_learn_policy()` when `receiver_source == "live"`.

### 3. Mock removal

Follow the removal procedure in `docs/MOCK_INVENTORY.md`. When done, `test_mock_inventory.py` passes and `grep -rn "MOCK-SDR:" daemon web` lists only `keep-dev` entries.

### 4. Fixtures

Before writing the decoder, record the sensor model and a verified protocol source. Capture real frames as replay fixtures (`tests/fixtures/*.jsonl`, schema in `daemon/tpms_receiver.py`) with device identifiers removed, and test the decoder and the live policy against them.

## References

- `docs/PROTOCOL.md`: BLE protocol, telemetry and wizard fields
- `docs/SECURITY.md`: pairing model and limits
- `docs/MOCK_INVENTORY.md`: every mock spot and the removal procedure
- `daemon/tpms_config.py`: config schema
- `MAIN_LIVE_TEST.md`: live test procedure

## Live test record

| Section | Date | Commit | Build | Result | Notes |
|---|---|---|---|---|---|
| Publish | | | | | |
| Pi checks | | | | | |
| Phone 3B | | | | | |
| Phone 5 | | | | | |
| Phone 6A | | | | | |
| Phone 6B | | | | | |
