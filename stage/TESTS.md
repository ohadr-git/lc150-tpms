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
- Alert/source labels and threshold draft validation.
- Inline module syntax for production and bench pages.
- No HTML-string rendering in `app.js`.
- Off-road rejection for disabled profiles.
- Wizard UI: no `wizard.simulate`, hidden detect button, `detect_supported` in the wizard payload.
- `MOCK-SDR` markers in the UI match `docs/MOCK_INVENTORY.md`.

## Isolation

Node tests use pure model functions. No browser or Bluetooth hardware is used.

## Failure handling

Stop. Report the command, exit code and test output. Do not apply Stage 6B.
