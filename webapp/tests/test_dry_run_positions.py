"""Branch coverage for the schematic-position dry-run helper functions.

This tool is otherwise only exercised by the coverage harness script lane; the
pure geometry/label helpers have branches that the real schematic does not all
reach, so they are checked here with synthetic ``TextBox``/``Pin``/``Component``
fixtures.
"""

from __future__ import annotations

import unittest

from tools import dry_run_extract_schematic_positions as dr
from tools.dry_run_extract_schematic_positions import Component, Pin, TextBox


def _box(text: str, left: float, top: float, w: float = 10, h: float = 8) -> TextBox:
    return TextBox(text=text, left=left, top=top, width=w, height=h, font="f")


def _component(category: str, pins, **kw) -> Component:
    return Component(
        component_id=kw.get("component_id", 1),
        refdes=kw.get("refdes", "Q1"),
        category=category,
        family_or_type=kw.get("family_or_type", "2N3904"),
        value_text=kw.get("value_text", ""),
        description=kw.get("description", ""),
        pins=tuple(pins),
    )


class ScopeAndLabelTest(unittest.TestCase):
    def test_expand_ref_scope_ranges_and_literals(self) -> None:
        self.assertEqual(dr.expand_ref_scope("U1-U3"), {"U1", "U2", "U3"})
        self.assertEqual(dr.expand_ref_scope("U3-U1"), {"U1", "U2", "U3"})
        self.assertEqual(dr.expand_ref_scope("R1, C2"), {"R1", "C2"})
        self.assertEqual(dr.expand_ref_scope(""), set())
        # Mismatched prefixes are kept literally, not expanded.
        self.assertEqual(dr.expand_ref_scope("U1-R3"), {"U1-R3"})

    def test_pin_label_helpers(self) -> None:
        self.assertEqual(dr.normalized_pin_label(Pin("1", "/oe")), "OE")
        self.assertTrue(dr.is_power_pin(Pin("8", "vcc")))
        self.assertFalse(dr.is_power_pin(Pin("1", "D0")))
        self.assertEqual(dr.pin_label_tokens(Pin("8", "GND")), ())
        self.assertEqual(dr.pin_label_tokens(Pin("1", "")), ())
        self.assertEqual(dr.pin_label_tokens(Pin("1", "12D0")), ("12D0", "D0"))
        self.assertEqual(dr.pin_label_tokens(Pin("1", "CLK")), ("CLK",))

    def test_identity_and_norm_token(self) -> None:
        self.assertEqual(dr.norm_token("R/W*"), "RW")
        comp = _component("ic", [], refdes="U29", family_or_type="65C816 CPU")
        tokens = dr.component_identity_tokens(comp)
        self.assertIn("U29", tokens)
        self.assertIn("65C816", tokens)
        self.assertIn("CPU", tokens)


class GeometryTest(unittest.TestCase):
    def test_svg_helpers(self) -> None:
        self.assertEqual(dr.svg_point(_box("X", 10, 20), 2.0, 3.0), (30.0, 72.0))
        self.assertEqual(
            dr.svg_bbox({"left": 1, "top": 2, "right": 3, "bottom": 4}, 2.0, 10.0),
            {"x1": 2.0, "y1": 20.0, "x2": 6.0, "y2": 40.0},
        )
        self.assertEqual(dr.svg_escape('<a & "b">'), "&lt;a &amp; &quot;b&quot;&gt;")

    def test_pin_candidate_distance(self) -> None:
        anchor = _box("A", 0, 0)
        pin_box = _box("P", 10, 0)
        self.assertGreater(dr.pin_candidate_distance(anchor, pin_box, 5.0, 5.0), 0)

    def test_infer_passive_orientation(self) -> None:
        anchor = _box("R1", 100, 100)
        horizontal_boxes = [anchor, _box("a", 160, 101), _box("b", 40, 101)]
        self.assertEqual(dr.infer_passive_orientation(anchor, horizontal_boxes), "horizontal")
        vertical_boxes = [anchor, _box("a", 101, 50), _box("b", 101, 150)]
        self.assertEqual(dr.infer_passive_orientation(anchor, vertical_boxes), "vertical")


class PassiveSynthesisTest(unittest.TestCase):
    def test_transistor_offsets(self) -> None:
        comp = _component("transistor", [Pin("1", "E"), Pin("2", "B"), Pin("3", "C")])
        anchor = _box("Q1", 50, 50)
        result = dr.synthesize_passive_pin_candidates(anchor, comp, [anchor], 1.0, 1.0)
        self.assertEqual(len(result), 3)
        self.assertEqual(result[0]["source"], "estimated_passive_symbol")

    def test_vertical_and_horizontal_two_pin(self) -> None:
        comp = _component("resistor", [Pin("1", "A"), Pin("2", "B")], refdes="R1")
        anchor = _box("R1", 100, 100)
        vertical_boxes = [anchor, _box("x", 101, 50), _box("y", 101, 150)]
        vresult = dr.synthesize_passive_pin_candidates(anchor, comp, vertical_boxes, 1.0, 1.0)
        self.assertEqual(vresult[0]["orientation"], "vertical")
        horizontal_boxes = [anchor, _box("x", 40, 101), _box("y", 160, 101)]
        hresult = dr.synthesize_passive_pin_candidates(anchor, comp, horizontal_boxes, 1.0, 1.0)
        self.assertEqual(hresult[0]["orientation"], "horizontal")

    def test_no_pins_returns_empty(self) -> None:
        comp = _component("resistor", [])
        self.assertEqual(
            dr.synthesize_passive_pin_candidates(_box("R1", 0, 0), comp, [], 1.0, 1.0), []
        )

    def test_is_passive_like_and_plausible_occurrence(self) -> None:
        self.assertTrue(dr.is_passive_like(_component("resistor", [])))
        self.assertFalse(dr.is_passive_like(_component("ic", [])))
        # Non-transistor components are always plausible.
        self.assertTrue(
            dr.is_plausible_component_occurrence(_component("ic", []), _box("U1", 0, 0), [])
        )
        # A transistor needs an identity token nearby to be plausible.
        transistor = _component("transistor", [], refdes="Q1", family_or_type="2N3904")
        anchor = _box("Q1", 100, 100)
        self.assertFalse(dr.is_plausible_component_occurrence(transistor, anchor, [anchor]))
        self.assertTrue(
            dr.is_plausible_component_occurrence(
                transistor, anchor, [anchor, _box("2N3904", 110, 110)]
            )
        )


if __name__ == "__main__":
    unittest.main()
