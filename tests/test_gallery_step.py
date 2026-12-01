"""Tiny offline fixtures for original STEP provenance and counting boundaries."""

import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from cadlearn import gallery_step as gallery
from cadlearn import assembly_catalog as catalog


def put(root, name, raw):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(raw)
    return {"path": name, "bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}


def metadata(tree=False):
    value = {"bodies": {"a": {"name": "A", "step": "a.step"}, "b": {"name": "B", "step": "b.step"}},
             "components": {"root": {}, "part": {}}, "root": {"component": "root", "bodies": {"a": {}, "b": {}}},
             "occurrences": {}, "tree": {"root": {}}, "properties": {"body_count": 2},
             "joints": None, "as_built_joints": None, "contacts": None}
    if tree:
        value["root"]["bodies"] = {}
        value["occurrences"] = {"one": {"component": "part", "bodies": {"a": {}, "b": {}}},
                                "two": {"component": "part", "bodies": {"a": {}, "b": {}}, "is_visible": False}}
        value["tree"]["root"] = {"one": {}, "two": {}}
    return value


def gallery_fixture(root, tree=False, valid=True):
    body = metadata(tree)
    identifier = "f360-12345_1234abcd"
    prefix = gallery.DATA + "/originals/" + identifier + "/"
    files = []
    for name, raw in [("a.step", b"ISO-10303-21;\nEND-ISO-10303-21;"),
                      ("b.step", b"ISO-10303-21;\nEND-ISO-10303-21;"),
                      ("assembly.step", b"ISO-10303-21;\nDATA;\nENDSEC;\nEND-ISO-10303-21;"),
                      ("assembly.json", json.dumps(body).encode())]:
        files.append({**put(root, prefix + name, raw), "archive_sha256": "c" * 64,
                      "format": Path(name).suffix[1:].upper()})
    case = {"id": identifier, "source_id": "12345_1234abcd", "source_project_id": "12345", "format": "STEP",
            "source_complete": True, "sequence_kind": "not_provided", "local_physics_verified": False,
            "title": "Test-only source project", "source_dataset": "Test-only Gallery", "source_url": "https://example.org/source.7z",
            "source_documentation_url": "https://example.org/docs", "files": files, "independent_body_step_count": 2}
    receipt = {"schema_version": 1, "format": "STEP", "source_geometry_converted_from_obj": False,
               "downloaded_complete_count": 1, "archive": {"sha256": "c" * 64}, "cases": [case], "license": "Test-only-not-a-license"}
    acquisition = put(root, catalog.GALLERY_RECEIPT, json.dumps(receipt).encode())
    main = next(row for row in files if row["path"].endswith("assembly.step"))
    audit = {"checked_assembly_count": 1, "source_collection_sha256": acquisition["sha256"],
             "cases": [{"id": identifier, "source_sha256": main["sha256"], "status": "ok", "faces": 2, "solids": 2,
                        "surface_types": {"Plane": 2}, "brep_valid": valid, "errors": []}]}
    put(root, catalog.GALLERY_AUDIT, json.dumps(audit).encode())
    return receipt, audit


class GalleryMetadataTests(unittest.TestCase):
    def test_multibody_is_not_component_assembly_or_factory_bom(self):
        result = gallery.metadata_counts(metadata(), {"a.step", "b.step"})
        self.assertEqual(result["structure_kind"], "multi_body_design")
        self.assertEqual(result["component_instance_count"], 0)
        self.assertEqual(result["geometry_body_instance_count"], 2)
        self.assertIsNone(result["physical_bom_count"])

    def test_repeated_instances_and_visibility_stay_separate(self):
        result = gallery.metadata_counts(metadata(True), {"a.step", "b.step"})
        self.assertEqual(result["structure_kind"], "component_tree")
        self.assertEqual(result["body_definition_count"], 2)
        self.assertEqual(result["geometry_body_instance_count"], 4)
        self.assertEqual(result["visible_geometry_body_instance_count"], 2)
        self.assertFalse(result["body_instance_count_agrees"])
        self.assertTrue(result["visible_body_instance_count_agrees"])

    def test_hidden_ancestor_hides_descendant_geometry(self):
        data = metadata(True)
        data["tree"]["root"] = {"two": {"one": {}}}
        result = gallery.metadata_counts(data, {"a.step", "b.step"})
        self.assertEqual(result["visible_geometry_body_instance_count"], 0)

    def test_missing_or_extra_body_step_is_not_complete(self):
        result = gallery.metadata_counts(metadata(), {"a.step", "extra.step"})
        self.assertFalse(result["body_step_file_coverage_complete"])
        self.assertEqual(result["missing_body_step_ids"], ["b"])
        self.assertEqual(result["unreferenced_body_step_files"], ["extra.step"])

    def test_broken_occurrence_tree_and_body_references_fail(self):
        for mutation in [lambda data: data["tree"]["root"].clear(),
                         lambda data: data["tree"]["root"].update({"unknown": {}}),
                         lambda data: data["occurrences"]["one"]["bodies"].update({"missing": {}})]:
            data = metadata(True)
            mutation(data)
            with self.assertRaises(ValueError):
                gallery.metadata_counts(data, {"a.step", "b.step"})

    def test_unsafe_json_and_member_names_fail(self):
        for raw in [b'{"a":1,"a":2}', b'{"a":NaN}', b'{"a":1e999}']:
            with self.assertRaises(ValueError):
                gallery.parse_json(raw)
        for name in ["../x.step", "/x.step", "a/../b.step", "a\\b.step", "a//b.step", "a:b.step", "x\n.step"]:
            with self.assertRaises(ValueError):
                gallery.safe_name(name)


class GalleryCatalogTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def test_row_keeps_step_format_real_file_counts_and_no_process(self):
        gallery_fixture(self.root, tree=True)
        rows, summary = catalog.gallery_rows(self.root)
        self.assertEqual(summary["component_tree_count"], 1)
        self.assertEqual(summary["independent_body_step_files"], 2)
        self.assertEqual(rows[0]["format"], "STEP")
        self.assertEqual(len(rows[0]["parts"]), 2)
        self.assertIsNone(rows[0]["physical_bom_count"])
        self.assertFalse(rows[0]["local_physics_verified"])
        self.assertEqual(rows[0]["sequence_kind"], "not_provided")

    def test_invalid_brep_is_counted_without_claiming_read_failure(self):
        gallery_fixture(self.root, valid=False)
        rows, summary = catalog.gallery_rows(self.root)
        self.assertEqual(summary["brep_read_ok_count"], 1)
        self.assertEqual(summary["brep_invalid_count"], 1)
        self.assertFalse(rows[0]["brep_valid"])

    def test_changed_original_fails_closed(self):
        receipt, _ = gallery_fixture(self.root)
        (self.root / receipt["cases"][0]["files"][0]["path"]).write_bytes(b"changed")
        with self.assertRaises(ValueError):
            catalog.gallery_rows(self.root)

    def test_symlink_and_fake_step_are_rejected(self):
        record = put(self.root, "fake.step", b"This is OBJ, not STEP")
        with self.assertRaises(ValueError):
            catalog.verify_source(self.root, record)
        (self.root / "alias.step").symlink_to(self.root / "fake.step")
        with self.assertRaises(ValueError):
            catalog.verify_source(self.root, {**record, "path": "alias.step"})

    def test_incomplete_audit_is_not_claimed_complete(self):
        _, audit = gallery_fixture(self.root)
        audit["cases"] = []
        put(self.root, catalog.GALLERY_AUDIT, json.dumps(audit).encode())
        with self.assertRaises(ValueError):
            catalog.gallery_rows(self.root)

    def test_csv_is_explicit_utf8_and_blocks_formula_names(self):
        raw = catalog.csv_report({"cases": [{"id": "a", "title": " =1+1", "format": "OBJ", "physical_bom_count": None}]})
        self.assertTrue(raw.startswith(b"\xef\xbb\xbf"))
        text = raw.decode("utf-8-sig")
        self.assertIn("' =1+1", text)
        self.assertIn("physical_bom_count", text)
        self.assertIn("OBJ", text)

    def test_embedded_source_text_cannot_close_script(self):
        for name in ("assembly-catalog.template.html", "assembly-catalog.css", "assembly-catalog.js"):
            put(self.root, "web/" + name, (ROOT / "web" / name).read_bytes())
        raw = catalog.render_report(self.root, {"cases": [{"title": "</script><script>alert(1)</script>"}]})
        self.assertNotIn(b"<script>alert(1)</script>", raw)
        self.assertIn(b"\\u003c/script\\u003e", raw)


if __name__ == "__main__":
    unittest.main()
