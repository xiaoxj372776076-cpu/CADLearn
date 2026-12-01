"""Publication scope tests use synthetic files, not user CAD packages."""

import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("public_export", ROOT / "tools/export_public.py")
EXPORT = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(EXPORT)
POLICY = json.loads((ROOT / "publication/policy.json").read_text())


class PublicExportTests(unittest.TestCase):
    def test_private_and_latest_case_paths_are_excluded(self):
        for name in ("reports/local-ale/index.html", "reports/local-ale/scenes/case.json",
                     "datasets/local-hydraulic-cylinder/originals/part.step",
                     "datasets/local-industrial-samples/originals/part.step",
                     "docs/ale-examples-review.md", "tools/add_bd_review.py"):
            with self.subTest(name=name):
                self.assertTrue(EXPORT.excluded(name, POLICY))

    def test_public_and_generic_code_are_allowed(self):
        for name in ("datasets/step-assemblies-gallery/originals/part.step",
                     "datasets/assemblies-public-10/catalog.json",
                     "reports/assembly-sequences.html", "src/cadlearn/asset_preview.py"):
            self.assertFalse(EXPORT.excluded(name, POLICY))

    def test_similar_prefix_does_not_match_exclusion_tree(self):
        self.assertFalse(EXPORT.excluded("reports/local-ale-other/public.json", POLICY))

    def test_target_is_exact_cadlearn_master(self):
        self.assertEqual(POLICY["repository_url"], "https://github.com/xiaoxj372776076-cpu/CADLearn")
        self.assertEqual(POLICY["branch"], "master")

    def test_all_overlay_sources_exist(self):
        for name in POLICY["overlays"].values():
            self.assertTrue((ROOT / name).is_file())

    def test_audit_rejects_private_paths_even_if_tracked(self):
        with patch.object(EXPORT, "candidates", return_value=["reports/local-ale/index.html"]):
            with self.assertRaisesRegex(ValueError, "Excluded case"):
                EXPORT.audit(ROOT, POLICY)

    def test_audit_detects_private_geometry_renamed_to_public_path(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            path = root / "reports/example.obj"
            path.parent.mkdir()
            path.write_bytes(b"synthetic private mesh")
            with patch.object(EXPORT, "candidates", return_value=["reports/example.obj"]):
                with self.assertRaisesRegex(ValueError, "Private asset duplicate"):
                    EXPORT.audit(root, POLICY, {EXPORT.digest(path)})

    def test_existing_destination_is_never_overwritten(self):
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaisesRegex(ValueError, "Destination must not exist"):
                EXPORT.export(ROOT, Path(folder), POLICY)


if __name__ == "__main__":
    unittest.main()
