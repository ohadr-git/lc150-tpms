"""Every committed script with a #! line must be committed as executable."""

import subprocess
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]


def committed_modes():
    try:
        output = subprocess.check_output(
            ["git", "ls-files", "-s"], cwd=REPO, text=True, stderr=subprocess.DEVNULL
        )
    except (OSError, subprocess.SubprocessError):
        return None
    modes = {}
    for line in output.splitlines():
        meta, path = line.split("\t", 1)
        modes[path] = meta.split()[0]
    return modes or None


class ScriptModeTests(unittest.TestCase):
    def test_shebang_scripts_are_executable(self):
        modes = committed_modes()
        if modes is None:
            self.skipTest("git metadata unavailable; mode is checked in the repository gate")
        wrong = []
        for path, mode in sorted(modes.items()):
            file_path = REPO / path
            if not file_path.is_file():
                continue
            with file_path.open("rb") as handle:
                if handle.read(2) != b"#!":
                    continue
            if mode != "100755":
                wrong.append(f"{path} ({mode})")
        self.assertEqual(wrong, [], f"scripts not committed as executable: {wrong}")


if __name__ == "__main__":
    unittest.main()
