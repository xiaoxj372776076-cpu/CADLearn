"""Independent offline fixtures for receipt, source, preview and link checks."""

import base64
from collections import Counter
import copy
import gzip
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest import mock
from urllib.parse import quote

import numpy as np
from PIL import Image, ImageDraw


MODULE = Path(__file__).resolve().parents[1] / "tools/check_cad_atlas.py"
spec = importlib.util.spec_from_file_location("cad_atlas_checker", MODULE)
checker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(checker)


def png(uniform=False):
    image = Image.new("RGB", (48, 48), (242, 244, 245))
    if not uniform:
        ImageDraw.Draw(image).polygon([(8, 38), (40, 38), (24, 9)], fill=(50, 120, 160))
    stream = io.BytesIO()
    image.save(stream, format="PNG")
    return "data:image/png;base64," + base64.b64encode(stream.getvalue()).decode()


def mesh(scale=1):
    vertices = np.array([[0, 0, 0], [scale, 0, 0], [0, scale, 0]], dtype="<f4")
    triangles = np.array([[0, 1, 2]], dtype="<u4")
    return {"encoding": "base64-le", "vertices": base64.b64encode(vertices.tobytes()).decode(),
            "triangles": base64.b64encode(triangles.tobytes()).decode(), "vertex_count": 3, "triangle_count": 1,
            "bounds": {"min": [0, 0, 0], "max": [scale, scale, 0], "size": [scale, scale, 0]}}


def gzip_envelope(raw):
    return {"encoding": "gzip-base64", "uncompressed_bytes": len(raw),
            "payload_sha256": hashlib.sha256(raw).hexdigest(),
            "content": base64.b64encode(gzip.compress(raw, mtime=0)).decode("ascii")}


def embedded_envelope(envelope, identifier="atlas-data"):
    html = f'<script type="application/json" id="{identifier}">' + json.dumps(envelope) + "</script>"
    return checker.embedded_json(checker.document(html), identifier)


def compress_fixture(fixture, change=None):
    html = fixture.report.read_text()
    block = checker.document(html).json_scripts[0][1]
    raw = block.encode("utf-8")
    envelope = gzip_envelope(raw)
    if change is not None:
        change(envelope)
    fixture.report.write_text(html.replace(block, json.dumps(envelope), 1))
    encoded = fixture.report.read_bytes()
    fixture.build.update(report_sha256=hashlib.sha256(encoded).hexdigest(), report_bytes=len(encoded))
    fixture.write_json(fixture.receipt, fixture.build)
    return raw


