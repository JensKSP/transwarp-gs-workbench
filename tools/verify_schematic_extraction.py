#!/usr/bin/env python3
"""Verify the schematic dry-run extraction against project consistency rules."""

from __future__ import annotations

import argparse
import csv
import json
import re
import sqlite3
import sys
from collections import Counter, defaultdict
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable


REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.workbench_catalog import load_connector_pin_sets

DEFAULT_DRY_RUN = REPO_ROOT / ".tmp" / "schematic-net-dry-run"
DEFAULT_NAMED_SIGNALS_DB = REPO_ROOT / "webapp" / "data" / "TWGS_Workbench.sqlite"
DEFAULT_SCHEMATIC_SVG = REPO_ROOT / "third-party/reactivemicro/schematic/TWGS_schematic.ssot.svg"
DEFAULT_OUT_DIR = REPO_ROOT / ".tmp" / "schematic-verification"

POWER_NETS = {"+5V", "GND", "VCC"}
ACCEPTED_MULTI_LABEL_FAMILIES = (
    frozenset({"+5V", "VCC", "SLOT_+5V"}),
    frozenset({"GND", "SLOT_GND"}),
    frozenset({"SLOT_INT_IN", "SLOT_INT_OUT"}),
    frozenset({"SLOT_DMA_IN", "SLOT_DMA_OUT"}),
)
PREFERRED_ALIAS_CANONICALS: tuple[tuple[str, frozenset[str]], ...] = (
    ("+5V", frozenset({"+5V", "VCC", "SLOT_+5V"})),
    ("GND", frozenset({"GND", "SLOT_GND"})),
    ("SLOT_INT_IN", frozenset({"SLOT_INT_IN", "SLOT_INT_OUT"})),
    ("SLOT_DMA_IN", frozenset({"SLOT_DMA_IN", "SLOT_DMA_OUT"})),
)
DEFAULT_HIGH_FANOUT_LIMIT = 30
HIGH_FANOUT_ALLOWED = {
    "+5V",
    "GND",
    "CPU_PH2",
    "~CPU_PH2",
    "CPU_PH2_IN",
    "GS_PH2",
    "GS_PH2_EARLY",
    "TWGS_PH2",
    "CPU_RESET",
    "~CPU_RESET",
}

CONNECTOR_MATES = (("J6", "H3"), ("J4", "H2"), ("J3", "H1"))

BUS_FAMILIES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("A", re.compile(r"^A(\d+)$")),
    ("D", re.compile(r"^D(\d+)$")),
    ("AS", re.compile(r"^AS(\d+)$")),
    ("DS", re.compile(r"^DS(\d+)$")),
    ("GS_A", re.compile(r"^GS_A(\d+)$")),
    ("GS_D", re.compile(r"^GS_D(\d+)$")),
    ("BL", re.compile(r"^BL(0X|[0-7])$")),
    ("ROM_D", re.compile(r"^ROM_D(\d+)$")),
    ("TAG_AD", re.compile(r"^TAG-AD(\d+)$")),
    ("TAG_AL", re.compile(r"^TAG-AL(13|14)$")),
    ("TAG_BL", re.compile(r"^TAG-BL(0X|[1-7])$")),
    ("FPGA_O", re.compile(r"^FPGA_O(\d+)$")),
    ("R5", re.compile(r"^R5-(\d+)/9$")),
)

COMPONENT_PIN_RE = re.compile(r"^([A-Z]+\d+[A-Z]?)(?:\.([A-Z0-9/]+))?\.(.+)$")
PASSIVE_RE = re.compile(r"^[RC]\d+[A-Z]?$")
IC_RE = re.compile(r"^U\d+[A-Z]?$")

FIELDS = [
    "severity",
    "check_id",
    "object_type",
    "object_id",
    "summary",
    "details",
    "exception_id",
]

SEVERITY_PRIORITY = {
    "hard_error": 0,
    "needs_review": 1,
    "allowed_exception": 2,
    "info": 3,
}

CHECK_PRIORITY = {
    "component.svg_presence.missing": 5,
    "named_signal.svg_text_missing": 6,
    "pin_text.multiple_ic_owners": 10,
    "component.pin_count.connector": 20,
    "component.pin_count.ic": 30,
    "component.pin_count.passive": 35,
    "pin.multiple_nets": 40,
    "connector_mate.missing_side": 50,
    "connector_mate.different_nets": 60,
    "net.label.polarity_conflict": 70,
    "net.bus_family.collision": 80,
    "net.name.duplicate": 85,
    "net.label.split": 90,
    "net.label.multiple": 100,
    "net.pin_count.zero": 110,
    "net.pin_count.one": 120,
    "net.pin_count.high_fanout": 130,
    "bus_tap.ambiguous": 140,
    "bus_tap.unlabeled": 150,
    "pin.unconnected_candidate": 160,
    "named_signal.net_label_missing": 170,
}


def normalized_rail_label(value: object) -> str:
    upper = str(value or "").strip().upper()
    if upper in {"+5V", "VCC", "VDD", "5V", "SLOT_+5V"}:
        return "+5V"
    if upper in {"GND", "VSS", "SLOT_GND"}:
        return "GND"
    return ""


@dataclass(frozen=True)
class ExceptionRule:
    exception_id: str
    check_id: str
    object_type: str
    object_id: str
    reason: str


@dataclass(frozen=True)
class OnePinAllowRule:
    allow_id: str
    required_label: str
    required_pin: str
    required_review_flag: str
    reason: str


@dataclass(frozen=True)
class UnconnectedPinAllowRule:
    allow_id: str
    required_pin: str
    required_source: str
    reason: str


