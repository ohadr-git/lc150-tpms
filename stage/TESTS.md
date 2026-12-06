# Stage 4 tests

## Automated gate

From the repository root:

```bash
python3 tests/run_stage.py --stage 4
```

Expected result: exit code 0 and `Stage 4: PASS`.

Evidence: `stage/evidence/stage-4-results.json`.

## Coverage

- All earlier baseline and contract tests.
- No-data, low/check pressure, temperature, stale, unpaired and receiver-fault reasons.
- Off-road threshold behavior.
- Reading application to mapped wheels, unknown sensors and invalid values.
- Snapshot freshness and reason output.
- Replay fixture validation, ordering and completion.
- Simulated receiver emission.
- Daemon default `none`, explicit simulation and replay.
- Config schema version 2 and stale-timeout migration.

## Isolation

No real Bluetooth, receiver hardware or config writes. Replay and simulation are synthetic and labeled.

## Failure handling

Stop. Report the command, exit code and test output. Do not apply Stage 5.
