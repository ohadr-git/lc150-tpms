# Stage 7A hardware gate

No Pi changes. This gate verifies the CI path that the live test will use, and the phone update path rebuilt in Stage 6B. Stage 7A is the first stage where CI stamps a build number, so it is the first stage where an update can be observed.

## WIP branch

Use this stage's own branch, never `wip/staged-r4`, whose head is Stage 7C. With `C` the Stage 7A commit from `MANIFEST.json`:

1. Push the stage branch: `git push origin C:refs/heads/wip/r4-stage-7A`.
2. Confirm the `WIP tests` workflow runs on that push and passes, and that its `headSha` equals `C`:
   ```bash
   gh run list --workflow wip-tests.yml --branch wip/r4-stage-7A --limit 1 --json databaseId,headSha,status,conclusion
   ```
3. Confirm it does not deploy to Pages.
4. Download the test evidence artifact and check it contains the generated stage results.

## Build artifact

1. Run the WIP build from a clean checkout with a test build number:
   ```bash
   python3 scripts/stage_wip_build.py --web-dir web --output-dir /tmp/lc150-wip --build 42
   ```
2. Confirm `version.json` and `app-version.js` both carry build 42, `build-info.json` carries the commit, and the service-worker cache name in `sw.js` contains `-b42-`.
3. Confirm the artifact contains no private key material:
   ```bash
   python3 scripts/check_web_artifact.py --web-dir /tmp/lc150-wip
   ```

## Phone update path

The `wip/r4-stage-*` branch policy comes from the Stage 5 `HARDWARE.md` step 0. Each run below replaces the live Pages app until the next deploy from `main`. Every deploy in this section uses the stage branch from the step above.

1. Deploy the stage branch, wait for the run to succeed, and note its build number:
   ```bash
   gh workflow run deploy-pages.yml --ref wip/r4-stage-7A
   gh run list --workflow deploy-pages.yml --limit 1 --json number,headSha,status,conclusion
   ```
   Pass: `headSha` equals `C`. The build number is the run `number`.
2. The phone may still have a worker from a build before the Stage 6B rebuild, and that worker takes over differently. Close the app and every tab of the Pages site, for example by swiping the app away from recent apps, then open the app. Its header must show the build from step 1. If it does not, close and reopen it once more and record what each launch showed.
3. With the app open and idle (BLE disconnected, no dialog open), deploy again with the same command. Note the new, higher build number.
4. Relaunch the app with a stable connection. Pass: within one relaunch the header changes to the new build, exactly one reload happens, and a further relaunch causes no reload.
5. Open the app and connect BLE. Deploy a third time, and keep the app open and connected for at least two minutes after the run succeeds. Pass: no reload happens while connected. The app checks for updates only at launch, so nothing is expected until the next launch. Disconnect, close the app, and relaunch. Pass: the update applies once, and the header shows the third build.
6. With airplane mode on, relaunch. Pass: the app opens from the cache with the last build, and no reload happens.

Record the browser name and version from the browser's About page, the three build numbers, and pass/fail for each step. Do not record device identifiers.

The `main` Pages deployment and Pi live test are Stage 7C. Stage 7C also undoes the WIP Pages deploys.
