#!/usr/bin/env python3
"""Build the webapp runtime schematic SVG from SSOT-derived artifacts."""

from __future__ import annotations

import argparse
import copy
import json
from pathlib import Path

from lxml import etree as ET


REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SOURCE = REPO_ROOT / "third-party/reactivemicro/schematic/TWGS_schematic.ssot.svg"
DEFAULT_LAYERED_SOURCE = (
    REPO_ROOT / "webapp" / "assets" / "schematic" / "TWGS_schematic.layered.svg"
)
DEFAULT_OUTPUT = REPO_ROOT / "webapp" / "assets" / "schematic" / "TWGS_schematic.runtime.svg"
DEFAULT_SEARCH_OUTPUT = REPO_ROOT / "webapp" / "assets" / "schematic" / "TWGS_schematic.search.json"
RUNTIME_LAYERS = ("frame", "connections", "components", "text")

REMOVED_LAYER_IDS = {
    "twgs-current-component-box-layer": (
        "Invisible component hit boxes. The webapp now uses Workbench DB "
        "schematic positions and /api/schematic-net-dry-run payload data instead."
    ),
    "twgs-extracted-text-layer": (
        "Invisible semantic search text. Runtime search uses "
        "TWGS_schematic.search.json instead of SVG text nodes."
    ),
}


def remove_element_by_id(root: ET._Element, element_id: str) -> int:
    removed = 0
    for element in root.xpath(f'.//*[@id="{element_id}"]'):
        parent = element.getparent()
        if parent is None:
            continue
        parent.remove(element)
        removed += 1
    return removed


def count_elements(root: ET._Element) -> int:
    return len(root.xpath("//*"))


def text_bbox(element: ET._Element) -> dict[str, float] | None:
    label = "".join(element.itertext()).strip()
    x = float(element.get("x") or "nan")
    y = float(element.get("y") or "nan")
    font_size = float(element.get("font-size") or 6)
    if not label or not all(value == value for value in [x, y, font_size]):
        return None
    width = max(font_size * 2, len(label) * font_size * 0.55)
    return {
        "x1": x,
        "y1": y - font_size,
        "x2": x + width,
        "y2": y + font_size * 0.35,
    }


def extract_search_index(root: ET._Element) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    text_layer = root.xpath('.//*[@id="twgs-extracted-text-layer"]')
    if not text_layer:
        return rows
    for element in text_layer[0].xpath('.//*[local-name()="text"]'):
        label = "".join(element.itertext()).strip()
        bbox = text_bbox(element)
        if not label or bbox is None:
            continue
        rows.append(
            {
                "label": label,
                "bbox": bbox,
                "source": "twgs-extracted-text-layer",
            }
        )
    return rows


def group_adjacent_glyphs(layer: ET._Element) -> None:
    """Share the identical fill wrapper emitted for each printed character."""
    previous = None
    for node in list(layer):
        if (
            node.tag != "{http://www.w3.org/2000/svg}g"
            or set(node.attrib) != {"fill", "fill-opacity"}
            or len(node) != 1
            or node[0].tag != "{http://www.w3.org/2000/svg}use"
        ):
            previous = None
        elif previous is not None and previous.attrib == node.attrib:
            previous.append(node[0])
            layer.remove(node)
        else:
            previous = node


def write_runtime_layers(root: ET._Element, output: Path) -> dict[str, str]:
    """Keep static linework in independently toggleable SVG images."""
    files = {}
    for key in RUNTIME_LAYERS:
        group = root.find(f'./*[@id="twgs-layer-{key}"]')
        if group is None:
            continue
        layer = ET.Element(root.tag, root.attrib, nsmap=root.nsmap)
        for shared in root.xpath('./*[local-name()="defs" or local-name()="style"]'):
            layer.append(copy.deepcopy(shared))
        content = copy.deepcopy(group)
        if key == "text":
            group_adjacent_glyphs(content)
        layer.append(content)
        path = output.with_suffix(f".{key}.svg")
        path.write_bytes(ET.tostring(layer, encoding="utf-8", xml_declaration=True))
        files[key] = path.name
    return files


def build_runtime_svg(source: Path, output: Path, search_output: Path) -> dict[str, object]:
    parser = ET.XMLParser(remove_blank_text=False, resolve_entities=False)
    tree = ET.parse(str(source), parser)
    root = tree.getroot()
    before = count_elements(root)
    search_index = extract_search_index(root)
    removed_layers: dict[str, int] = {}
    for layer_id in REMOVED_LAYER_IDS:
        removed_layers[layer_id] = remove_element_by_id(root, layer_id)
    after = count_elements(root)
    output.parent.mkdir(parents=True, exist_ok=True)
    search_output.parent.mkdir(parents=True, exist_ok=True)
    layers = write_runtime_layers(root, output)
    search_output.write_text(
        json.dumps(
            {
                "source": source.name,
                "viewBox": root.get("viewBox"),
                "layers": layers,
                "entries": search_index,
            },
            ensure_ascii=False,
            separators=(",", ":"),
        )
        + "\n",
        encoding="utf-8",
    )
    output.write_bytes(
        ET.tostring(
            tree,
            encoding="utf-8",
            xml_declaration=True,
            pretty_print=False,
        )
    )
    return {
        "source": str(source),
        "output": str(output),
        "search_output": str(search_output),
        "search_entries": len(search_index),
        "elements_before": before,
        "elements_after": after,
        "elements_removed": before - after,
        "removed_layers": removed_layers,
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=DEFAULT_SOURCE)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--search-output", type=Path, default=DEFAULT_SEARCH_OUTPUT)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if args.source.resolve() == DEFAULT_SOURCE.resolve():
        from tools.build_schematic_artifacts import build_artifacts

        result = build_artifacts(output_dir=args.output.parent)
        for key, value in result.items():
            print(f"{key}: {value}")
        return 0
    result = build_runtime_svg(args.source, args.output, args.search_output)
    for key, value in result.items():
        print(f"{key}: {value}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
