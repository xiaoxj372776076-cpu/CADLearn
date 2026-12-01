"""Synthetic comparisons do not use any downloaded manufacturer geometry."""

from __future__ import annotations

import unittest
from unittest.mock import patch

import cadquery as cq
import numpy as np

from drawing_to_cadquery.geometry import (
    axis_rotations, bounds, exact_single_solid_iou, occupancy_union, register_rigid,
    rigid_fit, sample_mesh, sampled_union_iou, surface_mesh, transform_shape, voxel_union_iou,
)
from drawing_to_cadquery.run_validation import BUILDERS, slug, verify_builder_source


class GeometryTests(unittest.TestCase):
    def test_cube_group_contains_only_24_proper_rotations(self):
        rotations = axis_rotations()
        self.assertEqual(len(rotations), 24)
        self.assertEqual(len({tuple(rotation.flat) for rotation in rotations}), 24)
        for rotation in rotations:
            np.testing.assert_allclose(rotation.T @ rotation, np.eye(3))
            self.assertAlmostEqual(np.linalg.det(rotation), 1)

    def test_rigid_fit_recovers_rotation_translation_without_scale(self):
        source = np.random.default_rng(1).normal(size=(200, 3))
        expected_rotation = axis_rotations()[7]
        expected_translation = np.array([10, -20, 30])
        target = source @ expected_rotation.T + expected_translation
        rotation, translation = rigid_fit(source, target)
        np.testing.assert_allclose(rotation, expected_rotation, atol=1e-10)
        np.testing.assert_allclose(translation, expected_translation, atol=1e-10)
        self.assertAlmostEqual(np.linalg.det(rotation), 1)

    def test_rigid_fit_does_not_accept_a_reflection_as_a_rotation(self):
        source = np.random.default_rng(2).normal(size=(200, 3))
        target = source * np.array([-1, 1, 1])
        rotation, _ = rigid_fit(source, target)
        self.assertAlmostEqual(np.linalg.det(rotation), 1)

    def test_pose_registration_recovers_rotated_translated_asymmetric_points(self):
        points = np.random.default_rng(3).normal(size=(600, 3)) * np.array([2, 4, 9])
        rotation = axis_rotations()[13]
        target = points @ rotation.T + np.array([8, -3, 14])
        result = register_rigid(points, target)
        np.testing.assert_allclose(points @ np.asarray(result["rotation"]).T + result["translation_mm"], target, atol=1e-7)
        self.assertEqual(result["scale"], 1)

    def test_transform_rejects_scale_and_reflection(self):
        shape = cq.Solid.makeBox(2, 3, 4)
        with self.assertRaises(ValueError):
            transform_shape(shape, {"rotation": np.eye(3).tolist(), "translation_mm": [0, 0, 0], "scale": 2})
        with self.assertRaises(ValueError):
            transform_shape(shape, {"rotation": np.diag([-1, 1, 1]).tolist(), "translation_mm": [0, 0, 0]})

    def test_arbitrary_rigid_rotation_is_a_native_transform(self):
        angle = np.deg2rad(23)
        rotation = np.array([[np.cos(angle), -np.sin(angle), 0], [np.sin(angle), np.cos(angle), 0], [0, 0, 1]])
        box = cq.Solid.makeBox(2, 3, 4)
        result = transform_shape(box, {"rotation": rotation.tolist(), "translation_mm": [10, 20, 30], "scale": 1})
        self.assertTrue(result.isValid())
        self.assertAlmostEqual(result.Volume(), box.Volume(), places=9)
        expected_center = rotation @ np.array([1, 1.5, 2]) + np.array([10, 20, 30])
        np.testing.assert_allclose(result.Center().toTuple(), expected_center, atol=1e-8)

    def test_dimension_bounds_are_not_inflated_by_tessellation_cache(self):
        shape = cq.Solid.makeCylinder(8.75, 5)
        before = bounds(shape)
        shape.tessellate(0.1)
        np.testing.assert_allclose(bounds(shape)["size"], before["size"], atol=1e-8)
        np.testing.assert_allclose(bounds(shape)["size"], [17.5, 17.5, 5], atol=1e-6)

    def test_exact_identical_box_iou(self):
        shape = cq.Solid.makeBox(2, 3, 4)
        result = exact_single_solid_iou(shape, shape)
        self.assertAlmostEqual(result["iou"], 1)
        self.assertAlmostEqual(result["intersection_mm3"], 24)
        self.assertFalse(result["approximate"])

    def test_exact_disjoint_and_half_overlap_iou(self):
        shape = cq.Solid.makeBox(2, 3, 4)
        self.assertAlmostEqual(exact_single_solid_iou(shape, shape.translate((5, 0, 0)))["iou"], 0)
        self.assertAlmostEqual(exact_single_solid_iou(shape, shape.translate((1, 0, 0)))["iou"], 1 / 3)

    def test_exact_metric_rejects_compound_solid_sums(self):
        box = cq.Solid.makeBox(2, 3, 4)
        compound = cq.Compound.makeCompound([box, box.translate((1, 0, 0))])
        with self.assertRaises(ValueError):
            exact_single_solid_iou(compound, box)

    def test_false_empty_boolean_common_is_not_reported_as_zero_iou(self):
        class EmptyCommon:
            def SetArguments(self, *args): pass
            def SetTools(self, *args): pass
            def SetNonDestructive(self, *args): pass
            def SetFuzzyValue(self, *args): pass
            def Build(self): pass
            def IsDone(self): return True
            def Shape(self): return cq.Compound.makeCompound([]).wrapped

        box = cq.Solid.makeBox(2, 3, 4)
        with patch("OCP.BRepAlgoAPI.BRepAlgoAPI_Common", EmptyCommon):
            with self.assertRaisesRegex(RuntimeError, "contradicts"):
                exact_single_solid_iou(box, box)
            self.assertEqual(exact_single_solid_iou(box, box.translate((5, 0, 0)))["iou"], 0)

    def test_sampling_fallback_reports_conditional_sampling_uncertainty(self):
        box = cq.Solid.makeBox(2, 3, 4)
        result = sampled_union_iou(box, box, 512)
        self.assertEqual(result["iou"], 1)
        self.assertTrue(result["approximate"])
        self.assertLessEqual(result["iou_wilson_95_interval"][0], 1)
        self.assertGreaterEqual(result["iou_wilson_95_interval"][1], 1 - 1e-15)
        self.assertEqual(result["sampled_points"], 512)

    def test_occupancy_uses_component_union_not_double_counting(self):
        box = cq.Solid.makeBox(2, 3, 4)
        compound = cq.Compound.makeCompound([box, box.translate((1, 0, 0)), box])
        points = np.array([[0.5, 1, 1], [1.5, 1, 1], [2.5, 1, 1], [3.5, 1, 1]])
        np.testing.assert_array_equal(occupancy_union(compound, points), [True, True, True, False])
        union = cq.Solid.makeBox(3, 3, 4)
        self.assertAlmostEqual(voxel_union_iou(compound, union, 16)["iou"], 1)

    def test_voxel_method_reports_resolution_and_approximation(self):
        box = cq.Solid.makeBox(2, 3, 4)
        result = voxel_union_iou(box, box, 12)
        self.assertAlmostEqual(result["iou"], 1)
        self.assertTrue(result["approximate"])
        self.assertAlmostEqual(result["pitch_mm"], 4 / 12)
        with self.assertRaises(ValueError):
            voxel_union_iou(box, box, 1)

    def test_surface_sampling_is_deterministic(self):
        mesh = surface_mesh(cq.Solid.makeBox(2, 3, 4), 0.1)
        first = sample_mesh(*mesh, 100, 42)
        np.testing.assert_array_equal(first, sample_mesh(*mesh, 100, 42))
        self.assertEqual(first.shape, (100, 3))

    def test_builder_api_rejects_reference_and_file_imports(self):
        verify_builder_source("import math\nimport cadquery as cq\nSPECS = {}\n")
        for source in ("import pathlib", "import os", "import cadquery as cq\nx = cq.importers.importStep('x.step')", "x = open('x')"):
            with self.subTest(source=source), self.assertRaises(ValueError):
                verify_builder_source(source)

    def test_fixed_eleven_ids_and_safe_filenames(self):
        self.assertEqual(len(BUILDERS), 11)
        self.assertEqual(sum(pair.startswith("pololu:") for pair in BUILDERS), 4)
        self.assertEqual(slug("zaber:X-ADR130B100B-SAE53D12"), "zaber_x_adr130b100b_sae53d12")


if __name__ == "__main__":
    unittest.main()
