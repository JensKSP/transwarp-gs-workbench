#!/usr/bin/env python3
"""Create auditable schematic layer SVGs.

This is a dry-run/helper tool. It does not write to the database and does not
overwrite the webapp schematic asset. The purpose is to make the layer split
visible and reviewable before the app relies on it as truth.
"""

from __future__ import annotations

import argparse
import copy
import math
import re
from collections import Counter
from pathlib import Path

from lxml import etree as ET


REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_INPUT = REPO_ROOT / "third-party/reactivemicro/schematic/TWGS_schematic.ssot.svg"
DEFAULT_OUT_DIR = REPO_ROOT / ".tmp" / "schematic-layer-audit"
SVG_NS = "http://www.w3.org/2000/svg"
NUM_RE = re.compile(r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?")
MATRIX_RE = re.compile(r"matrix\(([^)]+)\)")

RED = {
    "rgb(50.195312%,0%,0%)",
    "rgb(50%,0%,0%)",
    "#800000",
    "red",
}
CONNECTION = {
    "rgb(0%,50.195312%,0%)",
    "rgb(0%,50%,0%)",
    "rgb(0%,0%,50.195312%)",
    "rgb(0%,0%,50%)",
    "#008000",
    "green",
    "blue",
}
GRAY = {
    "rgb(50.195312%,50.195312%,50.195312%)",
    "rgb(50%,50%,50%)",
    "gray",
    "grey",
}
LAYER_LABELS = {
    "frame": "Rahmen",
    "text": "Text",
    "components": "Bauteile",
    "connections": "Verbindungen",
}
DEFS_BY_ID: dict[str, ET._Element] = {}


def local_name(element: ET._Element) -> str:
    return ET.QName(element).localname


def norm(value: str | None) -> str:
    return (value or "").strip().lower().replace(" ", "")


def parse_view_box(root: ET._Element) -> tuple[float, float, float, float]:
    values = [float(part) for part in (root.get("viewBox") or "").split()]
    if len(values) == 4:
        return tuple(values)  # type: ignore[return-value]
    return (0.0, 0.0, float(root.get("width") or 1), float(root.get("height") or 1))


def matrix_multiply(
    a_matrix: tuple[float, float, float, float, float, float],
    b_matrix: tuple[float, float, float, float, float, float],
) -> tuple[float, float, float, float, float, float]:
    a, b, c, d, e, f = a_matrix
    g, h, i, j, k, l_coef = b_matrix
    return (
        a * g + c * h,
        b * g + d * h,
        a * i + c * j,
        b * i + d * j,
        a * k + c * l_coef + e,
        b * k + d * l_coef + f,
    )


def parse_transform(transform: str | None) -> tuple[float, float, float, float, float, float]:
    match = MATRIX_RE.search(transform or "")
    if not match:
        return (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
    values = [float(part) for part in re.split(r"[\s,]+", match.group(1).strip()) if part]
    if len(values) != 6:
        return (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
    return tuple(values)  # type: ignore[return-value]


def transform_point(
    point: tuple[float, float],
    matrix: tuple[float, float, float, float, float, float],
) -> tuple[float, float]:
    a, b, c, d, e, f = matrix
    x, y = point
    return (a * x + c * y + e, b * x + d * y + f)


def union_bbox(
    first: tuple[float, float, float, float] | None,
    second: tuple[float, float, float, float] | None,
) -> tuple[float, float, float, float] | None:
    if first is None:
        return second
    if second is None:
        return first
    return (
        min(first[0], second[0]),
        min(first[1], second[1]),
        max(first[2], second[2]),
        max(first[3], second[3]),
    )


def element_bbox(
    element: ET._Element,
    parent_matrix: tuple[float, float, float, float, float, float] = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0),
) -> tuple[float, float, float, float] | None:
    matrix = matrix_multiply(parent_matrix, parse_transform(element.get("transform")))
    tag = local_name(element)
    bbox: tuple[float, float, float, float] | None = None
    if tag == "path":
        values = [float(value) for value in NUM_RE.findall(element.get("d") or "")]
        if len(values) >= 2:
            points = [transform_point(point, matrix) for point in zip(values[0::2], values[1::2])]
            xs = [point[0] for point in points]
            ys = [point[1] for point in points]
            bbox = (min(xs), min(ys), max(xs), max(ys))
    elif tag == "use":
        href = element.get("{http://www.w3.org/1999/xlink}href") or element.get("href") or ""
        target = DEFS_BY_ID.get(href.removeprefix("#"))
        if target is not None:
            try:
                x = float(element.get("x") or 0)
                y = float(element.get("y") or 0)
            except ValueError:
                x = y = 0
            use_matrix = matrix_multiply(matrix, (1.0, 0.0, 0.0, 1.0, x, y))
            bbox = element_bbox(target, use_matrix)
    elif tag == "rect":
        try:
            x = float(element.get("x") or 0)
            y = float(element.get("y") or 0)
            width = float(element.get("width") or 0)
            height = float(element.get("height") or 0)
        except ValueError:
            width = height = math.nan
            x = y = 0
        if math.isfinite(width) and math.isfinite(height):
            points = [
                transform_point(point, matrix)
                for point in ((x, y), (x + width, y), (x + width, y + height), (x, y + height))
            ]
            xs = [point[0] for point in points]
            ys = [point[1] for point in points]
            bbox = (min(xs), min(ys), max(xs), max(ys))
    for child in element:
        bbox = union_bbox(bbox, element_bbox(child, matrix))
    return bbox


def element_colors(element: ET._Element) -> set[str]:
    colors: set[str] = set()
    for item in [element, *list(element.iterdescendants())]:
        colors.add(norm(item.get("stroke")))
        colors.add(norm(item.get("fill")))
    return colors


def has_tag(element: ET._Element, tag: str) -> bool:
    return local_name(element) == tag or any(
        local_name(child) == tag for child in element.iterdescendants()
    )


def is_frame_geometry(
    element: ET._Element,
    view_box: tuple[float, float, float, float],
) -> bool:
    bbox = element_bbox(element)
    if bbox is None:
        return False
    view_x, view_y, view_width, view_height = view_box
    x1, y1, x2, y2 = bbox
    width = x2 - x1
    height = y2 - y1
    colors = element_colors(element)
    if not colors.intersection(RED):
        return False
    outside_content_box = element_is_outside_content_box(element, view_box)
    very_long_frame_line = (width > view_width * 0.6 and height < 18) or (
        height > view_height * 0.6 and width < 18
    )
    return outside_content_box or very_long_frame_line


def element_is_outside_content_box(
    element: ET._Element,
    view_box: tuple[float, float, float, float],
) -> bool:
    bbox = element_bbox(element)
    if bbox is None:
        return False
    view_x, view_y, view_width, view_height = view_box
    x1, y1, x2, y2 = bbox
    content_box = (
        view_x + view_width * 0.12,
        view_y + view_height * 0.045,
        view_x + view_width * 0.88,
        view_y + view_height * 0.92,
    )
    return x2 < content_box[0] or x1 > content_box[2] or y2 < content_box[1] or y1 > content_box[3]


def classify_element(element: ET._Element, view_box: tuple[float, float, float, float]) -> str:
    element_id = element.get("id")
    if element_id == "twgs-extracted-text-layer":
        return "text"
    if element_id == "twgs-current-component-box-layer":
        return "components"
    if has_tag(element, "text") or has_tag(element, "use"):
        return "frame" if element_is_outside_content_box(element, view_box) else "text"
    colors = element_colors(element)
    if colors.intersection(CONNECTION):
        return "connections"
    if colors.intersection(RED):
        return "frame" if is_frame_geometry(element, view_box) else "components"
    if colors.intersection(GRAY):
        return "text"
    return "frame"


def make_svg_shell(source_root: ET._Element) -> ET._Element:
    root = ET.Element(source_root.tag, nsmap=source_root.nsmap)
    for key, value in source_root.attrib.items():
        root.set(key, value)
    for child in source_root:
        if local_name(child) in {"defs", "style", "title"}:
            root.append(copy.deepcopy(child))
    return root


def write_layer_svg(
    source_root: ET._Element,
    out_path: Path,
    layer: str,
    elements: list[ET._Element],
) -> None:
    root = make_svg_shell(source_root)
    group = ET.SubElement(root, f"{{{SVG_NS}}}g")
    group.set("id", f"twgs-layer-{layer}")
    group.set("data-layer-label", LAYER_LABELS[layer])
    for element in elements:
        group.append(copy.deepcopy(element))
    out_path.write_bytes(
        ET.tostring(root, xml_declaration=True, encoding="UTF-8", pretty_print=False)
    )


def write_combined_layer_svg(
    source_root: ET._Element,
    out_path: Path,
    layers: dict[str, list[ET._Element]],
) -> None:
    root = make_svg_shell(source_root)
    for layer in ["frame", "connections", "components", "text"]:
        group = ET.SubElement(root, f"{{{SVG_NS}}}g")
        group.set("id", f"twgs-layer-{layer}")
        group.set("data-layer", layer)
        group.set("data-layer-label", LAYER_LABELS[layer])
        for element in layers[layer]:
            group.append(copy.deepcopy(element))
    out_path.write_bytes(
        ET.tostring(root, xml_declaration=True, encoding="UTF-8", pretty_print=False)
    )


def split_layers(
    source: Path, out_dir: Path, combined_path: Path | None = None
) -> dict[str, object]:
    source = source.resolve()
    out_dir = out_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    tree = ET.parse(str(source))
    root = tree.getroot()
    DEFS_BY_ID.clear()
    for element in root.iter():
        element_id = element.get("id")
        if element_id:
            DEFS_BY_ID[element_id] = element
    view_box = parse_view_box(root)
    layers: dict[str, list[ET._Element]] = {key: [] for key in LAYER_LABELS}
    counts: Counter[str] = Counter()
    suspicious_frame: list[tuple[int, tuple[float, float, float, float]]] = []

    view_x, view_y, view_width, view_height = view_box
    for index, child in enumerate(root):
        if local_name(child) in {"defs", "style", "title"}:
            continue
        layer = classify_element(child, view_box)
        layers[layer].append(child)
        counts[layer] += 1
        if layer == "frame":
            bbox = element_bbox(child)
            if bbox is None:
                continue
            x1, y1, x2, y2 = bbox
            near_edge = (
                x2 < view_x + view_width * 0.12
                or x1 > view_x + view_width * 0.88
                or y2 < view_y + view_height * 0.06
                or y1 > view_y + view_height * 0.90
            )
            title = x1 > view_x + view_width * 0.78 and y1 > view_y + view_height * 0.93
            if not near_edge and not title:
                suspicious_frame.append((index, bbox))

    for layer, elements in layers.items():
        write_layer_svg(root, out_dir / f"TWGS_schematic.layer_{layer}.svg", layer, elements)
    combined_path = (combined_path or out_dir / "TWGS_schematic.layered.svg").resolve()
    combined_path.parent.mkdir(parents=True, exist_ok=True)
    write_combined_layer_svg(root, combined_path, layers)

    lines = [
        "# Schematic Layer Audit",
        "",
        "Dry-run layer split. This is visual/audit support, not database truth.",
        "",
        f"- source: `{source.relative_to(REPO_ROOT)}`",
        "",
        "| Layer | SVG objects | File |",
        "| --- | ---: | --- |",
    ]
    for layer in ["frame", "text", "components", "connections"]:
        lines.append(
            f"| {LAYER_LABELS[layer]} | {counts[layer]} | "
            f"`{(out_dir / f'TWGS_schematic.layer_{layer}.svg').relative_to(REPO_ROOT)}` |"
        )
    lines.extend(
        [
            "",
            f"- combined layered SVG: `{combined_path.relative_to(REPO_ROOT)}`",
            f"- suspicious frame objects away from border/title block: {len(suspicious_frame)}",
        ]
    )
    if suspicious_frame:
        lines.append("")
        lines.append("## Suspicious Frame Objects")
        for index, bbox in suspicious_frame[:100]:
            x1, y1, x2, y2 = bbox
            lines.append(f"- child {index}: ({x1:.1f}, {y1:.1f}) - ({x2:.1f}, {y2:.1f})")
    (out_dir / "README.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {
        "source": str(source),
        "out_dir": str(out_dir),
        "combined_path": str(combined_path),
        "counts": dict(counts),
        "suspicious_frame": len(suspicious_frame),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", type=Path, default=DEFAULT_INPUT)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    args = parser.parse_args()

    result = split_layers(args.input, args.out_dir)
    print(f"wrote {result['out_dir']}")
    print(result["counts"])
    print(f"suspicious_frame={result['suspicious_frame']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
