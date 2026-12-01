"""Pure-stdlib repository snapshot and clean-HEAD regression fixtures."""

from contextlib import redirect_stdout
import copy
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock
import zipfile


SPEC = importlib.util.spec_from_file_location(
    "check_repository", Path(__file__).resolve().parents[1] / "tools/check_repository.py")
CHECKER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(CHECKER)


def put(root, name, payload):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)
    return {"path": name, "bytes": len(payload), "sha256": hashlib.sha256(payload).hexdigest()}


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


class Fixture:
    def __init__(self, directory, *, restored=False):
        self.root = Path(directory).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.git("init", "-q", "--template=")
        self.git("config", "user.name", "CADLearn fixture")
        self.git("config", "user.email", "fixture@example.invalid")
        self.git("config", "commit.gpgsign", "false")
        self.manifest = self.root / CHECKER.DEFAULT_MANIFEST
        self.readme = put(self.root, "README.md", b"CADLearn fixture\n")
        self.ignore = ".local/\n.venv/\n__pycache__/\ncache/\n"
        self.target = None
        if restored:
            self.target = put(self.root, "datasets/legacy-local/originals/large.step", b"restored geometry")
            archive_path = self.root / "datasets/legacy-local/originals/source.zip"
            with zipfile.ZipFile(archive_path, "w") as archive:
                archive.writestr("model.step", b"restored geometry")
            self.archive = {"path": archive_path.relative_to(self.root).as_posix(),
                            "bytes": archive_path.stat().st_size,
                            "sha256": hashlib.sha256(archive_path.read_bytes()).hexdigest()}
            self.collection = put(self.root, "datasets/legacy-local/collection.json",
                                  json.dumps({"files": [self.target]}).encode("utf-8"))
            self.recipe = {"schema_version": 1, "collection": self.collection, "recipes": [
                {"archive": self.archive, "member": "model.step", "target": self.target}], "policy": "Offline fixture"}
            write_json(self.root / CHECKER.RECIPE_PATH, self.recipe)
            self.ignore += self.target["path"] + "\n"
        put(self.root, ".gitignore", self.ignore.encode("utf-8"))

    def git(self, *arguments):
        return subprocess.run(["git", "-C", str(self.root), *arguments], check=True,
                              capture_output=True, timeout=30).stdout

    def refresh(self):
        result = CHECKER.refresh_repository(self.root)
        if not result["passed"]:
            raise AssertionError(result)
        return result

    def data(self):
        return json.loads(self.manifest.read_text())

    def change_manifest(self, mutate):
        data = self.data()
        mutate(data)
        write_json(self.manifest, data)

    def commit(self):
        self.git("add", "--all")
        self.git("commit", "-q", "--no-gpg-sign", "-m", "Fixture snapshot")


