"""Offline tests for honest acquisition counts, licenses and data-only TAR use."""

import gzip
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import tarfile
import tempfile
import unittest
from unittest import mock


MODULE = Path(__file__).resolve().parents[1] / "tools/collect_cad_assets.py"
spec = importlib.util.spec_from_file_location("cad_asset_collection", MODULE)
collection = importlib.util.module_from_spec(spec)
spec.loader.exec_module(collection)


def mesh(number):
    return f"v 0 0 0\nv {number + 1} 0 0\nv 0 {number + 1} 0\nf 1 2 3\n".encode()


def tar_stream(members):
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w") as archive:
        for name, raw in members:
            member = tarfile.TarInfo(name)
            member.size = len(raw)
            archive.addfile(member, io.BytesIO(raw))
    stream.seek(0)
    return stream


def mocked_mcb_opener(members):
    response = io.BytesIO(gzip.compress(tar_stream(members).getvalue()))
    response.headers = {"Content-Length": str(collection.MCB_ARCHIVE_BYTES)}
    response.geturl = lambda: collection.MCB_URL
    return mock.Mock(open=mock.Mock(return_value=response))


class CADAssetCollectionTests(unittest.TestCase):
    def test_license_header_overrides_library_and_data_is_not_license(self):
        raw = b"/* GNU General Public License, version 3 or any later version. PCB design exception */\nHEADER;ENDSEC;DATA;"
        result = collection.step_license(raw, "library")
        self.assertEqual(result["license_label"], "GPL-3.0-or-later + PCB/design exception")
        self.assertEqual(result["rights_status"], "individual_header")
        fallback = collection.step_license(b"HEADER;ENDSEC;DATA;/* CC-BY-SA-4.0 */", "library")
        self.assertEqual(fallback["rights_status"], "library_declaration_only")
        self.assertEqual(fallback["license_label"], "library")

    def test_exact_gpl_version_is_not_automatically_or_later(self):
        result = collection.step_license(b"/* GPL-3.0-only */ HEADER;ENDSEC;DATA;", "library")
        self.assertNotIn("or-later", result["license_label"])

    def test_bounded_reader_does_not_treat_prefix_hash_as_archive_hash(self):
        reader = collection.BoundedReader(io.BytesIO(b"0123456789"), 6)
        self.assertEqual(reader.read(20), b"012345")
        self.assertEqual(reader.count, 6)
        self.assertEqual(reader.digest.hexdigest(), hashlib.sha256(b"012345").hexdigest())
        with self.assertRaises(collection.BudgetExceeded):
            reader.read(1)

    def test_tar_paths_and_links_are_not_extracted(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in ("/escape.obj", "../escape.obj", "x/../../escape.obj", "C:/escape.obj", "x\\escape.obj"):
                member = tarfile.TarInfo(name)
                member.size = 1
                with self.subTest(name=name), self.assertRaises(ValueError):
                    collection.checked_member_path(root, member)
            for kind in (tarfile.SYMTYPE, tarfile.LNKTYPE):
                member = tarfile.TarInfo("model.obj")
                member.type = kind
                with self.assertRaises(ValueError):
                    collection.checked_member_path(root, member)

    def test_stream_sample_saves_whole_members_without_counting_old_or_code(self):
        mesh = b"v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n"
        second = b"v 0 0 0\nv 2 0 0\nv 0 2 0\nf 1 2 3\n"
        stream = io.BytesIO()
        with tarfile.open(fileobj=stream, mode="w") as archive:
            for name, raw in (("MCB_A/old/a.obj", mesh), ("MCB_A/new/b.obj", second), ("run.py", b"raise RuntimeError('must not run')")):
                member = tarfile.TarInfo(name)
                member.size = len(raw)
                archive.addfile(member, io.BytesIO(raw))
        stream.seek(0)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            records, stats = collection.extract_mesh_sample(stream, root, {"url": collection.MCB_URL},
                {hashlib.sha256(mesh).hexdigest()}, 5, 1024, 4096)
            self.assertEqual(len(records), 1)
            self.assertEqual(records[0]["source_type"], "research_mirror")
            self.assertFalse(records[0]["website_origin_verified"])
            self.assertEqual((root / records[0]["local_path"]).read_bytes(), second)
            self.assertTrue(stats["tar_end_reached"])
            self.assertFalse((root / "originals/mcb-a/run.py").exists())
            receipts = collection.read_records(root / "mcb-members.jsonl")
            self.assertEqual(receipts[0]["sha256"], records[0]["sha256"])

    def test_collection_rejects_duplicates_baseline_and_modified_original(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            raw = b"geometry"
            local = root / "original.step"
            local.write_bytes(raw)
            asset = {"id": "fixture", "sha256": hashlib.sha256(raw).hexdigest(), "bytes": len(raw),
                     "local_path": local.name, "format": "step", "source_type": "open_supplement"}
            with mock.patch.object(collection, "previous_hashes", return_value=set()):
                result = collection.save_collection(root, [asset], [])
                self.assertEqual(result["new_assets"], 1)
                self.assertEqual(result["site_direct_assets"], 0)
                with self.assertRaises(ValueError):
                    collection.save_collection(root, [asset, asset], [])
                local.write_bytes(b"modified")
                with self.assertRaises(ValueError):
                    collection.save_collection(root, [asset], [])
            with mock.patch.object(collection, "previous_hashes", return_value={asset["sha256"]}), self.assertRaises(ValueError):
                collection.save_collection(root, [asset], [])

    def test_fixed_catalog_has_120_distinct_reviewed_blobs(self):
        path = MODULE.parents[1] / "datasets/cad-assets-100/kicad-catalog.json"
        catalog = json.loads(path.read_text())
        self.assertEqual(len(catalog["assets"]), 120)
        self.assertEqual(len({a["git_blob_sha1"] for a in catalog["assets"]}), 120)
        self.assertTrue(all(catalog["commit"] in a["url"] and a["expected_bytes"] > 0 for a in catalog["assets"]))

    def test_category_quota_is_checked_before_reading_full_member(self):
        members = [(f"MCB_A/dataset_org_norm/class-a/{index}.obj", mesh(index)) for index in range(4)]
        members.extend((f"MCB_A/dataset_org_norm/class-b/{index}.obj", mesh(index + 10)) for index in range(3))
        extracted = []
        original = tarfile.TarFile.extractfile

        def track(archive, member, *args, **kwargs):
            extracted.append(member.name)
            return original(archive, member, *args, **kwargs)

        with tempfile.TemporaryDirectory() as directory, mock.patch.object(tarfile.TarFile, "extractfile", track):
            records, stats = collection.extract_mesh_sample(tar_stream(members), Path(directory),
                {"url": collection.MCB_URL}, set(), 10, 1024, 4096, max_per_category=1)
            self.assertEqual(len(records), 2)
            self.assertEqual(stats["categories"], {"class-a": 1, "class-b": 1})
            self.assertEqual(stats["category_quota_skipped"], 5)
            self.assertEqual(extracted, [members[0][0], members[4][0]])
            self.assertFalse(stats["target_reached"])
            self.assertTrue(stats["tar_end_reached"])

    def test_quota_five_reaches_one_hundred_across_twenty_categories(self):
        members = [(f"MCB_A/dataset_org_norm/class-{category:02}/{index}.obj", mesh(category * 6 + index))
                   for category in range(22) for index in range(6)]
        with tempfile.TemporaryDirectory() as directory, mock.patch("sys.stdout", new_callable=io.StringIO):
            records, stats = collection.extract_mesh_sample(tar_stream(members), Path(directory),
                {"url": collection.MCB_URL}, set(), 100, 1024, 128 * 1024, max_per_category=5)
            self.assertEqual(len(records), 100)
            self.assertEqual(len(stats["categories"]), 20)
            self.assertTrue(all(count == 5 for count in stats["categories"].values()))
            self.assertTrue(stats["target_reached"])
            self.assertTrue(all(record["coordinate_unit"] == "unknown" for record in records))
            self.assertTrue(all(record["coordinate_normalization"] == "dataset_org_norm_indicated" for record in records))
            self.assertTrue(all(not record["mechanical_dimensions_verified"] for record in records))
            self.assertEqual(len(collection.read_records(Path(directory) / "mcb-members.jsonl")), 100)

    def test_extend_appends_without_changing_existing_assets_or_prefix_history(self):
        with tempfile.TemporaryDirectory() as directory, mock.patch("sys.stdout", new_callable=io.StringIO):
            root = Path(directory).resolve()
            old, _ = collection.extract_mesh_sample(tar_stream([("MCB_A/old/a.obj", mesh(0))]), root,
                {"url": collection.MCB_URL}, set(), 1, 1024, 4096)
            native_raw = mesh(80)
            native_path = root / "native.step"
            native_path.write_bytes(native_raw)
            native = {"id": "native", "collection": "kicad-open-step", "format": "step",
                      "source_type": "open_supplement", "sha256": hashlib.sha256(native_raw).hexdigest(),
                      "bytes": len(native_raw), "local_path": native_path.name}
            assets = [native, old[0]]
            originals = {asset["local_path"]: ((root / asset["local_path"]).read_bytes(),
                         (root / asset["local_path"]).stat().st_mtime_ns) for asset in assets}
            prior = {"assets_recorded": 1, "compressed_bytes_read": 91,
                     "compressed_prefix_sha256": "a" * 64, "archive_complete": False,
                     "whole_archive_sha256_verified": False, "sampling": "original first-member run"}
            with mock.patch.object(collection, "previous_hashes", return_value=set()):
                collection.save_collection(root, assets, [{"old_evidence": True}], prior)
            members = [("MCB_A/old/a.obj", mesh(0)), ("MCB_A/native/n.obj", native_raw),
                       ("MCB_A/dataset_org_norm/new-b/a.obj", mesh(1)),
                       ("MCB_A/dataset_org_norm/new-b/b.obj", mesh(2)),
                       ("MCB_A/dataset_org_norm/new-c/c.obj", mesh(3))]
            with mock.patch.object(collection, "ROOT", root), \
                    mock.patch.object(collection, "previous_hashes", return_value=set()), \
                    mock.patch.object(collection, "acquire_evidence", return_value={"url": "fixture-card"}), \
                    mock.patch.object(collection, "reviewed_opener", return_value=mocked_mcb_opener(members)):
                result = collection.main(["--base", str(root), "--download-mcb", "--extend-mcb",
                                          "--max-per-category", "1", "--mcb-count", "2"])
            self.assertEqual(result["assets"][:2], assets)
            self.assertEqual(result["evidence"], [{"old_evidence": True}])
            self.assertEqual(result["new_unique_sha256"], 4)
            acquisition = result["mcb_acquisition"]
            self.assertEqual(acquisition["assets_recorded"], 3)
            self.assertEqual(acquisition["assets_added_this_run"], 2)
            self.assertEqual(acquisition["assets_recorded_before_run"], 1)
            self.assertEqual(len(acquisition["runs"]), 2)
            self.assertEqual(acquisition["runs"][0], prior)
            self.assertGreater(acquisition["runs"][1]["compressed_bytes_read"], 0)
            self.assertTrue(all(not run["archive_complete"] and not run["whole_archive_sha256_verified"]
                                for run in acquisition["runs"]))
            for local, (raw, timestamp) in originals.items():
                self.assertEqual((root / local).read_bytes(), raw)
                self.assertEqual((root / local).stat().st_mtime_ns, timestamp)
            receipts = collection.read_records(root / "mcb-members.jsonl")
            self.assertEqual(len(receipts), 3)
            self.assertEqual(len({receipt["sha256"] for receipt in receipts}), 3)
            self.assertEqual(json.loads((root / "mcb-acquisition.json").read_text()), acquisition)

            # A subsequent extension must not promote the aggregate into a
            # duplicate run or lose the original prefix record.
            with mock.patch.object(collection, "ROOT", root), \
                    mock.patch.object(collection, "previous_hashes", return_value=set()), \
                    mock.patch.object(collection, "acquire_evidence", return_value={"url": "fixture-card"}), \
                    mock.patch.object(collection, "reviewed_opener", return_value=mocked_mcb_opener([
                        ("MCB_A/dataset_org_norm/new-d/d.obj", mesh(4))])):
                extended = collection.main(["--base", str(root), "--download-mcb", "--extend-mcb",
                                            "--max-per-category", "1", "--mcb-count", "1"])
            self.assertEqual(extended["assets"][:4], result["assets"])
            self.assertEqual(extended["mcb_acquisition"]["assets_recorded"], 4)
            self.assertEqual(len(extended["mcb_acquisition"]["runs"]), 3)
            self.assertEqual(extended["mcb_acquisition"]["runs"][:2], acquisition["runs"])

    def test_error_recovery_excludes_baseline_and_duplicate_or_partial_receipts(self):
        with tempfile.TemporaryDirectory() as directory, mock.patch("sys.stdout", new_callable=io.StringIO):
            root = Path(directory)
            old, _ = collection.extract_mesh_sample(tar_stream([("MCB_A/old/a.obj", mesh(0))]), root,
                {"url": collection.MCB_URL}, set(), 1, 1024, 4096)
            native_raw = mesh(90)
            native_path = root / "native.obj"
            native_path.write_bytes(native_raw)
            native_sha = hashlib.sha256(native_raw).hexdigest()
            native = {"collection": "kicad-open-step", "sha256": native_sha}
            original = collection.extract_mesh_sample

            def interrupted(*args, **kwargs):
                records, _ = original(*args, **kwargs)
                native_receipt = {**records[0], "sha256": native_sha, "bytes": len(native_raw),
                                  "local_path": native_path.name}
                with (root / "mcb-members.jsonl").open("a") as stream:
                    stream.write(json.dumps(records[0]) + "\n")
                    stream.write(json.dumps(native_receipt) + "\n")
                    stream.write('{"interrupted":')
                raise collection.BudgetExceeded("fixture interrupted after completed members")

            members = [("MCB_A/old/a.obj", mesh(0)), ("MCB_A/native/n.obj", native_raw),
                       ("MCB_A/new-b/b.obj", mesh(1)), ("MCB_A/new-c/duplicate.obj", mesh(1))]
            with mock.patch.object(collection, "acquire_evidence", return_value={"url": "fixture-card"}), \
                    mock.patch.object(collection, "reviewed_opener", return_value=mocked_mcb_opener(members)), \
                    mock.patch.object(collection, "extract_mesh_sample", side_effect=interrupted):
                records, metadata = collection.collect_mcb(root, set(), target=100, max_per_category=5,
                    previous_acquisition={"assets_recorded": 1, "compressed_bytes_read": 91},
                    existing_assets=old + [native])
            self.assertEqual(len(records), 1)
            self.assertNotIn(records[0]["sha256"], {old[0]["sha256"], native_sha})
            self.assertEqual(metadata["recovered_complete_members"], 1)
            self.assertEqual(metadata["assets_recorded"], 2)
            self.assertEqual(metadata["assets_added_this_run"], 1)
            self.assertEqual(metadata["members_saved"], 1)
            self.assertFalse(metadata["target_reached"])
            self.assertGreater(metadata["decompressed_bytes_read"], 0)
            self.assertFalse(metadata["archive_complete"])
            self.assertFalse(metadata["whole_archive_sha256_verified"])
            self.assertEqual(len(metadata["runs"]), 2)
            self.assertEqual(metadata["runs"][0]["compressed_bytes_read"], 91)
            future, _ = collection.extract_mesh_sample(tar_stream([("MCB_A/new-d/d.obj", mesh(2))]), root,
                {"url": collection.MCB_URL}, {old[0]["sha256"], native_sha, records[0]["sha256"]},
                1, 1024, 4096, max_per_category=5)
            recovered = collection.recover_complete_members(root, {old[0]["sha256"], native_sha}, 100, 5)
            self.assertEqual(len(recovered), 2)
            self.assertIn(future[0]["sha256"], {record["sha256"] for record in recovered})

    def test_extend_requires_explicit_flags_and_existing_mcb_before_network(self):
        with tempfile.TemporaryDirectory() as directory, mock.patch("sys.stdout", new_callable=io.StringIO):
            root = Path(directory).resolve()
            old, _ = collection.extract_mesh_sample(tar_stream([("MCB_A/old/a.obj", mesh(0))]), root,
                {"url": collection.MCB_URL}, set(), 1, 1024, 4096)
            with mock.patch.object(collection, "previous_hashes", return_value=set()):
                collection.save_collection(root, old, [], {"assets_recorded": 1})
            before = (root / "collection.json").read_bytes()
            with mock.patch.object(collection, "ROOT", root), \
                    mock.patch.object(collection, "previous_hashes", return_value=set()), \
                    mock.patch.object(collection, "collect_mcb") as download, \
                    mock.patch("sys.stderr", new_callable=io.StringIO):
                with self.assertRaises(ValueError):
                    collection.main(["--base", str(root), "--download-mcb"])
                for options in (("--extend-mcb",),
                                ("--extend-mcb", "--download-mcb", "--compressed-budget-mib", "193"),
                                ("--extend-mcb", "--download-mcb", "--max-per-category", "-1"),
                                ("--extend-mcb", "--download-mcb", "--download-kicad")):
                    with self.subTest(options=options), self.assertRaises(SystemExit):
                        collection.main(["--base", str(root), *options])
                with self.assertRaises(SystemExit):
                    collection.main(["--base", str(root / "empty"), "--download-mcb", "--extend-mcb"])
                download.assert_not_called()
            self.assertEqual((root / "collection.json").read_bytes(), before)

    def test_hard_member_budget_retains_progress_and_complete_receipts(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            metadata = {"url": collection.MCB_URL}
            with self.assertRaises(collection.BudgetExceeded):
                collection.extract_mesh_sample(tar_stream([("MCB_A/a/a.obj", mesh(0)),
                    ("MCB_A/b/b.obj", mesh(1))]), root, metadata, set(), 2, 1024, 4096, max_members=1)
            self.assertEqual(metadata["sample_progress"]["members_visited"], 1)
            self.assertEqual(metadata["sample_progress"]["members_saved"], 1)
            self.assertEqual(len(collection.recover_complete_members(root, set(), 2)), 1)
            with mock.patch.object(collection, "reviewed_opener") as opener, self.assertRaises(ValueError):
                collection.collect_mcb(root, set(), compressed_budget=collection.MCB_MAX_COMPRESSED_BYTES + 1)
            opener.assert_not_called()


if __name__ == "__main__":
    unittest.main()
