"""Bounded, data-only CAD previews; run OCCT inside an outer process timeout.

Meshes are display geometry, not recovered feature trees or manufacturing
validation. STEP lengths are converted to mm; OBJ/OFF lengths stay unknown.
"""

from __future__ import annotations

import argparse
import base64
import io
import json
import math
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw


MAX_INPUT_BYTES = 128 * 1024 * 1024
MAX_LINE_BYTES = 1024 * 1024
MAX_VERTICES = 250_000
MAX_FACES = 250_000
MAX_TRIANGLES = 500_000
MAX_POLYGON_VERTICES = 512
_EMPTY_BOUNDS = {"min": None, "max": None, "size": None}


def _empty_report():
    return {
        "preview_status": "failed",
        "thumbnail": None,
        "geometry": {
            "valid": None, "solids": None, "faces": None,
            "bounds": dict(_EMPTY_BOUNDS), "unit": "unknown",
            "vertices": 0, "triangles": 0,
        },
        "mesh": None,
        "warnings": [],
    }


def _mesh_bounds(vertices):
    if not len(vertices):
        return dict(_EMPTY_BOUNDS)
    low, high = vertices.min(axis=0), vertices.max(axis=0)
    return {"min": low.tolist(), "max": high.tolist(), "size": (high - low).tolist()}


def _text_rows(path):
    with path.open("r", encoding="utf-8-sig", errors="strict") as stream:
        while True:
            line = stream.readline(MAX_LINE_BYTES + 1)
            if not line:
                return
            if len(line) > MAX_LINE_BYTES:
                raise ValueError("Mesh text line exceeds the parser limit")
            row = line.partition("#")[0].strip()
            if row:
                yield row.split()


def _finite_numbers(fields):
    values = [float(value) for value in fields]
    if not all(math.isfinite(value) for value in values):
        raise ValueError("Mesh contains non-finite coordinates")
    return values


def _fan_triangles(indices, vertices):
    count = len(indices)
    if count < 3 or count > MAX_POLYGON_VERTICES:
        raise ValueError("Mesh polygon size is outside the supported limits")
    if count > 3 and len(set(indices)) != count:
        raise ValueError("Mesh polygon repeats a vertex")
    if count > 3:
        points = np.asarray([vertices[index] for index in indices], dtype=np.float64)
        local = points - points[0]
        normal = np.cross(local, np.roll(local, -1, axis=0)).sum(axis=0)
        length = np.linalg.norm(normal)
        if not math.isfinite(length) or length == 0:
            raise ValueError("Mesh polygon is degenerate")
        normal /= length
        extent = float(np.ptp(local, axis=0).max())
        if np.max(np.abs(local @ normal)) > max(extent * 1e-7, 1e-12):
            raise ValueError("Only planar convex mesh polygons are supported")
        points2 = np.delete(local, int(np.argmax(np.abs(normal))), axis=1)
        edges = np.roll(points2, -1, axis=0) - points2
        area = np.sum(points2[:, 0] * edges[:, 1] - points2[:, 1] * edges[:, 0])
        sign = 1 if area > 0 else -1
        # Every vertex must lie inside every edge half-plane. This also rejects
        # self-intersecting stars, which a local turning-angle check would miss.
        for point, edge in zip(points2, edges):
            relative = points2 - point
            cross = edge[0] * relative[:, 1] - edge[1] * relative[:, 0]
            if np.any(sign * cross < -extent * extent * 1e-9):
                raise ValueError("Only planar convex mesh polygons are supported")
    return [(indices[0], indices[index], indices[index + 1]) for index in range(1, count - 1)]


def _obj_index(field, count):
    value = int(field)
    index = value - 1 if value > 0 else count + value
    if value == 0 or index < 0 or index >= count:
        raise ValueError("OBJ index is outside the declared vertex/attribute range")
    return index


