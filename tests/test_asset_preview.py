"""Actual mesh, PNG and OCCT fixtures for the isolated preview worker."""

import base64
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import cadquery as cq
import numpy as np
from PIL import Image
from OCP.BRep import BRep_Builder
from OCP.IFSelect import IFSelect_RetDone
from OCP.STEPCAFControl import STEPCAFControl_Writer
from OCP.STEPControl import STEPControl_AsIs
from OCP.TCollection import TCollection_ExtendedString
from OCP.TDocStd import TDocStd_Document
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS_Compound
from OCP.XCAFDoc import XCAFDoc_DocumentTool
from OCP.gp import gp_Ax1, gp_Dir, gp_Pnt, gp_Trsf, gp_Vec

from cadlearn.asset_preview import _clean_zero_area_triangles, main, preview_asset


SQUARE_OBJ = "v 0 0 0\nv 2 0 0\nv 2 2 0\nv 0 2 0\nf -4 -3 -2 -1\n"
SQUARE_OFF = "OFF\n4 1 0\n0 0 0\n2 0 0\n2 2 0\n0 2 0\n4 0 1 2 3\n"


def _location(x, y=0, rotation=0):
    transform = gp_Trsf()
    if rotation:
        transform.SetRotation(gp_Ax1(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1)), rotation)
    transform.SetTranslationPart(gp_Vec(x, y, 0))
    return TopLoc_Location(transform)


def _write_external_assembly(path):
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
    tool.UpdateAssemblies()
    writer = STEPCAFControl_Writer()
    if not writer.Transfer(document, STEPControl_AsIs, "part_") or writer.Write(str(path)) != IFSelect_RetDone:
        raise RuntimeError("Cannot write external assembly fixture")


