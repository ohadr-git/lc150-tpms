#!/usr/bin/env python3
"""Verify Stage 2 config behavior on the target Pi.

Without --exercise-writes the config is only read. With it, the original bytes
are restored in a finally block and only hashes/statuses are recorded.
"""

import argparse
import hashlib
import json
import os
import platform
import shutil
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "daemon"))
from tpms_config import ConfigStore, default_config_path  # noqa: E402


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def atomic_restore(path, data):
    temporary = path.with_name(f".{path.name}.stage2-restore-{os.getpid()}.tmp")
    with temporary.open("wb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=default_config_path())
    parser.add_argument("--exercise-writes", action="store_true")
    args = parser.parse_args()

    path = args.config
    if not path.is_file():
        print(f"config not found: {path}", file=sys.stderr)
        return 2

    original = path.read_bytes()
    store = ConfigStore(path)
    result = store.load()
    checks = {
        "load_status": result.status,
        "original_sha256": sha256(original),
        "write_exercised": False,
        "restored_sha256": sha256(original),
        "passed": False,
    }
    if result.status not in {"ok", "legacy"}:
        checks["error"] = result.message
        print(json.dumps(checks, indent=2))
        return 1

    temp_dir = Path(tempfile.mkdtemp(prefix="lc150-stage2-"))
    try:
        if args.exercise_writes:
            backup = temp_dir / "original.json"
            backup.write_bytes(original)
            checks["backup_sha256"] = sha256(backup.read_bytes())
            save_result = store.save(result.config)
            checks["write_exercised"] = True
            checks["previous_created"] = bool(save_result.previous_path)
            after = store.load()
            checks["after_save_status"] = after.status
            if after.status != "ok":
                raise RuntimeError(f"saved config did not reload: {after.status}")
        checks["passed"] = True
    except Exception as error:
        checks["error"] = str(error)
    finally:
        if args.exercise_writes:
            try:
                with store.mount.writable():
                    atomic_restore(path, original)
                restored = path.read_bytes()
                checks["restored_sha256"] = sha256(restored)
                if restored != original:
                    checks["passed"] = False
                    checks["error"] = "restored bytes differ from original"
            except Exception as error:
                checks["passed"] = False
                checks["error"] = f"restore failed: {error}"
        shutil.rmtree(temp_dir, ignore_errors=True)

    checks["generated_at_utc"] = datetime.now(timezone.utc).isoformat()
    checks["platform"] = platform.platform()
    output = REPO / "stage" / "evidence" / "stage-2-pi.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(checks, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(checks, indent=2))
    return 0 if checks["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
