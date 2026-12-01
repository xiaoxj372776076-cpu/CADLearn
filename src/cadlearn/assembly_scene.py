"""Extract complete, locally centred XCAF display instances for animations.

The instances retain the source's final positions, not assembly constraints or
feasible motion paths. Compound body groups are synthetic, never publisher BOMs.
Run this worker inside an outer timeout: native STEP transfer is not interruptible.
"""

from __future__ import annotations

import argparse
import base64
import copy
import hashlib
import json
import math
from pathlib import Path
import time

import cadquery as cq
import numpy as np
from OCP.BRepTools import BRepTools
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.GCPnts import GCPnts_QuasiUniformDeflection
from OCP.IFSelect import IFSelect_RetDone
from OCP.STEPCAFControl import STEPCAFControl_ExternFile, STEPCAFControl_Reader
from OCP.TCollection import TCollection_ExtendedString
from OCP.TDF import TDF_Label, TDF_LabelSequence
from OCP.TDocStd import TDocStd_Document
from OCP.TColStd import TColStd_SequenceOfAsciiString
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE
from OCP.TopExp import TopExp
from OCP.TopLoc import TopLoc_Location
from OCP.TopTools import TopTools_IndexedMapOfShape
from OCP.XCAFDoc import XCAFDoc_DocumentTool, XCAFDoc_ShapeTool

from .assembly_inventory import _declared_external_files, _external_references, _label_id, _name
from .assembly_preview import (
    _absolute_tessellate,
    _encode_mesh,
    _validate_output_path,
    _verify_face_coverage,
)
from .asset_preview import MAX_FACES, MAX_VERTICES, _check_mesh, _clean_zero_area_triangles
from .geometry import bounds


MAX_SCENE_TRIANGLES = 1_500_000
MAX_DEFINITION_TRIANGLES = 200_000
MAX_INSTANCES = 3_000
MAX_DEPTH = 128
_ATTEMPTS = ((0.001, 0.35), (0.003, 0.50), (0.0002, 0.25), (0.00005, 0.20))


def _progress(operation, started, **details):
    print(json.dumps({"operation": operation, "elapsed_seconds": round(time.monotonic() - started, 3),
                      **details}, allow_nan=False, separators=(",", ":")), flush=True)


