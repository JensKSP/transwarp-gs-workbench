#!/usr/bin/env python3
"""Derive R5 back-photo solder-side pin coordinates from endpoint clicks."""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from webapp import app


def load_clicks(path: Path) -> list[dict[str, Any]]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    if not isinstance(payload, list):
        raise SystemExit(f"{path} does not contain a JSON list")
    return [row for row in payload if isinstance(row, dict)]


def pin_sort_key(pin_number: str) -> tuple[int, int | str]:
    return (0, int(pin_number)) if pin_number.isdigit() else (1, pin_number)


def r5_endpoint_clicks(clicks: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    endpoints = {}
    for click in clicks:
        if int(app.number_value(click.get("photo_id"), 0)) != 3:
            continue
        if str(click.get("refdes") or "").strip().upper() != "R5":
            continue
        pin_number = str(click.get("target_pin_number") or "").strip()
        if pin_number in {"1", "10"}:
            endpoints[pin_number] = click
    return endpoints


def derive_rows(db_path: Path, clicks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    endpoints = r5_endpoint_clicks(clicks)
    missing = sorted({"1", "10"} - set(endpoints), key=pin_sort_key)
    if missing:
        raise SystemExit(f"missing R5 back-photo endpoint click(s): {', '.join(missing)}")
    photo = app.query_one(db_path, "SELECT * FROM v_board_photos WHERE photo_id = 3")
    if not photo:
        raise SystemExit("missing back photo_id 3")
    component = app.component_by_refdes(db_path, "R5")
    if component is None:
        raise SystemExit("missing R5 component")

    width_px = float(photo["width_px"])
    height_px = float(photo["height_px"])
    start = (float(endpoints["1"]["x"]), float(endpoints["1"]["y"]))
    end = (float(endpoints["10"]["x"]), float(endpoints["10"]["y"]))
    rows = []
    for pin_index in range(1, 11):
        t = (pin_index - 1) / 9.0
        x = start[0] + (end[0] - start[0]) * t
        y = start[1] + (end[1] - start[1]) * t
        rows.append(
            {
                "photo_id": 3,
                "view_name": photo["view_name"],
                "refdes": "R5",
                "pin_number": str(pin_index),
                "x": x,
                "y": y,
                "x_px": x * width_px,
                "y_px": y * height_px,
                "source_pin1_x": start[0],
                "source_pin1_y": start[1],
                "source_target_pin_number": "10",
                "source_target_x": end[0],
                "source_target_y": end[1],
                "footprint_view": "solder_side",
                "derivation_method": "r5_sip10_solder_endpoint_interpolation",
                "confidence": "high",
                "notes": "Derived from R5 solder-side endpoint pad clicks.",
            }
        )
    return rows


def write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fields = [
        "photo_id",
        "view_name",
        "refdes",
        "pin_number",
        "x",
        "y",
        "x_px",
        "y_px",
        "source_pin1_x",
        "source_pin1_y",
        "source_target_pin_number",
        "source_target_x",
        "source_target_y",
        "footprint_view",
        "derivation_method",
        "confidence",
        "notes",
    ]
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", type=Path, default=app.DEFAULT_DB)
    parser.add_argument("--clicks", type=Path, default=app.PHOTO_PIN_CLICKER_SCRATCH)
    parser.add_argument(
        "--out-json", type=Path, default=ROOT / ".tmp" / "r5-solder-side-photo-pins-derived.json"
    )
    parser.add_argument(
        "--out-csv", type=Path, default=ROOT / ".tmp" / "r5-solder-side-photo-pins-derived.csv"
    )
    args = parser.parse_args()

    rows = derive_rows(args.db, load_clicks(args.clicks))
    args.out_json.parent.mkdir(parents=True, exist_ok=True)
    args.out_json.write_text(json.dumps(rows, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    write_csv(args.out_csv, rows)
    print(f"derived {len(rows)} R5 solder-side pin positions from endpoint clicks")
    print(args.out_json)
    print(args.out_csv)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
