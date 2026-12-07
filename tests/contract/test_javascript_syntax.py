"""Syntax-check inline JavaScript without emulating a browser."""

import glob
import shutil
import subprocess
import tempfile
import unittest
from html.parser import HTMLParser
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]


class ScriptCollector(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=False)
        self.in_script = False
        self.external = []
        self.scripts = []
        self._current = []

    def handle_starttag(self, tag, attrs):
        if tag.lower() != "script":
            return
        attributes = dict(attrs)
        if attributes.get("src"):
            self.external.append(attributes["src"])
            return
        self.in_script = True
        self._current = []

    def handle_endtag(self, tag):
        if tag.lower() == "script" and self.in_script:
            self.scripts.append("".join(self._current))
            self.in_script = False
            self._current = []

    def handle_data(self, data):
        if self.in_script:
            self._current.append(data)


class JavaScriptSyntaxTests(unittest.TestCase):
    def assert_scripts_parse(self, path):
        node = shutil.which("node")
        self.assertIsNotNone(node, "node is required for JavaScript syntax checks")
        collector = ScriptCollector()
        collector.feed(path.read_text(encoding="utf-8"))
        self.assertTrue(collector.scripts, f"no inline scripts found in {path}")
        self.assertFalse(collector.external, f"external scripts are not allowed in {path}")
        with tempfile.TemporaryDirectory(prefix="lc150-js-") as temp_dir:
            for index, script in enumerate(collector.scripts):
                script_path = Path(temp_dir) / f"{path.stem}-{index}.mjs"
                script_path.write_text(script, encoding="utf-8")
                result = subprocess.run(
                    [node, "--check", str(script_path)],
                    text=True,
                    capture_output=True,
                    timeout=20,
                    check=False,
                )
                self.assertEqual(result.returncode, 0, result.stderr or result.stdout)

    def test_inline_scripts_parse(self):
        self.assert_scripts_parse(REPO / "web" / "index.html")

    def test_bench_scripts_parse(self):
        pages = sorted(glob.glob(str(REPO / "web" / "bench" / "*.html")))
        self.assertTrue(pages, "no bench pages found")
        for page in pages:
            self.assert_scripts_parse(Path(page))


if __name__ == "__main__":
    unittest.main()
