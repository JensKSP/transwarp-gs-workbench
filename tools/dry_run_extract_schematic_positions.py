#!/usr/bin/env python3
"""Build dry-run schematic occurrence candidates from the source PDF.

The schematic SVG stores text as glyph paths, so this tool uses Poppler's
pdf-to-XML text extraction from the original PDF. It does not write to the DB.
Review artifacts are written under .tmp for human inspection.
"""

from __future__ import annotations

import argparse
import csv
import html
import json
import math
import re
import sqlite3
import subprocess
from dataclasses import dataclass
from pathlib import Path
from xml.etree import ElementTree as ET


REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DB = REPO_ROOT / "webapp" / "data" / "TWGS_Workbench.sqlite"
DEFAULT_SVG = REPO_ROOT / "third-party/reactivemicro/schematic/TWGS_schematic.ssot.svg"
DEFAULT_OUT = REPO_ROOT / ".tmp" / "schematic-position-dry-run"

LABEL_RE = re.compile(r"^[A-Z][A-Z0-9_]*$")
UNIT_SUFFIX_RE = re.compile(r"^[A-Z]$")
PIN_NUMBER_RE = re.compile(r"^\d{1,3}$")
POWER_PIN_LABELS = {"GND", "VCC", "VDD", "VSS", "VEE"}
DEFAULT_PIN_SCOPE = "U1-U5,U25,U26"
PASSIVE_CATEGORIES = {"resistor", "diode", "transistor"}


@dataclass(frozen=True)
class TextBox:
    text: str
    left: float
    top: float
    width: float
    height: float
    font: str
    synthetic: bool = False

    @property
    def center_x(self) -> float:
        return self.left + self.width / 2

    @property
    def center_y(self) -> float:
        return self.top + self.height / 2


@dataclass(frozen=True)
class Pin:
    pin_number: str
    pin_label: str


@dataclass(frozen=True)
class Component:
    component_id: int
    refdes: str
    category: str
    family_or_type: str
    value_text: str
    description: str
    pins: tuple[Pin, ...]

    @property
    def pin_numbers(self) -> tuple[str, ...]:
        return tuple(pin.pin_number for pin in self.pins)

    @property
    def pins_by_number(self) -> dict[str, Pin]:
        return {pin.pin_number: pin for pin in self.pins}


def run_text_xml(pdf_path: Path) -> str:
    return subprocess.check_output(
        ["pdftohtml", "-xml", "-i", "-stdout", str(pdf_path)],
        text=True,
        stderr=subprocess.DEVNULL,
    )


def parse_pdf_text(xml_text: str) -> tuple[float, float, list[TextBox]]:
    root = ET.fromstring(xml_text)
    page = root.find("page")
    if page is None:
        raise ValueError("no page found in pdftohtml XML output")
    page_width = float(page.attrib["width"])
    page_height = float(page.attrib["height"])
    boxes: list[TextBox] = []
    for node in page.findall("text"):
        value = "".join(node.itertext()).strip()
        if not value:
            continue
        boxes.append(
            TextBox(
                text=value,
                left=float(node.attrib.get("left", 0)),
                top=float(node.attrib.get("top", 0)),
                width=float(node.attrib.get("width", 0)),
                height=float(node.attrib.get("height", 0)),
                font=str(node.attrib.get("font", "")),
            )
        )
    return page_width, page_height, boxes


def synthesize_rotated_r5_labels(boxes: list[TextBox]) -> list[TextBox]:
    """Reconstruct vertical R5 labels split by Poppler into stacked fragments."""
    by_left: dict[int, list[TextBox]] = {}
    for box in boxes:
        if box.width != 0:
            continue
        if box.text in {"R", "5"} or box.text.startswith("-") or box.text.startswith("/"):
            by_left.setdefault(round(box.left), []).append(box)

    synthetic: list[TextBox] = []
    seen: set[tuple[int, str]] = set()
    for left, stack in by_left.items():
        texts = {box.text for box in stack}
        if "R" not in texts or "5" not in texts:
            continue
        suffixes = [text.removeprefix("-") for text in texts if text.startswith("-")]
        if not suffixes:
            continue
        has_divisor = "/9" in texts
        for suffix in suffixes:
            if not re.match(r"^[1-9C]$", suffix):
                continue
            label = f"R5-{suffix}{'/9' if has_divisor and suffix != 'C' else ''}"
            key = (left, label)
            if key in seen:
                continue
            seen.add(key)
            relevant = [
                box
                for box in stack
                if box.text in {"R", "5", f"-{suffix}"} or (has_divisor and box.text == "/9")
            ]
            top = min(box.top for box in relevant)
            bottom = max(box.top + box.height for box in relevant)
            synthetic.append(
                TextBox(
                    text=label,
                    left=min(box.left for box in relevant),
                    top=top,
                    width=max(8.0, max(box.left + box.width for box in relevant) - left),
                    height=bottom - top,
                    font="synthetic-rotated",
                    synthetic=True,
                )
            )
    return sorted(synthetic, key=lambda box: (box.left, box.top, box.text))


def parse_svg_viewbox(svg_path: Path) -> tuple[float, float]:
    head = svg_path.read_text(encoding="utf-8", errors="replace")[:500]
    match = re.search(r'viewBox="[^"]*?\s+[^"]*?\s+([0-9.]+)\s+([0-9.]+)"', head)
    if not match:
        raise ValueError("could not parse SVG viewBox")
    return float(match.group(1)), float(match.group(2))


