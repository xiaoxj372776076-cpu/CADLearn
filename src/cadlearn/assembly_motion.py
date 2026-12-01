"""Deterministic display motions, not collision-checked assembly planning."""

from __future__ import annotations

from collections import defaultdict
import math

import numpy as np


MAX_INSTANCES = 3000
MAX_STEPS = 24


def _vector(value, name):
    result = np.asarray(value, dtype=np.float64)
    if result.shape != (3,) or not np.isfinite(result).all():
        raise ValueError(name + " must contain three finite coordinates")
    return result


def checked_bounds(value):
    if not isinstance(value, dict):
        raise ValueError("Missing geometric bounds")
    low, high = _vector(value.get("min"), "min"), _vector(value.get("max"), "max")
    if np.any(high < low) or not np.any(high > low):
        raise ValueError("Bounds must have a positive geometric extent")
    return low, high


def instance_bounds(instance, meshes):
    transform = np.asarray(instance.get("transform"), dtype=np.float64)
    if transform.shape != (4, 4) or not np.isfinite(transform).all():
        raise ValueError("Instance transform must be a finite 4x4 matrix")
    if not np.allclose(transform[3], [0, 0, 0, 1], rtol=0, atol=1e-10):
        raise ValueError("Instance transform must be affine")
    rotation = transform[:3, :3]
    if not np.allclose(rotation.T @ rotation, np.eye(3), rtol=0, atol=1e-7):
        raise ValueError("Display motion requires rigid instance transforms")
    if not math.isclose(float(np.linalg.det(rotation)), 1.0, rel_tol=0, abs_tol=1e-7):
        raise ValueError("Instance transform must preserve orientation")
    if instance.get("bounds"):
        return checked_bounds(instance["bounds"])
    mesh = meshes.get(instance.get("mesh_id"))
    if mesh is None:
        raise ValueError("Instance references an unknown mesh")
    low, high = checked_bounds(mesh.get("bounds"))
    corners = np.asarray([[x, y, z] for x in (low[0], high[0])
                          for y in (low[1], high[1]) for z in (low[2], high[2])])
    world = corners @ rotation.T + transform[:3, 3]
    return world.min(axis=0), world.max(axis=0)


