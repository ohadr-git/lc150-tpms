#!/usr/bin/env python3
"""Build a WIP web artifact with an explicit build number and commit."""

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

from build_web import OUTPUTS, build


def source_commit(repo):
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "HEAD"],
            cwd=repo,
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--web-dir", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--build", type=int, required=True)
    parser.add_argument("--source-commit", default=None)
    parser.add_argument("--template", type=Path, default=Path(__file__).resolve().parent / "sw.template.js")
    args = parser.parse_args()

    if args.build < 1:
        print("build must be positive", file=sys.stderr)
        return 2
    repo = Path(__file__).resolve().parents[1]
    commit = args.source_commit or source_commit(repo)

    if args.output_dir.exists():
        if any(args.output_dir.iterdir()):
            print("output directory must be empty", file=sys.stderr)
            return 2
    else:
        args.output_dir.mkdir(parents=True)
    for path in args.web_dir.rglob("*"):
        if not path.is_file():
            continue
        relative = path.relative_to(args.web_dir)
        if relative.as_posix() in OUTPUTS:
            continue
        destination = args.output_dir / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, destination)

    version_path = args.output_dir / "version.json"
    version = json.loads(version_path.read_text(encoding="utf-8"))
    version["build"] = args.build
    version["channel"] = "wip"
    version_path.write_text(json.dumps(version, indent=2) + "\n", encoding="utf-8")

    stale = build(args.output_dir, args.template, check=False)
    if stale:
        print(f"build failed: {stale}", file=sys.stderr)
        return 1
    build_info = {
        "schema_version": 1,
        "version": version["version"],
        "build": args.build,
        "channel": "wip",
        "source_commit": commit,
    }
    (args.output_dir / "build-info.json").write_text(
        json.dumps(build_info, indent=2) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(build_info, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
