"""Offline, fixture-only safety checks for restoring the large website STEP."""

from contextlib import redirect_stdout
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import stat
import tempfile
import unittest
from unittest import mock
import warnings
import zipfile


SPEC = importlib.util.spec_from_file_location(
    "prepare_site", Path(__file__).resolve().parents[1] / "tools/prepare_site.py")
PREPARE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(PREPARE)


class PrepareSiteTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name).resolve()
        self.folder = self.root / "datasets/legacy-local/originals"
        self.folder.mkdir(parents=True)
        self.archive = self.folder / "publisher.zip"
        self.target = self.folder / "assembly.step"
        self.collection_path = self.root / "datasets/legacy-local/collection.json"
        self.recipe_path = self.root / PREPARE.DEFAULT_RECIPE
        self.member = "Publisher Assembly.step"
        self.data = b"ISO-10303-21;\nDATA;\n#1=EXAMPLE(1,2,3);\nENDSEC;\nEND-ISO-10303-21;\n"

    def record(self, path, data):
        return {"path": path.relative_to(self.root).as_posix(), "bytes": len(data),
                "sha256": hashlib.sha256(data).hexdigest()}

    def documents(self, archive_data=None):
        archive_record = self.record(self.archive, self.archive.read_bytes() if archive_data is None else archive_data)
        target_record = self.record(self.target, self.data)
        self.document = {"schema_version": 1, "recipes": [
            {"archive": archive_record, "member": self.member, "target": target_record}]}
        self.collection = {"schema_version": 1, "generator": "cadlearn.atlas_inventory", "files": [
            {"local_path": archive_record["path"], "bytes": archive_record["bytes"],
             "sha256": archive_record["sha256"]},
            {"local_path": target_record["path"], "bytes": target_record["bytes"],
             "sha256": target_record["sha256"], "provenance": [
                 {"parent_archive_sha256": archive_record["sha256"], "archive_member": self.member}]}]}
        self.save_collection()

    def save_collection(self):
        raw = (json.dumps(self.collection, sort_keys=True, indent=2) + "\n").encode()
        self.collection_path.write_bytes(raw)
        self.document["collection"] = self.record(self.collection_path, raw)
        self.save_recipe()

    def save_recipe(self):
        self.recipe_path.write_text(json.dumps(self.document), encoding="utf-8")

    def fixture(self, entries=None, compression=zipfile.ZIP_DEFLATED):
        entries = [(self.member, self.data)] if entries is None else entries
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            with zipfile.ZipFile(self.archive, "w", compression=compression) as archive:
                for name, data in entries:
                    archive.writestr(name, data)
        self.documents()

    def call(self, check=False):
        return PREPARE.prepare(self.root, check)

    def assert_failed(self, result):
        self.assertEqual(result["status"], "failed")
        self.assertTrue(result["errors"])
        self.assertEqual(list(self.folder.glob(".cadlearn-prepare-*")), [])

    def test_restore_streams_the_single_recorded_member(self):
        self.fixture(entries=[(self.member, self.data), ("unrelated.py", b"raise RuntimeError('must not run')")])
        opened = []
        original = zipfile.ZipFile.open

        def opening(archive, member, *args, **kwargs):
            opened.append(member.filename if isinstance(member, zipfile.ZipInfo) else member)
            return original(archive, member, *args, **kwargs)

        with mock.patch.object(PREPARE.zipfile.ZipFile, "open", new=opening), \
                mock.patch.object(PREPARE.zipfile.ZipFile, "extractall", side_effect=AssertionError("No bulk extraction")):
            result = self.call()
        self.assertEqual(result["status"], "ok")
        self.assertEqual((result["restored"], result["verified"]), (1, 0))
        self.assertEqual(self.target.read_bytes(), self.data)
        self.assertEqual(opened, [self.member])
        self.assertFalse((self.folder / "unrelated.py").exists())
        self.assertEqual(self.target.stat().st_nlink, 1)
        self.assertEqual(list(self.folder.glob(".cadlearn-prepare-*")), [])

    def test_correct_existing_target_is_idempotent_and_unchanged(self):
        self.fixture()
        self.target.write_bytes(self.data)
        before = self.target.stat()
        with mock.patch.object(PREPARE.zipfile, "ZipFile", side_effect=AssertionError("No extraction needed")):
            result = self.call()
        self.assertEqual(result["status"], "ok")
        self.assertEqual((result["restored"], result["verified"]), (0, 1))
        after = self.target.stat()
        self.assertEqual((before.st_ino, before.st_mtime_ns), (after.st_ino, after.st_mtime_ns))

    def test_check_requires_expanded_target_and_never_writes(self):
        self.fixture()
        before = set(self.folder.iterdir())
        self.assert_failed(self.call(check=True))
        self.assertEqual(set(self.folder.iterdir()), before)
        self.target.write_bytes(self.data)
        result = self.call(check=True)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["mode"], "check")
        self.assertEqual(result["restored"], 0)

    def test_changed_existing_target_is_not_overwritten(self):
        self.fixture()
        changed = b"X" * len(self.data)
        self.target.write_bytes(changed)
        self.assert_failed(self.call())
        self.assertEqual(self.target.read_bytes(), changed)

    def test_existing_directory_is_not_overwritten(self):
        self.fixture()
        self.target.mkdir()
        self.assert_failed(self.call())
        self.assertTrue(self.target.is_dir())

    def test_archive_hash_is_checked_before_accepting_existing_target(self):
        self.fixture()
        self.target.write_bytes(self.data)
        raw = bytearray(self.archive.read_bytes())
        raw[-1] ^= 1
        self.archive.write_bytes(raw)
        self.assert_failed(self.call())
        self.assertEqual(self.target.read_bytes(), self.data)

    def test_bad_zip_is_rejected_even_if_its_recorded_hash_matches(self):
        self.archive.write_bytes(b"not a zip archive")
        self.documents()
        self.assert_failed(self.call())
        self.assertFalse(self.target.exists())

    def test_missing_or_wrong_size_member_is_rejected(self):
        for entries in ([('different.step', self.data)], [(self.member, self.data + b"extra")]):
            with self.subTest(entries=entries):
                self.fixture(entries=entries)
                self.assert_failed(self.call())
                self.assertFalse(self.target.exists())

    def test_member_hash_mismatch_cleans_temporary(self):
        self.fixture(entries=[(self.member, b"X" * len(self.data))])
        self.assert_failed(self.call())
        self.assertFalse(self.target.exists())

    def test_member_crc_mismatch_cleans_temporary(self):
        self.fixture(compression=zipfile.ZIP_STORED)
        raw = bytearray(self.archive.read_bytes())
        with zipfile.ZipFile(self.archive) as archive:
            info = archive.getinfo(self.member)
            offset = info.header_offset + 30 + len(info.filename.encode()) + len(info.extra)
        raw[offset] ^= 1
        self.archive.write_bytes(raw)
        self.documents()
        self.assert_failed(self.call())
        self.assertFalse(self.target.exists())

    def test_duplicate_zip_member_is_rejected(self):
        self.fixture(entries=[(self.member, self.data), (self.member, self.data)])
        self.assert_failed(self.call())
        self.assertFalse(self.target.exists())

    def test_zip_path_escape_is_rejected_without_extracting_anything(self):
        for name in ("../outside.step", "/absolute.step", "C:/outside.step", "folder\\outside.step"):
            with self.subTest(name=name):
                self.fixture(entries=[(self.member, self.data), (name, b"unsafe")])
                self.assert_failed(self.call())
                self.assertFalse(self.target.exists())
        self.assertFalse((self.root.parent / "outside.step").exists())

    def test_zip_symlink_and_special_file_are_rejected(self):
        for mode in (stat.S_IFLNK, stat.S_IFIFO):
            with self.subTest(mode=mode):
                info = zipfile.ZipInfo(self.member)
                info.create_system = 3
                info.external_attr = (mode | 0o600) << 16
                self.fixture(entries=[(info, self.data)])
                self.assert_failed(self.call())
                self.assertFalse(self.target.exists())

    def test_zip_expansion_bomb_is_rejected(self):
        self.data = b"A" * (1024**2)
        self.fixture()
        self.assert_failed(self.call())
        self.assertFalse(self.target.exists())

    def test_declared_byte_budget_and_entry_budget_are_enforced(self):
        self.fixture(entries=[(self.member, self.data), ("other.step", b"other")])
        with mock.patch.object(PREPARE, "MAX_MEMBER_BYTES", len(self.data) - 1):
            self.assert_failed(self.call())
        with mock.patch.object(PREPARE, "MAX_ZIP_ENTRIES", 1):
            self.assert_failed(self.call())
        self.assertFalse(self.target.exists())

    def test_stream_byte_budget_is_enforced_independently(self):
        self.fixture()
        with mock.patch.object(PREPARE.zipfile.ZipFile, "open", return_value=io.BytesIO(self.data + b"extra")):
            self.assert_failed(self.call())
        self.assertFalse(self.target.exists())

    def test_recipe_paths_reject_escape_and_noncanonical_names(self):
        for name in ("../outside.step", "/absolute.step", "C:/outside.step", "a\\b.step",
                     "a//b.step", "a/./b.step", "", ".", "a\0b.step"):
            with self.subTest(name=name):
                self.fixture()
                self.document["recipes"][0]["target"]["path"] = name
                self.save_recipe()
                self.assert_failed(self.call())
                self.assertFalse(self.target.exists())

    def test_recipe_cannot_drift_from_bound_collection(self):
        self.fixture()
        self.document["recipes"][0]["target"]["sha256"] = "0" * 64
        self.save_recipe()
        self.assert_failed(self.call())
        self.fixture()
        self.collection["files"][1]["provenance"][0]["archive_member"] = "different.step"
        self.save_collection()
        self.assert_failed(self.call())
        self.assertFalse(self.target.exists())

    def test_collection_hash_and_duplicate_file_record_are_rejected(self):
        self.fixture()
        self.collection_path.write_bytes(self.collection_path.read_bytes() + b" ")
        self.assert_failed(self.call())
        self.fixture()
        self.collection["files"].append(self.collection["files"][0])
        self.save_collection()
        self.assert_failed(self.call())

    def test_nonfinite_duplicate_json_and_boolean_schema_are_rejected(self):
        for raw in ('{"schema_version":1,"schema_version":1}', '{"schema_version":NaN}',
                    '{"schema_version":1e999}', '{"schema_version":true}'):
            with self.subTest(raw=raw):
                self.fixture()
                self.recipe_path.write_text(raw)
                self.assert_failed(self.call())

    def test_archive_and_target_symlinks_are_not_followed(self):
        self.fixture()
        real_archive = self.archive.with_name("real.zip")
        self.archive.rename(real_archive)
        self.archive.symlink_to(real_archive)
        self.assert_failed(self.call())
        self.archive.unlink()
        real_archive.rename(self.archive)
        outside = self.root / "keep.step"
        outside.write_bytes(b"keep this")
        self.target.symlink_to(outside)
        self.assert_failed(self.call())
        self.assertEqual(outside.read_bytes(), b"keep this")

    def test_symlink_ancestor_and_metadata_symlink_are_rejected(self):
        self.fixture()
        moved = self.folder.with_name("real-originals")
        self.folder.rename(moved)
        self.folder.symlink_to(moved, target_is_directory=True)
        self.assert_failed(self.call())
        self.folder.unlink()
        moved.rename(self.folder)
        real_recipe = self.recipe_path.with_name("real-recipe.json")
        self.recipe_path.rename(real_recipe)
        self.recipe_path.symlink_to(real_recipe)
        self.assert_failed(self.call())

    def test_symlink_repository_root_is_rejected(self):
        self.fixture()
        alias = self.root / "root-alias"
        alias.symlink_to(self.root, target_is_directory=True)
        self.assert_failed(PREPARE.prepare(alias))

    def test_write_failure_cleans_temporary(self):
        self.fixture()
        with mock.patch.object(PREPARE.os, "fsync", side_effect=OSError("simulated flush failure")):
            self.assert_failed(self.call())
        self.assertFalse(self.target.exists())

    def test_archive_changed_during_stream_is_rejected(self):
        self.fixture()

        def changing(_descriptor):
            self.archive.write_bytes(self.archive.read_bytes() + b"changed while reading")

        with mock.patch.object(PREPARE.os, "fsync", side_effect=changing):
            self.assert_failed(self.call())
        self.assertFalse(self.target.exists())

    def test_concurrent_existing_target_is_never_replaced(self):
        for data, expected in ((self.data, "ok"), (b"user created a different original", "failed")):
            with self.subTest(expected=expected):
                self.fixture()

                def concurrent_create(*_args, **_kwargs):
                    self.target.write_bytes(data)
                    raise FileExistsError("Target appeared during publication")

                # The link mock is not present in Python's supports_dir_fd set.
                with mock.patch.object(PREPARE, "_platform_check"), \
                        mock.patch.object(PREPARE.os, "link", side_effect=concurrent_create):
                    result = self.call()
                self.assertEqual(result["status"], expected)
                self.assertEqual(self.target.read_bytes(), data)
                self.assertEqual(list(self.folder.glob(".cadlearn-prepare-*")), [])
                self.target.unlink()

    def test_changed_parent_cannot_redirect_publication(self):
        self.fixture()
        moved = self.folder.with_name("moved-originals")

        def replacing_parent(_descriptor):
            self.folder.rename(moved)
            self.folder.mkdir()

        with mock.patch.object(PREPARE.os, "fsync", side_effect=replacing_parent):
            result = self.call()
        self.assertEqual(result["status"], "failed")
        self.assertFalse(self.target.exists())
        self.assertFalse((moved / self.target.name).exists())
        self.assertEqual(list(moved.glob(".cadlearn-prepare-*")), [])

    def test_cli_emits_machine_json_and_exit_code(self):
        self.fixture()
        for check, expected in ((True, 1), (False, 0), (True, 0)):
            with self.subTest(check=check, expected=expected):
                output = io.StringIO()
                argv = ["--root", str(self.root)] + (["--check"] if check else [])
                with redirect_stdout(output):
                    code = PREPARE.main(argv)
                result = json.loads(output.getvalue())
                self.assertEqual(code, expected)
                self.assertEqual(result["status"], "ok" if expected == 0 else "failed")


if __name__ == "__main__":
    unittest.main()
