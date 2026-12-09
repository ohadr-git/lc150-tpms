# Main live test (WIP, pre-SDR)

This publishes the tested WIP to `main` for a full real-environment test. It is not a release.

## 1. Publish

1. Confirm `python3 tests/run_stage.py --stage 7C` passes on the exact commit.
2. Push the commit to `main`. If branch protection rejects a direct push, open a pull request from `wip/staged-r4` and use the normal review/merge path. Do not bypass protection.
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
sudo python3 tests/hardware/stage4_verify.py
```

All five checks must exit 0. `ble_flags_verify.py` must report `PASS`, not `UNVERIFIED`. Replay uses a fresh temporary default config; it never reads or writes the owner's live config.

On a deliberate fresh install with no legacy config and no existing target, deploy must be rerun with `--initialize-defaults`; otherwise it refuses to create sample data.

Then verify that the daemon restart leaves the adapter non-pairable:

```bash
sudo systemctl restart lc150-tpms
sleep 2
bluetoothctl show | grep Pairable
```

Pass: `Pairable: no`. If it shows `yes` or the adapter cannot be read, stop and report H5 as failed on hardware.

## 3. Phone

Run, in order:

1. Stage 3B `HARDWARE.md` (pairing window, bond, unpaired denial).
2. Stage 5 `HARDWARE.md` (connection lifecycle) using `/bench/stage5.html`.
3. Before the Stage 6A checks, isolate the daemon from the owner's profiles:

   ```bash
   sudo install -d -o lc150-tpms -g lc150-tpms -m 0750 /var/lib/lc150-tpms/live-test
   sudo cp -a /var/lib/lc150-tpms/tpms_config.json /var/lib/lc150-tpms/live-test/owner_config.json
   cd /var/lib/lc150-tpms
   sudo sha256sum tpms_config.json | sudo tee live-test/owner.sha256
   sudo install -o lc150-tpms -g lc150-tpms -m 0600 /opt/lc150-tpms/tests/fixtures/bench_live_config.json /var/lib/lc150-tpms/tpms_config.json
   sudo systemctl restart lc150-tpms
   ```

4. Run every Stage 6A `HARDWARE.md` check (UI, profiles, rotations, forms, units) against this test config. Any profile created, edited, activated, rotated, bound, used in the wizard or deleted must be a `BENCH` profile. Do not open or modify an owner profile.
5. Restore the owner's config immediately after the Stage 6A checks, including when a check fails, then verify it byte-for-byte:

   ```bash
   sudo install -o lc150-tpms -g lc150-tpms -m 0600 /var/lib/lc150-tpms/live-test/owner_config.json /var/lib/lc150-tpms/tpms_config.json
   sudo systemctl restart lc150-tpms
   cd /var/lib/lc150-tpms
   sudo sha256sum -c live-test/owner.sha256
   sudo python3 tests/hardware/stage7b_verify.py
   ```

   Both checks must pass before continuing. A hash mismatch means the owner config was not restored; stop.

6. Stage 6B `HARDWARE.md` (version display, offline).
7. Stage 7A `HARDWARE.md` "Phone update path" (update, deferred activation, offline after update). On `main`, use `gh workflow run deploy-pages.yml --ref main` for the second and third deploys instead of the stage branch.

## 4. Result

Record in `SDR_INTEGRATION_HANDOFF.md` under "Live test record": date, commit, build, Pi OS, BlueZ version, phone/browser, and pass/fail per section. Do not record addresses, hostnames, bonds or config contents.

Any failure: stop, record it, fix in the relevant stage, rerun that stage's gate and every later gate, then repeat this test. Do not start SDR work until every section passes.

## 5. Cleanup of bench leftovers

Do this after every section passes. Record each item as done or kept.

1. **Pages serves `main`.** The publish in section 1 already replaced the last WIP Pages build. Confirm the deployed `build-info.json` names the `main` commit.
2. **Remove the WIP branch policies** from the `github-pages` environment, so only `main` and `feat/live-sdr-integration` can deploy again. The bench rounds added these:

   | Policy | Added | Id |
   |---|---|---|
   | `wip/staged-r2` | round 2, Stage 5 | 69809592 |
   | `wip/staged-r3` | round 3, Stage 5, before the per-stage branches | 69920209 |
   | `wip/r3-stage-*` | round 3, Stage 5 | 69922037 |
   | `wip/r4-stage-*` | round 4, Stage 5 | the id recorded at Stage 5 step 0 |

   List them, delete each one above, then list again and confirm only `main` and `feat/live-sdr-integration` remain:
   ```bash
   gh api repos/ohadr-git/lc150-tpms/environments/github-pages/deployment-branch-policies
   gh api -X DELETE repos/ohadr-git/lc150-tpms/environments/github-pages/deployment-branch-policies/<policy id>
   ```
   If the list holds a policy that is not in this table, record it and leave it for the owner.
3. **Bench sudoers files.** Round 1 added `/etc/sudoers.d/lc150-*` on the Pi for bench commands. List them with `sudo ls /etc/sudoers.d/`, remove only the `lc150-*` files with `sudo rm`, and check `sudo visudo -c` still passes.
4. **Profile backup `/home/pi/tpms_config.backup.json`.** It holds the owner's real profiles. Do not delete it until the owner has a copy off the Pi and the migrated content matches it:
   ```bash
   sudo python3 scripts/convert_config.py /home/pi/tpms_config.backup.json \
       --compare-to /var/lib/lc150-tpms/tpms_config.json
   ```
   The command must exit 0 and report `"status": "match"` under `comparison`. On a mismatch, stop and keep the backup; do not delete it. If it matches and the owner has a copy off the Pi, delete it or keep it; the owner decides.
5. **Phone bond.** The bench phone's bond stays if that phone will be used in the car. Remove it only if the owner asks, with `bluetoothctl devices Paired` and `bluetoothctl remove <address>` on the Pi and "forget device" on the phone. Do not record the address.
6. **Per-stage bench branches.** The Pages deploys pushed one branch per stage: `wip/r3-stage-5` in round 3 and `wip/r4-stage-<S>` in round 4. List them with `git ls-remote --heads origin 'wip/r*-stage-*'` and record them. Delete them only when the owner agrees, one at a time, with `git push origin --delete <branch>`. Leave `wip/staged`, `wip/staged-r2`, `wip/staged-r3` and `wip/staged-r4` alone unless the owner asks.
7. **Config moved aside at Stage 2.** If Stage 2 `HARDWARE.md` step 0 moved a newer config to `/home/pi/tpms_config.newer.json`, keep it until the owner decides; it may be the same profiles as the backup in item 4.
8. **Phone-test config backup.** `/var/lib/lc150-tpms/live-test/` holds `owner_config.json` and its checksum. Keep both until the owner decides after the restore hash passes. Do not treat the `BENCH` config as a migration or copy it over the owner's config.
