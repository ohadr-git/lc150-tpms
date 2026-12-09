"""Rules and tables the web UI and the daemon must share, checked on both sides.

The web UI keeps its own copy of the layout table and of the threshold rules,
because it runs in the browser. These tests run the real daemon code and the
real web code (through tests/js/ui-contract-check.mjs) on the same input, so a
change on one side that the other side does not follow fails here.
"""

import copy
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from daemon import tpms_config, tpms_state
from tests.daemon_loader import load_daemon

REPO = Path(__file__).resolve().parents[2]
BRIDGE = REPO / "tests" / "js" / "ui-contract-check.mjs"
CASES = REPO / "tests" / "fixtures" / "threshold_cases.json"


def run_bridge(*args):
    node = shutil.which("node")
    if node is None:
        raise AssertionError("node is required for the web/daemon parity tests")
    result = subprocess.run(
        [node, str(BRIDGE), *map(str, args)],
        cwd=REPO, text=True, capture_output=True, timeout=60, check=False,
    )
    if result.returncode != 0:
        raise AssertionError(f"ui contract bridge failed: {result.stderr.strip()}")
    return json.loads(result.stdout)


class WebDaemonParityTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = Path(tempfile.mkdtemp(prefix="lc150-parity-"))
        self.addCleanup(shutil.rmtree, self.temp_dir, True)

    def write_input(self, value):
        path = self.temp_dir / "input.json"
        path.write_text(json.dumps(value), encoding="utf-8")
        return path

    def test_threshold_cases_through_the_daemon_validator(self):
        fixture = json.loads(CASES.read_text(encoding="utf-8"))
        for case in fixture["cases"]:
            thresholds = {**fixture["base"], **case["set"]}
            for key in case.get("remove", []):
                thresholds.pop(key, None)
            config = tpms_config.default_config()
            config["profiles"][config["active_profile"]]["thresholds"] = thresholds
            with self.subTest(case=case["name"]):
                try:
                    tpms_config.validate_config(config)
                    valid = True
                except tpms_config.ConfigError:
                    valid = False
                self.assertEqual(valid, case["valid"])

    def test_layout_tables_match(self):
        web = run_bridge("layouts")
        self.assertEqual(set(web), set(tpms_config.LAYOUT_WHEELS))
        for layout, wheels in tpms_config.LAYOUT_WHEELS.items():
            with self.subTest(layout=layout):
                self.assertEqual(set(web[layout]["wheels"]), wheels)
                self.assertEqual(len(web[layout]["wheels"]), len(wheels))

    def test_every_new_profile_the_ui_creates_passes_the_daemon(self):
        name = "N" * tpms_config.MAX_PROFILE_NAME_CHARS
        requests = [
            {"id": f"new_{layout.lower()}_{index}", "name": name, "layout": layout, "target": target}
            for layout in tpms_config.LAYOUT_WHEELS
            for index, target in enumerate([0.1, 1, 15, 35, 50])
        ]
        created = run_bridge("new-profiles", self.write_input(requests))
        for profile in created:
            config = tpms_config.default_config()
            profile_id = profile.pop("id")
            config["profiles"][profile_id] = profile
            with self.subTest(profile=profile_id):
                tpms_config.validate_config(config)

    def test_profile_screens_read_the_daemon_profile_commands(self):
        daemon = load_daemon()
        daemon.config_data = copy.deepcopy(daemon.DEFAULT_CONFIG)
        daemon.config_status = "ok"
        daemon.config_revision = 0
        active = daemon.config_data["active_profile"]
        with mock.patch.object(daemon, "broadcast_telemetry"):
            listed = daemon.execute_command("profile.list", {}, "list-1")
            fetched = daemon.execute_command("profile.get", {"id": active}, "get-1")
        self.assertTrue(listed["ok"] and fetched["ok"])
        profile = fetched["result"]["profile"]
        shown = run_bridge("hub", self.write_input({"list": listed["result"], "profile": profile}))

        self.assertEqual([row["id"] for row in shown["rows"]], list(daemon.config_data["profiles"]))
        self.assertEqual([row["id"] for row in shown["rows"] if row["active"]], [active])
        stored = daemon.config_data["profiles"][active]
        expected = {wheel: None for wheel in stored["wheels"]}
        expected.update({wheel: sensor for sensor, wheel in stored["sensors"].items()})
        self.assertEqual({row["wheel"]: row["sensorId"] for row in shown["sensors"]}, expected)
        thresholds = stored["thresholds"]
        self.assertEqual(shown["form"], {
            "target": thresholds["target_psi"],
            "check": thresholds["highway_check_psi"],
            "low": thresholds["highway_low_psi"],
            "offroad": thresholds["offroad_target_psi"],
            "floor": thresholds["trail_min_safe_psi"],
        })
        self.assertEqual(shown["thresholdErrors"], [])


    def test_config_banner_shows_load_fault_and_save_outcome(self):
        shown = run_bridge("status", self.write_input({"status": "corrupt", "saveStatus": "save_failed"}))
        self.assertIn("SAVED CONFIG IS DAMAGED", shown["banner"])
        self.assertIn("LAST CHANGE WAS NOT SAVED", shown["banner"])
        self.assertLess(
            shown["banner"].index("SAVED CONFIG IS DAMAGED"),
            shown["banner"].index("LAST CHANGE WAS NOT SAVED"),
        )
        clean = run_bridge("status", self.write_input({"status": "ok", "saveStatus": "ok"}))
        self.assertIsNone(clean["banner"])

    def test_battery_labels_cover_the_daemon_enum(self):
        values = ["OK", "LOW", None, "flat", 0.3333333333333333]
        shown = run_bridge("battery", self.write_input(values))
        self.assertEqual(shown, ["OK", "LOW", "—", "—", "—"])
        self.assertEqual(tpms_state.BATTERY_STATES, frozenset({"OK", "LOW"}))


if __name__ == "__main__":
    unittest.main()
