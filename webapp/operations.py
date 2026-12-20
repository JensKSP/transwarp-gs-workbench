"""Mutation/import operations for TWGS Workbench."""

from __future__ import annotations

import csv
import json
from contextlib import closing
from pathlib import Path

from webapp.db import connect_db, init_db


REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SCHEMATIC_POSITION_DRY_RUN_JSON = (
    REPO_ROOT / ".tmp" / "schematic-position-dry-run" / "pin_coordinate_dry_run.json"
)


def photo_assignment_view_name(refdes: str, legacy_side: str) -> str:
    side = legacy_side.strip()
    if side in {"front", "front_exposed", "back"}:
        return side
    if side == "cache_board":
        return (
            "cache_board_back"
            if refdes.strip().upper() in {"H1", "H2", "H3"}
            else "cache_board_front"
        )
    raise ValueError(f"Unknown legacy photo side: {legacy_side}")


def import_component_photo_assignments(
    db_path: Path,
    csv_path: Path,
) -> dict[str, object]:
    init_db(db_path)
    if not csv_path.is_file():
        raise FileNotFoundError(f"Missing component photo assignment CSV: {csv_path}")

    inserted = 0
    updated = 0
    skipped_missing_components: list[str] = []
    skipped_missing_photos: list[str] = []
    with (
        closing(connect_db(db_path)) as conn,
        csv_path.open(newline="", encoding="utf-8") as handle,
    ):
        reader = csv.DictReader(handle, delimiter=";")
        for row in reader:
            if row.get("Status", "").strip() != "verified":
                continue
            refdes = row.get("Component", "").strip().upper()
            if not refdes:
                continue
            view_name = photo_assignment_view_name(refdes, row.get("Side", ""))
            component = conn.execute(
                "SELECT component_id FROM components WHERE refdes = ?",
                (refdes,),
            ).fetchone()
            if component is None:
                skipped_missing_components.append(refdes)
                continue
            photo = conn.execute(
                "SELECT photo_id FROM board_photos WHERE view_name = ?",
                (view_name,),
            ).fetchone()
            if photo is None:
                skipped_missing_photos.append(view_name)
                continue
            before = conn.total_changes
            conn.execute(
                """
                INSERT INTO component_photo_assignments(
                  component_id,
                  photo_id,
                  confidence,
                  source_kind,
                  status,
                  notes
                )
                VALUES (?, ?, 'confirmed', 'carryforward', 'active', ?)
                ON CONFLICT(component_id, photo_id) DO UPDATE SET
                  confidence = excluded.confidence,
                  source_kind = excluded.source_kind,
                  status = excluded.status,
                  notes = excluded.notes
                """,
                (
                    int(component["component_id"]),
                    int(photo["photo_id"]),
                    (
                        "Imported from rescued photo-location component/photo assignment; "
                        f"legacy side={row.get('Side', '')}; coordinates intentionally not imported."
                    ),
                ),
            )
            if conn.total_changes > before:
                if before == conn.total_changes - 1:
                    inserted += 1
                else:
                    updated += 1
        conn.commit()

    return {
        "ok": True,
        "inserted_or_updated": inserted + updated,
        "skipped_missing_components": sorted(set(skipped_missing_components)),
        "skipped_missing_photos": sorted(set(skipped_missing_photos)),
    }


def upsert_component_photo_position(db_path: Path, data: dict[str, object]) -> dict[str, object]:
    refdes = str(data.get("refdes", "")).strip().upper()
    photo_id = int(data.get("photo_id", 0))
    x = float(data.get("x", -1))
    y = float(data.get("y", -1))
    if not refdes:
        raise ValueError("refdes is required")
    if not (0.0 <= x <= 1.0 and 0.0 <= y <= 1.0):
        raise ValueError("x and y must be normalized values between 0.0 and 1.0")
    with closing(connect_db(db_path)) as conn:
        component = conn.execute(
            "SELECT component_id FROM components WHERE refdes = ?",
            (refdes,),
        ).fetchone()
        if component is None:
            raise ValueError(f"Unknown component: {refdes}")
        photo = conn.execute(
            "SELECT photo_id FROM board_photos WHERE photo_id = ?", (photo_id,)
        ).fetchone()
        if photo is None:
            raise ValueError(f"Unknown photo_id: {photo_id}")
        conn.execute(
            """
            INSERT INTO component_photo_positions(
              component_id,
              photo_id,
              x,
              y,
              confidence,
              source_kind,
              notes
            )
            VALUES (?, ?, ?, ?, 'confirmed', 'human', 'Set in TWGS Workbench photo viewer.')
            ON CONFLICT(component_id, photo_id) DO UPDATE SET
              x = excluded.x,
              y = excluded.y,
              confidence = excluded.confidence,
              source_kind = excluded.source_kind,
              notes = excluded.notes
            """,
            (int(component["component_id"]), photo_id, x, y),
        )
        conn.commit()
    return {"ok": True, "refdes": refdes, "photo_id": photo_id, "x": x, "y": y}


