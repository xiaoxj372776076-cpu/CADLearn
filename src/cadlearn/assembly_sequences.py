"""Validate released assembly trajectories and build a dependency-free snapshot.

The assembled object is the released OBJ instances at their released terminal
poses, not an independently published STEP assembly. A structural check of the
trajectory files is deliberately not a collision or manufacturing approval.
"""

from __future__ import annotations

from array import array
import base64
import csv
import gzip
import hashlib
import html
import io
import json
import math
from pathlib import Path
import re
import struct
import sys
from urllib.parse import quote
import zlib

from .safe_artifacts import (
    ensure_directory, read_bytes, record, relative_parts, require, safe_file,
    unique_object, write_generated,
)


COLLECTION = "datasets/assembly-sequences"
RECEIPT = COLLECTION + "/collection.json"
AUDIT = COLLECTION + "/audit.json"
CSV_PATH = COLLECTION + "/assemblies.csv"
REPORT = "reports/assembly-sequences.html"
INDEX = "reports/assembly-sequences/index.json"
SOURCE_RECORD = "https://zenodo.org/records/19742725"
SOURCE_DOWNLOAD = SOURCE_RECORD + "/files/AssemblyBench.zip?download=1"
SOURCE_BYTES = 4_304_483_731
SOURCE_MD5 = "9b79eb2f87d0e9e6704ec97e81d2ecf6"
SOURCE_CENTRAL_SHA256 = "3e95ab71b76f84e4c156b4de93d6063b06e60e26a57d950f5f6e6b4d4807643a"
SOURCE_CENTRAL_OFFSET = 4_215_570_580
SOURCE_CENTRAL_BYTES = 88_913_053
SOURCE_MEMBER_COUNT = 600_372
SOURCE_PREFIX = "data/AssemblyBench/merge/synthetic-stepwise/data/"
JSON_ROLES = ("order", "motions", "poses", "manual", "part_names", "meta")
MAX_JSON = 32 * 1024**2
MAX_FILE = 64 * 1024**2
MAX_SCENE = 64 * 1024**2
MAX_CASES = 10_000
MAX_VERTICES = 300_000
MAX_CASE_VERTICES = 4_000_000
MAX_TRIANGLES = 500_000
MAX_FRAMES = 1_000
IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,79}\Z")
SHA256 = re.compile(r"[0-9a-f]{64}\Z")
PALETTE = ("#3c7277", "#bd693d", "#819660", "#b9984c", "#637d9c", "#af7970")
LICENSE_SUMMARY = (
    "New annotations: CC-BY-SA-4.0; source geometry: upstream MIT notices and "
    "Fusion 360 Gallery non-commercial research terms. Local research subset; "
    "not the complete upstream dataset and not cleared for commercial use."
)
CHECK_BOUNDARY = (
    "Part IDs, file hashes, finite unit quaternions, source order coverage, "
    "cumulative poses and terminal trajectory poses checked locally. No local "
    "collision, stability, tool reachability, tolerance or fabrication check."
)


class SourcePoseMismatch(ValueError):
    def __init__(self, mismatches):
        self.diagnostics = {
            "kind": "cumulative_pose_vs_trajectory_terminal", "unit": "source_normalized",
            "mismatched_pose_count": len(mismatches),
            "maximum_position_error": max(item["position_error"] for item in mismatches),
            "mismatches": mismatches,
            "policy": "Conflicting source poses retained; no CADLearn repair or physical approval.",
        }
        super().__init__("Source trajectory terminal differs from cumulative pose: " +
                         str(len(mismatches)) + " stage/part references; maximum normalized position error " +
                         f"{self.diagnostics['maximum_position_error']:.9g}")


def json_data(value, *, pretty=False):
    return (json.dumps(value, ensure_ascii=True, sort_keys=True, allow_nan=False,
                       indent=2 if pretty else None,
                       separators=None if pretty else (",", ":")) + "\n").encode("utf-8")


def parse_json(raw, maximum=MAX_JSON):
    require(len(raw) <= maximum, "JSON exceeds assembly sequence byte budget")
    def constant(value):
        raise ValueError("Non-finite JSON constant: " + value)
    def floating(value):
        result = float(value)
        require(math.isfinite(result), "Non-finite JSON number")
        return result
    return json.loads(raw.decode("utf-8"), object_pairs_hook=unique_object,
                      parse_constant=constant, parse_float=floating)


def identifier(value, label="identifier"):
    require(isinstance(value, str) and IDENTIFIER.fullmatch(value), "Invalid " + label)
    return value


def safe_relative(value):
    parts = relative_parts(value)
    require(all(":" not in part for part in parts), "Nonportable assembly sequence path")
    return "/".join(parts)


