"""Targeted geometry tests for the three blind mechanical reconstructions."""

import importlib.util
import math
from pathlib import Path
import unittest

from OCP.BRepAdaptor import BRepAdaptor_Surface


MODEL_DIR = Path(__file__).resolve().parents[1] / "experiments" / "step-recovery-10" / "models"


def load_model(filename):
    spec = importlib.util.spec_from_file_location(filename.replace(".", "_"), MODEL_DIR / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def box_tuple(shape):
    b = shape.BoundingBox()
    return (b.xmin, b.ymin, b.zmin, b.xmax, b.ymax, b.zmax)


class MechanicalRecoveryTests(unittest.TestCase):
    def assert_box(self, shape, expected):
        for actual, target in zip(box_tuple(shape), expected):
            self.assertAlmostEqual(actual, target, delta=1e-6)

    def test_hinge_preserves_three_solids_and_native_extents(self):
        shape = load_model("04_hinge.py").build()
        self.assertTrue(shape.isValid())
        self.assertEqual(len(shape.Solids()), 3)
        self.assert_box(shape, (-34.305, -6.005, -51.46, 46.315, 6.005, 51.46))
        self.assertAlmostEqual(shape.Volume(), 31094.222412018244, delta=1e-5)

    def test_hinge_countersinks_and_barrel_voids(self):
        shape = load_model("04_hinge.py").build()
        leaf = max(shape.Solids(), key=lambda s: s.Volume())
        for z in (-17.153, 17.153):
            self.assertFalse(leaf.isInside((17.152, 0, z)))
            self.assertFalse(leaf.isInside((20.152, 1.6, z)))
            self.assertTrue(leaf.isInside((20.152, -1.6, z)))
        cones = [BRepAdaptor_Surface(f.wrapped).Cone() for f in leaf.Faces() if f.geomType() == "CONE"]
        self.assertEqual(len(cones), 2)
        for cone in cones:
            self.assertAlmostEqual(abs(cone.SemiAngle()), math.radians(41), delta=1e-10)
        for sleeve in [s for s in shape.Solids() if s is not leaf and s.Volume() < 5000]:
            z = sleeve.Center().z
            self.assertFalse(sleeve.isInside((40.31, 0, z)))
            self.assertTrue(sleeve.isInside((44.31, 0, z)))

    def test_elbow_validity_dimensions_and_analytic_tori(self):
        shape = load_model("06_pipe_elbow.py").build()
        self.assertTrue(shape.isValid())
        self.assertEqual(len(shape.Solids()), 1)
        self.assert_box(shape, (-27.88, -27.88, -11.833, 70.28, 27.88, 85.63))
        self.assertAlmostEqual(shape.Volume(), 55357.52088412535, delta=1e-4)
        tori = [BRepAdaptor_Surface(f.wrapped).Torus() for f in shape.Faces() if f.geomType() == "TORUS"]
        self.assertEqual(len(tori), 2)
        self.assertEqual(sorted(round(t.MinorRadius(), 5) for t in tori), [10.94, 13.94])
        for torus in tori:
            self.assertAlmostEqual(torus.MajorRadius(), 29.87, delta=1e-7)

    def test_elbow_continuous_bore_and_stepped_flanges(self):
        solid = load_model("06_pipe_elbow.py").build().Solids()[0]
        centreline = (
            (0, 0, -9),
            (0, 0, 20),
            (29.87 - 29.87 / math.sqrt(2), 0, 27.88 + 29.87 / math.sqrt(2)),
            (45, 0, 57.75),
            (68, 0, 57.75),
        )
        for point in centreline:
            self.assertFalse(solid.isInside(point))
        self.assertTrue(solid.isInside((25, 0, -9)))
        self.assertFalse(solid.isInside((25, 0, -2)))
        self.assertTrue(solid.isInside((16, 0, -2)))
        self.assertFalse(solid.isInside((16, 0, 15)))
        self.assertTrue(solid.isInside((12, 0, 15)))
        self.assertTrue(solid.isInside((68, 25, 57.75)))
        self.assertFalse(solid.isInside((60, 25, 57.75)))

    def test_elbow_bend_parameters_remain_connected(self):
        module = load_model("06_pipe_elbow.py")
        module.PARAMETERS["bend_radius"] = 35.0
        module.PARAMETERS["bend_angle_deg"] = 60.0
        shape = module.build()
        self.assertTrue(shape.isValid())
        self.assertEqual(len(shape.Solids()), 1)
        p = module.PARAMETERS
        straight_volume = math.pi * (
            (p["pipe_outer_radius"] ** 2 - p["bore_radius"] ** 2)
            * (p["inlet_straight_length"] + p["outlet_straight_length"])
            + 2 * (p["collar_radius"] ** 2 - p["bore_radius"] ** 2) * p["collar_length"]
            + 2 * (p["flange_radius"] ** 2 - p["bore_radius"] ** 2) * p["flange_thickness"]
        )
        bend_volume = (
            math.pi * (p["pipe_outer_radius"] ** 2 - p["bore_radius"] ** 2)
            * p["bend_radius"] * math.radians(p["bend_angle_deg"])
        )
        self.assertAlmostEqual(shape.Volume(), straight_volume + bend_volume, delta=1e-5)

    def test_tee_nut_plain_sleeve_dimensions_and_bore(self):
        shape = load_model("08_tee_nut.py").build()
        self.assertTrue(shape.isValid())
        self.assertEqual(len(shape.Solids()), 1)
        self.assert_box(shape, (-9.435, -9.435, -8.49, 9.435, 9.435, 1.13))
        self.assertAlmostEqual(shape.Volume(), 527.7874982588523, delta=1e-6)
        self.assertEqual(len(shape.Faces()), 6)
        solid = shape.Solids()[0]
        self.assertFalse(solid.isInside((0, 0, -4)))
        self.assertFalse(solid.isInside((0, 0, 0.5)))
        self.assertTrue(solid.isInside((3, 0, -4)))
        self.assertFalse(solid.isInside((5, 0, -4)))
        self.assertTrue(solid.isInside((8, 0, 0.5)))

    def test_tee_nut_sleeve_length_is_editable(self):
        module = load_model("08_tee_nut.py")
        module.PARAMETERS["sleeve_length"] = 10.0
        shape = module.build()
        self.assertTrue(shape.isValid())
        self.assertAlmostEqual(shape.BoundingBox().zmin, -10.0, delta=1e-7)
        p = module.PARAMETERS
        expected = math.pi * (
            (p["flange_radius"] ** 2 - p["bore_radius"] ** 2) * p["flange_thickness"]
            + (p["sleeve_radius"] ** 2 - p["bore_radius"] ** 2) * p["sleeve_length"]
        )
        self.assertAlmostEqual(shape.Volume(), expected, delta=1e-6)


if __name__ == "__main__":
    unittest.main()
