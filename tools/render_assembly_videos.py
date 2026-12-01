#!/usr/bin/env python3
"""Render source-derived assembly scenes to local, illustrative H264 clips.

Every supplied triangle and instance participates in rendering. This is a
display sequence, not a collision-checked or manufacturing-approved procedure.
"""

from __future__ import annotations

import argparse
import base64
from dataclasses import dataclass
import gzip
import hashlib
import itertools
import json
import math
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time

import numpy as np
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from cadlearn.assembly_motion import offsets_at_time

try:
    from numba import njit
except ImportError:
    njit = None


MAX_JSON_BYTES = 192 * 1024 * 1024
MAX_DECODED_BYTES = 192 * 1024 * 1024
MAX_MESHES = 3000
MAX_INSTANCES = 3000
MAX_VERTICES = 6_000_000
MAX_TRIANGLES = 1_500_000
MAX_EXPANDED_TRIANGLES = 2_000_000
MAX_SEGMENTS = 2_000_000
MAX_EXPANDED_SEGMENTS = 3_000_000
MAX_STEPS = 2048
PALETTE = np.asarray(((49, 102, 107), (175, 106, 70), (148, 178, 163),
                      (214, 167, 94), (93, 117, 130), (140, 91, 92)), dtype=np.float64)
CAMERA_AZIMUTH = math.radians(45)
CAMERA_ELEVATION = math.radians(25)


def digest_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON key: " + key)
        result[key] = value
    return result


def _reject_constant(value):
    raise ValueError("Non-finite JSON constant: " + value)


def load_scene(path: Path) -> dict:
    path = Path(path).resolve(strict=True)
    file_stat = path.stat()
    if not stat.S_ISREG(file_stat.st_mode) or not 0 < file_stat.st_size <= MAX_JSON_BYTES:
        raise ValueError("Scene must be a nonempty, bounded regular JSON file")
    if path.name.endswith(".json.gz"):
        with gzip.open(path, "rb") as stream:
            data = stream.read(MAX_JSON_BYTES + 1)
    elif path.suffix == ".json":
        with path.open("rb") as stream:
            data = stream.read(MAX_JSON_BYTES + 1)
    else:
        raise ValueError("Scene input must end in .json or .json.gz")
    if len(data) > MAX_JSON_BYTES:
        raise ValueError("Scene exceeds the decompressed JSON byte limit")
    scene = json.loads(data.decode("utf-8", errors="strict"),
                       object_pairs_hook=_unique_object, parse_constant=_reject_constant)
    if not isinstance(scene, dict) or type(scene.get("schema_version")) is not int or scene["schema_version"] != 1:
        raise ValueError("Unsupported assembly scene schema")
    return scene


def _count(value, maximum, label):
    if type(value) is not int or not 0 < value <= maximum:
        raise ValueError(label + " must be a bounded positive integer")
    return value


def _vector(value, label):
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise ValueError(label + " must have three coordinates")
    result = np.asarray(value, dtype=np.float64)
    if not np.isfinite(result).all():
        raise ValueError(label + " contains non-finite coordinates")
    return result