def checked_file(root, item, prefix):
    require(isinstance(item, dict), "File receipt must be an object")
    relative = safe_relative(item.get("path"))
    require(relative.startswith(prefix + "/"), "File is outside its assembly")
    size, digest = item.get("bytes"), item.get("sha256")
    require(type(size) is int and 0 < size <= MAX_FILE, "Invalid source file size")
    require(isinstance(digest, str) and SHA256.fullmatch(digest), "Invalid source SHA256")
    raw = read_bytes(root, COLLECTION + "/" + relative, MAX_FILE)
    require(len(raw) == size and hashlib.sha256(raw).hexdigest() == digest,
            "Source file length/hash differs: " + relative)
    return raw


def pose(value, label="pose"):
    require(isinstance(value, list) and len(value) == 7 and all(
        type(number) in (int, float) and math.isfinite(number) and abs(number) <= 1_000
        for number in value), "Invalid finite seven-coordinate " + label)
    norm = math.hypot(*value[3:])
    require(abs(norm - 1) <= 1e-3, "Quaternion must be near unit length: " + label)
    return value


def rotation(value):
    w, x, y, z = value[3:]
    norm = math.hypot(w, x, y, z)
    w, x, y, z = (number / norm for number in (w, x, y, z))
    return ((1 - 2 * (y*y + z*z), 2 * (x*y - z*w), 2 * (x*z + y*w)),
            (2 * (x*y + z*w), 1 - 2 * (x*x + z*z), 2 * (y*z - x*w)),
            (2 * (x*z - y*w), 2 * (y*z + x*w), 1 - 2 * (x*x + y*y)))


def transformed(point, value, matrix=None):
    matrix = matrix or rotation(value)
    return tuple(sum(matrix[axis][column] * point[column] for column in range(3))
                 + value[axis] for axis in range(3))


def same_pose(left, right, tolerance=1e-6):
    if max(abs(left[axis] - right[axis]) for axis in range(3)) > tolerance:
        return False
    a, b = left[3:], right[3:]
    a = [number / math.hypot(*a) for number in a]
    b = [number / math.hypot(*b) for number in b]
    return min(max(abs(x - y) for x, y in zip(a, b)),
               max(abs(x + y) for x, y in zip(a, b))) <= tolerance


def inspect_obj(raw):
    """Read only OBJ geometry; never follow material paths or execute assets."""
    require(0 < len(raw) <= MAX_FILE, "OBJ exceeds source byte budget")
    vertices, triangles = [], []
    for line in raw.decode("utf-8").splitlines():
        tokens = line.split("#", 1)[0].split()
        if not tokens:
            continue
        if tokens[0] == "v":
            require(len(tokens) in (4, 5), "Unsupported OBJ vertex width")
            point = tuple(float(number) for number in tokens[1:4])
            require(all(math.isfinite(number) and abs(number) <= 1_000 for number in point),
                    "OBJ vertex is non-finite or outside normalized display budget")
            require(len(tokens) == 4 or float(tokens[4]) == 1,
                    "Homogeneous OBJ vertices require w=1")
            vertices.append(point)
            require(len(vertices) <= MAX_VERTICES, "OBJ exceeds vertex budget")
        elif tokens[0] == "f":
            require(4 <= len(tokens) <= 17, "Unsupported OBJ polygon width")
            face = []
            for token in tokens[1:]:
                number = int(token.split("/", 1)[0])
                require(number != 0, "OBJ vertex index zero is invalid")
                index = number - 1 if number > 0 else len(vertices) + number
                require(index >= 0, "Negative OBJ index precedes its vertices")
                face.append(index)
            triangles.extend((face[0], face[index], face[index + 1])
                             for index in range(1, len(face) - 1))
            require(len(triangles) <= MAX_TRIANGLES, "OBJ exceeds triangle budget")
    require(3 <= len(vertices) <= MAX_VERTICES and triangles, "OBJ has no triangle geometry")
    require(all(index < len(vertices) for triangle in triangles for index in triangle),
            "OBJ face index is outside its vertex array")
    valid, degenerate = [], 0
    for triangle in triangles:
        a, b, c = (vertices[index] for index in triangle)
        u, v = (tuple(point[axis] - a[axis] for axis in range(3)) for point in (b, c))
        cross = (u[1]*v[2] - u[2]*v[1], u[2]*v[0] - u[0]*v[2], u[0]*v[1] - u[1]*v[0])
        if math.hypot(*cross) <= 1e-20:
            degenerate += 1
        else:
            valid.append(triangle)
    require(valid, "OBJ contains only degenerate triangles")
    bounds = {"min": [min(point[axis] for point in vertices) for axis in range(3)],
              "max": [max(point[axis] for point in vertices) for axis in range(3)]}
    return {"vertices": vertices, "triangles": valid, "bounds": bounds,
            "source_triangle_count": len(triangles), "degenerate_triangle_count": degenerate}


