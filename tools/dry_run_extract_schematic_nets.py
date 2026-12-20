#!/usr/bin/env python3
"""Dry-run extraction of schematic net candidates from the schematic SSOT.

This tool reads the curated schematic SSOT, deterministically derives the
layered semantic SVG/component-box artifact when needed, then uses read-only
Workbench pinout/specification catalogs and writes review artifacts under .tmp.
It does not import, update, or otherwise touch the Workbench database.

The extraction is intentionally conservative:

- green linework is clustered into wire/net-shape candidates;
- blue/thick bus linework is clustered as bus graphics, not electrical nets;
- wire-to-bus touches are reported as bus-tap candidates instead of being
  merged;
- interior/interior crossings are reported for review and are not merged unless
  a junction marker ties segments together.
"""

from __future__ import annotations

import argparse
import csv
import html
import json
import math
import os
import re
import sqlite3
import sys
import time
from collections import Counter, defaultdict
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Iterable

from lxml import etree as ET

try:
    from tools.workbench_catalog import load_connector_pin_catalog
except ModuleNotFoundError:  # pragma: no cover - direct script execution path
    from workbench_catalog import load_connector_pin_catalog


REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

DEFAULT_INPUT = REPO_ROOT / "third-party/reactivemicro/schematic/TWGS_schematic.ssot.svg"
DEFAULT_DERIVED_LAYERED_INPUT = (
    REPO_ROOT / "webapp" / "assets" / "schematic" / "TWGS_schematic.layered.svg"
)
DEFAULT_OUT_DIR = REPO_ROOT / ".tmp" / "schematic-net-dry-run"
DEFAULT_DB = REPO_ROOT / "webapp" / "data" / "TWGS_Workbench.sqlite"
DEFAULT_EXTRACTION_CONFIG = REPO_ROOT / "tools" / "extraction_config.json"
SVG_NS = "http://www.w3.org/2000/svg"
NS = {"svg": SVG_NS}

NUM_RE = re.compile(r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?")
PATH_TOKEN_RE = re.compile(r"[MmLlCcZz]|[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?")
MATRIX_RE = re.compile(r"matrix\(([^)]+)\)")
PIN_TEXT_RE = re.compile(r"^\d{1,3}$")
REFDES_RE = re.compile(r"^[A-Z]{1,3}\d+[A-Z]?$")
UNNUMBERED_PASSIVE_REFDES_RE = re.compile(r"^[RC]\d+[A-Z]?$")
TRANSISTOR_REFDES_RE = re.compile(r"^Q\d+[A-Z]?$")
DIODE_REFDES_RE = re.compile(r"^(?:CR|D)\d+[A-Z]?$")
IC_REFDES_RE = re.compile(r"^U\d+[A-Z]?$")
IC_UNIT_LABEL_RE = re.compile(r"^(U\d+)([A-Z])$")
PIN_TEXT_OWNER_REFDES_RE = re.compile(r"^(?:U\d+[A-Z]?|ROM|DATA|TAG\d+)$")
STACKED_MEMORY_REFDES_RE = re.compile(r"^(?:ROM|DATA|TAG\d+)$")
STACKED_MEMORY_TYPE_TEXT_RE = re.compile(r"^(?:[A-Z]{2,}\d{3,}[A-Z0-9]*|\d+[A-Z]+\d+[A-Z0-9]*)$")
RECTANGULAR_IC_TYPE_TEXT_RE = re.compile(r"^(?:[A-Z]+\d[A-Z0-9-]*|\d+[A-Z]+[A-Z0-9-]*)$")
SIGNAL_LIKE_RE = re.compile(r"^[~/+]?[A-Z][A-Z0-9_./+$-]*$")
BUS_SIGNAL_TEXT_RE = re.compile(
    r"^(?:(?:AS|DS|A|D|GS_A|GS_D|ROM_D)\d+|AD[0-4]|AL1[34]|BL(?:0X|[0-7])|TAG-(?:A15|AD[0-4]|AL1[34]|BL0X|BL[1-7]))$"
)
PINLESS_STUB_BUS_SIGNAL_TEXT_RE = re.compile(r"^(?:AS|DS|A|D)\d+$")
LOCAL_UNIT_TEXT_RE = re.compile(r"^[A-Z]+\d+-\d+/\d+$")
R5_UNIT_LABEL_RE = re.compile(r"^R5-(?:C|\d+/9)$")
LOCAL_SIGNAL_TEXT_EXCEPTIONS = {"DONE", "MLB", "RDY", "VDA", "VPA", "VPB"}
LOCAL_COMPONENT_SIGNAL_TEXT_RE = re.compile(r"^~?C0(?:[0-7]|X)X$")
LOCAL_HYPHEN_SIGNAL_TEXT_RE = re.compile(r"^~?[A-Z][A-Z0-9_]*(?:-[A-Z0-9]+)+$")
LOCAL_DOLLAR_NET_TEXT_RE = re.compile(r"^N\$[0-9]+$")
VERTICAL_SIGNAL_FRAGMENT_RE = re.compile(r"^(?:[A-Z0-9_]|-[A-Z0-9]+)$")
LATCH_D_PIN_LABEL_RE = re.compile(r"^[1-8]D$")
LATCH_Q_PIN_LABEL_RE = re.compile(r"^[1-8]Q$")
DATA_BUS_ROW_SIGNAL_RE = re.compile(r"^(DS|BL|D)([0-7])$")
PART_OR_VALUE_TEXT_RE = re.compile(r"^(?:SN)?74|^XC\d|^GAL\d|^PAL\d|PLC\d|DIP\d|REV\b|CARD\b")
TRACE_CUT_TEXT_RE = re.compile(r"^TC\d+$")
TRACE_CUT_ANNOTATION_RE = re.compile(r"^TRACE\s+CUT$", re.IGNORECASE)
WIRE_LINK_TEXT_RE = re.compile(r"^WIRE\s+LINK$", re.IGNORECASE)
SYNTHETIC_POWER_NET_GROUP_IDS = {"+5V": "PWR_5V", "GND": "PWR_GND"}


def _normalized_connector_pair(pair: object) -> tuple[str, str]:
    if isinstance(pair, dict):
        left = str(pair.get("from_refdes") or pair.get("left") or "").strip()
        right = str(pair.get("to_refdes") or pair.get("right") or "").strip()
    elif isinstance(pair, (list, tuple)) and len(pair) == 2:
        left = str(pair[0]).strip()
        right = str(pair[1]).strip()
    else:
        raise ValueError(f"invalid connector mate entry: {pair!r}")
    if not left or not right:
        raise ValueError(f"connector mate entry requires two refdes values: {pair!r}")
    return left, right


def _normalized_pin_mate(mate: object) -> dict[str, str]:
    if not isinstance(mate, dict):
        raise ValueError(f"invalid explicit pin mate entry: {mate!r}")
    required = ("from_refdes", "from_pin_number", "to_refdes", "to_pin_number")
    normalized = {key: str(mate.get(key) or "").strip() for key in required}
    missing = [key for key, value in normalized.items() if not value]
    if missing:
        raise ValueError(f"explicit pin mate is missing {', '.join(missing)}: {mate!r}")
    for key in ("source", "note"):
        if key in mate:
            normalized[key] = str(mate.get(key) or "").strip()
    return normalized


def load_extraction_config(config_path: Path = DEFAULT_EXTRACTION_CONFIG) -> dict[str, object]:
    """Load external schematic-reading hints that are not inferred from geometry."""
    path = config_path.resolve()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise FileNotFoundError(
            f"schematic extraction config not found: {path}. "
            "Pass --config or restore tools/extraction_config.json."
        ) from exc
    if not isinstance(raw, dict):
        raise ValueError(f"schematic extraction config must be a JSON object: {path}")

    direct_labels_raw = raw.get("static_ic_pin_net_labels", {})
    if not isinstance(direct_labels_raw, dict):
        raise ValueError("static_ic_pin_net_labels must be an object")
    direct_labels: dict[str, dict[str, str]] = {}
    for refdes, pins in direct_labels_raw.items():
        if not isinstance(pins, dict):
            raise ValueError(f"static_ic_pin_net_labels.{refdes} must be an object")
        direct_labels[str(refdes).strip()] = {
            str(pin).strip(): str(signal).strip()
            for pin, signal in pins.items()
            if str(pin).strip() and str(signal).strip()
        }

    equivalent_rules_raw = raw.get("static_equivalent_ic_pin_nets", [])
    if not isinstance(equivalent_rules_raw, list):
        raise ValueError("static_equivalent_ic_pin_nets must be an array")
    equivalent_rules: list[dict[str, object]] = []
    for rule in equivalent_rules_raw:
        if not isinstance(rule, dict):
            raise ValueError(f"invalid static equivalent IC pin-net rule: {rule!r}")
        refdes = str(rule.get("refdes") or "").strip()
        reference_refdes = str(rule.get("reference_refdes") or "").strip()
        if not refdes or not reference_refdes:
            raise ValueError(
                f"static equivalent rule requires refdes and reference_refdes: {rule!r}"
            )
        excluded_raw = rule.get("excluded_pins", [])
        if not isinstance(excluded_raw, list):
            raise ValueError(f"excluded_pins must be an array for {refdes}")
        equivalent_rules.append(
            {
                "refdes": refdes,
                "reference_refdes": reference_refdes,
                "excluded_pins": frozenset(
                    str(pin).strip() for pin in excluded_raw if str(pin).strip()
                ),
            }
        )

    connector_mates_raw = raw.get("connector_mates", [])
    if not isinstance(connector_mates_raw, list):
        raise ValueError("connector_mates must be an array")
    connector_mates = tuple(_normalized_connector_pair(pair) for pair in connector_mates_raw)

    explicit_pin_mates_raw = raw.get("explicit_pin_mates", [])
    if not isinstance(explicit_pin_mates_raw, list):
        raise ValueError("explicit_pin_mates must be an array")
    explicit_pin_mates = tuple(_normalized_pin_mate(mate) for mate in explicit_pin_mates_raw)

    return {
        "path": path,
        "connector_mates": connector_mates,
        "connector_refdes": frozenset(refdes for pair in connector_mates for refdes in pair),
        "explicit_pin_mates": explicit_pin_mates,
        "static_ic_pin_net_labels": direct_labels,
        "static_equivalent_ic_pin_nets": tuple(equivalent_rules),
    }


DEFAULT_EXTRACTION_CONFIG_DATA = load_extraction_config(DEFAULT_EXTRACTION_CONFIG)
STATIC_CONNECTOR_MATES: tuple[tuple[str, str], ...] = DEFAULT_EXTRACTION_CONFIG_DATA[
    "connector_mates"
]  # type: ignore[assignment]
STATIC_CONNECTOR_REFDES = DEFAULT_EXTRACTION_CONFIG_DATA["connector_refdes"]
STATIC_PIN_MATES: tuple[dict[str, str], ...] = DEFAULT_EXTRACTION_CONFIG_DATA["explicit_pin_mates"]  # type: ignore[assignment]
STATIC_IC_PIN_NET_LABELS: dict[str, dict[str, str]] = DEFAULT_EXTRACTION_CONFIG_DATA[
    "static_ic_pin_net_labels"
]  # type: ignore[assignment]
STATIC_EQUIVALENT_IC_PIN_NETS: tuple[dict[str, object], ...] = DEFAULT_EXTRACTION_CONFIG_DATA[
    "static_equivalent_ic_pin_nets"
]  # type: ignore[assignment]
BUS_ROW_LABEL_Y_TOLERANCE = 1.8
DEFAULT_BUS_CORNER_TOLERANCE = 2.4
STATIC_CONNECTOR_PIN_Y_WINDOW = 115.0
J5_CPU_CONNECTOR_PIN_Y_WINDOW = 225.0
J1_CPU_CONNECTOR_PIN_Y_WINDOW = 285.0
U64_FPGA_PIN_TEXT_Y_WINDOW = 215.0
U15_CPU_PIN_TEXT_X_WINDOW = (1358.0, 1423.0)
U15_CPU_PIN_TEXT_Y_EXTRA = 36.0
IC_VISIBLE_PIN_TEXT_BBOX_PAD = 12.0
IC_VISIBLE_PIN_TEXT_WIRE_DISTANCE = 6.0
LOCAL_COMPONENT_SIGNAL_LABEL_DISTANCE = 3.5
STATIC_CONNECTOR_PROJECTED_PIN_MAX_DISTANCE = 3.0
STATIC_CONNECTOR_LOCAL_PIN_STUB_Y_TOLERANCE = 2.7
STATIC_CONNECTOR_LOCAL_PIN_STUB_X_GAP = 18.0
STATIC_CONNECTOR_ISOLATED_STUB_MAX_LENGTH = 18.0
STATIC_J5_ROW_LABEL_Y_TOLERANCE = 2.0
STATIC_J5_POWER_LABEL_PIN_Y_TOLERANCE = 6.5
SYSTEM_SLOT_PIN_TEXT_BBOX = (400.0, 1320.0, 420.0, 1510.0)
SYSTEM_SLOT_PIN_MARKER_BBOX = (402.0, 1320.0, 416.0, 1510.0)
SYSTEM_SLOT_REF_DES = "SLOT"
SYSTEM_SLOT_LABEL_BBOX = (330.0, 1320.0, 380.0, 1510.0)
SYSTEM_SLOT_LABEL_DISTANCE = 70.0
REPRODUCED_IC_HORIZONTAL_PIN_ROW_TOLERANCE = 4.0
CACHE_CARD_LOWER_INFO_SOURCE_GROUP_ID = "N1315"
CACHE_CARD_LOWER_INFO_SOURCE_BBOX = (2172.06, 1478.46, 2369.58, 1604.82)
CACHE_CARD_LOWER_INFO_IGNORE_PAD = 10.0
CACHE_CARD_LOWER_INFO_IGNORE_BBOX = (
    CACHE_CARD_LOWER_INFO_SOURCE_BBOX[0] - CACHE_CARD_LOWER_INFO_IGNORE_PAD,
    CACHE_CARD_LOWER_INFO_SOURCE_BBOX[1] - CACHE_CARD_LOWER_INFO_IGNORE_PAD,
    CACHE_CARD_LOWER_INFO_SOURCE_BBOX[2] + CACHE_CARD_LOWER_INFO_IGNORE_PAD,
    CACHE_CARD_LOWER_INFO_SOURCE_BBOX[3] + CACHE_CARD_LOWER_INFO_IGNORE_PAD,
)
CACHE_CARD_SYMBOL_DETECTION_BBOX = (
    2140.0,
    650.0,
    2445.0,
    CACHE_CARD_LOWER_INFO_IGNORE_BBOX[1],
)
SCHEMATIC_IGNORE_AREAS: tuple[dict[str, object], ...] = (
    {
        "ignore_area_id": "cache_card_lower_info",
        "source_group_id": CACHE_CARD_LOWER_INFO_SOURCE_GROUP_ID,
        "source_bbox": CACHE_CARD_LOWER_INFO_SOURCE_BBOX,
        "bbox": CACHE_CARD_LOWER_INFO_IGNORE_BBOX,
        "pad": CACHE_CARD_LOWER_INFO_IGNORE_PAD,
        "reason": "Lower AE Cache Card information/options drawing; not electrical schematic connectivity.",
    },
)


@dataclass(frozen=True)
class Segment:
    segment_id: int
    path_index: int
    sub_index: int
    x1: float
    y1: float
    x2: float
    y2: float
    stroke: str
    stroke_width: float
    fill: str
    kind: str

    @property
    def length(self) -> float:
        return math.hypot(self.x2 - self.x1, self.y2 - self.y1)

    @property
    def bbox(self) -> tuple[float, float, float, float]:
        return (
            min(self.x1, self.x2),
            min(self.y1, self.y2),
            max(self.x1, self.x2),
            max(self.y1, self.y2),
        )

    @property
    def endpoints(self) -> tuple[tuple[float, float], tuple[float, float]]:
        return ((self.x1, self.y1), (self.x2, self.y2))

    @property
    def orientation(self) -> str:
        dx = abs(self.x2 - self.x1)
        dy = abs(self.y2 - self.y1)
        if dx < 0.03 and dy < 0.03:
            return "point"
        if dx < 0.03:
            return "vertical"
        if dy < 0.03:
            return "horizontal"
        return "diagonal"


@dataclass(frozen=True)
class Marker:
    marker_id: int
    path_index: int
    x: float
    y: float
    radius: float
    bbox: tuple[float, float, float, float]
    stroke: str
    stroke_width: float
    fill: str


class DisjointSet:
    def __init__(self, size: int) -> None:
        self.parent = list(range(size))
        self.rank = [0] * size

    def find(self, item: int) -> int:
        parent = self.parent[item]
        if parent != item:
            self.parent[item] = self.find(parent)
        return self.parent[item]

    def union(self, first: int, second: int) -> bool:
        root_a = self.find(first)
        root_b = self.find(second)
        if root_a == root_b:
            return False
        if self.rank[root_a] < self.rank[root_b]:
            root_a, root_b = root_b, root_a
        self.parent[root_b] = root_a
        if self.rank[root_a] == self.rank[root_b]:
            self.rank[root_a] += 1
        return True


def local_name(element: ET._Element) -> str:
    return ET.QName(element).localname


def norm(value: str | None) -> str:
    return (value or "").strip()


def rel(path: Path) -> str:
    try:
        return str(path.relative_to(REPO_ROOT))
    except ValueError:
        return str(path)


def parse_matrix(transform: str | None) -> tuple[float, float, float, float, float, float]:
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


def parse_float(value: str | None, default: float = 0.0) -> float:
    try:
        return float(value or default)
    except (TypeError, ValueError):
        return default


def layer(root: ET._Element, layer_id: str) -> ET._Element:
    matches = root.xpath(f'.//svg:g[@id="{layer_id}"]', namespaces=NS)
    if not matches:
        raise ValueError(f"Missing SVG layer: {layer_id}")
    return matches[0]


def has_extraction_layers(svg_path: Path) -> bool:
    stat = svg_path.stat()
    return _has_extraction_layers(svg_path, stat.st_ino, stat.st_mtime_ns, stat.st_size)


@lru_cache(maxsize=8)
def _has_extraction_layers(svg_path: Path, inode: int, mtime_ns: int, size: int) -> bool:
    """Avoid parsing unchanged SVGs on every visual target lookup."""
    del inode, mtime_ns, size
    parser = ET.XMLParser(resolve_entities=False, no_network=True, load_dtd=False)
    root = ET.parse(str(svg_path), parser).getroot()
    required = {"twgs-layer-connections", "twgs-layer-text", "twgs-layer-components"}
    found = {
        str(element.get("id"))
        for element in root.xpath(".//svg:g[@id]", namespaces=NS)
        if str(element.get("id")) in required
    }
    return required <= found


def prepare_extraction_input(input_path: Path, db_path: Path = DEFAULT_DB) -> Path:
    """Return a layered SVG ready for extraction.

    The public default is the clean schematic SSOT. Extraction itself needs the
    derived semantic layers and component-box overlay, so default SSOT input is
    deterministically expanded through the schematic artifact builder first.
    """

    source = input_path.resolve()
    if has_extraction_layers(source):
        return source
    if source == DEFAULT_INPUT.resolve():
        if DEFAULT_DERIVED_LAYERED_INPUT.is_file() and has_extraction_layers(
            DEFAULT_DERIVED_LAYERED_INPUT
        ):
            return DEFAULT_DERIVED_LAYERED_INPUT.resolve()
        from tools.build_schematic_artifacts import build_artifacts

        runtime_cache_dir = Path(os.environ.get("TWGS_CACHE_DIR", str(REPO_ROOT / ".tmp")))
        output_dir = runtime_cache_dir / "schematic-artifacts"
        work_dir = runtime_cache_dir / "schematic-artifacts-work"
        build_artifacts(db=db_path.resolve(), output_dir=output_dir, work_dir=work_dir)
        return (output_dir / "TWGS_schematic.layered.svg").resolve()
    raise ValueError(
        f"{source} has no schematic extraction layers. "
        "Run tools/build_schematic_artifacts.py or pass a layered SVG."
    )


def path_number_points(
    path: ET._Element,
    matrix: tuple[float, float, float, float, float, float],
) -> list[tuple[float, float]]:
    values = [float(value) for value in NUM_RE.findall(path.get("d") or "")]
    return [transform_point((x, y), matrix) for x, y in zip(values[0::2], values[1::2])]


def bbox_from_points(points: Iterable[tuple[float, float]]) -> tuple[float, float, float, float]:
    pts = list(points)
    if not pts:
        return (0.0, 0.0, 0.0, 0.0)
    xs = [point[0] for point in pts]
    ys = [point[1] for point in pts]
    return (min(xs), min(ys), max(xs), max(ys))


def parse_line_segments(
    d: str,
    matrix: tuple[float, float, float, float, float, float],
) -> list[tuple[tuple[float, float], tuple[float, float]]]:
    tokens = PATH_TOKEN_RE.findall(d)
    result: list[tuple[tuple[float, float], tuple[float, float]]] = []
    index = 0
    command = ""
    current_raw: tuple[float, float] | None = None
    current: tuple[float, float] | None = None
    subpath_start_raw: tuple[float, float] | None = None
    subpath_start: tuple[float, float] | None = None

    def is_command(token: str) -> bool:
        return len(token) == 1 and token.isalpha()

    def read_pair(offset: int) -> tuple[float, float]:
        return (float(tokens[offset]), float(tokens[offset + 1]))

    def cubic_point(
        p0: tuple[float, float],
        p1: tuple[float, float],
        p2: tuple[float, float],
        p3: tuple[float, float],
        t: float,
    ) -> tuple[float, float]:
        inv = 1.0 - t
        return (
            inv**3 * p0[0] + 3 * inv**2 * t * p1[0] + 3 * inv * t**2 * p2[0] + t**3 * p3[0],
            inv**3 * p0[1] + 3 * inv**2 * t * p1[1] + 3 * inv * t**2 * p2[1] + t**3 * p3[1],
        )

    def append_segment(first: tuple[float, float], second: tuple[float, float]) -> None:
        if distance(first, second) > 0.01:
            result.append((first, second))

    def relative_point(point: tuple[float, float]) -> tuple[float, float]:
        if current_raw is None:
            return point
        return (current_raw[0] + point[0], current_raw[1] + point[1])

    while index < len(tokens):
        token = tokens[index]
        if is_command(token):
            command = token
            index += 1
        if not command:
            index += 1
            continue

        if command in {"M", "m"}:
            first = True
            relative = command == "m"
            while index + 1 < len(tokens) and not is_command(tokens[index]):
                raw_x, raw_y = read_pair(index)
                if relative:
                    raw_x, raw_y = relative_point((raw_x, raw_y))
                point = transform_point((raw_x, raw_y), matrix)
                if first:
                    current_raw = (raw_x, raw_y)
                    current = point
                    subpath_start_raw = (raw_x, raw_y)
                    subpath_start = point
                    first = False
                else:
                    if current is not None:
                        append_segment(current, point)
                    current_raw = (raw_x, raw_y)
                    current = point
                index += 2
            command = "l" if relative else "L"
            continue

        if command in {"L", "l"}:
            relative = command == "l"
            while index + 1 < len(tokens) and not is_command(tokens[index]):
                raw_x, raw_y = read_pair(index)
                if relative:
                    raw_x, raw_y = relative_point((raw_x, raw_y))
                point = transform_point((raw_x, raw_y), matrix)
                if current is not None:
                    append_segment(current, point)
                current_raw = (raw_x, raw_y)
                current = point
                index += 2
            continue

        if command in {"C", "c"}:
            relative = command == "c"
            while index + 5 < len(tokens) and not is_command(tokens[index]):
                c1_x = float(tokens[index])
                c1_y = float(tokens[index + 1])
                c2_x = float(tokens[index + 2])
                c2_y = float(tokens[index + 3])
                end_x = float(tokens[index + 4])
                end_y = float(tokens[index + 5])
                if relative:
                    c1_x, c1_y = relative_point((c1_x, c1_y))
                    c2_x, c2_y = relative_point((c2_x, c2_y))
                    end_x, end_y = relative_point((end_x, end_y))
                end_point = transform_point((end_x, end_y), matrix)
                if current is not None:
                    control_1 = transform_point((c1_x, c1_y), matrix)
                    control_2 = transform_point((c2_x, c2_y), matrix)
                    control_length = (
                        distance(current, control_1)
                        + distance(control_1, control_2)
                        + distance(control_2, end_point)
                    )
                    sample_count = max(8, min(48, math.ceil(control_length / 4.0)))
                    previous = current
                    for step in range(1, sample_count + 1):
                        point = cubic_point(
                            current, control_1, control_2, end_point, step / sample_count
                        )
                        append_segment(previous, point)
                        previous = point
                current_raw = (end_x, end_y)
                current = end_point
                index += 6
            continue

        if command in {"Z", "z"}:
            if current is not None and subpath_start is not None:
                append_segment(current, subpath_start)
            current_raw = subpath_start_raw
            current = subpath_start
            command = ""
            continue

        index += 1

    return result


def connection_kind(stroke: str, stroke_width: float) -> str:
    compact = stroke.replace(" ", "").lower()
    if "0%,0%,50" in compact or stroke_width >= 20.0 or compact in {"#000080", "blue"}:
        return "bus_graphic"
    return "wire"


def green_wire_stroke(stroke: str) -> bool:
    compact = stroke.replace(" ", "").lower()
    return "0%,50.195312%,0%" in compact or compact in {"#008000", "green"}


def point_inside_bbox(
    point: tuple[float, float], bbox: tuple[float, float, float, float], pad: float = 0.0
) -> bool:
    x, y = point
    x1, y1, x2, y2 = bbox
    return x1 - pad <= x <= x2 + pad and y1 - pad <= y <= y2 + pad


def bbox_center(bbox: tuple[float, float, float, float]) -> tuple[float, float]:
    return ((bbox[0] + bbox[2]) / 2.0, (bbox[1] + bbox[3]) / 2.0)


def segment_center(segment: Segment) -> tuple[float, float]:
    return ((segment.x1 + segment.x2) / 2.0, (segment.y1 + segment.y2) / 2.0)


def point_in_schematic_ignore_area(point: tuple[float, float]) -> bool:
    return any(point_inside_bbox(point, area["bbox"]) for area in SCHEMATIC_IGNORE_AREAS)  # type: ignore[arg-type]


def bbox_center_in_schematic_ignore_area(bbox: tuple[float, float, float, float]) -> bool:
    return point_in_schematic_ignore_area(bbox_center(bbox))


def dotted_line_candidates(segments: list[Segment]) -> list[dict[str, object]]:
    candidates: list[dict[str, object]] = []

    def add_candidate(
        chain: list[Segment],
        endpoints: tuple[tuple[float, float], tuple[float, float]],
        span: float,
    ) -> None:
        if len(chain) < 8:
            return
        x1 = min(min(segment.x1, segment.x2) for segment in chain)
        y1 = min(min(segment.y1, segment.y2) for segment in chain)
        x2 = max(max(segment.x1, segment.x2) for segment in chain)
        y2 = max(max(segment.y1, segment.y2) for segment in chain)
        ink = sum(segment.length for segment in chain)
        coverage = ink / span if span > 0.0 else 1.0
        if span < 30.0 or not (0.3 <= coverage <= 0.78):
            return
        candidates.append(
            {
                "segment_ids": {segment.segment_id for segment in chain},
                "bbox": (x1, y1, x2, y2),
                "endpoints": endpoints,
            }
        )

    for orientation in ("horizontal", "vertical"):
        axis_groups: dict[float, list[Segment]] = defaultdict(list)
        for segment in segments:
            if segment.kind != "wire" or segment.orientation != orientation:
                continue
            if not green_wire_stroke(segment.stroke):
                continue
            if not (0.8 <= segment.length <= 6.2):
                continue
            axis = (
                (segment.y1 + segment.y2) / 2.0
                if orientation == "horizontal"
                else (segment.x1 + segment.x2) / 2.0
            )
            axis_groups[round(axis, 1)].append(segment)

        for _axis, axis_segments in axis_groups.items():
            axis_segments.sort(
                key=lambda segment: (
                    min(segment.x1, segment.x2)
                    if orientation == "horizontal"
                    else min(segment.y1, segment.y2)
                )
            )
            chain: list[Segment] = []
            previous_end: float | None = None

            def flush_chain() -> None:
                if not chain:
                    return
                x1 = min(min(segment.x1, segment.x2) for segment in chain)
                y1 = min(min(segment.y1, segment.y2) for segment in chain)
                x2 = max(max(segment.x1, segment.x2) for segment in chain)
                y2 = max(max(segment.y1, segment.y2) for segment in chain)
                span = (x2 - x1) if orientation == "horizontal" else (y2 - y1)
                if orientation == "horizontal":
                    endpoints = ((x1, (y1 + y2) / 2.0), (x2, (y1 + y2) / 2.0))
                else:
                    endpoints = (((x1 + x2) / 2.0, y1), ((x1 + x2) / 2.0, y2))
                add_candidate(chain, endpoints, span)

            for segment in axis_segments:
                start = (
                    min(segment.x1, segment.x2)
                    if orientation == "horizontal"
                    else min(segment.y1, segment.y2)
                )
                end = (
                    max(segment.x1, segment.x2)
                    if orientation == "horizontal"
                    else max(segment.y1, segment.y2)
                )
                gap = None if previous_end is None else start - previous_end
                if previous_end is None or gap <= 8.0:
                    chain.append(segment)
                else:
                    flush_chain()
                    chain = [segment]
                previous_end = end
            flush_chain()

    diagonal_groups: dict[tuple[float, float], list[tuple[float, float, Segment]]] = defaultdict(
        list
    )
    for segment in segments:
        if segment.kind != "wire" or segment.orientation != "diagonal":
            continue
        if not green_wire_stroke(segment.stroke):
            continue
        if not (0.8 <= segment.length <= 6.2):
            continue
        angle = math.atan2(segment.y2 - segment.y1, segment.x2 - segment.x1)
        while angle < 0.0:
            angle += math.pi
        while angle >= math.pi:
            angle -= math.pi
        angle = round(angle, 2)
        ux = math.cos(angle)
        uy = math.sin(angle)
        cx, cy = segment_center(segment)
        offset = round(((-uy * cx) + (ux * cy)) / 2.0) * 2.0
        projections = [(segment.x1 * ux + segment.y1 * uy), (segment.x2 * ux + segment.y2 * uy)]
        diagonal_groups[(angle, offset)].append((min(projections), max(projections), segment))

    for (angle, offset), axis_segments in diagonal_groups.items():
        ux = math.cos(angle)
        uy = math.sin(angle)
        axis_segments.sort(key=lambda row: row[0])
        chain: list[tuple[float, float, Segment]] = []
        previous_end: float | None = None

        def flush_diagonal_chain() -> None:
            if not chain:
                return
            min_projection = min(row[0] for row in chain)
            max_projection = max(row[1] for row in chain)
            endpoints = (
                (ux * min_projection - uy * offset, uy * min_projection + ux * offset),
                (ux * max_projection - uy * offset, uy * max_projection + ux * offset),
            )
            add_candidate([row[2] for row in chain], endpoints, max_projection - min_projection)

        for start, end, segment in axis_segments:
            gap = None if previous_end is None else start - previous_end
            if previous_end is None or gap <= 8.0:
                chain.append((start, end, segment))
            else:
                flush_diagonal_chain()
                chain = [(start, end, segment)]
            previous_end = end
        flush_diagonal_chain()
    return candidates


def candidate_endpoints_touch(
    first: dict[str, object], second: dict[str, object], tolerance: float = 6.5
) -> bool:
    first_endpoints = first["endpoints"]  # type: ignore[assignment]
    second_endpoints = second["endpoints"]  # type: ignore[assignment]
    return any(
        distance(first_point, second_point) <= tolerance
        for first_point in first_endpoints  # type: ignore[union-attr]
        for second_point in second_endpoints  # type: ignore[union-attr]
    )


def dotted_wire_link_segment_sets(
    root: ET._Element,
    segments: list[Segment],
) -> tuple[set[int], set[int], list[dict[str, object]]]:
    candidates = dotted_line_candidates(segments)
    if not candidates:
        return set(), set(), []
    try:
        texts = parse_text_nodes(root)
    except ValueError:
        texts = []
    wire_link_points = [
        (float(text_row["x"]), float(text_row["y"]))
        for text_row in texts
        if WIRE_LINK_TEXT_RE.match(str(text_row.get("text", "")))
    ]
    dsu = DisjointSet(len(candidates))
    for first_index, first in enumerate(candidates):
        for second_index in range(first_index + 1, len(candidates)):
            if candidate_endpoints_touch(first, candidates[second_index]):
                dsu.union(first_index, second_index)

    candidate_roots_with_wire_link = {
        dsu.find(index)
        for index, candidate in enumerate(candidates)
        if any(point_inside_bbox(point, candidate["bbox"], pad=80.0) for point in wire_link_points)  # type: ignore[arg-type]
    }
    wire_link_segment_ids: set[int] = set()
    ignored_segment_ids: set[int] = set()
    wire_link_candidates: list[dict[str, object]] = []
    for index, candidate in enumerate(candidates):
        segment_ids = set(candidate["segment_ids"])  # type: ignore[arg-type]
        if dsu.find(index) in candidate_roots_with_wire_link:
            wire_link_segment_ids.update(segment_ids)
            wire_link_candidates.append(candidate)
        else:
            ignored_segment_ids.update(segment_ids)
    return wire_link_segment_ids, ignored_segment_ids, wire_link_candidates


def synthetic_wire_link_segments(
    candidates: list[dict[str, object]],
) -> list[Segment]:
    segments: list[Segment] = []
    for index, candidate in enumerate(candidates):
        endpoints = candidate.get("endpoints")
        if not isinstance(endpoints, tuple) or len(endpoints) != 2:
            continue
        first, second = endpoints
        x1, y1 = first  # type: ignore[misc]
        x2, y2 = second  # type: ignore[misc]
        if not all(math.isfinite(float(value)) for value in (x1, y1, x2, y2)):
            continue
        segments.append(
            Segment(
                segment_id=-1,
                path_index=-1,
                sub_index=index,
                x1=float(x1),
                y1=float(y1),
                x2=float(x2),
                y2=float(y2),
                stroke="rgb(0%, 50.195312%, 0%)",
                stroke_width=6.0,
                fill="none",
                kind="wire",
            )
        )
    return segments


def reindex_segments(segments: list[Segment]) -> list[Segment]:
    return [
        Segment(
            segment_id=index,
            path_index=segment.path_index,
            sub_index=segment.sub_index,
            x1=segment.x1,
            y1=segment.y1,
            x2=segment.x2,
            y2=segment.y2,
            stroke=segment.stroke,
            stroke_width=segment.stroke_width,
            fill=segment.fill,
            kind=segment.kind,
        )
        for index, segment in enumerate(segments)
    ]


def extract_connection_geometry(
    root: ET._Element,
) -> tuple[list[Segment], list[Marker], dict[str, object]]:
    connection_layer = layer(root, "twgs-layer-connections")
    segments: list[Segment] = []
    markers: list[Marker] = []
    path_counts: Counter[str] = Counter()
    tag_counts = Counter(local_name(element) for element in connection_layer.iterdescendants())
    stroke_counts: Counter[str] = Counter()
    fill_counts: Counter[str] = Counter()
    width_counts: Counter[str] = Counter()

    for path_index, path in enumerate(connection_layer.xpath(".//svg:path", namespaces=NS)):
        fill = norm(path.get("fill"))
        stroke = norm(path.get("stroke"))
        stroke_width_raw = norm(path.get("stroke-width"))
        stroke_width = parse_float(stroke_width_raw)
        stroke_counts[stroke] += 1
        fill_counts[fill] += 1
        width_counts[stroke_width_raw] += 1
        matrix = parse_matrix(path.get("transform"))
        d = path.get("d") or ""
        command_key = "".join(sorted(set(re.findall(r"[A-Za-z]", d))))
        path_counts[command_key] += 1

        if fill and fill.lower() != "none":
            points = path_number_points(path, matrix)
            bbox = bbox_from_points(points)
            x1, y1, x2, y2 = bbox
            markers.append(
                Marker(
                    marker_id=len(markers),
                    path_index=path_index,
                    x=(x1 + x2) / 2.0,
                    y=(y1 + y2) / 2.0,
                    radius=max(x2 - x1, y2 - y1) / 2.0,
                    bbox=bbox,
                    stroke=stroke,
                    stroke_width=stroke_width,
                    fill=fill,
                )
            )
            continue

        for sub_index, (first, second) in enumerate(parse_line_segments(d, matrix)):
            kind = connection_kind(stroke, stroke_width)
            segments.append(
                Segment(
                    segment_id=len(segments),
                    path_index=path_index,
                    sub_index=sub_index,
                    x1=first[0],
                    y1=first[1],
                    x2=second[0],
                    y2=second[1],
                    stroke=stroke,
                    stroke_width=stroke_width,
                    fill=fill,
                    kind=kind,
                )
            )

    raw_line_segment_count = len(segments)
    (
        wire_link_dotted_segment_ids,
        ignored_dotted_segment_ids,
        wire_link_dotted_candidates,
    ) = dotted_wire_link_segment_sets(root, segments)
    wire_link_synthetic_segments = synthetic_wire_link_segments(
        wire_link_dotted_candidates,
    )
    ignored_area_segment_ids = {
        segment.segment_id
        for segment in segments
        if point_in_schematic_ignore_area(segment_center(segment))
    }
    ignored_dotted_segment_ids -= ignored_area_segment_ids
    ignored_area_marker_ids = {
        marker.marker_id
        for marker in markers
        if point_in_schematic_ignore_area((marker.x, marker.y))
    }
    if ignored_area_segment_ids:
        segments = [
            segment for segment in segments if segment.segment_id not in ignored_area_segment_ids
        ]
    if ignored_area_marker_ids:
        markers = [marker for marker in markers if marker.marker_id not in ignored_area_marker_ids]
    removed_dotted_segment_ids = ignored_dotted_segment_ids | wire_link_dotted_segment_ids
    if removed_dotted_segment_ids:
        segments = [
            segment for segment in segments if segment.segment_id not in removed_dotted_segment_ids
        ]
    segments.extend(wire_link_synthetic_segments)
    segments = reindex_segments(segments)

    summary = {
        "layer_id": "twgs-layer-connections",
        "tag_counts": dict(tag_counts),
        "path_command_sets": dict(path_counts),
        "stroke_counts": dict(stroke_counts),
        "fill_counts": dict(fill_counts),
        "stroke_width_counts": dict(width_counts),
        "raw_line_segment_count": raw_line_segment_count,
        "line_segment_count": len(segments),
        "ignored_schematic_area_segment_count": len(ignored_area_segment_ids),
        "ignored_schematic_area_marker_count": len(ignored_area_marker_ids),
        "schematic_ignore_areas": [
            {
                **area,
                "source_bbox": [round(value, 3) for value in area["source_bbox"]],  # type: ignore[index]
                "bbox": [round(value, 3) for value in area["bbox"]],  # type: ignore[index]
            }
            for area in SCHEMATIC_IGNORE_AREAS
        ],
        "ignored_dotted_green_segment_count": len(ignored_dotted_segment_ids),
        "wire_link_dotted_green_segment_count": len(wire_link_dotted_segment_ids),
        "wire_link_synthetic_segment_count": len(wire_link_synthetic_segments),
        "marker_count": len(markers),
        "segment_kind_counts": dict(Counter(segment.kind for segment in segments)),
        "segment_orientation_counts": dict(Counter(segment.orientation for segment in segments)),
    }
    return segments, markers, summary


def distance(first: tuple[float, float], second: tuple[float, float]) -> float:
    return math.hypot(first[0] - second[0], first[1] - second[1])


def expand_bbox(
    bbox: tuple[float, float, float, float],
    pad: float,
) -> tuple[float, float, float, float]:
    x1, y1, x2, y2 = bbox
    return (x1 - pad, y1 - pad, x2 + pad, y2 + pad)


def bboxes_overlap(
    first: tuple[float, float, float, float],
    second: tuple[float, float, float, float],
    pad: float = 0.0,
) -> bool:
    a1, b1, a2, b2 = expand_bbox(first, pad)
    c1, d1, c2, d2 = second
    return a1 <= c2 and c1 <= a2 and b1 <= d2 and d1 <= b2


def union_bbox(
    first: tuple[float, float, float, float] | None,
    second: tuple[float, float, float, float],
) -> tuple[float, float, float, float]:
    if first is None:
        return second
    return (
        min(first[0], second[0]),
        min(first[1], second[1]),
        max(first[2], second[2]),
        max(first[3], second[3]),
    )


def point_segment_distance(
    point: tuple[float, float],
    segment: Segment,
) -> tuple[float, float, tuple[float, float]]:
    px, py = point
    ax, ay = segment.x1, segment.y1
    bx, by = segment.x2, segment.y2
    dx = bx - ax
    dy = by - ay
    denom = dx * dx + dy * dy
    if denom <= 1e-9:
        return distance(point, (ax, ay)), 0.0, (ax, ay)
    t = ((px - ax) * dx + (py - ay) * dy) / denom
    clipped = min(1.0, max(0.0, t))
    nearest = (ax + clipped * dx, ay + clipped * dy)
    return distance(point, nearest), t, nearest


def almost_collinear(first: Segment, second: Segment, tolerance: float) -> bool:
    dx1 = first.x2 - first.x1
    dy1 = first.y2 - first.y1
    dx2 = second.x2 - second.x1
    dy2 = second.y2 - second.y1
    cross = abs(dx1 * dy2 - dy1 * dx2)
    scale = max(first.length * second.length, 1.0)
    if cross / scale > 0.02:
        return False
    return (
        point_segment_distance((second.x1, second.y1), first)[0] <= tolerance
        or point_segment_distance((second.x2, second.y2), first)[0] <= tolerance
        or point_segment_distance((first.x1, first.y1), second)[0] <= tolerance
        or point_segment_distance((first.x2, first.y2), second)[0] <= tolerance
    )


def collinear_overlap(first: Segment, second: Segment, tolerance: float) -> bool:
    if not almost_collinear(first, second, tolerance):
        return False
    if abs(first.x2 - first.x1) >= abs(first.y2 - first.y1):
        a = sorted((first.x1, first.x2))
        b = sorted((second.x1, second.x2))
    else:
        a = sorted((first.y1, first.y2))
        b = sorted((second.y1, second.y2))
    return max(a[0], b[0]) <= min(a[1], b[1]) + tolerance


def short_vertical_symbol_bridge(segment: Segment) -> bool:
    return (
        segment.kind == "wire"
        and segment.orientation == "vertical"
        and segment.length <= 7.0
        and abs(segment.stroke_width - 6.0) <= 0.2
    )


def tc_connector_segment_ids(
    segments: list[Segment],
    texts: list[dict[str, object]],
    max_distance: float = 18.0,
) -> set[int]:
    tc_points = [(x, y) for _label, x, y in trace_cut_bridge_points(texts)]
    if not tc_points:
        return set()
    result: set[int] = set()
    for segment in segments:
        if not short_vertical_symbol_bridge(segment):
            continue
        midpoint = ((segment.x1 + segment.x2) / 2.0, (segment.y1 + segment.y2) / 2.0)
        if any(distance(midpoint, point) <= max_distance for point in tc_points):
            result.add(segment.segment_id)
    return result


def trace_cut_bridge_points(texts: list[dict[str, object]]) -> list[tuple[str, float, float]]:
    points: list[tuple[str, float, float]] = []
    for text in texts:
        label = str(text.get("text") or "").strip().upper()
        if TRACE_CUT_TEXT_RE.fullmatch(label):
            points.append((label, float(text["x"]), float(text["y"])))
    return points


def trace_cut_symbol_points(
    texts: list[dict[str, object]],
    components: list[dict[str, object]] | None = None,
) -> list[tuple[str, float, float]]:
    points = trace_cut_bridge_points(texts)
    labels_from_text = {label for label, _x, _y in points}
    for component in components or []:
        refdes = str(component.get("refdes") or "").strip().upper()
        if not TRACE_CUT_TEXT_RE.fullmatch(refdes) or refdes in labels_from_text:
            continue
        bbox = component.get("bbox")
        if not isinstance(bbox, tuple):
            continue
        x1, y1, x2, y2 = bbox
        points.append((refdes, (x1 + x2) / 2.0, (y1 + y2) / 2.0))
    return points


def trace_cut_connector_bridge_records(
    root: ET._Element,
    segments: list[Segment],
    texts: list[dict[str, object]],
    tolerance: float,
    components: list[dict[str, object]] | None = None,
    max_segment_distance: float = 48.0,
    max_symbol_center_distance: float = 12.0,
    min_symbol_segment_count: int = 20,
) -> list[dict[str, object]]:
    tc_points = trace_cut_symbol_points(texts, components)
    if not tc_points:
        return []
    red_segments: list[Segment] = []
    for path_index, path in enumerate(root.xpath(".//svg:path", namespaces=NS)):
        stroke = norm(path.get("stroke")).replace(" ", "").lower()
        stroke_width = parse_float(path.get("stroke-width"))
        if "rgb(50.195312%,0%,0%)" not in stroke or not (4.5 <= stroke_width <= 10.0):
            continue
        matrix = parse_matrix(path.get("transform"))
        for sub_index, (first, second) in enumerate(
            parse_line_segments(path.get("d") or "", matrix)
        ):
            midpoint = ((first[0] + second[0]) / 2.0, (first[1] + second[1]) / 2.0)
            if not any(
                distance(midpoint, (x, y)) <= max_segment_distance for _label, x, y in tc_points
            ):
                continue
            red_segments.append(
                Segment(
                    segment_id=len(red_segments),
                    path_index=path_index,
                    sub_index=sub_index,
                    x1=first[0],
                    y1=first[1],
                    x2=second[0],
                    y2=second[1],
                    stroke=path.get("stroke") or "",
                    stroke_width=stroke_width,
                    fill=path.get("fill") or "",
                    kind="trace_cut_connector",
                )
            )
    if not red_segments:
        return []

    red_dsu = DisjointSet(len(red_segments))
    for first_index, first in enumerate(red_segments):
        for second_index in range(first_index + 1, len(red_segments)):
            if connection_reason(first, red_segments[second_index], tolerance):
                red_dsu.union(first_index, second_index)

    red_by_root: dict[int, list[int]] = defaultdict(list)
    for index in range(len(red_segments)):
        red_by_root[red_dsu.find(index)].append(index)

    red_components: list[dict[str, object]] = []
    for red_root, red_indices in red_by_root.items():
        bbox: tuple[float, float, float, float] | None = None
        for red_index in red_indices:
            bbox = union_bbox(bbox, red_segments[red_index].bbox)
        assert bbox is not None
        red_components.append(
            {
                "root": red_root,
                "indices": red_indices,
                "bbox": bbox,
                "center": ((bbox[0] + bbox[2]) / 2.0, (bbox[1] + bbox[3]) / 2.0),
            }
        )

    records: list[dict[str, object]] = []
    used_roots: set[int] = set()
    for label, x, y in tc_points:
        candidates = [
            (
                distance(component["center"], (x, y)),  # type: ignore[arg-type]
                int(component["root"]),
                component,
            )
            for component in red_components
            if len(component["indices"]) >= min_symbol_segment_count  # type: ignore[arg-type]
        ]
        candidates = [
            candidate for candidate in candidates if candidate[0] <= max_symbol_center_distance
        ]
        if not candidates:
            continue
        _dist, red_root, component = min(candidates, key=lambda item: (item[0], item[1]))
        if red_root in used_roots:
            continue
        used_roots.add(red_root)
        red_indices = component["indices"]  # type: ignore[assignment]
        touched: set[int] = set()
        for segment_index, segment in enumerate(segments):
            if segment.kind != "wire":
                continue
            for red_index in red_indices:
                if connection_reason(segment, red_segments[red_index], tolerance):
                    touched.add(segment_index)
                    break
        if len(touched) >= 2:
            ordered = sorted(touched)
            records.append(
                {
                    "label": label,
                    "x": round(x, 3),
                    "y": round(y, 3),
                    "red_root": red_root,
                    "red_segment_count": len(component["indices"]),  # type: ignore[arg-type]
                    "segment_indices": ordered,
                    "segment_ids": [segments[index].segment_id for index in ordered],
                }
            )
    return records


def trace_cut_connector_bridges(
    root: ET._Element,
    segments: list[Segment],
    texts: list[dict[str, object]],
    tolerance: float,
    components: list[dict[str, object]] | None = None,
    max_segment_distance: float = 48.0,
    max_symbol_center_distance: float = 12.0,
    min_symbol_segment_count: int = 20,
) -> list[set[int]]:
    return [
        set(int(index) for index in record.get("segment_indices", []))  # type: ignore[arg-type]
        for record in trace_cut_connector_bridge_records(
            root,
            segments,
            texts,
            tolerance,
            components=components,
            max_segment_distance=max_segment_distance,
            max_symbol_center_distance=max_symbol_center_distance,
            min_symbol_segment_count=min_symbol_segment_count,
        )
    ]


def append_trace_cut_pin_candidates(
    pins: list[dict[str, object]],
    components: list[dict[str, object]],
    segments: list[Segment],
    trace_cut_bridge_records: list[dict[str, object]],
) -> None:
    components_by_refdes = {
        str(component.get("refdes") or "").strip().upper(): component
        for component in components
        if TRACE_CUT_TEXT_RE.fullmatch(str(component.get("refdes") or "").strip().upper())
    }
    next_id = max((int(pin.get("pin_candidate_id") or -1) for pin in pins), default=-1) + 1
    seen = {
        (
            str(pin.get("refdes") or ""),
            str(pin.get("unit") or ""),
            str(pin.get("pin_number") or ""),
        )
        for pin in pins
    }
    for record in trace_cut_bridge_records:
        label = str(record.get("label") or "").strip().upper()
        component = components_by_refdes.get(label)
        if component is None:
            continue
        segment_indices = [
            int(index)
            for index in record.get("segment_indices", [])  # type: ignore[union-attr]
            if str(index).isdigit() and 0 <= int(index) < len(segments)
        ]
        if len(set(segment_indices)) != 2:
            continue
        center = (float(record.get("x") or 0.0), float(record.get("y") or 0.0))
        endpoints: list[tuple[float, float, int, tuple[float, float]]] = []
        for segment_index in sorted(set(segment_indices)):
            segment = segments[segment_index]
            _dist, _t, nearest = point_segment_distance(center, segment)
            endpoints.append((nearest[1], nearest[0], segment.segment_id, nearest))
        for pin_number, (_y, _x, segment_id, point) in zip(("1", "2"), sorted(endpoints)):
            key = (str(component["refdes"]), str(component["unit"]), pin_number)
            if key in seen:
                continue
            seen.add(key)
            pins.append(
                {
                    "pin_candidate_id": next_id,
                    "component_occurrence_id": component["component_occurrence_id"],
                    "refdes": component["refdes"],
                    "unit": component["unit"],
                    "symbol_label": component["symbol_label"],
                    "pin_number": pin_number,
                    "x": round(point[0], 3),
                    "y": round(point[1], 3),
                    "text_x": round(center[0], 3),
                    "text_y": round(center[1], 3),
                    "source": "synthetic_trace_cut_pin_from_closed_bridge",
                    "trace_cut_state": "closed",
                    "trace_cut_bridge_segment_id": segment_id,
                    "max_pin_distance": 1.5,
                }
            )
            next_id += 1


def ignore_short_bridge_endpoint_connection(
    endpoint_segment: Segment,
    target_segment: Segment,
    t: float,
    connecting_segment_ids: set[int] | None = None,
) -> bool:
    if connecting_segment_ids and endpoint_segment.segment_id in connecting_segment_ids:
        return False
    if not short_vertical_symbol_bridge(endpoint_segment):
        return False
    if target_segment.kind != "wire" or target_segment.orientation != "horizontal":
        return False
    return 0.04 < t < 0.96


def connection_reason(
    first: Segment,
    second: Segment,
    tolerance: float,
    connecting_segment_ids: set[int] | None = None,
) -> str | None:
    if not bboxes_overlap(first.bbox, second.bbox, tolerance):
        return None
    for point in first.endpoints:
        dist, t, _nearest = point_segment_distance(point, second)
        if dist <= tolerance and -0.02 <= t <= 1.02:
            if ignore_short_bridge_endpoint_connection(first, second, t, connecting_segment_ids):
                continue
            return "endpoint_to_segment"
    for point in second.endpoints:
        dist, t, _nearest = point_segment_distance(point, first)
        if dist <= tolerance and -0.02 <= t <= 1.02:
            if ignore_short_bridge_endpoint_connection(second, first, t, connecting_segment_ids):
                continue
            return "endpoint_to_segment"
    if collinear_overlap(first, second, tolerance):
        return "collinear_overlap"
    return None


def endpoint_gap_connection_reason(first: Segment, second: Segment, tolerance: float) -> str | None:
    """Bridge tiny endpoint gaps at bus chamfers without joining dashed spans."""
    if first.kind != "bus_graphic" or second.kind != "bus_graphic":
        return None
    if first.orientation == second.orientation and first.orientation != "diagonal":
        return None
    best = min(
        distance(first_point, second_point)
        for first_point in first.endpoints
        for second_point in second.endpoints
    )
    if 0.01 < best <= tolerance:
        return "bus_chamfer_endpoint_gap"
    return None


def segment_contact_point(
    first: Segment,
    second: Segment,
    tolerance: float,
) -> tuple[float, float] | None:
    candidates: list[tuple[float, tuple[float, float]]] = []
    for point in first.endpoints:
        dist, _t, nearest = point_segment_distance(point, second)
        if dist <= tolerance:
            candidates.append((dist, nearest))
    for point in second.endpoints:
        dist, _t, nearest = point_segment_distance(point, first)
        if dist <= tolerance:
            candidates.append((dist, nearest))
    if candidates:
        return sorted(candidates, key=lambda item: item[0])[0][1]
    if not collinear_overlap(first, second, tolerance):
        return None
    bbox = (
        max(first.bbox[0], second.bbox[0]),
        max(first.bbox[1], second.bbox[1]),
        min(first.bbox[2], second.bbox[2]),
        min(first.bbox[3], second.bbox[3]),
    )
    return ((bbox[0] + bbox[2]) / 2.0, (bbox[1] + bbox[3]) / 2.0)


def segment_endpoint_touches_other_interior(
    endpoint_segment: Segment,
    target_segment: Segment,
    tolerance: float,
    interior_distance: float = 5.0,
) -> bool:
    endpoint_margin = max(tolerance * 2.0, interior_distance)
    for point in endpoint_segment.endpoints:
        dist, t, nearest = point_segment_distance(point, target_segment)
        if dist > tolerance or not (-0.02 <= t <= 1.02):
            continue
        if (
            min(distance(nearest, endpoint) for endpoint in target_segment.endpoints)
            > endpoint_margin
        ):
            return True
    return False


def bus_endpoint_touches_continuing_wire(
    bus_segment: Segment,
    wire_segment: Segment,
    tolerance: float,
) -> bool:
    if bus_segment.kind != "bus_graphic" or wire_segment.kind != "wire":
        return False
    if not segment_endpoint_touches_other_interior(bus_segment, wire_segment, tolerance):
        return False
    return not segment_endpoint_touches_other_interior(wire_segment, bus_segment, tolerance)


def wire_endpoint_touches_bus_and_continues_through(
    bus_segment: Segment,
    wire_segment: Segment,
    segments: list[Segment],
    tolerance: float,
) -> bool:
    if bus_segment.kind != "bus_graphic" or wire_segment.kind != "wire":
        return False
    if not segment_endpoint_touches_other_interior(wire_segment, bus_segment, tolerance):
        return False

    def vector_away_from_endpoint(segment: Segment, endpoint_index: int) -> tuple[float, float]:
        endpoint = segment.endpoints[endpoint_index]
        other = segment.endpoints[1 - endpoint_index]
        return (other[0] - endpoint[0], other[1] - endpoint[1])

    def opposite_collinear(first: tuple[float, float], second: tuple[float, float]) -> bool:
        first_len = math.hypot(*first)
        second_len = math.hypot(*second)
        if first_len <= tolerance or second_len <= tolerance:
            return False
        cross = abs(first[0] * second[1] - first[1] * second[0]) / (first_len * second_len)
        dot = (first[0] * second[0] + first[1] * second[1]) / (first_len * second_len)
        return cross <= 0.05 and dot < -0.85

    bus_endpoint_margin = max(tolerance * 2.0, 5.0)
    for endpoint_index, endpoint in enumerate(wire_segment.endpoints):
        dist, t, contact = point_segment_distance(endpoint, bus_segment)
        if dist > tolerance or not (-0.02 <= t <= 1.02):
            continue
        if (
            min(distance(contact, bus_endpoint) for bus_endpoint in bus_segment.endpoints)
            <= bus_endpoint_margin
        ):
            continue
        wire_vector = vector_away_from_endpoint(wire_segment, endpoint_index)
        for other in segments:
            if other.segment_id == wire_segment.segment_id or other.kind != "wire":
                continue
            for other_endpoint_index, other_endpoint in enumerate(other.endpoints):
                if distance(other_endpoint, contact) > tolerance:
                    continue
                other_vector = vector_away_from_endpoint(other, other_endpoint_index)
                if opposite_collinear(wire_vector, other_vector):
                    return True
    return False


def interior_intersection(
    first: Segment,
    second: Segment,
    endpoint_margin: float = 0.04,
) -> tuple[float, float] | None:
    ax, ay = first.x1, first.y1
    bx, by = first.x2, first.y2
    cx, cy = second.x1, second.y1
    dx, dy = second.x2, second.y2
    rx = bx - ax
    ry = by - ay
    sx = dx - cx
    sy = dy - cy
    denom = rx * sy - ry * sx
    if abs(denom) < 1e-8:
        return None
    qpx = cx - ax
    qpy = cy - ay
    t = (qpx * sy - qpy * sx) / denom
    u = (qpx * ry - qpy * rx) / denom
    if endpoint_margin < t < 1.0 - endpoint_margin and endpoint_margin < u < 1.0 - endpoint_margin:
        return (ax + t * rx, ay + t * ry)
    return None


def junction_marker_at(
    point: tuple[float, float],
    markers: list[Marker],
    tolerance: float,
) -> Marker | None:
    for marker in markers:
        if marker.radius > 4.0:
            continue
        if distance(point, (marker.x, marker.y)) <= marker.radius + tolerance:
            return marker
    return None


def grid_cells(
    bbox: tuple[float, float, float, float],
    cell_size: float,
) -> Iterable[tuple[int, int]]:
    x1, y1, x2, y2 = bbox
    min_x = math.floor(x1 / cell_size)
    max_x = math.floor(x2 / cell_size)
    min_y = math.floor(y1 / cell_size)
    max_y = math.floor(y2 / cell_size)
    for cell_x in range(min_x, max_x + 1):
        for cell_y in range(min_y, max_y + 1):
            yield (cell_x, cell_y)


def build_segment_grid(
    segments: list[Segment],
    cell_size: float,
    pad: float = 0.0,
) -> dict[tuple[int, int], list[int]]:
    grid: dict[tuple[int, int], list[int]] = defaultdict(list)
    for index, segment in enumerate(segments):
        for cell in grid_cells(expand_bbox(segment.bbox, pad), cell_size):
            grid[cell].append(index)
    return grid


def apply_trace_cut_bridges(
    dsu: DisjointSet,
    segments: list[Segment],
    bridges: list[set[int]],
) -> None:
    for bridge in bridges:
        ordered = sorted(bridge)
        if len(ordered) < 2:
            continue
        first_index = ordered[0]
        for segment_index in ordered[1:]:
            dsu.union(first_index, segment_index)


def cluster_segments(
    segments: list[Segment],
    markers: list[Marker],
    tolerance: float,
    bus_corner_tolerance: float = DEFAULT_BUS_CORNER_TOLERANCE,
    connecting_segment_ids: set[int] | None = None,
    trace_cut_bridges: list[set[int]] | None = None,
) -> tuple[DisjointSet, list[dict[str, object]], list[dict[str, object]], list[dict[str, object]]]:
    dsu = DisjointSet(len(segments))
    search_tolerance = max(tolerance, bus_corner_tolerance)
    grid = build_segment_grid(segments, cell_size=24.0, pad=search_tolerance)
    seen_pairs: set[tuple[int, int]] = set()
    crossing_candidates: list[dict[str, object]] = []
    bus_tap_candidates: list[dict[str, object]] = []
    wire_bus_crossing_keys: set[tuple[int, float, float]] = set()
    crossing_count = 0

    for bucket in grid.values():
        for left_pos, first_index in enumerate(bucket):
            for second_index in bucket[left_pos + 1 :]:
                if first_index == second_index:
                    continue
                pair = (min(first_index, second_index), max(first_index, second_index))
                if pair in seen_pairs:
                    continue
                seen_pairs.add(pair)
                first = segments[first_index]
                second = segments[second_index]
                if not bboxes_overlap(first.bbox, second.bbox, search_tolerance):
                    continue
                reason = connection_reason(first, second, tolerance, connecting_segment_ids)
                if not reason and first.kind == second.kind == "bus_graphic":
                    reason = endpoint_gap_connection_reason(first, second, bus_corner_tolerance)
                if reason:
                    if first.kind == second.kind:
                        dsu.union(first_index, second_index)
                    else:
                        bus_segment = first if first.kind == "bus_graphic" else second
                        wire_segment = second if first.kind == "bus_graphic" else first
                        contact = segment_contact_point(bus_segment, wire_segment, tolerance)
                        wire_bus_crossing_note = ""
                        if bus_endpoint_touches_continuing_wire(
                            bus_segment, wire_segment, tolerance
                        ):
                            wire_bus_crossing_note = "Bus endpoint touches the interior of a continuing wire; treated as a crossing, not a bus tap."
                        elif wire_endpoint_touches_bus_and_continues_through(
                            bus_segment,
                            wire_segment,
                            segments,
                            tolerance,
                        ):
                            wire_bus_crossing_note = "Wire endpoint touches the interior of a bus, but the wire continues through that point; treated as a crossing, not a bus tap."
                        if wire_bus_crossing_note:
                            key = (
                                bus_segment.segment_id,
                                round(contact[0], 2) if contact else math.nan,
                                round(contact[1], 2) if contact else math.nan,
                            )
                            if key not in wire_bus_crossing_keys:
                                wire_bus_crossing_keys.add(key)
                                crossing_count += 1
                                if len(crossing_candidates) < 5000:
                                    crossing_candidates.append(
                                        {
                                            "segment_a": bus_segment.segment_id,
                                            "segment_b": wire_segment.segment_id,
                                            "kind_a": bus_segment.kind,
                                            "kind_b": wire_segment.kind,
                                            "x": round(contact[0], 2) if contact else "",
                                            "y": round(contact[1], 2) if contact else "",
                                            "note": wire_bus_crossing_note,
                                        }
                                    )
                            continue
                        bus_tap_candidates.append(
                            {
                                "bus_segment_id": bus_segment.segment_id,
                                "wire_segment_id": wire_segment.segment_id,
                                "reason": reason,
                                "x": round(contact[0], 3) if contact else "",
                                "y": round(contact[1], 3) if contact else "",
                            }
                        )
                    continue
                point = interior_intersection(first, second)
                if point is not None:
                    marker = junction_marker_at(point, markers, tolerance)
                    if marker is not None and first.kind == second.kind:
                        dsu.union(first_index, second_index)
                        continue
                    crossing_count += 1
                    if len(crossing_candidates) < 5000:
                        crossing_candidates.append(
                            {
                                "segment_a": first.segment_id,
                                "segment_b": second.segment_id,
                                "kind_a": first.kind,
                                "kind_b": second.kind,
                                "x": round(point[0], 2),
                                "y": round(point[1], 2),
                                "note": "Interior crossing has no filled junction marker nearby; not merged by dry-run.",
                            }
                        )

    if trace_cut_bridges:
        apply_trace_cut_bridges(dsu, segments, trace_cut_bridges)

    marker_associations: list[dict[str, object]] = []
    for marker in markers:
        candidate_segment_indices = set()
        search_bbox = expand_bbox(marker.bbox, max(tolerance, min(marker.radius + tolerance, 24.0)))
        for cell in grid_cells(search_bbox, 24.0):
            candidate_segment_indices.update(grid.get(cell, []))
        associated: list[int] = []
        for segment_index in sorted(candidate_segment_indices):
            segment = segments[segment_index]
            if segment.kind != "wire":
                continue
            center_distance, _t, _nearest = point_segment_distance((marker.x, marker.y), segment)
            endpoint_inside = any(
                distance(endpoint, (marker.x, marker.y)) <= marker.radius + tolerance
                for endpoint in segment.endpoints
            )
            small_marker_hit = marker.radius <= 3.5 and center_distance <= marker.radius + tolerance
            if endpoint_inside or small_marker_hit:
                associated.append(segment_index)
        if len(associated) > 1:
            first = associated[0]
            for other in associated[1:]:
                dsu.union(first, other)
        marker_associations.append(
            {
                "marker_id": marker.marker_id,
                "path_index": marker.path_index,
                "x": round(marker.x, 2),
                "y": round(marker.y, 2),
                "radius": round(marker.radius, 2),
                "associated_segment_ids": [segments[index].segment_id for index in associated],
                "associated_count": len(associated),
            }
        )

    if crossing_count > len(crossing_candidates):
        crossing_candidates.append(
            {
                "note": f"{crossing_count - len(crossing_candidates)} additional crossing candidates omitted from JSON cap.",
            }
        )
    return dsu, marker_associations, bus_tap_candidates, crossing_candidates


def text_layer_overbar_segments(text_layer: ET._Element) -> list[tuple[float, float, float]]:
    segments: list[tuple[float, float, float]] = []
    for path in text_layer.xpath(".//svg:path", namespaces=NS):
        stroke = norm(path.get("stroke")).replace(" ", "").lower()
        stroke_width = parse_float(path.get("stroke-width"))
        if "50.195312%" not in stroke or stroke_width < 4.0:
            continue
        matrix = parse_matrix(path.get("transform"))
        for first, second in parse_line_segments(path.get("d") or "", matrix):
            x1, y1 = first
            x2, y2 = second
            if abs(y1 - y2) > 0.2:
                continue
            length = abs(x2 - x1)
            if 4.0 <= length <= 90.0:
                segments.append((min(x1, x2), y1, max(x1, x2)))
    return segments


def text_has_overbar(
    value: str,
    x: float,
    y: float,
    font_size: float,
    overbar_segments: Iterable[tuple[float, float, float]],
) -> bool:
    estimated_width = max(font_size * len(value) * 0.45, font_size)
    min_y = y - max(4.5, font_size * 0.95)
    max_y = y + font_size * 0.25
    for x1, segment_y, x2 in overbar_segments:
        if not (min_y <= segment_y <= max_y):
            continue
        overlap = max(0.0, min(x + estimated_width, x2) - max(x, x1))
        required = min(estimated_width, x2 - x1) * 0.45
        starts_near = x1 <= x + font_size * 0.8
        covers_text = x2 >= x + estimated_width * 0.75
        if overlap >= required and starts_near and covers_text:
            return True
    return False


def parse_text_nodes(root: ET._Element) -> list[dict[str, object]]:
    text_layer = layer(root, "twgs-layer-text")
    overbar_segments = text_layer_overbar_segments(text_layer)
    texts: list[dict[str, object]] = []
    seen: set[tuple[str, float, float]] = set()
    for index, text_node in enumerate(text_layer.xpath(".//svg:text", namespaces=NS)):
        raw_value = "".join(text_node.itertext()).strip()
        if not raw_value:
            continue
        x = parse_float(text_node.get("x"))
        baseline_y = parse_float(text_node.get("y"))
        font_size = parse_float(text_node.get("font-size"), default=4.0)
        y = baseline_y - font_size / 2.0
        if point_in_schematic_ignore_area((x, y)):
            continue
        negated = text_has_overbar(raw_value, x, y, font_size, overbar_segments)
        value = f"~{raw_value}" if negated and not raw_value.startswith(("~", "/")) else raw_value
        key = (value, round(x, 3), round(y, 3))
        if key in seen:
            continue
        seen.add(key)
        texts.append(
            {
                "text_id": len(texts),
                "source_index": index,
                "text": value,
                "raw_text": raw_value,
                "negated": negated,
                "x": round(x, 3),
                "y": round(y, 3),
                "baseline_y": round(baseline_y, 3),
                "font_size": round(font_size, 3),
                "synthetic": text_node.get("data-synthetic") == "1",
            }
        )
    return merge_stacked_digit_texts(texts)


def merge_stacked_digit_texts(texts: list[dict[str, object]]) -> list[dict[str, object]]:
    by_column: dict[tuple[float, float], list[dict[str, object]]] = defaultdict(list)
    for text in texts:
        value = str(text.get("text") or "").strip()
        if len(value) != 1 or not value.isdigit() or text.get("negated"):
            continue
        by_column[
            (round(float(text["x"]), 2), round(float(text.get("font_size") or 0.0), 2))
        ].append(text)

    suppressed: set[int] = set()
    merged: list[dict[str, object]] = []
    for (_x, font_size), column in by_column.items():
        sorted_column = sorted(column, key=lambda text: float(text["y"]))
        index = 0
        while index < len(sorted_column) - 1:
            chain = [sorted_column[index]]
            while index + 1 < len(sorted_column):
                current = sorted_column[index]
                candidate = sorted_column[index + 1]
                gap = float(candidate["y"]) - float(current["y"])
                if not (1.0 <= gap <= max(3.4, font_size * 0.9)):
                    break
                chain.append(candidate)
                index += 1
            if len(chain) >= 2:
                value = "".join(
                    str(text["text"])
                    for text in sorted(chain, key=lambda text: float(text["y"]), reverse=True)
                )
                x = sum(float(text["x"]) for text in chain) / len(chain)
                y = sum(float(text["y"]) for text in chain) / len(chain)
                for text in chain:
                    suppressed.add(int(text["text_id"]))
                merged.append(
                    {
                        "text_id": -1,
                        "source_index": -1,
                        "text": value,
                        "raw_text": value,
                        "negated": False,
                        "x": round(x, 3),
                        "y": round(y, 3),
                        "baseline_y": round(y + font_size / 2.0, 3),
                        "font_size": round(font_size, 3),
                        "synthetic": True,
                        "synthetic_reason": "stacked_digit_pin_text",
                    }
                )
            index += 1

    result = [text for text in texts if int(text["text_id"]) not in suppressed]
    for text in merged:
        text["text_id"] = len(result)
        result.append(text)
    return result


def parse_components(root: ET._Element) -> list[dict[str, object]]:
    components: list[dict[str, object]] = []
    component_groups = root.xpath(
        './/svg:g[contains(concat(" ", normalize-space(@class), " "), " twgs-current-component-box ")]',
        namespaces=NS,
    )
    for group in component_groups:
        rects = group.xpath("./svg:rect", namespaces=NS)
        if not rects:
            continue
        rect = rects[0]
        pins_raw = (group.get("data-pins") or "").strip()
        pins = (
            []
            if not pins_raw or pins_raw == "-"
            else [part.strip() for part in pins_raw.split(",") if part.strip()]
        )
        x = parse_float(rect.get("x"))
        y = parse_float(rect.get("y"))
        width = parse_float(rect.get("width"))
        height = parse_float(rect.get("height"))
        bbox = (x, y, x + width, y + height)
        if bbox_center_in_schematic_ignore_area(bbox):
            continue
        components.append(
            {
                "component_occurrence_id": len(components),
                "refdes": group.get("data-refdes") or "",
                "unit": group.get("data-unit") or "",
                "symbol_label": group.get("data-symbol-label") or "",
                "pins": pins,
                "bbox": bbox,
                "x": round(x, 2),
                "y": round(y, 2),
                "width": round(width, 2),
                "height": round(height, 2),
                "component_source": group.get("data-source") or "current_component_box_layer",
            }
        )
    return components


def load_expected_ic_pin_catalog(db_path: Path) -> dict[str, dict[str, object]]:
    if not db_path.is_file():
        return {}
    conn = sqlite3.connect(str(db_path))
    try:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            """
            SELECT
              c.refdes,
              c.category,
              c.family_or_type,
              cp.pin_number,
              cp.pin_label,
              cp.package_pin_name,
              CASE
                WHEN pt.connectivity_state = 'no_connect'
                  OR EXISTS (
                    SELECT 1
                    FROM schematic_unconnected_pin_allowlist AS supa
                    WHERE supa.status = 'active'
                      AND supa.required_pin = c.refdes || '.' || cp.pin_number
                  )
                  THEN 'no_connect'
                ELSE COALESCE(pt.connectivity_state, '')
              END AS connectivity_state
            FROM components AS c
            INNER JOIN component_pins AS cp ON cp.component_id = c.component_id
            LEFT JOIN pin_truth AS pt ON pt.component_pin_id = cp.component_pin_id
            WHERE c.status = 'active' AND c.category IN ('ic', 'transistor', 'oscillator', 'diode')
            ORDER BY c.refdes, CAST(cp.pin_number AS INTEGER), cp.pin_number
            """
        ).fetchall()
    finally:
        conn.close()
    catalog: dict[str, dict[str, object]] = {}
    for row in rows:
        refdes = str(row["refdes"] or "").strip().upper()
        if not refdes:
            continue
        entry = catalog.setdefault(
            refdes,
            {
                "refdes": refdes,
                "category": str(row["category"] or "").strip(),
                "family_or_type": str(row["family_or_type"] or "").strip(),
                "pins": [],
                "pin_labels": {},
            },
        )
        pins = entry["pins"]
        assert isinstance(pins, list)
        pin_number = str(row["pin_number"])
        pins.append(pin_number)
        pin_labels = entry["pin_labels"]
        assert isinstance(pin_labels, dict)
        pin_labels[pin_number] = {
            "pin_label": str(row["pin_label"] or "").strip(),
            "package_pin_name": str(row["package_pin_name"] or "").strip(),
            "connectivity_state": str(row["connectivity_state"] or "").strip(),
        }
    for entry in catalog.values():
        pins = sorted(set(str(pin) for pin in entry["pins"]), key=pin_number_sort_key)  # type: ignore[index]
        entry["pins"] = pins
    return catalog


