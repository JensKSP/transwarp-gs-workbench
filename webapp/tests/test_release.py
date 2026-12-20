"""Checks for the version number and for files that must not be published."""

from pathlib import Path
import re
import subprocess
import unittest

from webapp import __version__

ROOT = Path(__file__).resolve().parents[2]


class ReleaseTest(unittest.TestCase):
    def test_changelog_describes_the_current_version(self):
        versions = re.findall(r"^## (\S+)", (ROOT / "CHANGELOG.md").read_text(encoding="utf-8"), re.M)
        self.assertRegex(__version__, r"^\d+\.\d+\.\d+$")
        self.assertEqual(versions[0], __version__)

    def test_repository_holds_no_copies_of_documents_or_firmware(self):
        try:
            names = subprocess.run(
                ["git", "ls-files"], cwd=ROOT, check=True, capture_output=True, text=True
            ).stdout.splitlines()
        except (OSError, subprocess.CalledProcessError) as error:
            self.skipTest(f"Not a Git checkout: {error}")
        self.assertEqual([n for n in names if re.search(r"\.(pdf|bin|rom|jed|abl)$", n, re.I)], [])


if __name__ == "__main__":
    unittest.main()