def encoded_array(code, values):
    result = array(code, values)
    require(result.itemsize == 4, "Display buffers require 32-bit numeric arrays")
    if sys.byteorder != "little":
        result.byteswap()
    return base64.b64encode(result.tobytes()).decode("ascii")


def encoded_mesh(mesh):
    return {"encoding": "base64-le", "vertex_dtype": "float32",
            "vertex_count": len(mesh["vertices"]), "triangle_count": len(mesh["triangles"]),
            "vertices": encoded_array("f", (number for point in mesh["vertices"] for number in point)),
            "triangles": encoded_array("I", (number for triangle in mesh["triangles"] for number in triangle))}


def corners(bounds):
    return [tuple(bounds["max" if mask & (1 << axis) else "min"][axis] for axis in range(3))
            for mask in range(8)]


def bounds_for(parts, *, terminal=False):
    low, high = [math.inf] * 3, [-math.inf] * 3
    for part in parts:
        for value in part["poses"][-1:] if terminal else part["poses"]:
            matrix = rotation(value)
            for point in corners(part["geometry"]["bounds"]):
                point = transformed(point, value, matrix)
                for axis in range(3):
                    low[axis] = min(low[axis], point[axis])
                    high[axis] = max(high[axis], point[axis])
        if not terminal:
            radius = max(math.hypot(*point) for point in corners(part["geometry"]["bounds"]))
            for first, last in zip(part["poses"], part["poses"][1:]):
                if same_pose([0, 0, 0] + first[3:], [0, 0, 0] + last[3:], 1e-10):
                    continue
                # Endpoint boxes miss the intermediate orientations of slerp.
                # A local-origin sphere translated along the segment is conservative.
                for axis in range(3):
                    low[axis] = min(low[axis], min(first[axis], last[axis]) - radius)
                    high[axis] = max(high[axis], max(first[axis], last[axis]) + radius)
    require(all(math.isfinite(value) for value in low + high) and
            max(high[axis] - low[axis] for axis in range(3)) > 0, "Empty assembled bounds")
    return {"min": low, "max": high}


def geometry_fingerprint(parts):
    """Ignore IDs/comments/vertex order, but do not claim BRep equivalence."""
    faces = []
    for part in parts:
        value = part["poses"][-1]
        matrix = rotation(value)
        points = [tuple(int(round(number * 1_000_000)) for number in transformed(point, value, matrix))
                  for point in part["geometry"]["vertices"]]
        for triangle in part["geometry"]["triangles"]:
            canonical = sorted(points[index] for index in triangle)
            faces.append(hashlib.sha256(struct.pack("<9q", *(number for point in canonical for number in point))).digest())
    digest = hashlib.sha256()
    for face in sorted(faces):
        digest.update(face)
    return digest.hexdigest()


