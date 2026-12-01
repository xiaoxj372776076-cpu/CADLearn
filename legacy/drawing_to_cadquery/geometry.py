"""Rigid registration and explicitly scoped CAD comparison metrics."""

from __future__ import annotations

import itertools
import math
import time

import cadquery as cq
import numpy as np
from scipy.spatial import cKDTree


def bounds(shape: cq.Shape) -> dict:
    from OCP.Bnd import Bnd_Box
    from OCP.BRepBndLib import BRepBndLib

    # Mesh deflection must not inflate dimensions after an STL export.
    box = Bnd_Box()
    BRepBndLib.AddOptimal_s(shape.wrapped, box, False, False)
    values = box.Get()
    low = np.array(values[:3], dtype=float)
    high = np.array(values[3:], dtype=float)
    return {"min": low.tolist(), "max": high.tolist(), "size": (high - low).tolist()}


def shape_statistics(shape: cq.Shape) -> dict:
    solids = shape.Solids()
    volumes = [float(solid.Volume()) for solid in solids]
    return {
        "solids": len(solids),
        "faces": len(shape.Faces()),
        "valid": bool(shape.isValid()),
        "bounds_mm": bounds(shape),
        "sum_of_solid_volumes_mm3": sum(volumes),
        "individual_solid_volumes_mm3": volumes,
        "volume_scope": "Sum of component solids, not the material union of overlapping assemblies.",
    }


def surface_mesh(shape: cq.Shape, tolerance: float) -> tuple[np.ndarray, np.ndarray]:
    vertices, triangles = shape.tessellate(tolerance, 0.15)
    points = np.array([(v.x, v.y, v.z) for v in vertices], dtype=float)
    indices = np.asarray(triangles, dtype=np.int64)
    if not len(points) or not len(indices):
        raise ValueError("shape has no tessellated surface")
    return points, indices


def sample_mesh(vertices: np.ndarray, triangles: np.ndarray, count: int, seed: int) -> np.ndarray:
    if count < 1:
        raise ValueError("sample count must be positive")
    corners = vertices[triangles]
    areas = np.linalg.norm(np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0]), axis=1) / 2
    total = float(areas.sum())
    if not math.isfinite(total) or total <= 0:
        raise ValueError("mesh has no finite positive area")
    generator = np.random.default_rng(seed)
    chosen = corners[generator.choice(len(corners), count, p=areas / total)]
    u = np.sqrt(generator.random(count))[:, None]
    v = generator.random(count)[:, None]
    return (1 - u) * chosen[:, 0] + u * (1 - v) * chosen[:, 1] + u * v * chosen[:, 2]


def axis_rotations() -> list[np.ndarray]:
    rotations = []
    for permutation in itertools.permutations(range(3)):
        for signs in itertools.product((-1, 1), repeat=3):
            rotation = np.zeros((3, 3))
            for row, column in enumerate(permutation):
                rotation[row, column] = signs[row]
            if np.linalg.det(rotation) > 0:
                rotations.append(rotation)
    return rotations


