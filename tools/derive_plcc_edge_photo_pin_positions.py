#!/usr/bin/env python3
"""Derive PLCC photo pin coordinates from eight clicked side-edge anchors."""

from __future__ import annotations

import argparse
import csv
import json
import math
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from webapp import app


SIDE_CONFIGS = {
    "top": {
        "start": "top_start",
        "end": "top_end",
        "along": lambda pad: float(pad["x"]),
        "across": lambda pad, outer: float(pad["y"]) - outer,
        "outer": lambda pads: min(float(pad["y"]) for pad in pads),
    },
    "right": {
        "start": "right_start",
        "end": "right_end",
        "along": lambda pad: float(pad["y"]),
        "across": lambda pad, outer: outer - float(pad["x"]),
        "outer": lambda pads: max(float(pad["x"]) for pad in pads),
    },
    "bottom": {
        "start": "bottom_start",
        "end": "bottom_end",
        "along": lambda pad: -float(pad["x"]),
        "across": lambda pad, outer: outer - float(pad["y"]),
        "outer": lambda pads: max(float(pad["y"]) for pad in pads),
    },
    "left": {
        "start": "left_start",
        "end": "left_end",
        "along": lambda pad: -float(pad["y"]),
        "across": lambda pad, outer: float(pad["x"]) - outer,
        "outer": lambda pads: min(float(pad["x"]) for pad in pads),
    },
}

U15_SOLDER_SIDE_ANCHOR_PINS = {
    "top_start": "40",
    "top_end": "6",
    "right_start": "7",
    "right_end": "17",
    "bottom_start": "18",
    "bottom_end": "28",
    "left_start": "29",
    "left_end": "39",
}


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


def click_key(row: dict[str, Any]) -> tuple[int, str, str]:
    return (
        int(app.number_value(row.get("photo_id"), 0)),
        str(row.get("refdes") or "").strip().upper(),
        str(row.get("footprint_view") or "").strip(),
    )


def grouped_clicks(
    clicks: list[dict[str, Any]],
) -> dict[tuple[int, str, str], dict[str, dict[str, Any]]]:
    groups: dict[tuple[int, str, str], dict[str, dict[str, Any]]] = defaultdict(dict)
    for row in clicks:
        point_key = str(row.get("point_key") or "")
        if point_key:
            groups[click_key(row)][point_key] = row
    return groups


def view_for_footprint(
    db_path: Path, refdes: str, photo_view_name: str, footprint_view: str
) -> dict[str, Any] | None:
    footprint = app.component_footprint_payload(db_path, refdes)
    if not footprint:
        return None
    for view in footprint.get("views", []):
        if isinstance(view, dict) and str(view.get("view") or "") == footprint_view:
            return view
    return app.photo_pin_clicker_view_for_photo(footprint, photo_view_name)


def unit_vector(start: tuple[float, float], end: tuple[float, float]) -> tuple[float, float, float]:
    dx = end[0] - start[0]
    dy = end[1] - start[1]
    length = math.hypot(dx, dy)
    if length <= 0:
        raise ValueError("side anchor points overlap")
    return dx / length, dy / length, length


def inward_normal(
    axis_unit: tuple[float, float],
    side_midpoint: tuple[float, float],
    package_center: tuple[float, float],
) -> tuple[float, float]:
    left_normal = (-axis_unit[1], axis_unit[0])
    right_normal = (axis_unit[1], -axis_unit[0])
    to_center = (package_center[0] - side_midpoint[0], package_center[1] - side_midpoint[1])
    left_dot = left_normal[0] * to_center[0] + left_normal[1] * to_center[1]
    right_dot = right_normal[0] * to_center[0] + right_normal[1] * to_center[1]
    return left_normal if left_dot >= right_dot else right_normal


def photo_point_from_side(
    pad: dict[str, Any],
    side_pads: list[dict[str, Any]],
    clicks_by_point: dict[str, dict[str, Any]],
    side: str,
    package_center: tuple[float, float],
) -> tuple[float, float]:
    config = SIDE_CONFIGS[side]
    start_click = clicks_by_point[str(config["start"])]
    end_click = clicks_by_point[str(config["end"])]
    start = (float(start_click["x"]), float(start_click["y"]))
    end = (float(end_click["x"]), float(end_click["y"]))
    axis_x, axis_y, side_length = unit_vector(start, end)
    axis_values = [config["along"](candidate) for candidate in side_pads]
    axis_min = min(axis_values)
    axis_max = max(axis_values)
    if axis_max <= axis_min:
        raise ValueError(f"{side} side has no usable footprint span")
    scale = side_length / (axis_max - axis_min)
    outer = config["outer"](side_pads)
    along = config["along"](pad) - axis_min
    across = config["across"](pad, outer)
    midpoint = ((start[0] + end[0]) / 2.0, (start[1] + end[1]) / 2.0)
    normal_x, normal_y = inward_normal((axis_x, axis_y), midpoint, package_center)
    return (
        start[0] + axis_x * along * scale + normal_x * across * scale,
        start[1] + axis_y * along * scale + normal_y * across * scale,
    )


