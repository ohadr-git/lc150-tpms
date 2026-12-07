# Stage 0 — Baseline harness

Source baseline: `11dbbe25cbf936dbfd41c3a1ee242274584352a3`.

## Changes

- Added the approved staged-build plan and handoff instructions.
- Added `web/version.json` with `v1.1-offline`, build 1 and the recorded source commit.
- Added `tests/stages.json` as the test-stage registry.
- Added dependency-free test runner and generated evidence.
- Added minimal D-Bus/GLib import fakes.
- Added baseline-only characterization tests and durable contract tests.
- Added syntax-only checks for inline JavaScript.

## Not changed

- No daemon, web UI, deployment or protocol behavior.
- No real receiver or RF support.
- No hardware gate.

## Gate

Run `python3 tests/run_stage.py --stage 0`. Then extract the Stage 0 zip into a fresh directory and run the same command there.
