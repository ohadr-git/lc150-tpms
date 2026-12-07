# Stage 7C tests

```bash
python3 tests/run_stage.py --stage 7C
```

Expected: exit code 0 and `Stage 7C: PASS`. Evidence: `stage/evidence/stage-7C-results.json`.

Coverage: every earlier test, plus handoff documents, stated limitations, identifier and address scans, wildcard-bind scan and commit-author check.

On failure: stop and report. Do not publish to `main`.
