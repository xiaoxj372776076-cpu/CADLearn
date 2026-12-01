"""Drawing-interface checks without reading or comparing any reference STEP."""

from __future__ import annotations

import unittest
from unittest.mock import patch

import cadquery as cq

from drawing_to_cadquery.models.zaber_motion import SPECS, build


class ZaberMotionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.models = {product: build(product) for product in SPECS}

    def inside(self, product: str, point: tuple) -> bool:
        return self.models[product].isInside(cq.Vector(*point), 1e-6)

    def test_valid_nonempty_shapes(self) -> None:
        for product, shape in self.models.items():
            with self.subTest(product=product):
                self.assertTrue(shape.isValid())
                self.assertEqual(len(shape.Solids()), 1)
                self.assertGreater(shape.Volume(), 0)

    def test_dimensioned_envelopes(self) -> None:
        expected = {
            "HL04": (146.9, 68.9, 53.0),
            "X-NMS17": (127.5, 42.0, 69.5),
            "X-ADR130B100B-SAE53D12": (381.9, 280.5, 37.6),
            "X-ADR250B100B-SAE53D12": (501.9, 280.5, 37.6),
        }
        for product, dimensions in expected.items():
            box = self.models[product].BoundingBox()
            for axis, actual, target in zip("xyz", (box.xlen, box.ylen, box.zlen), dimensions):
                with self.subTest(product=product, axis=axis):
                    self.assertAlmostEqual(actual, target, places=6)

    def test_complete_parameter_evidence_and_scope(self) -> None:
        for product, spec in SPECS.items():
            with self.subTest(product=product):
                self.assertEqual(set(spec["dimensions_mm"]), set(spec["dimension_evidence"]))
                self.assertTrue(spec["reconstruction_scope"])
                self.assertTrue(spec["assumptions"])
                self.assertTrue(spec["omitted_features"])
                self.assertTrue(spec["coordinate_system"])
                for key, evidence in spec["dimension_evidence"].items():
                    self.assertIn(evidence["page"], (1, 2))
                    self.assertTrue(evidence["annotation"])
                    if key.endswith("_assumed"):
                        self.assertEqual(evidence["status"], "assumed_from_view")

    def test_hl04_window_axis_and_nominal_diameter(self) -> None:
        d = SPECS["HL04"]["dimensions_mm"]
        center = (d["window_center_x"], d["window_front_y"] + 1, d["window_center_z"])
        outside = (center[0], center[1], center[2] + d["window_diameter"] / 2 + 0.5)
        self.assertTrue(self.inside("HL04", center))
        self.assertFalse(self.inside("HL04", outside))

    def test_hl04_four_clearance_slots(self) -> None:
        d = SPECS["HL04"]["dimensions_mm"]
        positions = [
            (d["slot_front_x_assumed"], d["slot_front_y_assumed"]),
            (d["slot_front_x_assumed"], d["slot_back_y_assumed"]),
            (d["slot_middle_x_assumed"], d["slot_front_y_assumed"]),
            (d["slot_rear_x_assumed"], d["slot_rear_y_assumed"]),
        ]
        for x, y in positions:
            self.assertFalse(self.inside("HL04", (x, y, d["plate_thickness_assumed"] / 2)))

    def test_nms17_front_four_blind_bores(self) -> None:
        d = SPECS["X-NMS17"]["dimensions_mm"]
        pitch = d["mount_hole_pitch"] / 2
        center_z = d["motor_square_side"] / 2
        for y in (-pitch, pitch):
            for offset in (-pitch, pitch):
                self.assertFalse(self.inside("X-NMS17", (1, y, center_z + offset)))
                self.assertTrue(self.inside("X-NMS17", (d["mount_hole_depth"] + 1, y, center_z + offset)))

    def test_nms17_d_shaft_flat(self) -> None:
        d = SPECS["X-NMS17"]["dimensions_mm"]
        center_z = d["motor_square_side"] / 2
        flat_z = center_z - d["shaft_diameter"] / 2 + d["shaft_flat_thickness"]
        self.assertTrue(self.inside("X-NMS17", (-10, 0, center_z)))
        self.assertFalse(self.inside("X-NMS17", (-10, 0, flat_z + 0.2)))

    def test_stage_top_nominal_grid_bores(self) -> None:
        for product, spec in SPECS.items():
            if not product.startswith("X-ADR"):
                continue
            d, columns = spec["dimensions_mm"], spec["top_hole_columns"]
            for column in range(columns):
                x = (column - (columns - 1) / 2) * d["top_hole_pitch_x"]
                for row in (-1, 1):
                    y = row * d["top_hole_pitch_y"] / 2
                    self.assertFalse(self.inside(product, (x, y, d["top_surface_height"] - 1)))
            self.assertTrue(self.inside(product, (5, d["top_hole_pitch_y"] / 2, d["top_surface_height"] - 1)))

    def test_stage_insert_mounting_bores(self) -> None:
        for product, spec in SPECS.items():
            if not product.startswith("X-ADR"):
                continue
            d = spec["dimensions_mm"]
            for sx in (-1, 1):
                for sy in (-1, 1):
                    point = (
                        sx * d["insert_hole_pitch_x"] / 2,
                        sy * d["insert_hole_pitch_y"] / 2,
                        d["insert_mounting_height"] - 1,
                    )
                    self.assertFalse(self.inside(product, point))

    def test_builder_does_not_open_files(self) -> None:
        with patch("builtins.open", side_effect=AssertionError("Builders must not read model files")):
            self.assertTrue(build("HL04").isValid())

    def test_unsupported_product(self) -> None:
        with self.assertRaises(ValueError):
            build("unknown-product")


if __name__ == "__main__":
    unittest.main()
