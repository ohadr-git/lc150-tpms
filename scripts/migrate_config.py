#!/usr/bin/env python3
"""Migrate the legacy boot-partition config to the service state directory."""

import argparse
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "daemon"))
from tpms_config import ConfigStore, default_config_path  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--legacy", action="append", type=Path, default=[])
    parser.add_argument("--target", type=Path, default=Path("/var/lib/lc150-tpms/tpms_config.json"))
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    target = args.target
    if target.exists():
        result = ConfigStore(target).load()
        if result.status not in {"ok", "legacy"}:
            print(json.dumps({"status": "target_invalid", "target": str(target), "message": result.message}))
            return 1
        print(json.dumps({"status": "target_exists", "target": str(target)}))
        return 0

    candidates = args.legacy or [
        Path("/boot/firmware/tpms_config.json"),
        Path("/boot/tpms_config.json"),
    ]
    source = next((path for path in candidates if path.is_file()), None)
    if source is None:
        if args.dry_run:
            print(json.dumps({"status": "would_initialize", "target": str(target)}))
            return 0
        ConfigStore(target).ensure_initialized()
        print(json.dumps({"status": "initialized", "target": str(target)}))
        return 0

    loaded = ConfigStore(source).load()
    if loaded.status not in {"ok", "legacy"}:
        print(json.dumps({
            "status": "legacy_invalid",
            "source": str(source),
            "message": loaded.message,
        }))
        return 1
    if args.dry_run:
        print(json.dumps({"status": "would_migrate", "source": str(source), "target": str(target)}))
        return 0
    ConfigStore(target).save(loaded.config)
    print(json.dumps({"status": "migrated", "source": str(source), "target": str(target)}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
