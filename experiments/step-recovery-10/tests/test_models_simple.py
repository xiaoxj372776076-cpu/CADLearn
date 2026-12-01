"""Targeted tests using geometry-only measurements of four reference parts."""

import importlib.util
from pathlib import Path
import unittest


MODELS = Path(__file__).resolve().parents[1] / "models"


def load_model(name):
    spec = importlib.util.spec_from_file_location(name, MODELS / (name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class SimpleModelTests(unittest.TestCase):
    def assert_bounds(self, shape, expected):
        bounds = shape.BoundingBox()
        actual = (bounds.xmin, bounds.xmax, bounds.ymin, bounds.ymax,
                  bounds.zmin, bounds.zmax)
        for measured, target in zip(actual, expected):
            self.assertAlmostEqual(measured, target, delta=2e-6)

    def test_ball_knob_keeps_point_contact_as_two_solids(self):
        shape = load_model("00_ball_knob").build()
        self.assertTrue(shape.isValid())
        self.assertEqual(len(shape.Solids()), 2)
        self.assertAlmostEqual(shape.Volume(), 18525.43492139154, delta=2e-6)
        self.assert_bounds(shape, (-14.71, 14.71, -14.71, 14.71, -73.55, 14.71))

    def test_bolt_plain_shank_and_top_chamfer(self):
        shape = load_model("01_bolt").build()
        self.assertTrue(shape.isValid())
        self.assertEqual(len(shape.Solids()), 1)
        self.assertEqual(len(shape.Faces()), 16)
        self.assertAlmostEqual(shape.Volume(), 1456.5175159119158, delta=2e-6)
        self.assert_bounds(shape, (-6.18, 6.18, -5.352036995388, 5.352036995388,
                                   0, 36.38))

    def test_hex_nut_does_not_mislabel_open_shell_as_solid(self):
        shape = load_model("03_hex_nut").build()
        self.assertTrue(shape.isValid())
        self.assertEqual(shape.ShapeType(), "Shell")
        self.assertFalse(shape.wrapped.Closed())
        self.assertEqual(len(shape.Solids()), 0)
        self.assertEqual(len(shape.Faces()), 17)
        self.assertAlmostEqual(shape.Area(), 1627.3979453734905, delta=2e-6)
        self.assert_bounds(shape, (-10.39, 10.39, -8.99800394532, 8.99800394532,
                                   0, 12.52))

    def test_knob_axis_and_end_radii(self):
        shape = load_model("05_knob").build()
        self.assertTrue(shape.isValid())
        self.assertEqual(len(shape.Solids()), 1)
        self.assertEqual(len(shape.Faces()), 3)
        self.assertAlmostEqual(shape.Volume(), 4400.874567760719, delta=2e-6)
        self.assert_bounds(shape, (0, 25.78, -9.38, 9.38, -9.38, 9.38))


if __name__ == "__main__":
    unittest.main()