def read_case(root, case):
    require(isinstance(case, dict), "Assembly receipt must be an object")
    source_id = identifier(case.get("source_id"), "source assembly ID")
    case_id = identifier(case.get("id"), "assembly ID")
    require(case_id == "ab-" + source_id, "Assembly ID does not match its source ID")
    prefix = "originals/" + case_id
    files = case.get("files")
    require(isinstance(files, list) and 8 <= len(files) <= 26, "Invalid assembly source file set")
    records, raw_json, part_files = {}, {}, {}
    for item in files:
        raw = checked_file(root, item, prefix)
        path = item["path"]
        require(path not in records, "Duplicate source file receipt")
        records[path] = {"path": path, "bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}
        role = item.get("role")
        if role in JSON_ROLES:
            require(role not in raw_json and path == prefix + "/" + role + ".json",
                    "JSON role/path does not match its assembly")
            expected_member = SOURCE_PREFIX + source_id + "/" + role + ".json"
            require(item.get("archive_member") == expected_member, "JSON archive member belongs to another source")
            raw_json[role] = parse_json(raw)
        elif role == "part":
            name = Path(path).stem
            identifier(name, "part ID")
            require(path == prefix + "/objs_normalized/" + name + ".obj" and name not in part_files,
                    "Part file/path is duplicated or mismatched")
            require(item.get("archive_member") == SOURCE_PREFIX + source_id + "/objs_normalized/" + name + ".obj",
                    "OBJ archive member belongs to another source")
            part_files[name] = (item, inspect_obj(raw))
        else:
            raise ValueError("Unsupported source file role")
    require(set(raw_json) == set(JSON_ROLES), "Missing required assembly sequence JSON")
    order = raw_json["order"]
    require(isinstance(order, list) and 2 <= len(order) <= 20 and all(
        isinstance(value, str) and IDENTIFIER.fullmatch(value) for value in order), "Invalid source part order")
    require(len(set(order)) == len(order) and set(order) == set(part_files), "Order/OBJ part IDs differ or repeat")
    require(type(case.get("part_instance_count")) is int and case["part_instance_count"] == len(order),
            "Recorded part instance count differs")
    declared = case.get("parts")
    require(isinstance(declared, list) and len(declared) == len(order), "Missing released independent part files")
    declared_by_id = {}
    for part in declared:
        require(isinstance(part, dict), "Invalid declared part")
        name = identifier(part.get("id"), "declared part ID")
        require(name not in declared_by_id and name in part_files, "Declared part ID is duplicated or unknown")
        path = part.get("local_path", part.get("path"))
        require(path == part_files[name][0]["path"], "Declared part points to another source file")
        declared_by_id[name] = part
    motions, names = raw_json["motions"], raw_json["part_names"]
    require(isinstance(motions, dict) and set(motions) == set(order), "Motions/part IDs differ")
    require(isinstance(names, dict) and set(names) == set(order) and all(
        isinstance(value, str) and 0 < len(value) <= 512 and
        not any(ord(char) < 32 or ord(char) == 127 for char in value)
        for value in names.values()), "Part names/IDs differ or contain control characters")
    parts, triangle_count, frame_count, vertex_count = [], 0, 0, 0
    for name in order:
        frames = motions[name]
        require(isinstance(frames, list) and 1 <= len(frames) <= MAX_FRAMES, "Invalid source trajectory frame count")
        for index, value in enumerate(frames):
            pose(value, name + " frame " + str(index))
        geometry = part_files[name][1]
        triangle_count += len(geometry["triangles"])
        vertex_count += len(geometry["vertices"])
        frame_count += len(frames)
        require(triangle_count <= MAX_TRIANGLES, "Assembly exceeds total display triangle budget")
        require(vertex_count <= MAX_CASE_VERTICES, "Assembly exceeds total display vertex budget")
        parts.append({"id": name, "label": names[name], "poses": frames, "geometry": geometry,
                      "source_file": records[part_files[name][0]["path"]]})
    require(any(not same_pose(part["poses"][0], value, 1e-8)
                for part in parts for value in part["poses"][1:]), "No non-static source trajectory")
    cumulative = raw_json["poses"]
    require(isinstance(cumulative, dict) and set(cumulative) == {"0"} and isinstance(cumulative["0"], dict),
            "Unsupported cumulative pose view IDs")
    cumulative = cumulative["0"]
    require(set(cumulative) == {str(index) for index in range(len(order))}, "Cumulative step count differs")
    terminals = {part["id"]: part["poses"][-1] for part in parts}
    mismatches = []
    for index in range(len(order)):
        stage = cumulative[str(index)]
        require(isinstance(stage, dict) and set(stage) == set(order[:index + 1]), "Cumulative source order prefix differs")
        for name, value in stage.items():
            pose(value, "cumulative " + name)
            if not same_pose(value, terminals[name]):
                delta = [value[axis] - terminals[name][axis] for axis in range(3)]
                mismatches.append({"step_index": index, "part_id": name, "position_delta": delta,
                                   "position_error": math.hypot(*delta),
                                   "cumulative_pose": value, "trajectory_terminal_pose": terminals[name]})
    if mismatches:
        raise SourcePoseMismatch(mismatches)
    manual = raw_json["manual"]
    require(isinstance(manual, list) and len(manual) == len(order), "Manual step count differs")
    instructions = []
    for index, step in enumerate(manual):
        require(isinstance(step, dict) and type(step.get("step_idx")) is int and
                step["step_idx"] == index and step.get("part_id") == order[index], "Manual/order part mapping differs")
        shape = step.get("shape_id")
        require(isinstance(shape, str) and (shape == source_id or
                (shape.isdigit() and source_id.isdigit() and int(shape) == int(source_id))), "Manual refers to another assembly")
        text = step.get("text")
        require(isinstance(text, str) and 0 < len(text) <= 65_536, "Invalid source manual text")
        instructions.append({"part_id": order[index], "text": text})
    meta = raw_json["meta"]
    require(isinstance(meta, dict) and set(meta) == set(order), "Similarity metadata/part IDs differ")
    for name, item in meta.items():
        require(isinstance(item, dict) and isinstance(item.get("similar_parts"), list) and
                name in item["similar_parts"] and len(set(item["similar_parts"])) == len(item["similar_parts"]) and
                set(item["similar_parts"]) <= set(order), "Invalid source similarity metadata")
    bundle = hashlib.sha256(json_data([records[path] for path in sorted(records)])).hexdigest()
    return {"id": case_id, "source_id": source_id, "order": order, "parts": parts,
            "files": [records[path] for path in sorted(records)], "source_bundle_sha256": bundle,
            "geometry_fingerprint": geometry_fingerprint(parts), "instructions": instructions,
            "trajectory_frame_count": frame_count, "triangle_count": triangle_count,
            "degenerate_triangle_count": sum(part["geometry"]["degenerate_triangle_count"] for part in parts)}


def scene_for(case):
    return {"schema_version": 1, "id": case["id"], "source_id": case["source_id"],
            "source_bundle_sha256": case["source_bundle_sha256"], "unit": "source_normalized",
            "sequence_kind": "research_generated_trajectory", "local_physics_verified": False,
            "order": case["order"], "bounds": bounds_for(case["parts"]),
            "assembly_bounds": bounds_for(case["parts"], terminal=True),
            "bounds_method": "Source-frame box corners plus conservative sphere sweeps for interpolated rotations.",
            "time_parameterization": "Uniform interpolation of source frames for display; no source timestamps.",
            "parts": [{"id": part["id"], "label": part["label"], "poses": part["poses"],
                       "source_sha256": part["source_file"]["sha256"], "mesh": encoded_mesh(part["geometry"])}
                      for part in case["parts"]]}


def thumbnail_for(case, maximum=2_400):
    bounds = bounds_for(case["parts"], terminal=True)
    center = [(bounds["min"][axis] + bounds["max"][axis]) / 2 for axis in range(3)]
    azimuth, elevation = -.88, .57
    right = (-math.sin(azimuth), math.cos(azimuth), 0)
    direction = (math.cos(elevation) * math.cos(azimuth), math.cos(elevation) * math.sin(azimuth), math.sin(elevation))
    up = (-math.sin(elevation) * math.cos(azimuth), -math.sin(elevation) * math.sin(azimuth), math.cos(elevation))
    def project(point):
        point = [point[axis] - center[axis] for axis in range(3)]
        return tuple(sum(point[axis] * vector[axis] for axis in range(3)) for vector in (right, up, direction))
    projected_bounds = [project(point) for point in corners(bounds)]
    extent = max(max(value[0] for value in projected_bounds) - min(value[0] for value in projected_bounds),
                 (max(value[1] for value in projected_bounds) - min(value[1] for value in projected_bounds)) * 320 / 210)
    scale = 280 / extent
    polygons = []
    per_part = max(1, maximum // len(case["parts"]))
    for index, part in enumerate(case["parts"]):
        value, geometry = part["poses"][-1], part["geometry"]
        matrix = rotation(value)
        points = [project(transformed(point, value, matrix)) for point in geometry["vertices"]]
        triangles = geometry["triangles"]
        stride = max(1, math.ceil(len(triangles) / per_part))
        for triangle in triangles[::stride]:
            face = [points[number] for number in triangle]
            coordinates = " ".join(f"{160 + point[0] * scale:.2f},{116 - point[1] * scale:.2f}" for point in face)
            polygons.append((sum(point[2] for point in face),
                             '<polygon points="' + coordinates + '" fill="' + PALETTE[index % len(PALETTE)] +
                             '" stroke="#274549" stroke-width="0.32"/>'))
    polygons.sort(key=lambda item: item[0])
    title = html.escape("AssemblyBench " + case["source_id"] + ": source terminal-pose mesh thumbnail")
    return ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 320 250" role="img"><title>' + title +
            '</title><rect width="320" height="250" fill="#e9eee6"/>' +
            "".join(item[1] for item in polygons) +
            '<text x="12" y="238" font-family="monospace" font-size="11" fill="#274549">AB ' +
            html.escape(case["source_id"]) + ' / ' + str(len(case["parts"])) + ' parts</text></svg>\n').encode("utf-8")


def packed_scene(raw):
    packed = bytearray(gzip.compress(raw, compresslevel=6, mtime=0))
    packed[9] = 255
    return bytes(packed)


def read_source(root):
    root = Path(root).resolve(strict=True)
    raw = read_bytes(root, RECEIPT, MAX_JSON)
    collection = parse_json(raw)
    require(isinstance(collection, dict) and type(collection.get("schema_version")) is int and
            collection["schema_version"] == 1, "Unsupported acquisition receipt schema")
    source = collection.get("source")
    require(isinstance(source, dict) and source.get("dataset") == "AssemblyBench" and
            source.get("version") == "v1" and source.get("record_url") == SOURCE_RECORD and
            source.get("download_url") == SOURCE_DOWNLOAD and source.get("archive_bytes") == SOURCE_BYTES and
            source.get("archive_publisher_md5") == SOURCE_MD5 and
            source.get("central_directory_sha256") == SOURCE_CENTRAL_SHA256 and
            source.get("central_directory_offset") == SOURCE_CENTRAL_OFFSET and
            source.get("central_directory_bytes") == SOURCE_CENTRAL_BYTES and
            source.get("archive_member_count") == SOURCE_MEMBER_COUNT and
            source.get("archive_digest_verification") == "publisher_md5_not_locally_verified",
            "Unsupported source or misleading complete-archive integrity claim")
    cases = collection.get("cases")
    require(isinstance(cases, list) and 1 <= len(cases) <= MAX_CASES, "Invalid acquired assembly count")
    seen_ids, seen_source = set(), set()
    for case in cases:
        require(isinstance(case, dict) and case.get("id") not in seen_ids and
                case.get("source_id") not in seen_source, "Duplicate acquired assembly/source ID")
        seen_ids.add(case.get("id"))
        seen_source.add(case.get("source_id"))
    return collection, hashlib.sha256(raw).hexdigest()


def build_data(root, minimum=500, progress=None, scene_reader=None):
    require(type(minimum) is int and 1 <= minimum <= MAX_CASES, "Invalid minimum assembly target")
    collection, receipt_digest = read_source(root)
    accepted, failures, duplicates, fingerprint_ids = [], [], [], {}
    sources_by_id = {case["id"]: case for case in collection["cases"]}
    outputs = {}
    for number, source_case in enumerate(sorted(collection["cases"], key=lambda item: item["id"]), 1):
        try:
            case = read_case(root, source_case)
            previous = fingerprint_ids.get(case["geometry_fingerprint"])
            if previous:
                duplicates.append({"id": case["id"], "same_final_mesh_as": previous,
                                   "geometry_fingerprint": case["geometry_fingerprint"]})
            else:
                require(len(json_data(scene_for(case))) <= MAX_SCENE,
                        "Generated scene exceeds browser byte budget")
                fingerprint_ids[case["geometry_fingerprint"]] = case["id"]
                # Keep identities, not all 560 decoded OBJ graphs, between passes.
                accepted.append({key: case[key] for key in ("id", "source_bundle_sha256", "geometry_fingerprint")})
        except (OSError, ValueError, TypeError, KeyError, OverflowError, UnicodeError, RecursionError) as error:
            failure = {"id": source_case.get("id"), "error": type(error).__name__ + ": " + str(error)}
            if isinstance(error, SourcePoseMismatch):
                failure["diagnostics"] = error.diagnostics
            failures.append(failure)
        if progress and (number % 25 == 0 or number == len(collection["cases"])):
            progress({"checked": number, "accepted": len(accepted), "excluded_duplicates": len(duplicates),
                      "excluded_invalid": len(failures)})
    require(len(accepted) >= minimum,
            f"Only {len(accepted)} complete nonduplicate source assemblies passed; minimum is {minimum}. "
            f"Invalid: {len(failures)}; duplicate final meshes: {len(duplicates)}")
    rows, reviews = [], []
    generated_bytes = 0
    for identity in accepted:
        case = read_case(root, sources_by_id[identity["id"]])
        require(all(case[key] == identity[key] for key in identity), "Source changed between validation and rendering")
        scene_raw = json_data(scene_for(case))
        require(len(scene_raw) <= MAX_SCENE, "Generated scene exceeds browser byte budget")
        scene_packed = scene_reader(case["id"], scene_raw) if scene_reader else packed_scene(scene_raw)
        scene_hash = hashlib.sha256(scene_packed).hexdigest()
        scene_path = "reports/assembly-sequences/scenes/" + case["id"] + "-" + scene_hash[:16] + ".json.gz"
        thumbnail = thumbnail_for(case)
        thumbnail_hash = hashlib.sha256(thumbnail).hexdigest()
        thumbnail_path = "reports/assembly-sequences/thumbnails/" + case["id"] + "-" + thumbnail_hash[:16] + ".svg"
        review = {"schema_version": 1, "id": case["id"], "source_id": case["source_id"],
                  "source_dataset": "AssemblyBench v1", "source_url": SOURCE_RECORD,
                  "source_bundle_sha256": case["source_bundle_sha256"],
                  "geometry_fingerprint": case["geometry_fingerprint"],
                  "part_instance_count": len(case["parts"]), "distinct_part_definition_count": None,
                  "independent_part_file_count": len(case["parts"]),
                  "count_method": "Released order.json part IDs matched one-to-one to released OBJ files; not BRep bodies or inferred BOM definitions.",
                  "distinct_mesh_sha256_count": len({part["source_file"]["sha256"] for part in case["parts"]}),
                  "format": "OBJ", "assembled_object_kind": "released_part_meshes_at_released_terminal_poses",
                  "native_assembly_step_available": False, "real_world_units_known": False,
                  "sequence_kind": "research_generated_trajectory", "sequence_direction": "assembly",
                  "source_claim": "Publisher describes synthetic physically plausible 6-DoF assembly trajectories from the planning pipeline.",
                  "local_physics_verified": False, "local_validation": CHECK_BOUNDARY,
                  "trajectory_frame_count": case["trajectory_frame_count"], "source_order": case["order"],
                  "display_triangle_count": case["triangle_count"],
                  "display_removed_degenerate_triangles": case["degenerate_triangle_count"],
                  "thumbnail_sampling": "At most 2400 original terminal-pose triangles sampled across all part IDs; interactive view retains all nondegenerate source triangles.",
                  "license_summary": LICENSE_SUMMARY, "files": case["files"]}
        review_raw = json_data(review, pretty=True)
        review_path = COLLECTION + "/reviews/" + case["id"] + "-" + hashlib.sha256(review_raw).hexdigest()[:16] + ".json"
        prefix = "../" + COLLECTION + "/originals/" + case["id"] + "/"
        row = {"id": case["id"], "source_id": case["source_id"],
               "title": "AssemblyBench / " + case["source_id"], "source_dataset": "AssemblyBench v1",
               "source_url": SOURCE_RECORD, "format": "OBJ", "domain": None,
               "part_instance_count": len(case["parts"]), "distinct_part_definition_count": None,
               "independent_part_file_count": len(case["parts"]), "order": case["order"],
               "sequence_kind": "research_generated_trajectory", "local_physics_verified": False,
               "source_bundle_sha256": case["source_bundle_sha256"],
               "geometry_fingerprint": case["geometry_fingerprint"],
               "scene_url": scene_path.removeprefix("reports/"), "scene_bytes": len(scene_packed),
               "scene_sha256": scene_hash, "scene_uncompressed_bytes": len(scene_raw),
               "scene_content_sha256": hashlib.sha256(scene_raw).hexdigest(),
               "thumbnail_url": thumbnail_path.removeprefix("reports/"),
               "order_url": prefix + "order.json", "motions_url": prefix + "motions.json",
               "manual_url": prefix + "manual.json", "manifest_url": "../" + review_path,
               "license_summary": LICENSE_SUMMARY, "step_instructions": case["instructions"],
               "parts": [{"id": part["id"], "label": part["label"],
                          "url": prefix + "objs_normalized/" + quote(part["id"], safe="") + ".obj"}
                         for part in case["parts"]]}
        rows.append(row)
        reviews.append({"id": case["id"], "geometry_fingerprint": case["geometry_fingerprint"],
                        "part_instance_count": len(case["parts"]), "review": record(review_path, review_raw),
                        "scene": record(scene_path, scene_packed), "thumbnail": record(thumbnail_path, thumbnail)})
        outputs[scene_path], outputs[thumbnail_path], outputs[review_path] = scene_packed, thumbnail, review_raw
        generated_bytes += len(scene_packed) + len(thumbnail) + len(review_raw)
        require(generated_bytes <= 512 * 1024**2, "Collection exceeds its generated display snapshot budget")
    summary = {"assembly_count": len(rows), "part_instance_count": sum(row["part_instance_count"] for row in rows),
               "source_count": len({row["source_dataset"] for row in rows}),
               "source_generated_trajectory_count": len(rows), "author_manual_count": 0,
               "local_physics_verified_count": 0}
    index = {"schema_version": 1, "summary": summary, "minimum_target": minimum,
             "source_receipt_sha256": receipt_digest, "cases": rows,
             "license_summary": LICENSE_SUMMARY, "validation_boundary": CHECK_BOUNDARY}
    audit = {"schema_version": 1, "source_receipt_sha256": receipt_digest, "minimum_target": minimum,
             "acquired_assembly_count": len(collection["cases"]), "accepted_assembly_count": len(rows),
             "summary": summary, "excluded_invalid": failures, "excluded_duplicates": duplicates,
             "deduplication": "Final-pose original triangle geometry; IDs, OBJ comments and vertex numbering ignored; coordinates quantized to 1e-6 normalized source units. Not a BRep or semantic uniqueness proof.",
             "local_physics_verified": False, "validation_boundary": CHECK_BOUNDARY,
             "cases": reviews}
    table = io.StringIO(newline="")
    fieldnames = ["id", "source_id", "source_dataset", "source_url", "format", "part_instance_count",
                  "distinct_part_definition_count", "independent_part_file_count", "sequence_kind",
                  "local_physics_verified", "order_url", "motions_url", "manual_url", "manifest_url"]
    writer = csv.DictWriter(table, fieldnames=fieldnames, extrasaction="ignore", lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    outputs[CSV_PATH] = table.getvalue().encode("utf-8")
    outputs[AUDIT], outputs[INDEX] = json_data(audit, pretty=True), json_data(index)
    return index, audit, outputs


def render_report(root, index):
    template = read_bytes(root, "web/assembly-sequences.template.html", MAX_JSON).decode("utf-8")
    replacements = {"__SEQUENCE_CSS__": read_bytes(root, "web/assembly-sequences.css", MAX_JSON).decode("utf-8"),
                    "__SEQUENCE_JS__": read_bytes(root, "web/assembly-sequences.js", MAX_JSON).decode("utf-8"),
                    "__SEQUENCE_INDEX__": json_data(index).decode("utf-8").replace("<", "\\u003c")}
    for marker in replacements:
        require(template.count(marker) == 1, "Expected exactly one assembly report marker: " + marker)
    for marker, value in replacements.items():
        template = template.replace(marker, value)
    return template.encode("utf-8")


def _preflight_outputs(root, outputs):
    for relative, raw in outputs.items():
        safe_relative(relative)
        require(len(raw) <= 100 * 1024**2, "Generated file exceeds ordinary Git size limit")
        parts = relative.split("/")
        current = root
        for part in parts:
            current = current / part
            if not current.exists() and not current.is_symlink():
                break
            require(not current.is_symlink(), "Generated output must not follow a symlink")
        target = root / relative
        if target.exists():
            require(target.is_file(), "Generated output must not replace a directory")
            if "/scenes/" in relative or "/thumbnails/" in relative or "/reviews/" in relative:
                require(read_bytes(root, relative, 100 * 1024**2) == raw,
                        "Refusing to replace a changed content-addressed artifact: " + relative)


def build_collection(root, minimum=500, progress=None):
    root = Path(root).resolve(strict=True)
    # No published output is changed until all sources, templates and targets pass.
    index, audit, outputs = build_data(root, minimum, progress)
    outputs[REPORT] = render_report(root, index)
    _preflight_outputs(root, outputs)
    for relative, raw in outputs.items():
        target = root / relative
        if target.exists() and read_bytes(root, relative, 100 * 1024**2) == raw:
            continue
        write_generated(root, relative, raw)
    return {"passed": True, "errors": [], **index["summary"], "acquired_assembly_count": audit["acquired_assembly_count"],
            "excluded_invalid_count": len(audit["excluded_invalid"]),
            "excluded_duplicate_count": len(audit["excluded_duplicates"]),
            "source_scripts_executed": False, "network_downloads": False,
            "local_physics_verified": False, "report": REPORT}


def bounded_gzip(raw, maximum=MAX_SCENE):
    require(0 < len(raw) <= maximum, "Compressed scene exceeds byte budget")
    decoder = zlib.decompressobj(16 + zlib.MAX_WBITS)
    content = decoder.decompress(raw, maximum + 1)
    require(len(content) <= maximum and decoder.eof and not decoder.unused_data and not decoder.unconsumed_tail,
            "Scene gzip is incomplete, concatenated, or exceeds its byte budget")
    return content


def check_collection(root, minimum=500, progress=None):
    root = Path(root).resolve(strict=True)
    published = parse_json(read_bytes(root, INDEX, MAX_JSON))
    require(isinstance(published, dict) and isinstance(published.get("cases"), list), "Invalid published sequence index")
    published_rows = {row["id"]: row for row in published["cases"]}
    require(len(published_rows) == len(published["cases"]), "Duplicate published sequence ID")
    def read_scene(case_id, source_content):
        row = published_rows.get(case_id)
        require(isinstance(row, dict) and isinstance(row.get("scene_sha256"), str) and
                SHA256.fullmatch(row["scene_sha256"]), "Missing published source scene")
        relative = f"assembly-sequences/scenes/{case_id}-{row['scene_sha256'][:16]}.json.gz"
        require(row.get("scene_url") == relative, "Published scene path is not bound to its identity/hash")
        actual = read_bytes(root, "reports/" + relative, MAX_SCENE)
        require(len(actual) == row.get("scene_bytes") and hashlib.sha256(actual).hexdigest() == row["scene_sha256"],
                "Scene file differs from its bound byte/hash record")
        content = bounded_gzip(actual)
        require(content == source_content, "Scene is not derived from the verified source: " + relative)
        require(len(content) == row.get("scene_uncompressed_bytes") and
                hashlib.sha256(content).hexdigest() == row.get("scene_content_sha256"),
                "Scene content differs from its bound record")
        # Keep the recorded gzip bytes: different zlib versions may encode the
        # same verified source content differently on another machine.
        return actual
    index, audit, expected = build_data(root, minimum, progress, read_scene)
    expected[REPORT] = render_report(root, index)
    total = 0
    for relative, raw in expected.items():
        actual = read_bytes(root, relative, 100 * 1024**2)
        if relative.endswith(".json.gz"):
            require(bounded_gzip(actual) == bounded_gzip(raw), "Scene is not derived from the verified source: " + relative)
        require(actual == raw, "Published assembly snapshot differs: " + relative)
        total += len(actual)
    return {"passed": True, "errors": [], **index["summary"], "files_verified": len(expected), "generated_bytes_verified": total,
            "acquired_assembly_count": audit["acquired_assembly_count"],
            "excluded_invalid_count": len(audit["excluded_invalid"]),
            "excluded_duplicate_count": len(audit["excluded_duplicates"]),
            "source_files_verified": sum(row["part_instance_count"] + len(JSON_ROLES) for row in index["cases"]),
            "acquired_source_file_records": sum(len(case["files"]) for case in read_source(root)[0]["cases"]),
            "source_scripts_executed": False, "network_downloads": False, "local_physics_verified": False}
