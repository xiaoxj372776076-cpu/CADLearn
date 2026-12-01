#!/usr/bin/env python3
"""Export an allowlisted working snapshot, never its existing Git history.

This tool does not commit, configure a remote, or upload anything. The output
must be a new directory. Private case files and ignored caches are not copied.
"""

from __future__ import annotations

import argparse
import ctypes
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]
POLICY = "publication/policy.json"
SPEC = importlib.util.spec_from_file_location("snapshot_paths", ROOT / "tools/check_repository.py")
PATHS = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(PATHS)
GEOMETRY_MEDIA = {".step", ".stp", ".obj", ".stl", ".blend", ".sldasm", ".sldprt",
                  ".glb", ".gltf", ".pdf", ".png", ".jpg", ".jpeg", ".mp4", ".zip"}


def excluded(name, policy):
    return name in policy["excluded_files"] or any(
        name == tree or name.startswith(tree + "/") for tree in policy["excluded_trees"])


def candidates(root):
    result = subprocess.run(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
                            cwd=root, check=True, capture_output=True)
    return sorted(set(os.fsdecode(name) for name in result.stdout.split(b"\0") if name))


def digest(path):
    value = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024**2), b""):
            value.update(chunk)
    return value.hexdigest()


def load_policy(root):
    policy = json.loads(PATHS.existing_file(root, POLICY).read_text(encoding="utf-8"))
    PATHS.require(policy.get("schema_version") == 1, "Unsupported publication policy")
    PATHS.require(policy["repository_url"] == "https://github.com/xiaoxj372776076-cpu/CADLearn"
                  and policy["branch"] == "master", "Unexpected publication target")
    for name in policy["excluded_files"] + policy["excluded_trees"]:
        PATHS.relative_name(name)
    return policy


def private_hashes(root, policy):
    hashes = set()
    for tree in policy["excluded_trees"]:
        directory = root / tree
        if directory.is_dir():
            for path in directory.rglob("*"):
                if path.is_file() and not path.is_symlink() and path.suffix.lower() in GEOMETRY_MEDIA:
                    hashes.add(digest(PATHS.existing_file(root, path.relative_to(root).as_posix())))
    return hashes


def audit(root, policy, forbidden_hashes=()):
    files = candidates(root)
    total, largest = 0, (0, "")
    for name in files:
        PATHS.require(not excluded(name, policy), "Excluded case entered public release: " + name)
        path = PATHS.existing_file(root, name)
        size = path.stat().st_size
        PATHS.require(size <= PATHS.MAX_GIT_FILE_BYTES, "Oversized Git file: " + name)
        if forbidden_hashes and path.suffix.lower() in GEOMETRY_MEDIA:
            PATHS.require(digest(path) not in forbidden_hashes, "Private asset duplicate: " + name)
        total += size
        largest = max(largest, (size, name))
    return {"passed": True, "file_count": len(files), "bytes": total,
            "largest_file": {"bytes": largest[0], "path": largest[1]},
            "excluded_paths_present": 0}


def export(root, destination, policy, cow=False):
    PATHS.require(not destination.exists() and not destination.is_symlink(), "Destination must not exist")
    parent = destination.parent.resolve(strict=True)
    destination = parent / destination.name
    PATHS.require((destination != root and root not in destination.parents) or
                  destination.parent == root / ".local", "Use a separate directory or source .local child")
    clone = None
    if cow:
        PATHS.require(sys.platform == "darwin", "--cow requires macOS clonefile")
        clone = ctypes.CDLL("/usr/lib/libSystem.B.dylib", use_errno=True).clonefile
        clone.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_int]
        clone.restype = ctypes.c_int
    selected, skipped = [], 0
    for name in candidates(root):
        if excluded(name, policy):
            skipped += 1
            continue
        parts = PATHS.relative_name(name)
        PATHS.require(parts[0] in policy["directories"] if len(parts) > 1 else
                      name in policy["root_files"], "Unclassified publication path: " + name)
        source = PATHS.existing_file(root, policy["overlays"].get(name, name))
        PATHS.require(source.stat().st_size <= PATHS.MAX_GIT_FILE_BYTES, "Oversized direct file: " + name)
        selected.append((name, source))
    forbidden = private_hashes(root, policy)
    destination.mkdir()
    for number, (name, source) in enumerate(selected, 1):
        target = destination / name
        target.parent.mkdir(parents=True, exist_ok=True)
        if clone:
            if clone(os.fsencode(source), os.fsencode(target), 0) != 0:
                raise OSError(ctypes.get_errno(), "Copy-on-write export failed", str(target))
            shutil.copystat(source, target)
        else:
            shutil.copy2(source, target, follow_symlinks=False)
        if number % 5000 == 0:
            print(f"Copied {number}/{len(selected)} files", flush=True)
    # The public checkout independently ignores private imports as well.
    ignore = destination / ".gitignore"
    with ignore.open("a", encoding="utf-8") as stream:
        stream.write("\n# Never add user-provided cases to the public release.\n")
        for name in policy["excluded_trees"]:
            stream.write("/" + name + "/\n")
        for name in policy["excluded_files"]:
            stream.write("/" + name + "\n")
    subprocess.run(["git", "init", "--initial-branch=master", str(destination)], check=True)
    result = audit(destination, policy, forbidden)
    result.update({"excluded_candidate_count": skipped, "private_asset_hashes_checked": len(forbidden),
                   "history_copied": False, "copy_on_write": cow, "destination": str(destination)})
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=ROOT)
    parser.add_argument("--destination", type=Path)
    parser.add_argument("--cow", action="store_true", help="Use independent APFS copy-on-write files, not hardlinks")
    parser.add_argument("--audit", action="store_true", help="Only check this repository against publication policy")
    args = parser.parse_args()
    root = args.source.resolve(strict=True)
    policy = load_policy(root)
    if args.audit:
        PATHS.require(args.destination is None and not args.cow, "Audit does not export")
        result = audit(root, policy)
    else:
        PATHS.require(args.destination is not None, "--destination is required")
        result = export(root, args.destination.absolute(), policy, args.cow)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