def expected_connector_pins(
    expected_connector_catalog: dict[str, list[str]] | None,
    refdes: str,
) -> list[str]:
    if not expected_connector_catalog:
        return []
    return list(expected_connector_catalog.get(refdes.strip().upper(), []))


def likely_ic_body_cluster(cluster: dict[str, object]) -> bool:
    x1, y1, x2, y2 = cluster["bbox"]  # type: ignore[misc]
    width = float(x2) - float(x1)
    height = float(y2) - float(y1)
    segment_count = int(cluster["segment_count"])
    return width >= 16.0 and height >= 18.0 and segment_count >= 8


def numeric_pin_texts_in_bbox(
    texts: list[dict[str, object]],
    bbox: tuple[float, float, float, float],
) -> list[dict[str, object]]:
    return sorted(
        (
            text
            for text in texts
            if PIN_TEXT_RE.match(str(text.get("text") or "").strip())
            and not fragmented_ic_pin_text(text, texts)
            and point_in_bbox((float(text["x"]), float(text["y"])), bbox, pad=0.0)
        ),
        key=lambda text: (float(text["y"]), float(text["x"]), str(text.get("text") or "")),
    )


def reproduced_stacked_memory_components(
    texts: list[dict[str, object]],
    expected_ic_catalog: dict[str, dict[str, object]],
    vector_symbol_boxes: list[dict[str, object]],
    start_occurrence_id: int,
) -> list[dict[str, object]]:
    memory_refs = {
        refdes for refdes in expected_ic_catalog if STACKED_MEMORY_REFDES_RE.match(refdes)
    }
    if not memory_refs:
        return []
    reproduced: list[dict[str, object]] = []
    used_bands: list[tuple[float, float]] = []
    ref_texts = [
        text for text in texts if str(text.get("text") or "").strip().upper() in memory_refs
    ]
    for ref_text in sorted(ref_texts, key=lambda text: (float(text["y"]), float(text["x"]))):
        refdes = str(ref_text.get("text") or "").strip().upper()
        label_x = float(ref_text["x"])
        label_y = float(ref_text["y"])
        if any(low <= label_y <= high for low, high in used_bands):
            continue
        type_candidates = [
            text
            for text in texts
            if text is not ref_text
            and STACKED_MEMORY_TYPE_TEXT_RE.match(
                str(text.get("raw_text") or text.get("text") or "").strip().upper()
            )
            and abs(float(text["x"]) - label_x) <= 42.0
            and 24.0 <= float(text["y"]) - label_y <= 135.0
        ]
        if not type_candidates:
            continue
        type_text = min(
            type_candidates,
            key=lambda text: (float(text["y"]) - label_y, abs(float(text["x"]) - label_x)),
        )
        type_y = float(type_text["y"])
        candidate_bbox = (label_x - 78.0, label_y - 8.0, label_x + 78.0, type_y + 8.0)
        pin_texts = numeric_pin_texts_in_bbox(texts, candidate_bbox)
        if len(pin_texts) < 8:
            continue
        pin_numbers = {str(text.get("text") or "").strip() for text in pin_texts}
        expected_pins = set(str(pin) for pin in expected_ic_catalog[refdes]["pins"])  # type: ignore[index]
        if len(pin_numbers & expected_pins) < 8:
            continue
        body_boxes = [
            box
            for box in vector_symbol_boxes
            if bboxes_overlap(tuple(box["body_bbox"]), candidate_bbox, pad=4.0)  # type: ignore[arg-type]
            and label_y - 12.0 <= float(box["center"][1]) <= type_y + 12.0  # type: ignore[index]
            and likely_ic_body_cluster(
                {
                    "bbox": tuple(box["body_bbox"]),  # type: ignore[arg-type]
                    "segment_count": box.get("segment_count", 0),
                }
            )
        ]
        if not body_boxes:
            continue
        xs = [label_x, float(type_text["x"]), *(float(text["x"]) for text in pin_texts)]
        ys = [label_y, type_y, *(float(text["y"]) for text in pin_texts)]
        for box in body_boxes:
            x1, y1, x2, y2 = box["body_bbox"]  # type: ignore[misc]
            xs.extend([float(x1), float(x2)])
            ys.extend([float(y1), float(y2)])
        bbox = (min(xs) - 6.0, min(ys) - 6.0, max(xs) + 6.0, max(ys) + 6.0)
        if bbox_center_in_schematic_ignore_area(bbox):
            continue
        used_bands.append((bbox[1], bbox[3]))
        reproduced.append(
            {
                "component_occurrence_id": start_occurrence_id + len(reproduced),
                "refdes": refdes,
                "unit": "",
                "symbol_label": refdes,
                "pins": sorted(expected_pins, key=pin_number_sort_key),
                "bbox": bbox,
                "x": round(bbox[0], 2),
                "y": round(bbox[1], 2),
                "width": round(bbox[2] - bbox[0], 2),
                "height": round(bbox[3] - bbox[1], 2),
                "component_source": "reproduced_svg_ic_geometry",
                "pin_inference_source": "reproduced_svg_ic_geometry",
                "type_text": str(type_text.get("raw_text") or type_text.get("text") or "").strip(),
                "vector_symbol_box_ids": [
                    str(box.get("vector_symbol_box_id") or "") for box in body_boxes
                ],
            }
        )
    return reproduced