def decode_triplets(encoded, count, dtype, label, columns=3):
    dtype = np.dtype(dtype)
    expected = count * columns * dtype.itemsize
    if not isinstance(encoded, str) or len(encoded) != 4 * ((expected + 2) // 3):
        raise ValueError(label + " has an invalid encoded length")
    try:
        raw = base64.b64decode(encoded, validate=True)
    except (ValueError, UnicodeError) as error:
        raise ValueError(label + " is not strict base64") from error
    if len(raw) != expected:
        raise ValueError(label + " has an invalid decoded length")
    result = np.frombuffer(raw, dtype=dtype).reshape(count, columns)
    if dtype.kind == "f" and not np.isfinite(result).all():
        raise ValueError(label + " contains non-finite vertices")
    return result


def camera_basis():
    yaw, pitch = CAMERA_AZIMUTH, CAMERA_ELEVATION
    right = np.asarray((math.cos(yaw), -math.sin(yaw), 0.0))
    forward = np.asarray((math.sin(yaw) * math.cos(pitch),
                          math.cos(yaw) * math.cos(pitch), math.sin(pitch)))
    up = np.cross(right, forward)
    return right, up, forward


def smoothstep(value):
    value = np.clip(value, 0.0, 1.0)
    return value * value * (3.0 - 2.0 * value)


def timeline_state(seconds: float, duration: float) -> tuple[str, float, float]:
    """Return phase, normalized assembly progress, and global spread multiplier."""
    fraction = min(1.0, max(0.0, seconds / duration))
    if fraction < 1 / 9:
        return "Final assembly", 1.0, 0.0
    if fraction < 2 / 9:
        return "Exploding view", 0.0, float(smoothstep((fraction - 1 / 9) * 9))
    if fraction < 8 / 9:
        return "Assembling (illustration)", (fraction - 2 / 9) * 1.5, 1.0
    return "Final assembly", 1.0, 0.0


@dataclass
class MotionStep:
    label: str
    indices: np.ndarray
    offset: np.ndarray
    start: float
    end: float


@dataclass
class PreparedScene:
    title: str
    case_id: str
    scene_status: str
    display_mode: str
    warnings: list[str]
    instance_ids: list[str]
    instance_names: list[str]
    points: np.ndarray
    depths: np.ndarray
    face_instances: np.ndarray
    colors: np.ndarray
    steps: list[MotionStep]
    motion: dict
    right: np.ndarray
    up: np.ndarray
    forward: np.ndarray
    scale: float
    fit_bounds: dict
    width: int
    height: int
    unique_triangles: int
    expanded_triangles: int
    unique_segments: int
    expanded_segments: int
    animated_instance_count: int


def motion_offsets(prepared: PreparedScene, progress: float, spread=1.0):
    offsets = np.zeros((len(prepared.instance_ids), 3), dtype=np.float64)
    active = np.zeros(len(prepared.instance_ids), dtype=np.bool_)
    label = "Final assembly" if progress >= 1 else "Exploded source geometry"
    for step in prepared.steps:
        factor = (1.0 - float(smoothstep((progress - step.start) / (step.end - step.start)))) * spread
        offsets[step.indices] = step.offset * factor
        if spread and step.start <= progress < step.end:
            active[step.indices] = True
            label = step.label
    return offsets, active, label


def validate_settings(width, height, fps, duration, timeout):
    if type(width) is not int or type(height) is not int or not 320 <= width <= 1920 or not 180 <= height <= 1080:
        raise ValueError("Video dimensions must be between 320x180 and 1920x1080")
    if width % 2 or height % 2:
        raise ValueError("H264 yuv420p requires even dimensions")
    if type(fps) is not int or not 1 <= fps <= 30:
        raise ValueError("fps must be an integer between 1 and 30")
    if not math.isfinite(duration) or not 4 <= duration <= 60 or round(duration * fps) > 1800:
        raise ValueError("duration must be finite and between 4 and 60 seconds")
    if not math.isfinite(timeout) or not 1 <= timeout <= 3600:
        raise ValueError("timeout must be finite and between 1 and 3600 seconds")


def prepare_scene(scene, width=768, height=432):
    status = scene.get("scene_status", scene.get("status"))
    if status not in {"ok", "partial"}:
        raise ValueError("A failed or unknown scene cannot be rendered as a complete assembly")
    display_mode = scene.get("display_mode", "surface")
    if display_mode not in {"surface", "wireframe"}:
        raise ValueError("Unsupported scene display mode")
    if display_mode == "wireframe" and status != "partial":
        raise ValueError("Wireframe display must explicitly retain partial surface status")
    meshes, instances = scene.get("meshes"), scene.get("instances")
    if not isinstance(scene.get("source", {}), dict):
        raise ValueError("Source provenance must be an object")
    if not isinstance(meshes, list) or not meshes or len(meshes) > MAX_MESHES:
        raise ValueError("Scene has no meshes or exceeds the mesh limit")
    if not isinstance(instances, list) or not instances or len(instances) > MAX_INSTANCES:
        raise ValueError("Scene has no instances or exceeds the instance limit")
    decoded, unique_vertices, unique_triangles, unique_segments = {}, 0, 0, 0
    decoded_bytes = 0
    for mesh in meshes:
        if not isinstance(mesh, dict) or not isinstance(mesh.get("id"), str) or not mesh["id"] or mesh["id"] in decoded:
            raise ValueError("Mesh IDs must be unique nonempty strings")
        vertex_dtype = mesh.get("vertex_dtype", "float32")
        if mesh.get("encoding") != "base64-le" or vertex_dtype not in ("float32", "float64") or mesh.get("index_dtype", "uint32") != "uint32":
            raise ValueError("Mesh encoding must be little-endian float32/float64 vertices and uint32 indices")
        vertices_n = _count(mesh.get("vertex_count"), MAX_VERTICES, "vertex_count")
        if display_mode == "wireframe":
            if mesh.get("triangle_count") != 0 or mesh.get("triangles") not in {"", None}:
                raise ValueError("Wireframe scenes cannot mix incomplete surface triangles")
            primitives_n = _count(mesh.get("segment_count"), MAX_SEGMENTS, "segment_count")
            unique_segments += primitives_n
        else:
            primitives_n = _count(mesh.get("triangle_count"), MAX_TRIANGLES, "triangle_count")
            unique_triangles += primitives_n
        unique_vertices += vertices_n
        if unique_vertices > MAX_VERTICES or unique_triangles > MAX_TRIANGLES or unique_segments > MAX_SEGMENTS:
            raise ValueError("Scene exceeds the complete mesh resource budget")
        key, columns = ("segments", 2) if display_mode == "wireframe" else ("triangles", 3)
        dtype = "<f8" if vertex_dtype == "float64" else "<f4"
        decoded_bytes += vertices_n * 3 * np.dtype(dtype).itemsize + primitives_n * columns * 4
        if decoded_bytes > MAX_DECODED_BYTES:
            raise ValueError("Scene exceeds the decoded mesh byte budget")
        vertices = decode_triplets(mesh.get("vertices"), vertices_n, dtype, "vertices").astype(np.float64, copy=False)
        primitives = decode_triplets(mesh.get(key), primitives_n, "<u4", key, columns)
        if np.any(primitives >= vertices_n):
            raise ValueError("Primitive index is outside its mesh")
        decoded[mesh["id"]] = (vertices, primitives)

    motion = scene.get("motion", {})
    if not isinstance(motion, dict) or motion.get("kind") != "illustrative_explode_assemble" or motion.get("collision_checked") is not False:
        raise ValueError("Only explicitly unvalidated illustrative motion is supported")
    raw_steps = motion.get("steps", [])
    if not isinstance(raw_steps, list) or len(raw_steps) > MAX_STEPS:
        raise ValueError("Motion exceeds the step limit")

    ids, names, world_points, instance_corners, face_instances, colors = [], [], [], [], [], []
    expanded_triangles = expanded_segments = 0
    light = np.asarray((0.35, -0.35, 0.87))
    light /= np.linalg.norm(light)
    for index, instance in enumerate(instances):
        if not isinstance(instance, dict) or not isinstance(instance.get("id"), str) or not instance["id"] or instance["id"] in ids:
            raise ValueError("Instance IDs must be unique nonempty strings")
        mesh_id = instance.get("mesh_id")
        if not isinstance(mesh_id, str) or mesh_id not in decoded:
            raise ValueError("An instance references a missing mesh")
        transform = np.asarray(instance.get("transform"), dtype=np.float64)
        if transform.shape != (4, 4) or not np.isfinite(transform).all() or not np.allclose(transform[3], (0, 0, 0, 1), atol=1e-10, rtol=0):
            raise ValueError("Instance transform must be a finite affine 4x4 matrix")
        rotation = transform[:3, :3]
        if not np.allclose(rotation.T @ rotation, np.eye(3), atol=1e-6, rtol=0):
            raise ValueError("Instance transform must preserve source dimensions")
        vertices, primitives = decoded[mesh_id]
        if display_mode == "wireframe":
            expanded_segments += len(primitives)
        else:
            expanded_triangles += len(primitives)
        if expanded_triangles > MAX_EXPANDED_TRIANGLES or expanded_segments > MAX_EXPANDED_SEGMENTS:
            raise ValueError("Expanded instances exceed the complete rendering budget")
        world = vertices @ rotation.T + transform[:3, 3]
        points = world[primitives]
        edges = points[:, 1] - points[:, 0] if display_mode == "wireframe" else np.cross(points[:, 1] - points[:, 0], points[:, 2] - points[:, 0])
        lengths = np.linalg.norm(edges, axis=1)
        if not np.isfinite(points).all() or not np.isfinite(lengths).all() or np.any(lengths <= 0):
            raise ValueError("Mesh contains a non-finite or collapsed world primitive")
        normals = edges / lengths[:, None]
        shade = np.ones(len(primitives)) if display_mode == "wireframe" else 0.36 + 0.64 * np.abs(normals @ light)
        palette_index = int(hashlib.sha256(mesh_id.encode()).hexdigest()[:8], 16) % len(PALETTE)
        color = PALETTE[palette_index]
        if "color" in instance:
            color = _vector(instance["color"], "instance color")
            if np.min(color) < 0 or np.max(color) > 255:
                raise ValueError("Instance color is outside RGB bounds")
            if np.max(color) <= 1:
                color = color * 255
        colors.append(np.clip(color[None, :] * shade[:, None], 0, 255).astype(np.uint8))
        ids.append(instance["id"])
        names.append(str(instance.get("name", instance["id"])))
        world_points.append(points)
        corners = np.asarray(list(itertools.product(*zip(vertices.min(axis=0), vertices.max(axis=0)))))
        instance_corners.append(corners @ rotation.T + transform[:3, 3])
        face_instances.append(np.full(len(primitives), index, dtype=np.int32))

    steps, assigned = [], set()
    id_index = {value: index for index, value in enumerate(ids)}
    for raw_step in raw_steps:
        if not isinstance(raw_step, dict) or not isinstance(raw_step.get("instance_ids"), list) or not raw_step["instance_ids"]:
            raise ValueError("Motion steps must contain nonempty instance_ids")
        step_ids = raw_step["instance_ids"]
        if any(not isinstance(value, str) for value in step_ids) or len(set(step_ids)) != len(step_ids) or any(value not in id_index or value in assigned for value in step_ids):
            raise ValueError("Motion references missing, repeated, or multiply assigned instances")
        start, end = raw_step.get("start"), raw_step.get("end")
        if type(start) not in {int, float} or type(end) not in {int, float} or not math.isfinite(start) or not math.isfinite(end) or not 0 <= start < end <= 1:
            raise ValueError("Motion intervals must satisfy 0 <= start < end <= 1")
        assigned.update(step_ids)
        steps.append(MotionStep(str(raw_step.get("label", "Assembly step")),
                                np.asarray([id_index[value] for value in step_ids], dtype=np.int32),
                                _vector(raw_step.get("offset"), "motion offset"), float(start), float(end)))

    exploded_offsets = np.zeros((len(ids), 3))
    for step in steps:
        exploded_offsets[step.indices] = step.offset
    corners = np.concatenate(instance_corners)
    exploded = np.concatenate([value + exploded_offsets[index] for index, value in enumerate(instance_corners)])
    fit_corners = np.concatenate((corners, exploded))
    right, up, forward = camera_basis()
    world_center = (fit_corners.min(axis=0) + fit_corners.max(axis=0)) / 2
    centered_corners = fit_corners - world_center
    projected_corners = np.column_stack((centered_corners @ right, centered_corners @ up))
    projected_min, projected_max = projected_corners.min(axis=0), projected_corners.max(axis=0)
    size = projected_max - projected_min
    if not np.isfinite(size).all() or np.max(size) <= 0:
        raise ValueError("Scene has no finite visible extent")
    model_top, model_bottom = 80, height - 66
    available = np.asarray((width - 64, model_bottom - model_top), dtype=np.float64)
    if np.min(available) <= 0:
        raise ValueError("Video dimensions leave no model viewport")
    scale = float(np.min(available / np.maximum(size, 1e-12)))
    projection_center = (projected_min + projected_max) / 2
    points = np.concatenate(world_points) - world_center
    raw_xy = np.stack((points @ right, points @ up), axis=2)
    raw_xy = (raw_xy - projection_center) * scale
    raw_xy[:, :, 1] *= -1
    raw_xy += np.asarray((width / 2, (model_top + model_bottom) / 2))
    depths = (points @ forward) * scale
    warnings = [str(value) for value in scene.get("warnings", [])]
    warnings.append("Illustrative explode/assemble sequence; no collision or manufacturing validation")
    if status == "partial":
        warnings.append("Partial source geometry; the final frame is not evidence of a complete assembly")
    if display_mode == "wireframe":
        warnings.append("All supplied source CAD edge segments are drawn; wireframe is not a complete surface preview")
    case = scene.get("case", {})
    if not isinstance(case, dict):
        raise ValueError("case metadata must be an object")
    case_id = str(scene.get("case_id") or case.get("id") or scene.get("id") or "assembly")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,96}", case_id):
        raise ValueError("case_id must be a safe local filename identifier")
    return PreparedScene(
        title=str(scene.get("title") or case.get("title") or case_id), case_id=case_id, scene_status=status,
        display_mode=display_mode,
        warnings=list(dict.fromkeys(warnings)), instance_ids=ids, instance_names=names,
        points=raw_xy.astype(np.float32), depths=depths.astype(np.float32),
        face_instances=np.concatenate(face_instances), colors=np.concatenate(colors), steps=steps, motion=motion,
        right=right, up=up, forward=forward, scale=scale,
        fit_bounds={"min": fit_corners.min(axis=0).tolist(), "max": fit_corners.max(axis=0).tolist(),
                    "projected_min": projected_min.tolist(), "projected_max": projected_max.tolist()},
        width=width, height=height, unique_triangles=unique_triangles,
        expanded_triangles=expanded_triangles,
        unique_segments=unique_segments, expanded_segments=expanded_segments,
        animated_instance_count=int(np.count_nonzero(np.linalg.norm(exploded_offsets, axis=1))),
    )