def _parse_obj(path, warnings):
    vertices, triangles = [], []
    face_count = texture_count = normal_count = 0
    ignored_materials = ignored_records = False
    for fields in _text_rows(path):
        kind, values = fields[0], fields[1:]
        if kind == "v":
            if len(vertices) >= MAX_VERTICES or len(values) not in {3, 4, 6}:
                raise ValueError("OBJ vertex count or coordinate format exceeds parser limits")
            point = _finite_numbers(values)
            if len(point) == 4:
                if point[3] == 0:
                    raise ValueError("OBJ homogeneous vertex has zero weight")
                point[:3] = [coordinate / point[3] for coordinate in point[:3]]
            vertices.append(point[:3])
        elif kind in {"vt", "vn"}:
            if len(values) not in ({1, 2, 3} if kind == "vt" else {3}):
                raise ValueError("Invalid OBJ texture coordinate or normal")
            _finite_numbers(values)
            if kind == "vt":
                texture_count += 1
            else:
                normal_count += 1
            if max(texture_count, normal_count) > MAX_VERTICES:
                raise ValueError("OBJ attribute count exceeds parser limits")
        elif kind == "f":
            face_count += 1
            if face_count > MAX_FACES or len(values) > MAX_POLYGON_VERTICES:
                raise ValueError("OBJ face count or polygon size exceeds parser limits")
            indices = []
            for value in values:
                parts = value.split("/")
                if len(parts) > 3 or not parts[0]:
                    raise ValueError("Invalid OBJ face index")
                indices.append(_obj_index(parts[0], len(vertices)))
                for field, count in zip(parts[1:], (texture_count, normal_count)):
                    if field:
                        _obj_index(field, count)
            triangles.extend(_fan_triangles(indices, vertices))
            if len(triangles) > MAX_TRIANGLES:
                raise ValueError("OBJ triangle count exceeds parser limits")
        elif kind in {"mtllib", "usemtl"}:
            ignored_materials = True
        elif kind not in {"o", "g", "s"}:
            ignored_records = True
    if ignored_materials:
        warnings.append("OBJ materials were not opened; only position/face geometry is previewed")
    if ignored_records:
        warnings.append("OBJ non-face records are not previewed")
    return (
        np.asarray(vertices, dtype=np.float64).reshape(-1, 3),
        np.asarray(triangles, dtype=np.int64).reshape(-1, 3),
        face_count,
    )


def _parse_off(path, warnings):
    rows = iter(_text_rows(path))
    header = next(rows, [])
    if not header or header[0] not in {"OFF", "COFF"}:
        raise ValueError("Only text OFF/COFF mesh headers are supported")
    counts = header[1:] or next(rows, [])
    if len(counts) != 3:
        raise ValueError("OFF header must declare vertex, face and edge counts")
    vertex_count, face_count, edge_count = map(int, counts)
    if not 0 <= vertex_count <= MAX_VERTICES or not 0 <= face_count <= MAX_FACES or edge_count < 0:
        raise ValueError("OFF counts exceed parser limits")
    vertices, triangles = [], []
    ignored_colors = header[0] == "COFF"
    for _ in range(vertex_count):
        fields = next(rows, [])
        if len(fields) < 3:
            raise ValueError("OFF vertex data is truncated")
        vertices.append(_finite_numbers(fields)[:3])
        ignored_colors |= len(fields) > 3
    for _ in range(face_count):
        fields = next(rows, [])
        if not fields:
            raise ValueError("OFF face data is truncated")
        count = int(fields[0])
        if count < 3 or count > MAX_POLYGON_VERTICES or len(fields) < count + 1:
            raise ValueError("OFF face data is invalid or exceeds polygon limits")
        indices = [int(field) for field in fields[1:count + 1]]
        if any(index < 0 or index >= vertex_count for index in indices):
            raise ValueError("OFF face index is outside the declared vertex range")
        if len(fields) > count + 1:
            _finite_numbers(fields[count + 1:])
            ignored_colors = True
        triangles.extend(_fan_triangles(indices, vertices))
        if len(triangles) > MAX_TRIANGLES:
            raise ValueError("OFF triangle count exceeds parser limits")
    if next(rows, None) is not None:
        raise ValueError("OFF contains data beyond its declared geometry")
    if ignored_colors:
        warnings.append("OFF color attributes are not previewed")
    return (
        np.asarray(vertices, dtype=np.float64).reshape(-1, 3),
        np.asarray(triangles, dtype=np.int64).reshape(-1, 3),
        face_count,
    )


