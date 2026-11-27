# Changelog

## [v1.2-live-sdr] - feat/live-sdr-integration
### Added
- Live 433.92 MHz RTL-SDR telemetry worker (`rtl_433_worker`) with automatic process supervision and restart.
- CLI `--mock` flag and `TPMS_MOCK=1` environment variable to keep simulation mode available for bench testing.
- Live deflation pairing wizard (`>= 1.5 PSI` drop detection) to automatically bond real sensor hex IDs.
- Automatic Highway / Off-Road mode hysteresis based on live road-tire average pressure.
- Automatic `rtl-433` package check and DVB-T kernel driver blacklist in `scripts/deploy.sh`.
- Project documentation (`README.md` and `CHANGELOG.md`).

### Changed
- Default daemon execution switched from mock simulation to live RTL-SDR reception.
- `web/index.html` updated to safely display `--` for waiting/unheard sensors (`null` pressure/temp) and show `LIVE SDR` / `SDR ERR` / `MOCK` status in the header badge.

## [v1.1-offline]
- Verified offline PWA / WebAPK and BLE Nordic UART Service connectivity with Raspberry Pi 3 B in simulation mode.
