"""Small, real OCCT fixtures for complete coarse assembly display geometry."""

import base64
from contextlib import redirect_stderr, redirect_stdout
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

import cadquery as cq
import numpy as np
from PIL import Image
from OCP.BRep import BRep_Builder
from OCP.BRepTools import BRepTools
from OCP.IFSelect import IFSelect_RetDone
from OCP.STEPCAFControl import STEPCAFControl_Writer
from OCP.STEPControl import STEPControl_AsIs
from OCP.TCollection import TCollection_ExtendedString
from OCP.TDocStd import TDocStd_Document
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS_Compound
from OCP.XCAFDoc import XCAFDoc_DocumentTool
from OCP.gp import gp_Ax1, gp_Dir, gp_Pnt, gp_Trsf, gp_Vec

from cadlearn.assembly_preview import (
    MAX_INPUT_BYTES, _absolute_tessellate, _clean_zero_area_triangles, _coarse_mesh, _empty_report, _encode_mesh,
    _verify_face_coverage, main, preview_asset,
)
from cadlearn.geometry import bounds


def _location(x, rotation=0):
    transform = gp_Trsf()
    if rotation:
        transform.SetRotation(gp_Ax1(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1)), rotation)
    transform.SetTranslationPart(gp_Vec(x, 0, 0))
    return TopLoc_Location(transform)


def _write_assembly(path, external=False):
    document = TDocStd_Document(TCollection_ExtendedString("BinXCAF"))
    tool = XCAFDoc_DocumentTool.ShapeTool_s(document.Main())
    part = tool.AddShape(cq.Workplane("XY").box(2, 3, 4).val().wrapped, False)

    def assembly():
        compound = TopoDS_Compound()
        BRep_Builder().MakeCompound(compound)
        return tool.AddShape(compound, False)

    nested, root = assembly(), assembly()
    tool.AddComponent(nested, part, _location(5))
    tool.AddComponent(root, part, _location(20))
    tool.AddComponent(root, nested, _location(10, rotation=np.pi / 2))
    tool.AddShape(cq.Workplane("XY").box(1, 1, 1).val().translate((-5, 0, 0)).wrapped, False)
    tool.UpdateAssemblies()
    writer = STEPCAFControl_Writer()
    transferred = writer.Transfer(document, STEPControl_AsIs, "part_") if external else writer.Transfer(document, STEPControl_AsIs)
    if not transferred or writer.Write(str(path)) != IFSelect_RetDone:
        raise RuntimeError("Cannot write assembly fixture")


def _hashes(directory):
    return {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in Path(directory).iterdir() if path.is_file()}


def _preview(*args, **kwargs):
    output = io.StringIO()
    with redirect_stdout(output):
        result = preview_asset(*args, **kwargs)
    diagnostics = [json.loads(line) for line in output.getvalue().splitlines()]
    return result, diagnostics


def _reject_reads(forbidden, attempted):
    original_open = Path.open
    forbidden = {path.resolve() for path in forbidden}

    def guarded_open(path, mode="r", *args, **kwargs):
        if ("r" in mode or "+" in mode) and path.resolve() in forbidden:
            attempted.append(path.name)
            raise AssertionError("A rejected STEP was opened for reading or hashing")
        return original_open(path, mode, *args, **kwargs)

    return guarded_open


