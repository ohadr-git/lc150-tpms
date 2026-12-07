"""Syntax-check inline JavaScript without emulating a browser."""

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
    def test_inline_scripts_parse(self):
        node = shutil.which("node")
        self.assertIsNotNone(node, "node is required for JavaScript syntax checks")
        html = (REPO / "web" / "index.html").read_text(encoding="utf-8")
        collector = ScriptCollector()
        collector.feed(html)
        self.assertTrue(collector.scripts, "no inline scripts found")
        self.assertFalse(collector.external, "external scripts are not part of the baseline contract")
        with tempfile.TemporaryDirectory(prefix="lc150-js-") as temp_dir:
            for index, script in enumerate(collector.scripts):
                path = Path(temp_dir) / f"inline-{index}.js"
                path.write_text(script, encoding="utf-8")
                result = subprocess.run(
                    [node, "--check", str(path)],
                    text=True,
                    capture_output=True,
                    timeout=20,
                    check=False,
                )
                self.assertEqual(result.returncode, 0, result.stderr or result.stdout)


if __name__ == "__main__":
    unittest.main()
