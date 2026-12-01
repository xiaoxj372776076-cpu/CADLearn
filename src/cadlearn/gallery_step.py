"""Publisher STEP subset acquisition helpers; no CAD or network on import."""

from __future__ import annotations

import ctypes
import ctypes.util
import hashlib
import json
import math
import os
import re
from pathlib import Path, PurePosixPath
import stat
import tempfile


ROOT = Path(__file__).resolve().parents[2]
DATA = "datasets/step-assemblies-gallery"
MAX_MEMBER = 64 * 1024**2
MAX_JSON = 8 * 1024**2
MAX_ENTRIES = 100_000
MAX_ARCHIVE_EXPANSION = 32 * 1024**3
MAX_SUBSET_BYTES = 3 * 1024**3
MAX_CASE_BYTES = 64 * 1024**2
SHA256_LENGTH = 64


def require(condition, message):
    if not condition:
        raise ValueError(message)


def safe_name(name):
    require(isinstance(name, str) and 0 < len(name) <= 4096 and "\\" not in name and
            not any(ord(char) < 32 or ord(char) == 127 for char in name), "Unsafe source member name")
    path = PurePosixPath(name)
    require(not path.is_absolute() and all(part and part not in {".", ".."} and ":" not in part
            for part in name.split("/")), "Noncanonical source member name")
    return path


def safe_file(root, name, missing=False):
    require(not root.is_symlink(), "Source root cannot be a symlink")
    path = safe_name(name)
    current = root
    for index, part in enumerate(path.parts):
        current = current / part
        if not current.exists():
            if missing:
                continue
            raise FileNotFoundError(str(current))
        info = current.lstat()
        require(not stat.S_ISLNK(info.st_mode), "Source paths cannot follow symlinks")
        require(stat.S_ISDIR(info.st_mode) if index < len(path.parts) - 1 else stat.S_ISREG(info.st_mode),
                "Source path is not an ordinary file/directory")
    return current


def sha_file(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024**2), b""):
            digest.update(chunk)
    return digest.hexdigest()


def file_record(path, name):
    require(path.is_file() and not path.is_symlink(), "Expected a regular source file")
    return {"path": name, "bytes": path.stat().st_size, "sha256": sha_file(path)}


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    require(not path.is_symlink(), "Metadata destination cannot be a symlink")
    raw = (json.dumps(value, ensure_ascii=True, allow_nan=False, indent=2) + "\n").encode("utf-8")
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".gallery-", suffix=".part", delete=False) as stream:
        temporary = Path(stream.name)
        stream.write(raw)
    try:
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def unique_object(pairs):
    value = {}
    for key, item in pairs:
        require(key not in value, "Duplicate source JSON key")
        value[key] = item
    return value


def parse_json(raw, maximum=MAX_JSON):
    require(0 < len(raw) <= maximum, "Source JSON byte budget exceeded")
    def invalid(value):
        raise ValueError("Nonfinite source JSON number: " + value)
    def finite(value):
        result = float(value)
        require(math.isfinite(result), "Nonfinite source JSON number")
        return result
    return json.loads(raw.decode("utf-8"), object_pairs_hook=unique_object, parse_constant=invalid, parse_float=finite)


