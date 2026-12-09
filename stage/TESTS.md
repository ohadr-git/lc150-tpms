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
- Config migration preserves the legacy file, repairs it through the explicit conversion path with the final caps, reports changes without sensor IDs or threshold values, never overwrites a valid target, and writes nothing on `--dry-run`.
- Missing legacy config fails without `--initialize-defaults`; the flag permits explicit initialization.
- A fake-command deployment test injects failures into every preflight/preparation step and asserts the daemon is not stopped. A successful fake run checks every preparation call precedes the stop.

## Isolation

No real `useradd`, `systemctl`, D-Bus or `/var/lib` writes. The deploy-ordering test uses fake commands in a temporary `PATH`; all config paths are temporary.

## Failure handling

Stop and report. Do not apply Stage 7C.
