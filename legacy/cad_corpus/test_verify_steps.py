"""Offline integrity, cache and native-reader tests; generated fixtures are temporary."""

from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from verify_steps import CHECKER_VERSION, GeometryWorker, load_cache, native_geometry, read_step_records, verify_integrity


class StepIntegrityTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name)
        self.payload = b"ISO-10303-21;\nHEADER;ENDSEC;DATA;ENDSEC;\nEND-ISO-10303-21;\n"
        self.path = self.root / "sample.step"
        self.path.write_bytes(self.payload)
        self.sha = hashlib.sha256(self.payload).hexdigest()

    def tearDown(self):
        self.directory.cleanup()

    def test_matching_size_hash_and_markers(self):
        self.assertTrue(verify_integrity(self.path, len(self.payload), self.sha)["verified"])

    def test_wrong_size(self):
        check = verify_integrity(self.path, len(self.payload) + 1, self.sha)
        self.assertFalse(check["verified"])
        self.assertFalse(check["bytes_match"])

    def test_wrong_hash(self):
        check = verify_integrity(self.path, len(self.payload), "0" * 64)
        self.assertFalse(check["verified"])
        self.assertFalse(check["sha256_match"])

    def test_missing_end_marker(self):
        data = b"ISO-10303-21;\nHEADER;ENDSEC;DATA;ENDSEC;"
        self.path.write_bytes(data)
        check = verify_integrity(self.path, len(data), hashlib.sha256(data).hexdigest())
        self.assertFalse(check["verified"])
        self.assertFalse(check["step_end_marker_present"])

    def test_missing_file(self):
        self.assertFalse(verify_integrity(self.root / "missing.step", 1, self.sha)["verified"])

    def test_html_not_step(self):
        data = b"<html>Sign in</html>"
        self.path.write_bytes(data)
        check = verify_integrity(self.path, len(data), hashlib.sha256(data).hexdigest())
        self.assertFalse(check["step_header_present"])
        self.assertFalse(check["verified"])

    def manifest(self, name, records):
        source = self.root / "sources" / "example"
        source.mkdir(parents=True, exist_ok=True)
        (source / name).write_text("\n".join(json.dumps(record) for record in records) + "\n", encoding="utf-8")

    def record(self, **overrides):
        return {"status": "downloaded", "format": "step", "sha256": self.sha, "bytes": len(self.payload), "relative_path": "assets/sample.step", **overrides}

    def test_groups_downloaded_and_extracted_step_by_hash(self):
        self.manifest("manifest.jsonl", [self.record(), self.record(format="pdf"), self.record(status="failed")])
        self.manifest("extracted_manifest.jsonl", [self.record(status="extracted", format="stp")])
        groups, rejected = read_step_records(self.root)
        self.assertEqual(len(groups), 1)
        self.assertEqual(len(groups[self.sha]), 2)
        self.assertEqual(rejected, [])

    def test_rejects_absolute_or_escaping_paths(self):
        self.manifest("manifest.jsonl", [self.record(relative_path="../../../../outside.step"), self.record(relative_path=str(self.path))])
        groups, rejected = read_step_records(self.root)
        self.assertEqual(groups, {})
        self.assertEqual(len(rejected), 2)

    def test_rejects_malformed_manifest_hash(self):
        self.manifest("manifest.jsonl", [self.record(sha256="bad")])
        groups, rejected = read_step_records(self.root)
        self.assertEqual(groups, {})
        self.assertEqual(len(rejected), 1)

    def test_rejects_boolean_byte_count(self):
        self.manifest("manifest.jsonl", [self.record(bytes=True)])
        groups, rejected = read_step_records(self.root)
        self.assertEqual(groups, {})
        self.assertEqual(len(rejected), 1)


