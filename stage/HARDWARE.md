# Stage 6A hardware gate

Bench Pi and target phone. The phone loads the app from the repository's GitHub Pages site. The default receiver is `none`.

## Publish this WIP build to Pages

Until Stage 7C publishes to `main`, Pages serves a WIP build only after a manual deploy. Deploy from this stage's own branch, never from `wip/staged-r4`, whose head is Stage 7C. The Stage 5 gate added the `wip/r4-stage-*` branch policy; if it is missing, add it as in the Stage 5 `HARDWARE.md` step 0.

With `C` the Stage 6A commit from `MANIFEST.json`:

```bash
git push origin C:refs/heads/wip/r4-stage-6A
gh workflow run deploy-pages.yml --ref wip/r4-stage-6A
gh run list --workflow deploy-pages.yml --limit 1 --json databaseId,headSha,status,conclusion
```

Pass: the run succeeds and its `headSha` equals `C`. This replaces the live Pages app until the next deploy from `main`.

Before the checks, record the phone browser name and version from the browser's About page. Round 2 did not record it.

After deploying, run `sudo python3 tests/hardware/service_health.py --stage 6A` and require exit 0.

To run the simulated-source checks below, enable the simulator with a systemd drop-in, and remove it afterwards:

```bash
sudo mkdir -p /etc/systemd/system/lc150-tpms.service.d
printf '[Service]\nEnvironment=TPMS_RECEIVER=simulated\n' | sudo tee /etc/systemd/system/lc150-tpms.service.d/simulated.conf
sudo systemctl daemon-reload && sudo systemctl restart lc150-tpms.service
# ... run the simulated checks ...
sudo rm /etc/systemd/system/lc150-tpms.service.d/simulated.conf
sudo systemctl daemon-reload && sudo systemctl restart lc150-tpms.service
```

## Pairing wizard

- With source `none`: start the wizard. The detect button is hidden and the hint says "Waiting for sensor…". Cancel works.
- With source `simulated`: start the wizard on a 2-wheel profile. Tap the detect button once per wheel. Each tap binds the next wheel; after the last one the wizard closes and the hub shows the new sensor IDs.
- With source `simulated`: ongoing telemetry from already-paired sensors must not advance the wizard.

## Connection and alerts

- Connect and confirm `LIVE` appears only after the handshake.
- With no receiver, every tire shows `NO DATA`; no pressure value is fabricated.
- Disconnect and confirm the badge leaves `LIVE` immediately.
- If simulation or replay is enabled, a persistent SIMULATED/REPLAY badge is visible and values are not presented as live.

## Profiles

- Create a profile with a name that collides with an existing one. Confirm the new ID is suffixed and no profile is overwritten.
- Create a profile while the Pi is offline. Confirm no success message appears.
- Open a new profile immediately after creation. Confirm the hub loads its thresholds without requiring a close/reopen.
- Activate, edit thresholds, rotate and manually bind a sensor. Confirm each reports success only after acknowledgement.
- Enter an invalid sensor ID and confirm it is rejected before sending. A 7-character ID and a `0x` prefix are accepted.
- Delete a profile; confirm the last profile cannot be deleted.

## Rotations

- On a 4-wheel profile, confirm no spare rotation is offered.
- On a 5-wheel profile, run all three rotations and confirm the sensor map remains valid.
- On motorcycle/trailer profiles, confirm no rotation pattern is offered.

## Forms and units

- Edit thresholds, then let telemetry refresh. Confirm the dirty values are not overwritten.
- Set the low alarm above the check warning. Confirm the form refuses before sending. Set low 33, check 34, target 35 and save: confirm it is saved and shown again after reopening the hub.
- Open the profile list, then change a profile from a second session or by activating another profile. Confirm the list updates without closing it.
- Config banner: with the normal config, no banner is shown under the header. The banner text for each fault status is covered by the automated tests; do not damage the live config to see it on the phone.
- Save thresholds offline. Confirm no `SAVED`/success message and values remain for retry.
- Change PSI/BAR/kPa and °C/°F. Confirm the selector matches the stored unit after reopening and values convert.

Record phone browser version, Pi OS, BlueZ version and pass/fail. Do not record device identifiers.