def _rasterize_impl(image, zbuffer, points, depths, face_instances, offsets_xy, offsets_z, colors):
    height, width = zbuffer.shape
    for triangle in range(points.shape[0]):
        instance = face_instances[triangle]
        dx, dy = offsets_xy[instance, 0], offsets_xy[instance, 1]
        x0, y0 = points[triangle, 0, 0] + dx, points[triangle, 0, 1] + dy
        x1, y1 = points[triangle, 1, 0] + dx, points[triangle, 1, 1] + dy
        x2, y2 = points[triangle, 2, 0] + dx, points[triangle, 2, 1] + dy
        area = (x1 - x0) * (y2 - y0) - (y1 - y0) * (x2 - x0)
        if area == 0:
            continue
        min_x = max(0, int(math.floor(min(x0, x1, x2))))
        max_x = min(width - 1, int(math.ceil(max(x0, x1, x2))))
        min_y = max(0, int(math.floor(min(y0, y1, y2))))
        max_y = min(height - 1, int(math.ceil(max(y0, y1, y2))))
        inverse_area = 1.0 / area
        dz = offsets_z[instance]
        for y in range(min_y, max_y + 1):
            py = y + 0.5
            for x in range(min_x, max_x + 1):
                px = x + 0.5
                a = ((x1 - px) * (y2 - py) - (y1 - py) * (x2 - px)) * inverse_area
                b = ((x2 - px) * (y0 - py) - (y2 - py) * (x0 - px)) * inverse_area
                c = 1.0 - a - b
                if a >= -1e-6 and b >= -1e-6 and c >= -1e-6:
                    z = a * depths[triangle, 0] + b * depths[triangle, 1] + c * depths[triangle, 2] + dz
                    if z > zbuffer[y, x]:
                        zbuffer[y, x] = z
                        image[y, x, 0] = colors[triangle, 0]
                        image[y, x, 1] = colors[triangle, 1]
                        image[y, x, 2] = colors[triangle, 2]


