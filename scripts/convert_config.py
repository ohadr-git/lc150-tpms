#!/usr/bin/env python3
"""Inspect or convert a config file to the current schema.

Without --write-to this only reads and prints a summary: load status, source
format, and per-profile layout and sensor count. Sensor IDs and threshold
values are never printed. With --write-to the converted config is saved
atomically to that path; the source file is never modified.
"""

import argparse
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "daemon"))
from tpms_config import ConfigError, ConfigStore, decode_config, upgrade_raw  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("--write-to", type=Path)
    args = parser.parse_args()

    if not args.source.is_file():
        print(json.dumps({"status": "missing", "source": str(args.source)}))
        return 2
    try:
        _raw, source_format = upgrade_raw(decode_config(args.source.read_bytes()))
    except ConfigError as error:
        print(json.dumps({"status": "invalid", "message": str(error)}))
        return 1
    loaded = ConfigStore(args.source).load()
    summary = {
        "status": loaded.status,
        "source_format": source_format,
        "message": loaded.message,
        "active_profile": loaded.config.get("active_profile") if loaded.status in {"ok", "legacy"} else None,
        "profiles": {
            profile_id: {"layout": profile.get("layout"), "sensor_count": len(profile.get("sensors", {}))}
            for profile_id, profile in loaded.config.get("profiles", {}).items()
        } if loaded.status in {"ok", "legacy"} else {},
    }
    if loaded.status not in {"ok", "legacy"}:
        print(json.dumps(summary, indent=2))
        return 1
    if args.write_to:
        if args.write_to.resolve() == args.source.resolve():
            print("refusing to overwrite the source; choose a different --write-to path", file=sys.stderr)
            return 2
        ConfigStore(args.write_to).save(loaded.config)
        summary["written_to"] = str(args.write_to)
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