def point_in_any_vector_pin_zone(
    point: tuple[float, float],
    box: dict[str, object],
    pad: float = 1.5,
    zone_key: str = "pin_zones",
) -> bool:
    for zone in box.get(zone_key, []):
        if not isinstance(zone, dict):
            continue
        bbox = zone.get("bbox")
        if not isinstance(bbox, list):
            continue
        if point_in_bbox(point, tuple(float(value) for value in bbox), pad=pad):  # type: ignore[arg-type]
            return True
    return False


def point_in_vector_symbol_pin_region(
    point: tuple[float, float],
    box: dict[str, object],
    body_pad: float = 1.5,
) -> bool:
    body_bbox = tuple(float(value) for value in box["body_bbox"])  # type: ignore[arg-type]
    return point_in_bbox(point, body_bbox, pad=body_pad)


def expected_pins_for_unit(catalog: dict[str, object], unit: str) -> set[str]:
    if not unit or len(unit) != 1 or not unit.isalpha():
        return set(str(pin) for pin in catalog.get("pins", []))
    unit_index = str(ord(unit.upper()) - ord("A") + 1)
    pin_labels = catalog.get("pin_labels")
    if not isinstance(pin_labels, dict):
        return set(str(pin) for pin in catalog.get("pins", []))
    pins = {
        str(pin_number)
        for pin_number, label_info in pin_labels.items()
        if isinstance(label_info, dict)
        and any(
            str(label_info.get(key) or "").strip().upper().lstrip("/~").startswith(unit_index)
            for key in ("pin_label", "package_pin_name")
        )
    }
    return pins or set(str(pin) for pin in catalog.get("pins", []))


def reproduced_unit_components_from_vector_boxes(
    texts: list[dict[str, object]],
    expected_ic_catalog: dict[str, dict[str, object]],
    vector_symbol_boxes: list[dict[str, object]],
    start_occurrence_id: int,
) -> list[dict[str, object]]:
    reproduced: list[dict[str, object]] = []
    used_labels: set[tuple[str, float, float]] = set()
    for label_text in sorted(texts, key=lambda text: (float(text["y"]), float(text["x"]))):
        label = str(label_text.get("text") or "").strip().upper()
        match = IC_UNIT_LABEL_RE.fullmatch(label)
        if not match:
            continue
        refdes, unit = match.groups()
        catalog = expected_ic_catalog.get(refdes)
        if not catalog:
            continue
        label_point = (float(label_text["x"]), float(label_text["y"]))
        candidate_boxes = [
            box
            for box in vector_symbol_boxes
            if point_in_bbox(
                label_point, tuple(float(value) for value in box["body_bbox"]), pad=8.0
            )  # type: ignore[arg-type]
            and likely_ic_body_cluster(
                {
                    "bbox": tuple(box["body_bbox"]),  # type: ignore[arg-type]
                    "segment_count": box.get("segment_count", 0),
                }
            )
        ]
        if not candidate_boxes:
            continue
        box = min(
            candidate_boxes,
            key=lambda candidate: distance(
                label_point,
                (float(candidate["center"][0]), float(candidate["center"][1])),  # type: ignore[index]
            ),
        )
        body_bbox = tuple(float(value) for value in box["body_bbox"])  # type: ignore[arg-type]
        all_expected_pins = set(str(pin) for pin in catalog.get("pins", []))
        visible_region_pin_texts = [
            text
            for text in texts
            if str(text.get("text") or "").strip() in all_expected_pins
            and PIN_TEXT_RE.match(str(text.get("text") or "").strip())
            and not fragmented_ic_pin_text(text, texts)
            and point_in_vector_symbol_pin_region((float(text["x"]), float(text["y"])), box)
        ]
        pin_numbers = sorted(
            {str(text.get("text") or "").strip() for text in visible_region_pin_texts},
            key=pin_number_sort_key,
        )
        if not pin_numbers:
            continue
        label_identity = text_identity(label_text)
        if label_identity in used_labels:
            continue
        used_labels.add(label_identity)
        x1, y1, x2, y2 = body_bbox
        bbox = (x1, y1, x2, y2)
        reproduced.append(
            {
                "component_occurrence_id": start_occurrence_id + len(reproduced),
                "refdes": refdes,
                "unit": unit,
                "symbol_label": label,
                "pins": pin_numbers,
                "bbox": bbox,
                "x": round(bbox[0], 2),
                "y": round(bbox[1], 2),
                "width": round(bbox[2] - bbox[0], 2),
                "height": round(bbox[3] - bbox[1], 2),
                "component_source": "reproduced_svg_unit_geometry",
                "pin_inference_source": "reproduced_svg_unit_geometry",
                "vector_symbol_box_ids": [str(box.get("vector_symbol_box_id") or "")],
            }
        )
    return reproduced


def reproduced_single_symbol_components_from_vector_boxes(
    texts: list[dict[str, object]],
    expected_ic_catalog: dict[str, dict[str, object]],
    vector_symbol_boxes: list[dict[str, object]],
    start_occurrence_id: int,
) -> list[dict[str, object]]:
    reproduced: list[dict[str, object]] = []
    for label_text in sorted(texts, key=lambda text: (float(text["y"]), float(text["x"]))):
        refdes = str(label_text.get("text") or "").strip().upper()
        if not IC_REFDES_RE.fullmatch(refdes) or IC_UNIT_LABEL_RE.fullmatch(refdes):
            continue
        if STACKED_MEMORY_REFDES_RE.match(refdes):
            continue
        catalog = expected_ic_catalog.get(refdes)
        if not catalog:
            continue
        label_point = (float(label_text["x"]), float(label_text["y"]))
        candidate_boxes = [
            box
            for box in vector_symbol_boxes
            if point_in_bbox(
                label_point, tuple(float(value) for value in box["body_bbox"]), pad=8.0
            )  # type: ignore[arg-type]
            and likely_ic_body_cluster(
                {
                    "bbox": tuple(box["body_bbox"]),  # type: ignore[arg-type]
                    "segment_count": box.get("segment_count", 0),
                }
            )
        ]
        if not candidate_boxes:
            continue
        expected_pins = set(str(pin) for pin in catalog.get("pins", []))
        best: tuple[int, float, dict[str, object], list[str]] | None = None
        for box in candidate_boxes:
            pin_numbers = sorted(
                {
                    str(text.get("text") or "").strip()
                    for text in texts
                    if str(text.get("text") or "").strip() in expected_pins
                    and PIN_TEXT_RE.match(str(text.get("text") or "").strip())
                    and not fragmented_ic_pin_text(text, texts)
                    and point_in_vector_symbol_pin_region(
                        (float(text["x"]), float(text["y"])), box, body_pad=2.0
                    )
                },
                key=pin_number_sort_key,
            )
            if len(pin_numbers) < 2:
                continue
            score = (
                len(pin_numbers),
                -distance(
                    label_point,
                    (float(box["center"][0]), float(box["center"][1])),  # type: ignore[index]
                ),
                box,
                pin_numbers,
            )
            if best is None or score[:2] > best[:2]:
                best = score
        if best is None:
            continue
        _pin_count, _score, box, pin_numbers = best
        body_bbox = tuple(float(value) for value in box["body_bbox"])  # type: ignore[arg-type]
        pin_labels = catalog.get("pin_labels")
        synthetic_nc_pins: list[dict[str, object]] = []
        if isinstance(pin_labels, dict):
            for pin_number, label_info in sorted(
                pin_labels.items(), key=lambda item: pin_number_sort_key(item[0])
            ):
                pin_number = str(pin_number)
                if pin_number in pin_numbers:
                    continue
                if pin_label_is_no_connect(label_info):
                    synthetic_nc_pins.append(
                        {"pin_number": pin_number, "label": no_connect_pin_label(label_info)}
                    )
                    pin_numbers.append(pin_number)
            pin_numbers = sorted(set(pin_numbers), key=pin_number_sort_key)
        x1, y1, x2, y2 = body_bbox
        reproduced.append(
            {
                "component_occurrence_id": start_occurrence_id + len(reproduced),
                "refdes": refdes,
                "unit": "",
                "symbol_label": refdes,
                "pins": pin_numbers,
                "bbox": body_bbox,
                "x": round(x1, 2),
                "y": round(y1, 2),
                "width": round(x2 - x1, 2),
                "height": round(y2 - y1, 2),
                "component_source": "reproduced_svg_single_geometry",
                "pin_inference_source": "reproduced_svg_single_geometry",
                "vector_symbol_box_ids": [str(box.get("vector_symbol_box_id") or "")],
                "synthetic_nc_pins": synthetic_nc_pins,
            }
        )
    return reproduced


def add_reproduced_ic_components(
    root: ET._Element,
    texts: list[dict[str, object]],
    components: list[dict[str, object]],
    expected_ic_catalog: dict[str, dict[str, object]],
    vector_symbol_boxes: list[dict[str, object]],
) -> list[dict[str, object]]:
    # Idempotency: drop any previously reproduced boxes that were baked into the
    # input SVG. Those baked boxes are a lossy snapshot (pin numbers, no pin
    # geometry); reproduction below regenerates them with full geometry from the
    # vector symbol boxes. Keeping the baked copies would double-count components
    # (and starve net extraction of pin geometry), so the reproduction step must
    # always run against the non-reproduced base.
    base_components = [
        component
        for component in components
        if not str(component.get("component_source") or "").startswith("reproduced_svg_")
    ]
    reproduced_memory = reproduced_stacked_memory_components(
        texts,
        expected_ic_catalog,
        vector_symbol_boxes,
        start_occurrence_id=len(components),
    )
    reproduced_units = reproduced_unit_components_from_vector_boxes(
        texts,
        expected_ic_catalog,
        vector_symbol_boxes,
        start_occurrence_id=len(components) + len(reproduced_memory),
    )
    reproduced_single = reproduced_single_symbol_components_from_vector_boxes(
        texts,
        expected_ic_catalog,
        vector_symbol_boxes,
        start_occurrence_id=len(components) + len(reproduced_memory) + len(reproduced_units),
    )
    return [*base_components, *reproduced_memory, *reproduced_units, *reproduced_single]


def point_in_bbox(
    point: tuple[float, float],
    bbox: tuple[float, float, float, float],
    pad: float = 0.0,
) -> bool:
    x, y = point
    x1, y1, x2, y2 = expand_bbox(bbox, pad)
    return x1 <= x <= x2 and y1 <= y <= y2


def schematic_symbol_type(refdes: str) -> str:
    upper = refdes.strip().upper()
    if TRACE_CUT_TEXT_RE.fullmatch(upper):
        return "trace_cut"
    if re.fullmatch(r"C\d+[A-Z]?", upper):
        return "capacitor"
    return ""


def visible_symbol_label(
    component: dict[str, object],
    texts: list[dict[str, object]],
    symbol_type: str,
    pad: float = 8.0,
) -> str:
    bbox = component.get("bbox")
    if not isinstance(bbox, tuple):
        return ""
    refdes = str(component.get("refdes") or "").strip().upper()
    matcher = TRACE_CUT_TEXT_RE if symbol_type == "trace_cut" else re.compile(r"^C\d+[A-Z]?$")
    candidates: list[tuple[float, str]] = []
    cx = (bbox[0] + bbox[2]) / 2.0
    cy = (bbox[1] + bbox[3]) / 2.0
    for text in texts:
        label = str(text.get("raw_text") or text.get("text") or "").strip().upper()
        if not matcher.fullmatch(label):
            continue
        if refdes and label != refdes:
            continue
        point = (float(text.get("x") or 0.0), float(text.get("y") or 0.0))
        if not point_in_bbox(point, bbox, pad):
            continue
        candidates.append((distance(point, (cx, cy)), label))
    if not candidates:
        return ""
    return min(candidates, key=lambda item: (item[0], item[1]))[1]


def bridge_segment_ids_for_symbol(
    component: dict[str, object],
    segments: list[Segment],
    trace_cut_bridges: list[set[int]],
    pad: float = 3.0,
) -> list[int]:
    bbox = component.get("bbox")
    if not isinstance(bbox, tuple):
        return []
    segment_ids: set[int] = set()
    for bridge in trace_cut_bridges:
        bridge_touches_symbol = False
        for segment_index in bridge:
            if not 0 <= segment_index < len(segments):
                continue
            segment = segments[segment_index]
            if bboxes_overlap(expand_bbox(bbox, pad), segment.bbox):
                bridge_touches_symbol = True
                break
        if not bridge_touches_symbol:
            continue
        for segment_index in bridge:
            if 0 <= segment_index < len(segments):
                segment_ids.add(segments[segment_index].segment_id)
    return sorted(segment_ids)


def red_component_symbol_path(path: ET._Element) -> bool:
    stroke = norm(path.get("stroke")).replace(" ", "").lower()
    fill = norm(path.get("fill")).replace(" ", "").lower()
    stroke_width = parse_float(path.get("stroke-width"))
    red_stroke = "rgb(50.195312%,0%,0%)" in stroke
    red_fill = "rgb(50.195312%,0%,0%)" in fill
    if not (red_stroke or red_fill):
        return False
    if 3.0 <= stroke_width <= 14.5:
        return True
    return red_fill and 1.5 <= stroke_width <= 3.0


def extract_cache_card_red_symbol_segments(root: ET._Element) -> list[Segment]:
    component_layer = layer(root, "twgs-layer-components")
    red_segments: list[Segment] = []
    for path_index, path in enumerate(component_layer.xpath(".//svg:path", namespaces=NS)):
        stroke_width = parse_float(path.get("stroke-width"))
        if not red_component_symbol_path(path):
            continue
        matrix = parse_matrix(path.get("transform"))
        for sub_index, (first, second) in enumerate(
            parse_line_segments(path.get("d") or "", matrix)
        ):
            segment = Segment(
                segment_id=len(red_segments),
                path_index=path_index,
                sub_index=sub_index,
                x1=first[0],
                y1=first[1],
                x2=second[0],
                y2=second[1],
                stroke=path.get("stroke") or "",
                stroke_width=stroke_width,
                fill=path.get("fill") or "",
                kind="cache_card_red_symbol",
            )
            center = segment_center(segment)
            if not point_inside_bbox(center, CACHE_CARD_SYMBOL_DETECTION_BBOX):
                continue
            if point_in_schematic_ignore_area(center):
                continue
            red_segments.append(segment)
    return red_segments


def extract_red_symbol_segments(root: ET._Element) -> list[Segment]:
    component_layer = layer(root, "twgs-layer-components")
    red_segments: list[Segment] = []
    for path_index, path in enumerate(component_layer.xpath(".//svg:path", namespaces=NS)):
        stroke_width = parse_float(path.get("stroke-width"))
        if not red_component_symbol_path(path):
            continue
        matrix = parse_matrix(path.get("transform"))
        for sub_index, (first, second) in enumerate(
            parse_line_segments(path.get("d") or "", matrix)
        ):
            segment = Segment(
                segment_id=len(red_segments),
                path_index=path_index,
                sub_index=sub_index,
                x1=first[0],
                y1=first[1],
                x2=second[0],
                y2=second[1],
                stroke=path.get("stroke") or "",
                stroke_width=stroke_width,
                fill=path.get("fill") or "",
                kind="red_symbol",
            )
            if point_in_schematic_ignore_area(segment_center(segment)):
                continue
            red_segments.append(segment)
    return red_segments


def cluster_symbol_segments(
    symbol_segments: list[Segment], tolerance: float = 4.0
) -> list[dict[str, object]]:
    if not symbol_segments:
        return []
    dsu = DisjointSet(len(symbol_segments))
    for first_index, first in enumerate(symbol_segments):
        for second_index in range(first_index + 1, len(symbol_segments)):
            second = symbol_segments[second_index]
            if not bboxes_overlap(first.bbox, second.bbox, tolerance):
                continue
            if connection_reason(first, second, tolerance) or any(
                distance(first_point, second_point) <= tolerance
                for first_point in first.endpoints
                for second_point in second.endpoints
            ):
                dsu.union(first_index, second_index)

    by_root: dict[int, list[int]] = defaultdict(list)
    for index in range(len(symbol_segments)):
        by_root[dsu.find(index)].append(index)

    clusters: list[dict[str, object]] = []
    for indices in by_root.values():
        bbox: tuple[float, float, float, float] | None = None
        for index in indices:
            bbox = union_bbox(bbox, symbol_segments[index].bbox)
        assert bbox is not None
        clusters.append(
            {
                "indices": indices,
                "bbox": bbox,
                "center": bbox_center(bbox),
                "segment_count": len(indices),
            }
        )
    clusters.sort(key=lambda cluster: (cluster["center"][1], cluster["center"][0]))  # type: ignore[index]
    return clusters


def cluster_symbol_segments_spatial(
    symbol_segments: list[Segment],
    tolerance: float = 4.0,
    cell_size: float = 12.0,
) -> list[dict[str, object]]:
    if not symbol_segments:
        return []
    dsu = DisjointSet(len(symbol_segments))
    cells: dict[tuple[int, int], list[int]] = defaultdict(list)
    for index, segment in enumerate(symbol_segments):
        x1, y1, x2, y2 = expand_bbox(segment.bbox, tolerance)
        min_x = math.floor(x1 / cell_size)
        max_x = math.floor(x2 / cell_size)
        min_y = math.floor(y1 / cell_size)
        max_y = math.floor(y2 / cell_size)
        for cell_x in range(min_x, max_x + 1):
            for cell_y in range(min_y, max_y + 1):
                cells[(cell_x, cell_y)].append(index)

    compared: set[tuple[int, int]] = set()
    for indices in cells.values():
        for offset, first_index in enumerate(indices):
            first = symbol_segments[first_index]
            for second_index in indices[offset + 1 :]:
                pair = (
                    (first_index, second_index)
                    if first_index < second_index
                    else (second_index, first_index)
                )
                if pair in compared:
                    continue
                compared.add(pair)
                second = symbol_segments[second_index]
                if not bboxes_overlap(first.bbox, second.bbox, tolerance):
                    continue
                if connection_reason(first, second, tolerance) or any(
                    distance(first_point, second_point) <= tolerance
                    for first_point in first.endpoints
                    for second_point in second.endpoints
                ):
                    dsu.union(first_index, second_index)

    by_root: dict[int, list[int]] = defaultdict(list)
    for index in range(len(symbol_segments)):
        by_root[dsu.find(index)].append(index)

    clusters: list[dict[str, object]] = []
    for indices in by_root.values():
        bbox: tuple[float, float, float, float] | None = None
        for index in indices:
            bbox = union_bbox(bbox, symbol_segments[index].bbox)
        assert bbox is not None
        clusters.append(
            {
                "indices": indices,
                "bbox": bbox,
                "center": bbox_center(bbox),
                "segment_count": len(indices),
            }
        )
    clusters.sort(key=lambda cluster: (cluster["center"][1], cluster["center"][0]))  # type: ignore[index]
    return clusters


def vector_symbol_box_records(
    root: ET._Element,
    tolerance: float = 4.0,
    symbol_clusters: list[dict[str, object]] | None = None,
) -> list[dict[str, object]]:
    clusters = (
        symbol_clusters
        if symbol_clusters is not None
        else cluster_symbol_segments_spatial(extract_red_symbol_segments(root), tolerance=tolerance)
    )
    records: list[dict[str, object]] = []
    for cluster in clusters:
        x1, y1, x2, y2 = (float(value) for value in cluster["bbox"])  # type: ignore[index]
        width = x2 - x1
        height = y2 - y1
        if width < 2.0 or height < 2.0:
            continue
        if width > 900.0 or height > 900.0:
            continue
        if bbox_center_in_schematic_ignore_area((x1, y1, x2, y2)):
            continue
        horizontal = width >= height
        vertical_side_zones = [
            {"side": "left", "bbox": (x1 - 8.0, y1 - 3.0, x1 + 8.0, y2 + 3.0)},
            {"side": "right", "bbox": (x2 - 8.0, y1 - 3.0, x2 + 8.0, y2 + 3.0)},
        ]
        horizontal_side_zones = [
            {"side": "top", "bbox": (x1 - 3.0, y1 - 8.0, x2 + 3.0, y1 + 8.0)},
            {"side": "bottom", "bbox": (x1 - 3.0, y2 - 8.0, x2 + 3.0, y2 + 8.0)},
        ]
        pin_zones = [*vertical_side_zones, *horizontal_side_zones]
        review_pin_zones = vertical_side_zones if horizontal else horizontal_side_zones
        records.append(
            {
                "vector_symbol_box_id": f"VSB{len(records) + 1:04d}",
                "body_bbox": [round(value, 3) for value in (x1, y1, x2, y2)],
                "center": [round((x1 + x2) / 2.0, 3), round((y1 + y2) / 2.0, 3)],
                "width": round(width, 3),
                "height": round(height, 3),
                "orientation": "horizontal" if horizontal else "vertical",
                "segment_count": int(cluster["segment_count"]),
                "segment_indices": list(cluster["indices"]),  # type: ignore[arg-type]
                "pin_zones": [
                    {
                        "side": zone["side"],
                        "bbox": [round(value, 3) for value in zone["bbox"]],  # type: ignore[index]
                    }
                    for zone in pin_zones
                ],
                "review_pin_zones": [
                    {
                        "side": zone["side"],
                        "bbox": [round(value, 3) for value in zone["bbox"]],  # type: ignore[index]
                    }
                    for zone in review_pin_zones
                ],
            }
        )
    return records


def cache_card_cap_cluster(cluster: dict[str, object]) -> bool:
    x1, y1, x2, y2 = cluster["bbox"]  # type: ignore[misc]
    width = x2 - x1
    height = y2 - y1
    segment_count = int(cluster["segment_count"])
    return (
        8.5 <= width <= 12.0
        and 13.0 <= height <= 18.0
        and (segment_count == 4 or 20 <= segment_count <= 40)
    )


def vector_cap_cluster(cluster: dict[str, object]) -> bool:
    x1, y1, x2, y2 = cluster["bbox"]  # type: ignore[misc]
    width = x2 - x1
    height = y2 - y1
    segment_count = int(cluster["segment_count"])
    return (
        8.0 <= min(width, height) <= 13.0
        and 13.0 <= max(width, height) <= 22.0
        and (segment_count == 4 or 20 <= segment_count <= 42)
    )


def vector_resistor_cluster(cluster: dict[str, object]) -> bool:
    x1, y1, x2, y2 = cluster["bbox"]  # type: ignore[misc]
    width = x2 - x1
    height = y2 - y1
    return (
        int(cluster["segment_count"]) in {9, 10, 11}
        and 18.0 <= max(width, height) <= 23.0
        and 3.0 <= min(width, height) <= 5.5
    )


def nearest_wire_point(
    point: tuple[float, float],
    segments: list[Segment],
    max_distance: float = 8.0,
) -> tuple[float, float] | None:
    nearest = nearest_segment(point, segments, allowed_kinds={"wire"})
    if nearest is None:
        return None
    _segment, dist, nearest_point = nearest
    if dist > max_distance:
        return None
    return nearest_point


def vector_cap_pin_points(
    cluster: dict[str, object],
    segments: list[Segment],
) -> dict[str, tuple[float, float]]:
    x1, y1, x2, y2 = cluster["bbox"]  # type: ignore[misc]
    cx, cy = cluster["center"]  # type: ignore[misc]
    vertical = (y2 - y1) >= (x2 - x1)
    if vertical:
        first = nearest_wire_point((float(cx), float(y1)), segments) or (float(cx), float(y1))
        second = nearest_wire_point((float(cx), float(y2)), segments) or (float(cx), float(y2))
    else:
        first = nearest_wire_point((float(x1), float(cy)), segments) or (float(x1), float(cy))
        second = nearest_wire_point((float(x2), float(cy)), segments) or (float(x2), float(cy))
    return {"1": first, "2": second}


def vector_cap_pin_points_by_refdes(
    root: ET._Element,
    texts: list[dict[str, object]],
    segments: list[Segment],
    max_label_distance: float = 24.0,
    red_segments: list[Segment] | None = None,
    red_clusters: list[dict[str, object]] | None = None,
) -> dict[str, dict[str, tuple[float, float]]]:
    red_segments = red_segments if red_segments is not None else extract_red_symbol_segments(root)
    red_clusters = (
        red_clusters if red_clusters is not None else cluster_symbol_segments_spatial(red_segments)
    )
    clusters = [cluster for cluster in red_clusters if vector_cap_cluster(cluster)]
    labels = [
        text
        for text in texts
        if re.fullmatch(r"C\d+[A-Z]?", str(text.get("text") or "").strip().upper())
    ]
    assigned: dict[str, dict[str, tuple[float, float]]] = {}
    used_labels: set[int] = set()
    for cluster in sorted(clusters, key=lambda row: (row["center"][1], row["center"][0])):  # type: ignore[index]
        center = (float(cluster["center"][0]), float(cluster["center"][1]))  # type: ignore[index]
        candidates = [
            (distance(center, (float(text["x"]), float(text["y"]))), index, text)
            for index, text in enumerate(labels)
            if index not in used_labels
        ]
        candidates = [candidate for candidate in candidates if candidate[0] <= max_label_distance]
        if not candidates:
            continue
        _dist, index, label_text = min(
            candidates, key=lambda row: (row[0], str(row[2].get("text") or ""))
        )
        used_labels.add(index)
        refdes = str(label_text.get("text") or "").strip().upper()
        assigned[refdes] = vector_cap_pin_points(cluster, segments)
    return assigned


def vector_resistor_pin_points(
    cluster: dict[str, object],
    segments: list[Segment],
) -> dict[str, tuple[float, float]]:
    x1, y1, x2, y2 = cluster["bbox"]  # type: ignore[misc]
    cx, cy = cluster["center"]  # type: ignore[misc]
    horizontal = (x2 - x1) >= (y2 - y1)
    if horizontal:
        first = nearest_wire_point((float(x1), float(cy)), segments) or (float(x1), float(cy))
        second = nearest_wire_point((float(x2), float(cy)), segments) or (float(x2), float(cy))
    else:
        first = nearest_wire_point((float(cx), float(y1)), segments) or (float(cx), float(y1))
        second = nearest_wire_point((float(cx), float(y2)), segments) or (float(cx), float(y2))
    return {"1": first, "2": second}


def vector_resistor_pin_points_by_refdes(
    root: ET._Element,
    texts: list[dict[str, object]],
    segments: list[Segment],
    max_label_distance: float = 22.0,
    red_segments: list[Segment] | None = None,
    red_clusters: list[dict[str, object]] | None = None,
) -> dict[str, dict[str, tuple[float, float]]]:
    red_segments = red_segments if red_segments is not None else extract_red_symbol_segments(root)
    red_clusters = (
        red_clusters if red_clusters is not None else cluster_symbol_segments_spatial(red_segments)
    )
    clusters = [cluster for cluster in red_clusters if vector_resistor_cluster(cluster)]
    labels = [
        text
        for text in texts
        if re.fullmatch(r"R\d+[A-Z]?", str(text.get("text") or "").strip().upper())
    ]
    assigned: dict[str, dict[str, tuple[float, float]]] = {}
    used_labels: set[int] = set()
    for cluster in sorted(clusters, key=lambda row: (row["center"][1], row["center"][0])):  # type: ignore[index]
        center = (float(cluster["center"][0]), float(cluster["center"][1]))  # type: ignore[index]
        candidates = [
            (distance(center, (float(text["x"]), float(text["y"]))), index, text)
            for index, text in enumerate(labels)
            if index not in used_labels
        ]
        candidates = [candidate for candidate in candidates if candidate[0] <= max_label_distance]
        if not candidates:
            continue
        _dist, index, label_text = min(
            candidates, key=lambda row: (row[0], str(row[2].get("text") or ""))
        )
        used_labels.add(index)
        refdes = str(label_text.get("text") or "").strip().upper()
        assigned[refdes] = vector_resistor_pin_points(cluster, segments)
    return assigned


def vector_transistor_cluster(cluster: dict[str, object], symbol_segments: list[Segment]) -> bool:
    x1, y1, x2, y2 = cluster["bbox"]  # type: ignore[misc]
    width = float(x2) - float(x1)
    height = float(y2) - float(y1)
    segment_count = int(cluster["segment_count"])
    if not (8.0 <= width <= 16.0 and 16.0 <= height <= 26.0 and 12 <= segment_count <= 28):
        return False
    cluster_segments = [symbol_segments[index] for index in cluster["indices"]]  # type: ignore[index]
    left_horizontal = any(
        segment.orientation == "horizontal"
        and abs(min(segment.x1, segment.x2) - float(x1)) <= 1.5
        and abs(max(segment.x1, segment.x2) - float(x1)) >= 3.0
        for segment in cluster_segments
    )
    right_verticals = [
        segment
        for segment in cluster_segments
        if segment.orientation == "vertical" and abs(segment.x1 - float(x2)) <= 1.5
    ]
    diagonal_count = sum(1 for segment in cluster_segments if segment.orientation == "diagonal")
    return left_horizontal and len(right_verticals) >= 2 and diagonal_count >= 4


def transistor_function_pin_numbers(catalog: dict[str, object]) -> dict[str, str]:
    pin_labels = catalog.get("pin_labels")
    if not isinstance(pin_labels, dict):
        return {}
    synonyms = {
        "B": {"B", "BASE"},
        "C": {"C", "COLLECTOR"},
        "E": {"E", "EMITTER"},
    }
    assigned: dict[str, str] = {}
    for pin_number, label_info in sorted(
        pin_labels.items(), key=lambda item: pin_number_sort_key(item[0])
    ):
        label_values = normalized_pin_label_values(label_info)
        for function, values in synonyms.items():
            if function in assigned:
                continue
            if any(value in values for value in label_values):
                assigned[function] = str(pin_number)
    return assigned


def vector_transistor_pin_points(
    cluster: dict[str, object],
    symbol_segments: list[Segment],
    wire_segments: list[Segment],
) -> dict[str, tuple[float, float]]:
    x1, y1, x2, y2 = (float(value) for value in cluster["bbox"])  # type: ignore[index]
    _cx, cy = (float(value) for value in cluster["center"])  # type: ignore[index]
    base = nearest_wire_point((x1, cy), wire_segments) or (x1, cy)
    collector_candidate = nearest_wire_point((x2, y1), wire_segments) or (x2, y1)
    emitter_candidate = nearest_wire_point((x2, y2), wire_segments) or (x2, y2)

    cluster_segments = [symbol_segments[index] for index in cluster["indices"]]  # type: ignore[index]
    arrow_segments = [
        segment
        for segment in cluster_segments
        if segment.stroke_width >= 8.0
        and segment.orientation == "diagonal"
        and segment.length <= 4.0
    ]
    if arrow_segments:
        arrow_bbox: tuple[float, float, float, float] | None = None
        for segment in arrow_segments:
            arrow_bbox = union_bbox(arrow_bbox, segment.bbox)
        assert arrow_bbox is not None
        arrow_center = bbox_center(arrow_bbox)
        if distance(collector_candidate, arrow_center) < distance(emitter_candidate, arrow_center):
            collector_candidate, emitter_candidate = emitter_candidate, collector_candidate

    return {
        "B": base,
        "C": collector_candidate,
        "E": emitter_candidate,
    }


def vector_transistor_pin_points_by_refdes(
    root: ET._Element,
    texts: list[dict[str, object]],
    segments: list[Segment],
    max_label_distance: float = 24.0,
    red_segments: list[Segment] | None = None,
    red_clusters: list[dict[str, object]] | None = None,
) -> dict[str, dict[str, tuple[float, float]]]:
    red_segments = red_segments if red_segments is not None else extract_red_symbol_segments(root)
    red_clusters = (
        red_clusters if red_clusters is not None else cluster_symbol_segments_spatial(red_segments)
    )
    clusters = [
        cluster for cluster in red_clusters if vector_transistor_cluster(cluster, red_segments)
    ]
    labels = [
        text
        for text in texts
        if TRANSISTOR_REFDES_RE.fullmatch(str(text.get("text") or "").strip().upper())
    ]
    assigned: dict[str, dict[str, tuple[float, float]]] = {}
    used_labels: set[int] = set()
    for cluster in sorted(clusters, key=lambda row: (row["center"][1], row["center"][0])):  # type: ignore[index]
        center = (float(cluster["center"][0]), float(cluster["center"][1]))  # type: ignore[index]
        candidates = [
            (distance(center, (float(text["x"]), float(text["y"]))), index, text)
            for index, text in enumerate(labels)
            if index not in used_labels
        ]
        candidates = [candidate for candidate in candidates if candidate[0] <= max_label_distance]
        if not candidates:
            continue
        _dist, index, label_text = min(
            candidates, key=lambda row: (row[0], str(row[2].get("text") or ""))
        )
        used_labels.add(index)
        refdes = str(label_text.get("text") or "").strip().upper()
        assigned[refdes] = vector_transistor_pin_points(cluster, red_segments, segments)
    return assigned


def vector_diode_cluster(cluster: dict[str, object], symbol_segments: list[Segment]) -> bool:
    x1, y1, x2, y2 = cluster["bbox"]  # type: ignore[misc]
    width = float(x2) - float(x1)
    height = float(y2) - float(y1)
    segment_count = int(cluster["segment_count"])
    if not (4.0 <= width <= 18.0 and 10.0 <= height <= 26.0 and segment_count >= 8):
        return False
    cluster_segments = [symbol_segments[index] for index in cluster["indices"]]  # type: ignore[index]
    orientation_counts = Counter(segment.orientation for segment in cluster_segments)
    return (
        orientation_counts["vertical"] >= 2
        and orientation_counts["horizontal"] >= 2
        and orientation_counts["diagonal"] >= 4
    )


def diode_function_pin_numbers(catalog: dict[str, object]) -> dict[str, str]:
    pin_labels = catalog.get("pin_labels")
    if not isinstance(pin_labels, dict):
        return {}
    synonyms = {
        "A": {"A", "ANODE"},
        "K": {"K", "C", "CATHODE"},
    }
    assigned: dict[str, str] = {}
    for pin_number, label_info in sorted(
        pin_labels.items(), key=lambda item: pin_number_sort_key(item[0])
    ):
        label_values = normalized_pin_label_values(label_info)
        for function, values in synonyms.items():
            if function in assigned:
                continue
            if any(value in values for value in label_values):
                assigned[function] = str(pin_number)
    return assigned


def vector_diode_pin_points(
    cluster: dict[str, object],
    wire_segments: list[Segment],
) -> dict[str, tuple[float, float]]:
    x1, y1, x2, y2 = (float(value) for value in cluster["bbox"])  # type: ignore[index]
    cx, cy = (float(value) for value in cluster["center"])  # type: ignore[index]
    vertical = (y2 - y1) >= (x2 - x1)
    if vertical:
        anode = nearest_wire_point((cx, y1), wire_segments) or (cx, y1)
        cathode = nearest_wire_point((cx, y2), wire_segments) or (cx, y2)
    else:
        anode = nearest_wire_point((x1, cy), wire_segments) or (x1, cy)
        cathode = nearest_wire_point((x2, cy), wire_segments) or (x2, cy)
    return {"A": anode, "K": cathode}


def vector_diode_pin_points_by_refdes(
    root: ET._Element,
    texts: list[dict[str, object]],
    segments: list[Segment],
    expected_ic_catalog: dict[str, dict[str, object]],
    max_label_distance: float = 24.0,
    red_segments: list[Segment] | None = None,
    red_clusters: list[dict[str, object]] | None = None,
) -> dict[str, dict[str, dict[str, object]]]:
    diode_refs = {
        refdes
        for refdes, catalog in expected_ic_catalog.items()
        if str(catalog.get("category") or "").strip() == "diode"
    }
    if not diode_refs:
        return {}
    red_segments = red_segments if red_segments is not None else extract_red_symbol_segments(root)
    red_clusters = (
        red_clusters if red_clusters is not None else cluster_symbol_segments_spatial(red_segments)
    )
    clusters = [cluster for cluster in red_clusters if vector_diode_cluster(cluster, red_segments)]
    labels = [
        text
        for text in texts
        if str(text.get("text") or "").strip().upper() in diode_refs
        and DIODE_REFDES_RE.fullmatch(str(text.get("text") or "").strip().upper())
    ]
    assigned: dict[str, dict[str, dict[str, object]]] = {}
    used_labels: set[int] = set()
    for cluster in sorted(clusters, key=lambda row: (row["center"][1], row["center"][0])):  # type: ignore[index]
        center = (float(cluster["center"][0]), float(cluster["center"][1]))  # type: ignore[index]
        candidates = [
            (distance(center, (float(text["x"]), float(text["y"]))), index, text)
            for index, text in enumerate(labels)
            if index not in used_labels
        ]
        candidates = [candidate for candidate in candidates if candidate[0] <= max_label_distance]
        if not candidates:
            continue
        _dist, index, label_text = min(
            candidates, key=lambda row: (row[0], str(row[2].get("text") or ""))
        )
        used_labels.add(index)
        refdes = str(label_text.get("text") or "").strip().upper()
        catalog = expected_ic_catalog.get(refdes, {})
        pin_numbers = diode_function_pin_numbers(catalog)
        function_points = vector_diode_pin_points(cluster, segments)
        ref_points: dict[str, dict[str, object]] = {}
        for function in ("A", "K"):
            pin_number = pin_numbers.get(function)
            point = function_points.get(function)
            if not pin_number or point is None:
                continue
            ref_points[pin_number] = {"point": point, "function": function}
        if ref_points:
            assigned[refdes] = ref_points
    return assigned


def cache_card_trace_cut_cluster(cluster: dict[str, object]) -> bool:
    x1, y1, x2, y2 = cluster["bbox"]  # type: ignore[misc]
    width = x2 - x1
    height = y2 - y1
    return 8.5 <= width <= 12.0 and 18.0 <= height <= 23.0 and int(cluster["segment_count"]) >= 20


def cluster_rows_by_y(
    clusters: list[dict[str, object]], tolerance: float = 35.0
) -> list[list[dict[str, object]]]:
    rows: list[list[dict[str, object]]] = []
    for cluster in sorted(clusters, key=lambda row: (row["center"][1], row["center"][0])):  # type: ignore[index]
        center_y = float(cluster["center"][1])  # type: ignore[index]
        for row in rows:
            row_center_y = sum(float(item["center"][1]) for item in row) / len(row)  # type: ignore[index]
            if abs(center_y - row_center_y) <= tolerance:
                row.append(cluster)
                break
        else:
            rows.append([cluster])
    for row in rows:
        row.sort(key=lambda cluster: cluster["center"][0])  # type: ignore[index]
    rows.sort(key=lambda row: sum(float(item["center"][1]) for item in row) / len(row))  # type: ignore[index]
    return rows


def cache_card_trace_cut_state(cluster: dict[str, object], symbol_segments: list[Segment]) -> str:
    long_diagonal_count = sum(
        1
        for index in cluster["indices"]  # type: ignore[index]
        if symbol_segments[index].orientation == "diagonal"
        and symbol_segments[index].length >= 12.0
    )
    short_diagonal_count = sum(
        1
        for index in cluster["indices"]  # type: ignore[index]
        if symbol_segments[index].orientation == "diagonal"
        and 4.0 <= symbol_segments[index].length < 12.0
    )
    if long_diagonal_count >= 2:
        return "closed"
    if short_diagonal_count >= 4:
        return "open"
    return "review"


def touched_wire_segment_indices(
    symbol_segments: list[Segment],
    symbol_indices: list[int],
    segments: list[Segment],
    tolerance: float = 1.2,
) -> list[int]:
    touched: list[int] = []
    for segment_index, segment in enumerate(segments):
        if segment.kind != "wire":
            continue
        if any(
            connection_reason(segment, symbol_segments[symbol_index], tolerance)
            for symbol_index in symbol_indices
        ):
            touched.append(segment_index)
    return touched


