#!/usr/bin/env python3
"""Restore a hash-bound large STEP from its checked-in ZIP, entirely offline.

Only the recorded member is read. Existing originals are never replaced, and
publication uses a no-overwrite link from a verified same-directory temporary.
"""

from __future__ import annotations

import argparse
from contextlib import contextmanager
import hashlib
import json
import math
import os
from pathlib import Path, PurePosixPath
import re
import stat
import sys
import uuid
import zipfile


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_RECIPE = "datasets/legacy-local/rehydration.json"
MAX_RECIPE_BYTES = 256 * 1024
MAX_COLLECTION_BYTES = 16 * 1024**2
MAX_ARCHIVE_BYTES = 128 * 1024**2
MAX_MEMBER_BYTES = 256 * 1024**2
MAX_TOTAL_BYTES = 512 * 1024**2
MAX_ZIP_ENTRIES = 4096
MAX_EXPANSION_RATIO = 200
CHUNK_BYTES = 1024**2
SHA256 = re.compile(r"[0-9a-f]{64}\Z")


class PreparationError(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise PreparationError(message)


def relative_name(value):
    require(isinstance(value, str) and value and len(value) <= 4096,
            "A nonempty repository-relative path is required")
    require(not any(ord(char) < 32 for char in value) and "\\" not in value,
            "Control characters and Windows separators are not allowed")
    path = PurePosixPath(value)
    require(not path.is_absolute() and path.parts and path.as_posix() == value
            and all(part not in {".", ".."} and ":" not in part for part in path.parts),
            "Unsafe or noncanonical repository-relative path: " + repr(value))
    return path.parts


def _platform_check():
    require(all(function in os.supports_dir_fd for function in
                (os.open, os.link, os.unlink, os.stat))
            and hasattr(os, "O_NOFOLLOW") and hasattr(os, "O_DIRECTORY")
            and os.link in os.supports_follow_symlinks,
            "Safe offline preparation requires POSIX directory APIs; use macOS, Linux, WSL or Docker")


@contextmanager
def _parent(root, name):
    parts = relative_name(name)
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    descriptor = os.open(root, flags)
    try:
        for part in parts[:-1]:
            child = os.open(part, flags, dir_fd=descriptor)
            os.close(descriptor)
            descriptor = child
        yield descriptor, parts[-1]
    finally:
        os.close(descriptor)


@contextmanager
def _regular(parent, name):
    flags = os.O_RDONLY | os.O_NOFOLLOW | getattr(os, "O_NONBLOCK", 0)
    descriptor = os.open(name, flags, dir_fd=parent)
    try:
        require(stat.S_ISREG(os.fstat(descriptor).st_mode), "Input is not a regular file: " + name)
        with os.fdopen(descriptor, "rb", closefd=False) as stream:
            yield stream
    finally:
        os.close(descriptor)


def _identity(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _verify(stream, record):
    before = os.fstat(stream.fileno())
    require(stat.S_ISREG(before.st_mode) and before.st_size == record["bytes"],
            "Recorded size mismatch: " + record["path"])
    stream.seek(0)
    digest, total = hashlib.sha256(), 0
    for block in iter(lambda: stream.read(CHUNK_BYTES), b""):
        total += len(block)
        require(total <= record["bytes"], "File grew beyond its recorded size: " + record["path"])
        digest.update(block)
    require(total == record["bytes"] and digest.hexdigest() == record["sha256"],
            "Recorded SHA-256 mismatch: " + record["path"])
    require(_identity(before) == _identity(os.fstat(stream.fileno())),
            "File changed during verification: " + record["path"])
    stream.seek(0)


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, "Duplicate JSON key: " + key)
        result[key] = value
    return result


def _constant(value):
    raise PreparationError("Nonfinite JSON value: " + value)


def _float(value):
    result = float(value)
    require(math.isfinite(result), "Nonfinite JSON number")
    return result


def _json(root, name, limit, record=None):
    with _parent(root, name) as (parent, leaf), _regular(parent, leaf) as stream:
        require(os.fstat(stream.fileno()).st_size <= limit, "Metadata exceeds its size limit: " + name)
        if record is not None:
            _verify(stream, record)
        raw = stream.read(limit + 1)
        require(len(raw) <= limit, "Metadata exceeds its size limit: " + name)
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object,
                           parse_constant=_constant, parse_float=_float)
    require(isinstance(value, dict), "Metadata must be a JSON object: " + name)
    return value


