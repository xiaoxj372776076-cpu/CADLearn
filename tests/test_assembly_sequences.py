"""Standard-library tests with tiny test-only geometry, never dataset samples."""

import copy
import gzip
import hashlib
import json
import math
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from cadlearn import assembly_sequences as AS


OBJ = b"# Test-only triangle\nv 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n"


def write(root, relative, raw):
    target = root / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(raw)
    return target


def source_case(root, source_id="1", terminal=1, comment=b""):
    case_id = "ab-" + source_id
    prefix = "originals/" + case_id
    first = [0, 0, 0, 1, 0, 0, 0]
    last = [0, 0, terminal, 1, 0, 0, 0]
    start = [2, 0, terminal, 1, 0, 0, 0]
    values = {"order": ["a", "b"], "motions": {"a": [first, first], "b": [start, last]},
              "poses": {"0": {"0": {"a": first}, "1": {"a": first, "b": last}}},
              "manual": [{"shape_id": source_id.zfill(5), "part_id": name, "step_idx": index,
                          "text": "Test-only source instruction"} for index, name in enumerate(("a", "b"))],
              "part_names": {"a": "Test base", "b": "Test moving part"},
              "meta": {name: {"similar_parts": [name]} for name in ("a", "b")}}
    files = []
    for role, value in values.items():
        path = prefix + "/" + role + ".json"
        raw = AS.json_data(value)
        write(root, AS.COLLECTION + "/" + path, raw)
        files.append({**AS.record(path, raw), "role": role,
                      "archive_member": AS.SOURCE_PREFIX + source_id + "/" + role + ".json"})
    parts = []
    for name in ("a", "b"):
        path = prefix + "/objs_normalized/" + name + ".obj"
        raw = comment + OBJ
        write(root, AS.COLLECTION + "/" + path, raw)
        files.append({**AS.record(path, raw), "role": "part",
                      "archive_member": AS.SOURCE_PREFIX + source_id + "/objs_normalized/" + name + ".obj"})
        parts.append({"id": name, "local_path": path})
    return {"id": case_id, "source_id": source_id, "parts": parts, "files": files, "part_instance_count": 2}


def receipt(root, cases):
    value = {"schema_version": 1, "source": {"dataset": "AssemblyBench", "version": "v1",
             "record_url": AS.SOURCE_RECORD, "download_url": AS.SOURCE_DOWNLOAD,
             "archive_bytes": AS.SOURCE_BYTES, "archive_publisher_md5": AS.SOURCE_MD5,
             "central_directory_sha256": AS.SOURCE_CENTRAL_SHA256,
             "central_directory_offset": AS.SOURCE_CENTRAL_OFFSET,
             "central_directory_bytes": AS.SOURCE_CENTRAL_BYTES,
             "archive_member_count": AS.SOURCE_MEMBER_COUNT,
             "archive_digest_verification": "publisher_md5_not_locally_verified"}, "cases": cases}
    write(root, AS.RECEIPT, AS.json_data(value))
    return value


def templates(root):
    for name in ("assembly-sequences.template.html", "assembly-sequences.css", "assembly-sequences.js"):
        write(root, "web/" + name, (ROOT / "web" / name).read_bytes())


def refresh_record(root, case, role, value):
    item = next(item for item in case["files"] if item["role"] == role)
    raw = AS.json_data(value)
    write(root, AS.COLLECTION + "/" + item["path"], raw)
    item.update(AS.record(item["path"], raw))