def _check_mesh(vertices, triangles):
    if vertices.ndim != 2 or vertices.shape[1] != 3 or triangles.ndim != 2 or triangles.shape[1] != 3:
        raise ValueError("Mesh arrays must have three coordinates/indices per row")
    if len(vertices) < 3 or len(triangles) == 0:
        raise ValueError("Input contains no triangle surface geometry")
    if len(vertices) > MAX_VERTICES or len(triangles) > MAX_TRIANGLES:
        raise ValueError("Mesh arrays exceed parser/display safety limits")
    if not np.isfinite(vertices).all() or not np.issubdtype(triangles.dtype, np.integer):
        raise ValueError("Mesh contains non-finite vertices or non-integer triangle indices")
    if triangles.min() < 0 or triangles.max() >= len(vertices):
        raise ValueError("Mesh triangle index is outside the vertex range")
    points = vertices[triangles]
    normals = np.cross(points[:, 1] - points[:, 0], points[:, 2] - points[:, 0])
    if not np.isfinite(normals).all() or np.any(np.linalg.norm(normals, axis=1) == 0):
        raise ValueError("Mesh contains a degenerate or non-finite triangle")


def _clean_zero_area_triangles(vertices, triangles):
    """Omit exact zero-area display faces, never small positive-area surfaces."""
    if vertices.ndim != 2 or vertices.shape[1] != 3 or triangles.ndim != 2 or triangles.shape[1] != 3:
        raise ValueError("Invalid mesh array dimensions")
    if not np.isfinite(vertices).all() or not np.issubdtype(triangles.dtype, np.integer):
        raise ValueError("Invalid display coordinates or indices")
    if len(triangles) == 0 or triangles.min() < 0 or triangles.max() >= len(vertices):
        raise ValueError("Display triangles are empty or out of range")
    points = vertices[triangles]
    cross = np.cross(points[:, 1] - points[:, 0], points[:, 2] - points[:, 0])
    if not np.isfinite(cross).all():
        raise ValueError("Display triangle cross products are not finite")
    zero = np.all(cross == 0, axis=1)
    return triangles[~zero], int(zero.sum())


def _read_xcaf(path, references, warnings):
    import cadquery as cq
    from OCP.IFSelect import IFSelect_RetDone
    from OCP.STEPCAFControl import STEPCAFControl_ExternFile, STEPCAFControl_Reader
    from OCP.TCollection import TCollection_ExtendedString
    from OCP.TDF import TDF_LabelSequence
    from OCP.TDocStd import TDocStd_Document
    from OCP.XCAFDoc import XCAFDoc_DocumentTool, XCAFDoc_ShapeTool

    reader = STEPCAFControl_Reader()
    reader.SetNameMode(True)
    if reader.ReadFile(str(path)) != IFSelect_RetDone:
        raise ValueError("XCAF could not read STEP")
    reader.ChangeReader().SetSystemLengthUnit(1.0)
    document = TDocStd_Document(TCollection_ExtendedString("BinXCAF"))
    if not reader.Transfer(document):
        raise ValueError("XCAF could not transfer STEP geometry")
    for reference in references:
        external = STEPCAFControl_ExternFile()
        if not reader.ExternFile(reference["name"], external):
            raise ValueError(f"External STEP was not registered: {reference['name']}")
        if external.GetWS() is not None:
            if external.GetLoadStatus() != IFSelect_RetDone or not external.GetTransferStatus():
                raise ValueError(f"External STEP did not transfer: {reference['name']}")
        elif not any("external load status" in warning for warning in warnings):
            warnings.append("OCP does not expose external load status; only transferred geometry is previewed")
    tool = XCAFDoc_DocumentTool.ShapeTool_s(document.Main())
    roots = TDF_LabelSequence()
    tool.GetFreeShapes(roots)
    shapes = [XCAFDoc_ShapeTool.GetShape_s(roots.Value(index)) for index in range(1, roots.Length() + 1)]
    if not shapes or any(shape.IsNull() for shape in shapes):
        raise ValueError("XCAF contains no complete transferable root geometry")
    # Free-root shapes already carry nested component and external placements.
    # Reapplying occurrence transforms here would move each instance twice.
    return cq.Compound.makeCompound([cq.Shape.cast(shape) for shape in shapes])


