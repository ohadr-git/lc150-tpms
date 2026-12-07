"""Stage 7C handoff and repository hygiene checks."""

import json
import re
import subprocess
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SKIP_DIRS = {".git", "__pycache__"}
MAC_PATTERN = re.compile(r"\b(?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}\b")
FORBIDDEN = ["ohadru" + "@amazon.com", "/Users/" + "ohadru"]
HARDCODED_INSTALL = "/home/" + "pi/lc150"
CODE_SUFFIXES = {".in", ".service", ".sh", ".py", ".js", ".json", ".yml"}


def repo_text_files():
    for path in REPO.rglob("*"):
        relative = path.relative_to(REPO)
        if not path.is_file() or SKIP_DIRS.intersection(relative.parts):
            continue
        if relative.parts[:2] == ("stage", "evidence"):
            continue
        try:
            yield relative, path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue


class Stage7CHandoffTests(unittest.TestCase):
    def test_handoff_documents_exist(self):
        for name in ("MAIN_LIVE_TEST.md", "SDR_INTEGRATION_HANDOFF.md", "docs/PROTOCOL.md", "docs/SECURITY.md"):
            self.assertTrue((REPO / name).is_file(), name)

    def test_handoff_states_limitations(self):
        text = (REPO / "SDR_INTEGRATION_HANDOFF.md").read_text(encoding="utf-8")
        self.assertIn("No RF receiver exists", text)
        self.assertIn("does not authenticate a nearby active attacker", text)
        self.assertIn('source = "live"', text)

    def test_no_forbidden_identifiers(self):
        for relative, text in repo_text_files():
            for value in FORBIDDEN:
                self.assertNotIn(value, text, f"{relative} contains {value}")

    def test_no_hardcoded_install_path_in_code(self):
        for relative, text in repo_text_files():
            if relative.suffix in CODE_SUFFIXES and relative.name != "test_stage7c_handoff.py":
                self.assertNotIn(HARDCODED_INSTALL, text, str(relative))

    def test_no_mac_addresses(self):
        for relative, text in repo_text_files():
            self.assertIsNone(MAC_PATTERN.search(text), f"{relative} contains a MAC-like address")

    def test_no_wildcard_web_bind(self):
        for relative, text in repo_text_files():
            if relative.suffix in {".in", ".service", ".sh", ".py"} and "tests" not in relative.parts:
                self.assertNotIn("0.0.0.0", text, str(relative))

    def test_commit_authors(self):
        # The expected author and the baseline come from baseline_info.json,
        # the single place they are recorded.
        baseline = json.loads((REPO / "tests" / "baseline_info.json").read_text(encoding="utf-8"))
        try:
            emails = subprocess.check_output(
                ["git", "log", "--format=%ae", f"{baseline['baseline_commit']}..HEAD"],
                cwd=REPO,
                text=True,
                stderr=subprocess.DEVNULL,
            ).split()
        except (OSError, subprocess.SubprocessError):
            self.skipTest("git history unavailable in this extraction")
        self.assertTrue(emails, "no staged commits found after the baseline")
        for email in emails:
            self.assertEqual(email, baseline["author_email"])


if __name__ == "__main__":
    unittest.main()
