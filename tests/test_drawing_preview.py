"""Small real-format fixtures for the isolated PDF/DXF/STL preview worker."""

import base64
import io
import json
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
from PIL import Image

from cadlearn.drawing_preview import main, preview_asset


ASCII_STL = """solid triangle
facet normal 0 0 1
outer loop
vertex 0 0 0
vertex 2 0 0
vertex 0 3 0
endloop
endfacet
endsolid triangle
"""


def _binary_stl(facets=1, header=b"CADLearn STL fixture"):
    normal_and_vertices = (0, 0, 1, 0, 0, 0, 2, 0, 0, 0, 3, 0)
    return header.ljust(80, b"\x00")[:80] + struct.pack("<I", facets) + struct.pack("<12fH", *normal_and_vertices, 0) * facets


def _pdf_bytes():
    # Two pages with visibly different vector content; no extra PDF library.
    streams = (b"0 0 0 RG 2 w 20 20 160 90 re S\n", b"1 0 0 rg 0 0 200 150 re f\n")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Count 2 /Kids [3 0 R 5 0 R] >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 150] /Resources << >> /Contents 4 0 R >>",
        b"<< /Length " + str(len(streams[0])).encode() + b" >>\nstream\n" + streams[0] + b"endstream",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 150] /Resources << >> /Contents 6 0 R >>",
        b"<< /Length " + str(len(streams[1])).encode() + b" >>\nstream\n" + streams[1] + b"endstream",
    ]
    data = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for index, body in enumerate(objects, 1):
        offsets.append(len(data))
        data.extend(f"{index} 0 obj\n".encode() + body + b"\nendobj\n")
    start = len(data)
    data.extend(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode())
    for offset in offsets[1:]:
        data.extend(f"{offset:010d} 00000 n \n".encode())
    data.extend(f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{start}\n%%EOF\n".encode())
    return bytes(data)


def _image(report):
    prefix, encoded = report["thumbnail"].split(",", 1)
    if prefix != "data:image/png;base64":
        raise AssertionError("Expected a PNG data URL")
    image = Image.open(io.BytesIO(base64.b64decode(encoded, validate=True)))
    image.load()
    return image


class DrawingPreviewTests(unittest.TestCase):
    def test_real_ascii_and_binary_stl_keep_all_facets_and_le_coordinates(self):
        with tempfile.TemporaryDirectory() as directory:
            for name, content, facets in (
                ("ascii.stl", ASCII_STL.encode(), 1),
                ("binary.stl", _binary_stl(2), 2),
                ("solid_header.stl", _binary_stl(header=b"solid binary-not-ascii"), 1),
            ):
                with self.subTest(name=name):
                    path = Path(directory) / name
                    path.write_bytes(content)
                    report = preview_asset(path, thumbnail_size=64)
                    self.assertEqual(report["preview_status"], "ok", report["warnings"])
                    self.assertEqual(report["geometry"]["unit"], "unknown")
                    self.assertIsNone(report["geometry"]["solids"])
                    self.assertTrue(report["geometry"]["valid"])
                    self.assertEqual(report["geometry"]["triangles"], facets)
                    mesh = report["mesh"]
                    self.assertEqual(mesh["encoding"], "base64-le")
                    self.assertEqual(mesh["triangle_count"], facets)
                    vertices = np.frombuffer(base64.b64decode(mesh["vertices"]), dtype="<f4").reshape(-1, 3)
                    triangles = np.frombuffer(base64.b64decode(mesh["triangles"]), dtype="<u4").reshape(-1, 3)
                    np.testing.assert_array_equal(vertices[:3], [[0, 0, 0], [2, 0, 0], [0, 3, 0]])
                    np.testing.assert_array_equal(triangles, np.arange(facets * 3).reshape(-1, 3))
                    with _image(report) as image:
                        self.assertEqual(image.size, (64, 64))
                        self.assertGreater(len(image.getcolors(64 * 64)), 1)

    def test_invalid_and_truncated_stl_never_returns_partial_geometry(self):
        nonfinite = bytearray(_binary_stl())
        struct.pack_into("<f", nonfinite, 84 + 12, float("nan"))
        fixtures = {
            "truncated.stl": _binary_stl()[:-1],
            "trailing.stl": _binary_stl() + b"extra",
            "count.stl": _binary_stl()[:80] + struct.pack("<I", 2) + _binary_stl()[84:],
            "nonfinite.stl": bytes(nonfinite),
            "bad_vertex.stl": ASCII_STL.replace("vertex 2 0 0", "vertex inf 0 0").encode(),
            "degenerate.stl": ASCII_STL.replace("vertex 0 3 0", "vertex 4 0 0").encode(),
            "missing_end.stl": ASCII_STL.replace("endsolid triangle", "").encode(),
            "missing_loop.stl": ASCII_STL.replace("endloop", "").encode(),
            "four_vertices.stl": ASCII_STL.replace("endloop", "vertex 1 1 0\nendloop").encode(),
            "float32_loss.stl": ASCII_STL.replace("vertex 0 0 0", "vertex 1000000000 0 0").replace("vertex 2 0 0", "vertex 1000000001 0 0").replace("vertex 0 3 0", "vertex 1000000000 3 0").encode(),
        }
        with tempfile.TemporaryDirectory() as directory:
            for name, content in fixtures.items():
                with self.subTest(name=name):
                    path = Path(directory) / name
                    path.write_bytes(content)
                    report = preview_asset(path, thumbnail_size=64)
                    self.assertEqual(report["preview_status"], "failed", report["warnings"])
                    self.assertIsNone(report["mesh"])
                    self.assertIsNone(report["thumbnail"])
                    self.assertTrue(report["warnings"])

    def test_stl_budget_does_not_discard_facets(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "two.stl"
            path.write_bytes(_binary_stl(2))
            report = preview_asset(path, max_triangles=1, thumbnail_size=64)
            self.assertEqual(report["preview_status"], "failed")
            self.assertEqual(report["geometry"]["triangles"], 2)
            self.assertIsNone(report["mesh"])
            self.assertTrue(any("no faces were discarded" in warning for warning in report["warnings"]))

    @unittest.skipUnless(shutil.which("pdftoppm"), "Poppler is not available")
    def test_real_pdf_first_page_is_raster_only(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "two-pages.pdf"
            path.write_bytes(_pdf_bytes())
            report = preview_asset(path, thumbnail_size=80)
            self.assertEqual(report["preview_status"], "ok", report["warnings"])
            self.assertIsNone(report["mesh"])
            self.assertEqual(report["geometry"]["unit"], "unknown")
            self.assertTrue(all(value is None for key, value in report["geometry"].items() if key != "unit"))
            self.assertTrue(any("page 1 only" in warning for warning in report["warnings"]))
            with _image(report) as image:
                self.assertEqual(image.size, (80, 80))
                self.assertGreater(len(image.getcolors(80 * 80)), 1)
                pixels = np.asarray(image)
                self.assertFalse(np.any((pixels[:, :, 0] > 200) & (pixels[:, :, 1] < 50)))

    def test_missing_pdf_renderer_and_invalid_pdf_are_explicit_failures(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "document.pdf"
            path.write_bytes(_pdf_bytes())
            with patch("cadlearn.drawing_preview.shutil.which", return_value=None):
                report = preview_asset(path)
            self.assertEqual(report["preview_status"], "failed")
            self.assertIsNone(report["thumbnail"])
            self.assertIsNone(report["mesh"])
            self.assertTrue(any("requires pdftoppm" in warning for warning in report["warnings"]))
            if shutil.which("pdftoppm"):
                path.write_bytes(b"not a PDF")
                invalid = preview_asset(path)
                self.assertEqual(invalid["preview_status"], "failed")
                self.assertIsNone(invalid["thumbnail"])

    def test_pdf_subprocess_receives_only_first_page_and_timeout(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "document.pdf"
            path.write_bytes(_pdf_bytes())
            with patch("cadlearn.drawing_preview.shutil.which", return_value="/allowed/pdftoppm"), patch(
                "cadlearn.drawing_preview.subprocess.run", side_effect=subprocess.TimeoutExpired("pdftoppm", 60)
            ) as run:
                report = preview_asset(path, thumbnail_size=80)
            self.assertEqual(report["preview_status"], "failed")
            command = run.call_args.args[0]
            self.assertEqual(command[command.index("-f") + 1], "1")
            self.assertEqual(command[command.index("-l") + 1], "1")
            self.assertIn("-singlefile", command)
            self.assertEqual(run.call_args.kwargs["timeout"], 60)
            self.assertNotIn("shell", run.call_args.kwargs)

    def test_real_dxf_draws_internal_block_and_ignores_external_image(self):
        try:
            import ezdxf
        except ImportError:
            self.skipTest("ezdxf is not available")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "drawing.dxf"
            document = ezdxf.new("R2010")
            document.units = 0
            block = document.blocks.new("internal")
            block.add_line((0, 0), (10, 0))
            block.add_line((10, 0), (10, 10))
            document.modelspace().add_blockref("internal", (5, 5))
            document.modelspace().add_circle((10, 10), 3)
            image_def = document.add_image_def(filename="https://invalid.example/external.png", size_in_pixel=(20, 20))
            document.modelspace().add_image(image_def, insert=(0, 0), size_in_units=(2, 2))
            document.saveas(path)
            original_open = Image.open

            def local_png_only(source, *args, **kwargs):
                self.assertIsInstance(source, io.BytesIO, "DXF must not open external images")
                return original_open(source, *args, **kwargs)

            with patch("PIL.Image.open", side_effect=local_png_only):
                report = preview_asset(path, thumbnail_size=80)
            self.assertEqual(report["preview_status"], "ok", report["warnings"])
            self.assertIsNone(report["mesh"])
            self.assertEqual(report["geometry"]["unit"], "unknown")
            self.assertIsNone(report["geometry"]["valid"])
            self.assertTrue(any("IMAGE" in warning for warning in report["warnings"]))
            with _image(report) as image:
                self.assertEqual(image.size, (80, 80))
                self.assertGreater(len(image.getcolors(80 * 80)), 1)

    def test_dxf_entity_budget_and_empty_drawing_do_not_make_fake_shapes(self):
        try:
            import ezdxf
        except ImportError:
            self.skipTest("ezdxf is not available")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "drawing.dxf"
            document = ezdxf.new("R2010")
            document.modelspace().add_line((0, 0), (1, 1))
            document.modelspace().add_line((0, 1), (1, 0))
            document.saveas(path)
            with patch("cadlearn.drawing_preview.MAX_DXF_ENTITIES", 1):
                report = preview_asset(path)
            self.assertEqual(report["preview_status"], "failed")
            self.assertIsNone(report["thumbnail"])
            self.assertTrue(any("budget" in warning for warning in report["warnings"]))
            ezdxf.new("R2010").saveas(path)
            empty = preview_asset(path)
            self.assertEqual(empty["preview_status"], "failed", empty["warnings"])
            self.assertIsNone(empty["thumbnail"])

    def test_dxf_expanded_insert_budget_and_xref_are_checked(self):
        try:
            import ezdxf
        except ImportError:
            self.skipTest("ezdxf is not available")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "drawing.dxf"
            document = ezdxf.new("R2010")
            document.units = 4
            block = document.blocks.new("internal")
            for index in range(5):
                block.add_line((0, index), (3, index))
            insert = document.modelspace().add_blockref("internal", (0, 0))
            insert.dxf.column_count = 20
            insert.dxf.column_spacing = 5
            document.saveas(path)
            with patch("cadlearn.drawing_preview.MAX_DXF_ENTITIES", 48):
                report = preview_asset(path, thumbnail_size=64)
            self.assertEqual(report["preview_status"], "failed", report["warnings"])
            self.assertIsNone(report["thumbnail"])
            self.assertTrue(any("Expanded DXF" in warning for warning in report["warnings"]))
            document.modelspace().delete_entity(insert)
            xref = document.blocks.new("external")
            xref.block.dxf.flags = 4
            xref.block.dxf.xref_path = "https://invalid.example/file.dxf"
            document.modelspace().add_blockref("external", (10, 10))
            document.modelspace().add_line((0, 0), (3, 2))
            document.saveas(path)
            original_read = ezdxf.readfile
            with patch("ezdxf.readfile", wraps=original_read) as read:
                report = preview_asset(path, thumbnail_size=64)
            self.assertEqual(report["preview_status"], "ok", report["warnings"])
            self.assertEqual(report["geometry"]["unit"], "mm")
            self.assertEqual(read.call_count, 1)
            self.assertEqual(read.call_args.args[0], path.resolve())
            self.assertTrue(any("XREF" in warning for warning in report["warnings"]))

    def test_missing_dxf_parser_is_an_explicit_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "drawing.dxf"
            path.write_text("0\nSECTION\n2\nENTITIES\n0\nENDSEC\n0\nEOF\n")
            with patch.dict("sys.modules", {"ezdxf": None}):
                report = preview_asset(path, thumbnail_size=64)
            self.assertEqual(report["preview_status"], "failed")
            self.assertIsNone(report["mesh"])
            self.assertIsNone(report["thumbnail"])
            self.assertTrue(any("ezdxf" in warning for warning in report["warnings"]))

    def test_limits_unsupported_code_and_cli_failure_record(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "triangle.stl"
            path.write_text(ASCII_STL)
            with patch("cadlearn.drawing_preview.MAX_INPUT_BYTES", 1):
                self.assertEqual(preview_asset(path)["preview_status"], "failed")
            for value in (0, True, 1.5):
                with self.subTest(budget=value):
                    self.assertEqual(preview_asset(path, max_triangles=value)["preview_status"], "failed")
            marker = root / "executed"
            code = root / "asset.py"
            code.write_text(f"open({str(marker)!r}, 'w').write('executed')")
            self.assertEqual(preview_asset(code)["preview_status"], "failed")
            self.assertFalse(marker.exists())
            output = root / "report.json"
            self.assertEqual(main(["--input", str(code), "--output", str(output), "--xcaf"]), 0)
            self.assertEqual(json.loads(output.read_text())["preview_status"], "failed")


if __name__ == "__main__":
    unittest.main()
