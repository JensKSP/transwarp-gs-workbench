from __future__ import annotations

import http.client
import tempfile
import threading
import unittest
import warnings
from pathlib import Path
from unittest import mock

from webapp import app

warnings.simplefilter("ignore", DeprecationWarning)


class AppClickerPersistenceTest(unittest.TestCase):
    def test_photo_pin_clicker_loaders_and_target_pad_fallbacks(self) -> None:
        with tempfile.TemporaryDirectory(dir=app.PROJECT_ROOT / ".tmp") as tmpdir:
            scratch = Path(tmpdir) / "photo-pin-clicks.json"
            with mock.patch.object(app, "PHOTO_PIN_CLICKER_SCRATCH", scratch):
                self.assertEqual(app.photo_pin_clicker_load_clicks(), [])
                scratch.write_text("{bad", encoding="utf-8")
                self.assertEqual(app.photo_pin_clicker_load_clicks(), [])
                scratch.write_text('{"not": "a list"}', encoding="utf-8")
                self.assertEqual(app.photo_pin_clicker_load_clicks(), [])
                scratch.write_text('[{"photo_id": 1}, "ignored"]', encoding="utf-8")
                self.assertEqual(app.photo_pin_clicker_load_clicks(), [{"photo_id": 1}])

        self.assertIsNone(app.footprint_pad_bounds([]))
        self.assertIsNone(app.photo_pin_clicker_opposite_center_pad([]))
        self.assertIsNone(app.photo_pin_clicker_target_pad({"pads": [{"pin_number": "1"}]}))
        fallback = app.photo_pin_clicker_target_pad(
            {
                "pads": [
                    {"pin_number": "1", "x": 0, "y": 0},
                    {"pin_number": "2", "x": 3, "y": 4},
                    {"pin_number": "3", "x": 1, "y": 1},
                ]
            }
        )
        self.assertEqual(fallback["pin_number"], "2")

        self.assertFalse(app.package_is_through_hole_like({"package_name": "SOIC-14"}))
        self.assertTrue(app.package_is_through_hole_like({"package_name": "DIP-28"}))
        self.assertTrue(app.package_is_through_hole_like({"socket_mounting": "through-hole"}))

    def test_photo_pin_clicker_replaces_same_target_in_temp_scratch(self) -> None:
        with tempfile.TemporaryDirectory(dir=app.PROJECT_ROOT / ".tmp") as tmpdir:
            scratch = Path(tmpdir) / "photo-pin-clicks.json"
            with mock.patch.object(app, "PHOTO_PIN_CLICKER_SCRATCH", scratch):
                click = app.photo_pin_clicker_store_click(
                    app.DEFAULT_DB,
                    {
                        "photo_id": 1,
                        "refdes": "u15",
                        "target_pin_number": "23",
                        "x": 0.25,
                        "y": 0.5,
                        "notes": "first",
                    },
                )
                self.assertEqual(click["refdes"], "U15")
                self.assertEqual(click["view_name"], "front")

                replacement = app.photo_pin_clicker_store_click(
                    app.DEFAULT_DB,
                    {
                        "photo_id": 1,
                        "refdes": "U15",
                        "target_pin_number": "23",
                        "x": 0.3,
                        "y": 0.6,
                    },
                )
                self.assertEqual(replacement["x"], 0.3)
                self.assertEqual(len(app.photo_pin_clicker_load_clicks()), 1)
                self.assertIn(("1", "U15", "23"), app.photo_pin_clicker_saved_by_key())
                self.assertEqual(
                    app.photo_pin_clicker_clicks_response()["scratch_path"],
                    str(scratch.relative_to(app.PROJECT_ROOT)),
                )

                with self.assertRaisesRegex(ValueError, "coordinates"):
                    app.photo_pin_clicker_store_click(
                        app.DEFAULT_DB,
                        {
                            "photo_id": 1,
                            "refdes": "U15",
                            "target_pin_number": "23",
                            "x": 2,
                            "y": 0.6,
                        },
                    )
                with self.assertRaisesRegex(ValueError, "required"):
                    app.photo_pin_clicker_store_click(
                        app.DEFAULT_DB,
                        {
                            "photo_id": 1,
                            "refdes": "U15",
                            "target_pin_number": "",
                            "x": 0.2,
                            "y": 0.6,
                        },
                    )
                with self.assertRaisesRegex(ValueError, "unknown component or photo"):
                    app.photo_pin_clicker_store_click(
                        app.DEFAULT_DB,
                        {
                            "photo_id": 999,
                            "refdes": "U15",
                            "target_pin_number": "23",
                            "x": 0.2,
                            "y": 0.6,
                        },
                    )
                with self.assertRaisesRegex(ValueError, "target pin"):
                    app.photo_pin_clicker_store_click(
                        app.DEFAULT_DB,
                        {
                            "photo_id": 1,
                            "refdes": "U15",
                            "target_pin_number": "999",
                            "x": 0.2,
                            "y": 0.6,
                        },
                    )

    def test_photo_component_clicker_persists_boxes_and_history_to_temp_scratch(self) -> None:
        with tempfile.TemporaryDirectory(dir=app.PROJECT_ROOT / ".tmp") as tmpdir:
            scratch = Path(tmpdir) / "photo-component-clicks.json"
            history = Path(tmpdir) / "photo-component-history.jsonl"
            with (
                mock.patch.object(app, "PHOTO_COMPONENT_CLICKER_SCRATCH", scratch),
                mock.patch.object(app, "PHOTO_COMPONENT_CLICKER_HISTORY", history),
            ):
                box = app.photo_component_clicker_store_click(
                    app.DEFAULT_DB,
                    {
                        "photo_id": 1,
                        "refdes": "U15",
                        "kind": "box",
                        "bbox_x1": 0.4,
                        "bbox_y1": 0.2,
                        "bbox_x2": 0.2,
                        "bbox_y2": 0.6,
                    },
                )
                self.assertEqual(box["kind"], "box")
                self.assertAlmostEqual(box["x"], 0.3)
                self.assertTrue(history.read_text(encoding="utf-8").strip())

                pin1 = app.photo_component_clicker_store_click(
                    app.DEFAULT_DB,
                    {"photo_id": 1, "refdes": "U15", "kind": "pin1", "x": 0.2, "y": 0.3},
                )
                self.assertEqual(pin1["reference_pin_number"], "")
                saved = app.photo_component_clicker_saved_by_key()
                self.assertIn(("1", "U15", "box", ""), saved)
                self.assertIn(("1", "U15", "pin1", ""), saved)
                self.assertEqual(
                    app.photo_component_clicker_saved_clicks(saved, 1, "U15", "")["pin1"],
                    pin1,
                )
                saved_reference = {
                    ("1", "U15", "reference_pin", "23"): {
                        "kind": "reference_pin",
                        "reference_pin_number": "23",
                    }
                }
                self.assertEqual(
                    app.photo_component_clicker_saved_clicks(saved_reference, 1, "U15", "99")[
                        "reference_pin"
                    ]["reference_pin_number"],
                    "23",
                )
                self.assertEqual(len(app.photo_component_clicker_clicks_response()["clicks"]), 2)

                with self.assertRaisesRegex(ValueError, "kind must"):
                    app.photo_component_clicker_store_click(
                        app.DEFAULT_DB,
                        {"photo_id": 1, "refdes": "U15", "kind": "bad", "x": 0.1, "y": 0.1},
                    )
                with self.assertRaisesRegex(ValueError, "non-zero"):
                    app.photo_component_clicker_store_click(
                        app.DEFAULT_DB,
                        {
                            "photo_id": 1,
                            "refdes": "U15",
                            "kind": "box",
                            "bbox_x1": 0.1,
                            "bbox_y1": 0.1,
                            "bbox_x2": 0.1,
                            "bbox_y2": 0.2,
                        },
                    )
                with self.assertRaisesRegex(ValueError, "photo_id and refdes"):
                    app.photo_component_clicker_store_click(
                        app.DEFAULT_DB,
                        {"photo_id": 0, "refdes": "U15", "kind": "center", "x": 0.1, "y": 0.1},
                    )
                with self.assertRaisesRegex(ValueError, "reference_pin_number"):
                    app.photo_component_clicker_store_click(
                        app.DEFAULT_DB,
                        {
                            "photo_id": 1,
                            "refdes": "U15",
                            "kind": "reference_pin",
                            "x": 0.1,
                            "y": 0.1,
                        },
                    )
                with self.assertRaisesRegex(ValueError, "reference pin"):
                    app.photo_component_clicker_store_click(
                        app.DEFAULT_DB,
                        {
                            "photo_id": 1,
                            "refdes": "U15",
                            "kind": "reference_pin",
                            "reference_pin_number": "999",
                            "x": 0.1,
                            "y": 0.1,
                        },
                    )

    def test_plcc_edge_clicker_persists_edge_points_to_temp_scratch(self) -> None:
        with tempfile.TemporaryDirectory(dir=app.PROJECT_ROOT / ".tmp") as tmpdir:
            scratch = Path(tmpdir) / "plcc-edge-clicks.json"
            with mock.patch.object(app, "PLCC_EDGE_CLICKER_SCRATCH", scratch):
                estimate = app.plcc_edge_clicker_estimate(
                    {"pin_ring_box": {"x1": 0.1, "y1": 0.2, "x2": 0.8, "y2": 0.9}},
                    "bottom_end",
                )
                self.assertEqual(estimate["x"], 0.1)
                self.assertIsNone(app.plcc_edge_clicker_estimate({}, "top_start"))

                click = app.plcc_edge_clicker_store_click(
                    app.DEFAULT_DB,
                    {
                        "photo_id": 1,
                        "refdes": "U15",
                        "footprint_view": "component_side",
                        "point_key": "top_start",
                        "x": 0.11,
                        "y": 0.22,
                    },
                )
                self.assertEqual(click["side"], "top")
                self.assertIn(
                    ("1", "U15", "component_side", "top_start"),
                    app.plcc_edge_clicker_saved_by_key(),
                )
                self.assertEqual(len(app.plcc_edge_clicker_clicks_response()["clicks"]), 1)

                with self.assertRaisesRegex(ValueError, "point_key"):
                    app.plcc_edge_clicker_store_click(
                        app.DEFAULT_DB,
                        {
                            "photo_id": 1,
                            "refdes": "U15",
                            "footprint_view": "component_side",
                            "point_key": "bad",
                            "x": 0.1,
                            "y": 0.2,
                        },
                    )
                with self.assertRaisesRegex(ValueError, "calibration"):
                    app.plcc_edge_clicker_store_click(
                        app.DEFAULT_DB,
                        {
                            "photo_id": 1,
                            "refdes": "U20",
                            "footprint_view": "component_side",
                            "point_key": "top_start",
                            "x": 0.1,
                            "y": 0.2,
                        },
                    )

    def test_post_requests_reject_other_sites_and_broken_data(self) -> None:
        server = app.ThreadingHTTPServer(("127.0.0.1", 0), app.WorkbenchHandler)
        server.quiet = True  # type: ignore[attr-defined]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        host = f"127.0.0.1:{server.server_port}"

        def post(path: str, body: bytes, origin: str = "") -> int:
            connection = http.client.HTTPConnection(host, timeout=10)
            headers = {"Content-Type": "application/json", **({"Origin": origin} if origin else {})}
            connection.request("POST", path, body, headers)
            status = connection.getresponse().status
            connection.close()
            return status

        stored = []
        try:
            with mock.patch.object(app, "database_readonly", return_value=False), mock.patch.object(
                app, "plcc_edge_clicker_store_click", side_effect=lambda _db, click: stored.append(click)
            ):
                path = "/api/dev/plcc-clicker/click"
                self.assertEqual(post(path, b"{}", "https://example.org"), 403)
                self.assertEqual(post(path, b"\xff\xfe"), 400)
                self.assertEqual(stored, [])
                self.assertEqual(post(path, b"{}", f"http://{host}"), 200)
                self.assertEqual(stored, [{}])
            self.assertEqual(post("/mcp", b"\xff\xfe"), 400)
        finally:
            server.shutdown()
            server.server_close()
            thread.join()

    def test_numbers_from_addresses_are_finite(self) -> None:
        for value in ("inf", "nan", "-inf", "x", None):
            self.assertEqual(app.number_value(value, 1), 1)
        self.assertEqual(app.number_value("2.5"), 2.5)


if __name__ == "__main__":
    unittest.main()
