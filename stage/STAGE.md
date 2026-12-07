# Stage 6A — Web UI correctness

## Changes

- Replaced the production page with a module-based UI driven by `BleClient`.
- Added `web/ui-model.js` for profile IDs, layouts, rotations, units, thresholds and alert labels.
- Added in-place tire-card rendering; telemetry no longer rebuilds the grid every two seconds.
- Added explicit no-receiver, simulated, replay, stale, receiver-fault and alert presentations.
- Profile creation waits for acknowledgement and collision-free IDs.
- Rotation options are layout-aware; 4-wheel profiles cannot use spare rotation.
- Manual sensor binding validates 6-8 hex IDs with an optional `0x` prefix, matching the daemon.
- The pairing wizard waits for receiver-detected sensors. The detect button appears only when the daemon reports `detect_supported` (simulated source) and sends `wizard.request_detect`. Pairing failures are shown from `wizard_error`.
- Threshold forms track dirty state and only report saved after acknowledgement.
- Off-road mode is rejected for profiles with `offroad_enabled: false`.
- Unit selectors initialize from stored values and re-render immediately.
- **Bench round 2:** `HARDWARE.md` adds the WIP Pages deploy from `wip/staged-r3` and requires recording the browser version.

## Gate

Run `python3 tests/run_stage.py --stage 6A`, then complete the phone UI checklist in `HARDWARE.md`.
