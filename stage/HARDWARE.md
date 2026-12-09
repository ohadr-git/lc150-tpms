# Stage 3B hardware gate

Bench Pi and phone only. Record the BlueZ version. Do not save device addresses, packet captures, bonds or keys.

## Pairing window

```bash
bluetoothctl --version
sudo python3 scripts/pair_device.py --status
sudo python3 scripts/pair_device.py --seconds 60
bluetoothctl show
```

Expected: status is closed before the command; `Pairable: yes` appears only during the window. After 60 seconds, `sudo python3 scripts/pair_device.py --status` reports closed.

## Phone pairing and bond

1. While the window is open, pair the target phone with `LC150-TPMS` from the phone's Bluetooth settings. Do not run `bluetoothctl discoverable on`: the daemon makes the advertisement discoverable for the window itself. Pass: `LC150-TPMS` is listed in the phone's Bluetooth settings during the window and pairing succeeds; `bluetoothctl show` still reports `Discoverable: no` (only the advertisement is discoverable). After the window ends, rescan on the phone: pass if `LC150-TPMS` is no longer listed as a new device.
2. On the Pi, inspect the phone's BlueZ device properties using `bluetoothctl info`.
3. Confirm `Paired: yes` and `Bonded: yes`.
4. Reboot the Pi and confirm the bond persists.
5. Remove the test bond after the check and confirm the phone can no longer write.

## Characteristic flags

```bash
busctl --system introspect org.bluez /org/bluez/service0/char0
busctl --system introspect org.bluez /org/bluez/service0/char1
```

Expected: TX flags include `encrypt-notify`; RX flags include `encrypt-write`.

## Limits

NoInputNoOutput can use Just Works pairing. This encrypts the link but does not prove identity against an active nearby attacker. Record that limitation in the handoff.

Actual protocol exchange and unpaired-write behavior are exercised with the Stage 5 test page.
