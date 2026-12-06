# Stage 3A hardware gate

Bench Pi only. This stage is daemon-only; the old PWA is not a supported client.

## On the Pi

1. Pull the exact Stage 3A commit.
2. Run `python3 tests/run_stage.py --stage 3A`.
3. Restart `lc150-tpms.service`.
4. Confirm the service stays active and the journal shows no protocol or notification-writer errors.

Real BLE pairing, encrypted writes and phone protocol exchange are exercised in Stage 3B. Do not use the old PWA as a Stage 3A client.

## Evidence

Record the commit, test result and service status. Do not record Bluetooth addresses, bonds or packet captures containing device identifiers.