class StepCacheTests(unittest.TestCase):
    def test_cache_requires_verified_readable_same_engine(self):
        engine = {"cadquery_ocp": "example", "python": "3.12"}
        base = {"sha256": "a" * 64, "status": "readable", "readable": True, "integrity_verified": True, "checker_version": CHECKER_VERSION, "engine": engine}
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "cache.jsonl"
            records = [base, {**base, "sha256": "b" * 64, "status": "timeout"}, {**base, "sha256": "c" * 64, "engine": {}}, {**base, "sha256": "d" * 64, "integrity_verified": False}]
            path.write_text("\n".join(json.dumps(record) for record in records), encoding="utf-8")
            self.assertEqual(set(load_cache(path, engine)), {"a" * 64})

    def test_cache_does_not_override_new_file_integrity(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "asset.step"
            original = b"ISO-10303-21; END-ISO-10303-21;"
            sha = hashlib.sha256(original).hexdigest()
            path.write_bytes(original)
            self.assertTrue(verify_integrity(path, len(original), sha)["verified"])
            path.write_bytes(original + b"modified")
            self.assertFalse(verify_integrity(path, len(original), sha)["verified"])


class WorkerResultTests(unittest.TestCase):
    def worker(self, directory):
        worker = GeometryWorker(Path(directory), 0.01, 16, 4096)
        worker.process = Mock()
        worker.process.is_alive.return_value = True
        worker.connection = Mock()
        return worker

    def test_timeout_is_not_readable(self):
        with tempfile.TemporaryDirectory() as directory:
            worker = self.worker(directory)
            worker.connection.poll.return_value = False
            result = worker.check(Path(directory) / "asset.step", False)
            self.assertEqual(result["status"], "timeout")
            self.assertIsNone(result["readable"])

    def test_surface_model_is_not_rejected_for_zero_solids(self):
        with tempfile.TemporaryDirectory() as directory:
            worker = self.worker(directory)
            worker.connection.poll.return_value = True
            worker.connection.recv.return_value = {"status": "readable", "readable": True, "solids": 0, "faces": 1}
            result = worker.check(Path(directory) / "surface.step", False)
            self.assertEqual(result["status"], "readable")
            self.assertEqual(result["solids"], 0)

    def test_native_crash_is_not_readable(self):
        with tempfile.TemporaryDirectory() as directory:
            worker = self.worker(directory)
            worker.connection.poll.return_value = True
            worker.connection.recv.side_effect = EOFError("worker exited")
            result = worker.check(Path(directory) / "asset.step", False)
            self.assertEqual(result["status"], "failed")
            self.assertIsNone(result["readable"])


class NativeStepTests(unittest.TestCase):
    def write_shape(self, path, shape):
        from OCP.IFSelect import IFSelect_RetDone
        from OCP.STEPControl import STEPControl_AsIs, STEPControl_Writer

        writer = STEPControl_Writer()
        self.assertEqual(writer.Transfer(shape, STEPControl_AsIs), IFSelect_RetDone)
        self.assertEqual(writer.Write(str(path)), IFSelect_RetDone)

    def test_real_native_box_reader_and_units(self):
        from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "temporary_test_box.step"
            self.write_shape(path, BRepPrimAPI_MakeBox(1, 2, 3).Shape())
            result = native_geometry(str(path), True)
            self.assertEqual(result["status"], "readable")
            self.assertEqual(result["solids"], 1)
            self.assertEqual(result["faces"], 6)
            self.assertAlmostEqual(result["signed_solid_volume_mm3"], 6)
            self.assertEqual(result["import_length_unit"], "mm")
            self.assertTrue(result["shape_valid"])

    def test_real_native_surface_is_readable(self):
        from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
        from OCP.gp import gp_Dir, gp_Pln, gp_Pnt

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "temporary_test_surface.step"
            face = BRepBuilderAPI_MakeFace(gp_Pln(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1)), 0, 10, 0, 10).Shape()
            self.write_shape(path, face)
            result = native_geometry(str(path), False)
            self.assertEqual(result["status"], "readable")
            self.assertEqual(result["solids"], 0)
            self.assertEqual(result["faces"], 1)
            self.assertIsNone(result["signed_solid_volume_mm3"])


if __name__ == "__main__":
    unittest.main()
