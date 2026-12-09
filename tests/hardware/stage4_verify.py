#!/usr/bin/env python3
"""Replay the synthetic fixture through the Stage 4 state engine on the Pi."""

import argparse
import json
import platform
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "daemon"))
from tpms_config import ConfigStore  # noqa: E402
from tpms_receiver import ReplayFixture, ReplayReceiver  # noqa: E402
from tpms_state import apply_reading, new_tires_for_profile, snapshot_tires, stale_after_seconds  # noqa: E402


def expected_wheels(config, fixture):
    """Wheels of the active profile that the fixture has a reading for."""
    profile = config.get("profiles", {}).get(config.get("active_profile"), {})
    sensors = {sensor_id.upper(): wheel for sensor_id, wheel in profile.get("sensors", {}).items()}
    return sorted({sensors[event.sensor_id] for event in fixture.events if event.sensor_id in sensors})


def isolated_config_path(directory):
    """Write the default config into directory and return its path.

    The replay check never reads the owner's live configuration.
    """
    path = Path(directory) / "tpms_config.json"
    ConfigStore(path).ensure_initialized()
    return path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--config",
        type=Path,
        help="config to replay against; default is a fresh temporary default config",
    )
    parser.add_argument("--replay-file", type=Path, default=REPO / "tests" / "fixtures" / "replay_normal.jsonl")
    args = parser.parse_args()

    with tempfile.TemporaryDirectory(prefix="lc150-stage4-verify-") as scratch:
        config_path = args.config or isolated_config_path(scratch)
        return run(config_path, args.replay_file)


def run(config_path, replay_file):
    loaded = ConfigStore(config_path).load()
    if loaded.status not in {"ok", "legacy"}:
        print(f"config load failed: {loaded.status}: {loaded.message}", file=sys.stderr)
        return 2
    fixture = ReplayFixture.load(replay_file)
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
    }
    wheels = expected_wheels(loaded.config, fixture)
    result["expected_wheels"] = wheels
    result["passed"] = (
        count == len(fixture.events)
        and bool(wheels)
        and all(snapshot.get(wheel, {}).get("psi") is not None for wheel in wheels)
    )
    output = REPO / "stage" / "evidence" / "stage-4-pi.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
