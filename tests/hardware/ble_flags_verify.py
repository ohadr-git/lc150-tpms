#!/usr/bin/env python3
"""Read the daemon's own GATT objects and check the encryption flags.

The GATT application is exported by the daemon's D-Bus connection, not by
org.bluez. This script finds that connection through the service's main PID
and reads its ObjectManager. It reports UNVERIFIED and exits non-zero when it
cannot read the flags; it never reports a pass it did not observe.
Run with sudo.
"""

import json
import platform
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
UNIT = "lc150-tpms.service"
TX_UUID = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
RX_UUID = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
CHRC_IFACE = "org.bluez.GattCharacteristic1"
EXPECTED = {TX_UUID: "encrypt-notify", RX_UUID: "encrypt-write"}


def write_result(result):
    output = REPO / "stage" / "evidence" / "ble-flags.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))


def main():
    result = {
        "schema_version": 1,
        "check": "ble_flags",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "platform": platform.platform(),
        "status": "UNVERIFIED",
        "characteristics": {},
    }
    try:
        import dbus
    except ImportError:
        result["reason"] = "python3-dbus is not installed"
        write_result(result)
        return 2

    pid_text = subprocess.run(
        ["systemctl", "show", "-p", "MainPID", "--value", UNIT],
        text=True, capture_output=True, timeout=15, check=False,
    ).stdout.strip()
    if not pid_text.isdigit() or int(pid_text) == 0:
        result["reason"] = f"{UNIT} has no running main process"
        write_result(result)
        return 2
    pid = int(pid_text)

    try:
        bus = dbus.SystemBus()
        bus_daemon = dbus.Interface(
            bus.get_object("org.freedesktop.DBus", "/org/freedesktop/DBus"),
            "org.freedesktop.DBus",
        )
        owner = None
        for name in bus_daemon.ListNames():
            if not str(name).startswith(":"):
                continue
            try:
                if int(bus_daemon.GetConnectionUnixProcessID(name)) == pid:
                    owner = str(name)
                    break
            except dbus.exceptions.DBusException:
                continue
        if owner is None:
            result["reason"] = "no D-Bus connection belongs to the daemon process"
            write_result(result)
            return 2
        # introspect=False: the D-Bus policy denies Introspect on the daemon's
        # objects, and GetManagedObjects needs no introspection data.
        manager = dbus.Interface(
            bus.get_object(owner, "/", introspect=False), "org.freedesktop.DBus.ObjectManager"
        )
        objects = manager.GetManagedObjects()
    except dbus.exceptions.DBusException as error:
        result["reason"] = f"D-Bus refused the read: {error.get_dbus_name()}"
        write_result(result)
        return 2

    found = {}
    for _path, interfaces in objects.items():
        chrc = interfaces.get(CHRC_IFACE)
        if not chrc:
            continue
        uuid = str(chrc.get("UUID", "")).lower()
        if uuid in EXPECTED:
            found[uuid] = [str(flag) for flag in chrc.get("Flags", [])]
    for uuid, flag in EXPECTED.items():
        flags = found.get(uuid)
        result["characteristics"][uuid] = {
            "flags": flags,
            "required": flag,
            "passed": flags is not None and flag in flags,
        }
    if len(found) != len(EXPECTED):
        result["reason"] = "expected characteristics not exported"
        write_result(result)
        return 2
    passed = all(entry["passed"] for entry in result["characteristics"].values())
    result["status"] = "PASS" if passed else "FAIL"
    write_result(result)
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
