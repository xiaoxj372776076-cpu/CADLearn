"""Real material Boolean and sampled-surface comparison fixtures."""

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import cadquery as cq

from cadlearn.metrics import compare_shapes
from cadlearn.geometry import read_step


class MetricsTests(unittest.TestCase):
    def setUp(self):
        self.box = cq.Workplane("XY").box(10, 10, 10).val()

    def test_identical_box_and_cylinder_have_checked_unit_iou(self):
        cylinder = cq.Workplane("XY").circle(5).extrude(10).val()
        for shape in (self.box, cylinder):
            report = compare_shapes(shape, shape, samples=24)
            self.assertEqual(report["boolean_status"], "ok")
            self.assertAlmostEqual(report["iou"], 1, places=10)
            self.assertAlmostEqual(report["symmetric_difference_volume_mm3"], 0, places=8)
            self.assertEqual(report["classification"], "within_tolerance")
            self.assertFalse(report["surface_sampling"]["is_hausdorff"])
            self.assertLessEqual(report["surface_distance_mm"]["count"], 24)

    def test_known_overlap_has_exact_iou_and_bidirectional_differences(self):
        report = compare_shapes(self.box.translate((5, 0, 0)), self.box, samples=16)
        self.assertEqual(report["status"], "ok")
        self.assertAlmostEqual(report["intersection_volume_mm3"], 500, places=6)
        self.assertAlmostEqual(report["union_volume_mm3"], 1500, places=6)
        self.assertAlmostEqual(report["iou"], 1 / 3, places=8)
        self.assertAlmostEqual(report["reconstructed_minus_reference_mm3"], 500, places=6)
        self.assertAlmostEqual(report["reference_minus_reconstructed_mm3"], 500, places=6)
        self.assertEqual(report["relative_volume_error"], 0)
        self.assertEqual(report["bbox_max_coordinate_error_mm"], 5)
        self.assertEqual(report["classification"], "outside_tolerance")

    def test_overlapping_compound_matches_its_fused_material(self):
        second = self.box.translate((5, 0, 0))
        compound = cq.Compound.makeCompound([self.box, second])
        fused = self.box.fuse(second)
        report = compare_shapes(compound, fused, samples=16)
        self.assertEqual(report["boolean_status"], "ok")
        self.assertEqual(report["reconstructed"]["component_count"], 2)
        self.assertAlmostEqual(report["reconstructed_union_volume_mm3"], 1500, places=6)
        self.assertAlmostEqual(report["iou"], 1, places=9)

    def test_disjoint_and_face_touching_inputs_have_zero_material_intersection(self):
        for shift in (10, 20):
            report = compare_shapes(self.box.translate((shift, 0, 0)), self.box, samples=16)
            self.assertEqual(report["boolean_status"], "ok")
            self.assertEqual(report["iou"], 0)
            self.assertEqual(report["intersection_volume_mm3"], 0)
            self.assertAlmostEqual(report["symmetric_difference_volume_mm3"], 2000, places=6)

    def test_open_shell_uses_surface_only_metrics(self):
        shell = cq.Shell.makeShell(self.box.Faces()[:-1])
        report = compare_shapes(shell, shell, samples=16)
        self.assertEqual(report["status"], "surface_only")
        self.assertEqual(report["boolean_status"], "skipped_no_material")
        self.assertIsNone(report["iou"])
        self.assertIsNone(report["relative_volume_error"])
        self.assertIsNone(report["reference_union_volume_mm3"])
        self.assertAlmostEqual(report["surface_distance_mm"]["max"], 0, places=8)
        self.assertEqual(report["classification"], "within_tolerance")

    def test_point_touching_ball_stem_survives_step_roundtrip_comparison(self):
        ball = cq.Workplane("XY").sphere(14.71).val()
        stem = cq.Solid.makeCylinder(5.3, 58.84, cq.Vector(0, 0, -73.55))
        shape = cq.Compound.makeCompound([ball, stem])
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "point_touching_ball_stem.step"
            cq.exporters.export(shape, str(path))
            reference = read_step(path)
            report = compare_shapes(shape, reference, samples=24)
        self.assertEqual(report["status"], "ok")
        self.assertEqual(report["boolean_status"], "ok")
        self.assertIn("component_pair_common", report["boolean_method"])
        self.assertEqual(report["reference"]["union_component_count"], 2)
        self.assertEqual(report["reconstructed"]["union_component_count"], 2)
        self.assertAlmostEqual(report["iou"], 1, places=9)
        self.assertAlmostEqual(report["symmetric_difference_volume_mm3"], 0, places=7)
        self.assertEqual(report["intersection_topology"]["positive_volume_pairs"], 2)
        self.assertEqual(len(report["intersection_topology"]["pair_results"]), 4)

    def test_different_disjoint_components_have_known_iou_despite_equal_volumes(self):
        reference = cq.Compound.makeCompound([self.box, self.box.translate((30, 0, 0))])
        reconstructed = cq.Compound.makeCompound([
            self.box.translate((5, 0, 0)), self.box.translate((40, 0, 0))
        ])
        report = compare_shapes(reconstructed, reference, samples=16)
        self.assertEqual(report["boolean_status"], "ok")
        self.assertAlmostEqual(report["relative_volume_error"], 0, places=10)
        self.assertAlmostEqual(report["intersection_volume_mm3"], 500, places=6)
        self.assertAlmostEqual(report["union_volume_mm3"], 3500, places=6)
        self.assertAlmostEqual(report["iou"], 1 / 7, places=9)
        self.assertAlmostEqual(report["reconstructed_minus_reference_mm3"], 1500, places=6)
        self.assertAlmostEqual(report["reference_minus_reconstructed_mm3"], 1500, places=6)
        self.assertEqual(report["classification"], "outside_tolerance")
        self.assertEqual(report["intersection_topology"]["positive_volume_pairs"], 1)
        zero_pairs = [p for p in report["intersection_topology"]["pair_results"] if p["material_volume_mm3"] == 0]
        # A solid-solid Common may omit the face-only contact from its output.
        self.assertEqual(len(zero_pairs), 3)

    def test_local_cuts_handle_multiple_remaining_solid_fragments(self):
        source = cq.Workplane("XY").box(40, 10, 10).val()
        reference = cq.Compound.makeCompound([
            self.box.translate((-10, 0, 0)), self.box.translate((10, 0, 0))
        ])
        report = compare_shapes(source, reference, samples=16)
        self.assertEqual(report["boolean_status"], "ok")
        self.assertAlmostEqual(report["intersection_volume_mm3"], 2000, places=6)
        self.assertAlmostEqual(report["iou"], 0.5, places=9)
        self.assertAlmostEqual(report["reconstructed_minus_reference_mm3"], 2000, places=6)
        self.assertAlmostEqual(report["reference_minus_reconstructed_mm3"], 0, places=6)

    def test_inconsistent_common_is_failure_without_fabricated_iou(self):
        impossible = cq.Workplane("XY").box(30, 30, 30).val()
        with patch("cadlearn.metrics._boolean_shape", return_value=impossible):
            report = compare_shapes(self.box, self.box, samples=16)
        self.assertEqual(report["boolean_status"], "failure")
        self.assertEqual(report["status"], "failure")
        self.assertIsNone(report["iou"])
        self.assertIsNone(report["intersection_volume_mm3"])
        self.assertIsNone(report["within_tolerance"])
        self.assertTrue(report["errors"])

    def test_non_solid_common_cannot_masquerade_as_identical_material(self):
        shell = self.box.Shells()[0]
        empty = cq.Compound.makeCompound([])
        with patch("cadlearn.metrics._boolean_shape", side_effect=(shell, empty, empty)):
            report = compare_shapes(self.box, self.box, samples=16)
        self.assertEqual(report["boolean_status"], "failure")
        self.assertIsNone(report["iou"])
        self.assertIsNone(report["intersection_volume_mm3"])
        self.assertTrue(any("conservation" in error for error in report["errors"]))

    def test_sampling_count_must_be_bounded_and_positive(self):
        with self.assertRaises(ValueError):
            compare_shapes(self.box, self.box, samples=1)


if __name__ == "__main__":
    unittest.main()
