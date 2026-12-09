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
from tpms_config import (  # noqa: E402
    MAX_PROFILES,
    MAX_PROFILE_NAME_CHARS,
    ConfigError,
    ConfigStore,
)
from tpms_config_repair import repair_legacy, repair_report  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("--write-to", type=Path)
    args = parser.parse_args()

    if not args.source.is_file():
        print(json.dumps({"status": "missing", "source": str(args.source)}))
        return 2
    try:
        repaired, changes, source_format = repair_legacy(
            args.source.read_bytes(),
            max_profiles=MAX_PROFILES,
            max_name_chars=MAX_PROFILE_NAME_CHARS,
        )
    except ConfigError as error:
        print(json.dumps({"status": "invalid", "message": str(error)}))
        return 1
    repairs = repair_report(changes)
    if changes:
        status = "repaired"
    elif source_format == "v0":
        status = "legacy"
    else:
        status = "ok"
    summary = {
        "status": status,
        "source_format": source_format,
        "message": "",
        "active_profile": repaired.get("active_profile"),
        "profiles": {
            profile_id: {"layout": profile.get("layout"), "sensor_count": len(profile.get("sensors", {}))}
            for profile_id, profile in repaired.get("profiles", {}).items()
        },
        "repairs": repairs,
    }
    if args.write_to:
        if args.write_to.resolve() == args.source.resolve():
            print("refusing to overwrite the source; choose a different --write-to path", file=sys.stderr)
            return 2
        ConfigStore(args.write_to).save(repaired)
        summary["written_to"] = str(args.write_to)
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