def detect_cache_card_vector_symbols(
    root: ET._Element,
    segments: list[Segment],
) -> list[dict[str, object]]:
    symbol_segments = extract_cache_card_red_symbol_segments(root)
    clusters = cluster_symbol_segments_spatial(symbol_segments)
    caps = [cluster for cluster in clusters if cache_card_cap_cluster(cluster)]
    trace_cuts = [cluster for cluster in clusters if cache_card_trace_cut_cluster(cluster)]

    detected: list[dict[str, object]] = []
    for index, cluster in enumerate(sorted(caps, key=lambda row: row["center"][0]), start=1):  # type: ignore[index]
        segment_indices = list(cluster["indices"])  # type: ignore[arg-type]
        touched_indices = touched_wire_segment_indices(symbol_segments, segment_indices, segments)
        detected.append(
            {
                "symbol_id": f"CB_C{index}",
                "symbol_type": "capacitor",
                "state": "passive_component",
                "action": "component_only",
                "cluster": cluster,
                "touched_segment_indices": touched_indices,
                "bridge_segment_indices": [],
            }
        )

    for index, cluster in enumerate(
        sorted(trace_cuts, key=lambda row: (row["center"][1], row["center"][0])),  # type: ignore[index]
        start=1,
    ):
        segment_indices = list(cluster["indices"])  # type: ignore[arg-type]
        touched_indices = touched_wire_segment_indices(symbol_segments, segment_indices, segments)
        state = cache_card_trace_cut_state(cluster, symbol_segments)
        bridge_indices = touched_indices if state == "closed" and len(touched_indices) >= 2 else []
        detected.append(
            {
                "symbol_id": f"CB_TC{index}",
                "symbol_type": "trace_cut",
                "state": state,
                "action": "bridge_net_segments" if bridge_indices else "keep_nets_separate",
                "cluster": cluster,
                "touched_segment_indices": touched_indices,
                "bridge_segment_indices": bridge_indices,
            }
        )
    return detected


def cache_card_trace_cut_bridges(root: ET._Element, segments: list[Segment]) -> list[set[int]]:
    return [
        set(symbol["bridge_segment_indices"])  # type: ignore[arg-type]
        for symbol in detect_cache_card_vector_symbols(root, segments)
        if symbol["symbol_type"] == "trace_cut"
        and symbol["state"] == "closed"
        and symbol["bridge_segment_indices"]
    ]


def power_symbol_cluster_matches(cluster: dict[str, object], power_label: str) -> bool:
    x1, y1, x2, y2 = cluster["bbox"]  # type: ignore[misc]
    width = x2 - x1
    height = y2 - y1
    segment_count = int(cluster["segment_count"])
    if power_label == "+5V":
        return segment_count in {3, 5} and 4.0 <= width <= 8.5 and 4.0 <= height <= 9.0
    if power_label == "GND":
        return segment_count == 2 and 6.0 <= width <= 10.0 and 4.0 <= height <= 7.0
    return False


def power_symbol_label_groups(
    root: ET._Element,
    texts: list[dict[str, object]],
    segments: list[Segment],
    segment_to_group: dict[int, str],
    max_symbol_label_distance: float = 18.0,
) -> dict[str, list[dict[str, object]]]:
    symbol_segments = extract_red_symbol_segments(root)
    clusters = cluster_symbol_segments_spatial(symbol_segments)
    labels_by_group: dict[str, list[dict[str, object]]] = defaultdict(list)
    seen: set[tuple[str, str, float, float]] = set()
    for text in texts:
        power_label = normalized_power_label(text.get("text"))
        if not power_label:
            continue
        text_point = (float(text["x"]), float(text["y"]))
        candidates: list[tuple[float, dict[str, object]]] = []
        for cluster in clusters:
            if not power_symbol_cluster_matches(cluster, power_label):
                continue
            center = (float(cluster["center"][0]), float(cluster["center"][1]))  # type: ignore[index]
            dist = distance(text_point, center)
            if dist <= max_symbol_label_distance:
                candidates.append((dist, cluster))
        if not candidates:
            continue
        _dist, cluster = min(candidates, key=lambda row: row[0])
        touched_indices = touched_wire_segment_indices(
            symbol_segments, list(cluster["indices"]), segments, tolerance=1.5
        )  # type: ignore[arg-type]
        for segment_index in touched_indices:
            if not 0 <= segment_index < len(segments):
                continue
            group_id = str(segment_to_group.get(segments[segment_index].segment_id) or "")
            if not group_id:
                continue
            center = (float(cluster["center"][0]), float(cluster["center"][1]))  # type: ignore[index]
            key = (group_id, power_label, round(center[0], 2), round(center[1], 2))
            if key in seen:
                continue
            seen.add(key)
            labels_by_group[group_id].append(
                {
                    "text": power_label,
                    "raw_text": str(text.get("raw_text") or text.get("text") or "").strip(),
                    "x": round(center[0], 3),
                    "y": round(center[1], 3),
                    "distance": 0.0,
                    "source": "power_symbol_from_vector_geometry",
                }
            )
    return labels_by_group


def apply_power_symbol_labels_from_geometry(
    root: ET._Element,
    texts: list[dict[str, object]],
    segments: list[Segment],
    segment_to_group: dict[int, str],
    groups: list[dict[str, object]],
) -> None:
    by_group = power_symbol_label_groups(root, texts, segments, segment_to_group)
    groups_by_id = {str(group.get("group_id") or ""): group for group in groups}
    for group_id, labels in by_group.items():
        group = groups_by_id.get(group_id)
        if group is None:
            continue
        existing = {
            str(row.get("text") or "")
            for row in group.get("signal_label_candidates", [])  # type: ignore[union-attr]
            if isinstance(row, dict)
        }
        signal_labels = list(group.get("signal_label_candidates", []))
        for label in labels:
            if str(label.get("text") or "") in existing:
                continue
            signal_labels.append(label)
            existing.add(str(label.get("text") or ""))
        group["signal_label_candidates"] = signal_labels[:30]
        group["signal_label_candidate_count"] = len(signal_labels)
        flags = [str(flag) for flag in group.get("review_flags", [])]
        non_power_labels = {
            str(row.get("text") or "")
            for row in signal_labels
            if isinstance(row, dict) and not normalized_power_label(row.get("text"))
        }
        power_labels = {
            normalized_power_label(row.get("text"))
            for row in signal_labels
            if isinstance(row, dict) and normalized_power_label(row.get("text"))
        }
        if (
            len(non_power_labels | power_labels) <= 1
            and "multiple_signal_label_candidates" in flags
        ):
            flags.remove("multiple_signal_label_candidates")
        group["review_flags"] = flags


def synthesize_cache_card_capacitor_pins(
    root: ET._Element,
    segments: list[Segment],
    pins: list[dict[str, object]],
    seen: set[tuple[str, str, str, float, float]],
) -> None:
    for symbol in detect_cache_card_vector_symbols(root, segments):
        if symbol.get("symbol_type") != "capacitor":
            continue
        refdes = str(symbol.get("symbol_id") or "").strip()
        cluster = symbol.get("cluster")
        if not refdes or not isinstance(cluster, dict):
            continue
        for pin_number, point in vector_cap_pin_points(cluster, segments).items():
            key = (refdes, "", pin_number, round(point[0], 2), round(point[1], 2))
            if key in seen:
                continue
            seen.add(key)
            pins.append(
                {
                    "pin_candidate_id": len(pins),
                    "component_occurrence_id": -(1000 + len(pins)),
                    "refdes": refdes,
                    "unit": "",
                    "symbol_label": refdes,
                    "pin_number": pin_number,
                    "x": round(point[0], 3),
                    "y": round(point[1], 3),
                    "text_x": round(point[0], 3),
                    "text_y": round(point[1], 3),
                    "source": "synthetic_cache_card_capacitor_pin_from_vector_symbol",
                }
            )


def cache_card_schematic_symbol_records(
    root: ET._Element,
    segments: list[Segment],
    segment_to_group: dict[int, str],
) -> list[dict[str, object]]:
    records: list[dict[str, object]] = []
    for symbol in detect_cache_card_vector_symbols(root, segments):
        cluster = symbol["cluster"]  # type: ignore[assignment]
        bbox = cluster["bbox"]  # type: ignore[index]
        center = cluster["center"]  # type: ignore[index]
        touched_segment_indices = list(symbol["touched_segment_indices"])  # type: ignore[arg-type]
        bridge_segment_indices = list(symbol["bridge_segment_indices"])  # type: ignore[arg-type]
        touched_segment_ids = [
            segments[index].segment_id
            for index in touched_segment_indices
            if 0 <= index < len(segments)
        ]
        bridge_segment_ids = [
            segments[index].segment_id
            for index in bridge_segment_indices
            if 0 <= index < len(segments)
        ]
        adjacent_group_ids = sorted(
            {
                str(segment_to_group.get(segment_id) or "")
                for segment_id in touched_segment_ids
                if str(segment_to_group.get(segment_id) or "")
            }
        )
        bridged_group_ids = sorted(
            {
                str(segment_to_group.get(segment_id) or "")
                for segment_id in bridge_segment_ids
                if str(segment_to_group.get(segment_id) or "")
            }
        )
        connected_segment_ids = (
            touched_segment_ids if symbol["symbol_type"] == "capacitor" else bridge_segment_ids
        )
        connected_group_ids = (
            adjacent_group_ids if symbol["symbol_type"] == "capacitor" else bridged_group_ids
        )
        records.append(
            {
                "symbol_id": symbol["symbol_id"],
                "symbol_type": symbol["symbol_type"],
                "label": symbol["symbol_id"],
                "visible_label": "",
                "synthetic_label": True,
                "source_refdes": "",
                "component_occurrence_id": None,
                "state": symbol["state"],
                "action": symbol["action"],
                "bbox": [round(value, 3) for value in bbox],  # type: ignore[arg-type]
                "center": [round(float(center[0]), 3), round(float(center[1]), 3)],  # type: ignore[index]
                "pins": ["1", "2"] if symbol["symbol_type"] == "capacitor" else [],
                "adjacent_segment_ids": touched_segment_ids,
                "adjacent_group_ids": adjacent_group_ids,
                "connected_segment_ids": connected_segment_ids,
                "connected_group_ids": connected_group_ids,
                "bridged_segment_ids": bridge_segment_ids,
                "bridged_group_ids": bridged_group_ids,
                "detection_source": "cache_board_vector_symbol",
            }
        )
    records.sort(key=lambda record: (str(record["symbol_type"]), str(record["symbol_id"])))
    return records


def build_schematic_symbols(
    components: list[dict[str, object]],
    texts: list[dict[str, object]],
    segments: list[Segment],
    segment_to_group: dict[int, str],
    trace_cut_bridges: list[set[int]],
) -> list[dict[str, object]]:
    symbol_components: list[dict[str, object]] = []
    synthetic_counters: dict[str, int] = defaultdict(int)
    for component in sorted(
        components,
        key=lambda row: (
            (row.get("bbox") or (0.0, 0.0, 0.0, 0.0))[0],  # type: ignore[index]
            (row.get("bbox") or (0.0, 0.0, 0.0, 0.0))[1],  # type: ignore[index]
            str(row.get("refdes") or ""),
        ),
    ):
        refdes = str(component.get("refdes") or "").strip().upper()
        symbol_type = schematic_symbol_type(refdes)
        if not symbol_type:
            continue
        label = visible_symbol_label(component, texts, symbol_type)
        synthetic = not bool(label)
        if synthetic:
            synthetic_counters[symbol_type] += 1
            prefix = "CB_TC" if symbol_type == "trace_cut" else "CB_C"
            label = f"{prefix}{synthetic_counters[symbol_type]}"
        bbox = component.get("bbox")
        if not isinstance(bbox, tuple):
            continue
        bridge_segment_ids = (
            bridge_segment_ids_for_symbol(component, segments, trace_cut_bridges)
            if symbol_type == "trace_cut"
            else []
        )
        touched_group_ids = sorted(
            {
                str(segment_to_group.get(segment_id) or "")
                for segment_id in bridge_segment_ids
                if str(segment_to_group.get(segment_id) or "")
            }
        )
        if symbol_type == "trace_cut":
            state = "closed" if bridge_segment_ids else "open"
            action = "bridge_net_segments" if bridge_segment_ids else "keep_nets_separate"
        else:
            state = "passive_component"
            action = "component_only"
        x1, y1, x2, y2 = bbox
        symbol_components.append(
            {
                "symbol_id": label,
                "symbol_type": symbol_type,
                "label": label,
                "visible_label": "" if synthetic else label,
                "synthetic_label": synthetic,
                "source_refdes": refdes,
                "component_occurrence_id": component.get("component_occurrence_id"),
                "state": state,
                "action": action,
                "bbox": [round(x1, 3), round(y1, 3), round(x2, 3), round(y2, 3)],
                "center": [round((x1 + x2) / 2.0, 3), round((y1 + y2) / 2.0, 3)],
                "pins": list(component.get("pins") or []),
                "bridged_segment_ids": bridge_segment_ids,
                "bridged_group_ids": touched_group_ids,
                "detection_source": "visible_text_and_component_occurrence"
                if not synthetic
                else "component_occurrence",
            }
        )
    return symbol_components


def infer_text_role(text: str, component_labels: set[str], inside_component: bool) -> str:
    value = text.strip()
    upper = value.upper()
    if PIN_TEXT_RE.match(value):
        return "pin_number"
    if upper in component_labels:
        return "component_refdes"
    if BUS_SIGNAL_TEXT_RE.match(upper):
        return "signal_label"
    if REFDES_RE.match(upper):
        return "component_refdes"
    if inside_component:
        return "component_text"
    if upper in {"+5V", "VCC", "GND", "VDD", "VSS"}:
        return "power_label"
    if PART_OR_VALUE_TEXT_RE.search(upper):
        return "part_or_value_text"
    if SIGNAL_LIKE_RE.match(upper) and len(upper) >= 2:
        return "signal_label"
    return "other_text"


def enrich_text_roles(texts: list[dict[str, object]], components: list[dict[str, object]]) -> None:
    component_labels = {
        str(component.get("refdes", "")).upper()
        for component in components
        if str(component.get("refdes", ""))
    } | {
        str(component.get("symbol_label", "")).upper()
        for component in components
        if str(component.get("symbol_label", ""))
    }
    for text in texts:
        point = (float(text["x"]), float(text["y"]))
        inside = any(point_in_bbox(point, component["bbox"], pad=1.0) for component in components)  # type: ignore[index]
        text["inside_component_occurrence"] = inside
        text["role"] = infer_text_role(str(text["text"]), component_labels, inside)


def static_connector_label_text(
    texts: list[dict[str, object]],
    component: dict[str, object],
) -> dict[str, object] | None:
    refdes = str(component.get("refdes") or "").strip()
    if not refdes:
        return None
    bbox = component["bbox"]  # type: ignore[assignment]
    candidates = [
        text
        for text in texts
        if str(text.get("text") or "").strip() == refdes
        and point_in_bbox((float(text["x"]), float(text["y"])), bbox, pad=12.0)  # type: ignore[arg-type]
    ]
    if not candidates:
        return None
    center = ((float(bbox[0]) + float(bbox[2])) / 2.0, (float(bbox[1]) + float(bbox[3])) / 2.0)
    return min(candidates, key=lambda text: distance((float(text["x"]), float(text["y"])), center))


def static_connector_pin_texts_for_component(
    texts: list[dict[str, object]],
    component: dict[str, object],
    expected_pins: list[str],
) -> list[dict[str, object]]:
    label = static_connector_label_text(texts, component)
    if not label:
        return []
    bbox = component["bbox"]  # type: ignore[assignment]
    label_y = float(label["y"])
    max_pin_y = label_y + STATIC_CONNECTOR_PIN_Y_WINDOW
    expected = set(expected_pins)
    candidates: list[dict[str, object]] = []
    for text in texts:
        value = str(text.get("text") or "").strip()
        if value not in expected:
            continue
        x = float(text["x"])
        y = float(text["y"])
        if not (float(bbox[0]) - 12.0 <= x <= float(bbox[2]) + 12.0):
            continue
        if not (label_y + 1.0 <= y <= max_pin_y):
            continue
        candidates.append(text)
    return candidates


def normalize_static_connector_components(
    texts: list[dict[str, object]],
    components: list[dict[str, object]],
    expected_connector_catalog: dict[str, list[str]] | None = None,
    static_connector_refdes: frozenset[str] = STATIC_CONNECTOR_REFDES,
) -> None:
    for component in components:
        refdes = str(component.get("refdes") or "").strip()
        if refdes not in static_connector_refdes:
            continue
        expected_pins = expected_connector_pins(expected_connector_catalog, refdes)
        if not expected_pins:
            continue
        pin_texts = static_connector_pin_texts_for_component(texts, component, expected_pins)
        pins_seen = {str(text.get("text") or "").strip() for text in pin_texts}
        if not set(expected_pins).issubset(pins_seen):
            continue
        label = static_connector_label_text(texts, component)
        if not label:
            continue
        bbox = component["bbox"]  # type: ignore[assignment]
        xs = [float(text["x"]) for text in pin_texts]
        ys = [float(text["y"]) for text in pin_texts]
        probe_x = max(xs) if refdes.startswith("H") else min(xs)
        component["pins"] = list(expected_pins)
        component["bbox"] = (
            min(float(bbox[0]), min(xs)),
            float(label["y"]),
            max(float(bbox[2]), max(xs)),
            max(float(bbox[3]), max(ys)),
        )
        component["x"] = round(float(component["bbox"][0]), 2)  # type: ignore[index]
        component["y"] = round(float(component["bbox"][1]), 2)  # type: ignore[index]
        component["width"] = round(float(component["bbox"][2]) - float(component["bbox"][0]), 2)  # type: ignore[index]
        component["height"] = round(float(component["bbox"][3]) - float(component["bbox"][1]), 2)  # type: ignore[index]
        component["pin_inference_source"] = "static_staggered_connector_texts"
        component["static_connector_probe_x"] = round(probe_x, 3)


def normalize_j5_cpu_connector_component(
    texts: list[dict[str, object]],
    components: list[dict[str, object]],
    expected_connector_catalog: dict[str, list[str]] | None = None,
) -> None:
    for component in components:
        if str(component.get("refdes") or "").strip() != "J5":
            continue
        bbox = component["bbox"]  # type: ignore[assignment]
        x1, y1, x2, y2 = (float(bbox[0]), float(bbox[1]), float(bbox[2]), float(bbox[3]))
        expected_pins = expected_connector_pins(expected_connector_catalog, "J5")
        if not expected_pins:
            continue
        expected = set(expected_pins)
        pin_texts = [
            text
            for text in texts
            if str(text.get("text") or "").strip() in expected
            and x1 - 12.0 <= float(text["x"]) <= x2 + 12.0
            and y1 - 2.0 <= float(text["y"]) <= y1 + J5_CPU_CONNECTOR_PIN_Y_WINDOW
        ]
        pins_seen = {str(text.get("text") or "").strip() for text in pin_texts}
        if not expected.issubset(pins_seen):
            continue
        ys = [float(text["y"]) for text in pin_texts]
        component["pins"] = list(expected_pins)
        component["bbox"] = (
            x1,
            y1,
            x2,
            max(y2, max(ys)),
        )
        component["x"] = round(float(component["bbox"][0]), 2)  # type: ignore[index]
        component["y"] = round(float(component["bbox"][1]), 2)  # type: ignore[index]
        component["width"] = round(float(component["bbox"][2]) - float(component["bbox"][0]), 2)  # type: ignore[index]
        component["height"] = round(float(component["bbox"][3]) - float(component["bbox"][1]), 2)  # type: ignore[index]
        component["pin_inference_source"] = "static_j5_cpu_connector_texts"
        component["static_connector_probe_x"] = round(x2, 3)


def normalize_j1_cpu_connector_component(
    texts: list[dict[str, object]],
    components: list[dict[str, object]],
    expected_connector_catalog: dict[str, list[str]] | None = None,
) -> None:
    for component in components:
        if str(component.get("refdes") or "").strip() != "J1":
            continue
        bbox = component["bbox"]  # type: ignore[assignment]
        x1, y1, x2, y2 = (float(bbox[0]), float(bbox[1]), float(bbox[2]), float(bbox[3]))
        expected_pins = expected_connector_pins(expected_connector_catalog, "J1")
        if not expected_pins:
            continue
        expected = set(expected_pins)
        pin_texts = [
            text
            for text in texts
            if str(text.get("text") or "").strip() in expected
            and x1 - 12.0 <= float(text["x"]) <= x2 + 12.0
            and y1 - 2.0 <= float(text["y"]) <= y1 + J1_CPU_CONNECTOR_PIN_Y_WINDOW
        ]
        pins_seen = {str(text.get("text") or "").strip() for text in pin_texts}
        if not expected.issubset(pins_seen):
            continue
        xs = [float(text["x"]) for text in pin_texts]
        ys = [float(text["y"]) for text in pin_texts]
        component["pins"] = list(expected_pins)
        component["bbox"] = (
            x1,
            y1,
            x2,
            max(y2, max(ys)),
        )
        component["x"] = round(float(component["bbox"][0]), 2)  # type: ignore[index]
        component["y"] = round(float(component["bbox"][1]), 2)  # type: ignore[index]
        component["width"] = round(float(component["bbox"][2]) - float(component["bbox"][0]), 2)  # type: ignore[index]
        component["height"] = round(float(component["bbox"][3]) - float(component["bbox"][1]), 2)  # type: ignore[index]
        component["pin_inference_source"] = "static_j1_cpu_connector_texts"
        component["static_connector_probe_x"] = round(min(xs), 3)


def normalize_j2_connector_component(
    texts: list[dict[str, object]],
    components: list[dict[str, object]],
    expected_connector_catalog: dict[str, list[str]] | None = None,
) -> None:
    for component in components:
        if str(component.get("refdes") or "").strip() != "J2":
            continue
        bbox = component["bbox"]  # type: ignore[assignment]
        x1, y1, x2, y2 = (float(bbox[0]), float(bbox[1]), float(bbox[2]), float(bbox[3]))
        expected_pins = expected_connector_pins(expected_connector_catalog, "J2")
        if not expected_pins:
            continue
        expected = set(expected_pins)
        pin_texts = [
            text
            for text in texts
            if str(text.get("text") or "").strip() in expected
            and x1 - 4.0 <= float(text["x"]) <= x2 + 4.0
            and y1 - 4.0 <= float(text["y"]) <= y2 + 4.0
        ]
        pins_seen = {str(text.get("text") or "").strip() for text in pin_texts}
        if not expected.issubset(pins_seen):
            continue
        component["pins"] = list(expected_pins)
        component["pin_inference_source"] = "static_j2_connector_texts"


def normalize_oscillator_components(
    texts: list[dict[str, object]],
    components: list[dict[str, object]],
    expected_ic_catalog: dict[str, dict[str, object]] | None = None,
) -> None:
    oscillator_catalog = {
        refdes: catalog
        for refdes, catalog in (expected_ic_catalog or {}).items()
        if str(catalog.get("category") or "").strip() == "oscillator"
    }
    if not oscillator_catalog:
        return
    for component in components:
        refdes = str(component.get("refdes") or "").strip().upper()
        catalog = oscillator_catalog.get(refdes)
        if not catalog:
            continue
        bbox = component["bbox"]  # type: ignore[assignment]
        x1, y1, x2, y2 = (float(bbox[0]), float(bbox[1]), float(bbox[2]), float(bbox[3]))
        expected_pins = sorted(
            {str(pin) for pin in catalog.get("pins", [])}, key=pin_number_sort_key
        )
        if not expected_pins:
            continue
        labels_in_box = {
            str(text.get("text") or "").strip().upper()
            for text in texts
            if point_in_bbox((float(text["x"]), float(text["y"])), (x1, y1, x2, y2), pad=4.0)
        }
        if len(labels_in_box & {"VCC", "GND", "OUT"}) < 2:
            continue
        pin_texts = [
            text
            for text in texts
            if str(text.get("text") or "").strip() in expected_pins
            and PIN_TEXT_RE.match(str(text.get("text") or "").strip())
            and not fragmented_ic_pin_text(text, texts)
            and point_in_bbox((float(text["x"]), float(text["y"])), (x1, y1, x2, y2), pad=4.0)
        ]
        if len({str(text.get("text") or "").strip() for text in pin_texts}) < 2:
            continue
        component["pins"] = expected_pins
        component["pin_inference_source"] = "static_oscillator_pin_texts"


def normalize_u64_fpga_component(
    texts: list[dict[str, object]],
    components: list[dict[str, object]],
) -> None:
    for component in components:
        if str(component.get("refdes") or "").strip() != "U64":
            continue
        bbox = component["bbox"]  # type: ignore[assignment]
        x1, y1, x2, y2 = (float(bbox[0]), float(bbox[1]), float(bbox[2]), float(bbox[3]))
        existing_pins = {str(pin) for pin in component.get("pins", [])}
        pin_texts = [
            text
            for text in texts
            if PIN_TEXT_RE.match(str(text.get("text") or "").strip())
            and x1 - 4.0 <= float(text["x"]) <= x2 + 8.0
            and y1 - 4.0 <= float(text["y"]) <= y1 + U64_FPGA_PIN_TEXT_Y_WINDOW
        ]
        if not pin_texts:
            continue
        pins_seen = {str(text.get("text") or "").strip() for text in pin_texts}
        if not pins_seen - existing_pins:
            continue
        ys = [float(text["y"]) for text in pin_texts]
        component["pins"] = sorted(existing_pins | pins_seen, key=pin_number_sort_key)
        component["bbox"] = (
            x1,
            y1,
            x2,
            max(y2, max(ys)),
        )
        component["x"] = round(float(component["bbox"][0]), 2)  # type: ignore[index]
        component["y"] = round(float(component["bbox"][1]), 2)  # type: ignore[index]
        component["width"] = round(float(component["bbox"][2]) - float(component["bbox"][0]), 2)  # type: ignore[index]
        component["height"] = round(float(component["bbox"][3]) - float(component["bbox"][1]), 2)  # type: ignore[index]
        component["pin_inference_source"] = "static_u64_fpga_extended_pin_texts"


def normalize_u15_cpu_component(
    texts: list[dict[str, object]],
    components: list[dict[str, object]],
) -> None:
    for component in components:
        if str(component.get("refdes") or "").strip() != "U15":
            continue
        bbox = component["bbox"]  # type: ignore[assignment]
        x1, y1, x2, y2 = (float(bbox[0]), float(bbox[1]), float(bbox[2]), float(bbox[3]))
        existing_pins = {str(pin) for pin in component.get("pins", [])}
        min_x, max_x = U15_CPU_PIN_TEXT_X_WINDOW
        pin_texts = [
            text
            for text in texts
            if PIN_TEXT_RE.match(str(text.get("text") or "").strip())
            and min_x <= float(text["x"]) <= max_x
            and y1 - 4.0 <= float(text["y"]) <= y2 + U15_CPU_PIN_TEXT_Y_EXTRA
        ]
        if not pin_texts:
            continue
        pins_seen = {str(text.get("text") or "").strip() for text in pin_texts}
        if not pins_seen - existing_pins:
            continue
        xs = [float(text["x"]) for text in pin_texts]
        ys = [float(text["y"]) for text in pin_texts]
        component["pins"] = sorted(existing_pins | pins_seen, key=pin_number_sort_key)
        component["bbox"] = (
            min(x1, min(xs)),
            y1,
            max(x2, max(xs)),
            max(y2, max(ys)),
        )
        component["x"] = round(float(component["bbox"][0]), 2)  # type: ignore[index]
        component["y"] = round(float(component["bbox"][1]), 2)  # type: ignore[index]
        component["width"] = round(float(component["bbox"][2]) - float(component["bbox"][0]), 2)  # type: ignore[index]
        component["height"] = round(float(component["bbox"][3]) - float(component["bbox"][1]), 2)  # type: ignore[index]
        component["pin_inference_source"] = "static_u15_cpu_extended_pin_texts"


def normalize_visible_ic_pin_texts(
    texts: list[dict[str, object]],
    components: list[dict[str, object]],
    segments: list[Segment],
) -> None:
    for component in components:
        refdes = str(component.get("refdes") or "").strip()
        if not PIN_TEXT_OWNER_REFDES_RE.match(refdes):
            continue
        existing_pins = {str(pin) for pin in component.get("pins", [])}
        if not existing_pins:
            continue
        search_bbox = pin_text_search_bbox(component, texts)
        pin_texts: list[dict[str, object]] = []
        for text in texts:
            value = str(text.get("text") or "").strip()
            if not PIN_TEXT_RE.match(value) or fragmented_ic_pin_text(text, texts):
                continue
            point = (float(text["x"]), float(text["y"]))
            if not point_in_bbox(point, search_bbox, pad=0.0):
                continue
            if segments:
                nearest = nearest_segment(point, segments, allowed_kinds={"wire"})
                if nearest is None or nearest[1] > IC_VISIBLE_PIN_TEXT_WIRE_DISTANCE:
                    continue
            pin_texts.append(text)
        if not pin_texts:
            continue
        pins_seen = {str(text.get("text") or "").strip() for text in pin_texts}
        if not pins_seen - existing_pins:
            continue
        xs = [float(text["x"]) for text in pin_texts]
        ys = [float(text["y"]) for text in pin_texts]
        bbox = component["bbox"]  # type: ignore[assignment]
        x1, y1, x2, y2 = (float(bbox[0]), float(bbox[1]), float(bbox[2]), float(bbox[3]))
        component["pins"] = sorted(existing_pins | pins_seen, key=pin_number_sort_key)
        component["bbox"] = (
            min(x1, min(xs)),
            min(y1, min(ys)),
            max(x2, max(xs)),
            max(y2, max(ys)),
        )
        component["x"] = round(float(component["bbox"][0]), 2)  # type: ignore[index]
        component["y"] = round(float(component["bbox"][1]), 2)  # type: ignore[index]
        component["width"] = round(float(component["bbox"][2]) - float(component["bbox"][0]), 2)  # type: ignore[index]
        component["height"] = round(float(component["bbox"][3]) - float(component["bbox"][1]), 2)  # type: ignore[index]


def passive_pin_points_from_geometry(
    component: dict[str, object],
    segments: list[Segment],
    bbox_pad: float = 6.0,
) -> dict[str, tuple[float, float]]:
    bbox = component["bbox"]  # type: ignore[assignment]
    x1, y1, x2, y2 = (float(bbox[0]), float(bbox[1]), float(bbox[2]), float(bbox[3]))
    cx = (x1 + x2) / 2.0
    cy = (y1 + y2) / 2.0
    horizontal = (x2 - x1) >= (y2 - y1)
    points: list[tuple[float, float]] = []
    for segment in segments:
        if segment.kind != "wire":
            continue
        if not bboxes_overlap(segment.bbox, (x1, y1, x2, y2), pad=bbox_pad):
            continue
        for point in segment.endpoints:
            if point_in_bbox(point, (x1, y1, x2, y2), pad=bbox_pad):
                points.append(point)

    if horizontal:
        left_points = [point for point in points if point[0] <= cx]
        right_points = [point for point in points if point[0] >= cx]
        pin1 = (
            min(left_points, key=lambda point: (point[0], abs(point[1] - cy)))
            if left_points
            else (x1, cy)
        )
        pin2 = (
            max(right_points, key=lambda point: (point[0], -abs(point[1] - cy)))
            if right_points
            else (x2, cy)
        )
    else:
        top_points = [point for point in points if point[1] <= cy]
        bottom_points = [point for point in points if point[1] >= cy]
        pin1 = (
            min(top_points, key=lambda point: (point[1], abs(point[0] - cx)))
            if top_points
            else (cx, y1)
        )
        pin2 = (
            max(bottom_points, key=lambda point: (point[1], -abs(point[0] - cx)))
            if bottom_points
            else (cx, y2)
        )
    return {"1": pin1, "2": pin2}


def passive_pin_points_from_refdes_text(
    component: dict[str, object],
    texts: list[dict[str, object]],
    segments: list[Segment],
    max_distance: float = 8.0,
) -> dict[str, tuple[float, float]]:
    refdes = str(component.get("refdes") or "").strip()
    if not refdes:
        return {}
    bbox = component["bbox"]  # type: ignore[assignment]
    x1, y1, x2, y2 = (float(bbox[0]), float(bbox[1]), float(bbox[2]), float(bbox[3]))
    component_center = ((x1 + x2) / 2.0, (y1 + y2) / 2.0)
    points: dict[str, tuple[float, float]] = {}
    refdes_texts = [
        text
        for text in texts
        if str(text.get("text") or "").strip() == refdes
        and point_in_bbox((float(text["x"]), float(text["y"])), (x1, y1, x2, y2), pad=8.0)
    ]
    for text in refdes_texts:
        text_point = (float(text["x"]), float(text["y"]))
        nearest = nearest_segment(text_point, segments, allowed_kinds={"wire"})
        if nearest is None:
            continue
        segment, dist, nearest_point = nearest
        if dist > max_distance or not point_in_bbox(nearest_point, (x1, y1, x2, y2), pad=12.0):
            continue
        dx = nearest_point[0] - text_point[0]
        dy = nearest_point[1] - text_point[1]
        if segment.orientation == "horizontal":
            pin_number = "1" if nearest_point[0] <= text_point[0] else "2"
        elif segment.orientation == "vertical":
            pin_number = "1" if nearest_point[1] <= text_point[1] else "2"
        elif abs(dx) >= abs(dy):
            pin_number = "1" if nearest_point[0] <= text_point[0] else "2"
        else:
            pin_number = "1" if nearest_point[1] <= text_point[1] else "2"
        previous = points.get(pin_number)
        if previous is None or distance(nearest_point, text_point) < distance(
            previous, component_center
        ):
            points[pin_number] = nearest_point
    return points


def passive_bbox_has_multiple_refdes(
    component: dict[str, object],
    texts: list[dict[str, object]],
) -> bool:
    bbox = component["bbox"]  # type: ignore[assignment]
    labels = {
        str(text.get("text") or "").strip()
        for text in texts
        if UNNUMBERED_PASSIVE_REFDES_RE.match(str(text.get("text") or "").strip())
        and point_in_bbox((float(text["x"]), float(text["y"])), bbox, pad=4.0)  # type: ignore[arg-type]
    }
    return len(labels) > 1


def r5_unit_label_text(
    component: dict[str, object],
    texts: list[dict[str, object]],
) -> dict[str, object] | None:
    symbol_label = str(component.get("symbol_label") or "").strip().upper()
    if not symbol_label.startswith("R5-"):
        return None
    bbox = component["bbox"]  # type: ignore[assignment]
    candidates = [
        text
        for text in texts
        if str(text.get("text") or "").strip().upper() == symbol_label
        and point_in_bbox((float(text["x"]), float(text["y"])), bbox, pad=8.0)  # type: ignore[arg-type]
    ]
    if not candidates:
        return None
    center = bbox_center(bbox)  # type: ignore[arg-type]
    return min(candidates, key=lambda text: distance((float(text["x"]), float(text["y"])), center))


def r5_network_pin_point_from_geometry(
    component: dict[str, object],
    texts: list[dict[str, object]],
    segments: list[Segment],
    max_distance: float = 16.0,
) -> tuple[tuple[float, float], tuple[float, float]] | None:
    if str(component.get("refdes") or "").strip().upper() != "R5":
        return None
    unit = str(component.get("unit") or "").strip().upper()
    if not unit:
        return None
    label = r5_unit_label_text(component, texts)
    if not label:
        return None
    bbox = component["bbox"]  # type: ignore[assignment]
    label_point = (float(label["x"]), float(label["y"]))

    if unit == "C":
        power_texts = [
            text
            for text in texts
            if str(text.get("text") or "").strip().upper() == "+5V"
            and point_in_bbox((float(text["x"]), float(text["y"])), bbox, pad=8.0)  # type: ignore[arg-type]
        ]
        for power_text in sorted(
            power_texts,
            key=lambda text: distance((float(text["x"]), float(text["y"])), label_point),
        ):
            power_point = (float(power_text["x"]), float(power_text["y"]))
            nearest = nearest_segment(power_point, segments, allowed_kinds={"wire"})
            if nearest is None:
                continue
            _segment, dist, nearest_point = nearest
            if dist <= max_distance and point_in_bbox(nearest_point, bbox, pad=12.0):  # type: ignore[arg-type]
                return nearest_point, label_point

    nearest = nearest_segment(label_point, segments, allowed_kinds={"wire"})
    if nearest is None:
        return None
    _segment, dist, nearest_point = nearest
    if dist > max_distance or not point_in_bbox(nearest_point, bbox, pad=12.0):  # type: ignore[arg-type]
        return None
    return nearest_point, label_point


def r5_physical_pin_for_unit(unit: str) -> str:
    normalized = unit.strip().upper()
    if normalized == "C":
        return "1"
    match = re.fullmatch(r"(\d+)/9", normalized)
    if not match:
        return ""
    return str(int(match.group(1)) + 1)


def r5_visible_physical_pin_text(
    pin_number: str,
    label_point: tuple[float, float],
    texts: list[dict[str, object]],
    min_y_delta: float = -15.0,
) -> dict[str, object] | None:
    lx, ly = label_point
    candidates = [
        text
        for text in texts
        if str(text.get("text") or "").strip() == pin_number
        and abs(float(text["x"]) - lx) <= 18.0
        and min_y_delta <= float(text["y"]) - ly <= 45.0
    ]
    if not candidates:
        return None
    return min(
        candidates,
        key=lambda text: (
            abs(float(text["x"]) - lx) + abs(float(text["y"]) - ly),
            float(text["y"]),
            float(text["x"]),
        ),
    )


def r5_contact_point_from_pin_number_text(
    number_text: dict[str, object],
    segments: list[Segment],
    max_distance: float = 3.6,
) -> tuple[float, float]:
    point = (float(number_text["x"]), float(number_text["y"]))
    nearest = nearest_segment(point, segments, allowed_kinds={"wire"})
    if nearest is None:
        return point
    _segment, dist, nearest_point = nearest
    if dist > max_distance:
        return point
    return nearest_point


def r5_common_power_point(
    component: dict[str, object],
    texts: list[dict[str, object]],
    segments: list[Segment],
    label_point: tuple[float, float],
) -> tuple[float, float] | None:
    bbox = component["bbox"]  # type: ignore[assignment]
    power_texts = [
        text
        for text in texts
        if str(text.get("text") or "").strip().upper() == "+5V"
        and point_in_bbox((float(text["x"]), float(text["y"])), bbox, pad=8.0)  # type: ignore[arg-type]
    ]
    for power_text in sorted(
        power_texts, key=lambda text: distance((float(text["x"]), float(text["y"])), label_point)
    ):
        power_point = (float(power_text["x"]), float(power_text["y"]))
        nearest = nearest_segment(power_point, segments, allowed_kinds={"wire"})
        if nearest is None:
            continue
        _segment, dist, nearest_point = nearest
        if dist <= 16.0 and point_in_bbox(nearest_point, bbox, pad=12.0):  # type: ignore[arg-type]
            return nearest_point
    return None


