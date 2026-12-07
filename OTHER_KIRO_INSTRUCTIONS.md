# Instructions for the other Kiro

You are continuing a staged WIP build of `ohadr-git/lc150-tpms`. The goal is a verified infrastructure baseline before RTL-SDR/radio integration. This is not a final release.

## Non-negotiable rules

- Work stage by stage. Never apply a later stage over an earlier incomplete stage.
- Run every stage's tests and all earlier tests. Stop on the first failure.
- Do not weaken, skip or rewrite a failing test to make it pass.
- Use author `Ohad Rubinstein` with the email recorded in `tests/baseline_info.json` for commits.
- Do not add bonds, keys, real MAC addresses, real Pi/phone identifiers, customer data or local user paths to the repository or export.
- Do not start SDR/RF work.

## Package layout

Each `lc150-tpms-stage-<stage>.zip` contains:

- `repo/`: full source snapshot at that stage
- `tests/`: current and earlier tests
- `stage/STAGE.md`: scope
- `stage/TESTS.md`: commands and expected results
- `stage/HARDWARE.md`: Pi/phone checks where applicable
- `stage/patch.diff`: change from the previous stage
- `stage/manifest.json`: baseline, stage and file hashes

## Per-stage procedure

1. Extract the stage zip into a new empty directory.
2. Read `stage/STAGE.md`, `stage/TESTS.md` and any `stage/HARDWARE.md` in full.
3. Confirm the recorded baseline/source commit matches the package manifest.
4. From `repo/`, run:
   ```bash
   python3 tests/run_stage.py --stage <stage>
   ```
5. Save the generated evidence. Do not hand-edit results.
6. If the gate fails, stop and report the stage, command, exit code and relevant output.
7. If it passes, commit the source with the Gmail author identity and publish the WIP branch.
8. For stages with hardware gates, pull the exact commit on the bench Pi and complete the hardware checks before advancing.

## Main live test

After Stage 7C passes its automated gates:

1. Publish the exact tested WIP commit to `main` as the live-test target. This is not a final release.
2. If branch protection rejects a direct push, open a pull request to `main` and use the approved review/merge path. Do not bypass protection.
3. Wait for the GitHub Pages workflow to finish successfully.
4. On the Pi, fetch and check out the exact commit that was tested. Do not pull a moving branch head.
5. Run the checks in `MAIN_LIVE_TEST.md`.
6. Record Pages, Pi and phone results in the WIP handoff.
7. Stop and report failures. Do not proceed to SDR integration until the live test passes.

## Handoff

Finish with `SDR_INTEGRATION_HANDOFF.md`. It must state what is proven, what is unproven, the receiver interface, replay format, protocol, configuration schema, pairing limitations and the exact next integration point.
