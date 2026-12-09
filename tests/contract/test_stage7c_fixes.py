"""Stage 7C content comparison, live-test isolation and handoff contracts."""

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from daemon.tpms_config import ConfigStore, default_config

REPO = Path(__file__).resolve().parents[2]
FIXTURE = REPO / "tests" / "fixtures" / "legacy_d87e3df_config.json"
BENCH_CONFIG = REPO / "tests" / "fixtures" / "bench_live_config.json"


def run_python(script, *args):
    return subprocess.run(
        [sys.executable, str(REPO / script), *map(str, args)],
        cwd=REPO,
        text=True,
        capture_output=True,
        timeout=30,
        check=False,
    )


class Stage7CContentComparisonTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = Path(tempfile.mkdtemp(prefix="lc150-stage7c-compare-"))
        self.addCleanup(shutil.rmtree, self.temp_dir, True)

    def migrated_copy(self, name):
        target = self.temp_dir / name
        result = run_python(
            "scripts/convert_config.py",
            FIXTURE,
            "--write-to",
            target,
        )
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
        return target

    def test_compare_to_matches_a_repaired_migration(self):
        target = self.migrated_copy("migrated.json")
        result = run_python(
            "scripts/convert_config.py",
            FIXTURE,
            "--compare-to",
            target,
        )
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["comparison"]["status"], "match")
        self.assertEqual(
            payload["comparison"]["source_sha256"],
            payload["comparison"]["target_sha256"],
        )

    def test_compare_to_rejects_sample_defaults_for_real_profiles(self):
        target = self.temp_dir / "sample.json"
        ConfigStore(target).save(default_config())
        result = run_python(
            "scripts/convert_config.py",
            FIXTURE,
            "--compare-to",
            target,
        )
        self.assertEqual(result.returncode, 1)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["comparison"]["status"], "different")
        self.assertNotEqual(
            payload["comparison"]["source_sha256"],
            payload["comparison"]["target_sha256"],
        )

    def test_comparison_output_does_not_expose_sensor_ids_or_thresholds(self):
        target = self.migrated_copy("private.json")
        raw = json.loads(FIXTURE.read_text(encoding="utf-8"))
        result = run_python(
            "scripts/convert_config.py",
            FIXTURE,
            "--compare-to",
            target,
        )
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
        for profile in raw["profiles"].values():
            for sensor_id in profile.get("sensors", {}):
                self.assertNotIn(sensor_id, result.stdout)
                self.assertNotIn(sensor_id.upper(), result.stdout)
        self.assertNotIn("35.0", result.stdout)
        self.assertNotIn("highway_low_psi", result.stdout)


class Stage7CBenchConfigTests(unittest.TestCase):
    def test_bench_config_is_strict_valid_and_covers_layouts(self):
        result = ConfigStore(BENCH_CONFIG).load()
        self.assertEqual(result.status, "ok", result.message)
        self.assertTrue(
            all(profile["name"].startswith("BENCH ") for profile in result.config["profiles"].values())
        )
        self.assertEqual(
            {profile["layout"] for profile in result.config["profiles"].values()},
            {"5W", "4W", "2W_MOTO", "2W_TRAILER"},
        )


class Stage7CLiveDocumentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.live = (REPO / "MAIN_LIVE_TEST.md").read_text(encoding="utf-8")
        cls.handoff = (REPO / "SDR_INTEGRATION_HANDOFF.md").read_text(encoding="utf-8")
        cls.protocol = (REPO / "docs" / "PROTOCOL.md").read_text(encoding="utf-8")
        cls.index = (REPO / "web" / "index.html").read_text(encoding="utf-8")

    def test_replay_uses_an_isolated_config(self):
        lines = [line for line in self.live.splitlines() if "tests/hardware/stage4_verify.py" in line]
        self.assertTrue(lines)
        for line in lines:
            self.assertNotIn("--config", line)
        self.assertIn("fresh temporary default config", self.live)

    def test_profile_backup_is_compared_by_content(self):
        self.assertIn("--compare-to /var/lib/lc150-tpms/tpms_config.json", self.live)
        self.assertNotIn("same profile count", self.live)

    def test_owner_config_is_backed_up_replaced_and_restored_by_hash(self):
        markers = (
            "live-test/owner_config.json",
            "live-test/owner.sha256",
            "bench_live_config.json",
            "sha256sum -c live-test/owner.sha256",
        )
        positions = []
        for marker in markers:
            self.assertIn(marker, self.live)
            positions.append(self.live.index(marker))
        self.assertEqual(positions, sorted(positions))
        self.assertIn("must be a `BENCH` profile", self.live)

    def test_pairability_is_checked_after_restart(self):
        self.assertIn("bluetoothctl show | grep Pairable", self.live)
        self.assertIn("Pairable: no", self.live)

    def test_sdr_handoff_has_battery_and_health_contract(self):
        self.assertIn("BATTERY_STATES", self.handoff)
        self.assertIn('`"OK"` or `"LOW"`', self.handoff)
        self.assertIn("escaping `run()`", self.handoff)
        self.assertIn("successful simulated emit", self.handoff)

    def test_reserved_thresholds_are_marked_in_protocol_and_ui(self):
        for field in ("offroad_enter_psi", "offroad_exit_psi", "trail_max_delta"):
            self.assertIn(field, self.protocol)
        self.assertIn("Reserved in this version", self.index)
        self.assertIn("stored but not used", self.index)


if __name__ == "__main__":
    unittest.main()