class Fixture:
    def __init__(self, directory, count=101, kicad=False):
        self.root = Path(directory).resolve()
        self.base = self.root / "datasets/cad-assets-100"
        self.report = self.root / "reports/cad-atlas.html"
        self.receipt = self.report.parent / "cad-atlas-build.json"
        self.base.mkdir(parents=True)
        self.report.parent.mkdir()
        (self.root / "docs").mkdir()
        (self.root / "docs/note.md").write_text("Fixture document, not source code execution.\n")
        self.new = []
        self.assets = []
        for index in range(count):
            raw = f"v 0 0 0\nv {index + 1} 0 0\nv 0 {index + 1} 0\nf 1 2 3\n".encode()
            local = f"originals/fixture/part {index:03}.obj"
            path = self.base / local
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(raw)
            record = {"id": f"fixture-{index:03}", "sha256": hashlib.sha256(raw).hexdigest(), "bytes": len(raw),
                      "format": "obj", "source_type": "research_mirror", "collection": "fixture-new",
                      "source_path": f"class-{index // 5}/part-{index}.obj", "source_revision": "fixture",
                      "local_path": local, "status": "downloaded", "new_for_request": True,
                      "title": f"source title {index}", "category": "fixture category"}
            self.new.append(record)
            display = mesh(index + 1)
            self.assets.append({**record, "title": f"display category / renamed {index}",
                "category": "translated display category", "local_url": "../datasets/cad-assets-100/" + quote(local),
                "preview_status": "ok" if index < count - 1 else "failed",
                "mesh": display if index < count - 1 else None,
                "thumbnail": png() if index < count - 1 else None,
                "geometry": {"valid": False, "solids": None, "faces": 1, "unit": "unknown",
                             "vertices": 3, "triangles": 1, "bounds": display["bounds"]},
                "warnings": [] if index < count - 1 else ["Real parse failure is retained"],
                "preview_receipt": {"worker_module": "native", "settings": {"max_triangles": 3}}})
        if kicad:
            # A synthetic fixed-blob fixture tests SHA1 binding, not a claim that
            # its contents were published by the real KiCad project.
            record = self.new[0]
            raw = b"ISO-10303-21; HEADER; ENDSEC; DATA; ENDSEC; END-ISO-10303-21;\n"
            local = "originals/kicad/Fixture.3dshapes/part.step"
            path = self.base / local
            path.parent.mkdir(parents=True)
            path.write_bytes(raw)
            record.update(format="step", local_path=local, bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest(),
                          collection="kicad-open-step", source_type="open_supplement",
                          source_revision=checker.KICAD_REVISION, source_path="Fixture.3dshapes/part.step",
                          git_blob_sha1=hashlib.sha1(f"blob {len(raw)}\0".encode() + raw).hexdigest())
            self.assets[0].update(record, local_url="../datasets/cad-assets-100/" + quote(local))
            self.assets[0]["geometry"]["unit"] = "mm"
            self.write_json(self.base / "kicad-catalog.json", {"commit": checker.KICAD_REVISION, "assets": [
                {"id": record["id"], "git_blob_sha1": record["git_blob_sha1"],
                 "expected_bytes": record["bytes"], "path": record["source_path"]}]})
        old = []
        for name, file_format, status in (("drawing.dwg", "dwg", "unsupported"), ("document.pdf", "pdf", "ok")):
            raw = ("Original existing fixture " + name).encode()
            sha = hashlib.sha256(raw).hexdigest()
            local = "datasets/legacy-local/originals/" + sha + "." + file_format
            path = self.root / local
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(raw)
            record = {"id": "existing-" + sha[:16], "sha256": sha, "bytes": len(raw), "format": file_format,
                      "collection": "legacy-local", "collection_label": "Existing fixture",
                      "title": name, "category": "legacy-" + file_format, "local_path": local,
                      "source_type": "existing", "new_for_request": False, "warnings": []}
            old.append(record)
            self.assets.append({**record, "local_url": "../" + local, "preview_status": status,
                                "thumbnail": png() if status == "ok" else None, "mesh": None,
                                "geometry": None, "preview_receipt": {"worker_module": "drawing"}})
        self.write_json(self.root / "datasets/legacy-local/collection.json",
                        {"generator": "cadlearn.atlas_inventory", "files": old})
        recovery_data = {"samples": [{"id": "one", "code": "raise RuntimeError('must not execute')",
                                      "program_href": "../docs/note.md"}, {"id": "two"}],
                         "meta": {"links": {"knowledge": "../docs/note.md"}}}
        self.recovery_html = ("<!doctype html><html><body><h1>Original recovery fixture</h1>"
            '<script id="report-data" type="application/json">' + json.dumps(recovery_data) + "</script></body></html>")
        (self.report.parent / "step-recovery-10.html").write_text(self.recovery_html)
        self.payload = {"meta": {}, "assets": self.assets, "assemblies": [],
                        "sources": [{"url": "https://example.org/source", "evidence": [{"url": "../docs/note.md"}]}],
                        "knowledge": [{"link": "../docs/note.md"}],
                        "recovery": {"count": 2, "report_url": "step-recovery-10.html", "html": self.recovery_html}}
        self.write_collection()
        self.render()

    @staticmethod
    def write_json(path, value):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value, allow_nan=False))

    def write_collection(self):
        self.collection = {"target_new_assets": 100, "new_assets": len(self.new), "new_unique_sha256": len(self.new),
                           "new_bytes": sum(row["bytes"] for row in self.new), "assets": self.new,
                           "counts_by_format": dict(Counter(row["format"] for row in self.new)),
                           "counts_by_source_type": dict(Counter(row["source_type"] for row in self.new))}
        self.write_json(self.base / "collection.json", self.collection)

    def render(self, refresh_meta=True):
        new = [row for row in self.assets if row["source_type"] != "existing"]
        old = [row for row in self.assets if row["source_type"] == "existing"]
        if refresh_meta:
            self.payload["meta"] = {"built_at": "fixture", "target_new_assets": 100, "new_assets": len(new),
                "new_unique_sha256": len({row["sha256"] for row in new}), "existing_assets": len(old),
                "site_direct_assets": 0, "research_mirror_assets": sum(row["source_type"] == "research_mirror" for row in new),
                "open_supplement_assets": sum(row["source_type"] == "open_supplement" for row in new),
                "preview_assets": sum(row["preview_status"] == "ok" for row in self.assets),
                "interactive_models": sum(row["mesh"] is not None for row in self.assets),
                "new_model_previews": sum(row["mesh"] is not None for row in new),
                "formats": dict(Counter(row["format"] for row in self.assets)),
                "new_formats": dict(Counter(row["format"] for row in new)),
                "existing_formats": dict(Counter(row["format"] for row in old)),
                "preview_status_counts": dict(Counter(row["preview_status"] for row in self.assets)), "notes": []}
        for row in self.assets:
            row["display_mesh_sha256"] = (hashlib.sha256((row["mesh"]["vertices"] + row["mesh"]["triangles"]).encode()).hexdigest()
                                         if row["mesh"] else None)
        raw = json.dumps(self.payload, allow_nan=False).replace("<", "\\u003c")
        self.report.write_text('<!doctype html><html><body><a href="../docs/note.md">Document</a>'
                               '<script id="atlas-data" type="application/json">' + raw + "</script></body></html>")
        encoded = self.report.read_bytes()
        self.build = {"built_at": "fixture", "report": str(self.report), "report_sha256": hashlib.sha256(encoded).hexdigest(),
                      "report_bytes": len(encoded), "meta": copy.deepcopy(self.payload["meta"]),
                      "assembly_count": len(self.payload["assemblies"]),
                      "inputs": [{"id": row["id"], "sha256": row["sha256"], "source_type": row["source_type"],
                                  "preview_status": row["preview_status"], "mesh": row["mesh"] is not None,
                                  "warnings": row["warnings"]} for row in self.assets]}
        self.write_json(self.receipt, self.build)


