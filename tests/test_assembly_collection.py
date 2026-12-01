"""Offline safety and provenance checks for assembly materialization."""

import hashlib
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock
import zipfile


MODULE_PATH = Path(__file__).resolve().parents[1] / "tools" / "collect_assembly_sources.py"
spec = importlib.util.spec_from_file_location("assembly_collection", MODULE_PATH)
collection = importlib.util.module_from_spec(spec)
spec.loader.exec_module(collection)


class AssemblyCollectionTests(unittest.TestCase):
    def test_path_rejects_escape_and_windows_paths(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in ("../outside", "/absolute", "C:/outside", "a\\b", "", ".", "a\0b"):
                with self.subTest(name=name), self.assertRaises(ValueError):
                    collection.safe_path(root, name)
            self.assertEqual(collection.safe_path(root, "folder/model.step"), root / "folder/model.step")

    def test_symlink_escape_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "root"
            root.mkdir()
            (root / "link").symlink_to(Path(directory), target_is_directory=True)
            with self.assertRaises(ValueError):
                collection.safe_path(root, "link/outside.step")

    def test_verify_size_sha256_and_git_blob(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "model.step"
            data = b"ISO-10303-21;\nEND-ISO-10303-21;\n"
            path.write_bytes(data)
            item = {
                "path": path.name,
                "bytes": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
                "git_blob_sha1": hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest(),
            }
            collection.verify_publisher_file(path, item)
            for field, bad in (("bytes", len(data) + 1), ("sha256", "0" * 64), ("git_blob_sha1", "0" * 40)):
                with self.subTest(field=field), self.assertRaises(ValueError):
                    collection.verify_publisher_file(path, {**item, field: bad})

    def test_existing_changed_original_is_not_overwritten(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "source.step"
            dest = Path(directory) / "original.step"
            source.write_bytes(b"original")
            dest.write_bytes(b"user changes")
            with self.assertRaises(ValueError):
                collection.link_verified(source, dest, hashlib.sha256(b"original").hexdigest())
            self.assertEqual(dest.read_bytes(), b"user changes")

    def test_concurrently_created_original_is_not_overwritten(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "source.step"
            dest = Path(directory) / "original.step"
            source.write_bytes(b"original")

            def concurrent_create(_temporary, destination):
                destination.write_bytes(b"user created during install")
                raise FileExistsError("Target created concurrently")

            with mock.patch.object(collection.os, "link", side_effect=concurrent_create), self.assertRaises(ValueError):
                collection.link_verified(source, dest, hashlib.sha256(b"original").hexdigest())
            self.assertEqual(dest.read_bytes(), b"user created during install")

    def test_original_copy_does_not_share_cache_inode(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "source.step"
            dest = Path(directory) / "original.step"
            source.write_bytes(b"original")
            collection.link_verified(source, dest, hashlib.sha256(b"original").hexdigest())
            self.assertNotEqual(source.stat().st_ino, dest.stat().st_ino)
            dest.write_bytes(b"edited original")
            self.assertEqual(source.read_bytes(), b"original")

    def test_unreviewed_catalog_cannot_download(self):
        case = {"id": "fixture", "files": []}
        with self.assertRaises(ValueError):
            collection.reviewed_assets([case])

    def test_materialized_reference_preserves_path_and_origin(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            data = b"ISO-10303-21;\nEND-ISO-10303-21;\n"
            sha256 = hashlib.sha256(data).hexdigest()
            cache = root / "cache"
            (cache / "assets").mkdir(parents=True)
            cached = cache / "assets" / (sha256 + ".step")
            cached.write_bytes(data)
            url = "https://raw.githubusercontent.com/reviewed/repo/ref/CAD/model.step"
            record = {"status": "downloaded", "download_url": url, "relative_path": "assets/" + cached.name, "sha256": sha256, "bytes": len(data)}
            (cache / "manifest.jsonl").write_text(json.dumps(record) + "\n")
            case = {"id": "fixture", "assembly_path": "CAD/model.step", "files": [{"path": "CAD/model.step", "role": "assembly", "download_url": url, "bytes": len(data)}]}
            result = collection.materialize(root / "catalog.json", [case])
            self.assertFalse(result["failures"])
            self.assertEqual(result["files"][0]["local_path"], "originals/fixture/CAD/model.step")
            self.assertEqual(result["files"][0]["origin"], "publisher_original_file")
            self.assertEqual((root / result["files"][0]["local_path"]).read_bytes(), data)

    def test_zip_resource_fork_is_not_treated_as_a_step(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            cache = root / "cache"
            (cache / "assets").mkdir(parents=True)
            archive = cache / "assets" / "fixture.zip"
            data = b"ISO-10303-21;\nEND-ISO-10303-21;\n"
            with zipfile.ZipFile(archive, "w") as stream:
                stream.writestr("Bike Assembly.stp", data)
                stream.writestr("__MACOSX/._Bike Assembly.stp", b"AppleDouble metadata, not CAD")
            url = "https://raw.githubusercontent.com/reviewed/repo/ref/Bike%20Assembly.stp.zip"
            record = {
                "status": "downloaded", "download_url": url,
                "relative_path": "assets/fixture.zip", "format": "zip",
                "sha256": hashlib.sha256(archive.read_bytes()).hexdigest(),
                "bytes": archive.stat().st_size,
            }
            (cache / "manifest.jsonl").write_text(json.dumps(record) + "\n")
            case = {"id": "fixture", "assembly_path": "Bike Assembly.stp", "files": [{"path": "Bike Assembly.stp.zip", "role": "archive", "download_url": url, "bytes": archive.stat().st_size}]}
            result = collection.materialize(root / "catalog.json", [case])
            self.assertFalse(result["failures"])
            assemblies = [file for file in result["files"] if file["role"] == "assembly"]
            self.assertEqual(len(assemblies), 1)
            self.assertEqual(assemblies[0]["origin"], "publisher_file_in_archive")
            self.assertEqual((root / assemblies[0]["local_path"]).read_bytes(), data)
            self.assertFalse((root / "originals/fixture/__MACOSX").exists())


if __name__ == "__main__":
    unittest.main()