class ArchiveReader:
    """Read-only native 7z stream; selected writes are handled separately."""

    def __init__(self, path):
        library = ctypes.util.find_library("archive")
        require(library is not None, "Acquisition requires libarchive (built into macOS; install libarchive on Linux)")
        self.lib = ctypes.CDLL(library)
        declarations = {
            "archive_read_new": (ctypes.c_void_p, []),
            "archive_read_support_format_7zip": (ctypes.c_int, [ctypes.c_void_p]),
            "archive_read_support_filter_all": (ctypes.c_int, [ctypes.c_void_p]),
            "archive_read_open_filename": (ctypes.c_int, [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_size_t]),
            "archive_read_next_header": (ctypes.c_int, [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]),
            "archive_entry_pathname": (ctypes.c_char_p, [ctypes.c_void_p]),
            "archive_entry_size": (ctypes.c_int64, [ctypes.c_void_p]),
            "archive_entry_filetype": (ctypes.c_uint, [ctypes.c_void_p]),
            "archive_entry_symlink": (ctypes.c_char_p, [ctypes.c_void_p]),
            "archive_entry_hardlink": (ctypes.c_char_p, [ctypes.c_void_p]),
            "archive_read_data": (ctypes.c_ssize_t, [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t]),
            "archive_error_string": (ctypes.c_char_p, [ctypes.c_void_p]),
            "archive_read_free": (ctypes.c_int, [ctypes.c_void_p]),
            "archive_version_string": (ctypes.c_char_p, []),
        }
        for name, (result, arguments) in declarations.items():
            function = getattr(self.lib, name)
            function.restype, function.argtypes = result, arguments
        self.reader = self.lib.archive_read_new()
        require(self.reader, "Could not create archive reader")
        try:
            require(self.lib.archive_read_support_format_7zip(self.reader) == 0, "7z format unavailable")
            require(self.lib.archive_read_support_filter_all(self.reader) == 0, "Archive filters unavailable")
            self.check(self.lib.archive_read_open_filename(self.reader, os.fsencode(path), 1024**2))
        except Exception:
            self.close()
            raise
        self.version = self.lib.archive_version_string().decode("utf-8", errors="strict")

    def check(self, status):
        if status < 0:
            error = self.lib.archive_error_string(self.reader)
            raise ValueError("7z read failed: " + (error.decode("utf-8", errors="replace") if error else str(status)))

    def entries(self):
        seen, folded, count, total = set(), set(), 0, 0
        while True:
            entry = ctypes.c_void_p()
            result = self.lib.archive_read_next_header(self.reader, ctypes.byref(entry))
            if result == 1:
                break
            self.check(result)
            raw = self.lib.archive_entry_pathname(entry)
            require(raw is not None, "Archive member has no name")
            name = raw.decode("utf-8", errors="strict").removesuffix("/")
            safe_name(name)
            require(name not in seen and name.casefold() not in folded,
                    "Duplicate/case-colliding archive member")
            kind = self.lib.archive_entry_filetype(entry)
            require(kind in {stat.S_IFDIR, stat.S_IFREG} and not self.lib.archive_entry_symlink(entry)
                    and not self.lib.archive_entry_hardlink(entry), "Archive contains a link or special file")
            size = self.lib.archive_entry_size(entry)
            require(size >= 0, "Archive member has unknown/negative size")
            count += 1
            total += size
            require(count <= MAX_ENTRIES and total <= MAX_ARCHIVE_EXPANSION, "Archive inventory budget exceeded")
            seen.add(name)
            folded.add(name.casefold())
            yield {"name": name, "bytes": size, "type": "directory" if kind == stat.S_IFDIR else "file"}

    def blocks(self, size):
        require(0 <= size <= MAX_MEMBER, "Selected archive member exceeds byte budget")
        buffer = ctypes.create_string_buffer(1024**2)
        total = 0
        while True:
            count = self.lib.archive_read_data(self.reader, buffer, len(buffer))
            self.check(count)
            if count == 0:
                break
            total += count
            require(total <= size, "Archive member expands beyond its recorded size")
            yield buffer.raw[:count]
        require(total == size, "Truncated archive member")

    def close(self):
        if self.reader:
            self.lib.archive_read_free(self.reader)
            self.reader = None

    def __enter__(self):
        return self

    def __exit__(self, *unused):
        self.close()


def archive_index(path, archive_record, destination):
    if destination.exists():
        require(destination.stat().st_size <= 32 * 1024**2, "Archive index byte budget exceeded")
        document = parse_json(destination.read_bytes(), 32 * 1024**2)
        require(document.get("archive_sha256") == archive_record["sha256"], "Archive index belongs to another file")
        return document
    with ArchiveReader(path) as source:
        entries = list(source.entries())
        version = source.version
    document = {"schema_version": 1, "archive_sha256": archive_record["sha256"],
                "reader": version, "entries": entries, "expanded_bytes": sum(item["bytes"] for item in entries)}
    write_json(destination, document)
    return document


