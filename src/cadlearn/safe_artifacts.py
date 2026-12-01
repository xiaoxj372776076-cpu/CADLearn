"""Bounded artifact I/O shared by public CAD collection pipelines.

These helpers contain no case-specific paths, geometry, or supplier metadata.
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
import stat
import tempfile


MAX_FILE_BYTES = 16 * 1024**2


def require(condition, message):
    if not condition:
        raise ValueError(message)


def relative_parts(value):
    require(isinstance(value, str) and 0 < len(value) <= 1024, "Invalid package path")
    require("\\" not in value and not any(ord(c) < 32 or 127 <= ord(c) <= 159 or
                                            0xD800 <= ord(c) <= 0xDFFF for c in value), "Unsafe package path")
    parts = value.split("/")
    require(all(part and not part.startswith(".") for part in parts), "Hidden or escaping package path")
    return parts


def safe_file(root, relative):
    current = Path(root).resolve(strict=True)
    parts = relative_parts(relative)
    for index, part in enumerate(parts):
        current = current / part
        mode = current.lstat().st_mode
        require(not stat.S_ISLNK(mode), "Package paths cannot follow symlinks")
        require(stat.S_ISREG(mode) if index == len(parts) - 1 else stat.S_ISDIR(mode),
                "Package paths must contain directories and regular files")
    return current


def read_bytes(root, relative, limit=MAX_FILE_BYTES):
    path = safe_file(root, relative)
    before = path.lstat()
    require(0 <= before.st_size <= limit, "File exceeds review byte budget: " + relative)
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | getattr(os, "O_NONBLOCK", 0))

    def fingerprint(info):
        return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns

    with os.fdopen(descriptor, "rb") as stream:
        opened = os.fstat(stream.fileno())
        require(stat.S_ISREG(opened.st_mode) and fingerprint(opened) == fingerprint(before),
                "File changed before reading: " + relative)
        data = stream.read(limit + 1)
        require(fingerprint(os.fstat(stream.fileno())) == fingerprint(opened),
                "File changed while reading: " + relative)
    require(len(data) == before.st_size and fingerprint(path.lstat()) == fingerprint(before),
            "File changed during review: " + relative)
    return data


def unique_object(pairs):
    value = {}
    for key, item in pairs:
        require(key not in value, "Duplicate JSON key")
        value[key] = item
    return value


def record(relative, data):
    return {"path": relative, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}


def ensure_directory(root, relative):
    current = Path(root).resolve(strict=True)
    for part in relative_parts(relative):
        current = current / part
        try:
            current.mkdir(mode=0o700)
        except FileExistsError:
            pass
        require(stat.S_ISDIR(current.lstat().st_mode) and not current.is_symlink(),
                "Unsafe output directory")
    return current


def write_generated(root, relative, data):
    parts = relative_parts(relative)
    parent = (ensure_directory(root, "/".join(parts[:-1])) if len(parts) > 1
              else Path(root).resolve(strict=True))
    target = parent / parts[-1]
    if target.exists() or target.is_symlink():
        require(stat.S_ISREG(target.lstat().st_mode),
                "Generated output must not replace a symlink or directory")
    with tempfile.NamedTemporaryFile(prefix=".cadlearn-artifact-", dir=parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        except BaseException:
            temporary.unlink()
            raise
    try:
        require(parent.resolve(strict=True).is_relative_to(Path(root).resolve(strict=True)),
                "Output directory escaped repository")
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)
