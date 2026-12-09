"""Stage 6B deterministic PWA build and updater integration tests."""

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]


class Stage6BUpdaterTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = Path(tempfile.mkdtemp(prefix="lc150-stage6b-"))
        self.addCleanup(shutil.rmtree, self.temp_dir, True)

    def run_build(self, web_dir, check=False):
        command = [
            sys.executable,
            str(REPO / "scripts" / "build_web.py"),
            "--web-dir",
            str(web_dir),
            "--template",
            str(REPO / "scripts" / "sw.template.js"),
        ]
        if check:
            command.append("--check")
        return subprocess.run(command, cwd=REPO, text=True, capture_output=True, timeout=30, check=False)

    def test_committed_build_outputs_are_current(self):
        result = self.run_build(REPO / "web", check=True)
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)

    def test_build_is_deterministic(self):
        web_dir = self.temp_dir / "web"
        shutil.copytree(REPO / "web", web_dir)
        first = self.run_build(web_dir)
        self.assertEqual(first.returncode, 0, first.stderr or first.stdout)
        sw_first = (web_dir / "sw.js").read_bytes()
        manifest_first = (web_dir / "asset-manifest.json").read_bytes()
        second = self.run_build(web_dir)
        self.assertEqual(second.returncode, 0, second.stderr or second.stdout)
        self.assertEqual((web_dir / "sw.js").read_bytes(), sw_first)
        self.assertEqual((web_dir / "asset-manifest.json").read_bytes(), manifest_first)

    def test_asset_change_changes_worker_and_manifest(self):
        web_dir = self.temp_dir / "web"
        shutil.copytree(REPO / "web", web_dir)
        self.run_build(web_dir)
        before = (web_dir / "sw.js").read_bytes()
        (web_dir / "index.html").write_text(
            (web_dir / "index.html").read_text(encoding="utf-8") + "\n<!-- test change -->\n",
            encoding="utf-8",
        )
        self.run_build(web_dir)
        self.assertNotEqual((web_dir / "sw.js").read_bytes(), before)
        manifest = json.loads((web_dir / "asset-manifest.json").read_text(encoding="utf-8"))
        self.assertNotIn("sw.js", manifest["assets"])
        self.assertNotIn("asset-manifest.json", manifest["assets"])

    def test_service_worker_bypasses_version_metadata(self):
        worker = (REPO / "web" / "sw.js").read_text(encoding="utf-8")
        self.assertIn("version.json", worker)
        self.assertIn("no-store", worker)
        self.assertIn("skipWaiting", worker)

    def test_service_worker_verifies_the_published_build(self):
        worker = (REPO / "web" / "sw.js").read_text(encoding="utf-8")
        version = json.loads((REPO / "web" / "version.json").read_text(encoding="utf-8"))
        self.assertIn(f"const BUILD = {version['build']};", worker)
        self.assertIn(f"const VERSION = {json.dumps(version['version'])};" , worker)
        self.assertIn("build metadata mismatch", worker)
        self.assertIn('{ cache: "reload" }', worker)

    def test_version_is_in_header(self):
        html = (REPO / "web" / "index.html").read_text(encoding="utf-8")
        self.assertIn('id="app-version"', html)
        self.assertIn("version-badge", html)

    def test_app_version_is_generated_from_version_json(self):
        version = json.loads((REPO / "web" / "version.json").read_text(encoding="utf-8"))
        baked = (REPO / "web" / "app-version.js").read_text(encoding="utf-8")
        expected = json.dumps({"version": version["version"], "build": version["build"]}, sort_keys=True)
        self.assertIn(f"export const APP_VERSION = Object.freeze({expected});", baked)

    def test_app_version_follows_a_changed_build(self):
        web_dir = self.temp_dir / "web"
        shutil.copytree(REPO / "web", web_dir)
        version = json.loads((web_dir / "version.json").read_text(encoding="utf-8"))
        version["build"] = 41
        (web_dir / "version.json").write_text(json.dumps(version), encoding="utf-8")
        self.assertEqual(self.run_build(web_dir).returncode, 0)
        self.assertIn('"build": 41', (web_dir / "app-version.js").read_text(encoding="utf-8"))
        self.assertIn("-b41-", (web_dir / "sw.js").read_text(encoding="utf-8"))

    def test_service_worker_caches_the_baked_version(self):
        worker = (REPO / "web" / "sw.js").read_text(encoding="utf-8")
        self.assertIn('"./app-version.js",', worker)

    def test_app_reads_the_running_version_from_the_bundle(self):
        app = (REPO / "web" / "app.js").read_text(encoding="utf-8")
        self.assertIn('import { APP_VERSION } from "./app-version.js";', app)
        self.assertIn("runningVersion: APP_VERSION", app)
        self.assertNotIn("raw.githubusercontent.com", app)
        self.assertNotIn('fetch("version.json"', app)

    def test_updater_has_deadline_and_reload_guard(self):
        updater = (REPO / "web" / "updater.js").read_text(encoding="utf-8")
        self.assertIn("AbortController", updater)
        self.assertIn("tpms_update_attempt", updater)
        self.assertIn("DEFAULT_TIMEOUT_MS = 5000", updater)


if __name__ == "__main__":
    unittest.main()
