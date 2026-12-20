from __future__ import annotations

import json
import os
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

from webapp import app
from webapp import db


DRY_RUN_LABEL_ALIASES = {
    "SLOT_+5V": "+5V",
    "SLOT_GND": "GND",
}


def load_current_dry_run() -> dict[str, object]:
    artifact = app.PROJECT_ROOT / ".tmp/schematic-net-dry-run/net_candidates.json"
    return json.loads(artifact.read_text(encoding="utf-8"))


def pin_label(pin: dict[str, object]) -> str:
    return f"{pin['refdes']}.{pin['pin_number']}"


class RestApiTest(unittest.TestCase):
    def api(self, path: str) -> dict[str, object]:
        payload, status = app.api_v1_payload(app.DEFAULT_DB, path)
        self.assertEqual(status, 200, payload)
        return payload

    def init_understanding_fixture_db(self) -> Path:
        tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(tmpdir.cleanup)
        db_path = Path(tmpdir.name) / "understanding.sqlite"
        db.init_db(db_path)
        with closing(app.connect_db(db_path)) as conn:
            component_id = conn.execute(
                """
                INSERT INTO components (refdes, category, family_or_type, value_text)
                VALUES ('U99', 'ic', '74F00', 'test logic')
                """
            ).lastrowid
            component_pin_id = conn.execute(
                """
                INSERT INTO component_pins (component_id, pin_number, pin_label)
                VALUES (?, '1', 'A')
                """,
                [component_id],
            ).lastrowid
            net_id = conn.execute(
                """
                INSERT INTO nets (
                  name_source,
                  explicit_name,
                  base_signal,
                  polarity,
                  domain,
                  net_class,
                  status
                )
                VALUES ('schematic_label', 'TEST_SIG', 'TEST_SIG', 'normal', 'test', 'control', 'active')
                """
            ).lastrowid
            conn.execute(
                """
                INSERT INTO pin_truth (component_pin_id, connectivity_state, net_id, decided_by)
                VALUES (?, 'connected', ?, 'test')
                """,
                [component_pin_id, net_id],
            )
            board_id = conn.execute(
                "SELECT board_id FROM board_instances WHERE board_key = 'twgs'"
            ).fetchone()["board_id"]
            board_understanding_id = conn.execute(
                """
                INSERT INTO understanding_items (
                  target_kind,
                  board_id,
                  title,
                  summary,
                  status,
                  confidence,
                  source_kind,
                  created_by
                )
                VALUES (
                  'board',
                  ?,
                  'Board architecture',
                  'Synthetic board-level interpretation.',
                  'human_confirmed',
                  'confirmed',
                  'human_entered',
                  'test'
                )
                """,
                [board_id],
            ).lastrowid
            conn.execute(
                """
                INSERT INTO board_understanding_details (understanding_id, purpose, simulation_scope)
                VALUES (?, 'Accelerate an Apple IIgs CPU path.', 'Synthetic simulation scope.')
                """,
                [board_understanding_id],
            )
            conn.execute(
                """
                INSERT INTO understanding_evidence (
                  understanding_id,
                  evidence_kind,
                  source_ref,
                  entity_kind,
                  entity_id,
                  summary,
                  support_level
                )
                VALUES (?, 'ssot', 'third-party/reactivemicro/schematic/TWGS_schematic.ssot.svg', 'board', 'twgs', 'Fixture evidence.', 'supports')
                """,
                [board_understanding_id],
            )
            component_understanding_id = conn.execute(
                """
                INSERT INTO understanding_items (
                  target_kind,
                  component_id,
                  title,
                  summary,
                  status,
                  confidence,
                  source_kind,
                  created_by
                )
                VALUES (
                  'component',
                  ?,
                  'Draft component role',
                  'Synthetic AI draft component interpretation.',
                  'ai_draft',
                  'medium',
                  'ai_inferred',
                  'test'
                )
                """,
                [component_id],
            ).lastrowid
            conn.execute(
                """
                INSERT INTO component_understanding_details (
                  understanding_id,
                  component_role,
                  expected_behavior
                )
                VALUES (?, 'test_gate', 'Toggles TEST_SIG in the fixture.')
                """,
                [component_understanding_id],
            )
            net_understanding_id = conn.execute(
                """
                INSERT INTO understanding_items (
                  target_kind,
                  net_id,
                  title,
                  summary,
                  status,
                  confidence,
                  source_kind,
                  created_by
                )
                VALUES (
                  'net',
                  ?,
                  'Test signal role',
                  'Synthetic confirmed net interpretation.',
                  'human_confirmed',
                  'high',
                  'schematic_derived',
                  'test'
                )
                """,
                [net_id],
            ).lastrowid
            conn.execute(
                """
                INSERT INTO net_understanding_details (
                  understanding_id,
                  signal_role,
                  measurement_expectation
                )
                VALUES (?, 'fixture_control', 'Should be visible as TEST_SIG.')
                """,
                [net_understanding_id],
            )
            conn.commit()
        return db_path

    def test_api_root_advertises_machine_readable_board_endpoints(self) -> None:
        payload = self.api("/api/v1")

        self.assertEqual(payload["version"], 1)
        self.assertEqual(payload["help"], "/api/v1/help")
        self.assertEqual(payload["openapi"], "/api/v1/openapi")
        self.assertIn("/api/v1/help", payload["endpoints"])
        self.assertIn("/api/v1/openapi", payload["endpoints"])
        self.assertIn("/api/v1/board", payload["endpoints"])
        self.assertIn("/api/v1/components/{refdes}/pins/{pin_number}", payload["endpoints"])
        self.assertIn("/api/v1/photo-pin-calibrations", payload["endpoints"])
        self.assertIn("/api/v1/visual-targets", payload["endpoints"])
        self.assertIn("/api/v1/netlist", payload["endpoints"])
        self.assertIn("/api/v1/buses", payload["endpoints"])
        self.assertIn("/api/v1/buses/{bus_name_or_alias}", payload["endpoints"])
        self.assertIn("/api/v1/swapability", payload["endpoints"])
        self.assertNotIn("/api/v1/nets/{net_id_or_name}/scope-samples", payload["endpoints"])

    def test_status_exposes_public_ai_connector_url_from_environment(self) -> None:
        with mock.patch.dict(
            os.environ,
            {
                "TWGS_PUBLIC_BASE_URL": "",
                "TWGS_PUBLIC_MCP_URL": "",
            },
        ):
            default_payload = app.app_status_payload(app.DEFAULT_DB)

        self.assertEqual(
            default_payload["ai_connector"]["public_base_url"],
            "http://127.0.0.1:8080",
        )
        self.assertEqual(
            default_payload["ai_connector"]["public_mcp_url"],
            "http://127.0.0.1:8080/mcp",
        )

        with mock.patch.dict(
            os.environ,
            {
                "TWGS_PUBLIC_BASE_URL": "https://workbench.example/",
                "TWGS_PUBLIC_MCP_URL": "",
            },
        ):
            payload = app.app_status_payload(app.DEFAULT_DB)

        self.assertEqual(
            payload["ai_connector"]["public_mcp_url"],
            "https://workbench.example/mcp",
        )
        self.assertEqual(payload["ai_connector"]["mcp_path"], "/mcp")

    def test_help_api_returns_complete_openapi_documentation(self) -> None:
        root = self.api("/api/v1")
        help_payload = self.api("/api/v1/help")
        openapi_payload = self.api("/api/v1/openapi")

        self.assertEqual(help_payload, openapi_payload)
        self.assertEqual(help_payload["openapi"], "3.1.0")
        self.assertEqual(help_payload["info"]["title"], "TWGS Workbench REST API")
        self.assertIn("x-agent-guidance", help_payload)
        self.assertTrue(
            any(
                "exactly one measurement at a time" in note
                for note in help_payload["x-agent-guidance"]
            )
        )
        self.assertTrue(
            any(
                "Do not ask the user to repeat measurements" in note and "baseline facts" in note
                for note in help_payload["x-agent-guidance"]
            )
        )
        self.assertIn("components", help_payload)
        self.assertIn("schemas", help_payload["components"])

        documented_paths = set(help_payload["paths"])
        endpoint_paths = {endpoint for endpoint in root["endpoints"] if "{" not in endpoint}
        self.assertTrue(endpoint_paths.issubset(documented_paths))
        self.assertIn("/api/v1/components/{refdes}", documented_paths)
        self.assertIn("/api/v1/components/{refdes}/footprint", documented_paths)
        self.assertIn("/api/v1/components/{refdes}/pins/{pin_number}", documented_paths)
        self.assertIn(
            "/api/v1/components/{refdes}/pins/{pin_number}/photo-positions", documented_paths
        )
        self.assertIn("/api/v1/photo-pin-calibrations", documented_paths)
        self.assertIn("/api/v1/nets/{net_id_or_name}", documented_paths)
        self.assertNotIn("/api/v1/nets/{net_id_or_name}/scope-samples", documented_paths)
        self.assertIn("/api/v1/buses", documented_paths)
        self.assertIn("/api/v1/buses/{bus_name_or_alias}", documented_paths)
        self.assertIn("/api/v1/understanding", documented_paths)
        self.assertIn("/api/v1/visual-targets", documented_paths)
        self.assertIn("/api/v1/swapability", documented_paths)
        self.assertIn("Netlist", help_payload["components"]["schemas"])
        self.assertIn("Bus", help_payload["components"]["schemas"])
        self.assertIn("ComponentFootprint", help_payload["components"]["schemas"])
        self.assertIn("ComponentPhotoPinPosition", help_payload["components"]["schemas"])
        self.assertIn("PhotoPinCalibration", help_payload["components"]["schemas"])
        self.assertIn("SwapabilityPayload", help_payload["components"]["schemas"])
        self.assertNotIn("NetScopeSamples", help_payload["components"]["schemas"])
        self.assertNotIn("NetScopeSample", help_payload["components"]["schemas"])
        self.assertIn("UnderstandingItem", help_payload["components"]["schemas"])
        self.assertIn("VisualTargets", help_payload["components"]["schemas"])

    def test_bus_api_resolves_natural_language_aliases(self) -> None:
        buses = self.api("/api/v1/buses")

        address_bus = next(bus for bus in buses["buses"] if bus["canonical_name"] == "A")
        self.assertEqual(address_bus["domain"], "address")
        self.assertEqual(address_bus["width"], 16)
        self.assertIn("internal address bus", address_bus["aliases"])
        self.assertIn("A0", address_bus["net_identifiers"])
        self.assertIn("A15", address_bus["net_identifiers"])

        alias_payload = self.api("/api/v1/buses/internal%20address%20bus")
        self.assertEqual(alias_payload["bus"]["canonical_name"], "A")
        self.assertEqual(alias_payload["bus"]["net_identifiers"], address_bus["net_identifiers"])

    def test_net_scope_samples_api_is_not_exposed(self) -> None:
        payload, status = app.api_v1_payload(app.DEFAULT_DB, "/api/v1/nets/CPU_PH2/scope-samples")

        self.assertEqual(status, 404)
        self.assertEqual(payload["error"], "not found")

    def test_understanding_api_exposes_confirmed_rows_and_optional_drafts(self) -> None:
        db_path = self.init_understanding_fixture_db()

        board_payload, board_status = app.api_v1_payload(db_path, "/api/v1/board/understanding")
        self.assertEqual(board_status, 200, board_payload)
        self.assertEqual(board_payload["schema"], "twgs-understanding-v1")
        self.assertEqual(board_payload["understanding"][0]["title"], "Board architecture")
        self.assertEqual(
            board_payload["understanding"][0]["detail"]["purpose"],
            "Accelerate an Apple IIgs CPU path.",
        )
        self.assertEqual(board_payload["understanding"][0]["evidence"][0]["evidence_kind"], "ssot")

        default_component, default_status = app.api_v1_payload(
            db_path,
            "/api/v1/components/U99/understanding",
        )
        self.assertEqual(default_status, 200, default_component)
        self.assertEqual(default_component["understanding"], [])

        draft_component, draft_status = app.api_v1_payload(
            db_path,
            "/api/v1/components/U99/understanding?include_drafts=1",
        )
        self.assertEqual(draft_status, 200, draft_component)
        self.assertEqual(draft_component["understanding"][0]["title"], "Draft component role")
        self.assertEqual(
            draft_component["understanding"][0]["detail"]["component_role"], "test_gate"
        )

        net_payload, net_status = app.api_v1_payload(db_path, "/api/v1/nets/TEST_SIG")
        self.assertEqual(net_status, 200, net_payload)
        self.assertEqual(net_payload["net"]["understanding"][0]["title"], "Test signal role")
        self.assertEqual(
            net_payload["net"]["understanding"][0]["detail"]["signal_role"], "fixture_control"
        )

    def test_seeded_understanding_covers_every_active_component_and_net(self) -> None:
        with closing(app.connect_db(app.DEFAULT_DB)) as conn:
            missing_components = [
                row["refdes"]
                for row in conn.execute(
                    """
                    SELECT c.refdes
                    FROM components AS c
                    WHERE c.status = 'active'
                      AND NOT EXISTS (
                        SELECT 1
                        FROM v_understanding_items_current AS ui
                        WHERE
                          ui.target_kind = 'component'
                          AND ui.component_id = c.component_id
                      )
                    ORDER BY c.refdes
                    """
                ).fetchall()
            ]
            missing_nets = [
                row["canonical_name"]
                for row in conn.execute(
                    """
                    SELECT dn.canonical_name
                    FROM nets AS n
                    INNER JOIN v_net_display_names AS dn
                      ON dn.net_id = n.net_id
                    WHERE n.status = 'active'
                      AND NOT EXISTS (
                        SELECT 1
                        FROM v_understanding_items_current AS ui
                        WHERE
                          ui.target_kind = 'net'
                          AND ui.net_id = n.net_id
                      )
                    ORDER BY dn.canonical_name
                    """
                ).fetchall()
            ]

        self.assertEqual(missing_components, [])
        self.assertEqual(missing_nets, [])

    def test_capacitor_only_rail_tied_nets_display_as_rail_tails(self) -> None:
        nets = app.net_rows_with_participants(app.DEFAULT_DB, include_understanding=False)
        # Unnamed (N$...) net_ids are re-keyed by every schematic promote, so
        # select the capacitor tail by its stable generated name instead.
        tail = next(
            net for net in nets if str(net["technical_name"]).startswith("N$C1_1__C2_1")
        )

        self.assertTrue(tail["rail_tail"])
        self.assertEqual(tail["rail_tail_kind"], "capacitor_only")
        self.assertEqual(tail["rail_tail_label"], "+5V")
        self.assertEqual(tail["display_net_class"], "power")
        self.assertEqual(tail["display_name"], "+5V capacitor tail (main board, 29 pins)")
        self.assertEqual(tail["technical_name"], tail["canonical_name"])
        self.assertTrue(str(tail["technical_name"]).startswith("N$C1_1__C2_1"))

    def test_bus_family_net_understanding_is_bit_specific(self) -> None:
        expectations = {
            "A0": "bit 0 of the A0-A15 local address bus",
            "A1": "bit 1 of the A0-A15 local address bus",
            "D0": "bit 0 of the D0-D7 local data bus",
            "D1": "bit 1 of the D0-D7 local data bus",
            "AS1": "bit 1 of the AS0-AS15 staged address bus",
            "DS1": "bit 1 of the DS0-DS7 staged data bus",
            "GS_A1": "bit 1 of the GS_A0-GS_A15 host address bus",
            "GS_D1": "bit 1 of the GS_D0-GS_D7 host data bus",
            "TAG-BL1": "bit 1 of the TAG-BL0-TAG-BL7 cache tag byte-lane bus",
            "FPGA_O13": "numbered FPGA glue output 13",
        }

        for net_name, expected_summary in expectations.items():
            with self.subTest(net_name=net_name):
                payload, status = app.api_v1_payload(
                    app.DEFAULT_DB,
                    f"/api/v1/understanding?target=net:{net_name}&include_drafts=1",
                )
                self.assertEqual(status, 200, payload)
                text = " ".join(
                    f"{row['title']} {row['summary']}" for row in payload["understanding"]
                )
                self.assertIn(expected_summary, text)
                self.assertNotIn("Representative family row", text)

    def test_backfilled_understanding_rows_do_not_expose_placeholder_language(self) -> None:
        banned_phrases = [
            "not yet",
            "replace this coverage row",
            "unreviewed",
            "black-boxed",
            "black-box logic",
            "coverage row",
        ]
        bad_rows: list[str] = []

        with closing(app.connect_db(app.DEFAULT_DB)) as conn:
            rows = conn.execute(
                """
                SELECT
                  ui.target_ref,
                  ui.title,
                  ui.summary,
                  ui.details,
                  ui.notes,
                  COALESCE(cud.component_role, '') AS component_role,
                  COALESCE(cud.board_specific_function, '') AS board_specific_function,
                  COALESCE(cud.open_questions, nud.open_questions, '') AS open_questions,
                  COALESCE(nud.expected_behavior, '') AS net_expected_behavior,
                  COALESCE(nud.simulation_signal_hint, '') AS net_simulation_signal_hint
                FROM v_understanding_items_current AS ui
                LEFT JOIN component_understanding_details AS cud
                  ON cud.understanding_id = ui.understanding_id
                LEFT JOIN net_understanding_details AS nud
                  ON nud.understanding_id = ui.understanding_id
                WHERE ui.source_kind = 'ai_inferred'
                ORDER BY ui.target_ref
                """
            ).fetchall()

        for row in rows:
            row_text = " ".join(str(value) for value in dict(row).values()).lower()
            for phrase in banned_phrases:
                if phrase in row_text:
                    bad_rows.append(f"{row['target_ref']}: {phrase}")
            if row["open_questions"]:
                bad_rows.append(f"{row['target_ref']}: open_questions should be blank")

        self.assertEqual(bad_rows, [])

    def test_row_level_open_questions_are_reserved_for_board_summary(self) -> None:
        with closing(app.connect_db(app.DEFAULT_DB)) as conn:
            noisy_rows = [
                row["target_ref"]
                for row in conn.execute(
                    """
                    SELECT ui.target_ref
                    FROM v_understanding_items_current AS ui
                    LEFT JOIN component_understanding_details AS cud
                      ON cud.understanding_id = ui.understanding_id
                    LEFT JOIN net_understanding_details AS nud
                      ON nud.understanding_id = ui.understanding_id
                    LEFT JOIN subsystem_understanding_details AS sud
                      ON sud.understanding_id = ui.understanding_id
                    LEFT JOIN pin_understanding_details AS pud
                      ON pud.understanding_id = ui.understanding_id
                    WHERE
                      ui.target_kind <> 'board'
                      AND COALESCE(
                        cud.open_questions,
                        nud.open_questions,
                        sud.open_questions,
                        pud.open_questions,
                        ''
                      ) <> ''
                    ORDER BY ui.target_ref
                    """
                ).fetchall()
            ]

        self.assertEqual(noisy_rows, [])

    def test_app_data_does_not_expose_case_specific_repair_history(self) -> None:
        banned_phrases = [
            "00_diagnostics",
            "diagnostics/physical",
            "current diagnostic",
            "current lead",
            "was replaced",
            "replaced and",
            "physical card",
            "my card",
            "diagnostic ssot",
            "suspicious",
        ]
        hits: list[str] = []

        with closing(app.connect_db(app.DEFAULT_DB)) as conn:
            tables = [
                row["name"]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name"
                ).fetchall()
            ]
            for table in tables:
                columns = [
                    row
                    for row in conn.execute(f"PRAGMA table_info({table})").fetchall()
                    if str(row["type"]).upper().startswith("TEXT")
                ]
                for column in columns:
                    column_name = column["name"]
                    where = " OR ".join(
                        f"LOWER({column_name}) LIKE ?" for _phrase in banned_phrases
                    )
                    params = [f"%{phrase}%" for phrase in banned_phrases]
                    count = conn.execute(
                        f"SELECT COUNT(*) AS count FROM {table} WHERE {where}",
                        params,
                    ).fetchone()["count"]
                    if count:
                        hits.append(f"{table}.{column_name}: {count}")

        self.assertEqual(hits, [])

    def test_readme_points_to_rest_help_api(self) -> None:
        guidance = Path("README.md").read_text(encoding="utf-8")

        self.assertIn("GET /api/v1/help", guidance)
        self.assertIn("GET /api/v1/openapi", guidance)
        self.assertIn("OpenAPI", guidance)

    def test_component_pin_api_returns_net_and_same_net_connections(self) -> None:
        payload = self.api("/api/v1/components/U20/pins/13")

        self.assertEqual(payload["pin"]["refdes"], "U20")
        self.assertEqual(payload["pin"]["pin_number"], "13")
        self.assertEqual(payload["pin"]["net_display_name"], "DS1")
        self.assertEqual(payload["net"]["display_name"], "DS1")
        self.assertIn("U57.13", {pin_label(pin) for pin in payload["connections"]})
        self.assertIn("U58.13", {pin_label(pin) for pin in payload["connections"]})
        self.assertIn("photo_positions", payload)

    def test_power_rail_metadata_and_aggregate_queries_include_j1(self) -> None:
        gnd_pin = self.api("/api/v1/components/J1/pins/40")
        self.assertEqual(gnd_pin["pin"]["net_display_name"], "GND")
        self.assertEqual(gnd_pin["pin"]["net_technical_name"], "N$J1_40")
        self.assertEqual(gnd_pin["pin"]["power_rails"], ["GND"])
        self.assertTrue(gnd_pin["pin"]["connected_to_gnd"])
        self.assertFalse(gnd_pin["pin"]["connected_to_5v"])
        self.assertEqual(gnd_pin["net"]["rail_ties"], ["GND"])

        power_pin = self.api("/api/v1/components/J1/pins/3")
        self.assertEqual(power_pin["pin"]["net_display_name"], "+5V")
        self.assertEqual(power_pin["pin"]["power_rail"], "+5V")
        self.assertTrue(power_pin["pin"]["connected_to_5v"])
        self.assertFalse(power_pin["pin"]["connected_to_gnd"])

        signal_pin = self.api("/api/v1/components/J1/pins/39")
        self.assertEqual(signal_pin["pin"]["power_rails"], [])
        self.assertFalse(signal_pin["pin"]["connected_to_gnd"])
        self.assertFalse(signal_pin["pin"]["connected_to_5v"])

        gnd = self.api("/api/v1/power-rails/GND")["power_rail"]
        self.assertEqual(gnd["rail"], "GND")
        self.assertIn("J1.40", gnd["pins"])
        self.assertNotIn("J1.3", gnd["pins"])
        j1_40 = next(row for row in gnd["participant_rows"] if pin_label(row) == "J1.40")
        self.assertEqual(j1_40["local_net_technical_name"], "N$J1_40")
        self.assertTrue(j1_40["connected_to_gnd"])

        plus5 = self.api("/api/v1/power-rails/VCC")["power_rail"]
        self.assertEqual(plus5["rail"], "+5V")
        self.assertIn("J1.3", plus5["pins"])
        self.assertNotIn("J1.40", plus5["pins"])

        net_alias = self.api("/api/v1/nets/GND")
        self.assertEqual(net_alias["power_rail"]["rail"], "GND")

    def test_unknown_power_rail_returns_not_found(self) -> None:
        payload, status = app.api_v1_payload(app.DEFAULT_DB, "/api/v1/power-rails/NO_SUCH_RAIL")
        self.assertEqual(status, 404)
        self.assertEqual(payload["error"], "power rail not found")

    def test_component_pin_photo_positions_api_returns_reviewed_photo_coordinates(self) -> None:
        payload = self.api("/api/v1/components/U15/pins/23/photo-positions")

        self.assertEqual(payload["schema"], "twgs-component-photo-pin-positions-v1")
        self.assertEqual(payload["refdes"], "U15")
        self.assertEqual(payload["pin_number"], "23")
        positions = payload["positions"]
        self.assertGreaterEqual(len(positions), 2)
        self.assertTrue(any(row["view_name"] == "front" for row in positions))
        self.assertIn("calibrations", payload)
        front = next(row for row in positions if row["view_name"] == "front")
        self.assertEqual(front["source_kind"], "derived")
        self.assertEqual(front["confidence"], "high")
        self.assertIn("plcc_edge_anchor_projection_120", front["derivation_method"])
        self.assertEqual(front["reference_pin_number"], "edge_anchors")
        self.assertGreater(float(front["x"]), 0.0)
        self.assertLess(float(front["x"]), 1.0)
        self.assertGreater(float(front["y"]), 0.0)
        self.assertLess(float(front["y"]), 1.0)
        calibration = next(
            row
            for row in payload["calibrations"]
            if row["view_name"] == "front" and row["footprint_view"] == "component_side"
        )
        self.assertEqual(calibration["projection_method"], "plcc_rectangular_body_projection_116")
        self.assertEqual(calibration["reference_pin"]["pin_number"], "23")
        self.assertEqual(calibration["pad_geometry"]["photo_pin_shape"], "lead_ring")
        self.assertEqual(calibration["side_pin_counts"]["top"], 11)
        self.assertGreater(
            float(calibration["body_box"]["x2"]), float(calibration["body_box"]["x1"])
        )

    def test_u15_solder_side_photo_position_uses_socket_footprint_map(self) -> None:
        payload = self.api("/api/v1/components/U15/pins/24/photo-positions")

        row = next(
            row
            for row in payload["positions"]
            if row["view_name"] == "back" and row["footprint_view"] == "solder_side"
        )
        self.assertEqual(row["source_kind"], "derived")
        self.assertEqual(row["confidence"], "high")
        self.assertIn("plcc_socket_footprint_affine_121", row["derivation_method"])
        self.assertEqual(row["reference_pin_number"], "socket_edge_anchors")
        self.assertGreater(float(row["x"]), 0.0)
        self.assertLess(float(row["x"]), 1.0)
        self.assertGreater(float(row["y"]), 0.0)
        self.assertLess(float(row["y"]), 1.0)

    def test_photo_pin_calibrations_api_exposes_plcc_reference_anchors(self) -> None:
        payload = self.api("/api/v1/photo-pin-calibrations?component=U15")

        self.assertEqual(payload["schema"], "twgs-photo-pin-calibrations-v1")
        self.assertEqual(payload["query"]["refdes"], "U15")
        rows = {(row["view_name"], row["footprint_view"]): row for row in payload["calibrations"]}
        self.assertIn(("front", "component_side"), rows)
        self.assertIn(("front_exposed", "component_side"), rows)
        self.assertIn(("back", "solder_side"), rows)
        self.assertEqual(rows[("front", "component_side")]["reference_pin"]["pin_number"], "23")
        self.assertEqual(rows[("back", "solder_side")]["reference_pin"]["pin_number"], "24")
        self.assertEqual(rows[("back", "solder_side")]["package_footprint"], "PLCC-44_THT-Socket")
        self.assertEqual(rows[("back", "solder_side")]["pad_geometry"]["rows_per_side"], 2)

        u64 = self.api("/api/v1/photo-pin-calibrations?component=U64")
        self.assertEqual(len(u64["calibrations"]), 1)
        self.assertEqual(u64["calibrations"][0]["reference_pin"]["pin_number"], "35")
        self.assertEqual(u64["calibrations"][0]["side_pin_counts"]["top"], 17)

    def test_component_pin_api_exposes_schematic_and_type_pin_labels(self) -> None:
        payload = self.api("/api/v1/components/U46/pins/7")

        self.assertEqual(payload["pin"]["pin_label"], "1Y")
        self.assertEqual(payload["pin"]["schematic_pin_label"], "1Y")
        self.assertEqual(payload["pin"]["pin_name_schematic"], "1Y")
        self.assertEqual(payload["pin"]["type_function_name"], "1Y")
        self.assertEqual(payload["pin"]["pin_function_spec"], "1Y")
        self.assertEqual(payload["pin"]["type_direction"], "output")
        self.assertEqual(payload["pin"]["pin_label_audit_status"], "label_match")

        compact = self.api("/api/v1/components/U46/pins/7?include_schematic_pin_name=0")
        self.assertEqual(compact["pin"]["pin_function_spec"], "1Y")
        self.assertEqual(compact["pin"]["pin_label"], "1Y")
        self.assertNotIn("pin_name_schematic", compact["pin"])
        self.assertNotIn("schematic_pin_label", compact["pin"])

        u2_alias = self.api("/api/v1/components/U2/pins/1")
        self.assertEqual(u2_alias["pin"]["pin_name_schematic"], "/1G")
        self.assertEqual(u2_alias["pin"]["pin_function_spec"], "/Ea")
        self.assertEqual(u2_alias["pin"]["type_direction"], "input")
        self.assertEqual(u2_alias["pin"]["pin_label_audit_status"], "label_alias_match")

    def test_upstream_references_do_not_expose_local_mirrors(self) -> None:
        downloads = self.api("/api/v1/downloads")
        for row in downloads["source_artifacts"]:
            if row["artifact_type"] == "datasheet":
                self.assertIsNone(row["local_download_url"])
                self.assertTrue(row["source_url"].startswith("https://"))
        files = downloads["manuals"] + [
            item for group in downloads["component_downloads"] for item in group["downloads"]
        ]
        self.assertEqual(len(files), 20)
        self.assertEqual({item["path"] for item in files}, set(app.REFERENCE_SOURCES))
        for item in files:
            with self.subTest(file=item["filename"]):
                self.assertEqual(item["asset_url"], item["source_url"])
                self.assertTrue(item["source_url"].startswith("https://downloads.reactivemicro.com/"))
                is_manual = item["path"].startswith("reference/manuals/")
                self.assertTrue(item["source_url"].endswith(".pdf" if is_manual else "/"))
                self.assertIsNone(app.safe_asset_path(item["path"]))
                self.assertIsNone(app.local_download_url("webapp/assets/" + item["path"]))
        self.assertIsNotNone(app.safe_asset_path("reference/rom/Index.md"))

    def test_component_api_exposes_specs_and_programming_downloads(self) -> None:
        rom = self.api("/api/v1/components/ROM")
        u28 = self.api("/api/v1/components/U28")

        self.assertEqual(rom["specs"]["family_or_type"], "27C256 EPROM")
        self.assertIsNone(rom["specs"]["datasheet"]["local_download_url"])
        self.assertTrue(rom["specs"]["datasheet"]["source_url"].startswith("https://ww1.microchip.com/"))
        self.assertEqual(rom["component"]["datasheet_link_url"], rom["specs"]["datasheet"]["source_url"])
        self.assertTrue(
            any("TWGS1.8S" in download["title"] for download in rom["downloads"]),
            rom["downloads"],
        )
        self.assertEqual(u28["specs"]["family_or_type"], "GAL16V8")
        self.assertTrue(
            any(str(download["path"]).endswith(".ABL") for download in u28["downloads"]),
            u28["downloads"],
        )
        self.assertTrue(
            any(str(download["path"]).endswith(".jed") for download in u28["downloads"]),
            u28["downloads"],
        )
        self.assertEqual(rom["footprint"]["schema"], "twgs-component-footprint-v1")
        self.assertTrue(rom["footprint"]["orientation"]["solder_side_available"])

    def test_components_link_to_matching_shop_parts(self) -> None:
        rows = {row["refdes"]: row["shop_parts"] for row in app.component_rows(db.DEFAULT_DB)}

        gals = {"U28", "U29", "U38", "U39", "U41", "U42", "U43", "U44"}
        others = {"J5", "U15", "U34", "C35", "C36", "C37", "C38", "ROM", "DATA", "TAG1", "TAG2"}
        self.assertEqual({refdes for refdes, parts in rows.items() if parts}, gals | others)
        self.assertEqual(len(rows["U34"]), 5)
        self.assertEqual(rows["J5"][0]["title"], "TransWarp GS CPU Cable")
        for parts in rows.values():
            for part in parts:
                self.assertTrue(part["url"].startswith("https://www.reactivemicro.com/product/"))
                self.assertTrue(part["title"] and part["notes"])
        self.assertEqual(self.api("/api/v1/components/J5")["component"]["shop_parts"], rows["J5"])

    def test_swapability_api_ranks_socketed_and_soldered_parts(self) -> None:
        payload = self.api("/api/v1/swapability")

        self.assertEqual(payload["schema"], "twgs-workbench-swapability-v1")
        rows = {row["refdes"]: row for row in payload["components"]}
        self.assertEqual(rows["U29"]["swapability"], "socketed")
        self.assertTrue(rows["U29"]["easy_to_swap"])
        self.assertEqual(rows["U29"]["socket"]["confidence"], "confirmed")
        self.assertIn("JEDEC", " ".join(rows["U29"]["cautions"]))
        self.assertEqual(rows["U19"]["swapability"], "smd_desolder")
        self.assertFalse(rows["U19"]["easy_to_swap"])
        self.assertTrue(rows["U19"]["has_replacement_candidate"])

        easy = self.api("/api/v1/swapability?easy_only=1")
        easy_refdes = {row["refdes"] for row in easy["components"]}
        self.assertIn("U29", easy_refdes)
        self.assertNotIn("U19", easy_refdes)

        self.assertEqual(rows["U29"]["deep_links"]["photo"], "/#tab=photos&component=U29")
        filtered = self.api("/api/v1/swapability?refdes=U29")
        self.assertEqual([row["refdes"] for row in filtered["components"]], ["U29"])

    def test_component_footprint_api_uses_plcc_component_and_socket_solder_views(self) -> None:
        u15 = self.api("/api/v1/components/U15/footprint")

        self.assertEqual(u15["schema"], "twgs-component-footprint-v1")
        self.assertEqual(u15["refdes"], "U15")
        self.assertEqual(u15["source"]["kind"], "kicad_library")
        self.assertEqual(u15["source"]["kicad_footprint"], "PLCC-44")
        self.assertEqual(u15["orientation"]["component_side_pin1_anchor"], "top-center")
        self.assertTrue(u15["orientation"]["solder_side_available"])
        self.assertEqual([view["view"] for view in u15["views"]], ["component_side", "solder_side"])
        self.assertEqual(u15["views"][0]["source"]["kicad_footprint"], "PLCC-44")
        self.assertEqual(u15["views"][1]["source"]["kicad_footprint"], "PLCC-44_THT-Socket")
        self.assertEqual(u15["sources"]["component_side"]["kicad_footprint"], "PLCC-44")
        self.assertEqual(u15["sources"]["solder_side"]["kicad_footprint"], "PLCC-44_THT-Socket")
        self.assertFalse(u15["views"][0]["mirrored"])
        self.assertTrue(u15["views"][1]["mirrored"])
        self.assertIn('data-pin-number="1"', u15["views"][0]["svg"])
        self.assertIn('data-pin-number="44"', u15["views"][1]["svg"])
        self.assertTrue(any(pad["pad_type"] == "smd" for pad in u15["views"][0]["pads"]))
        self.assertTrue(any(pad["pad_type"] == "thru_hole" for pad in u15["views"][1]["pads"]))

    def test_component_footprint_api_keeps_smd_plcc_single_sided(self) -> None:
        u64 = self.api("/api/v1/components/U64/footprint")

        self.assertEqual(u64["source"]["kicad_footprint"], "PLCC-68")
        self.assertFalse(u64["orientation"]["solder_side_available"])
        self.assertEqual([view["view"] for view in u64["views"]], ["component_side"])

    def test_photo_clicker_uses_opposite_center_reference_for_plcc_pins(self) -> None:
        u15 = app.component_footprint_payload(app.DEFAULT_DB, "U15")
        u64 = app.component_footprint_payload(app.DEFAULT_DB, "U64")
        self.assertIsNotNone(u15)
        self.assertIsNotNone(u64)

        u15_component = next(view for view in u15["views"] if view["view"] == "component_side")
        u15_solder = next(view for view in u15["views"] if view["view"] == "solder_side")
        u64_component = next(view for view in u64["views"] if view["view"] == "component_side")

        self.assertEqual(u15_component["photo_pads"], u15_component["transformed_pads"])
        self.assertIsNot(u15_component["photo_pads"], u15_component["transformed_pads"])
        self.assertNotIn(
            "low-pin-count", self.api("/api/v1/components/C1/footprint")["views"][0]["svg"]
        )
        self.assertEqual(app.photo_pin_clicker_target_pad(u15_component)["pin_number"], "23")
        self.assertEqual(app.photo_pin_clicker_target_pad(u15_solder)["pin_number"], "24")
        self.assertEqual(app.photo_pin_clicker_target_pad(u64_component)["pin_number"], "35")

    def test_plcc_edge_clicker_queue_exposes_eight_side_anchor_targets(self) -> None:
        payload = app.plcc_edge_clicker_queue_payload(app.DEFAULT_DB, 1)

        self.assertEqual(payload["schema"], "twgs-plcc-edge-clicker-v1")
        self.assertEqual(payload["scratch_path"], ".tmp/plcc-edge-clicker-clicks.json")
        self.assertEqual(len(payload["point_definitions"]), 8)
        rows = {(row["refdes"], row["footprint_view"]): row for row in payload["items"]}
        self.assertIn(("U15", "component_side"), rows)
        u15 = rows[("U15", "component_side")]
        self.assertEqual(u15["package_family"], "PLCC")
        self.assertEqual(len(u15["points"]), 8)
        self.assertEqual({point["key"] for point in u15["points"]}, app.PLCC_EDGE_POINT_KEYS)
        self.assertTrue(all(point["estimate"] for point in u15["points"]))
        self.assertEqual(len(u15["pins"]), 44)
        self.assertTrue(
            all(
                "plcc_edge_anchor_projection_120" in pin["derivation_method"] for pin in u15["pins"]
            )
        )

    def test_r5_back_photo_has_promoted_solder_side_pins(self) -> None:
        payload = self.api("/api/v1/components/R5/pins/1/photo-positions")

        back = next(
            row
            for row in payload["positions"]
            if row["view_name"] == "back" and row["footprint_view"] == "solder_side"
        )
        self.assertEqual(back["source_kind"], "human")
        self.assertEqual(back["confidence"], "confirmed")
        self.assertIn("r5_sip10_solder_endpoint_interpolation", back["derivation_method"])

    def test_photo_pin_clicker_can_filter_to_r5_back_endpoints(self) -> None:
        payload = app.photo_pin_clicker_queue_payload(app.DEFAULT_DB, 3, "R5")

        self.assertEqual(payload["items"], [])

    def test_trace_cut_footprint_uses_schematic_bowtie_marker(self) -> None:
        tc1 = self.api("/api/v1/components/TC1/footprint")

        self.assertEqual(tc1["schema"], "twgs-component-footprint-v1")
        self.assertEqual(tc1["source"]["kind"], "generated_fallback")
        self.assertEqual(tc1["source"]["kicad_footprint"], "trace-cut-marker")
        self.assertFalse(tc1["orientation"]["solder_side_available"])
        self.assertEqual([view["view"] for view in tc1["views"]], ["component_side"])
        self.assertEqual([pad["pad_type"] for pad in tc1["pads"]], ["trace_cut", "trace_cut"])
        self.assertEqual([pad["shape"] for pad in tc1["pads"]], ["rect", "rect"])
        self.assertEqual(tc1["orientation"]["source_pin1_anchor"], "center-left")
        svg = tc1["views"][0]["svg"]
        self.assertEqual(svg.count('class="fp-trace-cut"'), 2)
        self.assertIn('class="fp-trace-cut-lead"', svg)
        self.assertIn('class="fp-pad trace-cut pin1"', svg)
        self.assertIn('data-pin-number="2"', svg)

    def test_visual_targets_api_returns_component_positions_and_deep_links(self) -> None:
        payload = self.api("/api/v1/visual-targets?component=U29")

        self.assertEqual(payload["schema"], "twgs-workbench-visual-targets-v1")
        self.assertEqual(payload["missing"], [])
        self.assertEqual(payload["query"]["components"], ["U29"])
        self.assertEqual(len(payload["targets"]), 1)

        target = payload["targets"][0]
        self.assertEqual(target["kind"], "component")
        self.assertEqual(target["refdes"], "U29")
        self.assertEqual(
            target["deep_links"]["component"], "/#tab=tables&table=components&component=U29"
        )
        self.assertTrue(
            target["deep_links"]["schematic"].startswith("/#tab=schematic&schematic=U29")
        )
        self.assertTrue(target["deep_links"]["photo"].startswith("/#tab=photos&photo="))
        self.assertGreater(len(target["positions"]["schematic"]), 0)
        self.assertGreater(len(target["positions"]["photos"]), 0)
        self.assertIn("deep_link", target["positions"]["schematic"][0])
        self.assertIn("deep_link", target["positions"]["photos"][0])

    def test_visual_targets_api_returns_pin_and_net_context(self) -> None:
        payload = self.api("/api/v1/visual-targets?pin=U29.18&net=TWGS_PH2")

        self.assertEqual(payload["missing"], [])
        self.assertEqual([target["kind"] for target in payload["targets"]], ["pin", "net"])

        pin_target = payload["targets"][0]
        self.assertEqual(pin_target["label"], "U29.18")
        self.assertEqual(pin_target["pin"]["net_display_name"], "TWGS_PH2")
        self.assertEqual(pin_target["net"]["display_name"], "TWGS_PH2")
        self.assertEqual(pin_target["visual_component"]["refdes"], "U29")
        self.assertTrue(
            pin_target["deep_links"]["schematic_net"].startswith("/#tab=schematic&net=")
        )

        net_target = payload["targets"][1]
        self.assertEqual(net_target["label"], "TWGS_PH2")
        self.assertEqual(net_target["net"]["display_name"], "TWGS_PH2")
        self.assertIn("U29", {target["refdes"] for target in net_target["component_targets"]})
        self.assertTrue(net_target["deep_links"]["graph"].startswith("/#tab=graph&net="))

    def test_visual_targets_api_reports_unknown_targets(self) -> None:
        payload, status = app.api_v1_payload(
            app.DEFAULT_DB,
            "/api/v1/visual-targets?component=NO_SUCH_PART&pin=BADPIN&net=NO_SUCH_NET",
        )

        self.assertEqual(status, 404)
        self.assertEqual(payload["targets"], [])
        self.assertEqual(
            {(row["kind"], row["identifier"]) for row in payload["missing"]},
            {
                ("component", "NO_SUCH_PART"),
                ("pin", "BADPIN"),
                ("net", "NO_SUCH_NET"),
            },
        )

    def test_api_v1_route_variants_and_not_found_branches(self) -> None:
        component_list = self.api("/api/v1/components?include_drafts=1")
        self.assertIn("U29", {row["refdes"] for row in component_list["components"]})

        pins = self.api("/api/v1/components/U20/pins")
        self.assertGreaterEqual(len(pins["pins"]), 20)

        for path, error in (
            ("/api/v1/components/NO_SUCH_PART", "component not found"),
            ("/api/v1/components/NO_SUCH_PART/footprint", "component not found"),
            ("/api/v1/components/NO_SUCH_PART/pins", "component not found"),
            ("/api/v1/components/U20/pins/NO_SUCH_PIN", "pin not found"),
            ("/api/v1/components/U20/pins/NO_SUCH_PIN/photo-positions", "pin not found"),
            ("/api/v1/buses/NO_SUCH_BUS", "bus not found"),
            ("/api/v1/nets/NO_SUCH_NET", "net not found"),
            ("/api/v1/not-real", "not found"),
        ):
            with self.subTest(path=path):
                payload, status = app.api_v1_payload(app.DEFAULT_DB, path)
                self.assertEqual(status, 404, payload)
                self.assertEqual(payload["error"], error)

        pin_understanding = self.api("/api/v1/components/U29/pins/18/understanding")
        self.assertEqual(pin_understanding["schema"], "twgs-understanding-v1")
        self.assertEqual(pin_understanding["query"]["target_kind"], "pin")

        nets = self.api("/api/v1/nets?include_drafts=yes")
        self.assertIn("TWGS_PH2", {row["display_name"] for row in nets["nets"]})

        net_understanding = self.api("/api/v1/nets/TWGS_PH2/understanding")
        self.assertEqual(net_understanding["schema"], "twgs-understanding-v1")
        self.assertEqual(net_understanding["query"]["target_kind"], "net")

        filtered_calibration = self.api(
            "/api/v1/photo-pin-calibrations?photo=1&view=component_side"
        )
        self.assertEqual(filtered_calibration["query"]["photo_id"], 1)
        self.assertEqual(filtered_calibration["query"]["footprint_view"], "component_side")

        empty_visual_targets, empty_status = app.api_v1_payload(
            app.DEFAULT_DB, "/api/v1/visual-targets"
        )
        self.assertEqual(empty_status, 200)
        self.assertEqual(empty_visual_targets["targets"], [])
        self.assertEqual(empty_visual_targets["missing"], [])

        downloads = self.api("/api/v1/downloads")
        self.assertIn("source_artifacts", downloads)
        self.assertTrue(downloads["component_downloads"])

        board = self.api("/api/v1/board?include_drafts=1")
        self.assertEqual(board["schema"], "twgs-workbench-board-v1")
        self.assertTrue(board["components"])
        self.assertTrue(board["nets"])

    def test_in_process_mcp_endpoint_uses_rest_payloads(self) -> None:
        client = app.InProcessWorkbenchClient(app.DEFAULT_DB, "http://workbench.test")

        response = app.twgs_mcp_server.handle_mcp_message(
            client,
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {
                    "name": "get_visual_targets",
                    "arguments": {"pin": "U29.18", "net": "TWGS_PH2"},
                },
            },
        )

        self.assertEqual(response["jsonrpc"], "2.0")
        result = response["result"]
        self.assertFalse(result["isError"])
        self.assertEqual(result["structuredContent"]["schema"], "twgs-workbench-visual-targets-v1")
        self.assertEqual(
            [target["kind"] for target in result["structuredContent"]["targets"]],
            ["pin", "net"],
        )

    def test_rest_netlist_matches_current_dry_run_counts_and_pin_set(self) -> None:
        dry_run = load_current_dry_run()
        netlist = self.api("/api/v1/netlist")
        dry_logical_nets = dry_run["logical_nets"]

        self.assertFalse(dry_run["parameters"]["db_net_truth_read"])
        self.assertEqual(len(netlist["nets"]), len(dry_logical_nets))

        dry_connected_pins = {pin for net in dry_logical_nets for pin in net.get("pins", [])}
        api_connected_pins = {
            pin_label(pin)
            for pin in netlist["pins"]
            if pin.get("connectivity_state") == "connected"
        }

        self.assertEqual(api_connected_pins, dry_connected_pins)
        self.assertEqual(
            sum(int(net.get("pin_count") or 0) for net in dry_logical_nets),
            len(api_connected_pins),
        )
        self.assertTrue(
            all(pin_label(pin) not in dry_connected_pins for pin in netlist["no_connects"])
        )
        dry_connected_candidate_ids = {
            int(row["pin_candidate_id"])
            for row in dry_run.get("pin_net_candidates", [])
            if isinstance(row, dict) and str(row.get("pin_candidate_id") or "").isdigit()
        }
        dry_connected_pin_labels = {
            f"{pin['refdes']}.{pin['pin_number']}"
            for pin in dry_run.get("pin_candidates", [])
            if isinstance(pin, dict)
            and str(pin.get("pin_candidate_id") or "").isdigit()
            and int(pin["pin_candidate_id"]) in dry_connected_candidate_ids
        }
        dry_unconnected_pins = {
            f"{pin['refdes']}.{pin['pin_number']}"
            for pin in dry_run.get("pin_candidates", [])
            if isinstance(pin, dict)
            and str(pin.get("pin_candidate_id") or "").isdigit()
            and int(pin["pin_candidate_id"]) not in dry_connected_candidate_ids
            and f"{pin['refdes']}.{pin['pin_number']}" not in dry_connected_pin_labels
        }
        api_no_connect_pins = {pin_label(pin) for pin in netlist["no_connects"]}
        self.assertEqual(
            api_no_connect_pins,
            dry_unconnected_pins,
            "Workbench no_connect pin_truth rows must match dry-run unconnected pins",
        )

    def test_db_nc_pin_labels_have_explicit_connection_truth(self) -> None:
        missing_truth = app.query_rows(
            app.DEFAULT_DB,
            """
            SELECT c.refdes || '.' || cp.pin_number AS pin
            FROM component_pins AS cp
            INNER JOIN components AS c ON c.component_id = cp.component_id
            LEFT JOIN pin_truth AS pt ON pt.component_pin_id = cp.component_pin_id
            WHERE pt.component_pin_id IS NULL
              AND (
                UPPER(cp.pin_label) = 'NC'
                OR UPPER(cp.package_pin_name) = 'NC'
              )
            ORDER BY c.refdes, cp.pin_number
            """,
        )

        self.assertEqual(missing_truth, [])

    def test_rest_named_nets_match_current_dry_run_logical_nets(self) -> None:
        dry_run = load_current_dry_run()
        netlist = self.api("/api/v1/netlist")

        api_pins_by_name: dict[str, set[str]] = {}
        for net in netlist["nets"]:
            names = {
                str(net.get("display_name") or ""),
                str(net.get("canonical_name") or ""),
                str(net.get("explicit_name") or ""),
                str(net.get("technical_name") or ""),
                str(net.get("generated_name") or ""),
            }
            pins = {pin_label(pin) for pin in net["participant_rows"]}
            for name in names:
                if name:
                    api_pins_by_name[name] = pins

        missing: list[str] = []
        mismatched: list[str] = []
        checked = 0
        for dry_net in dry_run["logical_nets"]:
            labels = dry_net.get("labels") or []
            if len(labels) != 1:
                continue
            label = str(labels[0])
            api_label = DRY_RUN_LABEL_ALIASES.get(label, label)
            dry_pins = set(dry_net.get("pins") or [])
            api_pins = api_pins_by_name.get(api_label)
            if api_pins is None:
                missing.append(label)
                continue
            checked += 1
            if api_pins != dry_pins:
                mismatched.append(
                    f"{label}: dry_only={sorted(dry_pins - api_pins)[:5]} "
                    f"api_only={sorted(api_pins - dry_pins)[:5]}"
                )

        self.assertGreater(checked, 150)
        self.assertEqual(missing, [])
        self.assertEqual(mismatched, [])


