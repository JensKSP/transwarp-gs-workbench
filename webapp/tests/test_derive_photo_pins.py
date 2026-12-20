"""Unit coverage for the photo-pin derivation tools.

These three scripts are not exercised by the coverage harness's script lane, so
the geometry helpers, error guards, and CLI ``main`` entry points are covered
directly here. The happy paths reuse the real Workbench SSOT database
(``app.DEFAULT_DB``); the degenerate cases use synthetic fixtures.
"""

from __future__ import annotations

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from tools import derive_photo_pin_positions as photo
from tools import derive_plcc_edge_photo_pin_positions as plcc
from tools import derive_r5_solder_side_photo_pins as r5
from webapp import app

REPO_ROOT = Path(__file__).resolve().parents[2]
TMP = REPO_ROOT / ".tmp"


class LoadClicksTest(unittest.TestCase):
    def test_load_clicks_filters_non_dict_entries(self) -> None:
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "clicks.json"
            path.write_text(json.dumps([{"a": 1}, "skip", 7]), encoding="utf-8")
            for module in (photo, plcc, r5):
                self.assertEqual(module.load_clicks(path), [{"a": 1}])


class DerivePhotoPinTest(unittest.TestCase):
    def test_derive_for_click_returns_empty_for_unknown_photo(self) -> None:
        rows = photo.derive_for_click(
            app.DEFAULT_DB,
            {"photo_id": 999999, "refdes": "NOPE", "target_pin_number": "1", "x": 0.5, "y": 0.5},
        )
        self.assertEqual(rows, [])

    def test_derive_for_click_returns_empty_for_unknown_target_pad(self) -> None:
        rows = photo.derive_for_click(
            app.DEFAULT_DB,
            {"photo_id": 1, "refdes": "U15", "target_pin_number": "999999", "x": 0.6, "y": 0.5},
        )
        self.assertEqual(rows, [])

    def test_derive_for_click_returns_empty_when_pin1_position_missing(self) -> None:
        with mock.patch.object(
            app, "query_one", side_effect=[{"width_px": 1, "height_px": 1, "view_name": "v"}, None]
        ):
            with mock.patch.object(app, "component_by_refdes", return_value={"component_id": 1}):
                rows = photo.derive_for_click(
                    app.DEFAULT_DB,
                    {"photo_id": 1, "refdes": "U15", "target_pin_number": "2", "x": 0.5, "y": 0.5},
                )
        self.assertEqual(rows, [])

    def test_derive_for_click_returns_empty_when_footprint_missing(self) -> None:
        with mock.patch.object(
            app,
            "query_one",
            side_effect=[{"width_px": 1, "height_px": 1, "view_name": "v"}, {"x": 0.1, "y": 0.1}],
        ):
            with mock.patch.object(app, "component_by_refdes", return_value={"component_id": 1}):
                with mock.patch.object(app, "component_footprint_payload", return_value={}):
                    rows = photo.derive_for_click(
                        app.DEFAULT_DB,
                        {
                            "photo_id": 1,
                            "refdes": "U15",
                            "target_pin_number": "2",
                            "x": 0.5,
                            "y": 0.5,
                        },
                    )
        self.assertEqual(rows, [])

    def test_derive_for_click_returns_empty_when_view_missing(self) -> None:
        with mock.patch.object(
            app,
            "query_one",
            side_effect=[{"width_px": 1, "height_px": 1, "view_name": "v"}, {"x": 0.1, "y": 0.1}],
        ):
            with mock.patch.object(app, "component_by_refdes", return_value={"component_id": 1}):
                with mock.patch.object(
                    app, "component_footprint_payload", return_value={"views": []}
                ):
                    with mock.patch.object(
                        app, "photo_pin_clicker_view_for_photo", return_value=None
                    ):
                        rows = photo.derive_for_click(
                            app.DEFAULT_DB,
                            {
                                "photo_id": 1,
                                "refdes": "U15",
                                "target_pin_number": "2",
                                "x": 0.5,
                                "y": 0.5,
                            },
                        )
        self.assertEqual(rows, [])

    def test_main_writes_outputs(self) -> None:
        with TemporaryDirectory(dir=TMP) as tmp:
            tmp_path = Path(tmp)
            clicks = tmp_path / "clicks.json"
            clicks.write_text(
                json.dumps(
                    [{"photo_id": 1, "refdes": "U15", "target_pin_number": "23", "x": 0.6, "y": 0.5}]
                ),
                encoding="utf-8",
            )
            out_json = tmp_path / "out.json"
            out_csv = tmp_path / "out.csv"
            with mock.patch(
                "sys.argv",
                [
                    "derive",
                    "--db",
                    str(app.DEFAULT_DB),
                    "--clicks",
                    str(clicks),
                    "--out-json",
                    str(out_json),
                    "--out-csv",
                    str(out_csv),
                ],
            ):
                self.assertEqual(photo.main(), 0)
            self.assertTrue(out_json.exists())
            self.assertTrue(out_csv.exists())
            self.assertGreater(len(json.loads(out_json.read_text(encoding="utf-8"))), 0)


