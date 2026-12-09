#!/usr/bin/env python3
"""Open, close or inspect the daemon's local BLE pairing window."""

import argparse
import json
import socket
import sys


def exit_code_for_response(response):
    """Map a control reply to the process status used by the hardware checks."""
    text = response.strip()
    if not text or text.startswith("ERR"):
        return 1
    if text == "OK":
        return 0
    wrapped = text.startswith("OK ")
    if wrapped:
        text = text[3:].strip()
        if not text:
            return 1
    try:
        payload = json.loads(text)
    except (TypeError, ValueError):
        return 1 if wrapped else 0
    if isinstance(payload, dict) and payload.get("open") is False:
        if payload.get("pairable") is not False or payload.get("pairable_stable") is not True:
            return 1
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--socket", default="/run/lc150-tpms/control.sock")
    parser.add_argument("--seconds", type=int, default=60)
    parser.add_argument("--close", action="store_true")
    parser.add_argument("--status", action="store_true")
    args = parser.parse_args()

    if args.status:
        command = "status"
    elif args.close:
        command = "close"
    else:
        command = f"pair {args.seconds}"

    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
            client.settimeout(5)
            client.connect(args.socket)
            client.sendall((command + "\n").encode("utf-8"))
            response = bytearray()
            while b"\n" not in response:
                chunk = client.recv(1024)
                if not chunk:
                    break
                response.extend(chunk)
    except PermissionError:
        print("pair_device: permission denied; run with sudo", file=sys.stderr)
        return 2
    except OSError as error:
        print(f"pair_device: {error}", file=sys.stderr)
        return 2

    print(bytes(response).decode("utf-8", errors="replace").strip())
    return exit_code_for_response(bytes(response).decode("utf-8", errors="replace"))


if __name__ == "__main__":
    raise SystemExit(main())
