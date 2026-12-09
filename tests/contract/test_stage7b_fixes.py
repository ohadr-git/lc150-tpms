"""Stage 7B H3 conversion, M14 deploy ordering and M15 initialization tests."""

import copy
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from daemon.tpms_config import (
    MAX_PROFILES,
    MAX_PROFILE_NAME_CHARS,
    ConfigStore,
    default_config,
)

REPO = Path(__file__).resolve().parents[2]
FIXTURE = REPO / "tests" / "fixtures" / "legacy_d87e3df_config.json"


def run_python(script, *args):
    return subprocess.run(
        [sys.executable, str(REPO / script), *map(str, args)],
        cwd=REPO,
        text=True,
        capture_output=True,
        timeout=30,
        check=False,
    )


def run_conversion(script, source, target):
    if script == "scripts/convert_config.py":
        return run_python(script, source, "--write-to", target)
    return run_python(script, "--legacy", source, "--target", target)


class Stage7BH3ConversionTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = Path(tempfile.mkdtemp(prefix="lc150-stage7b-h3-"))
        self.addCleanup(shutil.rmtree, self.temp_dir, True)

    def source_copy(self, name="source.json"):
        source = self.temp_dir / name
        shutil.copy(FIXTURE, source)
        return source

    def test_historical_fixture_is_repaired_by_both_conversion_paths(self):
        raw = json.loads(FIXTURE.read_text(encoding="utf-8"))
        for script in ("scripts/convert_config.py", "scripts/migrate_config.py"):
            with self.subTest(script=script):
                source = self.source_copy(f"{Path(script).stem}-source.json")
                target = self.temp_dir / f"{Path(script).stem}-target.json"
                before = source.read_bytes()
                result = run_conversion(script, source, target)
                self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
                self.assertEqual(source.read_bytes(), before)
                payload = json.loads(result.stdout)
                self.assertIn("repairs", payload)
                self.assertTrue(
                    any(change.get("field") == "offroad_enabled" for change in payload["repairs"])
                )
                for profile in raw["profiles"].values():
                    for sensor_id in profile.get("sensors", {}):
                        self.assertNotIn(sensor_id, result.stdout)
                        self.assertNotIn(sensor_id.upper(), result.stdout)
                loaded = ConfigStore(target).load()
                self.assertEqual(loaded.status, "ok", loaded.message)
                self.assertFalse(
                    loaded.config["profiles"]["prado_150"]["thresholds"]["offroad_enabled"]
                )

    def test_both_conversion_paths_apply_the_name_cap(self):
        for script in ("scripts/convert_config.py", "scripts/migrate_config.py"):
            with self.subTest(script=script):
                config = default_config()
                config["profiles"]["prado_150"]["name"] = "N" * (MAX_PROFILE_NAME_CHARS + 1)
                source = self.temp_dir / f"{Path(script).stem}-name.json"
                target = self.temp_dir / f"{Path(script).stem}-name-target.json"
                source.write_text(json.dumps(config), encoding="utf-8")
                result = run_conversion(script, source, target)
                self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
                payload = json.loads(result.stdout)
                self.assertTrue(
                    any(
                        change.get("field") == "name"
                        and change.get("from_length") == MAX_PROFILE_NAME_CHARS + 1
                        for change in payload["repairs"]
                    )
                )
                loaded = ConfigStore(target).load()
                self.assertEqual(loaded.status, "ok", loaded.message)
                self.assertEqual(
                    len(loaded.config["profiles"]["prado_150"]["name"]),
                    MAX_PROFILE_NAME_CHARS,
                )

    def test_repair_helper_refuses_more_than_the_final_profile_cap(self):
        from daemon.tpms_config import ConfigError
        from daemon.tpms_config_repair import repair_legacy

        base = default_config()["profiles"]["prado_150"]
        profiles = {}
        for index in range(MAX_PROFILES + 1):
            profile = copy.deepcopy(base)
            profile["name"] = f"Profile {index}"
            profiles[f"p{index}"] = profile
        raw = {
            "schema_version": 3,
            "active_profile": "p0",
            "profiles": profiles,
        }
        with self.assertRaises(ConfigError) as caught:
            repair_legacy(
                json.dumps(raw).encode("utf-8"),
                max_profiles=MAX_PROFILES,
                max_name_chars=MAX_PROFILE_NAME_CHARS,
            )
        self.assertIn(f"at most {MAX_PROFILES}", str(caught.exception))
        self.assertIn("p0", str(caught.exception))

    def test_migration_dry_run_repairs_without_writing(self):
        source = self.source_copy("dry-run-source.json")
        target = self.temp_dir / "dry-run-target.json"
        result = run_python(
            "scripts/migrate_config.py",
            "--legacy",
            source,
            "--target",
            target,
            "--dry-run",
        )
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
        self.assertIn("repairs", json.loads(result.stdout))
        self.assertFalse(target.exists())