def r5_network_physical_pin_candidates_from_geometry(
    components: list[dict[str, object]],
    texts: list[dict[str, object]],
    segments: list[Segment],
) -> list[dict[str, object]]:
    best_by_pin: dict[str, tuple[tuple[int, float], dict[str, object]]] = {}
    for component in components:
        if str(component.get("refdes") or "").strip().upper() != "R5":
            continue
        unit = str(component.get("unit") or "").strip().upper()
        pin_number = r5_physical_pin_for_unit(unit)
        if not pin_number:
            continue
        label = r5_unit_label_text(component, texts)
        if not label:
            continue
        label_point = (float(label["x"]), float(label["y"]))
        min_number_y_delta = -15.0 if unit == "C" else 12.0
        number_text = r5_visible_physical_pin_text(
            pin_number, label_point, texts, min_y_delta=min_number_y_delta
        )
        point: tuple[float, float] | None = None
        source = "synthetic_r5_network_pin_from_visible_pin_number"
        if unit == "C":
            point = r5_common_power_point(component, texts, segments, label_point)
            if point is None and number_text is not None:
                point = r5_contact_point_from_pin_number_text(number_text, segments)
            source = "synthetic_r5_network_common_pin_from_power_geometry"
        elif number_text is not None:
            point = r5_contact_point_from_pin_number_text(number_text, segments)
        else:
            fallback = r5_network_pin_point_from_geometry(component, texts, segments)
            if fallback is None:
                continue
            point = fallback[0]
            source = "synthetic_r5_network_pin_from_unit_label_geometry"

        if point is None:
            continue
        nearest = nearest_segment(point, segments, allowed_kinds={"wire"})
        nearest_distance = nearest[1] if nearest is not None else math.inf
        quality = (
            1 if number_text is not None else 0,
            -nearest_distance if math.isfinite(nearest_distance) else -9999.0,
        )
        if unit == "C":
            quality = (2, -nearest_distance if math.isfinite(nearest_distance) else -9999.0)
        candidate = {
            "component_occurrence_id": component["component_occurrence_id"],
            "refdes": "R5",
            "unit": "",
            "symbol_label": component["symbol_label"],
            "pin_number": pin_number,
            "x": round(point[0], 3),
            "y": round(point[1], 3),
            "text_x": round(label_point[0], 3),
            "text_y": round(label_point[1], 3),
            "source": source,
            "r5_unit": unit,
            "r5_unit_label": component["symbol_label"],
        }
        if unit == "C":
            candidate["power_net_label"] = "+5V"
        else:
            candidate["max_pin_distance"] = 3.6
        previous = best_by_pin.get(pin_number)
        if previous is None or quality > previous[0]:
            best_by_pin[pin_number] = (quality, candidate)

    return [
        candidate
        for _quality, candidate in sorted(
            best_by_pin.values(), key=lambda item: pin_number_sort_key(item[1]["pin_number"])
        )
    ]


def text_identity(text: dict[str, object]) -> tuple[str, float, float]:
    return (
        str(text.get("text") or "").strip(),
        round(float(text["x"]), 3),
        round(float(text["y"]), 3),
    )


def fragmented_ic_pin_text(
    text: dict[str, object],
    texts: list[dict[str, object]],
) -> bool:
    value = str(text.get("text") or "").strip()
    if value == "0":
        return True
    if value != "1":
        return False
    x = float(text["x"])
    y = float(text["y"])
    return any(
        str(candidate.get("text") or "").strip() == "0"
        and abs(float(candidate["x"]) - x) <= 1.5
        and 0.0 < abs(float(candidate["y"]) - y) <= 4.0
        for candidate in texts
    )


def stacked_memory_component_band(
    component: dict[str, object],
    texts: list[dict[str, object]],
    x_pad: float = 24.0,
    y_pad: float = 8.0,
) -> tuple[float, float] | None:
    refdes = str(component.get("refdes") or "").strip().upper()
    if not STACKED_MEMORY_REFDES_RE.match(refdes):
        return None
    bbox = component["bbox"]  # type: ignore[assignment]
    x1, y1, x2, y2 = (float(bbox[0]), float(bbox[1]), float(bbox[2]), float(bbox[3]))
    label_texts = [
        text
        for text in texts
        if str(text.get("raw_text") or text.get("text") or "").strip().upper() == refdes
        and x1 - x_pad <= float(text["x"]) <= x2 + x_pad
        and y1 - 80.0 <= float(text["y"]) <= y2 + 80.0
    ]
    if not label_texts:
        return None
    label = min(label_texts, key=lambda text: abs(float(text["x"]) - ((x1 + x2) / 2.0)))
    label_y = float(label["y"])
    type_texts = [
        text
        for text in texts
        if STACKED_MEMORY_TYPE_TEXT_RE.match(
            str(text.get("raw_text") or text.get("text") or "").strip().upper()
        )
        and x1 - x_pad <= float(text["x"]) <= x2 + x_pad
        and text is not label
    ]
    candidates: list[tuple[int, float, float, float]] = []
    for text in type_texts:
        type_y = float(text["y"])
        height = abs(type_y - label_y)
        if not 28.0 <= height <= 150.0:
            continue
        low = min(label_y, type_y) - y_pad
        high = max(label_y, type_y) + y_pad
        contains_other_refdes = any(
            str(candidate.get("raw_text") or candidate.get("text") or "").strip().upper() != refdes
            and PIN_TEXT_OWNER_REFDES_RE.match(
                str(candidate.get("raw_text") or candidate.get("text") or "").strip().upper()
            )
            and x1 - x_pad <= float(candidate["x"]) <= x2 + x_pad
            and low <= float(candidate["y"]) <= high
            for candidate in texts
        )
        if contains_other_refdes:
            continue
        pin_count = sum(
            1
            for candidate in texts
            if PIN_TEXT_RE.match(str(candidate.get("text") or "").strip())
            and x1 - x_pad <= float(candidate["x"]) <= x2 + x_pad
            and low <= float(candidate["y"]) <= high
        )
        if pin_count < 2:
            continue
        candidates.append((pin_count, -height, low, high))
    if not candidates:
        return None
    _, _, low, high = max(candidates)
    return (low, high)


def rectangular_ic_component_band(
    component: dict[str, object],
    texts: list[dict[str, object]],
    x_pad: float = 24.0,
    y_pad: float = 8.0,
) -> tuple[float, float] | None:
    refdes = str(component.get("refdes") or "").strip().upper()
    if not IC_REFDES_RE.match(refdes) or str(component.get("unit") or "").strip():
        return None
    if STACKED_MEMORY_REFDES_RE.match(refdes):
        return None
    bbox = component["bbox"]  # type: ignore[assignment]
    x1, y1, x2, y2 = (float(bbox[0]), float(bbox[1]), float(bbox[2]), float(bbox[3]))
    label_texts = [
        text
        for text in texts
        if str(text.get("raw_text") or text.get("text") or "").strip().upper() == refdes
        and x1 - x_pad <= float(text["x"]) <= x2 + x_pad
        and y1 - 80.0 <= float(text["y"]) <= y2 + 80.0
    ]
    if not label_texts:
        return None
    nearby_refdes_labels = {
        str(text.get("raw_text") or text.get("text") or "").strip().upper()
        for text in texts
        if PIN_TEXT_OWNER_REFDES_RE.match(
            str(text.get("raw_text") or text.get("text") or "").strip().upper()
        )
        and x1 - x_pad <= float(text["x"]) <= x2 + x_pad
        and y1 <= float(text["y"]) <= y2
    }
    if len(nearby_refdes_labels) < 2:
        return None
    cx = (x1 + x2) / 2.0
    label = min(
        label_texts,
        key=lambda text: (abs(float(text["x"]) - cx), abs(float(text["y"]) - ((y1 + y2) / 2.0))),
    )
    label_y = float(label["y"])
    type_texts = [
        text
        for text in texts
        if text is not label
        and RECTANGULAR_IC_TYPE_TEXT_RE.match(
            str(text.get("raw_text") or text.get("text") or "").strip().upper()
        )
        and not REFDES_RE.match(str(text.get("raw_text") or text.get("text") or "").strip().upper())
        and x1 - x_pad <= float(text["x"]) <= x2 + x_pad
        and y1 - 24.0 <= float(text["y"]) <= y2 + 24.0
    ]
    candidates: list[tuple[int, float, float, float]] = []
    for text in type_texts:
        type_y = float(text["y"])
        height = abs(type_y - label_y)
        if not 28.0 <= height <= 160.0:
            continue
        low = min(label_y, type_y) - y_pad
        high = max(label_y, type_y) + y_pad
        contains_other_refdes = any(
            str(candidate.get("raw_text") or candidate.get("text") or "").strip().upper() != refdes
            and PIN_TEXT_OWNER_REFDES_RE.match(
                str(candidate.get("raw_text") or candidate.get("text") or "").strip().upper()
            )
            and x1 - x_pad <= float(candidate["x"]) <= x2 + x_pad
            and low <= float(candidate["y"]) <= high
            for candidate in texts
        )
        if contains_other_refdes:
            continue
        pin_count = sum(
            1
            for candidate in texts
            if PIN_TEXT_RE.match(str(candidate.get("text") or "").strip())
            and x1 - x_pad <= float(candidate["x"]) <= x2 + x_pad
            and low <= float(candidate["y"]) <= high
        )
        if pin_count < 2:
            continue
        candidates.append((pin_count, -height, low, high))
    if not candidates:
        return None
    _, _, low, high = max(candidates)
    return (low, high)


def pin_text_search_bbox(
    component: dict[str, object],
    texts: list[dict[str, object]],
) -> tuple[float, float, float, float]:
    refdes = str(component.get("refdes") or "").strip()
    bbox = component["bbox"]  # type: ignore[assignment]
    x1, y1, x2, y2 = (float(bbox[0]), float(bbox[1]), float(bbox[2]), float(bbox[3]))
    if str(component.get("pin_inference_source") or "") == "static_oscillator_pin_texts":
        return expand_bbox((x1, y1, x2, y2), 4.0)
    if static_probe_pin_component(component):
        return expand_bbox((x1, y1, x2, y2), 2.0)
    if str(component.get("pin_inference_source") or "") in {
        "reproduced_svg_single_geometry",
        "reproduced_svg_unit_geometry",
    }:
        return expand_bbox((x1, y1, x2, y2), 2.0)
    if STACKED_MEMORY_REFDES_RE.match(refdes):
        band = stacked_memory_component_band(component, texts)
        if band is not None:
            low, high = band
            return (x1 - 24.0, low, x2 + 24.0, high)
    elif IC_REFDES_RE.match(refdes):
        band = rectangular_ic_component_band(component, texts)
        if band is not None:
            low, high = band
            return (x1 - 24.0, low, x2 + 24.0, high)
    bbox_pad = IC_VISIBLE_PIN_TEXT_BBOX_PAD if IC_REFDES_RE.match(refdes) else 18.0
    return expand_bbox((x1, y1, x2, y2), bbox_pad)


def local_unit_pin_texts(
    component: dict[str, object],
    texts: list[dict[str, object]],
    x_radius: float = 46.0,
    y_above: float = 32.0,
    y_below: float = 32.0,
) -> list[dict[str, object]]:
    refdes = str(component.get("refdes") or "").strip()
    unit = str(component.get("unit") or "").strip()
    symbol_label = str(component.get("symbol_label") or "").strip()
    if not unit or not IC_REFDES_RE.match(refdes) or not symbol_label:
        return []
    label_points = [
        (float(text["x"]), float(text["y"]))
        for text in texts
        if str(text.get("text") or "").strip().upper() == symbol_label.upper()
    ]
    if not label_points:
        return []
    bbox = component["bbox"]  # type: ignore[assignment]
    label_point = min(
        label_points,
        key=lambda point: distance(point, bbox_center(bbox)),  # type: ignore[arg-type]
    )
    lx, ly = label_point
    upper_limit = ly - y_above
    lower_limit = ly + y_below
    previous_unit_label_y = [
        float(text["y"])
        for text in texts
        if str(text.get("text") or "").strip().upper() != symbol_label.upper()
        and re.fullmatch(r"U\d+[A-Z]?", str(text.get("text") or "").strip().upper())
        and abs(float(text["x"]) - lx) <= x_radius
        and ly - y_above - 12.0 <= float(text["y"]) < ly
    ]
    if previous_unit_label_y:
        upper_limit = max(upper_limit, max(previous_unit_label_y) + 3.0)
    next_unit_label_y = [
        float(text["y"])
        for text in texts
        if str(text.get("text") or "").strip().upper() != symbol_label.upper()
        and re.fullmatch(r"U\d+[A-Z]?", str(text.get("text") or "").strip().upper())
        and abs(float(text["x"]) - lx) <= x_radius
        and ly < float(text["y"]) <= ly + y_below + 12.0
    ]
    if next_unit_label_y:
        lower_limit = min(lower_limit, min(next_unit_label_y) - 3.0)
    result = [
        text
        for text in texts
        if PIN_TEXT_RE.match(str(text.get("text") or "").strip())
        and not fragmented_ic_pin_text(text, texts)
        and abs(float(text["x"]) - lx) <= x_radius
        and upper_limit <= float(text["y"]) <= lower_limit
    ]
    return sorted(
        result, key=lambda text: (float(text["y"]), float(text["x"]), str(text.get("text") or ""))
    )


def static_probe_pin_component(component: dict[str, object]) -> bool:
    return str(component.get("pin_inference_source") or "") in {
        "static_staggered_connector_texts",
        "static_j5_cpu_connector_texts",
        "static_j1_cpu_connector_texts",
    }


def local_static_connector_pin_wire_point(
    text_point: tuple[float, float],
    segments: list[Segment],
) -> tuple[float, float] | None:
    text_x, text_y = text_point
    candidates: list[tuple[float, float, float, tuple[float, float]]] = []
    for segment in segments:
        if segment.kind != "wire" or segment.orientation != "horizontal":
            continue
        y_delta = abs(segment.y1 - text_y)
        if y_delta > STATIC_CONNECTOR_LOCAL_PIN_STUB_Y_TOLERANCE:
            continue
        left = min(segment.x1, segment.x2)
        right = max(segment.x1, segment.x2)
        if left >= text_x and left - text_x <= STATIC_CONNECTOR_LOCAL_PIN_STUB_X_GAP:
            point = (left, segment.y1)
        elif left <= text_x <= right:
            point = (text_x, segment.y1)
        else:
            continue
        candidates.append((y_delta, abs(point[0] - text_x), -segment.length, point))
    if not candidates:
        return None
    return min(candidates, key=lambda row: row[:3])[3]


def static_j5_connector_power_pin_candidates(
    component: dict[str, object],
    texts: list[dict[str, object]],
    expected: set[str],
) -> list[dict[str, object]]:
    if str(component.get("pin_inference_source") or "") != "static_j5_cpu_connector_texts":
        return []
    bbox = component["bbox"]  # type: ignore[assignment]
    x1, y1, x2, _y2 = (float(bbox[0]), float(bbox[1]), float(bbox[2]), float(bbox[3]))
    pin_texts = [
        text
        for text in texts
        if str(text.get("text") or "").strip() in expected
        and x1 - 12.0 <= float(text["x"]) <= x2 + 12.0
        and y1 - 2.0 <= float(text["y"]) <= y1 + J5_CPU_CONNECTOR_PIN_Y_WINDOW
    ]
    if not pin_texts:
        return []
    probe_x = float(component.get("static_connector_probe_x", x2))
    probe_side_x = max(float(text["x"]) for text in pin_texts)
    probe_side_pins = [text for text in pin_texts if abs(float(text["x"]) - probe_side_x) <= 1.5]
    if not probe_side_pins:
        return []
    candidates: list[dict[str, object]] = []
    for label in texts:
        power_label = normalized_power_label(label.get("text"))
        if not power_label:
            continue
        label_x = float(label["x"])
        label_y = float(label["y"])
        if not (x1 - 12.0 <= label_x <= x2 + 12.0):
            continue
        if not (y1 - 2.0 <= label_y <= y1 + J5_CPU_CONNECTOR_PIN_Y_WINDOW):
            continue
        if label_x < (probe_side_x + probe_x) / 2.0:
            continue
        pin_text = min(probe_side_pins, key=lambda text: abs(float(text["y"]) - label_y))
        if abs(float(pin_text["y"]) - label_y) > STATIC_J5_POWER_LABEL_PIN_Y_TOLERANCE:
            continue
        candidates.append(
            {
                "pin_number": str(pin_text.get("text") or "").strip(),
                "x": probe_x,
                "y": float(pin_text["y"]),
                "text_x": label_x,
                "text_y": label_y,
                "source": "synthetic_static_connector_power_pin_from_label",
                "power_net_label": power_label,
                "pin_label_text": str(label.get("text") or "").strip(),
            }
        )
    return candidates


def default_pin_text_component(component: dict[str, object]) -> bool:
    return static_probe_pin_component(component) or str(
        component.get("pin_inference_source") or ""
    ) in {
        "static_j2_connector_texts",
        "static_oscillator_pin_texts",
        "reproduced_svg_ic_geometry",
        "reproduced_svg_single_geometry",
        "reproduced_svg_unit_geometry",
    }


def power_net_for_pin_label(label_info: object) -> str:
    if not isinstance(label_info, dict):
        return ""
    values = {
        str(label_info.get("pin_label") or "").strip().upper(),
        str(label_info.get("package_pin_name") or "").strip().upper(),
    }
    if values & {"VCC", "VDD", "+5V", "5V"}:
        return "+5V"
    if values & {"GND", "VSS"}:
        return "GND"
    return ""


def normalized_power_label(value: object) -> str:
    upper = str(value or "").strip().upper()
    if upper in {"+5V", "VCC", "VDD", "5V", "SLOT_+5V"}:
        return "+5V"
    if upper in {"GND", "VSS", "SLOT_GND"}:
        return "GND"
    return ""


def normalized_pin_label_values(label_info: object) -> list[str]:
    if not isinstance(label_info, dict):
        return []
    values: list[str] = []
    for key in ("pin_label", "package_pin_name"):
        value = str(label_info.get(key) or "").strip().upper()
        if not value or value in values:
            continue
        values.append(value)
    return values


def pin_label_is_no_connect(label_info: object) -> bool:
    if not isinstance(label_info, dict):
        return False
    connectivity_state = str(label_info.get("connectivity_state") or "").strip()
    if connectivity_state == "connected":
        return False
    if connectivity_state == "no_connect":
        return True
    return any(value == "NC" for value in normalized_pin_label_values(label_info))


def no_connect_pin_label(label_info: object) -> str:
    if not isinstance(label_info, dict):
        return "NC"
    for value in normalized_pin_label_values(label_info):
        if value:
            return value
    return "NC"


def power_label_text_matches(net_name: str, text: dict[str, object]) -> bool:
    value = str(text.get("text") or "").strip().upper()
    if net_name == "+5V":
        return value in {"+5V", "VCC", "VDD"}
    if net_name == "GND":
        return value in {"GND", "VSS"}
    return False


def synthesize_hidden_ic_power_pins(
    texts: list[dict[str, object]],
    components: list[dict[str, object]],
    segments: list[Segment],
    expected_ic_catalog: dict[str, dict[str, object]],
    pins: list[dict[str, object]],
    seen: set[tuple[str, str, str, float, float]],
) -> None:
    existing_by_refdes: dict[str, set[str]] = defaultdict(set)
    for pin in pins:
        refdes = str(pin.get("refdes") or "").strip().upper()
        pin_number = str(pin.get("pin_number") or "").strip()
        if refdes and pin_number:
            existing_by_refdes[refdes].add(pin_number)
    components_by_refdes: dict[str, list[dict[str, object]]] = defaultdict(list)
    for component in components:
        refdes = str(component.get("refdes") or "").strip().upper()
        if refdes:
            components_by_refdes[refdes].append(component)
    for refdes, catalog in sorted(expected_ic_catalog.items()):
        pin_labels = catalog.get("pin_labels")
        if not isinstance(pin_labels, dict):
            continue
        ref_components = components_by_refdes.get(refdes, [])
        if not ref_components:
            continue
        preferred_components = [
            component
            for component in ref_components
            if str(component.get("pin_inference_source") or "").startswith("reproduced_svg_")
        ] or ref_components
        for pin_number, label_info in sorted(
            pin_labels.items(), key=lambda item: pin_number_sort_key(item[0])
        ):
            pin_number = str(pin_number)
            if pin_number in existing_by_refdes.get(refdes, set()):
                continue
            net_name = power_net_for_pin_label(label_info)
            if not net_name:
                continue
            candidates: list[
                tuple[float, dict[str, object], dict[str, object], tuple[float, float], float]
            ] = []
            for component in preferred_components:
                bbox = component.get("bbox")
                if not isinstance(bbox, tuple):
                    continue
                x1, y1, x2, y2 = (float(bbox[0]), float(bbox[1]), float(bbox[2]), float(bbox[3]))
                center = ((x1 + x2) / 2.0, (y1 + y2) / 2.0)
                search_bbox = (x1 - 90.0, y1 - 120.0, x2 + 90.0, y2 + 120.0)
                for text in texts:
                    if not power_label_text_matches(net_name, text):
                        continue
                    point = (float(text["x"]), float(text["y"]))
                    if not point_in_bbox(point, search_bbox, pad=0.0):
                        continue
                    nearest = nearest_segment(point, segments, allowed_kinds={"wire"})
                    if nearest is None:
                        continue
                    _segment, wire_distance, nearest_point = nearest
                    if wire_distance > 14.0:
                        continue
                    score = distance(point, center) + wire_distance * 2.0
                    candidates.append((score, component, text, nearest_point, wire_distance))
            if candidates:
                _score, component, text, point, wire_distance = min(
                    candidates, key=lambda row: row[0]
                )
                key = (refdes, "", pin_number, round(point[0], 2), round(point[1], 2))
                if key in seen:
                    continue
                seen.add(key)
                pins.append(
                    {
                        "pin_candidate_id": len(pins),
                        "component_occurrence_id": component.get("component_occurrence_id", ""),
                        "refdes": refdes,
                        "unit": "",
                        "symbol_label": refdes,
                        "pin_number": pin_number,
                        "x": round(point[0], 3),
                        "y": round(point[1], 3),
                        "text_x": round(float(text["x"]), 3),
                        "text_y": round(float(text["y"]), 3),
                        "source": "synthetic_hidden_ic_power_pin_from_db_label",
                        "power_net_label": net_name,
                        "power_label_text": str(text.get("text") or "").strip(),
                        "power_label_wire_distance": round(wire_distance, 3),
                    }
                )
                continue
            fallback_components = [
                component
                for component in preferred_components
                if isinstance(component.get("bbox"), tuple)
            ]
            if not fallback_components:
                continue
            component = min(
                fallback_components,
                key=lambda item: (
                    0
                    if str(item.get("pin_inference_source") or "").startswith("reproduced_svg_")
                    else 1,
                    abs(float(item["bbox"][2]) - float(item["bbox"][0]))
                    * abs(float(item["bbox"][3]) - float(item["bbox"][1])),  # type: ignore[index]
                ),
            )
            bbox = component["bbox"]  # type: ignore[assignment]
            x1, y1, x2, y2 = (float(bbox[0]), float(bbox[1]), float(bbox[2]), float(bbox[3]))
            point = ((x1 + x2) / 2.0, y1 if net_name == "+5V" else y2)
            key = (refdes, "", pin_number, round(point[0], 2), round(point[1], 2))
            if key in seen:
                continue
            seen.add(key)
            pins.append(
                {
                    "pin_candidate_id": len(pins),
                    "component_occurrence_id": component.get("component_occurrence_id", ""),
                    "refdes": refdes,
                    "unit": "",
                    "symbol_label": refdes,
                    "pin_number": pin_number,
                    "x": round(point[0], 3),
                    "y": round(point[1], 3),
                    "text_x": round(point[0], 3),
                    "text_y": round(point[1], 3),
                    "source": "synthetic_hidden_ic_power_pin_from_db_power_net",
                    "power_net_label": net_name,
                    "power_label_text": net_name,
                    "power_label_wire_distance": "",
                }
            )


def pin_text_component_score(
    text: dict[str, object], component: dict[str, object]
) -> tuple[float, float, int]:
    x = float(text["x"])
    y = float(text["y"])
    bbox = component["bbox"]  # type: ignore[assignment]
    x1, y1, x2, y2 = (float(bbox[0]), float(bbox[1]), float(bbox[2]), float(bbox[3]))
    cx = (x1 + x2) / 2.0
    cy = (y1 + y2) / 2.0
    diagonal = max(math.hypot(x2 - x1, y2 - y1), 1.0)
    outside_penalty = 0.0 if point_in_bbox((x, y), (x1, y1, x2, y2), pad=0.0) else 0.35
    area = max((x2 - x1) * (y2 - y1), 1.0)
    return (
        distance((x, y), (cx, cy)) / diagonal + outside_penalty,
        area,
        int(component.get("component_occurrence_id") or 0),
    )


def pin_text_owner_score(
    text: dict[str, object],
    component: dict[str, object],
    texts: list[dict[str, object]],
) -> tuple[float, float, float, int]:
    y = float(text["y"])
    band = rectangular_ic_label_type_band_for_pin_dedupe(component, texts)
    if band is None:
        band_penalty = 0.5
    else:
        low, high = band
        band_penalty = 0.0 if low <= y <= high else 1.0
    component_score = pin_text_component_score(text, component)
    return (band_penalty, *component_score)


def pin_text_owner_by_identity(
    texts: list[dict[str, object]],
    components: list[dict[str, object]],
) -> dict[tuple[str, float, float], int]:
    contenders: dict[tuple[str, float, float], list[dict[str, object]]] = defaultdict(list)
    for component in components:
        if static_probe_pin_component(component):
            continue
        if not PIN_TEXT_OWNER_REFDES_RE.match(str(component.get("refdes") or "")):
            continue
        expected = {str(pin) for pin in component.get("pins", [])}
        if not expected:
            continue
        search_bbox = pin_text_search_bbox(component, texts)
        for text in texts:
            value = str(text.get("text") or "").strip()
            if value not in expected or not PIN_TEXT_RE.match(value):
                continue
            point = (float(text["x"]), float(text["y"]))
            if not point_in_bbox(point, search_bbox, pad=0.0):
                continue
            contenders[text_identity(text)].append(component)

    owners: dict[tuple[str, float, float], int] = {}
    for key, candidates in contenders.items():
        if len(candidates) < 2:
            continue
        text = {"text": key[0], "x": key[1], "y": key[2]}
        winner = min(candidates, key=lambda component: pin_text_owner_score(text, component, texts))
        owners[key] = int(winner.get("component_occurrence_id") or 0)
    return owners


def rectangular_ic_label_type_band_for_pin_dedupe(
    component: dict[str, object],
    texts: list[dict[str, object]],
    x_pad: float = 24.0,
    y_pad: float = 8.0,
) -> tuple[float, float] | None:
    refdes = str(component.get("refdes") or "").strip().upper()
    if not IC_REFDES_RE.match(refdes) or str(component.get("unit") or "").strip():
        return None
    bbox = component["bbox"]  # type: ignore[assignment]
    x1, y1, x2, y2 = (float(bbox[0]), float(bbox[1]), float(bbox[2]), float(bbox[3]))
    label_texts = [
        text
        for text in texts
        if str(text.get("raw_text") or text.get("text") or "").strip().upper() == refdes
        and x1 - x_pad <= float(text["x"]) <= x2 + x_pad
        and y1 - 80.0 <= float(text["y"]) <= y2 + 80.0
    ]
    if not label_texts:
        return None
    label = min(
        label_texts,
        key=lambda text: distance((float(text["x"]), float(text["y"])), bbox_center(bbox)),
    )  # type: ignore[arg-type]
    label_y = float(label["y"])
    type_texts = [
        text
        for text in texts
        if text is not label
        and RECTANGULAR_IC_TYPE_TEXT_RE.match(
            str(text.get("raw_text") or text.get("text") or "").strip().upper()
        )
        and not REFDES_RE.match(str(text.get("raw_text") or text.get("text") or "").strip().upper())
        and x1 - x_pad <= float(text["x"]) <= x2 + x_pad
        and y1 - 80.0 <= float(text["y"]) <= y2 + 80.0
    ]
    if not type_texts:
        return None
    below = [text for text in type_texts if float(text["y"]) > label_y]
    candidates = below or type_texts
    type_text = min(candidates, key=lambda text: abs(float(text["y"]) - label_y))
    type_y = float(type_text["y"])
    height = abs(type_y - label_y)
    if not 28.0 <= height <= 160.0:
        return None
    return (min(label_y, type_y) - y_pad, max(label_y, type_y) + y_pad)


def dedupe_physical_ic_pin_candidates(
    pins: list[dict[str, object]],
    components: list[dict[str, object]],
    texts: list[dict[str, object]],
) -> list[dict[str, object]]:
    component_by_id = {
        int(component.get("component_occurrence_id") or 0): component for component in components
    }
    groups: dict[tuple[int, str, str, str], list[dict[str, object]]] = defaultdict(list)
    for pin in pins:
        refdes = str(pin.get("refdes") or "")
        if not IC_REFDES_RE.match(refdes):
            continue
        key = (
            int(pin.get("component_occurrence_id") or 0),
            refdes,
            str(pin.get("unit") or ""),
            str(pin.get("pin_number") or ""),
        )
        groups[key].append(pin)

    keep_identities: set[int] = {id(pin) for pin in pins}
    for (component_id, _refdes, _unit, _pin_number), candidates in groups.items():
        if len(candidates) < 2:
            continue
        component = component_by_id.get(component_id)
        if component is None:
            continue
        band = rectangular_ic_label_type_band_for_pin_dedupe(component, texts)
        if band is None:
            continue
        low, high = band
        in_band = [
            pin for pin in candidates if low <= float(pin.get("text_y", pin.get("y", 0.0))) <= high
        ]
        if len(in_band) != 1:
            continue
        keep = id(in_band[0])
        for pin in candidates:
            if id(pin) != keep:
                keep_identities.discard(id(pin))

    deduped = [pin for pin in pins if id(pin) in keep_identities]
    for index, pin in enumerate(deduped):
        pin["pin_candidate_id"] = index
    return deduped


def system_slot_pin_point_from_marker(
    text: dict[str, object],
    marker_clusters: list[dict[str, object]],
    segments: list[Segment],
) -> tuple[float, float, str]:
    text_point = (float(text["x"]), float(text["y"]))
    candidates: list[tuple[float, dict[str, object]]] = []
    for cluster in marker_clusters:
        x1, y1, x2, y2 = cluster["bbox"]  # type: ignore[misc]
        if not bboxes_overlap((x1, y1, x2, y2), SYSTEM_SLOT_PIN_MARKER_BBOX, pad=0.0):
            continue
        vertical_gap = max(float(y1) - text_point[1], text_point[1] - float(y2), 0.0)
        if vertical_gap <= 4.0:
            candidates.append((vertical_gap, cluster))
    if not candidates:
        return text_point[0], text_point[1], "svg_text_in_static_system_slot_connector"

    _gap, cluster = min(
        candidates,
        key=lambda row: (
            row[0],
            abs(float(row[1]["center"][1]) - text_point[1]),  # type: ignore[index]
        ),
    )
    marker_x, marker_y = (float(cluster["center"][0]), float(cluster["center"][1]))  # type: ignore[index]
    nearest = nearest_segment((marker_x, text_point[1]), segments, allowed_kinds={"wire"})
    if nearest is not None:
        _segment, dist, point = nearest
        if dist <= 8.0 and point_in_bbox(point, (400.0, 1320.0, 430.0, 1510.0), pad=0.0):
            marker_y = point[1]
    return marker_x, marker_y, "svg_red_hexagon_static_system_slot_connector"


def build_pin_candidates(
    texts: list[dict[str, object]],
    components: list[dict[str, object]],
    segments: list[Segment] | None = None,
    root: ET._Element | None = None,
    allow_generic_box_text_pins: bool = False,
    expected_ic_catalog: dict[str, dict[str, object]] | None = None,
    expected_connector_catalog: dict[str, list[str]] | None = None,
    static_connector_refdes: frozenset[str] = STATIC_CONNECTOR_REFDES,
    red_segments: list[Segment] | None = None,
    red_clusters: list[dict[str, object]] | None = None,
) -> list[dict[str, object]]:
    segments = segments or []
    normalize_static_connector_components(
        texts, components, expected_connector_catalog, static_connector_refdes
    )
    normalize_j5_cpu_connector_component(texts, components, expected_connector_catalog)
    normalize_j1_cpu_connector_component(texts, components, expected_connector_catalog)
    normalize_j2_connector_component(texts, components, expected_connector_catalog)
    normalize_oscillator_components(texts, components, expected_ic_catalog)
    if allow_generic_box_text_pins:
        normalize_u64_fpga_component(texts, components)
        normalize_u15_cpu_component(texts, components)
        normalize_visible_ic_pin_texts(texts, components, segments)
    pin_text_owners = (
        pin_text_owner_by_identity(texts, components) if allow_generic_box_text_pins else {}
    )
    vector_cap_points = (
        vector_cap_pin_points_by_refdes(
            root, texts, segments, red_segments=red_segments, red_clusters=red_clusters
        )
        if root is not None
        else {}
    )
    vector_resistor_points = (
        vector_resistor_pin_points_by_refdes(
            root, texts, segments, red_segments=red_segments, red_clusters=red_clusters
        )
        if root is not None
        else {}
    )
    has_transistor_catalog = any(
        TRANSISTOR_REFDES_RE.fullmatch(refdes) for refdes in (expected_ic_catalog or {})
    )
    vector_transistor_points = (
        vector_transistor_pin_points_by_refdes(
            root, texts, segments, red_segments=red_segments, red_clusters=red_clusters
        )
        if root is not None and has_transistor_catalog
        else {}
    )
    vector_diode_points = (
        vector_diode_pin_points_by_refdes(
            root,
            texts,
            segments,
            expected_ic_catalog or {},
            red_segments=red_segments,
            red_clusters=red_clusters,
        )
        if root is not None
        else {}
    )
    system_slot_marker_clusters = (
        red_clusters
        if red_clusters is not None
        else cluster_symbol_segments_spatial(extract_red_symbol_segments(root))
        if root is not None
        else []
    )
    pins: list[dict[str, object]] = []
    seen: set[tuple[str, str, str, float, float]] = set()
    for r5_pin in r5_network_physical_pin_candidates_from_geometry(components, texts, segments):
        key = (
            str(r5_pin["refdes"]),
            str(r5_pin["unit"]),
            str(r5_pin["pin_number"]),
            round(float(r5_pin["x"]), 2),
            round(float(r5_pin["y"]), 2),
        )
        if key in seen:
            continue
        seen.add(key)
        r5_pin["pin_candidate_id"] = len(pins)
        pins.append(r5_pin)
    for component in components:
        expected = set(str(pin) for pin in component["pins"])  # type: ignore[index]
        refdes = str(component.get("refdes") or "")
        local_unit_texts = (
            local_unit_pin_texts(component, texts) if allow_generic_box_text_pins else []
        )
        if local_unit_texts:
            expected = {str(text.get("text") or "").strip() for text in local_unit_texts}
        if UNNUMBERED_PASSIVE_REFDES_RE.match(refdes) and str(component.get("unit") or ""):
            continue
        transistor_points = vector_transistor_points.get(refdes.upper())
        transistor_catalog = (expected_ic_catalog or {}).get(refdes.upper())
        if (
            transistor_points
            and isinstance(transistor_catalog, dict)
            and str(component.get("symbol_label") or "").upper() == refdes.upper()
        ):
            pin_numbers = transistor_function_pin_numbers(transistor_catalog)
            for function in ("E", "B", "C"):
                value = pin_numbers.get(function)
                point = transistor_points.get(function)
                if not value or point is None:
                    continue
                key = (
                    str(component["refdes"]),
                    str(component["unit"]),
                    value,
                    round(point[0], 2),
                    round(point[1], 2),
                )
                if key in seen:
                    continue
                seen.add(key)
                pins.append(
                    {
                        "pin_candidate_id": len(pins),
                        "component_occurrence_id": component["component_occurrence_id"],
                        "refdes": component["refdes"],
                        "unit": component["unit"],
                        "symbol_label": component["symbol_label"],
                        "pin_number": value,
                        "pin_function": function,
                        "x": round(point[0], 3),
                        "y": round(point[1], 3),
                        "text_x": round(point[0], 3),
                        "text_y": round(point[1], 3),
                        "source": "synthetic_transistor_pin_from_vector_symbol",
                    }
                )
            continue
        diode_points = vector_diode_points.get(refdes.upper())
        if diode_points and str(component.get("symbol_label") or "").upper() == refdes.upper():
            for value, point_info in sorted(
                diode_points.items(), key=lambda item: pin_number_sort_key(item[0])
            ):
                point = point_info.get("point") if isinstance(point_info, dict) else None
                if not isinstance(point, tuple):
                    continue
                key = (
                    str(component["refdes"]),
                    str(component["unit"]),
                    value,
                    round(point[0], 2),
                    round(point[1], 2),
                )
                if key in seen:
                    continue
                seen.add(key)
                pins.append(
                    {
                        "pin_candidate_id": len(pins),
                        "component_occurrence_id": component["component_occurrence_id"],
                        "refdes": component["refdes"],
                        "unit": component["unit"],
                        "symbol_label": component["symbol_label"],
                        "pin_number": value,
                        "pin_function": str(point_info.get("function") or "")
                        if isinstance(point_info, dict)
                        else "",
                        "x": round(point[0], 3),
                        "y": round(point[1], 3),
                        "text_x": round(point[0], 3),
                        "text_y": round(point[1], 3),
                        "source": "synthetic_diode_pin_from_vector_symbol",
                    }
                )
            continue
        vector_points = vector_cap_points.get(refdes.upper()) or vector_resistor_points.get(
            refdes.upper()
        )
        if vector_points and str(component.get("symbol_label") or "").upper() == refdes.upper():
            source = (
                "synthetic_capacitor_pin_from_vector_symbol"
                if refdes.upper().startswith("C")
                else "synthetic_resistor_pin_from_vector_symbol"
            )
            for value, point in vector_points.items():
                key = (
                    str(component["refdes"]),
                    str(component["unit"]),
                    value,
                    round(point[0], 2),
                    round(point[1], 2),
                )
                if key in seen:
                    continue
                seen.add(key)
                pins.append(
                    {
                        "pin_candidate_id": len(pins),
                        "component_occurrence_id": component["component_occurrence_id"],
                        "refdes": component["refdes"],
                        "unit": component["unit"],
                        "symbol_label": component["symbol_label"],
                        "pin_number": value,
                        "x": round(point[0], 3),
                        "y": round(point[1], 3),
                        "text_x": round(point[0], 3),
                        "text_y": round(point[1], 3),
                        "source": source,
                    }
                )
            continue
        if (
            UNNUMBERED_PASSIVE_REFDES_RE.match(refdes)
            and str(component.get("symbol_label") or "") == refdes
            and 0 < len(expected) < 2
        ):
            passive_points = passive_pin_points_from_refdes_text(
                component, texts, segments, max_distance=12.0
            )
            for value, point in passive_points.items():
                if value in expected:
                    continue
                key = (
                    str(component["refdes"]),
                    str(component["unit"]),
                    value,
                    round(point[0], 2),
                    round(point[1], 2),
                )
                if key in seen:
                    continue
                seen.add(key)
                pins.append(
                    {
                        "pin_candidate_id": len(pins),
                        "component_occurrence_id": component["component_occurrence_id"],
                        "refdes": component["refdes"],
                        "unit": component["unit"],
                        "symbol_label": component["symbol_label"],
                        "pin_number": value,
                        "x": round(point[0], 3),
                        "y": round(point[1], 3),
                        "text_x": round(point[0], 3),
                        "text_y": round(point[1], 3),
                        "source": "synthetic_passive_pin_from_refdes_wire",
                    }
                )
        if not expected:
            if not UNNUMBERED_PASSIVE_REFDES_RE.match(refdes):
                continue
            if passive_bbox_has_multiple_refdes(component, texts):
                passive_points = passive_pin_points_from_refdes_text(component, texts, segments)
                if not passive_points:
                    passive_points = passive_pin_points_from_geometry(component, segments)
            else:
                passive_points = passive_pin_points_from_geometry(component, segments)
            for value, point in passive_points.items():
                key = (
                    str(component["refdes"]),
                    str(component["unit"]),
                    value,
                    round(point[0], 2),
                    round(point[1], 2),
                )
                if key in seen:
                    continue
                seen.add(key)
                pins.append(
                    {
                        "pin_candidate_id": len(pins),
                        "component_occurrence_id": component["component_occurrence_id"],
                        "refdes": component["refdes"],
                        "unit": component["unit"],
                        "symbol_label": component["symbol_label"],
                        "pin_number": value,
                        "x": round(point[0], 3),
                        "y": round(point[1], 3),
                        "text_x": round(point[0], 3),
                        "text_y": round(point[1], 3),
                        "source": "synthetic_passive_pin_from_symbol_geometry",
                    }
                )
            continue
        bbox = component["bbox"]  # type: ignore[assignment]
        search_bbox = pin_text_search_bbox(component, texts)
        candidate_texts = local_unit_texts if local_unit_texts else texts
        if not allow_generic_box_text_pins and not default_pin_text_component(component):
            continue
        no_connect_pins: dict[str, dict[str, object]] = {}
        for nc_pin in component.get("synthetic_nc_pins", []):
            if not isinstance(nc_pin, dict):
                continue
            value = str(nc_pin.get("pin_number") or "").strip()
            if not value:
                continue
            no_connect_pins[value] = dict(nc_pin)
        catalog_pin_labels = (expected_ic_catalog or {}).get(refdes.upper(), {}).get(
            "pin_labels"
        ) or {}
        if isinstance(catalog_pin_labels, dict):
            for pin_number, label_info in catalog_pin_labels.items():
                value = str(pin_number).strip()
                if value and value in expected and pin_label_is_no_connect(label_info):
                    no_connect_pins.setdefault(
                        value,
                        {
                            "pin_number": value,
                            "label": no_connect_pin_label(label_info),
                            "source": "workbench_pin_truth_no_connect",
                        },
                    )
        for nc_pin in no_connect_pins.values():
            value = str(nc_pin.get("pin_number") or "").strip()
            if value not in expected:
                continue
            bbox = component["bbox"]  # type: ignore[assignment]
            point = bbox_center(bbox)  # type: ignore[arg-type]
            key = (
                str(component["refdes"]),
                str(component["unit"]),
                value,
                round(point[0], 2),
                round(point[1], 2),
            )
            if key in seen:
                continue
            seen.add(key)
            pins.append(
                {
                    "pin_candidate_id": len(pins),
                    "component_occurrence_id": component["component_occurrence_id"],
                    "refdes": component["refdes"],
                    "unit": component["unit"],
                    "symbol_label": component["symbol_label"],
                    "pin_number": value,
                    "x": round(point[0], 3),
                    "y": round(point[1], 3),
                    "text_x": round(point[0], 3),
                    "text_y": round(point[1], 3),
                    "source": "synthetic_nc_pin_from_db_label",
                    "pin_label_text": str(nc_pin.get("label") or "NC"),
                    "no_connect_source": str(nc_pin.get("source") or "workbench_db_label"),
                }
            )
        for power_pin in static_j5_connector_power_pin_candidates(component, texts, expected):
            value = str(power_pin.get("pin_number") or "").strip()
            if value not in expected:
                continue
            key = (
                str(component["refdes"]),
                str(component["unit"]),
                value,
                round(float(power_pin["x"]), 2),
                round(float(power_pin["y"]), 2),
            )
            if key in seen:
                continue
            seen.add(key)
            pins.append(
                {
                    "pin_candidate_id": len(pins),
                    "component_occurrence_id": component["component_occurrence_id"],
                    "refdes": component["refdes"],
                    "unit": component["unit"],
                    "symbol_label": component["symbol_label"],
                    **power_pin,
                }
            )
        for text in candidate_texts:
            value = str(text["text"])
            if value not in expected:
                continue
            if IC_REFDES_RE.match(refdes) and fragmented_ic_pin_text(text, texts):
                continue
            if str(component.get("pin_inference_source") or "") == "static_oscillator_pin_texts":
                pin_labels = (expected_ic_catalog or {}).get(refdes.upper(), {}).get(
                    "pin_labels"
                ) or {}
                if isinstance(pin_labels, dict) and power_net_for_pin_label(pin_labels.get(value)):
                    continue
            point = (float(text["x"]), float(text["y"]))
            if not point_in_bbox(point, search_bbox, pad=0.0):
                continue
            owner = pin_text_owners.get(text_identity(text))
            if owner is not None and owner != int(component.get("component_occurrence_id") or 0):
                continue
            key = (
                str(component["refdes"]),
                str(component["unit"]),
                value,
                round(point[0], 2),
                round(point[1], 2),
            )
            if key in seen:
                continue
            seen.add(key)
            candidate_x = point[0]
            candidate_y = point[1]
            source = "svg_text_in_current_component_box"
            extra_pin_fields: dict[str, object] = {}
            if static_probe_pin_component(component):
                projected_point = (
                    float(component.get("static_connector_probe_x", candidate_x)),
                    candidate_y,
                )
                candidate_x, candidate_y = projected_point
                source = (
                    "svg_text_in_static_j5_cpu_connector"
                    if component.get("pin_inference_source") == "static_j5_cpu_connector_texts"
                    else "svg_text_in_static_j1_cpu_connector"
                    if component.get("pin_inference_source") == "static_j1_cpu_connector_texts"
                    else "svg_text_in_static_staggered_connector"
                )
                projected_nearest = (
                    nearest_segment(projected_point, segments, allowed_kinds={"wire"})
                    if segments
                    else None
                )
                projected_max_distance = STATIC_CONNECTOR_PROJECTED_PIN_MAX_DISTANCE
                if projected_nearest is None or projected_nearest[1] > projected_max_distance:
                    local_point = local_static_connector_pin_wire_point(point, segments)
                    if local_point is not None:
                        candidate_x, candidate_y = local_point
                        extra_pin_fields["static_connector_pin_point"] = "local_wire"
                        extra_pin_fields["max_pin_distance"] = 1.5
                else:
                    extra_pin_fields["static_connector_pin_point"] = "projected_wire"
                    extra_pin_fields["max_pin_distance"] = round(projected_max_distance, 3)
            elif str(component.get("pin_inference_source") or "") == "static_j2_connector_texts":
                source = "svg_text_in_static_j2_connector"
                extra_pin_fields["max_pin_distance"] = 3.0
            elif str(component.get("pin_inference_source") or "") == "static_oscillator_pin_texts":
                source = "svg_text_in_static_oscillator"
            elif str(component.get("pin_inference_source") or "") == "reproduced_svg_ic_geometry":
                source = "svg_text_in_reproduced_ic_geometry"
            elif (
                str(component.get("pin_inference_source") or "") == "reproduced_svg_single_geometry"
            ):
                source = "svg_text_in_reproduced_single_geometry"
            elif str(component.get("pin_inference_source") or "") == "reproduced_svg_unit_geometry":
                source = "svg_text_in_reproduced_unit_geometry"
            pins.append(
                {
                    "pin_candidate_id": len(pins),
                    "component_occurrence_id": component["component_occurrence_id"],
                    "refdes": component["refdes"],
                    "unit": component["unit"],
                    "symbol_label": component["symbol_label"],
                    "pin_number": value,
                    "x": round(candidate_x, 3),
                    "y": round(candidate_y, 3),
                    "text_x": round(point[0], 3),
                    "text_y": round(point[1], 3),
                    "source": source,
                    **extra_pin_fields,
                }
            )
    for text in texts:
        value = str(text["text"])
        if not PIN_TEXT_RE.match(value):
            continue
        point = (float(text["x"]), float(text["y"]))
        if not point_in_bbox(point, SYSTEM_SLOT_PIN_TEXT_BBOX, pad=0.0):
            continue
        candidate_x, candidate_y, source = system_slot_pin_point_from_marker(
            text, system_slot_marker_clusters, segments
        )
        key = (SYSTEM_SLOT_REF_DES, "", value, round(candidate_x, 2), round(candidate_y, 2))
        if key in seen:
            continue
        seen.add(key)
        pins.append(
            {
                "pin_candidate_id": len(pins),
                "component_occurrence_id": -1,
                "refdes": SYSTEM_SLOT_REF_DES,
                "unit": "",
                "symbol_label": SYSTEM_SLOT_REF_DES,
                "pin_number": value,
                "x": round(candidate_x, 3),
                "y": round(candidate_y, 3),
                "text_x": round(point[0], 3),
                "text_y": round(point[1], 3),
                "source": source,
            }
        )
    if expected_ic_catalog:
        synthesize_hidden_ic_power_pins(
            texts, components, segments, expected_ic_catalog, pins, seen
        )
    if root is not None:
        synthesize_cache_card_capacitor_pins(root, segments, pins, seen)
    return dedupe_physical_ic_pin_candidates(pins, components, texts)


