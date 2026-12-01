"""Coarse, complete XCAF assembly previews with explicit progress diagnostics.

This worker preserves every transferred free root and nested placement. Its
mesh is display-only, not feature recovery or manufacturing-precision evidence.
Run OCCT within an outer process timeout; never replace failure with a subset.
"""

from __future__ import annotations

import argparse
import base64
import json
import math
from pathlib import Path, PurePosixPath, PureWindowsPath
import stat
import time

import numpy as np

from .asset_preview import (
    MAX_FACES,
    MAX_INPUT_BYTES,
    MAX_TRIANGLES,
    MAX_VERTICES,
    _check_mesh,
    _clean_zero_area_triangles,
    _empty_report,
    _mesh_bounds,
    _read_xcaf,
    _thumbnail,
)


_COARSE_ATTEMPTS = ((16, 0.45), (64, 0.75))
MAX_EXTERNAL_DEPTH = 128
MAX_EXTERNAL_MEMBERS = 50_000


def _diagnostic(stage, operation, started, **details):
    print(json.dumps({
        "stage": stage,
        "operation": operation,
        "elapsed_seconds": round(time.monotonic() - started, 3),
        **details,
    }, allow_nan=False, separators=(",", ":")), flush=True)


def _has_usable_triangle(face):
    from OCP.BRep import BRep_Tool
    from OCP.TopLoc import TopLoc_Location

    mesh = BRep_Tool.Triangulation_s(face.wrapped, TopLoc_Location())
    if mesh is None or mesh.NbNodes() < 3 or mesh.NbTriangles() < 1:
        return False
    for index in range(1, mesh.NbTriangles() + 1):
        indices = mesh.Triangle(index).Get()
        if any(node < 1 or node > mesh.NbNodes() for node in indices):
            raise ValueError("CAD face triangulation contains an out-of-range node")
        points = [mesh.Node(node) for node in indices]
        coordinates = np.asarray([(point.X(), point.Y(), point.Z()) for point in points])
        if not np.isfinite(coordinates).all():
            raise ValueError("CAD face triangulation contains a non-finite node")
        cross = np.cross(coordinates[1] - coordinates[0], coordinates[2] - coordinates[0])
        if not np.isfinite(cross).all():
            raise ValueError("CAD face triangle has a non-finite cross product")
        if np.any(cross != 0):
            return True
    return False


def _verify_face_coverage(faces):
    """Fail closed if any positive-area CAD face has no usable display triangle."""
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps

    covered = zero_area = 0
    for index, face in enumerate(faces, 1):
        if _has_usable_triangle(face):
            covered += 1
            continue
        properties = GProp_GProps()
        try:
            # Analytic surface area only: no volume integration or union booleans.
            BRepGProp.SurfaceProperties_s(face.wrapped, properties, False, False)
            area = float(properties.Mass())
        except Exception as error:
            raise ValueError(f"Cannot establish area for untriangulated CAD face {index}") from error
        if not math.isfinite(area) or area < 0:
            raise ValueError(f"Untriangulated CAD face {index} has unknown analytic area")
        if area > 0:
            raise ValueError(f"Positive-area CAD face {index} has no usable triangulation; partial preview withheld")
        zero_area += 1
    return covered, zero_area


