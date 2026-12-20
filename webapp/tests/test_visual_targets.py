from __future__ import annotations

import math
import statistics
import unittest

from webapp import app


class VisualTargetsTest(unittest.TestCase):
    def test_component_visual_target_includes_schematic_symbol_segments(self) -> None:
        payload = app.visual_targets_payload(app.DEFAULT_DB, {"component": ["U30"]})

        target = payload["targets"][0]
        schematic_rows = target["positions"]["schematic"]
        self.assertGreaterEqual(len(schematic_rows), 1)
        first = schematic_rows[0]
        self.assertEqual(first["symbol_label"], "U30A")
        self.assertTrue(first["symbol_shape_refined"])
        self.assertGreater(len(first["symbol_shape_segments"]), 10)
        self.assertGreater(first["bbox_x2"], first["bbox_x1"])
        self.assertGreater(first["bbox_y2"], first["bbox_y1"])

    def test_component_photo_visual_target_uses_reviewed_body_geometry(self) -> None:
        payload = app.visual_targets_payload(
            app.DEFAULT_DB, {"component": ["U30", "U15"]}
        )
        targets = {target["refdes"]: target for target in payload["targets"]}

        self.assertGreaterEqual(len(payload["board_photos"]), 5)
        self.assertEqual(
            payload["board_photos"][0]["local_path"], "webapp/assets/photos/front.jpg"
        )
        self.assertEqual(payload["board_photos"][0]["width_px"], 6447)
        self.assertEqual(payload["board_photos"][0]["height_px"], 1876)

        u30_photo = targets["U30"]["positions"]["photos"][0]
        self.assertEqual(u30_photo["local_path"], "webapp/assets/photos/front.jpg")
        self.assertEqual(u30_photo["width_px"], 6447)
        self.assertEqual(u30_photo["height_px"], 1876)
        self.assertEqual(
            u30_photo["visual_geometry_source"], "component_photo_positions"
        )
        self.assertAlmostEqual(u30_photo["bbox_x1"], 0.8601380383739263)
        self.assertAlmostEqual(u30_photo["bbox_y1"], 0.0683801366255144)
        self.assertAlmostEqual(u30_photo["bbox_x2"], 0.8738770994939637)
        self.assertAlmostEqual(u30_photo["bbox_y2"], 0.17451868099939816)
        self.assertAlmostEqual(u30_photo["bbox_x1_px"], 5545.309933396703)
        self.assertAlmostEqual(u30_photo["bbox_y1_px"], 128.281136309465)
        self.assertAlmostEqual(u30_photo["bbox_x2_px"], 5633.885660437584)
        self.assertAlmostEqual(u30_photo["bbox_y2_px"], 327.39704555487094)
        self.assertEqual(u30_photo["photo_pin_count"], 14)

        u15_photo = targets["U15"]["positions"]["photos"][0]
        self.assertEqual(
            u15_photo["visual_geometry_source"], "component_photo_positions"
        )
        self.assertAlmostEqual(u15_photo["bbox_x1"], 0.2279732958169487)
        self.assertAlmostEqual(u15_photo["bbox_y1"], 0.2290052588605788)
        self.assertAlmostEqual(u15_photo["bbox_x2"], 0.31587721099908583)
        self.assertAlmostEqual(u15_photo["bbox_y2"], 0.525795664971236)
        self.assertEqual(u15_photo["calibration_count"], 1)

    def test_every_gate_of_a_chip_is_listed(self) -> None:
        payload = app.visual_targets_payload(
            app.DEFAULT_DB, {"component": ["U24", "U20"]}
        )
        u24, u20 = payload["targets"]

        rows = u24["positions"]["schematic"]
        self.assertEqual(
            sorted(row["symbol_label"] for row in rows), [f"U24{x}" for x in "ABCDEF"]
        )
        self.assertEqual([row["occurrence_index"] for row in rows], [1, 2, 3, 4, 5, 6])
        self.assertEqual(len({(row["x"], row["y"]) for row in rows}), 6)
        # A part can be opened alone, but the component opens with all of them.
        self.assertIn("&occurrence=2", rows[1]["deep_link"])
        self.assertEqual(
            u24["deep_links"]["schematic"], "/#tab=schematic&schematic=U24"
        )
        self.assertEqual(len(u20["positions"]["schematic"]), 1)

    def test_supply_rail_is_a_net_target(self) -> None:
        payload = app.visual_targets_payload(app.DEFAULT_DB, {"net": ["VCC", "nope"]})

        target = payload["targets"][0]
        self.assertEqual((target["label"], target["id"]), ("+5V", "net:rail:+5V"))
        self.assertGreater(len(target["net"]["pins"]), 100)
        self.assertIn("net=rail%3A%2B5V", target["deep_links"]["net"])
        self.assertEqual(payload["missing"], [{"kind": "net", "identifier": "nope"}])

    def test_cache_board_chips_have_the_same_pins_on_both_sides(self) -> None:
        # Pin 1 is beside the dot at the top right of the front and has a square pad on the back.
        rows = app.query_rows(
            app.DEFAULT_DB,
            """
            SELECT component.refdes, CAST(pin.pin_number AS INTEGER) AS number,
                   position.photo_id, position.x, position.y
            FROM component_photo_pin_positions AS position
            JOIN component_pins AS pin USING (component_pin_id)
            JOIN components AS component USING (component_id)
            WHERE position.photo_id IN (4, 5)
              AND component.refdes IN ('DATA', 'ROM', 'TAG1', 'TAG2')
            """,
        )
        arrows = app.query_rows(
            app.DEFAULT_DB,
            """
            SELECT refdes, photo_id, x, y, anchor FROM v_component_photo_pin1_positions
            WHERE photo_id IN (4, 5) AND refdes IN ('DATA', 'ROM', 'TAG1', 'TAG2')
            """,
        )
        pins = {
            (r["refdes"], r["number"], r["photo_id"]): (r["x"], r["y"]) for r in rows
        }
        self.assertEqual((len(pins), len(arrows)), (224, 8))
        for refdes in ("DATA", "ROM", "TAG1", "TAG2"):
            for number in range(1, 29):
                front, back = pins[refdes, number, 4], pins[refdes, number, 5]
                with self.subTest(refdes=refdes, pin=number):
                    self.assertAlmostEqual(front[0] + back[0], 0.99, delta=0.02)
                    self.assertAlmostEqual(front[1], back[1], delta=0.02)
        for arrow in arrows:
            photo = arrow["photo_id"]
            with self.subTest(refdes=arrow["refdes"], photo=photo):
                pin = pins[arrow["refdes"], 1, photo]
                self.assertLess(
                    abs(pin[0] - arrow["x"]) + abs(pin[1] - arrow["y"]), 0.01
                )
                # The arrow starts outside the chip: above right in front, above left on the back.
                self.assertEqual(
                    arrow["anchor"], "arrow_0" if photo == 4 else "arrow_270"
                )

    def main_board_pins(self) -> dict[int, dict[tuple[str, str], tuple[float, float]]]:
        """Pin positions in pixels: photos 1 and 2 show the front, photo 3 the solder side."""
        pins: dict[int, dict[tuple[str, str], tuple[float, float]]] = {
            1: {},
            2: {},
            3: {},
        }
        for row in app.query_rows(
            app.DEFAULT_DB,
            """
            SELECT component.refdes, pin.pin_number, position.photo_id,
                   position.x * photo.width_px AS x, position.y * photo.height_px AS y
            FROM component_photo_pin_positions AS position
            JOIN board_photos AS photo USING (photo_id)
            JOIN component_pins AS pin USING (component_pin_id)
            JOIN components AS component USING (component_id)
            WHERE position.photo_id IN (1, 2, 3)
            """,
        ):
            pins[row["photo_id"]][row["refdes"], row["pin_number"]] = (
                row["x"],
                row["y"],
            )
        return pins

    def test_no_two_main_board_pins_share_a_solder_joint(self) -> None:
        for photo, pins in self.main_board_pins().items():
            ordered = sorted(pins.items(), key=lambda item: item[1])
            for index, (pin, (x, y)) in enumerate(ordered):
                for other, (other_x, other_y) in ordered[index + 1 :]:
                    if other_x - x > 14:
                        break
                    with self.subTest(photo=photo, pins=(pin, other)):
                        self.assertGreater(math.dist((x, y), (other_x, other_y)), 14)

    def test_main_board_pins_are_at_the_same_place_on_both_sides(self) -> None:
        # The records of these two contradict each other, and only a measurement can tell.
        unresolved = {"CR1", "C14"}
        # Their pins are hidden on the front, so the front shows them at the edge of the part.
        hidden = {"U15", "U34"}
        pins = self.main_board_pins()
        back = pins[3]
        # Neighbouring solder joints are about 60 pixels apart.
        for photo in (1, 2):
            shared = [
                pin
                for pin in pins[photo]
                if pin in back and pin[0] not in unresolved | hidden
            ]
            self.assertGreater(len(shared), 350)
            fits = [
                statistics.linear_regression(
                    [pins[photo][pin][axis] for pin in shared],
                    [back[pin][axis] for pin in shared],
                )
                for axis in (0, 1)
            ]
            for pin in shared:
                expected = [
                    fit.slope * value + fit.intercept
                    for fit, value in zip(fits, pins[photo][pin], strict=True)
                ]
                with self.subTest(photo=photo, pin=pin):
                    self.assertLess(math.dist(expected, back[pin]), 56)

    def test_two_pin_parts_are_numbered_like_the_traces_beside_them(self) -> None:
        # Visible traces: R31 to R38 to U57, R1 to U48, and the short one between C7 and R2.
        pins = self.main_board_pins()
        for number in range(31, 39):
            with self.subTest(part=f"R{number}"):
                # Pin 2 is the end beside U57, which is on the left here.
                self.assertLess(
                    pins[3][f"R{number}", "2"][0], pins[3][f"R{number}", "1"][0]
                )
        for photo in (1, 2, 3):
            photo_pins = pins[photo]
            with self.subTest(photo=photo):
                gaps = {
                    (capacitor, resistor): math.dist(
                        photo_pins["C7", capacitor], photo_pins["R2", resistor]
                    )
                    for capacitor in "12"
                    for resistor in "12"
                }
                self.assertEqual(min(gaps, key=gaps.__getitem__), ("1", "2"))
                towards_u48 = 1 if photo == 3 else -1
                self.assertGreater(
                    (photo_pins["R1", "2"][0] - photo_pins["R1", "1"][0]) * towards_u48,
                    0,
                )

    def test_resistors_are_numbered_like_the_traces_on_the_component_side(
        self,
    ) -> None:
        # R17 to R30: the left end goes to the chips (pin 2), the right end to J5 (pin 1).
        # R39 and R40 do the same on the solder side.
        # R13 pin 1 is the end beside C37, R15 pin 2 is the end beside U33.
        pins = self.main_board_pins()
        numbers = (13, 15, *range(17, 31), 39, 40)
        for photo in (1, 2, 3):
            for part in (f"R{number}" for number in numbers):
                if (part, "1") not in pins[photo]:
                    continue  # A part without leads is visible on one side only.
                with self.subTest(photo=photo, part=part):
                    gap = pins[photo][part, "1"][0] - pins[photo][part, "2"][0]
                    if photo == 3:  # The solder side shows the board mirrored.
                        gap = -gap
                    self.assertGreater(gap, 0)
        for photo in (1, 2, 3):
            self.assertIn(("R13", "1"), pins[photo])
            self.assertIn(("R15", "1"), pins[photo])
        for photo in (1, 2):
            self.assertIn(("R17", "1"), pins[photo])
        self.assertIn(("R39", "1"), pins[3])

    def test_front_gal_pin_numbering_and_pin1_overlays_use_correct_dip_side(
        self,
    ) -> None:
        u28_pin1 = {
            row["view_name"]: row
            for row in app.component_photo_pin_position_rows(app.DEFAULT_DB, "U28", "1")
        }
        self.assertAlmostEqual(u28_pin1["front"]["x"], 0.7490474882838949)
        self.assertAlmostEqual(u28_pin1["front"]["y"], 0.19489952140278446)
        self.assertAlmostEqual(u28_pin1["front_exposed"]["x"], 0.7591974135761823)
        self.assertAlmostEqual(u28_pin1["front_exposed"]["y"], 0.1954669677167688)
        self.assertAlmostEqual(u28_pin1["back"]["x"], 0.2417258505824003)
        self.assertAlmostEqual(u28_pin1["back"]["y"], 0.20791308903981176)

        for refdes in ("U28", "U29", "U38"):
            pin1_by_photo = {
                int(row["photo_id"]): row
                for row in app.component_photo_pin_position_rows(
                    app.DEFAULT_DB, refdes, "1"
                )
            }
            overlay_by_photo = {
                int(row["photo_id"]): row
                for row in app.query_rows(
                    app.DEFAULT_DB,
                    """
                    SELECT marker.photo_id, marker.x, marker.y
                    FROM component_photo_pin1_positions AS marker
                    INNER JOIN components AS component
                      ON component.component_id = marker.component_id
                    WHERE component.refdes = ?
                      AND marker.photo_id IN (1, 2)
                    """,
                    [refdes],
                )
            }
            for photo_id in (1, 2):
                self.assertAlmostEqual(
                    overlay_by_photo[photo_id]["x"], pin1_by_photo[photo_id]["x"]
                )
                self.assertAlmostEqual(
                    overlay_by_photo[photo_id]["y"], pin1_by_photo[photo_id]["y"]
                )


if __name__ == "__main__":
    unittest.main()