def load_components(db_path: Path) -> list[Component]:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    components: list[Component] = []
    rows = conn.execute(
        """
        SELECT component_id, refdes, category, family_or_type, value_text, description
        FROM components
        ORDER BY length(refdes) DESC, refdes
        """
    ).fetchall()
    for row in rows:
        pins = tuple(
            Pin(str(pin_row["pin_number"]), str(pin_row["pin_label"] or ""))
            for pin_row in conn.execute(
                """
                SELECT pin_number, pin_label
                FROM component_pins
                WHERE component_id = ?
                ORDER BY
                  CASE WHEN pin_number GLOB '[0-9]*' THEN 0 ELSE 1 END,
                  CAST(pin_number AS INTEGER),
                  pin_number
                """,
                (row["component_id"],),
            ).fetchall()
        )
        components.append(
            Component(
                component_id=int(row["component_id"]),
                refdes=str(row["refdes"]),
                category=str(row["category"]),
                family_or_type=str(row["family_or_type"] or ""),
                value_text=str(row["value_text"] or ""),
                description=str(row["description"] or ""),
                pins=pins,
            )
        )
    conn.close()
    return components


def expand_ref_scope(scope: str) -> set[str]:
    refs: set[str] = set()
    for token in scope.split(","):
        token = token.strip().upper()
        if not token:
            continue
        match = re.fullmatch(r"([A-Z]+)(\d+)-([A-Z]+)?(\d+)", token)
        if match and (match.group(3) is None or match.group(1) == match.group(3)):
            prefix = match.group(1)
            start = int(match.group(2))
            end = int(match.group(4))
            step = 1 if end >= start else -1
            refs.update(f"{prefix}{number}" for number in range(start, end + step, step))
        else:
            refs.add(token)
    return refs


def normalized_pin_label(pin: Pin) -> str:
    return pin.pin_label.strip().upper().lstrip("/")


def is_power_pin(pin: Pin) -> bool:
    return normalized_pin_label(pin) in POWER_PIN_LABELS


def pin_label_tokens(pin: Pin) -> tuple[str, ...]:
    label = normalized_pin_label(pin)
    if not label or label in POWER_PIN_LABELS:
        return ()
    tokens = [label]
    stripped = re.sub(r"^\d+", "", label)
    if (
        stripped
        and stripped != label
        and (len(stripped) > 1 or any(char.isdigit() for char in stripped))
    ):
        tokens.append(stripped)
    return tuple(dict.fromkeys(tokens))


def expected_pins_for_symbol(component: Component, unit: str) -> tuple[Pin, ...]:
    """Return the DB pins expected on a functional symbol occurrence."""
    unit = unit.strip().upper()
    if UNIT_SUFFIX_RE.match(unit):
        ordinal = str(ord(unit) - ord("A") + 1)
        matched = [
            pin
            for pin in component.pins
            if not is_power_pin(pin) and normalized_pin_label(pin).startswith(ordinal)
        ]
        if matched:
            return tuple(matched)
    return tuple(pin for pin in component.pins if not is_power_pin(pin))


def is_passive_like(component: Component) -> bool:
    return component.category in PASSIVE_CATEGORIES


def infer_passive_orientation(anchor: TextBox, boxes: list[TextBox]) -> str:
    left_right = 0
    up_down = 0
    for box in nearby_texts(anchor, boxes, radius_x=85, radius_y=65):
        if box is anchor:
            continue
        dx = box.center_x - anchor.center_x
        dy = box.center_y - anchor.center_y
        if abs(dx) > abs(dy) * 1.4:
            left_right += 1
        elif abs(dy) > abs(dx) * 1.4:
            up_down += 1
    return "vertical" if up_down > left_right else "horizontal"


def synthesize_passive_pin_candidates(
    anchor: TextBox,
    component: Component,
    boxes: list[TextBox],
    scale_x: float,
    scale_y: float,
) -> list[dict[str, object]]:
    pins = list(expected_pins_for_symbol(component, ""))
    if not pins:
        return []
    x, y = svg_point(anchor, scale_x, scale_y)
    orientation = infer_passive_orientation(anchor, boxes)
    if component.category == "transistor":
        offsets = [(-18.0, 0.0), (18.0, -14.0), (18.0, 14.0)]
    elif orientation == "vertical":
        offsets = [(0.0, -18.0), (0.0, 18.0)]
    else:
        offsets = [(-22.0, 0.0), (22.0, 0.0)]
    result: list[dict[str, object]] = []
    for pin, (dx, dy) in zip(pins, offsets):
        result.append(
            {
                "pin_number": pin.pin_number,
                "pin_label": pin.pin_label,
                "x": round(x + dx, 2),
                "y": round(y + dy, 2),
                "pdf_left": anchor.left,
                "pdf_top": anchor.top,
                "score": "",
                "matched_label_token": "",
                "candidate_count": 0,
                "source": "estimated_passive_symbol",
                "orientation": orientation,
            }
        )
    return result


def pin_candidate_distance(
    anchor: TextBox, pin_box: TextBox, radius_x: float, radius_y: float
) -> float:
    dx = (pin_box.center_x - anchor.center_x) / radius_x
    dy = (pin_box.center_y - anchor.center_y) / radius_y
    return math.hypot(dx, dy)


def nearest_pin_label_token(
    pin_box: TextBox,
    boxes: list[TextBox],
    tokens: tuple[str, ...],
) -> tuple[str, float] | None:
    if not tokens:
        return None
    best: tuple[str, float] | None = None
    for box in boxes:
        normalized = re.sub(r"\s+", "", box.text.strip().upper()).lstrip("/")
        if normalized not in tokens:
            continue
        dx = abs(box.center_x - pin_box.center_x)
        dy = abs(box.center_y - pin_box.center_y)
        if dx > 36.0 or dy > 18.0:
            continue
        distance = math.hypot(dx / 36.0, dy / 18.0)
        if best is None or distance < best[1]:
            best = (normalized, distance)
    return best