class CheckCADAtlasTests(unittest.TestCase):
    def assert_failed(self, fixture, text=None):
        result = checker.check_atlas(fixture.root)
        self.assertEqual(result["status"], "failed", result)
        self.assertTrue(result["errors"])
        if text:
            self.assertIn(text.lower(), result["errors"][0]["message"].lower())
        return result

    def test_isolated_success_including_failed_unsupported_and_drawing_previews(self):
        with tempfile.TemporaryDirectory() as directory:
            fixture = Fixture(directory, count=101)
            with mock.patch("urllib.request.urlopen", side_effect=AssertionError("No network")):
                result = checker.check_atlas(fixture.root, Path("reports/cad-atlas.html"))
            self.assertEqual(result["status"], "ok", result["errors"])
            self.assertEqual((result["new_assets"], result["existing_assets"]), (101, 2))
            self.assertEqual(result["originals_verified"], 103)
            self.assertEqual(result["meshes_verified"], 100)
            self.assertEqual(result["thumbnails_verified"], 101)
            self.assertEqual(result["recovery_samples"], 2)
            self.assertGreater(result["local_links_verified"], 100)

    def test_repository_relative_build_receipt_is_portable(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "source"
            fixture = Fixture(source)
            fixture.build["report"] = "reports/cad-atlas.html"
            fixture.write_json(fixture.receipt, fixture.build)
            clone = Path(directory) / "another-checkout"
            shutil.copytree(source, clone)
            source.rename(Path(directory) / "unavailable-source")
            result = checker.check_atlas(clone)
            self.assertEqual(result["status"], "ok", result["errors"])

    def test_historical_absolute_receipt_requires_explicit_repository_origin(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "historical-source"
            fixture = Fixture(source)
            clone = Path(directory) / "another-checkout"
            shutil.copytree(source, clone)
            source.rename(Path(directory) / "unavailable-source")
            result = checker.check_atlas(clone)
            self.assertEqual(result["status"], "failed")
            fixture.write_json(clone / "datasets/snapshot-origins.json", {
                "schema_version": 1, "historical_repository_roots": [str(source.resolve())]})
            result = checker.check_atlas(clone)
            self.assertEqual(result["status"], "ok", result["errors"])

    def test_recorded_report_cannot_use_arbitrary_roots_or_a_different_file(self):
        for mutation in ("unlisted_root", "different_report", "traversal", "hidden", "symlink"):
            with self.subTest(mutation=mutation), tempfile.TemporaryDirectory() as directory:
                fixture = Fixture(directory)
                historical = fixture.root.parent / (fixture.root.name + "-history")
                fixture.write_json(fixture.root / "datasets/snapshot-origins.json", {
                    "schema_version": 1, "historical_repository_roots": [str(historical)]})
                if mutation == "unlisted_root":
                    fixture.build["report"] = str(historical.with_name(historical.name + "-unknown") / "reports/cad-atlas.html")
                elif mutation == "different_report":
                    fixture.build["report"] = str(historical / "docs/note.md")
                elif mutation == "traversal":
                    fixture.build["report"] = "reports/../reports/cad-atlas.html"
                elif mutation == "hidden":
                    hidden = fixture.root / "reports/.hidden.html"
                    hidden.write_bytes(fixture.report.read_bytes())
                    fixture.build["report"] = "reports/.hidden.html"
                else:
                    alias = fixture.root / "reports/alias.html"
                    alias.symlink_to(fixture.report)
                    fixture.build["report"] = "reports/alias.html"
                fixture.write_json(fixture.receipt, fixture.build)
                self.assert_failed(fixture)

    def test_receipt_hash_bytes_and_target_are_verified(self):
        for field in ("report_sha256", "report_bytes"):
            with self.subTest(field=field), tempfile.TemporaryDirectory() as directory:
                fixture = Fixture(directory)
                fixture.build[field] = "0" * 64 if field == "report_sha256" else fixture.build[field] + 1
                fixture.write_json(fixture.receipt, fixture.build)
                self.assert_failed(fixture, "mismatch")
        with tempfile.TemporaryDirectory() as directory:
            self.assert_failed(Fixture(directory, count=99), "at least 100")

    def test_changed_original_is_not_hidden_by_a_valid_report_receipt(self):
        with tempfile.TemporaryDirectory() as directory:
            fixture = Fixture(directory)
            path = fixture.base / fixture.new[0]["local_path"]
            path.write_bytes(path.read_bytes().replace(b"1", b"9"))
            self.assert_failed(fixture, "original SHA256")

    def test_manifest_html_old_new_and_receipt_ids_must_match(self):
        for mutation in ("missing_new", "old_as_new", "missing_old_manifest", "receipt_input"):
            with self.subTest(mutation=mutation), tempfile.TemporaryDirectory() as directory:
                fixture = Fixture(directory)
                if mutation == "missing_new":
                    fixture.assets.pop(0)
                    fixture.render()
                elif mutation == "old_as_new":
                    fixture.assets[-1]["source_type"] = "open_supplement"
                    fixture.assets[-1]["new_for_request"] = True
                    fixture.render()
                elif mutation == "missing_old_manifest":
                    path = fixture.root / "datasets/legacy-local/collection.json"
                    snapshot = json.loads(path.read_text())
                    snapshot["files"].pop()
                    fixture.write_json(path, snapshot)
                else:
                    fixture.build["inputs"].pop()
                    fixture.write_json(fixture.receipt, fixture.build)
                self.assert_failed(fixture, "IDs/counts")

    def test_meta_and_format_counts_are_not_trusted_from_the_receipt(self):
        for key in ("new_assets", "formats", "new_formats", "existing_formats", "preview_status_counts"):
            with self.subTest(key=key), tempfile.TemporaryDirectory() as directory:
                fixture = Fixture(directory)
                fixture.payload["meta"][key] = 900 if key == "new_assets" else {"fake": 900}
                fixture.render(refresh_meta=False)
                self.assert_failed(fixture, "aggregate count")

    def test_boolean_or_float_values_cannot_masquerade_as_counts(self):
        for mutation in ("meta", "format", "geometry"):
            with self.subTest(mutation=mutation), tempfile.TemporaryDirectory() as directory:
                fixture = Fixture(directory)
                if mutation == "meta":
                    fixture.payload["meta"]["site_direct_assets"] = False
                elif mutation == "format":
                    fixture.payload["meta"]["existing_formats"]["dwg"] = True
                else:
                    fixture.assets[0]["geometry"]["triangles"] = 1.0
                fixture.render(refresh_meta=False)
                self.assert_failed(fixture)

    def test_assembly_group_counts_and_asset_associations_match_the_manifest(self):
        from cadlearn.atlas_inventory import build_existing_assets

        with tempfile.TemporaryDirectory() as directory:
            fixture = Fixture(directory)
            expected = {"id": "fixture-assembly", "primary_asset_id": fixture.assets[-2]["id"],
                        "file_count": 1, "step_count": 0, "expected_file_count": 1,
                        "role_counts": {"reference": 1}, "related_asset_ids": []}

            def with_case(*args, **kwargs):
                assets, _, notes = build_existing_assets(*args, **kwargs)
                return assets, [expected], notes

            fixture.payload["assemblies"] = [copy.deepcopy(expected)]
            fixture.render()
            with mock.patch("cadlearn.atlas_inventory.build_existing_assets", side_effect=with_case):
                result = checker.check_atlas(fixture.root)
                self.assertEqual(result["status"], "ok", result["errors"])
                fixture.payload["assemblies"][0]["file_count"] = 999
                fixture.render()
                self.assert_failed(fixture, "file_count")

    def test_kicad_fixed_git_blob_hash_is_independently_computed(self):
        with tempfile.TemporaryDirectory() as directory:
            fixture = Fixture(directory, kicad=True)
            result = checker.check_atlas(fixture.root)
            self.assertEqual(result["status"], "ok", result["errors"])
            self.assertEqual(result["git_blobs_verified"], 1)
            fixture.new[0]["git_blob_sha1"] = "0" * 40
            fixture.assets[0]["git_blob_sha1"] = "0" * 40
            fixture.write_collection()
            fixture.render()
            self.assert_failed(fixture, "Git blob SHA1")

    def test_malformed_nonfinite_out_of_bounds_and_zero_area_meshes_fail(self):
        for mutation in ("encoding", "base64", "length", "nan", "index", "zero_area", "bounds", "units", "budget"):
            with self.subTest(mutation=mutation), tempfile.TemporaryDirectory() as directory:
                fixture = Fixture(directory)
                asset = fixture.assets[0]
                display = asset["mesh"]
                if mutation == "encoding":
                    display["encoding"] = "big-endian"
                elif mutation == "base64":
                    display["vertices"] = "not!base64"
                elif mutation == "length":
                    display["vertices"] = base64.b64encode(b"\0" * 32).decode()
                elif mutation == "nan":
                    display["vertices"] = base64.b64encode(np.array([[float("nan"), 0, 0], [1, 0, 0], [0, 1, 0]], dtype="<f4").tobytes()).decode()
                elif mutation in {"index", "zero_area"}:
                    triangle = [[0, 1, 99]] if mutation == "index" else [[0, 1, 1]]
                    display["triangles"] = base64.b64encode(np.array(triangle, dtype="<u4").tobytes()).decode()
                elif mutation == "bounds":
                    display["bounds"]["max"][0] = 99
                elif mutation == "units":
                    asset["geometry"]["unit"] = "mm"
                else:
                    asset["preview_receipt"]["settings"]["max_triangles"] = 0
                fixture.render()
                self.assert_failed(fixture)

    def test_thumbnails_must_be_valid_nonblank_pngs(self):
        for value in ("data:image/png;base64,broken!", "data:image/jpeg;base64,AAAA", png(uniform=True)):
            with self.subTest(value=value[:40]), tempfile.TemporaryDirectory() as directory:
                fixture = Fixture(directory)
                fixture.assets[0]["thumbnail"] = value
                fixture.render()
                self.assert_failed(fixture)

    def test_all_local_links_are_safe_existing_and_not_runtime_network_resources(self):
        for link in ("../docs/missing.md", "../../../private.step", "/etc/passwd", "javascript:bad()",
                     "//example.org/file", "%252e%252e/%252e%252e/private.step"):
            with self.subTest(link=link), tempfile.TemporaryDirectory() as directory:
                fixture = Fixture(directory)
                fixture.payload["knowledge"][0]["link"] = link
                fixture.render()
                self.assert_failed(fixture)
        with tempfile.TemporaryDirectory() as directory:
            fixture = Fixture(directory)
            text = fixture.report.read_text().replace("</body>", '<script src="https://example.org/runtime.js"></script></body>')
            fixture.report.write_text(text)
            encoded = fixture.report.read_bytes()
            fixture.build.update(report_sha256=hashlib.sha256(encoded).hexdigest(), report_bytes=len(encoded))
            fixture.write_json(fixture.receipt, fixture.build)
            self.assert_failed(fixture, "runtime resource must be local")

    def test_original_symlink_may_not_escape_the_repository(self):
        with tempfile.TemporaryDirectory() as directory, tempfile.TemporaryDirectory() as outside:
            fixture = Fixture(directory)
            original = fixture.base / fixture.new[0]["local_path"]
            external = Path(outside) / "external.obj"
            external.write_bytes(original.read_bytes())
            original.unlink()
            original.symlink_to(external)
            self.assert_failed(fixture, "escapes CADLearn")

    def test_recovery_html_and_count_must_match_the_existing_report(self):
        for mutation in ("html", "count"):
            with self.subTest(mutation=mutation), tempfile.TemporaryDirectory() as directory:
                fixture = Fixture(directory)
                fixture.payload["recovery"][mutation] = "changed original report" if mutation == "html" else 99
                fixture.render()
                self.assert_failed(fixture, "recovery")

    def test_json_is_parsed_without_eval_and_duplicate_keys_or_scripts_fail(self):
        with tempfile.TemporaryDirectory() as directory:
            fixture = Fixture(directory)
            marker = fixture.root / "executed"
            source = fixture.report.read_text()
            bad = "__import__('pathlib').Path(" + repr(str(marker)) + ").write_text('executed')"
            fixture.report.write_text(source.replace('"built_at": "fixture"', '"built_at": ' + bad, 1))
            self.assert_failed(fixture)
            self.assertFalse(marker.exists())
            fixture.report.write_text(source.replace('"meta":', '"duplicate":1,"duplicate":2,"meta":', 1))
            self.assert_failed(fixture, "duplicate JSON key")
            fixture.report.write_text(source.replace("</body>", '<script type="application/json" id="atlas-data">{}</script></body>'))
            self.assert_failed(fixture, "exactly one")

    def test_cli_accepts_root_output_receipt_and_has_nonzero_failure_exit(self):
        with tempfile.TemporaryDirectory() as directory:
            fixture = Fixture(directory)
            with mock.patch("sys.stdout", new_callable=io.StringIO) as output:
                code = checker.main(["--root", str(fixture.root), "--output", "reports/cad-atlas.html",
                                     "--receipt", "reports/cad-atlas-build.json"])
                self.assertEqual(code, 0)
                self.assertEqual(json.loads(output.getvalue())["status"], "ok")
            fixture.build["report_sha256"] = "0" * 64
            fixture.write_json(fixture.receipt, fixture.build)
            with mock.patch("sys.stdout", new_callable=io.StringIO) as output:
                self.assertEqual(checker.main(["--root", str(fixture.root)]), 1)
                self.assertEqual(json.loads(output.getvalue())["status"], "failed")

    def test_compressed_atlas_preserves_all_checks_and_recovery_is_not_decompressed(self):
        with tempfile.TemporaryDirectory() as directory:
            fixture = Fixture(directory)
            plain = checker.check_atlas(fixture.root)
            self.assertEqual(plain["status"], "ok", plain["errors"])
            raw = compress_fixture(fixture)
            compressed = checker.check_atlas(fixture.root)
            self.assertEqual(compressed["status"], "ok", compressed["errors"])
            self.assertEqual(compressed["embedded_encoding"], "gzip-base64")
            self.assertEqual(compressed["uncompressed_bytes"], len(raw))
            for key in ("new_assets", "existing_assets", "originals_verified", "meshes_verified", "thumbnails_verified", "recovery_samples"):
                self.assertEqual(compressed[key], plain[key])
            self.assertEqual(fixture.payload["recovery"]["html"], fixture.recovery_html)
            recovery = {"encoding": "gzip-base64", "samples": [{"id": "plain recovery"}]}
            self.assertEqual(embedded_envelope(recovery, "report-data"), recovery)
        large = {"text": "x" * (checker.GZIP_CHUNK_BYTES * 5)}
        self.assertEqual(embedded_envelope(gzip_envelope(json.dumps(large).encode())), large)

    def test_gzip_corruption_crc_truncation_trailing_hash_and_length_fail(self):
        for mutation in ("base64", "header", "crc", "truncated", "trailing", "concatenated", "sha", "length", "short_length"):
            with self.subTest(mutation=mutation), tempfile.TemporaryDirectory() as directory:
                fixture = Fixture(directory)

                def change(envelope):
                    compressed = base64.b64decode(envelope["content"])
                    if mutation == "base64":
                        envelope["content"] = "invalid!"
                        return
                    if mutation == "sha":
                        envelope["payload_sha256"] = "0" * 64
                        return
                    if mutation in {"length", "short_length"}:
                        envelope["uncompressed_bytes"] += 1 if mutation == "length" else -1
                        return
                    if mutation == "header":
                        compressed = b"not a gzip stream"
                    elif mutation == "crc":
                        altered = bytearray(compressed)
                        altered[-8] ^= 1
                        compressed = bytes(altered)
                    elif mutation == "truncated":
                        compressed = compressed[:-1]
                    elif mutation == "trailing":
                        compressed += b"\0"
                    else:
                        compressed += gzip.compress(b"{}", mtime=0)
                    envelope["content"] = base64.b64encode(compressed).decode()

                compress_fixture(fixture, change)
                self.assert_failed(fixture)

    def test_gzip_bomb_declared_and_encoded_limits_are_enforced(self):
        normal = gzip_envelope(b'{"value":1}')
        for expected in (0, -1, True, 1.5, checker.MAX_UNCOMPRESSED_EMBEDDED_BYTES + 1):
            with self.subTest(expected=expected), self.assertRaises(ValueError):
                embedded_envelope({**normal, "uncompressed_bytes": expected})
        with mock.patch.object(checker, "MAX_ENCODED_ENVELOPE_BYTES", len(normal["content"]) - 1), self.assertRaises(ValueError):
            embedded_envelope(normal)
        bomb = gzip_envelope(b"x" * (4 * 1024**2))
        bomb["uncompressed_bytes"] = 16
        with self.assertRaisesRegex(ValueError, "exceeds.*byte limit"):
            embedded_envelope(bomb)
        with mock.patch.object(checker, "MAX_UNCOMPRESSED_EMBEDDED_BYTES", 8), self.assertRaises(ValueError):
            embedded_envelope(normal)

    def test_decompressed_payload_is_still_strict_utf8_json(self):
        for raw in (b'{"same":1,"same":2}', b'{"value":1e999}', b'{"value":NaN}', b'{"value":"\xff"}', b'[1,2]'):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                embedded_envelope(gzip_envelope(raw))


if __name__ == "__main__":
    unittest.main()
