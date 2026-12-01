"""Native-coordinate comparisons with checked material booleans and sampled BRep distances."""

import math

import cadquery as cq
import numpy as np

from .geometry import _boolean_shape, _solid_union, _solid_volume, shape_statistics, tessellate


TOLERANCES = {"bbox_mm": 0.01, "sampled_surface_mm": 0.01, "relative_volume": 1e-4, "iou_min": 0.9999}


def _summary(distances):
    values = np.asarray(distances, dtype=np.float64)
    return {
        "max": float(values.max()),
        "rms": float(np.sqrt(np.mean(values * values))),
        "p95": float(np.percentile(values, 95)),
        "count": int(len(values)),
    }


def _sample_distances(source, target, count):
    vertices, _ = tessellate(source)
    vertices = np.unique(vertices, axis=0)
    if not len(vertices):
        raise ValueError("No tessellation vertices are available for surface sampling")
    indices = np.linspace(0, len(vertices) - 1, min(count, len(vertices)), dtype=int)
    distances = [cq.Vertex.makeVertex(*vertices[i]).distance(target) for i in indices]
    if not all(math.isfinite(d) and d >= 0 for d in distances):
        raise ValueError("Surface distance returned a non-finite or negative value")
    return distances, len(vertices)


def _operation_volume(shape, operation):
    solids = shape.Solids()
    if not solids:
        if operation != "common" and (shape.Faces() or shape.Edges()):
            raise ValueError(f"{operation} returned non-solid fragments instead of material")
        return 0.0
    return sum(_solid_volume(solid) for solid in solids)


def _checked_common(source, target):
    common = _boolean_shape("common", [source], [target])
    volume = _operation_volume(common, "common")
    limit = min(_solid_volume(source), _solid_volume(target))
    if volume > limit + max(1e-8, limit * 1e-7):
        raise ValueError("Component Common volume exceeds a component's material volume")
    return common, volume


def _component_difference(source, tools):
    fragments = [source]
    for tool in tools:
        remaining = []
        for fragment in fragments:
            _, shared = _checked_common(fragment, tool)
            if shared == 0:
                remaining.append(fragment)
                continue
            cut = _boolean_shape("cut", [fragment], [tool])
            before, after = _solid_volume(fragment), _operation_volume(cut, "cut")
            if abs(before - shared - after) > max(1e-8, before * 1e-7):
                raise ValueError("Local component cut violates material-volume conservation")
            # Subsequent tools must not receive a point-touching compound argument.
            remaining.extend(cut.Solids())
        fragments = remaining
    return math.fsum(_solid_volume(fragment) for fragment in fragments)


def _component_comparison(recon_material, ref_material):
    sources, targets = recon_material.Solids(), ref_material.Solids()
    intersections = [[0.0 for _ in targets] for _ in sources]
    commons, pair_topology = [], []
    for i, source in enumerate(sources):
        for j, target in enumerate(targets):
            common, volume = _checked_common(source, target)
            intersections[i][j] = volume
            commons.append(common)
            pair_topology.append({
                "reconstructed_component": i + 1,
                "reference_component": j + 1,
                "root_type": common.ShapeType().upper(),
                "solids": len(common.Solids()),
                "faces": len(common.Faces()),
                "edges": len(common.Edges()),
                "vertices": len(common.Vertices()),
                "material_volume_mm3": volume,
            })

    excess, missing = [], []
    for i, source in enumerate(sources):
        tools = [target for j, target in enumerate(targets) if intersections[i][j] > 0]
        residual = _component_difference(source, tools)
        volume = _solid_volume(source)
        if abs(volume - math.fsum(intersections[i]) - residual) > max(1e-8, volume * 1e-7):
            raise ValueError(f"Reconstructed component {i + 1} violates material-volume conservation")
        excess.append(residual)
    for j, target in enumerate(targets):
        tools = [source for i, source in enumerate(sources) if intersections[i][j] > 0]
        residual = _component_difference(target, tools)
        volume = _solid_volume(target)
        shared = math.fsum(row[j] for row in intersections)
        if abs(volume - shared - residual) > max(1e-8, volume * 1e-7):
            raise ValueError(f"Reference component {j + 1} violates material-volume conservation")
        missing.append(residual)

    aggregate = cq.Compound.makeCompound(commons)
    topology = {
        "root_type": aggregate.ShapeType().upper(),
        "solids": len(aggregate.Solids()),
        "faces": len(aggregate.Faces()),
        "reconstructed_union_component_count": len(sources),
        "reference_union_component_count": len(targets),
        "counting_scope": "aggregate of component-pair Common results, including zero-volume contacts",
        "positive_volume_pairs": sum(volume > 0 for row in intersections for volume in row),
        "pair_results": pair_topology,
    }
    return math.fsum(volume for row in intersections for volume in row), math.fsum(excess), math.fsum(missing), topology


