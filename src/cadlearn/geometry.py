"""STEP geometry inspection with explicit millimetre units and solid-only mass."""

from collections import Counter
import hashlib
import math
from pathlib import Path

import cadquery as cq
import numpy as np
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common, BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepGProp import BRepGProp
from OCP.Bnd import Bnd_Box
from OCP.GProp import GProp_GProps
from OCP.IFSelect import IFSelect_RetDone
from OCP.STEPControl import STEPControl_Reader
from OCP.TColStd import TColStd_SequenceOfAsciiString
from OCP.TopTools import TopTools_ListOfShape


def _read_step(path):
    path = Path(path)
    reader = STEPControl_Reader()
    if reader.ReadFile(str(path)) != IFSelect_RetDone:
        raise ValueError(f"Cannot read STEP file: {path}")
    # This is a reader-local setting; do not rely on global OCCT unit defaults.
    reader.SetSystemLengthUnit(1.0)
    lengths, angles, solid_angles = (TColStd_SequenceOfAsciiString() for _ in range(3))
    reader.FileUnits(lengths, angles, solid_angles)
    units = {
        name: [sequence.Value(i).ToCString() for i in range(1, sequence.Length() + 1)]
        for name, sequence in (("length", lengths), ("angle", angles), ("solid_angle", solid_angles))
    }
    if reader.TransferRoots() < 1 or reader.OneShape().IsNull():
        raise ValueError(f"STEP file contains no transferable geometry: {path}")
    return cq.Shape.cast(reader.OneShape()), units


def read_step(path: Path) -> cq.Shape:
    """Transfer every STEP root into one shape, converting declared lengths to mm."""
    return _read_step(path)[0]


def bounds(shape: cq.Shape) -> dict:
    """Bound analytic geometry, never a pre-existing coarse display mesh."""
    box = Bnd_Box()
    if not shape.wrapped.IsNull():
        BRepBndLib.AddOptimal_s(shape.wrapped, box, False, False)
    if box.IsVoid():
        return {"min": None, "max": None, "size": None}
    extent = box.Get()
    low, high = list(extent[:3]), list(extent[3:])
    return {"min": low, "max": high, "size": [b - a for a, b in zip(low, high)]}


def _boolean_shape(operation, arguments, tools):
    classes = {"common": BRepAlgoAPI_Common, "cut": BRepAlgoAPI_Cut, "fuse": BRepAlgoAPI_Fuse}
    algorithm = classes[operation]()
    argument_list, tool_list = TopTools_ListOfShape(), TopTools_ListOfShape()
    for shape in arguments:
        argument_list.Append(shape.wrapped)
    for shape in tools:
        tool_list.Append(shape.wrapped)
    # Fresh, explicitly configured operations avoid the overloaded Common shortcut.
    algorithm.SetArguments(argument_list)
    algorithm.SetTools(tool_list)
    algorithm.SetNonDestructive(True)
    algorithm.SetRunParallel(False)
    algorithm.Build()
    if not algorithm.IsDone() or algorithm.Shape().IsNull():
        raise ValueError(f"OCCT {operation} did not produce a completed shape")
    result = cq.Shape.cast(algorithm.Shape())
    if not result.isValid():
        raise ValueError(f"OCCT {operation} produced an invalid BRep")
    return result


def _solid_volume(solid):
    if solid.ShapeType() != "Solid" or not solid.isValid():
        raise ValueError("Mass evaluation requires a valid solid")
    shells = solid.Shells()
    if not shells or not all(BRep_Tool.IsClosed_s(s.wrapped) for s in shells):
        raise ValueError("Mass evaluation requires closed solid boundaries")
    properties = GProp_GProps()
    BRepGProp.VolumeProperties_s(solid.wrapped, properties, True, False, False)
    volume = properties.Mass()
    if not math.isfinite(volume) or volume <= 0:
        raise ValueError("Solid has non-positive or non-finite oriented volume")
    return float(volume)


def _solid_union(shape):
    """Return material union and volume; shells/faces never become mass proxies."""
    if not shape.isValid():
        raise ValueError("Input BRep is invalid")
    solids = shape.Solids()
    if not solids:
        raise ValueError("Input has no solid components")
    component_volumes = [_solid_volume(solid) for solid in solids]
    material = solids[0] if len(solids) == 1 else _boolean_shape("fuse", solids[:1], solids[1:])
    union_solids = material.Solids()
    if not union_solids:
        raise ValueError("Material union unexpectedly contains no solids")
    volume = sum(_solid_volume(solid) for solid in union_solids)
    tolerance = max(1e-8, sum(component_volumes) * 1e-8)
    if volume > sum(component_volumes) + tolerance or volume < max(component_volumes) - tolerance:
        raise ValueError("Material union violates component-volume physical bounds")
    return material, volume


