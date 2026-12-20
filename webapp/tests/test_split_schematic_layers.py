"""Branch coverage for the schematic layer splitter's geometry/classify helpers.

The splitter is exercised end-to-end by the coverage harness, but its SVG
geometry and colour-classification helpers have branches the real schematic does
not all reach. They operate on lxml elements, so synthetic SVG fragments cover
every arm here.
"""

from __future__ import annotations

import unittest

from lxml import etree as ET

from tools import split_schematic_layers as sp


def _el(svg: str) -> ET._Element:
    return ET.fromstring(svg.encode("utf-8"))


class PrimitiveHelpersTest(unittest.TestCase):
    def test_local_name_and_norm(self) -> None:
        self.assertEqual(sp.local_name(_el("<rect/>")), "rect")
        self.assertEqual(sp.norm("  Red Color "), "redcolor")
        self.assertEqual(sp.norm(None), "")

    def test_parse_view_box_viewbox_and_fallback(self) -> None:
        self.assertEqual(sp.parse_view_box(_el('<svg viewBox="0 0 10 20"/>')), (0.0, 0.0, 10.0, 20.0))
        self.assertEqual(sp.parse_view_box(_el('<svg width="5" height="7"/>')), (0.0, 0.0, 5.0, 7.0))

    def test_matrix_and_point(self) -> None:
        identity = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
        self.assertEqual(sp.matrix_multiply(identity, identity), identity)
        self.assertEqual(sp.transform_point((2.0, 3.0), (1, 0, 0, 1, 5, 6)), (7.0, 9.0))

    def test_parse_transform_variants(self) -> None:
        self.assertEqual(
            sp.parse_transform("matrix(1,0,0,1,2,3)"), (1.0, 0.0, 0.0, 1.0, 2.0, 3.0)
        )
        self.assertEqual(sp.parse_transform(None), (1.0, 0.0, 0.0, 1.0, 0.0, 0.0))
        # Wrong number of matrix components falls back to identity.
        self.assertEqual(
            sp.parse_transform("matrix(1,0,0)"), (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
        )

    def test_union_bbox(self) -> None:
        self.assertEqual(sp.union_bbox(None, (1, 2, 3, 4)), (1, 2, 3, 4))
        self.assertEqual(sp.union_bbox((1, 2, 3, 4), None), (1, 2, 3, 4))
        self.assertEqual(
            sp.union_bbox((0, 0, 2, 2), (1, 1, 5, 5)), (0, 0, 5, 5)
        )


class ElementBboxTest(unittest.TestCase):
    def test_path_bbox(self) -> None:
        bbox = sp.element_bbox(_el('<path d="M0 0 L10 20"/>'))
        self.assertEqual(bbox, (0.0, 0.0, 10.0, 20.0))

    def test_rect_bbox_and_invalid(self) -> None:
        self.assertEqual(
            sp.element_bbox(_el('<rect x="1" y="2" width="3" height="4"/>')), (1.0, 2.0, 4.0, 6.0)
        )
        # Non-numeric dimensions yield no bbox.
        self.assertIsNone(sp.element_bbox(_el('<rect x="0" y="0" width="bad" height="4"/>')))

    def test_use_bbox_resolves_defs(self) -> None:
        target = _el('<rect x="0" y="0" width="2" height="2"/>')
        sp.DEFS_BY_ID["sym"] = target
        try:
            bbox = sp.element_bbox(_el('<use href="#sym" x="5" y="5"/>'))
        finally:
            sp.DEFS_BY_ID.pop("sym", None)
        self.assertEqual(bbox, (5.0, 5.0, 7.0, 7.0))

    def test_group_unions_children(self) -> None:
        group = _el('<g><rect x="0" y="0" width="2" height="2"/><path d="M5 5 L9 9"/></g>')
        self.assertEqual(sp.element_bbox(group), (0.0, 0.0, 9.0, 9.0))


class ColorAndClassifyTest(unittest.TestCase):
    VIEW = (0.0, 0.0, 1000.0, 1000.0)

    def test_element_colors_and_has_tag(self) -> None:
        el = _el('<g stroke="red"><text fill="gray">x</text></g>')
        self.assertIn("red", sp.element_colors(el))
        self.assertIn("gray", sp.element_colors(el))
        self.assertTrue(sp.has_tag(el, "text"))
        self.assertFalse(sp.has_tag(el, "circle"))

    def test_classify_known_layer_ids(self) -> None:
        self.assertEqual(
            sp.classify_element(_el('<g id="twgs-extracted-text-layer"/>'), self.VIEW), "text"
        )
        self.assertEqual(
            sp.classify_element(_el('<g id="twgs-current-component-box-layer"/>'), self.VIEW),
            "components",
        )

    def test_classify_text_use_and_colors(self) -> None:
        # Text inside the content box is "text".
        inside = _el('<text x="500" y="500">hi</text>')
        self.assertEqual(sp.classify_element(inside, self.VIEW), "text")
        # Connection colour wins.
        conn = _el('<path stroke="green" d="M500 500 L510 510"/>')
        self.assertEqual(sp.classify_element(conn, self.VIEW), "connections")
        # Gray geometry => text.
        gray = _el('<path stroke="gray" d="M500 500 L510 510"/>')
        self.assertEqual(sp.classify_element(gray, self.VIEW), "text")
        # Uncoloured geometry => frame fallback.
        plain = _el('<path d="M500 500 L510 510"/>')
        self.assertEqual(sp.classify_element(plain, self.VIEW), "frame")

    def test_frame_geometry_and_outside_content_box(self) -> None:
        # A long thin red line near the top is frame geometry.
        long_red = _el('<path stroke="red" d="M0 5 L900 6"/>')
        self.assertTrue(sp.is_frame_geometry(long_red, self.VIEW))
        self.assertEqual(sp.classify_element(long_red, self.VIEW), "frame")
        # A small red box in the content centre is a component, not a frame.
        small_red = _el('<rect stroke="red" x="500" y="500" width="10" height="10"/>')
        self.assertFalse(sp.is_frame_geometry(small_red, self.VIEW))
        self.assertEqual(sp.classify_element(small_red, self.VIEW), "components")
        # No red colour => not frame geometry.
        self.assertFalse(sp.is_frame_geometry(_el('<path stroke="blue" d="M0 0 L1 1"/>'), self.VIEW))

    def test_outside_content_box_handles_empty_bbox(self) -> None:
        self.assertFalse(sp.element_is_outside_content_box(_el("<g/>"), self.VIEW))
        self.assertFalse(sp.is_frame_geometry(_el("<g/>"), self.VIEW))


if __name__ == "__main__":
    unittest.main()
