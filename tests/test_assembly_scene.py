"""Small native XCAF scenes, with placement and no-partial-surface regression checks."""

import base64
from contextlib import redirect_stderr, redirect_stdout
import hashlib
import io
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

import cadquery as cq
import numpy as np
from OCP.BRep import BRep_Builder
from OCP.IFSelect import IFSelect_RetDone
from OCP.STEPCAFControl import STEPCAFControl_Writer
from OCP.STEPControl import STEPControl_AsIs
from OCP.TCollection import TCollection_ExtendedString
from OCP.TDataStd import TDataStd_Name
from OCP.TDF import TDF_LabelSequence
from OCP.TDocStd import TDocStd_Document
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS_Compound, TopoDS_Shape
from OCP.XCAFDoc import XCAFDoc_DocumentTool, XCAFDoc_ShapeTool
from OCP.gp import gp_Ax1, gp_Dir, gp_Pnt, gp_Trsf, gp_Vec

from cadlearn.assembly_scene import _body_groups, _empty_scene, _extract_document, _mesh_group, _wire_group, build_scene, main


def _location(x=0, y=0, z=0, rotation=0):
    transform = gp_Trsf()
    if rotation:
        transform.SetRotation(gp_Ax1(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1)), rotation)
    transform.SetTranslationPart(gp_Vec(x, y, z))
    return TopLoc_Location(transform)


def _write_nested(path, external=False):
    document = TDocStd_Document(TCollection_ExtendedString("BinXCAF"))
    tool = XCAFDoc_DocumentTool.ShapeTool_s(document.Main())
    part = tool.AddShape(cq.Workplane("XY").box(2, 3, 4).val().wrapped, False)
    TDataStd_Name.Set_s(part, TCollection_ExtendedString("shared_box"))

    def assembly(name):
        shape = TopoDS_Compound()
        BRep_Builder().MakeCompound(shape)
        label = tool.AddShape(shape, False)
        TDataStd_Name.Set_s(label, TCollection_ExtendedString(name))
        return label

    nested = assembly("nested")
    tool.AddComponent(nested, part, _location(5))
    root = assembly("root")
    tool.AddComponent(root, part, _location(20))
    tool.AddComponent(root, nested, _location(10, rotation=np.pi / 2))
    tool.UpdateAssemblies()
    writer = STEPCAFControl_Writer()
    transferred = writer.Transfer(document, STEPControl_AsIs, "part_") if external else writer.Transfer(document, STEPControl_AsIs)
    if not transferred or writer.Write(str(path)) != IFSelect_RetDone:
        raise RuntimeError("Cannot write native XCAF scene fixture")


def _scene(path, **kwargs):
    with redirect_stdout(io.StringIO()):
        return build_scene(path, **kwargs)


def _native_document_with_metadata():
    document = TDocStd_Document(TCollection_ExtendedString("BinXCAF"))
    tool = XCAFDoc_DocumentTool.ShapeTool_s(document.Main())
    part = tool.AddShape(cq.Workplane("XY").box(2, 3, 4).val().wrapped, False)
    empty_shape = TopoDS_Compound()
    BRep_Builder().MakeCompound(empty_shape)
    empty = tool.AddShape(empty_shape, False)
    TDataStd_Name.Set_s(empty, TCollection_ExtendedString("empty_anchor"))
    point = tool.AddShape(cq.Vertex.makeVertex(1, 2, 3).wrapped, False)
    TDataStd_Name.Set_s(point, TCollection_ExtendedString("construction_point"))
    root_shape = TopoDS_Compound()
    BRep_Builder().MakeCompound(root_shape)
    root = tool.AddShape(root_shape, False)
    tool.AddComponent(root, part, _location(5))
    tool.AddComponent(root, empty, _location(10))
    tool.AddComponent(root, empty, _location(20))
    tool.AddComponent(root, point, _location(30))
    tool.UpdateAssemblies()
    return document


