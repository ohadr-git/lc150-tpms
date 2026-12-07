#!/usr/bin/env python3
"""Run the test gate for one stage and write machine-readable evidence.

Uses only the Python standard library. Hardware gates are documented separately
and are never marked as passed by this runner.
"""

import argparse
import glob
import json
import platform
import re
import shutil
import subprocess
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
REGISTRY = REPO / "tests" / "stages.json"
BASELINE_INFO = REPO / "tests" / "baseline_info.json"


def load_json(path):
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def iter_repo_files():
    for path in REPO.rglob("*"):
        if not path.is_file():
            continue
        relative = path.relative_to(REPO)
        if ".git" in relative.parts:
            continue
        if relative.parts[:2] == ("stage", "evidence"):
            continue
        yield path


def check_version_manifest():
    path = REPO / "web" / "version.json"
    data = load_json(path)
    baseline = load_json(BASELINE_INFO)
    errors = []
    if data.get("schema_version") != 1:
        errors.append("version.json schema_version must be 1")
    if not isinstance(data.get("version"), str) or not data["version"].strip():
        errors.append("version.json version must be a non-empty string")
    if not isinstance(data.get("build"), int) or isinstance(data.get("build"), bool) or data["build"] < 1:
        errors.append("version.json build must be a positive integer")
    if data.get("source_commit") != baseline["baseline_commit"]:
        errors.append("version.json source_commit does not match the recorded baseline")
    if data.get("channel") != "wip":
        errors.append("version.json channel must be wip")
    return errors


def check_metadata_identity():
    baseline = load_json(BASELINE_INFO)
    errors = []
    if baseline.get("author_name") != "Ohad Rubinstein":
        errors.append("baseline_info author_name is incorrect")
    email = baseline.get("author_email")
    if not isinstance(email, str) or email.count("@") != 1 or email.endswith("@amazon.com"):
        errors.append("baseline_info author_email must be a single non-Amazon address")
    forbidden = ["ohadru" + "@amazon.com", "/Users/" + "ohadru"]
    for path in iter_repo_files():
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        for value in forbidden:
            if value in text:
                errors.append(f"{path.relative_to(REPO)} contains {value}")
    return errors


def check_no_private_key_material():
    errors = []
    for path in iter_repo_files():
        if path.suffix.lower() in {".pem", ".key", ".p12", ".pfx"}:
            errors.append(f"private-key-capable file present: {path.relative_to(REPO)}")
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        if re.search(r"-----BEGIN [A-Z ]*PRIVATE KEY-----", text):
            errors.append(f"private key material present: {path.relative_to(REPO)}")
    return errors


STATIC_CHECKS = {
    "version_manifest": check_version_manifest,
    "metadata_identity": check_metadata_identity,
    "no_private_key_material": check_no_private_key_material,
}


class EvidenceResult(unittest.TextTestResult):
    def __init__(self, stream, descriptions, verbosity):
        super().__init__(stream, descriptions, verbosity)
        self.records = []

    def _record(self, test, outcome, detail=None):
        record = {"id": test.id(), "outcome": outcome}
        if detail:
            record["detail"] = detail
        self.records.append(record)

    def addSuccess(self, test):
        super().addSuccess(test)
        self._record(test, "passed")

    def addFailure(self, test, err):
        super().addFailure(test, err)
        self._record(test, "failed", self._exc_info_to_string(err, test))

    def addError(self, test, err):
        super().addError(test, err)
        self._record(test, "error", self._exc_info_to_string(err, test))

    def addSkip(self, test, reason):
        super().addSkip(test, reason)
        self._record(test, "skipped", reason)


def discover(patterns):
    suite = unittest.TestSuite()
    loader = unittest.defaultTestLoader
    for pattern in patterns:
        matches = sorted(glob.glob(str(REPO / pattern)))
        if not matches:
            raise FileNotFoundError(f"test pattern matched no files: {pattern}")
        start_dir = str(Path(matches[0]).parent)
        file_pattern = Path(pattern).name
        suite.addTests(loader.discover(start_dir, pattern=file_pattern, top_level_dir=str(REPO)))
    return suite


