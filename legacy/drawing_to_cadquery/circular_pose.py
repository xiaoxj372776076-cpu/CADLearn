"""Evaluation-only rigid poses for circular parts with off-axis round features.

Analytic circular B-rep edges fix the primary axis and bolt-circle phase. The
optional surface score only selects among these proper rigid candidates; it
never performs an ICP update, fits dimensions, or reads a model file.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import cadquery as cq
import numpy as np
from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.GeomAbs import GeomAbs_Circle
from scipy.spatial import cKDTree


@dataclass
class _Circle:
    center: np.ndarray
    axis: np.ndarray
    radius: float
    span: float


def _unit(vector: np.ndarray) -> np.ndarray:
    length = float(np.linalg.norm(vector))
    if not math.isfinite(length) or length < 1e-12:
        raise ValueError("a circular anchor has a degenerate direction")
    return vector / length


def _canonical_axis(vector: np.ndarray) -> np.ndarray:
    axis = _unit(vector)
    return axis if axis[int(np.argmax(np.abs(axis)))] >= 0 else -axis


def _circles(shape: cq.Shape) -> list[_Circle]:
    records = []
    for edge in shape.Edges():
        try:
            adaptor = BRepAdaptor_Curve(edge.wrapped)
            if adaptor.GetType() != GeomAbs_Circle:
                continue
            circle = adaptor.Circle()
            center, direction = circle.Location(), circle.Axis().Direction()
            radius = float(circle.Radius())
            span = abs(float(adaptor.LastParameter() - adaptor.FirstParameter()))
            # Very short fillet arcs are not reliable full-part pose anchors.
            if not math.isfinite(radius) or radius <= 1e-8 or span < math.pi / 2 - 1e-8:
                continue
            records.append(_Circle(
                np.array([center.X(), center.Y(), center.Z()], dtype=float),
                _canonical_axis(np.array([direction.X(), direction.Y(), direction.Z()], dtype=float)),
                radius,
                span,
            ))
        except (ValueError, RuntimeError):
            continue
    return records


def _unique_rows(values: list[np.ndarray], tolerance: float) -> np.ndarray:
    records = []
    seen = set()
    for value in values:
        key = tuple(np.rint(value / tolerance).astype(np.int64))
        if key not in seen:
            seen.add(key)
            records.append(value)
    return np.asarray(records, dtype=float)


def _anchors(shape: cq.Shape) -> dict | None:
    if not isinstance(shape, cq.Shape) or not shape.isValid():
        return None
    circles = _circles(shape)
    eligible = [record for record in circles if record.span >= math.pi - 1e-8]
    if not eligible:
        return None
    largest = max(eligible, key=lambda record: record.radius)
    radius = largest.radius
    axis = largest.axis
    tolerance = max(radius * 1e-6, 1e-7)
    outer = [record for record in eligible if abs(record.radius - radius) <= tolerance]
    # Multiple equally large, noncoaxial discs do not define one circular part.
    for record in outer:
        delta = record.center - largest.center
        radial = delta - axis * float(delta @ axis)
        if abs(float(record.axis @ axis)) < 1 - 1e-8 or np.linalg.norm(radial) > tolerance:
            return None
    axial_levels = [float((record.center - largest.center) @ axis) for record in outer]
    center = largest.center + axis * (min(axial_levels) + max(axial_levels)) / 2
    circular = []
    off_axis = []
    radial_centres = []
    for record in circles:
        if abs(float(record.axis @ axis)) < 1 - 1e-8:
            continue
        circular.append(np.r_[record.center, record.radius])
        delta = record.center - center
        radial = delta - axis * float(delta @ axis)
        distance = float(np.linalg.norm(radial))
        if (
            distance > max(tolerance, radius * 0.05)
            and record.radius < radius * 0.45
            and distance + record.radius <= radius * 1.05
        ):
            projected = center + radial
            off_axis.append(np.r_[projected, record.radius])
            radial_centres.append(radial)
    vectors = _unique_rows(radial_centres, tolerance)
    if len(vectors) < 3:
        return None
    return {
        "axis": axis,
        "center": center,
        "radius": radius,
        "circle_features": _unique_rows(circular, tolerance),
        "off_axis_features": _unique_rows(off_axis, tolerance),
        "radial_vectors": vectors,
    }


def _frame(axis: np.ndarray, radial: np.ndarray) -> np.ndarray:
    u = _unit(radial - axis * float(radial @ axis))
    return np.column_stack((u, _unit(np.cross(axis, u)), axis))


def _transform_features(values: np.ndarray, rotation: np.ndarray, translation: np.ndarray) -> np.ndarray:
    return np.column_stack((values[:, :3] @ rotation.T + translation, values[:, 3]))


def _symmetric_nn_squared(source: np.ndarray, target: np.ndarray) -> float:
    forward = cKDTree(target).query(source, workers=1)[0]
    backward = cKDTree(source).query(target, workers=1)[0]
    return float((np.mean(forward ** 2) + np.mean(backward ** 2)) / 2)


def _sample_surface(shape: cq.Shape, radius: float, count: int = 2048) -> np.ndarray:
    vertices, triangles = shape.tessellate(min(max(radius / 400, 0.025), 0.15), 0.15)
    if not vertices or not triangles:
        raise ValueError("shape has no usable surface mesh")
    points = np.asarray([(value.x, value.y, value.z) for value in vertices], dtype=float)
    indices = np.asarray(triangles, dtype=np.int64)
    corners = points[indices]
    areas = np.linalg.norm(np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0]), axis=1) / 2
    total = float(areas.sum())
    if not len(indices) or not math.isfinite(total) or total <= 0:
        raise ValueError("shape has no usable surface mesh")
    generator = np.random.default_rng(196613)
    chosen = corners[generator.choice(len(corners), count, p=areas / total)]
    u = np.sqrt(generator.random(count))[:, None]
    v = generator.random(count)[:, None]
    return (1 - u) * chosen[:, 0] + u * (1 - v) * chosen[:, 1] + u * v * chosen[:, 2]


def register_circular_part(source: cq.Shape, target: cq.Shape) -> dict | None:
    """Return a proper evaluation pose, or None when circular anchors are insufficient.

    Circular centres are geometric anchors, not guaranteed semantic holes: round
    bosses or counterbores can supply the same useful phase information. A
    symmetric part may have several physically equivalent rotations.
    """
    source_anchors, target_anchors = _anchors(source), _anchors(target)
    if source_anchors is None or target_anchors is None:
        return None
    candidates = []
    seen = set()
    for radial in source_anchors["radial_vectors"]:
        source_frame = _frame(source_anchors["axis"], radial)
        for axis_sign in (1, -1):
            target_axis = axis_sign * target_anchors["axis"]
            for target_radial in target_anchors["radial_vectors"]:
                rotation = _frame(target_axis, target_radial) @ source_frame.T
                key = tuple(np.round(rotation, 10).flat)
                if key in seen:
                    continue
                seen.add(key)
                translation = target_anchors["center"] - rotation @ source_anchors["center"]
                hole_score = _symmetric_nn_squared(
                    _transform_features(source_anchors["off_axis_features"], rotation, translation),
                    target_anchors["off_axis_features"],
                )
                circle_score = _symmetric_nn_squared(
                    _transform_features(source_anchors["circle_features"], rotation, translation),
                    target_anchors["circle_features"],
                )
                candidates.append({
                    "rotation": rotation,
                    "translation": translation,
                    "axis_sign": axis_sign,
                    "hole_score": hole_score,
                    "circle_score": circle_score,
                })
    if not candidates:
        return None
    best_hole_score = min(candidate["hole_score"] for candidate in candidates)
    # Keep symmetry-related phases and both axial directions for shape scoring.
    hole_margin = max(0.04, min(source_anchors["radius"], target_anchors["radius"]) ** 2 * 1e-8)
    finalists = [candidate for candidate in candidates if candidate["hole_score"] <= best_hole_score + hole_margin]
    sampled = False
    sample_error = None
    source_points = target_points = None
    try:
        source_points = _sample_surface(source, source_anchors["radius"])
        target_points = _sample_surface(target, target_anchors["radius"])
        sampled = True
    except (ValueError, RuntimeError) as error:
        sample_error = f"{type(error).__name__}: {error}"
    for candidate in finalists:
        candidate["surface_score"] = None
        if sampled:
            aligned = source_points @ candidate["rotation"].T + candidate["translation"]
            candidate["surface_score"] = _symmetric_nn_squared(aligned, target_points)
        candidate["selection_score"] = (
            candidate["hole_score"] + candidate["circle_score"] * 0.25
            + (candidate["surface_score"] if sampled else 0)
        )
    best = min(finalists, key=lambda candidate: (
        candidate["selection_score"],
        candidate["circle_score"],
        tuple(np.round(candidate["rotation"], 10).flat),
    ))
    rotation, translation = best["rotation"], best["translation"]
    determinant = float(np.linalg.det(rotation))
    if not np.allclose(rotation.T @ rotation, np.eye(3), atol=1e-8, rtol=0) or not math.isclose(determinant, 1, abs_tol=1e-8):
        return None
    target_axis = best["axis_sign"] * target_anchors["axis"]
    residual = float(np.linalg.norm(rotation @ source_anchors["axis"] - target_axis))
    return {
        "rotation": rotation.tolist(),
        "translation_mm": translation.tolist(),
        "scale": 1.0,
        "determinant": determinant,
        "reflection_allowed": False,
        "method": "Analytic B-rep outer-circle axis/midplane and off-axis circular-feature phase candidates; optional sampled-surface NN tie-break, no ICP tilt.",
        "scope": "Reference geometry is used for evaluation pose only, never to construct or tune the builder. Dimensions are not scaled or refitted; a symmetric pose need not be unique.",
        "axis_alignment_residual": residual,
        "axis_sign": best["axis_sign"],
        "source_outer_radius_mm": source_anchors["radius"],
        "target_outer_radius_mm": target_anchors["radius"],
        "source_off_axis_centres": len(source_anchors["radial_vectors"]),
        "target_off_axis_centres": len(target_anchors["radial_vectors"]),
        "pose_candidates": len(candidates),
        "symmetry_or_near_anchor_candidates": len(finalists),
        "off_axis_anchor_squared_score_mm2": best["hole_score"],
        "circle_anchor_squared_score_mm2": best["circle_score"],
        "sampled_surface_squared_score_mm2": best["surface_score"],
        "source_samples": len(source_points) if sampled else 0,
        "target_samples": len(target_points) if sampled else 0,
        "sampled_surface_score_approximate": sampled,
        "sampled_surface_score_scope": "Area-weighted tessellated surface samples and symmetric nearest sampled points, not exact surface distances or a Hausdorff bound. Sampling only selects among axis-locked proper rigid poses.",
        "surface_sampling_error": sample_error,
        "anchor_scope": "Analytic circular-edge centres/radii; off-axis circles may be holes, counterbores or round bosses, not inferred semantic assembly labels.",
    }
