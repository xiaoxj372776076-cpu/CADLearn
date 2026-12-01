import tempfile
import unittest
from pathlib import Path

from cadlearn.experiment import freeze_programs, resolve_inside
from cadlearn.program_policy import digest_file


class ExperimentFreezeTests(unittest.TestCase):
    def test_path_traversal_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with self.assertRaises(ValueError):
                resolve_inside(root, "../outside.step")

    def test_freeze_is_identical_and_requires_explicit_revision(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "models/model.py"
            source.parent.mkdir()
            source.write_text("import cadquery as cq\ndef build():\n    return cq.Workplane('XY').box(1,2,3).val()\n")
            sample = {"id": "model", "program_path": "models/model.py"}
            first = freeze_programs(root, [sample])
            self.assertEqual(first["programs"][0]["program_sha256"], digest_file(source))
            self.assertEqual(first, freeze_programs(root, [sample]))
            source.write_text(source.read_text().replace("box(1,2,3)", "box(2,3,4)"))
            with self.assertRaises(ValueError):
                freeze_programs(root, [sample])
            revised = freeze_programs(root, [sample], replace=True)
            self.assertNotEqual(first["programs"][0]["program_sha256"], revised["programs"][0]["program_sha256"])


if __name__ == "__main__":
    unittest.main()
