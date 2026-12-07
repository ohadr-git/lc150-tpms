#!/usr/bin/env python3
"""Open, close or inspect the daemon's local BLE pairing window."""

import argparse
import socket
import sys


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
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
