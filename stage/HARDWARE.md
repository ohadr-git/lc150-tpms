# Stage 2 hardware gate

Bench Pi only. The write test restores the original config bytes in a `finally` block and records only hashes/statuses.

## Read-only check

```bash
python3 tests/hardware/stage2_verify.py
```

Expected: `load_status` is `ok` or `legacy`, exit code 0.

## Write/restore check

```bash
python3 tests/hardware/stage2_verify.py --exercise-writes
```

Expected: `passed: true`, a previous generation was created, the saved config reloaded, and `restored_sha256` equals `original_sha256`.

## Additional checks

1. Reboot the Pi and confirm the daemon starts with the original config.
2. Confirm a `.previous` file, if present, is not served by any web service.
3. Record Pi OS and filesystem type. Do not copy the config contents into the evidence package.

If the restore fails, stop and recover the original config before continuing.
