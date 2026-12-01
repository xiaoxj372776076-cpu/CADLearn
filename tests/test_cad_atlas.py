"""Packaging checks for honest counts and a safe, network-free atlas shell."""

import base64
from contextlib import redirect_stdout
import gzip
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import re
import tempfile
import unittest
from unittest import mock


MODULE = Path(__file__).resolve().parents[1] / "tools/build_cad_atlas.py"
spec = importlib.util.spec_from_file_location("cad_atlas_builder", MODULE)
atlas = importlib.util.module_from_spec(spec)
spec.loader.exec_module(atlas)


class CADAtlasTests(unittest.TestCase):
    def test_build_cli_uses_snapshot_by_default_and_writes_a_relative_report_receipt(self):
        for arguments, import_legacy in (([], False), (["--import-legacy"], True)):
            with self.subTest(import_legacy=import_legacy), tempfile.TemporaryDirectory() as directory:
                root = Path(directory).resolve()
                web = root / "web"
                web.mkdir()
                (web / "cad-atlas.template.html").write_text("__ATLAS_CSS__ __ATLAS_JS__ __ATLAS_DATA__")
                (web / "cad-atlas.css").write_text("")
                (web / "cad-atlas.js").write_text("")
                with mock.patch.object(atlas, "ROOT", root), \
                     mock.patch.object(atlas, "load_new_assets", return_value=([], {})), \
                     mock.patch("cadlearn.atlas_inventory.build_existing_assets", return_value=([], [], [])) as loader, \
                     mock.patch.object(atlas, "build_payload", return_value={"meta": {"built_at": "fixture"}}), \
                     redirect_stdout(io.StringIO()):
                    atlas.main(["--skip-previews", *arguments])
                loader.assert_called_once_with(root, import_legacy=import_legacy)
                receipt = json.loads((root / "reports/cad-atlas-build.json").read_text())
                report = root / "reports/cad-atlas.html"
                self.assertEqual(receipt["report"], "reports/cad-atlas.html")
                self.assertEqual(receipt["report_bytes"], report.stat().st_size)
                self.assertEqual(receipt["report_sha256"], hashlib.sha256(report.read_bytes()).hexdigest())

    def test_json_cannot_break_out_of_script_element(self):
        payload = {"unsafe": "</script><script>bad()</script>", "html": "<h1>actual report</h1>"}
        template = "<style>__ATLAS_CSS__</style><script type='application/json'>__ATLAS_DATA__</script><script>__ATLAS_JS__</script>"
        output = atlas.render_atlas(payload, template, "css", "js")
        self.assertNotIn("<script>bad()", output)
        raw = re.search(r"application/json'>(.*?)</script>", output).group(1)
        self.assertEqual(json.loads(raw), payload)

    def test_missing_and_duplicate_template_markers_are_rejected(self):
        for template in ("__ATLAS_CSS__ __ATLAS_JS__", "__ATLAS_CSS__ __ATLAS_CSS__ __ATLAS_JS__ __ATLAS_DATA__"):
            with self.assertRaises(ValueError):
                atlas.render_atlas({}, template, "", "")

    def test_compression_is_lossless_and_bound_to_actual_utf8_bytes(self):
        payload = {"text": "</script><h1>学习</h1>", "mesh": {"vertices": "base64 payload"}}
        template = "__ATLAS_CSS__<script type='application/json'>__ATLAS_DATA__</script>__ATLAS_JS__"
        output = atlas.render_atlas(payload, template, "css", "js", compress=True)
        envelope = json.loads(re.search(r"application/json'>(.*?)</script>", output).group(1))
        self.assertEqual(envelope["encoding"], "gzip-base64")
        raw = gzip.decompress(base64.b64decode(envelope["content"], validate=True))
        self.assertEqual(len(raw), envelope["uncompressed_bytes"])
        self.assertEqual(hashlib.sha256(raw).hexdigest(), envelope["payload_sha256"])
        self.assertEqual(json.loads(raw), payload)
        self.assertNotIn("<h1>", output)

    def test_cache_compatibility_is_exactly_one_annotation_not_algorithm_changes(self):
        old = b"geometry algorithm\n" + atlas._LEGACY_DEFLECTION_NOTE + b"\nmore code"
        current = old.replace(atlas._LEGACY_DEFLECTION_NOTE, atlas._RELATIVE_DEFLECTION_NOTE)
        self.assertEqual(atlas.cache_compatible_code(current), old)
        self.assertEqual(atlas.cache_compatible_code(old), old)
        self.assertNotEqual(atlas.cache_compatible_code(current.replace(b"more code", b"different algorithm")), old)
        for malformed in (current + atlas._RELATIVE_DEFLECTION_NOTE, current + atlas._LEGACY_DEFLECTION_NOTE):
            with self.assertRaises(ValueError):
                atlas.cache_compatible_code(malformed)

    def test_cached_warning_correction_does_not_modify_other_records(self):
        warnings = ["Display tessellation: linear deflection 0.25 mm, angular tolerance 0.1 rad", "Source is invalid"]
        corrected = atlas.corrected_preview_warnings(warnings)
        self.assertEqual(corrected[0], "Display tessellation: relative linear deflection factor 0.25, angular tolerance 0.1 rad")
        self.assertEqual(corrected[1], warnings[1])
        self.assertIn("0.25 mm", warnings[0])

    def test_reused_preview_preserves_its_producer_version(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "model.step"
            path.write_bytes(b"original")
            asset = {"id": "one", "format": "step", "_path": str(path), "sha256": hashlib.sha256(b"original").hexdigest(), "warnings": []}
            settings = {"max_triangles": 10, "thumbnail_size": 32}
            cache_hash, current_hash = "0" * 64, "1" * 64
            key = atlas.preview_key(asset, settings, cache_hash)
            cache = root / ".local/atlas-previews"
            cache.mkdir(parents=True)
            (cache / (key + ".json")).write_text(json.dumps({"preview_status": "failed", "mesh": None, "thumbnail": None, "warnings": []}))
            result = atlas.preview_one(asset, root, Path("unused"), settings, cache_hash, 1, current_hash)
            self.assertTrue(result["_cache_reused"])
            self.assertEqual(result["preview_receipt"]["worker_code_sha256"], cache_hash)
            self.assertEqual(result["preview_receipt"]["current_worker_code_sha256"], current_hash)
            self.assertEqual(result["preview_receipt"]["cache_algorithm_sha256"], cache_hash)
            self.assertEqual(path.read_bytes(), b"original")

    def test_local_urls_preserve_filenames_with_spaces_and_unicode(self):
        root = Path("/tmp/CADLearn")
        self.assertEqual(atlas.relative_url(root / "datasets/one part.step", root / "reports/cad-atlas.html"), "../datasets/one%20part.step")

    def test_file_integrity_and_duplicate_hashes_are_checked(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "model.step"
            path.write_bytes(b"original")
            item = {"id": "one", "_path": str(path), "bytes": 8, "sha256": hashlib.sha256(b"original").hexdigest()}
            atlas.verify_asset_files([item])
            with self.assertRaises(ValueError):
                atlas.verify_asset_files([item, {**item, "id": "two"}])
            path.write_bytes(b"modified")
            with self.assertRaises(ValueError):
                atlas.verify_asset_files([item])

    def test_category_interleave_does_not_remove_or_duplicate_assets(self):
        records = [{"id": "a1", "category": "a"}, {"id": "a2", "category": "a"}, {"id": "b1", "category": "b"}]
        self.assertEqual([asset["id"] for asset in atlas.interleave_categories(records)], ["a1", "b1", "a2"])

    def test_preview_cache_depends_on_external_file_contents(self):
        with tempfile.TemporaryDirectory() as directory:
            dep = Path(directory) / "part.step"
            dep.write_bytes(b"first")
            asset = {"_path": str(Path(directory) / "assembly.step"), "sha256": "0" * 64,
                     "_xcaf": True, "_dependencies": [{"path": str(dep)}]}
            before = atlas.preview_key(asset, {}, "worker")
            dep.write_bytes(b"second")
            self.assertNotEqual(before, atlas.preview_key(asset, {}, "worker"))

    def test_frozen_external_dependency_cannot_change_silently(self):
        with tempfile.TemporaryDirectory() as directory:
            dep = Path(directory) / "part.step"
            dep.write_bytes(b"original")
            asset = {"_path": str(Path(directory) / "assembly.step"), "sha256": "0" * 64,
                     "_dependencies": [{"path": str(dep), "sha256": hashlib.sha256(b"original").hexdigest()}]}
            atlas.preview_key(asset, {}, "worker")
            dep.write_bytes(b"modified")
            with self.assertRaises(ValueError):
                atlas.preview_key(asset, {}, "worker")

    def test_drawing_and_native_workers_are_dispatched_separately(self):
        for file_format in ("pdf", "dxf", "stl", "PDF"):
            self.assertEqual(atlas.preview_worker({"format": file_format}), "cadlearn.drawing_preview")
        for file_format in ("step", "stp", "obj", "off"):
            self.assertEqual(atlas.preview_worker({"format": file_format}), "cadlearn.asset_preview")
        self.assertEqual(atlas.preview_worker({"format": "step", "_xcaf": True}), "cadlearn.assembly_preview")

    def test_blocked_external_reference_is_not_flattened_or_overwritten(self):
        blocked = {"id": "blocked", "format": "step", "_preview_blocked": True,
                   "preview_status": "failed", "mesh": None,
                   "warnings": ["Unverified external-reference graph"]}
        result = atlas.generate_previews([blocked], MODULE.parents[1], Path("unused"), 1, 10, 10, 1)
        self.assertEqual(result, [blocked])

    def test_unsupported_archives_have_explicit_status_without_substitute(self):
        asset = {"id": "archive", "format": "zip", "preview_status": "pending", "warnings": []}
        result = atlas.generate_previews([asset], MODULE.parents[1], Path("unused"), 1, 10, 10, 1)[0]
        self.assertEqual(result["preview_status"], "unsupported")
        self.assertIsNone(result["thumbnail"])
        self.assertIsNone(result["mesh"])
        self.assertIn("Archive retained", result["warnings"][0])

    def test_frontend_is_buildless_and_has_no_external_runtime_dependencies(self):
        root = MODULE.parents[1]
        template = (root / "web/cad-atlas.template.html").read_text()
        script = (root / "web/cad-atlas.js").read_text()
        css = (root / "web/cad-atlas.css").read_text()
        self.assertNotRegex(template, r"<(?:script|link|img)[^>]+(?:src|href)=[\"']https?://")
        self.assertNotRegex(script, r"\b(?:fetch|XMLHttpRequest|WebSocket)\s*\(")
        self.assertNotIn("@import", css)
        for marker in ("__ATLAS_CSS__", "__ATLAS_JS__", "__ATLAS_DATA__"):
            self.assertEqual(template.count(marker), 1)


if __name__ == "__main__":
    unittest.main()
