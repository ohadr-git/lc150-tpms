# Stage 1 hardware gate

Bench Pi only. BLE security is not fixed until Stage 3B.

## Install

From the repository root on the Pi:

```bash
./scripts/deploy.sh
python3 tests/hardware/stage1_verify.py
```

Expected result: the verifier exits 0 and writes `stage/evidence/stage-1-pi.json`.

The default must leave `lc150-web.service` disabled and no listener on port 8080.

## Optional loopback web check

```bash
./scripts/deploy.sh --enable-local-web
python3 tests/hardware/stage1_verify.py --expect-local-web
```

The verifier must confirm `127.0.0.1:8080` responds and no non-loopback listener exists.

## LAN exposure check

From another device on the same network, attempt to open `http://<pi-address>:8080/`. It must fail to connect. Record the result without storing the Pi address in the package.

## Phone check

1. Open the repository's GitHub Pages PWA on the target phone.
2. Install/open the PWA.
3. Connect to `LC150-TPMS` over BLE with the Pi web service disabled.
4. Confirm telemetry renders and the connection does not depend on the Pi web service.

## Evidence

Record pass/fail, Pi OS version, BlueZ version and phone browser version. Do not record MAC addresses, IP addresses, hostnames, usernames, bonds or keys.
