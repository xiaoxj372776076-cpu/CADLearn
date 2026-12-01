from __future__ import annotations

import contextlib
import copy
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import patch
import zipfile


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("collect_ikea_evidence", ROOT / "tools/collect_ikea_evidence.py")
collector = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(collector)

OBJ = b"o board\nv 0 0 0\nv 1 0 0\nv 0 1 0\ng surface\nf 1 2 3\n"
PDF = b"%PDF-1.4\nfixture only\n"


def archive_bytes(entries: list[tuple[str | zipfile.ZipInfo, bytes]]) -> bytes:
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_STORED) as archive:
        for name, data in entries:
            archive.writestr(name, data)
    return output.getvalue()


def git_blob(data: bytes) -> str:
    return hashlib.sha1(f"blob {len(data)}\0".encode("ascii") + data).hexdigest()


def fixture_catalog() -> tuple[dict, dict[str, bytes]]:
    catalog = json.loads(collector.DEFAULT_CATALOG.read_text(encoding="utf-8"))
    catalog["products"] = [copy.deepcopy(catalog["products"][0])]
    payloads = {}
    for item in catalog["products"][0]["variants"][0]["files"]:
        data = PDF if item["role"] == "author_manual_pdf" else archive_bytes([("mesh.obj", OBJ), ("unexecuted.py", b"raise RuntimeError('never execute')")])
        item["bytes"] = len(data)
        item["git_blob_sha1"] = git_blob(data)
        payloads[item["download_url"]] = data
    return catalog, payloads


class Response(io.BytesIO):
    def __init__(self, data: bytes, url: str, headers: dict | None = None):
        super().__init__(data)
        self.url = url
        self.headers = {"Content-Length": str(len(data))} if headers is None else headers

    def geturl(self) -> str:
        return self.url


class CatalogTests(unittest.TestCase):
    def test_reviewed_plan_has_five_products_and_six_versions(self):
        catalog = json.loads(collector.DEFAULT_CATALOG.read_text(encoding="utf-8"))
        products = collector.selected_products(catalog, [])
        plan = collector.download_plan(products, max_download_bytes=collector.MAX_DOWNLOAD_BYTES)
        self.assertEqual(plan["distinct_products"], 5)
        self.assertEqual(plan["geometry_versions"], 6)
        self.assertEqual(plan["source_files"], 12)
        self.assertEqual(plan["expected_download_bytes"], 47884313)
        self.assertFalse(plan["machine_trajectories"])
        self.assertFalse(plan["network_enabled"])
        for product in products:
            for version in product["variants"]:
                self.assertIsNone(version["counts"]["part_instances"])
                self.assertIsNone(version["counts"]["publisher_obj_files"])
        self.assertEqual(catalog["license"]["pdf_rights_status"], "unverified")

    def test_unknown_product_rejected(self):
        catalog, _ = fixture_catalog()
        with self.assertRaises(ValueError):
            collector.selected_products(catalog, ["not-reviewed"])

    def test_tampered_commit_url_roles_and_counts_rejected(self):
        catalog, _ = fixture_catalog()
        changes = [
            lambda c: c["source"].update(commit="main"),
            lambda c: c["products"][0]["variants"][0]["files"][0].update(download_url="http://127.0.0.1/private"),
            lambda c: c["products"][0]["variants"][0]["files"][0].update(bytes=True),
            lambda c: c["products"][0]["variants"][0]["files"][0].update(git_blob_sha1="invalid"),
            lambda c: c["products"][0]["process"].update(machine_trajectory_available=True),
            lambda c: c["products"].append(copy.deepcopy(c["products"][0])),
        ]
        for change in changes:
            with self.subTest(change=change):
                altered = copy.deepcopy(catalog)
                change(altered)
                with self.assertRaises(ValueError):
                    collector.validate_catalog(altered)

    def test_budget_can_only_be_tightened(self):
        catalog, _ = fixture_catalog()
        products = collector.selected_products(catalog, [])
        for limit in [0, -1, collector.MAX_DOWNLOAD_BYTES + 1, 1]:
            with self.subTest(limit=limit), self.assertRaises(ValueError):
                collector.download_plan(products, max_download_bytes=limit)

    def test_default_cli_is_offline_and_does_not_write(self):
        catalog, _ = fixture_catalog()
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            path = root / "catalog.json"
            path.write_text(json.dumps(catalog), encoding="utf-8")
            before = sorted(root.iterdir())
            output = io.StringIO()
            with patch.object(collector, "open_url", side_effect=AssertionError("network forbidden")), contextlib.redirect_stdout(output):
                result = collector.main(["--catalog", str(path)])
            self.assertEqual(result, 0)
            self.assertEqual(sorted(root.iterdir()), before)
            self.assertEqual(json.loads(output.getvalue())["status"], "dry_run")


