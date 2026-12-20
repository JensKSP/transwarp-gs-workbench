#!/usr/bin/env python3
"""Promote a clean schematic dry-run into Workbench connection truth.

This tool is intentionally mechanical:

1. Re-run the schematic verifier against the dry-run payload.
2. Abort unless there are zero hard errors and zero review findings.
3. Deterministically replace Workbench nets/pin_truth with the dry-run result.

The dry-run extractor remains the algorithmic source for connectivity. This
tool only promotes a verifier-clean result into SQLite.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import sqlite3
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Iterable


REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools import verify_schematic_extraction as verify


DEFAULT_DB = REPO_ROOT / "webapp" / "data" / "TWGS_Workbench.sqlite"
DEFAULT_DRY_RUN = REPO_ROOT / ".tmp" / "schematic-net-dry-run"
DEFAULT_VERIFY_OUT = REPO_ROOT / ".tmp" / "schematic-verify-promote"
DEFAULT_OVERLAY_OUT = (
    REPO_ROOT / "webapp" / "assets" / "schematic" / "TWGS_schematic.net_overlay.svg"
)
SOURCE_OVERLAY = "schematic_net_overlay.svg"

PIN_OBJECT_RE = re.compile(r"^(.+)\.([^.]*)$")
PREFERRED_ALIAS_CANONICALS: tuple[tuple[str, frozenset[str]], ...] = (
    ("+5V", frozenset({"+5V", "VCC", "SLOT_+5V"})),
    ("GND", frozenset({"GND", "SLOT_GND"})),
    ("SLOT_INT_IN", frozenset({"SLOT_INT_IN", "SLOT_INT_OUT"})),
    ("SLOT_DMA_IN", frozenset({"SLOT_DMA_IN", "SLOT_DMA_OUT"})),
)


@dataclass(frozen=True)
class TargetNet:
    logical_net_id: str
    pins: tuple[str, ...]
    component_pin_ids: tuple[int, ...]
    labels: tuple[str, ...]
    rail_ties: tuple[str, ...]
    configuration_notes: tuple[str, ...]
    explicit_name: str | None
    name_source: str
    base_signal: str
    polarity: str
    net_class: str
    description: str
    notes: str


def natural_sort_key(value: object) -> tuple[object, ...]:
    return tuple(int(part) if part.isdigit() else part for part in re.split(r"(\d+)", str(value)))


def load_payload(dry_run_dir: Path) -> dict[str, object]:
    return json.loads((dry_run_dir / "net_candidates.json").read_text(encoding="utf-8"))


def require_clean_verification(
    db_path: Path, dry_run_dir: Path, verify_out_dir: Path
) -> Counter[str]:
    findings = verify.run(
        dry_run_dir=dry_run_dir,
        out_dir=verify_out_dir,
        exceptions_path=None,
        named_signals_db=db_path,
        named_signals_file=None,
        schematic_svg=verify.DEFAULT_SCHEMATIC_SVG,
        require_net_label_assignment=True,
    )
    counts = Counter(str(row.get("severity") or "") for row in findings)
    if counts.get("hard_error", 0) or counts.get("needs_review", 0):
        raise RuntimeError(
            "Refusing to promote schematic extraction with "
            f"hard_error={counts.get('hard_error', 0)} "
            f"needs_review={counts.get('needs_review', 0)}; see {verify_out_dir / 'review.md'}"
        )
    return counts


def load_component_pin_index(
    conn: sqlite3.Connection,
) -> tuple[dict[str, dict[str, int]], set[str]]:
    rows = conn.execute(
        """
        SELECT c.refdes, cp.pin_number, cp.component_pin_id
        FROM component_pins AS cp
        INNER JOIN components AS c ON c.component_id = cp.component_id
        WHERE c.status = 'active'
        ORDER BY c.refdes, cp.pin_number
        """
    ).fetchall()
    by_refdes: dict[str, dict[str, int]] = defaultdict(dict)
    refdes_set: set[str] = set()
    for refdes, pin_number, component_pin_id in rows:
        refdes_text = str(refdes)
        refdes_set.add(refdes_text)
        by_refdes[refdes_text][str(pin_number)] = int(component_pin_id)
    return dict(by_refdes), refdes_set


def resolve_refdes(display_refdes: str, refdes_set: set[str]) -> str:
    if display_refdes in refdes_set:
        return display_refdes
    candidate = display_refdes
    while len(candidate) > 1 and candidate[-1].isalpha():
        candidate = candidate[:-1]
        if candidate in refdes_set:
            return candidate
    return display_refdes


def resolve_pin_object(
    pin_object: str,
    pins_by_refdes: dict[str, dict[str, int]],
    refdes_set: set[str],
) -> int:
    match = PIN_OBJECT_RE.match(pin_object)
    if not match:
        raise RuntimeError(f"Cannot parse pin object id: {pin_object}")
    display_refdes, pin_number = match.groups()
    refdes = resolve_refdes(display_refdes, refdes_set)
    component_pin_id = pins_by_refdes.get(refdes, {}).get(pin_number)
    if component_pin_id is None:
        raise RuntimeError(f"Cannot map schematic pin {pin_object} to Workbench component_pins")
    return component_pin_id


def canonical_label(labels: Iterable[str]) -> str | None:
    unique = [label for label in dict.fromkeys(str(label) for label in labels if str(label))]
    if not unique:
        return None
    label_set = frozenset(unique)
    for preferred, family in PREFERRED_ALIAS_CANONICALS:
        if label_set <= family:
            return preferred
    return unique[0]


def explicit_name_for_labels(labels: Iterable[str]) -> str | None:
    label = canonical_label(labels)
    if not label:
        return None
    if "?" in label:
        return None
    return label


def polarity_for_name(name: str | None) -> tuple[str, str]:
    if not name:
        return ("", "normal")
    if name.startswith(("~", "/")):
        return (name[1:], "active_low")
    return (name, "normal")


def net_class_for_name(name: str | None) -> str:
    if not name:
        return "signal"
    if name in {"+5V", "VCC", "SLOT_+5V"}:
        return "power"
    if name in {"GND", "SLOT_GND"}:
        return "ground"
    if "PH2" in name or name.endswith("7M") or "CLK" in name:
        return "clock"
    if "RESET" in name:
        return "reset"
    if any(token in name for token in ("DMA", "IRQ", "NMI", "RW", "R/W", "RDY", "PAUSE")):
        return "control"
    return "signal"


def build_target_nets(
    payload: dict[str, object],
    pins_by_refdes: dict[str, dict[str, int]],
    refdes_set: set[str],
) -> tuple[TargetNet, ...]:
    target_nets: list[TargetNet] = []
    for raw_net in payload.get("logical_nets", []):
        if not isinstance(raw_net, dict):
            continue
        logical_net_id = str(raw_net.get("logical_net_id") or "")
        pins = tuple(str(pin) for pin in raw_net.get("pins", []) if str(pin))
        if not pins:
            continue
        labels = tuple(str(label) for label in raw_net.get("labels", []) if str(label))
        rail_ties = tuple(str(label) for label in raw_net.get("rail_ties", []) if str(label))
        configuration_notes = tuple(
            str(note) for note in raw_net.get("configuration_notes", []) if str(note)
        )
        explicit_name = explicit_name_for_labels(labels)
        base_signal, polarity = polarity_for_name(explicit_name)
        component_pin_ids = tuple(
            resolve_pin_object(pin, pins_by_refdes, refdes_set) for pin in pins
        )
        if len(component_pin_ids) != len(set(component_pin_ids)):
            raise RuntimeError(f"{logical_net_id} maps duplicate Workbench pins from {pins}")
        target_nets.append(
            TargetNet(
                logical_net_id=logical_net_id,
                pins=pins,
                component_pin_ids=component_pin_ids,
                labels=labels,
                rail_ties=rail_ties,
                configuration_notes=configuration_notes,
                explicit_name=explicit_name,
                name_source="schematic_label" if explicit_name else "generated",
                base_signal=base_signal,
                polarity=polarity,
                net_class=net_class_for_name(explicit_name),
                description=f"Promoted from verifier-clean schematic logical net {logical_net_id}.",
                notes=json.dumps(
                    {
                        "source": "tools/dry_run_extract_schematic_nets.py",
                        "logical_net_id": logical_net_id,
                        "labels": labels,
                        "rail_ties": rail_ties,
                        "configuration_notes": configuration_notes,
                    },
                    sort_keys=True,
                    ensure_ascii=True,
                ),
            )
        )
    target_nets.sort(key=lambda net: natural_sort_key(net.logical_net_id))
    return tuple(target_nets)


def load_no_connect_pin_ids(
    conn: sqlite3.Connection,
    pins_by_refdes: dict[str, dict[str, int]],
    refdes_set: set[str],
    payload: dict[str, object] | None = None,
) -> dict[str, int]:
    rows = conn.execute(
        """
        SELECT required_pin
        FROM schematic_unconnected_pin_allowlist
        WHERE status = 'active'
        ORDER BY required_pin
        """
    ).fetchall()
    no_connect_pins = {
        str(required_pin): resolve_pin_object(str(required_pin), pins_by_refdes, refdes_set)
        for (required_pin,) in rows
    }
    if payload:
        for pin in payload.get("pin_candidates", []):
            if not isinstance(pin, dict):
                continue
            if str(pin.get("source") or "") != "synthetic_nc_pin_from_db_label":
                continue
            pin_object = verify.pin_candidate_object_id(pin)
            no_connect_pins[pin_object] = resolve_pin_object(pin_object, pins_by_refdes, refdes_set)
    return no_connect_pins


def existing_net_ids_by_name(conn: sqlite3.Connection) -> dict[str, int]:
    rows = conn.execute(
        """
        SELECT explicit_name, net_id
        FROM nets
        WHERE explicit_name IS NOT NULL
        ORDER BY explicit_name
        """
    ).fetchall()
    return {str(explicit_name): int(net_id) for explicit_name, net_id in rows}


def existing_unnamed_net_ids_by_membership(conn: sqlite3.Connection) -> dict[frozenset[int], int]:
    """Map each unnamed net's connected-pin set to its net_id.

    Unnamed (`N$...`) nets have no stable name to match on, so a promote used to
    delete and re-create them with fresh net_ids every run. That silently cascaded
    away every understanding item attached to them. Pin membership is the stable
    identity: `pin_truth.component_pin_id` is a primary key, so the pin sets of two
    nets can never overlap and this mapping is unambiguous.
    """
    rows = conn.execute(
        """
        SELECT pin_truth.net_id, pin_truth.component_pin_id
        FROM pin_truth
        JOIN nets ON nets.net_id = pin_truth.net_id
        WHERE pin_truth.connectivity_state = 'connected'
          AND nets.explicit_name IS NULL
        ORDER BY pin_truth.net_id, pin_truth.component_pin_id
        """
    ).fetchall()
    members: dict[int, set[int]] = {}
    for net_id, component_pin_id in rows:
        members.setdefault(int(net_id), set()).add(int(component_pin_id))
    return {frozenset(pin_ids): net_id for net_id, pin_ids in members.items()}


def assign_net_ids(conn: sqlite3.Connection, target_nets: tuple[TargetNet, ...]) -> dict[str, int]:
    existing_by_name = existing_net_ids_by_name(conn)
    assigned: dict[str, int] = {}
    owner_by_net_id: dict[int, str] = {}

    for target in target_nets:
        name_net_id = existing_by_name.get(target.explicit_name or "")
        if name_net_id is None:
            continue
        if name_net_id in owner_by_net_id:
            raise RuntimeError(
                f"Existing net_id {name_net_id} would be assigned to both "
                f"{owner_by_net_id[name_net_id]} and {target.logical_net_id}"
            )
        assigned[target.logical_net_id] = name_net_id
        owner_by_net_id[name_net_id] = target.logical_net_id

    existing_by_membership = existing_unnamed_net_ids_by_membership(conn)
    for target in target_nets:
        if target.explicit_name or target.logical_net_id in assigned:
            continue
        membership_net_id = existing_by_membership.get(frozenset(target.component_pin_ids))
        if membership_net_id is None or membership_net_id in owner_by_net_id:
            continue
        assigned[target.logical_net_id] = membership_net_id
        owner_by_net_id[membership_net_id] = target.logical_net_id

    return assigned


def insert_new_net(conn: sqlite3.Connection, target: TargetNet) -> int:
    cursor = conn.execute(
        """
        INSERT INTO nets (
          name_source,
          explicit_name,
          base_signal,
          polarity,
          domain,
          net_class,
          status,
          description,
          notes
        )
        VALUES (?, ?, ?, ?, '', ?, 'active', ?, ?)
        """,
        (
            target.name_source,
            target.explicit_name,
            target.base_signal,
            target.polarity,
            target.net_class,
            target.description,
            target.notes,
        ),
    )
    return int(cursor.lastrowid)


def update_net(conn: sqlite3.Connection, net_id: int, target: TargetNet) -> None:
    conn.execute(
        """
        UPDATE nets
        SET
          name_source = ?,
          explicit_name = ?,
          base_signal = ?,
          polarity = ?,
          domain = '',
          net_class = ?,
          status = 'active',
          description = ?,
          notes = ?
        WHERE net_id = ?
        """,
        (
            target.name_source,
            target.explicit_name,
            target.base_signal,
            target.polarity,
            target.net_class,
            target.description,
            target.notes,
            net_id,
        ),
    )


def insert_net_names(conn: sqlite3.Connection, net_id: int, target: TargetNet) -> None:
    for label in target.labels:
        conn.execute(
            """
            INSERT OR IGNORE INTO net_names (
              net_id,
              name,
              name_type,
              confidence,
              status,
              notes
            )
            VALUES (?, ?, ?, 'confirmed', 'active', ?)
            """,
            (
                net_id,
                label,
                "schematic_label",
                f"Promoted from verifier-clean schematic logical net {target.logical_net_id}.",
            ),
        )


def clear_conflicting_explicit_names(
    conn: sqlite3.Connection,
    target_nets: tuple[TargetNet, ...],
    assigned_net_ids: dict[str, int],
) -> None:
    for target in target_nets:
        if not target.explicit_name:
            continue
        owner_net_id = assigned_net_ids.get(target.logical_net_id)
        if owner_net_id is None:
            conn.execute(
                """
                UPDATE nets
                SET name_source = 'generated',
                    explicit_name = NULL,
                    base_signal = '',
                    polarity = 'normal'
                WHERE explicit_name = ?
                """,
                (target.explicit_name,),
            )
        else:
            conn.execute(
                """
                UPDATE nets
                SET name_source = 'generated',
                    explicit_name = NULL,
                    base_signal = '',
                    polarity = 'normal'
                WHERE explicit_name = ?
                  AND net_id <> ?
                """,
                (target.explicit_name, owner_net_id),
            )


def promote(
    db_path: Path,
    dry_run_dir: Path,
    verify_out_dir: Path,
    overlay_out: Path | None,
) -> dict[str, object]:
    payload = load_payload(dry_run_dir)
    verification_counts = require_clean_verification(db_path, dry_run_dir, verify_out_dir)
    now = datetime.now().isoformat(timespec="seconds")

    with sqlite3.connect(db_path) as conn:
        conn.execute("PRAGMA foreign_keys = ON")
        pins_by_refdes, refdes_set = load_component_pin_index(conn)
        target_nets = build_target_nets(payload, pins_by_refdes, refdes_set)
        no_connect_pin_ids = load_no_connect_pin_ids(conn, pins_by_refdes, refdes_set, payload)
        connected_pin_ids = {
            component_pin_id
            for target in target_nets
            for component_pin_id in target.component_pin_ids
        }
        no_connect_ids = set(no_connect_pin_ids.values())
        connected_no_connect = connected_pin_ids & no_connect_ids
        if connected_no_connect:
            raise RuntimeError(
                f"Pins are both connected and no_connect in target data: {sorted(connected_no_connect)}"
            )

        assigned_net_ids = assign_net_ids(conn, target_nets)

        with conn:
            clear_conflicting_explicit_names(conn, target_nets, assigned_net_ids)

            for target in target_nets:
                if target.logical_net_id not in assigned_net_ids:
                    assigned_net_ids[target.logical_net_id] = insert_new_net(conn, target)
                update_net(conn, assigned_net_ids[target.logical_net_id], target)

            target_pin_to_net_id = {
                component_pin_id: assigned_net_ids[target.logical_net_id]
                for target in target_nets
                for component_pin_id in target.component_pin_ids
            }

            conn.execute("DELETE FROM pin_truth")
            conn.executemany(
                "DELETE FROM net_names WHERE net_id = ?",
                ((net_id,) for net_id in sorted(set(assigned_net_ids.values()))),
            )

            for target in target_nets:
                net_id = assigned_net_ids[target.logical_net_id]
                insert_net_names(conn, net_id, target)
                for component_pin_id in target.component_pin_ids:
                    if (
                        component_pin_id in target_pin_to_net_id
                        and component_pin_id in no_connect_ids
                    ):
                        raise RuntimeError(
                            f"Pin {component_pin_id} cannot be both connected and no_connect"
                        )
                    conn.execute(
                        """
                        INSERT INTO pin_truth (
                          component_pin_id,
                          connectivity_state,
                          net_id,
                          decided_at,
                          decided_by,
                          evidence_summary,
                          notes
                        )
                        VALUES (?, 'connected', ?, ?, 'schematic_svg_import', ?, ?)
                        ON CONFLICT (component_pin_id) DO UPDATE SET
                          connectivity_state = excluded.connectivity_state,
                          net_id = excluded.net_id,
                          decided_at = excluded.decided_at,
                          decided_by = excluded.decided_by,
                          evidence_summary = excluded.evidence_summary,
                          notes = excluded.notes
                        """,
                        (
                            component_pin_id,
                            net_id,
                            now,
                            f"Verifier-clean schematic import: {target.logical_net_id}",
                            json.dumps(
                                {"logical_net_id": target.logical_net_id, "pins": target.pins},
                                sort_keys=True,
                            ),
                        ),
                    )

            for pin_object, component_pin_id in no_connect_pin_ids.items():
                conn.execute(
                    """
                    INSERT INTO pin_truth (
                      component_pin_id,
                      connectivity_state,
                      net_id,
                      decided_at,
                      decided_by,
                      evidence_summary,
                      notes
                    )
                    VALUES (?, 'no_connect', NULL, ?, 'schematic_svg_import', ?, ?)
                    ON CONFLICT (component_pin_id) DO UPDATE SET
                      connectivity_state = excluded.connectivity_state,
                      net_id = excluded.net_id,
                      decided_at = excluded.decided_at,
                      decided_by = excluded.decided_by,
                      evidence_summary = excluded.evidence_summary,
                      notes = excluded.notes
                    """,
                    (
                        component_pin_id,
                        now,
                        f"Confirmed unconnected schematic pin: {pin_object}",
                        json.dumps(
                            {
                                "pin": pin_object,
                                "source": "schematic_unconnected_pin_allowlist_or_db_nc_label",
                            },
                            sort_keys=True,
                        ),
                    ),
                )

            assigned_ids = sorted(set(assigned_net_ids.values()))
            if assigned_ids:
                conn.execute(
                    """
                    CREATE TEMP TABLE IF NOT EXISTS promotion_assigned_net_ids (
                      net_id INTEGER PRIMARY KEY
                    )
                    """
                )
                conn.execute("DELETE FROM promotion_assigned_net_ids")
                conn.executemany(
                    "INSERT OR IGNORE INTO promotion_assigned_net_ids (net_id) VALUES (?)",
                    ((net_id,) for net_id in assigned_ids),
                )
                conn.execute(
                    """
                    DELETE FROM nets
                    WHERE net_id NOT IN (
                      SELECT net_id
                      FROM promotion_assigned_net_ids
                    )
                      AND net_id NOT IN (
                        SELECT DISTINCT net_id
                        FROM pin_truth
                        WHERE net_id IS NOT NULL
                      )
                    """
                )
                conn.execute("DELETE FROM promotion_assigned_net_ids")
            conn.execute(
                """
                INSERT INTO extraction_runs (
                  run_type,
                  tool_name,
                  tool_version,
                  started_at,
                  completed_at,
                  status,
                  parameters_json,
                  notes
                )
                VALUES (
                  'schematic_svg',
                  'tools/promote_schematic_dry_run_to_workbench.py',
                  '1',
                  ?,
                  ?,
                  'completed',
                  ?,
                  ?
                )
                """,
                (
                    now,
                    now,
                    json.dumps(
                        {
                            "dry_run_dir": str(
                                dry_run_dir.relative_to(REPO_ROOT)
                                if dry_run_dir.is_relative_to(REPO_ROOT)
                                else dry_run_dir
                            ),
                            "verify_out_dir": str(
                                verify_out_dir.relative_to(REPO_ROOT)
                                if verify_out_dir.is_relative_to(REPO_ROOT)
                                else verify_out_dir
                            ),
                            "target_net_count": len(target_nets),
                            "connected_pin_truth_count": len(target_pin_to_net_id),
                            "no_connect_pin_truth_count": len(no_connect_pin_ids),
                        },
                        sort_keys=True,
                    ),
                    "Mechanical promotion of verifier-clean schematic extraction to Workbench nets and pin_truth.",
                ),
            )

        net_count = conn.execute("SELECT COUNT(*) FROM nets").fetchone()[0]
        connected_count = conn.execute(
            "SELECT COUNT(*) FROM pin_truth WHERE connectivity_state = 'connected'"
        ).fetchone()[0]
        no_connect_count = conn.execute(
            "SELECT COUNT(*) FROM pin_truth WHERE connectivity_state = 'no_connect'"
        ).fetchone()[0]

    if overlay_out is not None:
        source_overlay = dry_run_dir / SOURCE_OVERLAY
        if not source_overlay.is_file():
            raise RuntimeError(f"Missing generated overlay: {source_overlay}")
        overlay_out.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source_overlay, overlay_out)

    return {
        "target_net_count": len(target_nets),
        "target_connected_pin_count": sum(len(target.component_pin_ids) for target in target_nets),
        "target_no_connect_pin_count": len(no_connect_pin_ids),
        "db_net_count": int(net_count),
        "db_connected_pin_truth_count": int(connected_count),
        "db_no_connect_pin_truth_count": int(no_connect_count),
        "verification_counts": dict(verification_counts),
        "overlay": str(overlay_out) if overlay_out is not None else "",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--dry-run-dir", type=Path, default=DEFAULT_DRY_RUN)
    parser.add_argument("--verify-out-dir", type=Path, default=DEFAULT_VERIFY_OUT)
    parser.add_argument("--overlay-out", type=Path, default=DEFAULT_OVERLAY_OUT)
    parser.add_argument("--no-overlay-copy", action="store_true")
    args = parser.parse_args()

    result = promote(
        db_path=args.db.resolve(),
        dry_run_dir=args.dry_run_dir.resolve(),
        verify_out_dir=args.verify_out_dir.resolve(),
        overlay_out=None if args.no_overlay_copy else args.overlay_out.resolve(),
    )
    for key, value in result.items():
        print(f"{key}={value}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