@unittest.skipUnless(shutil.which("git"), "Git is required for repository fixtures")
class CheckRepositoryTests(unittest.TestCase):
    def assert_failed(self, root, message=None, **kwargs):
        result = CHECKER.check_repository(root, **kwargs)
        self.assertFalse(result["passed"], result)
        self.assertEqual(result["status"], "failed")
        self.assertTrue(result["errors"])
        if message:
            self.assertIn(message, " ".join(row["message"] for row in result["errors"]))
        return result

    def test_refresh_includes_sources_data_docs_media_and_excludes_ignored_caches(self):
        with tempfile.TemporaryDirectory() as directory:
            fixture = Fixture(directory)
            for name in ("src/cadlearn/example.py", "web/page.template.html", "docs/guide.md",
                         "datasets/original.step", "reports/animation.mp4", ".github/workflows/clone.yml"):
                put(fixture.root, name, name.encode("ascii"))
            for name in (".local/runtime/state.json", ".venv/environment", "__pycache__/module.pyc", "cache/large.bin"):
                put(fixture.root, name, b"not versioned")
            summary = fixture.refresh()
            paths = {row["path"] for row in fixture.data()["files"]}
            self.assertIn("datasets/original.step", paths)
            self.assertIn("reports/animation.mp4", paths)
            self.assertIn("src/cadlearn/example.py", paths)
            self.assertIn(".github/workflows/clone.yml", paths)
            self.assertFalse(any("cache" in name or name.startswith(".local/") for name in paths))
            self.assertNotIn(CHECKER.DEFAULT_MANIFEST, paths)
            self.assertEqual(summary["direct_file_count"], len(paths))
            self.assertTrue(CHECKER.check_repository(fixture.root)["passed"])
            before = fixture.manifest.read_bytes()
            fixture.refresh()
            self.assertEqual(fixture.manifest.read_bytes(), before)

    def test_default_check_is_read_only_and_does_not_need_git_or_network(self):
        with tempfile.TemporaryDirectory() as directory:
            fixture = Fixture(directory)
            fixture.refresh()
            before = {path.relative_to(fixture.root).as_posix(): path.read_bytes()
                      for path in fixture.root.rglob("*") if path.is_file() and ".git" not in path.parts}
            with mock.patch.object(CHECKER, "_git", side_effect=AssertionError("No Git")), \
                 mock.patch("urllib.request.urlopen", side_effect=AssertionError("No network")):
                result = CHECKER.check_repository(fixture.root)
            after = {path.relative_to(fixture.root).as_posix(): path.read_bytes()
                     for path in fixture.root.rglob("*") if path.is_file() and ".git" not in path.parts}
            self.assertTrue(result["passed"], result)
            self.assertEqual(before, after)
            self.assertFalse(result["git_verified"])

    def test_relative_manifest_survives_a_directory_move_without_old_checkout(self):
        with tempfile.TemporaryDirectory() as directory:
            fixture = Fixture(Path(directory) / "source")
            fixture.refresh()
            clone = Path(directory) / "relocated"
            fixture.root.rename(clone)
            self.assertTrue(CHECKER.check_repository(clone)["passed"])

    def test_missing_or_corrupt_direct_file_fails_without_rewriting_manifest(self):
        for mutation in ("missing", "changed", "size"):
            with self.subTest(mutation=mutation), tempfile.TemporaryDirectory() as directory:
                fixture = Fixture(directory)
                fixture.refresh()
                manifest = fixture.manifest.read_bytes()
                path = fixture.root / "README.md"
                if mutation == "missing":
                    path.unlink()
                elif mutation == "changed":
                    path.write_bytes(path.read_bytes().replace(b"C", b"X", 1))
                else:
                    path.write_bytes(b"longer changed contents")
                self.assert_failed(fixture.root)
                self.assertEqual(fixture.manifest.read_bytes(), manifest)

    def test_duplicate_paths_and_json_keys_are_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            fixture = Fixture(directory)
            fixture.refresh()
            fixture.change_manifest(lambda data: data["files"].append(copy.deepcopy(data["files"][0])))
            self.assert_failed(fixture.root, "Duplicate snapshot path")
            fixture.refresh()
            fixture.manifest.write_text(fixture.manifest.read_text().replace('"schema_version": 1',
                                                                            '"schema_version": 1, "schema_version": 1', 1))
            self.assert_failed(fixture.root, "Duplicate JSON key")

    def test_schema_and_record_counts_hashes_and_types_are_strict(self):
        for mutation in ("schema", "generator", "empty", "bytes_bool", "bytes_float", "hash", "nan"):
            with self.subTest(mutation=mutation), tempfile.TemporaryDirectory() as directory:
                fixture = Fixture(directory)
                fixture.refresh()
                data = fixture.data()
                if mutation == "schema":
                    data["schema_version"] = True
                elif mutation == "generator":
                    data["generator"] = "unrecognized"
                elif mutation == "empty":
                    data["files"] = []
                elif mutation == "bytes_bool":
                    data["files"][0]["bytes"] = True
                elif mutation == "bytes_float":
                    data["files"][0]["bytes"] = 1.0
                elif mutation == "hash":
                    data["files"][0]["sha256"] = "F" * 64
                else:
                    data["files"][0]["bytes"] = float("nan")
                write_json(fixture.manifest, data)
                self.assert_failed(fixture.root)

    def test_unsafe_hidden_cache_and_credential_paths_are_rejected(self):
        invalid = ("/etc/passwd", "../outside", "a//b", "a/./b", ".", "a\\b", "C:/outside", "a\0b",
                   ".local/state.json", ".env", "folder/.gitignore", ".github/.secret", "cache/file",
                   "credentials.toml", "key.pem", "venv/python", "build/artifact", "src/__pycache__/one.pyc")
        for name in invalid:
            with self.subTest(name=name), tempfile.TemporaryDirectory() as directory:
                fixture = Fixture(directory)
                fixture.refresh()
                fixture.change_manifest(lambda data: data["files"][0].update(path=name))
                self.assert_failed(fixture.root)

    def test_snapshot_path_and_parent_symlinks_are_not_followed(self):
        for mutation in ("leaf", "parent"):
            with self.subTest(mutation=mutation), tempfile.TemporaryDirectory() as directory:
                fixture = Fixture(directory)
                fixture.refresh()
                if mutation == "leaf":
                    (fixture.root / "alias").symlink_to(fixture.root / "README.md")
                    name = "alias"
                else:
                    (fixture.root / "linked").symlink_to(fixture.root, target_is_directory=True)
                    name = "linked/README.md"
                fixture.change_manifest(lambda data: data["files"][0].update(path=name))
                self.assert_failed(fixture.root, "symlinks")

    def test_direct_files_above_100_mib_are_not_hash_read_or_registered(self):
        with tempfile.TemporaryDirectory() as directory:
            fixture = Fixture(directory)
            path = fixture.root / "oversize.bin"
            with path.open("wb") as stream:
                stream.truncate(CHECKER.MAX_GIT_FILE_BYTES + 1)
            result = CHECKER.refresh_repository(fixture.root)
            self.assertFalse(result["passed"])
            self.assertFalse(fixture.manifest.exists())
            self.assertIn("size limit", result["errors"][0]["message"])
            path.unlink()
            fixture.refresh()
            fixture.change_manifest(lambda data: data["files"][0].update(bytes=CHECKER.MAX_GIT_FILE_BYTES + 1))
            self.assert_failed(fixture.root, "exceeds its limit")

    def test_offline_restored_original_is_recipe_bound_and_not_a_direct_git_file(self):
        with tempfile.TemporaryDirectory() as directory:
            fixture = Fixture(directory, restored=True)
            fixture.refresh()
            data = fixture.data()
            self.assertNotIn(fixture.target["path"], {row["path"] for row in data["files"]})
            self.assertEqual(data["restored_files"][0]["path"], fixture.target["path"])
            result = CHECKER.check_repository(fixture.root)
            self.assertTrue(result["passed"], result)
            self.assertEqual(result["restored_files_verified"], 1)
            self.assertEqual(result["restored_file_count"], 1)
            self.assertEqual(result["total_bytes"], sum(row["bytes"] for row in data["files"] + data["restored_files"]))

    def test_missing_restored_original_prompts_explicit_prepare_without_extracting(self):
        with tempfile.TemporaryDirectory() as directory:
            fixture = Fixture(directory, restored=True)
            (fixture.root / fixture.target["path"]).unlink()
            fixture.refresh()
            manifest = fixture.manifest.read_bytes()
            self.assert_failed(fixture.root, "make site-prepare")
            self.assertFalse((fixture.root / fixture.target["path"]).exists())
            self.assertEqual(fixture.manifest.read_bytes(), manifest)

    def test_corrupt_restored_original_and_recipe_binding_are_not_accepted(self):
        for mutation in ("bytes", "hash", "missing_record", "recipe_hash", "duplicate"):
            with self.subTest(mutation=mutation), tempfile.TemporaryDirectory() as directory:
                fixture = Fixture(directory, restored=True)
                fixture.refresh()
                if mutation == "bytes":
                    (fixture.root / fixture.target["path"]).write_bytes(b"changed")
                else:
                    data = fixture.data()
                    if mutation == "hash":
                        data["restored_files"][0]["sha256"] = "0" * 64
                    elif mutation == "recipe_hash":
                        data["restored_files"][0]["recipe_sha256"] = "0" * 64
                    elif mutation == "duplicate":
                        data["restored_files"].append(copy.deepcopy(data["restored_files"][0]))
                    else:
                        data["restored_files"] = []
                    write_json(fixture.manifest, data)
                self.assert_failed(fixture.root)

    def test_recipe_must_bind_collection_and_archive_before_refresh(self):
        for key in ("archive", "collection"):
            with self.subTest(key=key), tempfile.TemporaryDirectory() as directory:
                fixture = Fixture(directory, restored=True)
                if key == "archive":
                    fixture.recipe["recipes"][0]["archive"]["sha256"] = "0" * 64
                else:
                    fixture.recipe["collection"]["sha256"] = "0" * 64
                write_json(fixture.root / CHECKER.RECIPE_PATH, fixture.recipe)
                result = CHECKER.refresh_repository(fixture.root)
                self.assertFalse(result["passed"])
                self.assertIn("not bound", result["errors"][0]["message"])
                self.assertFalse(fixture.manifest.exists())

    def test_require_git_accepts_only_a_clean_complete_committed_raw_snapshot(self):
        with tempfile.TemporaryDirectory() as directory:
            fixture = Fixture(directory, restored=True)
            fixture.refresh()
            self.assert_failed(fixture.root, require_git=True)
            fixture.commit()
            result = CHECKER.check_repository(fixture.root, require_git=True)
            self.assertTrue(result["passed"], result)
            self.assertTrue(result["git_verified"])
            self.assertEqual(result["tracked_file_count"], result["direct_file_count"] + 1)

    def test_require_git_rejects_worktree_index_manifest_and_head_coverage_changes(self):
        for mutation in ("worktree", "index", "manifest", "untracked_snapshot_file", "extra_head_file"):
            with self.subTest(mutation=mutation), tempfile.TemporaryDirectory() as directory:
                fixture = Fixture(directory)
                fixture.refresh()
                fixture.commit()
                if mutation == "worktree":
                    (fixture.root / "README.md").write_bytes(b"changed worktree")
                elif mutation == "index":
                    (fixture.root / "README.md").write_bytes(b"staged change")
                    fixture.git("add", "README.md")
                elif mutation == "manifest":
                    fixture.manifest.write_text(fixture.manifest.read_text() + "\n")
                elif mutation == "untracked_snapshot_file":
                    put(fixture.root, "new.py", b"new uncommitted source")
                    fixture.refresh()
                else:
                    put(fixture.root, "extra.py", b"source omitted by old snapshot")
                    fixture.commit()
                self.assert_failed(fixture.root, require_git=True)

    def test_head_must_store_real_bytes_not_an_external_filtered_blob(self):
        with tempfile.TemporaryDirectory() as directory:
            fixture = Fixture(directory)
            fixture.refresh()
            fixture.commit()
            head, object_format = CHECKER.git_head(fixture.root)
            head["README.md"] = "0" * 40
            with mock.patch.object(CHECKER, "git_head", return_value=(head, object_format)):
                self.assert_failed(fixture.root, "Git filters/LFS", require_git=True)

    def test_manifest_change_during_verification_is_not_silently_accepted(self):
        with tempfile.TemporaryDirectory() as directory:
            fixture = Fixture(directory)
            fixture.refresh()
            original_hash = CHECKER.hash_file
            changed = False

            def hash_then_change(root, name, *args, **kwargs):
                nonlocal changed
                result = original_hash(root, name, *args, **kwargs)
                if name == "README.md" and not changed:
                    changed = True
                    fixture.manifest.write_bytes(fixture.manifest.read_bytes() + b"\n")
                return result

            with mock.patch.object(CHECKER, "hash_file", side_effect=hash_then_change):
                self.assert_failed(fixture.root, "manifest changed during verification")

    def test_recipe_bytes_parsed_must_match_the_verified_recipe_file(self):
        with tempfile.TemporaryDirectory() as directory:
            fixture = Fixture(directory, restored=True)
            fixture.refresh()
            original_hash = CHECKER.hash_file

            def hash_then_change(root, name, *args, **kwargs):
                result = original_hash(root, name, *args, **kwargs)
                if name == CHECKER.RECIPE_PATH:
                    path = root / name
                    path.write_bytes(path.read_bytes() + b"\n")
                return result

            with mock.patch.object(CHECKER, "hash_file", side_effect=hash_then_change):
                self.assert_failed(fixture.root, "recipe changed before parsing")

    def test_manifest_cli_paths_and_refresh_destinations_stay_inside_repository(self):
        with tempfile.TemporaryDirectory() as directory:
            fixture = Fixture(directory)
            fixture.refresh()
            outside = fixture.root.parent / (fixture.root.name + "-outside.json")
            for manifest in (outside, "../escape.json", ".local/snapshot.json"):
                result = CHECKER.refresh_repository(fixture.root, manifest=manifest)
                self.assertFalse(result["passed"])
            self.assertFalse(outside.exists())
            alias = fixture.root / "alias.json"
            alias.symlink_to(fixture.manifest)
            before = fixture.manifest.read_bytes()
            self.assertFalse(CHECKER.refresh_repository(fixture.root, manifest="alias.json")["passed"])
            self.assertEqual(fixture.manifest.read_bytes(), before)

    def test_cli_returns_machine_readable_success_and_failure_without_cad(self):
        with tempfile.TemporaryDirectory() as directory:
            fixture = Fixture(directory)
            with redirect_stdout(io.StringIO()) as output:
                status = CHECKER.main(["--root", str(fixture.root), "--refresh"])
            self.assertEqual(status, 0)
            self.assertTrue(json.loads(output.getvalue())["passed"])
            (fixture.root / "README.md").unlink()
            with redirect_stdout(io.StringIO()) as output:
                status = CHECKER.main(["--root", str(fixture.root)])
            self.assertEqual(status, 1)
            self.assertFalse(json.loads(output.getvalue())["passed"])

    def test_git_subprocess_drops_all_inherited_git_overrides_and_preserves_path(self):
        pollution = {"GIT_DIR": "/outside/repository", "GIT_WORK_TREE": "/outside/worktree",
                     "GIT_INDEX_FILE": "/outside/index", "GIT_OBJECT_DIRECTORY": "/outside/objects",
                     "GIT_ALTERNATE_OBJECT_DIRECTORIES": "/outside/alternates", "GIT_CONFIG_COUNT": "1",
                     "GIT_CONFIG_KEY_0": "core.worktree", "GIT_CONFIG_VALUE_0": "/outside/configured-tree",
                     "GIT_CONFIG_GLOBAL": "/outside/gitconfig", "GIT_TERMINAL_PROMPT": "1"}
        completed = SimpleNamespace(returncode=0, stdout=b"", stderr=b"")
        original_path = os.environ.get("PATH")
        with mock.patch.dict(CHECKER.os.environ, pollution), \
             mock.patch.object(CHECKER.subprocess, "run", return_value=completed) as run:
            CHECKER._git(Path("/fixture"), "ls-files", "-z")
        environment = run.call_args.kwargs["env"]
        self.assertEqual(environment.get("PATH"), original_path)
        self.assertEqual({key: value for key, value in environment.items() if key.startswith("GIT_")},
                         {"GIT_TERMINAL_PROMPT": "0"})

    def test_polluted_git_environment_cannot_rebind_a_clean_snapshot_check(self):
        with tempfile.TemporaryDirectory() as directory:
            fixture = Fixture(directory)
            fixture.refresh()
            fixture.commit()
            with mock.patch.dict(CHECKER.os.environ, {"GIT_DIR": "/unavailable/repository",
                    "GIT_INDEX_FILE": "/unavailable/index", "GIT_WORK_TREE": "/unavailable/worktree",
                    "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "core.worktree",
                    "GIT_CONFIG_VALUE_0": "/unavailable/another-worktree"}):
                result = CHECKER.check_repository(fixture.root, require_git=True)
            self.assertTrue(result["passed"], result)
            self.assertTrue(result["git_verified"])


if __name__ == "__main__":
    unittest.main()