def _record(value, limit, suffixes):
    require(isinstance(value, dict) and set(value) == {"path", "bytes", "sha256"},
            "File records must contain exactly path, bytes and sha256")
    relative_name(value["path"])
    require(PurePosixPath(value["path"]).suffix.lower() in suffixes, "Unsupported data file suffix")
    require(type(value["bytes"]) is int and 0 < value["bytes"] <= limit,
            "Recorded file size is outside the offline budget")
    require(isinstance(value["sha256"], str) and SHA256.fullmatch(value["sha256"]),
            "A lowercase SHA-256 is required")
    return value


def _recipes(root, recipe_path):
    document = _json(root, recipe_path, MAX_RECIPE_BYTES)
    require(type(document.get("schema_version")) is int and document["schema_version"] == 1,
            "Unsupported rehydration schema")
    collection_record = _record(document.get("collection"), MAX_COLLECTION_BYTES, {".json"})
    collection = _json(root, collection_record["path"], MAX_COLLECTION_BYTES, collection_record)
    require(type(collection.get("schema_version")) is int and collection["schema_version"] == 1
            and collection.get("generator") == "cadlearn.atlas_inventory",
            "Collection is not the recorded offline atlas inventory")
    rows = collection.get("files")
    require(isinstance(rows, list) and len(rows) <= 4096, "Invalid collection file list")
    recipes = document.get("recipes")
    require(isinstance(recipes, list) and 1 <= len(recipes) <= 8, "Invalid offline recipe count")
    targets, total = set(), 0
    for recipe in recipes:
        require(isinstance(recipe, dict), "An offline recipe must be an object")
        archive = _record(recipe.get("archive"), MAX_ARCHIVE_BYTES, {".zip"})
        target = _record(recipe.get("target"), MAX_MEMBER_BYTES, {".step", ".stp"})
        relative_name(recipe.get("member"))
        require(target["path"] not in targets and target["path"] != archive["path"],
                "Duplicate or conflicting restoration target")
        targets.add(target["path"])
        total += target["bytes"]
        require(total <= MAX_TOTAL_BYTES, "Offline restoration exceeds its total byte budget")
        matches = {}
        for kind, record in (("archive", archive), ("target", target)):
            found = [row for row in rows if isinstance(row, dict) and row.get("local_path") == record["path"]]
            require(len(found) == 1 and all(found[0].get(key) == record[key] for key in ("bytes", "sha256")),
                    "Recipe differs from its collection " + kind + " record")
            matches[kind] = found[0]
        provenance = matches["target"].get("provenance", [])
        require(isinstance(provenance, list) and any(
            isinstance(row, dict) and row.get("parent_archive_sha256") == archive["sha256"]
            and row.get("archive_member") == recipe["member"] for row in provenance),
            "Target is not bound to this source archive and member in the collection")
    return recipes


def _member(archive, recipe):
    entries = archive.infolist()
    require(len(entries) <= MAX_ZIP_ENTRIES, "ZIP has too many entries")
    names, selected = set(), None
    for info in entries:
        relative_name(info.filename[:-1] if info.is_dir() else info.filename)
        require(info.filename not in names, "Duplicate ZIP member: " + info.filename)
        names.add(info.filename)
        kind = stat.S_IFMT(info.external_attr >> 16)
        require(kind in {0, stat.S_IFREG, stat.S_IFDIR}, "ZIP contains a symlink or special file")
        if info.filename == recipe["member"]:
            selected = info
    require(selected is not None and not selected.is_dir(), "Recorded STEP member is missing or a directory")
    require(stat.S_IFMT(selected.external_attr >> 16) in {0, stat.S_IFREG}, "Recorded member is not a regular file")
    require(not selected.flag_bits & 1 and selected.compress_type in {zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED},
            "Encrypted or unsupported ZIP compression")
    require(selected.file_size == recipe["target"]["bytes"], "ZIP member size differs from the recorded STEP")
    require(0 < selected.compress_size <= recipe["archive"]["bytes"]
            and selected.file_size <= selected.compress_size * MAX_EXPANSION_RATIO,
            "ZIP member exceeds the bounded expansion ratio")
    return selected


