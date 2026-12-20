#!/usr/bin/env python3
"""Fetch the KiCad footprint files the workbench renders from.

The footprint API in ``webapp/app.py`` reads upstream KiCad ``.kicad_mod`` files
(PLCC-44, DIP-*, SOIC-*, headers, passives, ...). The repository includes the
required subset. Use this optional helper to restore it or to compare an
upstream release in a separate directory with ``--dest``.

A destination that already contains every required footprint is left
untouched unless ``--force`` is given. Anything that goes wrong (missing ``git``,
no network, an incomplete checkout) fails loud with an actionable message.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


DEFAULT_REPO = os.environ.get(
    "KICAD_FOOTPRINT_REPO", "https://gitlab.com/kicad/libraries/kicad-footprints.git"
)
DEFAULT_REF = os.environ.get("KICAD_FOOTPRINT_REF", "8.0.8")
PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DEST = Path(
    os.environ.get("KICAD_FOOTPRINT_DIR", str(PROJECT_ROOT / "third-party/kicad-footprints"))
)

# License/attribution files that MUST ship next to the redistributed footprint
# subset. The KiCad libraries are CC-BY-SA 4.0; the design-use exception does
# not apply when redistributing the library files themselves, so the license
# document has to travel with them.
LICENSE_FILES = ("LICENSE.md", "README.md")

# Keep in sync with the preferred KiCad footprints used by the current workbench
# component database. ``webapp/tests/test_kicad_footprints.py`` guards against
# drift.
REQUIRED_FOOTPRINTS = (
    "Capacitor_THT.pretty/CP_Radial_D5.0mm_P2.50mm.kicad_mod",
    "Capacitor_THT.pretty/C_Axial_L5.1mm_D3.1mm_P7.50mm_Horizontal.kicad_mod",
    "Capacitor_THT.pretty/C_Disc_D5.0mm_W2.5mm_P5.00mm.kicad_mod",
    "Connector_PinHeader_2.54mm.pretty/PinHeader_1x10_P2.54mm_Vertical.kicad_mod",
    "Connector_PinHeader_2.54mm.pretty/PinHeader_2x10_P2.54mm_Vertical.kicad_mod",
    "Connector_PinHeader_2.54mm.pretty/PinHeader_2x20_P2.54mm_Vertical.kicad_mod",
    "Connector_PinSocket_2.54mm.pretty/PinSocket_2x10_P2.54mm_Vertical.kicad_mod",
    "LED_THT.pretty/LED_D3.0mm_Horizontal_O3.81mm_Z2.0mm.kicad_mod",
    "Oscillator.pretty/Oscillator_DIP-8.kicad_mod",
    "Package_DIP.pretty/DIP-20_W7.62mm_Socket.kicad_mod",
    "Package_DIP.pretty/DIP-24_W7.62mm_Socket.kicad_mod",
    "Package_DIP.pretty/DIP-28_W15.24mm.kicad_mod",
    "Package_DIP.pretty/DIP-28_W15.24mm_Socket.kicad_mod",
    "Package_DIP.pretty/DIP-8_W7.62mm_Socket.kicad_mod",
    "Package_LCC.pretty/PLCC-44.kicad_mod",
    "Package_LCC.pretty/PLCC-44_THT-Socket.kicad_mod",
    "Package_LCC.pretty/PLCC-68.kicad_mod",
    "Package_SO.pretty/SOIC-14_3.9x8.7mm_P1.27mm.kicad_mod",
    "Package_SO.pretty/SOIC-16_3.9x9.9mm_P1.27mm.kicad_mod",
    "Package_SO.pretty/SOIC-20W_7.5x12.8mm_P1.27mm.kicad_mod",
    "Package_TO_SOT_THT.pretty/TO-92_Inline.kicad_mod",
    "Resistor_SMD.pretty/R_0805_2012Metric.kicad_mod",
    "Resistor_THT.pretty/R_Array_SIP10.kicad_mod",
    "Resistor_THT.pretty/R_Axial_DIN0207_L6.3mm_D2.5mm_P7.62mm_Horizontal.kicad_mod",
)

# ``webapp/tests/test_kicad_footprints.py`` guards against drift.
REQUIRED_LIBRARIES = tuple(sorted({path.split("/", 1)[0] for path in REQUIRED_FOOTPRINTS}))


class FetchError(RuntimeError):
    """Raised with a user-facing, actionable message when the fetch fails."""


def footprint_is_present(dest: Path, relative_path: str) -> bool:
    return (dest / relative_path).is_file()


def missing_footprints(dest: Path) -> list[str]:
    missing = [
        relative_path
        for relative_path in REQUIRED_FOOTPRINTS
        if not footprint_is_present(dest, relative_path)
    ]
    # The license document is mandatory for redistribution; treat it as missing
    # too so an old cache without it is refreshed.
    if not (dest / "LICENSE.md").is_file():
        missing.append("LICENSE.md")
    return missing


def missing_libraries(dest: Path) -> list[str]:
    """Backward-compatible preflight alias for the exact footprint subset."""

    return missing_footprints(dest)


def require_git() -> None:
    if shutil.which("git") is None:
        raise FetchError(
            "git is required to fetch the KiCad footprint files but was not found on PATH.\n"
            "Install git (e.g. `apt-get install -y git`) and re-run, or set KICAD_FOOTPRINT_DIR\n"
            "to an existing KiCad footprints checkout."
        )


def run_git(args: list[str], cwd: Path | None = None) -> None:
    try:
        subprocess.run(
            ["git", *args],
            cwd=str(cwd) if cwd else None,
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
        )
    except subprocess.CalledProcessError as exc:
        detail = (exc.stderr or "").strip()
        raise FetchError(f"git {' '.join(args)} failed (exit {exc.returncode}).\n{detail}") from exc


def fetch(dest: Path, repo: str, ref: str, force: bool) -> Path:
    dest = dest.resolve()
    if not force and not missing_footprints(dest):
        print(f"KiCad footprints already present at {dest}", file=sys.stderr)
        return dest

    require_git()
    dest.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="kicad-footprints-") as tmp:
        checkout = Path(tmp) / "kicad-footprints"
        print(f"Fetching KiCad footprints {ref} from {repo} ...", file=sys.stderr)
        run_git(
            [
                "clone",
                "--depth",
                "1",
                "--branch",
                ref,
                "--filter=blob:none",
                "--sparse",
                repo,
                str(checkout),
            ]
        )
        run_git(
            ["sparse-checkout", "set", "--no-cone", *LICENSE_FILES, *REQUIRED_FOOTPRINTS],
            cwd=checkout,
        )

        for relative_path in REQUIRED_FOOTPRINTS:
            source = checkout / relative_path
            if not source.is_file():
                raise FetchError(
                    f"Upstream checkout did not provide {relative_path!r} at ref {ref!r}.\n"
                    "The footprint layout or pinned ref may have changed; check "
                    "REQUIRED_FOOTPRINTS and KICAD_FOOTPRINT_REF."
                )
            target = dest / relative_path
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)

        # Cone-mode sparse checkout keeps top-level files; ship the license with
        # the redistributed collection as CC-BY-SA 4.0 requires.
        for name in LICENSE_FILES:
            source = checkout / name
            if source.is_file():
                shutil.copy2(source, dest / name)
        if not (dest / "LICENSE.md").is_file():
            raise FetchError(
                f"Upstream checkout did not provide LICENSE.md at ref {ref!r}.\n"
                "The KiCad footprint files are CC-BY-SA 4.0 and the license document must "
                "be redistributed with the footprint files; refusing to continue "
                "without it."
            )

    still_missing = missing_footprints(dest)
    if still_missing:
        raise FetchError(
            "KiCad footprint fetch finished but these files are still missing: "
            + ", ".join(still_missing)
        )
    print(f"KiCad footprints ready at {dest}", file=sys.stderr)
    return dest


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--dest",
        type=Path,
        default=DEFAULT_DEST,
        help=f"Destination directory (default {DEFAULT_DEST})",
    )
    parser.add_argument(
        "--repo", default=DEFAULT_REPO, help=f"Footprint repository URL (default {DEFAULT_REPO})"
    )
    parser.add_argument(
        "--ref", default=DEFAULT_REF, help=f"Tag or branch to fetch (default {DEFAULT_REF})"
    )
    parser.add_argument(
        "--force", action="store_true", help="Re-fetch even if libraries already exist"
    )
    parser.add_argument(
        "--print-dest",
        action="store_true",
        help="Print the resolved destination on stdout and exit",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.print_dest:
        print(args.dest.resolve())
        return 0
    try:
        dest = fetch(args.dest, args.repo, args.ref, args.force)
    except FetchError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1
    print(dest)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
