# Stage 7C — WIP integration and handoff

## Changes

- Added `MAIN_LIVE_TEST.md`: publish to `main`, deploy to Pages and the Pi, and run every hardware gate in order.
- Added `SDR_INTEGRATION_HANDOFF.md`: what is proven, what is not, known limits, the receiver integration contract, and a live-test record table.
- Added repository hygiene tests: no personal paths, Amazon email, MAC addresses, wildcard binds or hardcoded `/home/pi` installs; all staged commits authored by the email recorded in `tests/baseline_info.json`.
- **Bench round 2:** the author check reads the email and baseline commit from `tests/baseline_info.json` and fails on an empty history. `MAIN_LIVE_TEST.md` runs the phone update path from Stage 7A, and adds a cleanup section for the bench leftovers: the WIP Pages branch policies (`wip/staged-r3`, and `wip/staged-r2` id 69809592), the round-1 sudoers files, the profile backup, and the phone bond.

- **Round 4:** `MAIN_LIVE_TEST.md` section 5 lists every bench branch policy by round and id (69809592, 69920209, 69922037 and the round-4 `wip/r4-stage-*` policy), adds the per-stage bench branches and the config moved aside at Stage 2, and leaves deleting branches and owner data to the owner. `SDR_INTEGRATION_HANDOFF.md` records protocol v2, the daemon/web contract tests and the config caps.
- **Round 4 fixes:** `convert_config.py --compare-to` compares normalized migrated content and rejects sample defaults standing in for real profiles. The live test uses an isolated replay config and a `BENCH` config for phone checks, restores the owner's config and verifies its SHA-256. The SDR handoff carries the `BATTERY_STATES` and receiver health contract, the bench gate checks `Pairable: no`, and protocol/UI mark `offroad_enter_psi`, `offroad_exit_psi` and `trail_max_delta` as reserved.
- **Post-review fixes:** the BLE response is queued while `state_lock` is held, missing tire entries render as `NO_DATA`, pairability must stay false for the verification window, and `pair_device.py` fails closed for `ERR`, empty replies and a closed window whose adapter is pairable or unverified.

## Gate

Run `python3 tests/run_stage.py --stage 7C`, then follow `MAIN_LIVE_TEST.md`. SDR work starts only after every live-test section passes.
