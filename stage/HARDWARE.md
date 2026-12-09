# Stage 4 hardware gate

Bench Pi. Install dir `/opt/lc150-tpms`. Node must be on `PATH` for the automated gate (for example `export PATH=/home/pi/tools/node/bin:$PATH`).

## 1. Deploy and service health

```bash
sudo ./scripts/deploy.sh --install-dir /opt/lc150-tpms
sudo python3 tests/hardware/service_health.py --stage 4
```

Expected: exit 0. The check watches the service for 30 s and fails on any restart, a non-running state, a traceback or error line in the current invocation's journal, or a journal without both `GATT application registered` and `BLE Advertising Active`. This is the check that would have caught the original crash.

### 1a. Bluetooth restart recovery (round 4)

```bash
sudo systemctl restart bluetooth
sleep 15
systemctl show -p NRestarts --value lc150-tpms.service
sudo journalctl -u lc150-tpms.service --since "-30s" -o cat --no-pager | grep -E "Stopping daemon|GATT application registered|BLE Advertising Active"
```

Expected: `NRestarts` is at least 1, the journal shows `Stopping daemon: BlueZ is not on the system bus`, then both registration lines from the new process. Then reset the restart counter before the next health check:

```bash
sudo systemctl restart lc150-tpms.service
sudo python3 tests/hardware/service_health.py --stage 4-bluetooth-restart
```

## 2. Stage 3B flag check (bench finding F1)

```bash
sudo python3 tests/hardware/ble_flags_verify.py
```

Expected: `"status": "PASS"`, TX has `encrypt-notify`, RX has `encrypt-write`. `UNVERIFIED` means the flags could not be read; record the `reason` and stop.

## 3. Replay through the real config

```bash
python3 tests/hardware/stage4_verify.py --replay-file tests/fixtures/replay_normal.jsonl
```

Expected: exit 0, `readings_applied` equals the fixture event count.

## 4. Restore your profiles (bench finding F4)

Your profiles are in `/home/pi/tpms_config.backup.json`. Inspect first; this prints layouts and sensor counts only:

```bash
python3 scripts/convert_config.py /home/pi/tpms_config.backup.json
```

If the status is `ok` or `legacy`, write a converted copy, check it, then install it:

```bash
python3 scripts/convert_config.py /home/pi/tpms_config.backup.json --write-to /home/pi/tpms_config.v3.json
python3 scripts/convert_config.py /home/pi/tpms_config.v3.json
sudo python3 scripts/convert_config.py /home/pi/tpms_config.v3.json --write-to /boot/firmware/tpms_config.json
sudo python3 scripts/convert_config.py /boot/firmware/tpms_config.json
sudo systemctl restart lc150-tpms.service
sudo python3 tests/hardware/service_health.py --stage 4-restored
```

`/boot/firmware` is mounted read-only. Do not copy into it with `cp`: the `--write-to` save remounts it read-write, writes atomically and remounts it read-only. The second command must report `status: ok` and the same profile count as the converted copy.

The backup itself is never modified. If the status is `invalid`, record the message and keep the example config.

## 5. Default receiver

With no `TPMS_RECEIVER`, telemetry reports `source: "none"` and every tyre `NO_DATA`. The Stage 5 bench page can display this.

Record Pi OS, BlueZ version and pass/fail. Do not record addresses, sensor IDs or config contents.