def schematic_label_distance_limit(text: dict[str, object], default_distance: float) -> float:
    value = str(text.get("text") or "").strip().upper()
    role = str(text.get("role") or "")
    if (
        value.startswith("SLOT_")
        and role in {"signal_label", "power_label"}
        and point_in_bbox((float(text["x"]), float(text["y"])), SYSTEM_SLOT_LABEL_BBOX, pad=0.0)
    ):
        return SYSTEM_SLOT_LABEL_DISTANCE
    return default_distance


def is_local_component_signal_label(row: dict[str, object]) -> bool:
    if row.get("inside_component_occurrence") is not True:
        return False
    role = str(row.get("role") or "")
    value = str(row.get("text") or "").strip().upper()
    if role != "component_text" or not value:
        return False
    if normalized_power_label(value):
        return False
    distance_value = parse_float(str(row.get("distance") or "nan"), math.nan)
    if math.isfinite(distance_value) and distance_value > LOCAL_COMPONENT_SIGNAL_LABEL_DISTANCE:
        return False
    return is_local_signal_text_for_role(role, value)


def dedupe_label_candidate_rows(rows: Iterable[dict[str, object]]) -> list[dict[str, object]]:
    by_text: dict[str, dict[str, object]] = {}
    for row in rows:
        label = str(row.get("text") or "").strip()
        if not label:
            continue
        previous = by_text.get(label)
        if previous is None or float(row.get("distance") or math.inf) < float(
            previous.get("distance") or math.inf
        ):
            by_text[label] = row
    return sorted(
        by_text.values(),
        key=lambda row: (float(row.get("distance") or math.inf), str(row.get("text") or "")),
    )


def dominant_local_component_signal_label_rows(
    rows: Iterable[dict[str, object]],
) -> list[dict[str, object]]:
    by_text: dict[str, list[dict[str, object]]] = defaultdict(list)
    for row in rows:
        by_text[str(row.get("text") or "").strip()].append(row)
    if len(by_text) <= 1:
        return [row for values in by_text.values() for row in values]
    ranked = sorted(
        by_text.items(),
        key=lambda item: (
            -len(item[1]),
            min(float(row.get("distance") or math.inf) for row in item[1]),
            item[0],
        ),
    )
    top_label, top_rows = ranked[0]
    _next_label, next_rows = ranked[1]
    if len(top_rows) >= 2 and len(top_rows) > len(next_rows):
        return by_text[top_label]
    return []


def nearest_segment(
    point: tuple[float, float],
    segments: list[Segment],
    allowed_kinds: set[str] | None = None,
) -> tuple[Segment, float, tuple[float, float]] | None:
    best: tuple[Segment, float, tuple[float, float]] | None = None
    for segment in segments:
        if allowed_kinds is not None and segment.kind not in allowed_kinds:
            continue
        dist, _t, nearest = point_segment_distance(point, segment)
        if best is None or dist < best[1]:
            best = (segment, dist, nearest)
    return best


def reproduced_pin_alignment_rejects_candidate(
    pin: dict[str, object],
    segment: Segment,
    nearest_point: tuple[float, float],
) -> bool:
    if not str(pin.get("source") or "").startswith("svg_text_in_reproduced_"):
        return False
    if segment.orientation != "horizontal":
        return False
    return abs(float(pin["y"]) - nearest_point[1]) > REPRODUCED_IC_HORIZONTAL_PIN_ROW_TOLERANCE


def prune_duplicate_reproduced_pin_endpoint_rows(
    rows: list[dict[str, object]],
) -> list[dict[str, object]]:
    best_by_endpoint: dict[tuple[object, ...], dict[str, object]] = {}
    passthrough: list[dict[str, object]] = []
    for row in rows:
        if not str(row.get("source") or "").startswith("svg_text_in_reproduced_"):
            passthrough.append(row)
            continue
        key = (
            row.get("component_occurrence_id", ""),
            row.get("refdes", ""),
            row.get("unit", ""),
            row.get("segment_id", ""),
            row.get("nearest_x", ""),
            row.get("nearest_y", ""),
        )
        previous = best_by_endpoint.get(key)
        if previous is None or (
            float(row.get("distance") or 0.0),
            pin_number_sort_key(row.get("pin_number")),
        ) < (
            float(previous.get("distance") or 0.0),
            pin_number_sort_key(previous.get("pin_number")),
        ):
            best_by_endpoint[key] = row
    keep_ids = {id(row) for row in passthrough}
    keep_ids.update(id(row) for row in best_by_endpoint.values())
    return [row for row in rows if id(row) in keep_ids]


class SegmentNearestIndex:
    def __init__(
        self,
        segments: list[Segment],
        allowed_kinds: set[str] | None = None,
        cell_size: float = 48.0,
    ) -> None:
        self.segments = segments
        self.cell_size = cell_size
        self.cells: dict[tuple[int, int], list[int]] = defaultdict(list)
        for index, segment in enumerate(segments):
            if allowed_kinds is not None and segment.kind not in allowed_kinds:
                continue
            for cell in grid_cells(segment.bbox, cell_size):
                self.cells[cell].append(index)

    def nearest(
        self,
        point: tuple[float, float],
        max_distance: float,
    ) -> tuple[Segment, float, tuple[float, float]] | None:
        query_bbox = (
            point[0] - max_distance,
            point[1] - max_distance,
            point[0] + max_distance,
            point[1] + max_distance,
        )
        candidate_indices: set[int] = set()
        for cell in grid_cells(query_bbox, self.cell_size):
            candidate_indices.update(self.cells.get(cell, []))
        best: tuple[Segment, float, tuple[float, float]] | None = None
        for index in sorted(candidate_indices):
            segment = self.segments[index]
            dist, _t, nearest = point_segment_distance(point, segment)
            if dist > max_distance:
                continue
            if best is None or dist < best[1]:
                best = (segment, dist, nearest)
        return best


def make_group_records(
    segments: list[Segment],
    markers: list[Marker],
    dsu: DisjointSet,
    marker_associations: list[dict[str, object]],
) -> tuple[list[dict[str, object]], dict[int, str], dict[int, str]]:
    by_root: dict[int, list[Segment]] = defaultdict(list)
    for index, segment in enumerate(segments):
        by_root[dsu.find(index)].append(segment)

    marker_by_root: dict[int, list[int]] = defaultdict(list)
    for association in marker_associations:
        associated_ids = association.get("associated_segment_ids", [])
        roots = {
            dsu.find(int(segment_id))
            for segment_id in associated_ids  # type: ignore[union-attr]
            if isinstance(segment_id, int)
        }
        if len(roots) == 1:
            marker_by_root[next(iter(roots))].append(int(association["marker_id"]))

    sortable: list[tuple[int, float, float, int, list[Segment]]] = []
    for root, root_segments in by_root.items():
        bbox: tuple[float, float, float, float] | None = None
        for segment in root_segments:
            bbox = union_bbox(bbox, segment.bbox)
        assert bbox is not None
        kind = (
            "bus_graphic"
            if all(segment.kind == "bus_graphic" for segment in root_segments)
            else "wire"
        )
        kind_rank = 1 if kind == "bus_graphic" else 0
        sortable.append((kind_rank, bbox[1], bbox[0], root, root_segments))

    kind_counters: Counter[str] = Counter()
    segment_to_group: dict[int, str] = {}
    root_to_group: dict[int, str] = {}
    groups: list[dict[str, object]] = []
    for _kind_rank, _top, _left, root, root_segments in sorted(sortable):
        kind = (
            "bus_graphic"
            if all(segment.kind == "bus_graphic" for segment in root_segments)
            else "wire"
        )
        kind_counters[kind] += 1
        prefix = "B" if kind == "bus_graphic" else "N"
        group_id = f"{prefix}{kind_counters[kind]:04d}"
        bbox: tuple[float, float, float, float] | None = None
        for segment in root_segments:
            bbox = union_bbox(bbox, segment.bbox)
            segment_to_group[segment.segment_id] = group_id
        assert bbox is not None
        root_to_group[root] = group_id
        group_markers = [
            markers[marker_id]
            for marker_id in marker_by_root.get(root, [])
            if 0 <= marker_id < len(markers)
        ]
        groups.append(
            {
                "group_id": group_id,
                "kind": kind,
                "segment_ids": [segment.segment_id for segment in root_segments],
                "path_indices": sorted({segment.path_index for segment in root_segments}),
                "segment_count": len(root_segments),
                "marker_ids": [marker.marker_id for marker in group_markers],
                "marker_count": len(group_markers),
                "total_length": round(sum(segment.length for segment in root_segments), 2),
                "bbox": [round(value, 2) for value in bbox],
                "orientation_counts": dict(
                    Counter(segment.orientation for segment in root_segments)
                ),
                "stroke_width_counts": dict(
                    Counter(
                        str(segment.stroke_width).rstrip("0").rstrip(".")
                        for segment in root_segments
                    )
                ),
                "stroke_counts": dict(Counter(segment.stroke for segment in root_segments)),
            }
        )
    return groups, segment_to_group, root_to_group


def correlate_points(
    groups: list[dict[str, object]],
    segments: list[Segment],
    segment_to_group: dict[int, str],
    pins: list[dict[str, object]],
    texts: list[dict[str, object]],
    pin_distance: float,
    label_distance: float,
) -> tuple[list[dict[str, object]], list[dict[str, object]]]:
    group_by_id = {str(group["group_id"]): group for group in groups}
    pin_rows: list[dict[str, object]] = []
    text_rows: list[dict[str, object]] = []
    synthetic_power_text_rows: set[str] = set()
    pin_nearest_index = SegmentNearestIndex(segments, allowed_kinds={"wire"})
    text_nearest_index = SegmentNearestIndex(segments, allowed_kinds={"wire", "bus_graphic"})

    def raw_power_label_is_local_pin_stub(
        row: dict[str, object],
        raw_external_labels: list[dict[str, object]],
        group_pins: list[dict[str, object]],
        group: dict[str, object],
    ) -> bool:
        if not normalized_power_label(row.get("text")) or row.get("synthetic"):
            return False
        if len(group_pins) != 1:
            return False
        if int(group.get("segment_count") or 0) != 1:
            return False
        if float(group.get("total_length") or 0.0) > 25.0:
            return False
        return not any(
            not normalized_power_label(other.get("text")) for other in raw_external_labels
        )

    def synthetic_power_group_id(net_name: str, pin: dict[str, object]) -> str:
        base = SYNTHETIC_POWER_NET_GROUP_IDS[net_name]
        refdes = re.sub(r"[^A-Z0-9]+", "_", str(pin.get("refdes") or "PIN").strip().upper()).strip(
            "_"
        )
        pin_number = re.sub(
            r"[^A-Z0-9]+", "_", str(pin.get("pin_number") or "X").strip().upper()
        ).strip("_")
        return f"{base}_{refdes}_{pin_number}"

    def ensure_synthetic_power_group(net_name: str, pin: dict[str, object]) -> str:
        group_id = synthetic_power_group_id(net_name, pin)
        if group_id not in group_by_id:
            group = {
                "group_id": group_id,
                "kind": "wire",
                "segment_ids": [],
                "path_indices": [],
                "segment_count": 0,
                "marker_ids": [],
                "marker_count": 0,
                "total_length": 0.0,
                "bbox": [],
                "orientation_counts": {},
                "stroke_width_counts": {},
                "stroke_counts": {},
                "synthetic_net": "hidden_ic_power_pin",
                "rail_ties": [net_name],
            }
            groups.append(group)
            group_by_id[group_id] = group
        if group_id not in synthetic_power_text_rows:
            synthetic_power_text_rows.add(group_id)
            text_rows.append(
                {
                    "text_id": f"synthetic_{group_id}",
                    "text": net_name,
                    "raw_text": net_name,
                    "negated": False,
                    "x": 0.0,
                    "y": 0.0,
                    "baseline_y": 0.0,
                    "font_size": 0.0,
                    "synthetic": True,
                    "group_id": group_id,
                    "group_kind": "wire",
                    "segment_id": "",
                    "distance": 0.0,
                    "nearest_x": 0.0,
                    "nearest_y": 0.0,
                    "role": "power_label",
                    "inside_component_occurrence": False,
                }
            )
        return group_id

    for pin in pins:
        if str(pin.get("source") or "") == "synthetic_nc_pin_from_db_label":
            continue
        power_net_label = str(pin.get("power_net_label") or "")
        if power_net_label in SYNTHETIC_POWER_NET_GROUP_IDS and (
            str(pin.get("source") or "").startswith("synthetic_hidden_ic_power_pin_from_db")
            or str(pin.get("source") or "") == "synthetic_r5_network_common_pin_from_power_geometry"
            or str(pin.get("source") or "") == "synthetic_static_connector_power_pin_from_label"
        ):
            group_id = ensure_synthetic_power_group(power_net_label, pin)
            row = {
                **pin,
                "group_id": group_id,
                "group_kind": "wire",
                "segment_id": "",
                "distance": 0.0,
                "nearest_x": pin["x"],
                "nearest_y": pin["y"],
                "synthetic_net": "hidden_ic_power",
            }
            pin_rows.append(row)
            continue
        point = (float(pin["x"]), float(pin["y"]))
        max_pin_distance = pin.get("max_pin_distance")
        allowed_distance = pin_distance
        if max_pin_distance not in (None, ""):
            allowed_distance = min(allowed_distance, float(max_pin_distance))
        nearest = pin_nearest_index.nearest(point, allowed_distance)
        if nearest is None:
            continue
        segment, dist, nearest_point = nearest
        if reproduced_pin_alignment_rejects_candidate(pin, segment, nearest_point):
            continue
        group_id = segment_to_group[segment.segment_id]
        row = {
            **pin,
            "group_id": group_id,
            "group_kind": group_by_id[group_id]["kind"],
            "segment_id": segment.segment_id,
            "distance": round(dist, 3),
            "nearest_x": round(nearest_point[0], 3),
            "nearest_y": round(nearest_point[1], 3),
        }
        pin_rows.append(row)

    pin_rows = prune_duplicate_reproduced_pin_endpoint_rows(pin_rows)

    for text in texts:
        point = (float(text["x"]), float(text["y"]))
        allowed_distance = schematic_label_distance_limit(text, label_distance)
        nearest = text_nearest_index.nearest(point, allowed_distance)
        if nearest is None:
            continue
        segment, dist, nearest_point = nearest
        group_id = segment_to_group[segment.segment_id]
        row = {
            **text,
            "group_id": group_id,
            "group_kind": group_by_id[group_id]["kind"],
            "segment_id": segment.segment_id,
            "distance": round(dist, 3),
            "nearest_x": round(nearest_point[0], 3),
            "nearest_y": round(nearest_point[1], 3),
        }
        text_rows.append(row)

    by_group_texts: dict[str, list[dict[str, object]]] = defaultdict(list)
    for row in text_rows:
        by_group_texts[str(row["group_id"])].append(row)

    def static_connector_pin_row_is_supported(row: dict[str, object]) -> bool:
        source = str(row.get("source") or "")
        if source not in {
            "svg_text_in_static_j5_cpu_connector",
            "svg_text_in_static_j1_cpu_connector",
            "svg_text_in_static_staggered_connector",
        }:
            return True
        if str(row.get("group_kind") or "") == "bus_graphic":
            return False
        if source != "svg_text_in_static_j5_cpu_connector":
            return True
        group_texts = by_group_texts.get(str(row.get("group_id") or ""), [])
        row_y = float(row.get("text_y", row.get("y", 0.0)) or 0.0)
        for text in group_texts:
            value = str(text.get("text") or "").strip()
            if not value or PIN_TEXT_RE.match(value) or value.upper() == "J5":
                continue
            if text.get("inside_component_occurrence") is not True:
                continue
            if abs(float(text.get("y", 0.0) or 0.0) - row_y) <= STATIC_J5_ROW_LABEL_Y_TOLERANCE:
                return True
        if row.get("static_connector_pin_point") == "local_wire":
            return True
        return False

    pin_rows = [row for row in pin_rows if static_connector_pin_row_is_supported(row)]

    by_group_pins: dict[str, list[dict[str, object]]] = defaultdict(list)
    for row in pin_rows:
        by_group_pins[str(row["group_id"])].append(row)

    for group in groups:
        group_id = str(group["group_id"])
        group_pins = sorted(
            by_group_pins.get(group_id, []),
            key=lambda row: (float(row["distance"]), str(row["refdes"]), str(row["pin_number"])),
        )
        group_texts = sorted(
            by_group_texts.get(group_id, []),
            key=lambda row: (float(row["distance"]), str(row["text"])),
        )
        raw_external_signal_texts = [
            row
            for row in group_texts
            if row.get("role") in {"signal_label", "power_label"}
            and not row.get("inside_component_occurrence")
        ]
        local_component_signal_texts = [
            {**row, "source": "local_component_signal_text"}
            for row in group_texts
            if is_local_component_signal_label(row)
        ]
        local_component_signal_texts = dominant_local_component_signal_label_rows(
            local_component_signal_texts
        )
        external_signal_texts = [
            {**row, "source": row.get("source", "external_schematic_text")}
            for row in raw_external_signal_texts
            if not normalized_power_label(row.get("text"))
            or row.get("synthetic")
            or raw_power_label_is_local_pin_stub(row, raw_external_signal_texts, group_pins, group)
        ]
        signal_label_texts = dedupe_label_candidate_rows(
            [*external_signal_texts, *local_component_signal_texts]
        )
        group["pin_candidates"] = [
            {
                "refdes": row["refdes"],
                "unit": row["unit"],
                "symbol_label": row["symbol_label"],
                "pin_number": row["pin_number"],
                "x": row["x"],
                "y": row["y"],
                "distance": row["distance"],
            }
            for row in group_pins
        ]
        group["pin_candidate_count"] = len(group_pins)
        group["text_candidates"] = [
            {
                "text": row["text"],
                "raw_text": row.get("raw_text", row["text"]),
                "negated": row.get("negated", False),
                "role": row["role"],
                "x": row["x"],
                "y": row["y"],
                "distance": row["distance"],
                "inside_component_occurrence": row["inside_component_occurrence"],
            }
            for row in group_texts[:80]
        ]
        group["text_candidate_count"] = len(group_texts)
        group["signal_label_candidates"] = [
            {
                "text": row["text"],
                "x": row["x"],
                "y": row["y"],
                "distance": row["distance"],
            }
            for row in signal_label_texts[:30]
        ]
        group["signal_label_candidate_count"] = len(signal_label_texts)
        flags: list[str] = []
        if group.get("kind") == "bus_graphic":
            flags.append("bus_graphic_not_electrical_net")
        if not group_pins:
            flags.append("no_pin_candidate_within_threshold")
        if len(signal_label_texts) > 1:
            labels = sorted({str(row["text"]) for row in signal_label_texts})
            if len(labels) > 1:
                flags.append("multiple_signal_label_candidates")
        if float(group["total_length"]) < 3.0:
            flags.append("very_short_geometry")
        if (
            len(group_pins) == 1
            and not signal_label_texts
            and int(group.get("segment_count") or 0) == 1
            and float(group["total_length"]) <= 6.0
        ):
            flags.append("bare_unlabeled_pin_stub")
        if (
            len(group_pins) == 1
            and not signal_label_texts
            and int(group.get("segment_count") or 0) == 1
            and float(group["total_length"]) <= STATIC_CONNECTOR_ISOLATED_STUB_MAX_LENGTH
            and str(group_pins[0].get("source") or "").startswith("svg_text_in_static_")
            and group_pins[0].get("static_connector_pin_point") == "local_wire"
        ):
            flags.append("isolated_static_connector_stub")
        group["review_flags"] = flags

    return pin_rows, text_rows


def mark_r5_symbol_body_groups(groups: list[dict[str, object]]) -> None:
    for group in groups:
        if str(group.get("kind") or "") != "wire":
            continue
        if group.get("pin_candidates"):
            continue
        text_candidates = [row for row in group.get("text_candidates", []) if isinstance(row, dict)]
        has_r5_unit_label = any(
            str(row.get("role") or "") == "component_refdes"
            and R5_UNIT_LABEL_RE.match(str(row.get("text") or "").strip().upper())
            for row in text_candidates
        )
        if not has_r5_unit_label:
            continue
        has_signal_label = any(
            str(row.get("role") or "") in {"signal_label", "power_label"} for row in text_candidates
        )
        if has_signal_label:
            continue
        group["ignore_logical_net"] = True
        group["ignore_reason"] = "r5_component_symbol_geometry"
        flags = list(group.get("review_flags", []))
        if "component_symbol_geometry" not in flags:
            flags.append("component_symbol_geometry")
        group["review_flags"] = flags


def mark_explicit_scissors_trace_cut_groups(
    groups: list[dict[str, object]],
    segments: list[Segment],
    segment_to_group: dict[int, str],
    texts: list[dict[str, object]],
    y_tolerance: float = 18.0,
    max_gap: float = 60.0,
    max_midpoint_distance: float = 32.0,
) -> None:
    annotations = [
        (float(text["x"]), float(text["y"]))
        for text in texts
        if TRACE_CUT_ANNOTATION_RE.fullmatch(str(text.get("text") or "").strip())
    ]
    if not annotations:
        return
    groups_by_id = {str(group.get("group_id") or ""): group for group in groups}
    horizontal_wires = [
        segment
        for segment in segments
        if segment.kind == "wire" and segment.orientation == "horizontal"
    ]
    marked: set[str] = set()
    for annotation_x, annotation_y in annotations:
        candidates: list[tuple[float, float, int, int]] = []
        nearby = [
            segment for segment in horizontal_wires if abs(segment.y1 - annotation_y) <= y_tolerance
        ]
        for left in nearby:
            left_start, left_end = sorted((left.x1, left.x2))
            for right in nearby:
                if left.segment_id == right.segment_id:
                    continue
                right_start, right_end = sorted((right.x1, right.x2))
                gap = right_start - left_end
                if not (6.0 <= gap <= max_gap):
                    continue
                if abs(left.y1 - right.y1) > 1.2:
                    continue
                midpoint = ((left_end + right_start) / 2.0, (left.y1 + right.y1) / 2.0)
                if distance(midpoint, (annotation_x, annotation_y)) > max_midpoint_distance:
                    continue
                candidates.append(
                    (
                        gap,
                        distance(midpoint, (annotation_x, annotation_y)),
                        left.segment_id,
                        right.segment_id,
                    )
                )
        if not candidates:
            continue
        _gap, _dist, left_segment_id, right_segment_id = min(
            candidates, key=lambda row: (row[1], row[0])
        )
        for segment_id in (left_segment_id, right_segment_id):
            group_id = segment_to_group.get(segment_id)
            if not group_id or group_id in marked:
                continue
            group = groups_by_id.get(group_id)
            if group is None:
                continue
            flags = list(group.get("review_flags", []))
            if "explicit_scissors_trace_cut_open" not in flags:
                flags.append("explicit_scissors_trace_cut_open")
            group["review_flags"] = flags
            marked.add(group_id)


def pin_number_sort_key(value: object) -> tuple[int, int, str]:
    text = str(value or "")
    if text.isdigit():
        return (0, int(text), text)
    return (1, 0, text)


def pin_row_sort_key(
    row: dict[str, object],
    components_by_occurrence_id: dict[int, dict[str, object]] | None = None,
) -> tuple[int, float, str, str]:
    bbox_rank = 0
    if components_by_occurrence_id is not None:
        bbox_rank = 3
        try:
            component_id = int(row.get("component_occurrence_id", -1))
        except (TypeError, ValueError):
            component_id = -1
        component = components_by_occurrence_id.get(component_id)
        if component:
            point = (float(row.get("x", 0.0)), float(row.get("y", 0.0)))
            bbox = component["bbox"]  # type: ignore[assignment]
            if point_in_bbox(point, bbox, pad=0.0):  # type: ignore[arg-type]
                bbox_rank = 0
            elif point_in_bbox(point, bbox, pad=4.0):  # type: ignore[arg-type]
                bbox_rank = 1
            elif point_in_bbox(point, bbox, pad=10.0):  # type: ignore[arg-type]
                bbox_rank = 2
    try:
        distance = float(row.get("distance", math.inf))
    except (TypeError, ValueError):
        distance = math.inf
    return (bbox_rank, distance, str(row.get("group_id") or ""), str(row.get("source") or ""))


def best_pin_rows_by_pin(
    pin_rows: list[dict[str, object]],
    components: list[dict[str, object]] | None = None,
) -> dict[tuple[str, str], dict[str, object]]:
    components_by_occurrence_id = {
        int(component["component_occurrence_id"]): component
        for component in components or []
        if "component_occurrence_id" in component
    }
    best: dict[tuple[str, str], dict[str, object]] = {}
    for row in pin_rows:
        refdes = str(row.get("refdes") or "").strip()
        pin_number = str(row.get("pin_number") or "").strip()
        if not refdes or not pin_number:
            continue
        key = (refdes, pin_number)
        previous = best.get(key)
        if previous is None or pin_row_sort_key(
            row, components_by_occurrence_id
        ) < pin_row_sort_key(
            previous,
            components_by_occurrence_id,
        ):
            best[key] = row
    return best


def best_pin_candidates_by_pin(
    pin_candidates: list[dict[str, object]],
    components: list[dict[str, object]] | None = None,
) -> dict[tuple[str, str], dict[str, object]]:
    components_by_occurrence_id = {
        int(component["component_occurrence_id"]): component
        for component in components or []
        if "component_occurrence_id" in component
    }
    best: dict[tuple[str, str], dict[str, object]] = {}
    for row in pin_candidates:
        refdes = str(row.get("refdes") or "").strip()
        pin_number = str(row.get("pin_number") or "").strip()
        if not refdes or not pin_number:
            continue
        key = (refdes, pin_number)
        previous = best.get(key)
        if previous is None or pin_row_sort_key(
            row, components_by_occurrence_id
        ) < pin_row_sort_key(
            previous,
            components_by_occurrence_id,
        ):
            best[key] = row
    return best


def copy_static_mate_endpoint(
    mate: dict[str, object],
    prefix: str,
    pin_row: dict[str, object] | None,
    pin_candidate: dict[str, object] | None,
) -> None:
    endpoint = pin_row or pin_candidate
    if not endpoint:
        return
    for key in ("x", "y"):
        mate[f"{prefix}_{key}"] = endpoint.get(key, "")
    mate[f"{prefix}_coordinate_source"] = "pin_net_candidate" if pin_row else "pin_text_candidate"
    if pin_row:
        for key in ("distance", "segment_id"):
            mate[f"{prefix}_{key}"] = pin_row.get(key, "")


def component_pin_sets_by_refdes(components: list[dict[str, object]]) -> dict[str, set[str]]:
    pins_by_refdes: dict[str, set[str]] = defaultdict(set)
    for component in components:
        refdes = str(component.get("refdes") or "").strip()
        if not refdes:
            continue
        pins = component.get("pins", [])
        if not isinstance(pins, list):
            continue
        for pin in pins:
            pin_number = str(pin).strip()
            if pin_number:
                pins_by_refdes[refdes].add(pin_number)
    return pins_by_refdes


def build_static_connector_mates(
    components: list[dict[str, object]],
    pin_rows: list[dict[str, object]],
    pin_candidates: list[dict[str, object]] | None = None,
    connector_pairs: tuple[tuple[str, str], ...] = STATIC_CONNECTOR_MATES,
) -> list[dict[str, object]]:
    pins_by_refdes = component_pin_sets_by_refdes(components)
    pin_row_by_pin = best_pin_rows_by_pin(pin_rows, components)
    pin_candidate_by_pin = best_pin_candidates_by_pin(pin_candidates or [], components)
    mates: list[dict[str, object]] = []

    for from_refdes, to_refdes in connector_pairs:
        common_pins = sorted(
            pins_by_refdes.get(from_refdes, set()) & pins_by_refdes.get(to_refdes, set()),
            key=pin_number_sort_key,
        )
        for pin_number in common_pins:
            from_row = pin_row_by_pin.get((from_refdes, pin_number))
            to_row = pin_row_by_pin.get((to_refdes, pin_number))
            from_candidate = pin_candidate_by_pin.get((from_refdes, pin_number))
            to_candidate = pin_candidate_by_pin.get((to_refdes, pin_number))
            from_group_id = str(from_row.get("group_id") or "") if from_row else ""
            to_group_id = str(to_row.get("group_id") or "") if to_row else ""
            if from_row and to_row:
                group_status = "same_group" if from_group_id == to_group_id else "linked_groups"
            elif from_row:
                group_status = "missing_to_group"
            elif to_row:
                group_status = "missing_from_group"
            else:
                group_status = "missing_both_groups"

            mate: dict[str, object] = {
                "source": "static_connector_pin_mate",
                "from_refdes": from_refdes,
                "to_refdes": to_refdes,
                "pin_number": pin_number,
                "from_pin": f"{from_refdes}.{pin_number}",
                "to_pin": f"{to_refdes}.{pin_number}",
                "from_group_id": from_group_id,
                "to_group_id": to_group_id,
                "from_group_kind": str(from_row.get("group_kind") or "") if from_row else "",
                "to_group_kind": str(to_row.get("group_kind") or "") if to_row else "",
                "status": "linked",
                "group_status": group_status,
            }
            copy_static_mate_endpoint(mate, "from", from_row, from_candidate)
            copy_static_mate_endpoint(mate, "to", to_row, to_candidate)
            mates.append(mate)
    return mates


def build_static_explicit_pin_mates(
    components: list[dict[str, object]],
    pin_rows: list[dict[str, object]],
    pin_candidates: list[dict[str, object]] | None = None,
    explicit_mates: tuple[dict[str, str], ...] = STATIC_PIN_MATES,
) -> list[dict[str, object]]:
    pin_row_by_pin = best_pin_rows_by_pin(pin_rows, components)
    pin_candidate_by_pin = best_pin_candidates_by_pin(pin_candidates or [], components)
    mates: list[dict[str, object]] = []

    for assignment in explicit_mates:
        from_refdes = assignment["from_refdes"]
        from_pin_number = assignment["from_pin_number"]
        to_refdes = assignment["to_refdes"]
        to_pin_number = assignment["to_pin_number"]
        from_row = pin_row_by_pin.get((from_refdes, from_pin_number))
        to_row = pin_row_by_pin.get((to_refdes, to_pin_number))
        from_candidate = pin_candidate_by_pin.get((from_refdes, from_pin_number))
        to_candidate = pin_candidate_by_pin.get((to_refdes, to_pin_number))
        from_group_id = str(from_row.get("group_id") or "") if from_row else ""
        to_group_id = str(to_row.get("group_id") or "") if to_row else ""
        if from_row and to_row:
            group_status = "same_group" if from_group_id == to_group_id else "linked_groups"
        elif from_row:
            group_status = "missing_to_group"
        elif to_row:
            group_status = "missing_from_group"
        else:
            group_status = "missing_both_groups"

        mate: dict[str, object] = {
            "source": assignment.get("source", "static_explicit_pin_mate"),
            "from_refdes": from_refdes,
            "to_refdes": to_refdes,
            "pin_number": f"{from_pin_number}->{to_pin_number}",
            "from_pin": f"{from_refdes}.{from_pin_number}",
            "to_pin": f"{to_refdes}.{to_pin_number}",
            "from_group_id": from_group_id,
            "to_group_id": to_group_id,
            "from_group_kind": str(from_row.get("group_kind") or "") if from_row else "",
            "to_group_kind": str(to_row.get("group_kind") or "") if to_row else "",
            "status": "linked",
            "group_status": group_status,
            "note": assignment.get("note", ""),
        }
        copy_static_mate_endpoint(mate, "from", from_row, from_candidate)
        copy_static_mate_endpoint(mate, "to", to_row, to_candidate)
        mates.append(mate)
    return mates


