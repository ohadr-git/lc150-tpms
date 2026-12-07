# Main live test (WIP, pre-SDR)

This publishes the tested WIP to `main` for a full real-environment test. It is not a release.

## 1. Publish

1. Confirm `python3 tests/run_stage.py --stage 7C` passes on the exact commit.
2. Push the commit to `main`. If branch protection rejects a direct push, open a pull request from the WIP branch and use the normal review/merge path. Do not bypass protection.
3. Wait for the `Deploy PWA to GitHub Pages` workflow to pass all three jobs (test, build, deploy).
4. Record the deployed `build-info.json` (version, build, source commit) from the Pages site.

## 2. Pi

```bash
cd /opt/lc150-tpms
sudo git fetch origin
sudo git checkout <tested-commit>
sudo ./scripts/deploy.sh --install-dir /opt/lc150-tpms
sudo python3 tests/hardware/stage1_verify.py
sudo python3 tests/hardware/stage7b_verify.py
sudo python3 tests/hardware/service_health.py --stage main-live
sudo python3 tests/hardware/ble_flags_verify.py
sudo python3 tests/hardware/stage4_verify.py --config /var/lib/lc150-tpms/tpms_config.json
```

All five checks must exit 0. `ble_flags_verify.py` must report `PASS`, not `UNVERIFIED`.

## 3. Phone

Run, in order, the phone checks from:

- Stage 3B `HARDWARE.md` (pairing window, bond, unpaired denial)
- Stage 5 `HARDWARE.md` (connection lifecycle) using `/bench/stage5.html`
- Stage 6A `HARDWARE.md` (UI, profiles, rotations, forms, units)
- Stage 6B `HARDWARE.md` (version display, offline)
- Stage 7A `HARDWARE.md` "Phone update path" (update, deferred activation, offline after update). On `main`, use `gh workflow run deploy-pages.yml --ref main` for the second and third deploys instead of `wip/staged-r3`.

## 4. Result

Record in `SDR_INTEGRATION_HANDOFF.md` under "Live test record": date, commit, build, Pi OS, BlueZ version, phone/browser, and pass/fail per section. Do not record addresses, hostnames, bonds or config contents.

Any failure: stop, record it, fix in the relevant stage, rerun that stage's gate and every later gate, then repeat this test. Do not start SDR work until every section passes.

## 5. Cleanup of bench leftovers

Do this after every section passes. Record each item as done or kept.

1. **Pages serves `main`.** The publish in section 1 already replaced the last WIP Pages build. Confirm the deployed `build-info.json` names the `main` commit.
2. **Remove the WIP branch policies** from the `github-pages` environment, so only `main` and `feat/live-sdr-integration` can deploy again. List them, then delete `wip/staged-r3` and the round-2 `wip/staged-r2` (id 69809592):
   ```bash
   gh api repos/ohadr-git/lc150-tpms/environments/github-pages/deployment-branch-policies
   gh api -X DELETE repos/ohadr-git/lc150-tpms/environments/github-pages/deployment-branch-policies/<policy id>
   ```
   List again and confirm neither WIP branch remains.
3. **Bench sudoers files.** Round 1 added `/etc/sudoers.d/lc150-*` on the Pi for bench commands. List them with `sudo ls /etc/sudoers.d/`, remove only the `lc150-*` files with `sudo rm`, and check `sudo visudo -c` still passes.
4. **Profile backup `/home/pi/tpms_config.backup.json`.** It holds the owner's real profiles. Do not delete it until `sudo python3 scripts/convert_config.py /var/lib/lc150-tpms/tpms_config.json` reports `status: ok` with the same profile count, and the owner has a copy off the Pi. Then delete it, or keep it; the owner decides.
5. **Phone bond.** The bench phone's bond stays if that phone will be used in the car. Remove it only if the owner asks, with `bluetoothctl devices Paired` and `bluetoothctl remove <address>` on the Pi and "forget device" on the phone. Do not record the address.