_rasterize = njit(cache=False)(_rasterize_impl) if njit else _rasterize_impl


def _rasterize_lines_impl(image, zbuffer, points, depths, face_instances, offsets_xy, offsets_z, colors):
    height, width = zbuffer.shape
    for segment in range(points.shape[0]):
        instance = face_instances[segment]
        dx, dy = offsets_xy[instance, 0], offsets_xy[instance, 1]
        x0, y0 = points[segment, 0, 0] + dx, points[segment, 0, 1] + dy
        x1, y1 = points[segment, 1, 0] + dx, points[segment, 1, 1] + dy
        dz = offsets_z[instance]
        steps = max(1, int(math.ceil(max(abs(x1 - x0), abs(y1 - y0)))))
        for step in range(steps + 1):
            fraction = step / steps
            x = int(math.floor(x0 + (x1 - x0) * fraction + 0.5))
            y = int(math.floor(y0 + (y1 - y0) * fraction + 0.5))
            if 0 <= x < width and 0 <= y < height:
                z = depths[segment, 0] * (1 - fraction) + depths[segment, 1] * fraction + dz
                if z >= zbuffer[y, x]:
                    zbuffer[y, x] = z
                    image[y, x, 0] = colors[segment, 0]
                    image[y, x, 1] = colors[segment, 1]
                    image[y, x, 2] = colors[segment, 2]


