# Stage 2 — Configuration and persistence

## Changes

- Added `daemon/tpms_config.py` with schema version 1, strict validation, normalization and atomic persistence.
- Missing, legacy, malformed, structurally invalid and future-schema files now have distinct load outcomes.
- Sensor IDs are normalized to uppercase. Case collisions, invalid IDs, duplicate wheel assignments and layout mismatches are rejected.
- Optional threshold defaults are applied without inventing profiles, sensors or active-profile selection.
- Reads do not write. Startup initialization handles a missing file; explicit recovery renames damaged files with a timestamp.
- Saves retain one `.previous` generation and refuse to overwrite an invalid existing file.
- The daemon loads/saves through `ConfigStore` and exposes `config_status` and `config_revision` in telemetry.
- The example config now carries `schema_version: 1` and a complete off-road threshold set.

## Gate

Run `python3 tests/run_stage.py --stage 2`. On the bench Pi, run the read-only hardware check first, then the explicit write/restore check in `HARDWARE.md`.
