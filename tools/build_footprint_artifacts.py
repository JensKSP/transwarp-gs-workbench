#!/usr/bin/env python3
"""Pre-render component footprint API payloads as runtime SVG artifacts.

The workbench can render footprints dynamically from KiCad ``.kicad_mod`` files,
but the Docker runtime does not need the KiCad source libraries if every current
component footprint has already been rendered. This tool writes the same JSON
payloads served by ``/api/v1/components/{refdes}/footprint`` into one artifact
under ``webapp/assets/footprints/``. The payloads keep SVG as inline vector
graphics; no raster conversion is involved.
"""

from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from webapp import app


DEFAULT_DB = REPO_ROOT / "webapp" / "data" / "TWGS_Workbench.sqlite"
DEFAULT_OUTPUT = REPO_ROOT / "webapp" / "assets" / "footprints" / "component_footprints.json"


def rel(path: Path) -> str:
    try:
        return str(path.resolve().relative_to(REPO_ROOT))
    except ValueError:
        return str(path)


def payload_source_kinds(payload: dict[str, Any]) -> list[str]:
    kinds: list[str] = []
    for view in payload.get("views", []):
        if isinstance(view, dict):
            source = view.get("source")
            if isinstance(source, dict):
                kinds.append(str(source.get("kind") or "unknown"))
    return kinds or [str(payload.get("source", {}).get("kind") or "unknown")]


def build_footprint_artifacts(db_path: Path, output_path: Path) -> dict[str, Any]:
    previous_cache_setting = os.environ.get("TWGS_USE_PRERENDERED_FOOTPRINTS")
    os.environ["TWGS_USE_PRERENDERED_FOOTPRINTS"] = "0"
    try:
        components = app.component_rows(db_path, include_understanding=False)
        payloads: dict[str, dict[str, Any]] = {}
        source_counts: Counter[str] = Counter()
        view_count = 0
        svg_count = 0
        for component in components:
            refdes = str(component["refdes"])
            payload = app.component_footprint_payload(db_path, refdes)
            if payload is None:
                continue
            views = payload.get("views", [])
            if not isinstance(views, list) or not views:
                raise RuntimeError(f"{refdes} footprint payload has no views")
            for view in views:
                if not isinstance(view, dict):
                    raise RuntimeError(f"{refdes} footprint view is not an object")
                svg = str(view.get("svg") or "")
                if not svg.lstrip().startswith("<svg"):
                    raise RuntimeError(f"{refdes} {view.get('view')} footprint is not SVG")
                svg_count += 1
            source_counts.update(payload_source_kinds(payload))
            view_count += len(views)
            payloads[refdes.upper()] = payload
    finally:
        if previous_cache_setting is None:
            os.environ.pop("TWGS_USE_PRERENDERED_FOOTPRINTS", None)
        else:
            os.environ["TWGS_USE_PRERENDERED_FOOTPRINTS"] = previous_cache_setting

    artifact = {
        "schema": "twgs-footprint-artifacts-v1",
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "generator": rel(Path(__file__)),
        "db_path": rel(db_path),
        "db_sha256": app.file_sha256(db_path),
        "component_count": len(payloads),
        "view_count": view_count,
        "svg_count": svg_count,
        "source_counts": dict(sorted(source_counts.items())),
        "components": payloads,
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = output_path.with_suffix(output_path.suffix + ".tmp")
    tmp_path.write_text(
        json.dumps(artifact, sort_keys=True, separators=(",", ":")) + "\n", encoding="utf-8"
    )
    tmp_path.replace(output_path)
    return artifact


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()

    artifact = build_footprint_artifacts(args.db, args.output)
    print(f"output: {rel(args.output)}")
    print(f"component_count: {artifact['component_count']}")
    print(f"view_count: {artifact['view_count']}")
    print(f"svg_count: {artifact['svg_count']}")
    print(f"source_counts: {artifact['source_counts']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
