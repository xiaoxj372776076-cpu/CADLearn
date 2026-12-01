import json
from pathlib import Path
import tempfile
import unittest

from cadlearn.repository_paths import MAX_ORIGINS_BYTES, historical_roots, resolve_recorded_path


class RepositoryPathsTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name).resolve()
        self.report = self.root / "reports/cad-atlas.html"
        self.report.parent.mkdir()
        self.report.write_bytes(b"verified snapshot fixture")
        self.origins = self.root / "datasets/snapshot-origins.json"
        self.origins.parent.mkdir()
        self.old = "/unavailable-snapshot-fixture/CADLearn"

    def write_origins(self, roots=None):
        self.origins.write_text(json.dumps({"schema_version": 1,
                                            "historical_repository_roots": roots if roots is not None else [self.old]}))

    def test_relative_and_current_absolute_paths_need_no_origin_file(self):
        self.assertEqual(resolve_recorded_path(self.root, "reports/cad-atlas.html"), self.report)
        self.assertEqual(resolve_recorded_path(self.root, str(self.report)), self.report)
        self.assertEqual(historical_roots(self.root), ())

    def test_declared_historical_prefix_maps_without_an_old_checkout(self):
        self.write_origins()
        self.assertEqual(resolve_recorded_path(self.root, self.old + "/reports/cad-atlas.html"), self.report)
        self.assertEqual(historical_roots(self.root), (Path(self.old),))

    def test_empty_origin_list_is_valid(self):
        self.write_origins([])
        self.assertEqual(resolve_recorded_path(self.root, "reports/cad-atlas.html"), self.report)
        with self.assertRaises(ValueError):
            resolve_recorded_path(self.root, self.old + "/reports/cad-atlas.html")

    def test_old_absolute_paths_are_not_inferred_from_matching_suffixes(self):
        for value in (self.old + "/reports/cad-atlas.html", "/etc/reports/cad-atlas.html"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                resolve_recorded_path(self.root, value)

    def test_prefix_lookalikes_are_not_declared_origins(self):
        self.write_origins()
        for prefix in (self.old + "-other", str(self.root) + "-other"):
            with self.subTest(prefix=prefix), self.assertRaises(ValueError):
                resolve_recorded_path(self.root, prefix + "/reports/cad-atlas.html")

    def test_noncanonical_paths_and_hidden_suffixes_are_rejected(self):
        self.write_origins()
        for value in ("", "reports/../reports/cad-atlas.html", "reports/./cad-atlas.html",
                      "reports//cad-atlas.html", "reports/cad-atlas.html/", "reports/.secret",
                      ".git/config", self.old + "/../CADLearn/reports/cad-atlas.html",
                      self.old + "//reports/cad-atlas.html", self.old + "/.hidden/report.html"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                resolve_recorded_path(self.root, value)

    def test_invalid_types_controls_and_backslashes_are_rejected(self):
        for value in (None, 42, True, [], "reports/a\\b", "reports/a\0b", "reports/a\nb",
                      "reports/a\tb", "reports/a\x7fb", "reports/a\x85b", "reports/a\ud800b", "x" * 8193):
            with self.subTest(value=value), self.assertRaises(ValueError):
                resolve_recorded_path(self.root, value)

    def test_relative_missing_files_do_not_fall_back_to_the_old_repository(self):
        self.write_origins()
        with self.assertRaises(FileNotFoundError):
            resolve_recorded_path(self.root, self.old + "/reports/missing.html")

    def test_recorded_root_itself_and_directories_are_not_files(self):
        self.write_origins()
        for value in (str(self.root), self.old, "reports"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                resolve_recorded_path(self.root, value)

    def test_symlink_files_and_ancestors_are_rejected_after_mapping(self):
        self.write_origins()
        (self.root / "reports/alias.html").symlink_to(self.report)
        (self.root / "alias").symlink_to(self.report.parent, target_is_directory=True)
        for value in ("reports/alias.html", "alias/cad-atlas.html",
                      self.old + "/reports/alias.html", self.old + "/alias/cad-atlas.html"):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "symlink"):
                resolve_recorded_path(self.root, value)

    def test_external_symlink_files_are_rejected(self):
        with tempfile.TemporaryDirectory() as outside:
            target = Path(outside) / "external.html"
            target.write_bytes(b"must not read")
            (self.root / "reports/outside.html").symlink_to(target)
            with self.assertRaisesRegex(ValueError, "symlink"):
                resolve_recorded_path(self.root, "reports/outside.html")

    def test_origin_config_and_its_ancestor_cannot_be_symlinks(self):
        config = self.root / "reports/origins.json"
        config.write_text(json.dumps({"schema_version": 1, "historical_repository_roots": [self.old]}))
        self.origins.symlink_to(config)
        with self.assertRaisesRegex(ValueError, "symlink"):
            resolve_recorded_path(self.root, "reports/cad-atlas.html")
        self.origins.unlink()
        self.origins.parent.rmdir()
        self.origins.parent.symlink_to(self.root / "reports", target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "symlink"):
            resolve_recorded_path(self.root, "reports/cad-atlas.html")

    def test_origin_config_must_be_a_bounded_regular_file(self):
        self.origins.mkdir()
        with self.assertRaisesRegex(ValueError, "regular"):
            historical_roots(self.root)
        self.origins.rmdir()
        for raw in (b"", b"x" * (MAX_ORIGINS_BYTES + 1)):
            self.origins.write_bytes(raw)
            with self.subTest(size=len(raw)), self.assertRaisesRegex(ValueError, "byte limit"):
                historical_roots(self.root)

    def test_schema_versions_keys_and_duplicate_json_are_strict(self):
        for raw in (b"[]", b"null", b"{broken}", b"\xff", b'{"schema_version":1}',
                    b'{"schema_version":true,"historical_repository_roots":[]}',
                    b'{"schema_version":2,"historical_repository_roots":[]}',
                    b'{"schema_version":1,"historical_repository_roots":[],"extra":1}',
                    b'{"schema_version":1,"schema_version":1,"historical_repository_roots":[]}'):
            self.origins.write_bytes(raw)
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                historical_roots(self.root)

    def test_origin_list_requires_absolute_canonical_unique_bounded_roots(self):
        for roots in (None, "not a list", [self.old] * 2, ["/"], ["relative/root"],
                      [self.old + "/"], [self.old + "//nested"], [self.old + "/../other"],
                      ["/bad\\root"], [True], ["/root" + str(index) for index in range(9)]):
            self.origins.write_text(json.dumps({"schema_version": 1, "historical_repository_roots": roots}))
            with self.subTest(roots=roots), self.assertRaises(ValueError):
                historical_roots(self.root)

    def test_hidden_checkout_root_does_not_make_public_suffixes_hidden(self):
        hidden = self.root / ".checkout"
        (hidden / "reports").mkdir(parents=True)
        report = hidden / "reports/cad-atlas.html"
        report.write_bytes(b"snapshot")
        self.assertEqual(resolve_recorded_path(hidden, str(report)), report)


if __name__ == "__main__":
    unittest.main()