def candidate_groups(entries, limit=600):
    require(type(limit) is int and 1 <= limit <= 750, "Subset limit must be 1-750")
    files = {item["name"]: item for item in entries if item["type"] == "file"}
    parents = {}
    for item in files.values():
        parents.setdefault(PurePosixPath(item["name"]).parent.as_posix(), []).append(item)
    groups = []
    for name, assembly in sorted(files.items()):
        if PurePosixPath(name).name.lower() != "assembly.step":
            continue
        prefix = PurePosixPath(name).parent.as_posix()
        siblings = parents[prefix]
        steps = [item for item in siblings if PurePosixPath(item["name"]).suffix.lower() in {".step", ".stp"}]
        metadata = [item for item in siblings if PurePosixPath(item["name"]).name.lower() == "assembly.json"]
        images = [item for item in siblings if PurePosixPath(item["name"]).suffix.lower() == ".png" and item["bytes"] <= 4 * 1024**2]
        if not 3 <= len(steps) <= 61 or len(metadata) != 1 or metadata[0]["bytes"] > MAX_JSON:
            continue
        selected = sorted(steps + metadata + images, key=lambda item: item["name"])
        if any(item["bytes"] <= 0 or item["bytes"] > MAX_MEMBER for item in selected) or sum(item["bytes"] for item in selected) > MAX_CASE_BYTES:
            continue
        source_id = PurePosixPath(prefix).name
        require(re.fullmatch(r"[0-9]+_[0-9a-f]{8}", source_id), "Unexpected publisher source ID")
        groups.append({"id": "f360-" + source_id, "source_id": source_id,
                       "source_project_id": source_id.split("_")[0], "prefix": prefix,
                       "assembly_member": name, "metadata_member": metadata[0]["name"],
                       "independent_body_step_count": len(steps) - 1, "members": selected})
    groups.sort(key=lambda item: hashlib.sha256(("CADLearn STEP a1.0.0_04 " + item["source_id"]).encode("ascii")).hexdigest())
    projects, unique_groups = set(), []
    for group in groups:
        if group["source_project_id"] not in projects:
            projects.add(group["source_project_id"])
            unique_groups.append(group)
    groups = unique_groups
    selected = groups[:limit]
    require(sum(sum(member["bytes"] for member in group["members"]) for group in selected) <= MAX_SUBSET_BYTES,
            "Selected subset exceeds its installation budget")
    return groups, selected


def install_subset(archive, archive_record, groups, root=ROOT):
    target_root = root / DATA
    expected = {item["name"]: (group, item) for group in groups for item in group["members"]}
    require(len(expected) == sum(len(group["members"]) for group in groups), "Overlapping source groups")
    records, seen = {}, set()
    with ArchiveReader(archive) as source:
        for member in source.entries():
            name = member["name"]
            if name not in expected:
                continue
            group, declared = expected[name]
            require(member == declared, "Archive inventory changed before extraction")
            relative = "originals/" + group["id"] + "/" + PurePosixPath(name).name
            destination = safe_file(target_root, relative, missing=True)
            destination.parent.mkdir(parents=True, exist_ok=True)
            temporary = None
            try:
                digest = hashlib.sha256()
                with tempfile.NamedTemporaryFile(dir=destination.parent, prefix=".source-", suffix=".part", delete=False) as stream:
                    temporary = Path(stream.name)
                    for block in source.blocks(member["bytes"]):
                        stream.write(block)
                        digest.update(block)
                if destination.exists():
                    require(destination.stat().st_size == member["bytes"] and sha_file(destination) == digest.hexdigest(),
                            "Refusing to overwrite a changed publisher original")
                else:
                    os.link(temporary, destination)
                record = {"path": DATA + "/" + relative, "bytes": member["bytes"], "sha256": digest.hexdigest(),
                          "archive_member": name, "archive_sha256": archive_record["sha256"],
                          "origin": "publisher_original_archive_member", "format": PurePosixPath(name).suffix[1:].upper()}
                records.setdefault(group["id"], []).append(record)
                seen.add(name)
            finally:
                if temporary is not None:
                    temporary.unlink(missing_ok=True)
            if PurePosixPath(name).name.lower() == "assembly.step":
                print(json.dumps({"stage": "source_assembly_installed", "id": group["id"],
                                  "members_installed": len(seen), "members_expected": len(expected)}), flush=True)
    require(seen == set(expected), "Selected source members are missing")
    return records


