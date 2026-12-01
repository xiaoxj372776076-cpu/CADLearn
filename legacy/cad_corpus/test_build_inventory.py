"""Offline inventory and published-association regression tests."""

from __future__ import annotations

import hashlib
import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from build_inventory import INTEGRITY_KEYS, build, enrich_record, published_pairs, source_assets


STEP_BYTES = b"ISO-10303-21;\nHEADER;\nENDSEC;\nDATA;\nENDSEC;\nEND-ISO-10303-21;\n"
PDF_BYTES = b"%PDF-1.7\n% synthetic offline test fixture\n%%EOF\n"
DXF_BYTES = b"0\nSECTION\n2\nENTITIES\n0\nENDSEC\n0\nEOF\n"


class InventoryTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / "corpus"
        (self.root / "sources").mkdir(parents=True)

    @staticmethod
    def write_json(path: Path, value) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value) + "\n", encoding="utf-8")

    @staticmethod
    def append_jsonl(path: Path, record: dict) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as output:
            output.write(json.dumps(record) + "\n")

    def records(self, name: str) -> list[dict]:
        return [json.loads(line) for line in (self.root / name).read_text(encoding="utf-8").splitlines()]

    def asset(self, name: str, payload: bytes, *, source: str = "example",
              status: str = "downloaded", **metadata) -> dict:
        directory = self.root / "sources" / source
        subdirectory = "assets" if status == "downloaded" else "extracted"
        path = directory / subdirectory / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(payload)
        record = {
            "title": name,
            "status": status,
            "format": path.suffix.lower().lstrip("."),
            "relative_path": str(path.relative_to(directory)),
            "sha256": hashlib.sha256(payload).hexdigest(),
            "bytes": len(payload),
            "download_url": "https://example.invalid/" + source + "/" + name,
            "final_url": "https://example.invalid/" + source + "/" + name,
            "retrieved_at": "2026-11-28T00:00:00+00:00",
            "source_site": "example.invalid",
            "source_page": "https://example.invalid/product",
            "training_permission": "unverified",
            **metadata,
        }
        manifest = "manifest.jsonl" if status == "downloaded" else "extracted_manifest.jsonl"
        self.append_jsonl(directory / manifest, record)
        return record

    def reviewed(self, records: list[dict]) -> None:
        self.write_json(self.root / "sources" / "example" / "reviewed_assets.json", {"assets": records})

    def event(self, url: str, **metadata) -> None:
        self.append_jsonl(self.root / "sources" / "example" / "manifest.jsonl", {
            "status": "failed", "download_url": url, "reason": "synthetic network failure", **metadata,
        })

    def test_network_zip_and_extracted_step_counts_are_separate(self) -> None:
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("part.step", STEP_BYTES)
        parent = self.asset("bundle.zip", buffer.getvalue(), pair_id="family", pairing_scope="product_family")
        self.asset("part.step", STEP_BYTES, status="extracted", pair_id="family", pairing_scope="product_family",
                   parent_archive_sha256=parent["sha256"], archive_member="part.step",
                   download_url=parent["download_url"])
        self.asset("drawing.pdf", PDF_BYTES, pair_id="family", pairing_scope="product_family")
        summary = build(self.root)
        self.assertEqual(summary["unique_downloaded_files"], 2)
        self.assertEqual(summary["unique_assets_including_extracted"], 3)
        self.assertEqual(summary["extracted_member_files"], 1)
        self.assertEqual(summary["downloaded_step_files"], 0)
        self.assertEqual(summary["available_step_files_including_extracted"], 1)
        self.assertEqual(summary["product_family_associations"], 1)
        self.assertEqual(summary["collection_status"], "public_cad_and_drawings_partial_corpus")

    def test_same_sha_is_deduplicated_with_provenance_and_multiple_pairs(self) -> None:
        first = self.asset("part.step", STEP_BYTES, source="first", pair_id="first", pairing_scope="exact_product")
        self.asset("same.step", STEP_BYTES, source="second", pair_id="second", pairing_scope="exact_product")
        self.asset("first.pdf", PDF_BYTES + b"first", pair_id="first", pairing_scope="exact_product")
        self.asset("second.pdf", PDF_BYTES + b"second", pair_id="second", pairing_scope="exact_product")
        summary = build(self.root)
        self.assertEqual(summary["unique_assets_including_extracted"], 3)
        self.assertEqual(summary["available_step_files_including_extracted"], 1)
        self.assertEqual(summary["exact_manufacturer_product_pairs"], 2)
        step = next(item for item in self.records("inventory.jsonl") if item["sha256"] == first["sha256"])
        self.assertEqual({item["pair_id"] for item in step["provenance"]}, {"first", "second"})
        self.assertEqual(len(step["provenance"]), 2)
        self.assertEqual({item["pair_id"] for item in self.records("pair_index.jsonl")}, {"first", "second"})

    def test_reviewed_metadata_cannot_overwrite_integrity_fields(self) -> None:
        record = self.asset("part.step", STEP_BYTES)
        annotation = {key: "malicious replacement" for key in INTEGRITY_KEYS}
        annotation["download_url"] = record["download_url"]
        annotation.update({"title": "Reviewed product", "pair_id": "reviewed:part", "product_id": "P-1"})
        enriched = enrich_record(record, {record["download_url"]: annotation}, {})
        for key in INTEGRITY_KEYS:
            with self.subTest(key=key):
                self.assertEqual(enriched[key], record[key])
        self.assertEqual(enriched["title"], "Reviewed product")
        self.assertEqual(enriched["pair_id"], "reviewed:part")

    def test_later_reviewed_annotations_enrich_existing_manifest(self) -> None:
        record = self.asset("part.step", STEP_BYTES)
        self.reviewed([{"download_url": record["download_url"], "sha256": "not authoritative", "bytes": 0,
                        "status": "failed", "pair_id": "late:part", "pairing_scope": "exact_product"}])
        acquired, events = source_assets(self.root)
        self.assertEqual(events, [])
        self.assertEqual(acquired[0]["pair_id"], "late:part")
        self.assertEqual(acquired[0]["sha256"], record["sha256"])
        self.assertEqual(acquired[0]["bytes"], len(STEP_BYTES))
        self.assertEqual(acquired[0]["status"], "downloaded")

    def test_repository_zip_single_root_directory_maps_published_source_path(self) -> None:
        repository = "https://github.com/example/project"
        record = self.asset("part.step", STEP_BYTES, status="extracted", source_repository=repository,
                            source_revision="abc123", archive_member="project-abc123/CAD/part.step")
        item = {"download_url": "https://raw.githubusercontent.com/example/project/abc123/CAD/part.step",
                "source_repository": repository, "source_revision": "abc123", "source_path": "CAD/part.step",
                "pair_id": "part:rev1", "part_id": "part", "title": "Official part"}
        self.reviewed([item])
        acquired, _ = source_assets(self.root)
        self.assertTrue(acquired[0]["archive_source_path_matched"])
        self.assertEqual(acquired[0]["published_download_url"], item["download_url"])
        self.assertEqual(acquired[0]["pair_id"], "part:rev1")
        self.assertEqual(acquired[0]["sha256"], record["sha256"])
        self.assertEqual(acquired[0]["download_url"], record["download_url"])

    def test_repository_revision_mismatch_is_not_paired(self) -> None:
        repository = "https://github.com/example/project"
        self.asset("part.step", STEP_BYTES, status="extracted", source_repository=repository,
                   source_revision="old", archive_member="project-old/CAD/part.step")
        self.reviewed([{"download_url": "https://example.invalid/new-part.step", "source_repository": repository,
                        "source_revision": "new", "source_path": "CAD/part.step", "pair_id": "new:part"}])
        acquired, _ = source_assets(self.root)
        self.assertNotIn("archive_source_path_matched", acquired[0])
        self.assertNotIn("pair_id", acquired[0])

    def test_manual_pdf_is_not_a_workflow_drawing(self) -> None:
        self.asset("manual.pdf", PDF_BYTES, asset_role="assembly_manual")
        build(self.root)
        manual = self.records("inventory.jsonl")[0]["workflow_alignment"]
        self.assertIsNone(manual["drawing_reference"])
        self.assertIsNotNone(manual["assembly_process_reference"])
        self.assertIsNone(manual["assembly_process"])

    def test_manual_pdf_does_not_complete_a_drawing_step_association(self) -> None:
        self.asset("part.step", STEP_BYTES, pair_id="manual:part", pairing_scope="exact_product")
        self.asset("manual.pdf", PDF_BYTES, pair_id="manual:part", pairing_scope="exact_product",
                   asset_role="assembly_manual")
        acquired, _ = source_assets(self.root)
        pair = published_pairs(acquired)[0]
        self.assertEqual(pair["association_status"], "incomplete")
        self.assertEqual(pair["drawing_files"], [])
        self.assertEqual(build(self.root)["published_associations_with_local_step_and_drawing"], 0)

    def test_exact_family_and_cutting_profile_pair_scopes_remain_distinct(self) -> None:
        for name, scope in (("exact", "exact_product"), ("family", "product_family")):
            self.asset(name + ".step", STEP_BYTES + name.encode(), pair_id=name, pairing_scope=scope)
            self.asset(name + ".pdf", PDF_BYTES + name.encode(), pair_id=name, pairing_scope=scope)
        self.asset("profile.step", STEP_BYTES + b"profile", pair_id="profile")
        self.asset("profile.dxf", DXF_BYTES, pair_id="profile",
                   drawing_kind="2D_cutting_profile_not_dimensioned_engineering_sheet")
        summary = build(self.root)
        self.assertEqual(summary["published_associations_with_local_step_and_drawing"], 3)
        self.assertEqual(summary["exact_manufacturer_product_pairs"], 1)
        self.assertEqual(summary["product_family_associations"], 1)
        self.assertEqual(summary["cutting_profile_part_revision_pairs"], 1)
        pairs = {pair["pair_id"]: pair for pair in self.records("pair_index.jsonl")}
        self.assertEqual(pairs["profile"]["drawing_kind"], "cutting_profile")
        self.assertEqual(pairs["profile"]["pairing_scope"], "published_cutting_profile_part_revision")
        self.assertEqual(pairs["exact"]["drawing_kind"], "published_dimensioned_drawing")
        self.assertFalse(pairs["exact"]["geometric_pair_consistency_verified"])
        self.assertEqual(summary["geometrically_validated_drawing_step_pairs"], 0)

    def test_step_only_association_remains_incomplete(self) -> None:
        self.asset("part.step", STEP_BYTES, pair_id="part", pairing_scope="exact_product")
        summary = build(self.root)
        self.assertEqual(summary["published_associations_with_local_step_and_drawing"], 0)
        self.assertEqual(self.records("pair_index.jsonl")[0]["association_status"], "incomplete")

    def test_failed_retry_history_is_retained_but_success_removes_unresolved_url(self) -> None:
        url = "https://example.invalid/example/part.step"
        self.event(url)
        self.asset("part.step", STEP_BYTES)
        summary = build(self.root)
        self.assertEqual(summary["failed_or_skipped_download_events"], 1)
        self.assertEqual(summary["unresolved_reviewed_download_urls"], [])
        acquired, events = source_assets(self.root)
        self.assertEqual(len(acquired), 1)
        self.assertEqual(len(events), 1)

    def test_unresolved_failed_url_does_not_need_a_local_asset(self) -> None:
        url = "https://example.invalid/missing.step"
        self.event(url)
        summary = build(self.root)
        self.assertEqual(summary["unique_assets_including_extracted"], 0)
        self.assertEqual(summary["unresolved_reviewed_download_urls"], [url])

    def test_missing_downloaded_file_is_rejected(self) -> None:
        record = self.asset("part.step", STEP_BYTES)
        (self.root / "sources" / "example" / record["relative_path"]).unlink()
        with self.assertRaisesRegex(ValueError, "Integrity check failed"):
            build(self.root)

    def test_changed_size_is_rejected_for_extracted_file(self) -> None:
        record = self.asset("part.step", STEP_BYTES, status="extracted")
        path = self.root / "sources" / "example" / record["relative_path"]
        path.write_bytes(STEP_BYTES + b"changed")
        with self.assertRaisesRegex(ValueError, "Integrity check failed"):
            source_assets(self.root)

    def test_same_size_hash_tampering_is_rejected_without_overwriting_previous_inventory(self) -> None:
        record = self.asset("part.step", STEP_BYTES)
        build(self.root)
        prior_inventory = (self.root / "inventory.jsonl").read_bytes()
        path = self.root / "sources" / "example" / record["relative_path"]
        path.write_bytes(STEP_BYTES[:-1] + b" ")
        with self.assertRaisesRegex(ValueError, "Integrity check failed"):
            build(self.root)
        self.assertEqual((self.root / "inventory.jsonl").read_bytes(), prior_inventory)

    def test_orla_provider_component_metadata_derives_pairs(self) -> None:
        annotations = []
        for name, payload in (("part.step", STEP_BYTES), ("part.pdf", PDF_BYTES)):
            record = self.asset(name, payload)
            annotations.append({"download_url": record["download_url"], "source_site": "OrlaMechCAD-Nano",
                                "product_id": "ORL-001", "license": "Synthetic test metadata"})
        self.reviewed(annotations)
        summary = build(self.root)
        self.assertEqual(summary["provider_catalog_component_pairs"], 1)
        pair = self.records("pair_index.jsonl")[0]
        self.assertEqual(pair["pair_id"], "orla:ORL-001")
        self.assertEqual(pair["pairing_scope"], "provider_catalog_component")
        self.assertEqual(summary["training_approved_files"], 0)

    def test_pdf_page_counts_and_geometry_checks_join_by_hash(self) -> None:
        step = self.asset("part.step", STEP_BYTES)
        pdf = self.asset("drawing.pdf", PDF_BYTES)
        self.write_json(self.root / "sources" / "example" / "pdf_links.json", [
            {"sha256": pdf["sha256"], "pages": 4, "drawing_page_candidates": [2, 3]},
        ])
        self.append_jsonl(self.root / "geometry_checks.jsonl", {"sha256": step["sha256"], "status": "readable"})
        summary = build(self.root)
        self.assertEqual(summary["inspected_pdf_pages"], 4)
        self.assertEqual(summary["step_kernel_readable_files"], 1)
        self.assertEqual(summary["geometrically_validated_drawing_step_pairs"], 0)

    def test_assembly_geometry_does_not_invent_code_or_process_labels(self) -> None:
        self.asset("assembly.step", STEP_BYTES, asset_role="assembly_step_model")
        build(self.root)
        alignment = self.records("inventory.jsonl")[0]["workflow_alignment"]
        self.assertIsNotNone(alignment["assembled_product_reference"])
        self.assertIsNone(alignment["cadquery_code"])
        self.assertIsNone(alignment["assembly_process"])


if __name__ == "__main__":
    unittest.main()
