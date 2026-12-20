from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from lxml import etree as ET

from tools import dry_run_extract_schematic_nets as schematic_nets
from tools import verify_schematic_extraction as verify
from tools.workbench_catalog import load_connector_pin_catalog


def prepared_schematic_root() -> ET._Element:
    source = schematic_nets.prepare_extraction_input(
        schematic_nets.DEFAULT_INPUT,
        schematic_nets.DEFAULT_DB,
    )
    return ET.parse(str(source)).getroot()


def logical_net(
    logical_net_id: str,
    pins: list[str],
    labels: list[str] | None = None,
    **extra: object,
) -> dict[str, object]:
    return {
        "logical_net_id": logical_net_id,
        "pins": pins,
        "pin_count": len(pins),
        "labels": labels or [],
        "label_count": len(labels or []),
        "group_ids": [f"N{logical_net_id[1:]}"],
        "bus_tap_count": 0,
        "static_mate_count": 0,
        **extra,
    }


class SchematicVerificationTest(unittest.TestCase):
    def checks(
        self, payload: dict[str, object], named_signals: set[str] | None = None
    ) -> list[dict[str, object]]:
        return verify.run_checks(payload, named_signals or set(), [])

    def check_ids(self, findings: list[dict[str, object]]) -> set[str]:
        return {str(row["check_id"]) for row in findings}

    def only(self, findings: list[dict[str, object]], *check_ids: str) -> list[dict[str, object]]:
        wanted = set(check_ids)
        return [row for row in findings if str(row["check_id"]) in wanted]

    def connector_catalog(self) -> dict[str, list[str]]:
        return load_connector_pin_catalog(schematic_nets.DEFAULT_DB)

    def test_default_ssot_uses_bundled_layered_svg_without_runtime_build(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            ssot = tmp / "schematic.ssot.svg"
            layered = tmp / "schematic.layered.svg"
            ssot.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg"><g id="raw"></g></svg>',
                encoding="utf-8",
            )
            layered.write_text(
                """
                <svg xmlns="http://www.w3.org/2000/svg">
                  <g id="twgs-layer-connections"></g>
                  <g id="twgs-layer-text"></g>
                  <g id="twgs-layer-components"></g>
                </svg>
                """,
                encoding="utf-8",
            )
            with (
                mock.patch.object(schematic_nets, "DEFAULT_INPUT", ssot),
                mock.patch.object(schematic_nets, "DEFAULT_DERIVED_LAYERED_INPUT", layered),
                mock.patch("tools.build_schematic_artifacts.build_artifacts") as build_artifacts,
            ):
                self.assertEqual(
                    schematic_nets.prepare_extraction_input(ssot, schematic_nets.DEFAULT_DB),
                    layered.resolve(),
                )
                build_artifacts.assert_not_called()

    def test_load_extraction_config_from_editable_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            config_path = Path(tmpdir) / "schematic_config.json"
            config_path.write_text(
                json.dumps(
                    {
                        "connector_mates": [["JA", "HB"]],
                        "explicit_pin_mates": [
                            {
                                "from_refdes": "U1",
                                "from_pin_number": "1",
                                "to_refdes": "U2",
                                "to_pin_number": "2",
                            }
                        ],
                        "static_ic_pin_net_labels": {"U1": {"1": "FOO"}},
                        "static_equivalent_ic_pin_nets": [
                            {
                                "refdes": "U3",
                                "reference_refdes": "U1",
                                "excluded_pins": ["7"],
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )

            config = schematic_nets.load_extraction_config(config_path)

            self.assertEqual(config["connector_mates"], (("JA", "HB"),))
            self.assertEqual(config["connector_refdes"], frozenset({"JA", "HB"}))
            self.assertEqual(
                config["explicit_pin_mates"],
                (
                    {
                        "from_refdes": "U1",
                        "from_pin_number": "1",
                        "to_refdes": "U2",
                        "to_pin_number": "2",
                    },
                ),
            )
            self.assertEqual(config["static_ic_pin_net_labels"], {"U1": {"1": "FOO"}})
            self.assertEqual(
                config["static_equivalent_ic_pin_nets"],
                (
                    {
                        "refdes": "U3",
                        "reference_refdes": "U1",
                        "excluded_pins": frozenset({"7"}),
                    },
                ),
            )

    def test_net_cardinality_flags_zero_one_and_high_fanout(self) -> None:
        payload = {
            "logical_nets": [
                logical_net("L0001", [], ["UNCONNECTED"]),
                logical_net("L0002", ["U1.1"], ["ONEPIN"]),
                logical_net("L0003", [f"U{i}.1" for i in range(31)], ["A_TOO_BIG"]),
                logical_net("L0004", [f"U{i}.2" for i in range(31)], ["GND"]),
                logical_net("L0005", ["U5.1"], [], rail_ties=["+5V"]),
            ],
        }

        findings = self.checks(payload)
        by_check = self.check_ids(findings)

        self.assertIn("net.pin_count.zero", by_check)
        self.assertIn("net.pin_count.one", by_check)
        self.assertIn("net.pin_count.high_fanout", by_check)
        self.assertEqual(
            [row for row in findings if row["check_id"] == "net.pin_count.high_fanout"][0][
                "severity"
            ],
            "needs_review",
        )
        self.assertNotIn("L0004", {row["object_id"] for row in findings})
        self.assertNotIn("L0005", {row["object_id"] for row in findings})

    def test_bare_unlabeled_pin_stub_one_pin_net_is_needs_review(self) -> None:
        payload = {
            "logical_nets": [
                logical_net("L0001", ["U1.1"], [], review_flags=["bare_unlabeled_pin_stub"]),
                logical_net("L0002", ["U1.2"], []),
            ],
        }

        findings = self.only(self.checks(payload), "net.pin_count.one")

        self.assertEqual(
            {row["object_id"]: row["severity"] for row in findings},
            {"L0001": "needs_review", "L0002": "hard_error"},
        )

    def test_isolated_static_connector_stub_one_pin_net_is_allowed(self) -> None:
        payload = {
            "logical_nets": [
                logical_net(
                    "L0001", ["J5.40"], [], review_flags=["isolated_static_connector_stub"]
                ),
            ],
        }

        findings = self.only(self.checks(payload), "net.pin_count.one")

        self.assertEqual(
            [(row["object_id"], row["severity"]) for row in findings],
            [("L0001", "allowed_exception")],
        )

    def test_external_system_slot_one_pin_net_is_needs_review(self) -> None:
        payload = {
            "logical_nets": [
                logical_net("L0001", ["SLOT.18"], ["SLOT_R/W"]),
                logical_net("L0002", ["J2.3"], ["GS_PH2_R3"]),
            ],
        }

        findings = self.only(self.checks(payload), "net.pin_count.one")

        self.assertEqual(
            {row["object_id"]: row["severity"] for row in findings},
            {"L0001": "needs_review", "L0002": "hard_error"},
        )

    def test_explicit_scissors_trace_cut_one_pin_net_requires_allowlist(self) -> None:
        payload = {
            "logical_nets": [
                logical_net(
                    "L0001",
                    ["SLOT.18"],
                    ["SLOT_R/W"],
                    review_flags=["explicit_scissors_trace_cut_open"],
                ),
            ],
        }

        findings = self.only(self.checks(payload), "net.pin_count.one")

        self.assertEqual(
            [(row["object_id"], row["severity"]) for row in findings], [("L0001", "needs_review")]
        )

    def test_one_pin_allowlist_matches_stable_net_identity(self) -> None:
        payload = {
            "logical_nets": [
                logical_net(
                    "L0001",
                    ["SLOT.18"],
                    ["SLOT_R/W"],
                    review_flags=["explicit_scissors_trace_cut_open"],
                ),
            ],
        }
        allowlist = [
            verify.OnePinAllowRule(
                allow_id="one-pin-slot-rw",
                required_label="SLOT_R/W",
                required_pin="SLOT.18",
                required_review_flag="explicit_scissors_trace_cut_open",
                reason="intentional trace cut",
            )
        ]

        findings = self.only(
            verify.run_checks(payload, set(), [], one_pin_allowlist=allowlist),
            "net.pin_count.one",
        )

        self.assertEqual(
            [(row["object_id"], row["severity"]) for row in findings],
            [("L0001", "allowed_exception")],
        )
        self.assertEqual(findings[0]["exception_id"], "one-pin-slot-rw")

    def test_one_pin_allowlist_required_flag_must_match(self) -> None:
        payload = {
            "logical_nets": [
                logical_net("L0001", ["SLOT.18"], ["SLOT_R/W"]),
            ],
        }
        allowlist = [
            verify.OnePinAllowRule(
                allow_id="one-pin-slot-rw",
                required_label="SLOT_R/W",
                required_pin="SLOT.18",
                required_review_flag="explicit_scissors_trace_cut_open",
                reason="intentional trace cut",
            )
        ]

        findings = self.only(
            verify.run_checks(payload, set(), [], one_pin_allowlist=allowlist),
            "net.pin_count.one",
        )

        self.assertEqual(
            [(row["object_id"], row["severity"]) for row in findings], [("L0001", "needs_review")]
        )

    def test_one_pin_allowlist_loads_active_db_rows(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "allowlist.sqlite"
            conn = sqlite3.connect(db_path)
            try:
                conn.executescript(
                    """
                    CREATE TABLE schematic_one_pin_net_allowlist (
                      allow_id TEXT PRIMARY KEY,
                      required_label TEXT NOT NULL DEFAULT '',
                      required_pin TEXT NOT NULL DEFAULT '',
                      required_review_flag TEXT NOT NULL DEFAULT '',
                      status TEXT NOT NULL DEFAULT 'active',
                      reason TEXT NOT NULL
                    );
                    INSERT INTO schematic_one_pin_net_allowlist
                      (allow_id, required_label, required_pin, required_review_flag, status, reason)
                    VALUES
                      ('active-row', 'SLOT_R/W', 'SLOT.18', 'explicit_scissors_trace_cut_open', 'active', 'intentional cut'),
                      ('retired-row', 'OLD', 'U1.1', '', 'retired', 'obsolete');
                    """
                )
                conn.commit()
            finally:
                conn.close()

            rules = verify.load_one_pin_allowlist_from_db(db_path)

        self.assertEqual(
            rules,
            [
                verify.OnePinAllowRule(
                    allow_id="active-row",
                    required_label="SLOT_R/W",
                    required_pin="SLOT.18",
                    required_review_flag="explicit_scissors_trace_cut_open",
                    reason="intentional cut",
                )
            ],
        )

    def test_bus_endpoint_touching_continuing_wire_is_crossing_not_tap(self) -> None:
        bus = schematic_nets.Segment(
            segment_id=1,
            path_index=1,
            sub_index=0,
            x1=0.0,
            y1=0.0,
            x2=50.0,
            y2=0.0,
            stroke="rgb(0%, 0%, 50.195312%)",
            stroke_width=26.0,
            fill="none",
            kind="bus_graphic",
        )
        wire = schematic_nets.Segment(
            segment_id=2,
            path_index=2,
            sub_index=0,
            x1=0.0,
            y1=-20.0,
            x2=0.0,
            y2=20.0,
            stroke="rgb(0%, 50.195312%, 0%)",
            stroke_width=6.0,
            fill="none",
            kind="wire",
        )

        _dsu, _marker_associations, bus_taps, crossings = schematic_nets.cluster_segments(
            [bus, wire],
            markers=[],
            tolerance=1.2,
        )

        self.assertEqual(bus_taps, [])
        self.assertEqual(len(crossings), 1)
        self.assertIn("not a bus tap", str(crossings[0]["note"]))

    def test_wire_endpoint_terminating_at_bus_stays_tap_candidate(self) -> None:
        bus = schematic_nets.Segment(
            segment_id=1,
            path_index=1,
            sub_index=0,
            x1=0.0,
            y1=0.0,
            x2=50.0,
            y2=0.0,
            stroke="rgb(0%, 0%, 50.195312%)",
            stroke_width=26.0,
            fill="none",
            kind="bus_graphic",
        )
        wire = schematic_nets.Segment(
            segment_id=2,
            path_index=2,
            sub_index=0,
            x1=25.0,
            y1=0.0,
            x2=25.0,
            y2=20.0,
            stroke="rgb(0%, 50.195312%, 0%)",
            stroke_width=6.0,
            fill="none",
            kind="wire",
        )

        _dsu, _marker_associations, bus_taps, crossings = schematic_nets.cluster_segments(
            [bus, wire],
            markers=[],
            tolerance=1.2,
        )

        self.assertEqual(crossings, [])
        self.assertEqual(len(bus_taps), 1)
        self.assertEqual(bus_taps[0]["reason"], "endpoint_to_segment")
        self.assertEqual((bus_taps[0]["x"], bus_taps[0]["y"]), (25.0, 0.0))

    def test_wire_split_at_bus_crossing_is_not_two_taps(self) -> None:
        bus = schematic_nets.Segment(
            segment_id=1,
            path_index=1,
            sub_index=0,
            x1=0.0,
            y1=0.0,
            x2=50.0,
            y2=0.0,
            stroke="rgb(0%, 0%, 50.195312%)",
            stroke_width=26.0,
            fill="none",
            kind="bus_graphic",
        )
        wire_top = schematic_nets.Segment(
            segment_id=2,
            path_index=2,
            sub_index=0,
            x1=25.0,
            y1=-20.0,
            x2=25.0,
            y2=0.0,
            stroke="rgb(0%, 50.195312%, 0%)",
            stroke_width=6.0,
            fill="none",
            kind="wire",
        )
        wire_bottom = schematic_nets.Segment(
            segment_id=3,
            path_index=3,
            sub_index=0,
            x1=25.0,
            y1=0.0,
            x2=25.0,
            y2=20.0,
            stroke="rgb(0%, 50.195312%, 0%)",
            stroke_width=6.0,
            fill="none",
            kind="wire",
        )

        _dsu, _marker_associations, bus_taps, crossings = schematic_nets.cluster_segments(
            [bus, wire_top, wire_bottom],
            markers=[],
            tolerance=1.2,
        )

        self.assertEqual(bus_taps, [])
        self.assertEqual(len(crossings), 1)
        self.assertIn("wire continues through", str(crossings[0]["note"]))

    def test_segment_nearest_index_matches_bounded_scan(self) -> None:
        segments = [
            schematic_nets.Segment(
                segment_id=1,
                path_index=1,
                sub_index=0,
                x1=0.0,
                y1=0.0,
                x2=50.0,
                y2=0.0,
                stroke="rgb(0%, 50.195312%, 0%)",
                stroke_width=6.0,
                fill="none",
                kind="wire",
            ),
            schematic_nets.Segment(
                segment_id=2,
                path_index=2,
                sub_index=0,
                x1=80.0,
                y1=80.0,
                x2=120.0,
                y2=80.0,
                stroke="rgb(0%, 0%, 50.195312%)",
                stroke_width=26.0,
                fill="none",
                kind="bus_graphic",
            ),
        ]
        index = schematic_nets.SegmentNearestIndex(segments, allowed_kinds={"wire", "bus_graphic"})

        indexed = index.nearest((20.0, 4.0), 8.0)
        scanned = schematic_nets.nearest_segment(
            (20.0, 4.0), segments, allowed_kinds={"wire", "bus_graphic"}
        )

        self.assertIsNotNone(indexed)
        self.assertIsNotNone(scanned)
        self.assertEqual(indexed[0].segment_id, scanned[0].segment_id)  # type: ignore[index]
        self.assertAlmostEqual(indexed[1], scanned[1])  # type: ignore[index]
        self.assertIsNone(index.nearest((20.0, 20.0), 8.0))

    def test_reproduced_ic_pin_must_align_with_horizontal_pin_row(self) -> None:
        segment = schematic_nets.Segment(
            segment_id=1,
            path_index=1,
            sub_index=0,
            x1=0.0,
            y1=10.0,
            x2=30.0,
            y2=10.0,
            stroke="rgb(0%, 50.195312%, 0%)",
            stroke_width=6.0,
            fill="none",
            kind="wire",
        )
        groups = [
            {
                "group_id": "N0001",
                "kind": "wire",
                "segment_ids": [1],
                "segment_count": 1,
                "total_length": 30.0,
            }
        ]
        pins = [
            {
                "pin_candidate_id": 1,
                "refdes": "U1",
                "unit": "",
                "symbol_label": "U1",
                "pin_number": "1",
                "x": 10.0,
                "y": 17.0,
                "source": "svg_text_in_reproduced_single_geometry",
            },
            {
                "pin_candidate_id": 2,
                "refdes": "U1",
                "unit": "",
                "symbol_label": "U1",
                "pin_number": "2",
                "x": 20.0,
                "y": 12.0,
                "source": "svg_text_in_reproduced_single_geometry",
            },
        ]

        pin_rows, _text_rows = schematic_nets.correlate_points(
            groups,
            [segment],
            {1: "N0001"},
            pins,
            [],
            pin_distance=8.0,
            label_distance=14.0,
        )

        self.assertEqual([row["pin_number"] for row in pin_rows], ["2"])

    def test_reproduced_ic_pins_sharing_same_endpoint_keep_closest(self) -> None:
        segment = schematic_nets.Segment(
            segment_id=1,
            path_index=1,
            sub_index=0,
            x1=0.0,
            y1=10.0,
            x2=30.0,
            y2=10.0,
            stroke="rgb(0%, 50.195312%, 0%)",
            stroke_width=6.0,
            fill="none",
            kind="wire",
        )
        groups = [
            {
                "group_id": "N0001",
                "kind": "wire",
                "segment_ids": [1],
                "segment_count": 1,
                "total_length": 30.0,
            }
        ]
        pins = [
            {
                "pin_candidate_id": 1,
                "component_occurrence_id": 101,
                "refdes": "U1",
                "unit": "",
                "symbol_label": "U1",
                "pin_number": "11",
                "x": 34.0,
                "y": 13.0,
                "source": "svg_text_in_reproduced_single_geometry",
            },
            {
                "pin_candidate_id": 2,
                "component_occurrence_id": 101,
                "refdes": "U1",
                "unit": "",
                "symbol_label": "U1",
                "pin_number": "15",
                "x": 34.0,
                "y": 11.0,
                "source": "svg_text_in_reproduced_single_geometry",
            },
        ]

        pin_rows, _text_rows = schematic_nets.correlate_points(
            groups,
            [segment],
            {1: "N0001"},
            pins,
            [],
            pin_distance=8.0,
            label_distance=14.0,
        )

        self.assertEqual([row["pin_number"] for row in pin_rows], ["15"])
        self.assertEqual([(row["nearest_x"], row["nearest_y"]) for row in pin_rows], [(30.0, 10.0)])

    def test_reproduced_ic_pins_on_same_segment_keep_distinct_endpoints(self) -> None:
        segment = schematic_nets.Segment(
            segment_id=1,
            path_index=1,
            sub_index=0,
            x1=0.0,
            y1=10.0,
            x2=30.0,
            y2=10.0,
            stroke="rgb(0%, 50.195312%, 0%)",
            stroke_width=6.0,
            fill="none",
            kind="wire",
        )
        groups = [
            {
                "group_id": "N0001",
                "kind": "wire",
                "segment_ids": [1],
                "segment_count": 1,
                "total_length": 30.0,
            }
        ]
        pins = [
            {
                "pin_candidate_id": 1,
                "component_occurrence_id": 101,
                "refdes": "U1",
                "unit": "",
                "symbol_label": "U1",
                "pin_number": "11",
                "x": 5.0,
                "y": 13.0,
                "source": "svg_text_in_reproduced_single_geometry",
            },
            {
                "pin_candidate_id": 2,
                "component_occurrence_id": 101,
                "refdes": "U1",
                "unit": "",
                "symbol_label": "U1",
                "pin_number": "15",
                "x": 20.0,
                "y": 11.0,
                "source": "svg_text_in_reproduced_single_geometry",
            },
        ]

        pin_rows, _text_rows = schematic_nets.correlate_points(
            groups,
            [segment],
            {1: "N0001"},
            pins,
            [],
            pin_distance=8.0,
            label_distance=14.0,
        )

        self.assertEqual([row["pin_number"] for row in pin_rows], ["11", "15"])
        self.assertEqual(
            [(row["nearest_x"], row["nearest_y"]) for row in pin_rows], [(5.0, 10.0), (20.0, 10.0)]
        )

    def test_pin_may_not_appear_in_multiple_nets(self) -> None:
        payload = {
            "logical_nets": [
                logical_net("L0001", ["U1.1", "U2.1"], ["A0"]),
                logical_net("L0002", ["U1.1", "U3.1"], ["A1"]),
            ],
        }

        findings = self.checks(payload)

        self.assertEqual(
            [
                (row["check_id"], row["object_id"])
                for row in findings
                if row["check_id"] == "pin.multiple_nets"
            ],
            [("pin.multiple_nets", "U1.1")],
        )

    def test_power_labels_do_not_merge_otherwise_separate_rail_tied_nets(self) -> None:
        groups = [
            {
                "group_id": "PWR_5V",
                "kind": "wire",
                "pin_candidates": [{"refdes": "U1", "unit": "", "pin_number": "14"}],
                "signal_label_candidates": [{"text": "+5V"}],
                "segment_count": 0,
                "total_length": 0.0,
                "bbox": [],
                "bus_tap_count": 0,
                "bus_tap_labeled_count": 0,
            },
            {
                "group_id": "N0001",
                "kind": "wire",
                "pin_candidates": [{"refdes": "CB_C1", "unit": "", "pin_number": "1"}],
                "signal_label_candidates": [{"text": "VCC"}],
                "segment_count": 1,
                "total_length": 10.0,
                "bbox": [0, 0, 10, 0],
                "bus_tap_count": 0,
                "bus_tap_labeled_count": 0,
            },
        ]

        nets = schematic_nets.build_logical_net_records(groups, [])

        self.assertEqual(len(nets), 2)
        by_pin = {tuple(net["pins"]): net for net in nets}
        self.assertEqual(by_pin[("U1.14",)]["labels"], [])
        self.assertEqual(by_pin[("U1.14",)]["rail_ties"], ["+5V"])
        self.assertEqual(by_pin[("CB_C1.1",)]["labels"], [])
        self.assertEqual(by_pin[("CB_C1.1",)]["rail_ties"], ["+5V"])

    def test_visible_pin_text_may_not_have_multiple_ic_owners(self) -> None:
        payload = {
            "pin_candidates": [
                {
                    "refdes": "U36",
                    "pin_number": "12",
                    "text_x": 1884.22,
                    "text_y": 610.67,
                    "source": "svg_text_in_current_component_box",
                },
                {
                    "refdes": "U64",
                    "pin_number": "12",
                    "text_x": 1884.22,
                    "text_y": 610.67,
                    "source": "svg_text_in_current_component_box",
                },
                {
                    "refdes": "J1",
                    "pin_number": "12",
                    "text_x": 1884.22,
                    "text_y": 610.67,
                    "source": "svg_text_in_current_component_box",
                },
            ],
        }

        findings = self.checks(payload)
        owner_findings = self.only(findings, "pin_text.multiple_ic_owners")

        self.assertEqual(len(owner_findings), 1)
        self.assertEqual(owner_findings[0]["check_id"], "pin_text.multiple_ic_owners")
        self.assertIn("U36.12", str(owner_findings[0]["details"]))
        self.assertIn("U64.12", str(owner_findings[0]["details"]))
        self.assertNotIn("J1.12", str(owner_findings[0]["details"]))

    def test_synthetic_hidden_power_pins_may_share_one_power_label(self) -> None:
        payload = {
            "pin_candidates": [
                {
                    "refdes": "DATA",
                    "pin_number": "28",
                    "text_x": 2310.27,
                    "text_y": 1036.335,
                    "source": "synthetic_hidden_ic_power_pin_from_db_label",
                },
                {
                    "refdes": "ROM",
                    "pin_number": "28",
                    "text_x": 2310.27,
                    "text_y": 1036.335,
                    "source": "synthetic_hidden_ic_power_pin_from_db_label",
                },
            ],
        }

        findings = self.checks(payload)

        self.assertEqual(self.only(findings, "pin_text.multiple_ic_owners"), [])

    def test_label_conflicts_cover_polarity_multiple_and_bus_family(self) -> None:
        payload = {
            "logical_nets": [
                logical_net("L0001", ["U1.1", "U2.1"], ["CPU_PH2", "~CPU_PH2"]),
                logical_net("L0002", ["U3.1", "U4.1"], ["A14", "A15"]),
            ],
        }

        findings = self.checks(payload)
        by_check = self.check_ids(findings)

        self.assertIn("net.label.polarity_conflict", by_check)
        self.assertIn("net.label.multiple", by_check)
        self.assertIn("net.bus_family.collision", by_check)

    def test_confirmed_power_label_families_do_not_report_multiple_labels(self) -> None:
        payload = {
            "logical_nets": [
                logical_net("L0001", ["H2.9", "SLOT.25"], ["+5V", "SLOT_+5V"]),
                logical_net("L0002", ["SLOT.26"], ["GND", "SLOT_GND"]),
                logical_net("L0003", ["U55.17", "U56.18"], ["+5V", "AD4"]),
                logical_net("L0004", ["ROM.19"], ["+5V", "ROM_D7"]),
            ],
        }

        findings = self.only(self.checks(payload), "net.label.multiple")

        self.assertEqual(
            [(row["object_id"], row["check_id"]) for row in findings],
            [("L0003", "net.label.multiple"), ("L0004", "net.label.multiple")],
        )

    def test_confirmed_slot_direction_label_families_do_not_report_multiple_labels(self) -> None:
        payload = {
            "logical_nets": [
                logical_net("L0001", ["SLOT.23", "SLOT.28"], ["SLOT_INT_IN", "SLOT_INT_OUT"]),
                logical_net("L0002", ["SLOT.27", "SLOT.24"], ["SLOT_DMA_IN", "SLOT_DMA_OUT"]),
            ],
        }

        findings = self.only(self.checks(payload), "net.label.multiple")

        self.assertEqual(findings, [])

    def test_same_label_split_is_reported(self) -> None:
        payload = {
            "logical_nets": [
                logical_net("L0001", ["U1.1", "U2.1"], ["CPU_E"]),
                logical_net("L0002", ["U3.1", "U4.1"], ["CPU_E"]),
            ],
        }

        findings = self.checks(payload)
        split_findings = self.only(findings, "net.label.split")

        self.assertEqual(
            [(row["check_id"], row["object_id"]) for row in split_findings],
            [("net.label.split", "CPU_E")],
        )

    def test_promoted_net_names_must_be_unique_after_alias_canonicalization(self) -> None:
        payload = {
            "logical_nets": [
                logical_net("L0001", ["U1.1", "U2.1"], ["+5V"]),
                logical_net("L0002", ["U3.1", "U4.1"], ["VCC"]),
                logical_net("L0003", ["U5.1", "U6.1"], ["SLOT_+5V"]),
                logical_net("L0004", ["U7.1", "U8.1"], ["N$123"]),
                logical_net("L0005", ["U9.1", "U10.1"], ["NAME?"]),
                logical_net("L0006", ["U11.1", "U12.1"], ["N$123"]),
            ],
        }

        duplicate_names = self.only(self.checks(payload), "net.name.duplicate")

        self.assertEqual(
            [(row["object_id"], row["severity"]) for row in duplicate_names],
            [("+5V", "hard_error"), ("N$123", "hard_error")],
        )
        self.assertEqual(
            json.loads(str(duplicate_names[0]["details"]))["logical_nets"],
            ["L0001", "L0002", "L0003"],
        )
        self.assertEqual(
            json.loads(str(duplicate_names[1]["details"]))["logical_nets"], ["L0004", "L0006"]
        )

    def test_connector_mates_require_both_sides_same_net(self) -> None:
        payload = {
            "logical_nets": [
                logical_net("L0001", ["J6.1", "H3.1"], ["A0"]),
                logical_net("L0002", ["J6.2"], ["A1"]),
                logical_net("L0003", ["H3.2"], ["A1"]),
            ],
        }

        findings = verify.run_checks(
            payload,
            set(),
            [],
            expected_connector_pins_by_refdes={"J6": {"1", "2", "3"}, "H3": {"1", "2", "3"}},
        )
        mate_findings = [
            row for row in findings if str(row["check_id"]).startswith("connector_mate.")
        ]
        same_net_ok = [row for row in mate_findings if row["object_id"] == "J6.1-H3.1"]

        self.assertEqual(same_net_ok, [])
        self.assertIn("connector_mate.different_nets", {row["check_id"] for row in mate_findings})
        self.assertIn("connector_mate.missing_side", {row["check_id"] for row in mate_findings})

    def test_bus_tap_unlabeled_and_ambiguous_are_reported(self) -> None:
        payload = {
            "bus_tap_candidates": [
                {
                    "wire_group_id": "N1",
                    "bus_group_id": "B1",
                    "x": 1,
                    "y": 2,
                    "inferred_signal_label": "",
                    "bus_tap_status": "unlabeled_tap_needs_review",
                },
                {
                    "wire_group_id": "N2",
                    "bus_group_id": "B1",
                    "x": 3,
                    "y": 4,
                    "inferred_signal_label": "A0",
                    "bus_tap_status": "ambiguous_wire_group_labels",
                },
            ],
        }

        findings = self.checks(payload)
        tap_findings = self.only(findings, "bus_tap.unlabeled", "bus_tap.ambiguous")

        self.assertEqual(
            {row["check_id"] for row in tap_findings},
            {"bus_tap.unlabeled", "bus_tap.ambiguous"},
        )

    def test_component_pin_counts_cover_connectors_ics_and_passives(self) -> None:
        payload = {
            "components": [
                {"refdes": "J1", "pins": ["1", "2"], "symbol_label": "J1"},
                {"refdes": "R11", "pins": ["2"], "symbol_label": "R11"},
                {"refdes": "R12", "pins": [], "symbol_label": "R12"},
                {"refdes": "R13", "pins": ["1", "2"], "symbol_label": "R13"},
            ],
            "pin_candidates": [
                {"refdes": "U1", "pin_number": "1"},
                {"refdes": "U1", "pin_number": "3"},
                {"refdes": "R11", "pin_number": "1"},
                {"refdes": "R11", "pin_number": "2"},
                {"refdes": "R13", "pin_number": "1"},
                {"refdes": "R13", "pin_number": "2"},
            ],
        }

        findings = verify.run_checks(
            payload,
            set(),
            [],
            expected_connector_pins_by_refdes={"J1": {"1", "2", "3"}},
            expected_ic_pins_by_refdes={"U1": {"1", "2", "3"}},
        )
        count_findings = self.only(
            findings,
            "component.pin_count.connector",
            "component.pin_count.ic",
            "component.pin_count.passive",
        )

        self.assertEqual(
            {row["check_id"] for row in count_findings},
            {
                "component.pin_count.connector",
                "component.pin_count.ic",
                "component.pin_count.passive",
            },
        )
        ic_finding = [row for row in count_findings if row["check_id"] == "component.pin_count.ic"][
            0
        ]
        self.assertIn('"missing": ["2"]', str(ic_finding["details"]))
        self.assertEqual(
            [
                row["object_id"]
                for row in count_findings
                if row["check_id"] == "component.pin_count.passive"
            ],
            ["R12"],
        )

    def test_unconnected_pin_candidates_are_reported(self) -> None:
        payload = {
            "pin_candidates": [
                {
                    "pin_candidate_id": 1,
                    "refdes": "U1",
                    "pin_number": "1",
                    "x": 10,
                    "y": 20,
                    "source": "test",
                },
                {
                    "pin_candidate_id": 2,
                    "refdes": "U1",
                    "pin_number": "2",
                    "x": 30,
                    "y": 20,
                    "source": "test",
                },
            ],
            "pin_net_candidates": [
                {"pin_candidate_id": 1, "group_id": "N0001"},
            ],
        }

        findings = self.checks(payload)
        unconnected = self.only(findings, "pin.unconnected_candidate")

        self.assertEqual(
            [(row["check_id"], row["object_id"]) for row in unconnected],
            [("pin.unconnected_candidate", "U1.2")],
        )

    def test_multi_unit_pin_candidate_object_id_uses_schematic_label(self) -> None:
        object_id = verify.pin_candidate_object_id(
            {
                "pin_candidate_id": 1,
                "refdes": "U30",
                "unit": "A",
                "symbol_label": "U30A",
                "pin_number": "6",
            }
        )

        self.assertEqual(object_id, "U30A.6")

    def test_unconnected_pin_allowlist_matches_stable_pin_identity(self) -> None:
        payload = {
            "pin_candidates": [
                {
                    "pin_candidate_id": 1,
                    "refdes": "J2",
                    "pin_number": "1",
                    "x": 10,
                    "y": 20,
                    "source": "test_source",
                },
            ],
            "pin_net_candidates": [],
        }
        allowlist = [
            verify.UnconnectedPinAllowRule(
                allow_id="unconnected-j2-1",
                required_pin="J2.1",
                required_source="test_source",
                reason="intentional open pin",
            )
        ]

        findings = verify.run_checks(payload, set(), [], unconnected_pin_allowlist=allowlist)
        unconnected = self.only(findings, "pin.unconnected_candidate")

        self.assertEqual(
            [(row["object_id"], row["severity"]) for row in unconnected],
            [("J2.1", "allowed_exception")],
        )
        self.assertEqual(unconnected[0]["exception_id"], "unconnected-j2-1")

    def test_unconnected_pin_allowlist_required_source_must_match(self) -> None:
        payload = {
            "pin_candidates": [
                {
                    "pin_candidate_id": 1,
                    "refdes": "J2",
                    "pin_number": "1",
                    "x": 10,
                    "y": 20,
                    "source": "other_source",
                },
            ],
            "pin_net_candidates": [],
        }
        allowlist = [
            verify.UnconnectedPinAllowRule(
                allow_id="unconnected-j2-1",
                required_pin="J2.1",
                required_source="test_source",
                reason="intentional open pin",
            )
        ]

        findings = verify.run_checks(payload, set(), [], unconnected_pin_allowlist=allowlist)
        unconnected = self.only(findings, "pin.unconnected_candidate")

        self.assertEqual(
            [(row["object_id"], row["severity"]) for row in unconnected], [("J2.1", "needs_review")]
        )

    def test_unconnected_duplicate_pin_candidate_is_covered_by_connected_same_pin(self) -> None:
        payload = {
            "pin_candidates": [
                {
                    "pin_candidate_id": 1,
                    "refdes": "J5",
                    "pin_number": "15",
                    "source": "synthetic_static_connector_power_pin_from_label",
                },
                {
                    "pin_candidate_id": 2,
                    "refdes": "J5",
                    "pin_number": "15",
                    "source": "svg_text_in_static_j5_cpu_connector",
                },
            ],
            "pin_net_candidates": [{"pin_candidate_id": 1}],
        }

        findings = verify.run_checks(payload, set(), [])

        self.assertEqual(self.only(findings, "pin.unconnected_candidate"), [])

    def test_unconnected_pin_allowlist_loads_active_db_rows(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "allowlist.sqlite"
            conn = sqlite3.connect(db_path)
            try:
                conn.executescript(
                    """
                    CREATE TABLE schematic_unconnected_pin_allowlist (
                      allow_id TEXT PRIMARY KEY,
                      required_pin TEXT NOT NULL,
                      required_source TEXT NOT NULL DEFAULT '',
                      status TEXT NOT NULL DEFAULT 'active',
                      reason TEXT NOT NULL
                    );
                    INSERT INTO schematic_unconnected_pin_allowlist
                      (allow_id, required_pin, required_source, status, reason)
                    VALUES
                      ('active-row', 'J2.1', 'svg_text_in_static_j2_connector', 'active', 'intentional open pin'),
                      ('retired-row', 'U1.1', '', 'retired', 'obsolete');
                    """
                )
                conn.commit()
            finally:
                conn.close()

            rules = verify.load_unconnected_pin_allowlist_from_db(db_path)

        self.assertEqual(
            rules,
            [
                verify.UnconnectedPinAllowRule(
                    allow_id="active-row",
                    required_pin="J2.1",
                    required_source="svg_text_in_static_j2_connector",
                    reason="intentional open pin",
                )
            ],
        )

    def test_named_signal_text_presence_reports_missing_svg_text(self) -> None:
        findings = verify.run_checks(
            {},
            {"CPU_E", "~CPU_NMI"},
            [],
            svg_signal_texts={"CPU_E"},
        )
        missing_findings = self.only(findings, "named_signal.svg_text_missing")

        self.assertEqual(
            [(row["check_id"], row["object_id"]) for row in missing_findings],
            [("named_signal.svg_text_missing", "~CPU_NMI")],
        )

    def test_named_signal_net_label_assignment_can_report_missing_names_later(self) -> None:
        payload = {
            "logical_nets": [
                logical_net("L0001", ["U1.1", "U2.1"], ["CPU_E"]),
            ],
        }

        findings = verify.run_checks(
            payload,
            {"CPU_E", "~CPU_NMI"},
            [],
            require_net_label_assignment=True,
        )
        missing_findings = self.only(findings, "named_signal.net_label_missing")

        self.assertEqual(
            [(row["check_id"], row["object_id"]) for row in missing_findings],
            [("named_signal.net_label_missing", "~CPU_NMI")],
        )

    def test_truth_component_svg_presence_reports_missing_components(self) -> None:
        payload = {
            "truth_component_refdes": ["U1", "CB_C001", "R5"],
            "svg_component_refdes": ["U1", "CB_C1"],
        }

        findings = self.checks(payload)
        missing = self.only(findings, "component.svg_presence.missing")

        self.assertEqual(
            [(row["check_id"], row["object_id"]) for row in missing],
            [("component.svg_presence.missing", "R5")],
        )

    def test_all_active_truth_components_have_svg_presence(self) -> None:
        truth_refdes = verify.load_active_component_refdes_from_db(verify.DEFAULT_NAMED_SIGNALS_DB)
        svg_refdes = verify.component_refdes_found_in_svg(schematic_nets.DEFAULT_INPUT)

        self.assertTrue(truth_refdes)
        self.assertIn("CB_C1", svg_refdes)
        self.assertEqual(sorted(truth_refdes - svg_refdes, key=verify.natural_sort_key), [])

    def test_all_active_named_signals_have_svg_text(self) -> None:
        named_signals = verify.load_named_signals_from_db(verify.DEFAULT_NAMED_SIGNALS_DB)
        svg_signal_texts = verify.named_signal_texts_found_in_svg(schematic_nets.DEFAULT_INPUT)

        self.assertTrue(named_signals)
        self.assertIn("~CLR_CACHE", svg_signal_texts)
        missing = [
            row["object_id"]
            for row in verify.run_checks({}, named_signals, [], svg_signal_texts=svg_signal_texts)
            if row["check_id"] == "named_signal.svg_text_missing"
        ]

        self.assertEqual(missing, [])

    def test_full_dry_run_covers_all_active_named_signals_as_extracted_labels(self) -> None:
        dry_run_path = Path(".tmp/schematic-net-dry-run/net_candidates.json")
        if not dry_run_path.is_file():
            self.skipTest(
                "Run tools/dry_run_extract_schematic_nets.py to generate the full dry-run payload"
            )
        payload = json.loads(dry_run_path.read_text(encoding="utf-8"))
        named_signals = verify.load_named_signals_from_db(verify.DEFAULT_NAMED_SIGNALS_DB)

        missing = [
            row["object_id"]
            for row in verify.run_checks(
                payload,
                named_signals,
                [],
                require_net_label_assignment=True,
            )
            if row["check_id"] == "named_signal.net_label_missing"
        ]

        self.assertEqual(missing, [])

    def test_r5_unit_labels_count_as_extracted_named_signal_coverage(self) -> None:
        payload = {
            "logical_nets": [],
            "pin_candidates": [
                {"refdes": "R5", "pin_number": "6", "r5_unit_label": "R5-5/9"},
            ],
        }

        findings = verify.run_checks(
            payload,
            {"R5-5/9"},
            [],
            require_net_label_assignment=True,
        )

        self.assertEqual(
            [row for row in findings if row["check_id"] == "named_signal.net_label_missing"],
            [],
        )

    def test_vector_symbol_boxes_are_reproduced_from_svg_geometry(self) -> None:
        root = prepared_schematic_root()
        boxes = schematic_nets.vector_symbol_box_records(root)

        self.assertGreaterEqual(len(boxes), 300)
        self.assertTrue(all(len(box.get("pin_zones", [])) == 4 for box in boxes))
        self.assertTrue(all(len(box.get("review_pin_zones", [])) == 2 for box in boxes))
        self.assertTrue(
            any(
                2328.0 <= float(box["body_bbox"][0]) <= 2330.0
                and 895.0 <= float(box["body_bbox"][1]) <= 897.0
                for box in boxes
            )
        )

    def test_stacked_memory_ics_are_reproduced_from_vector_boxes(self) -> None:
        root = prepared_schematic_root()
        texts = schematic_nets.parse_text_nodes(root)
        components = schematic_nets.parse_components(root)
        catalog = schematic_nets.load_expected_ic_pin_catalog(schematic_nets.DEFAULT_DB)
        boxes = schematic_nets.vector_symbol_box_records(root)
        reproduced = schematic_nets.add_reproduced_ic_components(
            root, texts, components, catalog, boxes
        )
        reproduced_by_refdes = {
            str(component["refdes"]): component
            for component in reproduced
            if component.get("component_source") == "reproduced_svg_ic_geometry"
        }

        self.assertEqual(set(reproduced_by_refdes), {"DATA", "ROM", "TAG1", "TAG2"})
        for refdes in ("DATA", "ROM", "TAG1", "TAG2"):
            component = reproduced_by_refdes[refdes]
            self.assertEqual(len(component["pins"]), 28)
            self.assertTrue(component.get("vector_symbol_box_ids"))

    def test_multi_unit_ic_units_are_reproduced_from_vector_boxes(self) -> None:
        root = prepared_schematic_root()
        texts = schematic_nets.parse_text_nodes(root)
        components = schematic_nets.parse_components(root)
        catalog = schematic_nets.load_expected_ic_pin_catalog(schematic_nets.DEFAULT_DB)
        boxes = schematic_nets.vector_symbol_box_records(root)
        reproduced = schematic_nets.add_reproduced_ic_components(
            root, texts, components, catalog, boxes
        )
        u1_units = {
            str(component["symbol_label"]): sorted(str(pin) for pin in component["pins"])
            for component in reproduced
            if component.get("component_source") == "reproduced_svg_unit_geometry"
            and component.get("refdes") == "U1"
        }

        self.assertEqual(
            u1_units,
            {
                "U1A": ["1", "2"],
                "U1B": ["3", "4"],
                "U1C": ["5", "6"],
                "U1D": ["8", "9"],
                "U1E": ["10", "11"],
                "U1F": ["12", "13"],
            },
        )

    def test_multi_unit_internal_pin_numbers_are_reproduced_from_vector_boxes(self) -> None:
        root = prepared_schematic_root()
        texts = schematic_nets.parse_text_nodes(root)
        components = schematic_nets.parse_components(root)
        catalog = schematic_nets.load_expected_ic_pin_catalog(schematic_nets.DEFAULT_DB)
        boxes = schematic_nets.vector_symbol_box_records(root)
        reproduced = schematic_nets.add_reproduced_ic_components(
            root, texts, components, catalog, boxes
        )
        u2_units = {
            str(component["symbol_label"]): sorted(
                (str(pin) for pin in component["pins"]),
                key=schematic_nets.pin_number_sort_key,
            )
            for component in reproduced
            if component.get("component_source") == "reproduced_svg_unit_geometry"
            and component.get("refdes") == "U2"
        }

        self.assertEqual(
            u2_units,
            {
                "U2A": ["1", "2", "3", "4", "5", "6", "7"],
                "U2B": ["9", "10", "11", "12", "13", "14", "15"],
            },
        )

    def test_single_symbol_ic_is_reproduced_from_vector_box(self) -> None:
        root = prepared_schematic_root()
        texts = schematic_nets.parse_text_nodes(root)
        components = schematic_nets.parse_components(root)
        catalog = schematic_nets.load_expected_ic_pin_catalog(schematic_nets.DEFAULT_DB)
        boxes = schematic_nets.vector_symbol_box_records(root)
        reproduced = schematic_nets.add_reproduced_ic_components(
            root, texts, components, catalog, boxes
        )
        u3 = [
            component
            for component in reproduced
            if component.get("component_source") == "reproduced_svg_single_geometry"
            and component.get("refdes") == "U3"
        ]

        self.assertEqual(len(u3), 1)
        self.assertEqual(
            sorted((str(pin) for pin in u3[0]["pins"]), key=schematic_nets.pin_number_sort_key),
            ["1", "2", "3", "4", "5", "6", "7", "9", "10", "11", "12", "13", "14", "15"],
        )

    def test_multi_unit_wide_buffer_units_use_visible_vector_box_pins(self) -> None:
        root = prepared_schematic_root()
        texts = schematic_nets.parse_text_nodes(root)
        components = schematic_nets.parse_components(root)
        catalog = schematic_nets.load_expected_ic_pin_catalog(schematic_nets.DEFAULT_DB)
        boxes = schematic_nets.vector_symbol_box_records(root)
        reproduced = schematic_nets.add_reproduced_ic_components(
            root, texts, components, catalog, boxes
        )
        u17_units = {
            str(component["symbol_label"]): sorted(
                (str(pin) for pin in component["pins"]),
                key=schematic_nets.pin_number_sort_key,
            )
            for component in reproduced
            if component.get("component_source") == "reproduced_svg_unit_geometry"
            and component.get("refdes") == "U17"
        }

        self.assertEqual(
            u17_units,
            {
                "U17A": ["1", "2", "4", "6", "8", "12", "14", "16", "18"],
                "U17B": ["3", "5", "7", "9", "11", "13", "15", "17", "19"],
            },
        )

    def test_stacked_rotated_pin_digits_are_merged_before_unit_extraction(self) -> None:
        root = prepared_schematic_root()
        texts = schematic_nets.parse_text_nodes(root)
        components = schematic_nets.parse_components(root)
        catalog = schematic_nets.load_expected_ic_pin_catalog(schematic_nets.DEFAULT_DB)
        boxes = schematic_nets.vector_symbol_box_records(root)
        reproduced = schematic_nets.add_reproduced_ic_components(
            root, texts, components, catalog, boxes
        )
        u32_units = {
            str(component["symbol_label"]): sorted(
                (str(pin) for pin in component["pins"]),
                key=schematic_nets.pin_number_sort_key,
            )
            for component in reproduced
            if component.get("component_source") == "reproduced_svg_unit_geometry"
            and component.get("refdes") == "U32"
        }

        self.assertEqual(u32_units["U32C"], ["8", "9", "10"])
        self.assertEqual(u32_units["U32D"], ["11", "12", "13"])

    def test_capacitor_pins_are_reproduced_from_vector_symbols(self) -> None:
        root = prepared_schematic_root()
        texts = schematic_nets.parse_text_nodes(root)
        components = schematic_nets.parse_components(root)
        segments, _markers, _summary = schematic_nets.extract_connection_geometry(root)
        pins = schematic_nets.build_pin_candidates(texts, components, segments=segments, root=root)
        pins_by_refdes: dict[str, list[dict[str, object]]] = {}
        for pin in pins:
            pins_by_refdes.setdefault(str(pin.get("refdes") or ""), []).append(pin)

        for refdes in ("C2", "C20", "C32"):
            self.assertEqual(
                sorted(str(pin.get("pin_number") or "") for pin in pins_by_refdes[refdes]),
                ["1", "2"],
            )
            self.assertTrue(
                all(
                    pin.get("source") == "synthetic_capacitor_pin_from_vector_symbol"
                    for pin in pins_by_refdes[refdes]
                )
            )

    def test_q1_transistor_pins_are_reproduced_from_vector_symbol_and_db_labels(self) -> None:
        root = prepared_schematic_root()
        texts = schematic_nets.parse_text_nodes(root)
        components = schematic_nets.parse_components(root)
        segments, _markers, _summary = schematic_nets.extract_connection_geometry(root)
        pins = schematic_nets.build_pin_candidates(
            texts,
            components,
            segments=segments,
            root=root,
            expected_ic_catalog=schematic_nets.load_expected_ic_pin_catalog(
                schematic_nets.DEFAULT_DB
            ),
        )
        q1_pins = [
            pin
            for pin in pins
            if pin.get("refdes") == "Q1"
            and pin.get("source") == "synthetic_transistor_pin_from_vector_symbol"
        ]
        by_pin = {str(pin.get("pin_number") or ""): pin for pin in q1_pins}

        self.assertEqual(sorted(by_pin, key=schematic_nets.pin_number_sort_key), ["1", "2", "3"])
        self.assertEqual(by_pin["1"].get("pin_function"), "E")
        self.assertEqual(by_pin["2"].get("pin_function"), "B")
        self.assertEqual(by_pin["3"].get("pin_function"), "C")
        self.assertAlmostEqual(float(by_pin["1"]["x"]), 1599.84, places=2)
        self.assertAlmostEqual(float(by_pin["1"]["y"]), 586.92, places=2)
        self.assertAlmostEqual(float(by_pin["2"]["x"]), 1589.7, places=2)
        self.assertAlmostEqual(float(by_pin["2"]["y"]), 576.78, places=2)
        self.assertAlmostEqual(float(by_pin["3"]["x"]), 1599.84, places=2)
        self.assertAlmostEqual(float(by_pin["3"]["y"]), 566.64, places=2)

    def test_u34_oscillator_visible_pins_are_extracted_from_db_catalog(self) -> None:
        root = prepared_schematic_root()
        texts = schematic_nets.parse_text_nodes(root)
        components = schematic_nets.parse_components(root)
        segments, _markers, _summary = schematic_nets.extract_connection_geometry(root)
        pins = schematic_nets.build_pin_candidates(
            texts,
            components,
            segments=segments,
            root=root,
            expected_ic_catalog=schematic_nets.load_expected_ic_pin_catalog(
                schematic_nets.DEFAULT_DB
            ),
        )
        u34_visible_pins = [
            pin
            for pin in pins
            if pin.get("refdes") == "U34" and pin.get("source") == "svg_text_in_static_oscillator"
        ]
        by_visible_pin = {str(pin.get("pin_number") or ""): pin for pin in u34_visible_pins}
        by_pin = {
            str(pin.get("pin_number") or ""): pin for pin in pins if pin.get("refdes") == "U34"
        }

        self.assertEqual(sorted(by_visible_pin, key=schematic_nets.pin_number_sort_key), ["5"])
        self.assertEqual(
            sorted(by_pin, key=schematic_nets.pin_number_sort_key), ["1", "4", "5", "8"]
        )
        self.assertEqual(by_pin["1"].get("source"), "synthetic_nc_pin_from_db_label")
        self.assertEqual(by_pin["1"].get("pin_label_text"), "ST")
        self.assertEqual(by_pin["1"].get("no_connect_source"), "workbench_pin_truth_no_connect")
        self.assertAlmostEqual(float(by_visible_pin["5"]["x"]), 450.05, places=2)
        self.assertAlmostEqual(float(by_visible_pin["5"]["y"]), 1228.0, places=2)
        self.assertEqual(by_pin["4"].get("power_net_label"), "GND")
        self.assertEqual(by_pin["8"].get("power_net_label"), "+5V")

    def test_cr1_led_pins_are_synthesized_from_vector_symbol_and_db_labels(self) -> None:
        root = prepared_schematic_root()
        texts = schematic_nets.parse_text_nodes(root)
        components = schematic_nets.parse_components(root)
        segments, _markers, _summary = schematic_nets.extract_connection_geometry(root)
        pins = schematic_nets.build_pin_candidates(
            texts,
            components,
            segments=segments,
            root=root,
            expected_ic_catalog=schematic_nets.load_expected_ic_pin_catalog(
                schematic_nets.DEFAULT_DB
            ),
        )
        cr1_pins = [
            pin
            for pin in pins
            if pin.get("refdes") == "CR1"
            and pin.get("source") == "synthetic_diode_pin_from_vector_symbol"
        ]
        by_pin = {str(pin.get("pin_number") or ""): pin for pin in cr1_pins}

        self.assertEqual(sorted(by_pin, key=schematic_nets.pin_number_sort_key), ["1", "2"])
        self.assertEqual(by_pin["1"].get("pin_function"), "A")
        self.assertEqual(by_pin["2"].get("pin_function"), "K")
        self.assertAlmostEqual(float(by_pin["1"]["x"]), 987.059, places=2)
        self.assertAlmostEqual(float(by_pin["1"]["y"]), 1311.121, places=2)
        self.assertAlmostEqual(float(by_pin["2"]["x"]), 987.059, places=2)
        self.assertAlmostEqual(float(by_pin["2"]["y"]), 1326.301, places=2)

    def test_j2_connector_pins_are_preserved_in_normal_extraction(self) -> None:
        root = prepared_schematic_root()
        texts = schematic_nets.parse_text_nodes(root)
        components = schematic_nets.parse_components(root)
        segments, _markers, _summary = schematic_nets.extract_connection_geometry(root)
        pins = schematic_nets.build_pin_candidates(
            texts,
            components,
            segments=segments,
            root=root,
            expected_connector_catalog=self.connector_catalog(),
        )
        j2_pins = [pin for pin in pins if pin.get("refdes") == "J2"]

        self.assertEqual(
            sorted(
                (str(pin.get("pin_number") or "") for pin in j2_pins),
                key=schematic_nets.pin_number_sort_key,
            ),
            ["1", "2", "3", "4", "5", "6", "7", "8", "9", "10"],
        )
        self.assertTrue(
            all(pin.get("source") == "svg_text_in_static_j2_connector" for pin in j2_pins)
        )
        self.assertTrue(all(pin.get("max_pin_distance") == 3.0 for pin in j2_pins))

    def test_system_slot_pins_are_red_hexagon_pin_markers_in_normal_extraction(self) -> None:
        root = prepared_schematic_root()
        texts = schematic_nets.parse_text_nodes(root)
        components = schematic_nets.parse_components(root)
        segments, _markers, _summary = schematic_nets.extract_connection_geometry(root)
        pins = schematic_nets.build_pin_candidates(texts, components, segments=segments, root=root)
        slot_pins = [pin for pin in pins if pin.get("refdes") == "SLOT"]

        self.assertEqual(
            sorted(
                (str(pin.get("pin_number") or "") for pin in slot_pins),
                key=schematic_nets.pin_number_sort_key,
            ),
            ["18", "21", "22", "23", "24", "25", "26", "27", "28", "36", "37", "40"],
        )
        self.assertTrue(
            all(
                pin.get("source") == "svg_red_hexagon_static_system_slot_connector"
                for pin in slot_pins
            )
        )
        pin18 = next(pin for pin in slot_pins if pin["pin_number"] == "18")
        self.assertAlmostEqual(float(pin18["x"]), 409.77, places=2)
        self.assertAlmostEqual(float(pin18["y"]), 1331.34, places=2)

    def test_trace_cut_annotation_marks_scissors_gap_groups(self) -> None:
        left = schematic_nets.Segment(
            segment_id=1,
            path_index=1,
            sub_index=0,
            x1=10.0,
            y1=100.0,
            x2=40.0,
            y2=100.0,
            stroke="rgb(0%, 50.195312%, 0%)",
            stroke_width=6.0,
            fill="none",
            kind="wire",
        )
        right = schematic_nets.Segment(
            segment_id=2,
            path_index=2,
            sub_index=0,
            x1=62.0,
            y1=100.0,
            x2=100.0,
            y2=100.0,
            stroke="rgb(0%, 50.195312%, 0%)",
            stroke_width=6.0,
            fill="none",
            kind="wire",
        )
        groups = [
            {"group_id": "N0001", "review_flags": []},
            {"group_id": "N0002", "review_flags": []},
        ]

        schematic_nets.mark_explicit_scissors_trace_cut_groups(
            groups,
            [left, right],
            {1: "N0001", 2: "N0002"},
            [{"text": "Trace cut", "x": 51.0, "y": 91.0}],
        )

        self.assertEqual(
            [group["review_flags"] for group in groups],
            [["explicit_scissors_trace_cut_open"], ["explicit_scissors_trace_cut_open"]],
        )

    def test_j1_connector_pins_extend_to_visible_40_in_normal_extraction(self) -> None:
        root = prepared_schematic_root()
        texts = schematic_nets.parse_text_nodes(root)
        components = schematic_nets.parse_components(root)
        segments, _markers, _summary = schematic_nets.extract_connection_geometry(root)
        pins = schematic_nets.build_pin_candidates(
            texts,
            components,
            segments=segments,
            root=root,
            expected_connector_catalog=self.connector_catalog(),
        )
        j1_pins = [pin for pin in pins if pin.get("refdes") == "J1"]

        self.assertEqual(
            sorted(
                (str(pin.get("pin_number") or "") for pin in j1_pins),
                key=schematic_nets.pin_number_sort_key,
            ),
            self.connector_catalog()["J1"],
        )
        self.assertTrue(
            all(pin.get("source") == "svg_text_in_static_j1_cpu_connector" for pin in j1_pins)
        )

    def test_j5_pin_40_uses_local_gnd_stub_when_bus_projection_is_loose(self) -> None:
        root = prepared_schematic_root()
        texts = schematic_nets.parse_text_nodes(root)
        components = schematic_nets.parse_components(root)
        segments, _markers, _summary = schematic_nets.extract_connection_geometry(root)
        pins = schematic_nets.build_pin_candidates(
            texts,
            components,
            segments=segments,
            root=root,
            expected_connector_catalog=self.connector_catalog(),
        )
        [j5_40] = [
            pin
            for pin in pins
            if pin.get("refdes") == "J5" and str(pin.get("pin_number") or "") == "40"
        ]

        self.assertEqual(j5_40.get("static_connector_pin_point"), "local_wire")
        self.assertEqual(j5_40.get("max_pin_distance"), 1.5)
        self.assertAlmostEqual(float(j5_40["x"]), 435.06, places=2)
        self.assertAlmostEqual(float(j5_40["y"]), 1093.32, places=2)

    def test_j5_pins_near_bus_backbone_are_not_false_connections(self) -> None:
        dry_run_path = Path(".tmp/schematic-net-dry-run/net_candidates.json")
        if not dry_run_path.is_file():
            self.skipTest(
                "Run tools/dry_run_extract_schematic_nets.py to generate the full dry-run payload"
            )
        payload = json.loads(dry_run_path.read_text(encoding="utf-8"))
        pin_ids_by_pin = {
            f"{pin['refdes']}.{pin['pin_number']}": int(pin["pin_candidate_id"])
            for pin in payload["pin_candidates"]
            if pin.get("refdes") == "J5"
        }
        connected_pin_ids = {
            int(row["pin_candidate_id"])
            for row in payload["pin_net_candidates"]
            if str(row.get("pin_candidate_id") or "").isdigit()
        }

        for pin in ["J5.3", "J5.4", "J5.6", "J5.9", "J5.12", "J5.13"]:
            self.assertIn(pin, pin_ids_by_pin)
            self.assertNotIn(pin_ids_by_pin[pin], connected_pin_ids)

        nets_by_label = {
            str(label): set(net.get("pins") or [])
            for net in payload["logical_nets"]
            for label in net.get("labels", [])
        }
        rail_tied_pins: dict[str, set[str]] = {}
        for net in payload["logical_nets"]:
            for rail in net.get("rail_ties", []):
                rail_tied_pins.setdefault(str(rail), set()).update(
                    str(pin) for pin in net.get("pins") or []
                )
        self.assertIn("J5.15", rail_tied_pins["+5V"])
        self.assertIn("J5.14", nets_by_label["GS_RW"])
        self.assertNotIn("J5.13", nets_by_label["GS_RW"])

    def test_r5_network_pins_are_synthesized_from_geometry_in_normal_extraction(self) -> None:
        root = prepared_schematic_root()
        texts = schematic_nets.parse_text_nodes(root)
        components = schematic_nets.parse_components(root)
        segments, _markers, _summary = schematic_nets.extract_connection_geometry(root)
        pins = schematic_nets.build_pin_candidates(texts, components, segments=segments, root=root)
        r5_pins = [
            pin
            for pin in pins
            if pin.get("refdes") == "R5"
            and str(pin.get("source") or "").startswith("synthetic_r5_network")
        ]
        by_pin = {str(pin.get("pin_number") or ""): pin for pin in r5_pins}

        self.assertEqual(
            sorted(by_pin, key=schematic_nets.pin_number_sort_key),
            [str(pin) for pin in range(1, 11)],
        )
        self.assertEqual(by_pin["1"].get("r5_unit"), "C")
        self.assertEqual(by_pin["6"].get("r5_unit"), "5/9")
        self.assertEqual(by_pin["10"].get("r5_unit"), "9/9")
        self.assertAlmostEqual(float(by_pin["1"]["x"]), 1666.86, places=2)
        self.assertAlmostEqual(float(by_pin["1"]["y"]), 541.32, places=2)
        self.assertAlmostEqual(float(by_pin["6"]["x"]), 1690.2, places=2)
        self.assertAlmostEqual(float(by_pin["6"]["y"]), 584.0, places=2)
        self.assertEqual(by_pin["6"].get("max_pin_distance"), 3.6)

    def test_connector_pin_catalog_uses_workbench_ssot_view(self) -> None:
        catalog = self.connector_catalog()
        conn = sqlite3.connect(schematic_nets.DEFAULT_DB)
        try:
            rows = conn.execute(
                """
                SELECT refdes, MAX(connector_pin_count) AS pin_count
                FROM v_connector_pin_catalog
                GROUP BY refdes
                ORDER BY refdes
                """
            ).fetchall()
        finally:
            conn.close()

        self.assertEqual(
            {refdes: len(catalog[refdes]) for refdes, _count in rows},
            {refdes: int(count) for refdes, count in rows},
        )

    def test_unlabeled_cache_board_caps_are_reproduced_from_vector_symbols(self) -> None:
        root = prepared_schematic_root()
        texts = schematic_nets.parse_text_nodes(root)
        components = schematic_nets.parse_components(root)
        segments, _markers, _summary = schematic_nets.extract_connection_geometry(root)
        pins = schematic_nets.build_pin_candidates(texts, components, segments=segments, root=root)
        pins_by_refdes: dict[str, list[dict[str, object]]] = {}
        for pin in pins:
            pins_by_refdes.setdefault(str(pin.get("refdes") or ""), []).append(pin)

        self.assertEqual(
            {refdes for refdes in pins_by_refdes if refdes.startswith("CB_C")},
            {"CB_C1", "CB_C2", "CB_C3", "CB_C4", "CB_C5"},
        )
        for refdes in ("CB_C1", "CB_C2", "CB_C3", "CB_C4", "CB_C5"):
            self.assertEqual(
                sorted(str(pin.get("pin_number") or "") for pin in pins_by_refdes[refdes]),
                ["1", "2"],
            )
            self.assertTrue(
                all(
                    pin.get("source") == "synthetic_cache_card_capacitor_pin_from_vector_symbol"
                    for pin in pins_by_refdes[refdes]
                )
            )

    def test_exceptions_downgrade_matching_findings(self) -> None:
        exceptions = [
            verify.ExceptionRule(
                exception_id="one-pin-ok",
                check_id="net.pin_count.one",
                object_type="logical_net",
                object_id="L0001",
                reason="intentional test stub",
            )
        ]
        findings: list[dict[str, object]] = []

        verify.finding(
            findings,
            exceptions,
            "hard_error",
            "net.pin_count.one",
            "logical_net",
            "L0001",
            "Logical net has only one pin.",
        )

        self.assertEqual(findings[0]["severity"], "allowed_exception")
        self.assertEqual(findings[0]["exception_id"], "one-pin-ok")

    def test_findings_sort_in_dependency_order_with_natural_ids(self) -> None:
        rows = [
            {"severity": "hard_error", "check_id": "net.pin_count.one", "object_id": "L0001"},
            {
                "severity": "hard_error",
                "check_id": "component.pin_count.passive",
                "object_id": "C10",
            },
            {"severity": "hard_error", "check_id": "pin.multiple_nets", "object_id": "U1.1"},
            {
                "severity": "hard_error",
                "check_id": "component.pin_count.passive",
                "object_id": "C2",
            },
            {"severity": "needs_review", "check_id": "bus_tap.unlabeled", "object_id": "N1@1,2"},
        ]

        ordered = sorted(rows, key=verify.finding_sort_key)

        self.assertEqual(
            [(row["check_id"], row["object_id"]) for row in ordered],
            [
                ("component.pin_count.passive", "C2"),
                ("component.pin_count.passive", "C10"),
                ("pin.multiple_nets", "U1.1"),
                ("net.pin_count.one", "L0001"),
                ("bus_tap.unlabeled", "N1@1,2"),
            ],
        )

    def test_run_writes_review_csv_and_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            dry = root / "dry"
            out = root / "out"
            dry.mkdir()
            (dry / "net_candidates.json").write_text(
                json.dumps({"logical_nets": [logical_net("L0001", ["U1.1"], ["ONEPIN"])]}),
                encoding="utf-8",
            )

            findings = verify.run(dry, out, None)

            self.assertTrue(
                any(
                    row["check_id"] == "net.pin_count.one" and row["object_id"] == "L0001"
                    for row in findings
                )
            )
            self.assertTrue((out / "findings.csv").is_file())
            self.assertTrue((out / "findings.json").is_file())
            self.assertTrue((out / "review.md").is_file())


if __name__ == "__main__":
    unittest.main()