def tool_version(name):
    path = shutil.which(name)
    if not path:
        return None
    try:
        output = subprocess.check_output([path, "--version"], text=True, stderr=subprocess.STDOUT, timeout=10)
        return output.strip().splitlines()[0]
    except (OSError, subprocess.SubprocessError):
        return "present, version unavailable"


# Per-test limit passed to `node --test --test-timeout`, in milliseconds. A test
# whose promise never settles (for example a handshake that never completes)
# then fails on its own instead of holding the whole run until the 300 s
# subprocess limit. The JS tests use fake clocks, so each finishes in well
# under a second; raise this only if a real test needs longer.
NODE_TEST_TIMEOUT_MS = 10000


def run_node_tests(patterns):
    files = []
    for pattern in patterns:
        files.extend(sorted(glob.glob(str(REPO / pattern))))
    if not files:
        return {"returncode": 1, "stdout": "", "stderr": f"no node test files matched: {patterns}", "files": []}
    node = shutil.which("node")
    if not node:
        return {"returncode": 1, "stdout": "", "stderr": "node not found", "files": files}
    result = subprocess.run(
        [node, "--test", f"--test-timeout={NODE_TEST_TIMEOUT_MS}", *files],
        cwd=REPO,
        text=True,
        capture_output=True,
        timeout=300,
        check=False,
    )
    if result.stdout:
        print(result.stdout)
    if result.stderr:
        print(result.stderr, file=sys.stderr)
    return {
        "returncode": result.returncode,
        "stdout": result.stdout,
        "stderr": result.stderr,
        "files": [str(Path(path).relative_to(REPO)) for path in files],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage", required=True, help="Stage identifier from tests/stages.json")
    args = parser.parse_args()

    registry = load_json(REGISTRY)
    stage = registry.get("stages", {}).get(args.stage)
    if stage is None:
        available = ", ".join(sorted(registry.get("stages", {})))
        parser.error(f"unknown stage {args.stage!r}; available: {available}")

    patterns = list(stage.get("baseline_tests", [])) + list(stage.get("contract_tests", []))
    suite = discover(patterns)
    runner = unittest.TextTestRunner(verbosity=2, resultclass=EvidenceResult)
    result = runner.run(suite)

    check_results = {}
    for name in stage.get("static_checks", []):
        check_results[name] = STATIC_CHECKS[name]()

    tool_results = {}
    for name in stage.get("required_tools", []):
        tool_results[name] = tool_version(name)

    tool_errors = [f"required tool missing: {name}" for name, version in tool_results.items() if version is None]
    check_errors = [f"{name}: {error}" for name, errors in check_results.items() for error in errors]
    node_result = run_node_tests(stage["node_tests"]) if stage.get("node_tests") else None
    node_errors = []
    if node_result is not None and node_result["returncode"] != 0:
        node_errors.append(f"node tests failed with exit {node_result['returncode']}")
    passed = (
        result.wasSuccessful()
        and not tool_errors
        and not check_errors
        and not node_errors
    )

    evidence = {
        "schema_version": 1,
        "stage": args.stage,
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "platform": platform.platform(),
        "python": sys.version.split()[0],
        "tools": tool_results,
        "tests": result.records,
        "tests_run": result.testsRun,
        "node_tests": node_result,
        "static_checks": check_results,
        "tool_errors": tool_errors,
        "node_errors": node_errors,
        "passed": passed,
    }
    evidence_dir = REPO / "stage" / "evidence"
    evidence_dir.mkdir(parents=True, exist_ok=True)
    evidence_path = evidence_dir / f"stage-{args.stage}-results.json"
    evidence_path.write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8")

    print(f"\nStage {args.stage}: {'PASS' if passed else 'FAIL'}")
    print(f"Evidence: {evidence_path}")
    for error in tool_errors + check_errors + node_errors:
        print(f"  {error}")
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
