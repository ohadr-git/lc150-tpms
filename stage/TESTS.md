# Stage 7C tests

```bash
python3 tests/run_stage.py --stage 7C
```

Expected: exit code 0 and `Stage 7C: PASS`. Evidence: `stage/evidence/stage-7C-results.json`.

Coverage: every earlier test, plus handoff documents, stated limitations, identifier and address scans, wildcard-bind scan and commit-author check.

Stage 7C additions:

- `--compare-to` matches an equivalent repaired migration, rejects sample defaults against real profiles, and exposes no sensor IDs or threshold values.
- The `BENCH` config is strict-valid, covers every layout and contains only `BENCH` profile names.
- The live-test document uses isolated replay, compares migrated content instead of profile counts, backs up/replaces/restores the owner config with SHA-256 verification, and checks `Pairable: no` after restart.
- The SDR handoff carries `BATTERY_STATES` and the receiver health/fault contract.
- Protocol and UI mark the reserved off-road fields.
- Post-review: the response is queued under `state_lock`; a wheel missing from telemetry is rendered as `NO_DATA`; pairability must remain false for the stable window; the pairing CLI rejects `ERR`, empty and closed/unverified replies, using the daemon's real `OK ` prefix.

On failure: stop and report. Do not publish to `main`.
