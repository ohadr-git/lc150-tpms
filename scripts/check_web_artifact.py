#!/usr/bin/env python3
"""Reject private key material and unsafe files in the Pages artifact."""

import argparse
import re
import sys
from pathlib import Path

PRIVATE_EXTENSIONS = {".pem", ".key", ".p12", ".pfx", ".crt"}
PEM_HEADER = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")


def check(web_dir):
    errors = []
    for path in sorted(web_dir.rglob("*")):
        if not path.is_file():
            continue
        if path.suffix.lower() in PRIVATE_EXTENSIONS:
            errors.append(f"private-key-capable file: {path}")
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        if PEM_HEADER.search(text):
            errors.append(f"private key material: {path}")
    return errors


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--web-dir", required=True, type=Path)
    args = parser.parse_args()
    if not args.web_dir.is_dir():
        print(f"web directory not found: {args.web_dir}", file=sys.stderr)
        return 2
    errors = check(args.web_dir)
    for error in errors:
        print(f"check_web_artifact: {error}", file=sys.stderr)
    if errors:
        return 1
    print("Web artifact contains no private key material.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
