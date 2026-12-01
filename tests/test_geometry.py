"""Real OCCT fixtures for units, topology, analytic bounds and material unions."""

import hashlib
from pathlib import Path
import tempfile
import unittest

import cadquery as cq
import numpy as np
from OCP.IFSelect import IFSelect_RetDone
from OCP.STEPControl import STEPControl_AsIs, STEPControl_Writer

from cadlearn.geometry import bounds, inspect_step, read_step, shape_statistics, tessellate


class GeometryTests(unittest.TestCase):
    def setUp(self):
        self.box = cq.Workplane("XY").box(10, 10, 10).val()

    def test_exact_bounds_ignore_existing_coarse_mesh(self):
        cylinder = cq.Workplane("XY").circle(5).extrude(8).val()
        before = bounds(cylinder)
        tessellate(cylinder, 2.0)
        after = bounds(cylinder)
        np.testing.assert_allclose(before["min"], [-5, -5, 0], atol=1e-7)
        np.testing.assert_allclose(before["max"], [5, 5, 8], atol=1e-7)
        np.testing.assert_allclose(after["min"], before["min"], atol=1e-12)
        np.testing.assert_allclose(after["max"], before["max"], atol=1e-12)

    def test_step_reader_transfers_all_roots(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "two_roots.step"
            writer = STEPControl_Writer()
            self.assertEqual(writer.Transfer(self.box.wrapped, STEPControl_AsIs), IFSelect_RetDone)
            second = self.box.translate((25, 0, 0))
            self.assertEqual(writer.Transfer(second.wrapped, STEPControl_AsIs), IFSelect_RetDone)
            self.assertEqual(writer.Write(str(path)), IFSelect_RetDone)
            shape = read_step(path)
            self.assertEqual(len(shape.Solids()), 2)
            self.assertAlmostEqual(shape_statistics(shape)["material_volume_mm3"], 2000, places=6)

    def test_declared_metres_are_explicitly_converted_to_mm(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "metres.step"
            cq.exporters.export(cq.Workplane("XY").box(1, 1, 1).val(), str(path))
            text = path.read_text()
            self.assertIn("SI_UNIT(.MILLI.,.METRE.)", text)
            path.write_text(text.replace("SI_UNIT(.MILLI.,.METRE.)", "SI_UNIT($,.METRE.)"))
            shape = read_step(path)
            np.testing.assert_allclose(bounds(shape)["size"], [1000, 1000, 1000], atol=1e-6)
            report = inspect_step(path)
            self.assertEqual(report["output_length_unit"], "mm")
            self.assertTrue(any("metre" in unit.lower() for unit in report["declared_length_units"]))
            self.assertEqual(report["sha256"], hashlib.sha256(path.read_bytes()).hexdigest())
            self.assertEqual(report["size_bytes"], path.stat().st_size)

    def test_open_and_closed_shells_never_receive_material_volume(self):
        closed_shell = self.box.Shells()[0]
        open_shell = cq.Shell.makeShell(self.box.Faces()[:-1])
        for shell, closed in ((closed_shell, True), (open_shell, False)):
            report = shape_statistics(shell)
            self.assertTrue(report["valid"])
            self.assertEqual(report["root_type"], "SHELL")
            self.assertEqual(report["closed"], closed)
            self.assertEqual(report["solids"], 0)
            self.assertIsNone(report["material_volume_mm3"])
            self.assertEqual(report["material_volume_status"], "surface_only")

    def test_overlapping_compound_uses_material_union_not_sum(self):
        overlap = cq.Compound.makeCompound([self.box, self.box.translate((5, 0, 0))])
        report = shape_statistics(overlap)
        self.assertTrue(report["valid"])
        self.assertEqual(report["component_count"], 2)
        self.assertEqual(report["union_component_count"], 1)
        self.assertAlmostEqual(report["component_volume_sum_mm3"], 2000, places=6)
        self.assertAlmostEqual(report["material_volume_mm3"], 1500, places=6)

    def test_point_touching_compound_preserves_two_material_components(self):
        sphere = cq.Workplane("XY").sphere(5).val()
        touching = cq.Compound.makeCompound([sphere, sphere.translate((10, 0, 0))])
        report = shape_statistics(touching)
        self.assertEqual(report["component_count"], 2)
        self.assertEqual(report["union_component_count"], 2)
        self.assertEqual(report["material_volume_status"], "ok")
        self.assertAlmostEqual(report["material_volume_mm3"], 2 * sphere.Volume(), places=5)

    def test_reversed_orientation_does_not_become_positive_fake_mass(self):
        reversed_solid = cq.Shape.cast(self.box.wrapped.Reversed())
        report = shape_statistics(reversed_solid)
        self.assertIsNone(report["material_volume_mm3"])
        self.assertEqual(report["material_volume_status"], "failure")

    def test_tessellation_array_contract_and_tolerance_validation(self):
        vertices, triangles = tessellate(self.box)
        self.assertEqual(vertices.shape[1], 3)
        self.assertEqual(triangles.shape[1], 3)
        self.assertEqual(vertices.dtype, np.float64)
        self.assertEqual(triangles.dtype, np.int64)
        self.assertGreater(len(triangles), 0)
        self.assertLess(triangles.max(), len(vertices))
        with self.assertRaises(ValueError):
            tessellate(self.box, 0)


if __name__ == "__main__":
    unittest.main()