def _step_mesh(path, xcaf, max_triangles, report):
    from OCP.BRepTools import BRepTools
    from .assembly_inventory import _external_references
    from .geometry import bounds, read_step

    references = _external_references(path)
    if any(not reference["safe_relative_path"] for reference in references):
        raise ValueError("External STEP references may not escape the input directory")
    if any(not reference["available"] for reference in references):
        raise ValueError("External STEP dependency is missing; no partial assembly preview is substituted")
    if references and not xcaf:
        raise ValueError("External STEP references require xcaf=True to preserve the assembly")
    shape = _read_xcaf(path, references, report["warnings"]) if xcaf else read_step(path)
    exact_bounds = bounds(shape)
    if exact_bounds["size"] is None or not np.isfinite(exact_bounds["size"]).all():
        raise ValueError("STEP has no finite geometric bounds")
    report["geometry"].update(
        valid=bool(shape.isValid()), solids=len(shape.Solids()), faces=len(shape.Faces()),
        bounds=exact_bounds, unit="mm",
    )
    if report["geometry"]["faces"] > MAX_FACES:
        raise ValueError("STEP face count exceeds preview safety limits")
    if not report["geometry"]["valid"]:
        report["warnings"].append("STEP BRep is invalid; rendering does not repair or validate it")
    if not report["geometry"]["solids"]:
        report["warnings"].append("STEP contains surface geometry, not solid material-volume evidence")
    diagonal = float(np.linalg.norm(exact_bounds["size"]))
    for attempt, (factor, angular) in enumerate(((1, 0.1), (4, 0.22), (16, 0.45), (64, 0.75))):
        tolerance = max(diagonal * 0.0005, 1e-6) * factor
        # OCCT otherwise retains finer cached triangulations on coarser retries.
        BRepTools.Clean_s(shape.wrapped)
        points, faces = shape.tessellate(tolerance, angularTolerance=angular)
        vertices = np.asarray([point.toTuple() for point in points], dtype=np.float64).reshape(-1, 3)
        triangles = np.asarray(faces, dtype=np.int64).reshape(-1, 3)
        triangles, zero_area = _clean_zero_area_triangles(vertices, triangles)
        report["geometry"].update(vertices=len(vertices), triangles=len(triangles))
        if len(triangles) <= max_triangles:
            report["geometry"]["zero_area_triangles_removed"] = zero_area
            if zero_area:
                report["warnings"].append(f"Omitted {zero_area} exact zero-area OCCT display triangles; no positive-area surface was discarded and the STEP file was not changed")
            if attempt:
                report["warnings"].append("STEP tessellation was coarsened to fit the budget; no triangles were discarded")
            report["warnings"].append(f"Display tessellation: relative linear deflection factor {tolerance:.6g}, angular tolerance {angular:.6g} rad")
            return vertices, triangles
    raise ValueError(f"STEP remains over the {max_triangles}-triangle budget ({len(triangles)} triangles); mesh withheld")


def _thumbnail(vertices, triangles, size):
    right = np.array([1.0, 1.0, 0.0]) / math.sqrt(2)
    view = np.array([1.0, -1.0, 0.85])
    view /= np.linalg.norm(view)
    up = np.cross(view, right)
    centered = vertices - (vertices.min(axis=0) + vertices.max(axis=0)) / 2
    projected = np.column_stack((centered @ right, centered @ up, centered @ view))
    xy = projected[:, :2]
    low, high = xy.min(axis=0), xy.max(axis=0)
    span = float((high - low).max())
    if not math.isfinite(span) or span <= 0:
        raise ValueError("Mesh cannot be projected to a finite thumbnail")
    canvas_size = size * 2
    pixels = (xy - (low + high) / 2) * (canvas_size * 0.84 / span)
    pixels[:, 1] *= -1
    pixels += canvas_size / 2
    image = Image.new("RGB", (canvas_size, canvas_size), (241, 244, 245))
    draw = ImageDraw.Draw(image)
    points = vertices[triangles]
    normals = np.cross(points[:, 1] - points[:, 0], points[:, 2] - points[:, 0])
    normals /= np.linalg.norm(normals, axis=1)[:, None]
    light = np.array([-0.4, -0.5, 1.0])
    light /= np.linalg.norm(light)
    shades = 0.42 + 0.58 * np.abs(normals @ light)
    order = np.argsort(projected[triangles, 2].mean(axis=1), kind="stable")
    for index in order:
        color = tuple(int(value * shades[index]) for value in (54, 145, 165))
        draw.polygon([tuple(point) for point in pixels[triangles[index]]], fill=color)
    image = image.resize((size, size), Image.Resampling.LANCZOS)
    stream = io.BytesIO()
    image.save(stream, format="PNG")
    return "data:image/png;base64," + base64.b64encode(stream.getvalue()).decode("ascii")


