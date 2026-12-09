# Stage 6B tests

## Automated gate

From the repository root:

```bash
python3 tests/run_stage.py --stage 6B
```

Expected result: exit code 0, `Stage 6B: PASS`, and all Node tests passing.

Evidence: `stage/evidence/stage-6B-results.json`.

## Coverage

- All earlier baseline and contract tests.
- Deterministic service-worker and asset-manifest generation.
- Asset changes change the worker; generated outputs are excluded from their own hashes.
- `app-version.js` is generated from `version.json`, follows a changed build into the worker's cache name, and is cached by the worker. `app.js` takes the running version from it and fetches no version from the network for display.
- The header shows the baked version even when the published `version.json` names a newer build (`app-version.test.js`, running the real `App.initUpdater()`).
- Service worker (`service-worker.test.js`, running the generated `web/sw.js` in a VM): install caches the app without taking over; only `SKIP_WAITING` activates it; activate removes older app caches only; navigation and modules come from the worker's own cache generation; `version.json` comes from the network with `no-store` and falls back to the cache offline.
- Updater (`updater.test.js`): the probe reads the published `version.json` with `no-store`; a stable newer build installs, activates and reloads once; same, older, disagreeing, offline and slow probes keep the running app; a busy app defers without installing and applies when idle; a worker that never installs, or never takes control, causes no reload; the per-build attempt cap and its reset by a newer build; no service worker.

## Isolation

Updater tests use fake fetch, timers, service-worker registration, worker and container. The service-worker tests run the generated worker against fake caches and fetch. No real network or browser is used.

## Failure handling

Stop. Report the command, exit code and test output. Do not apply Stage 7A.