_rasterize_lines = njit(cache=False)(_rasterize_lines_impl) if njit else _rasterize_lines_impl


def _font(size):
    for path in ("/System/Library/Fonts/PingFang.ttc", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"):
        if Path(path).is_file():
            return ImageFont.truetype(path, size)
    return ImageFont.load_default(size=size)


def make_background(width, height):
    top, bottom = np.asarray((242, 246, 240)), np.asarray((226, 237, 229))
    gradient = np.linspace(0, 1, height)[:, None, None]
    pixels = np.broadcast_to(top[None, None, :] * (1 - gradient) + bottom[None, None, :] * gradient,
                             (height, width, 3)).astype(np.uint8).copy()
    image = Image.fromarray(pixels)
    draw = ImageDraw.Draw(image)
    for x in range(24, width, 44):
        draw.line((x, 80, x, height - 66), fill=(217, 229, 219), width=1)
    for y in range(84, height - 66, 44):
        draw.line((24, y, width - 24, y), fill=(217, 229, 219), width=1)
    draw.rectangle((0, 0, width, 72), fill=(242, 246, 240))
    draw.rectangle((0, height - 62, width, height), fill=(242, 246, 240))
    return np.asarray(image).copy()


def _fit_text(draw, text, font, width):
    if draw.textlength(text, font=font) <= width:
        return text
    while text and draw.textlength(text + "...", font=font) > width:
        text = text[:-1]
    return text + "..."


def render_frame(prepared, seconds, duration=18.0, background=None):
    phase, progress, spread = timeline_state(seconds, duration)
    _, active, label = motion_offsets(prepared, progress, spread)
    source_offsets = offsets_at_time(prepared.motion, seconds * 18 / duration)
    offsets = np.asarray([source_offsets.get(identifier, [0, 0, 0]) for identifier in prepared.instance_ids], dtype=np.float64)
    offsets[offsets == 0] = 0.0
    offsets_xy = np.column_stack((offsets @ prepared.right, -(offsets @ prepared.up))) * prepared.scale
    offsets_z = (offsets @ prepared.forward) * prepared.scale
    colors = prepared.colors.copy()
    active_faces = active[prepared.face_instances]
    colors[active_faces] = np.clip(colors[active_faces].astype(np.float64) * 0.87 + 255 * 0.13, 0, 255).astype(np.uint8)
    pixels = (background if background is not None else make_background(prepared.width, prepared.height)).copy()
    zbuffer = np.full((prepared.height, prepared.width), -np.inf, dtype=np.float32)
    rasterize = _rasterize_lines if prepared.display_mode == "wireframe" else _rasterize
    rasterize(pixels, zbuffer, prepared.points, prepared.depths, prepared.face_instances,
              offsets_xy.astype(np.float32), offsets_z.astype(np.float32), colors)
    image = Image.fromarray(pixels)
    draw = ImageDraw.Draw(image)
    heading, small = _font(21), _font(13)
    draw.text((24, 12), _fit_text(draw, prepared.title, heading, prepared.width - 48), font=heading, fill=(36, 72, 72))
    primitive_description = f"{prepared.expanded_segments:,} CAD edge segments" if prepared.display_mode == "wireframe" else f"{prepared.expanded_triangles:,} display triangles"
    subtitle = f"{len(prepared.instance_ids)} source geometry groups | " + primitive_description
    draw.text((24, 44), _fit_text(draw, subtitle, small, prepared.width - 48), font=small, fill=(84, 108, 101))
    warning = "SOURCE WIREFRAME / NOT COLLISION VALIDATED" if prepared.display_mode == "wireframe" else "PARTIAL SOURCE DISPLAY / NOT COLLISION VALIDATED" if prepared.scene_status == "partial" else "ILLUSTRATIVE / NOT COLLISION VALIDATED"
    draw.text((24, prepared.height - 54), _fit_text(draw, warning, small, prepared.width - 48), font=small, fill=(153, 84, 53))
    current = phase + (" - " + label if phase.startswith("Assembling") else "")
    draw.text((24, prepared.height - 34), _fit_text(draw, current, small, prepared.width - 110), font=small, fill=(36, 72, 72))
    stamp = f"{seconds:04.1f}s"
    draw.text((prepared.width - 78, prepared.height - 34), stamp, font=small, fill=(84, 108, 101))
    return image, offsets


def verify_video(path, ffprobe, width, height, fps, frame_count):
    command = [str(ffprobe), "-v", "error", "-select_streams", "v:0", "-count_frames",
               "-show_entries", "stream=codec_name,width,height,pix_fmt,avg_frame_rate,nb_frames,nb_read_frames,duration:format=duration",
               "-of", "json", str(path)]
    result = subprocess.run(command, capture_output=True, text=True, timeout=60, check=False)
    if result.returncode:
        raise RuntimeError("ffprobe failed: " + result.stderr[-1200:])
    data = json.loads(result.stdout)
    streams = data.get("streams", [])
    if len(streams) != 1:
        raise RuntimeError("Encoded clip does not contain exactly one video stream")
    stream = streams[0]
    actual_frames = int(stream.get("nb_read_frames", stream.get("nb_frames", 0)))
    numerator, denominator = stream.get("avg_frame_rate", "0/1").split("/")
    actual_fps = float(numerator) / float(denominator)
    seconds = float(data.get("format", {}).get("duration", stream.get("duration", 0)))
    if (stream.get("codec_name") != "h264" or stream.get("pix_fmt") != "yuv420p" or
            stream.get("width") != width or stream.get("height") != height or
            actual_frames != frame_count or abs(actual_fps - fps) > 1e-6 or
            not math.isfinite(seconds) or abs(seconds - frame_count / fps) > 1 / fps + 0.002):
        raise RuntimeError("Encoded video does not match its requested geometry or timing")
    return {"codec": "h264", "pixel_format": "yuv420p", "width": width, "height": height,
            "fps": actual_fps, "frame_count": actual_frames, "duration_seconds": seconds}


def encode_frames(frames, output, ffmpeg, log_path, width, height, fps, timeout):
    command = [str(ffmpeg), "-hide_banner", "-loglevel", "error", "-f", "rawvideo", "-pixel_format", "rgb24",
               "-video_size", f"{width}x{height}", "-framerate", str(fps), "-i", "pipe:0", "-an",
               "-c:v", "libx264", "-preset", "veryfast", "-crf", "24", "-pix_fmt", "yuv420p",
               "-movflags", "+faststart", "-y", str(output)]
    expired = threading.Event()
    with Path(log_path).open("wb") as log:
        process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                   stderr=log, start_new_session=True)

        def expire():
            expired.set()
            try:
                process.kill()
            except ProcessLookupError:
                pass

        timer = threading.Timer(timeout, expire)
        timer.daemon = True
        timer.start()
        try:
            written = 0
            for frame in frames:
                if expired.is_set():
                    raise TimeoutError("Assembly video encoding exceeded its timeout")
                if not isinstance(frame, np.ndarray) or frame.shape != (height, width, 3) or frame.dtype != np.uint8:
                    raise ValueError("Encoded frames must be complete RGB uint8 images of the requested dimensions")
                process.stdin.write(frame.tobytes())
                written += 1
            process.stdin.close()
            result = process.wait(timeout=timeout)
            if expired.is_set():
                raise TimeoutError("Assembly video encoding exceeded its timeout")
            if result:
                raise RuntimeError("ffmpeg exited " + str(result))
            return written
        except BaseException:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=5)
            raise
        finally:
            timer.cancel()
            if not process.stdin.closed:
                try:
                    process.stdin.close()
                except BrokenPipeError:
                    pass


