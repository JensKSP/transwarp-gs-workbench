#!/usr/bin/env python3
"""Derive photo pin coordinates from Pin 1 plus temporary opposite-pin clicks."""

from __future__ import annotations

import argparse
import csv
import json
import math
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


def pad_map_for_view(view: dict[str, Any]) -> dict[str, dict[str, Any]]:
    pads = view.get("transformed_pads") or view.get("pads") or []
    return {
        str(pad.get("pin_number")): pad
        for pad in pads
        if isinstance(pad, dict) and str(pad.get("pin_number") or "")
    }


def map_point_from_two_references(
    source_pin1: tuple[float, float],
    source_target: tuple[float, float],
    photo_pin1_px: tuple[float, float],
    photo_target_px: tuple[float, float],
    point: tuple[float, float],
) -> tuple[float, float]:
    source_dx = source_target[0] - source_pin1[0]
    source_dy = source_target[1] - source_pin1[1]
    photo_dx = photo_target_px[0] - photo_pin1_px[0]
    photo_dy = photo_target_px[1] - photo_pin1_px[1]
    source_length = math.hypot(source_dx, source_dy)
    photo_length = math.hypot(photo_dx, photo_dy)
    if source_length <= 0 or photo_length <= 0:
        raise ValueError("reference points must not overlap")
    scale = photo_length / source_length
    angle = math.atan2(photo_dy, photo_dx) - math.atan2(source_dy, source_dx)
    cos_value = math.cos(angle)
    sin_value = math.sin(angle)
    dx = point[0] - source_pin1[0]
    dy = point[1] - source_pin1[1]
    return (
        photo_pin1_px[0] + scale * (dx * cos_value - dy * sin_value),
        photo_pin1_px[1] + scale * (dx * sin_value + dy * cos_value),
    )


def derive_for_click(db_path: Path, click: dict[str, Any]) -> list[dict[str, Any]]:
    photo_id = int(app.number_value(click.get("photo_id"), 0))
    refdes = str(click.get("refdes") or "").strip().upper()
    target_pin_number = str(click.get("target_pin_number") or "").strip()
    photo = app.query_one(db_path, "SELECT * FROM v_board_photos WHERE photo_id = ?", [photo_id])
    component = app.component_by_refdes(db_path, refdes)
    if photo is None or component is None or not target_pin_number:
        return []
    pin1_position = app.query_one(
        db_path,
        """
        SELECT cppp.*
        FROM component_photo_pin1_positions AS cppp
        WHERE cppp.component_id = ? AND cppp.photo_id = ?
        """,
        [component["component_id"], photo_id],
    )
    if pin1_position is None:
        return []
    footprint = app.component_footprint_payload(db_path, refdes)
    if not footprint:
        return []
    view = app.photo_pin_clicker_view_for_photo(footprint, str(photo["view_name"]))
    if not view:
        return []
    pads = pad_map_for_view(view)
    pin1_pad = pads.get("1")
    target_pad = pads.get(target_pin_number)
    if not pin1_pad or not target_pad:
        return []

    width_px = float(photo["width_px"])
    height_px = float(photo["height_px"])
    photo_pin1_px = (
        float(pin1_position["x"]) * width_px,
        float(pin1_position["y"]) * height_px,
    )
    photo_target_px = (
        float(click["x"]) * width_px,
        float(click["y"]) * height_px,
    )
    source_pin1 = (float(pin1_pad["x"]), float(pin1_pad["y"]))
    source_target = (float(target_pad["x"]), float(target_pad["y"]))
    rows = []
    for pin_number, pad in sorted(pads.items(), key=lambda item: pin_sort_key(item[0])):
        x_px, y_px = map_point_from_two_references(
            source_pin1,
            source_target,
            photo_pin1_px,
            photo_target_px,
            (float(pad["x"]), float(pad["y"])),
        )
        rows.append(
            {
                "photo_id": photo_id,
                "view_name": photo["view_name"],
                "refdes": refdes,
                "pin_number": pin_number,
                "x": x_px / width_px,
                "y": y_px / height_px,
                "x_px": x_px,
                "y_px": y_px,
                "source_pin1_x": pin1_position["x"],
                "source_pin1_y": pin1_position["y"],
                "source_target_pin_number": target_pin_number,
                "source_target_x": click["x"],
                "source_target_y": click["y"],
                "footprint_view": view.get("view"),
                "derivation_method": "similarity_from_pin1_and_opposite_footprint_pad",
                "confidence": "working",
            }
        )
    return rows


def pin_sort_key(pin_number: str) -> tuple[int, int | str]:
    return (0, int(pin_number)) if pin_number.isdigit() else (1, pin_number)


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
        "--out-json", type=Path, default=ROOT / ".tmp" / "photo-pin-positions-derived.json"
    )
    parser.add_argument(
        "--out-csv", type=Path, default=ROOT / ".tmp" / "photo-pin-positions-derived.csv"
    )
    args = parser.parse_args()

    rows: list[dict[str, Any]] = []
    for click in load_clicks(args.clicks):
        rows.extend(derive_for_click(args.db, click))
    rows.sort(
        key=lambda row: (
            int(row["photo_id"]),
            str(row["refdes"]),
            pin_sort_key(str(row["pin_number"])),
        )
    )
    args.out_json.parent.mkdir(parents=True, exist_ok=True)
    args.out_json.write_text(json.dumps(rows, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    write_csv(args.out_csv, rows)
    print(f"derived {len(rows)} pin positions from {len(load_clicks(args.clicks))} clicks")
    print(args.out_json)
    print(args.out_csv)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
