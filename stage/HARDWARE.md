# Stage 6B hardware gate

Bench Pi and target phone. At this stage CI does not stamp build numbers, so every deploy is build 1 and no update can be observed. The update path is checked on the phone at Stage 7A.

## Publish this WIP build to Pages

Deploy from this stage's own branch, never from `wip/staged-r4`, whose head is Stage 7C. With `C` the Stage 6B commit from `MANIFEST.json`:

```bash
git push origin C:refs/heads/wip/r4-stage-6B
gh workflow run deploy-pages.yml --ref wip/r4-stage-6B
gh run list --workflow deploy-pages.yml --limit 1 --json databaseId,headSha,status,conclusion
```

Pass: the run succeeds and its `headSha` equals `C`. The `wip/r4-stage-*` branch policy comes from the Stage 5 `HARDWARE.md` step 0. This replaces the live Pages app until the next deploy from `main`.

The phone may still have a worker from an earlier deploy that takes over differently. Before the checks, close the app and every tab of the Pages site, for example by swiping the app away from recent apps, then open it again.

After deploying the Pi code, run `sudo python3 tests/hardware/service_health.py --stage 6B` and require exit 0.

## Version display

- Open the app. The top row shows the version and build, for example `v1.1-offline · WIP 1`.
- The version stays visible offline.

## Offline behavior

- Load the app once, then enable airplane mode and relaunch. The app opens from the cache and stays usable.
- Restore connectivity and relaunch. With no newer build, no reload occurs.

The 5-second deadline is covered by the automated fake-timer test. Do not claim a phone timeout test unless a slow network was actually used.

Record the browser name and version from the browser's About page, the Pi OS and BlueZ versions, and pass/fail. Do not record device identifiers.
