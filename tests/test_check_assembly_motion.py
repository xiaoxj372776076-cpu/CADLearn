import base64
import copy
from contextlib import redirect_stdout
import gzip
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np
from PIL import Image


SPEC = importlib.util.spec_from_file_location(
    "check_assembly_motion", Path(__file__).resolve().parents[1] / "tools/check_assembly_motion.py"
)
CHECKER = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = CHECKER
SPEC.loader.exec_module(CHECKER)
from cadlearn.assembly_motion import make_motion, offsets_at_time


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def json_data(value):
    return json.dumps(value, ensure_ascii=True, allow_nan=False, separators=(",", ":")).encode("utf-8")


def box(low, high):
    return {"min": np.asarray(low).tolist(), "max": np.asarray(high).tolist(),
            "size": (np.asarray(high) - np.asarray(low)).tolist()}


def packed(values, dtype):
    return base64.b64encode(np.asarray(values, dtype=dtype).tobytes()).decode("ascii")


def motion_stats(scene):
    previous, changed, states, samples = None, 0, set(), {}
    for index in range(216):
        seconds = 18 if index == 215 else index / 12
        offsets = offsets_at_time(scene["motion"], seconds)
        values = np.asarray([offsets[instance["id"]] for instance in scene["instances"]], dtype="<f8")
        values[values == 0] = 0.0
        value = hashlib.sha256(values.tobytes()).hexdigest()
        changed += previous is not None and previous != value
        previous = value
        states.add(value)
        if index in (0, 48, 108, 215):
            samples[str(index)] = value
    animated = sum(len(step["instance_ids"]) for step in scene["motion"]["steps"] if any(step["offset"]))
    return {"changed_frames": changed, "unique_geometry_offset_states": len(states),
            "sample_offset_sha256": samples, "animated_instance_count": animated}


class CheckAssemblyMotionTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name).resolve()
        self.dataset = self.root / "datasets/assemblies-public-10"
        self.dataset.mkdir(parents=True)
        self.index_path = self.root / "reports/assembly-motion/index.json"
        self.index_path.parent.mkdir(parents=True)
        motion_path = self.root / "src/cadlearn/assembly_motion.py"
        motion_path.parent.mkdir(parents=True)
        motion_path.write_bytes(CHECKER.MOTION_SOURCE.read_bytes())
        self.ffprobe = self.root / "bin/ffprobe"
        self.ffprobe.parent.mkdir()
        self.ffprobe.write_bytes(b"mock ffprobe, never execute\n")
        self.ffprobe.chmod(0o755)
        self.catalog = {"schema_version": 1, "cases": []}
        self.collection = {"schema_version": 1, "files": []}
        self.index = {"schema_version": 1, "scope": CHECKER.SCOPE, "local_only": True,
                      "collision_checked": False, "cases": []}
        self.scenes, self.receipts, self.rows, self.cases = {}, {}, {}, {}
        self.first_id = CHECKER.EXPECTED_CASE_IDS[0]
        self.probe_data = {
            "streams": [{"index": 0, "codec_type": "video", "codec_name": "h264", "width": 768,
                         "height": 432, "pix_fmt": "yuv420p", "avg_frame_rate": "12/1", "r_frame_rate": "12/1",
                         "nb_frames": "216", "nb_read_frames": "216", "duration": "18.000000"}],
            "format": {"duration": "18.000000"},
        }
        guard = patch.object(CHECKER.subprocess, "Popen", side_effect=AssertionError("Unmocked process launch"))
        guard.start()
        self.addCleanup(guard.stop)
        probe = patch.object(CHECKER.subprocess, "run", side_effect=self.fake_probe)
        self.probe = probe.start()
        self.addCleanup(probe.stop)
        for case_id in CHECKER.EXPECTED_CASE_IDS:
            self.create_case(case_id)
        self.save_catalog_collection()
        self.save_index()

    def fake_probe(self, command, **kwargs):
        self.assertEqual(command[0], str(self.ffprobe))
        self.assertIn("-count_frames", command)
        self.assertEqual(Path(command[-1]).suffix, ".mp4")
        self.assertTrue(Path(command[-1]).is_relative_to(self.root))
        self.assertTrue(kwargs["capture_output"])
        self.assertEqual(kwargs["timeout"], 60)
        self.assertFalse(kwargs["check"])
        return SimpleNamespace(returncode=0, stdout=json.dumps(self.probe_data), stderr="")

    def save_catalog_collection(self):
        (self.dataset / "catalog.json").write_bytes(json_data(self.catalog))
        (self.dataset / "collection.json").write_bytes(json_data(self.collection))

    def save_index(self):
        self.index_path.write_bytes(json_data(self.index))

    def scene_path(self, case_id=None):
        return self.root / "reports/assembly-motion/scenes" / ((case_id or self.first_id) + ".json.gz")

    def media_path(self, filename, case_id=None):
        return self.root / "reports/assembly-motion/media" / (case_id or self.first_id) / filename

    def create_case(self, case_id):
        case = {"id": case_id, "title": "Fixture " + case_id, "domain": "Fixture",
                "source_url": "https://example.invalid/" + case_id, "license": "Fixture license",
                "notes": "", "assembly_path": "a.step"}
        self.cases[case_id] = case
        self.catalog["cases"].append(case)
        sources = []
        for filename, role in (("a.step", "assembly"), ("b.step", "part")):
            relative = "originals/" + case_id + "/" + filename
            path = self.dataset / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes((case_id + " fixture " + filename).encode("ascii"))
            record = {"case_id": case_id, "local_path": relative, "sha256": digest(path),
                      "bytes": path.stat().st_size, "status": "materialized", "role": role}
            sources.append(record)
            self.collection["files"].append(record)
        vertices = [[-1, -1, -1], [1, -1, -1], [1, 1, -1], [-1, 1, -1],
                    [-1, -1, 1], [1, -1, 1], [1, 1, 1], [-1, 1, 1]]
        triangles = [[0, 2, 1], [0, 3, 2], [4, 5, 6], [4, 6, 7], [0, 1, 5], [0, 5, 4],
                     [1, 2, 6], [1, 6, 5], [2, 3, 7], [2, 7, 6], [3, 0, 4], [3, 4, 7]]
        mesh = {"id": "cube", "encoding": "base64-le", "vertex_dtype": "float32", "index_dtype": "uint32",
                "display_mode": "surface", "vertices": packed(vertices, "<f4"), "vertex_count": 8,
                "triangles": packed(triangles, "<u4"), "triangle_count": 12, "segments": "", "segment_count": 0,
                "bounds": box([-1, -1, -1], [1, 1, 1]), "source_bounds": box([-1, -1, -1], [1, 1, 1]),
                "source_faces": 6, "covered_faces": 6, "zero_area_faces": 0}
        instances = []
        for index in range(2):
            matrix = np.eye(4)
            matrix[0, 3] = index * 3
            instances.append({"id": "instance-" + str(index), "name": "Source cube " + str(index), "mesh_id": "cube",
                              "transform": matrix.tolist(), "source_label": "label-" + str(index),
                              "definition_id": "cube-definition", "body_split": False, "body_kind": "geometry",
                              "body_index": 1, "group": "Fixture", "bounds": box([-1 + index * 3, -1, -1], [1 + index * 3, 1, 1])})
        scene = {"schema_version": 1, "case": {key: case[key] for key in ("id", "title", "domain")},
                 "scene_status": "ok", "display_mode": "surface", "meshes": [mesh], "instances": instances,
                 "bounds": box([-1, -1, -1], [4, 1, 1]), "non_geometric_leaves": [], "annotations": [],
                 "warnings": ["Source final poses only; illustrative motion, not collision validated"], "errors": [],
                 "source": {"path": str(self.dataset / sources[0]["local_path"]), "sha256": sources[0]["sha256"],
                            "bytes": sources[0]["bytes"], "unit": "mm", "input_units": {"length": ["millimetre"]},
                            "external_references": [], "dependencies": []},
                 "geometry": {"valid": True, "faces": 12, "edges": 24, "solids": 2, "free_root_count": 1,
                              "covered_faces": 12, "zero_area_faces": 0, "covered_edges": 0, "triangles": 24,
                              "unique_triangles": 12, "segments": 0, "unique_segments": 0,
                              "instance_count": 2, "mesh_count": 1, "float64_mesh_count": 0},
                 "completeness": {"status": "all_transferred_leaf_surfaces_covered", "surface_coverage": "complete",
                                  "omitted_positive_area_faces": 0, "external_resolution_status": "no_external_references",
                                  "synthetic_body_groups": 0, "leaf_occurrence_count": 2, "empty_definition_count": 0,
                                  "empty_occurrence_count": 0, "point_definition_count": 0, "point_occurrence_count": 0},
                 "provenance": {"inputs": [{"path": source["local_path"], "sha256": source["sha256"]} for source in sources],
                                "worker_code_sha256": "b" * 64, "motion_code_sha256": CHECKER.MOTION_CODE_SHA256,
                                "independent_part_registration": "not_attempted"}}
        scene["motion"] = make_motion(scene)
        self.scenes[case_id] = scene
        row = {**{key: case[key] for key in ("id", "title", "domain", "source_url", "license", "notes")},
               "independent_parts": 1, "original_url": "../datasets/assemblies-public-10/" + sources[0]["local_path"],
               "source_sha256": sources[0]["sha256"], "source_bytes": sources[0]["bytes"],
               "scene_url": "assembly-motion/scenes/" + case_id + ".json.gz", "cache_key": "c" * 64,
               "scene_worker_sha256": "b" * 64, "motion_kind": "illustrative_explode_assemble", "duration_seconds": 18,
               "collision_checked": False, "independent_part_registration": "not_attempted",
               "video_url": "assembly-motion/media/" + case_id + "/animation.mp4",
               "poster_url": "assembly-motion/media/" + case_id + "/poster.jpg",
               "video_receipt_url": "assembly-motion/media/" + case_id + "/receipt.json"}
        self.rows[case_id] = row
        self.index["cases"].append(row)
        media = self.media_path("animation.mp4", case_id).parent
        media.mkdir(parents=True)
        (media / "animation.mp4").write_bytes(("Mock clip " + case_id).encode("ascii"))
        for filename, color in (("poster.jpg", (20, 60, 40)), ("exploded.jpg", (60, 20, 40))):
            Image.new("RGB", (768, 432), color).save(media / filename, format="JPEG")
        self.publish_scene(case_id, make_receipt=True)

    def publish_scene(self, case_id=None, *, make_receipt=False):
        case_id = case_id or self.first_id
        scene, row = self.scenes[case_id], self.rows[case_id]
        path = self.scene_path(case_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        raw = json_data(scene)
        path.write_bytes(gzip.compress(raw, mtime=0))
        row.update(scene_bytes=path.stat().st_size, scene_sha256=digest(path),
                   scene_uncompressed_bytes=len(raw), scene_content_sha256=hashlib.sha256(raw).hexdigest(),
                   status=scene["scene_status"], display_mode=scene["display_mode"], geometry=copy.deepcopy(scene["geometry"]),
                   completeness=copy.deepcopy(scene["completeness"]), bounds=copy.deepcopy(scene["bounds"]),
                   warnings=copy.deepcopy(scene["warnings"]), instances=len(scene["instances"]), meshes=len(scene["meshes"]),
                   steps=len(scene["motion"]["steps"]))
        if make_receipt:
            stats = motion_stats(scene)
            timing = {"codec": "h264", "pixel_format": "yuv420p", "width": 768, "height": 432,
                      "fps": 12, "frame_count": 216, "duration_seconds": 18}
            geometry = scene["geometry"]
            receipt = {"schema_version": 1, "case_id": case_id, "title": self.cases[case_id]["title"],
                       "renderer": "python-orthographic-zbuffer", "renderer_code_sha256": "d" * 64,
                       "source_geometry": {"mesh_count": geometry["mesh_count"], "instance_count": geometry["instance_count"],
                                           "unique_triangles": geometry["unique_triangles"], "unique_segments": geometry["unique_segments"],
                                           "rendered_triangles_per_frame": geometry["triangles"], "rendered_segments_per_frame": geometry["segments"]},
                       "motion": {"kind": "illustrative_explode_assemble", "collision_checked": False,
                                  "animated_instance_count": stats["animated_instance_count"], "step_count": len(scene["motion"]["steps"]),
                                  "geometry_motion_observed": True},
                       "sample_frame_sha256": {str(index): hashlib.sha256(("Frame " + str(index)).encode()).hexdigest()
                                               for index in (0, 48, 108, 215)},
                       "sample_offset_sha256": stats["sample_offset_sha256"], "changed_frames": stats["changed_frames"],
                       "unique_geometry_offset_states": stats["unique_geometry_offset_states"], "unique_frame_hashes": 216,
                       "displayed_instance_count": geometry["instance_count"], "triangle_count": geometry["triangles"],
                       "segment_count": geometry["segments"], "warnings": scene["warnings"] + [
                           "Illustrative sequence; no collision or manufacturing validation",
                           "Partial source display is not complete assembly evidence" if scene["scene_status"] == "partial" else "Source display"],
                       **timing}
            for key, filename in (("video", "animation.mp4"), ("poster", "poster.jpg"), ("exploded", "exploded.jpg")):
                media_path = self.media_path(filename, case_id)
                receipt[key] = {"path": str(media_path), "bytes": media_path.stat().st_size, "sha256": digest(media_path)}
                if key == "video":
                    receipt[key].update(timing)
            receipt["video_sha256"] = receipt["video"]["sha256"]
            receipt["poster_sha256"] = receipt["poster"]["sha256"]
            self.receipts[case_id] = receipt
        receipt = self.receipts[case_id]
        receipt.update(scene_path=str(path), scene_sha256=row["scene_sha256"], scene_file_sha256=row["scene_sha256"],
                       source_sha256=scene["source"]["sha256"], scene_status=scene["scene_status"], display_mode=scene["display_mode"])
        row.update(video_bytes=self.media_path("animation.mp4", case_id).stat().st_size,
                   video_sha256=digest(self.media_path("animation.mp4", case_id)))
        self.save_receipt(case_id)

    def save_receipt(self, case_id=None):
        case_id = case_id or self.first_id
        receipt = self.receipts[case_id]
        self.media_path("receipt.json", case_id).write_bytes(json_data(receipt))
        self.rows[case_id]["video_receipt"] = copy.deepcopy(receipt)
        self.save_index()

    def check(self, **kwargs):
        return CHECKER.check_repository(self.root, ffprobe=self.ffprobe, **kwargs)

    def first_result(self, result):
        return next(case for case in result["cases"] if case["id"] == self.first_id)

    def assert_case_failure(self, phrase):
        result = self.check(allow_missing=True)
        self.assertFalse(result["passed"], result)
        first = self.first_result(result)
        self.assertTrue(first["errors"], result)
        self.assertIn(phrase.lower(), " ".join(first["errors"]).lower())
        return result

    def make_wireframe(self):
        scene = self.scenes[self.first_id]
        for mesh in scene["meshes"]:
            mesh.update(display_mode="wireframe", triangles="", triangle_count=0,
                        segments=packed([[0, 1], [1, 2], [2, 3]], "<u4"), segment_count=3,
                        source_edges=3, covered_edges=3, zero_length_edges=0, float64_promoted=False)
            for key in ("source_faces", "covered_faces", "zero_area_faces"):
                mesh.pop(key)
        scene.update(display_mode="wireframe", scene_status="partial")
        scene["geometry"].update(triangles=0, unique_triangles=0, segments=6, unique_segments=3,
                                 covered_edges=6, covered_faces=0)
        scene["completeness"].update(status="all_transferred_leaf_edges_covered", surface_coverage="failed", omitted_positive_area_faces=None)
        scene["warnings"].append("All source CAD edges retained; wireframe is not complete surface geometry")
        return scene

    def add_non_geometric_leaves(self):
        scene = self.scenes[self.first_id]
        empty = {"kind": "explicit_empty", "name": "Publisher empty leaf", "definition_id": "empty-definition",
                 "source_label": "empty-label", "transform": np.eye(4).tolist(), "shape_type": "Compound",
                 "vertices": 0, "edges": 0, "faces": 0, "physical_part": False}
        point = {**copy.deepcopy(empty), "kind": "point_annotation", "name": "Publisher point annotation",
                 "definition_id": "point-definition", "source_label": "point-label", "vertices": 1,
                 "shape_type": "Vertex", "world_points_mm": [[0, 0, 0]]}
        scene["non_geometric_leaves"] = [empty, point]
        scene["annotations"] = [copy.deepcopy(point)]
        scene["completeness"].update(leaf_occurrence_count=4, empty_definition_count=1,
                                     empty_occurrence_count=1, point_definition_count=1, point_occurrence_count=1)
        scene["warnings"].append("Explicit empty and point-only annotations are not physical parts")
        return scene

    def add_unconfirmed_external_reference(self):
        scene = self.scenes[self.first_id]
        source = next(record for record in self.collection["files"] if record["case_id"] == self.first_id and record["role"] == "part")
        scene["source"]["dependencies"] = [{"path": str(self.dataset / source["local_path"]),
                                               "sha256": source["sha256"], "bytes": source["bytes"]}]
        scene["source"]["external_references"] = [{"source_file": "a.step", "name": "b.step", "available": True,
                                                     "safe_relative_path": True, "reader_registered": True,
                                                     "resolved": None, "read_status": None, "transfer_status": None}]
        scene["scene_status"] = "partial"
        scene["completeness"]["external_resolution_status"] = "load_status_unavailable"
        scene["warnings"].append("External-file loading completeness is unverified")
        return scene

    def test_complete_ten_case_receipt_chain_passes_without_writing_or_native_import(self):
        before = {str(path.relative_to(self.root)): digest(path) for path in self.root.rglob("*") if path.is_file()}
        result = self.check()
        self.assertTrue(result["passed"], result)
        self.assertTrue(result["complete"])
        self.assertEqual((result["scene_count"], result["video_count"]), (10, 10))
        self.assertEqual(self.probe.call_count, 10)
        self.assertEqual(result["collection_sha256"], digest(self.dataset / "collection.json"))
        self.assertTrue(all(case["motion_receipt_recomputed"] for case in result["cases"]))
        self.assertEqual(result["cases"][0]["geometry"]["instance_count"], 2)
        self.assertEqual(self.receipts[self.first_id]["sample_offset_sha256"]["0"],
                         hashlib.sha256(np.zeros((2, 3), dtype="<f8").tobytes()).hexdigest())
        after = {str(path.relative_to(self.root)): digest(path) for path in self.root.rglob("*") if path.is_file()}
        self.assertEqual(before, after)

    def relocate_fixture(self):
        previous = self.root
        clone = tempfile.TemporaryDirectory()
        self.addCleanup(clone.cleanup)
        self.root = Path(clone.name).resolve() / "CADLearn"
        previous.rename(self.root)
        self.dataset = self.root / "datasets/assemblies-public-10"
        self.index_path = self.root / "reports/assembly-motion/index.json"
        self.ffprobe = self.root / "bin/ffprobe"
        return previous

    def declare_origin(self, previous):
        (self.root / "datasets/snapshot-origins.json").write_bytes(json_data({
            "schema_version": 1, "historical_repository_roots": [str(previous)],
        }))

    def test_relocated_ten_cases_and_external_dependencies_preserve_snapshot_bytes(self):
        self.add_unconfirmed_external_reference()
        self.publish_scene(make_receipt=True)
        before = {str(path.relative_to(self.root)): digest(path) for path in self.root.rglob("*") if path.is_file()}
        previous = self.relocate_fixture()
        self.declare_origin(previous)
        self.assertFalse(previous.exists())
        result = self.check()
        self.assertTrue(result["passed"], result)
        self.assertTrue(result["complete"], result)
        self.assertEqual((result["scene_count"], result["video_count"]), (10, 10))
        self.assertEqual(self.first_result(result)["external_resolution_status"], "load_status_unavailable")
        after = {str(path.relative_to(self.root)): digest(path) for path in self.root.rglob("*")
                 if path.is_file() and path != self.root / "datasets/snapshot-origins.json"}
        self.assertEqual(before, after)

    def test_relocation_requires_explicit_origin_and_never_infers_a_matching_suffix(self):
        self.relocate_fixture()
        result = self.check()
        self.assertFalse(result["passed"])
        self.assertTrue(all("declared repository origin" in " ".join(case["errors"]) for case in result["cases"]))
        self.assertEqual((result["scene_count"], result["video_count"]), (0, 0))

    def test_known_origin_does_not_allow_another_case_source_or_media_path(self):
        previous = self.relocate_fixture()
        self.declare_origin(previous)
        scene = self.scenes[self.first_id]
        scene["source"]["path"] = str(previous / "datasets/assemblies-public-10/originals/02_scimitar/a.step")
        self.publish_scene()
        self.assert_case_failure("another primary STEP path")
        scene["source"]["path"] = str(previous / "datasets/assemblies-public-10/originals" / self.first_id / "a.step")
        self.publish_scene()
        self.receipts[self.first_id]["poster"]["path"] = str(previous / "reports/assembly-motion/media/02_scimitar/poster.jpg")
        self.save_receipt()
        self.assert_case_failure("media path is not bound")

    def test_declared_origin_prefix_lookalikes_and_traversal_fail_closed(self):
        previous = self.relocate_fixture()
        self.declare_origin(previous)
        scene = self.scenes[self.first_id]
        suffix = "/datasets/assemblies-public-10/originals/" + self.first_id + "/a.step"
        for prefix, phrase in ((str(previous) + "-other", "declared repository origin"),
                               (str(previous) + "/../" + previous.name, "traversal")):
            with self.subTest(prefix=prefix):
                scene["source"]["path"] = prefix + suffix
                self.publish_scene()
                self.assert_case_failure(phrase)

    def test_relative_source_dependency_and_receipt_paths_are_portable(self):
        self.add_unconfirmed_external_reference()
        for case_id in CHECKER.EXPECTED_CASE_IDS:
            scene = self.scenes[case_id]
            scene["source"]["path"] = Path(scene["source"]["path"]).relative_to(self.root).as_posix()
            for dependency in scene["source"]["dependencies"]:
                dependency["path"] = Path(dependency["path"]).relative_to(self.root).as_posix()
            self.publish_scene(case_id, make_receipt=True)
            receipt = self.receipts[case_id]
            receipt["scene_path"] = Path(receipt["scene_path"]).relative_to(self.root).as_posix()
            for key in ("video", "poster", "exploded"):
                receipt[key]["path"] = Path(receipt[key]["path"]).relative_to(self.root).as_posix()
            self.save_receipt(case_id)
        self.relocate_fixture()
        result = self.check()
        self.assertTrue(result["passed"], result)
        self.assertTrue(result["complete"], result)

    def test_invalid_snapshot_origin_configuration_is_returned_as_failure(self):
        (self.root / "datasets/snapshot-origins.json").write_bytes(json_data({
            "schema_version": True, "historical_repository_roots": [str(self.root)],
        }))
        result = self.check()
        self.assertFalse(result["passed"])
        self.assertTrue(all("schema_version" in " ".join(case["errors"]) for case in result["cases"]))

    def test_default_cli_fails_for_missing_case_allow_missing_is_explicit(self):
        self.index["cases"].pop(0)
        self.save_index()
        output = io.StringIO()
        with redirect_stdout(output):
            status = CHECKER.main(["--root", str(self.root), "--ffprobe", str(self.ffprobe)])
        self.assertEqual(status, 1)
        result = json.loads(output.getvalue())
        self.assertFalse(result["complete"])
        self.assertEqual((result["scene_count"], result["video_count"]), (9, 9))
        self.assertEqual(self.first_result(result)["validation_status"], "missing")
        self.assertTrue(self.check(allow_missing=True)["passed"])

    def test_allow_missing_video_still_validates_scene(self):
        row = self.rows[self.first_id]
        for key in ("video_url", "poster_url", "video_receipt_url"):
            row[key] = None
        self.save_index()
        self.assertFalse(self.check()["passed"])
        result = self.check(allow_missing=True)
        self.assertTrue(result["passed"], result)
        first = self.first_result(result)
        self.assertTrue(first["scene_verified"])
        self.assertFalse(first["video_verified"])

    def test_failed_row_missing_scene_is_not_promoted(self):
        row = self.rows[self.first_id]
        row.update(status="failed", scene_url=None, video_url=None, poster_url=None, video_receipt_url=None)
        self.save_index()
        result = self.check(allow_missing=True)
        self.assertTrue(result["passed"], result)
        self.assertEqual(self.first_result(result)["scene_status"], "failed")
        self.assertFalse(result["complete"])

    def test_unknown_duplicate_and_missing_authoritative_case_ids_are_rejected(self):
        original = copy.deepcopy(self.index)
        for bad_id in ("01_unknown", self.index["cases"][1]["id"]):
            with self.subTest(bad_id=bad_id):
                self.index = copy.deepcopy(original)
                self.index["cases"][0]["id"] = bad_id
                self.save_index()
                result = self.check(allow_missing=True)
                self.assertFalse(result["passed"])
                self.assertIn("case ID", " ".join(result["errors"]))
        self.catalog["cases"][0]["id"] = "01_unknown"
        self.save_catalog_collection()
        self.assertFalse(self.check(allow_missing=True)["passed"])

    def test_schema_scope_boolean_and_duplicate_json_keys_are_strict(self):
        original = copy.deepcopy(self.index)
        for key, value in (("schema_version", True), ("local_only", False), ("collision_checked", True), ("scope", "verified assembly")):
            with self.subTest(key=key):
                self.index = copy.deepcopy(original)
                self.index[key] = value
                self.save_index()
                self.assertFalse(self.check(allow_missing=True)["passed"])
        self.index_path.write_bytes(b'{"schema_version":1,"schema_version":1}')
        self.assertIn("Duplicate JSON", " ".join(self.check()["errors"]))
        for data in (b'{"number":NaN}', b'{"number":Infinity}', b'{"number":1e999}'):
            with self.assertRaises(CHECKER.ValidationError):
                CHECKER.parse_json(data, "fixture", 1024)

    def test_changed_source_is_rejected_even_when_media_is_missing(self):
        (self.dataset / ("originals/" + self.first_id + "/b.step")).write_bytes(b"tampered part")
        self.assert_case_failure("source")

    def test_primary_source_identity_and_hash_must_match_catalog_and_scene(self):
        self.scenes[self.first_id]["source"]["sha256"] = "0" * 64
        self.publish_scene()
        self.assert_case_failure("scene primary source SHA256")

    def test_source_collection_provenance_cannot_drop_a_part(self):
        self.scenes[self.first_id]["provenance"]["inputs"].pop()
        self.publish_scene()
        self.assert_case_failure("source collection inputs")

    def test_parent_traversal_and_cross_case_artifact_urls_are_rejected(self):
        row = self.rows[self.first_id]
        original = row["scene_url"]
        for value in ("../../../../etc/passwd", "https://example.invalid/a.json.gz", original + "?x=1",
                      original + "#x", "assembly-motion/scenes/02_scimitar.json.gz"):
            with self.subTest(value=value):
                row["scene_url"] = value
                self.save_index()
                self.assert_case_failure("path" if value.startswith("../") else "URL" if value.startswith("http") or "?" in value or "#" in value else "this case")
        row["scene_url"] = original
        row["original_url"] = "../datasets/assemblies-public-10/originals/02_scimitar/a.step"
        self.save_index()
        self.assert_case_failure("primary source")

    def test_collection_parent_escape_is_not_allowed(self):
        self.collection["files"][1]["local_path"] = "originals/" + self.first_id + "/../../catalog.json"
        self.save_catalog_collection()
        self.assert_case_failure("traversal")

    def test_collection_cannot_duplicate_a_source_with_a_normalized_alias(self):
        record = copy.deepcopy(self.collection["files"][1])
        record["local_path"] = "originals/" + self.first_id + "/./b.step"
        self.collection["files"].append(record)
        self.save_catalog_collection()
        self.assert_case_failure("normalized repository path")

    def test_symlink_sources_and_media_are_rejected(self):
        source = self.dataset / ("originals/" + self.first_id + "/b.step")
        payload = source.read_bytes()
        target = self.root / "source-backup.step"
        target.write_bytes(payload)
        source.unlink()
        source.symlink_to(target)
        self.assert_case_failure("symlink")
        source.unlink()
        source.write_bytes(payload)
        poster = self.media_path("poster.jpg")
        target = self.root / "poster-backup.jpg"
        target.write_bytes(poster.read_bytes())
        poster.unlink()
        poster.symlink_to(target)
        self.assert_case_failure("symlink")

    def test_compressed_and_uncompressed_scene_size_and_sha256_are_required(self):
        row = self.rows[self.first_id]
        original = copy.deepcopy(row)
        for key, value in (("scene_bytes", row["scene_bytes"] + 1), ("scene_sha256", "0" * 64),
                           ("scene_uncompressed_bytes", row["scene_uncompressed_bytes"] + 1),
                           ("scene_content_sha256", "0" * 64), ("scene_sha256", None)):
            with self.subTest(key=key, value=value):
                row.clear()
                row.update(copy.deepcopy(original))
                row[key] = value
                self.save_index()
                self.assert_case_failure("scene")

    def test_gzip_decoding_is_bounded_before_json_parsing(self):
        path = self.scene_path()
        raw = b" " * 8192
        path.write_bytes(gzip.compress(raw, mtime=0))
        row = {"scene_bytes": path.stat().st_size, "scene_sha256": digest(path), "scene_uncompressed_bytes": 1024,
               "scene_content_sha256": hashlib.sha256(raw).hexdigest()}
        with patch.object(CHECKER, "MAX_SCENE_BYTES", 1024), self.assertRaisesRegex(CHECKER.ValidationError, "bounded gzip"):
            CHECKER.load_scene(path, row)

    def test_corrupt_gzip_crc_is_not_a_valid_scene(self):
        path = self.scene_path()
        data = bytearray(path.read_bytes())
        data[-8] ^= 1
        path.write_bytes(data)
        self.rows[self.first_id]["scene_sha256"] = digest(path)
        self.save_index()
        self.assert_case_failure("gzip")

    def test_mesh_dtype_base64_finite_vertices_and_indices_are_checked(self):
        scene = self.scenes[self.first_id]
        original = copy.deepcopy(scene["meshes"][0])
        bad_values = [("vertex_dtype", "float16"), ("index_dtype", "uint16"), ("vertex_count", True),
                      ("vertices", "!" * len(original["vertices"])), ("vertices", original["vertices"][:-4]),
                      ("triangles", packed([[0, 8, 1]] * 12, "<u4")),
                      ("vertices", packed([[float("nan"), 0, 0]] * 8, "<f4")),
                      ("triangles", packed([[0, 0, 1]] * 12, "<u4"))]
        for key, value in bad_values:
            with self.subTest(key=key):
                scene["meshes"][0] = {**copy.deepcopy(original), key: value}
                self.publish_scene()
                self.assert_case_failure("mesh" if key.endswith("dtype") else "vertex_count" if key == "vertex_count" else
                                         "base64" if key == "vertices" and isinstance(value, str) and value.startswith("!") else
                                         "byte" if key == "vertices" and len(value) < len(original["vertices"]) else
                                         "outside" if key == "triangles" and value == bad_values[5][1] else
                                         "finite" if key == "vertices" else "degenerate")

    def test_unique_and_expanded_primitive_budgets_are_enforced(self):
        with patch.object(CHECKER, "MAX_DECODED_BYTES", 64):
            self.assert_case_failure("budget")
        with patch.object(CHECKER, "MAX_PRIMITIVES", 16):
            self.assert_case_failure("instanced primitives")
        with patch.object(CHECKER, "MAX_DEFINITION_PRIMITIVES", 10):
            self.assert_case_failure("triangle_count")

    def test_rigid_matrices_reject_scale_reflection_affine_and_nonfinite_changes(self):
        scene = self.scenes[self.first_id]
        original = copy.deepcopy(scene["instances"][0]["transform"])
        for coordinates, value in (((0, 0), 2), ((0, 0), -1), ((3, 0), 1), ((0, 3), 10 ** 400)):
            with self.subTest(value=value):
                scene["instances"][0]["transform"] = copy.deepcopy(original)
                scene["instances"][0]["transform"][coordinates[0]][coordinates[1]] = value
                self.publish_scene()
                self.assert_case_failure("transform" if value != 10 ** 400 else "floating-point range")

    def test_unique_instances_unknown_mesh_and_unused_mesh_are_rejected(self):
        scene = self.scenes[self.first_id]
        original = copy.deepcopy(scene)
        scene["instances"][1]["id"] = scene["instances"][0]["id"]
        self.publish_scene()
        self.assert_case_failure("unique")
        self.scenes[self.first_id] = copy.deepcopy(original)
        self.scenes[self.first_id]["instances"][0]["mesh_id"] = "unknown"
        self.publish_scene()
        self.assert_case_failure("unknown mesh")
        self.scenes[self.first_id] = copy.deepcopy(original)
        self.scenes[self.first_id]["meshes"].append({**copy.deepcopy(original["meshes"][0]), "id": "unused"})
        self.publish_scene()
        self.assert_case_failure("no source instance")

    def test_duplicate_mesh_ids_are_rejected_before_referencing_instances(self):
        scene = self.scenes[self.first_id]
        scene["meshes"].append(copy.deepcopy(scene["meshes"][0]))
        self.publish_scene()
        self.assert_case_failure("mesh identifiers are not unique")

    def test_motion_covers_every_instance_once_and_uses_complete_intervals(self):
        scene = self.scenes[self.first_id]
        original = copy.deepcopy(scene["motion"])
        for update in (lambda motion: motion["steps"][1]["instance_ids"].append(motion["steps"][0]["instance_ids"][0]),
                       lambda motion: motion["steps"][1].update(instance_ids=["unknown"]),
                       lambda motion: motion["steps"][1].update(start=.7),
                       lambda motion: motion["steps"][0].update(offset=[1, 0, 0]),
                       lambda motion: motion.update(collision_checked=True),
                       lambda motion: motion["phases"][0].update(end_seconds=3)):
            with self.subTest(update=update):
                scene["motion"] = copy.deepcopy(original)
                update(scene["motion"])
                self.publish_scene()
                self.assert_case_failure("motion" if scene["motion"]["steps"][0]["offset"] == [0.0, 0.0, 0.0] else "displacement")

    def test_absent_motion_instance_and_zero_geometry_displacement_do_not_pass(self):
        scene = self.scenes[self.first_id]
        original = copy.deepcopy(scene["motion"])
        scene["motion"]["steps"].pop()
        self.publish_scene()
        self.assert_case_failure("motion.steps")
        scene["motion"] = original
        scene["motion"]["steps"][1]["offset"] = [0, 0, 0]
        self.publish_scene()
        self.assert_case_failure("displacement")

    def test_motion_cannot_leave_a_third_geometric_instance_unassigned(self):
        scene = self.scenes[self.first_id]
        third = copy.deepcopy(scene["instances"][1])
        third.update(id="instance-2", name="Source cube 2", source_label="label-2",
                     bounds=box([5, -1, -1], [7, 1, 1]))
        third["transform"][0][3] = 6
        scene["instances"].append(third)
        scene["bounds"] = box([-1, -1, -1], [7, 1, 1])
        scene["geometry"].update(instance_count=3, triangles=36, covered_faces=18, faces=18, edges=36, solids=3)
        scene["completeness"]["leaf_occurrence_count"] = 3
        self.publish_scene()
        self.assert_case_failure("cover every displayed source instance exactly once")

    def test_motion_code_hash_mismatch_is_rejected(self):
        self.scenes[self.first_id]["provenance"]["motion_code_sha256"] = "0" * 64
        self.publish_scene()
        self.assert_case_failure("motion code")

    def test_geometry_and_completeness_counts_cannot_be_inflated(self):
        scene = self.scenes[self.first_id]
        scene["geometry"]["triangles"] += 1
        self.publish_scene()
        self.assert_case_failure("geometry.triangles")
        scene["geometry"]["triangles"] -= 1
        scene["completeness"]["synthetic_body_groups"] = 2
        self.publish_scene()
        self.assert_case_failure("synthetic_body_groups")

    def test_repeated_subassembly_child_labels_are_distinct_geometric_occurrences(self):
        scene = self.scenes[self.first_id]
        scene["instances"][1]["source_label"] = scene["instances"][0]["source_label"]
        self.publish_scene(make_receipt=True)
        result = self.check()
        self.assertTrue(result["passed"], result)
        self.assertEqual(self.first_result(result)["completeness"]["leaf_occurrence_count"], 2)

    def test_repeated_synthetic_body_groups_keep_complete_body_indices_and_occurrence_counts(self):
        scene = self.scenes[self.first_id]
        scene["meshes"].append({**copy.deepcopy(scene["meshes"][0]), "id": "second-body"})
        scene["instances"][1]["mesh_id"] = "second-body"
        for index, instance in enumerate(scene["instances"], 1):
            instance.update(body_split=True, body_kind="solid", body_index=index, source_label="shared-label")
        for instance in copy.deepcopy(scene["instances"]):
            instance["id"] += "-repeat"
            instance["transform"][1][3] = 3
            instance["bounds"] = box(np.asarray(instance["bounds"]["min"]) + [0, 3, 0],
                                     np.asarray(instance["bounds"]["max"]) + [0, 3, 0])
            scene["instances"].append(instance)
        scene["bounds"] = box([-1, -1, -1], [4, 4, 1])
        scene["geometry"].update(mesh_count=2, instance_count=4, unique_triangles=24, triangles=48,
                                 covered_faces=24, faces=24, edges=48, solids=4)
        scene["completeness"].update(synthetic_body_groups=4, leaf_occurrence_count=2)
        scene["warnings"].append("Source compound bodies are synthetic display groups, not publisher BOM parts")
        scene["motion"] = make_motion(scene)
        self.publish_scene(make_receipt=True)
        self.assertTrue(self.check()["passed"])
        scene["instances"].pop()
        self.publish_scene()
        self.assert_case_failure("inconsistent repetition counts")

    def test_wireframe_partial_status_and_mixed_float32_float64_are_preserved(self):
        scene = self.make_wireframe()
        f64 = copy.deepcopy(scene["meshes"][0])
        points = np.asarray([[0, 0, 0], [1e-10, 0, 0], [1, 0, 0], [1 + 1e-10, 0, 0]], dtype="<f8")
        f64.update(id="tiny-f64", vertex_dtype="float64", float64_promoted=True, vertices=packed(points, "<f8"),
                   vertex_count=4, segments=packed([[0, 1], [2, 3]], "<u4"), segment_count=2,
                   bounds=box(points.min(axis=0), points.max(axis=0)), source_bounds=box(points.min(axis=0), points.max(axis=0)),
                   source_edges=2, covered_edges=2)
        self.assertEqual(np.float32(points[2, 0]), np.float32(points[3, 0]))
        scene["meshes"].append(f64)
        scene["instances"][1].update(mesh_id="tiny-f64", definition_id="tiny-definition",
                                      bounds=box(points.min(axis=0) + [3, 0, 0], points.max(axis=0) + [3, 0, 0]))
        scene["geometry"].update(mesh_count=2, segments=5, unique_segments=5, covered_edges=5, float64_mesh_count=1)
        scene["warnings"].append("Float64 retains all positive edges; GPU and pixel precision can merge tiny features")
        scene["motion"] = make_motion(scene)
        self.publish_scene(make_receipt=True)
        result = self.check()
        self.assertTrue(result["passed"], result)
        first = self.first_result(result)
        self.assertEqual((first["scene_status"], first["display_mode"]), ("partial", "wireframe"))
        self.assertEqual(first["geometry"]["float64_mesh_count"], 1)
        self.assertEqual(first["completeness"]["surface_coverage"], "failed")

    def test_wireframe_cannot_become_ok_or_mix_surface_primitives(self):
        scene = self.make_wireframe()
        scene["scene_status"] = "ok"
        self.publish_scene()
        self.assert_case_failure("wireframe")
        scene["scene_status"] = "partial"
        scene["meshes"][0]["triangle_count"] = 1
        scene["meshes"][0]["triangles"] = packed([[0, 1, 2]], "<u4")
        self.publish_scene()
        self.assert_case_failure("primitive type")

    def test_degenerate_wireframe_segments_are_rejected_without_sampling(self):
        scene = self.make_wireframe()
        scene["meshes"][0]["segments"] = packed([[0, 1], [1, 2], [3, 3]], "<u4")
        self.publish_scene()
        self.assert_case_failure("degenerate segment")

    def test_float32_mesh_extent_uses_declared_storage_precision_not_a_loose_tolerance(self):
        low = np.asarray([-27.0, -60.0, -48.424503326416016], dtype="<f4")
        high = np.asarray([27.0, 60.0, 48.5], dtype="<f4")
        value = {"min": low.tolist(), "max": high.tolist(), "size": (high - low).tolist()}
        with self.assertRaisesRegex(CHECKER.ValidationError, "declared precision"):
            CHECKER.bounds(value, "analytic fixture")
        CHECKER.bounds(value, "Float32 mesh fixture", storage_dtype="<f4")
        value["size"][2] += .001
        with self.assertRaisesRegex(CHECKER.ValidationError, "declared precision"):
            CHECKER.bounds(value, "forged Float32 mesh fixture", storage_dtype="<f4")

    def test_empty_and_point_only_leaves_are_not_counted_as_physical_or_animated_parts(self):
        self.add_non_geometric_leaves()
        self.publish_scene(make_receipt=True)
        result = self.check()
        self.assertTrue(result["passed"], result)
        first = self.first_result(result)
        self.assertEqual(first["geometry"]["instance_count"], 2)
        self.assertEqual(first["non_geometric_leaves"], 2)
        self.assertEqual(first["completeness"]["leaf_occurrence_count"], 4)

    def test_repeated_subassembly_empty_and_point_labels_are_retained_as_occurrences(self):
        scene = self.add_non_geometric_leaves()
        scene["non_geometric_leaves"].append(copy.deepcopy(scene["non_geometric_leaves"][0]))
        point = copy.deepcopy(scene["non_geometric_leaves"][1])
        point["transform"][0][3] = 1
        point["world_points_mm"] = [[1, 0, 0]]
        scene["non_geometric_leaves"].append(point)
        scene["annotations"].append(copy.deepcopy(point))
        scene["completeness"].update(leaf_occurrence_count=6, empty_occurrence_count=2, point_occurrence_count=2)
        self.publish_scene(make_receipt=True)
        result = self.check()
        self.assertTrue(result["passed"], result)
        counts = self.first_result(result)["completeness"]
        self.assertEqual((counts["empty_definition_count"], counts["point_definition_count"]), (1, 1))
        self.assertEqual((counts["empty_occurrence_count"], counts["point_occurrence_count"]), (2, 2))
        self.assertEqual(self.first_result(result)["geometry"]["instance_count"], 2)

    def test_non_geometric_physical_flag_missing_annotation_and_counters_are_rejected(self):
        scene = self.add_non_geometric_leaves()
        original = copy.deepcopy(scene)
        scene["non_geometric_leaves"][0]["physical_part"] = True
        self.publish_scene()
        self.assert_case_failure("physical")
        self.scenes[self.first_id] = copy.deepcopy(original)
        self.scenes[self.first_id]["annotations"] = []
        self.publish_scene()
        self.assert_case_failure("annotations")
        self.scenes[self.first_id] = copy.deepcopy(original)
        self.scenes[self.first_id]["completeness"]["point_occurrence_count"] = 2
        self.publish_scene()
        self.assert_case_failure("point_occurrence_count")

    def test_external_available_registered_but_null_resolution_stays_partial(self):
        self.add_unconfirmed_external_reference()
        self.publish_scene(make_receipt=True)
        result = self.check()
        self.assertTrue(result["passed"], result)
        first = self.first_result(result)
        self.assertEqual((first["scene_status"], first["external_resolution_status"]), ("partial", "load_status_unavailable"))
        self.assertEqual(first["independent_part_registration"], "not_attempted")

    def test_external_resolution_and_scene_status_cannot_be_upgraded(self):
        scene = self.add_unconfirmed_external_reference()
        scene["completeness"]["external_resolution_status"] = "confirmed"
        self.publish_scene()
        self.assert_case_failure("external_resolution_status")
        scene["completeness"]["external_resolution_status"] = "load_status_unavailable"
        scene["scene_status"] = "ok"
        self.publish_scene()
        self.assert_case_failure("upgraded")
        scene["scene_status"] = "partial"
        scene["source"]["external_references"][0]["resolved"] = True
        self.publish_scene()
        self.assert_case_failure("transfer evidence")

    def test_external_dependency_hash_and_collection_binding_are_checked(self):
        scene = self.add_unconfirmed_external_reference()
        scene["source"]["dependencies"][0]["sha256"] = "0" * 64
        self.publish_scene()
        self.assert_case_failure("dependency SHA256")

    def test_index_cannot_promote_completeness_or_source_warnings(self):
        self.add_unconfirmed_external_reference()
        self.publish_scene(make_receipt=True)
        self.rows[self.first_id]["completeness"]["external_resolution_status"] = "confirmed"
        self.save_index()
        self.assert_case_failure("index completeness")

    def test_video_poster_and_exploded_hashes_are_independently_verified(self):
        for filename in ("animation.mp4", "poster.jpg", "exploded.jpg"):
            with self.subTest(filename=filename):
                path = self.media_path(filename)
                original = path.read_bytes()
                data = bytearray(original)
                data[len(data) // 2] ^= 1
                path.write_bytes(data)
                self.assert_case_failure("SHA256")
                path.write_bytes(original)

    def test_receipt_identity_embedded_copy_and_count_type_are_checked(self):
        original = copy.deepcopy(self.receipts[self.first_id])
        for update, phrase in ((lambda receipt: receipt.update(case_id="02_scimitar"), "case_id"),
                               (lambda receipt: receipt.update(displayed_instance_count=3), "displayed_instance_count"),
                               (lambda receipt: receipt["source_geometry"].update(mesh_count=True), "source_geometry"),
                               (lambda receipt: receipt["video"].pop("sha256"), "sha256")):
            with self.subTest(phrase=phrase):
                self.receipts[self.first_id] = copy.deepcopy(original)
                update(self.receipts[self.first_id])
                self.save_receipt()
                self.assert_case_failure(phrase)
        self.receipts[self.first_id] = original
        self.save_receipt()
        self.rows[self.first_id]["video_receipt"]["changed_frames"] += 1
        self.save_index()
        self.assert_case_failure("embedded video receipt")

    def test_motion_receipt_requires_actual_changed_geometry_and_zero_matching_endpoints(self):
        original = copy.deepcopy(self.receipts[self.first_id])
        for update, phrase in ((lambda receipt: receipt.update(changed_frames=0), "changed_frames"),
                               (lambda receipt: receipt["sample_offset_sha256"].update({"215": "f" * 64}), "sample_offset_sha256"),
                               (lambda receipt: receipt["sample_offset_sha256"].update({"48": receipt["sample_offset_sha256"]["0"]}), "sample_offset_sha256"),
                               (lambda receipt: receipt["motion"].update(animated_instance_count=2), "receipt.motion"),
                               (lambda receipt: receipt.update(unique_geometry_offset_states=1), "unique_geometry_offset_states")):
            with self.subTest(phrase=phrase):
                self.receipts[self.first_id] = copy.deepcopy(original)
                update(self.receipts[self.first_id])
                self.save_receipt()
                self.assert_case_failure(phrase)

    def test_historical_renderer_code_hash_is_preserved_not_rejected(self):
        value = "c94a055a4767c902fc905a5ac5dac403d172eacdc32291a64150701158d3d4df"
        self.receipts[self.first_id]["renderer_code_sha256"] = value
        self.save_receipt()
        result = self.check()
        self.assertTrue(result["passed"], result)
        self.assertEqual(self.first_result(result)["renderer_code_sha256"], value)

    def test_actual_ffprobe_not_receipt_controls_codec_size_fps_duration_and_frame_count(self):
        original = copy.deepcopy(self.probe_data)
        mutations = [("codec_name", "hevc", "H264"), ("pix_fmt", "yuv444p", "yuv420p"), ("width", 640, "width"),
                     ("height", 480, "height"), ("avg_frame_rate", "24/1", "12fps"), ("r_frame_rate", "0/0", "frame_rate"),
                     ("nb_read_frames", "215", "216 frames"), ("nb_read_frames", "N/A", "216 frames"),
                     ("nb_frames", "215", "metadata"), ("duration", "17.0", "18 seconds")]
        for key, value, phrase in mutations:
            with self.subTest(key=key, value=value):
                self.probe_data = copy.deepcopy(original)
                self.probe_data["streams"][0][key] = value
                self.assert_case_failure(phrase)
        self.probe_data = original
        self.probe_data["format"]["duration"] = "nan"
        self.assert_case_failure("18 seconds")

    def test_ffprobe_extra_audio_invalid_output_failure_and_timeout_fail_closed(self):
        original = copy.deepcopy(self.probe_data)
        self.probe_data["streams"].append({"codec_type": "audio", "codec_name": "aac"})
        self.assert_case_failure("no audio")
        self.probe_data = original
        for response in (SimpleNamespace(returncode=1, stdout="", stderr="fixture failure"),
                         SimpleNamespace(returncode=0, stdout="not JSON", stderr="")):
            with patch.object(CHECKER.subprocess, "run", return_value=response):
                self.assert_case_failure("ffprobe")
        with patch.object(CHECKER.subprocess, "run", side_effect=CHECKER.subprocess.TimeoutExpired("ffprobe", 60)):
            self.assert_case_failure("ffprobe failed")

    def test_missing_ffprobe_never_silently_trusts_receipts(self):
        with patch.object(CHECKER.shutil, "which", return_value=None):
            result = CHECKER.check_repository(self.root)
        self.assertFalse(result["passed"])
        self.assertIn("ffprobe", " ".join(self.first_result(result)["errors"]))

    def test_poster_image_format_and_dimensions_are_checked_after_hash_binding(self):
        path = self.media_path("poster.jpg")
        Image.new("RGB", (768, 432)).save(path, format="PNG")
        self.publish_scene(make_receipt=True)
        self.assert_case_failure("JPEG")
        Image.new("RGB", (640, 360)).save(path, format="JPEG")
        self.publish_scene(make_receipt=True)
        self.assert_case_failure("768x432")


if __name__ == "__main__":
    unittest.main()
