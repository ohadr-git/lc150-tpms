# Stage 5 hardware gate

Bench Pi and target phone. The phone loads `/bench/stage5.html` from the repository's GitHub Pages site.

## 0. Publish this WIP build to Pages

The `deploy-pages.yml` workflow deploys `main` on push. Before Stage 7C, the phone can reach a WIP web build only through a manual deploy. `gh workflow run --ref <branch>` deploys the head of that branch, so each stage is deployed from its own branch pointing at exactly that stage's commit; deploying from `wip/staged-r4` would publish Stage 7C. **Each deploy replaces the live Pages app until the next deploy from `main`.**

With `C` the Stage 5 commit from `MANIFEST.json`:

1. Once per round, before the first deploy, allow the per-stage branches to deploy to the `github-pages` environment. A 303 response means the policy already exists:
   ```bash
   gh api -X POST repos/ohadr-git/lc150-tpms/environments/github-pages/deployment-branch-policies \
     -f name='wip/r4-stage-*' -f type=branch
   ```
   Record the returned policy `id`; `MAIN_LIVE_TEST.md` section 5 removes it. Do not add a policy for `wip/staged-r4`.
2. Push this stage's commit to its own branch and deploy it:
   ```bash
   git push origin C:refs/heads/wip/r4-stage-5
   gh workflow run deploy-pages.yml --ref wip/r4-stage-5
   gh run list --workflow deploy-pages.yml --limit 1 --json databaseId,headSha,status,conclusion
   ```
   Pass: the run succeeds and its `headSha` equals `C`. Then confirm `/bench/stage5.html` returns HTTP 200.

Undo is in `MAIN_LIVE_TEST.md` section 5: deploy `main` again, delete the branch policies, and ask the owner before deleting the stage branches.

## 0a. The installed config fits the round-4 caps

Round 4 limits a config to 12 profiles and names of at most 24 characters. Before restarting the daemon on this stage, check the installed config. This prints layouts and counts only:

```bash
sudo python3 scripts/convert_config.py /boot/firmware/tpms_config.json
```

Pass: `status` is `ok` or `legacy`. If it is `invalid` because of the caps, stop and report the message; the owner decides which profiles or names to change.

## 1. Pairing

The Pi kept one phone bond from round 2. A bonded phone reconnects without a pairing window, so step 1a is only needed for a phone with no bond.

1a. Only if the phone has no bond with the Pi: open a bounded pairing window. While the window is closed BlueZ refuses pairing, and Android repeats the pairing prompt instead of reporting why.
   ```bash
   sudo python3 scripts/pair_device.py --seconds 60
   ```
1b. Open the bench page in the phone browser. The log's first line shows `browser=`; copy it into the report.
1c. Tap `CONNECT`. Complete pairing if the phone prompts.

To repeat the pairing test from a clean state, remove the bond on the Pi with `bluetoothctl devices Paired` and `bluetoothctl remove <address>`, and forget the device on the phone. Do not record the address.

## 2. Checks

Each check is pass/fail.

- State reaches `READY`; PING returns `pong`.
- Telemetry shows `source=none` and `receiver=not_configured`, with no pressures. This is the Stage 4 default-receiver check that could not run in round 2.
- **First-line check, the round-2 failure:** tap `DISCONNECT`, then `CONNECT`, ten times. Every connect reaches `READY`, and the log shows no `error=INVALID_JSON`.
- `DISCONNECT` returns to `IDLE` and does not reconnect.
- Background/resume and a Pi restart produce a reconnect without another device chooser, or a clear tap-to-reconnect state.
- Moving out of range and back produces a bounded reconnect attempt and no repeated chooser.
- An unpaired client cannot write; pairing outside the window is rejected.
- A session of at least 5 minutes produces no protocol errors in the page log.
- If a second phone is available, connect it while the first is streaming. One `error=INVALID_JSON` on the second phone's first line is allowed (see `docs/PROTOCOL.md`, Notifications); it must still reach `READY`, and the first phone must show no error.

Record the `browser=` line, Pi OS, BlueZ version and each pass/fail. Do not record Bluetooth addresses, bonds, IP addresses or packet captures.