def compare_shapes(reconstructed: cq.Shape, reference: cq.Shape, samples=256) -> dict:
    """Compare in native mm; sampled surface distances are not a Hausdorff guarantee.

    ``samples`` is the requested total across both directions. Raw Boolean IoU
    is not clipped or substituted when the kernel result is inconsistent.
    """
    if not isinstance(samples, int) or samples < 2:
        raise ValueError("samples must be an integer of at least 2")
    recon_stats, ref_stats = shape_statistics(reconstructed), shape_statistics(reference)
    result = {
        "coordinate_policy": "native_mm_no_registration_no_scaling",
        "reference": ref_stats,
        "reconstructed": recon_stats,
        "status": "ok",
        "bbox_max_coordinate_error_mm": None,
        "relative_volume_error": None,
        "reference_union_volume_mm3": ref_stats["material_volume_mm3"],
        "reconstructed_union_volume_mm3": recon_stats["material_volume_mm3"],
        "intersection_volume_mm3": None,
        "union_volume_mm3": None,
        "iou": None,
        "reconstructed_minus_reference_mm3": None,
        "reference_minus_reconstructed_mm3": None,
        "symmetric_difference_volume_mm3": None,
        "boolean_status": "skipped_no_material",
        "boolean_method": None,
        "boolean_equivalence": None,
        "intersection_topology": None,
        "surface_status": "pending",
        "surface_distance_mm": None,
        "surface_sampling": {
            "method": "deterministic unique tessellation vertices to opposite exact BRep",
            "mesh_tolerance_mm": 0.12,
            "requested_count_total": samples,
            "is_hausdorff": False,
            "area_weighted": False,
        },
        "classification": "inconclusive",
        "within_tolerance": None,
        "tolerances": dict(TOLERANCES),
        "qualification": "Numerical geometry comparison only; not manufacturing approval or proof of original feature history",
        "errors": [],
    }
    rb, sb = recon_stats["bounds_mm"], ref_stats["bounds_mm"]
    if rb["min"] is not None and sb["min"] is not None:
        result["bbox_max_coordinate_error_mm"] = max(
            abs(a - b) for a, b in zip(rb["min"] + rb["max"], sb["min"] + sb["max"])
        )

    statuses = (recon_stats["material_volume_status"], ref_stats["material_volume_status"])
    if "failure" in statuses:
        result["status"] = "failure"
        result["boolean_status"] = "failure"
        result["errors"].append("At least one input has invalid or unavailable solid mass")
    elif "surface_only" in statuses:
        result["status"] = "surface_only"
        result["boolean_note"] = "At least one input has no solid material; volume and IoU are intentionally skipped"
    else:
        result["relative_volume_error"] = abs(
            recon_stats["material_volume_mm3"] - ref_stats["material_volume_mm3"]
        ) / ref_stats["material_volume_mm3"]
        try:
            recon_material, recon_volume = _solid_union(reconstructed)
            ref_material, ref_volume = _solid_union(reference)
            if len(recon_material.Solids()) == len(ref_material.Solids()) == 1:
                result["boolean_method"] = "single_solid_common_and_bidirectional_cuts"
                common = _boolean_shape("common", [recon_material], [ref_material])
                recon_cut = _boolean_shape("cut", [recon_material], [ref_material])
                ref_cut = _boolean_shape("cut", [ref_material], [recon_material])
                intersection = _operation_volume(common, "common")
                excess = _operation_volume(recon_cut, "cut")
                missing = _operation_volume(ref_cut, "cut")
                topology = {
                    "root_type": common.ShapeType().upper(),
                    "solids": len(common.Solids()),
                    "faces": len(common.Faces()),
                    "reconstructed_union_component_count": 1,
                    "reference_union_component_count": 1,
                }
            else:
                result["boolean_method"] = "component_pair_common_and_positive_intersection_local_cuts"
                intersection, excess, missing, topology = _component_comparison(recon_material, ref_material)
            topology["method"] = result["boolean_method"]
            topology["component_policy"] = "non-overlapping Solid components of exact material unions"
            epsilon = max(1e-8, max(recon_volume, ref_volume) * 1e-7)
            if intersection > min(recon_volume, ref_volume) + epsilon:
                raise ValueError("Common volume exceeds an input's material volume")
            if abs(recon_volume - intersection - excess) > epsilon or abs(ref_volume - intersection - missing) > epsilon:
                raise ValueError("Boolean common/cuts violate material-volume conservation")
            union_volume = recon_volume + ref_volume - intersection
            if union_volume <= 0:
                raise ValueError("Boolean union has non-positive material volume")
            iou = intersection / union_volume
            if not math.isfinite(iou) or iou < 0 or iou > 1 + 1e-7:
                raise ValueError("Boolean IoU violates physical bounds")
            symmetric_difference = excess + missing
            result.update(
                relative_volume_error=abs(recon_volume - ref_volume) / ref_volume,
                intersection_volume_mm3=intersection,
                union_volume_mm3=union_volume,
                iou=iou,
                reconstructed_minus_reference_mm3=excess,
                reference_minus_reconstructed_mm3=missing,
                symmetric_difference_volume_mm3=symmetric_difference,
                intersection_topology=topology,
                boolean_status="ok",
                boolean_equivalence="within_kernel_tolerance" if iou >= 1 - 1e-9 and symmetric_difference / union_volume <= 1e-9 else "different_material",
            )
        except Exception as error:
            result["status"] = "failure"
            result["boolean_status"] = "failure"
            result["errors"].append(f"Material comparison failed: {error}")

    try:
        outgoing, recon_available = _sample_distances(reconstructed, reference, samples // 2)
        incoming, ref_available = _sample_distances(reference, reconstructed, samples - samples // 2)
        result["surface_distance_mm"] = _summary(outgoing + incoming)
        result["surface_status"] = "ok"
        result["surface_sampling"].update(
            reconstructed_to_reference=_summary(outgoing),
            reference_to_reconstructed=_summary(incoming),
            reconstructed_available_vertices=recon_available,
            reference_available_vertices=ref_available,
        )
    except Exception as error:
        result["status"] = "failure"
        result["surface_status"] = "failure"
        result["errors"].append(f"Surface sampling failed: {error}")

    if not result["errors"] and result["bbox_max_coordinate_error_mm"] is not None and result["surface_distance_mm"]:
        within = (
            result["bbox_max_coordinate_error_mm"] <= TOLERANCES["bbox_mm"]
            and result["surface_distance_mm"]["max"] <= TOLERANCES["sampled_surface_mm"]
        )
        if result["boolean_status"] == "ok":
            within = within and result["relative_volume_error"] <= TOLERANCES["relative_volume"] and result["iou"] >= TOLERANCES["iou_min"]
        result["within_tolerance"] = bool(within)
        result["classification"] = "within_tolerance" if within else "outside_tolerance"
    return result
