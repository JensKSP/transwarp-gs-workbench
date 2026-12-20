#!/usr/bin/env python3
"""Build a workbench from the editable catalog, schematic, photos and footprints."""

from __future__ import annotations

import argparse
import csv
from contextlib import closing
from io import BytesIO
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile

from PIL import Image
import resvg_py

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tools import build_footprint_artifacts, build_schematic_artifacts
from tools import promote_schematic_dry_run_to_workbench as connections
from tools.build_notices import build_notices
from tools.build_ic_markings import paint_ics, read_ink
from tools.build_photo_labels import clear_silkscreen, paint_labels
from tools.build_photo_traces import paint_traces
from tools.fetch_kicad_footprints import missing_footprints
from webapp import db

CATALOG = db.DATA_DIR / "catalog"
BOARD_PHOTOS = ROOT / "third-party/reactivemicro/photos"

# Source tables only. A matching SQLite schema alone does not make a local
# export suitable for the shared board model.
CATALOG_TABLES = frozenset({
    "board_photos",
    "board_understanding_details",
    "buses",
    "component_photo_assignments",
    "component_photo_pin1_positions",
    "component_photo_pin_calibrations",
    "component_photo_pin_positions",
    "component_photo_positions",
    "component_pin1_orientation",
    "component_pins",
    "component_schematic_positions",
    "component_socketing",
    "component_supplier_parts",
    "component_type_datasheets",
    "component_type_pin_label_aliases",
    "component_type_pinouts",
    "component_type_pins",
    "component_type_supplier_parts",
    "component_types",
    "component_understanding_details",
    "components",
    "datasheets",
    "named_signals",
    "net_ids",
    "net_understanding_details",
    "packages",
    "pin_understanding_details",
    "schematic_one_pin_net_allowlist",
    "schematic_pages",
    "schematic_unconnected_pin_allowlist",
    "source_artifacts",
    "subsystem_understanding_details",
    "suppliers",
    "understanding_evidence",
    "understanding_items",
    "understanding_subsystems",
})


def catalog_files(directory: Path) -> list[Path]:
    files = sorted(directory.glob("*.csv"))
    names = {path.stem for path in files}
    if names != CATALOG_TABLES:
        raise ValueError(
            f"Unexpected catalog tables: {sorted(names - CATALOG_TABLES)}, "
            f"missing: {sorted(CATALOG_TABLES - names)}"
        )
    if directory.is_symlink() or any(p.is_symlink() or not p.is_file() for p in files):
        raise ValueError("Catalog sources must be regular files in this checkout")
    return files


def check_reference_data(conn: sqlite3.Connection) -> None:
    """Reject records belonging to an individual repair session."""
    checks = {
        "board_instances": "board_key <> 'twgs'",
        "evidence_items": "1",
        "human_action_log": "1",
        "board_understanding_details": "known_good_baseline <> '' OR current_diagnostic_summary <> ''",
        "understanding_items": "source_kind = 'measurement_derived'",
        "understanding_evidence": "evidence_kind = 'measurement' OR entity_kind = 'diagnostic_note'",
        "source_artifacts": (
            "artifact_type IN ('measurement_protocol', 'carryforward_csv', 'carryforward_markdown')"
        ),
    }
    for table, condition in checks.items():
        if conn.execute(f"SELECT 1 FROM {table} WHERE {condition} LIMIT 1").fetchone():
            raise ValueError(f"Case-specific data in {table} cannot ship with the Workbench")


def load_net_ids(conn: sqlite3.Connection) -> None:
    """Preserve links from the notes to named nets and anonymous pin groups.

    Pin IDs identify unnamed nets and mark wired package pins labeled NC.
    The verifier replaces these provisional memberships with extracted connections.
    """
    with (CATALOG / "net_ids.csv").open(newline="", encoding="utf-8") as file:
        for row in csv.DictReader(file):
            name = row["name"] or None
            net_id = int(row["net_id"])
            conn.execute(
                "INSERT INTO nets(net_id, name_source, explicit_name) VALUES (?, ?, ?)",
                (net_id, "schematic_label" if name else "generated", name),
            )
            conn.executemany(
                "INSERT INTO pin_truth(component_pin_id, connectivity_state, net_id) "
                "VALUES (?, 'connected', ?)",
                ((int(pin), net_id) for pin in row["pin_ids"].split()),
            )


def load_catalog(path: Path) -> None:
    db.init_db(path)
    with closing(db.connect_db(path)) as conn, conn:
        conn.execute("BEGIN")
        # Catalog files are independent of the order of their foreign keys.
        conn.execute("PRAGMA defer_foreign_keys = ON")
        for file in catalog_files(CATALOG):
            if file.stem == "net_ids":
                continue
            with file.open(newline="", encoding="utf-8") as stream:
                rows = csv.reader(stream)
                header = next(rows)
                columns = dict(conn.execute(
                    "SELECT name, type FROM pragma_table_info(?) ORDER BY cid", (file.stem,)
                ))
                if not columns or header != list(columns):
                    raise ValueError(f"{file.name} does not match the database schema")
                # Parse coordinates in Python to preserve every digit on a CSV round trip.
                convert = [{"REAL": float, "INTEGER": int}.get(t, str) for t in columns.values()]
                params = ", ".join("?" for _ in columns)
                try:
                    conn.executemany(
                        f'INSERT INTO "{file.stem}" VALUES ({params})',
                        (
                            [None if cell == r"\N" else cast(cell)
                             for cell, cast in zip(row, convert, strict=True)]
                            for row in rows
                        ),
                    )
                except (ValueError, sqlite3.Error) as error:
                    raise ValueError(f"{file.name}, row {rows.line_num}: {error}") from error
        check_reference_data(conn)
        load_net_ids(conn)
        errors = conn.execute("PRAGMA foreign_key_check").fetchall()
        if errors:
            raise ValueError(f"Unresolved catalog references: {[tuple(row) for row in errors[:5]]}")