def _absolute_tessellate(shape, cad_faces, tolerance, angular):
    from OCP.BRep import BRep_Tool
    from OCP.BRepMesh import BRepMesh_IncrementalMesh
    from OCP.TopAbs import TopAbs_REVERSED
    from OCP.TopLoc import TopLoc_Location

    mesher = BRepMesh_IncrementalMesh(shape.wrapped, tolerance, False, angular, False)
    if not mesher.IsDone():
        raise ValueError("OCCT absolute-deflection tessellation did not complete")
    vertices, triangles = [], []
    for face in cad_faces:
        location = TopLoc_Location()
        mesh = BRep_Tool.Triangulation_s(face.wrapped, location)
        if mesh is None:
            continue
        offset = len(vertices)
        transform = location.Transformation()
        # Only the face's triangulation-local location is applied, as in CadQuery
        # export. Nested component placements already live on the root shape.
        for index in range(1, mesh.NbNodes() + 1):
            point = mesh.Node(index).Transformed(transform)
            vertices.append((point.X(), point.Y(), point.Z()))
        reverse = face.wrapped.Orientation() == TopAbs_REVERSED
        for index in range(1, mesh.NbTriangles() + 1):
            a, b, c = mesh.Triangle(index).Get()
            if reverse:
                b, c = c, b
            triangles.append((offset + a - 1, offset + b - 1, offset + c - 1))
    return (
        np.asarray(vertices, dtype=np.float64).reshape(-1, 3),
        np.asarray(triangles, dtype=np.int64).reshape(-1, 3),
    )


def _coarse_mesh(shape, cad_faces, exact_bounds, max_triangles, report, started):
    from OCP.BRepTools import BRepTools

    diagonal = float(np.linalg.norm(exact_bounds["size"]))
    if not math.isfinite(diagonal) or diagonal <= 0:
        raise ValueError("STEP has no finite nonzero geometric extent")
    for factor, angular in _COARSE_ATTEMPTS:
        tolerance = max(diagonal * 0.0005, 1e-6) * factor
        details = {"factor": factor, "tolerance_mm": tolerance, "angular_tolerance_rad": angular, "relative_deflection": False}
        _diagnostic("started", "tessellation", started, **details)
        try:
            # Coarser retries must not reuse a retained, finer OCCT triangulation.
            BRepTools.Clean_s(shape.wrapped)
            vertices, triangles = _absolute_tessellate(shape, cad_faces, tolerance, angular)
            triangles, zero_area = _clean_zero_area_triangles(vertices, triangles)
        except Exception as error:
            _diagnostic("failed", "tessellation", started, **details, error=str(error)[:600])
            raise
        report["geometry"].update(vertices=len(vertices), triangles=len(triangles))
        _diagnostic(
            "done", "tessellation", started, **details,
            vertices=len(vertices), triangles=len(triangles), zero_area_triangles_removed=zero_area,
        )
        if len(triangles) > max_triangles or len(vertices) > MAX_VERTICES:
            continue
        _check_mesh(vertices, triangles)
        _diagnostic("started", "face_coverage", started, **details, faces=len(cad_faces))
        try:
            covered, zero_area_faces = _verify_face_coverage(cad_faces)
        except Exception as error:
            _diagnostic("failed", "face_coverage", started, **details, error=str(error)[:600])
            raise
        _diagnostic(
            "done", "face_coverage", started, **details,
            triangulated_faces=covered, zero_area_faces=zero_area_faces,
        )
        report["geometry"].update(
            triangulated_faces=covered, zero_area_faces=zero_area_faces,
            zero_area_triangles_removed=zero_area,
        )
        if zero_area:
            report["warnings"].append(
                f"Omitted {zero_area} exact zero-area OCCT display triangles; no positive-area surface was discarded and the STEP file was not changed"
            )
        if zero_area_faces:
            report["warnings"].append(
                f"{zero_area_faces} analytically zero-area CAD faces have no usable display triangle; recorded separately, not replaced"
            )
        report["warnings"].append(
            f"Face coverage checked: all {covered} triangulated CAD faces have a usable positive-area triangle; no positive-area CAD face was omitted"
        )
        report["warnings"].append(
            f"Coarse display tessellation: absolute linear deflection {tolerance:.6g} mm, angular tolerance {angular:.6g} rad; no triangles were sampled or discarded to meet the budget"
        )
        return vertices, triangles
    raise ValueError(
        f"STEP remains over the {max_triangles}-triangle or {MAX_VERTICES}-vertex budget "
        f"({len(triangles)} triangles, {len(vertices)} vertices); complete mesh withheld"
    )


