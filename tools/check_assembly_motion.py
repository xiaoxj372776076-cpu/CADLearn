#!/usr/bin/env python3
"""Read-only checks of all ten sourced scenes and illustrative assembly clips.

No CAD importer, renderer, network client or service is started. A passing check
binds local files and motion receipts, not collision-free assembly or a full BOM.
"""

from __future__ import annotations

import argparse
import base64
from collections import Counter
from datetime import datetime, timezone
from fractions import Fraction
import gzip
import hashlib
import json
import math
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import sys
import urllib.parse


sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import numpy as np
from PIL import Image
from cadlearn.repository_paths import resolve_recorded_path

MOTION_SOURCE = ROOT / "src/cadlearn/assembly_motion.py"
MOTION_CODE_SHA256 = hashlib.sha256(MOTION_SOURCE.read_bytes()).hexdigest()
from cadlearn.assembly_motion import offsets_at, offsets_at_time

if hashlib.sha256(MOTION_SOURCE.read_bytes()).hexdigest() != MOTION_CODE_SHA256:
    raise RuntimeError("Motion implementation changed while it was imported")


EXPECTED_CASE_IDS = (
    "01_adjustabike", "02_scimitar", "03_makair_filter", "04_oct_spectrometer",
    "05_omi", "06_sprout", "07_lambda_cnc", "08_so101", "09_hemy", "10_axial_flux_motor",
)
SCOPE = "Source STEP final poses and illustrative motion, not a verified assembly process"
CASE_ID = re.compile(r"\d{2}_[a-z0-9_]+\Z")
SHA256 = re.compile(r"[0-9a-f]{64}\Z")
MAX_METADATA_BYTES = 16 * 1024 * 1024
MAX_RECEIPT_BYTES = 2 * 1024 * 1024
MAX_SCENE_BYTES = 192 * 1024 * 1024
MAX_DECODED_BYTES = 192 * 1024 * 1024
MAX_SOURCE_BYTES = 128 * 1024 * 1024
MAX_VIDEO_BYTES = 256 * 1024 * 1024
MAX_IMAGE_BYTES = 16 * 1024 * 1024
MAX_INPUTS = 4096
MAX_MESHES = MAX_INSTANCES = 3000
MAX_VERTICES = 6_000_000
MAX_PRIMITIVES = 1_500_000
MAX_DEFINITION_PRIMITIVES = 200_000
MAX_STEPS = 24
WIDTH, HEIGHT, FPS, DURATION, FRAME_COUNT = 768, 432, 12, 18, 216
SAMPLE_FRAMES = (0, 48, 108, 215)
PHASES = [
    {"kind": "final", "start_seconds": 0, "end_seconds": 2},
    {"kind": "explode", "start_seconds": 2, "end_seconds": 4},
    {"kind": "assemble", "start_seconds": 4, "end_seconds": 16},
    {"kind": "final", "start_seconds": 16, "end_seconds": 18},
]


class ValidationError(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise ValidationError(message)


def integer(value, label, maximum, minimum=0):
    require(type(value) is int and minimum <= value <= maximum,
            f"{label} must be an integer in {minimum}..{maximum}")
    return value


def number(value, label):
    require(type(value) in (int, float), label + " must be a finite number")
    try:
        result = float(value)
    except OverflowError as error:
        raise ValidationError(label + " is outside the finite floating-point range") from error
    require(math.isfinite(result), label + " must be a finite number")
    return result


def identifier(value, label):
    require(isinstance(value, str) and 0 < len(value) <= 512 and
            not any(ord(char) < 32 for char in value), label + " must be a nonempty identifier")
    return value


def sha256(value, label):
    require(isinstance(value, str) and SHA256.fullmatch(value), label + " must be a lowercase SHA256")
    return value


def object_value(value, label):
    require(isinstance(value, dict), label + " must be an object")
    return value


def list_value(value, label, maximum, minimum=0):
    require(isinstance(value, list) and minimum <= len(value) <= maximum,
            f"{label} must be a list with {minimum}..{maximum} entries")
    return value


def warning_list(value, label):
    rows = list_value(value, label, MAX_INPUTS)
    require(all(isinstance(row, str) for row in rows), label + " must contain strings")
    return rows


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=True, allow_nan=False, separators=(",", ":"))


def same(value, expected, label):
    require(canonical(value) == canonical(expected), label + " does not match its bound evidence")


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, "Duplicate JSON key: " + key)
        result[key] = value
    return result


def _finite_float(value):
    result = float(value)
    require(math.isfinite(result), "Non-finite JSON number: " + value)
    return result


def _reject_constant(value):
    raise ValidationError("Non-finite JSON constant: " + value)


def parse_json(data, label, maximum):
    require(0 < len(data) <= maximum, label + " exceeds its JSON byte limit or is empty")
    try:
        result = json.loads(data.decode("utf-8", errors="strict"), object_pairs_hook=_unique_object,
                            parse_float=_finite_float, parse_constant=_reject_constant)
    except (UnicodeError, json.JSONDecodeError, RecursionError, ValueError) as error:
        raise ValidationError(label + ": " + str(error)[:400]) from error
    return object_value(result, label)


def schema(value, label):
    require(type(value.get("schema_version")) is int and value["schema_version"] == 1,
            label + " has an unsupported schema_version")


def safe_path(root, value, *, base=None, absolute=False, parents=False, url=False):
    """Resolve local paths without leaving the repository or following symlinks."""
    require(isinstance(value, str) and value and not any(ord(char) < 32 for char in value),
            "Invalid local path")
    if url:
        parsed = urllib.parse.urlsplit(value)
        require(not (parsed.scheme or parsed.netloc or parsed.query or parsed.fragment),
                "Artifact URLs must be local paths without query or fragment")
        try:
            value = urllib.parse.unquote(parsed.path, encoding="utf-8", errors="strict")
        except UnicodeError as error:
            raise ValidationError("Invalid UTF-8 artifact URL") from error
    require("\\" not in value and not any(ord(char) < 32 for char in value), "Unsafe local path")
    path = PurePosixPath(value)
    if absolute:
        require(path.is_absolute(), "Expected an absolute repository path")
        candidate = Path(value)
        require(candidate.is_relative_to(root), "Absolute path escapes the repository")
        parts = candidate.relative_to(root).parts
        current = root
    else:
        require(not path.is_absolute(), "Expected a relative repository path")
        parts = path.parts
        current = root if base is None else base
    require(parts and (parents or ".." not in parts), "Parent traversal is forbidden here")
    for part in parts:
        current = current.parent if part == ".." else current / part
        require(current.is_relative_to(root), "Path escapes the repository")
        require(not current.is_symlink(), "Repository paths cannot follow symlinks")
    resolved = current.resolve(strict=True)
    require(resolved.is_relative_to(root), "Resolved path escapes the repository")
    return resolved


