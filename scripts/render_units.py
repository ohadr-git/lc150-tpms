#!/usr/bin/env python3
"""Render systemd units for this checkout without touching the system."""

import argparse
import getpass
import grp
import json
import os
import re
import shutil
import sys
from pathlib import Path
from string import Template

WEB_BIND = "127.0.0.1"
WEB_PORT = 8080
NAME_PATTERN = re.compile(r"^[A-Za-z0-9_.-]+$")


def validate_install_dir(value):
    path = Path(value).expanduser()
    if not path.is_absolute():
        raise ValueError("install directory must be absolute")
    if any(character.isspace() for character in str(path)):
        raise ValueError("install directory must not contain whitespace")
    return str(path)


def validate_name(value, label):
    if not NAME_PATTERN.fullmatch(value):
        raise ValueError(f"{label} contains unsupported characters: {value!r}")
    return value


def validate_python(value):
    if not value:
        raise ValueError("python3 was not found")
    path = Path(value)
    if not path.is_absolute() or any(character.isspace() for character in str(path)):
        raise ValueError("python path must be absolute and contain no whitespace")
    return str(path)


def default_group():
    try:
        return grp.getgrgid(os.getgid()).gr_name
    except KeyError:
        return getpass.getuser()


def render(repo, install_dir, output_dir, user, group, python):
    values = {
        "INSTALL_DIR": install_dir,
        "USER": user,
        "GROUP": group,
        "PYTHON": python,
        "WEB_BIND": WEB_BIND,
        "WEB_PORT": str(WEB_PORT),
    }
    output_dir.mkdir(parents=True, exist_ok=True)
    rendered = {}
    for template_path in sorted((repo / "systemd").glob("*.service.in")):
        output_path = output_dir / template_path.name.removesuffix(".in")
        output_path.write_text(
            Template(template_path.read_text(encoding="utf-8")).substitute(values),
            encoding="utf-8",
        )
        rendered[output_path.name] = str(output_path)
    policy_template = repo / "systemd" / "lc150-tpms-dbus.conf.in"
    if policy_template.is_file():
        policy_path = output_dir / "lc150-tpms-dbus.conf"
        policy_path.write_text(
            Template(policy_template.read_text(encoding="utf-8")).substitute(values),
            encoding="utf-8",
        )
        rendered[policy_path.name] = str(policy_path)
    if not rendered:
        raise ValueError("no systemd templates found")
    return rendered


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--install-dir", default=str(Path(__file__).resolve().parents[1]))
    parser.add_argument("--output-dir", required=True)
    parser.add_argument("--user", default=os.environ.get("SUDO_USER") or getpass.getuser())
    parser.add_argument("--group", default=default_group())
    parser.add_argument("--python", default=shutil.which("python3"))
    args = parser.parse_args()

    try:
        install_dir = validate_install_dir(args.install_dir)
        user = validate_name(args.user, "user")
        group = validate_name(args.group, "group")
        python = validate_python(args.python)
        rendered = render(
            Path(__file__).resolve().parents[1],
            install_dir,
            Path(args.output_dir),
            user,
            group,
            python,
        )
    except (OSError, ValueError) as error:
        print(f"render_units: {error}", file=sys.stderr)
        return 2

    print(json.dumps({"install_dir": install_dir, "user": user, "group": group, "units": rendered}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