def shape_statistics(shape: cq.Shape) -> dict:
    """Report topology and true material volume, or an explicit unavailable reason."""
    is_null = shape.wrapped.IsNull()
    valid = not is_null and shape.isValid()
    solids, shells = ([] if is_null else shape.Solids()), ([] if is_null else shape.Shells())
    result = {
        "valid": valid,
        "root_type": "NULL" if is_null else shape.ShapeType().upper(),
        "closed": bool(shells) and all(BRep_Tool.IsClosed_s(s.wrapped) for s in shells),
        "solids": len(solids),
        "faces": 0 if is_null else len(shape.Faces()),
        "edges": 0 if is_null else len(shape.Edges()),
        "vertices": 0 if is_null else len(shape.Vertices()),
        "component_count": len(solids),
        "bounds_mm": bounds(shape),
        "material_volume_mm3": None,
        "component_volume_sum_mm3": None,
        "union_component_count": None,
        "material_volume_status": "surface_only" if valid and not solids else "failure",
        "material_volume_reason": "No solids: only surface/topological geometry is available" if valid and not solids else "Invalid or null BRep",
    }
    if valid and solids:
        try:
            material, volume = _solid_union(shape)
            result.update(
                material_volume_mm3=volume,
                component_volume_sum_mm3=sum(_solid_volume(s) for s in solids),
                union_component_count=len(material.Solids()),
                material_volume_status="ok",
                material_volume_reason=None,
            )
        except Exception as error:
            result["material_volume_reason"] = str(error)
    return result


def tessellate(shape: cq.Shape, tolerance=0.12):
    """Return display-mesh vertices (N, 3) and triangles (M, 3) in mm."""
    if not math.isfinite(tolerance) or tolerance <= 0:
        raise ValueError("Tessellation tolerance must be finite and positive")
    vertices, triangles = shape.tessellate(tolerance, angularTolerance=0.1)
    return (
        np.asarray([vertex.toTuple() for vertex in vertices], dtype=np.float64).reshape(-1, 3),
        np.asarray(triangles, dtype=np.int64).reshape(-1, 3),
    )


def _xyz(vector):
    return [float(vector.X()), float(vector.Y()), float(vector.Z())]


def inspect_step(path: Path) -> dict:
    """Inspect STEP topology, original units and analytic face evidence; write nothing."""
    path = Path(path)
    shape, units = _read_step(path)
    result = shape_statistics(shape)
    result.update(
        sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
        size_bytes=path.stat().st_size,
        declared_length_units=units["length"],
        input_units=units,
        output_length_unit="mm",
        face_types=dict(Counter(face.geomType() for face in shape.Faces())),
        analytic_faces=[],
        geometry_evidence_errors=[],
    )
    for index, face in enumerate(shape.Faces(), 1):
        kind = face.geomType()
        if kind not in {"PLANE", "CYLINDER", "CONE", "SPHERE", "TORUS"}:
            continue
        try:
            adaptor = BRepAdaptor_Surface(face.wrapped, True)
            evidence = {"face_index": index, "type": kind, "area_mm2": float(face.Area())}
            if kind == "PLANE":
                surface = adaptor.Plane()
            elif kind == "CYLINDER":
                surface = adaptor.Cylinder()
                evidence["radius_mm"] = surface.Radius()
            elif kind == "CONE":
                surface = adaptor.Cone()
                evidence.update(reference_radius_mm=surface.RefRadius(), semi_angle_rad=surface.SemiAngle())
            elif kind == "SPHERE":
                surface = adaptor.Sphere()
                evidence["radius_mm"] = surface.Radius()
            else:
                surface = adaptor.Torus()
                evidence.update(major_radius_mm=surface.MajorRadius(), minor_radius_mm=surface.MinorRadius())
            evidence.update(origin_mm=_xyz(surface.Location()), axis_direction=_xyz(surface.Axis().Direction()))
            result["analytic_faces"].append(evidence)
        except Exception as error:
            result["geometry_evidence_errors"].append(f"Face {index}: {error}")
    return result
