"""Drawing-only hub checks; no reference STEP files are opened."""

from __future__ import annotations

import math
import unittest
from unittest.mock import patch

import cadquery as cq

from drawing_to_cadquery.models import pololu


class PololuDrawingTests(unittest.TestCase):
    def test_all_hubs_have_valid_single_solids_and_pdf_envelopes(self) -> None:
        expected = {"1994": (25.4, 25.4, 9.2), "1996": (17.5, 17.5, 5.0),
                    "1999": (25.4, 25.4, 9.2), "2693": (25.4, 25.4, 9.2)}
        for product_id, envelope in expected.items():
            with self.subTest(product_id=product_id):
                shape = pololu.build(product_id)
                self.assertIsInstance(shape, cq.Shape)
                self.assertTrue(shape.isValid())
                self.assertEqual(len(shape.Solids()), 1)
                self.assertGreater(shape.Volume(), 0)
                bbox = shape.BoundingBox()
                for actual, value in zip((bbox.xlen, bbox.ylen, bbox.zlen), envelope):
                    self.assertAlmostEqual(actual, value, places=6)
                self.assertAlmostEqual(bbox.zmin, 0.0, places=6)

    def test_every_model_dimension_has_pdf_page_evidence(self) -> None:
        for product_id, spec in pololu.SPECS.items():
            with self.subTest(product_id=product_id):
                self.assertTrue(spec["assumptions"])
                self.assertTrue(spec["omitted_features"])
                self.assertIn("Single aluminum hub", spec["reconstruction_scope"])
                for dimension in spec["dimensions_mm"]:
                    evidence = spec["dimension_evidence"][dimension]
                    self.assertEqual(evidence["page"], 1)
                    self.assertTrue(evidence["pdf"].endswith(".pdf"))
                    self.assertTrue(evidence["annotation"])

    def test_each_hub_shaft_bore_is_open_and_matches_model_choice(self) -> None:
        for product_id, spec in pololu.SPECS.items():
            with self.subTest(product_id=product_id):
                shape = pololu.build(product_id)
                dims = spec["dimensions_mm"]
                bore_radius = dims["bore_diameter_model"] / 2
                height = dims["flange_thickness"] + dims.get("boss_height", 0)
                void_probe = cq.Solid.makeCylinder(bore_radius - 0.01, height)
                self.assertLess(shape.intersect(void_probe).Volume(), 1e-8)

    def test_axial_tap_drill_bores_are_at_the_documented_pattern(self) -> None:
        for product_id, spec in pololu.SPECS.items():
            with self.subTest(product_id=product_id):
                shape = pololu.build(product_id)
                dims = spec["dimensions_mm"]
                for index in range(spec["mounting_hole_count"]):
                    angle = math.radians(spec["mounting_hole_phase_deg"] + index * 360 / spec["mounting_hole_count"])
                    point = cq.Vector(dims["mounting_pitch_radius"] * math.cos(angle),
                                      dims["mounting_pitch_radius"] * math.sin(angle), 0)
                    probe = cq.Solid.makeCylinder(dims["mount_tap_drill_diameter_assumed"] / 2 - 0.01,
                                                 dims["flange_thickness"], point)
                    self.assertLess(shape.intersect(probe).Volume(), 1e-8)

    def test_1994_and_1999_pitch_dimensions_are_not_incorrectly_normalized(self) -> None:
        self.assertEqual(pololu.SPECS["1994"]["dimensions_mm"]["mounting_pitch_radius"], 9.525)
        self.assertEqual(pololu.SPECS["1999"]["dimensions_mm"]["mounting_pitch_radius"], 9.5)
        self.assertIn("R9.5", pololu.SPECS["1999"]["dimension_evidence"]["mounting_pitch_radius"]["annotation"])

    def test_2693_bore_choice_is_inside_the_dimensioned_positive_tolerance(self) -> None:
        dims = pololu.SPECS["2693"]["dimensions_mm"]
        self.assertAlmostEqual(dims["bore_diameter_model"], 8.03)
        self.assertGreaterEqual(dims["bore_diameter_model"], dims["bore_diameter_nominal"] + dims["bore_lower_allowance"])
        self.assertLessEqual(dims["bore_diameter_model"], dims["bore_diameter_nominal"] + dims["bore_upper_allowance"])

    def test_build_uses_only_specifications_and_not_external_files(self) -> None:
        with patch("builtins.open", side_effect=AssertionError("Builders must not read reference files")):
            shape = pololu.build(1996)
        self.assertTrue(shape.isValid())
        original = pololu.SPECS["1996"]["dimensions_mm"]["flange_diameter"]
        try:
            pololu.SPECS["1996"]["dimensions_mm"]["flange_diameter"] = 18.0
            self.assertAlmostEqual(pololu.build("1996").BoundingBox().xlen, 18.0, places=6)
        finally:
            pololu.SPECS["1996"]["dimensions_mm"]["flange_diameter"] = original

    def test_unsupported_product_is_rejected(self) -> None:
        with self.assertRaises(KeyError):
            pololu.build("not-a-product")


if __name__ == "__main__":
    unittest.main()
