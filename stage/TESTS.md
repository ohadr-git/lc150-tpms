# Stage 4 tests

```bash
python3 tests/run_stage.py --stage 4
```

Expected: exit 0 and `Stage 4: PASS`. Evidence: `stage/evidence/stage-4-results.json`.

## Coverage

- Contract tests from Stages 0-3B. The Stage 0 baseline characterization tests no longer gate this stage.
- Daemon `main()` starts with the default and simulated receivers; telemetry and receiver threads run; the telemetry loop survives a broadcast error. This test fails on the original Stage 4 commit with the bench-reported `NameError`.
- `main()` exits with code 1 when GATT or advertisement registration fails or BlueZ leaves the bus, and keeps running when both registrations succeed (`test_stage4_startup.py`, fake bus and managers that reply like BlueZ).
- Monitoring states, thresholds, staleness, receiver fault and replay fixtures.
- The daemon does not fabricate readings; only receivers produce them.
- Pairing wizard: binds in wheel order, skips known and repeated IDs, pluggable policy, simulated detect frames, `NOT_SUPPORTED` without simulation, rollback on save failure, cancel.
- Config schema 3: live-SDR v2 conversion, this project's v2, v1, unversioned, unknown v2 shapes and future versions.
- `convert_config.py`: summary without sensor IDs, write-to, refusal to overwrite the source.
- `MOCK-SDR` markers match `docs/MOCK_INVENTORY.md`.
- Every `#!` script is committed executable. This check runs against git metadata and is skipped inside an extracted zip.
- No telemetry payload is built while nobody is subscribed, and one is sent once a phone subscribes (`test_stage4_idle_telemetry.py`).
- `ble_flags_verify.py` has no offline test; it is checked on the Pi in `HARDWARE.md` step 2.

On failure: stop and report. Do not apply Stage 5.
