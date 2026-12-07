# Stage 5 hardware gate

Bench Pi and target phone. Use the repository's GitHub Pages URL at `/bench/stage5.html`.

## Pairing

1. On the Pi, open a bounded pairing window:
   ```bash
   sudo python3 scripts/pair_device.py --seconds 60
   ```
2. Open the bench page in the phone browser and tap `CONNECT`.
3. Complete pairing if the phone prompts.

## Checks

- State reaches `READY`; PING returns `pong`.
- Telemetry shows `source=none` by default and no fabricated pressures.
- `DISCONNECT` returns to `IDLE` and does not reconnect.
- Background/resume and a Pi restart produce a reconnect without another device chooser, or a clear tap-to-reconnect state.
- Moving out of range and back produces a bounded reconnect attempt and no repeated chooser.
- An unpaired client cannot write; pairing outside the window is rejected.
- Split/long sessions produce no protocol errors in the page log.

Record phone browser version, Pi OS, BlueZ version and pass/fail. Do not record Bluetooth addresses, bonds, IP addresses or packet captures.
