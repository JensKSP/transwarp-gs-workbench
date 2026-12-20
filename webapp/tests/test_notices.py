"""Check license inventory coverage without requiring a Node installation."""

import json
import unittest

from lxml import html

from tools.build_notices import LICENSES, ROOT, WEBAPP

THIRD_PARTY = ROOT / "third-party"


class NoticeTests(unittest.TestCase):
    def test_locked_development_packages_have_license_entries(self):
        packages = json.loads((WEBAPP / "package-lock.json").read_text(encoding="utf-8"))["packages"]
        expected = set()
        for path, package in packages.items():
            if path:
                self.assertTrue(package["dev"], f"Review runtime dependency {path}")
                expected.add(f"{path.split('node_modules/')[-1]}@{package['version']}")
        inventory = (LICENSES / "npm.txt").read_text(encoding="utf-8")
        rows = [line.split(maxsplit=1) for line in inventory.splitlines() if "@" in line]
        self.assertEqual({name for name, license_id in rows if license_id}, expected)

    def test_python_pins_and_credits_are_in_served_notices(self):
        notices = (WEBAPP / "assets/software-licenses.txt").read_text(encoding="utf-8")
        for path in (WEBAPP / "requirements.txt", ROOT / "requirements-build.txt", ROOT / "Makefile"):
            for word in path.read_text(encoding="utf-8").split():
                if "==" in word:
                    self.assertIn(word.replace("==", " "), notices)
        for file in (
            "LICENSE",
            "third-party/kicad-footprints/LICENSE.md",
            "third-party/reactivemicro/PROJECT-LICENSE.md",
            "third-party/licenses/esbuild.txt",
            "third-party/licenses/native.txt",
        ):
            self.assertIn((ROOT / file).read_text(encoding="utf-8").strip(), notices)
        self.assertIn("This software is based in part on the work of the Independent JPEG Group.", notices)
        self.assertIn("The FreeType Project", notices)

    def test_wiki_notices_match_about_dialog(self):
        notices = (ROOT / "THIRD_PARTY_NOTICES.md").read_text(encoding="utf-8")
        quoted = " ".join(line[1:] for line in notices.splitlines() if line.startswith(">"))
        page = html.parse(str(WEBAPP / "index.html"), parser=html.HTMLParser(encoding="utf-8"))
        blocks = page.xpath('//dialog[@id="aboutDialog"]//blockquote')
        self.assertEqual(len(blocks), 2)
        self.assertEqual(quoted.split(), " ".join(block.text_content() for block in blocks).split())
        terms = (THIRD_PARTY / "reactivemicro/LICENSE.md").read_text(encoding="utf-8")
        repeated = " ".join(line[1:] for line in terms.splitlines() if line.startswith(">"))
        self.assertEqual(repeated.split(), quoted.split())

    def test_third_party_files_have_sources_and_terms(self):
        self.assertEqual(
            {path.name for path in THIRD_PARTY.iterdir()},
            {"README.md", "kicad-footprints", "licenses", "reactivemicro"},
        )
        sources = (THIRD_PARTY / "README.md").read_text(encoding="utf-8")
        for path in (THIRD_PARTY / "reactivemicro").glob("*/*"):
            self.assertIn(f"`{path.name}`", sources)
        # The public build tests cover the markings and traces on derived PNGs.
        for photo in (THIRD_PARTY / "reactivemicro/photos").glob("*.jpg"):
            self.assertEqual(photo.read_bytes(), (WEBAPP / "assets/photos" / photo.name).read_bytes())
