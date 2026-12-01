"""Synthetic safety tests independent of any public or private CAD asset."""

import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from cadlearn import safe_artifacts as IO


class SafeArtifactsTests(unittest.TestCase):
    def test_hidden_traversing_control_and_backslash_paths_are_rejected(self):
        for value in ("../x", "/x", "a//b", "a/./b", ".git/config", "a\\b", "a\nb"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                IO.relative_parts(value)

    def test_read_is_bounded_and_content_record_is_exact(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "data").write_bytes(b"fixture")
            self.assertEqual(IO.read_bytes(root, "data", 7), b"fixture")
            with self.assertRaises(ValueError):
                IO.read_bytes(root, "data", 6)
            self.assertEqual(IO.record("data", b"fixture"),
                             {"path": "data", "bytes": 7,
                              "sha256": hashlib.sha256(b"fixture").hexdigest()})

    def test_duplicate_json_keys_are_rejected(self):
        with self.assertRaises(ValueError):
            json.loads('{"x": 1, "x": 2}', object_pairs_hook=IO.unique_object)

    def test_leaf_and_parent_symlinks_are_rejected_without_modifying_target(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            outside = root / "target"
            outside.write_bytes(b"preserved")
            (root / "link").symlink_to(outside)
            with self.assertRaises(ValueError):
                IO.read_bytes(root, "link")
            with self.assertRaises(ValueError):
                IO.write_generated(root, "link", b"replacement")
            directory = root / "directory"
            directory.mkdir()
            (root / "alias").symlink_to(directory, target_is_directory=True)
            with self.assertRaises(ValueError):
                IO.write_generated(root, "alias/new", b"replacement")
            self.assertEqual(outside.read_bytes(), b"preserved")
            self.assertFalse((directory / "new").exists())

    def test_generated_nested_and_root_files_are_complete_and_leave_no_temporary_file(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            IO.write_generated(root, "reports/test.json", b"first")
            IO.write_generated(root, "reports/test.json", b"second")
            IO.write_generated(root, "root.json", b"root")
            self.assertEqual(IO.read_bytes(root, "reports/test.json"), b"second")
            self.assertEqual(IO.read_bytes(root, "root.json"), b"root")
            self.assertFalse(list(root.rglob(".cadlearn-artifact-*")))


if __name__ == "__main__":
    unittest.main()