class DeriveR5Test(unittest.TestCase):
    def test_endpoint_clicks_filter_branches(self) -> None:
        clicks = [
            {"photo_id": 1, "refdes": "R5", "target_pin_number": "1", "x": 0, "y": 0},  # wrong photo
            {"photo_id": 3, "refdes": "U1", "target_pin_number": "1", "x": 0, "y": 0},  # wrong ref
            {"photo_id": 3, "refdes": "R5", "target_pin_number": "5", "x": 0, "y": 0},  # not 1/10
            {"photo_id": 3, "refdes": "R5", "target_pin_number": "1", "x": 0.1, "y": 0.2},
        ]
        endpoints = r5.r5_endpoint_clicks(clicks)
        self.assertEqual(set(endpoints), {"1"})

    def test_pin_sort_key_handles_non_digit(self) -> None:
        self.assertEqual(r5.pin_sort_key("A2"), (1, "A2"))

    def test_derive_rows_requires_photo_and_component(self) -> None:
        clicks = [
            {"photo_id": 3, "refdes": "R5", "target_pin_number": "1", "x": 0.1, "y": 0.2},
            {"photo_id": 3, "refdes": "R5", "target_pin_number": "10", "x": 0.9, "y": 0.8},
        ]
        with mock.patch.object(app, "query_one", return_value=None):
            with self.assertRaises(SystemExit):
                r5.derive_rows(app.DEFAULT_DB, clicks)
        with mock.patch.object(
            app, "query_one", return_value={"width_px": 1, "height_px": 1, "view_name": "v"}
        ):
            with mock.patch.object(app, "component_by_refdes", return_value=None):
                with self.assertRaises(SystemExit):
                    r5.derive_rows(app.DEFAULT_DB, clicks)

    def test_main_writes_outputs(self) -> None:
        with TemporaryDirectory(dir=TMP) as tmp:
            tmp_path = Path(tmp)
            clicks = tmp_path / "clicks.json"
            clicks.write_text(
                json.dumps(
                    [
                        {"photo_id": 3, "refdes": "R5", "target_pin_number": "1", "x": 0.1, "y": 0.2},
                        {"photo_id": 3, "refdes": "R5", "target_pin_number": "10", "x": 0.9, "y": 0.8},
                    ]
                ),
                encoding="utf-8",
            )
            out_json = tmp_path / "out.json"
            out_csv = tmp_path / "out.csv"
            with mock.patch(
                "sys.argv",
                [
                    "derive",
                    "--db",
                    str(app.DEFAULT_DB),
                    "--clicks",
                    str(clicks),
                    "--out-json",
                    str(out_json),
                    "--out-csv",
                    str(out_csv),
                ],
            ):
                self.assertEqual(r5.main(), 0)
            self.assertEqual(len(json.loads(out_json.read_text(encoding="utf-8"))), 10)