def _encode_mesh(vertices, triangles):
    _check_mesh(vertices, triangles)
    if np.max(np.abs(vertices)) > np.finfo(np.float32).max:
        raise ValueError("Mesh coordinates cannot be represented by Float32")
    packed_vertices = np.ascontiguousarray(vertices, dtype="<f4")
    packed_triangles = np.ascontiguousarray(triangles, dtype="<u4")
    try:
        _check_mesh(packed_vertices.astype(np.float64), triangles)
    except ValueError as error:
        raise ValueError("Float32 encoding destroys mesh geometry; preview withheld") from error
    return {
        "encoding": "base64-le",
        "vertices": base64.b64encode(packed_vertices.tobytes()).decode("ascii"),
        "triangles": base64.b64encode(packed_triangles.tobytes()).decode("ascii"),
        "vertex_count": len(vertices), "triangle_count": len(triangles),
        "bounds": _mesh_bounds(packed_vertices.astype(np.float64)),
    }, packed_vertices.astype(np.float64)


def preview_asset(path: Path, max_triangles=18000, thumbnail_size=360, xcaf=False) -> dict:
    """Return a complete coarse STEP preview or an explicit native-schema failure.

    The xcaf argument is accepted for native-worker compatibility; assembly
    transfer always uses XCAF, including when the CLI flag is omitted. Only
    geometry is opened; no embedded source program or reference path is executed.
    """
    from .assembly_inventory import _external_references
    from .geometry import bounds

    report = _empty_report()
    started = time.monotonic()
    report["warnings"].append(
        "Coarse assembly display-only preview, not manufacturing-precision validation or assembly-feasibility evidence"
    )
    try:
        _diagnostic("started", "validation", started)
        if isinstance(max_triangles, bool) or not isinstance(max_triangles, int) or not 1 <= max_triangles <= MAX_TRIANGLES:
            raise ValueError("max_triangles must be an integer within the preview safety limit")
        if isinstance(thumbnail_size, bool) or not isinstance(thumbnail_size, int) or not 32 <= thumbnail_size <= 1024:
            raise ValueError("thumbnail_size must be an integer from 32 to 1024")
        path = Path(path).resolve()
        if not path.is_file() or not 0 < path.stat().st_size <= MAX_INPUT_BYTES:
            raise ValueError("Input is missing, empty, not a file, or exceeds the input byte limit")
        if path.suffix.lower() not in {".step", ".stp"}:
            raise ValueError("Assembly preview supports STEP/STP inputs only")
        _validate_output_path(path)
        references = _external_references(path)
        if any(not reference["safe_relative_path"] for reference in references):
            raise ValueError("External STEP references may not escape the input directory")
        if any(not reference["available"] for reference in references):
            raise ValueError("External STEP dependency is missing; no partial assembly preview is substituted")
        _diagnostic("done", "validation", started, external_references=len(references))

        _diagnostic("started", "xcaf_transfer", started)
        # This compound already contains all free roots in their world locations.
        shape = _read_xcaf(path, references, report["warnings"])
        _diagnostic("done", "xcaf_transfer", started)
        _diagnostic("started", "geometry_checks", started)
        cad_faces = shape.Faces()
        exact_bounds = bounds(shape)
        report["geometry"].update(
            valid=bool(shape.isValid()), solids=len(shape.Solids()), faces=len(cad_faces),
            unit="mm",
        )
        if len(cad_faces) > MAX_FACES:
            raise ValueError("STEP face count exceeds preview safety limits")
        if any(exact_bounds[key] is None or not np.isfinite(exact_bounds[key]).all() for key in ("min", "max", "size")):
            raise ValueError("STEP has no finite analytic geometric bounds")
        report["geometry"]["bounds"] = exact_bounds
        if not report["geometry"]["valid"]:
            report["warnings"].append("STEP BRep is invalid; rendering does not repair or validate it")
        if not report["geometry"]["solids"]:
            report["warnings"].append("STEP contains surface geometry, not solid material-volume evidence")
        _diagnostic(
            "done", "geometry_checks", started,
            valid=report["geometry"]["valid"], solids=report["geometry"]["solids"], faces=len(cad_faces),
        )
        vertices, triangles = _coarse_mesh(shape, cad_faces, exact_bounds, max_triangles, report, started)
        _diagnostic("started", "encoding_thumbnail", started)
        report["mesh"], display_vertices = _encode_mesh(vertices, triangles)
        report["thumbnail"] = _thumbnail(display_vertices, triangles, thumbnail_size)
        report["preview_status"] = "ok"
        _diagnostic("done", "encoding_thumbnail", started)
        _diagnostic("done", "preview", started, triangles=len(triangles), vertices=len(vertices))
    except Exception as error:
        report["mesh"] = None
        report["thumbnail"] = None
        report["warnings"].append(f"{type(error).__name__}: {str(error)[:600]}")
        _diagnostic("failed", "preview", started, error=f"{type(error).__name__}: {str(error)[:600]}")
    return report


