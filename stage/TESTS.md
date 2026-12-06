# Stage 1 tests

## Automated gate

From the repository root:

```bash
python3 tests/run_stage.py --stage 1
```

Expected result: exit code 0 and `Stage 1: PASS`.

Evidence: `stage/evidence/stage-1-results.json`.

## Coverage

- All Stage 0 baseline and contract tests.
- Rendered unit paths, users and groups.
- Loopback-only web bind and unprivileged web service.
- Idempotent rendering.
- Rejection of whitespace in install paths.
- `deploy.sh --dry-run` without system changes.
- TLS migration preserving files outside the web root.
- Pages artifact private-key rejection.
- Shell and Python syntax.
- Removal of legacy static units.

## Isolation

The automated gate does not call `sudo`, `systemctl`, `mount`, or modify the host. Dry-run and migration tests use temporary directories.

## Failure handling

Stop. Report the command, exit code and test output. Do not apply Stage 2.