def find_symbol_pin_candidates(
    anchor: TextBox,
    boxes: list[TextBox],
    expected_pins: tuple[Pin, ...],
    scale_x: float,
    scale_y: float,
) -> tuple[list[dict[str, object]], list[str]]:
    """Find exact pin-number text boxes near one schematic symbol label."""
    radius_x = 170.0
    radius_y = 135.0
    by_pin: dict[str, list[tuple[float, TextBox]]] = {}
    expected_by_number = {pin.pin_number: pin for pin in expected_pins}
    for box in boxes:
        if box.text not in expected_by_number:
            continue
        if abs(box.center_x - anchor.center_x) > radius_x:
            continue
        if abs(box.center_y - anchor.center_y) > radius_y:
            continue
        pin = expected_by_number[box.text]
        distance = pin_candidate_distance(anchor, box, radius_x, radius_y)
        label_match = nearest_pin_label_token(box, boxes, pin_label_tokens(pin))
        score = distance - (0.75 if label_match else 0.0)
        by_pin.setdefault(box.text, []).append((score, box))

    found: list[dict[str, object]] = []
    missing: list[str] = []
    for pin in expected_pins:
        matches = sorted(by_pin.get(pin.pin_number, []), key=lambda item: item[0])
        if not matches:
            missing.append(pin.pin_number)
            continue
        score, box = matches[0]
        label_match = nearest_pin_label_token(box, boxes, pin_label_tokens(pin))
        found.append(
            {
                "pin_number": pin.pin_number,
                "pin_label": pin.pin_label,
                "x": round(box.center_x * scale_x, 2),
                "y": round(box.center_y * scale_y, 2),
                "pdf_left": box.left,
                "pdf_top": box.top,
                "score": round(score, 3),
                "matched_label_token": label_match[0] if label_match else "",
                "candidate_count": len(matches),
            }
        )
    return found, missing


def detect_component_label(
    text: str, components: list[Component]
) -> tuple[Component, str, str] | None:
    normalized = re.sub(r"\s+", "", text.strip().upper())
    if not normalized or not LABEL_RE.match(normalized):
        if normalized.startswith("R5-"):
            r5 = next((component for component in components if component.refdes == "R5"), None)
            if r5 is not None:
                return r5, normalized.removeprefix("R5-"), normalized
        return None
    for component in components:
        if normalized == component.refdes:
            return component, "", normalized
        if normalized.startswith(component.refdes):
            suffix = normalized[len(component.refdes) :]
            if UNIT_SUFFIX_RE.match(suffix):
                return component, suffix, normalized
    return None


def norm_token(value: str) -> str:
    return re.sub(r"[^A-Z0-9]+", "", value.upper())


def component_identity_tokens(component: Component) -> set[str]:
    tokens = {norm_token(component.refdes)}
    for value in (component.family_or_type, component.value_text, component.description):
        for part in re.split(r"[\s,;/()_-]+", value.upper()):
            token = norm_token(part)
            if len(token) >= 3:
                tokens.add(token)
    return tokens


def is_plausible_component_occurrence(
    component: Component, anchor: TextBox, boxes: list[TextBox]
) -> bool:
    if component.category == "transistor":
        nearby_tokens = {
            norm_token(box.text)
            for box in nearby_texts(anchor, boxes, radius_x=95, radius_y=70)
            if box is not anchor
        }
        identity = component_identity_tokens(component)
        return bool((identity - {norm_token(component.refdes)}) & nearby_tokens)
    return True


def nearby_texts(
    anchor: TextBox, boxes: list[TextBox], radius_x: float, radius_y: float
) -> list[TextBox]:
    return sorted(
        (
            box
            for box in boxes
            if abs(box.center_x - anchor.center_x) <= radius_x
            and abs(box.center_y - anchor.center_y) <= radius_y
        ),
        key=lambda box: (box.top, box.left, box.text),
    )


def occurrence_nearby_texts(
    component: Component, anchor: TextBox, boxes: list[TextBox]
) -> list[TextBox]:
    radius_x = 110.0
    radius_y = 90.0
    if component.category == "connector":
        radius_x = 100.0
        lower_y = anchor.center_y - 35.0
        upper_y = anchor.center_y + max(radius_y, min(380.0, 45.0 + len(component.pins) * 8.0))
        return sorted(
            (
                box
                for box in boxes
                if abs(box.center_x - anchor.center_x) <= radius_x
                and lower_y <= box.center_y <= upper_y
            ),
            key=lambda box: (box.top, box.left, box.text),
        )
    return nearby_texts(anchor, boxes, radius_x=radius_x, radius_y=radius_y)


