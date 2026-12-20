#!/usr/bin/env python3
"""Regenerate schematic SVG artifacts from the curated SSOT SVG.

The curated input is ``TWGS_schematic.ssot.svg``. This tool derives
the semantic flat SVG, layered/per-layer SVGs, runtime SVG, and search index.
It reads the Workbench DB only for component/pin catalogs used by the
component-box overlay; it never writes the DB and never writes the SSOT.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import statistics
import sys
from pathlib import Path
from typing import Any

from lxml import etree as ET

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools import build_schematic_runtime_svg
from tools import dry_run_extract_schematic_positions as positions
from tools import split_schematic_layers


DEFAULT_SSOT = REPO_ROOT / "third-party/reactivemicro/schematic/TWGS_schematic.ssot.svg"
DEFAULT_DB = REPO_ROOT / "webapp" / "data" / "TWGS_Workbench.sqlite"
DEFAULT_CONFIG = REPO_ROOT / "tools" / "extraction_config.json"
DEFAULT_OUTPUT_DIR = REPO_ROOT / "webapp" / "assets" / "schematic"
DEFAULT_WORK_DIR = REPO_ROOT / ".tmp" / "schematic-artifacts"
SVG_NS = "http://www.w3.org/2000/svg"
NS = {"svg": SVG_NS}


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def rel(path: Path) -> str:
    try:
        return str(path.resolve().relative_to(REPO_ROOT))
    except ValueError:
        return str(path)


def parse_float(value: str | None, default: float) -> float:
    if value is None:
        return default
    try:
        return float(value)
    except ValueError:
        return default


def load_semantic_text_boxes(ssot: Path) -> tuple[float, float, list[positions.TextBox]]:
    parser = ET.XMLParser(resolve_entities=False, no_network=True, load_dtd=False)
    root = ET.parse(str(ssot), parser).getroot()
    layers = root.xpath(".//svg:g[@id='twgs-extracted-text-layer']", namespaces=NS)
    layer = layers[0] if layers else None
    nodes = layer.xpath(".//svg:text", namespaces=NS) if layer is not None else []
    if not nodes:
        raise ValueError(f"{rel(ssot)} has no twgs-extracted-text-layer text nodes")

    boxes: list[positions.TextBox] = []
    scale_x_values: list[float] = []
    scale_y_values: list[float] = []
    for node in nodes:
        text = "".join(node.itertext()).strip()
        if not text:
            continue
        x = parse_float(node.get("x"), 0.0)
        baseline_y = parse_float(node.get("y"), 0.0)
        font_size = max(2.0, parse_float(node.get("font-size"), 4.0))
        pdf_left_attr = node.get("data-pdf-left")
        pdf_top_attr = node.get("data-pdf-top")
        pdf_width_attr = node.get("data-pdf-width")
        pdf_height_attr = node.get("data-pdf-height")
        if None not in (pdf_left_attr, pdf_top_attr, pdf_width_attr, pdf_height_attr):
            left = parse_float(pdf_left_attr, 0.0)
            top = parse_float(pdf_top_attr, 0.0)
            width = parse_float(pdf_width_attr, 0.0)
            height = max(0.1, parse_float(pdf_height_attr, font_size))
            if left:
                scale_x_values.append(x / left)
            if height:
                scale_y_values.append(font_size / height)
        else:
            left = x
            top = baseline_y - font_size
            height = font_size
            width = max(font_size * 1.8, len(text) * font_size * 0.58)
        boxes.append(
            positions.TextBox(
                text=text,
                left=left,
                top=top,
                width=width,
                height=height,
                font=node.get("font-family") or node.get("data-pdf-font") or "ssot-semantic-text",
                synthetic=node.get("data-synthetic") == "1",
            )
        )
    if not boxes:
        raise ValueError(f"{rel(ssot)} semantic text layer did not contain readable text")
    svg_width, svg_height = positions.parse_svg_viewbox(ssot)
    page_width = parse_float(layer.get("data-pdf-page-width") if layer is not None else None, 0.0)
    page_height = parse_float(layer.get("data-pdf-page-height") if layer is not None else None, 0.0)
    scale_x = (
        svg_width / page_width
        if page_width
        else (statistics.median(scale_x_values) if scale_x_values else 1.0)
    )
    scale_y = (
        svg_height / page_height
        if page_height
        else (statistics.median(scale_y_values) if scale_y_values else 1.0)
    )
    return scale_x, scale_y, boxes


def load_component_box_overrides(config_path: Path) -> dict[str, dict[str, Any]]:
    try:
        raw = json.loads(config_path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise FileNotFoundError(
            f"schematic extraction config not found: {config_path}. "
            "Pass --config or restore tools/extraction_config.json."
        ) from exc
    if not isinstance(raw, dict):
        raise ValueError(f"schematic extraction config must be a JSON object: {config_path}")
    overrides_raw = raw.get("component_box_overrides", {})
    if not isinstance(overrides_raw, dict):
        raise ValueError("component_box_overrides must be an object")
    overrides: dict[str, dict[str, Any]] = {}
    for refdes, override in overrides_raw.items():
        if not isinstance(override, dict):
            raise ValueError(f"component_box_overrides.{refdes} must be an object")
        bbox = override.get("bbox")
        if not isinstance(bbox, list) or len(bbox) != 4:
            raise ValueError(f"component_box_overrides.{refdes}.bbox must be a four-number array")
        row = dict(override)
        row["bbox"] = tuple(float(value) for value in bbox)
        row["candidate_pin_numbers"] = [
            str(pin) for pin in override.get("candidate_pin_numbers", [])
        ]
        overrides[str(refdes)] = row
    return overrides


def manifest_inputs(ssot: Path, config: Path, db: Path) -> dict[str, Any]:
    return {
        "ssot": rel(ssot),
        "ssot_sha256": sha256_file(ssot),
        "config": rel(config),
        "config_sha256": sha256_file(config),
        "db": rel(db),
        "db_mtime_ns": db.stat().st_mtime_ns if db.exists() else None,
        "tool": rel(Path(__file__)),
    }


def artifacts_are_current(
    manifest_path: Path, ssot: Path, config: Path, db: Path, output_dir: Path
) -> bool:
    required = [
        output_dir / "TWGS_schematic.svg",
        output_dir / "TWGS_schematic.layered.svg",
        output_dir / "TWGS_schematic.runtime.svg",
        *(output_dir / f"TWGS_schematic.runtime.{key}.svg"
          for key in build_schematic_runtime_svg.RUNTIME_LAYERS),
        output_dir / "TWGS_schematic.search.json",
    ]
    if not manifest_path.is_file() or any(not path.is_file() for path in required):
        return False
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return False
    return manifest.get("inputs") == manifest_inputs(ssot, config, db)


def apply_component_box_overrides(
    occurrences: list[dict[str, Any]],
    component_box_overrides: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    rows = [dict(row) for row in occurrences]
    for row in rows:
        row.setdefault("component_source", "verified_schematic_extraction")
    for refdes, override in component_box_overrides.items():
        unit = str(override.get("unit") or "")
        existing_index = next(
            (
                index
                for index, row in enumerate(rows)
                if str(row.get("refdes") or "") == refdes and str(row.get("unit") or "") == unit
            ),
            None,
        )
        existing = rows[existing_index] if existing_index is not None else {"refdes": refdes}
        row = {**existing, **override}
        x1, y1, x2, y2 = (float(value) for value in override["bbox"])
        row.update(
            {
                "refdes": refdes,
                "bbox_x1": round(x1, 2),
                "bbox_y1": round(y1, 2),
                "bbox_x2": round(x2, 2),
                "bbox_y2": round(y2, 2),
                "x": round(x1, 2),
                "y": round(y1, 2),
                "confidence": "explicit_override",
            }
        )
        if existing_index is None:
            rows.append(row)
        else:
            rows[existing_index] = row
    return sorted(
        rows,
        key=lambda row: (
            str(row.get("refdes") or ""),
            str(row.get("unit") or ""),
            float(row.get("y") or 0.0),
            float(row.get("x") or 0.0),
        ),
    )


def build_artifacts(
    ssot: Path = DEFAULT_SSOT,
    db: Path = DEFAULT_DB,
    config: Path = DEFAULT_CONFIG,
    output_dir: Path = DEFAULT_OUTPUT_DIR,
    work_dir: Path = DEFAULT_WORK_DIR,
    force: bool = False,
) -> dict[str, Any]:
    ssot = ssot.resolve()
    db = db.resolve()
    config = config.resolve()
    output_dir = output_dir.resolve()
    work_dir = work_dir.resolve()
    manifest_path = work_dir / "manifest.json"
    before_hash = sha256_file(ssot)

    if not force and artifacts_are_current(manifest_path, ssot, config, db, output_dir):
        return {
            "built": False,
            "ssot": rel(ssot),
            "flat_svg": rel(output_dir / "TWGS_schematic.svg"),
            "layered_svg": rel(output_dir / "TWGS_schematic.layered.svg"),
            "runtime_svg": rel(output_dir / "TWGS_schematic.runtime.svg"),
            "search_json": rel(output_dir / "TWGS_schematic.search.json"),
            "manifest": rel(manifest_path),
        }

    output_dir.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)

    components = positions.load_components(db)
    component_box_overrides = load_component_box_overrides(config)
    svg_width, svg_height = positions.parse_svg_viewbox(ssot)
    scale_x, scale_y, boxes = load_semantic_text_boxes(ssot)
    occurrences = apply_component_box_overrides(
        positions.build_occurrences(components, boxes, scale_x, scale_y),
        component_box_overrides,
    )

    position_payload = {
        "source_svg": rel(ssot),
        "svg_width": svg_width,
        "svg_height": svg_height,
        "scale_x": scale_x,
        "scale_y": scale_y,
        "component_label_count": len(occurrences),
        "occurrences": occurrences,
    }
    positions.write_json(work_dir / "component_schematic_occurrences.json", position_payload)
    positions.write_csv(work_dir / "component_schematic_occurrences.csv", occurrences)
    positions.write_markdown(
        work_dir / "component_schematic_occurrences.md", occurrences, components
    )

    flat_svg = output_dir / "TWGS_schematic.svg"
    positions.write_enriched_svg(
        ssot,
        work_dir / "schematic_searchable_text_overlay.svg",
        flat_svg,
        work_dir / "schematic_current_component_box_review.svg",
        boxes,
        occurrences,
        scale_x,
        scale_y,
    )

    layered_svg = output_dir / "TWGS_schematic.layered.svg"
    layer_result = split_schematic_layers.split_layers(
        flat_svg, output_dir, combined_path=layered_svg
    )

    runtime_svg = output_dir / "TWGS_schematic.runtime.svg"
    search_json = output_dir / "TWGS_schematic.search.json"
    runtime_result = build_schematic_runtime_svg.build_runtime_svg(
        layered_svg, runtime_svg, search_json
    )

    after_hash = sha256_file(ssot)
    if after_hash != before_hash:
        raise RuntimeError(f"SSOT was modified while building artifacts: {ssot}")

    manifest = {
        "inputs": manifest_inputs(ssot, config, db),
        "outputs": {
            "flat_svg": rel(flat_svg),
            "layered_svg": rel(layered_svg),
            "runtime_svg": rel(runtime_svg),
            "search_json": rel(search_json),
            "layer_files": {
                layer: rel(output_dir / f"TWGS_schematic.layer_{layer}.svg")
                for layer in ("frame", "connections", "components", "text")
            },
        },
        "component_label_count": len(occurrences),
        "layer_result": layer_result,
        "runtime_result": runtime_result,
        "component_box_overrides": component_box_overrides,
    }
    manifest_path.write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )

    return {
        "built": True,
        "ssot": rel(ssot),
        "component_label_count": len(occurrences),
        "flat_svg": rel(flat_svg),
        "layered_svg": rel(layered_svg),
        "runtime_svg": rel(runtime_svg),
        "search_json": rel(search_json),
        "manifest": rel(manifest_path),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ssot", type=Path, default=DEFAULT_SSOT)
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--work-dir", type=Path, default=DEFAULT_WORK_DIR)
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()

    result = build_artifacts(
        ssot=args.ssot,
        db=args.db,
        config=args.config,
        output_dir=args.output_dir,
        work_dir=args.work_dir,
        force=args.force,
    )
    for key, value in result.items():
        print(f"{key}: {value}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
