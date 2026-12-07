"""The local bundle must identify its baseline and WIP channel."""

import json
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]


class VersionManifestTests(unittest.TestCase):
    def test_manifest(self):
        with (REPO / "web" / "version.json").open(encoding="utf-8") as handle:
            version = json.load(handle)
        with (REPO / "tests" / "baseline_info.json").open(encoding="utf-8") as handle:
            baseline = json.load(handle)
        self.assertEqual(version["schema_version"], 1)
        self.assertEqual(version["version"], "v1.1-offline")
        self.assertEqual(version["build"], 1)
        self.assertEqual(version["channel"], "wip")
        self.assertEqual(version["source_commit"], baseline["baseline_commit"])
        email = baseline["author_email"]
        self.assertIsInstance(email, str)
        self.assertEqual(email.count("@"), 1)
        self.assertFalse(email.endswith("@amazon.com"))


if __name__ == "__main__":
    unittest.main()