def compact(value: object) -> str:
    if isinstance(value, list):
        return ";".join(str(item) for item in value)
    if isinstance(value, dict):
        return json.dumps(value, sort_keys=True, ensure_ascii=True)
    return str(value or "")


def natural_sort_key(value: object) -> tuple[object, ...]:
    parts = re.split(r"(\d+)", str(value))
    return tuple(int(part) if part.isdigit() else part for part in parts)


def finding_sort_key(row: dict[str, object]) -> tuple[object, ...]:
    return (
        SEVERITY_PRIORITY.get(str(row.get("severity") or ""), 99),
        CHECK_PRIORITY.get(str(row.get("check_id") or ""), 999),
        *natural_sort_key(row.get("object_id") or ""),
    )


def load_json(path: Path) -> dict[str, object]:
    return json.loads(path.read_text(encoding="utf-8"))


def load_exceptions(path: Path | None) -> list[ExceptionRule]:
    if not path or not path.is_file():
        return []
    raw = json.loads(path.read_text(encoding="utf-8"))
    rows = raw.get("exceptions", raw) if isinstance(raw, dict) else raw
    rules: list[ExceptionRule] = []
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            continue
        rules.append(
            ExceptionRule(
                exception_id=str(row.get("exception_id") or ""),
                check_id=str(row.get("check_id") or ""),
                object_type=str(row.get("object_type") or ""),
                object_id=str(row.get("object_id") or ""),
                reason=str(row.get("reason") or ""),
            )
        )
    return rules


def load_one_pin_allowlist_from_db(db_path: Path | None) -> list[OnePinAllowRule]:
    if not db_path or not db_path.is_file():
        return []
    try:
        with closing(sqlite3.connect(db_path)) as conn:
            table_exists = conn.execute(
                """
                SELECT COUNT(*)
                FROM sqlite_master
                WHERE type = 'table'
                  AND name = 'schematic_one_pin_net_allowlist'
                """
            ).fetchone()[0]
            if not table_exists:
                return []
            rows = conn.execute(
                """
                SELECT
                  allow_id,
                  required_label,
                  required_pin,
                  required_review_flag,
                  reason
                FROM schematic_one_pin_net_allowlist
                WHERE status = 'active'
                ORDER BY allow_id
                """
            ).fetchall()
    except sqlite3.Error:
        return []
    return [
        OnePinAllowRule(
            allow_id=str(row[0] or ""),
            required_label=str(row[1] or ""),
            required_pin=str(row[2] or ""),
            required_review_flag=str(row[3] or ""),
            reason=str(row[4] or ""),
        )
        for row in rows
    ]


def load_unconnected_pin_allowlist_from_db(db_path: Path | None) -> list[UnconnectedPinAllowRule]:
    if not db_path or not db_path.is_file():
        return []
    try:
        with closing(sqlite3.connect(db_path)) as conn:
            table_exists = conn.execute(
                """
                SELECT COUNT(*)
                FROM sqlite_master
                WHERE type = 'table'
                  AND name = 'schematic_unconnected_pin_allowlist'
                """
            ).fetchone()[0]
            if not table_exists:
                return []
            rows = conn.execute(
                """
                SELECT
                  allow_id,
                  required_pin,
                  required_source,
                  reason
                FROM schematic_unconnected_pin_allowlist
                WHERE status = 'active'
                ORDER BY allow_id
                """
            ).fetchall()
    except sqlite3.Error:
        return []
    return [
        UnconnectedPinAllowRule(
            allow_id=str(row[0] or ""),
            required_pin=str(row[1] or ""),
            required_source=str(row[2] or ""),
            reason=str(row[3] or ""),
        )
        for row in rows
    ]


def exception_for(
    exceptions: list[ExceptionRule],
    check_id: str,
    object_type: str,
    object_id: str,
) -> ExceptionRule | None:
    for rule in exceptions:
        if rule.check_id not in {"*", check_id}:
            continue
        if rule.object_type not in {"*", object_type}:
            continue
        if rule.object_id not in {"*", object_id}:
            continue
        return rule
    return None


def finding(
    findings: list[dict[str, object]],
    exceptions: list[ExceptionRule],
    severity: str,
    check_id: str,
    object_type: str,
    object_id: str,
    summary: str,
    details: object = "",
    exception_id: str = "",
) -> None:
    exc = exception_for(exceptions, check_id, object_type, object_id)
    findings.append(
        {
            "severity": "allowed_exception" if exc else severity,
            "check_id": check_id,
            "object_type": object_type,
            "object_id": object_id,
            "summary": summary,
            "details": compact(details),
            "exception_id": exc.exception_id if exc else exception_id,
        }
    )


def pin_key(pin: str) -> str:
    return pin.strip()


def split_pin(pin: str) -> tuple[str, str, str]:
    match = COMPONENT_PIN_RE.match(pin)
    if not match:
        return (pin, "", "")
    return (match.group(1), match.group(2) or "", match.group(3))


def labels_for_net(net: dict[str, object]) -> list[str]:
    return [str(label) for label in net.get("labels", []) if str(label)]


def one_pin_allowance_for(
    labels: list[str],
    pins: list[str],
    review_flags: set[str],
    allowlist: list[OnePinAllowRule],
) -> OnePinAllowRule | None:
    label_set = set(labels)
    pin_set = set(pins)
    for rule in allowlist:
        if not (rule.required_label or rule.required_pin or rule.required_review_flag):
            continue
        if rule.required_label and rule.required_label not in label_set:
            continue
        if rule.required_pin and rule.required_pin not in pin_set:
            continue
        if rule.required_review_flag and rule.required_review_flag not in review_flags:
            continue
        return rule
    return None