def solve_linear_system(matrix: list[list[float]], vector: list[float]) -> list[float]:
    size = len(vector)
    augmented = [row[:] + [value] for row, value in zip(matrix, vector)]
    for pivot_index in range(size):
        pivot_row = max(
            range(pivot_index, size), key=lambda index: abs(augmented[index][pivot_index])
        )
        if abs(augmented[pivot_row][pivot_index]) <= 1e-12:
            raise ValueError("singular least-squares system")
        augmented[pivot_index], augmented[pivot_row] = augmented[pivot_row], augmented[pivot_index]
        pivot = augmented[pivot_index][pivot_index]
        augmented[pivot_index] = [value / pivot for value in augmented[pivot_index]]
        for row_index in range(size):
            if row_index == pivot_index:
                continue
            factor = augmented[row_index][pivot_index]
            if factor == 0.0:
                continue
            augmented[row_index] = [
                value - factor * pivot_value
                for value, pivot_value in zip(augmented[row_index], augmented[pivot_index])
            ]
    return [row[-1] for row in augmented]


def affine_from_points(
    source_points: list[tuple[float, float]],
    target_points: list[tuple[float, float]],
) -> tuple[float, float, float, float, float, float]:
    if len(source_points) != len(target_points) or len(source_points) < 4:
        raise ValueError("affine fitting needs at least four point pairs")
    normal = [[0.0 for _ in range(6)] for _ in range(6)]
    rhs = [0.0 for _ in range(6)]
    for (x, y), (u, v) in zip(source_points, target_points):
        rows = (
            ([x, y, 1.0, 0.0, 0.0, 0.0], u),
            ([0.0, 0.0, 0.0, x, y, 1.0], v),
        )
        for row, value in rows:
            for i, left in enumerate(row):
                rhs[i] += left * value
                for j, right in enumerate(row):
                    normal[i][j] += left * right
    solution = solve_linear_system(normal, rhs)
    return tuple(solution)  # type: ignore[return-value]


def apply_affine(
    transform: tuple[float, float, float, float, float, float], point: tuple[float, float]
) -> tuple[float, float]:
    x, y = point
    a, b, c, d, e, f = transform
    return a * x + b * y + c, d * x + e * y + f


def derive_u15_solder_socket_group(
    db_path: Path,
    key: tuple[int, str, str],
    clicks_by_point: dict[str, dict[str, Any]],
    pads: list[dict[str, Any]],
    photo: dict[str, Any],
) -> list[dict[str, Any]]:
    missing = sorted(set(U15_SOLDER_SIDE_ANCHOR_PINS) - set(clicks_by_point))
    if missing:
        raise ValueError(f"{key} is missing socket anchor clicks: {', '.join(missing)}")
    pads_by_pin = {str(pad["pin_number"]): pad for pad in pads}
    source_points = []
    target_points = []
    for point_key, pin_number in U15_SOLDER_SIDE_ANCHOR_PINS.items():
        pad = pads_by_pin.get(pin_number)
        if pad is None:
            raise ValueError(f"U15 solder-side footprint missing anchor pin {pin_number}")
        click = clicks_by_point[point_key]
        source_points.append((float(pad["x"]), float(pad["y"])))
        target_points.append((float(click["x"]), float(click["y"])))
    transform = affine_from_points(source_points, target_points)
    photo_id, refdes, footprint_view = key
    width_px = float(photo["width_px"])
    height_px = float(photo["height_px"])
    rows = []
    for pad in pads:
        x, y = apply_affine(transform, (float(pad["x"]), float(pad["y"])))
        rows.append(
            {
                "photo_id": photo_id,
                "view_name": photo["view_name"],
                "refdes": refdes,
                "pin_number": str(pad["pin_number"]),
                "side": "socket_footprint",
                "x": x,
                "y": y,
                "x_px": x * width_px,
                "y_px": y * height_px,
                "source_kind": "derived",
                "confidence": "high",
                "derivation_method": "plcc_socket_footprint_affine_121",
                "reference_pin_number": "socket_edge_anchors",
                "reference_x": None,
                "reference_y": None,
                "footprint_view": footprint_view,
                "notes": "Derived from eight PLCC socket side anchors using the agreed solder-side socket footprint map.",
            }
        )
    rows.sort(key=lambda row: pin_sort_key(str(row["pin_number"])))
    return rows


