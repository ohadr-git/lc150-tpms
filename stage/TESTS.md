# Stage 2 tests

## Automated gate

From the repository root:

```bash
python3 tests/run_stage.py --stage 2
```

Expected result: exit code 0 and `Stage 2: PASS`.

Evidence: `stage/evidence/stage-2-results.json`.

## Coverage

- All Stage 0 and Stage 1 tests.
- Read-only missing/legacy loads.
- Malformed, invalid and future-schema preservation: the original stays in place, one copy per distinct content, saves refused, and the daemon's own `load_config()` reports the same fault on every restart.
- Boot partition remount: only when read-only, failure before writing raises, failed restore is logged.
- Duplicate JSON keys and non-finite numbers.
- Sensor-ID normalization and collision detection.
- Layout, wheel and threshold validation.
- Previous-generation backup and atomic save round trip.
- Refusal to overwrite an invalid existing config.
- Unknown-field preservation and fallback-default isolation.
- Mount failure and temporary-file cleanup.

## Isolation

No test writes to `/boot`, calls `mount`, or uses a real config path. All config paths and mount controllers are injected.

## Failure handling

Stop. Report the command, exit code and test output. Do not apply Stage 3A.