def unconnected_pin_allowance_for(
    pin_object_id: str,
    source: str,
    allowlist: list[UnconnectedPinAllowRule],
) -> UnconnectedPinAllowRule | None:
    for rule in allowlist:
        if rule.required_pin and rule.required_pin != pin_object_id:
            continue
        if rule.required_source and rule.required_source != source:
            continue
        return rule
    return None


def base_label(label: str) -> str:
    return label.lstrip("~/")


def is_negated(label: str) -> bool:
    return label.startswith(("~", "/"))


def bus_family_member(label: str) -> tuple[str, str] | None:
    value = label.strip()
    for family, pattern in BUS_FAMILIES:
        match = pattern.match(value)
        if match:
            return (family, match.group(1))
    return None


def accepted_multi_label_family(labels: Iterable[str]) -> bool:
    label_set = {str(label) for label in labels if str(label)}
    if len(label_set) <= 1:
        return True
    return any(label_set <= family for family in ACCEPTED_MULTI_LABEL_FAMILIES)


def canonical_promoted_label(labels: Iterable[str]) -> str | None:
    unique = [label for label in dict.fromkeys(str(label) for label in labels if str(label))]
    if not unique:
        return None
    label_set = frozenset(unique)
    for preferred, family in PREFERRED_ALIAS_CANONICALS:
        if label_set <= family:
            return preferred
    return unique[0]


def promoted_net_name(labels: Iterable[str]) -> str | None:
    label = canonical_promoted_label(labels)
    if not label:
        return None
    if "?" in label:
        return None
    return label


def load_named_signals_from_db(db_path: Path | None) -> set[str]:
    if not db_path or not db_path.is_file():
        return set()
    try:
        with closing(sqlite3.connect(db_path)) as conn:
            rows = conn.execute("SELECT signal_name FROM v_named_signals").fetchall()
    except sqlite3.Error:
        return set()
    return {str(row[0]) for row in rows if row and row[0]}


def load_named_signals_from_file(path: Path | None) -> set[str]:
    if not path or not path.is_file():
        return set()
    return {
        line.strip()
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    }


def normalize_refdes(value: object) -> str:
    text = str(value or "").strip().upper()
    match = re.fullmatch(r"(CB_(?:C|TC))0*(\d+)", text)
    if match:
        return f"{match.group(1)}{int(match.group(2))}"
    return text


def load_active_component_refdes_from_db(db_path: Path | None) -> set[str]:
    if not db_path or not db_path.is_file():
        return set()
    try:
        with closing(sqlite3.connect(db_path)) as conn:
            rows = conn.execute(
                "SELECT refdes FROM components WHERE status = 'active' ORDER BY refdes"
            ).fetchall()
    except sqlite3.Error:
        return set()
    return {normalize_refdes(row[0]) for row in rows if row and row[0]}


def load_expected_ic_pins_from_db(db_path: Path | None) -> dict[str, set[str]]:
    if not db_path or not db_path.is_file():
        return {}
    try:
        with closing(sqlite3.connect(db_path)) as conn:
            rows = conn.execute(
                """
                SELECT
                  c.refdes,
                  c.category,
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
                WHERE c.status = 'active' AND c.category IN ('ic', 'oscillator', 'diode')
                ORDER BY c.refdes, CAST(cp.pin_number AS INTEGER), cp.pin_number
                """
            ).fetchall()
    except sqlite3.Error:
        return {}
    pins_by_refdes: dict[str, set[str]] = defaultdict(set)
    for refdes, _category, pin_number, _pin_label, _package_pin_name, _connectivity_state in rows:
        pins_by_refdes[normalize_refdes(refdes)].add(str(pin_number))
    return dict(pins_by_refdes)


def component_refdes_found_in_svg(svg_path: Path) -> set[str]:
    from lxml import etree as ET

    from tools import dry_run_extract_schematic_nets as schematic

    source = schematic.prepare_extraction_input(svg_path, schematic.DEFAULT_DB)
    root = ET.parse(str(source)).getroot()
    found: set[str] = set()
    for text in schematic.parse_text_nodes(root):
        value = normalize_refdes(text.get("text"))
        if value:
            found.add(value)
    for component in schematic.parse_components(root):
        for key in ("refdes", "symbol_label"):
            value = normalize_refdes(component.get(key))
            if value:
                found.add(value)
    slot_pin_text_present = any(
        schematic.PIN_TEXT_RE.match(str(text.get("text") or "").strip())
        and schematic.point_in_bbox(
            (float(text["x"]), float(text["y"])),
            schematic.SYSTEM_SLOT_PIN_TEXT_BBOX,
            pad=0.0,
        )
        for text in schematic.parse_text_nodes(root)
    )
    slot_marker_present = any(
        schematic.bboxes_overlap(
            tuple(cluster["bbox"]),  # type: ignore[arg-type]
            schematic.SYSTEM_SLOT_PIN_MARKER_BBOX,
            pad=0.0,
        )
        for cluster in schematic.cluster_symbol_segments_spatial(
            schematic.extract_red_symbol_segments(root)
        )
    )
    if slot_pin_text_present and slot_marker_present:
        found.add("SLOT")
    for symbol in schematic.detect_cache_card_vector_symbols(root, []):
        value = normalize_refdes(symbol.get("symbol_id"))
        if value:
            found.add(value)
    return found


def named_signal_texts_found_in_svg(svg_path: Path) -> set[str]:
    from lxml import etree as ET

    from tools import dry_run_extract_schematic_nets as schematic

    source = schematic.prepare_extraction_input(svg_path, schematic.DEFAULT_DB)
    root = ET.parse(str(source)).getroot()
    return {
        str(text.get("text") or "").strip()
        for text in schematic.parse_text_nodes(root)
        if str(text.get("text") or "").strip()
    }