def _world_points(report):
    by_id = {mesh["id"]: mesh for mesh in report["meshes"]}
    positions = []
    for instance in report["instances"]:
        mesh = by_id[instance["mesh_id"]]
        points = np.frombuffer(base64.b64decode(mesh["vertices"], validate=True), dtype="<f4").reshape(-1, 3)
        transform = np.asarray(instance["transform"])
        positions.append(points @ transform[:3, :3].T + transform[:3, 3])
    return np.concatenate(positions)


class AssemblySceneTests(unittest.TestCase):
    def test_explicit_empty_leaves_and_points_are_metadata_not_physical_meshes(self):
        document = _native_document_with_metadata()
        for mode in ("surface", "wireframe"):
            with self.subTest(mode=mode):
                result = _empty_scene(Path("native-empty-metadata-fixture.step"))
                with redirect_stdout(io.StringIO()):
                    _extract_document(document, result, 1500000, 200000, 3000, time.monotonic(), mode)
                self.assertEqual(len(result["instances"]), 1)
                self.assertEqual(len(result["meshes"]), 1)
                self.assertEqual(result["completeness"]["leaf_occurrence_count"], 4)
                self.assertEqual(result["completeness"]["empty_definition_count"], 1)
                self.assertEqual(result["completeness"]["empty_occurrence_count"], 2)
                self.assertEqual(result["completeness"]["point_definition_count"], 1)
                self.assertEqual(result["completeness"]["point_occurrence_count"], 1)
                empty = [row for row in result["non_geometric_leaves"] if row["kind"] == "explicit_empty"]
                self.assertEqual(len(empty), 2)
                self.assertEqual(empty[0]["definition_id"], empty[1]["definition_id"])
                self.assertEqual(empty[0]["definition_name"], "empty_anchor")
                self.assertTrue(all(not row["physical_part"] and row["faces"] == 0 and row["edges"] == 0
                                    and row["vertices"] == 0 for row in empty))
                np.testing.assert_allclose(np.asarray(empty[0]["transform"])[:3, 3], [10, 0, 0], atol=1e-6)
                np.testing.assert_allclose(np.asarray(empty[1]["transform"])[:3, 3], [20, 0, 0], atol=1e-6)
                self.assertEqual(len(result["annotations"]), 1)
                point = result["annotations"][0]
                self.assertEqual(point["definition_name"], "construction_point")
                self.assertFalse(point["physical_part"])
                np.testing.assert_allclose(point["world_points_mm"], [[31, 2, 3]], atol=1e-6)
                self.assertTrue(all("mesh_id" not in row for row in result["non_geometric_leaves"]))

    def test_only_empty_native_document_has_no_fake_display_instances(self):
        document = TDocStd_Document(TCollection_ExtendedString("BinXCAF"))
        tool = XCAFDoc_DocumentTool.ShapeTool_s(document.Main())
        empty = TopoDS_Compound()
        BRep_Builder().MakeCompound(empty)
        tool.AddShape(empty, False)
        result = _empty_scene(Path("native-empty-fixture.step"))
        with redirect_stdout(io.StringIO()), self.assertRaisesRegex(ValueError, "No displayable instances"):
            _extract_document(document, result, 1500000, 200000, 3000, time.monotonic())
        self.assertEqual(result["instances"], [])
        self.assertEqual(result["meshes"], [])
        self.assertEqual(result["completeness"]["empty_definition_count"], 1)
        self.assertEqual(result["completeness"]["empty_occurrence_count"], 1)

    def test_null_occurrence_is_not_misclassified_as_explicit_empty(self):
        document = _native_document_with_metadata()
        tool = XCAFDoc_DocumentTool.ShapeTool_s(document.Main())
        roots = TDF_LabelSequence()
        tool.GetFreeShapes(roots)
        self.assertEqual(roots.Length(), 1)
        root_shape = tool.GetShape_s(roots.Value(1))
        result = _empty_scene(Path("native-unresolved-occurrence-fixture.step"))
        with patch.object(XCAFDoc_ShapeTool, "GetShape_s", side_effect=[root_shape, root_shape, TopoDS_Shape()]):
            with redirect_stdout(io.StringIO()), self.assertRaisesRegex(ValueError, "occurrence has no transferred shape"):
                _extract_document(document, result, 1500000, 200000, 3000, time.monotonic())
        self.assertEqual(result["completeness"]["empty_occurrence_count"], 0)
        self.assertEqual(result["non_geometric_leaves"], [])
        self.assertEqual(result["instances"], [])

    def test_real_curve_leaf_is_not_classified_as_empty(self):
        document = TDocStd_Document(TCollection_ExtendedString("BinXCAF"))
        tool = XCAFDoc_DocumentTool.ShapeTool_s(document.Main())
        tool.AddShape(cq.Edge.makeLine((0, 0, 0), (3, 4, 5)).wrapped, False)
        result = _empty_scene(Path("native-curve-fixture.step"))
        with redirect_stdout(io.StringIO()):
            _extract_document(document, result, 1500000, 200000, 3000, time.monotonic(), "wireframe")
        self.assertEqual(len(result["instances"]), 1)
        self.assertEqual(result["meshes"][0]["segment_count"], 1)
        self.assertEqual(result["meshes"][0]["source_edges"], 1)
        self.assertEqual(result["non_geometric_leaves"], [])
        self.assertEqual(result["completeness"]["empty_occurrence_count"], 0)

    def test_wire_group_promotes_entire_mesh_without_deleting_positive_segments(self):
        shape = cq.Compound.makeCompound([
            cq.Edge.makeLine((0, 0, 0), (1000, 0, 0)),
            cq.Edge.makeLine((1000, 10, 0), (1000.000001, 10, 0)),
        ])
        mesh, center = _wire_group(shape, "thin-wire", 200000)
        self.assertEqual(mesh["vertex_dtype"], "float64")
        self.assertTrue(mesh["float64_promoted"])
        encoded = base64.b64decode(mesh["vertices"], validate=True)
        self.assertEqual(len(encoded), mesh["vertex_count"] * 24)
        points = np.frombuffer(encoded, dtype="<f8").reshape(-1, 3)
        segments = np.frombuffer(base64.b64decode(mesh["segments"], validate=True), dtype="<u4").reshape(-1, 2)
        self.assertEqual(len(segments), 2)
        self.assertEqual(mesh["covered_edges"], 2)
        self.assertTrue(np.all(np.any(points[segments[:, 0]] != points[segments[:, 1]], axis=1)))
        self.assertTrue(np.any(np.all(points.astype("<f4")[segments[:, 0]] == points.astype("<f4")[segments[:, 1]], axis=1)))
        np.testing.assert_allclose(mesh["bounds"]["min"], points.min(axis=0), atol=0)
        np.testing.assert_allclose(mesh["bounds"]["max"], points.max(axis=0), atol=0)
        world = points + center
        np.testing.assert_allclose(world[-2:], [[1000, 10, 0], [1000.000001, 10, 0]], atol=1e-12)

    def test_repeated_definition_keeps_both_nested_world_placements(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "assembly.step"
            _write_nested(path)
            before = hashlib.sha256(path.read_bytes()).hexdigest()
            result = _scene(path)
            self.assertEqual(result["scene_status"], "ok", result["errors"])
            self.assertEqual((len(result["meshes"]), len(result["instances"])), (1, 2))
            self.assertEqual(result["geometry"]["triangles"], 24)
            self.assertEqual(result["geometry"]["unique_triangles"], 12)
            self.assertEqual(result["geometry"]["covered_faces"], 12)
            self.assertEqual(result["completeness"]["synthetic_body_groups"], 0)
            self.assertEqual(result["completeness"]["omitted_positive_area_faces"], 0)
            self.assertEqual(result["instances"][0]["mesh_id"], result["instances"][1]["mesh_id"])
            np.testing.assert_allclose(np.asarray(result["instances"][0]["transform"])[:3, 3], [20, 0, 0], atol=1e-6)
            np.testing.assert_allclose(np.asarray(result["instances"][1]["transform"])[:3, 3], [10, 5, 0], atol=1e-6)
            points = _world_points(result)
            np.testing.assert_allclose(points.min(axis=0), [8.5, -1.5, -2], atol=1e-6)
            np.testing.assert_allclose(points.max(axis=0), [21, 6, 2], atol=1e-6)
            self.assertEqual(before, result["source"]["sha256"])
            self.assertEqual(before, hashlib.sha256(path.read_bytes()).hexdigest())

    def test_external_placement_is_shown_but_resolution_remains_unverified(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "assembly.step"
            _write_nested(path, external=True)
            result = _scene(path)
            self.assertEqual(result["scene_status"], "partial", result["errors"])
            self.assertEqual(len(result["instances"]), 2)
            self.assertEqual(result["completeness"]["external_resolution_status"], "load_status_unavailable")
            self.assertTrue(all(row["reader_registered"] and row["resolved"] is None
                                for row in result["source"]["external_references"]))
            points = _world_points(result)
            np.testing.assert_allclose(points.max(axis=0), [21, 6, 2], atol=1e-6)

    def test_all_free_roots_are_retained(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "parts.step"
            document = TDocStd_Document(TCollection_ExtendedString("BinXCAF"))
            tool = XCAFDoc_DocumentTool.ShapeTool_s(document.Main())
            for x in (-10, 10):
                tool.AddShape(cq.Workplane("XY").box(1, 2, 3).val().translate((x, 0, 0)).wrapped, False)
            writer = STEPCAFControl_Writer()
            self.assertTrue(writer.Transfer(document, STEPControl_AsIs))
            self.assertEqual(writer.Write(str(path)), IFSelect_RetDone)
            result = _scene(path)
            self.assertEqual(result["scene_status"], "ok", result["errors"])
            self.assertEqual(result["geometry"]["free_root_count"], 2)
            self.assertEqual(len(result["instances"]), 2)
            points = _world_points(result)
            np.testing.assert_allclose(points[:, 0].min(), -10.5, atol=1e-6)
            np.testing.assert_allclose(points[:, 0].max(), 10.5, atol=1e-6)

    def test_root_location_is_applied_once_to_nested_geometry(self):
        document = TDocStd_Document(TCollection_ExtendedString("BinXCAF"))
        tool = XCAFDoc_DocumentTool.ShapeTool_s(document.Main())
        part = tool.AddShape(cq.Workplane("XY").box(2, 3, 4).val().wrapped, False)
        compound = TopoDS_Compound()
        BRep_Builder().MakeCompound(compound)
        root = tool.AddShape(compound, False)
        tool.AddComponent(root, part, _location(5))
        tool.UpdateAssemblies()
        tool.SetShape(root, tool.GetShape_s(root).Moved(_location(100)))
        result = _empty_scene(Path("native-root-location-fixture.step"))
        with redirect_stdout(io.StringIO()):
            _extract_document(document, result, 1500000, 200000, 3000, time.monotonic())
        points = _world_points(result)
        np.testing.assert_allclose(points.min(axis=0), [104, -1.5, -2], atol=1e-6)
        np.testing.assert_allclose(points.max(axis=0), [106, 1.5, 2], atol=1e-6)
        np.testing.assert_allclose(points.min(axis=0), result["bounds"]["min"], atol=1e-6)
        np.testing.assert_allclose(points.max(axis=0), result["bounds"]["max"], atol=1e-6)

    def test_flattened_compound_solids_are_synthetic_not_publisher_parts(self):
        document = TDocStd_Document(TCollection_ExtendedString("BinXCAF"))
        tool = XCAFDoc_DocumentTool.ShapeTool_s(document.Main())
        compound = cq.Compound.makeCompound([cq.Workplane("XY").box(1, 2, 3).val().translate((x, 0, 0))
                                            for x in (-5, 5)])
        tool.AddShape(compound.wrapped, False)
        result = _empty_scene(Path("native-flat-fixture.step"))
        with redirect_stdout(io.StringIO()):
            _extract_document(document, result, 1500000, 200000, 3000, time.monotonic())
        self.assertEqual(result["completeness"]["leaf_occurrence_count"], 1)
        self.assertEqual(result["completeness"]["synthetic_body_groups"], 2)
        self.assertTrue(all(instance["body_split"] for instance in result["instances"]))
        self.assertTrue(all("solid" in instance["name"] for instance in result["instances"]))
        self.assertTrue(any("not publisher part identities" in warning for warning in result["warnings"]))

    def test_flattened_compound_retains_stray_positive_area_surface(self):
        solids = [cq.Workplane("XY").box(1, 2, 3).val().translate((x, 0, 0)) for x in (-5, 5)]
        face = cq.Workplane("XY").rect(2, 2).extrude(1).val().Faces()[0].translate((0, 0, 10))
        groups = _body_groups(cq.Compound.makeCompound(solids + [face]))
        self.assertEqual(len(groups), 3)
        self.assertEqual(groups[-1][2], "residual_surfaces")
        self.assertEqual(sum(len(shape.Faces()) for shape, _, _ in groups), 13)

    def test_locally_centered_vertices_do_not_collapse_remote_geometry(self):
        shape = cq.Workplane("XY").box(2, 3, 4).val().translate((1e9, -1e9, 1e9))
        mesh, center = _mesh_group(shape, "test", 200000)
        points = np.frombuffer(base64.b64decode(mesh["vertices"]), dtype="<f4").reshape(-1, 3)
        np.testing.assert_allclose(center, [1e9, -1e9, 1e9], atol=1e-5)
        np.testing.assert_allclose(points.min(axis=0), [-1, -1.5, -2], atol=1e-6)
        np.testing.assert_allclose(points.max(axis=0), [1, 1.5, 2], atol=1e-6)
        self.assertEqual(mesh["vertex_dtype"], "float32")
        self.assertEqual(mesh["index_dtype"], "uint32")

    def test_declared_meters_scale_geometry_and_positions_to_mm(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "meters.step"
            _write_nested(path)
            text = path.read_text()
            self.assertIn("SI_UNIT(.MILLI.,.METRE.)", text)
            path.write_text(text.replace("SI_UNIT(.MILLI.,.METRE.)", "SI_UNIT($,.METRE.)"))
            result = _scene(path)
            self.assertEqual(result["scene_status"], "ok", result["errors"])
            self.assertEqual(result["source"]["unit"], "mm")
            points = _world_points(result)
            np.testing.assert_allclose(points.max(axis=0), [21000, 6000, 2000], atol=1e-4)

    def test_surface_coverage_failure_never_leaves_a_partial_surface_mesh(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "part.step"
            cq.exporters.export(cq.Workplane("XY").box(1, 2, 3).val(), str(path))
            with patch("cadlearn.assembly_scene._verify_face_coverage", side_effect=ValueError("positive area missing")):
                result = _scene(path)
            self.assertEqual(result["scene_status"], "partial", result["errors"])
            self.assertEqual(result["display_mode"], "wireframe")
            self.assertEqual(result["geometry"]["covered_faces"], 0)
            self.assertEqual(result["geometry"]["triangles"], 0)
            self.assertEqual(result["geometry"]["covered_edges"], 12)
            self.assertTrue(all(mesh["display_mode"] == "wireframe" and mesh["triangle_count"] == 0
                                for mesh in result["meshes"]))
            self.assertIsNone(result["completeness"]["omitted_positive_area_faces"])
            self.assertEqual(result["completeness"]["surface_coverage"], "failed")

    def test_wireframe_fallback_restarts_all_leaves_not_mixed_partial_surfaces(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "parts.step"
            document = TDocStd_Document(TCollection_ExtendedString("BinXCAF"))
            tool = XCAFDoc_DocumentTool.ShapeTool_s(document.Main())
            for length, x in ((2, -5), (3, 5)):
                tool.AddShape(cq.Workplane("XY").box(length, 2, 3).val().translate((x, 0, 0)).wrapped, False)
            writer = STEPCAFControl_Writer()
            self.assertTrue(writer.Transfer(document, STEPControl_AsIs))
            self.assertEqual(writer.Write(str(path)), IFSelect_RetDone)
            import cadlearn.assembly_scene as module
            real = module._verify_face_coverage
            calls = 0

            def fail_second_definition(faces):
                nonlocal calls
                calls += 1
                if calls > 1:
                    raise ValueError("second definition surface coverage failed")
                return real(faces)

            with patch("cadlearn.assembly_scene._verify_face_coverage", side_effect=fail_second_definition):
                result = _scene(path)
            self.assertEqual(result["display_mode"], "wireframe", result["errors"])
            self.assertEqual(result["scene_status"], "partial")
            self.assertEqual(len(result["instances"]), 2)
            self.assertEqual(len(result["meshes"]), 2)
            self.assertTrue(all(mesh["triangle_count"] == 0 and mesh["segment_count"] == 12 for mesh in result["meshes"]))
            self.assertEqual(result["geometry"]["covered_edges"], 24)
            self.assertEqual(result["completeness"]["status"], "all_transferred_leaf_edges_covered")

    def test_cad_edge_wireframe_uses_native_curves_and_valid_segment_indices(self):
        shape = cq.Workplane("XY").circle(5).extrude(3).val()
        mesh, center = _wire_group(shape, "wire", 200000)
        points = np.frombuffer(base64.b64decode(mesh["vertices"], validate=True), dtype="<f4").reshape(-1, 3)
        segments = np.frombuffer(base64.b64decode(mesh["segments"], validate=True), dtype="<u4").reshape(-1, 2)
        self.assertEqual(mesh["display_mode"], "wireframe")
        self.assertEqual(mesh["triangle_count"], 0)
        self.assertEqual(mesh["covered_edges"], len(shape.Edges()))
        self.assertGreater(len(segments), 30)
        self.assertLess(segments.max(), len(points))
        self.assertTrue(np.all(np.any(points[segments[:, 0]] != points[segments[:, 1]], axis=1)))
        np.testing.assert_allclose(center, [0, 0, 1.5], atol=1e-6)

    def test_cad_edge_partition_retains_stray_wire_outside_flattened_solids(self):
        solids = [cq.Workplane("XY").box(1, 2, 3).val().translate((x, 0, 0)) for x in (-5, 5)]
        edge = cq.Edge.makeLine((0, 0, 10), (1, 2, 11))
        groups = _body_groups(cq.Compound.makeCompound(solids + [edge]), "wireframe")
        self.assertEqual(len(groups), 3)
        self.assertEqual(groups[-1][2], "residual_curves")
        self.assertEqual(sum(len(shape.Edges()) for shape, _, _ in groups), 25)

    def test_instance_and_triangle_limits_do_not_trim_source_geometry(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "assembly.step"
            _write_nested(path)
            for settings in ({"max_instances": 1}, {"max_triangles": 11}, {"max_definition_triangles": 11}):
                with self.subTest(settings=settings):
                    result = _scene(path, **settings)
                    self.assertEqual(result["scene_status"], "failed")
                    self.assertEqual(result["meshes"], [])
                    self.assertEqual(result["instances"], [])

    def test_invalid_limit_values_fail_before_native_transfer(self):
        for settings in ({"max_instances": True}, {"max_triangles": 0}, {"max_definition_triangles": 200001}):
            with self.subTest(settings=settings), patch("cadlearn.assembly_scene._read_document") as native:
                result = _scene(Path("never-read.step"), **settings)
                self.assertEqual(result["scene_status"], "failed")
                native.assert_not_called()

    def test_empty_broken_or_source_code_never_yields_fake_instances(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for filename, content in (("broken.step", "not a STEP"), ("empty.step", ""),
                                      ("model.py", "raise RuntimeError('must not execute')")):
                with self.subTest(filename=filename):
                    path = root / filename
                    path.write_text(content)
                    result = _scene(path)
                    self.assertEqual(result["scene_status"], "failed")
                    self.assertEqual(result["instances"], [])
                    self.assertEqual(result["meshes"], [])

    def test_missing_external_dependency_fails_before_native_read(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "assembly.step"
            _write_nested(path, external=True)
            dependencies = list(Path(directory).glob("*.stp"))
            self.assertTrue(dependencies)
            dependencies[0].unlink()
            with patch("cadlearn.assembly_scene._read_document") as native:
                result = _scene(path)
            self.assertEqual(result["scene_status"], "failed")
            self.assertEqual(result["instances"], [])
            native.assert_not_called()

    def test_dependency_hash_change_after_native_transfer_discards_display(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "assembly.step"
            _write_nested(path, external=True)
            dependency = next(Path(directory).glob("*.stp"))
            import cadlearn.assembly_scene as module
            real = module._extract_document

            def change_after_extraction(*args, **kwargs):
                real(*args, **kwargs)
                dependency.write_bytes(dependency.read_bytes() + b"\n")

            with patch("cadlearn.assembly_scene._extract_document", side_effect=change_after_extraction):
                result = _scene(path)
            self.assertEqual(result["scene_status"], "failed")
            self.assertEqual(result["meshes"], [])
            self.assertEqual(result["instances"], [])
            self.assertEqual(result["geometry"]["triangles"], 0)
            self.assertTrue(any("dependency changed" in error for error in result["errors"]))

    def test_primary_hash_change_after_native_transfer_discards_display(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "assembly.step"
            _write_nested(path)
            import cadlearn.assembly_scene as module
            real = module._extract_document

            def change_after_extraction(*args, **kwargs):
                real(*args, **kwargs)
                path.write_bytes(path.read_bytes() + b"\n")

            with patch("cadlearn.assembly_scene._extract_document", side_effect=change_after_extraction):
                result = _scene(path)
            self.assertEqual(result["scene_status"], "failed")
            self.assertEqual(result["meshes"], [])
            self.assertEqual(result["instances"], [])
            self.assertEqual(result["geometry"]["triangles"], 0)
            self.assertTrue(any("Input changed" in error for error in result["errors"]))

    def test_oversized_input_is_rejected_before_read_or_hash(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "oversized.step"
            from cadlearn.asset_preview import MAX_INPUT_BYTES
            with path.open("wb") as stream:
                stream.truncate(MAX_INPUT_BYTES + 1)
            real_open = Path.open

            def forbid_source_read(current, mode="r", *args, **kwargs):
                if current.resolve() == path.resolve() and "r" in mode:
                    raise AssertionError("Oversized input was read or hashed")
                return real_open(current, mode, *args, **kwargs)

            with patch.object(Path, "open", forbid_source_read), patch("cadlearn.assembly_scene._read_document") as native:
                result = _scene(path)
            self.assertEqual(result["scene_status"], "failed")
            self.assertIsNone(result["source"]["sha256"])
            native.assert_not_called()

    def test_cli_refuses_output_alias_of_source_or_external_file(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "assembly.step"
            _write_nested(path, external=True)
            dependency = next(Path(directory).glob("*.stp"))
            for output in (path, dependency):
                with self.subTest(output=output.name), redirect_stderr(io.StringIO()):
                    with self.assertRaises(SystemExit) as error:
                        main(["--input", str(path), "--output", str(output)])
                    self.assertEqual(error.exception.code, 2)

    def test_cli_writes_data_only_scene_without_modifying_source(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "assembly.step"
            output = Path(directory) / "scene.json"
            _write_nested(path)
            before = path.read_bytes()
            with redirect_stdout(io.StringIO()):
                self.assertEqual(main(["--input", str(path), "--output", str(output)]), 0)
            report = json.loads(output.read_text())
            self.assertEqual(report["schema_version"], 1)
            self.assertEqual(report["scene_status"], "ok", report["errors"])
            self.assertEqual(path.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