def rigid_fit(source: np.ndarray, target: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    if source.shape != target.shape or source.ndim != 2 or source.shape[1] != 3:
        raise ValueError("paired point arrays must have shape (n, 3)")
    source_center = source.mean(axis=0)
    target_center = target.mean(axis=0)
    left, _, right = np.linalg.svd((source - source_center).T @ (target - target_center))
    rotation = right.T @ left.T
    if np.linalg.det(rotation) < 0:
        right[-1] *= -1
        rotation = right.T @ left.T
    return rotation, target_center - rotation @ source_center


def _symmetric_score(source: np.ndarray, target: np.ndarray, target_tree: cKDTree) -> float:
    forward = target_tree.query(source, workers=1)[0]
    backward = cKDTree(source).query(target, workers=1)[0]
    return float((np.mean(forward ** 2) + np.mean(backward ** 2)) / 2)


def register_rigid(source: np.ndarray, target: np.ndarray, iterations: int = 15) -> dict:
    """Find an evaluation pose only; dimensions are never scaled or refitted."""
    if len(source) < 4 or len(target) < 4:
        raise ValueError("registration requires at least four points per shape")
    target_tree = cKDTree(target)
    target_center = (target.min(axis=0) + target.max(axis=0)) / 2
    target_size = np.ptp(target, axis=0)
    denominator = np.maximum(target_size, 1.0)
    candidates = []
    # Local Z roll candidates cover common bolt-circle phases before rigid ICP.
    for axes in axis_rotations():
        for angle in (0, 15, 30, 45, 60, 75):
            radians = math.radians(angle)
            roll = np.array([[math.cos(radians), -math.sin(radians), 0],
                             [math.sin(radians), math.cos(radians), 0], [0, 0, 1]])
            rotation = axes @ roll
            rotated = source @ rotation.T
            center = (rotated.min(axis=0) + rotated.max(axis=0)) / 2
            translation = target_center - center
            size_error = float(np.mean(((np.ptp(rotated, axis=0) - target_size) / denominator) ** 2))
            candidates.append((size_error, rotation, translation))
    candidates.sort(key=lambda item: item[0])
    scored = []
    size_margin = candidates[0][0] + 0.0004
    # A near-circular envelope has many equivalent poses; noisy sample bounds
    # must not prune the correct bolt-circle phase before surface scoring.
    for size_error, rotation, translation in candidates:
        if size_error > size_margin and len(scored) >= 20:
            continue
        transformed = source @ rotation.T + translation
        scored.append((_symmetric_score(transformed, target, target_tree), rotation, translation))
    scored.sort(key=lambda item: item[0])
    solutions = []
    for original_score, initial_rotation, initial_translation in scored[:4]:
        rotation = initial_rotation.copy()
        translation = initial_translation.copy()
        previous = original_score
        best = (original_score, rotation.copy(), translation.copy())
        for _ in range(iterations):
            transformed = source @ rotation.T + translation
            distances, indices = target_tree.query(transformed, workers=1)
            keep = distances <= np.quantile(distances, 0.85)
            delta_rotation, delta_translation = rigid_fit(transformed[keep], target[indices[keep]])
            rotation = delta_rotation @ rotation
            translation = delta_rotation @ translation + delta_translation
            transformed = source @ rotation.T + translation
            score = _symmetric_score(transformed, target, target_tree)
            if score < best[0]:
                best = (score, rotation.copy(), translation.copy())
            if abs(previous - score) < 1e-9:
                break
            previous = score
        solutions.append(best)
    score, rotation, translation = min(solutions, key=lambda item: item[0])
    return {
        "rotation": rotation.tolist(),
        "translation_mm": translation.tolist(),
        "determinant": float(np.linalg.det(rotation)),
        "scale": 1.0,
        "reflection_allowed": False,
        "method": "Right-handed axis/roll initialization, bounding-center translation, trimmed rigid ICP.",
        "sampled_surface_squared_score_mm2": score,
        "source_samples": len(source),
        "target_samples": len(target),
        "scope": "Reference geometry is used for evaluation pose only, not to construct or tune the builder.",
    }


def transform_shape(shape: cq.Shape, registration: dict) -> cq.Shape:
    from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
    from OCP.gp import gp_Trsf

    rotation = np.asarray(registration["rotation"])
    if not np.allclose(rotation.T @ rotation, np.eye(3), atol=1e-7, rtol=0) or not math.isclose(np.linalg.det(rotation), 1, abs_tol=1e-7):
        raise ValueError("only proper rigid rotations are allowed")
    if registration.get("scale", 1) != 1:
        raise ValueError("scaling is prohibited")
    coefficients = np.column_stack((rotation, registration["translation_mm"]))
    transform = gp_Trsf()
    transform.SetValues(*[float(value) for value in coefficients.flat])
    operation = BRepBuilderAPI_Transform(shape.wrapped, transform, True)
    if not operation.IsDone():
        raise RuntimeError("OCCT rigid transform failed")
    return cq.Shape.cast(operation.Shape())


def sampled_surface_distances(source: np.ndarray, target: np.ndarray, registration: dict) -> dict:
    aligned = source @ np.asarray(registration["rotation"]).T + np.asarray(registration["translation_mm"])
    forward = cKDTree(target).query(aligned, workers=1)[0]
    backward = cKDTree(aligned).query(target, workers=1)[0]
    diagonal = float(np.linalg.norm(np.ptp(target, axis=0)))
    return {
        "mean_bidirectional_nn_mm": float((forward.mean() + backward.mean()) / 2),
        "rms_bidirectional_nn_mm": float(np.sqrt((np.mean(forward ** 2) + np.mean(backward ** 2)) / 2)),
        "worst_direction_p95_nn_mm": float(max(np.quantile(forward, 0.95), np.quantile(backward, 0.95))),
        "reference_diagonal_mm": diagonal,
        "scope": "Area-weighted mesh samples and nearest sampled points, not exact point-to-surface distances or Hausdorff distance. Includes component surfaces of assemblies.",
    }


def exact_single_solid_iou(source: cq.Shape, target: cq.Shape) -> dict:
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
    from OCP.TopTools import TopTools_ListOfShape

    if len(source.Solids()) != 1 or len(target.Solids()) != 1:
        raise ValueError("exact metric is restricted to single-solid inputs")
    if not source.isValid() or not target.isValid():
        raise ValueError("exact metric requires valid shapes")
    source_volume = float(source.Solids()[0].Volume())
    target_volume = float(target.Solids()[0].Volume())
    if min(source_volume, target_volume) <= 0:
        raise ValueError("exact metric requires positive solid volumes")
    arguments = TopTools_ListOfShape()
    arguments.Append(source.Solids()[0].wrapped)
    tools = TopTools_ListOfShape()
    tools.Append(target.Solids()[0].wrapped)
    operation = BRepAlgoAPI_Common()
    operation.SetArguments(arguments)
    operation.SetTools(tools)
    operation.SetNonDestructive(True)
    operation.SetFuzzyValue(1e-7)
    operation.Build()
    if not operation.IsDone():
        raise RuntimeError("OCCT common operation failed")
    common_shape = cq.Shape.cast(operation.Shape())
    if not common_shape.isValid():
        raise RuntimeError("OCCT common returned an invalid intersection shape")
    if common_shape.Faces() and not common_shape.Solids():
        raise RuntimeError("OCCT common returned only faces/shells; no reliable intersection volume")
    intersection = sum(float(solid.Volume()) for solid in common_shape.Solids())
    tolerance = max(source_volume, target_volume) * 1e-6
    if intersection < -tolerance or intersection > min(source_volume, target_volume) + tolerance:
        raise ValueError("intersection volume is outside physical bounds")
    intersection = min(max(intersection, 0), source_volume, target_volume)
    if intersection == 0:
        boxes = [bounds(shape) for shape in (source, target)]
        low = np.maximum(boxes[0]["min"], boxes[1]["min"])
        high = np.minimum(boxes[0]["max"], boxes[1]["max"])
        if np.all(high - low > 1e-6):
            probe = np.random.default_rng(65537).uniform(low, high, size=(128, 3))
            if np.any(occupancy_union(source, probe) & occupancy_union(target, probe)):
                raise RuntimeError("Empty Boolean common contradicts independent occupied-point probes")
    union = source_volume + target_volume - intersection
    return {
        "method": "OCCT Boolean common, single-solid material volumes",
        "iou": intersection / union,
        "intersection_mm3": intersection,
        "union_mm3": union,
        "precision": intersection / source_volume,
        "recall": intersection / target_volume,
        "fuzzy_tolerance_mm": 1e-7,
        "approximate": False,
        "pose_scope": "Boolean volume at the estimated rigid pose; registration is not guaranteed globally optimal.",
    }


def occupancy_union(shape: cq.Shape, points: np.ndarray) -> np.ndarray:
    """Classify each point against the OR of component solids, never their sum."""
    from OCP.BRepClass3d import BRepClass3d_SolidClassifier
    from OCP.TopAbs import TopAbs_IN, TopAbs_ON
    from OCP.gp import gp_Pnt

    occupied = np.zeros(len(points), dtype=bool)
    for solid in shape.Solids():
        box = bounds(solid)
        low = np.asarray(box["min"]) - 1e-7
        high = np.asarray(box["max"]) + 1e-7
        candidates = np.flatnonzero(~occupied & np.all(points >= low, axis=1) & np.all(points <= high, axis=1))
        if not len(candidates):
            continue
        classifier = BRepClass3d_SolidClassifier(solid.wrapped)
        for index in candidates:
            x, y, z = points[index]
            classifier.Perform(gp_Pnt(float(x), float(y), float(z)), 1e-7)
            occupied[index] = classifier.State() in (TopAbs_IN, TopAbs_ON)
    return occupied


def voxel_union_iou(source: cq.Shape, target: cq.Shape, resolution: int = 64) -> dict:
    if resolution < 4 or resolution > 128:
        raise ValueError("grid resolution must be between 4 and 128")
    if not source.Solids() or not target.Solids():
        raise ValueError("occupancy requires solid geometry")
    boxes = [bounds(shape) for shape in (source, target)]
    low = np.minimum(boxes[0]["min"], boxes[1]["min"])
    high = np.maximum(boxes[0]["max"], boxes[1]["max"])
    pitch = float(np.max(high - low) / resolution)
    if not math.isfinite(pitch) or pitch <= 0:
        raise ValueError("invalid grid pitch")
    counts = np.maximum(np.ceil((high - low) / pitch).astype(int), 1)
    axes = [low[axis] + pitch * (np.arange(counts[axis]) + 0.5) for axis in range(3)]
    points = np.stack(np.meshgrid(*axes, indexing="ij"), axis=-1).reshape(-1, 3)
    started = time.monotonic()
    source_occupied = occupancy_union(source, points)
    target_occupied = occupancy_union(target, points)
    intersection = int(np.count_nonzero(source_occupied & target_occupied))
    union = int(np.count_nonzero(source_occupied | target_occupied))
    source_count = int(source_occupied.sum())
    target_count = int(target_occupied.sum())
    if not union or not source_count or not target_count:
        raise ValueError("grid misses occupied geometry; use a finer resolution")
    return {
        "method": "Uniform cell-center occupancy; OR over all component solids",
        "iou": intersection / union,
        "precision": intersection / source_count,
        "recall": intersection / target_count,
        "pitch_mm": pitch,
        "grid_shape": counts.tolist(),
        "tested_cells": len(points),
        "intersection_cells": intersection,
        "union_cells": union,
        "reconstructed_union_volume_mm3_estimate": source_count * pitch ** 3,
        "reference_union_volume_mm3_estimate": target_count * pitch ** 3,
        "classification_seconds": round(time.monotonic() - started, 3),
        "approximate": True,
        "scope": "Coarse occupancy comparison, not exact Boolean volume. Thin features below pitch may be missed.",
    }


def sampled_union_iou(source: cq.Shape, target: cq.Shape, count: int = 4096) -> dict:
    """Bounded fallback for Boolean-fragile, expensive threaded reference parts."""
    if count < 128:
        raise ValueError("occupancy sampling requires at least 128 points")
    boxes = [bounds(shape) for shape in (source, target)]
    low = np.minimum(boxes[0]["min"], boxes[1]["min"])
    high = np.maximum(boxes[0]["max"], boxes[1]["max"])
    domain_volume = float(np.prod(high - low))
    if domain_volume <= 0 or not math.isfinite(domain_volume):
        raise ValueError("invalid occupancy sampling bounds")
    points = np.random.default_rng(130363).uniform(low, high, size=(count, 3))
    started = time.monotonic()
    source_occupied = occupancy_union(source, points)
    target_occupied = occupancy_union(target, points)
    intersection = int(np.count_nonzero(source_occupied & target_occupied))
    union = int(np.count_nonzero(source_occupied | target_occupied))
    source_count = int(source_occupied.sum())
    target_count = int(target_occupied.sum())
    if not union or not source_count or not target_count:
        raise ValueError("sampling misses occupied geometry")
    estimate = intersection / union
    z = 1.959963984540054
    divisor = 1 + z ** 2 / union
    center = (estimate + z ** 2 / (2 * union)) / divisor
    half_width = z * math.sqrt(estimate * (1 - estimate) / union + z ** 2 / (4 * union ** 2)) / divisor
    return {
        "method": "Deterministic uniform Monte Carlo occupancy; OR of component solids",
        "iou": estimate,
        "iou_wilson_95_interval": [max(center - half_width, 0), min(center + half_width, 1)],
        "precision": intersection / source_count,
        "recall": intersection / target_count,
        "sampled_points": count,
        "intersection_points": intersection,
        "union_points": union,
        "seed": 130363,
        "reconstructed_union_volume_mm3_estimate": source_count / count * domain_volume,
        "reference_union_volume_mm3_estimate": target_count / count * domain_volume,
        "classification_seconds": round(time.monotonic() - started, 3),
        "approximate": True,
        "scope": "Bounded stochastic fallback, not exact volume. Wilson interval covers sampling uncertainty only, not pose or kernel-classification error.",
    }


def compare_shapes(reconstructed: cq.Shape, reference: cq.Shape, samples: int = 5000, grid_resolution: int = 64) -> tuple[dict, cq.Shape, tuple, tuple]:
    from drawing_to_cadquery.circular_pose import register_circular_part

    reconstructed_statistics = shape_statistics(reconstructed)
    reference_statistics = shape_statistics(reference)
    if not reconstructed_statistics["valid"] or not reconstructed_statistics["solids"]:
        raise ValueError("reconstruction is invalid or has no solid")
    if not reference_statistics["valid"]:
        raise ValueError("reference is invalid; occupancy would not be a reliable validation")
    diagonal = float(np.linalg.norm(reference_statistics["bounds_mm"]["size"]))
    mesh_tolerance = min(max(diagonal / 1500, 0.03), 0.2)
    source_mesh = surface_mesh(reconstructed, mesh_tolerance)
    target_mesh = surface_mesh(reference, mesh_tolerance)
    source_points = sample_mesh(*source_mesh, samples, 104729)
    target_points = sample_mesh(*target_mesh, samples, 130363)
    registration = register_rigid(source_points, target_points)
    if reconstructed_statistics["solids"] == reference_statistics["solids"] == 1:
        circular_pose = register_circular_part(reconstructed, reference)
        if circular_pose is not None:
            candidate_points = source_points @ np.asarray(circular_pose["rotation"]).T + np.asarray(circular_pose["translation_mm"])
            candidate_score = _symmetric_score(candidate_points, target_points, cKDTree(target_points))
            generic_score = registration["sampled_surface_squared_score_mm2"]
            if candidate_score <= generic_score * 1.05 + 1e-10:
                circular_pose["dense_surface_validation_score_mm2"] = candidate_score
                circular_pose["generic_rigid_score_mm2"] = generic_score
                registration = circular_pose
            else:
                registration["analytic_circular_candidate_rejected_score_mm2"] = candidate_score
    aligned = transform_shape(reconstructed, registration)
    aligned_bounds = bounds(aligned)
    reference_size = np.asarray(reference_statistics["bounds_mm"]["size"])
    aligned_size = np.asarray(aligned_bounds["size"])
    unsigned_size_difference = np.abs(aligned_size - reference_size)
    sorted_difference = np.abs(np.sort(reconstructed_statistics["bounds_mm"]["size"]) - np.sort(reference_size))
    overlap = None
    overlap_error = None
    if reconstructed_statistics["solids"] == reference_statistics["solids"] == 1:
        try:
            overlap = exact_single_solid_iou(aligned, reference)
        except Exception as error:
            overlap_error = f"{type(error).__name__}: {error}"
    if overlap is None:
        if reconstructed_statistics["solids"] == reference_statistics["solids"] == 1:
            overlap = sampled_union_iou(aligned, reference)
        else:
            overlap = voxel_union_iou(aligned, reference, grid_resolution)
    source_sum = reconstructed_statistics["sum_of_solid_volumes_mm3"]
    reference_sum = reference_statistics["sum_of_solid_volumes_mm3"]
    metrics = {
        "reconstructed": reconstructed_statistics,
        "reference": reference_statistics,
        "registration": registration,
        "aligned_bounds_mm": aligned_bounds,
        "aligned_bbox_absolute_size_error_mm": unsigned_size_difference.tolist(),
        "maximum_aligned_bbox_size_error_mm": float(unsigned_size_difference.max()),
        "sorted_bbox_absolute_size_error_mm": sorted_difference.tolist(),
        "maximum_sorted_bbox_size_error_mm": float(sorted_difference.max()),
        "sorted_bbox_scope": "Pose-dependent raw AABB sizes, sorted only to remove axis-permutation differences. Not invariant to arbitrary rigid rotations; not a pass criterion.",
        "component_volume_relative_error": abs(source_sum - reference_sum) / reference_sum if reference_sum > 0 else None,
        "component_volume_error_scope": "Component-volume sums; assemblies may have overlaps and are not equivalent to material union volume.",
        "overlap": overlap,
        "exact_overlap_error": overlap_error,
        "sampled_surface": sampled_surface_distances(source_points, target_points, registration),
        "tessellation_tolerance_mm": mesh_tolerance,
        "scale_fitting_allowed": False,
    }
    return metrics, aligned, source_mesh, target_mesh