def verify_truth_component_svg_presence(
    findings: list[dict[str, object]],
    exceptions: list[ExceptionRule],
    truth_component_refdes: set[str],
    svg_component_refdes: set[str],
) -> None:
    if not truth_component_refdes:
        return
    for refdes in sorted(truth_component_refdes - svg_component_refdes, key=natural_sort_key):
        finding(
            findings,
            exceptions,
            "hard_error",
            "component.svg_presence.missing",
            "component",
            refdes,
            "Truth component has no matching SVG occurrence, visible label, or synthetic SVG symbol.",
        )


def verify_named_signal_svg_text_presence(
    findings: list[dict[str, object]],
    exceptions: list[ExceptionRule],
    named_signals: set[str],
    svg_signal_texts: set[str],
) -> None:
    if not named_signals:
        return
    for name in sorted(named_signals - svg_signal_texts, key=natural_sort_key):
        finding(
            findings,
            exceptions,
            "hard_error",
            "named_signal.svg_text_missing",
            "signal",
            name,
            "Confirmed named signal text was not found in the SVG.",
        )


def verify_net_cardinality(
    findings: list[dict[str, object]],
    exceptions: list[ExceptionRule],
    logical_nets: list[dict[str, object]],
    one_pin_allowlist: list[OnePinAllowRule] | None = None,
) -> None:
    one_pin_allowlist = one_pin_allowlist or []
    for net in logical_nets:
        net_id = str(net.get("logical_net_id") or "")
        pin_count = int(net.get("pin_count") or 0)
        labels = labels_for_net(net)
        if pin_count == 0:
            finding(
                findings,
                exceptions,
                "hard_error",
                "net.pin_count.zero",
                "logical_net",
                net_id,
                "Logical net has zero pins.",
                {"labels": labels, "groups": net.get("group_ids", [])},
            )
        elif pin_count == 1:
            if net.get("rail_ties"):
                continue
            review_flags = {str(flag) for flag in net.get("review_flags", [])}
            pins = [str(pin) for pin in net.get("pins", [])]
            system_slot_external_stub = (
                len(pins) == 1
                and pins[0].startswith("SLOT.")
                and bool(labels)
                and all(str(label).startswith("SLOT_") for label in labels)
            )
            allow_rule = one_pin_allowance_for(labels, pins, review_flags, one_pin_allowlist)
            downgraded_stub = "bare_unlabeled_pin_stub" in review_flags or system_slot_external_stub
            isolated_connector_stub = "isolated_static_connector_stub" in review_flags
            if allow_rule:
                severity = "allowed_exception"
            elif isolated_connector_stub:
                severity = "allowed_exception"
            else:
                severity = "needs_review" if downgraded_stub else "hard_error"
            if allow_rule:
                summary = f"Allowed one-pin net: {allow_rule.reason}"
            elif isolated_connector_stub:
                summary = "Isolated static connector stub is treated as an open connector pin."
            elif "bare_unlabeled_pin_stub" in review_flags:
                summary = "Bare unlabeled pin stub has only one pin."
            elif system_slot_external_stub:
                summary = "External system-slot signal has only one onboard pin."
            else:
                summary = "Logical net has only one pin."
            finding(
                findings,
                exceptions,
                severity,
                "net.pin_count.one",
                "logical_net",
                net_id,
                summary,
                {
                    "pins": net.get("pins", []),
                    "labels": labels,
                    "groups": net.get("group_ids", []),
                    "review_flags": sorted(review_flags),
                    "one_pin_allow_id": allow_rule.allow_id if allow_rule else "",
                    "one_pin_allow_reason": allow_rule.reason if allow_rule else "",
                },
                exception_id=allow_rule.allow_id if allow_rule else "",
            )
        elif pin_count >= DEFAULT_HIGH_FANOUT_LIMIT and not any(
            label in HIGH_FANOUT_ALLOWED for label in labels
        ):
            finding(
                findings,
                exceptions,
                "needs_review",
                "net.pin_count.high_fanout",
                "logical_net",
                net_id,
                "Non-exempt net has high fanout.",
                {"pin_count": pin_count, "labels": labels, "limit": DEFAULT_HIGH_FANOUT_LIMIT},
            )


def verify_pin_unique_net(
    findings: list[dict[str, object]],
    exceptions: list[ExceptionRule],
    logical_nets: list[dict[str, object]],
) -> None:
    by_pin: dict[str, list[str]] = defaultdict(list)
    for net in logical_nets:
        net_id = str(net.get("logical_net_id") or "")
        for pin in net.get("pins", []):
            by_pin[pin_key(str(pin))].append(net_id)
    for pin, net_ids in sorted(by_pin.items()):
        unique_ids = sorted(set(net_ids))
        if len(unique_ids) > 1:
            finding(
                findings,
                exceptions,
                "hard_error",
                "pin.multiple_nets",
                "pin",
                pin,
                "Pin appears in more than one logical net.",
                {"logical_nets": unique_ids},
            )


def verify_duplicate_pin_text_ownership(
    findings: list[dict[str, object]],
    exceptions: list[ExceptionRule],
    pin_candidates: list[dict[str, object]],
) -> None:
    by_text: dict[tuple[str, str, float, float], list[dict[str, object]]] = defaultdict(list)
    for pin in pin_candidates:
        refdes = str(pin.get("refdes") or "")
        if not IC_RE.match(refdes):
            continue
        if str(pin.get("source") or "").startswith("synthetic_hidden_ic_power_pin_from_db"):
            continue
        key = (
            str(pin.get("pin_number") or ""),
            str(pin.get("source") or ""),
            round(float(pin.get("text_x", pin.get("x", 0.0))), 3),
            round(float(pin.get("text_y", pin.get("y", 0.0))), 3),
        )
        by_text[key].append(pin)
    for key, pins in by_text.items():
        ref_pins = sorted({f"{pin.get('refdes')}.{pin.get('pin_number')}" for pin in pins})
        if len(ref_pins) > 1:
            object_id = f"{key[0]}@{key[2]},{key[3]}"
            finding(
                findings,
                exceptions,
                "hard_error",
                "pin_text.multiple_ic_owners",
                "pin_text",
                object_id,
                "Visible pin-number text is assigned to multiple IC pins.",
                {"pins": ref_pins, "source": key[1]},
            )


