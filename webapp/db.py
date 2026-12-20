"""Database paths, migrations, and read helpers for TWGS Workbench."""

from __future__ import annotations

import sqlite3
from contextlib import closing
import os
from pathlib import Path

WEBAPP_ROOT = Path(__file__).resolve().parent
ASSETS_DIR = WEBAPP_ROOT / "assets"
DATA_DIR = WEBAPP_ROOT / "data"
SCHEMA_DIR = DATA_DIR / "schema"
DEFAULT_DB = DATA_DIR / "TWGS_Workbench.sqlite"


def env_truthy(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in {"1", "true", "yes", "on"}


def database_readonly() -> bool:
    return env_truthy("TWGS_DB_READONLY")


def connect_db(db_path: Path = DEFAULT_DB) -> sqlite3.Connection:
    if database_readonly():
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    else:
        conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def database_is_empty(conn: sqlite3.Connection) -> bool:
    row = conn.execute(
        """
        SELECT COUNT(*) AS count
        FROM sqlite_master
        WHERE type IN ('table', 'view', 'trigger', 'index')
          AND name NOT LIKE 'sqlite_%'
        """
    ).fetchone()
    return int(row["count"]) == 0


def schema_files() -> list[Path]:
    files = sorted(SCHEMA_DIR.glob("[0-9][0-9][0-9]_*.sql"))
    if not files:
        raise FileNotFoundError(f"Missing schema migrations in {SCHEMA_DIR}")
    return files


def applied_schema_versions(conn: sqlite3.Connection) -> set[str]:
    if database_is_empty(conn):
        return set()
    row = conn.execute(
        """
        SELECT COUNT(*) AS count
        FROM sqlite_master
        WHERE type = 'table'
          AND name = 'schema_migrations'
        """
    ).fetchone()
    if int(row["count"]) == 0:
        raise RuntimeError("Database is not empty but has no schema_migrations table")
    return {
        str(row["version"])
        for row in conn.execute("SELECT version FROM schema_migrations").fetchall()
    }


def init_db(db_path: Path = DEFAULT_DB) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with closing(connect_db(db_path)) as conn:
        applied = applied_schema_versions(conn)
        for schema_path in schema_files():
            version = schema_path.stem
            if version not in applied:
                conn.executescript(schema_path.read_text(encoding="utf-8"))
                applied.add(version)
        problems = conn.execute("PRAGMA foreign_key_check").fetchall()
        if problems:
            raise RuntimeError(f"Foreign key check failed: {problems}")


def query_rows(db_path: Path, sql: str, params: tuple[object, ...] = ()) -> list[dict[str, object]]:
    with closing(connect_db(db_path)) as conn:
        return [dict(row) for row in conn.execute(sql, params).fetchall()]


def query_one(db_path: Path, sql: str, params: tuple[object, ...] = ()) -> dict[str, object]:
    rows = query_rows(db_path, sql, params)
    return rows[0] if rows else {}


COUNT_QUERIES = {
    "source_artifacts": "SELECT COUNT(*) FROM source_artifacts",
    "suppliers": "SELECT COUNT(*) FROM suppliers",
    "components": "SELECT COUNT(*) FROM components",
    "component_types": "SELECT COUNT(*) FROM component_types",
    "component_type_datasheets": "SELECT COUNT(*) FROM component_type_datasheets",
    "component_type_supplier_parts": "SELECT COUNT(*) FROM component_type_supplier_parts",
    "component_type_pinouts": "SELECT COUNT(*) FROM component_type_pinouts",
    "component_type_pins": "SELECT COUNT(*) FROM component_type_pins",
    "component_type_pin_label_aliases": "SELECT COUNT(*) FROM component_type_pin_label_aliases",
    "component_supplier_parts": "SELECT COUNT(*) FROM component_supplier_parts",
    "component_pin1_orientation": "SELECT COUNT(*) FROM component_pin1_orientation",
    "component_socketing": "SELECT COUNT(*) FROM component_socketing",
    "board_photos": "SELECT COUNT(*) FROM board_photos",
    "component_photo_assignments": "SELECT COUNT(*) FROM component_photo_assignments",
    "component_photo_positions": "SELECT COUNT(*) FROM component_photo_positions",
    "component_photo_pin1_positions": "SELECT COUNT(*) FROM component_photo_pin1_positions",
    "component_photo_pin_positions": "SELECT COUNT(*) FROM component_photo_pin_positions",
    "component_photo_pin_calibrations": "SELECT COUNT(*) FROM component_photo_pin_calibrations",
    "component_pins": "SELECT COUNT(*) FROM component_pins",
    "nets": "SELECT COUNT(*) FROM nets",
    "evidence_items": "SELECT COUNT(*) FROM evidence_items",
    "pin_truth": "SELECT COUNT(*) FROM pin_truth",
    "buses": "SELECT COUNT(*) FROM buses",
    "connector_mates": "SELECT COUNT(*) FROM connector_mates",
    "connector_pin_mates": "SELECT COUNT(*) FROM connector_pin_mates",
    "board_instances": "SELECT COUNT(*) FROM board_instances",
    "understanding_subsystems": "SELECT COUNT(*) FROM understanding_subsystems",
    "understanding_items": "SELECT COUNT(*) FROM understanding_items",
    "understanding_evidence": "SELECT COUNT(*) FROM understanding_evidence",
}


def table_counts(db_path: Path) -> dict[str, int]:
    with closing(connect_db(db_path)) as conn:
        counts: dict[str, int] = {}
        for table, sql in COUNT_QUERIES.items():
            try:
                counts[table] = int(conn.execute(sql).fetchone()[0])
            except sqlite3.OperationalError as error:
                if "no such table" not in str(error).lower():
                    raise
                counts[table] = 0
        return counts


def display_path(path: Path) -> str:
    try:
        return str(path.relative_to(WEBAPP_ROOT))
    except ValueError:
        return path.name


def status_payload(db_path: Path = DEFAULT_DB) -> dict[str, object]:
    schema = query_one(
        db_path, "SELECT version, applied_at FROM schema_migrations ORDER BY version DESC LIMIT 1"
    )
    problems = query_rows(db_path, "PRAGMA foreign_key_check")
    return {
        "database": display_path(db_path),
        "schema": schema,
        "counts": table_counts(db_path),
        "foreign_key_ok": not problems,
        "foreign_key_problems": problems,
    }
