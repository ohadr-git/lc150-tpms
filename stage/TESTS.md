# Stage 7A tests

## Automated gate

From the repository root:

```bash
python3 tests/run_stage.py --stage 7A
```

Expected result: exit code 0, `Stage 7A: PASS`, and all Node tests passing.

Evidence: `stage/evidence/stage-7A-results.json`.

## Coverage

- All earlier baseline and contract tests.
- WIP workflow runs the gate without deploying.
- Pages workflow: a push deploys only `main`; every job carries the same `main`-or-manual-dispatch guard; deploy needs build and build needs the test gate and artifact scan.
- A stamped WIP artifact carries the same build in `version.json`, `app-version.js` and the service-worker cache name, and the worker caches `app-version.js`.
- WIP build versioning and determinism.
- `build-info.json` is outside the asset hash set.
- Non-empty output directories are refused without deleting their contents.

## Isolation

Workflow tests are static. Build tests use temporary directories and do not deploy.

## Failure handling

Stop. Report the command, exit code and test output. Do not apply Stage 7B.
