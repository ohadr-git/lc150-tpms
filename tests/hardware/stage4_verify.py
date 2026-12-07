#!/usr/bin/env python3
"""Replay the synthetic fixture through the Stage 4 state engine on the Pi."""

import argparse
import json
import platform
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "daemon"))
from tpms_config import ConfigStore, default_config_path  # noqa: E402
from tpms_receiver import ReplayFixture, ReplayReceiver  # noqa: E402
from tpms_state import apply_reading, new_tires_for_profile, snapshot_tires, stale_after_seconds  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=default_config_path())
    parser.add_argument("--replay-file", type=Path, default=REPO / "tests" / "fixtures" / "replay_normal.jsonl")
    args = parser.parse_args()

    loaded = ConfigStore(args.config).load()
    if loaded.status not in {"ok", "legacy"}:
        print(f"config load failed: {loaded.status}: {loaded.message}", file=sys.stderr)
        return 2
    fixture = ReplayFixture.load(args.replay_file)
    receiver = ReplayReceiver(fixture)
    tires = new_tires_for_profile(loaded.config)
    count = 0

    def apply(reading):
        nonlocal count
        if apply_reading(
            tires,
            loaded.config,
            reading["sensor_id"],
            reading["psi"],
            reading.get("temp_c"),
            reading.get("rssi"),
            reading.get("battery"),
            time.time(),
            time.monotonic(),
        ):
            count += 1

    receiver.run_due(apply, elapsed=max((event.offset for event in fixture.events), default=0.0))
    snapshot = snapshot_tires(
        tires,
        loaded.config,
        "HIGHWAY",
        "replay",
        "finished",
        time.time(),
        time.monotonic(),
        stale_after_seconds(loaded.config),
    )
    result = {
        "schema_version": 1,
        "stage": "4",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "platform": platform.platform(),
        "config_status": loaded.status,
        "readings_applied": count,
        "wheels": {
            wheel: {"primary": state["primary"], "has_psi": state["psi"] is not None}
            for wheel, state in snapshot.items()
        },
        "passed": count == len(fixture.events) and all(
            snapshot[wheel]["psi"] is not None for wheel in ("FL", "FR", "RR")
        ),
    }
    output = REPO / "stage" / "evidence" / "stage-4-pi.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
