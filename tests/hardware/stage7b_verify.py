#!/usr/bin/env python3
"""Fail-closed verification of the Stage 7B service migration on the Pi."""

import argparse
import grp
import json
import os
import platform
import pwd
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "daemon"))
from tpms_config import ConfigStore  # noqa: E402


def run(command):
    result = subprocess.run(command, text=True, capture_output=True, timeout=30, check=False)
    return result.returncode, result.stdout.strip(), result.stderr.strip()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--user", default="lc150-tpms")
    parser.add_argument("--group", default="lc150-tpms")
    parser.add_argument("--config", type=Path, default=Path("/var/lib/lc150-tpms/tpms_config.json"))
    args = parser.parse_args()

    checks = {}
    failures = []

    def record(name, passed, detail):
        checks[name] = {"passed": passed, "detail": detail}
        if not passed:
            failures.append(name)

    if not shutil.which("systemctl"):
        record("systemctl_available", False, "systemctl not found")
    else:
        code, out, err = run(["systemctl", "is-active", "lc150-tpms.service"])
        record("daemon_active", code == 0 and out == "active", {"stdout": out, "stderr": err})
        code, out, err = run(["systemctl", "show", "-p", "User", "--value", "lc150-tpms.service"])
        record("service_user", out == args.user, {"user": out, "expected": args.user})
        code, out, err = run(["systemctl", "show", "-p", "Group", "--value", "lc150-tpms.service"])
        record("service_group", out == args.group, {"group": out, "expected": args.group})
        code, pid, err = run(["systemctl", "show", "-p", "MainPID", "--value", "lc150-tpms.service"])
        if code == 0 and pid.isdigit() and int(pid) > 0:
            code, user, err = run(["ps", "-o", "user=", "-p", pid])
            record("process_user", user.strip() == args.user, {"user": user.strip()})
        else:
            record("process_user", False, {"main_pid": pid, "stderr": err})
        code, out, err = run([
            "systemctl",
            "show",
            "-p", "NoNewPrivileges",
            "-p", "ProtectSystem",
            "-p", "PrivateTmp",
            "lc150-tpms.service",
        ])
        record(
            "hardening_properties",
            "NoNewPrivileges=yes" in out and "ProtectSystem=strict" in out and "PrivateTmp=yes" in out,
            {"properties": out},
        )

    if shutil.which("systemd-analyze"):
        code, out, err = run([
            "systemd-analyze",
            "verify",
            "/etc/systemd/system/lc150-tpms.service",
            "/etc/systemd/system/lc150-web.service",
        ])
        record("systemd_analyze_verify", code == 0, {"stdout": out, "stderr": err})
    else:
        record("systemd_analyze_verify", False, "systemd-analyze not found")

    policy = Path("/etc/dbus-1/system.d/lc150-tpms.conf")
    record("dbus_policy_installed", policy.is_file(), {"path": str(policy)})

    if args.config.is_file():
        stat = args.config.stat()
        try:
            owner = pwd.getpwuid(stat.st_uid).pw_name
            group = grp.getgrgid(stat.st_gid).gr_name
        except KeyError:
            owner, group = str(stat.st_uid), str(stat.st_gid)
        mode = stat.st_mode & 0o777
        loaded = ConfigStore(args.config).load()
        record(
            "config_state",
            owner == args.user and group == args.group and mode == 0o600 and loaded.status in {"ok", "legacy"},
            {"owner": owner, "group": group, "mode": oct(mode), "load_status": loaded.status},
        )
    else:
        record("config_state", False, {"path": str(args.config), "error": "missing"})

    result = {
        "schema_version": 1,
        "stage": "7B",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "platform": platform.platform(),
        "checks": checks,
        "failures": failures,
        "passed": not failures,
    }
    output = REPO / "stage" / "evidence" / "stage-7B-pi.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