def make_motion(scene, max_steps=18):
    """Keep every source instance; group long sequences only for presentation."""
    if type(max_steps) is not int or not 2 <= max_steps <= MAX_STEPS:
        raise ValueError("max_steps must be between 2 and 24")
    instances = scene.get("instances")
    if not isinstance(instances, list) or not 2 <= len(instances) <= MAX_INSTANCES:
        raise ValueError("Motion requires 2..3000 actual geometric instances")
    meshes = {mesh["id"]: mesh for mesh in scene.get("meshes", [])}
    if len(meshes) != len(scene.get("meshes", [])) or not meshes:
        raise ValueError("Meshes need unique identifiers")
    low, high = checked_bounds(scene.get("bounds"))
    center = (low + high) / 2
    extent = float(np.max(high - low))
    seen, rows = set(), []
    for instance in instances:
        identifier = instance.get("id")
        if not isinstance(identifier, str) or not identifier or identifier in seen:
            raise ValueError("Instances need unique identifiers")
        if instance.get("mesh_id") not in meshes:
            raise ValueError("Instance references an unknown mesh")
        seen.add(identifier)
        bounds = instance_bounds(instance, meshes)
        rows.append({"instance": instance, "low": bounds[0], "high": bounds[1],
                     "center": (bounds[0] + bounds[1]) / 2,
                     "size": float(np.linalg.norm(bounds[1] - bounds[0]))})
    reference = max(rows, key=lambda row: (row["size"], row["instance"]["id"]))
    remaining = [row for row in rows if row is not reference]
    spatial_key = lambda row: (*row["center"][[2, 1, 0]].tolist(), row["instance"]["id"])
    remaining.sort(key=spatial_key)
    groups = []
    basis = "source_instances"
    if len(rows) <= max_steps:
        groups = [[row] for row in remaining]
    else:
        parents = defaultdict(list)
        for row in remaining:
            parents[str(row["instance"].get("group") or "root")].append(row)
        if 2 <= len(parents) < max_steps and max(map(len, parents.values())) <= len(remaining) * .7:
            groups = sorted(parents.values(), key=lambda group: spatial_key(group[0]))
            basis = "source_parent_display_groups"
        else:
            chunk_size = math.ceil(len(remaining) / (max_steps - 1))
            groups = [remaining[index:index + chunk_size] for index in range(0, len(remaining), chunk_size)]
            basis = "spatial_display_batches_not_subassemblies"
    groups.insert(0, [reference])
    steps, exploded_low, exploded_high = [], low.copy(), high.copy()
    for index, group in enumerate(groups):
        if index == 0:
            offset = np.zeros(3)
        else:
            group_center = np.mean([row["center"] for row in group], axis=0)
            direction = group_center - center
            if np.linalg.norm(direction) < extent * .03:
                angle = index * math.pi * (3 - math.sqrt(5))
                direction = np.asarray([math.cos(angle), math.sin(angle), .5])
            direction /= np.linalg.norm(direction)
            offset = direction * extent * (.58 + .14 * ((index - 1) % 3))
        identifiers = [row["instance"]["id"] for row in group]
        names = [str(row["instance"].get("name") or row["instance"]["id"]) for row in group]
        label = names[0] if len(names) == 1 else f"Display batch {index}: {len(names)} source instances"
        if index == 0:
            label = "Fixed display reference: " + label
        steps.append({"index": index, "label": label, "instance_ids": identifiers,
                      "names": names, "offset": offset.tolist(),
                      "start": index / len(groups), "end": (index + 1) / len(groups),
                      "fixed_reference": index == 0,
                      "grouping": basis if len(group) > 1 else "source_instance"})
        for row in group:
            exploded_low = np.minimum(exploded_low, row["low"] + offset)
            exploded_high = np.maximum(exploded_high, row["high"] + offset)
    return {
        "kind": "illustrative_explode_assemble", "duration_seconds": 18,
        "collision_checked": False, "tool_access_checked": False,
        "independent_part_registration": "not_attempted",
        "sequence_basis": basis, "steps": steps,
        "bounds": {"min": exploded_low.tolist(), "max": exploded_high.tolist(),
                   "size": (exploded_high - exploded_low).tolist()},
        "phases": [{"kind": "final", "start_seconds": 0, "end_seconds": 2},
                   {"kind": "explode", "start_seconds": 2, "end_seconds": 4},
                   {"kind": "assemble", "start_seconds": 4, "end_seconds": 16},
                   {"kind": "final", "start_seconds": 16, "end_seconds": 18}],
        "warning": "Display offsets and order are illustrative. Final poses come from the source STEP; collision, fit, tooling and independent-file registration are not validated.",
    }


def smoothstep(value):
    value = min(1.0, max(0.0, float(value)))
    return value * value * (3 - 2 * value)


def assembly_progress(seconds):
    seconds = min(18.0, max(0.0, float(seconds)))
    if seconds < 2 or seconds >= 16:
        return 1.0
    if seconds < 4:
        return 1.0 - (seconds - 2) / 2
    return (seconds - 4) / 12


def offsets_at(motion, progress):
    if not math.isfinite(progress):
        raise ValueError("Progress must be finite")
    result = {}
    for step in motion["steps"]:
        fraction = smoothstep((progress - step["start"]) / (step["end"] - step["start"]))
        offset = np.asarray(step["offset"], dtype=np.float64) * (1 - fraction)
        for identifier in step["instance_ids"]:
            if identifier in result:
                raise ValueError("An instance appears in multiple motion steps")
            result[identifier] = offset.tolist()
    return result


def offsets_at_time(motion, seconds):
    if not math.isfinite(seconds):
        raise ValueError("Time must be finite")
    if 2 <= seconds < 4:
        fraction = smoothstep((seconds - 2) / 2)
        return {identifier: (np.asarray(step["offset"]) * fraction).tolist()
                for step in motion["steps"] for identifier in step["instance_ids"]}
    return offsets_at(motion, assembly_progress(seconds))
