# Stage 4 — Monitoring state and receiver boundary

## Changes

- Added `daemon/tpms_state.py`: no-data states, per-reading monotonic freshness, alert reasons and primary severity.
- Added `daemon/tpms_receiver.py`: `none`, `simulated`, `replay` and reserved `live` boundary. No RF protocol is implemented.
- Config schema version 2 adds `monitoring.stale_after_sec` with validation and legacy migration.
- The daemon defaults to `none`; simulation and replay require explicit selection.
- `last_seen_sec` now comes from actual readings, not profile resets.
- Telemetry includes `source`, `receiver_status`, `simulated`, per-tire `reasons` and `primary`.
- Profile changes reset readings to no-data unless simulation is explicitly active.

## Gate

Run `python3 tests/run_stage.py --stage 4`. On the Pi, run the replay verifier in `HARDWARE.md`.
