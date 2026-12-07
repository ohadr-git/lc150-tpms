#!/usr/bin/env python3
"""Verify Stage 1 on the target Pi. Run from the repository root."""

import argparse
import json
import platform
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]


def run(command, timeout=30):
    result = subprocess.run(command, text=True, capture_output=True, timeout=timeout, check=False)
    return {
        "command": command,
        "returncode": result.returncode,
        "stdout": result.stdout.strip(),
        "stderr": result.stderr.strip(),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--expect-local-web", action="store_true")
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
        active = run(["systemctl", "is-active", "lc150-tpms.service"])
        record("daemon_active", active["returncode"] == 0 and active["stdout"] == "active", active)
        web_enabled = run(["systemctl", "is-enabled", "lc150-web.service"])
        record(
            "web_disabled_by_default",
            args.expect_local_web or web_enabled["stdout"] == "disabled",
            web_enabled,
        )
        web_active = run(["systemctl", "is-active", "lc150-web.service"])
        if args.expect_local_web:
            record("local_web_active", web_active["returncode"] == 0, web_active)
        else:
            record("local_web_inactive", web_active["stdout"] != "active", web_active)

    if shutil.which("systemd-analyze"):
        verified = run([
            "systemd-analyze",
            "verify",
            "/etc/systemd/system/lc150-tpms.service",
            "/etc/systemd/system/lc150-web.service",
        ])
        record("systemd_analyze_verify", verified["returncode"] == 0, verified)
    else:
        record("systemd_analyze_verify", False, "systemd-analyze not found")

    if shutil.which("ss"):
        listeners = run(["ss", "-ltn"])
        exposed = [
            line for line in listeners["stdout"].splitlines()
            if ":8080" in line and "127.0.0.1:8080" not in line
        ]
        record("no_lan_web_listener", not exposed, {"listeners": listeners["stdout"], "exposed": exposed})
    else:
        record("no_lan_web_listener", False, "ss not found")

    web_dir = REPO / "web"
    tls_files = sorted(str(path.name) for path in web_dir.glob("*.pem"))
    record("no_tls_material_in_web", not tls_files, {"files": tls_files})

    if args.expect_local_web:
        try:
            with urllib.request.urlopen("http://127.0.0.1:8080/", timeout=5) as response:
                record("loopback_web_http", response.status == 200, {"status": response.status})
        except (OSError, urllib.error.URLError) as error:
            record("loopback_web_http", False, str(error))

    evidence = {
        "schema_version": 1,
        "stage": "1",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "platform": platform.platform(),
        "checks": checks,
        "passed": not failures,
        "failures": failures,
    }
    output = REPO / "stage" / "evidence" / "stage-1-pi.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(evidence, indent=2))
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