class NetworkValidationTests(unittest.TestCase):
    def setUp(self):
        self.catalog, self.payloads = fixture_catalog()
        self.item = self.catalog["products"][0]["variants"][0]["files"][1]
        self.data = self.payloads[self.item["download_url"]]

    def test_verified_pdf_hash_recorded(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "manual.pdf"
            with patch.object(collector, "open_url", return_value=Response(self.data, self.item["download_url"])):
                self.assertEqual(collector.fetch_file(self.item, path), hashlib.sha256(self.data).hexdigest())

    def test_response_variants_rejected(self):
        cases = [
            (self.data, "https://example.com/redirected", {}),
            (self.data, self.item["download_url"], {"Content-Encoding": "gzip"}),
            (self.data, self.item["download_url"], {"Content-Length": "99999"}),
            (self.data[:-1], self.item["download_url"], {}),
            (self.data + b"excess", self.item["download_url"], {}),
            (self.data[:-1] + b"X", self.item["download_url"], {}),
        ]
        for data, url, headers in cases:
            with self.subTest(url=url, size=len(data)), tempfile.TemporaryDirectory() as temporary:
                with patch.object(collector, "open_url", return_value=Response(data, url, headers)), self.assertRaises(ValueError):
                    collector.fetch_file(self.item, Path(temporary) / "manual.pdf")

    def test_redirect_is_blocked_before_following(self):
        with self.assertRaisesRegex(ValueError, "redirect"):
            collector.RejectRedirects().redirect_request(None, None, 302, "Found", {}, "http://127.0.0.1")

    def test_symlink_and_format_are_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            real = root / "real"
            real.write_bytes(self.data)
            link = root / "link"
            link.symlink_to(real)
            with self.assertRaises(ValueError):
                collector.verify_source(link, self.item)
            data = b"not a PDF"
            real.write_bytes(data)
            item = {**self.item, "bytes": len(data), "git_blob_sha1": git_blob(data)}
            with self.assertRaisesRegex(ValueError, "format"):
                collector.verify_source(real, item)


class ArchiveTests(unittest.TestCase):
    def extract(self, data: bytes, *, budget: int = collector.MAX_EXTRACTED_BYTES):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        archive = root / "source.zip"
        archive.write_bytes(data)
        records = collector.extract_objs(archive, root / "extracted", max_bytes=budget)
        return root, records

    def test_only_obj_is_extracted_and_crc_hash_geometry_recorded(self):
        root, records = self.extract(archive_bytes([("sub/board.obj", OBJ), ("never.py", b"raise Exception()"), ("board.mtl", b"map_Kd ../../secret")]))
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["sha256"], hashlib.sha256(OBJ).hexdigest())
        self.assertTrue(records[0]["crc_verified"])
        self.assertEqual(records[0]["geometry"]["vertices"], 3)
        self.assertEqual(records[0]["geometry"]["faces"], 1)
        self.assertEqual(records[0]["geometry"]["object_definitions"], 1)
        self.assertFalse((root / "extracted/never.py").exists())
        self.assertFalse((root / "extracted/board.mtl").exists())

    def test_unsafe_paths_rejected_even_for_unselected_members(self):
        for name in ["../escape.obj", "/absolute.obj", "C:/drive.obj", "back\\slash.obj", "./dot.obj", "double//slash.obj", "bad\x01.obj", "../unselected.txt"]:
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.extract(archive_bytes([(name, OBJ), ("ok.obj", OBJ)]))

    def test_symlink_special_and_mismatched_directory_members_rejected(self):
        for mode in [stat.S_IFLNK, stat.S_IFIFO, stat.S_IFDIR]:
            info = zipfile.ZipInfo("member.obj")
            info.create_system = 3
            info.external_attr = (mode | 0o777) << 16
            with self.subTest(mode=mode), self.assertRaises(ValueError):
                self.extract(archive_bytes([(info, OBJ)]))

    def test_duplicate_normalized_or_casefolded_paths_rejected(self):
        for first, second in [("board.obj", "BOARD.obj"), ("caf\u00e9.obj", "cafe\u0301.obj")]:
            with self.subTest(first=first), self.assertRaises(ValueError):
                self.extract(archive_bytes([(first, OBJ), (second, OBJ)]))

    def test_uncompressed_bytes_member_count_and_empty_geometry_limits(self):
        with self.assertRaisesRegex(ValueError, "extraction budget"):
            self.extract(archive_bytes([("board.obj", OBJ)]), budget=len(OBJ) - 1)
        with patch.object(collector, "MAX_ARCHIVE_MEMBERS", 1), self.assertRaises(ValueError):
            self.extract(archive_bytes([("board.obj", OBJ), ("ignored.txt", b"unused")]))
        with self.assertRaisesRegex(ValueError, "no OBJ"):
            self.extract(archive_bytes([("ignored.txt", b"unused")]))
        with self.assertRaisesRegex(ValueError, "empty"):
            self.extract(archive_bytes([("board.obj", b"# no geometry\n")]))

    def test_crc_corruption_is_detected(self):
        data = archive_bytes([("board.obj", OBJ)])
        corrupted = data.replace(OBJ, OBJ[:-2] + b"4\n", 1)
        self.assertNotEqual(data, corrupted)
        with self.assertRaises(zipfile.BadZipFile):
            self.extract(corrupted)

    def test_invalid_obj_indices_and_nonfinite_vertex_rejected(self):
        for data in [OBJ.replace(b"f 1 2 3", b"f 0 2 3"), OBJ.replace(b"f 1 2 3", b"f 1 2 4"), OBJ.replace(b"f 1 2 3", b"f -4 -2 -1"), OBJ.replace(b"v 0 0 0", b"v nan 0 0")]:
            with self.subTest(data=data), self.assertRaises(ValueError):
                self.extract(archive_bytes([("board.obj", data)]))

    def test_inline_comments_and_negative_indices_are_accepted(self):
        data = OBJ.replace(b"f 1 2 3", b"f -3 -2 -1 # surface")
        _, records = self.extract(archive_bytes([("board.obj", data)]))
        self.assertEqual(records[0]["geometry"]["faces"], 1)


class CollectionTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.catalog, self.payloads = fixture_catalog()
        self.path = self.root / "catalog.json"
        self.path.write_text(json.dumps(self.catalog), encoding="utf-8")
        self.products = collector.selected_products(self.catalog, [])

    def open_response(self, request, *, timeout):
        return Response(self.payloads[request.full_url], request.full_url)

    def collect(self):
        return collector.collect(self.path, self.products, max_download_bytes=collector.MAX_DOWNLOAD_BYTES, max_extracted_bytes=collector.MAX_EXTRACTED_BYTES, delay=0)

    def test_download_receipt_keeps_part_counts_unknown_and_cached_rerun_is_offline(self):
        with patch.object(collector, "open_url", side_effect=self.open_response) as network:
            receipt = self.collect()
        self.assertEqual(network.call_count, 2)
        self.assertEqual(receipt["distinct_products"], 1)
        self.assertEqual(receipt["geometry_versions"], 1)
        self.assertEqual(receipt["new_download_bytes"], sum(map(len, self.payloads.values())))
        version = receipt["products"][0]["variants"][0]
        self.assertEqual(version["counts"]["publisher_obj_files"], 1)
        self.assertEqual(version["counts"]["obj_object_definitions"], 1)
        self.assertIsNone(version["counts"]["part_instances"])
        self.assertIsNone(version["counts"]["unique_part_definitions"])
        obj = self.root / version["obj_members"][0]["local_path"]
        modified = obj.stat().st_mtime_ns
        with patch.object(collector, "open_url", side_effect=AssertionError("cached run must be offline")):
            second = self.collect()
        self.assertEqual(second["new_download_bytes"], 0)
        self.assertEqual(obj.stat().st_mtime_ns, modified)

    def test_second_download_failure_installs_no_originals(self):
        def fail_pdf(request, *, timeout):
            data = self.payloads[request.full_url]
            if request.full_url.endswith(".pdf"):
                data = data[:-1]
            return Response(data, request.full_url, {})

        with patch.object(collector, "open_url", side_effect=fail_pdf), self.assertRaises(ValueError):
            self.collect()
        self.assertFalse((self.root / "originals").exists())
        self.assertFalse((self.root / "collection.json").exists())
        self.assertEqual(sorted(item.name for item in self.root.iterdir()), ["catalog.json"])

    def test_changed_target_fails_before_installing_any_originals(self):
        target = self.root / "originals/lack-30449908/30449908/obj/mesh.obj"
        target.parent.mkdir(parents=True)
        target.write_bytes(b"user changed file")
        with patch.object(collector, "open_url", side_effect=self.open_response), self.assertRaisesRegex(ValueError, "Refusing to replace"):
            self.collect()
        self.assertEqual(target.read_bytes(), b"user changed file")
        self.assertEqual(list((self.root / "originals").rglob("*.zip")), [])
        self.assertEqual(list((self.root / "originals").rglob("*.pdf")), [])
        self.assertFalse((self.root / "collection.json").exists())

    def test_cached_tampering_preserves_prior_receipt(self):
        with patch.object(collector, "open_url", side_effect=self.open_response):
            receipt = self.collect()
        receipt_path = self.root / "collection.json"
        before = receipt_path.read_bytes()
        version = receipt["products"][0]["variants"][0]
        original = self.root / version["files"][1]["local_path"]
        original.write_bytes(b"tampered")
        with patch.object(collector, "open_url", side_effect=AssertionError("cached run must be offline")), self.assertRaises(ValueError):
            self.collect()
        self.assertEqual(original.read_bytes(), b"tampered")
        self.assertEqual(receipt_path.read_bytes(), before)

    def test_symlink_parent_is_rejected(self):
        outside = self.root / "outside"
        outside.mkdir()
        (self.root / "originals").symlink_to(outside, target_is_directory=True)
        with self.assertRaises(ValueError):
            collector.safe_destination(self.root, "originals/lack/file.obj")


if __name__ == "__main__":
    unittest.main()
