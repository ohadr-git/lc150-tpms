# Stage 2 — Configuration and persistence

## Changes

- Added `daemon/tpms_config.py` with schema version 1, strict validation, normalization and atomic persistence.
- Missing, legacy, malformed, structurally invalid and future-schema files now have distinct load outcomes.
- Sensor IDs are normalized to uppercase. Case collisions, invalid IDs, duplicate wheel assignments and layout mismatches are rejected.
- Optional threshold defaults are applied without inventing profiles, sensors or active-profile selection.
- Reads do not write. Startup initialization handles a missing file only.
- A damaged, invalid or future-schema file stays in place. The daemon keeps a copy named `<name>.<label>-<first-seen UTC time>-<content hash>`, makes one copy per distinct content, runs on the built-in defaults and refuses every save, so each restart reports the same fault. (Round 4: the original was previously moved away, so the next start found no file and wrote the defaults.)
- `BootMountController` remounts the boot partition read-write only when it is read-only, raises if that remount fails, and restores read-only only when it changed it.
- Saves retain one `.previous` generation and refuse to overwrite an invalid existing file.
- The daemon loads/saves through `ConfigStore` and exposes `config_status` and `config_revision` in telemetry.
- The example config now carries `schema_version: 1` and a complete off-road threshold set.

## Gate

Run `python3 tests/run_stage.py --stage 2`. On the bench Pi, run the read-only hardware check first, then the explicit write/restore check in `HARDWARE.md`.
