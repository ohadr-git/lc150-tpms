import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "daemon"))
import tpms_core

V1_FIXTURE = os.path.join(os.path.dirname(__file__), "fixtures", "config_v1_d494854.json")


class TestConfig(unittest.TestCase):
    def test_corrupt_renamed_and_not_written(self):
        writes = []
        renames = []
        cfg, err = tpms_core.load_config_file(
            "/boot/tpms_config.json",
            exists_fn=lambda p: True,
            read_fn=lambda p: "{corrupt json",
            write_fn=lambda c: writes.append(c),
            rename_corrupt_fn=lambda s, d: renames.append((s, d)),
            utc_stamp="20261127T120000Z",
        )
        self.assertEqual(len(writes), 0)
        self.assertEqual(renames, [("/boot/tpms_config.json", "/boot/tpms_config.json.corrupt-20261127T120000Z")])
        self.assertIsNotNone(err)
        self.assertIn("corrupt-20261127T120000Z", err)
        self.assertEqual(cfg, tpms_core.default_config())

    def test_migration_of_v1_fixture(self):
        with open(V1_FIXTURE, "r", encoding="utf-8") as f:
            raw = json.load(f)
        cfg, _ = tpms_core.migrate_config(raw)
        self.assertEqual(cfg["schema_version"], 2)
        prado = cfg["profiles"]["prado_150"]
        self.assertNotIn("asset", prado)
        self.assertNotIn("wheels", prado)
        self.assertIn("04D3C1", prado["sensors"])
        self.assertNotIn("04d3c1", prado["sensors"])

    def test_default_not_mutated(self):
        c1 = tpms_core.default_config()
        c1["profiles"]["lc150"]["name"] = "Changed"
        c2 = tpms_core.default_config()
        self.assertEqual(c2["profiles"]["lc150"]["name"], "Land Cruiser 150")


if __name__ == "__main__":
    unittest.main()
