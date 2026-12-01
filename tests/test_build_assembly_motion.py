import base64
from contextlib import redirect_stderr, redirect_stdout
import gzip
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import struct
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch


SPEC = importlib.util.spec_from_file_location(
    "build_assembly_motion", Path(__file__).resolve().parents[1] / "tools/build_assembly_motion.py"
)
BUILDER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(BUILDER)


class BuildAssemblyMotionTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name).resolve()
        self.base = self.root / "datasets/assemblies-public-10"
        self.case = {
            "id": "01_fixture", "title": "Fixture assembly", "domain": "Fixture",
            "source_url": "https://example.invalid/fixture", "license": "Fixture",
            "assembly_path": "a.step",
        }
        self.records = []
        self.sources = {}
        for filename in ("a.step", "b.step"):
            relative = "originals/01_fixture/" + filename
            path = self.base / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(("fixture-" + filename).encode("ascii"))
            self.sources[filename] = path
            self.records.append({
                "case_id": self.case["id"], "local_path": relative,
                "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                "bytes": path.stat().st_size, "role": "assembly" if filename == "a.step" else "part",
                "status": "materialized",
            })
        self.motion_path = self.root / "src/cadlearn/assembly_motion.py"
        self.motion_path.parent.mkdir(parents=True)
        self.motion_path.write_bytes(b"# fixture motion source\n")
        self.motion_hash = hashlib.sha256(self.motion_path.read_bytes()).hexdigest()
        self.code_hash = "c" * 64
        self.settings = {"max_triangles": 1000, "max_definition_triangles": 1000, "max_instances": 10}
        self.motion_builder = BUILDER.make_motion
        # Any missed mock must fail rather than launch native CAD or a service.
        for target, name, kwargs in (
            (BUILDER.subprocess, "run", {"side_effect": AssertionError("Unmocked subprocess.run")}),
            (BUILDER.subprocess, "Popen", {"side_effect": AssertionError("Unmocked subprocess.Popen")}),
            (BUILDER.os, "kill", {"side_effect": AssertionError("Unmocked os.kill")}),
            (BUILDER, "scene_code_hash", {"return_value": self.code_hash}),
        ):
            guard = patch.object(target, name, **kwargs)
            guard.start()
            self.addCleanup(guard.stop)

    def build(self, *, case=None, records=None, videos=False, motion_hash=None):
        return BUILDER.build_case(
            self.root, case or self.case, self.records if records is None else records,
            self.settings, self.code_hash, 20, videos,
            self.motion_hash if motion_hash is None else motion_hash,
        )

    def scene_fixture(self, source, **overrides):
        vertices = [-1, -1, -1, 1, -1, -1, 1, 1, -1, -1, 1, -1,
                    -1, -1, 1, 1, -1, 1, 1, 1, 1, -1, 1, 1]
        indices = [0, 2, 1, 0, 3, 2, 4, 5, 6, 4, 6, 7, 0, 1, 5, 0, 5, 4,
                   1, 2, 6, 1, 6, 5, 2, 3, 7, 2, 7, 6, 3, 0, 4, 3, 4, 7]
        mesh = {
            "id": "mesh", "encoding": "base64-le", "vertex_dtype": "float32",
            "index_dtype": "uint32", "vertex_count": 8, "triangle_count": 12,
            "vertices": base64.b64encode(struct.pack("<24f", *vertices)).decode(),
            "triangles": base64.b64encode(struct.pack("<36I", *indices)).decode(),
            "bounds": {"min": [-1, -1, -1], "max": [1, 1, 1], "size": [2, 2, 2]},
        }
        instances = []
        for index in range(2):
            matrix = [[1, 0, 0, index * 3], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]]
            instances.append({"id": f"instance-{index}", "name": f"Fixture body {index}",
                              "mesh_id": "mesh", "transform": matrix, "group": "fixture"})
        result = {
            "schema_version": 1, "scene_status": "ok", "display_mode": "surface",
            "source": {"path": str(source), "sha256": BUILDER.digest_file(source), "unit": "mm"},
            "bounds": {"min": [-1, -1, -1], "max": [4, 1, 1], "size": [5, 2, 2]},
            "meshes": [mesh], "instances": instances, "warnings": [], "errors": [],
            "geometry": {"valid": True, "instance_count": 2, "triangles": 24},
            "completeness": {"surface_coverage": "complete", "synthetic_body_groups": 0},
        }
        result.update(overrides)
        return result

    def native_success(self, command, **kwargs):
        self.assertIn("cadlearn.assembly_scene", command)
        source = Path(command[command.index("--input") + 1])
        output = Path(command[command.index("--output") + 1])
        self.assertTrue(source.is_relative_to(self.root))
        self.assertTrue(output.is_relative_to(self.root))
        output.write_bytes(BUILDER.json_bytes(self.scene_fixture(source)))
        return SimpleNamespace(returncode=0)

    def media_fixture(self, command, overrides=None):
        source = Path(command[command.index("--scene") + 1])
        output = Path(command[command.index("--output-dir") + 1])
        self.assertTrue(source.is_relative_to(self.root))
        self.assertTrue(output.is_relative_to(self.root))
        output.mkdir(parents=True, exist_ok=True)
        video, poster = output / "animation.mp4", output / "poster.jpg"
        video.write_bytes(b"fixture video receipt payload")
        poster.write_bytes(b"fixture poster receipt payload")
        receipt = {
            "scene_file_sha256": BUILDER.digest_file(source),
            "video_sha256": BUILDER.digest_file(video), "poster_sha256": BUILDER.digest_file(poster),
            "codec": "h264", "changed_frames": 1,
        }
        receipt.update(overrides or {})
        (output / "receipt.json").write_bytes(BUILDER.json_bytes(receipt))
        return SimpleNamespace(returncode=0)

    def scene_cache(self, case=None):
        case = case or self.case
        (_, record), inputs = BUILDER.verified_inputs(self.root, case, self.records)
        key = hashlib.sha256(BUILDER.json_bytes({
            "primary": {"path": record["local_path"], "sha256": record["sha256"]},
            "inputs": inputs, "settings": self.settings, "code": self.code_hash,
        })).hexdigest()
        return self.root / ".local/assembly-scenes" / (key + ".json")

    def published_scene(self):
        return self.root / "reports/assembly-motion/scenes/01_fixture.json.gz"

    def test_verified_primary_and_all_source_hashes_are_preserved(self):
        (source, record), inputs = BUILDER.verified_inputs(self.root, self.case, self.records)
        self.assertEqual(source, self.sources["a.step"])
        self.assertEqual(record, self.records[0])
        self.assertEqual(inputs, [{"path": item["local_path"], "sha256": item["sha256"]}
                                  for item in self.records])

    def test_switching_primary_with_same_collection_uses_a_different_cache(self):
        second_case = {**self.case, "assembly_path": "b.step"}
        with patch.object(BUILDER.subprocess, "run", side_effect=self.native_success) as worker:
            first = self.build()
            second = self.build(case=second_case)
            repeated = self.build()
        self.assertEqual((first["status"], second["status"], repeated["status"]), ("ok", "ok", "ok"))
        self.assertNotEqual(first["cache_key"], second["cache_key"])
        self.assertEqual(first["cache_key"], repeated["cache_key"])
        self.assertEqual(worker.call_count, 2)
        self.assertEqual(second["source_sha256"], self.records[1]["sha256"])

    def test_source_motion_hash_is_pinned_in_the_published_provenance(self):
        with patch.object(BUILDER.subprocess, "run", side_effect=self.native_success):
            result = self.build()
        scene = json.loads(gzip.decompress(self.published_scene().read_bytes()))
        self.assertEqual(result["status"], "ok")
        self.assertEqual(scene["provenance"]["motion_code_sha256"], self.motion_hash)
        self.assertEqual(scene["provenance"]["inputs"], [{"path": item["local_path"], "sha256": item["sha256"]}
                                                       for item in self.records])
        self.assertFalse(scene["motion"]["collision_checked"])

    def test_default_motion_hash_uses_the_startup_pin(self):
        with patch.object(BUILDER, "MOTION_CODE_SHA256", self.motion_hash), patch.object(BUILDER.subprocess, "run", side_effect=self.native_success):
            result = BUILDER.build_case(
                self.root, self.case, self.records, self.settings, self.code_hash, 20, False
            )
        scene = json.loads(gzip.decompress(self.published_scene().read_bytes()))
        self.assertEqual(result["status"], "ok")
        self.assertEqual(scene["provenance"]["motion_code_sha256"], self.motion_hash)

    def test_changed_motion_source_is_rejected_before_native_generation(self):
        self.motion_path.write_bytes(b"# changed before generation\n")
        with patch.object(BUILDER.subprocess, "run") as worker:
            result = self.build()
        self.assertEqual(result["status"], "failed")
        self.assertIsNone(result["scene_url"])
        self.assertIn("Motion implementation changed", " ".join(result["warnings"]))
        worker.assert_not_called()

    def test_motion_source_changed_during_planning_is_not_published(self):
        def changed_motion(scene):
            motion = self.motion_builder(scene)
            self.motion_path.write_bytes(b"# changed while planning\n")
            return motion

        with patch.object(BUILDER.subprocess, "run", side_effect=self.native_success), patch.object(BUILDER, "make_motion", side_effect=changed_motion):
            result = self.build()
        self.assertEqual(result["status"], "failed")
        self.assertIsNone(result["scene_url"])
        self.assertFalse(self.published_scene().exists())

    def test_motion_change_before_publication_preserves_old_artifact_without_linking_it(self):
        artifact = self.published_scene()
        artifact.parent.mkdir(parents=True)
        artifact.write_bytes(b"previous artifact")
        compress = gzip.compress

        def changed_compress(*args, **kwargs):
            result = compress(*args, **kwargs)
            self.motion_path.write_bytes(b"# changed before publication\n")
            return result

        with patch.object(BUILDER.subprocess, "run", side_effect=self.native_success), patch.object(BUILDER.gzip, "compress", side_effect=changed_compress):
            result = self.build()
        self.assertEqual(result["status"], "failed")
        self.assertIsNone(result["scene_url"])
        self.assertEqual(artifact.read_bytes(), b"previous artifact")

    def test_native_failure_does_not_link_old_scene_or_media(self):
        artifact = self.published_scene()
        artifact.parent.mkdir(parents=True)
        artifact.write_bytes(b"old scene")
        media = self.root / "reports/assembly-motion/media/01_fixture"
        media.mkdir(parents=True)
        (media / "animation.mp4").write_bytes(b"old video")
        (media / "poster.jpg").write_bytes(b"old poster")
        (media / "receipt.json").write_bytes(b"{}")
        with patch.object(BUILDER.subprocess, "run", return_value=SimpleNamespace(returncode=9)):
            result = self.build(videos=True)
        self.assertEqual(result["status"], "failed")
        self.assertIsNone(result["scene_url"])
        self.assertIsNone(result["video_url"])
        self.assertIsNone(result["poster_url"])
        self.assertIn("Scene worker failed", " ".join(result["warnings"]))
        self.assertEqual(artifact.read_bytes(), b"old scene")
        self.assertEqual((media / "animation.mp4").read_bytes(), b"old video")

    def test_native_timeout_is_failed_and_labels_the_scene_timeout(self):
        with patch.object(BUILDER.subprocess, "run", side_effect=BUILDER.subprocess.TimeoutExpired("fixture", 20)):
            result = self.build()
        self.assertEqual(result["status"], "failed")
        self.assertIsNone(result["scene_url"])
        self.assertIn("Scene extraction", " ".join(result["warnings"]))
        self.assertIn("20s", " ".join(result["warnings"]))

    def test_failed_scene_status_and_extraction_errors_are_not_promoted(self):
        def failed_worker(command, **kwargs):
            source = Path(command[command.index("--input") + 1])
            output = Path(command[command.index("--output") + 1])
            output.write_bytes(BUILDER.json_bytes(self.scene_fixture(
                source, scene_status="failed", meshes=[], errors=["fixture coverage failure"]
            )))
            return SimpleNamespace(returncode=0)

        with patch.object(BUILDER.subprocess, "run", side_effect=failed_worker):
            result = self.build()
        self.assertEqual(result["status"], "failed")
        self.assertIsNone(result["scene_url"])
        self.assertIn("fixture coverage failure", " ".join(result["warnings"]))

    def test_scene_primary_hash_mismatch_is_not_published(self):
        output = self.scene_cache()
        output.parent.mkdir(parents=True)
        scene = self.scene_fixture(self.sources["a.step"])
        scene["source"]["sha256"] = "0" * 64
        output.write_bytes(BUILDER.json_bytes(scene))
        with patch.object(BUILDER.subprocess, "run") as worker:
            result = self.build()
        self.assertEqual(result["status"], "failed")
        self.assertIsNone(result["scene_url"])
        self.assertIn("actual primary STEP", " ".join(result["warnings"]))
        worker.assert_not_called()

    def test_planning_error_does_not_publish_a_successful_native_scene(self):
        with patch.object(BUILDER.subprocess, "run", side_effect=self.native_success), patch.object(BUILDER, "make_motion", side_effect=ValueError("fixture planning error")):
            result = self.build()
        self.assertEqual(result["status"], "failed")
        self.assertIsNone(result["scene_url"])
        self.assertFalse(self.published_scene().exists())

    def test_video_failure_preserves_valid_interactive_scene(self):
        def failed_video(command, **kwargs):
            return self.native_success(command, **kwargs) if "cadlearn.assembly_scene" in command else SimpleNamespace(returncode=3)

        with patch.object(BUILDER.subprocess, "run", side_effect=failed_video) as worker:
            result = self.build(videos=True)
        self.assertEqual(result["status"], "ok")
        self.assertIsNotNone(result["scene_url"])
        self.assertIsNone(result["video_url"])
        self.assertEqual(worker.call_count, 2)
        self.assertIn("Video rendering failed", " ".join(result["warnings"]))

    def test_video_timeout_preserves_scene_and_reports_the_video_budget(self):
        def timeout_video(command, **kwargs):
            if "cadlearn.assembly_scene" in command:
                return self.native_success(command, **kwargs)
            raise BUILDER.subprocess.TimeoutExpired("fixture-video", 300)

        with patch.object(BUILDER.subprocess, "run", side_effect=timeout_video):
            result = self.build(videos=True)
        self.assertEqual(result["status"], "ok")
        self.assertIsNotNone(result["scene_url"])
        self.assertIsNone(result["video_url"])
        self.assertIn("Video rendering", " ".join(result["warnings"]))
        self.assertIn("300s", " ".join(result["warnings"]))

    def test_valid_media_receipt_is_attached_to_its_actual_scene(self):
        def successful_worker(command, **kwargs):
            return self.native_success(command, **kwargs) if "cadlearn.assembly_scene" in command else self.media_fixture(command)

        with patch.object(BUILDER.subprocess, "run", side_effect=successful_worker):
            result = self.build(videos=True)
        self.assertEqual(result["status"], "ok")
        self.assertIsNotNone(result["video_url"])
        self.assertIsNotNone(result["poster_url"])
        self.assertEqual(result["video_receipt"]["scene_file_sha256"], result["scene_sha256"])

    def test_wrong_media_hash_codec_or_static_frames_are_not_attached(self):
        for overrides in (
            {"scene_file_sha256": "0" * 64}, {"video_sha256": "0" * 64},
            {"poster_sha256": "0" * 64}, {"codec": "not-h264"}, {"changed_frames": 0},
        ):
            def invalid_media(command, **kwargs):
                return self.native_success(command, **kwargs) if "cadlearn.assembly_scene" in command else self.media_fixture(command, overrides)

            with self.subTest(overrides=overrides), patch.object(BUILDER.subprocess, "run", side_effect=invalid_media):
                result = self.build(videos=True)
            self.assertEqual(result["status"], "ok")
            self.assertIsNotNone(result["scene_url"])
            self.assertIsNone(result["video_url"])
            self.assertIsNone(result["poster_url"])
            self.assertIn("not verified against this scene", " ".join(result["warnings"]))

    def test_modified_source_is_rejected_before_native_generation(self):
        self.sources["a.step"].write_bytes(b"fixture-z.step")
        with patch.object(BUILDER.subprocess, "run") as worker:
            result = self.build()
        self.assertEqual(result["status"], "failed")
        self.assertIsNone(result["scene_url"])
        self.assertIn("collection receipt", " ".join(result["warnings"]))
        worker.assert_not_called()

    def test_empty_nonregular_and_oversized_sources_are_rejected_before_hashing(self):
        kinds = ["empty", "directory", "oversized"]
        if hasattr(os, "mkfifo"):
            kinds.append("fifo")
        for kind in kinds:
            source = self.sources["a.step"].parent / (kind + ".step")
            if kind == "directory":
                source.mkdir()
            elif kind == "fifo":
                os.mkfifo(source)
            else:
                with source.open("wb") as stream:
                    if kind == "oversized":
                        stream.truncate(128 * 1024 * 1024 + 1)
            record = {**self.records[0], "local_path": source.relative_to(self.base).as_posix()}
            case = {**self.case, "assembly_path": source.name}
            with self.subTest(kind=kind), patch.object(BUILDER, "digest_file") as digest:
                with self.assertRaises(ValueError):
                    BUILDER.verified_inputs(self.root, case, [record])
            digest.assert_not_called()

    def test_path_escape_and_external_symlink_are_rejected_before_hashing(self):
        outside = self.root / "outside.step"
        outside.write_bytes(b"outside collection")
        alias = self.sources["a.step"].parent / "alias.step"
        alias.symlink_to(outside)
        for relative in ("../outside.step", alias.relative_to(self.base).as_posix()):
            record = {**self.records[0], "local_path": relative}
            with self.subTest(relative=relative), patch.object(BUILDER, "digest_file") as digest:
                with self.assertRaises(ValueError):
                    BUILDER.verified_inputs(self.root, self.case, [record])
            digest.assert_not_called()

    def test_oversized_cached_scene_is_rejected_before_json_parse(self):
        output = self.scene_cache()
        output.parent.mkdir(parents=True)
        output.write_bytes(b"fixture cache over budget")
        with patch.object(BUILDER, "MAX_SCENE_BYTES", 1), patch.object(BUILDER.json, "loads") as parse, patch.object(BUILDER.subprocess, "run") as worker:
            result = self.build()
        self.assertEqual(result["status"], "failed")
        self.assertIsNone(result["scene_url"])
        parse.assert_not_called()
        worker.assert_not_called()

    def write_catalog(self, cases=None):
        (self.base / "catalog.json").write_bytes(BUILDER.json_bytes({"cases": cases or [self.case]}))
        (self.base / "collection.json").write_bytes(BUILDER.json_bytes({"files": self.records}))

    def test_cli_passes_pinned_startup_motion_hash_to_case_workers(self):
        self.write_catalog()
        pins = []

        def case_worker(root, case, records, settings, code_hash, timeout, videos, motion_hash=None):
            pins.append(motion_hash)
            return {"id": case["id"], "status": "failed", "warnings": [],
                    "scene_url": None, "video_url": None}

        with patch.object(BUILDER, "ROOT", self.root), patch.object(BUILDER, "MOTION_CODE_SHA256", self.motion_hash), patch.object(BUILDER, "build_case", side_effect=case_worker), patch.object(BUILDER, "render_page", return_value=self.root / "reports/assembly-motion.html"), redirect_stdout(io.StringIO()):
            result = BUILDER.main(["--workers", "1"])
        self.assertEqual(result, 0)
        self.assertEqual(pins, [self.motion_hash])
        index = json.loads((self.root / "reports/assembly-motion/index.json").read_bytes())
        self.assertTrue(index["local_only"])
        self.assertFalse(index["collision_checked"])

    def test_cli_rejects_invalid_budgets_unknown_cases_and_unsafe_case_ids(self):
        self.write_catalog()
        arguments = [
            ["--workers", "0"], ["--timeout", "9"], ["--timeout", "nan"],
            ["--max-triangles", "0"], ["--max-triangles", "1500001"],
            ["--max-definition-triangles", "200001"], ["--max-instances", "3001"],
            ["--only", "missing-case"],
        ]
        with patch.object(BUILDER, "ROOT", self.root), patch.object(BUILDER, "MOTION_CODE_SHA256", self.motion_hash):
            for argv in arguments:
                with self.subTest(argv=argv), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as error:
                    BUILDER.main(argv)
                self.assertEqual(error.exception.code, 2)
            self.write_catalog([{**self.case, "id": "../unsafe"}])
            with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as error:
                BUILDER.main([])
            self.assertEqual(error.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
