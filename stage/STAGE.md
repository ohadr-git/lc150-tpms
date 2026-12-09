# Stage 4 — Monitoring state and receiver boundary (rebuilt)

Rebuilt after the bench run found the daemon crashing on start. See `REBUILD_NOTES.md` in the export.

## Changes

- `daemon/tpms_state.py`: no-data states, per-reading monotonic freshness, alert reasons and primary severity.
- `daemon/tpms_receiver.py`: `none`, `simulated` and `replay` receivers. `live` is reserved; no RF protocol is implemented.
- **Startup fix:** `main()` starts `telemetry_loop()`, which broadcasts every 2 s so stale and no-data transitions reach clients. A contract test now runs `main()` against fakes.
- **Mock isolation:** the daemon never fabricates readings. All fake data lives in `SimulatedReceiver`. Mode toggle no longer rewrites pressures.
- **Pairing wizard:** `daemon/tpms_wizard.py` binds sensors from receiver readings through a pluggable learn policy. `wizard.request_detect` replaces `wizard.simulate` and works only with the simulated receiver. The old `SIM:*` mapping is removed.
- **Mock inventory:** every fake-input spot carries a `MOCK-SDR:<id>` marker listed in `docs/MOCK_INVENTORY.md`, enforced by a test.
- **Config schema 3:** converts unversioned, v1, this project's v2 and the live-SDR v2 format. Unknown v2 shapes are rejected and preserved. Sensor IDs of 6-8 hex digits and an optional `0x` prefix are accepted.
- `scripts/convert_config.py`: prints a summary of a config (no sensor IDs) and optionally writes a converted copy.
- Scripts with a `#!` line are committed executable, enforced by a test.
- Pi checks: `tests/hardware/service_health.py` (no restarts, no tracebacks) and `tests/hardware/ble_flags_verify.py` (the Stage 3B flag check that could not run).
- Baseline characterization tests gate Stages 0-3B only.
- **Round 4:** a failed GATT or advertisement registration, and BlueZ leaving the system bus (watched with `watch_name_owner`), now stop the daemon with exit code 1, so `Restart=always` starts it again and it registers from scratch. Before, the daemon kept running unregistered while systemd reported it active. `service_health.py` also requires both registration log lines in the current invocation. The adapter path is the named constant `BLUEZ_ADAPTER_PATH`.
- **Bench round 2:** `broadcast_telemetry()` returns before building a payload when no phone is subscribed. `TELEMETRY_INTERVAL_SEC` moved to `daemon/tpms_tuning.py`. `ble_flags_verify.py` reads the daemon's objects without introspection, so it no longer logs `AccessDenied`. `HARDWARE.md` step 4 installs the restored config with `convert_config.py --write-to`, which remounts the read-only `/boot/firmware`.

## Gate

`python3 tests/run_stage.py --stage 4`, then `HARDWARE.md`.