def delete_component_photo_position(db_path: Path, data: dict[str, object]) -> dict[str, object]:
    refdes = str(data.get("refdes", "")).strip().upper()
    photo_id = int(data.get("photo_id", 0))
    if not refdes:
        raise ValueError("refdes is required")
    with closing(connect_db(db_path)) as conn:
        component = conn.execute(
            "SELECT component_id FROM components WHERE refdes = ?",
            (refdes,),
        ).fetchone()
        if component is None:
            raise ValueError(f"Unknown component: {refdes}")
        result = conn.execute(
            """
            DELETE FROM component_photo_positions
            WHERE component_id = ?
              AND photo_id = ?
            """,
            (int(component["component_id"]), photo_id),
        )
        conn.commit()
    return {
        "ok": True,
        "refdes": refdes,
        "photo_id": photo_id,
        "deleted": result.rowcount,
    }


def upsert_component_pin1_orientation(db_path: Path, data: dict[str, object]) -> dict[str, object]:
    refdes = str(data.get("refdes", "")).strip().upper()
    reference_photo_id_raw = data.get("reference_photo_id")
    reference_photo_id = (
        int(reference_photo_id_raw) if reference_photo_id_raw not in (None, "") else None
    )
    horizontal = str(data.get("horizontal_position", "unknown")).strip()
    vertical = str(data.get("vertical_position", "unknown")).strip()
    direction = str(data.get("numbering_direction", "unknown")).strip()
    if not refdes:
        raise ValueError("refdes is required")
    with closing(connect_db(db_path)) as conn:
        component = conn.execute(
            "SELECT component_id FROM components WHERE refdes = ?",
            (refdes,),
        ).fetchone()
        if component is None:
            raise ValueError(f"Unknown component: {refdes}")
        if reference_photo_id is not None:
            photo = conn.execute(
                "SELECT photo_id FROM board_photos WHERE photo_id = ?",
                (reference_photo_id,),
            ).fetchone()
            if photo is None:
                raise ValueError(f"Unknown reference_photo_id: {reference_photo_id}")
        conn.execute(
            """
            INSERT INTO component_pin1_orientation(
              component_id,
              reference_photo_id,
              horizontal_position,
              vertical_position,
              numbering_direction,
              confidence,
              source_kind,
              notes
            )
            VALUES (?, ?, ?, ?, ?, 'confirmed', 'human', 'Set in TWGS Workbench photo viewer.')
            ON CONFLICT(component_id) DO UPDATE SET
              reference_photo_id = excluded.reference_photo_id,
              horizontal_position = excluded.horizontal_position,
              vertical_position = excluded.vertical_position,
              numbering_direction = excluded.numbering_direction,
              confidence = excluded.confidence,
              source_kind = excluded.source_kind,
              notes = excluded.notes
            """,
            (int(component["component_id"]), reference_photo_id, horizontal, vertical, direction),
        )
        conn.commit()
    return {
        "ok": True,
        "refdes": refdes,
        "reference_photo_id": reference_photo_id,
        "horizontal_position": horizontal,
        "vertical_position": vertical,
        "numbering_direction": direction,
    }


def schematic_page_id_for_workbench(conn) -> int:
    page = conn.execute(
        """
        SELECT schematic_page_id
        FROM schematic_pages
        ORDER BY page_number, schematic_page_id
        LIMIT 1
        """
    ).fetchone()
    if page is None:
        raise ValueError("No schematic page is registered in the database")
    return int(page["schematic_page_id"])


