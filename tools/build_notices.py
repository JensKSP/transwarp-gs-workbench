"""Assemble offline notices without installing Node or downloading anything at build time."""

from __future__ import annotations

import argparse
from importlib.metadata import distribution
import json
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import sysconfig

ROOT = Path(__file__).resolve().parents[1]
LICENSES = ROOT / "third-party/licenses"
WEBAPP = ROOT / "webapp"


def npm_inventory(webapp: Path) -> str:
    """Read licenses from a clean npm ci. Lockfile v3 can omit the license field."""
    locked = json.loads((webapp / "package-lock.json").read_text(encoding="utf-8"))["packages"]
    rows = set()
    for path, entry in locked.items():
        if not path:
            continue
        manifest = json.loads((webapp / path / "package.json").read_text(encoding="utf-8"))
        name = path.split("node_modules/")[-1]
        if (manifest["name"], manifest["version"]) != (name, entry["version"]):
            raise ValueError(f"{path} differs from package-lock.json. Run npm ci first.")
        license_id = manifest.get("license")
        if not license_id and len(manifest.get("licenses", [])) == 1:
            license_id = manifest["licenses"][0]["type"]
        if not entry.get("dev") or not isinstance(license_id, str) or not license_id.strip():
            raise ValueError(f"Review the scope and license of {path}")
        rows.add(f"{name}@{entry['version']}  {license_id}")
    return (
        "npm development packages (including transitive dependencies)\n"
        "===========================================================\n"
        "Generated from webapp/package-lock.json and installed package manifests.\n"
        "Repeated installations of the same version are listed once.\n\n"
        + "\n".join(sorted(rows)) + "\n"
    )


def package_notices(name: str) -> str:
    package = distribution(name)
    notices = [
        f"{file}\n\n{file.read_text(encoding='utf-8')}"
        for file in package.files or ()
        if ".dist-info" in file.parts[0] and file.name.lower().startswith(("license", "copying", "notice"))
    ]
    if not notices:
        raise ValueError(f"No license text installed for {name} {package.version}")
    return f"{name} {package.version}\n\n" + "\n\n".join(notices)


def python_license() -> str:
    for folder in (Path(sysconfig.get_path("stdlib")), Path(sys.base_prefix)):
        path = folder / "LICENSE.txt"
        if path.is_file():
            return path.read_text(encoding="utf-8")
    return "Python Software Foundation License Version 2\nhttps://docs.python.org/3/license.html"


def container_notices() -> str:
    # Only called in the image build. Never inventory a developer's host packages.
    packages = subprocess.check_output(
        ["dpkg-query", "-W", "-f=${Package}\t${Version}\n"], text=True
    )
    sections = [
        package_notices("pip"),
        "pip dependencies\n" + distribution("pip").locate_file("pip/_vendor/vendor.txt").read_text(),
        "Debian packages in the Python base image\n" + packages,
        "Common licenses referenced below are installed in /usr/share/common-licenses/.",
    ]
    for row in packages.splitlines():
        name = row.split("\t")[0]
        path = Path("/usr/share/doc") / name / "copyright"
        sections.append(f"{path}\n\n{path.read_text(encoding='utf-8')}")
    return "\n\n".join(sections)


def build_notices(assets: Path, *, container: bool = False) -> None:
    canonical = ROOT / "THIRD_PARTY_NOTICES.md"
    shutil.copyfile(canonical, assets / canonical.name)
    software = [
        canonical.read_text(encoding="utf-8"),
        (ROOT / "LICENSE").read_text(encoding="utf-8"),
        (ROOT / "third-party/kicad-footprints/LICENSE.md").read_text(encoding="utf-8"),
        (ROOT / "third-party/reactivemicro/PROJECT-LICENSE.md").read_text(encoding="utf-8"),
        (LICENSES / "esbuild.txt").read_text(encoding="utf-8"),
        f"Python {sys.version.split()[0]} and SQLite {sqlite3.sqlite_version} (public domain)\n\n"
        + python_license(),
        package_notices("lxml"),
        (LICENSES / "native.txt").read_text(encoding="utf-8"),
        package_notices("Pillow"),
    ]
    if container:
        software.append(container_notices())
    resvg = distribution("resvg-py")
    development = [
        package_notices("resvg-py"),
        (LICENSES / f"resvg-py-{resvg.version}.txt").read_text(encoding="utf-8"),
        (LICENSES / "npm.txt").read_text(encoding="utf-8"),
    ]
    for name, sections in (("software", software), ("development", development)):
        (assets / f"{name}-licenses.txt").write_text(
            "\n\n".join(section.strip() for section in sections) + "\n", encoding="utf-8"
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--update-npm", action="store_true", help="Refresh third-party/licenses/npm.txt after npm ci")
    args = parser.parse_args()
    if args.update_npm:
        (LICENSES / "npm.txt").write_text(npm_inventory(WEBAPP), encoding="utf-8")
    else:
        build_notices(WEBAPP / "assets")
