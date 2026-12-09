"""Stage 7A WIP CI and build pipeline tests."""

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]


class Stage7ACiTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = Path(tempfile.mkdtemp(prefix="lc150-stage7a-"))
        self.addCleanup(shutil.rmtree, self.temp_dir, True)

    def test_wip_workflow_runs_gate_without_deploy(self):
        workflow = (REPO / ".github" / "workflows" / "wip-tests.yml").read_text(encoding="utf-8")
        self.assertIn("pull_request", workflow)
        self.assertIn("python3 tests/run_stage.py --stage 7A", workflow)
        self.assertIn("permissions:\n  contents: read", workflow)
        self.assertNotIn("deploy-pages", workflow)

    def test_pages_workflow_requires_main_and_tests(self):
        workflow = (REPO / ".github" / "workflows" / "deploy-pages.yml").read_text(encoding="utf-8")
        # Push deploys only main; a manual run may deploy a branch the
        # github-pages environment allows. Every job carries the same guard.
        guard = "if: github.ref == 'refs/heads/main' || github.event_name == 'workflow_dispatch'"
        self.assertEqual(workflow.count(guard), 3)
        self.assertEqual(workflow.count("if: "), 3)
        self.assertIn('push:\n    branches: ["main"]', workflow)
        self.assertIn("workflow_dispatch:", workflow)
        self.assertIn("needs: test", workflow)
        self.assertIn("needs: build", workflow)
        self.assertIn("stage_wip_build.py", workflow)
        self.assertIn("check_web_artifact.py", workflow)
        self.assertIn("pages: write", workflow)
        self.assertIn("id-token: write", workflow)

    def stage_build(self, output_dir, build_number=42):
        return subprocess.run(
            [
                sys.executable,
                str(REPO / "scripts" / "stage_wip_build.py"),
                "--web-dir",
                str(REPO / "web"),
                "--output-dir",
                str(output_dir),
                "--build",
                str(build_number),
                "--source-commit",
                "abc123",
            ],
            cwd=REPO,
            text=True,
            capture_output=True,
            timeout=60,
            check=False,
        )

    def test_wip_build_is_versioned_and_deterministic(self):
        first_dir = self.temp_dir / "first"
        second_dir = self.temp_dir / "second"
        first = self.stage_build(first_dir)
        second = self.stage_build(second_dir)
        self.assertEqual(first.returncode, 0, first.stderr or first.stdout)
        self.assertEqual(second.returncode, 0, second.stderr or second.stdout)
        version = json.loads((first_dir / "version.json").read_text(encoding="utf-8"))
        self.assertEqual(version["build"], 42)
        self.assertEqual(version["channel"], "wip")
        self.assertIn("-b42-", (first_dir / "sw.js").read_text(encoding="utf-8"))
        info = json.loads((first_dir / "build-info.json").read_text(encoding="utf-8"))
        self.assertEqual(info["source_commit"], "abc123")
        manifest = json.loads((first_dir / "asset-manifest.json").read_text(encoding="utf-8"))
        self.assertNotIn("build-info.json", manifest["assets"])
        for name in ("version.json", "sw.js", "asset-manifest.json", "build-info.json"):
            self.assertEqual((first_dir / name).read_bytes(), (second_dir / name).read_bytes())

    def test_wip_build_bakes_the_stamped_build_into_the_running_code(self):
        # The updater compares the published version.json with app-version.js
        # in the cached code, so a stamped artifact must agree in all three places.
        output = self.temp_dir / "stamped"
        result = self.stage_build(output, build_number=57)
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
        version = json.loads((output / "version.json").read_text(encoding="utf-8"))
        baked = (output / "app-version.js").read_text(encoding="utf-8")
        expected = json.dumps({"version": version["version"], "build": 57}, sort_keys=True)
        self.assertIn(f"export const APP_VERSION = Object.freeze({expected});", baked)
        worker = (output / "sw.js").read_text(encoding="utf-8")
        self.assertIn("-b57-", worker)
        self.assertIn('"./app-version.js",', worker)
        self.assertIn("const BUILD = 57;", worker)
        self.assertIn(f"const VERSION = {json.dumps(version['version'])};", worker)
        self.assertIn("build metadata mismatch", worker)
        self.assertIn('cache: "no-store"', worker)
        self.assertIn('{ cache: "reload" }', worker)
        committed = (REPO / "web" / "app-version.js").read_text(encoding="utf-8")
        self.assertNotEqual(committed, baked)

    def test_wip_builds_carry_their_own_build_number(self):
        first_dir = self.temp_dir / "build-57"
        second_dir = self.temp_dir / "build-58"
        first = self.stage_build(first_dir, build_number=57)
        second = self.stage_build(second_dir, build_number=58)
        self.assertEqual(first.returncode, 0, first.stderr or first.stdout)
        self.assertEqual(second.returncode, 0, second.stderr or second.stdout)
        first_worker = (first_dir / "sw.js").read_text(encoding="utf-8")
        second_worker = (second_dir / "sw.js").read_text(encoding="utf-8")
        self.assertIn("const BUILD = 57;", first_worker)
        self.assertIn("const BUILD = 58;", second_worker)
        self.assertNotIn("const BUILD = 58;", first_worker)
        self.assertNotIn("const BUILD = 57;", second_worker)
        first_manifest = json.loads((first_dir / "asset-manifest.json").read_text(encoding="utf-8"))
        second_manifest = json.loads((second_dir / "asset-manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(first_manifest["build"], 57)
        self.assertEqual(second_manifest["build"], 58)

    def test_wip_build_refuses_nonempty_output(self):
        output = self.temp_dir / "out"
        output.mkdir()
        marker = output / "keep.txt"
        marker.write_text("keep", encoding="utf-8")
        result = self.stage_build(output)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(marker.read_text(encoding="utf-8"), "keep")


if __name__ == "__main__":
    unittest.main()
