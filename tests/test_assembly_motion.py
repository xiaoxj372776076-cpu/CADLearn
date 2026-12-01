import copy
import unittest

import numpy as np

from cadlearn.assembly_motion import assembly_progress, make_motion, offsets_at, offsets_at_time


def fixture(count=4):
    mesh = {"id": "mesh", "bounds": {"min": [-1, -1, -1], "max": [1, 1, 1]}}
    instances = []
    for index in range(count):
        matrix = np.eye(4)
        matrix[0, 3] = index * 3
        instances.append({"id": f"part-{index}", "name": f"Source part {index}",
                          "mesh_id": "mesh", "transform": matrix.tolist(), "group": "root"})
    return {"meshes": [mesh], "instances": instances,
            "bounds": {"min": [-1, -1, -1], "max": [count * 3, 1, 1]}}


class AssemblyMotionTests(unittest.TestCase):
    def test_final_poses_are_not_modified_and_all_instances_have_one_step(self):
        scene = fixture()
        original = copy.deepcopy(scene)
        motion = make_motion(scene)
        self.assertEqual(scene, original)
        identifiers = [identifier for step in motion["steps"] for identifier in step["instance_ids"]]
        self.assertEqual(sorted(identifiers), sorted(row["id"] for row in scene["instances"]))
        self.assertEqual(len(identifiers), len(set(identifiers)))
        for value in offsets_at(motion, 1).values():
            self.assertEqual(value, [0, 0, 0])

    def test_exploded_view_moves_real_instances_but_keeps_reference(self):
        motion = make_motion(fixture())
        offsets = offsets_at(motion, 0)
        self.assertTrue(any(np.linalg.norm(value) > 0 for value in offsets.values()))
        reference = motion["steps"][0]["instance_ids"][0]
        self.assertEqual(offsets[reference], [0, 0, 0])
        self.assertFalse(motion["collision_checked"])
        self.assertEqual(motion["independent_part_registration"], "not_attempted")

    def test_long_sequences_are_bounded_without_losing_instances(self):
        motion = make_motion(fixture(150), max_steps=12)
        self.assertLessEqual(len(motion["steps"]), 12)
        self.assertEqual(len(offsets_at(motion, .5)), 150)
        self.assertEqual(motion["sequence_basis"], "spatial_display_batches_not_subassemblies")

    def test_bounds_include_exploded_and_final_endpoints(self):
        scene = fixture()
        motion = make_motion(scene)
        bounds = motion["bounds"]
        for progress in (0, .5, 1):
            offsets = offsets_at(motion, progress)
            for instance in scene["instances"]:
                center = np.asarray(instance["transform"])[:3, 3] + offsets[instance["id"]]
                self.assertTrue(np.all(center - 1 >= np.asarray(bounds["min"]) - 1e-10))
                self.assertTrue(np.all(center + 1 <= np.asarray(bounds["max"]) + 1e-10))

    def test_nonrigid_nonfinite_duplicate_or_missing_instances_are_rejected(self):
        for mutation in ("scale", "nan", "duplicate", "missing", "empty"):
            scene = fixture()
            if mutation == "scale":
                scene["instances"][0]["transform"][0][0] = 2
            elif mutation == "nan":
                scene["instances"][0]["transform"][0][3] = float("nan")
            elif mutation == "duplicate":
                scene["instances"][1]["id"] = scene["instances"][0]["id"]
            elif mutation == "missing":
                scene["instances"][0]["mesh_id"] = "missing"
            else:
                scene["instances"] = []
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                make_motion(scene)

    def test_timeline_final_explode_assemble_final(self):
        self.assertEqual(assembly_progress(0), 1)
        self.assertEqual(assembly_progress(2), 1)
        self.assertEqual(assembly_progress(3), .5)
        self.assertEqual(assembly_progress(4), 0)
        self.assertEqual(assembly_progress(10), .5)
        self.assertEqual(assembly_progress(16), 1)
        self.assertEqual(assembly_progress(18), 1)

    def test_time_offsets_explode_together_then_assemble_in_sequence(self):
        motion = make_motion(fixture())
        full = offsets_at(motion, 0)
        middle = offsets_at_time(motion, 3)
        for identifier, offset in full.items():
            np.testing.assert_allclose(middle[identifier], np.asarray(offset) * .5)
        self.assertEqual(offsets_at_time(motion, 0), offsets_at(motion, 1))
        self.assertEqual(offsets_at_time(motion, 10), offsets_at(motion, .5))
        self.assertEqual(offsets_at_time(motion, 18), offsets_at(motion, 1))


if __name__ == "__main__":
    unittest.main()
