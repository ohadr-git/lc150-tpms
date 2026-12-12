"""Stage 7B service identity, D-Bus policy and config migration tests."""

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

from daemon.tpms_config import ConfigStore, default_config

REPO = Path(__file__).resolve().parents[2]


class Stage7BServiceTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = Path(tempfile.mkdtemp(prefix="lc150-stage7b-"))
        self.addCleanup(shutil.rmtree, self.temp_dir, True)

    def run_python(self, script, *args):
        return subprocess.run(
            [sys.executable, str(REPO / script), *map(str, args)],
            cwd=REPO,
            text=True,
            capture_output=True,
            timeout=30,
            check=False,
        )

    def render(self):
        output = self.temp_dir / "units"
        result = self.run_python(
            "scripts/render_units.py",
            "--install-dir",
            self.temp_dir / "opt" / "lc150-tpms",
            "--output-dir",
            output,
            "--user",
            "testuser",
            "--group",
            "testgroup",
            "--python",
            "/usr/bin/python3",
        )
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
        return output

    def test_units_use_dedicated_service_identity(self):
        output = self.render()
        daemon = (output / "lc150-tpms.service").read_text(encoding="utf-8")
        web = (output / "lc150-web.service").read_text(encoding="utf-8")
        for content in (daemon, web):
            self.assertIn("User=testuser", content)
            self.assertIn("Group=testgroup", content)
            self.assertNotIn("User=root", content)
        self.assertIn("SupplementaryGroups=bluetooth plugdev", daemon)
        self.assertIn("StateDirectory=lc150-tpms", daemon)
        self.assertIn("RuntimeDirectory=lc150-tpms", daemon)
        self.assertIn("Environment=TPMS_CONFIG_FILE=/var/lib/lc150-tpms/tpms_config.json", daemon)
        self.assertIn("NoNewPrivileges=true", daemon)
        self.assertIn("ProtectSystem=strict", daemon)
        self.assertIn("RestrictAddressFamilies=AF_UNIX AF_BLUETOOTH AF_NETLINK AF_INET", daemon)
        self.assertIn("CapabilityBoundingSet=\n", daemon)
        self.assertIn("AmbientCapabilities=\n", daemon)

    def test_dbus_policy_is_scoped_to_bluez_and_service_user(self):
        output = self.render()
        policy = (output / "lc150-tpms-dbus.conf").read_text(encoding="utf-8")
        root = ET.fromstring(policy)
        policy_node = root.find("policy")
        self.assertIsNotNone(policy_node)
        self.assertEqual(policy_node.attrib["user"], "testuser")
        destinations = [node.attrib.get("send_destination") for node in policy_node.findall("allow")]
        self.assertEqual(set(filter(None, destinations)), {"org.bluez"})
        self.assertNotIn('user="root"', policy)
        self.assertNotIn("own=", policy)

    def test_config_migration_preserves_legacy(self):
        legacy = self.temp_dir / "legacy.json"
        config = default_config()
        config["profiles"]["prado_150"]["sensors"] = {"04d3c1": "FL"}
        legacy.write_text(json.dumps(config), encoding="utf-8")
        before = legacy.read_bytes()
        target = self.temp_dir / "target" / "tpms_config.json"
        result = self.run_python(
            "scripts/migrate_config.py",
            "--legacy",
            legacy,
            "--target",
            target,
        )
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
        self.assertEqual(legacy.read_bytes(), before)
        loaded = ConfigStore(target).load()
        self.assertEqual(loaded.status, "ok")
        self.assertIn("04D3C1", loaded.config["profiles"]["prado_150"]["sensors"])

    def test_config_migration_does_not_overwrite_valid_target(self):
        target = self.temp_dir / "tpms_config.json"
        ConfigStore(target).save(default_config())
        before = target.read_bytes()
        legacy = self.temp_dir / "legacy.json"
        legacy.write_text(json.dumps(default_config()), encoding="utf-8")
        result = self.run_python(
            "scripts/migrate_config.py",
            "--legacy",
            legacy,
            "--target",
            target,
        )
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
        self.assertEqual(target.read_bytes(), before)

    def test_invalid_legacy_fails_without_target(self):
        legacy = self.temp_dir / "legacy.json"
        legacy.write_text("{bad", encoding="utf-8")
        target = self.temp_dir / "target" / "tpms_config.json"
        result = self.run_python(
            "scripts/migrate_config.py",
            "--legacy",
            legacy,
            "--target",
            target,
        )
        self.assertEqual(result.returncode, 1)
        self.assertFalse(target.exists())

    def test_migration_dry_run_writes_nothing(self):
        legacy = self.temp_dir / "legacy.json"
        legacy.write_text(json.dumps(default_config()), encoding="utf-8")
        target = self.temp_dir / "target" / "tpms_config.json"
        result = self.run_python(
            "scripts/migrate_config.py",
            "--legacy",
            legacy,
            "--target",
            target,
            "--dry-run",
        )
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
        self.assertFalse(target.exists())

    def test_deploy_has_service_migration(self):
        deploy = (REPO / "scripts" / "deploy.sh").read_text(encoding="utf-8")
        self.assertIn("groupadd --system", deploy)
        self.assertIn("useradd --system", deploy)
        self.assertIn("migrate_config.py", deploy)
        self.assertIn("lc150-tpms-dbus.conf", deploy)
        self.assertIn('sudo -u "$RUN_USER" test -r', deploy)
        self.assertIn('chown "$RUN_USER:$RUN_GROUP" "$CONFIG_TARGET"', deploy)
        self.assertIn("chmod 0600", deploy)


if __name__ == "__main__":
    unittest.main()


class Stage7BLiveSdrMigrationTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = Path(tempfile.mkdtemp(prefix="lc150-7b-v2-"))
        self.addCleanup(shutil.rmtree, self.temp_dir, True)

    def test_live_sdr_v2_boot_config_is_imported_as_v3(self):
        from tests.contract.test_stage4_config_v3 import LIVE_SDR_V2
        legacy = self.temp_dir / "boot.json"
        legacy.write_text(json.dumps(LIVE_SDR_V2), encoding="utf-8")
        before = legacy.read_bytes()
        target = self.temp_dir / "state" / "tpms_config.json"
        result = subprocess.run(
            [sys.executable, str(REPO / "scripts" / "migrate_config.py"), "--legacy", str(legacy), "--target", str(target)],
            cwd=REPO, text=True, capture_output=True, timeout=30, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
        self.assertEqual(legacy.read_bytes(), before)
        loaded = ConfigStore(target).load()
        self.assertEqual(loaded.status, "ok")
        self.assertEqual(loaded.config["schema_version"], 3)
        self.assertEqual(loaded.config["profiles"]["lc150"]["asset"], "lc150_2015")