class AssemblyPreviewTests(unittest.TestCase):
    def test_internal_external_repeated_nested_placements_and_all_roots(self):
        for external in (False, True):
            with self.subTest(external=external), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "assembly.step"
                _write_assembly(path, external)
                before = _hashes(directory)
                result, diagnostics = _preview(path, thumbnail_size=64)
                self.assertEqual(result["preview_status"], "ok", result["warnings"])
                self.assertEqual(_hashes(directory), before)
                self.assertTrue(result["geometry"]["valid"])
                self.assertEqual(result["geometry"]["unit"], "mm")
                self.assertEqual((result["geometry"]["solids"], result["geometry"]["faces"]), (3, 18))
                self.assertEqual(result["geometry"]["triangulated_faces"], 18)
                self.assertEqual(result["geometry"]["zero_area_faces"], 0)
                self.assertEqual(result["geometry"]["triangles"], 36)
                expected_min, expected_max = [-5.5, -1.5, -2], [21, 6, 2]
                np.testing.assert_allclose(result["geometry"]["bounds"]["min"], expected_min, atol=1e-6)
                np.testing.assert_allclose(result["geometry"]["bounds"]["max"], expected_max, atol=1e-6)
                mesh = result["mesh"]
                self.assertEqual(mesh["encoding"], "base64-le")
                vertex_bytes = base64.b64decode(mesh["vertices"], validate=True)
                triangle_bytes = base64.b64decode(mesh["triangles"], validate=True)
                self.assertEqual(len(vertex_bytes), mesh["vertex_count"] * 12)
                self.assertEqual(len(triangle_bytes), 36 * 12)
                vertices = np.frombuffer(vertex_bytes, dtype="<f4").reshape(-1, 3)
                triangles = np.frombuffer(triangle_bytes, dtype="<u4").reshape(-1, 3)
                self.assertEqual(triangles.shape, (36, 3))
                self.assertLess(int(triangles.max()), len(vertices))
                np.testing.assert_allclose(mesh["bounds"]["min"], expected_min, atol=1e-6)
                np.testing.assert_allclose(mesh["bounds"]["max"], expected_max, atol=1e-6)
                for coordinate in (-5.5, 8.5, 21):
                    self.assertTrue(np.any(np.isclose(vertices[:, 0], coordinate)))
                self.assertTrue(np.any(np.isclose(vertices[:, 1], 6)))
                png = base64.b64decode(result["thumbnail"].split(",", 1)[1], validate=True)
                with Image.open(io.BytesIO(png)) as image:
                    self.assertEqual((image.format, image.size), ("PNG", (64, 64)))
                    self.assertGreater(len(image.getcolors(64 * 64)), 1)
                self.assertTrue(any("Coarse" in warning for warning in result["warnings"]))
                self.assertTrue(any("manufacturing-precision" in warning for warning in result["warnings"]))
                self.assertTrue(any("Face coverage checked" in warning for warning in result["warnings"]))
                self.assertEqual(diagnostics[-1]["stage"], "done")
                attempts = [row for row in diagnostics if row["operation"] == "tessellation" and row["stage"] == "started"]
                self.assertEqual([row["factor"] for row in attempts], [16])
                self.assertTrue(all(row["elapsed_seconds"] >= 0 for row in diagnostics))
                if external:
                    self.assertGreater(len(before), 1)

    def test_coarse_attempt_order_retries_whole_box_without_triangle_subset(self):
        shape = cq.Workplane("XY").box(2, 3, 4).val()
        report = _empty_report()
        diagnostics = io.StringIO()
        with redirect_stdout(diagnostics), self.assertRaisesRegex(ValueError, "complete mesh withheld"):
            _coarse_mesh(shape, shape.Faces(), bounds(shape), 1, report, time.monotonic())
        base = np.linalg.norm([2, 3, 4]) * 0.0005
        attempts = [row for row in map(json.loads, diagnostics.getvalue().splitlines()) if row["stage"] == "started"]
        np.testing.assert_allclose(
            [(row["tolerance_mm"], row["angular_tolerance_rad"]) for row in attempts],
            [(base * 16, 0.45), (base * 64, 0.75)],
        )
        self.assertTrue(all(row["relative_deflection"] is False for row in attempts))
        self.assertEqual(report["geometry"]["triangles"], 12)
        self.assertIsNone(report["mesh"])

    def test_curved_mesh_uses_absolute_millimetre_deflection(self):
        from OCP.BRep import BRep_Tool

        shape = cq.Workplane("XY").sphere(100).val()
        BRepTools.Clean_s(shape.wrapped)
        vertices, triangles = _absolute_tessellate(shape, shape.Faces(), 0.25, 0.45)
        self.assertGreater(len(triangles), 100)
        for face in shape.Faces():
            mesh = BRep_Tool.Triangulation_s(face.wrapped, TopLoc_Location())
            self.assertIsNotNone(mesh)
            self.assertLessEqual(mesh.Deflection(), 0.25)
        centroids = vertices[triangles].mean(axis=1)
        self.assertLess(float(np.max(100 - np.linalg.norm(centroids, axis=1))), 0.5)

    def test_every_positive_area_face_requires_usable_triangulation(self):
        shape = cq.Workplane("XY").box(2, 3, 4).val()
        BRepTools.Clean_s(shape.wrapped)
        with self.assertRaisesRegex(ValueError, "Positive-area CAD face"):
            _verify_face_coverage(shape.Faces())
        shape.tessellate(0.1, angularTolerance=0.45)
        self.assertEqual(_verify_face_coverage(shape.Faces()), (6, 0))

    def test_exact_zero_area_cleanup_retains_tiny_positive_triangles(self):
        vertices = np.array([[0., 0., 0.], [1., 0., 0.], [0., 1e-15, 0.]])
        triangles = np.array([[0, 1, 2], [0, 1, 1]])
        cleaned, removed = _clean_zero_area_triangles(vertices, triangles)
        self.assertEqual(removed, 1)
        np.testing.assert_array_equal(cleaned, triangles[:1])
        mesh, _ = _encode_mesh(vertices, cleaned)
        self.assertEqual(mesh["triangle_count"], 1)

    def test_float32_encoding_must_not_collapse_real_geometry(self):
        vertices = np.array([[1e9, 0., 0.], [1e9 + 1, 0., 0.], [1e9, 1., 0.]])
        with self.assertRaisesRegex(ValueError, "Float32 encoding destroys"):
            _encode_mesh(vertices, np.array([[0, 1, 2]]))

    def test_missing_external_dependency_fails_before_xcaf(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "assembly.step"
            _write_assembly(path, external=True)
            dependencies = list(Path(directory).glob("*.stp"))
            self.assertTrue(dependencies)
            dependencies[0].unlink()
            before = _hashes(directory)
            result, diagnostics = _preview(path)
            self.assertEqual(result["preview_status"], "failed")
            self.assertIsNone(result["mesh"])
            self.assertIsNone(result["geometry"]["valid"])
            self.assertTrue(any("dependency is missing" in warning for warning in result["warnings"]))
            self.assertFalse(any(row["operation"] == "xcaf_transfer" for row in diagnostics))
            self.assertEqual(_hashes(directory), before)

    def test_unsafe_and_transitive_missing_references_fail_before_xcaf(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "assembly.step"
            path.write_text("ISO-10303-21;\nDATA;\n#1=DOCUMENT_FILE('../dependency.stp','','','');\nENDSEC;\nEND-ISO-10303-21;\n")
            result, diagnostics = _preview(path)
            self.assertTrue(any("may not escape" in warning for warning in result["warnings"]))
            self.assertFalse(any(row["operation"] == "xcaf_transfer" for row in diagnostics))
            part = root / "parts" / "part.stp"
            part.parent.mkdir()
            path.write_text("#1=DOCUMENT_FILE('parts/part.stp','','','');")
            part.write_text("#1=DOCUMENT_FILE('missing.stp','','','');")
            result, diagnostics = _preview(path)
            self.assertTrue(any("dependency is missing" in warning for warning in result["warnings"]))
            self.assertFalse(any(row["operation"] == "xcaf_transfer" for row in diagnostics))

    def test_unsupported_source_code_is_not_executed(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "program.py"
            marker = Path(directory) / "executed"
            path.write_text(f"open({str(marker)!r}, 'w').write('executed')")
            result, diagnostics = _preview(path)
            self.assertEqual(result["preview_status"], "failed")
            self.assertIsNone(result["mesh"])
            self.assertFalse(marker.exists())
            self.assertFalse(any(row["operation"] == "xcaf_transfer" for row in diagnostics))

    def test_input_bytes_and_parameter_safety_limits(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "input.step"
            path.write_text("not a real STEP")
            with patch("cadlearn.assembly_preview.MAX_INPUT_BYTES", 1):
                result, _ = _preview(path)
            self.assertTrue(any("byte limit" in warning for warning in result["warnings"]))
            invalid = [
                {"max_triangles": 0}, {"max_triangles": 500001}, {"max_triangles": True},
                {"max_triangles": 2.5}, {"thumbnail_size": 31}, {"thumbnail_size": 1025},
                {"thumbnail_size": False}, {"thumbnail_size": 64.5},
            ]
            for arguments in invalid:
                with self.subTest(arguments=arguments):
                    result, diagnostics = _preview(path, **arguments)
                    self.assertEqual(result["preview_status"], "failed")
                    self.assertIsNone(result["mesh"])
                    self.assertFalse(any(row["operation"] == "xcaf_transfer" for row in diagnostics))
            path.write_text("")
            self.assertEqual(_preview(path)[0]["preview_status"], "failed")
            self.assertEqual(_preview(path.with_name("missing.step"))[0]["preview_status"], "failed")

    def test_actual_step_metres_convert_to_mm(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "metres.step"
            cq.exporters.export(cq.Workplane("XY").box(1, 2, 3).val(), str(path))
            path.write_text(path.read_text().replace("SI_UNIT(.MILLI.,.METRE.)", "SI_UNIT($,.METRE.)"))
            before = _hashes(directory)
            result, _ = _preview(path, thumbnail_size=64, xcaf=True)
            self.assertEqual(result["preview_status"], "ok", result["warnings"])
            np.testing.assert_allclose(result["geometry"]["bounds"]["size"], [1000, 2000, 3000], atol=1e-6)
            self.assertEqual(_hashes(directory), before)

    def test_malformed_step_has_no_substitute_geometry(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "malformed.step"
            path.write_text("not a STEP file")
            result, diagnostics = _preview(path)
            self.assertEqual(result["preview_status"], "failed")
            self.assertIsNone(result["mesh"])
            self.assertIsNone(result["thumbnail"])
            self.assertEqual(diagnostics[-1]["stage"], "failed")

    def test_cli_writes_native_failure_schema_and_returns_zero(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "box.step"
            cq.exporters.export(cq.Workplane("XY").box(1, 1, 1).val(), str(path))
            output = Path(directory) / "report.json"
            diagnostics = io.StringIO()
            with redirect_stdout(diagnostics):
                status = main([
                    "--input", str(path), "--output", str(output),
                    "--max-triangles", "1", "--thumbnail-size", "64", "--xcaf",
                ])
            self.assertEqual(status, 0)
            result = json.loads(output.read_text())
            self.assertEqual(set(result), {"preview_status", "thumbnail", "geometry", "mesh", "warnings"})
            self.assertEqual(result["preview_status"], "failed")
            self.assertEqual(result["geometry"]["triangles"], 12)
            self.assertIsNone(result["mesh"])
            self.assertIsNone(result["thumbnail"])
            rows = [json.loads(line) for line in diagnostics.getvalue().splitlines()]
            attempts = [row for row in rows if row["operation"] == "tessellation" and row["stage"] == "started"]
            self.assertEqual([row["factor"] for row in attempts], [16, 64])
            self.assertTrue(all(row["tolerance_mm"] > 0 for row in attempts))
            self.assertEqual(rows[-1]["stage"], "failed")

    def test_cli_rejects_output_aliases_of_input_and_external_dependencies(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "assembly.step"
            _write_assembly(path, external=True)
            dependency = next(root.glob("*.stp"))
            primary_alias, dependency_alias, hard_alias = (root / name for name in ("input-alias.json", "dependency-alias.json", "hard-alias.json"))
            primary_alias.symlink_to(path)
            dependency_alias.symlink_to(dependency)
            os.link(dependency, hard_alias)
            before = _hashes(root)
            for output in (path, dependency, primary_alias, dependency_alias, hard_alias):
                with self.subTest(output=output.name), redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                    with self.assertRaises(SystemExit) as raised:
                        main(["--input", str(path), "--output", str(output)])
                    self.assertEqual(raised.exception.code, 2)
                    self.assertEqual(_hashes(root), before)

    def test_cli_rejects_output_over_transitive_dependency(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "assembly.step"
            path.write_text("#1=DOCUMENT_FILE('parts/part.stp','','','');")
            part = root / "parts" / "part.stp"
            part.parent.mkdir()
            part.write_text("#1=DOCUMENT_FILE('leaf.stp','','','');")
            leaf = part.with_name("leaf.stp")
            leaf.write_text("original leaf STEP bytes")
            before = leaf.read_bytes()
            diagnostics = io.StringIO()
            with redirect_stdout(diagnostics), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as raised:
                main(["--input", str(path), "--output", str(leaf)])
            self.assertEqual(raised.exception.code, 2)
            self.assertEqual(diagnostics.getvalue(), "")
            self.assertEqual(leaf.read_bytes(), before)

    def test_cli_and_api_do_not_read_or_hash_oversized_source_or_transitive_step(self):
        for transitive in (False, True):
            with self.subTest(transitive=transitive), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                path = root / "assembly.step"
                small_sources = []
                if transitive:
                    path.write_text("#1=DOCUMENT_FILE('parts/part.stp','','','');")
                    part = root / "parts" / "part.stp"
                    part.parent.mkdir()
                    part.write_text("#1=DOCUMENT_FILE('large.stp','','','');")
                    large = part.with_name("large.stp")
                    small_sources = [path, part]
                else:
                    large = path
                with large.open("wb") as stream:
                    stream.truncate(MAX_INPUT_BYTES + 1)
                before = {source: source.read_bytes() for source in small_sources}
                attempted, diagnostics, errors = [], io.StringIO(), io.StringIO()
                output = root / "report.json"
                with patch.object(Path, "open", _reject_reads([large], attempted)):
                    with redirect_stdout(diagnostics), redirect_stderr(errors), self.assertRaises(SystemExit) as raised:
                        main(["--input", str(path), "--output", str(output)])
                    self.assertEqual(raised.exception.code, 2)
                    report, rows = _preview(path)
                    self.assertEqual(report["preview_status"], "failed")
                    self.assertIsNone(report["mesh"])
                    self.assertFalse(any(row["operation"] == "xcaf_transfer" for row in rows))
                self.assertEqual(attempted, [])
                self.assertEqual(diagnostics.getvalue(), "")
                self.assertIn("byte limit", errors.getvalue())
                self.assertFalse(output.exists())
                self.assertEqual(large.stat().st_size, MAX_INPUT_BYTES + 1)
                self.assertEqual({source: source.read_bytes() for source in small_sources}, before)

    def test_cli_rejects_empty_and_non_regular_dependencies_before_reading(self):
        for non_regular in (False, True):
            with self.subTest(non_regular=non_regular), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                path = root / "assembly.step"
                dependency = root / "dependency.stp"
                path.write_text("#1=DOCUMENT_FILE('dependency.stp','','','');")
                if non_regular:
                    dependency.mkdir()
                else:
                    dependency.touch()
                attempted = []
                with patch.object(Path, "open", _reject_reads([dependency], attempted)):
                    with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as raised:
                        main(["--input", str(path), "--output", str(root / "report.json")])
                    self.assertEqual(raised.exception.code, 2)
                    report, _ = _preview(path)
                    self.assertEqual(report["preview_status"], "failed")
                self.assertEqual(attempted, [])

    def test_external_depth_and_unique_member_limits_apply_before_enqueue_reads(self):
        for constant, limit, message in (
            ("MAX_EXTERNAL_DEPTH", 1, "depth limit"),
            ("MAX_EXTERNAL_MEMBERS", 2, "member limit"),
        ):
            with self.subTest(constant=constant), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                path, part, leaf = (root / name for name in ("assembly.step", "part.stp", "leaf.stp"))
                path.write_text("#1=DOCUMENT_FILE('part.stp','','','');")
                part.write_text("#1=DOCUMENT_FILE('leaf.stp','','','');")
                leaf.write_text("leaf STEP must not be opened past the traversal limit")
                attempted, errors = [], io.StringIO()
                with patch(f"cadlearn.assembly_preview.{constant}", limit), patch.object(Path, "open", _reject_reads([leaf], attempted)):
                    with redirect_stdout(io.StringIO()), redirect_stderr(errors), self.assertRaises(SystemExit) as raised:
                        main(["--input", str(path), "--output", str(root / "report.json")])
                    self.assertEqual(raised.exception.code, 2)
                    self.assertIn(message, errors.getvalue())
                self.assertEqual(attempted, [])

    def test_reference_member_limit_also_counts_duplicate_path_aliases(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path, part = root / "assembly.step", root / "part.stp"
            path.write_text("\n".join(
                f"#{index}=DOCUMENT_FILE('{name}','','','');"
                for index, name in enumerate(("part.stp", "./part.stp", "././part.stp"), 1)
            ))
            part.write_text("aliased STEP must not be opened after the reference limit")
            attempted, errors = [], io.StringIO()
            with patch("cadlearn.assembly_preview.MAX_EXTERNAL_MEMBERS", 2), patch.object(Path, "open", _reject_reads([part], attempted)):
                with redirect_stdout(io.StringIO()), redirect_stderr(errors), self.assertRaises(SystemExit) as raised:
                    main(["--input", str(path), "--output", str(root / "report.json")])
                self.assertEqual(raised.exception.code, 2)
                self.assertIn("reference count", errors.getvalue())
            self.assertEqual(attempted, [])

    def test_cross_reference_cannot_bypass_native_depth_first_limit(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path, part, shared = (root / name for name in ("assembly.step", "part.stp", "shared.stp"))
            path.write_text("#1=DOCUMENT_FILE('part.stp','','','');\n#2=DOCUMENT_FILE('shared.stp','','','');")
            part.write_text("#1=DOCUMENT_FILE('shared.stp','','','');")
            shared.write_text("shared STEP must not be opened at native depth two")
            attempted, errors = [], io.StringIO()
            with patch("cadlearn.assembly_preview.MAX_EXTERNAL_DEPTH", 1), patch.object(Path, "open", _reject_reads([shared], attempted)):
                with redirect_stdout(io.StringIO()), redirect_stderr(errors), self.assertRaises(SystemExit) as raised:
                    main(["--input", str(path), "--output", str(root / "report.json")])
                self.assertEqual(raised.exception.code, 2)
                self.assertIn("depth limit", errors.getvalue())
                report, diagnostics = _preview(path)
                self.assertEqual(report["preview_status"], "failed")
                self.assertFalse(any(row["operation"] == "xcaf_transfer" for row in diagnostics))
            self.assertEqual(attempted, [])

    def test_symlink_dependency_preserves_native_relative_reference_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "assembly.step"
            path.write_text("#1=DOCUMENT_FILE('alias.stp','','','');")
            part = root / "parts" / "part.stp"
            part.parent.mkdir()
            part.write_text("#1=DOCUMENT_FILE('leaf.stp','','','');")
            (root / "alias.stp").symlink_to(part)
            part.with_name("leaf.stp").write_text("not the native alias-relative dependency")
            large = root / "leaf.stp"
            with large.open("wb") as stream:
                stream.truncate(MAX_INPUT_BYTES + 1)
            attempted, errors = [], io.StringIO()
            with patch.object(Path, "open", _reject_reads([large], attempted)):
                with redirect_stdout(io.StringIO()), redirect_stderr(errors), self.assertRaises(SystemExit) as raised:
                    main(["--input", str(path), "--output", str(root / "report.json")])
                self.assertEqual(raised.exception.code, 2)
                self.assertIn("byte limit", errors.getvalue())
                report, diagnostics = _preview(path)
                self.assertEqual(report["preview_status"], "failed")
                self.assertFalse(any(row["operation"] == "xcaf_transfer" for row in diagnostics))
            self.assertEqual(attempted, [])
            self.assertEqual(large.stat().st_size, MAX_INPUT_BYTES + 1)


if __name__ == "__main__":
    unittest.main()
