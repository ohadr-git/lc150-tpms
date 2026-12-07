#!/usr/bin/env python3
"""Package one committed stage and verify the zip in a fresh directory."""

import argparse
import hashlib
import io
import json
import shutil
import subprocess
import sys
import tarfile
import tempfile
import zipfile
from pathlib import Path


def run(command, cwd, **kwargs):
    return subprocess.run(command, cwd=cwd, check=True, text=True, **kwargs)


def git(repo, *args):
    return subprocess.check_output(["git", *args], cwd=repo, text=True).strip()


def sha256_file(path):
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def repo_file_hashes(repo_dir):
    hashes = {}
    for path in sorted(repo_dir.rglob("*")):
        if not path.is_file():
            continue
        relative = path.relative_to(repo_dir)
        if "__pycache__" in relative.parts or path.suffix == ".pyc":
            continue
        if relative.as_posix() in {"stage/manifest.json", "stage/patch.diff"}:
            continue
        if relative.parts[:2] == ("stage", "evidence"):
            continue
        hashes[relative.as_posix()] = sha256_file(path)
    return hashes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage", required=True)
    parser.add_argument("--repo", required=True, type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument("--verify-dir", required=True, type=Path)
    args = parser.parse_args()

    repo = args.repo.resolve()
    output_dir = args.output_dir.resolve()
    verify_dir = args.verify_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    verify_dir.mkdir(parents=True, exist_ok=True)

    if git(repo, "status", "--porcelain"):
        raise SystemExit("working tree is not clean; commit the stage before packaging")

    registry = json.loads((repo / "tests" / "stages.json").read_text(encoding="utf-8"))
    stage = registry["stages"][args.stage]
    baseline = json.loads((repo / "tests" / "baseline_info.json").read_text(encoding="utf-8"))
    version = json.loads((repo / "web" / "version.json").read_text(encoding="utf-8"))

    head = git(repo, "rev-parse", "HEAD")
    parent = git(repo, "rev-parse", "HEAD^")
    author_name = git(repo, "log", "-1", "--format=%an")
    author_email = git(repo, "log", "-1", "--format=%ae")
    if author_email != baseline["author_email"]:
        raise SystemExit(f"commit author {author_email} does not match {baseline['author_email']}")

    patch = subprocess.check_output(
        ["git", "diff", "--binary", f"{parent}..{head}"],
        cwd=repo,
    )

    staging = Path(tempfile.mkdtemp(prefix=f"lc150-package-{args.stage}-", dir=verify_dir))
    repo_out = staging / "repo"
    repo_out.mkdir()
    archive = subprocess.check_output(["git", "archive", "--format=tar", "HEAD"], cwd=repo)
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:") as tar:
        tar.extractall(repo_out)

    shutil.copytree(repo_out / "tests", staging / "tests")
    shutil.copytree(repo_out / "stage", staging / "stage")

    manifest = {
        "schema_version": 1,
        "stage": args.stage,
        "name": stage["name"],
        "work_status": baseline["work_status"],
        "baseline_commit": baseline["baseline_commit"],
        "source_commit": head,
        "parent_commit": parent,
        "author_name": author_name,
        "author_email": author_email,
        "version": version["version"],
        "build": version["build"],
        "channel": version["channel"],
        "files": repo_file_hashes(repo_out),
    }
    manifest_text = json.dumps(manifest, indent=2) + "\n"
    (repo_out / "stage" / "manifest.json").write_text(manifest_text, encoding="utf-8")
    (staging / "stage" / "manifest.json").write_text(manifest_text, encoding="utf-8")
    (repo_out / "stage" / "patch.diff").write_bytes(patch)
    (staging / "stage" / "patch.diff").write_bytes(patch)

    evidence_source = repo / "stage" / "evidence"
    if evidence_source.is_dir():
        for destination in (repo_out / "stage" / "evidence", staging / "stage" / "evidence"):
            shutil.copytree(evidence_source, destination, dirs_exist_ok=True)

    suffix = "00-baseline" if args.stage == "0" else args.stage
    zip_path = output_dir / f"lc150-tpms-stage-{suffix}.zip"
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as bundle:
        for path in sorted(staging.rglob("*")):
            if path.is_file():
                bundle.write(path, path.relative_to(staging).as_posix())
    with zipfile.ZipFile(zip_path) as bundle:
        bad_member = bundle.testzip()
        if bad_member:
            raise SystemExit(f"corrupt zip member: {bad_member}")

    digest = sha256_file(zip_path)
    sums_path = output_dir / "SHA256SUMS"
    lines = []
    if sums_path.exists():
        lines = [line for line in sums_path.read_text(encoding="utf-8").splitlines() if not line.endswith(f"  {zip_path.name}")]
    lines.append(f"{digest}  {zip_path.name}")
    sums_path.write_text("\n".join(sorted(lines)) + "\n", encoding="utf-8")

    verify_target = Path(tempfile.mkdtemp(prefix=f"lc150-verify-{args.stage}-", dir=verify_dir))
    with zipfile.ZipFile(zip_path) as bundle:
        bundle.extractall(verify_target)
    result = subprocess.run(
        [sys.executable, "tests/run_stage.py", "--stage", args.stage],
        cwd=verify_target / "repo",
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise SystemExit(f"fresh-extraction verification failed for {zip_path}")

    print(json.dumps({
        "stage": args.stage,
        "zip": str(zip_path),
        "sha256": digest,
        "source_commit": head,
        "verified_at": str(verify_target),
    }, indent=2))


if __name__ == "__main__":
    main()