class Stage7BMigrationInitializationTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = Path(tempfile.mkdtemp(prefix="lc150-stage7b-init-"))
        self.addCleanup(shutil.rmtree, self.temp_dir, True)
        self.missing = self.temp_dir / "missing-legacy.json"

    def run_migration(self, target, *extra):
        return run_python(
            "scripts/migrate_config.py",
            "--legacy",
            self.missing,
            "--target",
            target,
            *extra,
        )

    def test_missing_legacy_requires_explicit_initialization(self):
        for extra in ((), ("--dry-run",)):
            with self.subTest(extra=extra):
                target = self.temp_dir / f"target-{len(extra)}.json"
                result = self.run_migration(target, *extra)
                self.assertEqual(result.returncode, 1)
                self.assertEqual(json.loads(result.stdout)["status"], "legacy_missing")
                self.assertFalse(target.exists())

    def test_initialize_defaults_flag_allows_dry_run_and_real_initialization(self):
        dry_target = self.temp_dir / "dry-target.json"
        dry = self.run_migration(dry_target, "--dry-run", "--initialize-defaults")
        self.assertEqual(dry.returncode, 0, dry.stderr or dry.stdout)
        self.assertEqual(json.loads(dry.stdout)["status"], "would_initialize")
        self.assertFalse(dry_target.exists())

        target = self.temp_dir / "target.json"
        result = self.run_migration(target, "--initialize-defaults")
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
        self.assertEqual(json.loads(result.stdout)["status"], "initialized")
        self.assertEqual(ConfigStore(target).load().status, "ok")

    def test_existing_valid_target_does_not_need_the_flag(self):
        target = self.temp_dir / "existing.json"
        ConfigStore(target).save(default_config())
        before = target.read_bytes()
        result = self.run_migration(target)
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
        self.assertEqual(json.loads(result.stdout)["status"], "target_exists")
        self.assertEqual(target.read_bytes(), before)


