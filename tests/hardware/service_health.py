#!/usr/bin/env python3
"""Fail-closed check that lc150-tpms.service stays up without restarting.

Watches the service for a period and fails if it is not active, if systemd
restarted it at any point in this invocation, or if its journal for the
current invocation contains a Python traceback.
"""

import argparse
import json
import platform
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
UNIT = "lc150-tpms.service"


def show(prop):
    result = subprocess.run(
        ["systemctl", "show", "-p", prop, "--value", UNIT],
        text=True, capture_output=True, timeout=15, check=False,
    )
    return result.stdout.strip()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", type=int, default=30)
    parser.add_argument("--stage", default="unspecified")
    args = parser.parse_args()

    checks = {}
    failures = []

    def record(name, passed, detail):
        checks[name] = {"passed": passed, "detail": detail}
        if not passed:
            failures.append(name)

    if not shutil.which("systemctl") or not shutil.which("journalctl"):
        record("tools", False, "systemctl and journalctl are required")
    else:
        start_restarts = show("NRestarts")
        start_invocation = show("InvocationID")
        time.sleep(max(1, args.seconds))
        end_restarts = show("NRestarts")
        end_invocation = show("InvocationID")
        state = show("ActiveState")
        sub_state = show("SubState")
        record("active", state == "active" and sub_state == "running", {"state": state, "sub_state": sub_state})
        record(
            "no_restarts",
            start_restarts == end_restarts == "0" and start_invocation == end_invocation and bool(end_invocation),
            {
                "restarts_start": start_restarts,
                "restarts_end": end_restarts,
                "same_invocation": start_invocation == end_invocation,
            },
        )
        journal = subprocess.run(
            ["journalctl", f"_SYSTEMD_INVOCATION_ID={end_invocation}", "-o", "cat", "--no-pager"],
            text=True, capture_output=True, timeout=30, check=False,
        ).stdout if end_invocation else ""
        tracebacks = [line for line in journal.splitlines() if "Traceback" in line or "Error:" in line]
        record("no_tracebacks", not tracebacks, {"matching_lines": tracebacks[:10]})

    result = {
        "schema_version": 1,
        "check": "service_health",
        "stage": args.stage,
        "observed_seconds": args.seconds,
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "platform": platform.platform(),
        "checks": checks,
        "failures": failures,
        "passed": not failures,
    }
    output = REPO / "stage" / "evidence" / f"service-health-{args.stage}.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