def load_schematic_pin_positions(
    dry_run_json: Path = DEFAULT_SCHEMATIC_POSITION_DRY_RUN_JSON,
) -> dict[str, object]:
    if not dry_run_json.is_file():
        return {
            "positions": [],
            "source": str(dry_run_json),
            "missing_source": True,
        }
    payload = json.loads(dry_run_json.read_text(encoding="utf-8"))
    raw_occurrences = payload.get("occurrences", [])
    if not isinstance(raw_occurrences, list):
        return {
            "positions": [],
            "source": str(dry_run_json),
            "missing_source": False,
        }

    by_refdes: dict[str, int] = {}
    positions: list[dict[str, object]] = []
    for row in raw_occurrences:
        if not isinstance(row, dict):
            continue
        refdes = str(row.get("refdes") or "").strip().upper()
        if not refdes:
            continue
        by_refdes[refdes] = by_refdes.get(refdes, 0) + 1
        occurrence_index = by_refdes[refdes]
        found_pins = row.get("found_pins") if isinstance(row.get("found_pins"), list) else []
        warnings = row.get("warnings") if isinstance(row.get("warnings"), list) else []
        for pin in found_pins:
            if not isinstance(pin, dict):
                continue
            pin_number = str(pin.get("pin_number") or "").strip()
            if not pin_number:
                continue
            try:
                x = float(pin["x"])
                y = float(pin["y"])
            except (KeyError, TypeError, ValueError):
                continue
            positions.append(
                {
                    "refdes": refdes,
                    "component_id": row.get("component_id"),
                    "unit": row.get("unit", ""),
                    "symbol_label": row.get("symbol_label", refdes),
                    "occurrence_index": occurrence_index,
                    "pin_number": pin_number,
                    "pin_label": pin.get("pin_label", ""),
                    "x": x,
                    "y": y,
                    "source": pin.get("source", ""),
                    "warnings": warnings,
                }
            )
    return {
        "positions": positions,
        "source": str(dry_run_json),
        "missing_source": False,
    }


def upsert_component_schematic_position(
    db_path: Path, data: dict[str, object]
) -> dict[str, object]:
    refdes = str(data.get("refdes", "")).strip().upper()
    occurrence_index = int(data.get("occurrence_index", 0))
    x = float(data.get("x", -1))
    y = float(data.get("y", -1))
    symbol_label = str(data.get("symbol_label", refdes)).strip()
    if not refdes:
        raise ValueError("refdes is required")
    if occurrence_index <= 0:
        raise ValueError("occurrence_index must be positive")
    if not (0.0 <= x <= 100000.0 and 0.0 <= y <= 100000.0):
        raise ValueError("x and y must be SVG coordinates")
    with closing(connect_db(db_path)) as conn:
        component = conn.execute(
            "SELECT component_id FROM components WHERE refdes = ?",
            (refdes,),
        ).fetchone()
        if component is None:
            raise ValueError(f"Unknown component: {refdes}")
        component_id = int(component["component_id"])
        schematic_page_id = schematic_page_id_for_workbench(conn)
        radius = float(data.get("marker_radius", 20) or 20)
        conn.execute(
            """
            INSERT INTO component_schematic_positions(
              component_id,
              schematic_page_id,
              occurrence_index,
              x,
              y,
              bbox_x1,
              bbox_y1,
              bbox_x2,
              bbox_y2,
              source_kind,
              confidence,
              notes
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'human', 'confirmed', ?)
            ON CONFLICT(component_id, schematic_page_id, occurrence_index) DO UPDATE SET
              x = excluded.x,
              y = excluded.y,
              bbox_x1 = excluded.bbox_x1,
              bbox_y1 = excluded.bbox_y1,
              bbox_x2 = excluded.bbox_x2,
              bbox_y2 = excluded.bbox_y2,
              source_kind = excluded.source_kind,
              confidence = excluded.confidence,
              notes = excluded.notes
            """,
            (
                component_id,
                schematic_page_id,
                occurrence_index,
                x,
                y,
                max(0.0, x - radius),
                max(0.0, y - radius),
                x + radius,
                y + radius,
                f"Set in TWGS Workbench schematic editor for {symbol_label}.",
            ),
        )
        conn.commit()
    return {
        "ok": True,
        "refdes": refdes,
        "occurrence_index": occurrence_index,
        "x": x,
        "y": y,
    }


def delete_component_schematic_position(
    db_path: Path, data: dict[str, object]
) -> dict[str, object]:
    refdes = str(data.get("refdes", "")).strip().upper()
    occurrence_index = int(data.get("occurrence_index", 0))
    if not refdes:
        raise ValueError("refdes is required")
    if occurrence_index <= 0:
        raise ValueError("occurrence_index must be positive")
    with closing(connect_db(db_path)) as conn:
        component = conn.execute(
            "SELECT component_id FROM components WHERE refdes = ?",
            (refdes,),
        ).fetchone()
        if component is None:
            raise ValueError(f"Unknown component: {refdes}")
        schematic_page_id = schematic_page_id_for_workbench(conn)
        result = conn.execute(
            """
            DELETE FROM component_schematic_positions
            WHERE component_id = ?
              AND schematic_page_id = ?
              AND occurrence_index = ?
            """,
            (int(component["component_id"]), schematic_page_id, occurrence_index),
        )
        conn.commit()
    return {
        "ok": True,
        "refdes": refdes,
        "occurrence_index": occurrence_index,
        "deleted": result.rowcount,
    }