class Stage7BDeployOrderingTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = Path(tempfile.mkdtemp(prefix="lc150-stage7b-deploy-"))
        self.addCleanup(shutil.rmtree, self.temp_dir, True)
        self.bin_dir = self.temp_dir / "bin"
        self.bin_dir.mkdir()
        self.write_fake(
            "python3",
            """#!/bin/sh
echo "python3 $*" >> "$CALL_LOG"
if [ -n "${FAIL_PATTERN:-}" ]; then
  case "$*" in *"$FAIL_PATTERN"*) exit 1 ;; esac
fi
exit 0
""",
        )
        self.write_fake(
            "sudo",
            """#!/bin/sh
echo "sudo $*" >> "$CALL_LOG"
if [ -n "${FAIL_PATTERN:-}" ]; then
  case "$*" in *"$FAIL_PATTERN"*) exit 1 ;; esac
fi
if [ -n "${FAIL_ACTUAL:-}" ]; then
  case "$*" in
    *"$FAIL_ACTUAL"*)
      case "$*" in *--dry-run*) ;; *) exit 1 ;; esac
      ;;
  esac
fi
exit 0
""",
        )
        self.write_fake(
            "getent",
            """#!/bin/sh
echo "getent $*" >> "$CALL_LOG"
if [ "${1:-}" = "group" ] && [ "${2:-}" = "bluetooth" ]; then
  exit "${FAIL_BLUETOOTH:-0}"
fi
exit 1
""",
        )
        self.write_fake(
            "id",
            """#!/bin/sh
echo "id $*" >> "$CALL_LOG"
exit 1
""",
        )
        self.write_fake(
            "systemctl",
            """#!/bin/sh
echo "systemctl $*" >> "$CALL_LOG"
exit 0
""",
        )

    def write_fake(self, name, content):
        path = self.bin_dir / name
        path.write_text(content, encoding="utf-8")
        path.chmod(0o755)

    def run_deploy(self, log, **overrides):
        env = os.environ.copy()
        env["PATH"] = f"{self.bin_dir}:{env['PATH']}"
        env["CALL_LOG"] = str(log)
        env.pop("FAIL_PATTERN", None)
        env.pop("FAIL_ACTUAL", None)
        env.pop("FAIL_BLUETOOTH", None)
        env.update({key: str(value) for key, value in overrides.items()})
        return subprocess.run(
            [
                "/bin/bash",
                str(REPO / "scripts" / "deploy.sh"),
                "--user",
                "testuser",
                "--group",
                "testgroup",
                "--output-dir",
                str(self.temp_dir / "units"),
            ],
            cwd=REPO,
            env=env,
            text=True,
            capture_output=True,
            timeout=30,
            check=False,
        )

    def log_lines(self, log):
        return log.read_text(encoding="utf-8").splitlines()

    def test_successful_deploy_prepares_everything_before_stopping_daemon(self):
        log = self.temp_dir / "success.log"
        result = self.run_deploy(log)
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
        lines = self.log_lines(log)
        stops = [index for index, line in enumerate(lines) if "systemctl stop lc150-tpms.service" in line]
        self.assertEqual(len(stops), 1, lines)
        stop = stops[0]
        markers = (
            "render_units.py",
            "migrate_legacy_web.py",
            "migrate_config.py",
            "groupadd --system",
            "useradd --system",
            "usermod -a -G bluetooth",
            "test -r",
            "install -d",
            "chown testuser:testgroup",
            "chmod 0600",
            "lc150-tpms-dbus.conf",
            "systemctl daemon-reload",
            "systemctl enable lc150-tpms.service",
        )
        for marker in markers:
            with self.subTest(marker=marker):
                matches = [index for index, line in enumerate(lines) if marker in line]
                self.assertTrue(matches, lines)
                self.assertTrue(all(index < stop for index in matches), (marker, lines))

    def test_preflight_failures_do_not_stop_the_daemon(self):
        for marker in ("render_units.py", "migrate_legacy_web.py", "migrate_config.py"):
            with self.subTest(marker=marker):
                log = self.temp_dir / f"preflight-{marker}.log"
                result = self.run_deploy(log, FAIL_PATTERN=marker)
                self.assertNotEqual(result.returncode, 0)
                self.assertNotIn("systemctl stop lc150-tpms.service", log.read_text(encoding="utf-8"))

    def test_each_preparation_failure_leaves_the_daemon_running(self):
        cases = (
            ("groupadd", {"FAIL_PATTERN": "groupadd"}),
            ("useradd", {"FAIL_PATTERN": "useradd"}),
            ("usermod", {"FAIL_PATTERN": "usermod"}),
            ("read-check", {"FAIL_PATTERN": "test -r"}),
            ("state-dirs", {"FAIL_PATTERN": "install -d"}),
            ("legacy-web-migration", {"FAIL_ACTUAL": "migrate_legacy_web.py"}),
            ("config-migration", {"FAIL_ACTUAL": "migrate_config.py"}),
            ("chown", {"FAIL_PATTERN": "chown"}),
            ("chmod", {"FAIL_PATTERN": "chmod"}),
            ("unit-install", {"FAIL_PATTERN": "install -m 0644"}),
            ("daemon-reload", {"FAIL_PATTERN": "systemctl daemon-reload"}),
            ("enable", {"FAIL_PATTERN": "systemctl enable lc150-tpms.service"}),
            ("bluetooth-group", {"FAIL_BLUETOOTH": 1}),
        )
        for name, overrides in cases:
            with self.subTest(step=name):
                log = self.temp_dir / f"{name}.log"
                result = self.run_deploy(log, **overrides)
                self.assertNotEqual(result.returncode, 0)
                self.assertNotIn("systemctl stop lc150-tpms.service", log.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