def metadata_counts(value, body_step_names):
    """Count published geometry instances, deliberately not factory BOM pieces."""
    require(isinstance(value, dict), "Assembly metadata must be an object")
    bodies, occurrences, components = (value.get(key) for key in ("bodies", "occurrences", "components"))
    require(all(isinstance(item, dict) for item in (bodies, occurrences, components)), "Missing assembly metadata maps")
    require(len(bodies) <= 10000 and len(occurrences) <= 50000 and len(components) <= 10000,
            "Assembly metadata exceeds definition/instance budget")
    expected = set()
    missing = []
    for body_id, body in bodies.items():
        require(isinstance(body, dict), "Invalid body definition")
        name = body.get("step")
        if not isinstance(name, str) or not name:
            missing.append(body_id)
            continue
        require(len(safe_name(name).parts) == 1 and name.lower().endswith((".step", ".stp")), "Unsafe body STEP reference")
        require(name not in expected, "Multiple body definitions refer to the same STEP file")
        expected.add(name)
        if name not in body_step_names:
            missing.append(body_id)
    root = value.get("root")
    require(isinstance(root, dict) and root.get("component") in components, "Missing root component")
    body_instances = 0
    for item in [root, *occurrences.values()]:
        require(isinstance(item, dict) and item.get("component") in components, "Unknown occurrence component")
        refs = item.get("bodies", {})
        require(isinstance(refs, dict) and set(refs) <= set(bodies), "Occurrence references unknown bodies")
        body_instances += len(refs)
    tree = value.get("tree")
    require(isinstance(tree, dict) and isinstance(tree.get("root"), dict), "Missing occurrence tree")
    def visible_bodies(item):
        return sum(ref.get("is_visible", True) is True for ref in item.get("bodies", {}).values())

    visible_instances = visible_bodies(root)
    pending, seen = [(tree["root"], 0, True)], set()
    while pending:
        children, depth, parent_visible = pending.pop()
        require(isinstance(children, dict) and depth <= 128, "Invalid/excessively deep occurrence tree")
        for occurrence_id, descendants in children.items():
            require(occurrence_id in occurrences and occurrence_id not in seen, "Repeated/unknown tree occurrence")
            seen.add(occurrence_id)
            item = occurrences[occurrence_id]
            visible = parent_visible and item.get("is_visible", True) is True
            if visible:
                visible_instances += visible_bodies(item)
            pending.append((descendants, depth + 1, visible))
    require(seen == set(occurrences), "Occurrence tree does not cover the published instances")
    reported = value.get("properties", {}).get("body_count")
    return {"body_definition_count": len(bodies), "geometry_body_instance_count": body_instances,
            "visible_geometry_body_instance_count": visible_instances,
            "component_definition_count": len(components), "component_instance_count": len(occurrences),
            "source_reported_body_instance_count": reported,
            "body_instance_count_agrees": type(reported) is int and reported == body_instances,
            "visible_body_instance_count_agrees": type(reported) is int and reported == visible_instances,
            "missing_body_step_ids": sorted(missing),
            "unreferenced_body_step_files": sorted(body_step_names - expected),
            "body_step_file_coverage_complete": not missing and body_step_names == expected,
            "structure_kind": "component_tree" if occurrences else "multi_body_design",
            "physical_bom_count": None}
