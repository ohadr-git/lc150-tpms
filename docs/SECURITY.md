# LC150 TPMS security model (WIP)

## BLE pairing

- The GATT write characteristic requires `encrypt-write`; notifications require `encrypt-notify`.
- The daemon registers a BlueZ `NoInputNoOutput` agent.
- New pairing is disabled by default.
- A local privileged command opens a bounded pairing window:
  ```bash
  sudo python3 scripts/pair_device.py --seconds 60
  sudo python3 scripts/pair_device.py --status
  sudo python3 scripts/pair_device.py --close
  ```
- The control socket is `/run/lc150-tpms/control.sock`, mode 0600. Filesystem permissions are the local authorization boundary.
- BlueZ stores bonds. Bonds and pairing material are never included in the export.
- Writes are accepted only when BlueZ reports the peer as both `Paired` and `Bonded`.
- Notifications are encrypted but are not restricted to bonded peers. Any peer
  that establishes an encrypted link can subscribe and read telemetry. Writes
  remain bonded-only.

## Limitation

A headless `NoInputNoOutput` agent can use Just Works pairing. This encrypts the link but does not authenticate a nearby active attacker. The WIP must not be described as protection against an active MITM. If authenticated pairing is required later, the hardware needs a display/input path and a new pairing design.

## Web exposure

- The Pi web service is disabled by default.
- The optional diagnostic service binds only to `127.0.0.1:8080` and runs as the installing user.
- The phone UI is the GitHub Pages PWA.
- TLS private keys are never generated in or served from `web/`.

## Local authorization

The pairing CLI is intended to run through `sudo`. The daemon does not expose pairing control over BLE or an unauthenticated network socket.
