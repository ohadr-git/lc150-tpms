# Stage 7B tests

## Automated gate

```bash
python3 tests/run_stage.py --stage 7B
```

Expected: exit code 0 and `Stage 7B: PASS`. Evidence: `stage/evidence/stage-7B-results.json`.

## Coverage

- All earlier tests.
- Daemon and web units use the configured non-root identity and the hardening directives.
- D-Bus policy is scoped to the service user and `org.bluez`, with no `own=` grants.
- Config migration preserves the legacy file, normalizes it, never overwrites a valid target, refuses an invalid legacy file, and writes nothing on `--dry-run`.
- Deploy contains the user creation, readability preflight, migration and ownership steps.

## Isolation

No `useradd`, `systemctl`, D-Bus or `/var/lib` writes. All paths are temporary.

## Failure handling

Stop and report. Do not apply Stage 7C.
