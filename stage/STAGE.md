# Stage 1 — Deployment exposure

## Changes

- Replaced static `/home/pi` systemd units with rendered templates for the actual install path and user.
- Removed TLS certificate/key generation from `deploy.sh`.
- Added migration of legacy `web/*.pem`, `*.key`, `*.p12`, `*.pfx` and `*.crt` files to a preserved backup outside the web root.
- The legacy `lc150-web.service` is stopped and disabled during installation.
- Default installation starts the daemon only. `--enable-local-web` opts into the loopback diagnostic server on `127.0.0.1:8080`.
- The optional web service runs as the installing user with systemd restrictions. The daemon remains root until Stage 7B.
- Added a Pages artifact check that rejects private-key material.
- Added a Pi-side Stage 1 verifier.

## Security boundary

GitHub Pages is the phone UI path. The Pi web service is local diagnostics only. BLE authentication remains open until Stage 3B, so this stage is bench-tested and is not a production rollout.

## Gate

Run `python3 tests/run_stage.py --stage 1` and the Pi checks in `HARDWARE.md`.
