"""Offline existing-asset indexing, provenance, integrity, and path boundaries."""

import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from cadlearn.atlas_inventory import build_existing_assets


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


def put(base, name, payload):
    path = base / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)
    return path, hashlib.sha256(payload).hexdigest(), len(payload)


def legacy_row(base, name, payload, **extra):
    _, sha, size = put(base, name, payload)
    return {"raw_file": name, "sha256": sha, "bytes": size, "format": Path(name).suffix[1:],
            "title": name, "source_site": "fixture.example", "source_page": "https://fixture.example/model",
            "download_url": "https://fixture.example/data", "license": "unverified",
            "training_permission": "unverified", "asset_role": "reference", **extra}


def legacy_inventory(base, rows):
    base.mkdir(parents=True, exist_ok=True)
    (base / "inventory.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")


def assembly_fixture(root, files, *, validation_overrides=None):
    base = root / "datasets/assemblies-public-10"
    records, descriptions, validations = [], [], []
    for name, role, payload in files:
        local_name = "originals/fixture/CAD/" + name
        _, sha, size = put(base, local_name, payload)
        records.append({"case_id": "fixture", "source_path": "CAD/" + name, "local_path": local_name,
                        "role": role, "sha256": sha, "bytes": size, "status": "materialized",
                        "download_url": "https://fixture.example/" + name})
        descriptions.append({"path": "CAD/" + name, "role": role, "bytes": size})
        validations.append({"local_path": local_name, "sha256": sha, "bytes": size, "status": "ok",
                            "assembly_definition_count": 44, "leaf_definition_count": 83,
                            "leaf_occurrence_count": 117, "external_resolution_status": "no_external_references",
                            **(validation_overrides or {}).get(name, {})})
    write_json(base / "catalog.json", {"cases": [{"id": "fixture", "title": "Assembly fixture",
        "domain": "offline test", "assembly_path": "CAD/main.step", "repo": "fixture/repo", "commit": "a" * 40,
        "source_url": "https://fixture.example/assembly", "license": "unverified", "files": descriptions}]})
    write_json(base / "collection.json", {"files": records})
    write_json(base / "validation/fixture/inventory.json", {"files": validations,
        "status_counts": {"ok": len(validations)}, "files_with_invalid_brep": 0})
    return records


def note(knowledge, identifier):
    return next(item for item in knowledge if item["id"] == identifier)


