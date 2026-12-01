import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


SPEC = importlib.util.spec_from_file_location("doctor", Path(__file__).resolve().parents[1] / "tools/doctor.py")
DOCTOR = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(DOCTOR)


class DoctorTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        for name in ("reports/cad-atlas.html", "reports/assembly-motion.html",
                     "datasets/legacy-local/rehydration.json", "tools/serve_cad_atlas.py"):
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("fixture", encoding="utf-8")
        (self.root / "requirements.lock").write_text("numpy==2.5.5\n", encoding="utf-8")

    def test_site_requires_no_packages_or_external_tools(self):
        with patch.object(DOCTOR.metadata, "version", side_effect=AssertionError("No packages")), \
             patch.object(DOCTOR, "tool_info", side_effect=AssertionError("No tools")), \
             patch.object(DOCTOR.sys, "version_info", (3, 12, 9)), \
             patch.object(DOCTOR, "supports_site_platform", return_value=True):
            result = DOCTOR.check_environment(self.root)
        self.assertTrue(result["passed"])
        self.assertEqual(result["dependencies"], {})
        self.assertEqual(result["tools"], {})

    def test_site_missing_file_and_unsupported_python_fail(self):
        (self.root / "reports/cad-atlas.html").unlink()
        with patch.object(DOCTOR.sys, "version_info", (3, 9, 6)):
            result = DOCTOR.check_environment(self.root)
        self.assertFalse(result["passed"])
        self.assertTrue(any("Python 3.10" in error for error in result["errors"]))
        self.assertTrue(any("cad-atlas.html" in error for error in result["errors"]))

    def test_site_symlink_and_native_windows_fail(self):
        report = self.root / "reports/cad-atlas.html"
        report.unlink()
        report.symlink_to(self.root / "reports/assembly-motion.html")
        with patch.object(DOCTOR, "supports_site_platform", return_value=False):
            result = DOCTOR.check_environment(self.root)
        self.assertFalse(result["passed"])
        self.assertTrue(any("Windows" in error for error in result["errors"]))
        self.assertTrue(any("unsafe" in error for error in result["errors"]))

    def test_site_rejects_symlinked_ancestor(self):
        destination = self.root / "reports-real"
        (self.root / "reports").rename(destination)
        (self.root / "reports").symlink_to(destination, target_is_directory=True)
        result = DOCTOR.check_environment(self.root)
        self.assertFalse(result["passed"])
        self.assertTrue(any("cad-atlas.html" in error for error in result["errors"]))

    def test_pin_parser_is_exact_and_rejects_duplicates_and_empty_locks(self):
        path = self.root / "requirements.lock"
        for content in ("numpy>=2\n", "numpy==2.5.5\nNumPy==2.5.5\n", "# empty\n"):
            path.write_text(content, encoding="utf-8")
            with self.assertRaises(ValueError):
                DOCTOR.locked_dependencies(path)
        path.write_text("# comment\nnumpy==2.5.5\n", encoding="utf-8")
        self.assertEqual(DOCTOR.locked_dependencies(path), {"numpy": "2.5.5"})

    def test_rebuild_reports_missing_dependencies_and_tools(self):
        def missing(name):
            raise DOCTOR.metadata.PackageNotFoundError(name)

        with patch.object(DOCTOR.sys, "version_info", (3, 12, 9)), \
             patch.object(DOCTOR.metadata, "version", side_effect=missing), \
             patch.object(DOCTOR, "tool_info", return_value={"available": False}):
            result = DOCTOR.check_environment(self.root, "rebuild")
        self.assertFalse(result["passed"])
        self.assertEqual(result["dependencies"]["numpy"]["installed"], None)
        self.assertEqual(len(result["tools"]), 4)

    def test_rebuild_checks_libx264_and_python_minor_version(self):
        from types import SimpleNamespace

        with patch.object(DOCTOR.sys, "version_info", (3, 13, 1)), \
             patch.object(DOCTOR.metadata, "version", return_value="2.5.5"), \
             patch.object(DOCTOR, "tool_info", return_value={"available": True, "path": "/fixture/tool"}), \
             patch.object(DOCTOR.subprocess, "run", return_value=SimpleNamespace(returncode=0, stdout="no encoder")):
            result = DOCTOR.check_environment(self.root, "rebuild")
        self.assertFalse(result["passed"])
        self.assertTrue(any("Python 3.12" in error for error in result["errors"]))
        self.assertTrue(any("libx264" in error for error in result["errors"]))

    def test_cli_outputs_json_and_a_failed_status(self):
        import contextlib
        import io

        (self.root / "reports/cad-atlas.html").unlink()
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            status = DOCTOR.main(["--root", str(self.root)])
        self.assertEqual(status, 1)
        self.assertFalse(json.loads(output.getvalue())["passed"])