def attach_static_connector_mates_to_groups(
    groups: list[dict[str, object]],
    static_mates: list[dict[str, object]],
) -> None:
    by_group: dict[str, list[dict[str, object]]] = defaultdict(list)
    for mate in static_mates:
        for side, other_side in (("from", "to"), ("to", "from")):
            group_id = str(mate.get(f"{side}_group_id") or "")
            if not group_id:
                continue
            by_group[group_id].append(
                {
                    "source": mate.get("source", "static_connector_pin_mate"),
                    "connector_pair": f"{mate.get('from_refdes', '')}-{mate.get('to_refdes', '')}",
                    "pin_number": mate.get("pin_number", ""),
                    "pin": mate.get(f"{side}_pin", ""),
                    "mated_pin": mate.get(f"{other_side}_pin", ""),
                    "mated_group_id": mate.get(f"{other_side}_group_id", ""),
                    "status": mate.get("status", ""),
                    "group_status": mate.get("group_status", ""),
                }
            )

    for group in groups:
        group_id = str(group["group_id"])
        mates = sorted(
            by_group.get(group_id, []),
            key=lambda row: (
                str(row.get("connector_pair") or ""),
                pin_number_sort_key(row.get("pin_number")),
                str(row.get("pin") or ""),
            ),
        )
        group["static_connector_mate_count"] = len(mates)
        group["static_connector_mates"] = mates[:80]


def group_id_sort_key(value: object) -> tuple[str, int, str]:
    text = str(value or "")
    match = re.match(r"^([A-Z]+)(\d+)$", text)
    if match:
        return (match.group(1), int(match.group(2)), text)
    return (text, 0, text)


def unique_pin_labels(groups: Iterable[dict[str, object]]) -> list[str]:
    pins: list[str] = []
    seen: set[str] = set()
    for group in groups:
        for pin in group.get("pin_candidates", []):  # type: ignore[union-attr]
            label = logical_pin_label(pin)
            if label in seen:
                continue
            seen.add(label)
            pins.append(label)
    return pins


def logical_pin_label(pin: dict[str, object]) -> str:
    refdes = str(pin.get("refdes") or "").strip()
    unit = str(pin.get("unit") or "").strip()
    pin_number = str(pin.get("pin_number") or "").strip()
    if unit and not IC_REFDES_RE.match(refdes):
        return f"{refdes}.{unit}.{pin_number}"
    return f"{refdes}.{pin_number}"


def unique_signal_labels_for_groups(groups: Iterable[dict[str, object]]) -> list[str]:
    labels: list[str] = []
    seen: set[str] = set()
    for group in groups:
        candidates: list[str] = []
        candidates.extend(str(label) for label in group.get("bus_tap_signal_labels", []))  # type: ignore[union-attr]
        candidates.extend(
            str(row.get("text") or "")
            for row in group.get("signal_label_candidates", [])  # type: ignore[union-attr]
        )
        for label in candidates:
            label = label.strip()
            if normalized_power_label(label):
                continue
            if not label or label in seen:
                continue
            seen.add(label)
            labels.append(label)
    return labels


def unique_rail_ties_for_groups(groups: Iterable[dict[str, object]]) -> list[str]:
    rail_ties: list[str] = []
    seen: set[str] = set()
    for group in groups:
        candidates: list[str] = []
        candidates.extend(str(label) for label in group.get("rail_ties", []))  # type: ignore[union-attr]
        candidates.extend(
            str(row.get("text") or "")
            for row in group.get("signal_label_candidates", [])  # type: ignore[union-attr]
        )
        for label in candidates:
            rail_label = normalized_power_label(label)
            if not rail_label or rail_label in seen:
                continue
            seen.add(rail_label)
            rail_ties.append(rail_label)
    return rail_ties


def bbox_union(groups: Iterable[dict[str, object]]) -> list[float]:
    values: list[list[float]] = []
    for group in groups:
        bbox = group.get("bbox", [])
        if isinstance(bbox, list) and len(bbox) == 4:
            values.append([float(value) for value in bbox])
    if not values:
        return []
    return [
        round(min(row[0] for row in values), 3),
        round(min(row[1] for row in values), 3),
        round(max(row[2] for row in values), 3),
        round(max(row[3] for row in values), 3),
    ]


def build_logical_net_records(
    groups: list[dict[str, object]],
    static_mates: list[dict[str, object]],
    bus_taps: list[dict[str, object]] | None = None,
) -> list[dict[str, object]]:
    """Build logical net clusters after static connector/jumper mates are applied.

    Raw SVG wire groups remain useful for geometry inspection, but electrical
    plausibility checks must run on these merged logical nets.
    """
    wire_groups = [
        group
        for group in groups
        if group.get("kind") == "wire" and not group.get("ignore_logical_net")
    ]
    wire_group_ids = {str(group["group_id"]) for group in wire_groups}
    index_by_group_id = {
        group_id: index
        for index, group_id in enumerate(sorted(wire_group_ids, key=group_id_sort_key))
    }
    dsu = DisjointSet(len(index_by_group_id))

    for mate in static_mates:
        from_group_id = str(mate.get("from_group_id") or "")
        to_group_id = str(mate.get("to_group_id") or "")
        if from_group_id not in index_by_group_id or to_group_id not in index_by_group_id:
            continue
        dsu.union(index_by_group_id[from_group_id], index_by_group_id[to_group_id])

    wire_groups_by_bus_signal: dict[str, set[str]] = defaultdict(set)
    for tap in bus_taps or []:
        signal = str(tap.get("inferred_signal_label") or "").strip()
        wire_group_id = str(tap.get("wire_group_id") or "").strip()
        if not signal or wire_group_id not in index_by_group_id:
            continue
        wire_groups_by_bus_signal[signal].add(wire_group_id)
    for wire_group_ids in wire_groups_by_bus_signal.values():
        sorted_group_ids = sorted(wire_group_ids, key=group_id_sort_key)
        if len(sorted_group_ids) < 2:
            continue
        root_group_id = sorted_group_ids[0]
        for group_id in sorted_group_ids[1:]:
            dsu.union(index_by_group_id[root_group_id], index_by_group_id[group_id])

    wire_groups_by_schematic_label: dict[str, set[str]] = defaultdict(set)
    for group in wire_groups:
        group_id = str(group.get("group_id") or "")
        if group_id not in index_by_group_id:
            continue
        labels = [
            label
            for label in unique_signal_labels_for_groups([group])
            if label and not normalized_power_label(label)
        ]
        if len(set(labels)) != 1:
            continue
        wire_groups_by_schematic_label[labels[0]].add(group_id)
    for label_group_ids in wire_groups_by_schematic_label.values():
        sorted_group_ids = sorted(label_group_ids, key=group_id_sort_key)
        if len(sorted_group_ids) < 2:
            continue
        root_group_id = sorted_group_ids[0]
        for group_id in sorted_group_ids[1:]:
            dsu.union(index_by_group_id[root_group_id], index_by_group_id[group_id])

    root_to_group_ids: dict[int, list[str]] = defaultdict(list)
    for group_id, index in index_by_group_id.items():
        root_to_group_ids[dsu.find(index)].append(group_id)

    group_by_id = {str(group["group_id"]): group for group in groups}
    sorted_roots = sorted(
        root_to_group_ids,
        key=lambda root: group_id_sort_key(
            sorted(root_to_group_ids[root], key=group_id_sort_key)[0]
        ),
    )
    logical_id_by_root = {root: f"L{index:04d}" for index, root in enumerate(sorted_roots, start=1)}
    root_by_group_id = {group_id: dsu.find(index) for group_id, index in index_by_group_id.items()}

    records: list[dict[str, object]] = []
    skipped_roots: set[int] = set()
    for root in sorted_roots:
        group_ids = sorted(root_to_group_ids[root], key=group_id_sort_key)
        member_groups = [group_by_id[group_id] for group_id in group_ids]
        pins = unique_pin_labels(member_groups)
        labels = unique_signal_labels_for_groups(member_groups)
        rail_ties = unique_rail_ties_for_groups(member_groups)
        configuration_notes = sorted(
            {
                str(note)
                for group in member_groups
                for note in group.get("configuration_notes", [])  # type: ignore[union-attr]
                if str(note)
            }
        )
        if not pins and not labels and rail_ties:
            skipped_roots.add(root)
            continue
        static_edges = [
            {
                "source": mate.get("source", ""),
                "from_pin": mate.get("from_pin", ""),
                "to_pin": mate.get("to_pin", ""),
                "from_group_id": mate.get("from_group_id", ""),
                "to_group_id": mate.get("to_group_id", ""),
                "group_status": mate.get("group_status", ""),
            }
            for mate in static_mates
            if str(mate.get("from_group_id") or "") in group_ids
            or str(mate.get("to_group_id") or "") in group_ids
        ]
        records.append(
            {
                "logical_net_id": logical_id_by_root[root],
                "group_ids": group_ids,
                "group_count": len(group_ids),
                "pin_count": len(pins),
                "pins": pins,
                "labels": labels,
                "label_count": len(labels),
                "rail_ties": rail_ties,
                "configuration_notes": configuration_notes,
                "segment_count": sum(
                    int(group.get("segment_count") or 0) for group in member_groups
                ),
                "total_length": round(
                    sum(float(group.get("total_length") or 0.0) for group in member_groups), 3
                ),
                "bbox": bbox_union(member_groups),
                "bus_tap_count": sum(
                    int(group.get("bus_tap_count") or 0) for group in member_groups
                ),
                "bus_tap_labeled_count": sum(
                    int(group.get("bus_tap_labeled_count") or 0) for group in member_groups
                ),
                "static_mate_count": len(static_edges),
                "static_mates": static_edges[:80],
                "review_flags": sorted(
                    {
                        str(flag)
                        for group in member_groups
                        for flag in group.get("review_flags", [])  # type: ignore[union-attr]
                    }
                ),
            }
        )

    record_by_logical_id = {str(record["logical_net_id"]): record for record in records}
    for group in groups:
        group_id = str(group.get("group_id") or "")
        root = root_by_group_id.get(group_id)
        if root is None or root in skipped_roots:
            continue
        logical_id = logical_id_by_root[root]
        member_ids = sorted(root_to_group_ids[root], key=group_id_sort_key)
        group["logical_net_id"] = logical_id
        group["logical_group_ids"] = member_ids
        group["logical_group_count"] = len(member_ids)
        logical_record = record_by_logical_id.get(logical_id)
        if logical_record is None:
            continue
        group["logical_pin_count"] = logical_record["pin_count"]
        group["logical_pins"] = logical_record["pins"]
        group["logical_labels"] = logical_record["labels"]

    return records


def apply_bus_tap_group_ids(
    bus_taps: list[dict[str, object]],
    segment_to_group: dict[int, str],
) -> None:
    for row in bus_taps:
        bus_id = int(row["bus_segment_id"])
        wire_id = int(row["wire_segment_id"])
        row["bus_group_id"] = segment_to_group.get(bus_id, "")
        row["wire_group_id"] = segment_to_group.get(wire_id, "")


def unique_text_values(rows: Iterable[dict[str, object]]) -> list[str]:
    values: list[str] = []
    for row in rows:
        value = str(row.get("text") or "").strip()
        if value and value not in values:
            values.append(value)
    return values


def nearby_bus_signal_text_values(
    rows: Iterable[dict[str, object]], max_distance: float = 3.5
) -> list[str]:
    values: list[str] = []
    for row in rows:
        value = str(row.get("text") or "").strip().upper()
        if not value or not BUS_SIGNAL_TEXT_RE.match(value):
            continue
        distance = parse_float(str(row.get("distance") or "nan"), math.nan)
        if math.isfinite(distance) and distance > max_distance:
            continue
        if value not in values:
            values.append(value)
    return values


def is_local_component_signal_text(value: str) -> bool:
    return (
        "_" in value
        or value in LOCAL_SIGNAL_TEXT_EXCEPTIONS
        or bool(BUS_SIGNAL_TEXT_RE.match(value))
        or bool(LOCAL_COMPONENT_SIGNAL_TEXT_RE.match(value))
        or bool(LOCAL_HYPHEN_SIGNAL_TEXT_RE.match(value))
        or bool(LOCAL_DOLLAR_NET_TEXT_RE.match(value))
    )


def is_local_signal_text_for_role(role: str, value: str) -> bool:
    if role not in {"signal_label", "power_label", "component_text"}:
        return False
    if role == "component_text" and not is_local_component_signal_text(value):
        return False
    return bool(value and SIGNAL_LIKE_RE.match(value) and len(value) >= 2)


def stitched_vertical_local_signal_text_values(
    rows: Iterable[dict[str, object]],
    max_distance: float = 3.5,
    x_tolerance: float = 0.8,
) -> list[str]:
    fragments: list[tuple[float, float, str]] = []
    for row in rows:
        role = str(row.get("role") or "")
        value = str(row.get("text") or "").strip().upper()
        if role not in {
            "component_text",
            "other_text",
            "pin_number",
        } or not VERTICAL_SIGNAL_FRAGMENT_RE.match(value):
            continue
        distance = parse_float(str(row.get("distance") or "nan"), math.nan)
        if math.isfinite(distance) and distance > max_distance:
            continue
        x = parse_float(str(row.get("x") or "nan"), math.nan)
        y = parse_float(str(row.get("y") or "nan"), math.nan)
        if not math.isfinite(x) or not math.isfinite(y):
            continue
        fragments.append((x, y, value))

    values: list[str] = []
    clusters: list[list[tuple[float, float, str]]] = []
    for fragment in sorted(fragments, key=lambda item: item[0]):
        if (
            clusters
            and abs(fragment[0] - sum(item[0] for item in clusters[-1]) / len(clusters[-1]))
            <= x_tolerance
        ):
            clusters[-1].append(fragment)
        else:
            clusters.append([fragment])

    for cluster in clusters:
        if len(cluster) < 3:
            continue
        ordered = sorted(cluster, key=lambda item: item[1], reverse=True)
        value = "".join(item[2] for item in ordered)
        if not is_local_component_signal_text(value) or not SIGNAL_LIKE_RE.match(value):
            continue
        if value not in values:
            values.append(value)
    return values


def nearby_local_signal_text_counts(
    rows: Iterable[dict[str, object]], max_distance: float = 3.5
) -> Counter[str]:
    rows = list(rows)
    counts: Counter[str] = Counter()
    for row in rows:
        role = str(row.get("role") or "")
        value = str(row.get("text") or "").strip().upper()
        if not is_local_signal_text_for_role(role, value):
            continue
        distance = parse_float(str(row.get("distance") or "nan"), math.nan)
        if math.isfinite(distance) and distance > max_distance:
            continue
        counts[value] += 1
    for value in stitched_vertical_local_signal_text_values(rows, max_distance=max_distance):
        if any(value in existing or existing in value for existing in counts):
            continue
        counts[value] += 1
    return counts


def nearby_local_signal_text_values(
    rows: Iterable[dict[str, object]], max_distance: float = 3.5
) -> list[str]:
    return list(nearby_local_signal_text_counts(rows, max_distance=max_distance).keys())


def dominant_local_signal_text_value(counts: Counter[str]) -> str:
    if not counts:
        return ""
    common = counts.most_common()
    if len(common) == 1:
        return common[0][0]
    top_value, top_count = common[0]
    if top_count >= 2 and top_count > common[1][1]:
        return top_value
    return ""


def catalog_pin_label_values_for_pin(
    pin: dict[str, object],
    expected_ic_catalog: dict[str, dict[str, object]] | None,
) -> list[str]:
    if not expected_ic_catalog:
        return []
    refdes = str(pin.get("refdes") or "").strip().upper()
    pin_number = str(pin.get("pin_number") or "").strip()
    catalog = expected_ic_catalog.get(refdes)
    if not catalog:
        return []
    pin_labels = catalog.get("pin_labels")
    if not isinstance(pin_labels, dict):
        return []
    return normalized_pin_label_values(pin_labels.get(pin_number))


def allowed_bus_row_signal_prefixes_for_pin(
    pin: dict[str, object],
    expected_ic_catalog: dict[str, dict[str, object]] | None,
) -> set[str]:
    label_values = catalog_pin_label_values_for_pin(pin, expected_ic_catalog)
    if any(LATCH_Q_PIN_LABEL_RE.fullmatch(value) for value in label_values):
        return {"DS"}
    if any(LATCH_D_PIN_LABEL_RE.fullmatch(value) for value in label_values):
        return {"D", "BL"}
    return set()


def bus_row_signal_prefix(label: str) -> str:
    match = DATA_BUS_ROW_SIGNAL_RE.fullmatch(label)
    return match.group(1) if match else ""


def propagate_bus_row_labels_to_unlabeled_ic_pins(
    bus_taps: list[dict[str, object]],
    group_by_id: dict[str, dict[str, object]],
    expected_ic_catalog: dict[str, dict[str, object]] | None,
    row_y_tolerance: float = BUS_ROW_LABEL_Y_TOLERANCE,
) -> None:
    labeled_by_bus: dict[str, list[dict[str, object]]] = defaultdict(list)
    for tap in bus_taps:
        label = str(tap.get("inferred_signal_label") or "").strip().upper()
        if not DATA_BUS_ROW_SIGNAL_RE.fullmatch(label):
            continue
        bus_group_id = str(tap.get("bus_group_id") or "")
        if not bus_group_id:
            continue
        x = parse_float(str(tap.get("x") or "nan"), math.nan)
        y = parse_float(str(tap.get("y") or "nan"), math.nan)
        if not math.isfinite(x) or not math.isfinite(y):
            continue
        labeled_by_bus[bus_group_id].append(
            {"label": label, "x": x, "y": y, "wire_group_id": tap.get("wire_group_id")}
        )

    for tap in bus_taps:
        if str(tap.get("inferred_signal_label") or ""):
            continue
        bus_group_id = str(tap.get("bus_group_id") or "")
        if not bus_group_id or bus_group_id not in labeled_by_bus:
            continue
        wire_group = group_by_id.get(str(tap.get("wire_group_id") or ""))
        if not wire_group:
            continue
        pin_candidates = [
            pin
            for pin in wire_group.get("pin_candidates", [])  # type: ignore[union-attr]
            if isinstance(pin, dict)
        ]
        if len(pin_candidates) != 1:
            continue
        pin = pin_candidates[0]
        allowed_prefixes = allowed_bus_row_signal_prefixes_for_pin(pin, expected_ic_catalog)
        if not allowed_prefixes:
            continue
        tap_x = parse_float(str(tap.get("x") or "nan"), math.nan)
        tap_y = parse_float(str(tap.get("y") or "nan"), math.nan)
        if not math.isfinite(tap_x) or not math.isfinite(tap_y):
            continue
        row_candidates = [
            row
            for row in labeled_by_bus[bus_group_id]
            if row.get("wire_group_id") != tap.get("wire_group_id")
            and bus_row_signal_prefix(str(row.get("label") or "")) in allowed_prefixes
            and abs(tap_y - float(row["y"])) <= row_y_tolerance
        ]
        if not row_candidates:
            continue
        best = min(
            row_candidates,
            key=lambda row: (abs(tap_y - float(row["y"])), abs(tap_x - float(row["x"]))),
        )
        tap["inferred_signal_label"] = str(best["label"])
        tap["inference_source"] = "bus_row_label_from_package_pin_side"
        tap["bus_tap_status"] = "labeled_tap_candidate"
        tap["bus_row_label_source"] = {
            "wire_group_id": best.get("wire_group_id"),
            "x": round(float(best["x"]), 3),
            "y": round(float(best["y"]), 3),
            "distance": round(math.hypot(tap_x - float(best["x"]), tap_y - float(best["y"])), 3),
            "pin_refdes": pin.get("refdes"),
            "pin_number": pin.get("pin_number"),
            "pin_label_values": catalog_pin_label_values_for_pin(pin, expected_ic_catalog),
        }


def pin_candidates_for_group(
    group_by_id: dict[str, dict[str, object]],
    group_id: object,
) -> list[dict[str, object]]:
    group = group_by_id.get(str(group_id or ""))
    if not group:
        return []
    return [
        pin
        for pin in group.get("pin_candidates", [])  # type: ignore[union-attr]
        if isinstance(pin, dict)
    ]


def static_ic_pin_net_label(
    refdes: str,
    pin_number: str,
    direct_labels: dict[str, dict[str, str]] = STATIC_IC_PIN_NET_LABELS,
    rules: tuple[dict[str, object], ...] = STATIC_EQUIVALENT_IC_PIN_NETS,
) -> tuple[str, str]:
    direct = direct_labels.get(refdes, {}).get(pin_number, "")
    if direct:
        return direct, f"{refdes}.{pin_number}"
    for rule in rules:
        target_refdes = str(rule.get("refdes") or "").strip()
        if target_refdes != refdes:
            continue
        excluded = {str(pin) for pin in rule.get("excluded_pins", set())}  # type: ignore[arg-type]
        if pin_number in excluded:
            return "", ""
        reference_refdes = str(rule.get("reference_refdes") or "").strip()
        reference = direct_labels.get(reference_refdes, {}).get(pin_number, "")
        if reference:
            return reference, f"{reference_refdes}.{pin_number}"
    return "", ""


def apply_static_ic_pin_net_labels(
    bus_taps: list[dict[str, object]],
    group_by_id: dict[str, dict[str, object]],
    direct_labels: dict[str, dict[str, str]] = STATIC_IC_PIN_NET_LABELS,
    rules: tuple[dict[str, object], ...] = STATIC_EQUIVALENT_IC_PIN_NETS,
) -> None:
    """Apply explicit IC pin-to-bus labels without reading DB net truth.

    Some reproduced latch symbols omit one or both visible bus-side label
    columns. The schematic still uses the same package pin numbering as a
    fully specified latch, except for the local enable/output-control pins.
    """
    equivalence_by_refdes = {str(rule.get("refdes") or ""): rule for rule in rules}
    for tap in bus_taps:
        matching_pins = [
            pin
            for pin in pin_candidates_for_group(group_by_id, tap.get("wire_group_id"))
            if str(pin.get("refdes") or "").strip() in direct_labels
            or str(pin.get("refdes") or "").strip() in equivalence_by_refdes
        ]
        if len(matching_pins) != 1:
            continue
        pin = matching_pins[0]
        refdes = str(pin.get("refdes") or "").strip()
        pin_number = str(pin.get("pin_number") or "").strip()
        signal, source_pin = static_ic_pin_net_label(refdes, pin_number, direct_labels, rules)
        if not signal:
            continue
        previous_signal = str(tap.get("inferred_signal_label") or "").strip().upper()
        if previous_signal == signal:
            continue
        if previous_signal:
            tap["previous_inferred_signal_label"] = previous_signal
            tap["previous_inference_source"] = tap.get("inference_source", "")
            tap["previous_bus_tap_status"] = tap.get("bus_tap_status", "")
            tap["bus_tap_status"] = "static_ic_pin_net_override"
        else:
            tap["bus_tap_status"] = "static_ic_pin_net"
        tap["inferred_signal_label"] = signal
        tap["inference_source"] = "static_ic_pin_net"
        tap["static_pin_net_source"] = {
            "refdes": refdes,
            "pin_number": pin_number,
            "source_pin": source_pin,
            "source": "STATIC_IC_PIN_NET_LABELS",
        }


def nearby_local_unit_text_values(
    rows: Iterable[dict[str, object]], max_distance: float = 3.5
) -> list[str]:
    values: list[str] = []
    for row in rows:
        value = str(row.get("text") or "").strip().upper()
        if str(row.get("role") or "") != "component_refdes" or not LOCAL_UNIT_TEXT_RE.match(value):
            continue
        distance = parse_float(str(row.get("distance") or "nan"), math.nan)
        if math.isfinite(distance) and distance > max_distance:
            continue
        if value not in values:
            values.append(value)
    return values


def group_has_trace_cut_pin(group: dict[str, object] | None) -> bool:
    if not group:
        return False
    for pin in group.get("pin_candidates", []):  # type: ignore[union-attr]
        if not isinstance(pin, dict):
            continue
        if TRACE_CUT_TEXT_RE.match(str(pin.get("refdes") or "").strip().upper()):
            return True
    return False


def augment_bus_tap_candidates(
    bus_taps: list[dict[str, object]],
    groups: list[dict[str, object]],
    texts: list[dict[str, object]],
    expected_ic_catalog: dict[str, dict[str, object]] | None = None,
    tap_label_distance: float = 48.0,
) -> None:
    group_by_id = {str(group["group_id"]): group for group in groups}
    external_signal_texts = [
        text
        for text in texts
        if text.get("role") in {"signal_label", "power_label"}
        and not text.get("inside_component_occurrence")
    ]
    for tap in bus_taps:
        wire_group = group_by_id.get(str(tap.get("wire_group_id") or ""))
        if not wire_group:
            continue

        group_label_values = unique_text_values(wire_group.get("signal_label_candidates", []))  # type: ignore[arg-type]
        group_bus_text_values = nearby_bus_signal_text_values(wire_group.get("text_candidates", []))  # type: ignore[arg-type]
        group_local_signal_counts = nearby_local_signal_text_counts(
            wire_group.get("text_candidates", [])
        )  # type: ignore[arg-type]
        group_local_signal_values = list(group_local_signal_counts.keys())
        dominant_local_signal = dominant_local_signal_text_value(group_local_signal_counts)
        effective_group_local_signal_values = (
            [dominant_local_signal] if dominant_local_signal else group_local_signal_values
        )
        group_local_unit_values = nearby_local_unit_text_values(
            wire_group.get("text_candidates", [])
        )  # type: ignore[arg-type]
        pinless_stub_bus_text_values = [
            label for label in group_bus_text_values if PINLESS_STUB_BUS_SIGNAL_TEXT_RE.match(label)
        ]
        tap_x = parse_float(str(tap.get("x") or "nan"), math.nan)
        tap_y = parse_float(str(tap.get("y") or "nan"), math.nan)
        nearby_labels: list[dict[str, object]] = []
        if math.isfinite(tap_x) and math.isfinite(tap_y):
            for row in external_signal_texts:
                dist = math.hypot(tap_x - float(row["x"]), tap_y - float(row["y"]))
                if dist > tap_label_distance:
                    continue
                nearby_labels.append(
                    {
                        "text": row["text"],
                        "x": row["x"],
                        "y": row["y"],
                        "distance": round(dist, 3),
                    }
                )
        nearby_labels = sorted(
            nearby_labels, key=lambda row: (float(row["distance"]), str(row["text"]))
        )
        nearby_label_values = unique_text_values(nearby_labels)

        inferred = ""
        inference_source = ""
        status = "unlabeled_tap_needs_review"
        trace_cut_local_signal_values = [
            label
            for label in effective_group_local_signal_values
            if not normalized_power_label(label)
        ]
        if (
            group_has_trace_cut_pin(wire_group)
            and len(group_label_values) == 1
            and normalized_power_label(group_label_values[0])
            and len(trace_cut_local_signal_values) == 1
        ):
            inferred = trace_cut_local_signal_values[0]
            inference_source = "trace_cut_local_signal_text_label"
            status = "trace_cut_power_tie_signal_label"
            tap["suppressed_power_signal_label"] = group_label_values[0]
        elif len(group_label_values) == 1:
            inferred = group_label_values[0]
            inference_source = "wire_group_signal_label"
            status = "labeled_tap_candidate"
        elif len(group_label_values) > 1:
            status = "ambiguous_wire_group_labels"
        elif len(pinless_stub_bus_text_values) == 1 and not wire_group.get("pin_candidates"):
            inferred = pinless_stub_bus_text_values[0]
            inference_source = "wire_group_bus_text_label"
            status = "labeled_tap_candidate"
        elif len(pinless_stub_bus_text_values) > 1 and not wire_group.get("pin_candidates"):
            status = "ambiguous_wire_group_bus_text_labels"
        elif len(effective_group_local_signal_values) == 1:
            inferred = effective_group_local_signal_values[0]
            inference_source = "wire_group_local_signal_text_label"
            status = "labeled_tap_candidate"
        elif len(effective_group_local_signal_values) > 1:
            status = "ambiguous_wire_group_local_signal_text_labels"
        elif len(group_local_unit_values) == 1:
            inferred = group_local_unit_values[0]
            inference_source = "wire_group_local_unit_text_label"
            status = "labeled_tap_candidate"
        elif len(group_local_unit_values) > 1:
            status = "ambiguous_wire_group_local_unit_text_labels"
        elif len(nearby_label_values) == 1:
            inferred = nearby_label_values[0]
            inference_source = "near_tap_signal_label"
            status = "labeled_tap_candidate"
        elif len(nearby_label_values) > 1:
            status = "ambiguous_near_tap_labels"

        tap["wire_signal_label_candidates"] = group_label_values[:8]
        tap["wire_group_bus_text_signal_labels"] = group_bus_text_values[:8]
        tap["wire_group_local_signal_text_labels"] = group_local_signal_values[:8]
        tap["wire_group_local_unit_text_labels"] = group_local_unit_values[:8]
        tap["near_tap_label_candidates"] = nearby_labels[:8]
        tap["inferred_signal_label"] = inferred
        tap["inference_source"] = inference_source
        tap["bus_tap_status"] = status

    propagate_bus_row_labels_to_unlabeled_ic_pins(bus_taps, group_by_id, expected_ic_catalog)


def attach_bus_tap_summaries_to_groups(
    bus_taps: list[dict[str, object]],
    groups: list[dict[str, object]],
) -> None:
    taps_by_group: dict[str, list[dict[str, object]]] = defaultdict(list)
    for tap in bus_taps:
        for key in ("wire_group_id", "bus_group_id"):
            group_id = str(tap.get(key) or "")
            if group_id:
                taps_by_group[group_id].append(tap)

    for group in groups:
        group_id = str(group["group_id"])
        taps = taps_by_group.get(group_id, [])
        labels: list[str] = []
        for tap in taps:
            label = str(tap.get("inferred_signal_label") or "")
            if label and label not in labels:
                labels.append(label)
        status_counts = Counter(str(tap.get("bus_tap_status") or "unknown") for tap in taps)
        group["bus_tap_count"] = len(taps)
        group["bus_tap_labeled_count"] = sum(
            1 for tap in taps if str(tap.get("inferred_signal_label") or "")
        )
        group["bus_tap_status_counts"] = dict(status_counts)
        group["bus_tap_signal_labels"] = labels[:80]


def segments_json(segments: list[Segment]) -> list[dict[str, object]]:
    return [
        {
            "segment_id": segment.segment_id,
            "path_index": segment.path_index,
            "sub_index": segment.sub_index,
            "kind": segment.kind,
            "x1": round(segment.x1, 3),
            "y1": round(segment.y1, 3),
            "x2": round(segment.x2, 3),
            "y2": round(segment.y2, 3),
            "length": round(segment.length, 3),
            "orientation": segment.orientation,
            "stroke": segment.stroke,
            "stroke_width": segment.stroke_width,
        }
        for segment in segments
    ]


def markers_json(markers: list[Marker]) -> list[dict[str, object]]:
    return [
        {
            "marker_id": marker.marker_id,
            "path_index": marker.path_index,
            "x": round(marker.x, 3),
            "y": round(marker.y, 3),
            "radius": round(marker.radius, 3),
            "bbox": [round(value, 3) for value in marker.bbox],
            "stroke": marker.stroke,
            "stroke_width": marker.stroke_width,
            "fill": marker.fill,
        }
        for marker in markers
    ]


def write_json(path: Path, data: object) -> None:
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def read_json_if_exists(path: Path) -> object | None:
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def material_delta(
    old: int, new: int, minimum_absolute: int = 10, minimum_ratio: float = 0.1
) -> bool:
    delta = abs(new - old)
    if delta < minimum_absolute:
        return False
    return old == 0 or delta / max(abs(old), 1) >= minimum_ratio


def payload_change_summary(payload: dict[str, object]) -> dict[str, object]:
    groups = payload.get("groups", [])
    bus_taps = payload.get("bus_tap_candidates", [])
    pin_rows = payload.get("pin_net_candidates", [])
    text_rows = payload.get("text_net_candidates", [])
    crossings = payload.get("crossing_candidates", [])
    static_mates = payload.get("static_connector_mates", [])
    if not isinstance(groups, list):
        groups = []
    if not isinstance(bus_taps, list):
        bus_taps = []
    if not isinstance(pin_rows, list):
        pin_rows = []
    if not isinstance(text_rows, list):
        text_rows = []
    if not isinstance(crossings, list):
        crossings = []
    if not isinstance(static_mates, list):
        static_mates = []

    group_kind_counts = Counter(
        str(group.get("kind") or "unknown") for group in groups if isinstance(group, dict)
    )
    bus_tap_status_counts = Counter(
        str(tap.get("bus_tap_status") or "unknown") for tap in bus_taps if isinstance(tap, dict)
    )
    static_mate_status_counts = Counter(
        str(mate.get("status") or "unknown") for mate in static_mates if isinstance(mate, dict)
    )
    bus_tap_inferred_labels = [
        str(tap.get("inferred_signal_label") or "")
        for tap in bus_taps
        if isinstance(tap, dict) and str(tap.get("inferred_signal_label") or "")
    ]
    return {
        "group_count": len(groups),
        "wire_group_count": group_kind_counts.get("wire", 0),
        "bus_group_count": group_kind_counts.get("bus_graphic", 0),
        "pin_net_candidate_count": len(pin_rows),
        "text_net_candidate_count": len(text_rows),
        "bus_tap_candidate_count": len(bus_taps),
        "bus_tap_labeled_count": len(bus_tap_inferred_labels),
        "static_connector_mate_count": len(static_mates),
        "crossing_candidate_count": len(crossings),
        "bus_tap_status_counts": dict(sorted(bus_tap_status_counts.items())),
        "bus_tap_signal_label_counts": dict(sorted(Counter(bus_tap_inferred_labels).items())),
        "static_connector_mate_status_counts": dict(sorted(static_mate_status_counts.items())),
    }


def bus_tap_signature(tap: dict[str, object]) -> str:
    return "|".join(
        str(tap.get(key) or "")
        for key in (
            "bus_group_id",
            "wire_group_id",
            "inferred_signal_label",
            "bus_tap_status",
            "inference_source",
        )
    )


def pin_signature(row: dict[str, object]) -> str:
    return "|".join(
        str(row.get(key) or "") for key in ("group_id", "group_kind", "refdes", "pin_number")
    )


def label_signature(row: dict[str, object]) -> str:
    return "|".join(str(row.get(key) or "") for key in ("group_id", "group_kind", "text", "role"))


def static_connector_mate_signature(row: dict[str, object]) -> str:
    return "|".join(
        str(row.get(key) or "")
        for key in ("from_pin", "to_pin", "from_group_id", "to_group_id", "status", "group_status")
    )


def list_delta(
    old_rows: object,
    new_rows: object,
    signature_fn,
    limit: int = 80,
) -> dict[str, object]:
    old_set = (
        {signature_fn(row) for row in old_rows if isinstance(row, dict)}
        if isinstance(old_rows, list)
        else set()
    )
    new_set = (
        {signature_fn(row) for row in new_rows if isinstance(row, dict)}
        if isinstance(new_rows, list)
        else set()
    )
    added = sorted(new_set - old_set)
    removed = sorted(old_set - new_set)
    return {
        "old_count": len(old_set),
        "new_count": len(new_set),
        "added_count": len(added),
        "removed_count": len(removed),
        "added_examples": added[:limit],
        "removed_examples": removed[:limit],
    }


def build_change_report(
    previous_payload: object | None, current_payload: dict[str, object]
) -> dict[str, object]:
    current_summary = payload_change_summary(current_payload)
    if not isinstance(previous_payload, dict):
        return {
            "previous_available": False,
            "current_summary": current_summary,
            "summary_changes": {},
            "signature_changes": {},
            "plausibility_flags": ["no_previous_result_to_compare"],
            "plausibility_status": "needs_baseline",
        }

    previous_summary = payload_change_summary(previous_payload)
    summary_changes: dict[str, dict[str, object]] = {}
    for key, new_value in current_summary.items():
        old_value = previous_summary.get(key)
        if isinstance(new_value, dict) and isinstance(old_value, dict):
            nested: dict[str, dict[str, int]] = {}
            for nested_key in sorted(set(old_value) | set(new_value)):
                old_count = int(old_value.get(nested_key, 0))
                new_count = int(new_value.get(nested_key, 0))
                if old_count != new_count:
                    nested[nested_key] = {
                        "old": old_count,
                        "new": new_count,
                        "delta": new_count - old_count,
                    }
            if nested:
                summary_changes[key] = {"changes": nested}
            continue
        if old_value != new_value:
            if isinstance(old_value, int) and isinstance(new_value, int):
                summary_changes[key] = {
                    "old": old_value,
                    "new": new_value,
                    "delta": new_value - old_value,
                }
            else:
                summary_changes[key] = {"old": old_value, "new": new_value}

    signature_changes = {
        "bus_tap_labels": list_delta(
            previous_payload.get("bus_tap_candidates", []),
            current_payload.get("bus_tap_candidates", []),
            bus_tap_signature,
        ),
        "pin_net_candidates": list_delta(
            previous_payload.get("pin_net_candidates", []),
            current_payload.get("pin_net_candidates", []),
            pin_signature,
        ),
        "text_net_candidates": list_delta(
            previous_payload.get("text_net_candidates", []),
            current_payload.get("text_net_candidates", []),
            label_signature,
        ),
        "static_connector_mates": list_delta(
            previous_payload.get("static_connector_mates", []),
            current_payload.get("static_connector_mates", []),
            static_connector_mate_signature,
        ),
    }

    flags: list[str] = []
    watched_count_keys = [
        "wire_group_count",
        "bus_group_count",
        "pin_net_candidate_count",
        "text_net_candidate_count",
        "bus_tap_candidate_count",
        "bus_tap_labeled_count",
        "static_connector_mate_count",
        "crossing_candidate_count",
    ]
    for key in watched_count_keys:
        old_count = int(previous_summary.get(key, 0))
        new_count = int(current_summary.get(key, 0))
        if material_delta(old_count, new_count):
            flags.append(f"material_count_change:{key}:{old_count}->{new_count}")
    if int(current_summary.get("wire_group_count", 0)) == 0:
        flags.append("no_wire_groups_detected")
    if (
        int(current_summary.get("bus_tap_candidate_count", 0))
        and int(current_summary.get("bus_tap_labeled_count", 0)) == 0
    ):
        flags.append("bus_taps_found_but_none_labeled")
    if signature_changes["bus_tap_labels"]["removed_count"]:
        flags.append(
            f"bus_tap_label_signatures_removed:{signature_changes['bus_tap_labels']['removed_count']}"
        )
    if not flags:
        flags.append("no_material_change_detected")

    return {
        "previous_available": True,
        "previous_summary": previous_summary,
        "current_summary": current_summary,
        "summary_changes": summary_changes,
        "signature_changes": signature_changes,
        "plausibility_flags": flags,
        "plausibility_status": "ok" if flags == ["no_material_change_detected"] else "review",
    }


