from __future__ import annotations

import contextlib
import copy
import hashlib
import io
import json
from pathlib import Path, PurePosixPath
import stat
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import check_ikea_evidence as checker
import collect_ikea_evidence as collector


OBJ = b"o board\nv 0 0 0\nv 1 0 0\nv 0 1 0\ng surface\nf 1 2 3\n"


def git_blob(data: bytes) -> str:
    return hashlib.sha1(f"blob {len(data)}\0".encode("ascii") + data).hexdigest()


def zip_bytes(entries, *, compression=zipfile.ZIP_STORED):
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", compression=compression) as archive:
        for name, data in entries:
            archive.writestr(name, data)
    return output.getvalue()


def snapshot(root):
    records = {}
    for path in root.rglob("*"):
        name = path.relative_to(root).as_posix()
        if path.is_symlink():
            records[name] = ("symlink", str(path.readlink()))
        elif path.is_file():
            records[name] = ("file", path.stat().st_size, collector.sha256_file(path))
        elif path.is_dir():
            records[name] = ("directory",)
    return records


class Response(io.BytesIO):
    def __init__(self, data, url):
        super().__init__(data)
        self.url = url
        self.headers = {"Content-Length": str(len(data))}

    def geturl(self):
        return self.url


class OfflineIkeaCheckerTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="cadlearn-ikea-test-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.base = self.root / checker.COLLECTION
        self.base.mkdir(parents=True)
        self.catalog_path = self.base / "catalog.json"
        self.receipt_path = self.base / "collection.json"
        self.catalog = json.loads(collector.DEFAULT_CATALOG.read_text(encoding="utf-8"))
        self.pins = copy.deepcopy(checker.PINNED_VARIANTS)
        payloads = {}
        for product in self.catalog["products"]:
            for variant in product["variants"]:
                pin = self.pins[product["id"]][variant["id"]]
                obj_name = PurePosixPath(pin["obj_archive"]).stem + ".obj"
                obj = b"# " + variant["id"].encode("ascii") + b"\n" + OBJ
                for item in variant["files"]:
                    if item["role"] == "obj_archive":
                        data = zip_bytes([
                            (obj_name, obj),
                            ("unexecuted.py", b"raise RuntimeError('never execute upstream data')\n"),
                            ("unused.mtl", b"map_Kd ../../unread.png\n"),
                        ])
                        prefix = "archive"
                    else:
                        data = b"%PDF-1.4\nfixture-only " + variant["id"].encode("ascii") + b"\n"
                        prefix = "manual"
                    item["bytes"] = len(data)
                    item["git_blob_sha1"] = git_blob(data)
                    pin[prefix + "_bytes"] = len(data)
                    pin[prefix + "_git_blob_sha1"] = git_blob(data)
                    payloads[item["download_url"]] = data
        self.catalog_path.write_text(json.dumps(self.catalog), encoding="utf-8")

        def open_response(request, *, timeout):
            return Response(payloads[request.full_url], request.full_url)

        with patch.object(collector, "open_url", side_effect=open_response) as requests:
            self.receipt = collector.collect(
                self.catalog_path, self.catalog["products"],
                max_download_bytes=collector.MAX_DOWNLOAD_BYTES,
                max_extracted_bytes=collector.MAX_EXTRACTED_BYTES, delay=0,
            )
        self.assertEqual(requests.call_count, 12)
        self.enterContext(patch.object(checker, "PINNED_VARIANTS", self.pins))

    def version(self, *, receipt=False, product_id="eket-00333947", variant_id="00333947", document=None):
        source = document if document is not None else (self.receipt if receipt else self.catalog)
        product = next(product for product in source["products"] if product["id"] == product_id)
        return next(variant for variant in product["variants"] if variant["id"] == variant_id)

    def product(self, *, receipt=False, product_id="eket-00333947", document=None):
        source = document if document is not None else (self.receipt if receipt else self.catalog)
        return next(product for product in source["products"] if product["id"] == product_id)

    def write_contract(self, catalog=None, receipt=None, *, bind=True):
        catalog = self.catalog if catalog is None else catalog
        receipt = copy.deepcopy(self.receipt if receipt is None else receipt)
        self.catalog_path.write_text(json.dumps(catalog), encoding="utf-8")
        if bind:
            receipt["catalog_sha256"] = collector.sha256_file(self.catalog_path)
        self.receipt_path.write_text(json.dumps(receipt), encoding="utf-8")

    def check(self, **kwargs):
        before = snapshot(self.root)
        extracted_roots = []
        original_extract = collector.extract_objs

        def extract(archive, output_root, **limits):
            self.assertFalse(output_root.resolve().is_relative_to(self.root.resolve()))
            extracted_roots.append(output_root)
            return original_extract(archive, output_root, **limits)

        with patch.object(collector, "open_url", side_effect=AssertionError("network forbidden")) as network, \
                patch.object(checker, "extract_objs", side_effect=extract):
            result = checker.check_collection(self.root, **kwargs)
        network.assert_not_called()
        self.assertEqual(snapshot(self.root), before, "Offline check must not modify any input")
        self.assertTrue(all(not path.exists() for path in extracted_roots), "Temporary extraction must be cleaned")
        for key in ("network_downloads", "source_scripts_executed", "source_files_modified", "factory_execution_validated"):
            self.assertIs(result[key], False)
        return result

    def failed(self, result, message):
        self.assertFalse(result["passed"])
        self.assertTrue(result["errors"])
        self.assertIn(message, "\n".join(error["error"] for error in result["errors"]))

    def fixture_exception(self):
        entry = self.version(receipt=True)["obj_members"][0]
        return {
            "product_id": "eket-00333947", "variant_id": "00333947",
            **{key: entry[key] for key in ("archive_member", "local_path", "bytes", "sha256", "crc32", "parent_archive_sha256")},
        }

    def repin_archive(self, data):
        version = self.version(receipt=True)
        archive = next(item for item in version["files"] if item["role"] == "obj_archive")
        (self.base / archive["local_path"]).write_bytes(data)
        catalog = copy.deepcopy(self.catalog)
        receipt = copy.deepcopy(self.receipt)
        for source, is_receipt in ((catalog, False), (receipt, True)):
            item = next(item for item in self.version(document=source)["files"] if item["role"] == "obj_archive")
            item.update(bytes=len(data), git_blob_sha1=git_blob(data))
            if is_receipt:
                item["sha256"] = hashlib.sha256(data).hexdigest()
        pin = self.pins["eket-00333947"]["00333947"]
        pin.update(archive_bytes=len(data), archive_git_blob_sha1=git_blob(data))
        self.write_contract(catalog, receipt)

    def test_complete_collection_is_offline_read_only_and_rechecks_all_members(self):
        result = self.check()
        self.assertTrue(result["passed"], result["errors"])
        self.assertEqual(result["distinct_products"], 5)
        self.assertEqual(result["geometry_versions"], 6)
        self.assertEqual(result["source_files_verified"], 12)
        self.assertEqual(result["archive_obj_members_verified"], 6)
        self.assertEqual(result["expanded_obj_files_verified"], 6)
        self.assertEqual(result["archive_preserved_originals"], 0)
        self.assertEqual(result["archive_only_originals_absent"], 0)
        total = sum(entry["bytes"] for product in self.receipt["products"] for version in product["variants"] for entry in version["obj_members"])
        self.assertEqual(result["temporary_extraction_bytes"], total)
        self.assertFalse(any(path.name in {"unexecuted.py", "unused.mtl"} for path in self.base.rglob("*")))

    def test_cli_has_no_download_switch_and_reports_verified_counts(self):
        output = io.StringIO()
        before = snapshot(self.root)
        with patch.object(collector, "open_url", side_effect=AssertionError("network forbidden")), contextlib.redirect_stdout(output):
            status = checker.main(["--root", str(self.root)])
        self.assertEqual(status, 0)
        self.assertTrue(json.loads(output.getvalue())["passed"])
        self.assertEqual(snapshot(self.root), before)
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as error:
            checker.main(["--download"])
        self.assertEqual(error.exception.code, 2)

    def test_isolated_cli_bootstraps_only_its_own_tools_directory(self):
        before = snapshot(self.root)
        completed = subprocess.run(
            [sys.executable, "-I", "-S", "-B", str(ROOT / "tools/check_ikea_evidence.py"), "--help"],
            cwd=self.root, capture_output=True, text=True, timeout=30, check=False,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertIn("--max-extracted-bytes", completed.stdout)
        self.assertNotIn("--download", completed.stdout)
        self.assertEqual(snapshot(self.root), before)

    def test_exact_archive_preserved_original_can_be_missing_without_recovery(self):
        exception = self.fixture_exception()
        path = self.base / exception["local_path"]
        path.unlink()
        with patch.object(checker, "ARCHIVE_PRESERVED_ORIGINAL", exception):
            result = self.check()
        self.assertTrue(result["passed"], result["errors"])
        self.assertEqual(result["archive_preserved_originals"], 1)
        self.assertEqual(result["archive_only_originals_absent"], 1)
        self.assertEqual(result["expanded_obj_files_verified"], 5)
        self.assertFalse(path.exists(), "Checker must not restore the archive-only original")

    def test_archive_exception_is_counted_when_original_is_also_present(self):
        with patch.object(checker, "ARCHIVE_PRESERVED_ORIGINAL", self.fixture_exception()):
            result = self.check()
        self.assertTrue(result["passed"], result["errors"])
        self.assertEqual(result["archive_preserved_originals"], 1)
        self.assertEqual(result["archive_only_originals_absent"], 0)
        self.assertEqual(result["expanded_obj_files_verified"], 6)

    def test_tiny_same_named_eket_obj_does_not_receive_real_large_obj_exception(self):
        entry = self.version(receipt=True)["obj_members"][0]
        self.assertEqual(entry["local_path"], checker.ARCHIVE_PRESERVED_ORIGINAL["local_path"])
        self.assertNotEqual(entry["sha256"], checker.ARCHIVE_PRESERVED_ORIGINAL["sha256"])
        (self.base / entry["local_path"]).unlink()
        self.failed(self.check(), "Required small expanded OBJ is missing")

    def test_each_missing_small_obj_fails_even_when_other_exception_is_available(self):
        exception = self.fixture_exception()
        with patch.object(checker, "ARCHIVE_PRESERVED_ORIGINAL", exception):
            for product in self.receipt["products"]:
                for version in product["variants"]:
                    entry = version["obj_members"][0]
                    if entry["local_path"] == exception["local_path"]:
                        continue
                    path = self.base / entry["local_path"]
                    data = path.read_bytes()
                    with self.subTest(path=entry["local_path"]):
                        path.unlink()
                        self.failed(self.check(), "Required small expanded OBJ is missing")
                        path.write_bytes(data)

    def test_present_exception_original_must_still_match_size_and_sha(self):
        exception = self.fixture_exception()
        path = self.base / exception["local_path"]
        original = path.read_bytes()
        for corrupted, message in ((original[:-1], "type/size"), (original[:-1] + b"X", "SHA-256")):
            with self.subTest(message=message), patch.object(checker, "ARCHIVE_PRESERVED_ORIGINAL", exception):
                path.write_bytes(corrupted)
                self.failed(self.check(), message)
        path.write_bytes(original)

    def test_exception_requires_every_exact_pin(self):
        entry = self.version(receipt=True)["obj_members"][0]
        exact = self.fixture_exception()
        with patch.object(checker, "ARCHIVE_PRESERVED_ORIGINAL", exact):
            self.assertTrue(checker.archive_only_exception("eket-00333947", "00333947", entry, entry["parent_archive_sha256"]))
            for key in ("archive_member", "local_path", "bytes", "sha256", "crc32"):
                changed = copy.deepcopy(entry)
                changed[key] = changed[key] + 1 if key == "bytes" else str(changed[key]) + "changed"
                with self.subTest(key=key):
                    self.assertFalse(checker.archive_only_exception("eket-00333947", "00333947", changed, entry["parent_archive_sha256"]))
            self.assertFalse(checker.archive_only_exception("other-product", "00333947", entry, entry["parent_archive_sha256"]))
            self.assertFalse(checker.archive_only_exception("eket-00333947", "other-version", entry, entry["parent_archive_sha256"]))
            self.assertFalse(checker.archive_only_exception("eket-00333947", "00333947", entry, "0" * 64))

    def test_missing_archive_or_pdf_fails_and_never_redownloads(self):
        for item in self.version(receipt=True)["files"]:
            path = self.base / item["local_path"]
            original = path.read_bytes()
            with self.subTest(role=item["role"]):
                path.unlink()
                self.failed(self.check(), "byte size mismatch")
                path.write_bytes(original)

    def test_corrupted_source_bytes_and_git_blob_are_detected(self):
        for item in self.version(receipt=True)["files"]:
            path = self.base / item["local_path"]
            original = path.read_bytes()
            with self.subTest(role=item["role"]):
                path.write_bytes(original[:-1] + b"X")
                self.failed(self.check(), "Git blob mismatch")
                path.write_bytes(original[:-1])
                self.failed(self.check(), "byte size mismatch")
                path.write_bytes(original)

    def test_receipt_sha_changes_are_rejected_with_intact_sources(self):
        receipt = copy.deepcopy(self.receipt)
        self.version(document=receipt)["files"][0]["sha256"] = "0" * 64
        self.write_contract(receipt=receipt)
        self.failed(self.check(), "Source SHA-256 differs")

    def test_fixed_source_pins_reject_simultaneous_catalog_receipt_tampering(self):
        cases = {
            "size": ("bytes", 999),
            "blob": ("git_blob_sha1", "0" * 40),
            "path": ("source_path", "Dataset/other/obj/other.zip"),
        }
        for label, (key, value) in cases.items():
            catalog, receipt = copy.deepcopy(self.catalog), copy.deepcopy(self.receipt)
            for document in (catalog, receipt):
                self.version(document=document)["files"][0][key] = value
            with self.subTest(label=label):
                self.write_contract(catalog, receipt)
                self.failed(self.check(), "fixed Git blob pin" if key != "source_path" else "Download URL")

    def test_source_identity_commit_tree_url_and_catalog_digest_are_bound(self):
        cases = [
            ("repository", lambda c, r: c["source"].update(repository="other/repository"), "Unsupported catalog/repository"),
            ("commit", lambda c, r: c["source"].update(commit="main"), "reviewed fixed commit"),
            ("tree", lambda c, r: c["source"].update(git_tree_sha1="0" * 40), "Git tree"),
            ("source URL", lambda c, r: c["source"].update(url="https://example.com"), "source URL"),
            ("download URL", lambda c, r: self.version(document=c)["files"][0].update(download_url="https://example.com/model.zip"), "Download URL"),
            ("receipt commit", lambda c, r: r.update(source_commit="main"), "bound"),
            ("receipt catalog", lambda c, r: r.update(catalog_sha256="0" * 64), "bound"),
            ("product URL", lambda c, r: self.product(document=c).update(source_url="https://example.com"), "pinned official directory"),
        ]
        for label, change, message in cases:
            catalog, receipt = copy.deepcopy(self.catalog), copy.deepcopy(self.receipt)
            change(catalog, receipt)
            with self.subTest(label=label):
                self.write_contract(catalog, receipt, bind=label != "receipt catalog")
                self.failed(self.check(), message)

    def test_product_variant_article_and_manual_identity_cannot_be_reassigned(self):
        cases = [
            ("missing product", lambda c, r: r["products"].pop(), "five pinned products"),
            ("duplicate product", lambda c, r: r["products"].append(copy.deepcopy(r["products"][0])), "Duplicate collected product"),
            ("missing version", lambda c, r: self.product(document=r)["variants"].clear(), "version IDs"),
            ("duplicate version", lambda c, r: self.product(document=r)["variants"].append(copy.deepcopy(self.version(document=r))), "Duplicate collected version"),
            ("article", lambda c, r: self.version(document=r).update(article_number="other"), "Article number"),
            ("manual", lambda c, r: self.version(document=r).update(manual_document="other"), "Manual document"),
            ("version ID", lambda c, r: self.version(document=r).update(id="other"), "version IDs"),
            ("status", lambda c, r: self.version(document=r).update(status="unverified"), "verified source pair"),
            ("local source", lambda c, r: self.version(document=r)["files"][0].update(local_path="originals/other/source.zip"), "another product/version"),
        ]
        for label, change, message in cases:
            catalog, receipt = copy.deepcopy(self.catalog), copy.deepcopy(self.receipt)
            change(catalog, receipt)
            with self.subTest(label=label):
                self.write_contract(catalog, receipt)
                self.failed(self.check(), message)

    def test_json_duplicate_keys_nonfinite_and_oversized_inputs_are_rejected(self):
        original = self.receipt_path.read_bytes()
        cases = [
            (b'{"schema_version":1,"schema_version":1}', "Duplicate JSON"),
            (b'{"schema_version":NaN}', "Non-finite JSON constant"),
            (b'{"schema_version":Infinity}', "Non-finite JSON constant"),
            (b'{"schema_version":1e999}', "Non-finite JSON exponent"),
            (b" " * (checker.MAX_JSON_BYTES + 1), "byte budget"),
            (b"", "byte budget"),
        ]
        for data, message in cases:
            with self.subTest(message=message):
                self.receipt_path.write_bytes(data)
                self.failed(self.check(), message)
        self.receipt_path.write_bytes(original)

    def test_booleans_do_not_pass_integer_or_geometry_identity_checks(self):
        cases = [
            ("catalog schema", lambda c, r: c.update(schema_version=True), "schema version"),
            ("receipt schema", lambda c, r: r.update(schema_version=True), "receipt schema"),
            ("product count", lambda c, r: r.update(distinct_products=True), "product count"),
            ("geometry version count", lambda c, r: r.update(geometry_versions=True), "six geometry"),
            ("faces", lambda c, r: self.version(document=r)["obj_members"][0]["geometry"].update(faces=True), "geometry differs"),
            ("CRC marker", lambda c, r: self.version(document=r)["obj_members"][0].update(crc_verified=1), "crc_verified differs"),
            ("counts", lambda c, r: self.version(document=r)["counts"].update(publisher_obj_files=True), "counts/status"),
        ]
        for label, change, message in cases:
            catalog, receipt = copy.deepcopy(self.catalog), copy.deepcopy(self.receipt)
            change(catalog, receipt)
            with self.subTest(label=label):
                self.write_contract(catalog, receipt)
                self.failed(self.check(), message)

    def test_process_evidence_cannot_be_promoted_to_trajectories_or_factory_certification(self):
        cases = [
            ("receipt trajectory", lambda c, r: r.update(machine_trajectories=True), "promoted"),
            ("receipt kind", lambda c, r: r.update(process_kind="certified_execution"), "promoted"),
            ("product trajectory", lambda c, r: self.product(document=c)["process"].update(machine_trajectory_available=True), "author manuals"),
            ("factory certification", lambda c, r: self.product(document=c)["process"].update(factory_execution_validated=True), "author manuals"),
            ("receipt process", lambda c, r: self.product(document=r)["process"].update(factory_execution_validated=True), "process/rights"),
            ("verified part count", lambda c, r: self.version(document=r)["counts"].update(part_instances=1), "OBJ labels"),
            ("verified definition count", lambda c, r: self.version(document=r)["counts"].update(unique_part_definitions=1), "OBJ labels"),
        ]
        for label, change, message in cases:
            catalog, receipt = copy.deepcopy(self.catalog), copy.deepcopy(self.receipt)
            change(catalog, receipt)
            with self.subTest(label=label):
                self.write_contract(catalog, receipt)
                self.failed(self.check(), message)

    def test_obj_member_sha_crc_geometry_and_parent_binding_are_rechecked(self):
        values = {
            "sha256": "0" * 64,
            "crc32": "00000000",
            "bytes": 999,
            "crc_verified": False,
            "relative_path": "other.obj",
            "geometry": {"vertices": 0},
            "source_commit": "main",
            "source_url": "https://example.com/archive.zip",
            "parent_archive_sha256": "0" * 64,
            "origin": "generated",
            "local_path": "originals/other/obj/other.obj",
        }
        for key, value in values.items():
            receipt = copy.deepcopy(self.receipt)
            self.version(document=receipt)["obj_members"][0][key] = value
            with self.subTest(key=key):
                self.write_contract(receipt=receipt)
                message = "parent archive/source" if key in {"source_commit", "source_url", "parent_archive_sha256", "origin"} else "OBJ local path" if key == "local_path" else key + " differs"
                self.failed(self.check(), message)

    def test_duplicate_missing_and_unsafe_declared_member_names_are_rejected(self):
        cases = [
            ("duplicate", lambda entries: entries.append(copy.deepcopy(entries[0])), "Duplicate declared"),
            ("empty", lambda entries: entries.clear(), "declared OBJ member set"),
            ("renamed", lambda entries: entries[0].update(archive_member="other.obj"), "member IDs"),
            ("traversal", lambda entries: entries[0].update(archive_member="../outside.obj"), "Unsafe path"),
        ]
        for label, change, message in cases:
            receipt = copy.deepcopy(self.receipt)
            change(self.version(document=receipt)["obj_members"])
            with self.subTest(label=label):
                self.write_contract(receipt=receipt)
                self.failed(self.check(), message)

    def test_symlinks_in_source_json_obj_and_parent_directories_are_rejected(self):
        entry = self.version(receipt=True)["obj_members"][0]
        archive = next(item for item in self.version(receipt=True)["files"] if item["role"] == "obj_archive")
        for path in (self.receipt_path, self.base / entry["local_path"], self.base / archive["local_path"]):
            original = path.read_bytes()
            target = self.base / "symlink-target"
            target.write_bytes(original)
            with self.subTest(path=path.name):
                path.unlink()
                path.symlink_to(target)
                try:
                    self.failed(self.check(), "symlink")
                finally:
                    path.unlink()
                    path.write_bytes(original)
                    target.unlink()
        original_dir = self.base / "originals"
        moved = self.base / "moved-originals"
        original_dir.rename(moved)
        original_dir.symlink_to(moved, target_is_directory=True)
        self.failed(self.check(), "symlink")

    def test_repository_root_symlink_and_in_repository_tmp_are_rejected(self):
        alias = self.root / "checkout-alias"
        alias.symlink_to(self.root, target_is_directory=True)
        self.failed(checker.check_collection(alias), "regular directory")
        alias.unlink()
        with patch.object(checker.tempfile, "gettempdir", return_value=str(self.root)):
            self.failed(self.check(), "outside repository")

    def test_global_extraction_budget_can_only_be_tightened(self):
        for budget in (True, 0, -1, checker.MAX_EXTRACTED_BYTES + 1):
            with self.subTest(budget=budget):
                self.failed(self.check(max_extracted_bytes=budget), "at most 512 MiB")
        total = sum(entry["bytes"] for product in self.receipt["products"] for version in product["variants"] for entry in version["obj_members"])
        self.assertTrue(self.check(max_extracted_bytes=total)["passed"])
        self.failed(self.check(max_extracted_bytes=total - 1), "extraction budget")

    def test_archive_traversal_symlink_case_collision_and_declared_bomb_are_rejected(self):
        member = self.version(receipt=True)["obj_members"][0]["archive_member"]
        info = zipfile.ZipInfo("link.obj")
        info.create_system = 3
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        cases = [
            ("traversal", zip_bytes([(member, OBJ), ("../ignored.py", b"not executed")]), "Unsafe path"),
            ("symlink", zip_bytes([(member, OBJ), (info, b"../../outside")]), "symlink"),
            ("collision", zip_bytes([(member, OBJ), (member.upper(), OBJ)]), "case-colliding"),
        ]
        for label, data, message in cases:
            with self.subTest(label=label):
                self.repin_archive(data)
                self.failed(self.check(), message)
        data = bytearray(zip_bytes([(member, OBJ)]))
        # ZIP_STORED local and central metadata deliberately claim too much.
        struct.pack_into("<I", data, 22, checker.MAX_EXTRACTED_BYTES + 1)
        central = data.index(b"PK\x01\x02")
        struct.pack_into("<I", data, central + 24, checker.MAX_EXTRACTED_BYTES + 1)
        self.repin_archive(bytes(data))
        self.failed(self.check(), "extraction budget")

    def test_crc_corruption_is_checked_even_when_source_blob_pin_matches(self):
        member = self.version(receipt=True)["obj_members"][0]["archive_member"]
        data = zip_bytes([(member, OBJ)])
        corrupted = data.replace(OBJ, OBJ[:-2] + b"4\n", 1)
        self.assertNotEqual(data, corrupted)
        self.repin_archive(corrupted)
        self.failed(self.check(), "CRC")

    def test_invalid_obj_geometry_is_detected_independently_of_receipt(self):
        member = self.version(receipt=True)["obj_members"][0]["archive_member"]
        for invalid, message in ((OBJ.replace(b"v 0 0 0", b"v nan 0 0"), "vertex"), (OBJ.replace(b"f 1 2 3", b"f 1 2 99"), "absent vertices")):
            with self.subTest(message=message):
                self.repin_archive(zip_bytes([(member, invalid)]))
                self.failed(self.check(), message)

    def test_non_pdf_magic_fails_even_when_source_bytes_and_blob_are_repinned(self):
        data = b"not a PDF fixture\n"
        catalog, receipt = copy.deepcopy(self.catalog), copy.deepcopy(self.receipt)
        for document in (catalog, receipt):
            item = next(item for item in self.version(document=document)["files"] if item["role"] == "author_manual_pdf")
            item.update(bytes=len(data), git_blob_sha1=git_blob(data))
        actual = next(item for item in self.version(document=receipt)["files"] if item["role"] == "author_manual_pdf")
        actual["sha256"] = hashlib.sha256(data).hexdigest()
        (self.base / actual["local_path"]).write_bytes(data)
        self.pins["eket-00333947"]["00333947"].update(manual_bytes=len(data), manual_git_blob_sha1=git_blob(data))
        self.write_contract(catalog, receipt)
        self.failed(self.check(), "Unexpected file format")


if __name__ == "__main__":
    unittest.main()