def derive_group(
    db_path: Path,
    key: tuple[int, str, str],
    clicks_by_point: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    missing = sorted(app.PLCC_EDGE_POINT_KEYS - set(clicks_by_point))
    if missing:
        raise ValueError(f"{key} is missing edge clicks: {', '.join(missing)}")
    photo_id, refdes, footprint_view = key
    photo = app.query_one(db_path, "SELECT * FROM v_board_photos WHERE photo_id = ?", [photo_id])
    if not photo:
        raise ValueError(f"unknown photo_id {photo_id}")
    view = view_for_footprint(db_path, refdes, str(photo["view_name"]), footprint_view)
    if not view:
        raise ValueError(f"no footprint view for {refdes} {footprint_view}")
    pads = [
        pad
        for pad in (view.get("transformed_pads") or view.get("pads") or [])
        if isinstance(pad, dict) and str(pad.get("pin_number") or "")
    ]
    if refdes == "U15" and footprint_view == "solder_side":
        return derive_u15_solder_socket_group(db_path, key, clicks_by_point, pads, photo)
    bounds = app.footprint_pad_bounds(pads)
    if bounds is None:
        return []
    pads_by_side: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for pad in pads:
        pads_by_side[app.footprint_pad_edge(pad, bounds)].append(pad)
    package_center = (
        sum(float(click["x"]) for click in clicks_by_point.values()) / len(clicks_by_point),
        sum(float(click["y"]) for click in clicks_by_point.values()) / len(clicks_by_point),
    )
    rows = []
    width_px = float(photo["width_px"])
    height_px = float(photo["height_px"])
    for side, side_pads in pads_by_side.items():
        if side not in SIDE_CONFIGS:
            continue
        for pad in side_pads:
            x, y = photo_point_from_side(pad, side_pads, clicks_by_point, side, package_center)
            rows.append(
                {
                    "photo_id": photo_id,
                    "view_name": photo["view_name"],
                    "refdes": refdes,
                    "pin_number": str(pad["pin_number"]),
                    "side": side,
                    "x": x,
                    "y": y,
                    "x_px": x * width_px,
                    "y_px": y * height_px,
                    "source_kind": "derived",
                    "confidence": "high",
                    "derivation_method": "plcc_edge_anchor_projection_120",
                    "reference_pin_number": "",
                    "reference_x": None,
                    "reference_y": None,
                    "footprint_view": footprint_view,
                    "notes": "Derived from eight PLCC side-edge anchor clicks.",
                }
            )
    rows.sort(key=lambda row: pin_sort_key(str(row["pin_number"])))
    return rows


def write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fields = [
        "photo_id",
        "view_name",
        "refdes",
        "pin_number",
        "side",
        "x",
        "y",
        "x_px",
        "y_px",
        "source_kind",
        "confidence",
        "derivation_method",
        "reference_pin_number",
        "reference_x",
        "reference_y",
        "footprint_view",
        "notes",
    ]
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", type=Path, default=app.DEFAULT_DB)
    parser.add_argument("--clicks", type=Path, default=app.PLCC_EDGE_CLICKER_SCRATCH)
    parser.add_argument(
        "--out-json",
        type=Path,
        default=ROOT / ".tmp" / "plcc-edge-photo-pin-positions-derived.json",
    )
    parser.add_argument(
        "--out-csv", type=Path, default=ROOT / ".tmp" / "plcc-edge-photo-pin-positions-derived.csv"
    )
    args = parser.parse_args()

    clicks = load_clicks(args.clicks)
    rows: list[dict[str, Any]] = []
    for key, clicks_by_point in sorted(grouped_clicks(clicks).items()):
        rows.extend(derive_group(args.db, key, clicks_by_point))
    rows.sort(
        key=lambda row: (
            int(row["photo_id"]),
            str(row["refdes"]),
            str(row["footprint_view"]),
            pin_sort_key(str(row["pin_number"])),
        )
    )
    args.out_json.parent.mkdir(parents=True, exist_ok=True)
    args.out_json.write_text(json.dumps(rows, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    write_csv(args.out_csv, rows)
    print(f"derived {len(rows)} PLCC pin positions from {len(grouped_clicks(clicks))} click groups")
    print(args.out_json)
    print(args.out_csv)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