def connector_occurrence_bbox(
    component: Component, anchor: TextBox, near: list[TextBox]
) -> dict[str, float]:
    pin_numbers = set(component.pin_numbers)
    pin_box_options: dict[str, list[TextBox]] = {}
    for box in near:
        if box.text in pin_numbers:
            pin_box_options.setdefault(box.text, []).append(box)
    pin_boxes = [
        sorted(
            options,
            key=lambda box: (
                abs(box.center_y - anchor.center_y),
                abs(box.center_x - anchor.center_x),
            ),
        )[0]
        for _pin_number, options in sorted(
            pin_box_options.items(), key=lambda item: (int(item[0]), item[0])
        )
    ]
    if len(pin_boxes) < max(4, min(len(pin_numbers), len(pin_numbers) // 2)):
        return occurrence_bbox(anchor, near, pad_x=18, pad_y=18)
    min_pin_y = min(box.center_y for box in pin_boxes)
    max_pin_y = max(box.center_y for box in pin_boxes)
    min_pin_left = min(box.left for box in pin_boxes)
    max_pin_right = max(box.left + box.width for box in pin_boxes)
    row_labels = [
        box
        for box in near
        if box is not anchor
        and box not in pin_boxes
        and min_pin_y - 8.0 <= box.center_y <= max_pin_y + 8.0
        and min_pin_left - 12.0 <= box.left <= max_pin_right + 110.0
    ]
    return occurrence_bbox(anchor, [anchor, *pin_boxes, *row_labels], pad_x=6, pad_y=18)


def occurrence_bbox(
    anchor: TextBox, near: list[TextBox], pad_x: float, pad_y: float
) -> dict[str, float]:
    relevant = near or [anchor]
    left = min(box.left for box in relevant) - pad_x
    top = min(box.top for box in relevant) - pad_y
    right = max(box.left + box.width for box in relevant) + pad_x
    bottom = max(box.top + box.height for box in relevant) + pad_y
    return {"left": left, "top": top, "right": right, "bottom": bottom}


def svg_point(box: TextBox, scale_x: float, scale_y: float) -> tuple[float, float]:
    return box.center_x * scale_x, box.center_y * scale_y


def svg_bbox(bbox: dict[str, float], scale_x: float, scale_y: float) -> dict[str, float]:
    return {
        "x1": bbox["left"] * scale_x,
        "y1": bbox["top"] * scale_y,
        "x2": bbox["right"] * scale_x,
        "y2": bbox["bottom"] * scale_y,
    }


def build_occurrences(
    components: list[Component],
    boxes: list[TextBox],
    scale_x: float,
    scale_y: float,
) -> list[dict[str, object]]:
    occurrences: list[dict[str, object]] = []
    seen: set[tuple[str, str, float, float]] = set()
    for box in boxes:
        detected = detect_component_label(box.text, components)
        if detected is None:
            continue
        component, unit, label = detected
        if not is_plausible_component_occurrence(component, box, boxes):
            continue
        key = (component.refdes, unit, box.left, box.top)
        if key in seen:
            continue
        seen.add(key)
        near = occurrence_nearby_texts(component, box, boxes)
        pin_texts = [
            near_box.text
            for near_box in near
            if PIN_NUMBER_RE.match(near_box.text) and near_box.text in component.pin_numbers
        ]
        pin_candidates = sorted(set(pin_texts), key=lambda pin: (int(pin), pin))
        if component.category == "connector":
            bbox_pdf = connector_occurrence_bbox(component, box, near)
        else:
            bbox_pdf = occurrence_bbox(box, near, pad_x=18, pad_y=18)
        bbox_svg = svg_bbox(bbox_pdf, scale_x, scale_y)
        x, y = svg_point(box, scale_x, scale_y)
        occurrences.append(
            {
                "component_id": component.component_id,
                "refdes": component.refdes,
                "unit": unit,
                "symbol_label": label,
                "category": component.category,
                "family_or_type": component.family_or_type,
                "value_text": component.value_text,
                "x": round(x, 2),
                "y": round(y, 2),
                "bbox_x1": round(bbox_svg["x1"], 2),
                "bbox_y1": round(bbox_svg["y1"], 2),
                "bbox_x2": round(bbox_svg["x2"], 2),
                "bbox_y2": round(bbox_svg["y2"], 2),
                "pdf_left": box.left,
                "pdf_top": box.top,
                "candidate_pin_numbers": pin_candidates,
                "nearby_text": [
                    {
                        "text": near_box.text,
                        "x": round(near_box.center_x * scale_x, 2),
                        "y": round(near_box.center_y * scale_y, 2),
                    }
                    for near_box in near
                    if near_box is not box
                ],
                "confidence": "candidate",
                "notes": "Dry-run only: review symbol bbox and pin candidates before DB import.",
            }
        )
    return sorted(
        occurrences,
        key=lambda row: (str(row["refdes"]), str(row["unit"]), float(row["y"]), float(row["x"])),
    )


def write_json(path: Path, data: object) -> None:
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def write_csv(path: Path, occurrences: list[dict[str, object]]) -> None:
    columns = [
        "refdes",
        "unit",
        "symbol_label",
        "x",
        "y",
        "bbox_x1",
        "bbox_y1",
        "bbox_x2",
        "bbox_y2",
        "candidate_pin_numbers",
        "category",
        "family_or_type",
        "confidence",
    ]
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        for row in occurrences:
            out = {column: row.get(column, "") for column in columns}
            out["candidate_pin_numbers"] = ",".join(row["candidate_pin_numbers"])  # type: ignore[index]
            writer.writerow(out)


def write_markdown(
    path: Path, occurrences: list[dict[str, object]], components: list[Component]
) -> None:
    by_ref: dict[str, list[dict[str, object]]] = {}
    for row in occurrences:
        by_ref.setdefault(str(row["refdes"]), []).append(row)
    distributed = {ref: rows for ref, rows in by_ref.items() if len(rows) > 1}
    missing = sorted({component.refdes for component in components} - set(by_ref))
    lines = [
        "# Schematic Position Dry Run",
        "",
        "No database writes were made.",
        "",
        f"- component labels detected: {len(occurrences)}",
        f"- components with at least one label: {len(by_ref)}",
        f"- components with multiple schematic occurrences: {len(distributed)}",
        f"- DB components without a detected schematic label: {len(missing)}",
        "",
        "## Distributed Components",
        "",
        "| Component | Occurrences | Units / labels | Candidate pins |",
        "|---|---:|---|---|",
    ]
    for ref, rows in sorted(distributed.items(), key=lambda item: (item[0], len(item[1]))):
        labels = ", ".join(str(row["symbol_label"]) for row in rows)
        pins = "; ".join(
            f"{row['symbol_label']}={','.join(row['candidate_pin_numbers']) or '-'}" for row in rows
        )
        lines.append(f"| `{ref}` | {len(rows)} | {labels} | {pins} |")
    lines.extend(["", "## All Occurrences", ""])
    for ref, rows in sorted(by_ref.items()):
        lines.append(f"### {ref}")
        lines.append("")
        lines.append("| Label | SVG x | SVG y | BBox | Candidate pins | Nearby text sample |")
        lines.append("|---|---:|---:|---|---|---|")
        for row in rows:
            nearby = ", ".join(str(item["text"]) for item in row["nearby_text"][:12])  # type: ignore[index]
            bbox = f"{row['bbox_x1']},{row['bbox_y1']} - {row['bbox_x2']},{row['bbox_y2']}"
            pins = ",".join(row["candidate_pin_numbers"]) or "-"  # type: ignore[index]
            lines.append(
                f"| `{row['symbol_label']}` | {row['x']} | {row['y']} | `{bbox}` | {pins} | {nearby} |"
            )
        lines.append("")
    if missing:
        lines.extend(
            ["## Missing Component Labels", "", ", ".join(f"`{ref}`" for ref in missing), ""]
        )
    path.write_text("\n".join(lines), encoding="utf-8")


def build_pin_coordinate_dry_run(
    components: list[Component],
    boxes: list[TextBox],
    scale_x: float,
    scale_y: float,
    scope_refs: set[str],
) -> list[dict[str, object]]:
    components_by_ref = {component.refdes: component for component in components}
    rows: list[dict[str, object]] = []
    seen: set[tuple[str, str, float, float]] = set()
    for box in boxes:
        detected = detect_component_label(box.text, components)
        if detected is None:
            continue
        component, unit, label = detected
        if not is_plausible_component_occurrence(component, box, boxes):
            continue
        if component.refdes not in scope_refs:
            continue
        key = (component.refdes, unit, box.left, box.top)
        if key in seen:
            continue
        seen.add(key)

        expected = expected_pins_for_symbol(component, unit)
        passive_estimated = False
        passive_network_segment = False
        if is_passive_like(component) and len(expected) <= 3:
            found = synthesize_passive_pin_candidates(box, component, boxes, scale_x, scale_y)
            missing = []
            passive_estimated = True
        elif component.refdes == "R5" and unit:
            x, y = svg_point(box, scale_x, scale_y)
            found = [
                {
                    "pin_number": f"{unit}:A",
                    "pin_label": f"{label} terminal A",
                    "x": round(x - 18.0, 2),
                    "y": round(y, 2),
                    "pdf_left": box.left,
                    "pdf_top": box.top,
                    "score": "",
                    "matched_label_token": "",
                    "candidate_count": 0,
                    "source": "estimated_resistor_network_segment",
                    "orientation": "unknown",
                },
                {
                    "pin_number": f"{unit}:B",
                    "pin_label": f"{label} terminal B",
                    "x": round(x + 18.0, 2),
                    "y": round(y, 2),
                    "pdf_left": box.left,
                    "pdf_top": box.top,
                    "score": "",
                    "matched_label_token": "",
                    "candidate_count": 0,
                    "source": "estimated_resistor_network_segment",
                    "orientation": "unknown",
                },
            ]
            missing = []
            passive_estimated = True
            passive_network_segment = True
            expected = ()
        else:
            found, missing = find_symbol_pin_candidates(box, boxes, expected, scale_x, scale_y)
        near = nearby_texts(box, boxes, radius_x=110, radius_y=90)
        bbox_pdf = occurrence_bbox(box, near, pad_x=18, pad_y=18)
        bbox_svg = svg_bbox(bbox_pdf, scale_x, scale_y)
        x, y = svg_point(box, scale_x, scale_y)
        status = "ok"
        warnings: list[str] = []
        if passive_estimated:
            status = "needs_review"
            warnings.append("estimated_passive_pin_coordinates")
        if passive_network_segment:
            warnings.append("resistor_network_segment_requires_pin_mapping")
        if len(found) < 2:
            status = "error"
            warnings.append("less_than_2_pins_for_symbol")
        if missing:
            status = "needs_review" if status == "ok" else status
            warnings.append("missing_expected_pins")
        if len(expected) < 2 and not passive_network_segment:
            status = "needs_review" if status == "ok" else status
            warnings.append("less_than_2_expected_pins")

        rows.append(
            {
                "component_id": component.component_id,
                "refdes": component.refdes,
                "unit": unit,
                "symbol_label": label,
                "category": component.category,
                "family_or_type": component.family_or_type,
                "value_text": component.value_text,
                "symbol_x": round(x, 2),
                "symbol_y": round(y, 2),
                "bbox_x1": round(bbox_svg["x1"], 2),
                "bbox_y1": round(bbox_svg["y1"], 2),
                "bbox_x2": round(bbox_svg["x2"], 2),
                "bbox_y2": round(bbox_svg["y2"], 2),
                "expected_pin_numbers": [pin.pin_number for pin in expected]
                or [str(pin["pin_number"]) for pin in found],
                "expected_pin_labels": {pin.pin_number: pin.pin_label for pin in expected},
                "found_pins": found,
                "missing_pin_numbers": missing,
                "status": status,
                "warnings": warnings,
                "notes": "Dry-run only: pin coordinates are based on exact pin-number text near the symbol label.",
            }
        )

    rows = sorted(
        rows, key=lambda row: (str(row["refdes"]), str(row["unit"]), float(row["symbol_y"]))
    )

    by_ref_pin: dict[tuple[str, str], list[dict[str, object]]] = {}
    for row in rows:
        for pin in row["found_pins"]:  # type: ignore[index]
            by_ref_pin.setdefault((str(row["refdes"]), str(pin["pin_number"])), []).append(row)  # type: ignore[index]
    for (refdes, pin_number), hits in by_ref_pin.items():
        if len(hits) < 2:
            continue
        labels = ", ".join(str(hit["symbol_label"]) for hit in hits)
        for hit in hits:
            warnings = hit["warnings"]  # type: ignore[index]
            if "duplicate_pin_candidate" not in warnings:
                warnings.append("duplicate_pin_candidate")
            if hit["status"] == "ok":
                hit["status"] = "needs_review"
            hit["notes"] = f"{hit['notes']} Pin {refdes}.{pin_number} also appears at {labels}."

    by_text_coordinate: dict[
        tuple[float, float, str], list[tuple[dict[str, object], dict[str, object]]]
    ] = {}
    for row in rows:
        for pin in row["found_pins"]:  # type: ignore[index]
            key = (float(pin["x"]), float(pin["y"]), str(pin["pin_number"]))
            by_text_coordinate.setdefault(key, []).append((row, pin))  # type: ignore[arg-type]
    for (x, y, pin_number), hits in by_text_coordinate.items():
        symbols = sorted({str(row["symbol_label"]) for row, _pin in hits})
        if len(symbols) < 2:
            continue
        for row, pin in hits:
            warnings = row["warnings"]  # type: ignore[index]
            if "shared_pin_text_coordinate" not in warnings:
                warnings.append("shared_pin_text_coordinate")
            if row["status"] == "ok":
                row["status"] = "needs_review"
            pin["shared_with_symbols"] = symbols
            row["notes"] = (
                f"{row['notes']} Pin text {pin_number} at {x},{y} is also assigned to "
                f"{', '.join(symbols)}."
            )

    missing_scope = sorted(scope_refs - set(components_by_ref))
    if missing_scope:
        rows.append(
            {
                "component_id": None,
                "refdes": ",".join(missing_scope),
                "unit": "",
                "symbol_label": "",
                "category": "",
                "family_or_type": "",
                "value_text": "",
                "symbol_x": "",
                "symbol_y": "",
                "bbox_x1": "",
                "bbox_y1": "",
                "bbox_x2": "",
                "bbox_y2": "",
                "expected_pin_numbers": [],
                "expected_pin_labels": {},
                "found_pins": [],
                "missing_pin_numbers": [],
                "status": "error",
                "warnings": ["scope_ref_not_in_db"],
                "notes": "One or more requested scope refdes are not present in the DB.",
            }
        )
    return rows


def write_pin_coordinate_csv(path: Path, rows: list[dict[str, object]]) -> None:
    columns = [
        "refdes",
        "unit",
        "symbol_label",
        "status",
        "warnings",
        "symbol_x",
        "symbol_y",
        "expected_pin_numbers",
        "found_pin_numbers",
        "missing_pin_numbers",
        "found_pin_details",
    ]
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        for row in rows:
            found_pins = row["found_pins"]  # type: ignore[index]
            writer.writerow(
                {
                    "refdes": row["refdes"],
                    "unit": row["unit"],
                    "symbol_label": row["symbol_label"],
                    "status": row["status"],
                    "warnings": ",".join(row["warnings"]),  # type: ignore[arg-type]
                    "symbol_x": row["symbol_x"],
                    "symbol_y": row["symbol_y"],
                    "expected_pin_numbers": ",".join(row["expected_pin_numbers"]),  # type: ignore[arg-type]
                    "found_pin_numbers": ",".join(str(pin["pin_number"]) for pin in found_pins),
                    "missing_pin_numbers": ",".join(row["missing_pin_numbers"]),  # type: ignore[arg-type]
                    "found_pin_details": "; ".join(
                        f"{pin['pin_number']}:{pin['pin_label']}@{pin['x']},{pin['y']}"
                        for pin in found_pins
                    ),
                }
            )


def write_pin_coordinate_markdown(
    path: Path, rows: list[dict[str, object]], scope_refs: set[str]
) -> None:
    error_rows = [row for row in rows if row.get("status") in {"error", "needs_review"}]
    lines = [
        "# Schematic Pin Coordinate Dry Run",
        "",
        "No database writes were made.",
        "",
        f"- scope: {', '.join(sorted(scope_refs))}",
        f"- symbols reviewed: {sum(1 for row in rows if row.get('component_id') is not None)}",
        f"- symbols with errors/review warnings: {len(error_rows)}",
        "",
        "## Warnings",
        "",
    ]
    if error_rows:
        lines.extend(
            [
                "| Symbol | Status | Warnings | Expected | Found | Missing |",
                "|---|---|---|---|---|---|",
            ]
        )
        for row in error_rows:
            found = (
                ", ".join(
                    f"{pin['pin_number']}({pin['pin_label']})"
                    for pin in row["found_pins"]  # type: ignore[index]
                )
                or "-"
            )
            expected = ",".join(row["expected_pin_numbers"]) or "-"  # type: ignore[arg-type]
            missing = ",".join(row["missing_pin_numbers"]) or "-"  # type: ignore[arg-type]
            lines.append(
                f"| `{row['symbol_label'] or row['refdes']}` | {row['status']} | "
                f"{','.join(row['warnings'])} | {expected} | {found} | {missing} |"
            )
    else:
        lines.append("No warnings.")

    by_ref: dict[str, list[dict[str, object]]] = {}
    for row in rows:
        if row.get("component_id") is None:
            continue
        by_ref.setdefault(str(row["refdes"]), []).append(row)
    lines.extend(["", "## Symbols", ""])
    for refdes, ref_rows in sorted(by_ref.items()):
        lines.append(f"### {refdes}")
        lines.append("")
        lines.append("| Symbol | Status | SVG x/y | Found pins | Missing |")
        lines.append("|---|---|---:|---|---|")
        for row in ref_rows:
            found = (
                ", ".join(
                    f"`{pin['pin_number']}` {pin['pin_label']} @ {pin['x']},{pin['y']}"
                    for pin in row["found_pins"]  # type: ignore[index]
                )
                or "-"
            )
            missing = ",".join(row["missing_pin_numbers"]) or "-"  # type: ignore[arg-type]
            lines.append(
                f"| `{row['symbol_label']}` | {row['status']} | {row['symbol_x']},{row['symbol_y']} | "
                f"{found} | {missing} |"
            )
        lines.append("")
    path.write_text("\n".join(lines), encoding="utf-8")


def write_pin_coordinate_review_svg(
    source_svg: Path, path: Path, rows: list[dict[str, object]]
) -> None:
    source = source_svg.read_text(encoding="utf-8", errors="replace")
    if "</svg>" not in source:
        raise ValueError("source SVG has no closing svg tag")
    source = re.sub(
        r"\n<g id=\"twgs-pin-coordinate-review-layer\".*?</g>\n",
        "\n",
        source,
        flags=re.DOTALL,
    )
    colors = {
        "ok": "#1f7a4d",
        "needs_review": "#b36b00",
        "error": "#c4372f",
    }
    nodes: list[str] = []
    for row in rows:
        if row.get("component_id") is None:
            continue
        status = str(row["status"])
        color = colors.get(status, "#5c3d8e")
        x1 = float(row["bbox_x1"])
        y1 = float(row["bbox_y1"])
        x2 = float(row["bbox_x2"])
        y2 = float(row["bbox_y2"])
        width = max(1.0, x2 - x1)
        height = max(1.0, y2 - y1)
        label = str(row["symbol_label"])
        warnings = ",".join(row["warnings"]) or "none"  # type: ignore[arg-type]
        nodes.append(
            f'<g class="twgs-pin-coordinate-symbol" data-refdes="{svg_escape(row["refdes"])}" '
            f'data-unit="{svg_escape(row["unit"])}" data-status="{svg_escape(status)}" '
            f'data-warnings="{svg_escape(warnings)}">'
            f'<rect x="{x1}" y="{y1}" width="{width}" height="{height}" fill="none" '
            f'stroke="{color}" stroke-width="1.4" vector-effect="non-scaling-stroke"/>'
            f'<text x="{x1 + 3}" y="{max(8.0, y1 - 5)}" font-size="8" '
            f'font-family="Arial, sans-serif" fill="{color}">{svg_escape(label)} {svg_escape(status)}</text>'
        )
        for pin in row["found_pins"]:  # type: ignore[index]
            pin_x = float(pin["x"])
            pin_y = float(pin["y"])
            pin_number = str(pin["pin_number"])
            pin_label = str(pin["pin_label"])
            nodes.append(
                f'<g class="twgs-pin-coordinate" data-pin-number="{svg_escape(pin_number)}" '
                f'data-pin-label="{svg_escape(pin_label)}">'
                f'<circle cx="{pin_x}" cy="{pin_y}" r="4.5" fill="#ffffff" stroke="{color}" '
                f'stroke-width="1.4" vector-effect="non-scaling-stroke"/>'
                f'<text x="{pin_x + 5}" y="{pin_y + 3}" font-size="7" '
                f'font-family="Arial, sans-serif" fill="{color}">{svg_escape(pin_number)}</text>'
                "</g>"
            )
        nodes.append("</g>")
    layer = (
        '\n<g id="twgs-pin-coordinate-review-layer" data-source="dry-run" '
        'pointer-events="none">\n' + "\n".join(nodes) + "\n</g>\n"
    )
    path.write_text(source.replace("</svg>", layer + "</svg>"), encoding="utf-8")


def svg_escape(value: object) -> str:
    return html.escape(str(value), quote=True)


def write_enriched_svg(
    source_svg: Path,
    text_layer_path: Path,
    semantic_path: Path,
    review_overlay_path: Path,
    boxes: list[TextBox],
    occurrences: list[dict[str, object]],
    scale_x: float,
    scale_y: float,
) -> None:
    source = source_svg.read_text(encoding="utf-8", errors="replace")
    if "</svg>" not in source:
        raise ValueError("source SVG has no closing svg tag")
    first_twgs_layer = re.search(
        r"\n<g id=\"twgs-(?:extracted-text|current-component-box|current-component-box-review|pin-coordinate-review)-layer\"",
        source,
    )
    if first_twgs_layer:
        source = source[: first_twgs_layer.start()] + "\n</svg>\n"
    else:
        source = re.sub(
            r"\n<g id=\"twgs-(?:extracted-text|current-component-box|current-component-box-review|pin-coordinate-review)-layer\".*?</g>\n",
            "\n",
            source,
            flags=re.DOTALL,
        )

    text_nodes = []
    for box in boxes:
        x = round(box.left * scale_x, 2)
        y = round((box.top + box.height) * scale_y, 2)
        font_size = max(2.0, round(box.height * scale_y, 2))
        text_nodes.append(
            f'<text x="{x}" y="{y}" font-size="{font_size}" '
            f'font-family="Arial, sans-serif" fill="#005a70" opacity="0.01" '
            f'data-pdf-left="{box.left}" data-pdf-top="{box.top}" '
            f'data-pdf-width="{box.width}" data-pdf-height="{box.height}" '
            f'data-pdf-font="{svg_escape(box.font)}" '
            f'data-synthetic="{1 if box.synthetic else 0}">'
            f"{svg_escape(box.text)}</text>"
        )

    text_layer = (
        '\n<g id="twgs-extracted-text-layer" data-source="pdftohtml-xml" '
        'pointer-events="none">\n' + "\n".join(text_nodes) + "\n</g>\n"
    )
    text_layer_path.write_text(source.replace("</svg>", text_layer + "</svg>"), encoding="utf-8")

    hidden_box_nodes = []
    review_box_nodes = []
    palette = ["#c4372f", "#0f5d68", "#7a5c00", "#5c3d8e", "#1f7a4d"]
    for index, row in enumerate(occurrences):
        color = palette[index % len(palette)]
        x1 = float(row["bbox_x1"])
        y1 = float(row["bbox_y1"])
        x2 = float(row["bbox_x2"])
        y2 = float(row["bbox_y2"])
        width = max(1.0, x2 - x1)
        height = max(1.0, y2 - y1)
        label = str(row["symbol_label"])
        pins = ",".join(row["candidate_pin_numbers"]) or "-"  # type: ignore[index]
        data_source = str(row.get("component_source") or "verified_schematic_extraction")
        hidden_box_nodes.append(
            f'<g class="twgs-current-component-box" data-refdes="{svg_escape(row["refdes"])}" '
            f'data-unit="{svg_escape(row["unit"])}" data-symbol-label="{svg_escape(label)}" '
            f'data-pins="{svg_escape(pins)}" data-source="{svg_escape(data_source)}">'
            f'<rect x="{x1}" y="{y1}" width="{width}" height="{height}"/>'
            f"<title>{svg_escape(label)} pins {pins}</title>"
            "</g>"
        )
        review_box_nodes.append(
            f'<g class="twgs-current-component-box" data-refdes="{svg_escape(row["refdes"])}" '
            f'data-unit="{svg_escape(row["unit"])}" data-pins="{svg_escape(pins)}" '
            f'data-source="{svg_escape(data_source)}">'
            f'<rect x="{x1}" y="{y1}" width="{width}" height="{height}" fill="none" '
            f'stroke="{color}" stroke-width="1.8" vector-effect="non-scaling-stroke"/>'
            f'<rect x="{x1}" y="{max(0.0, y1 - 13)}" width="{max(42.0, len(label) * 7.0)}" '
            f'height="12" fill="#ffffff" stroke="{color}" stroke-width="1" vector-effect="non-scaling-stroke"/>'
            f'<text x="{x1 + 3}" y="{max(8.0, y1 - 4)}" font-size="8" '
            f'font-family="Arial, sans-serif" fill="{color}">{svg_escape(label)} pins {svg_escape(pins)}</text>'
            "</g>"
        )
    semantic_box_layer = (
        '\n<g id="twgs-current-component-box-layer" data-source="pdftohtml-xml dry-run component boxes" '
        'opacity="0" pointer-events="none">\n' + "\n".join(hidden_box_nodes) + "\n</g>\n"
    )
    review_box_layer = (
        '\n<g id="twgs-current-component-box-review-layer" data-source="dry-run component boxes" '
        'pointer-events="none">\n' + "\n".join(review_box_nodes) + "\n</g>\n"
    )
    semantic_path.write_text(
        source.replace("</svg>", semantic_box_layer + text_layer + "</svg>"),
        encoding="utf-8",
    )
    review_overlay_path.write_text(
        source.replace("</svg>", review_box_layer + text_layer + "</svg>"),
        encoding="utf-8",
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--pdf", type=Path, required=True, help="Local copy of the Release 1 schematic PDF")
    parser.add_argument("--svg", type=Path, default=DEFAULT_SVG)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument(
        "--pin-scope",
        default=DEFAULT_PIN_SCOPE,
        help="Comma-separated refdes or ranges for pin-coordinate dry run, e.g. U1-U5,U25,U26.",
    )
    args = parser.parse_args()

    out_dir = args.out
    out_dir.mkdir(parents=True, exist_ok=True)

    components = load_components(args.db)
    xml_text = run_text_xml(args.pdf)
    page_width, page_height, boxes = parse_pdf_text(xml_text)
    boxes = boxes + synthesize_rotated_r5_labels(boxes)
    svg_width, svg_height = parse_svg_viewbox(args.svg)
    scale_x = svg_width / page_width
    scale_y = svg_height / page_height
    occurrences = build_occurrences(components, boxes, scale_x, scale_y)
    pin_scope_refs = expand_ref_scope(args.pin_scope)
    pin_coordinate_rows = build_pin_coordinate_dry_run(
        components,
        boxes,
        scale_x,
        scale_y,
        pin_scope_refs,
    )

    payload = {
        "source_pdf": args.pdf.name,
        "source_svg": str(args.svg.relative_to(REPO_ROOT)),
        "page_width": page_width,
        "page_height": page_height,
        "svg_width": svg_width,
        "svg_height": svg_height,
        "scale_x": scale_x,
        "scale_y": scale_y,
        "component_label_count": len(occurrences),
        "occurrences": occurrences,
    }
    write_json(out_dir / "component_schematic_occurrences.json", payload)
    write_csv(out_dir / "component_schematic_occurrences.csv", occurrences)
    write_markdown(out_dir / "review.md", occurrences, components)
    write_json(
        out_dir / "pin_coordinate_dry_run.json",
        {
            "source_pdf": args.pdf.name,
            "source_svg": str(args.svg.relative_to(REPO_ROOT)),
            "pin_scope": sorted(pin_scope_refs),
            "symbols": pin_coordinate_rows,
        },
    )
    write_pin_coordinate_csv(out_dir / "pin_coordinate_dry_run.csv", pin_coordinate_rows)
    write_pin_coordinate_markdown(
        out_dir / "pin_coordinate_review.md",
        pin_coordinate_rows,
        pin_scope_refs,
    )
    write_enriched_svg(
        args.svg,
        out_dir / "schematic_searchable_text_overlay.svg",
        out_dir / "TWGS_schematic.semantic.svg",
        out_dir / "schematic_current_component_box_review.svg",
        boxes,
        occurrences,
        scale_x,
        scale_y,
    )
    write_pin_coordinate_review_svg(
        args.svg,
        out_dir / "schematic_pin_coordinate_review.svg",
        pin_coordinate_rows,
    )

    by_ref: dict[str, list[dict[str, object]]] = {}
    for row in occurrences:
        by_ref.setdefault(str(row["refdes"]), []).append(row)
    distributed_count = sum(1 for rows in by_ref.values() if len(rows) > 1)
    pin_warning_count = sum(
        1 for row in pin_coordinate_rows if row.get("status") in {"error", "needs_review"}
    )
    print(f"OUT {out_dir}")
    print(f"component labels detected: {len(occurrences)}")
    print(f"components with labels: {len(by_ref)}")
    print(f"components with multiple occurrences: {distributed_count}")
    print(f"pin-coordinate scope: {','.join(sorted(pin_scope_refs))}")
    print(
        f"pin-coordinate symbols: {sum(1 for row in pin_coordinate_rows if row.get('component_id') is not None)}"
    )
    print(f"pin-coordinate warnings/errors: {pin_warning_count}")
    print(f"review: {out_dir / 'review.md'}")
    print(f"json: {out_dir / 'component_schematic_occurrences.json'}")
    print(f"csv: {out_dir / 'component_schematic_occurrences.csv'}")
    print(f"pin review: {out_dir / 'pin_coordinate_review.md'}")
    print(f"pin json: {out_dir / 'pin_coordinate_dry_run.json'}")
    print(f"pin csv: {out_dir / 'pin_coordinate_dry_run.csv'}")
    print(f"searchable svg: {out_dir / 'schematic_searchable_text_overlay.svg'}")
    print(f"semantic svg: {out_dir / 'TWGS_schematic.semantic.svg'}")
    print(f"review svg: {out_dir / 'schematic_current_component_box_review.svg'}")
    print(f"pin review svg: {out_dir / 'schematic_pin_coordinate_review.svg'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