def _safe_output(path, source, directory, replace):
    if path.is_symlink() or not path.resolve().is_relative_to(directory):
        raise ValueError("Output must stay inside its directory and cannot be a symlink")
    if path.resolve() == source or (path.is_file() and source.is_file() and path.samefile(source)):
        raise ValueError("Video output cannot overwrite its source scene")
    if path.exists() and not replace:
        raise FileExistsError("Generated output already exists; use --replace explicitly: " + str(path))


def render_video(scene_path, output_dir, width=768, height=432, fps=12, duration=18.0,
                 ffmpeg=None, timeout=300.0, replace=False):
    validate_settings(width, height, fps, duration, timeout)
    scene_path = Path(scene_path).resolve(strict=True)
    scene = load_scene(scene_path)
    source_hash = digest_file(scene_path)
    prepared = prepare_scene(scene, width, height)
    ffmpeg = Path(ffmpeg or shutil.which("ffmpeg") or "")
    ffprobe = ffmpeg.parent / "ffprobe"
    if not ffmpeg.is_file() or not ffprobe.is_file():
        raise ValueError("A local ffmpeg and ffprobe installation is required")
    output_dir = Path(output_dir).resolve()
    output_paths = {"video": output_dir / "animation.mp4", "poster": output_dir / "poster.jpg",
                    "exploded": output_dir / "exploded.jpg", "receipt": output_dir / "receipt.json"}
    for output in output_paths.values():
        _safe_output(output, scene_path, output_dir, replace)
    output_dir.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    frame_count = round(duration * fps)
    frame_hashes, offset_hashes = {}, {}
    change_stats = {"previous": None, "changed_frames": 0, "states": set(), "frames": set()}
    background = make_background(width, height)
    sample_indices = {0, min(frame_count - 1, round(frame_count * 2 / 9)), frame_count // 2, frame_count - 1}

    with tempfile.TemporaryDirectory(prefix=".assembly-video-", dir=output_dir) as temporary:
        temporary = Path(temporary)
        temp_video = temporary / "clip.mp4"
        temp_poster = temporary / "poster.jpg"
        temp_exploded = temporary / "exploded.jpg"

        def frames():
            for index in range(frame_count):
                if time.monotonic() - started > timeout:
                    raise TimeoutError("Assembly video rendering exceeded its timeout")
                seconds = duration if index == frame_count - 1 else index / fps
                image, offsets = render_frame(prepared, seconds, duration, background)
                image_hash = hashlib.sha256(image.tobytes()).hexdigest()
                offset_hash = hashlib.sha256(offsets.astype("<f8").tobytes()).hexdigest()
                change_stats["frames"].add(image_hash)
                change_stats["states"].add(offset_hash)
                if change_stats["previous"] is not None and change_stats["previous"] != offset_hash:
                    change_stats["changed_frames"] += 1
                change_stats["previous"] = offset_hash
                if index in sample_indices:
                    frame_hashes[str(index)] = image_hash
                    offset_hashes[str(index)] = offset_hash
                yield np.asarray(image)

        written = encode_frames(frames(), temp_video, ffmpeg, temporary / "encoder.log", width, height, fps, timeout)
        if written != frame_count:
            raise RuntimeError("Renderer did not write every requested frame")
        video_info = verify_video(temp_video, ffprobe, width, height, fps, frame_count)
        final, _ = render_frame(prepared, 0.0, duration, background)
        final.save(temp_poster, format="JPEG", quality=92)
        exploded, _ = render_frame(prepared, duration * 2 / 9, duration, background)
        exploded.save(temp_exploded, format="JPEG", quality=92)
        if digest_file(scene_path) != source_hash:
            raise ValueError("Source scene changed during rendering; outputs were not published")
        receipt = {
            "schema_version": 1, "case_id": prepared.case_id, "title": prepared.title,
            "scene_status": prepared.scene_status, "display_mode": prepared.display_mode,
            "scene_path": str(scene_path), "scene_sha256": source_hash,
            "scene_file_sha256": source_hash,
            "source_sha256": scene.get("source", {}).get("sha256"),
            "renderer": "numba-orthographic-zbuffer" if njit else "python-orthographic-zbuffer",
            "renderer_code_sha256": digest_file(Path(__file__)),
            "projection": {"azimuth_degrees": math.degrees(CAMERA_AZIMUTH),
                           "elevation_degrees": math.degrees(CAMERA_ELEVATION), "fit_bounds": prepared.fit_bounds},
            "motion": {"kind": "illustrative_explode_assemble", "collision_checked": False,
                       "animated_instance_count": prepared.animated_instance_count,
                       "step_count": len(prepared.steps), "geometry_motion_observed": len(set(offset_hashes.values())) > 1},
            "source_geometry": {"mesh_count": len(scene["meshes"]), "instance_count": len(prepared.instance_ids),
                                "unique_triangles": prepared.unique_triangles,
                                "rendered_triangles_per_frame": prepared.expanded_triangles,
                                "unique_segments": prepared.unique_segments,
                                "rendered_segments_per_frame": prepared.expanded_segments},
            "video": {**video_info, "path": str(output_paths["video"]), "bytes": temp_video.stat().st_size,
                      "sha256": digest_file(temp_video)},
            "poster": {"path": str(output_paths["poster"]), "bytes": temp_poster.stat().st_size,
                       "sha256": digest_file(temp_poster)},
            "exploded": {"path": str(output_paths["exploded"]), "bytes": temp_exploded.stat().st_size,
                         "sha256": digest_file(temp_exploded)},
            "sample_frame_sha256": frame_hashes, "sample_offset_sha256": offset_hashes,
            "changed_frames": change_stats["changed_frames"],
            "unique_frame_hashes": len(change_stats["frames"]),
            "unique_geometry_offset_states": len(change_stats["states"]),
            "displayed_instance_count": len(prepared.instance_ids),
            "triangle_count": prepared.expanded_triangles, "segment_count": prepared.expanded_segments,
            "video_sha256": digest_file(temp_video), "poster_sha256": digest_file(temp_poster),
            **video_info,
            "elapsed_seconds": round(time.monotonic() - started, 3), "warnings": prepared.warnings,
        }
        for output in output_paths.values():
            _safe_output(output, scene_path, output_dir, replace)
        temp_video.replace(output_paths["video"])
        temp_poster.replace(output_paths["poster"])
        temp_exploded.replace(output_paths["exploded"])
        output_paths["receipt"].write_text(json.dumps(receipt, ensure_ascii=True, allow_nan=False, indent=2) + "\n", encoding="utf-8")
    return receipt


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scene", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--width", type=int, default=768)
    parser.add_argument("--height", type=int, default=432)
    parser.add_argument("--fps", type=int, default=12)
    parser.add_argument("--duration", type=float, default=18)
    parser.add_argument("--timeout", type=float, default=300)
    parser.add_argument("--ffmpeg", type=Path)
    parser.add_argument("--replace", action="store_true")
    args = parser.parse_args(argv)
    try:
        receipt = render_video(args.scene, args.output_dir, args.width, args.height, args.fps,
                               args.duration, args.ffmpeg, args.timeout, args.replace)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        parser.exit(1, str(error)[:1500] + "\n")
    print(json.dumps(receipt, ensure_ascii=True, allow_nan=False, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
