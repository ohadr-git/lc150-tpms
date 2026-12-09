"""Stage 1 deployment and exposure contract tests."""

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]


class Stage1DeploymentTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = Path(tempfile.mkdtemp(prefix="lc150-stage1-"))
        self.addCleanup(shutil.rmtree, self.temp_dir, True)

    def run_python(self, script, *args, expected=0):
        result = subprocess.run(
            [sys.executable, str(REPO / script), *map(str, args)],
            cwd=REPO,
            text=True,
            capture_output=True,
            timeout=30,
            check=False,
        )
        self.assertEqual(result.returncode, expected, result.stderr or result.stdout)
        return result

    def render_units(self, install_dir, output_dir):
        return self.run_python(
            "scripts/render_units.py",
            "--install-dir",
            install_dir,
            "--output-dir",
            output_dir,
            "--user",
            "testuser",
            "--group",
            "testgroup",
            "--python",
            "/usr/bin/python3",
        )

    def test_rendered_units_are_loopback_and_unprivileged_web(self):
        install_dir = self.temp_dir / "opt" / "lc150-tpms"
        output_dir = self.temp_dir / "units"
        self.render_units(install_dir, output_dir)
        web = (output_dir / "lc150-web.service").read_text(encoding="utf-8")
        daemon = (output_dir / "lc150-tpms.service").read_text(encoding="utf-8")
        self.assertIn("--bind 127.0.0.1", web)
        self.assertIn("User=testuser", web)
        self.assertIn("Group=testgroup", web)
        self.assertNotIn("0.0.0.0", web)
        self.assertNotIn("User=root", web)
        self.assertNotIn("key.pem", web)
        self.assertIn(f"WorkingDirectory={install_dir}", daemon)
        self.assertIn("User=testuser", daemon)
        self.assertIn("Group=testgroup", daemon)
        self.assertIn("NoNewPrivileges=true", daemon)
        self.assertIn("Environment=TPMS_CONFIG_FILE=/var/lib/lc150-tpms/tpms_config.json", daemon)
        self.assertNotIn("User=root", daemon)

    def test_render_is_idempotent(self):
        install_dir = self.temp_dir / "opt" / "lc150-tpms"
        output_dir = self.temp_dir / "units"
        self.render_units(install_dir, output_dir)
        first = {path.name: path.read_text(encoding="utf-8") for path in output_dir.iterdir()}
        self.render_units(install_dir, output_dir)
        second = {path.name: path.read_text(encoding="utf-8") for path in output_dir.iterdir()}
        self.assertEqual(first, second)

    def test_render_rejects_whitespace_install_dir(self):
        self.run_python(
            "scripts/render_units.py",
            "--install-dir",
            self.temp_dir / "with space",
            "--output-dir",
            self.temp_dir / "units",
            "--user",
            "testuser",
            "--group",
            "testgroup",
            "--python",
            "/usr/bin/python3",
            expected=2,
        )

    def test_deploy_dry_run_renders_without_system_changes(self):
        install_dir = self.temp_dir / "install"
        install_dir.mkdir()
        output_dir = self.temp_dir / "dry-run-units"
        result = subprocess.run(
            [
                "bash",
                str(REPO / "scripts" / "deploy.sh"),
                "--dry-run",
                "--initialize-defaults",
                "--output-dir",
                str(output_dir),
                "--install-dir",
                str(install_dir),
                "--user",
                "testuser",
                "--group",
                "testgroup",
            ],
            cwd=REPO,
            text=True,
            capture_output=True,
            timeout=30,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
        self.assertIn("No system changes were made", result.stdout)
        self.assertTrue((output_dir / "lc150-tpms.service").is_file())
        self.assertTrue((output_dir / "lc150-web.service").is_file())

    def test_tls_migration_preserves_files_outside_web(self):
        install_dir = self.temp_dir / "install"
        web_dir = install_dir / "web"
        web_dir.mkdir(parents=True)
        (web_dir / "key.pem").write_text("test key", encoding="utf-8")
        (web_dir / "cert.pem").write_text("test cert", encoding="utf-8")
        (web_dir / "index.html").write_text("ok", encoding="utf-8")
        backup_root = self.temp_dir / "backup"
        result = self.run_python(
            "scripts/migrate_legacy_web.py",
            "--install-dir",
            install_dir,
            "--backup-root",
            backup_root,
        )
        payload = json.loads(result.stdout)
        backup_dir = Path(payload["backup_dir"])
        self.assertFalse((web_dir / "key.pem").exists())
        self.assertFalse((web_dir / "cert.pem").exists())
        self.assertTrue((web_dir / "index.html").exists())
        self.assertTrue((backup_dir / "key.pem").exists())
        self.assertTrue((backup_dir / "cert.pem").exists())
        self.assertTrue((backup_dir / "manifest.json").is_file())

    def test_tls_migration_dry_run_does_not_move(self):
        install_dir = self.temp_dir / "install"
        web_dir = install_dir / "web"
        web_dir.mkdir(parents=True)
        (web_dir / "key.pem").write_text("test key", encoding="utf-8")
        self.run_python(
            "scripts/migrate_legacy_web.py",
            "--install-dir",
            install_dir,
            "--backup-root",
            self.temp_dir / "backup",
            "--dry-run",
        )
        self.assertTrue((web_dir / "key.pem").exists())

    def test_web_artifact_checker_rejects_private_material(self):
        web_dir = self.temp_dir / "web"
        web_dir.mkdir()
        (web_dir / "index.html").write_text("ok", encoding="utf-8")
        self.run_python("scripts/check_web_artifact.py", "--web-dir", web_dir)
        (web_dir / "key.pem").write_text("not a real key", encoding="utf-8")
        self.run_python("scripts/check_web_artifact.py", "--web-dir", web_dir, expected=1)

    def test_scripts_parse(self):
        subprocess.run(["bash", "-n", str(REPO / "scripts" / "deploy.sh")], check=True, timeout=20)
        for script in ("render_units.py", "migrate_legacy_web.py", "check_web_artifact.py"):
            path = REPO / "scripts" / script
            compile(path.read_text(encoding="utf-8"), str(path), "exec")

    def test_legacy_units_are_removed(self):
        self.assertFalse((REPO / "systemd" / "lc150-tpms.service").exists())
        self.assertFalse((REPO / "systemd" / "lc150-web.service").exists())
        self.assertTrue((REPO / "systemd" / "lc150-tpms.service.in").is_file())
        self.assertTrue((REPO / "systemd" / "lc150-web.service.in").is_file())


if __name__ == "__main__":
    unittest.main()
