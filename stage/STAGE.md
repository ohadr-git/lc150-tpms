# Stage 7C — WIP integration and handoff

## Changes

- Added `MAIN_LIVE_TEST.md`: publish to `main`, deploy to Pages and the Pi, and run every hardware gate in order.
- Added `SDR_INTEGRATION_HANDOFF.md`: what is proven, what is not, known limits, the receiver integration contract, and a live-test record table.
- Added repository hygiene tests: no personal paths, Amazon email, MAC addresses, wildcard binds or hardcoded `/home/pi` installs; all staged commits authored by the email recorded in `tests/baseline_info.json`.
- **Bench round 2:** the author check reads the email and baseline commit from `tests/baseline_info.json` and fails on an empty history. `MAIN_LIVE_TEST.md` runs the phone update path from Stage 7A, and adds a cleanup section for the bench leftovers: the WIP Pages branch policies (`wip/staged-r3`, and `wip/staged-r2` id 69809592), the round-1 sudoers files, the profile backup, and the phone bond.

## Gate

Run `python3 tests/run_stage.py --stage 7C`, then follow `MAIN_LIVE_TEST.md`. SDR work starts only after every live-test section passes.
