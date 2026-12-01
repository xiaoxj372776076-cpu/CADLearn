"""Real XCAF STEP fixtures, including repeated instances and external parts."""

import hashlib
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest

import cadquery as cq
import numpy as np
from OCP.BRep import BRep_Builder
from OCP.IFSelect import IFSelect_RetDone
from OCP.STEPCAFControl import STEPCAFControl_Writer
from OCP.STEPControl import STEPControl_AsIs
from OCP.TCollection import TCollection_ExtendedString
from OCP.TDataStd import TDataStd_Name
from OCP.TDocStd import TDocStd_Document
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS_Compound
from OCP.XCAFDoc import XCAFDoc_DocumentTool
from OCP.gp import gp_Ax1, gp_Dir, gp_Pnt, gp_Trsf, gp_Vec

from cadlearn.assembly_inventory import inspect_step


EMPTY_STEP = """ISO-10303-21;
HEADER;
FILE_DESCRIPTION(('empty fixture'),'2;1');
FILE_NAME('empty.step','2026-11-30',(''),(''),'','','');
FILE_SCHEMA(('AUTOMOTIVE_DESIGN'));
ENDSEC;
DATA;
ENDSEC;
END-ISO-10303-21;
"""


def _location(x, y=0, z=0, rotation=0):
    transform = gp_Trsf()
    if rotation:
        transform.SetRotation(gp_Ax1(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1)), rotation)
    transform.SetTranslationPart(gp_Vec(x, y, z))
    return TopLoc_Location(transform)


def _write_fixture(path, *, external=False):
    document = TDocStd_Document(TCollection_ExtendedString("BinXCAF"))
    tool = XCAFDoc_DocumentTool.ShapeTool_s(document.Main())
    box = cq.Workplane("XY").box(2, 3, 4).val()
    part = tool.AddShape(box.wrapped, False)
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
    tool.AddComponent(root, nested, _location(10, 0, rotation=np.pi / 2))
    tool.UpdateAssemblies()
    writer = STEPCAFControl_Writer()
    if not writer.Transfer(document, STEPControl_AsIs, "part_" if external else None):
        raise RuntimeError("Cannot transfer fixture")
    if writer.Write(str(path)) != IFSelect_RetDone:
        raise RuntimeError("Cannot write fixture")