class AtlasInventoryTests(unittest.TestCase):
    def workspace(self, directory):
        root = Path(directory) / "workspace/CADLearn"
        root.mkdir(parents=True)
        return root, root.parent / "cad_corpus"

    def test_498_existing_records_not_new_catalog_or_fabricated_500(self):
        with tempfile.TemporaryDirectory() as directory:
            root, legacy = self.workspace(directory)
            rows = [legacy_row(legacy, f"assets/{i:03}.step", f"ISO-10303-21; fixture {i}\n".encode()) for i in range(498)]
            legacy_inventory(legacy, rows)
            _, new_sha, _ = put(root, "datasets/cad-assets-100/originals/new.step", b"new acquisition")
            write_json(root / "datasets/cad-assets-100/collection.json", {"assets": [{"sha256": new_sha}]})
            assets, assemblies, knowledge = build_existing_assets(root, import_legacy=True)
            self.assertEqual(len(assets), 498)
            self.assertFalse(assemblies)
            self.assertNotIn(new_sha, {asset["sha256"] for asset in assets})
            stats = note(knowledge, "existing-legacy")["stats"]
            self.assertEqual(stats["inventory_records"], 498)
            self.assertEqual(stats["verified_file_records"], 498)
            self.assertEqual(stats["unique_sha256"], 498)
            self.assertTrue(all(asset["source_type"] == "existing" and not asset["new_for_request"] for asset in assets))
            self.assertTrue(all(asset["preview_status"] == "pending" and asset["mesh"] is None for asset in assets))
            snapshot = json.loads((root / "datasets/legacy-local/collection.json").read_text())
            self.assertEqual(len(snapshot["files"]), 498)

    def test_missing_or_disabled_legacy_never_invents_files(self):
        with tempfile.TemporaryDirectory() as directory:
            root, legacy = self.workspace(directory)
            assets, _, knowledge = build_existing_assets(root)
            self.assertEqual(assets, [])
            self.assertEqual(note(knowledge, "existing-legacy-missing")["stats"]["inventory_records"], 0)
            legacy_inventory(legacy, [legacy_row(legacy, "assets/one.step", b"old file")])
            assets, _, knowledge = build_existing_assets(root, import_legacy=False)
            self.assertEqual(assets, [])
            self.assertEqual(note(knowledge, "existing-legacy-missing")["title"], "Legacy import disabled")
            self.assertFalse((root / "datasets/legacy-local").exists())

    def test_duplicates_preserve_collection_provenance_and_source_roles(self):
        with tempfile.TemporaryDirectory() as directory:
            root, legacy = self.workspace(directory)
            records = assembly_fixture(root, [
                ("main.step", "assembly", b"main geometry"), ("part.step", "part", b"shared geometry"),
                ("component.step", "component", b"component geometry"), ("reference.step", "reference", b"reference geometry"),
                ("source.zip", "archive", b"zip source bytes")])
            legacy_inventory(legacy, [legacy_row(legacy, "assets/shared.step", b"shared geometry")])
            assets, assemblies, knowledge = build_existing_assets(root, import_legacy=True)
            self.assertEqual(len(assets), 5)
            case = assemblies[0]
            by_sha = {asset["sha256"]: asset for asset in assets}
            shared = by_sha[records[1]["sha256"]]
            self.assertEqual({value["id"] for value in shared["collections"]}, {"assemblies-public-10", "legacy-local"})
            self.assertGreaterEqual(len(shared["provenance"]), 2)
            self.assertEqual(case["part_asset_ids"], [shared["id"]])
            self.assertEqual(len(case["component_asset_ids"]), 1)
            self.assertEqual(len(case["reference_asset_ids"]), 1)
            self.assertEqual(len(case["archive_asset_ids"]), 1)
            self.assertEqual(len(case["related_asset_ids"]), 4)
            self.assertEqual(case["file_count"], 5)
            self.assertEqual(case["step_count"], 4)
            self.assertEqual(case["role_counts"], {"assembly": 1, "part": 1, "component": 1, "reference": 1, "archive": 1})
            self.assertEqual(case["xcaf_stats"]["leaf_definition_count"], 83)
            self.assertEqual(len(case["part_asset_ids"]), 1)
            primary = next(asset for asset in assets if asset["id"] == case["primary_asset_id"])
            self.assertTrue(primary["_xcaf"])
            self.assertEqual(primary["_preview_priority"], 0)
            self.assertEqual(len(primary["_dependencies"]), 3)
            self.assertIsNone(primary["geometry"])
            for dep in primary["_dependencies"]:
                self.assertTrue(Path(dep["path"]).is_relative_to(root.resolve()))
                self.assertEqual(hashlib.sha256(Path(dep["path"]).read_bytes()).hexdigest(), dep["sha256"])
            self.assertEqual(note(knowledge, "existing-index-boundary")["stats"]["deduplicated_records"], 1)
            ids = {asset["sha256"]: asset["id"] for asset in assets}
            again, _, _ = build_existing_assets(root, import_legacy=True)
            self.assertEqual({asset["sha256"]: asset["id"] for asset in again}, ids)

    def test_external_component_keeps_role_and_its_own_frozen_stats(self):
        with tempfile.TemporaryDirectory() as directory:
            root, _ = self.workspace(directory)
            records = assembly_fixture(root, [
                ("main.step", "assembly", b"main geometry"), ("component.step", "component", b"external component"),
                ("part.step", "part", b"independent part"), ("reference.step", "reference", b"reference geometry"),
                ("source.zip", "archive", b"source archive")], validation_overrides={
                    "main.step": {"external_reference_count": 3, "external_resolution_status": "resolved",
                                  "unresolved_external_reference_count": 0, "unconfirmed_external_reference_count": 0},
                    "component.step": {"external_reference_count": 2, "external_resolution_status": "load_status_unavailable",
                                       "unresolved_external_reference_count": 0, "unconfirmed_external_reference_count": 2,
                                       "assembly_definition_count": 1, "leaf_definition_count": 2, "leaf_occurrence_count": 2}})
            assets, assemblies, _ = build_existing_assets(root, import_legacy=False)
            by_sha = {asset["sha256"]: asset for asset in assets}
            main, component, part = (by_sha[record["sha256"]] for record in records[:3])
            self.assertTrue(component["_xcaf"])
            self.assertEqual(component["source_role"], "component")
            self.assertEqual(component["assembly_roles"], {"fixture": ["component"]})
            self.assertEqual(assemblies[0]["part_asset_ids"], [part["id"]])
            self.assertEqual(assemblies[0]["component_asset_ids"], [component["id"]])
            self.assertEqual(component["_external_resolution_status"], "load_status_unavailable")
            self.assertEqual(main["_external_resolution_status"], "resolved")
            self.assertEqual(component["xcaf_stats"]["leaf_occurrence_count"], 2)
            self.assertEqual(component["xcaf_stats"]["external_reference_count"], 2)
            self.assertEqual(component["xcaf_stats"]["unconfirmed_external_reference_count"], 2)
            self.assertEqual(main["xcaf_stats"]["external_reference_count"], 3)
            self.assertEqual(assemblies[0]["xcaf_stats"], main["xcaf_stats"])
            all_steps = {record["sha256"] for record in records[:4]}
            for asset in (main, component):
                self.assertEqual({dep["sha256"] for dep in asset["_dependencies"]}, all_steps - {asset["sha256"]})
                self.assertEqual(asset["preview_status"], "pending")
                self.assertFalse(asset.get("_preview_blocked", False))
                self.assertIsNone(asset["mesh"])

    def test_external_reference_detail_is_sha_bound_before_reader_selection(self):
        with tempfile.TemporaryDirectory() as directory:
            root, _ = self.workspace(directory)
            base = root / "datasets/assemblies-public-10"
            records = assembly_fixture(root, [("main.step", "assembly", b"main geometry"),
                ("component.step", "component", b"correct external source"),
                ("stale.step", "component", b"source with stale external evidence")], validation_overrides={
                    "component.step": {"inventory_path": "fixture/files/component.json",
                        "external_resolution_status": "load_status_unavailable", "unconfirmed_external_reference_count": 2},
                    "stale.step": {"inventory_path": "fixture/files/stale.json",
                        "external_resolution_status": "load_status_unavailable", "unconfirmed_external_reference_count": 2}})
            write_json(base / "validation/fixture/files/component.json", {"sha256": records[1]["sha256"],
                "external_references": [{"name": "main.step", "resolved": None}, {"name": "stale.step", "resolved": None}]})
            write_json(base / "validation/fixture/files/stale.json", {"sha256": "0" * 64,
                "external_references": [{"name": "main.step"}, {"name": "component.step"}]})
            assets, assemblies, _ = build_existing_assets(root, import_legacy=False)
            by_sha = {asset["sha256"]: asset for asset in assets}
            component, stale = (by_sha[record["sha256"]] for record in records[1:])
            self.assertTrue(component["_xcaf"])
            self.assertEqual(component["xcaf_stats"]["external_reference_count"], 2)
            self.assertFalse(stale["_xcaf"])
            self.assertIsNone(stale["xcaf_stats"]["external_reference_count"])
            self.assertTrue(any("SHA-256" in warning for warning in stale["warnings"]))
            self.assertEqual(assemblies[0]["part_asset_ids"], [])
            self.assertEqual(len(assemblies[0]["component_asset_ids"]), 2)

    def test_unbound_frozen_summary_does_not_promote_or_label_component(self):
        with tempfile.TemporaryDirectory() as directory:
            root, _ = self.workspace(directory)
            records = assembly_fixture(root, [("main.step", "assembly", b"main geometry"),
                ("component.step", "component", b"component source")], validation_overrides={
                    "component.step": {"sha256": "0" * 64, "external_reference_count": 10,
                                       "external_resolution_status": "load_status_unavailable"}})
            assets, _, _ = build_existing_assets(root, import_legacy=False)
            component = next(asset for asset in assets if asset["sha256"] == records[1]["sha256"])
            self.assertFalse(component["_xcaf"])
            self.assertIsNone(component["xcaf_stats"])
            self.assertEqual(component["_external_resolution_status"], "unknown")
            self.assertTrue(any("SHA-256" in warning for warning in component["warnings"]))

    def test_verified_copies_are_independent_and_changed_copy_is_not_replaced(self):
        with tempfile.TemporaryDirectory() as directory:
            root, legacy = self.workspace(directory)
            row = legacy_row(legacy, "assets/one.step", b"old original")
            legacy_inventory(legacy, [row])
            assets, _, _ = build_existing_assets(root, import_legacy=True)
            copy = Path(assets[0]["_path"])
            original = legacy / row["raw_file"]
            self.assertNotEqual(copy.stat().st_ino, original.stat().st_ino)
            self.assertEqual(copy.read_bytes(), original.read_bytes())
            self.assertEqual(hashlib.sha256(copy.read_bytes()).hexdigest(), row["sha256"])
            self.assertTrue(assets[0]["local_url"].startswith("../datasets/legacy-local/originals/"))
            snapshot = (root / "datasets/legacy-local/collection.json").read_bytes()
            copy.write_bytes(b"user edited local copy")
            assets, _, knowledge = build_existing_assets(root, import_legacy=True)
            self.assertEqual(assets, [])
            self.assertEqual(copy.read_bytes(), b"user edited local copy")
            self.assertEqual(original.read_bytes(), b"old original")
            self.assertEqual((root / "datasets/legacy-local/collection.json").read_bytes(), snapshot)
            self.assertEqual(note(knowledge, "existing-legacy")["stats"]["issues"], 1)

    def test_duplicate_primary_and_part_bytes_preserve_both_file_roles(self):
        with tempfile.TemporaryDirectory() as directory:
            root, _ = self.workspace(directory)
            assembly_fixture(root, [("main.step", "assembly", b"same bytes"), ("part.step", "part", b"same bytes")])
            assets, assemblies, _ = build_existing_assets(root, import_legacy=False)
            self.assertEqual(len(assets), 1)
            case = assemblies[0]
            self.assertEqual(case["file_count"], 2)
            self.assertEqual(case["part_asset_ids"], [case["primary_asset_id"]])
            self.assertEqual(case["related_asset_ids"], [case["primary_asset_id"]])
            self.assertEqual(case["related_files"][0]["role"], "part")
            self.assertTrue(case["related_files"][0]["local_url"].endswith("part.step"))

    def test_hash_and_size_mismatches_are_omitted_without_parent_changes(self):
        with tempfile.TemporaryDirectory() as directory:
            root, legacy = self.workspace(directory)
            a = legacy_row(legacy, "assets/a.step", b"a file")
            b = legacy_row(legacy, "assets/b.step", b"b file")
            original = {path: path.read_bytes() for path in legacy.glob("assets/*")}
            legacy_inventory(legacy, [{**a, "sha256": "0" * 64}, {**b, "bytes": b["bytes"] + 1}])
            assets, _, knowledge = build_existing_assets(root, import_legacy=True)
            self.assertEqual(assets, [])
            self.assertEqual(note(knowledge, "existing-legacy")["stats"]["issues"], 2)
            for path, payload in original.items():
                self.assertEqual(path.read_bytes(), payload)

    def test_legacy_and_destination_paths_cannot_escape(self):
        with tempfile.TemporaryDirectory() as directory:
            root, legacy = self.workspace(directory)
            outside, sha, size = put(Path(directory), "outside.step", b"outside data")
            invalid = ("../outside.step", str(outside), "C:/outside.step", "x\\outside.step", "a\0b", ".")
            rows = [{"raw_file": name, "sha256": sha, "bytes": size, "format": "step"} for name in invalid]
            legacy_inventory(legacy, rows)
            (legacy / "escape.step").symlink_to(outside)
            rows.append({"raw_file": "escape.step", "sha256": sha, "bytes": size, "format": "step"})
            legacy_inventory(legacy, rows)
            assets, _, knowledge = build_existing_assets(root, import_legacy=True)
            self.assertEqual(assets, [])
            self.assertEqual(note(knowledge, "existing-legacy")["stats"]["issues"], len(rows))
            self.assertEqual(outside.read_bytes(), b"outside data")
        with tempfile.TemporaryDirectory() as directory:
            root, legacy = self.workspace(directory)
            legacy_inventory(legacy, [legacy_row(legacy, "assets/one.step", b"old data")])
            outside = Path(directory) / "outside"
            outside.mkdir()
            (root / "datasets").mkdir()
            (root / "datasets/legacy-local").symlink_to(outside, target_is_directory=True)
            assets, _, knowledge = build_existing_assets(root, import_legacy=True)
            self.assertEqual(assets, [])
            self.assertEqual(list(outside.iterdir()), [])
            self.assertIn("existing-legacy-error", {entry["id"] for entry in knowledge})

    def test_cached_geometry_uses_verified_mm_and_does_not_infer_validity(self):
        with tempfile.TemporaryDirectory() as directory:
            root, legacy = self.workspace(directory)
            row = legacy_row(legacy, "assets/one.stp", b"source geometry")
            row["step_validation"] = {"sha256": row["sha256"], "readable": True, "shape_validity_tested": False,
                "shape_valid": False, "solids": 1, "faces": 8, "source_units": {"length": ["inch"]},
                "import_length_unit": "mm", "bbox_mm": {"min": [1, 2, 3], "max": [4, 6, 8], "size": [999, 999, 999]}}
            legacy_inventory(legacy, [row])
            assets, _, _ = build_existing_assets(root, import_legacy=True)
            geo = assets[0]["geometry"]
            self.assertIsNone(geo["valid"])
            self.assertEqual(geo["unit"], "mm")
            self.assertEqual(geo["bounds"]["size"], [3, 4, 5])
            self.assertEqual(geo["vertices"], 0)
            self.assertEqual(assets[0]["format"], "step")

    def test_external_legacy_step_is_failed_not_a_partial_model(self):
        with tempfile.TemporaryDirectory() as directory:
            root, legacy = self.workspace(directory)
            row = legacy_row(legacy, "assets/assembly.step", b"ISO-10303-21; EXTERNAL_SOURCE('other.step');")
            legacy_inventory(legacy, [row])
            assets, _, _ = build_existing_assets(root, import_legacy=True)
            self.assertEqual(assets[0]["preview_status"], "failed")
            self.assertTrue(assets[0]["_preview_blocked"])
            self.assertIsNone(assets[0]["geometry"])
            self.assertIsNone(assets[0]["mesh"])

    def test_qa_thumbnail_is_matched_by_input_sha_not_filename_or_order(self):
        from PIL import Image

        with tempfile.TemporaryDirectory() as directory:
            root, legacy = self.workspace(directory)
            first = legacy_row(legacy, "assets/one.pdf", b"%PDF first")
            second = legacy_row(legacy, "assets/two.pdf", b"%PDF second")
            legacy_inventory(legacy, [first, second])
            (legacy / "qa").mkdir()
            png = legacy / "qa/first-document-name.png"
            Image.new("RGB", (640, 400), "white").save(png)
            write_json(legacy / "qa/manifest.json", {"files": [{"input_sha256": second["sha256"],
                "thumbnail_path": "qa/first-document-name.png", "png_sha256": hashlib.sha256(png.read_bytes()).hexdigest()}]})
            assets, _, knowledge = build_existing_assets(root, import_legacy=True)
            by_sha = {asset["sha256"]: asset for asset in assets}
            self.assertIsNone(by_sha[first["sha256"]]["thumbnail"])
            self.assertEqual(by_sha[first["sha256"]]["preview_status"], "pending")
            self.assertTrue(by_sha[second["sha256"]]["thumbnail"].startswith("data:image/png;base64,"))
            self.assertEqual(by_sha[second["sha256"]]["preview_status"], "ok")
            self.assertIsNone(by_sha[second["sha256"]]["geometry"])
            self.assertIsNone(by_sha[second["sha256"]]["mesh"])
            self.assertEqual(note(knowledge, "existing-legacy")["stats"]["qa_thumbnails"], 1)

    def test_offline_snapshot_can_be_indexed_without_parent_import(self):
        with tempfile.TemporaryDirectory() as directory:
            root, legacy = self.workspace(directory)
            legacy_inventory(legacy, [legacy_row(legacy, "assets/one.step", b"old geometry")])
            before, _, _ = build_existing_assets(root, import_legacy=True)
            legacy.rename(legacy.parent / "saved-legacy")
            after, _, knowledge = build_existing_assets(root, import_legacy=False)
            self.assertEqual([asset["id"] for asset in after], [asset["id"] for asset in before])
            self.assertEqual(note(knowledge, "existing-legacy")["stats"]["source"], "offline_snapshot")

    def test_default_snapshot_ignores_a_changed_same_name_parent_corpus(self):
        with tempfile.TemporaryDirectory() as directory:
            root, legacy = self.workspace(directory)
            legacy_inventory(legacy, [legacy_row(legacy, "assets/one.step", b"snapshot geometry")])
            before, _, _ = build_existing_assets(root, import_legacy=True)
            snapshot = root / "datasets/legacy-local/collection.json"
            snapshot_bytes = snapshot.read_bytes()
            legacy_inventory(legacy, [legacy_row(legacy, "assets/other.step", b"unrelated parent geometry")])
            original_open = Path.open

            def guarded_open(path, *args, **kwargs):
                if path.resolve().is_relative_to(legacy.resolve()):
                    raise AssertionError("Default snapshot build opened the parent corpus")
                return original_open(path, *args, **kwargs)

            with mock.patch.object(Path, "open", guarded_open):
                after, _, knowledge = build_existing_assets(root)
            self.assertEqual({asset["sha256"] for asset in after}, {asset["sha256"] for asset in before})
            self.assertEqual(snapshot.read_bytes(), snapshot_bytes)
            self.assertEqual(note(knowledge, "existing-legacy")["stats"]["source"], "offline_snapshot")

    def test_default_snapshot_does_not_resolve_a_symlinked_parent_corpus(self):
        with tempfile.TemporaryDirectory() as directory:
            root, legacy = self.workspace(directory)
            legacy_inventory(legacy, [legacy_row(legacy, "assets/one.step", b"snapshot geometry")])
            before, _, _ = build_existing_assets(root, import_legacy=True)
            saved = legacy.parent / "saved-legacy"
            legacy.rename(saved)
            legacy.symlink_to(saved, target_is_directory=True)
            after, _, knowledge = build_existing_assets(root)
            self.assertEqual({asset["sha256"] for asset in after}, {asset["sha256"] for asset in before})
            self.assertEqual(note(knowledge, "existing-legacy")["stats"]["source"], "offline_snapshot")

    def test_frozen_recovery_artifacts_are_indexed_without_opening_programs(self):
        with tempfile.TemporaryDirectory() as directory:
            root, _ = self.workspace(directory)
            base = root / "experiments/step-recovery-10"
            _, original_sha, original_size = put(base, "inputs/original/fixture.step", b"original synthetic geometry")
            _, rebuilt_sha, rebuilt_size = put(base, "outputs/fixture/reconstructed.step", b"rebuilt geometry")
            put(base, "models/fixture.py", b"raise AssertionError('must not execute or inspect')")
            put(base, "outputs/frozen/fixture.py", b"raise AssertionError('must not execute or inspect')")
            frozen = {"id": "fixture", "program_sha256": "a" * 64, "frozen_path": "outputs/frozen/fixture.py"}
            write_json(base / "outputs/frozen/freeze.json", {"programs": [frozen]})
            write_json(base / "inputs/manifest.json", {"dataset": {"name": "Synthetic fixture", "declared_license": "unverified"},
                "samples": [{"id": "fixture", "title": "Frozen fixture", "input_step": "inputs/original/fixture.step",
                             "input_sha256": original_sha, "input_bytes": original_size, "program_path": "models/fixture.py"}]})
            for name, sha, size in (("original-inspection.json", original_sha, original_size), ("rebuilt-inspection.json", rebuilt_sha, rebuilt_size)):
                write_json(base / "outputs/fixture" / name, {"sha256": sha, "size_bytes": size, "valid": True,
                    "solids": 1, "faces": 6, "output_length_unit": "mm", "bounds_mm": {"min": [0, 0, 0], "max": [1, 1, 1]}})
            write_json(base / "outputs/fixture/validation.json", {"frozen_program": frozen,
                "artifacts": {"step": "outputs/fixture/reconstructed.step", "step_sha256": rebuilt_sha}})
            original_open = Path.open

            def guarded_open(path, *args, **kwargs):
                if path.suffix == ".py" and path.resolve().is_relative_to(root.resolve()):
                    raise AssertionError("A source program was opened")
                return original_open(path, *args, **kwargs)

            with mock.patch.object(Path, "open", guarded_open):
                assets, _, knowledge = build_existing_assets(root, import_legacy=False)
            self.assertEqual(len(assets), 2)
            self.assertEqual({asset["recovery_role"] for asset in assets}, {"original", "rebuilt"})
            self.assertTrue(all(asset["_preview_priority"] == 1 for asset in assets))
            self.assertTrue(all(asset["geometry"]["valid"] is True for asset in assets))
            self.assertEqual(note(knowledge, "existing-recovery")["stats"], {"original_records": 1, "rebuilt_records": 1, "issues": 0})

    @unittest.skipUnless(os.environ.get("CADLEARN_REAL_ASSET_SMOKE") == "1", "Opt-in verified local asset smoke test")
    def test_real_verified_asset_counts_and_source_filename_preservation(self):
        root = Path(__file__).resolve().parents[1]
        assets, assemblies, knowledge = build_existing_assets(root, import_legacy=False)
        self.assertEqual(len(assets), 770)
        self.assertEqual(len(assemblies), 10)
        self.assertEqual(note(knowledge, "existing-index-boundary")["stats"],
                         {"verified_source_records": 771, "unique_existing_assets": 770, "deduplicated_records": 1})
        self.assertEqual(note(knowledge, "existing-recovery")["stats"],
                         {"original_records": 10, "rebuilt_records": 10, "issues": 0})
        self.assertEqual(sum(case["file_count"] for case in assemblies), 253)
        self.assertEqual({case["id"]: case["primary_asset_id"] for case in assemblies}, {
            "01_adjustabike": "existing-62053670425eee05", "02_scimitar": "existing-be68d503a54ed039",
            "03_makair_filter": "existing-d05c054d81dd1ac6", "04_oct_spectrometer": "existing-ccd9e7093db77176",
            "05_omi": "existing-d7df1b004e159365", "06_sprout": "existing-e0c013f72c22ecca",
            "07_lambda_cnc": "existing-af84ae30893b8cb0", "08_so101": "existing-f754be35708382b0",
            "09_hemy": "existing-a8fa56b12f9e46a5", "10_axial_flux_motor": "existing-df9d4086d9c34daf"})
        by_id = {asset["id"]: asset for asset in assets}
        for case in assemblies:
            primary = by_id[case["primary_asset_id"]]
            self.assertEqual(primary["format"], "step")
            self.assertTrue(primary["_xcaf"])
            self.assertEqual(primary["_preview_priority"], 0)
            self.assertEqual(primary["xcaf_stats"], case["xcaf_stats"])
        sprout = next(case for case in assemblies if case["id"] == "06_sprout")
        sprout_files = [by_id[identifier] for identifier in [sprout["primary_asset_id"]] + sprout["related_asset_ids"]]
        external = [asset for asset in sprout_files if ((asset["xcaf_stats"] or {}).get("external_reference_count") or 0) > 0]
        self.assertEqual(len(external), 12)
        self.assertTrue(all(asset["_xcaf"] and not asset.get("_preview_blocked", False) for asset in external))
        self.assertEqual(sum(asset["source_role"] == "component" for asset in external), 11)
        self.assertEqual(by_id[sprout["primary_asset_id"]]["xcaf_stats"]["unconfirmed_external_reference_count"], 87)
        self.assertTrue(all(len(asset["_dependencies"]) == 85 for asset in external))
        omi = next(case for case in assemblies if case["id"] == "05_omi")
        shared_rows = [row for row in omi["related_files"] if row["source_path"].endswith(
            ("parts/cnc/touchpin-2.step", "parts/sla/touchpin-2-sla-test.step"))]
        self.assertEqual(len(shared_rows), 2)
        self.assertEqual(len({row["asset_id"] for row in shared_rows}), 1)
        self.assertEqual(len({row["local_url"] for row in shared_rows}), 2)


if __name__ == "__main__":
    unittest.main()