def build_board_photos(path: Path) -> None:
    """Keep the live viewer on complete images throughout a rebuild."""
    components = db.query_rows(path, "SELECT component_id, refdes, family_or_type, value_text FROM components")
    by_id = {row["component_id"]: row for row in components}
    photos = db.ASSETS_DIR / "photos"
    masks = read_ink(BOARD_PHOTOS, photos)
    # A browser can request the PNG while Pillow is still encoding rows.
    # Stage on the same filesystem so each replace is atomic.
    with tempfile.TemporaryDirectory(dir=photos) as temp:
        staging = Path(temp)
        render_board_photos(staging, photos, by_id, masks)
        for output in staging.iterdir():
            output.replace(photos / output.name)


def render_board_photos(staging: Path, photos: Path, by_id: dict, masks: dict) -> None:
    for photo in BOARD_PHOTOS.glob("*.jpg"):
        output = staging / photo.name
        shutil.copyfile(photo, output)
        with Image.open(photo.with_suffix(".png")) as image:
            if image.size != (2172, 724):
                raise ValueError(f"Recalibrate silkscreen boxes for {photo.name}")
            clear_silkscreen(image, photo.stem)
            paint_traces(image, photo.stem)
            paint_labels(image, photo.stem, by_id)
            paint_ics(image, photo.stem, by_id, masks)
            image.save(output.with_suffix(".png"))
    with Image.open(photos / "cache_board.png") as image:
        if image.size != (1557, 1010):
            raise ValueError("Recalibrate the cache board IC boxes")
        paint_ics(image, "cache_board", by_id, masks)
        image.save(staging / "cache_board_labeled.png")


def build_previews(path: Path) -> None:
    widget = db.ASSETS_DIR / "widget"
    widget.mkdir(exist_ok=True)
    photos = db.query_rows(path, """
        SELECT board, width_px, height_px, local_path
        FROM board_photos JOIN source_artifacts USING (source_artifact_id)
    """)
    for row in photos:
        photo = ROOT / row["local_path"]
        with Image.open(photo) as source:
            if source.size != (row["width_px"], row["height_px"]):
                raise ValueError(f"Check the dimensions and marker coordinates for {photo.name}")
            width = 2400 if row["board"] == "main" else 2200
            source.thumbnail((width, width), Image.Resampling.LANCZOS)
            source.convert("RGB").save(widget / f"{photo.stem}.widget.jpg", quality=86, optimize=True)
    # The overview shows the board behind its heading. Only large screens need the wide one.
    with Image.open(db.ASSETS_DIR / "photos" / "front.png") as source:
        source.convert("RGB").save(widget / "welcome-wide.jpg", quality=80, optimize=True)
        source.thumbnail((1400, 1400), Image.Resampling.LANCZOS)
        source.convert("RGB").save(widget / "welcome.jpg", quality=80, optimize=True)
    svg = db.ASSETS_DIR / "schematic" / "TWGS_schematic.runtime.svg"
    png = resvg_py.svg_to_bytes(svg_path=str(svg), width=2200, background="#ffffff")
    with Image.open(BytesIO(png)) as image:
        image.convert("RGB").save(widget / "TWGS_schematic.widget.jpg", quality=90, optimize=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--container", action="store_true", help="Include the Docker base image notices")
    args = parser.parse_args()
    missing = missing_footprints(ROOT / "third-party/kicad-footprints")
    if missing:
        raise FileNotFoundError(f"Missing KiCad sources: {', '.join(missing)}")
    # Keep the last working database until the new one passes verification.
    with tempfile.TemporaryDirectory(dir=db.DATA_DIR) as temp:
        path = Path(temp) / db.DEFAULT_DB.name
        load_catalog(path)
        print("Building schematic layers and search index", flush=True)
        build_schematic_artifacts.build_artifacts(db=path, force=True)
        subprocess.run(
            [sys.executable, "tools/dry_run_extract_schematic_nets.py", "--db-path", str(path)],
            cwd=ROOT, check=True,
        )
        result = connections.promote(
            path, connections.DEFAULT_DRY_RUN, connections.DEFAULT_VERIFY_OUT,
            connections.DEFAULT_OVERLAY_OUT,
        )
        print(f"Verified {result['db_net_count']} nets", flush=True)
        build_board_photos(path)
        build_previews(path)
        path.replace(db.DEFAULT_DB)
    artifact = build_footprint_artifacts.build_footprint_artifacts(
        db.DEFAULT_DB, build_footprint_artifacts.DEFAULT_OUTPUT
    )
    build_notices(db.ASSETS_DIR, container=args.container)
    print(f"Rendered {artifact['view_count']} footprint views")


if __name__ == "__main__":
    main()