class AssemblyInventoryTests(unittest.TestCase):
    def test_repeated_part_has_one_definition_and_two_accumulated_placements(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "assembly.step"
            _write_fixture(path)
            report = inspect_step(path)
            self.assertEqual(report["status"], "ok", report["errors"])
            self.assertEqual(report["free_shape_count"], 1)
            self.assertEqual(report["assembly_definition_count"], 2)
            self.assertEqual(report["leaf_definition_count"], 1)
            self.assertEqual(report["leaf_occurrence_count"], 2)
            leafs = [o for o in report["occurrences"] if not o["is_assembly"]]
            self.assertEqual(leafs[0]["definition_id"], leafs[1]["definition_id"])
            np.testing.assert_allclose(np.array(leafs[0]["world_placement_3x4"])[:, 3], [20, 0, 0], atol=1e-7)
            np.testing.assert_allclose(np.array(leafs[1]["world_placement_3x4"])[:, 3], [10, 5, 0], atol=1e-7)
            np.testing.assert_allclose(np.array(leafs[1]["world_placement_3x4"])[:, :3], [[0, -1, 0], [1, 0, 0], [0, 0, 1]], atol=1e-7)
            self.assertEqual(report["sha256"], hashlib.sha256(path.read_bytes()).hexdigest())
            self.assertEqual(report["size_bytes"], path.stat().st_size)
            self.assertEqual(report["assembly_feasibility"], "not_evaluated")

    def test_simple_part_has_no_assembly_definition(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "part.step"
            cq.exporters.export(cq.Workplane("XY").box(1, 2, 3).val(), str(path))
            report = inspect_step(path, check_validity=False)
            self.assertEqual(report["status"], "ok")
            self.assertEqual(report["assembly_definition_count"], 0)
            self.assertEqual(report["leaf_occurrence_count"], 1)
            self.assertEqual(report["definitions"][0]["solids"], 1)
            self.assertIsNone(report["definitions"][0]["valid"])

    def test_declared_meters_convert_instance_placements_to_mm(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "meters.step"
            _write_fixture(path)
            text = path.read_text()
            self.assertIn("SI_UNIT(.MILLI.,.METRE.)", text)
            path.write_text(text.replace("SI_UNIT(.MILLI.,.METRE.)", "SI_UNIT($,.METRE.)"))
            report = inspect_step(path)
            self.assertEqual(report["status"], "ok", report["errors"])
            self.assertEqual(report["output_length_unit"], "mm")
            leafs = [o for o in report["occurrences"] if not o["is_assembly"]]
            np.testing.assert_allclose(np.array(leafs[0]["world_placement_3x4"])[:, 3], [20000, 0, 0], atol=1e-5)
            np.testing.assert_allclose(np.array(leafs[1]["world_placement_3x4"])[:, 3], [10000, 5000, 0], atol=1e-5)

    def test_empty_step_is_not_a_successful_model(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "empty.step"
            path.write_text(EMPTY_STEP)
            report = inspect_step(path)
            self.assertEqual(report["status"], "empty_geometry")
            self.assertEqual(report["leaf_occurrence_count"], 0)

    def test_broken_step_reports_failure_with_hash(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "broken.step"
            path.write_text("not a STEP")
            report = inspect_step(path)
            self.assertEqual(report["status"], "read_failure")
            self.assertIsNotNone(report["sha256"])
            self.assertTrue(report["errors"])

    def test_external_files_resolve_from_published_relative_layout(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "assembly.step"
            _write_fixture(path, external=True)
            report = inspect_step(path)
            self.assertTrue(report["external_references"])
            self.assertEqual(report["status"], "ok", report)
            self.assertEqual(report["leaf_occurrence_count"], 2)
            self.assertTrue(all(r["available"] and r["reader_registered"] for r in report["external_references"]))
            self.assertEqual(report["external_resolution_status"], "load_status_unavailable")
            self.assertTrue(all(r["resolved"] is None for r in report["external_references"]))

    def test_missing_external_part_remains_unresolved(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "assembly.step"
            _write_fixture(path, external=True)
            dependencies = [p for p in Path(directory).glob("*.stp") if p != path]
            self.assertTrue(dependencies)
            dependencies[0].unlink()
            report = inspect_step(path)
            self.assertEqual(report["status"], "unresolved_external_reference", report)
            self.assertTrue(any(not r["available"] or not r["resolved"] for r in report["external_references"]))

    def test_hierarchy_limit_is_explicit(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "assembly.step"
            _write_fixture(path)
            report = inspect_step(path, max_occurrences=2)
            self.assertEqual(report["status"], "partial_inventory")
            self.assertTrue(report["hierarchy_truncated"])
            self.assertEqual(report["occurrence_count"], 2)

    def test_unsafe_external_path_is_not_followed(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "escape.step"
            text = EMPTY_STEP.replace("DATA;", "DATA;\n#1=DOCUMENT_FILE('','','../private.step',#2);")
            path.write_text(text)
            report = inspect_step(path)
            self.assertEqual(report["status"], "unsafe_external_reference")
            self.assertFalse(report["external_references"][0]["safe_relative_path"])

    def test_nonpositive_limits_are_rejected(self):
        with self.assertRaises(ValueError):
            inspect_step(Path("unused"), max_occurrences=0)

    def test_missing_file_is_a_read_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            report = inspect_step(Path(directory) / "missing.step")
            self.assertEqual(report["status"], "read_failure")
            self.assertIsNone(report["sha256"])


class AssemblyAuditTests(unittest.TestCase):
    @staticmethod
    def _tool():
        path = Path(__file__).resolve().parents[1] / "tools/audit_assembly_sources.py"
        spec = importlib.util.spec_from_file_location("audit_assembly_sources", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def test_offline_collection_separates_success_empty_and_integrity_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            originals = base / "originals/fixture"
            originals.mkdir(parents=True)
            assembly = originals / "assembly.step"
            empty = originals / "empty.step"
            changed = originals / "changed.step"
            _write_fixture(assembly)
            empty.write_text(EMPTY_STEP)
            changed.write_text(EMPTY_STEP)
            catalog_path = base / "catalog.json"
            collection_path = base / "collection.json"
            catalog_path.write_text(json.dumps({"cases": [{"id": "fixture", "assembly_path": "assembly.step", "files": []}]}))
            files = [{
                "case_id": "fixture",
                "role": "assembly" if path == assembly else "part",
                "source_path": path.name,
                "local_path": path.relative_to(base).as_posix(),
                "bytes": path.stat().st_size,
                "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                "status": "materialized",
            } for path in (assembly, empty, changed)]
            files[2]["sha256"] = "0" * 64
            collection_path.write_text(json.dumps({"files": files}))
            output = base / "validation"
            summary = self._tool().audit_collection(catalog_path, collection_path, output, timeout=20, jobs=2)
            self.assertEqual(summary["status_counts"], {"ok": 1, "empty_geometry": 1, "integrity_mismatch": 1})
            self.assertEqual(summary["primary_assemblies_read_ok"], 1)
            self.assertEqual(summary["step_file_count"], 3)
            self.assertEqual(summary["assembly_feasibility"], "not_evaluated")
            inventory = json.loads((output / "fixture/inventory.json").read_text())
            self.assertEqual(inventory["primary_assemblies"][0]["leaf_occurrence_count"], 2)
            self.assertEqual(json.loads((output / "summary.json").read_text())["file_count"], 3)

    def test_timeout_kills_worker_and_retains_only_bounded_diagnostics(self):
        with tempfile.TemporaryDirectory() as directory:
            log = Path(directory) / "worker.txt"
            module = self._tool()
            execution = module._execute_bounded(
                [sys.executable, "-c", "import time; print('x'*100000, flush=True); time.sleep(10)"],
                0.3,
                log,
            )
            self.assertTrue(execution["timed_out"])
            self.assertTrue(execution["diagnostics_truncated"])
            self.assertLess(log.stat().st_size, module.LOG_BYTE_LIMIT + 200)


if __name__ == "__main__":
    unittest.main()
