"""Offline checks of the PDF-derived baseline, without a reference STEP."""

import unittest
from unittest.mock import patch

import cadquery as cq

from drawing_to_cadquery.models.zaber_controllers import SPECS, build


class ControllerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.models = {product: build(product) for product in SPECS}

    def test_supported_products(self):
        self.assertEqual(set(SPECS), {"E-MCC1", "E-MCC2", "E-MCC3"})

    def test_every_dimension_has_provenance(self):
        for product, spec in SPECS.items():
            with self.subTest(product=product):
                self.assertEqual(
                    set(spec["dimensions_mm"]), set(spec["dimension_evidence"])
                )
                self.assertFalse(spec["reference_step_used_for_reconstruction"])
                self.assertFalse(spec["manufacturing_ready"])

    def test_shapes_are_valid_single_solids(self):
        for product, model in self.models.items():
            with self.subTest(product=product):
                self.assertIsInstance(model, cq.Shape)
                self.assertTrue(model.isValid())
                self.assertEqual(len(model.Solids()), 1)
                self.assertGreater(model.Volume(), 0.0)

    def test_annotated_envelope(self):
        for product, model in self.models.items():
            with self.subTest(product=product):
                d = SPECS[product]["dimensions_mm"]
                bounds = model.BoundingBox()
                self.assertAlmostEqual(bounds.xlen, 162.0, places=6)
                self.assertAlmostEqual(bounds.ylen, 112.6, places=6)
                self.assertAlmostEqual(bounds.zlen, d["height"], places=6)
                self.assertAlmostEqual(bounds.xmin, -82.0, places=6)
                self.assertAlmostEqual(bounds.xmax, 80.0, places=6)
                self.assertAlmostEqual(bounds.ymin, -14.6, places=6)
                self.assertAlmostEqual(bounds.ymax, 98.0, places=6)
                self.assertAlmostEqual(bounds.zmin, 0.0, places=6)

    def test_mount_slots_are_open_at_annotated_centers(self):
        for product, model in self.models.items():
            d = SPECS[product]["dimensions_mm"]
            solid = model.Solids()[0]
            for side in (-1, 1):
                for vertical in (-1, 1):
                    with self.subTest(product=product, side=side, vertical=vertical):
                        z = (
                            d["height"] / 2.0
                            + vertical * d["mount_slot_vertical_spacing"] / 2.0
                        )
                        self.assertFalse(solid.isInside(cq.Vector(side * 75, 96.4, z)))
                        self.assertFalse(solid.isInside(cq.Vector(side * 79, 96.4, z)))
                        self.assertTrue(solid.isInside(cq.Vector(side * 70, 96.4, z)))

    def test_underdetermined_features_are_marked(self):
        for spec in SPECS.values():
            for key in ("mount_slot_radius", "dsub_projection", "power_width"):
                evidence = spec["dimension_evidence"][key]
                self.assertEqual(evidence["kind"], "scaled_projection_estimate")
                self.assertFalse(evidence["manufacturing_dimension_verified"])
            self.assertEqual(
                spec["dimension_evidence"]["outline_recess_depth"]["kind"],
                "visualization_assumption",
            )

    def test_unsupported_variant_is_not_silently_substituted(self):
        with self.assertRaises(ValueError):
            build("E-MCC1-T8")

    def test_build_has_no_file_network_or_step_dependency(self):
        blocked = AssertionError("Drawing-only build attempted external input")
        with patch("builtins.open", side_effect=blocked), patch(
            "socket.socket", side_effect=blocked
        ), patch("cadquery.importers.importStep", side_effect=blocked):
            for product in SPECS:
                with self.subTest(product=product):
                    self.assertTrue(build(product).isValid())


if __name__ == "__main__":
    unittest.main()
