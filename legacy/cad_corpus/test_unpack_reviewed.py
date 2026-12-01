"""Offline ZIP extraction tests; fixtures are synthetic, never corpus assets."""

from __future__ import annotations

import hashlib
import io
import json
import stat
import struct
import tempfile
import unittest
import warnings
import zipfile
from pathlib import Path
from unittest.mock import patch

from unpack_reviewed import checked_member, extract_archive


STEP_BYTES = b"ISO-10303-21;\nHEADER;\nENDSEC;\nDATA;\nENDSEC;\nEND-ISO-10303-21;\n"
PDF_BYTES = b"%PDF-1.7\n% synthetic offline test fixture\n%%EOF\n"
DXF_BYTES = b"0\nSECTION\n2\nENTITIES\n0\nENDSEC\n0\nEOF\n"


class CheckedMemberTests(unittest.TestCase):
    @staticmethod
    def entry(name: str, *, size: int = 10, compressed: int = 10,
              mode: int = stat.S_IFREG | 0o644) -> zipfile.ZipInfo:
        result = zipfile.ZipInfo(name)
        result.file_size = size
        result.compress_size = compressed
        result.external_attr = mode << 16
        return result

    def test_safe_nested_and_uppercase_suffix(self) -> None:
        self.assertEqual(checked_member(self.entry("CAD/Part.STEP"), 100, 10), ".step")

    def test_zip_slip_absolute_parent_windows_and_drive_paths(self) -> None:
        for name in ("../part.step", "cad/../part.step", "/part.step", "//host/part.step",
                     "cad\\part.step", "C:/part.step", "C:part.step", "\\\\server\\part.step"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                checked_member(self.entry(name), 100, 10)

    def test_empty_and_current_directory_paths_are_rejected_cleanly(self) -> None:
        for name in ("", ".", "./"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                checked_member(self.entry(name), 100, 10)

    def test_embedded_null_is_rejected(self) -> None:
        entry = self.entry("part.step")
        entry.filename = "part\x00.step"
        with self.assertRaisesRegex(ValueError, "unsafe"):
            checked_member(entry, 100, 10)

    def test_symlink_and_device_members_are_rejected(self) -> None:
        for mode in (stat.S_IFLNK, stat.S_IFCHR, stat.S_IFBLK, stat.S_IFIFO, stat.S_IFSOCK):
            with self.subTest(mode=mode), self.assertRaisesRegex(ValueError, "regular file"):
                checked_member(self.entry("part.step", mode=mode | 0o777), 100, 10)

    def test_encrypted_member_is_rejected(self) -> None:
        entry = self.entry("part.step")
        entry.flag_bits |= 1
        with self.assertRaisesRegex(ValueError, "encrypted"):
            checked_member(entry, 100, 10)

    def test_file_size_budget_and_exact_boundary(self) -> None:
        self.assertEqual(checked_member(self.entry("part.step", size=100), 100, 20), ".step")
        with self.assertRaisesRegex(ValueError, "file budget"):
            checked_member(self.entry("part.step", size=101), 100, 20)

    def test_compression_ratio_budget_and_zero_compressed_size(self) -> None:
        for compressed in (0, 1):
            with self.subTest(compressed=compressed), self.assertRaisesRegex(ValueError, "compression-ratio"):
                checked_member(self.entry("part.step", size=1001, compressed=compressed), 2000, 1000)

    def test_normal_directory_entry_is_not_a_data_file(self) -> None:
        self.assertEqual(checked_member(self.entry("cad/", size=0, compressed=0,
                                                  mode=stat.S_IFDIR | 0o755), 100, 10), "")


class ExtractArchiveTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.source = Path(temporary.name) / "source"
        (self.source / "assets").mkdir(parents=True)

    def archive(self, members: list[tuple[str | zipfile.ZipInfo, bytes]], *,
                name: str = "bundle.zip", compression: int = zipfile.ZIP_DEFLATED) -> dict:
        path = self.source / "assets" / name
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            with zipfile.ZipFile(path, "w", compression=compression) as archive:
                for entry, payload in members:
                    archive.writestr(entry, payload)
        return self.record(path)

    def record(self, path: Path) -> dict:
        data = path.read_bytes()
        return {
            "title": "Synthetic offline test ZIP",
            "status": "downloaded",
            "format": "zip",
            "relative_path": str(path.relative_to(self.source)),
            "sha256": hashlib.sha256(data).hexdigest(),
            "bytes": len(data),
            "source_site": "example.invalid",
            "source_page": "https://example.invalid/product",
            "download_url": "https://example.invalid/bundle.zip",
            "public_download_reviewed": True,
            "training_permission": "unverified",
            "asset_role": "step_model_bundle",
            "pair_id": "synthetic:part",
        }

    def manifest(self) -> list[dict]:
        path = self.source / "extracted_manifest.jsonl"
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]

    def assert_no_partial_files(self) -> None:
        self.assertEqual(list((self.source / "partial").glob("*.extract.part")), [])

    def test_safe_data_and_provenance_are_preserved(self) -> None:
        record = self.archive([("CAD/part.STEP", STEP_BYTES), ("drawings/part.pdf", PDF_BYTES)])
        results = extract_archive(record, self.source)
        self.assertEqual(len(results), 2)
        self.assertEqual({item["format"] for item in results}, {"step", "pdf"})
        for item in results:
            self.assertEqual(item["status"], "extracted")
            self.assertEqual(item["parent_archive_sha256"], record["sha256"])
            self.assertEqual(item["parent_archive_relative_path"], record["relative_path"])
            self.assertEqual(item["pair_id"], record["pair_id"])
            self.assertEqual(item["training_permission"], "unverified")
            path = self.source / item["relative_path"]
            self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), item["sha256"])
            self.assertEqual(path.stat().st_size, item["bytes"])
        self.assertEqual(len(self.manifest()), 2)
        self.assert_no_partial_files()

    def test_only_data_is_extracted_and_scripts_are_never_executed(self) -> None:
        record = self.archive([
            ("run.py", b"raise RuntimeError('Never execute archive code')\n"),
            ("run.sh", b"#!/bin/sh\nexit 42\n"),
            ("nested.zip", b"not a nested archive to inspect"),
            ("README.txt", b"non-CAD file"),
            ("drawing.dxf", DXF_BYTES),
        ])
        with patch("subprocess.run", side_effect=AssertionError("Do not execute code")), \
                patch("urllib.request.urlopen", side_effect=AssertionError("Offline test only")):
            results = extract_archive(record, self.source)
        self.assertEqual([item["archive_member"] for item in results], ["drawing.dxf"])
        self.assertEqual(len(list((self.source / "extracted").iterdir())), 1)

    def test_all_members_are_validated_before_any_extraction(self) -> None:
        record = self.archive([("part.step", STEP_BYTES), ("../run.py", b"unsafe")])
        with self.assertRaisesRegex(ValueError, "unsafe"):
            extract_archive(record, self.source)
        self.assertFalse((self.source / "extracted").exists())
        self.assertEqual(self.manifest(), [])

    def test_real_zip_symlink_is_rejected_before_extraction(self) -> None:
        entry = CheckedMemberTests.entry("alias.step", mode=stat.S_IFLNK | 0o777)
        entry.create_system = 3
        record = self.archive([(entry, b"../../outside.step")])
        with self.assertRaisesRegex(ValueError, "regular file"):
            extract_archive(record, self.source)
        self.assertEqual(self.manifest(), [])

    def test_member_count_includes_unsupported_files(self) -> None:
        record = self.archive([("part.step", STEP_BYTES), ("README.txt", b"readme")])
        with self.assertRaisesRegex(ValueError, "member-count"):
            extract_archive(record, self.source, max_members=1)
        self.assertEqual(self.manifest(), [])

    def test_declared_total_budget_rejects_before_extraction(self) -> None:
        record = self.archive([("one.step", STEP_BYTES), ("two.step", STEP_BYTES + b" ")])
        with self.assertRaisesRegex(ValueError, "total extraction budget"):
            extract_archive(record, self.source, max_total_bytes=len(STEP_BYTES) * 2)
        self.assertFalse((self.source / "extracted").exists())
        self.assertEqual(self.manifest(), [])

    def test_actual_stream_budget_is_checked(self) -> None:
        record = self.archive([("part.step", STEP_BYTES)])
        with patch("unpack_reviewed.zipfile.ZipFile.open", return_value=io.BytesIO(STEP_BYTES * 3)), \
                self.assertRaisesRegex(ValueError, "streamed archive data"):
            extract_archive(record, self.source, max_file_bytes=len(STEP_BYTES) * 2)
        self.assertEqual(self.manifest(), [])
        self.assert_no_partial_files()

    def test_empty_and_incomplete_members_are_rejected(self) -> None:
        for payload in (b"", STEP_BYTES[:-1]):
            with self.subTest(payload_length=len(payload)):
                record = self.archive([("part.step", STEP_BYTES)])
                with patch("unpack_reviewed.zipfile.ZipFile.open", return_value=io.BytesIO(payload)), \
                        self.assertRaisesRegex(ValueError, "empty or incomplete"):
                    extract_archive(record, self.source)
                self.assertEqual(self.manifest(), [])
                self.assert_no_partial_files()

    def test_invalid_step_pdf_and_html_are_rejected(self) -> None:
        cases = (("part.step", b"not step", "STEP"), ("part.pdf", b"not PDF", "PDF"),
                 ("part.step", b"<html>sign in</html>", "HTML"),
                 ("part.pdf", b"<!DOCTYPE HTML><title>challenge</title>", "HTML"))
        for name, payload, reason in cases:
            with self.subTest(name=name, reason=reason):
                record = self.archive([(name, payload)])
                with self.assertRaisesRegex(ValueError, reason):
                    extract_archive(record, self.source)
                self.assertEqual(self.manifest(), [])
                self.assert_no_partial_files()

    def test_parent_archive_sha_is_verified(self) -> None:
        record = self.archive([("part.step", STEP_BYTES)])
        record["sha256"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "archive hash mismatch"):
            extract_archive(record, self.source)
        self.assertEqual(self.manifest(), [])

    def test_crc_corruption_is_rejected_and_partial_file_removed(self) -> None:
        record = self.archive([("part.step", STEP_BYTES)], compression=zipfile.ZIP_STORED)
        path = self.source / record["relative_path"]
        payload = bytearray(path.read_bytes())
        filename_size, extra_size = struct.unpack_from("<HH", payload, 26)
        data_start = 30 + filename_size + extra_size
        payload[data_start + len(STEP_BYTES) - 1] ^= 1
        path.write_bytes(payload)
        record = self.record(path)
        with self.assertRaises(zipfile.BadZipFile):
            extract_archive(record, self.source)
        self.assertEqual(self.manifest(), [])
        self.assert_no_partial_files()

    def test_same_content_members_are_deduplicated(self) -> None:
        record = self.archive([("one.step", STEP_BYTES), ("two.step", STEP_BYTES)])
        results = extract_archive(record, self.source)
        self.assertEqual(len(results), 2)
        self.assertEqual(results[0]["relative_path"], results[1]["relative_path"])
        self.assertEqual(len(list((self.source / "extracted").iterdir())), 1)
        self.assertEqual(len(self.manifest()), 2)

    def test_duplicate_member_names_with_different_content_are_rejected(self) -> None:
        record = self.archive([("part.step", STEP_BYTES), ("part.step", STEP_BYTES + b" ")])
        with self.assertRaisesRegex(ValueError, "duplicate"):
            extract_archive(record, self.source)
        self.assertEqual(self.manifest(), [])

    def test_repeated_run_resumes_without_duplicate_manifest_or_decompression(self) -> None:
        record = self.archive([("part.step", STEP_BYTES)])
        expected = extract_archive(record, self.source)
        with patch("unpack_reviewed.zipfile.ZipFile.open", side_effect=AssertionError("Resume must not decompress")):
            actual = extract_archive(record, self.source)
        self.assertEqual(expected, actual)
        self.assertEqual(len(self.manifest()), 1)

    def test_existing_content_is_reused_across_archives(self) -> None:
        first = self.archive([("one.step", STEP_BYTES)], name="first.zip")
        first_results = extract_archive(first, self.source)
        second = self.archive([("two.step", STEP_BYTES)], name="second.zip")
        second_results = extract_archive(second, self.source)
        self.assertEqual(first_results[0]["relative_path"], second_results[0]["relative_path"])
        self.assertNotEqual(first_results[0]["parent_archive_sha256"], second_results[0]["parent_archive_sha256"])
        self.assertEqual(len(list((self.source / "extracted").iterdir())), 1)
        self.assertEqual(len(self.manifest()), 2)

    def test_tampered_extracted_asset_is_rejected_on_resume(self) -> None:
        record = self.archive([("part.step", STEP_BYTES)])
        results = extract_archive(record, self.source)
        path = self.source / results[0]["relative_path"]
        path.write_bytes(STEP_BYTES[:-1] + b" ")
        with self.assertRaisesRegex(ValueError, "integrity check"):
            extract_archive(record, self.source)
        self.assertEqual(len(self.manifest()), 1)

    def test_missing_extracted_asset_is_rejected_on_resume(self) -> None:
        record = self.archive([("part.step", STEP_BYTES)])
        results = extract_archive(record, self.source)
        (self.source / results[0]["relative_path"]).unlink()
        with self.assertRaisesRegex(ValueError, "integrity check"):
            extract_archive(record, self.source)

    def test_corrupt_content_addressed_destination_is_not_overwritten(self) -> None:
        record = self.archive([("part.step", STEP_BYTES)])
        destination = self.source / "extracted" / (hashlib.sha256(STEP_BYTES).hexdigest() + ".step")
        destination.parent.mkdir()
        destination.write_bytes(b"user-corrupted asset")
        with self.assertRaisesRegex(ValueError, "hash mismatch"):
            extract_archive(record, self.source)
        self.assertEqual(destination.read_bytes(), b"user-corrupted asset")
        self.assertEqual(self.manifest(), [])
        self.assert_no_partial_files()

    def test_tampered_parent_archive_is_rejected_on_resume(self) -> None:
        record = self.archive([("part.step", STEP_BYTES)])
        extract_archive(record, self.source)
        path = self.source / record["relative_path"]
        path.write_bytes(path.read_bytes() + b"tampered")
        with self.assertRaisesRegex(ValueError, "archive hash mismatch"):
            extract_archive(record, self.source)


if __name__ == "__main__":
    unittest.main()
