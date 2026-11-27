# LC150 TPMS Gateway

Offline-capable Tire Pressure Monitoring System (TPMS) built on a **Raspberry Pi 3 B** with an **RTL-SDR Blog V3** dongle (433.92 MHz), streaming live tire telemetry over **Bluetooth Low Energy (BLE Nordic UART Service)** to a mobile Progressive Web App (PWA).

## Architecture
- **RF Receiver:** RTL-SDR Blog V3 tuned to `433.92 MHz` (`250k` sample rate) decoded via `rtl_433 -F json`.
- **BLE Gateway Daemon (`daemon/tpms_ble_daemon.py` & `daemon/tpms_core.py`):** Supervises `rtl_433`, normalizes TPMS frames, maintains a heard-sensor registry, evaluates tire statuses and drive modes, runs the wake-aware pairing wizard, and streams Protocol v2 JSON over BLE GATT from a single GLib main-loop outbox.
- **Mobile Frontend (`web/index.html`, `web/core.js`, `web/version.js`, `web/sw.js`):** Offline PWA using Web Bluetooth.

## Running (Live RTL-SDR Only)
```bash
python3 daemon/tpms_ble_daemon.py
```

## Rollout Order
1. Ohad merges, and Pages deploys the app.
2. Open the app once with internet; the pill shows the new build.
3. Update the Pi (`git pull` and `bash scripts/deploy.sh`).
4. Between steps 2 and 3, the app shows "Pi software is older".

## Logs & Diagnostics
View live daemon logs on the Raspberry Pi:
```bash
journalctl -u lc150-tpms -f
```
- `HEARD id=... model=... psi=... temp=... rssi=... wheel=...` — logged at `INFO` for every non-duplicate TPMS frame (paired or unpaired).
- `rtl_433: ...` — logged at `WARNING` for every `rtl_433` stderr line.

## Tuning `STALE_AFTER_S` From a Drive Log
`STALE_AFTER_S` in `daemon/tuning.py` is provisional (`300` seconds). After a normal highway drive:
1. Inspect the timestamps between consecutive `HEARD` lines for each rotating wheel in `journalctl -u lc150-tpms`.
2. Find the longest normal reporting gap while driving.
3. Set `STALE_AFTER_S` in `daemon/tuning.py` to roughly 2–3x that normal gap (with margin for missed RF frames), then restart `lc150-tpms.service`.
