import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "daemon"))
import tpms_core

EXAMPLE_PATH = os.path.join(os.path.dirname(__file__), "..", "config", "tpms_config.example.json")


class TestConfigExample(unittest.TestCase):
    def test_example_equals_default(self):
        with open(EXAMPLE_PATH, "r", encoding="utf-8") as f:
            example = json.load(f)
        self.assertEqual(example, tpms_core.default_config())


if __name__ == "__main__":
    unittest.main()
