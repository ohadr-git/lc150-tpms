"""Stage 5 web client integration checks that run on the Python side."""

import copy
import glob
import unittest
from pathlib import Path
from unittest import mock

from tests.daemon_loader import load_daemon

REPO = Path(__file__).resolve().parents[2]


class Stage5WebTests(unittest.TestCase):
    def test_hello_command(self):
        daemon = load_daemon()
        daemon.config_data = copy.deepcopy(daemon.DEFAULT_CONFIG)
        daemon.receiver_source = "none"
        daemon.config_status = "ok"
        daemon.config_revision = 0
        with mock.patch.object(daemon, "broadcast_telemetry"):
            response = daemon.execute_command("hello", {}, "hello-1")
        self.assertTrue(response["ok"])
        self.assertEqual(response["result"], {
            "protocol": daemon.PROTOCOL_VERSION,
            "source": "none",
            "telemetry_interval_ms": int(daemon.TELEMETRY_INTERVAL_SEC * 1000),
        })

    def test_node_tests_are_present(self):
        self.assertTrue(glob.glob(str(REPO / "tests" / "js" / "*.test.js")))

    def test_web_bench_page_exists(self):
        self.assertTrue((REPO / "web" / "bench" / "stage5.html").is_file())

    def test_package_is_esm(self):
        import json
        package = json.loads((REPO / "package.json").read_text(encoding="utf-8"))
        self.assertEqual(package["type"], "module")
        self.assertIn("test", package["scripts"])


if __name__ == "__main__":
    unittest.main()
