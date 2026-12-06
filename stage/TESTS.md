# Stage 3A tests

## Automated gate

From the repository root:

```bash
python3 tests/run_stage.py --stage 3A
```

Expected result: exit code 0 and `Stage 3A: PASS`.

Evidence: `stage/evidence/stage-3A-results.json`.

## Coverage

- All earlier baseline and contract tests.
- Fragmented, coalesced and oversized command frames.
- Envelope/version/ID/payload validation and duplicate JSON keys.
- Idempotency, ID conflict, TTL and eviction.
- Notification ordering, telemetry coalescing, queue limits and writer failure recovery.
- Profile create/duplicate, threshold validation, rotation validation and manual bind validation.
- Save-failure rollback.
- Protocol reassembly, idempotency across repeated frames, and invalid JSON errors.

## Isolation

No real Bluetooth, D-Bus, network or filesystem config writes. The transport tests use fake writers and the daemon tests patch persistence and broadcasting.

## Failure handling

Stop. Report the command, exit code and test output. Do not apply Stage 3B.
