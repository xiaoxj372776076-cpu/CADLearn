"""Circular pose tests use synthetic in-memory geometry, never reference STEP."""

from __future__ import annotations

import math
import unittest
from unittest.mock import patch

import cadquery as cq
import numpy as np
from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
from OCP.gp import gp_Trsf
from scipy.spatial import cKDTree

from drawing_to_cadquery.circular_pose import register_circular_part


def rotation_about(axis, degrees):
    direction = np.asarray(axis, dtype=float)
    direction /= np.linalg.norm(direction)
    x, y, z = direction
    cross = np.array([[0, -z, y], [z, 0, -x], [-y, x, 0]], dtype=float)
    angle = math.radians(degrees)
    return (
        np.eye(3) * math.cos(angle)
        + np.outer(direction, direction) * (1 - math.cos(angle))
        + cross * math.sin(angle)
    )


def native_transform(shape, rotation, translation):
    transform = gp_Trsf()
    values = np.column_stack((rotation, np.asarray(translation, dtype=float)))
    transform.SetValues(*values.flat)
    return cq.Shape.cast(BRepBuilderAPI_Transform(shape.wrapped, transform, True).Shape())


def make_hub(angles, radii=None, outer_radius=20, thickness=5, pitch_radius=13, boss_height=9):
    radii = [2] * len(angles) if radii is None else radii
    shape = cq.Solid.makeCylinder(outer_radius, thickness)
    if boss_height:
        shape = shape.fuse(cq.Solid.makeCylinder(6, boss_height, cq.Vector(0, 0, thickness)))
    centres = []
    for angle, radius in zip(angles, radii):
        x, y = pitch_radius * np.cos(math.radians(angle)), pitch_radius * np.sin(math.radians(angle))
        cutter = cq.Solid.makeCylinder(radius, thickness + 1, cq.Vector(x, y, -0.5))
        shape = shape.cut(cutter)
        centres.append([x, y, thickness / 2])
    return shape.clean(), np.asarray(centres, dtype=float)


