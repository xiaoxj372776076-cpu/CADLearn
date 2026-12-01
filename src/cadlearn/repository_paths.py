"""Resolve snapshot provenance paths without reading the historical checkout."""

from __future__ import annotations

import json
import os
from pathlib import Path, PurePosixPath
import stat


ORIGINS_PATH = ("datasets", "snapshot-origins.json")
MAX_ORIGINS_BYTES = 64 * 1024
MAX_ORIGINS = 8
MAX_PATH_CHARS = 8192


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def _path(value):
    _require(isinstance(value, str) and 0 < len(value) <= MAX_PATH_CHARS,
             "Recorded paths must be nonempty bounded strings")
    _require("\\" not in value and not any(ord(char) < 32 or 127 <= ord(char) <= 159 or
                                          0xD800 <= ord(char) <= 0xDFFF for char in value),
             "Recorded paths contain unsafe characters")
    absolute = value.startswith("/")
    parts = value.split("/")[1:] if absolute else value.split("/")
    _require(parts and all(part and part not in {".", ".."} for part in parts),
             "Recorded paths forbid empty components and parent traversal")
    return PurePosixPath(value)


def _file(root, parts, *, missing_ok=False):
    _require(parts and all(not part.startswith(".") for part in parts),
             "Recorded paths cannot expose hidden files or directories")
    current = root
    for index, part in enumerate(parts):
        current = current / part
        try:
            info = current.lstat()
        except FileNotFoundError:
            if missing_ok:
                return None
            raise
        _require(not stat.S_ISLNK(info.st_mode), "Recorded repository paths cannot follow symlinks")
        if index < len(parts) - 1:
            _require(stat.S_ISDIR(info.st_mode), "Recorded path ancestors must be directories")
        else:
            _require(stat.S_ISREG(info.st_mode), "Recorded repository paths must name regular files")
    resolved = current.resolve(strict=True)
    _require(resolved.is_relative_to(root), "Recorded path escapes the current repository")
    return resolved


def _unique_object(pairs):
    value = {}
    for key, item in pairs:
        _require(key not in value, "Snapshot origins contains duplicate JSON keys")
        value[key] = item
    return value


def _fingerprint(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def historical_roots(root):
    """Load bounded, explicit old prefixes; never inspect their filesystem paths."""
    root = Path(root).resolve(strict=True)
    path = _file(root, ORIGINS_PATH, missing_ok=True)
    if path is None:
        return ()
    info = path.stat()
    _require(0 < info.st_size <= MAX_ORIGINS_BYTES, "Snapshot origins exceeds its byte limit")
    with path.open("rb") as stream:
        _require(_fingerprint(os.fstat(stream.fileno())) == _fingerprint(info),
                 "Snapshot origins changed before reading")
        data = stream.read(MAX_ORIGINS_BYTES + 1)
    _require(len(data) == info.st_size and _fingerprint(path.lstat()) == _fingerprint(info),
             "Snapshot origins changed during reading")
    try:
        value = json.loads(data.decode("utf-8"), object_pairs_hook=_unique_object)
    except (UnicodeError, json.JSONDecodeError, RecursionError) as error:
        raise ValueError("Snapshot origins is not valid bounded JSON") from error
    _require(isinstance(value, dict) and set(value) == {"schema_version", "historical_repository_roots"},
             "Snapshot origins has an unsupported schema")
    _require(type(value["schema_version"]) is int and value["schema_version"] == 1,
             "Snapshot origins has an unsupported schema_version")
    roots = value["historical_repository_roots"]
    _require(isinstance(roots, list) and len(roots) <= MAX_ORIGINS,
             "Snapshot origins must declare a bounded list of roots")
    result = []
    for item in roots:
        origin = _path(item)
        _require(origin.is_absolute(), "Historical repository roots must be absolute POSIX paths")
        _require(origin not in result, "Snapshot origins repeats a historical repository root")
        result.append(origin)
    return tuple(result)


def resolve_recorded_path(root, value):
    """Map relative/current/declared-old paths into an existing local regular file.

    Old roots are lexical provenance prefixes only. The mapped file must still
    match its expected case path, length and content hash in the caller.
    """
    root = Path(root).resolve(strict=True)
    _require(root.is_dir(), "Current repository root must be an existing directory")
    origins = historical_roots(root)
    path = _path(value)
    if path.is_absolute():
        prefixes = (PurePosixPath(root.as_posix()), *origins)
        parts = None
        for prefix in prefixes:
            if path.is_relative_to(prefix):
                parts = path.relative_to(prefix).parts
                break
        _require(parts is not None, "Recorded absolute path has no declared repository origin")
    else:
        parts = path.parts
    return _file(root, parts)