class ObjTests(unittest.TestCase):
    def test_source_triangle_and_little_endian_buffers(self):
        value = AS.inspect_obj(OBJ)
        self.assertEqual((len(value["vertices"]), len(value["triangles"])), (3, 1))
        self.assertEqual(AS.encoded_mesh(value)["vertex_dtype"], "float32")

    def test_quad_and_negative_indices(self):
        raw = b"v 0 0 0\nv 1 0 0\nv 1 1 0\nv 0 1 0\nf -4 -3 -2 -1 # face\n"
        self.assertEqual(len(AS.inspect_obj(raw)["triangles"]), 2)

    def test_degenerate_triangles_removed_not_replaced(self):
        value = AS.inspect_obj(OBJ + b"f 1 1 2\n")
        self.assertEqual(value["source_triangle_count"], 2)
        self.assertEqual(value["degenerate_triangle_count"], 1)
        self.assertEqual(len(value["triangles"]), 1)

    def test_reject_invalid_geometry(self):
        for raw in (b"", OBJ.replace(b"v 0 0 0", b"v NaN 0 0"),
                    OBJ.replace(b"v 0 0 0", b"v inf 0 0"),
                    OBJ.replace(b"f 1 2 3", b"f 1 2 4"),
                    OBJ.replace(b"f 1 2 3", b"f 0 2 3"),
                    OBJ.replace(b"f 1 2 3", b"f -4 2 3"),
                    OBJ.replace(b"f 1 2 3", b"f 1 1 2")):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                AS.inspect_obj(raw)

    def test_material_paths_are_not_opened(self):
        value = AS.inspect_obj(b"mtllib ../../untrusted.mtl\n" + OBJ)
        self.assertEqual(len(value["triangles"]), 1)


class PoseTests(unittest.TestCase):
    def test_bounds_cover_interpolated_rotation_not_only_source_frames(self):
        angle = 3.141592653589793 / 8
        part = {"geometry": {"bounds": {"min": [0, -.01, 0], "max": [1, .01, .01]}},
                "poses": [[0, 0, 0, math.cos(angle), 0, 0, math.sin(angle)],
                          [0, 0, 0, math.cos(angle), 0, 0, -math.sin(angle)]]}
        bounds = AS.bounds_for([part])
        self.assertGreaterEqual(bounds["max"][0], 1)
        self.assertLessEqual(bounds["min"][1], -1)

    def test_scalar_first_quaternion_rotation(self):
        value = [1, 2, 3, 2**-.5, 0, 0, 2**-.5]
        result = AS.transformed((1, 0, 0), value)
        for actual, expected in zip(result, (1, 3, 3)):
            self.assertAlmostEqual(actual, expected)

    def test_opposite_quaternion_sign_is_same_pose(self):
        self.assertTrue(AS.same_pose([0, 0, 0, 1, 0, 0, 0], [0, 0, 0, -1, 0, 0, 0]))
        self.assertFalse(AS.same_pose([0, 0, 0, 1, 0, 0, 0], [1, 0, 0, 1, 0, 0, 0]))

    def test_pose_rejects_nonfinite_zero_or_scaled_quaternion(self):
        for value in ([0, 0, 0, 0, 0, 0, 0], [0, 0, 0, 2, 0, 0, 0],
                      [float("nan"), 0, 0, 1, 0, 0, 0], [0, 0, 0, 1, 0, 0],
                      [True, 0, 0, 1, 0, 0, 0]):
            with self.subTest(value=value), self.assertRaises(ValueError):
                AS.pose(value)


class CaseTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.case = source_case(self.root)

    def test_complete_case_has_source_geometry_and_unknown_bom_definitions(self):
        case = AS.read_case(self.root, self.case)
        scene = AS.scene_for(case)
        self.assertEqual(scene["order"], ["a", "b"])
        self.assertEqual(scene["parts"][1]["poses"][-1], [0, 0, 1, 1, 0, 0, 0])
        self.assertFalse(scene["local_physics_verified"])
        self.assertEqual(scene["unit"], "source_normalized")

    def test_original_hash_mismatch(self):
        write(self.root, AS.COLLECTION + "/" + self.case["files"][0]["path"], b"tampered")
        with self.assertRaisesRegex(ValueError, "hash differs"):
            AS.read_case(self.root, self.case)

    def test_path_escape_and_member_cross_assembly(self):
        for key, value in (("path", "../escape.json"), ("archive_member", AS.SOURCE_PREFIX + "other/order.json")):
            case = copy.deepcopy(self.case)
            case["files"][0][key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                AS.read_case(self.root, case)

    def test_symlink_source_not_followed(self):
        item = self.case["files"][0]
        target = self.root / AS.COLLECTION / item["path"]
        raw = target.read_bytes()
        target.unlink()
        outside = write(self.root, "outside.json", raw)
        target.symlink_to(outside)
        with self.assertRaisesRegex(ValueError, "symlinks"):
            AS.read_case(self.root, self.case)

    def test_order_missing_duplicate_or_unknown_part(self):
        for value in (["a", "a"], ["a", "unknown"], ["a"]):
            refresh_record(self.root, self.case, "order", value)
            with self.subTest(value=value), self.assertRaises(ValueError):
                AS.read_case(self.root, self.case)

    def test_missing_source_metadata_or_independent_obj(self):
        for role in ("motions", "poses", "manual", "part"):
            case = copy.deepcopy(self.case)
            case["files"] = [item for item in case["files"] if item["role"] != role]
            with self.subTest(role=role), self.assertRaises(ValueError):
                AS.read_case(self.root, case)

    def test_declared_part_and_count_mismatch(self):
        for change in (lambda case: case.update(part_instance_count=3),
                       lambda case: case["parts"][0].update(local_path="wrong.obj"),
                       lambda case: case["parts"][0].update(id="b")):
            case = copy.deepcopy(self.case)
            change(case)
            with self.subTest(change=change), self.assertRaises(ValueError):
                AS.read_case(self.root, case)

    def test_wrong_terminal_pose_and_cumulative_coverage(self):
        values = ({"0": {"0": {"a": [0, 0, 0, 1, 0, 0, 0]},
                          "1": {"a": [0, 0, 0, 1, 0, 0, 0], "b": [0, 0, 2, 1, 0, 0, 0]}}},
                  {"0": {"0": {}, "1": {"a": [0, 0, 0, 1, 0, 0, 0], "b": [0, 0, 1, 1, 0, 0, 0]}}})
        for value in values:
            refresh_record(self.root, self.case, "poses", value)
            with self.subTest(value=value), self.assertRaises(ValueError):
                AS.read_case(self.root, self.case)

    def test_conflicting_source_poses_have_actionable_diagnostics(self):
        refresh_record(self.root, self.case, "poses", {"0": {
            "0": {"a": [0, 0, 0, 1, 0, 0, 0]},
            "1": {"a": [0, 0, 0, 1, 0, 0, 0], "b": [0, 0, 2, 1, 0, 0, 0]}}})
        with self.assertRaises(AS.SourcePoseMismatch) as caught:
            AS.read_case(self.root, self.case)
        self.assertEqual(caught.exception.diagnostics["mismatched_pose_count"], 1)
        self.assertEqual(caught.exception.diagnostics["maximum_position_error"], 1)
        self.assertEqual(caught.exception.diagnostics["mismatches"][0]["part_id"], "b")

    def test_no_moving_trajectory_is_not_counted_as_path_data(self):
        refresh_record(self.root, self.case, "motions", {"a": [[0, 0, 0, 1, 0, 0, 0]],
                                                       "b": [[0, 0, 1, 1, 0, 0, 0]]})
        with self.assertRaisesRegex(ValueError, "non-static"):
            AS.read_case(self.root, self.case)

    def test_manual_order_shape_or_steps_mismatch(self):
        for value in ([{"shape_id": "1", "part_id": "b", "step_idx": 0, "text": "fixture"}],
                      [{"shape_id": "999", "part_id": name, "step_idx": index, "text": "fixture"}
                       for index, name in enumerate(("a", "b"))]):
            refresh_record(self.root, self.case, "manual", value)
            with self.subTest(value=value), self.assertRaises(ValueError):
                AS.read_case(self.root, self.case)

    def test_bad_similarity_metadata_is_not_a_definition_count(self):
        refresh_record(self.root, self.case, "meta", {"a": {"similar_parts": ["unknown"]}, "b": {"similar_parts": ["b"]}})
        with self.assertRaises(ValueError):
            AS.read_case(self.root, self.case)

    def test_label_control_characters_rejected_before_browser_index(self):
        refresh_record(self.root, self.case, "part_names", {"a": "bad\nlabel", "b": "valid"})
        with self.assertRaisesRegex(ValueError, "control characters"):
            AS.read_case(self.root, self.case)

    def test_dedup_ignores_comments_source_ids_and_labels(self):
        other = source_case(self.root, "2", comment=b"# Different header only\n")
        first, second = AS.read_case(self.root, self.case), AS.read_case(self.root, other)
        self.assertNotEqual(first["source_bundle_sha256"], second["source_bundle_sha256"])
        self.assertEqual(first["geometry_fingerprint"], second["geometry_fingerprint"])

    def test_distinct_terminal_geometry_changes_fingerprint(self):
        other = source_case(self.root, "2", terminal=2)
        self.assertNotEqual(AS.read_case(self.root, self.case)["geometry_fingerprint"],
                            AS.read_case(self.root, other)["geometry_fingerprint"])


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.case = source_case(self.root)
        receipt(self.root, [self.case])
        templates(self.root)

    def test_build_and_check_are_offline_and_source_bound(self):
        result = AS.build_collection(self.root, minimum=1)
        self.assertTrue(result["passed"])
        self.assertEqual(result["assembly_count"], 1)
        self.assertEqual(result["part_instance_count"], 2)
        self.assertFalse(result["network_downloads"])
        self.assertFalse(result["local_physics_verified"])
        self.assertTrue(AS.check_collection(self.root, minimum=1)["passed"])
        index = AS.parse_json((self.root / AS.INDEX).read_bytes())
        self.assertIsNone(index["cases"][0]["distinct_part_definition_count"])
        self.assertEqual(index["cases"][0]["independent_part_file_count"], 2)

    def test_read_only_check_does_not_change_files(self):
        AS.build_collection(self.root, minimum=1)
        before = {path: (path.read_bytes(), path.stat().st_mtime_ns)
                  for path in self.root.rglob("*") if path.is_file()}
        AS.check_collection(self.root, minimum=1)
        after = {path: (path.read_bytes(), path.stat().st_mtime_ns)
                 for path in self.root.rglob("*") if path.is_file()}
        self.assertEqual(before, after)

    def test_missing_or_invalid_template_preserves_published_outputs(self):
        AS.build_collection(self.root, minimum=1)
        before = (self.root / AS.REPORT).read_bytes()
        write(self.root, "web/assembly-sequences.template.html", b"missing markers")
        with self.assertRaisesRegex(ValueError, "marker"):
            AS.build_collection(self.root, minimum=1)
        self.assertEqual((self.root / AS.REPORT).read_bytes(), before)

    def test_missing_original_does_not_replace_existing_report(self):
        AS.build_collection(self.root, minimum=1)
        before = (self.root / AS.REPORT).read_bytes()
        (self.root / AS.COLLECTION / self.case["files"][0]["path"]).unlink()
        with self.assertRaisesRegex(ValueError, "Only 0"):
            AS.build_collection(self.root, minimum=1)
        self.assertEqual((self.root / AS.REPORT).read_bytes(), before)

    def test_duplicate_final_mesh_does_not_satisfy_count_target(self):
        other = source_case(self.root, "2", comment=b"# variant header\n")
        receipt(self.root, [self.case, other])
        with self.assertRaisesRegex(ValueError, "Only 1"):
            AS.build_collection(self.root, minimum=2)
        result = AS.build_collection(self.root, minimum=1)
        self.assertEqual(result["excluded_duplicate_count"], 1)

    def test_rejected_source_not_silently_counted(self):
        other = source_case(self.root, "2", terminal=2)
        other["part_instance_count"] = 3
        receipt(self.root, [self.case, other])
        result = AS.build_collection(self.root, minimum=1)
        self.assertEqual((result["assembly_count"], result["excluded_invalid_count"]), (1, 1))
        checked = AS.check_collection(self.root, minimum=1)
        self.assertEqual(checked["source_files_verified"], 8)
        self.assertEqual(checked["acquired_source_file_records"], 16)

    def test_scene_tampering_fails_check_without_repair(self):
        AS.build_collection(self.root, minimum=1)
        index = AS.parse_json((self.root / AS.INDEX).read_bytes())
        relative = "reports/" + index["cases"][0]["scene_url"]
        write(self.root, relative, gzip.compress(b'{"fake":true}'))
        with self.assertRaisesRegex(ValueError, "bound byte/hash"):
            AS.check_collection(self.root, minimum=1)

    def test_source_check_does_not_require_recompression_identity(self):
        AS.build_collection(self.root, minimum=1)
        with patch.object(AS, "packed_scene", side_effect=AssertionError("must not recompress for verification")):
            self.assertTrue(AS.check_collection(self.root, minimum=1)["passed"])

    def test_content_addressed_tampering_not_overwritten_by_rebuild(self):
        AS.build_collection(self.root, minimum=1)
        index = AS.parse_json((self.root / AS.INDEX).read_bytes())
        relative = "reports/" + index["cases"][0]["thumbnail_url"]
        write(self.root, relative, b"changed immutable thumbnail")
        with self.assertRaisesRegex(ValueError, "content-addressed"):
            AS.build_collection(self.root, minimum=1)
        self.assertEqual((self.root / relative).read_bytes(), b"changed immutable thumbnail")

    def test_symlink_output_preflight_preserves_existing_report(self):
        AS.build_collection(self.root, minimum=1)
        before = (self.root / AS.REPORT).read_bytes()
        path = self.root / AS.CSV_PATH
        path.unlink()
        path.symlink_to(self.root / AS.REPORT)
        with self.assertRaisesRegex(ValueError, "symlink"):
            AS.build_collection(self.root, minimum=1)
        self.assertEqual((self.root / AS.REPORT).read_bytes(), before)

    def test_whole_archive_hash_not_falsely_verified(self):
        value = receipt(self.root, [self.case])
        value["source"]["archive_digest_verification"] = "verified"
        write(self.root, AS.RECEIPT, AS.json_data(value))
        with self.assertRaisesRegex(ValueError, "integrity claim"):
            AS.read_source(self.root)

    def test_central_directory_provenance_cannot_be_removed_or_changed(self):
        for field, replacement in (("central_directory_sha256", "0" * 64),
                                   ("central_directory_bytes", 1), ("archive_member_count", 1)):
            value = receipt(self.root, [self.case])
            value["source"][field] = replacement
            write(self.root, AS.RECEIPT, AS.json_data(value))
            with self.subTest(field=field), self.assertRaises(ValueError):
                AS.read_source(self.root)

    def test_json_duplicate_keys_nonfinite_and_size(self):
        for raw in (b'{"a":1,"a":2}', b'{"a":NaN}', b'{"a":1e999}'):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                AS.parse_json(raw)
        with self.assertRaises(ValueError):
            AS.parse_json(b"{}", maximum=1)

    def test_bounded_gzip_rejects_truncated_multiple_and_bomb(self):
        valid = AS.packed_scene(b"source data")
        self.assertEqual(AS.bounded_gzip(valid), b"source data")
        for raw in (valid[:-1], valid + valid, valid + b"tail"):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                AS.bounded_gzip(raw)
        with self.assertRaises(ValueError):
            AS.bounded_gzip(AS.packed_scene(b"x" * 10000), maximum=100)


if __name__ == "__main__":
    unittest.main()