class DerivePlccTest(unittest.TestCase):
    SQUARE_PADS = {
        "40": (0.0, 0.0),
        "6": (10.0, 0.0),
        "7": (10.0, 2.0),
        "17": (10.0, 10.0),
        "18": (8.0, 10.0),
        "28": (0.0, 10.0),
        "29": (0.0, 8.0),
        "39": (0.0, 2.0),
    }

    def _u15_inputs(self):
        pads = [{"pin_number": pin, "x": x, "y": y} for pin, (x, y) in self.SQUARE_PADS.items()]
        clicks_by_point = {
            point_key: {
                "x": self.SQUARE_PADS[pin][0] * 2.0,
                "y": self.SQUARE_PADS[pin][1] * 2.0,
            }
            for point_key, pin in plcc.U15_SOLDER_SIDE_ANCHOR_PINS.items()
        }
        photo_row = {"width_px": 100.0, "height_px": 200.0, "view_name": "solder_side"}
        return pads, clicks_by_point, photo_row

    def test_solve_and_affine_via_u15_socket_group(self) -> None:
        pads, clicks_by_point, photo_row = self._u15_inputs()
        rows = plcc.derive_u15_solder_socket_group(
            Path("ignored.sqlite"), (3, "U15", "solder_side"), clicks_by_point, pads, photo_row
        )
        self.assertEqual(len(rows), len(self.SQUARE_PADS))
        by_pin = {row["pin_number"]: row for row in rows}
        # The synthetic transform is a pure 2x scale → recovered coordinates double.
        self.assertAlmostEqual(by_pin["6"]["x"], 20.0, places=3)
        self.assertEqual(by_pin["6"]["derivation_method"], "plcc_socket_footprint_affine_121")

    def test_u15_socket_group_reports_missing_anchor_clicks(self) -> None:
        pads, clicks_by_point, photo_row = self._u15_inputs()
        clicks_by_point.pop("top_start")
        with self.assertRaisesRegex(ValueError, "socket anchor clicks"):
            plcc.derive_u15_solder_socket_group(
                Path("x"), (3, "U15", "solder_side"), clicks_by_point, pads, photo_row
            )

    def test_u15_socket_group_reports_missing_anchor_pad(self) -> None:
        pads, clicks_by_point, photo_row = self._u15_inputs()
        pads = [pad for pad in pads if pad["pin_number"] != "40"]
        with self.assertRaisesRegex(ValueError, "missing anchor pin"):
            plcc.derive_u15_solder_socket_group(
                Path("x"), (3, "U15", "solder_side"), clicks_by_point, pads, photo_row
            )

    def test_grouped_clicks_skips_blank_point_key(self) -> None:
        grouped = plcc.grouped_clicks(
            [
                {"photo_id": 1, "refdes": "U15", "footprint_view": "component_side", "point_key": ""},
                {
                    "photo_id": 1,
                    "refdes": "U15",
                    "footprint_view": "component_side",
                    "point_key": "top_start",
                },
            ]
        )
        self.assertEqual(list(grouped[(1, "U15", "component_side")]), ["top_start"])

    def test_affine_requires_four_pairs(self) -> None:
        with self.assertRaisesRegex(ValueError, "four point pairs"):
            plcc.affine_from_points([(0, 0)], [(0, 0)])

    def test_apply_affine_applies_transform(self) -> None:
        self.assertEqual(plcc.apply_affine((2, 0, 1, 0, 3, 4), (5, 6)), (11, 22))

    def test_photo_point_from_side_rejects_degenerate_span(self) -> None:
        side_pads = [{"x": 1.0, "y": 5.0}, {"x": 1.0, "y": 5.0}]
        clicks_by_point = {"top_start": {"x": 0.0, "y": 0.0}, "top_end": {"x": 1.0, "y": 0.0}}
        with self.assertRaisesRegex(ValueError, "no usable footprint span"):
            plcc.photo_point_from_side(side_pads[0], side_pads, clicks_by_point, "top", (0.5, 0.5))

    def test_inward_normal_points_toward_center(self) -> None:
        normal = plcc.inward_normal((1.0, 0.0), (0.0, 0.0), (0.0, 5.0))
        self.assertEqual(normal, (0.0, 1.0))

    def test_view_for_footprint_branches(self) -> None:
        with mock.patch.object(app, "component_footprint_payload", return_value={}):
            self.assertIsNone(plcc.view_for_footprint(app.DEFAULT_DB, "U15", "back", "solder_side"))
        with mock.patch.object(
            app, "component_footprint_payload", return_value={"views": [{"view": "match"}]}
        ):
            self.assertEqual(
                plcc.view_for_footprint(app.DEFAULT_DB, "U15", "back", "match"),
                {"view": "match"},
            )
        with mock.patch.object(
            app, "component_footprint_payload", return_value={"views": [{"view": "other"}]}
        ):
            with mock.patch.object(
                app, "photo_pin_clicker_view_for_photo", return_value={"view": "fallback"}
            ):
                self.assertEqual(
                    plcc.view_for_footprint(app.DEFAULT_DB, "U15", "back", "nope"),
                    {"view": "fallback"},
                )

    def test_derive_group_reports_missing_edge_clicks(self) -> None:
        with self.assertRaisesRegex(ValueError, "missing edge clicks"):
            plcc.derive_group(app.DEFAULT_DB, (1, "U15", "component_side"), {})

    def test_derive_group_reports_unknown_photo(self) -> None:
        full = {key: {"x": 0.5, "y": 0.5} for key in app.PLCC_EDGE_POINT_KEYS}
        with self.assertRaisesRegex(ValueError, "unknown photo_id"):
            plcc.derive_group(app.DEFAULT_DB, (999999, "U15", "component_side"), full)

    def test_derive_group_reports_missing_view(self) -> None:
        full = {key: {"x": 0.5, "y": 0.5} for key in app.PLCC_EDGE_POINT_KEYS}
        with mock.patch.object(
            app, "query_one", return_value={"width_px": 1, "height_px": 1, "view_name": "v"}
        ):
            with mock.patch.object(plcc, "view_for_footprint", return_value=None):
                with self.assertRaisesRegex(ValueError, "no footprint view"):
                    plcc.derive_group(app.DEFAULT_DB, (1, "U15", "component_side"), full)

    def test_derive_group_returns_empty_when_no_pad_bounds(self) -> None:
        full = {key: {"x": 0.5, "y": 0.5} for key in app.PLCC_EDGE_POINT_KEYS}
        with mock.patch.object(
            app, "query_one", return_value={"width_px": 1, "height_px": 1, "view_name": "v"}
        ):
            with mock.patch.object(plcc, "view_for_footprint", return_value={"pads": []}):
                self.assertEqual(
                    plcc.derive_group(app.DEFAULT_DB, (1, "U15", "component_side"), full), []
                )

    def test_main_writes_outputs(self) -> None:
        edge = {
            "top_start": (0.2, 0.2),
            "top_end": (0.8, 0.2),
            "right_start": (0.8, 0.2),
            "right_end": (0.8, 0.8),
            "bottom_start": (0.8, 0.8),
            "bottom_end": (0.2, 0.8),
            "left_start": (0.2, 0.8),
            "left_end": (0.2, 0.2),
        }
        clicks = [
            {
                "photo_id": 1,
                "refdes": "U15",
                "footprint_view": "component_side",
                "point_key": point_key,
                "x": x,
                "y": y,
            }
            for point_key, (x, y) in edge.items()
        ]
        with TemporaryDirectory(dir=TMP) as tmp:
            tmp_path = Path(tmp)
            clicks_path = tmp_path / "clicks.json"
            clicks_path.write_text(json.dumps(clicks), encoding="utf-8")
            out_json = tmp_path / "out.json"
            out_csv = tmp_path / "out.csv"
            with mock.patch(
                "sys.argv",
                [
                    "derive",
                    "--db",
                    str(app.DEFAULT_DB),
                    "--clicks",
                    str(clicks_path),
                    "--out-json",
                    str(out_json),
                    "--out-csv",
                    str(out_csv),
                ],
            ):
                self.assertEqual(plcc.main(), 0)
            self.assertGreater(len(json.loads(out_json.read_text(encoding="utf-8"))), 0)


if __name__ == "__main__":
    unittest.main()
