import tempfile
import unittest
from pathlib import Path

from cadlearn.program_policy import audit_program


class ProgramPolicyTests(unittest.TestCase):
    def audit(self, source):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "model.py"
            path.write_text(source, encoding="utf-8")
            return audit_program(path)

    def test_editable_builder_and_export_guard_are_allowed(self):
        result = self.audit("import cadquery as cq\nimport sys\ndef build():\n    return cq.Workplane('XY').box(1,2,3).val()\n")
        self.assertTrue(result["passed"])
        self.assertEqual(result["line_count"], 4)

    def test_reference_import_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "reference/file API"):
            self.audit("import cadquery as cq\ndef build():\n    return cq.importers.importStep('reference.step').val()\n")

    def test_native_ocp_loft_constructor_is_allowed(self):
        result = self.audit("from OCP.BRepOffsetAPI import BRepOffsetAPI_ThruSections\ndef build():\n    return BRepOffsetAPI_ThruSections(True, True)\n")
        self.assertTrue(result["passed"])

    def test_ocp_reference_reader_is_rejected(self):
        with self.assertRaises(ValueError):
            self.audit("from OCP.STEPControl import STEPControl_Reader\ndef build():\n    return STEPControl_Reader()\n")

    def test_dynamic_program_and_serialized_shape_are_rejected(self):
        for source in ("def build():\n    return eval('42')\n", "data='CASCADE Topology V3'\ndef build():\n    return data\n"):
            with self.assertRaises(ValueError):
                self.audit(source)

    def test_external_helper_import_is_rejected(self):
        with self.assertRaises(ValueError):
            self.audit("from another_model import build\n")

    def test_empty_or_duplicate_builder_is_rejected(self):
        for source in ("answer=42\n", "def build(): pass\ndef build(): pass\n"):
            with self.assertRaises(ValueError):
                self.audit(source)


if __name__ == "__main__":
    unittest.main()
