# Stage 6B — PWA and Git updater

## Changes

- Added `scripts/build_web.py` and `scripts/sw.template.js` for deterministic generation of the service worker, the asset manifest and `web/app-version.js`.
- `web/app-version.js` holds the version and build of the code, generated from `web/version.json`. The service worker caches it with the app, so it always matches the code that is running. The header shows this value.
- The service worker serves pages and modules cache-first from its own cache generation, so one launch never mixes two builds. A new worker installs in the background and takes over only when the page sends `SKIP_WAITING`. Version metadata bypasses the cache.
- Added `web/updater.js`. On launch it reads the published app's `version.json` twice within a hard 5-second deadline. If both reads agree on a build newer than the running one, it installs the new worker, activates it when the app is idle, and reloads once. Offline, timeout or disagreeing reads keep the running app.
- Updates are deferred while BLE is active, a form is dirty, a profile hub is pending or a modal is open.
- At most `MAX_UPDATE_ATTEMPTS` attempts per target build; a newer build resets the count.

## Bench round 2 rebuild

The first 6B design could never update: it compared against `main`'s committed `version.json`, whose build is always 1, read the running version from the network instead of the cached code, served `index.html` from the network next to cached modules, and let a new worker take over immediately after install. This rebuild fixes all four.

## Round 4

Re-applied on the round-4 Stage 6A. The service worker and asset manifest are regenerated with `scripts/build_web.py` because the web files changed. `HARDWARE.md` deploys from the per-stage branch `wip/r4-stage-6B`.

## Known limits

- With two tabs open, activating the update from one tab also moves the other to the new worker; that tab keeps its loaded code until its next launch.
- A phone still running a build from before this rebuild (round 2 or older) has no code that sends `SKIP_WAITING`. The new worker then waits and activates once every tab and the installed app are closed, for example by swiping the app away from recent apps.
- At this stage CI does not stamp build numbers, so every deploy is build 1. The update path is checked on the phone at Stage 7A, which adds build stamping.

## Gate

Run `python3 tests/run_stage.py --stage 6B`, then the version display and offline checks in `HARDWARE.md`.
