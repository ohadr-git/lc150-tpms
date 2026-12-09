# Stage 2 hardware gate

Bench Pi only. The write test restores the original config bytes in a `finally` block and records only hashes/statuses.

## 0. A Pi that already has a newer config

The Stage 2 daemon reads schema version 1 or a file with no version. A config written by a later stage (schema 3 from Stage 4 on) is reported as `unsupported_schema`: the daemon keeps that file in place, keeps a copy, runs on the built-in defaults and refuses every save. The read-only check below then fails, which is correct for that file.

1. Read the version only, not the contents:
   ```bash
   sudo python3 -c 'import json; print(json.load(open("/boot/firmware/tpms_config.json")).get("schema_version", 0))'
   ```
2. If it prints a number above 1, stop and ask the owner before continuing. With the owner's approval, move the file out of the boot partition and record its hash:
   ```bash
   sudo mount -o remount,rw /boot/firmware
   sudo mv /boot/firmware/tpms_config.json /home/pi/tpms_config.newer.json
   sudo mount -o remount,ro /boot/firmware
   sha256sum /home/pi/tpms_config.newer.json
   sudo systemctl restart lc150-tpms
   ```
   The daemon then finds no config and writes the example defaults. Stage 4 hardware step 4 restores the owner's profiles through `convert_config.py`. Do not delete `/home/pi/tpms_config.newer.json`.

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