class AssetPathSafetyTest(unittest.TestCase):
    def safe(self, raw: str) -> object:
        relative = raw.removeprefix("/assets/")
        from urllib.parse import unquote

        return app.safe_asset_path(unquote(relative))

    def test_backslash_traversal_blocked(self) -> None:
        for raw in (
            "/assets/..%5Cdb.py",
            "/assets/..%5C..%5Cdb.py",
            "/assets/..%5C..%5Cwebapp%5Cdb.py",
        ):
            self.assertIsNone(self.safe(raw), raw)

    def test_forward_slash_traversal_blocked(self) -> None:
        for raw in (
            "/assets/../db.py",
            "/assets/..%2F..%2Fdb.py",
        ):
            self.assertIsNone(self.safe(raw), raw)

    def test_legit_asset_resolves(self) -> None:
        resolved = self.safe("/assets/README.md")
        self.assertIsNotNone(resolved)
        self.assertTrue(Path(resolved).is_file())
        self.assertEqual(Path(resolved).resolve().parent, db.ASSETS_DIR.resolve())


class FakeHandler:
    def __init__(self, headers: dict[str, str]) -> None:
        self.headers = headers
        self.responses: list[int] = []
        self.sent_headers: dict[str, str] = {}
        self._chunks: list[bytes] = []
        from io import BytesIO

        self.wfile = BytesIO()

    def send_response(self, status: int) -> None:
        self.responses.append(int(status))

    def send_header(self, key: str, value: str) -> None:
        self.sent_headers[key] = value

    def end_headers(self) -> None:
        pass


class McpBodyLimitTest(unittest.TestCase):
    def test_oversized_content_length_rejected(self) -> None:
        handler = FakeHandler({"Content-Length": str(app.MAX_MCP_BODY_BYTES + 1)})
        app.mcp_post_response(handler, app.DEFAULT_DB)
        self.assertIn(int(app.HTTPStatus.REQUEST_ENTITY_TOO_LARGE), handler.responses)
        self.assertEqual(handler.sent_headers["Access-Control-Allow-Methods"], "POST, OPTIONS")
        self.assertIn("MCP-Protocol-Version", handler.sent_headers["Access-Control-Allow-Headers"])
        self.assertIn("MCP-Session-Id", handler.sent_headers["Access-Control-Allow-Headers"])


if __name__ == "__main__":
    unittest.main()
