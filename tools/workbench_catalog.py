"""Read-only catalog helpers for Workbench SSOT data."""

from __future__ import annotations

import sqlite3
from collections import defaultdict
from pathlib import Path


def pin_number_sort_key(value: object) -> tuple[int, int, str]:
    text = str(value or "")
    if text.isdigit():
        return (0, int(text), text)
    return (1, 0, text)


def load_connector_pin_catalog(db_path: Path | None) -> dict[str, list[str]]:
    """Return active connector pins from the Workbench component_pins SSOT."""
    if not db_path or not db_path.is_file():
        return {}
    try:
        conn = sqlite3.connect(str(db_path))
        try:
            rows = conn.execute(
                """
                SELECT refdes, pin_number
                FROM v_connector_pin_catalog
                ORDER BY refdes, CAST(pin_number AS INTEGER), pin_number
                """
            ).fetchall()
        finally:
            conn.close()
    except sqlite3.Error:
        return {}

    pins_by_refdes: dict[str, list[str]] = defaultdict(list)
    for refdes, pin_number in rows:
        normalized_refdes = str(refdes or "").strip().upper()
        if normalized_refdes:
            pins_by_refdes[normalized_refdes].append(str(pin_number))
    return {
        refdes: sorted(set(pins), key=pin_number_sort_key)
        for refdes, pins in pins_by_refdes.items()
    }


def load_connector_pin_sets(db_path: Path | None) -> dict[str, set[str]]:
    return {refdes: set(pins) for refdes, pins in load_connector_pin_catalog(db_path).items()}