def _fingerprint(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def verify_file(path, *, maximum, label, expected_bytes=None, expected_sha256=None, read=False):
    info = path.stat()
    require(stat.S_ISREG(info.st_mode) and 0 < info.st_size <= maximum,
            label + " must be a nonempty bounded regular file")
    if expected_bytes is not None:
        integer(expected_bytes, label + ".bytes", maximum, 1)
        require(info.st_size == expected_bytes, label + " byte count does not match")
    if expected_sha256 is not None:
        sha256(expected_sha256, label + ".sha256")
    digest, count, chunks = hashlib.sha256(), 0, []
    with path.open("rb") as stream:
        require(_fingerprint(os.fstat(stream.fileno())) == _fingerprint(info),
                label + " changed before reading")
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            count += len(block)
            require(count <= maximum, label + " grew beyond its byte limit")
            digest.update(block)
            if read:
                chunks.append(block)
    require(count == info.st_size and _fingerprint(path.stat()) == _fingerprint(info),
            label + " changed during verification")
    actual = digest.hexdigest()
    if expected_sha256 is not None:
        require(actual == expected_sha256, label + " SHA256 does not match")
    return {"bytes": count, "sha256": actual, "fingerprint": _fingerprint(info),
            "data": b"".join(chunks) if read else None}


def read_json(path, label, maximum):
    evidence = verify_file(path, maximum=maximum, label=label, read=True)
    return parse_json(evidence["data"], label, maximum), evidence["sha256"]


def load_scene(path, row):
    compressed_size = integer(row.get("scene_bytes"), "scene_bytes", MAX_SCENE_BYTES, 1)
    compressed_hash = sha256(row.get("scene_sha256"), "scene_sha256")
    evidence = verify_file(path, maximum=MAX_SCENE_BYTES, label="scene gzip",
                           expected_bytes=compressed_size, expected_sha256=compressed_hash)
    expected_size = integer(row.get("scene_uncompressed_bytes"), "scene_uncompressed_bytes", MAX_SCENE_BYTES, 1)
    expected_hash = sha256(row.get("scene_content_sha256"), "scene_content_sha256")
    try:
        with gzip.open(path, "rb") as stream:
            raw = stream.read(MAX_SCENE_BYTES + 1)
    except (OSError, EOFError) as error:
        raise ValidationError("Scene gzip decoding failed: " + str(error)[:300]) from error
    require(len(raw) <= MAX_SCENE_BYTES, "Scene exceeds the bounded gzip decoding limit")
    require(len(raw) == expected_size, "Scene uncompressed byte count does not match")
    require(hashlib.sha256(raw).hexdigest() == expected_hash, "Scene content SHA256 does not match")
    require(_fingerprint(path.stat()) == evidence["fingerprint"], "Scene changed during gzip decoding")
    scene = parse_json(raw, "scene", MAX_SCENE_BYTES)
    schema(scene, "scene")
    return scene


def vector(value, label):
    require(isinstance(value, list) and len(value) == 3, label + " must have three coordinates")
    for item in value:
        number(item, label)
    result = np.asarray(value, dtype=np.float64)
    require(np.isfinite(result).all(), label + " contains non-finite coordinates")
    return result


def bounds(value, label, *, storage_dtype=None):
    box = object_value(value, label)
    low, high, size = (vector(box.get(key), label + "." + key) for key in ("min", "max", "size"))
    require(np.all(high >= low) and np.any(high > low), label + " must have a positive finite extent")
    expected_sizes = [high - low]
    if storage_dtype is not None:
        # Wire meshes store the extent after subtraction in their vertex dtype.
        with np.errstate(over="ignore", invalid="ignore"):
            expected_sizes.append((high.astype(storage_dtype) - low.astype(storage_dtype)).astype(np.float64))
    require(any(np.allclose(size, expected, rtol=1e-10, atol=1e-9) for expected in expected_sizes),
            label + ".size does not match min/max in its declared precision")
    return low, high


def transform(value, label):
    require(isinstance(value, list) and len(value) == 4 and
            all(isinstance(row, list) and len(row) == 4 for row in value), label + " must be a 4x4 matrix")
    for row in value:
        for item in row:
            number(item, label)
    matrix = np.asarray(value, dtype=np.float64)
    require(np.isfinite(matrix).all() and np.allclose(matrix[3], [0, 0, 0, 1], rtol=0, atol=1e-10),
            label + " must be finite and affine")
    rotation = matrix[:3, :3]
    require(np.allclose(rotation.T @ rotation, np.eye(3), rtol=0, atol=1e-7) and
            math.isclose(float(np.linalg.det(rotation)), 1.0, rel_tol=0, abs_tol=1e-7),
            label + " must be a proper rigid transform, not a scale, shear or reflection")
    return matrix


def decode_array(encoded, count, dtype, columns, label):
    expected = count * columns * np.dtype(dtype).itemsize
    require(isinstance(encoded, str) and len(encoded) == 4 * ((expected + 2) // 3),
            label + " has an invalid base64 byte length")
    try:
        raw = base64.b64decode(encoded, validate=True)
    except (ValueError, UnicodeError) as error:
        raise ValidationError(label + " is not strict base64") from error
    require(len(raw) == expected, label + " decoded byte count does not match")
    result = np.frombuffer(raw, dtype=dtype).reshape(count, columns)
    require(np.isfinite(result).all(), label + " contains non-finite coordinates or indices")
    return result


def check_primitives(vertices, indices, mode, label):
    # Batches bound temporary memory; every supplied primitive is still checked.
    with np.errstate(over="ignore", invalid="ignore", under="ignore"):
        for start in range(0, len(indices), 65536):
            points = vertices[indices[start:start + 65536]].astype(np.float64, copy=False)
            edge = points[:, 1] - points[:, 0]
            primitive = edge if mode == "wireframe" else np.cross(edge, points[:, 2] - points[:, 0])
            require(np.isfinite(primitive).all() and np.all(np.any(primitive != 0, axis=1)),
                    label + " contains a non-finite or degenerate " + ("segment" if mode == "wireframe" else "triangle"))


def check_meshes(scene):
    mode = scene["display_mode"]
    rows = list_value(scene.get("meshes"), "meshes", MAX_MESHES, 1)
    decoded, vertices_total, primitive_total, decoded_bytes = {}, 0, 0, 0
    unique_triangles = unique_segments = float64_meshes = 0
    for mesh in rows:
        object_value(mesh, "mesh")
        mesh_id = identifier(mesh.get("id"), "mesh.id")
        require(mesh_id not in decoded, "Mesh identifiers are not unique")
        require(mesh.get("encoding") == "base64-le" and mesh.get("index_dtype") == "uint32",
                "Mesh encoding must be base64-le with uint32 indices")
        dtype_name = mesh.get("vertex_dtype")
        require(dtype_name in ("float32", "float64"), "Unsupported mesh vertex_dtype")
        same(mesh.get("display_mode"), mode, "mesh.display_mode")
        vertex_count = integer(mesh.get("vertex_count"), "vertex_count", MAX_VERTICES, 1)
        triangle_count = integer(mesh.get("triangle_count"), "triangle_count", MAX_DEFINITION_PRIMITIVES)
        segment_count = integer(mesh.get("segment_count"), "segment_count", MAX_DEFINITION_PRIMITIVES)
        require((mode == "surface" and triangle_count > 0 and segment_count == 0 and mesh.get("segments") == "") or
                (mode == "wireframe" and segment_count > 0 and triangle_count == 0 and mesh.get("triangles") == ""),
                "Each mesh must contain only the complete scene display primitive type")
        dtype = "<f8" if dtype_name == "float64" else "<f4"
        primitive_count, columns = (segment_count, 2) if mode == "wireframe" else (triangle_count, 3)
        vertices_total += vertex_count
        primitive_total += primitive_count
        decoded_bytes += vertex_count * 3 * np.dtype(dtype).itemsize + primitive_count * columns * 4
        require(vertices_total <= MAX_VERTICES and primitive_total <= MAX_PRIMITIVES and
                decoded_bytes <= MAX_DECODED_BYTES, "Decoded meshes exceed the complete scene budget")
        vertices = decode_array(mesh.get("vertices"), vertex_count, dtype, 3, mesh_id + ".vertices")
        key = "segments" if mode == "wireframe" else "triangles"
        indices = decode_array(mesh.get(key), primitive_count, "<u4", columns, mesh_id + "." + key)
        require(np.all(indices < vertex_count), mesh_id + " has an index outside its mesh")
        check_primitives(vertices, indices, mode, mesh_id)
        low, high = bounds(mesh.get("bounds"), mesh_id + ".bounds", storage_dtype=dtype)
        require(np.allclose(low, vertices.min(axis=0), rtol=1e-12, atol=1e-9) and
                np.allclose(high, vertices.max(axis=0), rtol=1e-12, atol=1e-9),
                mesh_id + " bounds do not cover exactly its decoded vertices")
        bounds(mesh.get("source_bounds"), mesh_id + ".source_bounds")
        if mode == "surface":
            source_count = integer(mesh.get("source_faces"), "source_faces", 10_000_000, 1)
            covered = integer(mesh.get("covered_faces"), "covered_faces", source_count)
            zero = integer(mesh.get("zero_area_faces"), "zero_area_faces", source_count)
        else:
            source_count = integer(mesh.get("source_edges"), "source_edges", 10_000_000, 1)
            covered = integer(mesh.get("covered_edges"), "covered_edges", source_count)
            zero = integer(mesh.get("zero_length_edges"), "zero_length_edges", source_count)
            require(type(mesh.get("float64_promoted")) is bool and
                    mesh["float64_promoted"] == (dtype_name == "float64"), "Wireframe Float64 promotion evidence is inconsistent")
        require(covered > 0 and covered + zero == source_count, mesh_id + " has incomplete source primitive coverage")
        decoded[mesh_id] = (mesh, vertices, indices)
        unique_triangles += triangle_count
        unique_segments += segment_count
        float64_meshes += dtype_name == "float64"
    return decoded, {"mesh_count": len(decoded), "unique_triangles": unique_triangles,
                     "unique_segments": unique_segments, "float64_mesh_count": float64_meshes,
                     "decoded_bytes": decoded_bytes}


def _corners(low, high):
    return np.asarray([[x, y, z] for x in (low[0], high[0]) for y in (low[1], high[1])
                       for z in (low[2], high[2])], dtype=np.float64)


def check_instances(scene, decoded, counts):
    rows = list_value(scene.get("instances"), "instances", MAX_INSTANCES, 2)
    scene_low, scene_high = bounds(scene.get("bounds"), "scene.bounds")
    ids, used, source_labels, layouts, occurrence_groups = {}, set(), set(), {}, {}
    triangles = segments = covered_faces = zero_area_faces = covered_edges = synthetic = 0
    for instance in rows:
        object_value(instance, "instance")
        instance_id = identifier(instance.get("id"), "instance.id")
        require(instance_id not in ids, "Instance identifiers are not unique")
        mesh_id = identifier(instance.get("mesh_id"), "instance.mesh_id")
        require(mesh_id in decoded, "Instance references an unknown mesh")
        mesh, vertices, primitives = decoded[mesh_id]
        matrix = transform(instance.get("transform"), instance_id + ".transform")
        world = vertices.astype(np.float64, copy=False) @ matrix[:3, :3].T + matrix[:3, 3]
        require(np.isfinite(world).all(), "Instance contains non-finite world coordinates")
        check_primitives(world, primitives, scene["display_mode"], instance_id + " world")
        tolerance = max(1e-6, float(np.max(scene_high - scene_low)) * 5e-6)
        require(np.all(world.min(axis=0) >= scene_low - tolerance) and
                np.all(world.max(axis=0) <= scene_high + tolerance), "Decoded world geometry escapes the scene bounds")
        low, high = bounds(instance.get("bounds"), instance_id + ".bounds")
        local_low, local_high = bounds(mesh["source_bounds"], mesh_id + ".source_bounds")
        analytic = _corners(local_low, local_high) @ matrix[:3, :3].T + matrix[:3, 3]
        require(np.allclose(low, analytic.min(axis=0), rtol=1e-9, atol=1e-7) and
                np.allclose(high, analytic.max(axis=0), rtol=1e-9, atol=1e-7),
                "Instance analytic bounds do not match its rigid placement")
        identifier(instance.get("name"), "instance.name")
        source_label = identifier(instance.get("source_label"), "instance.source_label")
        definition_id = identifier(instance.get("definition_id"), "instance.definition_id")
        require(type(instance.get("body_split")) is bool, "body_split must preserve synthetic-group evidence")
        body_index = integer(instance.get("body_index"), "body_index", MAX_MESHES, 1)
        require(instance.get("body_kind") in ("geometry", "solid", "residual_surfaces", "residual_curves"),
                "Unknown source body_kind")
        synthetic += instance["body_split"]
        layout = layouts.setdefault(definition_id, {})
        body_record = (mesh_id, instance["body_kind"], instance["body_split"])
        require(body_index not in layout or layout[body_index] == body_record,
                "Source definition body indices do not retain consistent meshes and kinds")
        layout[body_index] = body_record
        occurrence_groups.setdefault((source_label, definition_id), Counter())[body_index] += 1
        source_labels.add(source_label)
        used.add(mesh_id)
        ids[instance_id] = instance
        triangles += mesh["triangle_count"]
        segments += mesh["segment_count"]
        covered_faces += mesh.get("covered_faces", 0)
        zero_area_faces += mesh.get("zero_area_faces", 0)
        covered_edges += mesh.get("covered_edges", 0)
        require(triangles + segments <= MAX_PRIMITIVES, "Instanced primitives exceed the complete scene budget")
    require(used == set(decoded), "Scene includes meshes that have no source instance")
    for layout in layouts.values():
        require(set(layout) == set(range(1, len(layout) + 1)), "Source body indices are not complete from 1 through N")
        if len(layout) == 1:
            require(layout[1][1:] == ("geometry", False), "Unsplit source leaf must remain one geometry group")
        else:
            require(all(kind != "geometry" and split is True for _, kind, split in layout.values()),
                    "Multi-body source leaves must retain synthetic display-group evidence")
    for (_, definition_id), frequencies in occurrence_groups.items():
        require(set(frequencies) == set(layouts[definition_id]) and len(set(frequencies.values())) == 1,
                "Source occurrence body groups are incomplete or have inconsistent repetition counts")
    # Child labels can be shared by repeated subassembly occurrences. Each
    # occurrence contributes one body_index==1, never one distinct label pair.
    geometric_leaf_count = sum(frequencies[1] for frequencies in occurrence_groups.values())
    counts.update(instance_count=len(ids), triangles=triangles, segments=segments,
                  covered_faces=covered_faces, zero_area_faces=zero_area_faces, covered_edges=covered_edges,
                  synthetic_body_groups=synthetic)
    return ids, geometric_leaf_count, source_labels


def check_non_geometric(scene, geometric_leaf_count, source_labels, counts):
    rows = list_value(scene.get("non_geometric_leaves"), "non_geometric_leaves", MAX_INSTANCES)
    annotations = list_value(scene.get("annotations"), "annotations", MAX_INSTANCES)
    definitions = {"explicit_empty": set(), "point_annotation": set()}
    occurrences = {"explicit_empty": 0, "point_annotation": 0}
    point_rows = []
    geometric_definitions = {instance["definition_id"] for instance in scene["instances"]}
    for row in rows:
        object_value(row, "non-geometric leaf")
        kind = row.get("kind")
        require(kind in definitions, "Unknown non-geometric leaf kind")
        require(row.get("physical_part") is False and row.get("mesh_id") is None,
                "Empty/point-only leaves must not become physical or display parts")
        integer(row.get("edges"), "non-geometric.edges", 0)
        integer(row.get("faces"), "non-geometric.faces", 0)
        n = integer(row.get("vertices"), "non-geometric.vertices", MAX_VERTICES)
        require((kind == "explicit_empty" and n == 0) or (kind == "point_annotation" and n > 0),
                "Empty/point-only leaf vertex evidence is inconsistent")
        identifier(row.get("name"), "non-geometric.name")
        identifier(row.get("shape_type"), "non-geometric.shape_type")
        label = identifier(row.get("source_label"), "non-geometric.source_label")
        definition = identifier(row.get("definition_id"), "non-geometric.definition_id")
        require(label not in source_labels and definition not in geometric_definitions,
                "Non-geometric leaf reuses a geometric source definition")
        other_kind = "explicit_empty" if kind == "point_annotation" else "point_annotation"
        require(definition not in definitions[other_kind], "A non-geometric definition has contradictory leaf kinds")
        transform(row.get("transform"), "non-geometric.transform")
        if kind == "point_annotation":
            points = list_value(row.get("world_points_mm"), "world_points_mm", MAX_VERTICES, 1)
            require(len(points) == n, "Point annotation count does not match its world points")
            for point in points:
                vector(point, "world point")
            point_rows.append(row)
        else:
            require(row.get("world_points_mm") is None, "An explicit empty leaf cannot contain world points")
        definitions[kind].add(definition)
        occurrences[kind] += 1
    same(annotations, point_rows, "annotations")
    counts.update(empty_definition_count=len(definitions["explicit_empty"]),
                  empty_occurrence_count=occurrences["explicit_empty"],
                  point_definition_count=len(definitions["point_annotation"]),
                  point_occurrence_count=occurrences["point_annotation"],
                  leaf_occurrence_count=geometric_leaf_count + len(rows))


def check_completeness(scene, counts):
    completeness = object_value(scene.get("completeness"), "completeness")
    mode, status = scene["display_mode"], scene["scene_status"]
    if mode == "surface":
        require(completeness.get("status") == "all_transferred_leaf_surfaces_covered" and
                completeness.get("surface_coverage") == "complete" and
                type(completeness.get("omitted_positive_area_faces")) is int and
                completeness["omitted_positive_area_faces"] == 0, "Surface coverage is not established")
    else:
        require(status == "partial" and completeness.get("status") == "all_transferred_leaf_edges_covered" and
                completeness.get("surface_coverage") == "failed" and
                completeness.get("omitted_positive_area_faces") is None,
                "Wireframe must retain partial, failed surface-coverage evidence")
    for key in ("synthetic_body_groups", "leaf_occurrence_count", "empty_definition_count", "empty_occurrence_count",
                "point_definition_count", "point_occurrence_count"):
        same(completeness.get(key), counts[key], "completeness." + key)
    references = list_value(scene["source"].get("external_references"), "external_references", MAX_INPUTS)
    for reference in references:
        object_value(reference, "external reference")
        identifier(reference.get("name"), "external reference.name")
        require(reference.get("safe_relative_path") is True and reference.get("available") is True,
                "Displayed scene has a missing or unsafe external reference")
        for key in ("resolved", "reader_registered", "transfer_status"):
            require(reference.get(key) is None or type(reference[key]) is bool,
                    "External reference " + key + " must retain true/false/null evidence")
        if reference.get("resolved") is True:
            require(reference.get("reader_registered") is True and reference.get("transfer_status") is True and
                    reference.get("read_status") == "IFSelect_RetDone", "External resolution was upgraded without transfer evidence")
        if reference.get("reader_registered") is False:
            require(reference.get("resolved") is False, "Unregistered external reference cannot be resolved")
    expected = ("no_external_references" if not references else
                "missing_or_unregistered" if any(row.get("resolved") is False for row in references) else
                "load_status_unavailable" if any(row.get("resolved") is None for row in references) else "confirmed")
    same(completeness.get("external_resolution_status"), expected, "external_resolution_status")
    if expected not in ("no_external_references", "confirmed"):
        require(status == "partial", "Unconfirmed external loading cannot be upgraded to an ok scene")
    geometry = object_value(scene.get("geometry"), "geometry")
    require(type(geometry.get("valid")) is bool, "Source BRep validity evidence must remain a boolean")
    for key in ("faces", "edges", "solids", "free_root_count"):
        integer(geometry.get(key), "geometry." + key, 10_000_000)
    for key in ("mesh_count", "instance_count", "unique_triangles", "unique_segments", "triangles", "segments",
                "covered_faces", "zero_area_faces", "covered_edges", "float64_mesh_count"):
        same(geometry.get(key), counts[key], "geometry." + key)
    warnings = warning_list(scene.get("warnings"), "scene.warnings")
    require(not list_value(scene.get("errors"), "scene.errors", MAX_INPUTS), "A displayed scene contains extraction errors")
    if mode == "wireframe":
        require(any("wireframe" in row.lower() for row in warnings), "Wireframe limitation warning was lost")
    if expected not in ("no_external_references", "confirmed"):
        require(any("external" in row.lower() for row in warnings), "External-load uncertainty warning was lost")
    if counts["synthetic_body_groups"]:
        require(any("synthetic" in row.lower() for row in warnings), "Synthetic-body warning was lost")
    if counts["empty_occurrence_count"] + counts["point_occurrence_count"]:
        require(any("not physical" in row.lower() for row in warnings), "Non-physical empty/point warning was lost")
    if counts["float64_mesh_count"]:
        require(any("float64" in row.lower() and "pixel" in row.lower() for row in warnings),
                "Float64/GPU/pixel precision warning was lost")
    return expected


def check_motion(scene, instances):
    motion = object_value(scene.get("motion"), "motion")
    require(motion.get("kind") == "illustrative_explode_assemble" and
            motion.get("collision_checked") is False and motion.get("tool_access_checked") is False and
            motion.get("independent_part_registration") == "not_attempted", "Motion must remain explicitly illustrative and unvalidated")
    require(number(motion.get("duration_seconds"), "motion.duration_seconds") == DURATION, "Unexpected motion duration")
    basis = motion.get("sequence_basis")
    require(basis in ("source_instances", "source_parent_display_groups", "spatial_display_batches_not_subassemblies"),
            "Unknown illustrative sequence basis")
    same(motion.get("phases"), PHASES, "motion.phases")
    identifier(motion.get("warning"), "motion.warning")
    rows = list_value(motion.get("steps"), "motion.steps", MAX_STEPS, 2)
    assigned, animated = set(), set()
    expected_low, expected_high = bounds(scene["bounds"], "scene.bounds")
    for index, step in enumerate(rows):
        object_value(step, "motion step")
        same(step.get("index"), index, "motion step index")
        ids = list_value(step.get("instance_ids"), "motion instance_ids", MAX_INSTANCES, 1)
        require(all(isinstance(value, str) and value in instances for value in ids) and
                len(set(ids)) == len(ids) and not set(ids) & assigned, "Motion has an unknown, repeated or multiply assigned instance")
        same(step.get("names"), [instances[value]["name"] for value in ids], "motion step names")
        identifier(step.get("label"), "motion step label")
        start, end = number(step.get("start"), "motion start"), number(step.get("end"), "motion end")
        require(0 <= start < end <= 1 and math.isclose(start, index / len(rows), abs_tol=1e-10, rel_tol=0) and
                math.isclose(end, (index + 1) / len(rows), abs_tol=1e-10, rel_tol=0), "Motion intervals are not a complete ordered timeline")
        same(step.get("fixed_reference"), index == 0, "fixed_reference")
        same(step.get("grouping"), "source_instance" if len(ids) == 1 else basis, "motion grouping")
        offset = vector(step.get("offset"), "motion offset")
        require(np.all(offset == 0) if index == 0 else np.any(offset != 0), "Fixed reference or moving-step displacement is invalid")
        if np.any(offset != 0):
            animated.update(ids)
        for value in ids:
            low, high = bounds(instances[value]["bounds"], value + ".bounds")
            expected_low = np.minimum(expected_low, low + offset)
            expected_high = np.maximum(expected_high, high + offset)
        assigned.update(ids)
    require(assigned == set(instances), "Motion does not cover every displayed source instance exactly once")
    low, high = bounds(motion.get("bounds"), "motion.bounds")
    require(np.allclose(low, expected_low, rtol=1e-9, atol=1e-7) and
            np.allclose(high, expected_high, rtol=1e-9, atol=1e-7), "Exploded motion bounds do not retain every instance")
    for offsets in (offsets_at_time(motion, 0), offsets_at_time(motion, DURATION), offsets_at(motion, 1)):
        require(set(offsets) == set(instances) and all(np.all(vector(value, "final offset") == 0)
                                                     for value in offsets.values()), "First/last motion offsets are not the exact source final poses")
    previous, changed, states, samples = None, 0, set(), {}
    for index in range(FRAME_COUNT):
        seconds = DURATION if index == FRAME_COUNT - 1 else index / FPS
        offsets = offsets_at_time(motion, seconds)
        require(set(offsets) == set(instances), "Timeline loses displayed instances")
        packed = np.asarray([offsets[value] for value in instances], dtype="<f8")
        require(packed.shape == (len(instances), 3) and np.isfinite(packed).all(), "Timeline offsets must be finite")
        packed[packed == 0] = 0.0
        digest = hashlib.sha256(packed.tobytes()).hexdigest()
        if previous is not None and previous != digest:
            changed += 1
        previous = digest
        states.add(digest)
        if index in SAMPLE_FRAMES:
            samples[str(index)] = digest
    require(changed > 0 and len(states) > 1 and animated, "Scene has no actual geometry displacement")
    return {"changed_frames": changed, "unique_geometry_offset_states": len(states),
            "sample_offset_sha256": samples, "animated_instance_count": len(animated), "step_count": len(rows)}


def verify_video(path, ffprobe):
    require(ffprobe is not None, "A local ffprobe executable is required to independently verify clips")
    command = [str(ffprobe), "-v", "error", "-count_frames", "-show_entries",
               "stream=index,codec_type,codec_name,width,height,pix_fmt,avg_frame_rate,r_frame_rate,nb_frames,nb_read_frames,duration:format=duration",
               "-of", "json", str(path)]
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=60, check=False)
    except (OSError, subprocess.SubprocessError) as error:
        raise ValidationError("ffprobe failed: " + str(error)[:400]) from error
    require(result.returncode == 0, "ffprobe failed: " + result.stderr[-400:])
    require(isinstance(result.stdout, str), "ffprobe did not return JSON text")
    data = parse_json(result.stdout.encode("utf-8"), "ffprobe", 1024 * 1024)
    streams = list_value(data.get("streams"), "ffprobe.streams", 16, 1)
    require(len(streams) == 1, "Video must contain exactly one video stream and no audio")
    stream = object_value(streams[0], "ffprobe video stream")
    require(stream.get("codec_type") == "video", "Video must contain exactly one video stream and no audio")
    require(stream.get("codec_name") == "h264" and stream.get("pix_fmt") == "yuv420p", "Video must use H264/yuv420p")
    same(stream.get("width"), WIDTH, "ffprobe width")
    same(stream.get("height"), HEIGHT, "ffprobe height")
    for key in ("avg_frame_rate", "r_frame_rate"):
        try:
            rate = Fraction(stream.get(key, ""))
        except (ValueError, TypeError, ZeroDivisionError) as error:
            raise ValidationError("Invalid ffprobe " + key) from error
        require(rate == FPS, "Video frame rate is not exactly 12fps")
    require(str(stream.get("nb_read_frames")) == str(FRAME_COUNT), "ffprobe did not decode exactly 216 frames")
    if stream.get("nb_frames") not in (None, "N/A"):
        require(str(stream["nb_frames"]) == str(FRAME_COUNT), "Video frame-count metadata disagrees with decoding")
    durations = [object_value(data.get("format"), "ffprobe.format").get("duration"), stream.get("duration")]
    for value in durations:
        try:
            seconds = float(value)
        except (TypeError, ValueError, OverflowError) as error:
            raise ValidationError("Invalid ffprobe duration") from error
        require(math.isfinite(seconds) and abs(seconds - DURATION) <= .002, "Video duration is not 18 seconds")
    return {"codec": "h264", "pixel_format": "yuv420p", "width": WIDTH, "height": HEIGHT,
            "fps": FPS, "frame_count": FRAME_COUNT, "duration_seconds": DURATION, "decoded_frame_count": FRAME_COUNT}


def check_image(path):
    try:
        with Image.open(path) as image:
            require(image.format == "JPEG" and image.size == (WIDTH, HEIGHT), "Poster/exploded media must be 768x432 JPEG")
            image.verify()
    except (OSError, Image.DecompressionBombError) as error:
        raise ValidationError("Invalid poster/exploded JPEG: " + str(error)[:300]) from error


def check_media(root, case, row, scene, scene_path, counts, motion, ffprobe):
    media = root / "reports/assembly-motion/media" / case["id"]
    report_dir = root / "reports"
    paths = {}
    for key, filename, field in (("video", "animation.mp4", "video_url"), ("poster", "poster.jpg", "poster_url"),
                                 ("receipt", "receipt.json", "video_receipt_url")):
        paths[key] = safe_path(root, row.get(field), base=report_dir, parents=True, url=True)
        require(paths[key] == media / filename, field + " is not bound to this case's expected artifact")
    paths["exploded"] = safe_path(root, str(media / "exploded.jpg"), absolute=True)
    receipt, receipt_hash = read_json(paths["receipt"], "video receipt", MAX_RECEIPT_BYTES)
    schema(receipt, "video receipt")
    same(row.get("video_receipt"), receipt, "embedded video receipt")
    for key, expected in (("case_id", case["id"]), ("title", case["title"]), ("scene_status", scene["scene_status"]),
                          ("display_mode", scene["display_mode"]), ("source_sha256", scene["source"]["sha256"]),
                          ("scene_sha256", row["scene_sha256"]), ("scene_file_sha256", row["scene_sha256"])):
        same(receipt.get(key), expected, "receipt." + key)
    require(resolve_recorded_path(root, receipt.get("scene_path")) == scene_path, "Receipt is bound to another scene path")
    sha256(receipt.get("renderer_code_sha256"), "renderer_code_sha256")
    require(receipt.get("renderer") in ("numba-orthographic-zbuffer", "python-orthographic-zbuffer"), "Unknown receipt renderer")
    actual_files = {}
    for key in ("video", "poster", "exploded"):
        record = object_value(receipt.get(key), "receipt." + key)
        require(resolve_recorded_path(root, record.get("path")) == paths[key], "Receipt media path is not bound to this case")
        size = integer(record.get("bytes"), "receipt." + key + ".bytes",
                       MAX_VIDEO_BYTES if key == "video" else MAX_IMAGE_BYTES, 1)
        digest = sha256(record.get("sha256"), "receipt." + key + ".sha256")
        actual_files[key] = verify_file(paths[key], maximum=MAX_VIDEO_BYTES if key == "video" else MAX_IMAGE_BYTES,
                                        label=key, expected_bytes=size, expected_sha256=digest)
    same(row.get("video_bytes"), actual_files["video"]["bytes"], "index video_bytes")
    same(row.get("video_sha256"), actual_files["video"]["sha256"], "index video_sha256")
    same(receipt.get("video_sha256"), actual_files["video"]["sha256"], "receipt video_sha256")
    same(receipt.get("poster_sha256"), actual_files["poster"]["sha256"], "receipt poster_sha256")
    if "exploded_sha256" in receipt:
        same(receipt["exploded_sha256"], actual_files["exploded"]["sha256"], "receipt exploded_sha256")
    video_info = {"codec": "h264", "pixel_format": "yuv420p", "width": WIDTH, "height": HEIGHT, "frame_count": FRAME_COUNT}
    for key, expected in video_info.items():
        same(receipt.get(key), expected, "receipt." + key)
        same(receipt["video"].get(key), expected, "receipt.video." + key)
    for key, expected in (("fps", FPS), ("duration_seconds", DURATION)):
        require(abs(number(receipt.get(key), "receipt." + key) - expected) <= 1e-6 and
                abs(number(receipt["video"].get(key), "receipt.video." + key) - expected) <= 1e-6,
                "Receipt timing does not match the required clip")
    geometry = {"mesh_count": counts["mesh_count"], "instance_count": counts["instance_count"],
                "unique_triangles": counts["unique_triangles"], "rendered_triangles_per_frame": counts["triangles"],
                "unique_segments": counts["unique_segments"], "rendered_segments_per_frame": counts["segments"]}
    same(receipt.get("source_geometry"), geometry, "receipt.source_geometry")
    for key, expected in (("displayed_instance_count", counts["instance_count"]), ("triangle_count", counts["triangles"]),
                          ("segment_count", counts["segments"]), ("changed_frames", motion["changed_frames"]),
                          ("unique_geometry_offset_states", motion["unique_geometry_offset_states"])):
        same(receipt.get(key), expected, "receipt." + key)
    require(integer(receipt.get("changed_frames"), "changed_frames", FRAME_COUNT - 1, 1) > 0,
            "Receipt has no actual geometry motion")
    same(receipt.get("sample_offset_sha256"), motion["sample_offset_sha256"], "receipt.sample_offset_sha256")
    hashes = object_value(receipt.get("sample_frame_sha256"), "sample_frame_sha256")
    require(set(hashes) == {str(value) for value in SAMPLE_FRAMES}, "Frame hash samples do not cover the required frames")
    for key, value in hashes.items():
        sha256(value, "sample frame " + key)
    unique_frames = integer(receipt.get("unique_frame_hashes"), "unique_frame_hashes", FRAME_COUNT, 2)
    require(2 <= len(set(hashes.values())) <= unique_frames, "Frame hash samples contain no visible change")
    motion_receipt = {"kind": "illustrative_explode_assemble", "collision_checked": False,
                      "animated_instance_count": motion["animated_instance_count"], "step_count": motion["step_count"],
                      "geometry_motion_observed": True}
    same(receipt.get("motion"), motion_receipt, "receipt.motion")
    warnings = warning_list(receipt.get("warnings"), "receipt.warnings")
    require(set(scene["warnings"]) <= set(warnings), "Media receipt lost source uncertainty warnings")
    require(any("illustrative" in value.lower() and "collision" in value.lower() for value in warnings),
            "Media receipt lost its illustrative/no-collision warning")
    if scene["scene_status"] == "partial":
        require(any("partial" in value.lower() for value in warnings), "Media receipt promoted a partial scene")
    check_image(paths["poster"])
    check_image(paths["exploded"])
    probe = verify_video(paths["video"], ffprobe)
    for key in actual_files:
        require(_fingerprint(paths[key].stat()) == actual_files[key]["fingerprint"], "Media changed during verification")
    return {"video_verified": True, "video_sha256": actual_files["video"]["sha256"],
            "poster_sha256": actual_files["poster"]["sha256"], "exploded_sha256": actual_files["exploded"]["sha256"],
            "video_receipt_sha256": receipt_hash, "renderer_code_sha256": receipt["renderer_code_sha256"],
            "ffprobe": probe, "changed_frames": motion["changed_frames"], "first_last_displacement_hash_match": True,
            "motion_receipt_recomputed": True}


def check_sources(root, case, records):
    dataset = root / "datasets/assemblies-public-10"
    primary_relative = "originals/" + case["id"] + "/" + case["assembly_path"]
    primary, inputs, files = None, [], {}
    for record in records:
        path = safe_path(root, record["local_path"], base=dataset)
        require(path not in files, "Source collection repeats a normalized repository path")
        evidence = verify_file(path, maximum=MAX_SOURCE_BYTES, label="source " + record["local_path"],
                               expected_bytes=record.get("bytes"), expected_sha256=record.get("sha256"))
        files[path] = record
        inputs.append({"path": record["local_path"], "sha256": evidence["sha256"]})
        if record["local_path"] == primary_relative:
            require(record.get("role") == "assembly", "Primary source collection record must retain the assembly role")
            primary = path, record
    require(primary is not None, "Case has no verified primary assembly collection record")
    return primary, sorted(inputs, key=lambda row: row["path"]), files


def check_case(root, case, records, row, ffprobe):
    result = {"id": case["id"], "title": case["title"], "domain": case["domain"],
              "validation_status": "failed", "scene_status": row.get("status") if row else "missing",
              "scene_verified": False, "video_verified": False, "warnings": [], "errors": [], "missing": []}
    try:
        (primary_path, primary), inputs, files = check_sources(root, case, records)
        result.update(source_sha256=primary["sha256"], source_bytes=primary["bytes"], verified_source_files=len(inputs))
        if row is None:
            result.update(validation_status="missing", missing=["index_case", "interactive_scene", "animation_video"])
            return result
        for key in ("id", "title", "domain", "source_url", "license"):
            same(row.get(key), case[key], "index case " + key)
        same(row.get("notes"), case.get("notes", ""), "index case notes")
        same(row.get("independent_parts"), sum(record.get("role") == "part" for record in records), "index independent_parts")
        result["warnings"] = warning_list(row.get("warnings"), "index case warnings")
        require(row.get("status") in ("ok", "partial", "failed"), "Unknown index case status")
        same(row.get("source_sha256"), primary["sha256"], "index primary source SHA256")
        same(row.get("source_bytes"), primary["bytes"], "index primary source bytes")
        require(safe_path(root, row.get("original_url"), base=root / "reports", parents=True, url=True) == primary_path,
                "Original STEP URL is not bound to this case's primary source")
        if not row.get("scene_url"):
            require(not any(row.get(key) for key in ("video_url", "poster_url", "video_receipt_url")),
                    "A missing scene cannot have linked media")
            result.update(validation_status="missing", missing=["interactive_scene", "animation_video"])
            return result
        require(row["status"] in ("ok", "partial"), "A failed case cannot link a successful scene")
        scene_path = safe_path(root, row["scene_url"], base=root / "reports", parents=True, url=True)
        require(scene_path == root / "reports/assembly-motion/scenes" / (case["id"] + ".json.gz"),
                "Scene URL is not bound to this case's expected artifact")
        scene = load_scene(scene_path, row)
        same(scene.get("case"), {key: case[key] for key in ("id", "title", "domain")}, "scene.case")
        same(scene.get("scene_status"), row["status"], "scene status")
        require(scene.get("display_mode") in ("surface", "wireframe"), "Unknown scene display mode")
        same(row.get("display_mode"), scene["display_mode"], "index display_mode")
        source = object_value(scene.get("source"), "scene.source")
        require(resolve_recorded_path(root, source.get("path")) == primary_path, "Scene is bound to another primary STEP path")
        same(source.get("sha256"), primary["sha256"], "scene primary source SHA256")
        same(source.get("bytes"), primary["bytes"], "scene primary source bytes")
        require(source.get("unit") == "mm", "Scene geometry is not explicitly normalized to millimetres")
        object_value(source.get("input_units"), "source.input_units")
        dependencies = list_value(source.get("dependencies"), "source.dependencies", MAX_INPUTS)
        seen_dependencies = set()
        for dependency in dependencies:
            object_value(dependency, "source dependency")
            path = resolve_recorded_path(root, dependency.get("path"))
            require(path != primary_path and path not in seen_dependencies and path.is_relative_to(primary_path.parent) and
                    path in files, "External dependency is unsafe, repeated or absent from the source collection")
            same(dependency.get("sha256"), files[path]["sha256"], "dependency SHA256")
            same(dependency.get("bytes"), files[path]["bytes"], "dependency bytes")
            seen_dependencies.add(path)
        provenance = object_value(scene.get("provenance"), "scene.provenance")
        sha256(row.get("cache_key"), "cache_key")
        same(provenance.get("inputs"), inputs, "scene source collection inputs")
        sha256(provenance.get("worker_code_sha256"), "worker_code_sha256")
        same(row.get("scene_worker_sha256"), provenance["worker_code_sha256"], "scene worker code SHA256")
        same(provenance.get("motion_code_sha256"), MOTION_CODE_SHA256, "loaded motion code SHA256")
        same(provenance.get("independent_part_registration"), "not_attempted", "provenance independent_part_registration")
        decoded, counts = check_meshes(scene)
        instances, geometric_leaf_count, source_labels = check_instances(scene, decoded, counts)
        check_non_geometric(scene, geometric_leaf_count, source_labels, counts)
        external_status = check_completeness(scene, counts)
        motion = check_motion(scene, instances)
        same(row.get("geometry"), scene["geometry"], "index geometry")
        same(row.get("completeness"), scene["completeness"], "index completeness")
        same(row.get("bounds"), scene["bounds"], "index bounds")
        for key, expected in (("instances", counts["instance_count"]), ("meshes", counts["mesh_count"]),
                              ("steps", motion["step_count"]), ("motion_kind", "illustrative_explode_assemble"),
                              ("collision_checked", False), ("independent_part_registration", "not_attempted")):
            same(row.get(key), expected, "index " + key)
        require(number(row.get("duration_seconds"), "index duration_seconds") == DURATION, "Index motion duration is not 18 seconds")
        require(set(scene["warnings"]) <= set(result["warnings"]), "Index lost source uncertainty warnings")
        result.update(scene_verified=True, display_mode=scene["display_mode"], geometry=scene["geometry"],
                      completeness=scene["completeness"], external_resolution_status=external_status,
                      non_geometric_leaves=len(scene["non_geometric_leaves"]),
                      independent_part_registration="not_attempted", collision_checked=False, tool_access_checked=False,
                      decoded_mesh_bytes=counts["decoded_bytes"])
        if not row.get("video_url"):
            require(not row.get("poster_url") and not row.get("video_receipt_url"), "Incomplete media links cannot be treated as a missing video")
            result.update(validation_status="missing", missing=["animation_video"])
            return result
        result.update(check_media(root, case, row, scene, scene_path, counts, motion, ffprobe))
        result["validation_status"] = "passed"
    except (ValueError, OSError, RecursionError, subprocess.SubprocessError) as error:
        result["errors"].append(type(error).__name__ + ": " + str(error)[:900])
    return result


def check_repository(root=ROOT, *, index_path=None, allow_missing=False, ffprobe=None):
    summary = {"schema_version": 1, "checked_at": datetime.now(timezone.utc).isoformat(),
               "scope": SCOPE, "read_only": True, "collision_checked": False, "tool_access_checked": False,
               "independent_part_registration": "not_attempted", "allow_missing": bool(allow_missing),
               "passed": False, "complete": False, "cases": [], "errors": []}
    try:
        root = Path(root).resolve(strict=True)
        require(root.is_dir(), "Repository root is not a directory")
        summary["root"] = str(root)
        catalog_path = safe_path(root, "datasets/assemblies-public-10/catalog.json")
        collection_path = safe_path(root, "datasets/assemblies-public-10/collection.json")
        index_path = safe_path(root, str(index_path), absolute=Path(index_path).is_absolute()) if index_path is not None else safe_path(root, "reports/assembly-motion/index.json")
        catalog, catalog_hash = read_json(catalog_path, "catalog", MAX_METADATA_BYTES)
        collection, collection_hash = read_json(collection_path, "collection", MAX_METADATA_BYTES)
        index, index_hash = read_json(index_path, "motion index", MAX_METADATA_BYTES)
        for label, value in (("catalog", catalog), ("collection", collection), ("motion index", index)):
            schema(value, label)
        summary.update(catalog_sha256=catalog_hash, collection_sha256=collection_hash, index_sha256=index_hash)
        cases = list_value(catalog.get("cases"), "catalog.cases", len(EXPECTED_CASE_IDS), len(EXPECTED_CASE_IDS))
        case_map = {}
        for case in cases:
            object_value(case, "catalog case")
            case_id = identifier(case.get("id"), "catalog case.id")
            require(CASE_ID.fullmatch(case_id) and case_id not in case_map, "Unsafe or repeated catalog case ID")
            for key in ("title", "domain", "source_url", "license"):
                identifier(case.get(key), "catalog case." + key)
            assembly_path = case.get("assembly_path")
            require(isinstance(assembly_path, str) and not PurePosixPath(assembly_path).is_absolute(),
                    "Catalog assembly_path must be relative")
            safe_path(root, "originals/" + case_id + "/" + identifier(assembly_path, "assembly_path"),
                      base=root / "datasets/assemblies-public-10")
            require(Path(assembly_path).suffix.lower() in (".step", ".stp"), "Primary assembly must be STEP/STP")
            case_map[case_id] = case
        require(set(case_map) == set(EXPECTED_CASE_IDS), "Catalog does not contain the authoritative ten assembly cases")
        records = list_value(collection.get("files"), "collection.files", MAX_INPUTS, 1)
        grouped, paths = {case_id: [] for case_id in EXPECTED_CASE_IDS}, set()
        for record in records:
            object_value(record, "collection file")
            case_id = record.get("case_id")
            require(isinstance(case_id, str) and case_id in grouped, "Collection file belongs to an unknown case")
            relative = identifier(record.get("local_path"), "collection local_path")
            require(relative.startswith("originals/" + case_id + "/") and relative not in paths,
                    "Collection local_path is repeated or not bound to its case")
            require(record.get("status") == "materialized", "Collection record is not a materialized local source")
            require(record.get("role") in ("assembly", "archive", "part", "component", "reference"), "Unknown collection file role")
            sha256(record.get("sha256"), "collection SHA256")
            integer(record.get("bytes"), "collection bytes", MAX_SOURCE_BYTES, 1)
            paths.add(relative)
            grouped[case_id].append(record)
        require(index.get("scope") == SCOPE and index.get("local_only") is True and index.get("collision_checked") is False,
                "Index must retain its local, illustrative, unvalidated scope")
        index_rows = list_value(index.get("cases"), "index.cases", len(EXPECTED_CASE_IDS))
        rows = {}
        for row in index_rows:
            object_value(row, "index case")
            case_id = row.get("id")
            require(isinstance(case_id, str) and case_id in case_map and case_id not in rows,
                    "Index has an unknown or duplicate case ID")
            rows[case_id] = row
        motion_path = safe_path(root, "src/cadlearn/assembly_motion.py")
        verify_file(motion_path, maximum=MAX_METADATA_BYTES, label="motion implementation", expected_sha256=MOTION_CODE_SHA256)
        probe_path = ffprobe or shutil.which("ffprobe")
        if probe_path:
            probe_path = Path(probe_path).resolve(strict=True)
            require(probe_path.is_file() and os.access(probe_path, os.X_OK) and
                    probe_path.name in ("ffprobe", "ffprobe.exe"), "Expected a local ffprobe executable")
        for case_id in EXPECTED_CASE_IDS:
            summary["cases"].append(check_case(root, case_map[case_id], grouped[case_id], rows.get(case_id), probe_path))
        verify_file(motion_path, maximum=MAX_METADATA_BYTES, label="motion implementation", expected_sha256=MOTION_CODE_SHA256)
        require(hashlib.sha256(MOTION_SOURCE.read_bytes()).hexdigest() == MOTION_CODE_SHA256,
                "Loaded motion implementation changed during verification")
        require(read_json(index_path, "motion index", MAX_METADATA_BYTES)[1] == index_hash and
                read_json(collection_path, "collection", MAX_METADATA_BYTES)[1] == collection_hash and
                read_json(catalog_path, "catalog", MAX_METADATA_BYTES)[1] == catalog_hash,
                "Catalog, collection or index changed during verification")
        summary["scene_count"] = sum(row["scene_verified"] for row in summary["cases"])
        summary["video_count"] = sum(row["video_verified"] for row in summary["cases"])
        summary["complete"] = summary["scene_count"] == summary["video_count"] == len(EXPECTED_CASE_IDS)
        summary["passed"] = not any(row["errors"] for row in summary["cases"]) and (summary["complete"] or allow_missing)
    except (ValueError, OSError, RecursionError, subprocess.SubprocessError) as error:
        summary["errors"].append(type(error).__name__ + ": " + str(error)[:900])
    return summary


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--index", type=Path, help="Repository-local index; defaults to reports/assembly-motion/index.json")
    parser.add_argument("--ffprobe", type=Path, help="Local ffprobe executable; defaults to PATH")
    parser.add_argument("--allow-missing", action="store_true", help="Allow absent scenes/videos, never invalid linked evidence")
    args = parser.parse_args(argv)
    result = check_repository(args.root, index_path=args.index, allow_missing=args.allow_missing, ffprobe=args.ffprobe)
    print(json.dumps(result, ensure_ascii=True, allow_nan=False, indent=2))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
