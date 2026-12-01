#!/usr/bin/env python3
"""Verify the complete repository snapshot without network or CAD dependencies.

Refresh is explicit. Large restored originals are bound to a versioned offline
recipe; the checker never extracts data, updates records, or installs packages.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
from pathlib import Path, PurePosixPath
import re
import stat
import subprocess
import tempfile


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_MANIFEST = "datasets/site-snapshot.json"
RECIPE_PATH = "datasets/legacy-local/rehydration.json"
GENERATOR = "cadlearn.check_repository"
MAX_GIT_FILE_BYTES = 100 * 1024**2
MAX_RESTORED_FILE_BYTES = 256 * 1024**2
MAX_JSON_BYTES = 32 * 1024**2
MAX_FILES = 100_000
MAX_RESTORED_FILES = 1024
MAX_TOTAL_BYTES = 50 * 1024**3
MAX_ERRORS = 64
CHUNK_BYTES = 1024**2
SHA256 = re.compile(r"[0-9a-f]{64}\Z")
FORBIDDEN_COMPONENTS = {
    "cache", "__pycache__", "working", "venv", "node_modules", "build", "dist",
    "credentials", "credential", "secrets", "secret", "credentials.json", "secrets.json",
    "id_rsa", "id_dsa", "id_ecdsa", "id_ed25519",
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def relative_name(value):
    require(isinstance(value, str) and 0 < len(value) <= 4096,
            "A bounded repository-relative path is required")
    require("\\" not in value and not any(ord(char) < 32 or ord(char) == 127 for char in value),
            "Recorded path contains unsafe characters")
    path = PurePosixPath(value)
    parts = value.split("/")
    require(not path.is_absolute() and all(part and part not in {".", ".."} and ":" not in part for part in parts),
            "Unsafe or noncanonical repository-relative path: " + repr(value))
    for index, part in enumerate(parts):
        allowed_hidden = index == 0 and (
            part == ".github" or (len(parts) == 1 and part in {".gitignore", ".gitattributes"}))
        require(not part.startswith(".") or allowed_hidden,
                "Hidden repository paths are not snapshot inputs: " + value)
        require(part.casefold() not in FORBIDDEN_COMPONENTS,
                "Caches, environments and credentials are not snapshot inputs: " + value)
        require(PurePosixPath(part).stem.casefold() not in {"credentials", "credential", "secrets", "secret"},
                "Credentials are not snapshot inputs: " + value)
    require(path.suffix.casefold() not in {".key", ".pem", ".p12", ".pfx", ".jks", ".pyc", ".part"},
            "Private keys and temporary files are not snapshot inputs: " + value)
    return tuple(parts)


def existing_file(root, name, *, missing_ok=False):
    parts = relative_name(name)
    current = root
    for index, part in enumerate(parts):
        current = current / part
        try:
            info = current.lstat()
        except FileNotFoundError:
            if missing_ok:
                return None
            raise FileNotFoundError("Missing snapshot file: " + name) from None
        require(not stat.S_ISLNK(info.st_mode), "Snapshot paths cannot follow symlinks: " + name)
        require(stat.S_ISDIR(info.st_mode) if index < len(parts) - 1 else stat.S_ISREG(info.st_mode),
                "Snapshot paths require directory ancestors and a regular file: " + name)
    return current


def _identity(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def hash_file(root, name, maximum, *, object_format=None, expected_bytes=None):
    path = existing_file(root, name)
    before = path.lstat()
    require(before.st_size <= maximum, "Snapshot file exceeds its size limit: " + name)
    require(expected_bytes is None or before.st_size == expected_bytes,
            "Snapshot size mismatch: " + name)
    digest = hashlib.sha256()
    git_digest = hashlib.new(object_format) if object_format else None
    if git_digest is not None:
        git_digest.update(f"blob {before.st_size}\0".encode("ascii"))
    total = 0
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    descriptor = os.open(path, flags)
    with os.fdopen(descriptor, "rb") as stream:
        require(stat.S_ISREG(os.fstat(stream.fileno()).st_mode)
                and _identity(os.fstat(stream.fileno())) == _identity(before),
                "Snapshot file changed before reading: " + name)
        for chunk in iter(lambda: stream.read(CHUNK_BYTES), b""):
            total += len(chunk)
            require(total <= maximum and total <= before.st_size, "Snapshot file grew while hashing: " + name)
            digest.update(chunk)
            if git_digest is not None:
                git_digest.update(chunk)
        require(_identity(os.fstat(stream.fileno())) == _identity(before),
                "Snapshot file changed while hashing: " + name)
    require(total == before.st_size and _identity(existing_file(root, name).lstat()) == _identity(before),
            "Snapshot file changed during verification: " + name)
    return {"path": name, "bytes": total, "sha256": digest.hexdigest()}, git_digest.hexdigest() if git_digest else None


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, "Duplicate JSON key: " + key)
        result[key] = value
    return result


def _constant(value):
    raise ValueError("Nonfinite JSON value: " + value)


def _float(value):
    result = float(value)
    require(math.isfinite(result), "Nonfinite JSON number")
    return result


def read_json(root, name, *, with_digest=False):
    path = existing_file(root, name)
    before = path.lstat()
    require(0 < before.st_size <= MAX_JSON_BYTES, "Snapshot metadata exceeds its byte limit: " + name)
    with path.open("rb") as stream:
        require(_identity(os.fstat(stream.fileno())) == _identity(before), "Metadata changed before reading: " + name)
        raw = stream.read(MAX_JSON_BYTES + 1)
    require(len(raw) == before.st_size and _identity(existing_file(root, name).lstat()) == _identity(before),
            "Snapshot metadata changed during reading: " + name)
    value = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object,
                       parse_constant=_constant, parse_float=_float)
    return (value, hashlib.sha256(raw).hexdigest()) if with_digest else value


def file_record(value, maximum, *, restored=False):
    fields = {"path", "bytes", "sha256"}
    if restored:
        fields |= {"recipe_path", "recipe_sha256"}
    require(isinstance(value, dict) and set(value) == fields, "Unsupported snapshot file record")
    relative_name(value["path"])
    require(type(value["bytes"]) is int and 0 <= value["bytes"] <= maximum,
            "Recorded file size is invalid or exceeds its limit: " + value["path"])
    require(isinstance(value["sha256"], str) and SHA256.fullmatch(value["sha256"]),
            "Recorded SHA256 must be lowercase hexadecimal: " + value["path"])
    if restored:
        require(value["recipe_path"] == RECIPE_PATH, "Unsupported offline restoration recipe")
        require(isinstance(value["recipe_sha256"], str) and SHA256.fullmatch(value["recipe_sha256"]),
                "Invalid offline recipe SHA256")
    return value


def recorded_files(value, maximum, limit, *, restored=False):
    require(isinstance(value, list) and len(value) <= limit, "Snapshot file list exceeds its record limit")
    result = {}
    for item in value:
        record = file_record(item, maximum, restored=restored)
        require(record["path"] not in result, "Duplicate snapshot path: " + record["path"])
        result[record["path"]] = record
    return result


def _git(root, *arguments):
    environment = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    environment["GIT_TERMINAL_PROMPT"] = "0"
    result = subprocess.run(["git", "-C", str(root), *arguments], capture_output=True,
                            timeout=30, check=False, env=environment)
    require(result.returncode == 0, "Git check failed: " + result.stderr.decode("utf-8", errors="replace")[:1000])
    require(len(result.stdout) <= MAX_JSON_BYTES, "Git file listing exceeds its byte limit")
    return result.stdout


def git_root(root):
    top = _git(root, "rev-parse", "--show-toplevel").decode("utf-8").strip()
    require(Path(top).resolve() == root, "CADLearn root must be the Git repository root, not a parent checkout")


def git_candidates(root):
    git_root(root)
    raw = _git(root, "ls-files", "-z", "--cached", "--others", "--exclude-standard")
    names = [name.decode("utf-8") for name in raw.split(b"\0") if name]
    require(len(names) <= MAX_FILES, "Repository exceeds the snapshot file count limit")
    require(len(names) == len(set(names)), "Git index has repeated or unresolved file paths")
    return sorted(names)


def git_head(root):
    git_root(root)
    object_format = _git(root, "rev-parse", "--show-object-format").decode("ascii").strip()
    require(object_format in {"sha1", "sha256"}, "Unsupported Git object format")
    require(not _git(root, "status", "--porcelain=v1", "-z", "--untracked-files=no"),
            "Tracked Git worktree/index is dirty; commit the intended snapshot before --require-git")
    result = {}
    for row in _git(root, "ls-tree", "-r", "-z", "HEAD").split(b"\0"):
        if not row:
            continue
        header, name = row.split(b"\t", 1)
        mode, kind, object_id = header.decode("ascii").split(" ")
        name = name.decode("utf-8")
        relative_name(name)
        require(mode in {"100644", "100755"} and kind == "blob", "HEAD must store ordinary files, not links/submodules")
        require(name not in result, "HEAD repeats a snapshot path")
        result[name] = object_id
    require(len(result) <= MAX_FILES + 1, "HEAD exceeds the snapshot file count limit")
    return result, object_format


def recipe_targets(root, direct):
    if existing_file(root, RECIPE_PATH, missing_ok=True) is None:
        return []
    require(RECIPE_PATH in direct, "Offline rehydration recipe is missing from the direct snapshot files")
    recipe, recipe_digest = read_json(root, RECIPE_PATH, with_digest=True)
    require(recipe_digest == direct[RECIPE_PATH]["sha256"], "Offline recipe changed before parsing")
    require(isinstance(recipe, dict) and type(recipe.get("schema_version")) is int and recipe["schema_version"] == 1,
            "Unsupported offline recipe schema")
    recipes = recipe.get("recipes")
    require(isinstance(recipes, list) and len(recipes) <= MAX_RESTORED_FILES, "Invalid offline recipe list")
    dependencies = [file_record(recipe.get("collection"), MAX_GIT_FILE_BYTES)]
    restored = []
    for item in recipes:
        require(isinstance(item, dict), "Offline recipe must be an object")
        dependencies.append(file_record(item.get("archive"), MAX_GIT_FILE_BYTES))
        relative_name(item.get("member"))
        target = file_record(item.get("target"), MAX_RESTORED_FILE_BYTES)
        require(target["path"] not in direct, "Restored originals cannot also be direct Git files")
        restored.append({**target, "recipe_path": RECIPE_PATH, "recipe_sha256": direct[RECIPE_PATH]["sha256"]})
    for dependency in dependencies:
        require(direct.get(dependency["path"]) == dependency,
                "Recipe collection/archive is not bound to the direct snapshot: " + dependency["path"])
    recorded_files(restored, MAX_RESTORED_FILE_BYTES, MAX_RESTORED_FILES, restored=True)
    return sorted(restored, key=lambda row: row["path"])


def manifest_name(root, value):
    value = str(value if value is not None else DEFAULT_MANIFEST)
    path = Path(value)
    if path.is_absolute():
        require(path.is_relative_to(root), "Manifest must remain inside the repository")
        value = path.relative_to(root).as_posix()
    relative_name(value)
    return value


def _destination(root, name):
    parts = relative_name(name)
    current = root
    for part in parts[:-1]:
        current = current / part
        if current.exists() or current.is_symlink():
            require(not current.is_symlink() and current.is_dir(), "Manifest parent must be a real directory")
        else:
            current.mkdir()
    destination = current / parts[-1]
    if destination.exists() or destination.is_symlink():
        require(not destination.is_symlink() and destination.is_file(), "Manifest must be a regular non-symlink file")
    return destination


def _summary(root, name):
    return {"status": "failed", "passed": False, "errors": [], "root": str(root), "manifest": name,
            "direct_file_count": 0, "tracked_file_count": 0, "restored_file_count": 0,
            "files_verified": 0, "restored_files_verified": 0, "total_bytes": 0, "git_verified": False}


def refresh_repository(root=ROOT, *, manifest=None):
    root = Path(root).resolve()
    summary = _summary(root, str(manifest or DEFAULT_MANIFEST))
    temporary = None
    try:
        require(root.is_dir(), "Repository root does not exist")
        name = manifest_name(root, manifest)
        summary["manifest"] = name
        files = []
        for candidate in git_candidates(root):
            if candidate == name:
                continue
            record, _ = hash_file(root, candidate, MAX_GIT_FILE_BYTES)
            files.append(record)
        direct = recorded_files(files, MAX_GIT_FILE_BYTES, MAX_FILES)
        require(direct, "Snapshot must contain at least one direct file")
        restored = recipe_targets(root, direct)
        total = sum(row["bytes"] for row in files + restored)
        require(total <= MAX_TOTAL_BYTES, "Snapshot exceeds its total byte limit")
        data = {"schema_version": 1, "generator": GENERATOR, "files": files, "restored_files": restored}
        encoded = (json.dumps(data, ensure_ascii=True, allow_nan=False, indent=2) + "\n").encode("utf-8")
        require(len(encoded) <= MAX_JSON_BYTES, "Snapshot manifest exceeds its metadata byte limit")
        destination = _destination(root, name)
        with tempfile.NamedTemporaryFile(prefix=".snapshot-", suffix=".part", dir=destination.parent, delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(encoded)
            stream.flush()
        _destination(root, name)
        temporary.replace(destination)
        temporary = None
        summary.update(status="ok", passed=True, action="refresh", direct_file_count=len(files),
                       restored_file_count=len(restored), total_bytes=total, files_verified=len(files),
                       manifest_sha256=hashlib.sha256(encoded).hexdigest())
    except Exception as error:
        summary["errors"].append({"type": type(error).__name__, "message": str(error)[:1000]})
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return summary


def check_repository(root=ROOT, *, manifest=None, require_git=False):
    root = Path(root).resolve()
    summary = _summary(root, str(manifest or DEFAULT_MANIFEST))
    try:
        require(root.is_dir(), "Repository root does not exist")
        name = manifest_name(root, manifest)
        summary["manifest"] = name
        data, manifest_digest = read_json(root, name, with_digest=True)
        require(isinstance(data, dict) and set(data) == {"schema_version", "generator", "files", "restored_files"},
                "Unsupported snapshot manifest schema")
        require(type(data["schema_version"]) is int and data["schema_version"] == 1 and data["generator"] == GENERATOR,
                "Unsupported snapshot manifest version/generator")
        direct = recorded_files(data["files"], MAX_GIT_FILE_BYTES, MAX_FILES)
        require(direct, "Snapshot must contain at least one direct file")
        restored = recorded_files(data["restored_files"], MAX_RESTORED_FILE_BYTES, MAX_RESTORED_FILES, restored=True)
        require(name not in direct and not set(direct).intersection(restored), "Snapshot includes itself or repeats restored files")
        total = sum(row["bytes"] for row in (*direct.values(), *restored.values()))
        require(total <= MAX_TOTAL_BYTES, "Snapshot exceeds its total byte limit")
        summary.update(direct_file_count=len(direct), restored_file_count=len(restored), total_bytes=total)
        head, object_format = git_head(root) if require_git else ({}, None)
        if require_git:
            require(set(head) == set(direct) | {name}, "HEAD files differ from the complete snapshot (including its manifest)")
            summary["tracked_file_count"] = len(head)
        for path, record in direct.items():
            try:
                actual, git_id = hash_file(root, path, MAX_GIT_FILE_BYTES, object_format=object_format,
                                           expected_bytes=record["bytes"])
                require(actual == record, "Snapshot SHA256/size mismatch: " + path)
                if require_git:
                    require(git_id == head[path], "HEAD does not store the recorded raw bytes; Git filters/LFS are not supported: " + path)
                summary["files_verified"] += 1
            except Exception as error:
                summary["errors"].append({"type": type(error).__name__, "path": path, "message": str(error)[:1000]})
                if len(summary["errors"]) >= MAX_ERRORS:
                    break
        require(not summary["errors"], "Direct snapshot verification failed")
        expected_restored = recipe_targets(root, direct)
        require(sorted(restored.values(), key=lambda row: row["path"]) == expected_restored,
                "Restored snapshot files are not bound to the current offline recipe")
        for path, record in restored.items():
            try:
                actual, _ = hash_file(root, path, MAX_RESTORED_FILE_BYTES, expected_bytes=record["bytes"])
                require(actual == {key: record[key] for key in ("path", "bytes", "sha256")},
                        "Restored snapshot SHA256/size mismatch: " + path)
                summary["restored_files_verified"] += 1
            except Exception as error:
                message = ("Missing restored original: " + path + "; run make site-prepare or python3 tools/prepare_site.py"
                           if isinstance(error, FileNotFoundError) else str(error))
                summary["errors"].append({"type": type(error).__name__, "path": path, "message": message[:1000]})
                if len(summary["errors"]) >= MAX_ERRORS:
                    break
        require(not summary["errors"], "Restored snapshot verification failed; run make site-prepare for missing originals")
        actual_manifest, manifest_git_id = hash_file(root, name, MAX_JSON_BYTES, object_format=object_format)
        require(actual_manifest["sha256"] == manifest_digest, "Snapshot manifest changed during verification")
        summary["manifest_sha256"] = manifest_digest
        if require_git:
            require(manifest_git_id == head[name], "HEAD does not store the raw snapshot manifest")
            require(not _git(root, "status", "--porcelain=v1", "-z", "--untracked-files=no"),
                    "Tracked Git worktree/index changed during verification")
        summary.update(status="ok", passed=True, git_verified=require_git)
    except Exception as error:
        if not summary["errors"]:
            summary["errors"].append({"type": type(error).__name__, "message": str(error)[:1000]})
    return summary


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--manifest", type=Path, help="Repository-relative manifest; defaults to datasets/site-snapshot.json")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--refresh", action="store_true", help="Explicitly regenerate records from Git candidates")
    action.add_argument("--require-git", action="store_true", help="Require clean HEAD to store every direct file's raw bytes")
    args = parser.parse_args(argv)
    result = (refresh_repository(args.root, manifest=args.manifest) if args.refresh else
              check_repository(args.root, manifest=args.manifest, require_git=args.require_git))
    print(json.dumps(result, ensure_ascii=True, allow_nan=False, indent=2))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
