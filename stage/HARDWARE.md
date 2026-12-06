# Stage 4 hardware gate

Bench Pi. This stage verifies state and replay only; it does not verify RF reception.

## Replay through the real config

```bash
python3 tests/hardware/stage4_verify.py --replay-file tests/fixtures/replay_normal.jsonl
```

Expected: exit 0, `readings_applied` equals the fixture event count, and FL/FR/RR have readings. Evidence: `stage/evidence/stage-4-pi.json`.

## Default receiver check

1. Start the daemon without `TPMS_RECEIVER`.
2. Confirm the service is active.
3. Confirm telemetry reports `source: "none"` and no simulated pressure values. The Stage 5 test client can display this state.

## Replay mode

Replay mode is exercised by the automated tests and `tests/hardware/stage4_verify.py`. No separate daemon launch is required at this stage.

Record the Pi OS version and results. Do not record device identifiers or config contents.
