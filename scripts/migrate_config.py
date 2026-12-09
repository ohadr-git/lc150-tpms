#!/usr/bin/env python3
"""Migrate the legacy boot-partition config to the service state directory."""

import argparse
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "daemon"))
from tpms_config import (  # noqa: E402
    MAX_PROFILES,
    MAX_PROFILE_NAME_CHARS,
    ConfigError,
    ConfigStore,
)
from tpms_config_repair import repair_legacy, repair_report  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--legacy", action="append", type=Path, default=[])
    parser.add_argument("--target", type=Path, default=Path("/var/lib/lc150-tpms/tpms_config.json"))
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument(
        "--initialize-defaults",
        action="store_true",
        help="create the sample config when no legacy config exists",
    )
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
        if not args.initialize_defaults:
            print(json.dumps({
                "status": "legacy_missing",
                "target": str(target),
                "message": "no legacy config found; pass --initialize-defaults to create defaults",
            }))
            return 1
        if args.dry_run:
            print(json.dumps({"status": "would_initialize", "target": str(target)}))
            return 0
        ConfigStore(target).ensure_initialized()
        print(json.dumps({"status": "initialized", "target": str(target)}))
        return 0

    try:
        repaired, changes, source_format = repair_legacy(
            source.read_bytes(),
            max_profiles=MAX_PROFILES,
            max_name_chars=MAX_PROFILE_NAME_CHARS,
        )
    except (ConfigError, OSError) as error:
        print(json.dumps({
            "status": "legacy_invalid",
            "source": str(source),
            "message": str(error),
        }))
        return 1
    repairs = repair_report(changes)
    if args.dry_run:
        print(json.dumps({
            "status": "would_migrate",
            "source": str(source),
            "target": str(target),
            "source_format": source_format,
            "repairs": repairs,
        }))
        return 0
    ConfigStore(target).save(repaired)
    print(json.dumps({
        "status": "migrated",
        "source": str(source),
        "target": str(target),
        "source_format": source_format,
        "repairs": repairs,
    }))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