def verify_label_conflicts(
    findings: list[dict[str, object]],
    exceptions: list[ExceptionRule],
    logical_nets: list[dict[str, object]],
) -> None:
    for net in logical_nets:
        net_id = str(net.get("logical_net_id") or "")
        labels = labels_for_net(net)
        if len(labels) <= 1:
            continue
        bases: dict[str, set[bool]] = defaultdict(set)
        for label in labels:
            bases[base_label(label)].add(is_negated(label))
        polarity_conflicts = {
            base: sorted("negated" if neg else "normal" for neg in states)
            for base, states in bases.items()
            if len(states) > 1
        }
        if polarity_conflicts:
            finding(
                findings,
                exceptions,
                "hard_error",
                "net.label.polarity_conflict",
                "logical_net",
                net_id,
                "Net contains both negated and non-negated variants.",
                {"labels": labels, "conflicts": polarity_conflicts},
            )
        if len(set(labels)) > 1 and not accepted_multi_label_family(labels):
            finding(
                findings,
                exceptions,
                "needs_review",
                "net.label.multiple",
                "logical_net",
                net_id,
                "Net has multiple labels.",
                {"labels": labels, "pins": net.get("pins", [])},
            )


def verify_bus_family_collisions(
    findings: list[dict[str, object]],
    exceptions: list[ExceptionRule],
    logical_nets: list[dict[str, object]],
) -> None:
    for net in logical_nets:
        net_id = str(net.get("logical_net_id") or "")
        family_bits: dict[str, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
        for label in labels_for_net(net):
            member = bus_family_member(label)
            if not member:
                continue
            family, bit = member
            family_bits[family][bit].append(label)
        for family, bits in family_bits.items():
            if len(bits) > 1:
                finding(
                    findings,
                    exceptions,
                    "hard_error",
                    "net.bus_family.collision",
                    "logical_net",
                    net_id,
                    "Net contains multiple bits from one bus family.",
                    {"family": family, "bits": {bit: labels for bit, labels in bits.items()}},
                )


def verify_same_label_single_net(
    findings: list[dict[str, object]],
    exceptions: list[ExceptionRule],
    logical_nets: list[dict[str, object]],
) -> None:
    by_label: dict[str, list[dict[str, object]]] = defaultdict(list)
    for net in logical_nets:
        for label in labels_for_net(net):
            by_label[label].append(net)
    for label, nets in sorted(by_label.items()):
        net_ids = sorted({str(net.get("logical_net_id") or "") for net in nets})
        if len(net_ids) > 1:
            finding(
                findings,
                exceptions,
                "hard_error",
                "net.label.split",
                "signal",
                label,
                "Same label appears in multiple logical nets.",
                {"logical_nets": net_ids},
            )


def verify_promoted_net_name_uniqueness(
    findings: list[dict[str, object]],
    exceptions: list[ExceptionRule],
    logical_nets: list[dict[str, object]],
) -> None:
    by_name: dict[str, list[dict[str, object]]] = defaultdict(list)
    for net in logical_nets:
        name = promoted_net_name(labels_for_net(net))
        if not name:
            continue
        by_name[name].append(net)
    for name, nets in sorted(by_name.items()):
        net_ids = sorted(
            {str(net.get("logical_net_id") or "") for net in nets}, key=natural_sort_key
        )
        if len(net_ids) <= 1:
            continue
        finding(
            findings,
            exceptions,
            "hard_error",
            "net.name.duplicate",
            "net_name",
            name,
            "Promoted explicit net name would not be unique.",
            {
                "logical_nets": net_ids,
                "labels_by_net": {
                    str(net.get("logical_net_id") or ""): labels_for_net(net) for net in nets
                },
            },
        )


def verify_connector_mates(
    findings: list[dict[str, object]],
    exceptions: list[ExceptionRule],
    logical_nets: list[dict[str, object]],
    expected_connector_pins_by_refdes: dict[str, set[str]] | None = None,
) -> None:
    pin_to_net: dict[str, str] = {}
    for net in logical_nets:
        net_id = str(net.get("logical_net_id") or "")
        for pin in net.get("pins", []):
            pin_to_net[str(pin)] = net_id
    for left, right in CONNECTOR_MATES:
        common_pins = sorted(
            (expected_connector_pins_by_refdes or {}).get(left, set())
            & (expected_connector_pins_by_refdes or {}).get(right, set()),
            key=natural_sort_key,
        )
        for pin_number in common_pins:
            left_pin = f"{left}.{pin_number}"
            right_pin = f"{right}.{pin_number}"
            left_net = pin_to_net.get(left_pin)
            right_net = pin_to_net.get(right_pin)
            object_id = f"{left_pin}-{right_pin}"
            if not left_net or not right_net:
                finding(
                    findings,
                    exceptions,
                    "hard_error",
                    "connector_mate.missing_side",
                    "connector_pin_mate",
                    object_id,
                    "Connector mate pair is missing one side.",
                    {"left_net": left_net or "", "right_net": right_net or ""},
                )
            elif left_net != right_net:
                finding(
                    findings,
                    exceptions,
                    "hard_error",
                    "connector_mate.different_nets",
                    "connector_pin_mate",
                    object_id,
                    "Connector mate pair is not in the same logical net.",
                    {"left_net": left_net, "right_net": right_net},
                )


def verify_bus_taps(
    findings: list[dict[str, object]],
    exceptions: list[ExceptionRule],
    bus_taps: list[dict[str, object]],
) -> None:
    for tap in bus_taps:
        label = str(tap.get("inferred_signal_label") or "")
        status = str(tap.get("bus_tap_status") or "")
        object_id = f"{tap.get('wire_group_id', '')}@{tap.get('x', '')},{tap.get('y', '')}"
        if not label:
            finding(
                findings,
                exceptions,
                "needs_review",
                "bus_tap.unlabeled",
                "bus_tap",
                object_id,
                "Bus tap has no inferred label.",
                {
                    "status": status,
                    "bus_group_id": tap.get("bus_group_id", ""),
                    "wire_group_id": tap.get("wire_group_id", ""),
                },
            )
        elif status.startswith("ambiguous"):
            finding(
                findings,
                exceptions,
                "needs_review",
                "bus_tap.ambiguous",
                "bus_tap",
                object_id,
                "Bus tap inference is ambiguous.",
                tap,
            )


def pin_candidate_object_id(pin: dict[str, object]) -> str:
    refdes = str(pin.get("refdes") or "")
    unit = str(pin.get("unit") or "")
    pin_number = str(pin.get("pin_number") or "")
    occurrence = str(pin.get("component_occurrence_id") or "")
    display_refdes = str(pin.get("symbol_label") or "").strip() if unit else refdes
    if unit and not display_refdes:
        display_refdes = f"{refdes}{unit}"
    prefix = f"{display_refdes}."
    if refdes and pin_number:
        return f"{prefix}{pin_number}"
    return f"pin_candidate:{pin.get('pin_candidate_id', occurrence)}"


def verify_unconnected_pin_candidates(
    findings: list[dict[str, object]],
    exceptions: list[ExceptionRule],
    pin_candidates: list[dict[str, object]],
    pin_net_candidates: list[dict[str, object]],
    unconnected_pin_allowlist: list[UnconnectedPinAllowRule] | None = None,
) -> None:
    unconnected_pin_allowlist = unconnected_pin_allowlist or []
    connected_ids = {
        int(row["pin_candidate_id"])
        for row in pin_net_candidates
        if "pin_candidate_id" in row and str(row.get("pin_candidate_id")).isdigit()
    }
    connected_object_ids = {
        pin_candidate_object_id(pin)
        for pin in pin_candidates
        if str(pin.get("pin_candidate_id") or "").isdigit()
        and int(str(pin["pin_candidate_id"])) in connected_ids
    }
    for pin in pin_candidates:
        if str(pin.get("source") or "") == "synthetic_nc_pin_from_db_label":
            continue
        raw_id = pin.get("pin_candidate_id")
        if raw_id is None or not str(raw_id).isdigit():
            continue
        if int(raw_id) in connected_ids:
            continue
        object_id = pin_candidate_object_id(pin)
        if object_id in connected_object_ids:
            continue
        source = str(pin.get("source") or "")
        allow_rule = unconnected_pin_allowance_for(object_id, source, unconnected_pin_allowlist)
        finding(
            findings,
            exceptions,
            "allowed_exception" if allow_rule else "needs_review",
            "pin.unconnected_candidate",
            "pin",
            object_id,
            f"Allowed unconnected pin: {allow_rule.reason}"
            if allow_rule
            else "Recognized schematic pin is not associated with any extracted net.",
            {
                "pin_candidate_id": raw_id,
                "source": source,
                "x": pin.get("x", ""),
                "y": pin.get("y", ""),
                "unconnected_pin_allow_id": allow_rule.allow_id if allow_rule else "",
                "unconnected_pin_allow_reason": allow_rule.reason if allow_rule else "",
            },
            exception_id=allow_rule.allow_id if allow_rule else "",
        )


def verify_component_pin_counts(
    findings: list[dict[str, object]],
    exceptions: list[ExceptionRule],
    components: list[dict[str, object]],
    pin_candidates: list[dict[str, object]],
    expected_connector_pins_by_refdes: dict[str, set[str]] | None = None,
    expected_ic_pins_by_refdes: dict[str, set[str]] | None = None,
) -> None:
    actual_pins_by_refdes: dict[str, set[str]] = defaultdict(set)
    for pin in pin_candidates:
        refdes = str(pin.get("refdes") or "")
        pin_number = str(pin.get("pin_number") or "")
        if refdes and pin_number:
            actual_pins_by_refdes[refdes].add(pin_number)

    for component in components:
        refdes = str(component.get("refdes") or "")
        pins = sorted({str(pin) for pin in component.get("pins", [])})
        expected_connector_pins = (expected_connector_pins_by_refdes or {}).get(refdes)
        if expected_connector_pins is not None and set(pins) != expected_connector_pins:
            missing = sorted(expected_connector_pins - set(pins), key=natural_sort_key)
            extra = sorted(set(pins) - expected_connector_pins, key=natural_sort_key)
            finding(
                findings,
                exceptions,
                "hard_error",
                "component.pin_count.connector",
                "component",
                refdes,
                "Connector does not have exactly the expected pins from the Workbench catalog.",
                {
                    "expected_count": len(expected_connector_pins),
                    "actual_count": len(pins),
                    "missing": missing,
                    "extra": extra,
                    "pins": pins,
                },
            )
        if PASSIVE_RE.match(refdes) and str(component.get("symbol_label") or "") == refdes:
            actual_pins = sorted(actual_pins_by_refdes.get(refdes, set()))
            if len(actual_pins) != 2:
                finding(
                    findings,
                    exceptions,
                    "hard_error",
                    "component.pin_count.passive",
                    "component",
                    refdes,
                    "Simple passive component should have exactly two extracted schematic pins.",
                    {
                        "expected": 2,
                        "actual": len(actual_pins),
                        "pins": actual_pins,
                        "source_pins": pins,
                    },
                )

    for refdes, expected_pins in sorted(
        (expected_ic_pins_by_refdes or {}).items(), key=lambda item: natural_sort_key(item[0])
    ):
        actual_pins = actual_pins_by_refdes.get(refdes, set())
        missing = sorted(expected_pins - actual_pins, key=natural_sort_key)
        extra = sorted(actual_pins - expected_pins, key=natural_sort_key)
        if missing or extra:
            finding(
                findings,
                exceptions,
                "hard_error",
                "component.pin_count.ic",
                "component",
                refdes,
                "IC does not have exactly the expected extracted schematic pins.",
                {
                    "expected_count": len(expected_pins),
                    "actual_count": len(actual_pins),
                    "missing": missing,
                    "extra": extra,
                },
            )


def verify_named_signal_net_label_assignment(
    findings: list[dict[str, object]],
    exceptions: list[ExceptionRule],
    logical_nets: list[dict[str, object]],
    pin_candidates: list[dict[str, object]],
    named_signals: set[str],
) -> None:
    if not named_signals:
        return
    labels_seen = {label for net in logical_nets for label in labels_for_net(net)}
    labels_seen.update(
        str(pin.get("r5_unit_label") or "").strip()
        for pin in pin_candidates
        if str(pin.get("r5_unit_label") or "").strip()
    )
    for name in sorted(
        name for name in named_signals - labels_seen if not normalized_rail_label(name)
    ):
        finding(
            findings,
            exceptions,
            "needs_review",
            "named_signal.net_label_missing",
            "signal",
            name,
            "Confirmed named signal does not appear as a logical schematic net label or extracted schematic pin/unit label.",
        )


def run_checks(
    payload: dict[str, object],
    named_signals: set[str],
    exceptions: list[ExceptionRule],
    svg_signal_texts: set[str] | None = None,
    require_net_label_assignment: bool = False,
    expected_connector_pins_by_refdes: dict[str, set[str]] | None = None,
    expected_ic_pins_by_refdes: dict[str, set[str]] | None = None,
    one_pin_allowlist: list[OnePinAllowRule] | None = None,
    unconnected_pin_allowlist: list[UnconnectedPinAllowRule] | None = None,
) -> list[dict[str, object]]:
    findings: list[dict[str, object]] = []
    logical_nets = [row for row in payload.get("logical_nets", []) if isinstance(row, dict)]
    pin_candidates = [row for row in payload.get("pin_candidates", []) if isinstance(row, dict)]
    pin_net_candidates = [
        row for row in payload.get("pin_net_candidates", []) if isinstance(row, dict)
    ]
    bus_taps = [row for row in payload.get("bus_tap_candidates", []) if isinstance(row, dict)]
    components = [row for row in payload.get("components", []) if isinstance(row, dict)]
    truth_component_refdes = {
        normalize_refdes(row)
        for row in payload.get("truth_component_refdes", [])
        if str(row or "").strip()
    }
    svg_component_refdes = {
        normalize_refdes(row)
        for row in payload.get("svg_component_refdes", [])
        if str(row or "").strip()
    }

    verify_truth_component_svg_presence(
        findings, exceptions, truth_component_refdes, svg_component_refdes
    )
    if svg_signal_texts is not None:
        verify_named_signal_svg_text_presence(findings, exceptions, named_signals, svg_signal_texts)
    verify_net_cardinality(findings, exceptions, logical_nets, one_pin_allowlist)
    verify_pin_unique_net(findings, exceptions, logical_nets)
    verify_duplicate_pin_text_ownership(findings, exceptions, pin_candidates)
    verify_label_conflicts(findings, exceptions, logical_nets)
    verify_bus_family_collisions(findings, exceptions, logical_nets)
    verify_same_label_single_net(findings, exceptions, logical_nets)
    verify_promoted_net_name_uniqueness(findings, exceptions, logical_nets)
    verify_connector_mates(findings, exceptions, logical_nets, expected_connector_pins_by_refdes)
    verify_bus_taps(findings, exceptions, bus_taps)
    verify_unconnected_pin_candidates(
        findings, exceptions, pin_candidates, pin_net_candidates, unconnected_pin_allowlist
    )
    verify_component_pin_counts(
        findings,
        exceptions,
        components,
        pin_candidates,
        expected_connector_pins_by_refdes,
        expected_ic_pins_by_refdes,
    )
    if require_net_label_assignment:
        verify_named_signal_net_label_assignment(
            findings, exceptions, logical_nets, pin_candidates, named_signals
        )
    return findings


def write_csv(path: Path, rows: Iterable[dict[str, object]]) -> None:
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDS, lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({field: row.get(field, "") for field in FIELDS})


def write_json(path: Path, findings: list[dict[str, object]]) -> None:
    path.write_text(
        json.dumps(findings, indent=2, sort_keys=True, ensure_ascii=True) + "\n", encoding="utf-8"
    )


def write_review(
    path: Path, findings: list[dict[str, object]], named_signal_source: str = ""
) -> None:
    severity_counts = Counter(str(row["severity"]) for row in findings)
    check_counts = Counter(str(row["check_id"]) for row in findings)
    severity_check_counts = Counter(
        (str(row["severity"]), str(row["check_id"])) for row in findings
    )
    lines = [
        "# Schematic Verification",
        "",
        "Verification report generated from `.tmp/schematic-net-dry-run/net_candidates.json`.",
        "",
        "Default mode verifies the SVG dry-run plus DB/SSOT named-signal coverage.",
        "",
        "## Summary",
        "",
    ]
    if named_signal_source:
        lines.extend(["## SSOT Inputs", "", f"- named signals: `{named_signal_source}`", ""])
    for severity in ("hard_error", "needs_review", "allowed_exception", "info"):
        lines.append(f"- `{severity}`: {severity_counts.get(severity, 0)}")
    lines.extend(["", "## By Check", ""])
    for check_id, count in sorted(check_counts.items()):
        lines.append(f"- `{check_id}`: {count}")
    lines.extend(["", "## By Severity And Check", ""])
    for (severity, check_id), count in sorted(
        severity_check_counts.items(),
        key=lambda item: (
            SEVERITY_PRIORITY.get(item[0][0], 99),
            CHECK_PRIORITY.get(item[0][1], 999),
            item[0][1],
        ),
    ):
        lines.append(f"- `{severity}` `{check_id}`: {count}")
    lines.extend(["", "## Top Findings", ""])
    for row in findings[:80]:
        lines.append(
            f"- `{row['severity']}` `{row['check_id']}` `{row['object_type']}` "
            f"`{row['object_id']}`: {row['summary']}"
        )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def run(
    dry_run_dir: Path,
    out_dir: Path,
    exceptions_path: Path | None,
    named_signals_db: Path | None = DEFAULT_NAMED_SIGNALS_DB,
    named_signals_file: Path | None = None,
    schematic_svg: Path | None = DEFAULT_SCHEMATIC_SVG,
    require_net_label_assignment: bool = False,
) -> list[dict[str, object]]:
    payload = load_json(dry_run_dir / "net_candidates.json")
    exceptions = load_exceptions(exceptions_path)
    named_signals = load_named_signals_from_db(named_signals_db) | load_named_signals_from_file(
        named_signals_file
    )
    one_pin_allowlist = load_one_pin_allowlist_from_db(named_signals_db)
    unconnected_pin_allowlist = load_unconnected_pin_allowlist_from_db(named_signals_db)
    if schematic_svg:
        from tools import dry_run_extract_schematic_nets as schematic

        prepared_svg = schematic.prepare_extraction_input(
            schematic_svg,
            named_signals_db or schematic.DEFAULT_DB,
        )
        svg_signal_texts = named_signal_texts_found_in_svg(prepared_svg)
    else:
        svg_signal_texts = set()
    expected_connector_pins = load_connector_pin_sets(named_signals_db)
    expected_ic_pins = load_expected_ic_pins_from_db(named_signals_db)
    findings = run_checks(
        payload,
        named_signals,
        exceptions,
        svg_signal_texts=svg_signal_texts,
        require_net_label_assignment=require_net_label_assignment,
        expected_connector_pins_by_refdes=expected_connector_pins,
        expected_ic_pins_by_refdes=expected_ic_pins,
        one_pin_allowlist=one_pin_allowlist,
        unconnected_pin_allowlist=unconnected_pin_allowlist,
    )
    findings.sort(key=finding_sort_key)
    out_dir.mkdir(parents=True, exist_ok=True)
    write_csv(out_dir / "findings.csv", findings)
    write_json(out_dir / "findings.json", findings)
    named_signal_sources = []
    if named_signals_db:
        named_signal_sources.append(str(named_signals_db))
    if named_signals_file:
        named_signal_sources.append(str(named_signals_file))
    write_review(out_dir / "review.md", findings, ", ".join(named_signal_sources))
    return findings


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run-dir", type=Path, default=DEFAULT_DRY_RUN)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    parser.add_argument("--exceptions", type=Path, default=None)
    parser.add_argument(
        "--named-signals-db",
        type=Path,
        default=DEFAULT_NAMED_SIGNALS_DB,
        metavar="PATH",
        help=f"required-by-default SSOT DB for named-signal coverage, default: {DEFAULT_NAMED_SIGNALS_DB}",
    )
    parser.add_argument(
        "--named-signals-file",
        type=Path,
        default=None,
        metavar="PATH",
        help="optional newline-separated named-signal list for a separate coverage check",
    )
    parser.add_argument(
        "--schematic-svg",
        type=Path,
        default=DEFAULT_SCHEMATIC_SVG,
        metavar="PATH",
        help=f"SVG used for required named-signal text presence, default: {DEFAULT_SCHEMATIC_SVG}",
    )
    parser.add_argument(
        "--require-net-label-assignment",
        action="store_true",
        help="also require each named signal to appear as an extracted logical-net label; enable after pin/net extraction is stable",
    )
    args = parser.parse_args()
    findings = run(
        args.dry_run_dir,
        args.out_dir,
        args.exceptions,
        named_signals_db=args.named_signals_db,
        named_signals_file=args.named_signals_file,
        schematic_svg=args.schematic_svg,
        require_net_label_assignment=args.require_net_label_assignment,
    )
    severity_counts = Counter(str(row["severity"]) for row in findings)
    severity_check_counts = Counter(
        (str(row["severity"]), str(row["check_id"])) for row in findings
    )
    print(args.out_dir / "review.md")
    print(
        " ".join(
            f"{severity}={severity_counts.get(severity, 0)}"
            for severity in ("hard_error", "needs_review", "allowed_exception", "info")
        )
    )
    for (severity, check_id), count in sorted(
        severity_check_counts.items(),
        key=lambda item: (
            SEVERITY_PRIORITY.get(item[0][0], 99),
            CHECK_PRIORITY.get(item[0][1], 999),
            item[0][1],
        ),
    ):
        print(f"{count}\t{severity}\t{check_id}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
