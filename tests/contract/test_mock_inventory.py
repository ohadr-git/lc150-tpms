"""docs/MOCK_INVENTORY.md and MOCK-SDR markers in code must match exactly."""

import re
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SCAN_DIRS = ("daemon", "web", "scripts")
SCAN_SUFFIXES = {".py", ".js", ".html"}
SKIP_FILES = {"sw.js", "asset-manifest.json"}
MARKER = re.compile(r"MOCK-SDR:([a-z0-9][a-z0-9-]*)")
ROW = re.compile(r"^\|\s*`([a-z0-9][a-z0-9-]*)`\s*\|\s*`([^`]+)`.*\|\s*(remove-before-live|keep-dev)\s*\|\s*$")


def code_markers():
    found = {}
    for directory in SCAN_DIRS:
        for path in sorted((REPO / directory).rglob("*")):
            if not path.is_file() or path.suffix not in SCAN_SUFFIXES or path.name in SKIP_FILES:
                continue
            for marker in MARKER.findall(path.read_text(encoding="utf-8")):
                found.setdefault(marker, []).append(path.relative_to(REPO).as_posix())
    return found


def inventory_rows():
    rows = {}
    text = (REPO / "docs" / "MOCK_INVENTORY.md").read_text(encoding="utf-8")
    for line in text.splitlines():
        match = ROW.match(line)
        if match:
            rows[match.group(1)] = {"file": match.group(2), "action": match.group(3)}
    return rows


class MockInventoryTests(unittest.TestCase):
    def test_inventory_has_entries(self):
        self.assertTrue(inventory_rows())

    def test_every_marker_is_listed(self):
        missing = sorted(set(code_markers()) - set(inventory_rows()))
        self.assertEqual(missing, [], f"markers missing from docs/MOCK_INVENTORY.md: {missing}")

    def test_every_listed_entry_has_a_marker(self):
        stale = sorted(set(inventory_rows()) - set(code_markers()))
        self.assertEqual(stale, [], f"inventory entries without a code marker: {stale}")

    def test_markers_are_unique_and_in_the_listed_file(self):
        rows = inventory_rows()
        for marker, files in code_markers().items():
            self.assertEqual(len(files), 1, f"{marker} appears in {files}")
            self.assertEqual(files[0], rows[marker]["file"], marker)


if __name__ == "__main__":
    unittest.main()
