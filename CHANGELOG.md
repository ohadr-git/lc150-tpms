# Changelog

## [Unreleased]
### Removed
- Removed all simulation code (`--mock`, `TPMS_MOCK`, `SIM:DEFLATE_STEP`, `SIM:TOGGLE_MODE`, fake default sensor IDs). The prior simulation build is preserved on branch `archive/simulation`.

### Added
- Split pure domain logic into `daemon/tpms_core.py` and centralized runtime constants in `daemon/tuning.py`.
- Protocol v2 (`config`, `state`, `wizard`, `heard`, `ack`) documented in `docs/PROTOCOL.md`.
- Wake-aware, confirmation-based pairing wizard with per-wheel skip and reject.
- Single-source tire status evaluator (`UNPAIRED`, `NO_SIGNAL`, `OK`, `STALE`, `NO_THRESHOLD`, `WARN`, `ALERT`, off-road `SPREAD`).
- Main-loop BLE `Outbox`, byte-safe UTF-8 `RxLineBuffer`, and `rtl_433` stderr/startup-grace supervision.
- Unit test suites for Python (`tests/test_*.py`) and JS (`tests/js/core.test.js`), plus CI test gate and build SHA stamping.

## [v1.2-live-sdr] - feat/live-sdr-integration
### Added
- Live 433.92 MHz RTL-SDR telemetry worker (`rtl_433_worker`) with automatic process supervision and restart.
- CLI `--mock` flag and `TPMS_MOCK=1` environment variable to keep simulation mode available for bench testing.
- Live deflation pairing wizard (`>= 1.5 PSI` drop detection) to automatically bond real sensor hex IDs.
- Automatic Highway / Off-Road mode hysteresis based on live road-tire average pressure.
- Automatic `rtl-433` package check, DVB-T kernel driver blacklist, and executable permission enforcement (`chmod +x`) in `scripts/deploy.sh`.
- Project documentation (`README.md` and `CHANGELOG.md`).

### Fixed
- Added a live SDR RF/bit stream viewer above the pairing wizard window in `web/index.html` to show incoming frames/bits and confirm whether radio packets are arriving.
- Added visible version badge (`v1.2-live-sdr`) in the top header between the vehicle name and driving mode in `web/index.html` so offline/installed builds can be verified at a glance.
- BLE RX command chunking (20-byte MTU packets) in `web/index.html` and newline-buffered reassembly in `daemon/tpms_ble_daemon.py` so long commands like `PROFILE:WIZARD:START:<id>` are never truncated.
- Added `tx_lock` around BLE GATT notifications in `daemon/tpms_ble_daemon.py` to prevent concurrent JSON chunk interleaving/corruption.
- Moved command-triggered `broadcast_telemetry()` onto a background thread so BlueZ `WriteValue` callbacks never block.
- Updated `persist_config()` to only remount `/boot/firmware` read-only if it was originally mounted read-only.
- Fixed the `DISCONNECT` button and added a `gattserverdisconnected` handler in `web/index.html` so the UI cleanly resets to `OFFLINE`.
- Added live low-pressure (`warn` / `alert`) and high-temperature (`alert`) visual border highlighting on tire cards based on active profile thresholds.

### Changed
- Default daemon execution switched from mock simulation to live RTL-SDR reception.
- `web/index.html` updated to safely display `--` for waiting/unheard sensors (`null` pressure/temp) and show `LIVE SDR` / `SDR ERR` / `MOCK` status in the header badge.

## [v1.1-offline]
- Verified offline PWA / WebAPK and BLE Nordic UART Service connectivity with Raspberry Pi 3 B in simulation mode.