class CircularPoseTests(unittest.TestCase):
    def test_edge_only_circular_anchors_use_analytic_fallback(self):
        edges = [cq.Edge.makeCircle(20)]
        edges.extend(cq.Edge.makeCircle(2, cq.Vector(x, y, 0)) for x, y in ((8, 0), (0, 8), (-8, 0), (0, -8)))
        shape = cq.Compound.makeCompound(edges)
        self.assertTrue(shape.isValid())
        self.assertFalse(shape.Faces())
        result = register_circular_part(shape, shape)
        self.assertIsNotNone(result)
        self.assertEqual(result["source_samples"], 0)
        self.assertFalse(result["sampled_surface_score_approximate"])
        self.assertIn("ValueError", result["surface_sampling_error"])

    @classmethod
    def setUpClass(cls):
        cls.four, cls.four_centres = make_hub([0, 90, 180, 270])
        cls.six, cls.six_centres = make_hub([11 + 60 * index for index in range(6)])
        cls.asymmetric, cls.asymmetric_centres = make_hub([0, 73, 184, 267], [1.2, 1.7, 2.3, 1.5])

    def assert_proper_pose(self, result):
        self.assertIsNotNone(result)
        rotation = np.asarray(result["rotation"])
        np.testing.assert_allclose(rotation.T @ rotation, np.eye(3), atol=1e-10, rtol=0)
        self.assertAlmostEqual(np.linalg.det(rotation), 1, places=10)
        self.assertAlmostEqual(result["determinant"], 1, places=10)
        self.assertEqual(result["scale"], 1.0)
        self.assertFalse(result["reflection_allowed"])
        self.assertLess(result["axis_alignment_residual"], 1e-10)
        return rotation, np.asarray(result["translation_mm"])

    def assert_equivalent_centres(self, centres, result, expected_rotation, expected_translation):
        rotation, translation = self.assert_proper_pose(result)
        transformed = centres @ rotation.T + translation
        expected = centres @ expected_rotation.T + expected_translation
        self.assertLess(float(cKDTree(expected).query(transformed)[0].max()), 1e-8)
        self.assertLess(float(cKDTree(transformed).query(expected)[0].max()), 1e-8)

    def test_four_holes_recover_arbitrary_axis_without_tilt(self):
        expected_rotation = rotation_about((1, 2, 3), 123)
        expected_translation = np.array([23, -17, 8])
        target = native_transform(self.four, expected_rotation, expected_translation)
        result = register_circular_part(self.four, target)
        self.assert_equivalent_centres(self.four_centres, result, expected_rotation, expected_translation)
        rotation, translation = self.assert_proper_pose(result)
        np.testing.assert_allclose(rotation @ [0, 0, 1], expected_rotation @ [0, 0, 1], atol=1e-8)
        np.testing.assert_allclose(translation, expected_translation, atol=1e-8)
        self.assertEqual(result["source_off_axis_centres"], 4)
        self.assertEqual(result["target_off_axis_centres"], 4)
        self.assertLess(result["off_axis_anchor_squared_score_mm2"], 1e-15)

    def test_six_holes_accept_equivalent_symmetric_phase(self):
        expected_rotation = rotation_about((2, -3, 1), 71) @ rotation_about((0, 0, 1), 37)
        expected_translation = np.array([-31, 16, 42])
        target = native_transform(self.six, expected_rotation, expected_translation)
        result = register_circular_part(self.six, target)
        self.assert_equivalent_centres(self.six_centres, result, expected_rotation, expected_translation)
        rotation, _ = self.assert_proper_pose(result)
        np.testing.assert_allclose(rotation @ [0, 0, 1], expected_rotation @ [0, 0, 1], atol=1e-8)
        self.assertEqual(result["source_off_axis_centres"], 6)
        self.assertGreaterEqual(result["symmetry_or_near_anchor_candidates"], 6)

    def test_one_sided_boss_selects_correct_axial_direction(self):
        expected_rotation = rotation_about((1, 0, 0), 180) @ rotation_about((0, 0, 1), 27)
        expected_translation = np.array([8, -4, 19])
        target = native_transform(self.four, expected_rotation, expected_translation)
        result = register_circular_part(self.four, target)
        self.assert_equivalent_centres(self.four_centres, result, expected_rotation, expected_translation)
        rotation, _ = self.assert_proper_pose(result)
        np.testing.assert_allclose(rotation @ [0, 0, 1], [0, 0, -1], atol=1e-8)
        self.assertEqual(result["axis_sign"], -1)

    def test_asymmetric_holes_recover_unique_phase(self):
        expected_rotation = rotation_about((-2, 5, 1), 137) @ rotation_about((0, 0, 1), 23)
        expected_translation = np.array([4.5, -21, 17.2])
        target = native_transform(self.asymmetric, expected_rotation, expected_translation)
        result = register_circular_part(self.asymmetric, target)
        rotation, translation = self.assert_proper_pose(result)
        np.testing.assert_allclose(rotation, expected_rotation, atol=1e-8)
        np.testing.assert_allclose(translation, expected_translation, atol=1e-8)
        self.assertLess(result["circle_anchor_squared_score_mm2"], 1e-15)

    def test_dimension_mismatch_is_not_fitted_by_scale_or_tilt(self):
        different, _ = make_hub([0, 90, 180, 270], outer_radius=22, thickness=7, pitch_radius=14)
        expected_rotation = rotation_about((2, 1, -1), 59)
        target = native_transform(different, expected_rotation, np.array([20, -4, 9]))
        source_volume = self.four.Volume()
        result = register_circular_part(self.four, target)
        rotation, translation = self.assert_proper_pose(result)
        np.testing.assert_allclose(rotation @ [0, 0, 1], expected_rotation @ [0, 0, 1], atol=1e-8)
        self.assertEqual(result["source_outer_radius_mm"], 20)
        self.assertAlmostEqual(result["target_outer_radius_mm"], 22)
        self.assertGreater(result["off_axis_anchor_squared_score_mm2"], 0.9)
        self.assertGreater(result["circle_anchor_squared_score_mm2"], 0.5)
        aligned = native_transform(self.four, rotation, translation)
        self.assertAlmostEqual(aligned.Volume(), source_volume, places=7)
        self.assertAlmostEqual(self.four.Volume(), source_volume, places=7)
        self.assertNotAlmostEqual(aligned.Volume(), target.Volume(), places=1)

    def test_surface_score_is_explicitly_approximate_and_deterministic(self):
        target = native_transform(self.asymmetric, rotation_about((1, -1, 4), 69), np.array([2, 3, 4]))
        first = register_circular_part(self.asymmetric, target)
        second = register_circular_part(self.asymmetric, target)
        self.assertEqual(first, second)
        self.assertTrue(first["sampled_surface_score_approximate"])
        self.assertEqual(first["source_samples"], 2048)
        self.assertEqual(first["target_samples"], 2048)
        self.assertIsNotNone(first["sampled_surface_squared_score_mm2"])
        self.assertIsNone(first["surface_sampling_error"])
        self.assertIn("not exact surface distances", first["sampled_surface_score_scope"])

    def test_sampling_failure_falls_back_to_analytic_anchors(self):
        expected_rotation = rotation_about((1, -2, 4), 113)
        expected_translation = np.array([9, -5, 2])
        target = native_transform(self.asymmetric, expected_rotation, expected_translation)
        with patch("drawing_to_cadquery.circular_pose._sample_surface", side_effect=RuntimeError("mesh unavailable")):
            result = register_circular_part(self.asymmetric, target)
        rotation, translation = self.assert_proper_pose(result)
        np.testing.assert_allclose(rotation, expected_rotation, atol=1e-8)
        np.testing.assert_allclose(translation, expected_translation, atol=1e-8)
        self.assertFalse(result["sampled_surface_score_approximate"])
        self.assertEqual(result["source_samples"], 0)
        self.assertEqual(result["target_samples"], 0)
        self.assertIsNone(result["sampled_surface_squared_score_mm2"])
        self.assertEqual(result["surface_sampling_error"], "RuntimeError: mesh unavailable")

    def test_fewer_than_three_off_axis_centres_are_rejected(self):
        for angles in ([], [0], [0, 180]):
            shape, _ = make_hub(angles)
            with self.subTest(angles=angles), patch("drawing_to_cadquery.circular_pose._sample_surface") as sampler:
                self.assertIsNone(register_circular_part(shape, self.four))
                self.assertIsNone(register_circular_part(self.four, shape))
                sampler.assert_not_called()

    def test_rectangular_part_and_invalid_input_are_rejected(self):
        box = cq.Solid.makeBox(40, 40, 5)
        for shape in (box, None, "a.step"):
            with self.subTest(shape=type(shape).__name__):
                self.assertIsNone(register_circular_part(shape, self.four))
                self.assertIsNone(register_circular_part(self.four, shape))

    def test_multiple_equally_large_noncoaxial_discs_are_rejected(self):
        compound = cq.Compound.makeCompound([
            self.four.translate((-35, 0, 0)), self.four.translate((35, 0, 0)),
        ])
        self.assertTrue(compound.isValid())
        self.assertIsNone(register_circular_part(compound, compound))

    def test_round_bosses_are_geometric_phase_anchors_not_semantic_holes(self):
        shape = cq.Solid.makeCylinder(20, 5)
        for x, y in ((13, 0), (0, 13), (-13, 0), (0, -13)):
            shape = shape.fuse(cq.Solid.makeCylinder(2, 3, cq.Vector(x, y, 5)))
        target = native_transform(shape, rotation_about((2, 3, -1), 74), np.array([11, 6, 9]))
        result = register_circular_part(shape, target)
        self.assert_proper_pose(result)
        self.assertEqual(result["source_off_axis_centres"], 4)
        self.assertIn("not inferred semantic", result["anchor_scope"])

    def test_registration_does_not_read_files_or_import_step(self):
        target = native_transform(self.asymmetric, rotation_about((1, 3, 2), 41), np.array([7, -2, 5]))
        forbidden = AssertionError("registration cannot read files or access the network")
        with (
            patch("builtins.open", side_effect=forbidden),
            patch("io.open", side_effect=forbidden),
            patch("socket.socket", side_effect=forbidden),
            patch("cadquery.importers.importStep", side_effect=forbidden),
        ):
            result = register_circular_part(self.asymmetric, target)
        self.assert_proper_pose(result)


if __name__ == "__main__":
    unittest.main()
