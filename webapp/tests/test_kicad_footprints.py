from __future__ import annotations

import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from webapp import app
from tools import fetch_kicad_footprints as fetch
from tools.fetch_kicad_footprints import LICENSE_FILES, REQUIRED_FOOTPRINTS

REPO_ROOT = Path(__file__).resolve().parents[2]


def _populate_checkout(
    checkout: Path, *, skip: set[str] | None = None, license_ok: bool = True
) -> None:
    skip = skip or set()
    for relative_path in REQUIRED_FOOTPRINTS:
        if relative_path in skip:
            continue
        target = checkout / relative_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("(module)", encoding="utf-8")
    if license_ok:
        for name in LICENSE_FILES:
            (checkout / name).write_text("license", encoding="utf-8")


class KicadFootprintFetchListTest(unittest.TestCase):
    def test_fetch_list_matches_preferred_footprints_for_current_components(self) -> None:
        expected: set[str] = set()
        for component in app.component_rows(app.DEFAULT_DB, include_understanding=False):
            primary_candidates = app.kicad_footprint_paths_for_package(component)
            if primary_candidates:
                expected.add(primary_candidates[0])
            solder_candidates = app.kicad_solder_footprint_paths_for_package(component)
            if solder_candidates:
                expected.add(solder_candidates[0])
        configured = set(REQUIRED_FOOTPRINTS)
        missing = sorted(expected - configured)
        extra = sorted(configured - expected)
        self.assertEqual(
            missing,
            [],
            "tools/fetch_kicad_footprints.py REQUIRED_FOOTPRINTS is missing "
            "current component footprints: " + ", ".join(missing),
        )
        self.assertEqual(
            extra,
            [],
            "tools/fetch_kicad_footprints.py REQUIRED_FOOTPRINTS includes "
            "unused current-component footprints: " + ", ".join(extra),
        )


class FetchFootprintLogicTest(unittest.TestCase):
    def test_missing_footprints_flags_absent_license(self) -> None:
        with TemporaryDirectory() as tmp:
            missing = fetch.missing_footprints(Path(tmp))
            self.assertIn("LICENSE.md", missing)
            # missing_libraries is a backward-compatible alias.
            self.assertEqual(fetch.missing_libraries(Path(tmp)), missing)

    def test_require_git_raises_without_git(self) -> None:
        with mock.patch.object(fetch.shutil, "which", return_value=None):
            with self.assertRaises(fetch.FetchError):
                fetch.require_git()

    def test_run_git_success_and_failure(self) -> None:
        with mock.patch.object(fetch.subprocess, "run") as run:
            fetch.run_git(["status"])
            run.assert_called_once()
        with mock.patch.object(
            fetch.subprocess,
            "run",
            side_effect=subprocess.CalledProcessError(2, ["git"], stderr="boom"),
        ):
            with self.assertRaisesRegex(fetch.FetchError, "boom"):
                fetch.run_git(["status"])

    def _fake_temporary_directory(self, real_tmp: str):
        ctx = mock.MagicMock()
        ctx.__enter__.return_value = real_tmp
        ctx.__exit__.return_value = False
        return ctx

    def test_fetch_skips_when_already_present(self) -> None:
        with TemporaryDirectory() as dest_dir:
            dest = Path(dest_dir)
            _populate_checkout(dest)
            with mock.patch.object(fetch, "require_git") as require_git:
                result = fetch.fetch(dest, "repo", "ref", force=False)
            require_git.assert_not_called()
            self.assertEqual(result, dest.resolve())

    def test_fetch_copies_required_files(self) -> None:
        with TemporaryDirectory() as dest_dir, TemporaryDirectory() as work:
            checkout = Path(work) / "kicad-footprints"

            def fake_run_git(args, cwd=None):
                if args and args[0] == "clone":
                    _populate_checkout(checkout)

            with mock.patch.object(fetch, "require_git"), mock.patch.object(
                fetch, "run_git", side_effect=fake_run_git
            ), mock.patch.object(
                fetch.tempfile,
                "TemporaryDirectory",
                return_value=self._fake_temporary_directory(work),
            ):
                dest = fetch.fetch(Path(dest_dir), "repo", "ref", force=True)
            self.assertTrue((dest / "LICENSE.md").is_file())
            self.assertTrue((dest / REQUIRED_FOOTPRINTS[0]).is_file())

    def test_fetch_fails_when_upstream_missing_footprint(self) -> None:
        with TemporaryDirectory() as dest_dir, TemporaryDirectory() as work:
            checkout = Path(work) / "kicad-footprints"

            def fake_run_git(args, cwd=None):
                if args and args[0] == "clone":
                    _populate_checkout(checkout, skip={REQUIRED_FOOTPRINTS[0]})

            with mock.patch.object(fetch, "require_git"), mock.patch.object(
                fetch, "run_git", side_effect=fake_run_git
            ), mock.patch.object(
                fetch.tempfile,
                "TemporaryDirectory",
                return_value=self._fake_temporary_directory(work),
            ):
                with self.assertRaisesRegex(fetch.FetchError, "did not provide"):
                    fetch.fetch(Path(dest_dir), "repo", "ref", force=True)

    def test_fetch_fails_without_license(self) -> None:
        with TemporaryDirectory() as dest_dir, TemporaryDirectory() as work:
            checkout = Path(work) / "kicad-footprints"

            def fake_run_git(args, cwd=None):
                if args and args[0] == "clone":
                    _populate_checkout(checkout, license_ok=False)

            with mock.patch.object(fetch, "require_git"), mock.patch.object(
                fetch, "run_git", side_effect=fake_run_git
            ), mock.patch.object(
                fetch.tempfile,
                "TemporaryDirectory",
                return_value=self._fake_temporary_directory(work),
            ):
                with self.assertRaisesRegex(fetch.FetchError, "LICENSE.md"):
                    fetch.fetch(Path(dest_dir), "repo", "ref", force=True)

    def test_main_print_dest_and_error_paths(self) -> None:
        with TemporaryDirectory() as tmp:
            self.assertEqual(fetch.main(["--print-dest", "--dest", tmp]), 0)
            with mock.patch.object(
                fetch, "fetch", side_effect=fetch.FetchError("nope")
            ):
                self.assertEqual(fetch.main(["--dest", tmp]), 1)
            with mock.patch.object(fetch, "fetch", return_value=Path(tmp)):
                self.assertEqual(fetch.main(["--dest", tmp]), 0)


class ThirdPartyNoticesTest(unittest.TestCase):
    def test_served_notices_match_canonical(self) -> None:
        canonical = REPO_ROOT / "THIRD_PARTY_NOTICES.md"
        served = REPO_ROOT / "webapp" / "assets" / "THIRD_PARTY_NOTICES.md"
        self.assertTrue(canonical.is_file(), "THIRD_PARTY_NOTICES.md missing at repo root")
        self.assertTrue(served.is_file(), "served copy under webapp/assets is missing")
        self.assertEqual(
            canonical.read_text(encoding="utf-8"),
            served.read_text(encoding="utf-8"),
            "webapp/assets/THIRD_PARTY_NOTICES.md is out of sync with the repo-root copy",
        )

    def test_notices_record_the_kicad_redistribution_license(self) -> None:
        text = (REPO_ROOT / "THIRD_PARTY_NOTICES.md").read_text(encoding="utf-8")
        self.assertIn("CC-BY-SA 4.0", text)
        self.assertIn("kicad", text.lower())

    def test_fetch_bundles_a_license_document(self) -> None:
        self.assertIn("LICENSE.md", LICENSE_FILES)


if __name__ == "__main__":
    unittest.main()