def _validate_output_path(input_path, output_path=None):
    """Bound every source before reading; optionally reject output aliases.

    Both unique files (including the root) and enumerated reference records are
    limited. Lazy depth-first traversal follows the native reader's file order.
    """
    from .assembly_inventory import _declared_external_files

    source = Path(input_path).resolve()
    output = Path(output_path).resolve() if output_path is not None else None
    root = source.parent
    seen = {source}
    reference_count = 0

    def declarations(current):
        nonlocal reference_count
        if output is not None and (output == current.resolve() or (output.is_file() and current.is_file() and output.samefile(current))):
            raise ValueError("--output must not overwrite the input STEP or an external dependency, including aliases")
        try:
            file_stat = current.stat()
        except OSError as error:
            kind = "Input is missing" if current == source else "External STEP dependency is missing"
            raise ValueError(kind + "; no partial assembly preview is substituted") from error
        if not stat.S_ISREG(file_stat.st_mode):
            raise ValueError("STEP preview inputs and external dependencies must be regular files")
        if not 0 < file_stat.st_size <= MAX_INPUT_BYTES:
            raise ValueError("STEP input or external dependency is empty or exceeds the input byte limit")
        if current.suffix.lower() not in {".step", ".stp"}:
            return iter(())
        names = _declared_external_files(current)
        reference_count += len(names)
        if reference_count > MAX_EXTERNAL_MEMBERS:
            raise ValueError("External STEP reference count exceeds the preview member limit")
        return iter(names)

    stack = [(source, 0, declarations(source))]
    while stack:
        current, depth, names = stack[-1]
        try:
            name = next(names)
        except StopIteration:
            stack.pop()
            continue
        normalized = name.replace("\\", "/")
        relative = PurePosixPath(normalized)
        if relative.is_absolute() or PureWindowsPath(name).drive or ".." in relative.parts:
            raise ValueError("External STEP references may not escape the input directory")
        candidate = current.parent / normalized
        resolved = candidate.resolve()
        if not resolved.is_relative_to(root):
            raise ValueError("External STEP references may not escape the input directory")
        if resolved in seen:
            continue
        if depth + 1 > MAX_EXTERNAL_DEPTH:
            raise ValueError("External STEP recursion depth exceeds the preview depth limit")
        if len(seen) >= MAX_EXTERNAL_MEMBERS:
            raise ValueError("External STEP file count exceeds the preview member limit")
        # Do not pre-mark sibling dependencies: the native reader descends into
        # each declared file before considering its siblings or their aliases.
        seen.add(resolved)
        stack.append((candidate, depth + 1, declarations(candidate)))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--max-triangles", type=int, default=18000)
    parser.add_argument("--thumbnail-size", type=int, default=360)
    parser.add_argument("--xcaf", action="store_true")
    args = parser.parse_args(argv)
    try:
        _validate_output_path(args.input, args.output)
    except ValueError as error:
        parser.error(str(error))
    report = preview_asset(args.input, args.max_triangles, args.thumbnail_size, args.xcaf)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, allow_nan=False, separators=(",", ":")), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