def write_change_report_markdown(path: Path, report: dict[str, object]) -> None:
    lines = [
        "# Schematic Net Dry Run Change Report",
        "",
        "Compares the newly generated dry-run payload with the previous `.tmp/schematic-net-dry-run/net_candidates.json` before it was overwritten.",
        "",
        f"- previous available: {report.get('previous_available')}",
        f"- plausibility status: `{report.get('plausibility_status')}`",
        f"- plausibility flags: {', '.join(f'`{flag}`' for flag in report.get('plausibility_flags', []))}",
        "",
        "## Summary Changes",
        "",
        "| Field | Old | New | Delta |",
        "|---|---:|---:|---:|",
    ]
    summary_changes = report.get("summary_changes", {})
    if isinstance(summary_changes, dict) and summary_changes:
        for key, change in summary_changes.items():
            if isinstance(change, dict) and "changes" in change:
                nested = change.get("changes", {})
                if isinstance(nested, dict):
                    for nested_key, nested_change in nested.items():
                        if isinstance(nested_change, dict):
                            lines.append(
                                f"| `{key}.{nested_key}` | {nested_change.get('old', '')} | "
                                f"{nested_change.get('new', '')} | {nested_change.get('delta', '')} |"
                            )
                continue
            if isinstance(change, dict):
                lines.append(
                    f"| `{key}` | {change.get('old', '')} | {change.get('new', '')} | {change.get('delta', '')} |"
                )
    else:
        lines.append("| - | - | - | - |")

    signature_changes = report.get("signature_changes", {})
    if isinstance(signature_changes, dict):
        lines.extend(
            ["", "## Signature Changes", "", "| Area | Added | Removed |", "|---|---:|---:|"]
        )
        for area, change in signature_changes.items():
            if isinstance(change, dict):
                lines.append(
                    f"| `{area}` | {change.get('added_count', 0)} | {change.get('removed_count', 0)} |"
                )
    lines.append("")
    path.write_text("\n".join(lines), encoding="utf-8")


def write_group_csv(path: Path, groups: list[dict[str, object]]) -> None:
    columns = [
        "group_id",
        "logical_net_id",
        "kind",
        "segment_count",
        "marker_count",
        "total_length",
        "bbox",
        "pin_candidate_count",
        "pins",
        "signal_label_candidate_count",
        "signal_labels",
        "bus_tap_count",
        "bus_tap_labeled_count",
        "bus_tap_signal_labels",
        "bus_tap_status_counts",
        "static_connector_mate_count",
        "static_connector_mates",
        "logical_group_count",
        "logical_pin_count",
        "logical_pins",
        "logical_labels",
        "review_flags",
    ]
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        for group in groups:
            pins = "; ".join(
                f"{pin['refdes']}.{pin['pin_number']}@{pin['distance']}"
                for pin in group.get("pin_candidates", [])
            )
            labels = "; ".join(
                f"{label['text']}@{label['distance']}"
                for label in group.get("signal_label_candidates", [])
            )
            writer.writerow(
                {
                    "group_id": group["group_id"],
                    "logical_net_id": group.get("logical_net_id", ""),
                    "kind": group["kind"],
                    "segment_count": group["segment_count"],
                    "marker_count": group["marker_count"],
                    "total_length": group["total_length"],
                    "bbox": ",".join(str(value) for value in group["bbox"]),
                    "pin_candidate_count": group.get("pin_candidate_count", 0),
                    "pins": pins,
                    "signal_label_candidate_count": group.get("signal_label_candidate_count", 0),
                    "signal_labels": labels,
                    "bus_tap_count": group.get("bus_tap_count", 0),
                    "bus_tap_labeled_count": group.get("bus_tap_labeled_count", 0),
                    "bus_tap_signal_labels": csv_cell(group.get("bus_tap_signal_labels", [])),
                    "bus_tap_status_counts": csv_cell(group.get("bus_tap_status_counts", {})),
                    "static_connector_mate_count": group.get("static_connector_mate_count", 0),
                    "static_connector_mates": csv_cell(group.get("static_connector_mates", [])),
                    "logical_group_count": group.get("logical_group_count", 1),
                    "logical_pin_count": group.get(
                        "logical_pin_count", group.get("pin_candidate_count", 0)
                    ),
                    "logical_pins": csv_cell(group.get("logical_pins", [])),
                    "logical_labels": csv_cell(group.get("logical_labels", [])),
                    "review_flags": ",".join(group.get("review_flags", [])),
                }
            )


def write_logical_net_csv(path: Path, logical_nets: list[dict[str, object]]) -> None:
    columns = [
        "logical_net_id",
        "group_count",
        "group_ids",
        "pin_count",
        "pins",
        "label_count",
        "labels",
        "segment_count",
        "total_length",
        "bbox",
        "bus_tap_count",
        "bus_tap_labeled_count",
        "static_mate_count",
        "static_mates",
        "review_flags",
    ]
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        for net in logical_nets:
            writer.writerow(
                {
                    "logical_net_id": net.get("logical_net_id", ""),
                    "group_count": net.get("group_count", 0),
                    "group_ids": csv_cell(net.get("group_ids", [])),
                    "pin_count": net.get("pin_count", 0),
                    "pins": csv_cell(net.get("pins", [])),
                    "label_count": net.get("label_count", 0),
                    "labels": csv_cell(net.get("labels", [])),
                    "segment_count": net.get("segment_count", 0),
                    "total_length": net.get("total_length", 0),
                    "bbox": csv_cell(net.get("bbox", [])),
                    "bus_tap_count": net.get("bus_tap_count", 0),
                    "bus_tap_labeled_count": net.get("bus_tap_labeled_count", 0),
                    "static_mate_count": net.get("static_mate_count", 0),
                    "static_mates": csv_cell(net.get("static_mates", [])),
                    "review_flags": csv_cell(net.get("review_flags", [])),
                }
            )


def csv_cell(value: object) -> object:
    if isinstance(value, (dict, list, tuple)):
        return json.dumps(value, ensure_ascii=False, sort_keys=True)
    return value


def write_row_csv(path: Path, rows: list[dict[str, object]], columns: list[str]) -> None:
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        for row in rows:
            writer.writerow({column: csv_cell(row.get(column, "")) for column in columns})


def group_sort_key(group: dict[str, object]) -> tuple[int, int, float, str]:
    kind_rank = 1 if group["kind"] == "bus_graphic" else 0
    pin_rank = -int(group.get("pin_candidate_count", 0))
    return (kind_rank, pin_rank, -float(group["total_length"]), str(group["group_id"]))


def write_markdown(
    path: Path,
    source: Path,
    out_dir: Path,
    layer_summary: dict[str, object],
    groups: list[dict[str, object]],
    pin_candidates: list[dict[str, object]],
    pin_rows: list[dict[str, object]],
    text_rows: list[dict[str, object]],
    bus_taps: list[dict[str, object]],
    static_connector_mates: list[dict[str, object]],
    logical_nets: list[dict[str, object]],
    crossings: list[dict[str, object]],
    params: dict[str, object],
    change_report: dict[str, object] | None = None,
) -> None:
    kind_counts = Counter(str(group["kind"]) for group in groups)
    flagged_count = sum(1 for group in groups if group.get("review_flags"))
    wire_with_pins = sum(
        1
        for group in groups
        if group["kind"] == "wire" and int(group.get("pin_candidate_count", 0)) > 0
    )
    wire_with_labels = sum(
        1
        for group in groups
        if group["kind"] == "wire" and int(group.get("signal_label_candidate_count", 0)) > 0
    )
    bus_tap_status_counts = Counter(str(tap.get("bus_tap_status") or "unknown") for tap in bus_taps)
    static_mate_status_counts = Counter(
        str(mate.get("status") or "unknown") for mate in static_connector_mates
    )
    logical_single_pin_count = sum(1 for net in logical_nets if int(net.get("pin_count") or 0) <= 1)
    bus_taps_with_labels = sum(1 for tap in bus_taps if str(tap.get("inferred_signal_label") or ""))
    plausibility_status = (
        str(change_report.get("plausibility_status")) if change_report else "not_run"
    )
    plausibility_flags = change_report.get("plausibility_flags", []) if change_report else []
    lines = [
        "# Schematic Net Dry Run",
        "",
        "No database writes were made.",
        "",
        f"- source SVG: `{rel(source)}`",
        f"- output directory: `{rel(out_dir)}`",
        f"- connection paths: {sum(layer_summary.get('stroke_counts', {}).values()) if isinstance(layer_summary.get('stroke_counts'), dict) else '-'}",
        f"- extracted line segments: {layer_summary.get('line_segment_count')}",
        f"- filled marker candidates: {layer_summary.get('marker_count')}",
        f"- wire groups: {kind_counts.get('wire', 0)}",
        f"- bus graphic groups: {kind_counts.get('bus_graphic', 0)}",
        f"- component pin candidates from SVG text: {len(pin_candidates)}",
        f"- pin-to-group candidates within threshold: {len(pin_rows)}",
        f"- text-to-group candidates within threshold: {len(text_rows)}",
        f"- wire groups with at least one pin candidate: {wire_with_pins}",
        f"- wire groups with at least one external signal/power label: {wire_with_labels}",
        f"- wire-to-bus tap candidates reported, not merged: {len(bus_taps)}",
        f"- bus-tap candidates with inferred labels: {bus_taps_with_labels}",
        f"- static pin mates: {len(static_connector_mates)}",
        f"- logical nets after static mate merge: {len(logical_nets)}",
        f"- logical nets with <=1 pin: {logical_single_pin_count}",
        f"- previous-run plausibility check: `{plausibility_status}`",
        f"- interior crossing candidates reported, not merged: {len(crossings)}",
        f"- groups with review flags: {flagged_count}",
        "",
        "## Conservative Rules",
        "",
        "- Blue/thick bus geometry is a bus graphic cluster, not an electrical net.",
        "- Blue/thick bus graphics are not merged across interior crossings by geometry alone; signal-specific bus spans are duplicated in the review UI.",
        "- Tiny endpoint gaps at 45-degree bus chamfers are bridged as bus graphics, while same-direction dashed spans stay separate.",
        "- A green wire endpoint touching a blue bus is recorded as a bus-tap candidate.",
        "- Labeled bus taps inherit nearby wire labels; U49/U50/U57/U58 data-bus taps may be annotated from read-only Workbench pin truth.",
        "- Interior crossings are not merged unless a filled junction marker associates segments.",
        "- Pin candidates come from vector geometry, visible pin text for current static/reproduced symbols, and DB pin catalogs.",
        "- J6/H3, J4/H2, and J3/H1 are exported as static same-pin connector mates.",
        "- U28.12 and U44.2 are exported as a static board-jumper pin mate from the dotted schematic line.",
        "",
        "## Parameters",
        "",
        "| Parameter | Value |",
        "|---|---:|",
    ]
    for key, value in params.items():
        lines.append(f"| `{key}` | {value} |")

    lines.extend(
        [
            "",
            "## Files",
            "",
            "| File | Purpose |",
            "|---|---|",
            f"| `{rel(out_dir / 'review.md')}` | this summary |",
            f"| `{rel(out_dir / 'layer_analysis.json')}` | layer/path/stroke counts |",
            f"| `{rel(out_dir / 'net_candidates.json')}` | full dry-run payload |",
            f"| `{rel(out_dir / 'net_candidates.csv')}` | group summary table |",
            f"| `{rel(out_dir / 'logical_nets.csv')}` | logical nets after static connector/jumper mate merge |",
            f"| `{rel(out_dir / 'pin_net_candidates.csv')}` | pin-to-group nearest candidates |",
            f"| `{rel(out_dir / 'text_net_candidates.csv')}` | text-to-group nearest candidates |",
            f"| `{rel(out_dir / 'bus_tap_candidates.csv')}` | wire-to-bus touches |",
            f"| `{rel(out_dir / 'static_connector_mates.csv')}` | static connector and jumper pin mate rules |",
            f"| `{rel(out_dir / 'change_report.md')}` | previous-vs-current plausibility/change report |",
            f"| `{rel(out_dir / 'change_report.json')}` | machine-readable previous-vs-current report |",
            f"| `{rel(out_dir / 'schematic_net_overlay.svg')}` | visual review overlay |",
            f"| `{rel(out_dir / 'review.html')}` | browser-friendly entry point |",
            "",
            "## Previous-Run Plausibility",
            "",
            f"- status: `{plausibility_status}`",
            f"- flags: {', '.join(f'`{flag}`' for flag in plausibility_flags) or '-'}",
            "",
            "## Bus Tap Status",
            "",
            "| Status | Count |",
            "|---|---:|",
        ]
    )
    for status, count in sorted(bus_tap_status_counts.items()):
        lines.append(f"| `{status}` | {count} |")

    lines.extend(
        [
            "",
            "## Static Pin Mates",
            "",
            "| Pair | Pin | From Group | To Group | Status | Group Status |",
            "|---|---:|---|---|---|---|",
        ]
    )
    for mate in static_connector_mates[:120]:
        pair = f"{mate.get('from_refdes', '')}-{mate.get('to_refdes', '')}"
        lines.append(
            f"| `{pair}` | `{mate.get('pin_number', '')}` | "
            f"`{mate.get('from_group_id', '') or '-'}` | `{mate.get('to_group_id', '') or '-'}` | "
            f"`{mate.get('status', '')}` | `{mate.get('group_status', '') or '-'}` |"
        )
    if len(static_connector_mates) > 120:
        lines.append(
            f"| ... | ... | ... | ... | ... | {len(static_connector_mates) - 120} more in CSV/JSON |"
        )
    if not static_connector_mates:
        lines.append("| - | - | - | - | - | - |")
    lines.extend(["", "### Static Connector Mate Status", "", "| Status | Count |", "|---|---:|"])
    for status, count in sorted(static_mate_status_counts.items()):
        lines.append(f"| `{status}` | {count} |")
    if not static_mate_status_counts:
        lines.append("| - | 0 |")

    lines.extend(
        [
            "",
            "## Bus Tap Label Candidates",
            "",
            "| Bus | Wire | Signal | Source | Status | Pins/Exception | XY |",
            "|---|---|---|---|---|---|---|",
        ]
    )
    interesting_taps = sorted(
        bus_taps,
        key=lambda tap: (
            0 if str(tap.get("inferred_signal_label") or "") else 1,
            str(tap.get("bus_group_id") or ""),
            str(tap.get("wire_group_id") or ""),
        ),
    )
    for tap in interesting_taps[:180]:
        signal = str(tap.get("inferred_signal_label") or "")
        if not signal:
            signal_labels = tap.get("wire_signal_label_candidates") or []
            if isinstance(signal_labels, list):
                signal = ", ".join(str(label) for label in signal_labels[:4])
        xy = "-"
        if str(tap.get("x") or "") and str(tap.get("y") or ""):
            xy = f"{tap.get('x')},{tap.get('y')}"
        lines.append(
            f"| `{tap.get('bus_group_id', '')}` | `{tap.get('wire_group_id', '')}` | `{signal or '-'}` | "
            f"`{tap.get('inference_source', '') or '-'}` | `{tap.get('bus_tap_status', '')}` | "
            f"`-` | `{xy}` |"
        )
    if len(interesting_taps) > 180:
        lines.append(
            f"| ... | ... | ... | ... | ... | {len(interesting_taps) - 180} more in CSV/JSON | ... |"
        )

    lines.extend(
        [
            "",
            "## High-Signal Wire Groups",
            "",
            "| Group | Segs | Pins | Labels | Flags | BBox |",
            "|---|---:|---|---|---|---|",
        ]
    )
    interesting = [
        group
        for group in sorted(groups, key=group_sort_key)
        if group["kind"] == "wire"
        and (
            int(group.get("pin_candidate_count", 0)) > 0
            or int(group.get("signal_label_candidate_count", 0)) > 0
        )
    ]
    for group in interesting[:160]:
        pins_text = (
            ", ".join(
                f"`{pin['refdes']}.{pin['pin_number']}`"
                for pin in group.get("pin_candidates", [])[:8]
            )
            or "-"
        )
        labels_text = (
            ", ".join(
                f"`{label['text']}`" for label in group.get("signal_label_candidates", [])[:8]
            )
            or "-"
        )
        flags = ", ".join(f"`{flag}`" for flag in group.get("review_flags", [])) or "-"
        bbox = ",".join(str(value) for value in group["bbox"])
        lines.append(
            f"| `{group['group_id']}` | {group['segment_count']} | {pins_text} | "
            f"{labels_text} | {flags} | `{bbox}` |"
        )
    if len(interesting) > 160:
        lines.append(f"| ... | ... | ... | {len(interesting) - 160} more in CSV/JSON | ... | ... |")

    lines.extend(
        [
            "",
            "## Bus Graphic Groups",
            "",
            "| Group | Segs | Labels | Flags | BBox |",
            "|---|---:|---|---|---|",
        ]
    )
    for group in [g for g in sorted(groups, key=group_sort_key) if g["kind"] == "bus_graphic"][:80]:
        labels_text = (
            ", ".join(
                f"`{label['text']}`" for label in group.get("signal_label_candidates", [])[:8]
            )
            or "-"
        )
        flags = ", ".join(f"`{flag}`" for flag in group.get("review_flags", [])) or "-"
        bbox = ",".join(str(value) for value in group["bbox"])
        lines.append(
            f"| `{group['group_id']}` | {group['segment_count']} | {labels_text} | {flags} | `{bbox}` |"
        )

    lines.extend(
        [
            "",
            "## Review Caveats",
            "",
            "- This is geometry evidence. It may be promoted mechanically only after the verifier reports zero hard errors and zero review findings.",
            "- SVG text extraction keeps some vertical labels as one-character fragments.",
            "- Component pin candidates are tied to visible pin-number text, so hidden power pins and passives may be underrepresented.",
            "",
        ]
    )
    path.write_text("\n".join(lines), encoding="utf-8")


def palette_color(index: int) -> str:
    palette = [
        "#d12f2f",
        "#0f7a4d",
        "#7a5c00",
        "#5c3d8e",
        "#0f6f8f",
        "#b34700",
        "#40691b",
        "#8a2c64",
        "#2f5fb3",
        "#6f5f00",
    ]
    return palette[index % len(palette)]


def svg_escape(value: object) -> str:
    return html.escape(str(value), quote=True)


def write_overlay_svg(
    source: Path,
    path: Path,
    groups: list[dict[str, object]],
    segments: list[Segment],
    segment_to_group: dict[int, str],
    pin_rows: list[dict[str, object]],
    text_rows: list[dict[str, object]],
) -> None:
    source_text = source.read_text(encoding="utf-8", errors="replace")
    source_text = re.sub(
        r"\n<g id=\"twgs-net-dry-run-overlay\".*?</g>\n",
        "\n",
        source_text,
        flags=re.DOTALL,
    )
    group_index = {str(group["group_id"]): index for index, group in enumerate(groups)}
    group_kind = {str(group["group_id"]): str(group["kind"]) for group in groups}
    nodes: list[str] = [
        '<g id="twgs-net-dry-run-overlay" data-source="tools/dry_run_extract_schematic_nets.py">',
        '<rect x="8" y="8" width="330" height="46" fill="white" opacity="0.86" stroke="#333" stroke-width="0.8"/>',
        '<text x="16" y="26" font-size="12" font-family="Arial, sans-serif" fill="#202020">Schematic net dry run overlay</text>',
        '<text x="16" y="43" font-size="8" font-family="Arial, sans-serif" fill="#333">Colored green-wire groups; blue dashed = bus graphics; red circles = pin candidates.</text>',
    ]
    for segment in segments:
        group_id = segment_to_group.get(segment.segment_id, "")
        if not group_id:
            continue
        if group_kind.get(group_id) == "bus_graphic":
            color = "#265fc6"
            opacity = "0.42"
            dash = ' stroke-dasharray="5 4"'
            width = "1.4"
        else:
            color = palette_color(group_index.get(group_id, 0))
            opacity = "0.55"
            dash = ""
            width = "1.2"
        nodes.append(
            f'<line class="twgs-net-segment" data-net-group="{svg_escape(group_id)}" '
            f'data-segment-id="{segment.segment_id}" x1="{segment.x1:.3f}" y1="{segment.y1:.3f}" '
            f'x2="{segment.x2:.3f}" y2="{segment.y2:.3f}" stroke="{color}" stroke-width="{width}" '
            f'opacity="{opacity}" vector-effect="non-scaling-stroke"{dash}/>'
        )

    for row in pin_rows:
        color = "#cf2d25" if row.get("group_kind") == "wire" else "#265fc6"
        x = float(row["x"])
        y = float(row["y"])
        label = f"{row['refdes']}.{row['pin_number']}"
        nodes.append(
            f'<g class="twgs-net-pin-candidate" data-net-group="{svg_escape(row["group_id"])}" '
            f'data-refdes="{svg_escape(row["refdes"])}" data-pin="{svg_escape(row["pin_number"])}">'
            f'<circle cx="{x:.3f}" cy="{y:.3f}" r="3.2" fill="white" stroke="{color}" stroke-width="1.2" '
            f'vector-effect="non-scaling-stroke"/>'
            f'<text x="{x + 3.8:.3f}" y="{y - 3.8:.3f}" font-size="6" font-family="Arial, sans-serif" '
            f'fill="{color}">{svg_escape(label)}</text></g>'
        )

    external_labels = [
        row
        for row in text_rows
        if row.get("role") in {"signal_label", "power_label"}
        and not row.get("inside_component_occurrence")
    ]
    for row in sorted(external_labels, key=lambda item: float(item.get("distance", 999)))[:1500]:
        x = float(row["x"])
        y = float(row["y"])
        group_id = str(row["group_id"])
        color = "#111111" if row.get("group_kind") == "wire" else "#265fc6"
        nodes.append(
            f'<g class="twgs-net-text-candidate" data-net-group="{svg_escape(group_id)}" '
            f'data-role="{svg_escape(row["role"])}">'
            f'<circle cx="{x:.3f}" cy="{y:.3f}" r="2.0" fill="{color}" opacity="0.75"/>'
            f'<text x="{x + 3.0:.3f}" y="{y + 2.0:.3f}" font-size="5.5" font-family="Arial, sans-serif" '
            f'fill="{color}">{svg_escape(row["text"])}</text></g>'
        )
    nodes.append("</g>")
    overlay = "\n" + "\n".join(nodes) + "\n"
    if "</svg>" not in source_text:
        raise ValueError("source SVG has no closing </svg>")
    path.write_text(source_text.replace("</svg>", overlay + "</svg>"), encoding="utf-8")


def write_review_html(path: Path, out_dir: Path) -> None:
    html_text = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>TWGS schematic net dry run</title>
  <style>
    body { margin: 0; font-family: system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; background: #f6f5ef; color: #1f1f1b; }
    header { position: sticky; top: 0; z-index: 10; display: flex; gap: 14px; align-items: center; padding: 10px 14px; background: rgba(255,255,255,0.94); border-bottom: 1px solid #d6d2c4; }
    header strong { font-size: 14px; }
    header a { color: #174f83; font-size: 13px; }
    main { padding: 12px; }
    object { display: block; width: max-content; min-width: 100%; height: 90vh; background: white; border: 1px solid #d6d2c4; }
  </style>
</head>
<body>
  <header>
    <strong>TWGS schematic net dry run</strong>
    <a href="review.md">summary</a>
    <a href="net_candidates.csv">net CSV</a>
    <a href="logical_nets.csv">logical net CSV</a>
    <a href="pin_net_candidates.csv">pin CSV</a>
    <a href="text_net_candidates.csv">text CSV</a>
    <a href="bus_tap_candidates.csv">bus taps</a>
    <a href="static_connector_mates.csv">static pin mates</a>
    <a href="change_report.md">changes</a>
    <a href="net_candidates.json">full JSON</a>
  </header>
  <main>
    <object data="schematic_net_overlay.svg" type="image/svg+xml"></object>
  </main>
</body>
</html>
"""
    path.write_text(html_text, encoding="utf-8")


def write_outputs(
    out_dir: Path,
    source: Path,
    layer_summary: dict[str, object],
    groups: list[dict[str, object]],
    segments: list[Segment],
    markers: list[Marker],
    marker_associations: list[dict[str, object]],
    components: list[dict[str, object]],
    texts: list[dict[str, object]],
    pins: list[dict[str, object]],
    pin_rows: list[dict[str, object]],
    text_rows: list[dict[str, object]],
    bus_taps: list[dict[str, object]],
    static_connector_mates: list[dict[str, object]],
    logical_nets: list[dict[str, object]],
    crossings: list[dict[str, object]],
    segment_to_group: dict[int, str],
    schematic_symbols: list[dict[str, object]],
    vector_symbol_boxes: list[dict[str, object]],
    params: dict[str, object],
) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    layer_payload = {
        "source": rel(source),
        "parameters": params,
        "connection_layer": layer_summary,
        "component_occurrence_count": len(components),
        "text_node_count": len(texts),
        "text_role_counts": dict(Counter(str(text.get("role")) for text in texts)),
        "pin_candidate_count": len(pins),
        "logical_net_count": len(logical_nets),
        "logical_net_multi_group_count": sum(
            1 for net in logical_nets if int(net.get("group_count") or 0) > 1
        ),
        "schematic_symbol_count": len(schematic_symbols),
        "vector_symbol_box_count": len(vector_symbol_boxes),
        "vector_symbol_pin_zone_count": sum(
            len(box.get("pin_zones", [])) for box in vector_symbol_boxes
        ),
        "trace_cut_symbol_count": sum(
            1 for symbol in schematic_symbols if symbol.get("symbol_type") == "trace_cut"
        ),
        "capacitor_symbol_count": sum(
            1 for symbol in schematic_symbols if symbol.get("symbol_type") == "capacitor"
        ),
        "trace_cut_closed_count": sum(
            1
            for symbol in schematic_symbols
            if symbol.get("symbol_type") == "trace_cut" and symbol.get("state") == "closed"
        ),
        "cache_board_capacitor_symbol_count": sum(
            1
            for symbol in schematic_symbols
            if symbol.get("detection_source") == "cache_board_vector_symbol"
            and symbol.get("symbol_type") == "capacitor"
        ),
        "cache_board_trace_cut_symbol_count": sum(
            1
            for symbol in schematic_symbols
            if symbol.get("detection_source") == "cache_board_vector_symbol"
            and symbol.get("symbol_type") == "trace_cut"
        ),
        "cache_board_trace_cut_closed_count": sum(
            1
            for symbol in schematic_symbols
            if symbol.get("detection_source") == "cache_board_vector_symbol"
            and symbol.get("symbol_type") == "trace_cut"
            and symbol.get("state") == "closed"
        ),
        "cache_board_trace_cut_open_count": sum(
            1
            for symbol in schematic_symbols
            if symbol.get("detection_source") == "cache_board_vector_symbol"
            and symbol.get("symbol_type") == "trace_cut"
            and symbol.get("state") == "open"
        ),
    }
    write_json(out_dir / "layer_analysis.json", layer_payload)
    full_payload = {
        "source": rel(source),
        "parameters": params,
        "summary": layer_payload,
        "groups": groups,
        "segments": segments_json(segments),
        "markers": markers_json(markers),
        "marker_associations": marker_associations,
        "components": [
            {**component, "bbox": [round(value, 3) for value in component["bbox"]]}  # type: ignore[index]
            for component in components
        ],
        "schematic_symbols": schematic_symbols,
        "vector_symbol_boxes": vector_symbol_boxes,
        "pin_candidates": pins,
        "pin_net_candidates": pin_rows,
        "text_net_candidates": text_rows,
        "bus_tap_candidates": bus_taps,
        "static_connector_mates": static_connector_mates,
        "logical_nets": logical_nets,
        "crossing_candidates": crossings,
    }
    previous_payload = read_json_if_exists(out_dir / "net_candidates.json")
    change_report = build_change_report(previous_payload, full_payload)
    write_json(out_dir / "change_report.json", change_report)
    write_change_report_markdown(out_dir / "change_report.md", change_report)
    write_json(out_dir / "net_candidates.json", full_payload)
    write_group_csv(out_dir / "net_candidates.csv", groups)
    write_logical_net_csv(out_dir / "logical_nets.csv", logical_nets)
    write_row_csv(
        out_dir / "pin_net_candidates.csv",
        pin_rows,
        [
            "group_id",
            "group_kind",
            "refdes",
            "unit",
            "symbol_label",
            "pin_number",
            "x",
            "y",
            "distance",
            "segment_id",
            "nearest_x",
            "nearest_y",
            "source",
        ],
    )
    write_row_csv(
        out_dir / "text_net_candidates.csv",
        text_rows,
        [
            "group_id",
            "group_kind",
            "text",
            "role",
            "x",
            "y",
            "distance",
            "inside_component_occurrence",
            "segment_id",
            "nearest_x",
            "nearest_y",
        ],
    )
    write_row_csv(
        out_dir / "bus_tap_candidates.csv",
        bus_taps,
        [
            "bus_group_id",
            "wire_group_id",
            "bus_segment_id",
            "wire_segment_id",
            "reason",
            "x",
            "y",
            "bus_tap_status",
            "inferred_signal_label",
            "inference_source",
            "bus_row_label_source",
            "wire_signal_label_candidates",
            "wire_group_bus_text_signal_labels",
            "wire_group_local_signal_text_labels",
            "wire_group_local_unit_text_labels",
            "near_tap_label_candidates",
        ],
    )
    write_row_csv(
        out_dir / "static_connector_mates.csv",
        static_connector_mates,
        [
            "source",
            "from_refdes",
            "to_refdes",
            "pin_number",
            "from_pin",
            "to_pin",
            "from_group_id",
            "to_group_id",
            "from_group_kind",
            "to_group_kind",
            "status",
            "group_status",
            "from_x",
            "from_y",
            "from_coordinate_source",
            "from_distance",
            "from_segment_id",
            "to_x",
            "to_y",
            "to_coordinate_source",
            "to_distance",
            "to_segment_id",
            "note",
        ],
    )
    write_row_csv(
        out_dir / "junction_marker_candidates.csv",
        marker_associations,
        [
            "marker_id",
            "path_index",
            "x",
            "y",
            "radius",
            "associated_count",
            "associated_segment_ids",
        ],
    )
    write_markdown(
        out_dir / "review.md",
        source,
        out_dir,
        layer_summary,
        groups,
        pins,
        pin_rows,
        text_rows,
        bus_taps,
        static_connector_mates,
        logical_nets,
        crossings,
        params,
        change_report,
    )
    write_overlay_svg(
        source,
        out_dir / "schematic_net_overlay.svg",
        groups,
        segments,
        segment_to_group,
        pin_rows,
        text_rows,
    )
    write_review_html(out_dir / "review.html", out_dir)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=DEFAULT_INPUT)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    parser.add_argument(
        "--db-path",
        type=Path,
        default=DEFAULT_DB,
        help="Read-only Workbench DB for component pinout/specification data.",
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=DEFAULT_EXTRACTION_CONFIG,
        help="Editable extraction hints for non-geometric/static schematic relationships.",
    )
    parser.add_argument(
        "--skip-db-truth",
        action="store_true",
        help="Do not read Workbench DB data, including pinout/specification data.",
    )
    parser.add_argument("--connect-tolerance", type=float, default=1.2)
    parser.add_argument("--bus-corner-tolerance", type=float, default=DEFAULT_BUS_CORNER_TOLERANCE)
    parser.add_argument("--pin-distance", type=float, default=8.0)
    parser.add_argument("--label-distance", type=float, default=14.0)
    parser.add_argument(
        "--timings",
        action="store_true",
        help="Print coarse phase timings for extraction optimization.",
    )
    args = parser.parse_args()

    timings: list[tuple[str, float]] = []
    overall_start = time.perf_counter()
    last_timing = overall_start

    def mark_timing(label: str) -> None:
        nonlocal last_timing
        if not args.timings:
            return
        now = time.perf_counter()
        timings.append((label, now - last_timing))
        last_timing = now

    source = prepare_extraction_input(args.input, args.db_path)
    extraction_config = load_extraction_config(args.config)
    out_dir = args.out_dir.resolve()
    tree = ET.parse(str(source))
    root = tree.getroot()
    mark_timing("parse_svg")

    segments, markers, layer_summary = extract_connection_geometry(root)
    mark_timing("extract_connection_geometry")
    texts = parse_text_nodes(root)
    mark_timing("parse_text_nodes")
    components = parse_components(root)
    mark_timing("parse_components")
    expected_ic_catalog = (
        {} if args.skip_db_truth else load_expected_ic_pin_catalog(args.db_path.resolve())
    )
    expected_connector_catalog = (
        {} if args.skip_db_truth else load_connector_pin_catalog(args.db_path.resolve())
    )
    mark_timing("load_db_catalogs")
    red_symbol_segments = extract_red_symbol_segments(root)
    red_symbol_clusters = cluster_symbol_segments_spatial(red_symbol_segments)
    mark_timing("red_symbol_clusters")
    vector_symbol_boxes = vector_symbol_box_records(root, symbol_clusters=red_symbol_clusters)
    mark_timing("vector_symbol_box_records")
    components = add_reproduced_ic_components(
        root, texts, components, expected_ic_catalog, vector_symbol_boxes
    )
    mark_timing("add_reproduced_ic_components")
    trace_cut_bridge_records = trace_cut_connector_bridge_records(
        root,
        segments,
        texts,
        tolerance=args.connect_tolerance,
        components=components,
    )
    trace_cut_bridges = [
        set(int(index) for index in record.get("segment_indices", []))  # type: ignore[arg-type]
        for record in trace_cut_bridge_records
    ]
    cache_card_bridges = cache_card_trace_cut_bridges(root, segments)
    trace_cut_bridges = [*trace_cut_bridges, *cache_card_bridges]
    mark_timing("trace_cut_bridges")
    dsu, marker_associations, bus_taps, crossings = cluster_segments(
        segments,
        markers,
        tolerance=args.connect_tolerance,
        bus_corner_tolerance=args.bus_corner_tolerance,
        trace_cut_bridges=trace_cut_bridges,
    )
    mark_timing("cluster_segments")
    groups, segment_to_group, _root_to_group = make_group_records(
        segments, markers, dsu, marker_associations
    )
    mark_timing("make_group_records")
    enrich_text_roles(texts, components)
    mark_timing("enrich_text_roles")
    pin_candidates = build_pin_candidates(
        texts,
        components,
        segments,
        root=root,
        expected_ic_catalog=expected_ic_catalog,
        expected_connector_catalog=expected_connector_catalog,
        static_connector_refdes=extraction_config["connector_refdes"],  # type: ignore[arg-type]
        red_segments=red_symbol_segments,
        red_clusters=red_symbol_clusters,
    )
    append_trace_cut_pin_candidates(pin_candidates, components, segments, trace_cut_bridge_records)
    mark_timing("build_pin_candidates")
    pin_rows, text_rows = correlate_points(
        groups,
        segments,
        segment_to_group,
        pin_candidates,
        texts,
        pin_distance=args.pin_distance,
        label_distance=args.label_distance,
    )
    mark_timing("correlate_points")
    mark_r5_symbol_body_groups(groups)
    mark_explicit_scissors_trace_cut_groups(groups, segments, segment_to_group, texts)
    apply_power_symbol_labels_from_geometry(root, texts, segments, segment_to_group, groups)
    mark_timing("postprocess_group_labels")
    static_connector_mates = [
        *build_static_connector_mates(
            components,
            pin_rows,
            pin_candidates,
            connector_pairs=extraction_config["connector_mates"],  # type: ignore[arg-type]
        ),
        *build_static_explicit_pin_mates(
            components,
            pin_rows,
            pin_candidates,
            explicit_mates=extraction_config["explicit_pin_mates"],  # type: ignore[arg-type]
        ),
    ]
    attach_static_connector_mates_to_groups(groups, static_connector_mates)
    apply_bus_tap_group_ids(bus_taps, segment_to_group)
    mark_timing("static_mates_and_bus_group_ids")
    augment_bus_tap_candidates(bus_taps, groups, texts, expected_ic_catalog=expected_ic_catalog)
    group_by_id = {str(group["group_id"]): group for group in groups}
    apply_static_ic_pin_net_labels(
        bus_taps,
        group_by_id,
        direct_labels=extraction_config["static_ic_pin_net_labels"],  # type: ignore[arg-type]
        rules=extraction_config["static_equivalent_ic_pin_nets"],  # type: ignore[arg-type]
    )
    attach_bus_tap_summaries_to_groups(bus_taps, groups)
    mark_timing("augment_bus_taps")
    logical_nets = build_logical_net_records(groups, static_connector_mates, bus_taps)
    mark_timing("build_logical_net_records")
    schematic_symbols = [
        *build_schematic_symbols(components, texts, segments, segment_to_group, trace_cut_bridges),
        *cache_card_schematic_symbol_records(root, segments, segment_to_group),
    ]
    mark_timing("build_schematic_symbols")

    params = {
        "connect_tolerance": args.connect_tolerance,
        "bus_corner_tolerance": args.bus_corner_tolerance,
        "pin_distance": args.pin_distance,
        "label_distance": args.label_distance,
        "extraction_config": str(extraction_config["path"]),
        "bus_merge_policy": "bus_graphics_endpoint_overlap_or_chamfer_gap",
        "static_connector_mate_pairs": [
            f"{left}-{right}"
            for left, right in extraction_config["connector_mates"]  # type: ignore[union-attr]
        ],
        "static_explicit_pin_mates": [
            f"{mate['from_refdes']}.{mate['from_pin_number']}-{mate['to_refdes']}.{mate['to_pin_number']}"
            for mate in extraction_config["explicit_pin_mates"]  # type: ignore[union-attr]
        ],
        "static_equivalent_ic_pin_nets": [
            (
                f"{rule['refdes']}={rule['reference_refdes']}"
                f" except {','.join(sorted(rule['excluded_pins'], key=pin_number_sort_key))}"
            )
            for rule in extraction_config["static_equivalent_ic_pin_nets"]  # type: ignore[union-attr]
        ],
        "db_pinout_catalog_read": not args.skip_db_truth,
        "db_connector_catalog_refdes": sorted(expected_connector_catalog),
        "db_net_truth_read": False,
        "reproduced_ic_geometry_components": sum(
            1
            for component in components
            if component.get("component_source") == "reproduced_svg_ic_geometry"
        ),
        "reproduced_unit_geometry_components": sum(
            1
            for component in components
            if component.get("component_source") == "reproduced_svg_unit_geometry"
        ),
        "vector_symbol_box_source": "red_component_geometry_spatial_clusters",
    }
    write_outputs(
        out_dir,
        source,
        layer_summary,
        groups,
        segments,
        markers,
        marker_associations,
        components,
        texts,
        pin_candidates,
        pin_rows,
        text_rows,
        bus_taps,
        static_connector_mates,
        logical_nets,
        crossings,
        segment_to_group,
        schematic_symbols,
        vector_symbol_boxes,
        params,
    )
    mark_timing("write_outputs")

    kind_counts = Counter(str(group["kind"]) for group in groups)
    print(f"wrote {out_dir}")
    print(f"segments={len(segments)} markers={len(markers)}")
    print(f"groups={dict(kind_counts)} pin_candidates={len(pin_candidates)}")
    print(f"pin_net_candidates={len(pin_rows)} text_net_candidates={len(text_rows)}")
    print(f"bus_taps={len(bus_taps)} crossings_reported={len(crossings)}")
    print(f"static_connector_mates={len(static_connector_mates)}")
    print(f"logical_nets={len(logical_nets)}")
    print(
        "schematic_symbols="
        f"{len(schematic_symbols)} trace_cuts={sum(1 for symbol in schematic_symbols if symbol.get('symbol_type') == 'trace_cut')}"
        f" capacitors={sum(1 for symbol in schematic_symbols if symbol.get('symbol_type') == 'capacitor')}"
    )
    status_counts = Counter(str(tap.get("bus_tap_status") or "unknown") for tap in bus_taps)
    print(f"bus_tap_status_counts={dict(sorted(status_counts.items()))}")
    if args.timings:
        total = time.perf_counter() - overall_start
        print("phase_timings_seconds:")
        for label, elapsed in timings:
            print(f"  {label}: {elapsed:.3f}")
        print(f"  total: {total:.3f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
