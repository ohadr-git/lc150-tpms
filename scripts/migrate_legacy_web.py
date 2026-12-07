#!/usr/bin/env python3
"""Move legacy web TLS material out of the served directory.

The files are preserved in a separate backup directory, never deleted.
"""

import argparse
import json
import os
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

EXTENSIONS = {".pem", ".key", ".p12", ".pfx", ".crt"}


def find_tls_files(web_dir):
    if not web_dir.is_dir():
        return []
    return sorted(path for path in web_dir.iterdir() if path.is_file() and path.suffix.lower() in EXTENSIONS)


def migrate(install_dir, backup_root, dry_run):
    web_dir = install_dir / "web"
    files = find_tls_files(web_dir)
    if not files:
        return {"moved": [], "backup_dir": None}

    web_resolved = web_dir.resolve()
    backup_resolved = backup_root.resolve()
    if backup_resolved == web_resolved or web_resolved in backup_resolved.parents:
        raise ValueError("backup directory must be outside the served web directory")

    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    destination = backup_root / f"legacy-web-{timestamp}-{os.getpid()}"
    if dry_run:
        return {"moved": [str(path) for path in files], "backup_dir": str(destination)}

    destination.mkdir(parents=True, exist_ok=False)
    os.chmod(destination, 0o700)
    moved = []
    for path in files:
        target = destination / path.name
        shutil.move(str(path), str(target))
        moved.append({"from": str(path), "to": str(target)})
    manifest = {
        "moved_at_utc": datetime.now(timezone.utc).isoformat(),
        "reason": "legacy web TLS material removed from the HTTP document root",
        "files": moved,
    }
    (destination / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return {"moved": moved, "backup_dir": str(destination)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--install-dir", required=True, type=Path)
    parser.add_argument("--backup-root", required=True, type=Path)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    try:
        result = migrate(args.install_dir, args.backup_root, args.dry_run)
    except (OSError, ValueError) as error:
        print(f"migrate_legacy_web: {error}", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
