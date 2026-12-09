# Stage 7B hardware gate

Bench Pi only. Back up the Pi image or at least `/boot/firmware/tpms_config.json` first.

## Install

```bash
sudo git clone https://github.com/ohadr-git/lc150-tpms.git /opt/lc150-tpms
cd /opt/lc150-tpms && sudo git checkout <tested-commit>
sudo ./scripts/deploy.sh --install-dir /opt/lc150-tpms --dry-run
sudo ./scripts/deploy.sh --install-dir /opt/lc150-tpms
sudo python3 tests/hardware/stage7b_verify.py
sudo python3 tests/hardware/service_health.py --stage 7B
sudo python3 tests/hardware/ble_flags_verify.py
```

The dry run validates the migration and writes nothing. If this is an intentional fresh install with no legacy config and no existing target, the dry run fails with `legacy_missing`. Only in that case, rerun both deploy commands with `--initialize-defaults`. Do not pass it when a restored legacy config is present.

`ble_flags_verify.py` must still report `PASS` with the daemon running as `lc150-tpms`. `UNVERIFIED` here means D-Bus policy blocks the read; record the reason and stop.

If `/boot/firmware/tpms_config.json` holds your restored Stage 4 profiles, deploy imports them into `/var/lib/lc150-tpms/tpms_config.json`. Confirm with `sudo python3 scripts/convert_config.py /var/lib/lc150-tpms/tpms_config.json` (layouts and sensor counts only).

Expected: the verifier exits 0. It fails closed if any of these is not true:

- The daemon is active and its process runs as `lc150-tpms`.
- systemd reports the hardening properties.
- `systemd-analyze verify` passes for both units.
- The D-Bus policy is installed.
- `/var/lib/lc150-tpms/tpms_config.json` exists, is owned by `lc150-tpms`, has mode 0600 and loads as `ok`.

## BlueZ access

With the daemon running as `lc150-tpms`, repeat the Stage 3B pairing check and the Stage 5 bench-page connection. Deploy this stage's web build first from its own branch, never from `wip/staged-r4`: with `C` the Stage 7B commit from `MANIFEST.json`, run `git push origin C:refs/heads/wip/r4-stage-7B`, then `gh workflow run deploy-pages.yml --ref wip/r4-stage-7B`, and check with `gh run list --workflow deploy-pages.yml --limit 1 --json headSha,status,conclusion` that the run succeeded with `headSha` equal to `C`. On the bench page, ten disconnect-and-connect cycles must show no `error=INVALID_JSON`, as in Stage 5. If BlueZ rejects GATT or advertisement registration, collect `journalctl -u lc150-tpms -n 100` and stop. Do not change the unit to `User=root`.

## Upgrade and rollback

1. Reboot and confirm the verifier still passes.
2. Confirm `/boot/firmware/tpms_config.json` is unchanged (compare its hash with the pre-install backup).
3. Roll back by checking out the previous tested commit and rerunning deploy. Confirm the daemon starts and the `/var/lib` config is preserved.

Record Pi OS, BlueZ version and pass/fail. Do not record device identifiers, addresses or config contents.