class AssetPreviewTests(unittest.TestCase):
    def test_zero_area_display_cleanup_never_trims_small_positive_faces(self):
        points = np.array([[0., 0., 0.], [1., 0., 0.], [0., 1., 0.], [0., 1e-14, 0.]])
        faces = np.array([[0, 1, 2], [0, 1, 3], [0, 1, 1]])
        cleaned, removed = _clean_zero_area_triangles(points, faces)
        self.assertEqual(removed, 1)
        np.testing.assert_array_equal(cleaned, faces[:2])

    def test_source_zero_area_faces_warn_without_modifying_file(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "mixed.obj"
            original = SQUARE_OBJ + "f 1 2 2\n"
            path.write_text(original)
            result = preview_asset(path, thumbnail_size=64)
            self.assertEqual(result["preview_status"], "ok", result["warnings"])
            self.assertFalse(result["geometry"]["valid"])
            self.assertEqual(result["geometry"]["zero_area_triangles_removed"], 1)
            self.assertEqual(result["mesh"]["triangle_count"], 2)
            self.assertEqual(path.read_text(), original)

    def test_real_obj_and_off_mesh_little_endian_and_png(self):
        with tempfile.TemporaryDirectory() as directory:
            for extension, text in (("obj", SQUARE_OBJ), ("off", SQUARE_OFF)):
                with self.subTest(extension=extension):
                    path = Path(directory) / f"square.{extension}"
                    path.write_text(text)
                    report = preview_asset(path, thumbnail_size=64)
                    self.assertEqual(report["preview_status"], "ok", report["warnings"])
                    self.assertEqual(report["geometry"]["unit"], "unknown")
                    self.assertIsNone(report["geometry"]["solids"])
                    self.assertEqual(report["geometry"]["faces"], 1)
                    mesh = report["mesh"]
                    self.assertEqual(mesh["encoding"], "base64-le")
                    self.assertEqual((mesh["vertex_count"], mesh["triangle_count"]), (4, 2))
                    vertex_bytes = base64.b64decode(mesh["vertices"], validate=True)
                    triangle_bytes = base64.b64decode(mesh["triangles"], validate=True)
                    self.assertEqual(len(vertex_bytes), 4 * 3 * 4)
                    self.assertEqual(len(triangle_bytes), 2 * 3 * 4)
                    vertices = np.frombuffer(vertex_bytes, dtype="<f4").reshape(-1, 3)
                    triangles = np.frombuffer(triangle_bytes, dtype="<u4").reshape(-1, 3)
                    np.testing.assert_array_equal(vertices, [[0, 0, 0], [2, 0, 0], [2, 2, 0], [0, 2, 0]])
                    np.testing.assert_array_equal(triangles, [[0, 1, 2], [0, 2, 3]])
                    self.assertTrue(report["thumbnail"].startswith("data:image/png;base64,"))
                    png = base64.b64decode(report["thumbnail"].split(",", 1)[1], validate=True)
                    with Image.open(io.BytesIO(png)) as image:
                        self.assertEqual(image.size, (64, 64))
                        self.assertEqual(image.format, "PNG")
                        self.assertGreater(len(image.getcolors(64 * 64)), 1)

    def test_malformed_mesh_never_returns_fallback_geometry(self):
        fixtures = {
            "nan.obj": SQUARE_OBJ.replace("v 0 0 0", "v nan 0 0", 1),
            "index.obj": SQUARE_OBJ.replace("f -4 -3 -2 -1", "f 1 2 99"),
            "zero.obj": SQUARE_OBJ.replace("f -4 -3 -2 -1", "f 0 2 3"),
            "index.off": SQUARE_OFF.replace("4 0 1 2 3", "4 0 1 2 99"),
            "truncated.off": "OFF\n4 1 0\n0 0 0\n",
            "concave.obj": "v 0 0 0\nv 2 0 0\nv 1 0.4 0\nv 2 2 0\nv 0 2 0\nf 1 2 3 4 5\n",
            "degenerate.obj": "v 0 0 0\nv 1 0 0\nv 2 0 0\nf 1 2 3\n",
            "precision.obj": "v 1000000000 0 0\nv 1000000001 0 0\nv 1000000000 1 0\nf 1 2 3\n",
        }
        with tempfile.TemporaryDirectory() as directory:
            for name, text in fixtures.items():
                with self.subTest(name=name):
                    path = Path(directory) / name
                    path.write_text(text)
                    report = preview_asset(path)
                    self.assertEqual(report["preview_status"], "failed")
                    self.assertIsNone(report["mesh"])
                    self.assertIsNone(report["thumbnail"])
                    self.assertTrue(report["warnings"])

    def test_mesh_over_budget_is_not_replaced_with_a_triangle_subset(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "square.obj"
            path.write_text(SQUARE_OBJ)
            report = preview_asset(path, max_triangles=1)
            self.assertEqual(report["preview_status"], "failed")
            self.assertEqual(report["geometry"]["triangles"], 2)
            self.assertTrue(report["geometry"]["valid"])
            self.assertIsNone(report["mesh"])
            self.assertIsNone(report["thumbnail"])
            self.assertTrue(any("budget" in warning for warning in report["warnings"]))

    def test_parser_limits_and_source_code_are_not_executed(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "square.obj"
            path.write_text(SQUARE_OBJ)
            with patch("cadlearn.asset_preview.MAX_VERTICES", 2):
                self.assertEqual(preview_asset(path)["preview_status"], "failed")
            code = Path(directory) / "asset.py"
            marker = Path(directory) / "executed"
            code.write_text(f"open({str(marker)!r}, 'w').write('executed')")
            self.assertEqual(preview_asset(code)["preview_status"], "failed")
            self.assertFalse(marker.exists())

    def test_actual_step_metres_convert_to_mm_without_mass_booleans(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "metres.step"
            cq.exporters.export(cq.Workplane("XY").box(1, 2, 3).val(), str(path))
            text = path.read_text()
            self.assertIn("SI_UNIT(.MILLI.,.METRE.)", text)
            path.write_text(text.replace("SI_UNIT(.MILLI.,.METRE.)", "SI_UNIT($,.METRE.)"))
            for xcaf in (False, True):
                with self.subTest(xcaf=xcaf):
                    with patch("cadlearn.geometry.shape_statistics", side_effect=AssertionError("No mass booleans")):
                        report = preview_asset(path, thumbnail_size=64, xcaf=xcaf)
                    self.assertEqual(report["preview_status"], "ok", report["warnings"])
                    self.assertEqual(report["geometry"]["unit"], "mm")
                    self.assertTrue(report["geometry"]["valid"])
                    self.assertEqual((report["geometry"]["solids"], report["geometry"]["faces"]), (1, 6))
                    np.testing.assert_allclose(report["geometry"]["bounds"]["size"], [1000, 2000, 3000], atol=1e-6)
                    np.testing.assert_allclose(report["mesh"]["bounds"]["size"], [1000, 2000, 3000], atol=1e-6)

    def test_external_nested_xcaf_placements_are_not_applied_twice(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "assembly.step"
            _write_external_assembly(path)
            report = preview_asset(path, xcaf=True, thumbnail_size=64)
            self.assertEqual(report["preview_status"], "ok", report["warnings"])
            self.assertEqual(report["geometry"]["solids"], 2)
            np.testing.assert_allclose(report["geometry"]["bounds"]["min"], [8.5, -1.5, -2], atol=1e-6)
            np.testing.assert_allclose(report["geometry"]["bounds"]["max"], [21, 6, 2], atol=1e-6)
            np.testing.assert_allclose(report["mesh"]["bounds"]["min"], [8.5, -1.5, -2], atol=1e-6)
            np.testing.assert_allclose(report["mesh"]["bounds"]["max"], [21, 6, 2], atol=1e-6)
            vertices = np.frombuffer(base64.b64decode(report["mesh"]["vertices"]), dtype="<f4").reshape(-1, 3)
            self.assertTrue(np.any(np.isclose(vertices[:, 0], 8.5)))
            self.assertTrue(np.any(np.isclose(vertices[:, 0], 21)))
            self.assertEqual(preview_asset(path)["preview_status"], "failed")
            dependencies = list(Path(directory).glob("*.stp"))
            self.assertTrue(dependencies)
            dependencies[0].unlink()
            missing = preview_asset(path, xcaf=True)
            self.assertEqual(missing["preview_status"], "failed")
            self.assertIsNone(missing["mesh"])

    def test_step_over_budget_has_no_mesh_and_cli_writes_failure_report(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "box.step"
            cq.exporters.export(cq.Workplane("XY").box(1, 1, 1).val(), str(path))
            report = preview_asset(path, max_triangles=1)
            self.assertEqual(report["preview_status"], "failed")
            self.assertGreater(report["geometry"]["triangles"], 1)
            self.assertIsNone(report["mesh"])
            self.assertTrue(any("budget" in warning for warning in report["warnings"]))
            output = Path(directory) / "report.json"
            self.assertEqual(main(["--input", str(path), "--output", str(output), "--max-triangles", "1"]), 0)
            self.assertEqual(json.loads(output.read_text())["preview_status"], "failed")


if __name__ == "__main__":
    unittest.main()
