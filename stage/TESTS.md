# Stage 6A tests

## Automated gate

From the repository root:

```bash
python3 tests/run_stage.py --stage 6A
```

Expected result: exit code 0, `Stage 6A: PASS`, and all Node tests passing.

Evidence: `stage/evidence/stage-6A-results.json`.

## Coverage

- All earlier baseline and contract tests.
- Profile ID sanitization and collision handling.
- Layout-specific profile payloads and rotation options.
- Spare rotation rejection for 4-wheel profiles.
- Sensor ID validation and unit conversion.
- Alert/source labels; unknown alert codes are not OK; config status banner text.
- Round 4, web and daemon on the same input (`test_stage6a_parity.py` with `tests/js/ui-contract-check.mjs`, and `tests/js/thresholds.test.js`): the cases in `tests/fixtures/threshold_cases.json` get the same verdict from the daemon's validator and the web validator; the web and daemon layout tables have the same wheels; every new profile the UI creates passes the daemon for every layout; the profile screens' helpers read the daemon's real `profile.list` and `profile.get` results correctly.
- Inline module syntax for production and bench pages.
- No HTML-string rendering in `app.js`.
- Off-road rejection for disabled profiles.
- Wizard UI: no `wizard.simulate`, hidden detect button, `detect_supported` in the wizard payload.
- `MOCK-SDR` markers in the UI match `docs/MOCK_INVENTORY.md`.

## Isolation

Node tests use pure model functions. No browser or Bluetooth hardware is used.

## Failure handling

Stop. Report the command, exit code and test output. Do not apply Stage 6B.
