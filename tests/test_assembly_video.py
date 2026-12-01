import base64
from copy import deepcopy
import gzip
import importlib.util
import io
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

import numpy as np


SPEC = importlib.util.spec_from_file_location("assembly_video", Path(__file__).resolve().parents[1] / "tools/render_assembly_videos.py")
VIDEO = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = VIDEO
SPEC.loader.exec_module(VIDEO)


def encode(value, dtype):
    return base64.b64encode(np.asarray(value, dtype=dtype).tobytes()).decode("ascii")


def fixture(wireframe=False):
    vertices = [[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0],
                [0, 0, 1], [1, 0, 1], [1, 1, 1], [0, 1, 1]]
    triangles = [[0, 2, 1], [0, 3, 2], [4, 5, 6], [4, 6, 7],
                 [0, 1, 5], [0, 5, 4], [1, 2, 6], [1, 6, 5],
                 [2, 3, 7], [2, 7, 6], [3, 0, 4], [3, 4, 7]]
    segments = [[0, 1], [1, 2], [2, 3], [3, 0], [4, 5], [5, 6],
                [6, 7], [7, 4], [0, 4], [1, 5], [2, 6], [3, 7]]
    mesh = {"id": "cube", "encoding": "base64-le", "vertex_dtype": "float32", "index_dtype": "uint32",
            "vertex_count": len(vertices), "vertices": encode(vertices, "<f4"),
            "triangle_count": 0 if wireframe else len(triangles),
            "triangles": "" if wireframe else encode(triangles, "<u4")}
    if wireframe:
        mesh.update(segment_count=len(segments), segments=encode(segments, "<u4"))
    first, second = np.eye(4), np.eye(4)
    second[0, 3] = 2
    return {"schema_version": 1, "case": {"id": "fixture", "title": "Fixture assembly"},
            "scene_status": "partial" if wireframe else "ok", "display_mode": "wireframe" if wireframe else "surface",
            "source": {"sha256": "0" * 64, "unit": "mm"}, "meshes": [mesh],
            "instances": [{"id": "base", "name": "Base", "mesh_id": "cube", "transform": first.tolist()},
                          {"id": "moving", "name": "Moving", "mesh_id": "cube", "transform": second.tolist()}],
            "warnings": [], "motion": {"kind": "illustrative_explode_assemble", "collision_checked": False,
            "steps": [{"index": 0, "label": "Base", "instance_ids": ["base"], "offset": [0, 0, 0], "start": 0, "end": 0.5},
                      {"index": 1, "label": "Moving", "instance_ids": ["moving"], "offset": [0, 3, 0], "start": 0.5, "end": 1}]}}


def mixed_wire_fixture():
    scene = fixture(True)
    precision_mesh = deepcopy(scene["meshes"][0])
    precision_mesh.update(id="cube64", vertex_dtype="float64")
    vertices = VIDEO.decode_triplets(precision_mesh["vertices"], precision_mesh["vertex_count"], "<f4", "vertices").astype(np.float64)
    vertices[0] = [1.0, 0, 0]
    vertices[1] = [1.0 + 1e-10, 0, 0]
    precision_mesh["vertices"] = encode(vertices, "<f8")
    scene["meshes"].append(precision_mesh)
    scene["instances"][1]["mesh_id"] = "cube64"
    return scene


class AssemblyVideoTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name).resolve()

    def tearDown(self):
        self.temp.cleanup()

    def test_strict_plain_and_gzip_scene_loading(self):
        scene = fixture()
        plain = self.root / "scene.json"
        plain.write_text(json.dumps(scene))
        compressed = self.root / "scene.json.gz"
        compressed.write_bytes(gzip.compress(json.dumps(scene).encode()))
        self.assertEqual(VIDEO.load_scene(plain), scene)
        self.assertEqual(VIDEO.load_scene(compressed), scene)

    def test_json_size_is_checked_before_parse_or_decode(self):
        compressed = self.root / "scene.json.gz"
        compressed.write_bytes(gzip.compress(b"x" * 1000))
        with patch.object(VIDEO, "MAX_JSON_BYTES", 100):
            with self.assertRaises(ValueError):
                VIDEO.load_scene(compressed)
        empty = self.root / "empty.json"
        empty.write_bytes(b"")
        with self.assertRaises(ValueError):
            VIDEO.load_scene(empty)

    def test_duplicate_keys_nonfinite_and_wrong_schema_fail(self):
        path = self.root / "scene.json"
        for value in ('{"schema_version":1,"schema_version":1}', '{"schema_version":1,"x":NaN}', '{"schema_version":2}', '{"schema_version":true}', '[]'):
            path.write_text(value)
            with self.subTest(value=value), self.assertRaises(ValueError):
                VIDEO.load_scene(path)

    def test_camera_is_orthonormal(self):
        right, up, forward = VIDEO.camera_basis()
        matrix = np.asarray([right, up, forward])
        np.testing.assert_allclose(matrix @ matrix.T, np.eye(3), atol=1e-12)

    def test_source_instances_and_every_triangle_are_preserved(self):
        prepared = VIDEO.prepare_scene(fixture(), 640, 360)
        self.assertEqual(prepared.instance_ids, ["base", "moving"])
        self.assertEqual(prepared.unique_triangles, 12)
        self.assertEqual(prepared.expanded_triangles, 24)
        self.assertEqual(prepared.points.shape, (24, 3, 2))
        self.assertEqual(prepared.animated_instance_count, 1)

    def test_all_wire_segments_and_partial_status_are_preserved(self):
        prepared = VIDEO.prepare_scene(fixture(True), 640, 360)
        self.assertEqual(prepared.display_mode, "wireframe")
        self.assertEqual(prepared.unique_segments, 12)
        self.assertEqual(prepared.expanded_segments, 24)
        self.assertEqual(prepared.expanded_triangles, 0)
        self.assertEqual(prepared.points.shape, (24, 2, 2))
        self.assertTrue(any("wireframe" in warning for warning in prepared.warnings))

    def test_float64_wire_edges_preserve_a_float32_collapsed_segment(self):
        scene = mixed_wire_fixture()
        prepared = VIDEO.prepare_scene(scene, 640, 360)
        self.assertEqual(prepared.unique_segments, 24)
        self.assertEqual(prepared.expanded_segments, 24)
        mesh = scene["meshes"][1]
        vertices = VIDEO.decode_triplets(mesh["vertices"], mesh["vertex_count"], "<f8", "vertices")
        self.assertGreater(vertices[1, 0] - vertices[0, 0], 0)
        self.assertEqual(np.float32(vertices[1, 0]), np.float32(vertices[0, 0]))
        mesh.update(vertex_dtype="float32", vertices=encode(vertices, "<f4"))
        with self.assertRaises(ValueError):
            VIDEO.prepare_scene(scene)

    def test_float64_length_nonfinite_and_index_validation(self):
        for mutation in ("length", "nonfinite", "index"):
            scene = mixed_wire_fixture()
            mesh = scene["meshes"][1]
            if mutation == "length":
                mesh["vertices"] = scene["meshes"][0]["vertices"]
            elif mutation == "nonfinite":
                mesh["vertices"] = encode([[float("inf"), 0, 0]] * 8, "<f8")
            else:
                mesh["segments"] = encode([[0, 99]] * 12, "<u4")
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                VIDEO.prepare_scene(scene)

    def test_decoded_float64_byte_budget_is_checked_before_allocation(self):
        scene = mixed_wire_fixture()
        with patch.object(VIDEO, "MAX_DECODED_BYTES", 250), patch.object(VIDEO, "decode_triplets", wraps=VIDEO.decode_triplets) as decoder:
            with self.assertRaises(ValueError):
                VIDEO.prepare_scene(scene)
            self.assertEqual(decoder.call_count, 2)

    def test_wireframe_cannot_claim_complete_surface_or_mix_partial_triangles(self):
        scene = fixture(True)
        scene["scene_status"] = "ok"
        with self.assertRaises(ValueError):
            VIDEO.prepare_scene(scene)
        scene = fixture(True)
        scene["meshes"][0]["triangle_count"] = 1
        with self.assertRaises(ValueError):
            VIDEO.prepare_scene(scene)

    def test_far_world_origin_does_not_destroy_small_local_geometry(self):
        near = fixture()
        far = deepcopy(near)
        for instance in far["instances"]:
            for index in range(3):
                instance["transform"][index][3] += 1e9
        near_prepared, far_prepared = VIDEO.prepare_scene(near), VIDEO.prepare_scene(far)
        np.testing.assert_allclose(near_prepared.points, far_prepared.points, atol=1e-4)
        np.testing.assert_allclose(near_prepared.depths, far_prepared.depths, atol=1e-4)

    def test_whole_exploded_and_final_model_fit_without_cropping(self):
        prepared = VIDEO.prepare_scene(fixture(), 640, 360)
        for progress in (0, 0.5, 1):
            offsets, _, _ = VIDEO.motion_offsets(prepared, progress)
            projected = np.column_stack((offsets @ prepared.right, -(offsets @ prepared.up))) * prepared.scale
            points = prepared.points + projected[prepared.face_instances, None]
            self.assertGreaterEqual(points[..., 0].min(), 32 - 1e-4)
            self.assertLessEqual(points[..., 0].max(), 608 + 1e-4)
            self.assertGreaterEqual(points[..., 1].min(), 80 - 1e-4)
            self.assertLessEqual(points[..., 1].max(), 294 + 1e-4)

    def test_motion_endpoints_and_fixed_reference(self):
        prepared = VIDEO.prepare_scene(fixture())
        start, _, _ = VIDEO.motion_offsets(prepared, 0)
        end, _, _ = VIDEO.motion_offsets(prepared, 1)
        np.testing.assert_array_equal(start, [[0, 0, 0], [0, 3, 0]])
        np.testing.assert_array_equal(end, np.zeros((2, 3)))
        phase, progress, spread = VIDEO.timeline_state(3, 18)
        self.assertEqual(phase, "Exploding view")
        self.assertEqual((progress, spread), (0, 0.5))
        self.assertEqual(VIDEO.timeline_state(16, 18), ("Final assembly", 1, 0))

    def test_rendered_offsets_match_shared_motion_helper(self):
        prepared = VIDEO.prepare_scene(fixture())
        with patch.object(VIDEO, "_rasterize"):
            for seconds in (0, 2, 3, 4, 10, 16, 18):
                image, offsets = VIDEO.render_frame(prepared, seconds)
                expected = VIDEO.offsets_at_time(prepared.motion, seconds)
                np.testing.assert_allclose(offsets, [expected[key] for key in prepared.instance_ids])
                self.assertEqual(image.size, (768, 432))

    def test_invalid_encoding_counts_indices_and_collapsed_geometry_fail(self):
        for mutate in (
            lambda scene: scene["meshes"][0].update(vertex_count=True),
            lambda scene: scene["meshes"][0].update(vertices="bad"),
            lambda scene: scene["meshes"][0].update(triangles=encode([[0, 0, 0]] * 12, "<u4")),
            lambda scene: scene["meshes"][0].update(triangles=encode([[0, 1, 99]] * 12, "<u4")),
            lambda scene: scene["meshes"][0].update(vertices=encode([[float("nan"), 0, 0]] * 8, "<f4")),
        ):
            scene = fixture()
            mutate(scene)
            with self.subTest(mutation=mutate), self.assertRaises(ValueError):
                VIDEO.prepare_scene(scene)

    def test_missing_duplicate_and_unknown_instances_fail(self):
        for mutate in (
            lambda scene: scene["instances"][1].update(mesh_id="missing"),
            lambda scene: scene["instances"][1].update(id="base"),
            lambda scene: scene["motion"]["steps"][1].update(instance_ids=["unknown"]),
            lambda scene: scene["motion"]["steps"][1].update(instance_ids=["base"]),
            lambda scene: scene["motion"]["steps"][1].update(instance_ids=[["moving"]]),
            lambda scene: scene["instances"][1].update(mesh_id=["cube"]),
        ):
            scene = fixture()
            mutate(scene)
            with self.subTest(mutation=mutate), self.assertRaises(ValueError):
                VIDEO.prepare_scene(scene)

    def test_nonrigid_placement_and_bad_motion_intervals_fail(self):
        scene = fixture()
        scene["instances"][1]["transform"][0][0] = 2
        with self.assertRaises(ValueError):
            VIDEO.prepare_scene(scene)
        scene = fixture()
        scene["motion"]["steps"][1]["end"] = 0.5
        with self.assertRaises(ValueError):
            VIDEO.prepare_scene(scene)

    def test_failed_unknown_unsafe_cases_and_budget_fail_closed(self):
        for status in ("failed", "unknown", None):
            scene = fixture()
            scene["scene_status"] = status
            with self.assertRaises(ValueError):
                VIDEO.prepare_scene(scene)
        scene = fixture()
        scene["case"]["id"] = "../outside"
        with self.assertRaises(ValueError):
            VIDEO.prepare_scene(scene)
        with patch.object(VIDEO, "MAX_EXPANDED_TRIANGLES", 20):
            with self.assertRaises(ValueError):
                VIDEO.prepare_scene(fixture())

    def test_triangle_depth_buffer_prefers_nearer_geometry(self):
        points = np.asarray([[[1, 1], [7, 1], [1, 7]]] * 2, dtype=np.float32)
        depths = np.asarray([[0, 0, 0], [1, 1, 1]], dtype=np.float32)
        image = np.zeros((10, 10, 3), dtype=np.uint8)
        zbuffer = np.full((10, 10), -np.inf, dtype=np.float32)
        VIDEO._rasterize_impl(image, zbuffer, points, depths, np.zeros(2, dtype=np.int32),
                              np.zeros((1, 2)), np.zeros(1), np.asarray([[0, 0, 255], [255, 0, 0]], dtype=np.uint8))
        np.testing.assert_array_equal(image[2, 2], [255, 0, 0])

    def test_line_depth_buffer_prefers_nearer_geometry(self):
        points = np.asarray([[[1, 3], [8, 3]]] * 2, dtype=np.float32)
        depths = np.asarray([[0, 0], [1, 1]], dtype=np.float32)
        image = np.zeros((10, 10, 3), dtype=np.uint8)
        zbuffer = np.full((10, 10), -np.inf, dtype=np.float32)
        VIDEO._rasterize_lines_impl(image, zbuffer, points, depths, np.zeros(2, dtype=np.int32),
                                    np.zeros((1, 2)), np.zeros(1), np.asarray([[0, 0, 255], [255, 0, 0]], dtype=np.uint8))
        np.testing.assert_array_equal(image[3, 4], [255, 0, 0])

    def test_settings_are_bounded_and_even(self):
        for values in ((321, 180, 12, 18, 300), (320, 181, 12, 18, 300), (640, 360, True, 18, 300),
                       (640, 360, 12, float("inf"), 300), (640, 360, 12, 18, 0)):
            with self.subTest(values=values), self.assertRaises(ValueError):
                VIDEO.validate_settings(*values)
        VIDEO.validate_settings(640, 360, 8, 18, 240)

    def test_output_alias_existing_file_and_symlink_are_rejected(self):
        source = self.root / "scene.json"
        source.write_text("{}")
        with self.assertRaises(ValueError):
            VIDEO._safe_output(source, source, self.root, True)
        alias = self.root / "alias.mp4"
        alias.symlink_to(source)
        with self.assertRaises(ValueError):
            VIDEO._safe_output(alias, source, self.root, True)
        existing = self.root / "existing.mp4"
        existing.write_bytes(b"existing")
        with self.assertRaises(FileExistsError):
            VIDEO._safe_output(existing, source, self.root, False)

    def test_encoder_failure_is_not_reported_as_success(self):
        process = Mock()
        process.stdin = io.BytesIO()
        process.wait.return_value = 2
        process.poll.return_value = 2
        with patch.object(VIDEO.subprocess, "Popen", return_value=process):
            with self.assertRaises(RuntimeError):
                VIDEO.encode_frames([np.zeros((180, 320, 3), dtype=np.uint8)], self.root / "out.mp4",
                                    "/opt/homebrew/bin/ffmpeg", self.root / "log.txt", 320, 180, 1, 10)
        self.assertTrue(process.stdin.closed)

    def test_encoder_rejects_partial_wrong_size_or_non_rgb_frames(self):
        process = Mock()
        process.stdin = io.BytesIO()
        process.poll.return_value = None
        process.wait.return_value = 0
        with patch.object(VIDEO.subprocess, "Popen", return_value=process):
            with self.assertRaises(ValueError):
                VIDEO.encode_frames([np.zeros((180, 320), dtype=np.uint8)], self.root / "out.mp4",
                                    "/opt/homebrew/bin/ffmpeg", self.root / "log.txt", 320, 180, 1, 10)
        process.kill.assert_called_once_with()
        process.wait.assert_called_once_with(timeout=5)
        self.assertTrue(process.stdin.closed)

    def test_video_probe_checks_real_codec_dimensions_and_count(self):
        stream = {"codec_name": "h264", "pix_fmt": "yuv420p", "width": 640, "height": 360,
                  "nb_read_frames": "144", "avg_frame_rate": "8/1", "duration": "18"}
        result = Mock(returncode=0, stdout=json.dumps({"streams": [stream], "format": {"duration": "18"}}), stderr="")
        with patch.object(VIDEO.subprocess, "run", return_value=result):
            self.assertEqual(VIDEO.verify_video("fixture.mp4", "ffprobe", 640, 360, 8, 144)["frame_count"], 144)
        stream["codec_name"] = "mpeg4"
        result.stdout = json.dumps({"streams": [stream]})
        with patch.object(VIDEO.subprocess, "run", return_value=result):
            with self.assertRaises(RuntimeError):
                VIDEO.verify_video("fixture.mp4", "ffprobe", 640, 360, 8, 144)

    def test_real_small_video_has_all_frames_codec_and_geometry_motion(self):
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg or not Path(ffmpeg).with_name("ffprobe").is_file():
            self.skipTest("Local ffmpeg/ffprobe are not installed")
        source = self.root / "scene.json.gz"
        source.write_bytes(gzip.compress(json.dumps(fixture()).encode()))
        receipt = VIDEO.render_video(source, self.root / "media", width=320, height=180, fps=2, duration=4, timeout=30)
        self.assertEqual(receipt["frame_count"], 8)
        self.assertEqual(receipt["codec"], "h264")
        self.assertEqual(receipt["displayed_instance_count"], 2)
        self.assertEqual(receipt["triangle_count"], 24)
        self.assertGreater(receipt["changed_frames"], 0)
        self.assertTrue(receipt["motion"]["geometry_motion_observed"])
        self.assertEqual(receipt["scene_file_sha256"], VIDEO.digest_file(source))
        self.assertEqual(receipt["video_sha256"], VIDEO.digest_file(self.root / "media" / "animation.mp4"))
        self.assertEqual(receipt["sample_offset_sha256"]["0"], receipt["sample_offset_sha256"]["7"])
        self.assertTrue((self.root / "media" / "poster.jpg").is_file())
        self.assertTrue((self.root / "media" / "receipt.json").is_file())

    def test_real_wireframe_video_retains_edge_counts_and_partial_status(self):
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg or not Path(ffmpeg).with_name("ffprobe").is_file():
            self.skipTest("Local ffmpeg/ffprobe are not installed")
        source = self.root / "wireframe.json"
        source.write_text(json.dumps(mixed_wire_fixture()))
        receipt = VIDEO.render_video(source, self.root / "wireframe-media", width=320, height=180, fps=2, duration=4, timeout=30)
        self.assertEqual(receipt["frame_count"], 8)
        self.assertEqual(receipt["scene_status"], "partial")
        self.assertEqual(receipt["display_mode"], "wireframe")
        self.assertEqual(receipt["triangle_count"], 0)
        self.assertEqual(receipt["segment_count"], 24)
        self.assertEqual(receipt["source_geometry"]["unique_segments"], 24)
        self.assertGreater(receipt["changed_frames"], 0)
        self.assertTrue(any("wireframe" in warning for warning in receipt["warnings"]))


if __name__ == "__main__":
    unittest.main()
