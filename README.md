# LC150 TPMS Gateway

Offline-capable Tire Pressure Monitoring System (TPMS) built on a **Raspberry Pi 3 B** with an **RTL-SDR Blog V3** dongle (433.92 MHz), streaming live tire telemetry over **Bluetooth Low Energy (BLE Nordic UART Service)** to a mobile Progressive Web App (PWA).

## Architecture
- **RF Receiver:** RTL-SDR Blog V3 tuned to `433.92 MHz` (`250k` sample rate) decoded via `rtl_433 -F json`.
- **BLE Gateway Daemon (`daemon/tpms_ble_daemon.py`):** Supervises `rtl_433`, normalizes kPa/bar/PSI frames, filters by active vehicle profile allowlist, handles live deflation pairing, and broadcasts JSON telemetry over BLE GATT.
- **Mobile Frontend (`web/index.html`):** Offline WebAPK / PWA using Web Bluetooth to display live pressures, temperatures, signal RSSI, and manage vehicle profiles.

## Deployment on Raspberry Pi
```bash
cd ~/lc150-tpms
git pull
bash scripts/deploy.sh
```

## Running Modes
- **Live RTL-SDR (Default):** `python3 daemon/tpms_ble_daemon.py`
- **Simulation / Bench Mode:** `python3 daemon/tpms_ble_daemon.py --mock` (or `TPMS_MOCK=1`)
