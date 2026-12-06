# Stage 3B — BLE pairing and bond security

## Changes

- Added `daemon/tpms_security.py` with a BlueZ `NoInputNoOutput` agent, bond checks and a local Unix-socket pairing control.
- RX requires `encrypt-write`; TX requires `encrypt-notify`.
- Writes require a BlueZ device reported as both `Paired` and `Bonded`, with a separate command framer per peer.
- Pairing is closed by default. `scripts/pair_device.py` opens a 5-300 second window through the root-only control socket.
- Adapter `PairableTimeout` backs the software deadline.
- Added `docs/SECURITY.md` with the headless pairing limitation.

## Gate

Run `python3 tests/run_stage.py --stage 3B`. Complete the bench-Pi pairing checks in `HARDWARE.md`. Actual encrypted GATT exchange is exercised with the Stage 5 protocol client.