def _digest(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _dependencies(path):
    root = path.parent.resolve()
    visited = {path.resolve()}
    records = []
    stack = [(path, iter(_declared_external_files(path)))]
    while stack:
        current, names = stack[-1]
        try:
            name = next(names)
        except StopIteration:
            stack.pop()
            continue
        candidate = current.parent / name.replace("\\", "/")
        resolved = candidate.resolve()
        if not resolved.is_relative_to(root):
            raise ValueError("External STEP dependency escaped the validated input directory")
        if resolved in visited:
            continue
        visited.add(resolved)
        records.append({"path": str(candidate), "sha256": _digest(candidate), "bytes": candidate.stat().st_size})
        stack.append((candidate, iter(_declared_external_files(candidate))))
    return records


def _empty_scene(path):
    return {
        "schema_version": 1,
        "scene_status": "failed", "display_mode": "surface",
        "source": {"path": str(path), "sha256": None, "unit": "mm", "input_units": None,
                   "external_references": []},
        "bounds": {"min": None, "max": None, "size": None},
        "meshes": [], "instances": [],
        "non_geometric_leaves": [], "annotations": [],
        "geometry": {"valid": None, "faces": 0, "covered_faces": 0, "zero_area_faces": 0,
                     "triangles": 0, "unique_triangles": 0, "segments": 0,
                     "unique_segments": 0, "covered_edges": 0, "instance_count": 0,
                     "float64_mesh_count": 0},
        "completeness": {"status": "not_established", "external_resolution_status": "not_checked",
                         "synthetic_body_groups": 0, "leaf_occurrence_count": 0,
                         "empty_definition_count": 0, "empty_occurrence_count": 0,
                         "point_definition_count": 0, "point_occurrence_count": 0,
                         "omitted_positive_area_faces": None, "surface_coverage": "not_established"},
        "warnings": ["Display instances and final source positions only; assembly feasibility and publisher part matching are not evaluated"],
        "errors": [],
    }


def _matrix(location):
    transform = location.Transformation()
    value = np.eye(4, dtype=np.float64)
    value[:3] = [[transform.Value(i, j) for j in range(1, 5)] for i in range(1, 4)]
    if not np.isfinite(value).all():
        raise ValueError("Source instance has a non-finite placement")
    if not np.allclose(value[:3, :3].T @ value[:3, :3], np.eye(3), atol=1e-7, rtol=0):
        raise ValueError("Source instance placement is not an orthogonal rigid transform")
    return value


def _finite_bounds(shape):
    result = bounds(shape)
    if any(result[key] is None or not np.isfinite(result[key]).all() for key in ("min", "max", "size")):
        raise ValueError("Source geometry has no finite analytic bounds")
    if np.linalg.norm(result["size"]) <= 0:
        raise ValueError("Source geometry has no nonzero geometric extent")
    return result


def _transformed_bounds(box, matrix):
    low, high = np.asarray(box["min"]), np.asarray(box["max"])
    corners = np.asarray([[x, y, z] for x in (low[0], high[0]) for y in (low[1], high[1])
                          for z in (low[2], high[2])])
    world = corners @ matrix[:3, :3].T + matrix[:3, 3]
    minimum, maximum = world.min(axis=0), world.max(axis=0)
    return {"min": minimum.tolist(), "max": maximum.tolist(), "size": (maximum - minimum).tolist()}


def _body_groups(shape, display_mode="surface"):
    """Partition a flattened compound without silently dropping stray surfaces."""
    solids = shape.Solids()
    if len(solids) < 2:
        return [(shape, False, "geometry")]
    covered = TopTools_IndexedMapOfShape()
    kind = TopAbs_EDGE if display_mode == "wireframe" else TopAbs_FACE
    for solid in solids:
        TopExp.MapShapes_s(solid.wrapped, kind, covered)
    subshapes = shape.Edges() if display_mode == "wireframe" else shape.Faces()
    residual = [item for item in subshapes if not covered.Contains(item.wrapped)]
    groups = [(solid, True, "solid") for solid in solids]
    if residual:
        groups.append((cq.Compound.makeCompound(residual), True,
                       "residual_curves" if display_mode == "wireframe" else "residual_surfaces"))
    return groups


def _mesh_group(shape, mesh_id, max_triangles):
    analytic = _finite_bounds(shape)
    center = (np.asarray(analytic["min"]) + np.asarray(analytic["max"])) / 2
    faces = shape.Faces()
    if not faces or len(faces) > MAX_FACES:
        raise ValueError("Definition has no surface faces or exceeds the face limit")
    diagonal = float(np.linalg.norm(analytic["size"]))
    errors = []
    for factor, angular in _ATTEMPTS:
        tolerance = max(diagonal * factor, 1e-7)
        try:
            BRepTools.Clean_s(shape.wrapped)
            vertices, triangles = _absolute_tessellate(shape, faces, tolerance, angular)
            triangles, removed = _clean_zero_area_triangles(vertices, triangles)
            if len(triangles) > max_triangles or len(vertices) > MAX_VERTICES:
                raise ValueError("Complete definition mesh exceeds its triangle or vertex budget")
            _check_mesh(vertices, triangles)
            covered, zero_area_faces = _verify_face_coverage(faces)
            encoded, _ = _encode_mesh(vertices - center, triangles)
            local_bounds = {key: (np.asarray(analytic[key]) - center).tolist() for key in ("min", "max")}
            local_bounds["size"] = analytic["size"]
            return {
                **encoded, "id": mesh_id, "vertex_dtype": "float32", "index_dtype": "uint32",
                "display_mode": "surface", "segments": "", "segment_count": 0,
                "source_bounds": local_bounds, "source_faces": len(faces),
                "covered_faces": covered, "zero_area_faces": zero_area_faces,
                "zero_area_triangles_removed": removed,
                "deflection_mm": tolerance, "angular_tolerance_rad": angular,
            }, center
        except ValueError as error:
            errors.append(str(error))
    raise ValueError("No complete definition tessellation met the safety/coverage limits: " + " | ".join(dict.fromkeys(errors)))


def _wire_group(shape, mesh_id, max_segments):
    """Discretize every actual CAD edge, never a triangle-boundary substitute."""
    analytic = _finite_bounds(shape)
    center = (np.asarray(analytic["min"]) + np.asarray(analytic["max"])) / 2
    edges = shape.Edges()
    if not edges or len(edges) > MAX_FACES * 2:
        raise ValueError("Definition has no CAD edges or exceeds the edge limit")
    vertices, segments = [], []
    zero_edges = 0
    maximum_deflection = 0.0
    for edge in edges:
        if BRep_Tool.Degenerated_s(edge.wrapped):
            zero_edges += 1
            continue
        curve = BRepAdaptor_Curve(edge.wrapped)
        first, last = curve.FirstParameter(), curve.LastParameter()
        if not math.isfinite(first) or not math.isfinite(last):
            raise ValueError("CAD edge has an unbounded curve parameter range")
        edge_box = _finite_bounds(edge)
        tolerance = max(float(np.linalg.norm(edge_box["size"])) * 0.001, 1e-7)
        maximum_deflection = max(maximum_deflection, tolerance)
        discretizer = GCPnts_QuasiUniformDeflection(curve, tolerance, first, last)
        if not discretizer.IsDone() or not 2 <= discretizer.NbPoints() <= 8192:
            raise ValueError("A CAD edge could not be completely discretized within the per-edge limit")
        offset = len(vertices)
        points = np.asarray([(discretizer.Value(i).X(), discretizer.Value(i).Y(), discretizer.Value(i).Z())
                             for i in range(1, discretizer.NbPoints() + 1)], dtype=np.float64)
        if not np.isfinite(points).all():
            raise ValueError("CAD edge discretization contains non-finite points")
        edge_segments = [(offset + i, offset + i + 1) for i in range(len(points) - 1)
                         if np.any(points[i] != points[i + 1])]
        if not edge_segments:
            if edge.Length() == 0:
                zero_edges += 1
                continue
            raise ValueError("Positive-length CAD edge collapsed during discretization")
        vertices.extend(points.tolist())
        segments.extend(edge_segments)
        if len(vertices) > MAX_VERTICES or len(segments) > max_segments:
            raise ValueError("Complete CAD edge display exceeds its vertex or segment budget")
    if not segments:
        raise ValueError("Definition contains no positive-length displayable CAD edges")
    points = np.asarray(vertices, dtype=np.float64) - center
    packed = np.ascontiguousarray(points, dtype="<f4")
    indices = np.ascontiguousarray(segments, dtype="<u4")
    if not np.isfinite(packed).all():
        raise ValueError("CAD edge coordinates exceed the Float32 display range")
    promoted = np.any(np.all(packed[indices[:, 0]] == packed[indices[:, 1]], axis=1))
    if promoted:
        packed = np.ascontiguousarray(points, dtype="<f8")
        if np.any(np.all(packed[indices[:, 0]] == packed[indices[:, 1]], axis=1)):
            raise ValueError("Local Float64 centering collapses a real CAD edge segment")
    local_bounds = {key: (np.asarray(analytic[key]) - center).tolist() for key in ("min", "max")}
    local_bounds["size"] = analytic["size"]
    low, high = packed.min(axis=0), packed.max(axis=0)
    return {
        "id": mesh_id, "encoding": "base64-le", "vertex_dtype": "float64" if promoted else "float32",
        "index_dtype": "uint32", "float64_promoted": bool(promoted),
        "display_mode": "wireframe", "vertices": base64.b64encode(packed.tobytes()).decode("ascii"),
        "triangles": "", "triangle_count": 0,
        "segments": base64.b64encode(indices.tobytes()).decode("ascii"), "segment_count": len(indices),
        "vertex_count": len(packed),
        "bounds": {"min": low.tolist(), "max": high.tolist(), "size": (high - low).tolist()},
        "source_bounds": local_bounds, "source_edges": len(edges), "covered_edges": len(edges) - zero_edges,
        "zero_length_edges": zero_edges, "deflection_mm": maximum_deflection,
        "edge_relative_deflection_factor": 0.001,
    }, center


def _read_document(path, report):
    references = report["source"]["external_references"]
    reader = STEPCAFControl_Reader()
    reader.SetNameMode(True)
    if reader.ReadFile(str(path)) != IFSelect_RetDone:
        raise ValueError("XCAF could not read STEP")
    basic = reader.ChangeReader()
    basic.SetSystemLengthUnit(1.0)
    lengths, angles, solid_angles = (TColStd_SequenceOfAsciiString() for _ in range(3))
    basic.FileUnits(lengths, angles, solid_angles)
    report["source"]["input_units"] = {
        key: [sequence.Value(i).ToCString() for i in range(1, sequence.Length() + 1)]
        for key, sequence in (("length", lengths), ("angle", angles), ("solid_angle", solid_angles))
    }
    document = TDocStd_Document(TCollection_ExtendedString("BinXCAF"))
    if not reader.Transfer(document):
        raise ValueError("XCAF could not transfer STEP geometry")
    for reference in references:
        external = STEPCAFControl_ExternFile()
        reference["reader_registered"] = bool(reader.ExternFile(reference["name"], external))
        if reference["reader_registered"] and external.GetWS() is not None:
            status = external.GetLoadStatus()
            reference["read_status"] = str(status).split(".")[-1]
            reference["transfer_status"] = bool(external.GetTransferStatus())
            reference["resolved"] = status == IFSelect_RetDone and reference["transfer_status"]
        elif not reference["reader_registered"]:
            reference["resolved"] = False
    resolution = ("no_external_references" if not references else
                  "missing_or_unregistered" if any(row["resolved"] is False for row in references) else
                  "load_status_unavailable" if any(row["resolved"] is None for row in references) else "confirmed")
    report["completeness"]["external_resolution_status"] = resolution
    return document


def _extract_document(document, report, max_triangles, max_definition_triangles, max_instances, started,
                      display_mode="surface"):
    tool = XCAFDoc_DocumentTool.ShapeTool_s(document.Main())
    roots = TDF_LabelSequence()
    tool.GetFreeShapes(roots)
    raw_roots = [XCAFDoc_ShapeTool.GetShape_s(roots.Value(i)) for i in range(1, roots.Length() + 1)]
    if not raw_roots or any(shape.IsNull() for shape in raw_roots):
        raise ValueError("XCAF contains no complete transferable root geometry")
    full = cq.Compound.makeCompound([cq.Shape.cast(shape) for shape in raw_roots])
    report["bounds"] = bounds(full)
    report["geometry"].update(valid=bool(full.isValid()), faces=len(full.Faces()), edges=len(full.Edges()), solids=len(full.Solids()),
                              free_root_count=roots.Length())
    if not report["geometry"]["valid"]:
        report["warnings"].append("Source BRep is invalid; display extraction does not repair or certify it")
    definitions = {}
    non_geometric = {}
    instance_triangles = 0
    instance_segments = 0
    occurrence_counter = 0

    def walk(label, parent, group_path, ancestry, depth):
        nonlocal occurrence_counter, instance_triangles, instance_segments
        occurrence_counter += 1
        if depth > MAX_DEPTH or occurrence_counter > max_instances * 4:
            raise ValueError("Assembly hierarchy exceeds scene depth or occurrence limits")
        referred = TDF_Label()
        is_reference = XCAFDoc_ShapeTool.GetReferredShape_s(label, referred)
        definition = referred if is_reference else label
        definition_id = _label_id(definition)
        if definition_id in ancestry:
            raise ValueError("Cycle in XCAF assembly hierarchy")
        occurrence_shape = XCAFDoc_ShapeTool.GetShape_s(label)
        if occurrence_shape.IsNull():
            raise ValueError("Assembly occurrence has no transferred shape")
        # GetShape(reference).Location includes the definition's own location.
        # Canonical meshes below remove that location so it is applied once.
        world = parent.Multiplied(occurrence_shape.Location())
        name = _name(label) or _name(definition) or definition_id
        path = group_path + [name]
        if XCAFDoc_ShapeTool.IsAssembly_s(definition):
            children = TDF_LabelSequence()
            XCAFDoc_ShapeTool.GetComponents_s(definition, children, False)
            if children.Length():
                for index in range(1, children.Length() + 1):
                    walk(children.Value(index), world, path, ancestry | {definition_id}, depth + 1)
                return
        report["completeness"]["leaf_occurrence_count"] += 1
        if definition_id not in definitions:
            canonical = cq.Shape.cast(XCAFDoc_ShapeTool.GetShape_s(definition).Located(TopLoc_Location()))
            if not canonical.Faces():
                edges, vertices = canonical.Edges(), canonical.Vertices()
                if not edges:
                    points = np.asarray([vertex.Center().toTuple() for vertex in vertices], dtype=np.float64).reshape(-1, 3)
                    if not np.isfinite(points).all():
                        raise ValueError("Point annotation contains non-finite source coordinates")
                    kind = "point_annotation" if len(vertices) else "explicit_empty"
                    non_geometric[definition_id] = {"kind": kind, "points": points,
                                                     "definition_name": _name(definition),
                                                     "shape_type": canonical.ShapeType(),
                                                     "vertices": len(vertices)}
                    definitions[definition_id] = []
                    count_key = "point_definition_count" if len(vertices) else "empty_definition_count"
                    report["completeness"][count_key] += 1
                elif display_mode == "surface":
                    raise ValueError("A source curve leaf has no displayable surface faces")
            if definition_id in non_geometric:
                groups = []
            else:
                groups = _body_groups(canonical, display_mode)
            records = []
            for body_index, (body, split, kind) in enumerate(groups, 1):
                mesh_id = f"mesh_{len(report['meshes']) + 1}"
                builder = _wire_group if display_mode == "wireframe" else _mesh_group
                mesh, center = builder(body, mesh_id, max_definition_triangles)
                unique = report["geometry"]["unique_triangles"] + report["geometry"]["unique_segments"]
                if unique + mesh["triangle_count"] + mesh["segment_count"] > max_triangles:
                    raise ValueError("Complete unique scene mesh exceeds its triangle budget")
                report["meshes"].append(mesh)
                report["geometry"]["unique_triangles"] += mesh["triangle_count"]
                report["geometry"]["unique_segments"] += mesh["segment_count"]
                records.append((mesh, center, split, kind, body_index))
                if len(report["meshes"]) <= 3 or len(report["meshes"]) % 20 == 0:
                    _progress("definition_mesh", started, meshes=len(report["meshes"]), name=name,
                              triangles=mesh["triangle_count"])
            definitions[definition_id] = records
        world_matrix = _matrix(world)
        if definition_id in non_geometric:
            record = non_geometric[definition_id]
            annotation = {"kind": record["kind"], "name": name,
                          "definition_name": record["definition_name"], "definition_id": definition_id,
                          "source_label": _label_id(label), "transform": world_matrix.tolist(),
                          "shape_type": record["shape_type"], "vertices": record["vertices"],
                          "edges": 0, "faces": 0, "physical_part": False}
            if record["kind"] == "point_annotation":
                points = record["points"] @ world_matrix[:3, :3].T + world_matrix[:3, 3]
                annotation["world_points_mm"] = points.tolist()
                report["annotations"].append(annotation)
                report["completeness"]["point_occurrence_count"] += 1
            else:
                report["completeness"]["empty_occurrence_count"] += 1
            report["non_geometric_leaves"].append(annotation)
            return
        for mesh, center, split, kind, body_index in definitions[definition_id]:
            if len(report["instances"]) >= max_instances:
                raise ValueError("Complete scene exceeds its instance limit")
            instance_triangles += mesh["triangle_count"]
            instance_segments += mesh["segment_count"]
            if instance_triangles + instance_segments > max_triangles:
                raise ValueError("Complete instanced scene exceeds its triangle budget")
            matrix = world_matrix.copy()
            matrix[:3, 3] += matrix[:3, :3] @ center
            instance = {
                "id": f"instance_{len(report['instances']) + 1}", "name": name,
                "mesh_id": mesh["id"], "transform": matrix.tolist(),
                "group": " / ".join(path[:-1]) or name, "source_label": _label_id(label),
                "definition_id": definition_id, "body_split": split, "body_kind": kind,
                "body_index": body_index, "bounds": _transformed_bounds(mesh["source_bounds"], matrix),
            }
            if split:
                instance["name"] = f"{name} / {kind} {body_index}"
                report["completeness"]["synthetic_body_groups"] += 1
            report["instances"].append(instance)
            report["geometry"]["covered_faces"] += mesh.get("covered_faces", 0)
            report["geometry"]["zero_area_faces"] += mesh.get("zero_area_faces", 0)
            report["geometry"]["covered_edges"] += mesh.get("covered_edges", 0)

    for index in range(1, roots.Length() + 1):
        walk(roots.Value(index), TopLoc_Location(), [], set(), 0)
    if not report["instances"]:
        raise ValueError("No displayable instances were extracted")
    report["bounds"] = _finite_bounds(full)
    report["geometry"].update(triangles=instance_triangles, segments=instance_segments, instance_count=len(report["instances"]),
                              mesh_count=len(report["meshes"]),
                              float64_mesh_count=sum(mesh["vertex_dtype"] == "float64" for mesh in report["meshes"]))
    if display_mode == "surface":
        report["completeness"].update(omitted_positive_area_faces=0, surface_coverage="complete",
                                     status="all_transferred_leaf_surfaces_covered")
    else:
        report["completeness"].update(omitted_positive_area_faces=None, surface_coverage="failed",
                                     status="all_transferred_leaf_edges_covered")
    if report["completeness"]["synthetic_body_groups"]:
        report["warnings"].append("Flattened compound solids/surfaces are synthetic display groups, not publisher part identities or a verified BOM")
    if report["non_geometric_leaves"]:
        report["warnings"].append("Explicit empty leaves and point-only annotations are recorded without display meshes; they are not physical parts")
    if report["geometry"]["float64_mesh_count"]:
        report["warnings"].append("Float64 CAD-edge data retains positive segments that Float32 would merge; GPU floating point and pixel resolution can still merge tiny visible features")


def build_scene(path, *, max_triangles=MAX_SCENE_TRIANGLES,
                max_definition_triangles=MAX_DEFINITION_TRIANGLES, max_instances=MAX_INSTANCES):
    path = Path(path).resolve()
    report = _empty_scene(path)
    started = time.monotonic()
    try:
        for label, value, ceiling in (("max_triangles", max_triangles, MAX_SCENE_TRIANGLES),
                                       ("max_definition_triangles", max_definition_triangles, MAX_DEFINITION_TRIANGLES),
                                       ("max_instances", max_instances, MAX_INSTANCES)):
            if type(value) is not int or not 1 <= value <= ceiling:
                raise ValueError(f"{label} must be an integer from 1 to {ceiling}")
        if path.suffix.lower() not in {".step", ".stp"}:
            raise ValueError("Assembly scenes support STEP/STP only")
        _validate_output_path(path)
        report["source"]["sha256"] = _digest(path)
        report["source"]["bytes"] = path.stat().st_size
        references = _external_references(path)
        report["source"]["external_references"] = references
        if any(not row["available"] or not row["safe_relative_path"] for row in references):
            raise ValueError("External STEP dependency is missing or unsafe")
        report["source"]["dependencies"] = _dependencies(path)
        _progress("xcaf_transfer_started", started, input=str(path))
        document = _read_document(path, report)
        _progress("xcaf_transfer_done", started)
        try:
            _extract_document(document, report, max_triangles, max_definition_triangles, max_instances, started)
        except ValueError as surface_error:
            fallback = _empty_scene(path)
            fallback["source"] = copy.deepcopy(report["source"])
            fallback["completeness"]["external_resolution_status"] = report["completeness"]["external_resolution_status"]
            fallback["display_mode"] = "wireframe"
            fallback["surface_failure"] = str(surface_error)[:2000]
            fallback["warnings"] = report["warnings"] + [
                "Surface display coverage failed; the fallback shows all actual CAD edges, not a complete surface model",
            ]
            report = fallback
            _progress("full_cad_edge_fallback", started, reason=report["surface_failure"])
            _extract_document(document, report, max_triangles, max_definition_triangles, max_instances, started,
                              display_mode="wireframe")
        external_status = report["completeness"]["external_resolution_status"]
        report["scene_status"] = ("ok" if report["display_mode"] == "surface" and
                                  external_status in {"no_external_references", "confirmed"} else "partial")
        if external_status not in {"no_external_references", "confirmed"}:
            report["warnings"].append("Extracted leaf display groups are shown, but external-file load completeness is unverified; this is not a complete-BOM claim")
        if report["display_mode"] == "surface":
            report["warnings"].append("Every positive-area source leaf face has usable display triangles; tessellation is not manufacturing-precision evidence")
        else:
            report["warnings"].append("Every non-degenerate source leaf CAD edge was discretized; wireframe is not complete surface or solid-volume evidence")
        if _digest(path) != report["source"]["sha256"]:
            raise ValueError("Input changed during scene extraction")
        for dependency in report["source"]["dependencies"]:
            dependency_path = Path(dependency["path"])
            if dependency_path.stat().st_size != dependency["bytes"] or _digest(dependency_path) != dependency["sha256"]:
                raise ValueError("External STEP dependency changed during scene extraction")
        _progress("scene_done", started, status=report["scene_status"], instances=len(report["instances"]),
                  meshes=len(report["meshes"]), triangles=report["geometry"]["triangles"])
    except Exception as error:
        report["scene_status"] = "failed"
        report["attempt_geometry"] = copy.deepcopy(report["geometry"])
        report["meshes"] = []
        report["instances"] = []
        report["geometry"].update(covered_faces=0, covered_edges=0, zero_area_faces=0,
                                  triangles=0, unique_triangles=0, segments=0,
                                  unique_segments=0, instance_count=0, mesh_count=0, float64_mesh_count=0)
        report["completeness"].update(status="not_established", omitted_positive_area_faces=None)
        report["errors"].append(f"{type(error).__name__}: {str(error)[:2000]}")
        _progress("scene_failed", started, error=report["errors"][-1])
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--max-triangles", type=int, default=MAX_SCENE_TRIANGLES)
    parser.add_argument("--max-definition-triangles", type=int, default=MAX_DEFINITION_TRIANGLES)
    parser.add_argument("--max-instances", type=int, default=MAX_INSTANCES)
    args = parser.parse_args(argv)
    try:
        _validate_output_path(args.input, args.output)
    except ValueError as error:
        parser.error(str(error))
    result = build_scene(args.input, max_triangles=args.max_triangles,
                         max_definition_triangles=args.max_definition_triangles, max_instances=args.max_instances)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, allow_nan=False, separators=(",", ":")), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