def _existing(parent, name, record):
    try:
        info = os.stat(name, dir_fd=parent, follow_symlinks=False)
    except FileNotFoundError:
        return False
    require(stat.S_ISREG(info.st_mode), "Refusing a nonregular existing target: " + record["path"])
    with _regular(parent, name) as stream:
        _verify(stream, record)
    return True


def _prepare_one(root, recipe, check):
    record = recipe["target"]
    with _parent(root, recipe["archive"]["path"]) as (archive_parent, archive_name), \
            _regular(archive_parent, archive_name) as source, \
            _parent(root, record["path"]) as (target_parent, target_name):
        _verify(source, recipe["archive"])
        if _existing(target_parent, target_name, record):
            return {**record, "status": "verified"}
        require(not check, "Recorded STEP is missing; run preparation without --check: " + record["path"])
        temporary = ".cadlearn-prepare-" + uuid.uuid4().hex + ".tmp"
        created = False
        try:
            with zipfile.ZipFile(source) as archive:
                selected = _member(archive, recipe)
                descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                                     0o600, dir_fd=target_parent)
                created = True
                with os.fdopen(descriptor, "wb") as output, archive.open(selected, "r") as member:
                    digest, total = hashlib.sha256(), 0
                    for block in iter(lambda: member.read(CHUNK_BYTES), b""):
                        total += len(block)
                        require(total <= record["bytes"], "ZIP stream exceeds the recorded member budget")
                        digest.update(block)
                        output.write(block)
                    require(total == record["bytes"] and digest.hexdigest() == record["sha256"],
                            "Restored STEP size or SHA-256 mismatch")
                    output.flush()
                    os.fsync(output.fileno())
            _verify(source, recipe["archive"])
            with _regular(target_parent, temporary) as restored_stream:
                _verify(restored_stream, record)
            with _parent(root, record["path"]) as (current_parent, _name):
                current = os.fstat(current_parent)
                opened = os.fstat(target_parent)
                require((current.st_dev, current.st_ino) == (opened.st_dev, opened.st_ino),
                        "Target parent changed during restoration")
            try:
                os.link(temporary, target_name, src_dir_fd=target_parent,
                        dst_dir_fd=target_parent, follow_symlinks=False)
                restored = True
            except FileExistsError:
                require(_existing(target_parent, target_name, record), "Concurrent target disappeared")
                restored = False
            return {**record, "status": "restored" if restored else "verified"}
        finally:
            if created:
                try:
                    os.unlink(temporary, dir_fd=target_parent)
                except FileNotFoundError:
                    pass


def prepare(root=ROOT, check=False, recipe_path=DEFAULT_RECIPE):
    result = {"status": "ok", "mode": "check" if check else "prepare", "restored": 0,
              "verified": 0, "files": [], "errors": []}
    try:
        _platform_check()
        root = Path(root).absolute()
        require(not root.is_symlink(), "Repository root must not be a symlink")
        root = root.resolve(strict=True)
        require(root.is_dir(), "Repository root must be a directory")
        for recipe in _recipes(root, recipe_path):
            record = _prepare_one(root, recipe, check)
            result["files"].append(record)
            result[record["status"]] += 1
    except (OSError, ValueError, RuntimeError, EOFError, zipfile.BadZipFile) as error:
        result["status"] = "failed"
        result["errors"].append(type(error).__name__ + ": " + str(error))
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--recipe", default=DEFAULT_RECIPE, help="Repository-relative recipe path")
    parser.add_argument("--check", action="store_true", help="Verify the expanded STEP without writing")
    args = parser.parse_args(argv)
    result = prepare(args.root, args.check, args.recipe)
    print(json.dumps(result, ensure_ascii=True, allow_nan=False, indent=2))
    return 0 if result["status"] == "ok" else 1


if __name__ == "__main__":
    sys.exit(main())
