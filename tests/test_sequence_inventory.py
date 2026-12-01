"""Offline, tiny metadata fixtures for the atlas's separate collection links."""

import copy
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from cadlearn import sequence_inventory as inventory


def write(root, relative, raw):
    target = root / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(raw)
    return hashlib.sha256(raw).hexdigest()


def write_json(root, relative, value):
    return write(root, relative, json.dumps(value, allow_nan=False).encode("utf-8"))


def sequence_fixture(root, count=500):
    digest = write_json(root, inventory.RECEIPT, {"test_only": True})
    cases = [{"id": "ab-" + str(index), "source_id": str(index), "title": "Test assembly " + str(index),
              "source_url": "https://zenodo.org/records/19742725", "source_dataset": "AssemblyBench v1",
              "geometry_fingerprint": hashlib.sha256(str(index).encode("ascii")).hexdigest(),
              "part_instance_count": 2 + index % 19, "independent_part_file_count": 2 + index % 19,
              "sequence_kind": "research_generated_trajectory", "local_physics_verified": False,
              "thumbnail_url": "assembly-sequences/thumbnails/ab-" + str(index) + ".svg"}
             for index in range(count)]
    summary = {"assembly_count": count, "part_instance_count": sum(case["part_instance_count"] for case in cases),
               "source_count": 1, "source_generated_trajectory_count": count, "author_manual_count": 0,
               "local_physics_verified_count": 0}
    index = {"schema_version": 1, "source_receipt_sha256": digest, "cases": cases, "summary": summary}
    audit = {"schema_version": 1, "source_receipt_sha256": digest, "summary": copy.deepcopy(summary),
             "cases": [{"id": case["id"]} for case in cases], "excluded_invalid": [{"id": "test-rejected"}],
             "excluded_duplicates": []}
    write_json(root, inventory.INDEX, index)
    write_json(root, inventory.AUDIT, audit)
    return index, audit


def author_fixture(root, with_audit=True):
    products, audits = [], []
    for index in range(5):
        variants = []
        for version in range(2 if index == 1 else 1):
            product_id, variant_id = "test-product-" + str(index), str(index) + str(version)
            files = []
            for role, suffix, raw in (("obj_archive", "zip", b"Test-only archive"),
                                      ("author_manual_pdf", "pdf", b"Test-only manual")):
                local = "originals/" + product_id + "/" + variant_id + "." + suffix
                digest = write(root, inventory.AUTHOR_COLLECTION + "/" + local, raw)
                files.append({"role": role, "local_path": local, "bytes": len(raw), "sha256": digest})
            variants.append({"id": variant_id, "files": files, "counts": {"obj_object_definitions": 9}})
            audits.append({"product_id": product_id, "variant_id": variant_id,
                           "model_part_instance_count": 9 if index < 4 else None,
                           "distinct_part_definition_count": None, "manual_bom_count": 8,
                           "count_status": "test-only-unresolved", "count_note": "Not a certified BOM.",
                           "previews": []})
        products.append({"id": product_id, "title": "Test-only product", "variants": variants,
                         "source_url": "https://github.com/IKEA/IKEA3DAssemblyDataset",
                         "process": {"rights_status": "test-only-not-cleared"}})
    collection = {"schema_version": 1, "source_commit": inventory.IKEA_COMMIT, "process_kind": "author_manual",
                  "machine_trajectories": False, "distinct_products": 5, "geometry_versions": 6,
                  "products": products}
    digest = write_json(root, inventory.AUTHOR_RECEIPT, collection)
    audit = {"schema_version": 1, "source_collection_sha256": digest, "variants": audits}
    if with_audit:
        write_json(root, inventory.AUTHOR_AUDIT, audit)
    return collection, audit


class TemporaryRoot:
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)


