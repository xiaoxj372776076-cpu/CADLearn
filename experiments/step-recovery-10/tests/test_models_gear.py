"""Dimension and topology regressions for the three geometry-only recoveries."""

import importlib.util
import math
import unittest
from pathlib import Path

import cadquery as cq
from OCP.BRepAdaptor import BRepAdaptor_Surface


EXPERIMENT = Path(__file__).resolve().parents[1]


def load_model(filename):
    spec = importlib.util.spec_from_file_location(filename.removesuffix(".py"), EXPERIMENT / "models" / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class GeometryAssertions(unittest.TestCase):
    def assert_bounds(self, shape, expected):
        box = shape.BoundingBox()
        actual = (box.xmin, box.ymin, box.zmin, box.xmax, box.ymax, box.zmax)
        for first, second in zip(actual, expected):
            self.assertAlmostEqual(first, second, delta=2e-7)

    def assert_contract(self, module, shape):
        self.assertIsInstance(shape, cq.Shape)
        self.assertTrue(shape.isValid())
        self.assertEqual(len(shape.Solids()), 1)
        self.assertEqual(set(module.RECOVERY_NOTES), {"method", "observations", "assumptions", "limitations"})
        self.assertTrue(module.PARAMETERS)


class SpacerRingTests(GeometryAssertions):
    @classmethod
    def setUpClass(cls):
        cls.model = load_model("07_spacer_ring.py")
        cls.shape = cls.model.build()

    def test_validity_and_metadata(self):
        self.assert_contract(self.model, self.shape)

    def test_dimensions_and_volume(self):
        self.assert_bounds(self.shape, (-10.34, -10.34, 0, 10.34, 10.34, 0.86))
        self.assertAlmostEqual(self.shape.Volume(), math.pi * (10.34**2 - 6.46**2) * 0.86, delta=1e-8)

    def test_analytic_unrounded_faces(self):
        types = [face.geomType() for face in self.shape.Faces()]
        self.assertEqual(sorted(types), ["CYLINDER", "CYLINDER", "PLANE", "PLANE"])
        radii = sorted(BRepAdaptor_Surface(face.wrapped).Cylinder().Radius() for face in self.shape.Faces() if face.geomType() == "CYLINDER")
        self.assertEqual(radii, [6.46, 10.34])


class WasherTests(GeometryAssertions):
    @classmethod
    def setUpClass(cls):
        cls.model = load_model("09_washer.py")
        cls.shape = cls.model.build()

    def test_validity_and_metadata(self):
        self.assert_contract(self.model, self.shape)

    def test_dimensions_and_volume(self):
        self.assert_bounds(self.shape, (0, -46.53, -46.53, 8.09, 46.53, 46.53))
        self.assertAlmostEqual(self.shape.Volume(), 37430.214622859115, delta=1e-6)

    def test_cylindrical_radii(self):
        radii = sorted(BRepAdaptor_Surface(face.wrapped).Cylinder().Radius() for face in self.shape.Faces() if face.geomType() == "CYLINDER")
        self.assertEqual(radii, [26.3, 46.53])

    def test_only_positive_x_end_is_rounded(self):
        tori = [BRepAdaptor_Surface(face.wrapped).Torus() for face in self.shape.Faces() if face.geomType() == "TORUS"]
        self.assertEqual(len(tori), 2)
        self.assertEqual(sorted(round(torus.MajorRadius(), 6) for torus in tori), [26.7, 46.13])
        for torus in tori:
            self.assertAlmostEqual(torus.MinorRadius(), 0.4, delta=1e-10)
            self.assertAlmostEqual(torus.Location().X(), 7.69, delta=1e-10)
        end_planes = sorted(face.Center().x for face in self.shape.Faces() if face.geomType() == "PLANE")
        self.assertEqual(end_planes, [0.0, 8.09])


class GearTests(GeometryAssertions):
    @classmethod
    def setUpClass(cls):
        cls.model = load_model("02_helical_gear.py")
        cls.shape = cls.model.build()

    def test_validity_and_metadata(self):
        self.assert_contract(self.model, self.shape)
        self.assertIn("Profile-based", self.model.RECOVERY_NOTES["method"])

    def test_dimensions_and_volume(self):
        self.assert_bounds(self.shape, (0, -24.5, -24.481, 11.65, 24.5, 24.481))
        self.assertAlmostEqual(self.shape.Volume(), 18075.63373777521, delta=1e-6)

    def test_measured_profile_and_loft_correspondence(self):
        start, end = self.model._profile_sections()
        self.assertEqual(len(start), 26 * 14)
        self.assertEqual(len(end), 26 * 14)
        self.assertEqual(start[0], (20.798, -2.525))
        self.assertEqual(start[7], (24.5, 0.0))
        self.assertEqual(end[0], (21.196, -2.784))
        self.assertEqual(end[7], (24.49, -0.72))
        self.assertEqual(self.model.PARAMETERS["loft_vertex_shift"], -13)

    def test_ruled_not_smooth_helix_sides(self):
        sides = [face for face in self.shape.Faces() if face.geomType() == "BSPLINE"]
        self.assertEqual(len(sides), 364)
        for face in sides:
            surface = BRepAdaptor_Surface(face.wrapped).BSpline()
            self.assertEqual((surface.UDegree(), surface.VDegree(), surface.NbUPoles(), surface.NbVPoles()), (1, 1, 2, 2))

    def test_four_satellite_holes_and_keyed_bore(self):
        cylinders = [BRepAdaptor_Surface(face.wrapped).Cylinder() for face in self.shape.Faces() if face.geomType() == "CYLINDER"]
        self.assertEqual(sorted(round(surface.Radius(), 6) for surface in cylinders), [2.16, 2.16, 2.16, 2.16, 2.205])
        satellite_centers = sorted(
            (round(surface.Location().Y(), 6), round(surface.Location().Z(), 6))
            for surface in cylinders
            if abs(surface.Radius() - 2.16) < 1e-7
        )
        self.assertEqual(satellite_centers, [(-15.8, 0.0), (0.0, -15.8), (0.0, 15.8), (15.8, 0.0)])
        key_planes = [face for face in self.shape.Faces() if face.geomType() == "PLANE" and abs(face.normalAt().x) < 0.5]
        self.assertEqual(len(key_planes), 3)
        self.assertEqual(sorted(round(face.Center().y, 6) for face in key_planes), [-0.415, 0.0, 0.415])
        self.assertAlmostEqual(max(face.Center().z for face in key_planes), 2.7055, delta=1e-10)


if __name__ == "__main__":
    unittest.main()