def preview_asset(path: Path, max_triangles=18000, thumbnail_size=360, xcaf=False) -> dict:
    """Return an actual preview or explicit failure, never a substitute geometry.

    Convex planar OBJ/OFF polygons are fan-triangulated. Concave, nonplanar,
    malformed and over-budget meshes fail rather than being repaired. Exact
    zero-area display faces can be omitted with a separate source warning; small
    positive-area faces are never threshold-trimmed and source files never change.
    Native STEP transfer/tessellation still requires an outer process timeout.
    """
    report = _empty_report()
    try:
        if isinstance(max_triangles, bool) or not isinstance(max_triangles, int) or not 1 <= max_triangles <= MAX_TRIANGLES:
            raise ValueError("max_triangles must be an integer within the preview safety limit")
        if isinstance(thumbnail_size, bool) or not isinstance(thumbnail_size, int) or not 32 <= thumbnail_size <= 1024:
            raise ValueError("thumbnail_size must be an integer from 32 to 1024")
        path = Path(path).resolve()
        if not path.is_file() or path.stat().st_size > MAX_INPUT_BYTES:
            raise ValueError("Input is missing, not a file, or exceeds the input byte limit")
        extension = path.suffix.lower()
        if extension in {".step", ".stp"}:
            vertices, triangles = _step_mesh(path, xcaf, max_triangles, report)
        elif extension in {".obj", ".off"}:
            parser = _parse_obj if extension == ".obj" else _parse_off
            vertices, triangles, faces = parser(path, report["warnings"])
            triangles, zero_area = _clean_zero_area_triangles(vertices, triangles)
            report["geometry"].update(faces=faces, vertices=len(vertices), triangles=len(triangles),
                                      zero_area_triangles_removed=zero_area)
            _check_mesh(vertices, triangles)
            report["geometry"].update(valid=not bool(zero_area), bounds=_mesh_bounds(vertices))
            if zero_area:
                report["warnings"].append(f"Source mesh has {zero_area} exact zero-area faces omitted only from display; original data is unchanged and positive-area faces were not discarded")
            report["warnings"].append("Mesh source length units are unknown; coordinates were not rescaled")
        else:
            raise ValueError("Supported preview inputs are STEP/STP and text OBJ/OFF only")
        _check_mesh(vertices, triangles)
        if len(triangles) > max_triangles:
            raise ValueError(f"Mesh is over the {max_triangles}-triangle budget ({len(triangles)} triangles); no faces were discarded")
        if np.max(np.abs(vertices)) > np.finfo(np.float32).max:
            raise ValueError("Mesh coordinates cannot be represented by Float32")
        packed_vertices = np.ascontiguousarray(vertices, dtype="<f4")
        packed_triangles = np.ascontiguousarray(triangles, dtype="<u4")
        try:
            _check_mesh(packed_vertices.astype(np.float64), triangles)
        except ValueError as error:
            raise ValueError("Float32 encoding destroys mesh geometry; preview withheld") from error
        report["mesh"] = {
            "encoding": "base64-le",
            "vertices": base64.b64encode(packed_vertices.tobytes()).decode("ascii"),
            "triangles": base64.b64encode(packed_triangles.tobytes()).decode("ascii"),
            "vertex_count": len(vertices), "triangle_count": len(triangles),
            "bounds": _mesh_bounds(packed_vertices.astype(np.float64)),
        }
        report["thumbnail"] = _thumbnail(packed_vertices.astype(np.float64), triangles, thumbnail_size)
        report["preview_status"] = "ok"
    except Exception as error:
        report["mesh"] = None
        report["thumbnail"] = None
        report["warnings"].append(f"{type(error).__name__}: {str(error)[:600]}")
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--max-triangles", type=int, default=18000)
    parser.add_argument("--thumbnail-size", type=int, default=360)
    parser.add_argument("--xcaf", action="store_true")
    args = parser.parse_args(argv)
    report = preview_asset(args.input, args.max_triangles, args.thumbnail_size, args.xcaf)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, allow_nan=False, separators=(",", ":")), encoding="utf-8")
    # A written failure report is a completed worker job, not a process failure.
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