class SequenceLinksTests(TemporaryRoot, unittest.TestCase):
    def test_absent_collection_is_not_fabricated(self):
        self.assertIsNone(inventory.sequence_links(self.root))
        self.assertIsNone(inventory.author_links(self.root))

    def test_sequence_summary_and_featured_links_stay_separate(self):
        index, _ = sequence_fixture(self.root)
        result = inventory.sequence_links(self.root)
        self.assertEqual(result["summary"], index["summary"])
        self.assertEqual(len(result["featured_cases"]), 12)
        self.assertEqual(len({case["id"] for case in result["featured_cases"]}), 12)
        self.assertEqual(result["excluded_invalid_count"], 1)
        self.assertEqual(result["summary"]["author_manual_count"], 0)

    def test_below_target_not_accepted_for_atlas(self):
        sequence_fixture(self.root, 499)
        with self.assertRaisesRegex(ValueError, "at least 500"):
            inventory.sequence_links(self.root)

    def test_duplicate_id_or_final_mesh_rejected(self):
        index, _ = sequence_fixture(self.root)
        for key in ("id", "geometry_fingerprint"):
            changed = copy.deepcopy(index)
            changed["cases"][1][key] = changed["cases"][0][key]
            write_json(self.root, inventory.INDEX, changed)
            with self.subTest(key=key), self.assertRaises(ValueError):
                inventory.sequence_links(self.root)

    def test_physics_author_or_count_claim_cannot_be_silently_changed(self):
        index, _ = sequence_fixture(self.root)
        for key, value in (("local_physics_verified", True), ("sequence_kind", "author_manual"),
                           ("independent_part_file_count", 1), ("part_instance_count", True)):
            changed = copy.deepcopy(index)
            changed["cases"][0][key] = value
            write_json(self.root, inventory.INDEX, changed)
            with self.subTest(key=key), self.assertRaises(ValueError):
                inventory.sequence_links(self.root)

    def test_acquisition_digest_or_summary_mismatch_rejected(self):
        index, audit = sequence_fixture(self.root)
        audit["source_receipt_sha256"] = "0" * 64
        write_json(self.root, inventory.AUDIT, audit)
        with self.assertRaisesRegex(ValueError, "provenance"):
            inventory.sequence_links(self.root)
        index, audit = sequence_fixture(self.root)
        audit["summary"]["part_instance_count"] += 1
        write_json(self.root, inventory.AUDIT, audit)
        with self.assertRaisesRegex(ValueError, "summary"):
            inventory.sequence_links(self.root)


class AuthorLinksTests(TemporaryRoot, unittest.TestCase):
    def test_five_products_six_versions_not_six_assemblies_or_trajectories(self):
        author_fixture(self.root)
        result = inventory.author_links(self.root)
        self.assertEqual((result["product_count"], result["version_count"], result["machine_trajectory_count"]),
                         (5, 6, 0))
        self.assertEqual(result["cases"][0]["model_part_instance_count"], 9)
        self.assertEqual(result["cases"][0]["manual_bom_count"], 8)
        self.assertIsNone(result["cases"][4]["model_part_instance_count"])
        self.assertTrue(all(case["sequence_kind"] == "author_manual" for case in result["cases"]))

    def test_missing_audit_does_not_certify_obj_labels_as_physical_parts(self):
        author_fixture(self.root, with_audit=False)
        result = inventory.author_links(self.root)
        self.assertTrue(all(case["model_part_instance_count"] is None for case in result["cases"]))
        self.assertTrue(all(case["manual_bom_count"] is None for case in result["cases"]))
        self.assertIsNone(result["audit_url"])

    def test_changed_source_file_and_unbound_audit_rejected(self):
        collection, audit = author_fixture(self.root)
        item = collection["products"][0]["variants"][0]["files"][0]
        write(self.root, inventory.AUTHOR_COLLECTION + "/" + item["local_path"], b"Changed archive")
        with self.assertRaisesRegex(ValueError, "source receipt"):
            inventory.author_links(self.root)
        author_fixture(self.root)
        audit["source_collection_sha256"] = "0" * 64
        write_json(self.root, inventory.AUTHOR_AUDIT, audit)
        with self.assertRaisesRegex(ValueError, "not bound"):
            inventory.author_links(self.root)

    def test_diagram_preview_bound_to_original_audit(self):
        _, audit = author_fixture(self.root)
        raw = b"Test-only preview bytes"
        relative = "reports/assembly-author-manuals/previews/test.png"
        digest = write(self.root, relative, raw)
        audit["variants"][0]["previews"] = [{"path": relative, "bytes": len(raw), "sha256": digest,
                                             "role": "assembled_diagram"}]
        write_json(self.root, inventory.AUTHOR_AUDIT, audit)
        self.assertEqual(inventory.author_links(self.root)["cases"][0]["thumbnail_url"],
                         "assembly-author-manuals/previews/test.png")
        write(self.root, relative, b"Changed preview")
        with self.assertRaisesRegex(ValueError, "preview"):
            inventory.author_links(self.root)


if __name__ == "__main__":
    unittest.main()
