"""Inventory STEP definitions and instances, without claiming assembly feasibility.

XCAF preserves component references that a plain STEPControl OneShape reader
would flatten. Reported placements transform definition geometry into the root
coordinate frame; they are not mates, joints, or an assembly sequence.
"""

from __future__ import annotations

import hashlib
from pathlib import Path, PurePosixPath, PureWindowsPath
import re

from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.IFSelect import IFSelect_RetDone
from OCP.STEPCAFControl import STEPCAFControl_ExternFile, STEPCAFControl_Reader
from OCP.TCollection import TCollection_AsciiString, TCollection_ExtendedString
from OCP.TDataStd import TDataStd_Name
from OCP.TDF import TDF_Label, TDF_LabelSequence, TDF_Tool
from OCP.TDocStd import TDocStd_Document
from OCP.TColStd import TColStd_SequenceOfAsciiString
from OCP.TopAbs import (
    TopAbs_EDGE,
    TopAbs_FACE,
    TopAbs_SHELL,
    TopAbs_SOLID,
    TopAbs_VERTEX,
)
from OCP.TopExp import TopExp
from OCP.TopLoc import TopLoc_Location
from OCP.TopTools import TopTools_IndexedMapOfShape
from OCP.XCAFDoc import XCAFDoc_DocumentTool, XCAFDoc_ShapeTool


_STEP_STRING = re.compile(r"'((?:[^']|'')*)'")
_DOCUMENT_FILE = re.compile(r"\bDOCUMENT_FILE\s*\((.*?)\)\s*;", re.I | re.S)
_TOPOLOGY_TYPES = {
    "solids": TopAbs_SOLID,
    "shells": TopAbs_SHELL,
    "faces": TopAbs_FACE,
    "edges": TopAbs_EDGE,
    "vertices": TopAbs_VERTEX,
}


def _label_id(label):
    entry = TCollection_AsciiString()
    TDF_Tool.Entry_s(label, entry)
    return entry.ToCString()


def _name(label):
    attribute = TDataStd_Name()
    if label.FindAttribute(TDataStd_Name.GetID_s(), attribute):
        return attribute.Get().ToExtString()
    return None


def _placement(location):
    transform = location.Transformation()
    return [[float(transform.Value(i, j)) for j in range(1, 5)] for i in range(1, 4)]


def _topology(shape, check_validity):
    if shape.IsNull():
        return {"shape_type": "NULL", **dict.fromkeys(_TOPOLOGY_TYPES, 0), "valid": False}
    counts = {}
    for name, kind in _TOPOLOGY_TYPES.items():
        found = TopTools_IndexedMapOfShape()
        TopExp.MapShapes_s(shape, kind, found)
        counts[name] = found.Extent()
    return {
        "shape_type": str(shape.ShapeType()).split(".")[-1].removeprefix("TopAbs_"),
        **counts,
        "valid": bool(BRepCheck_Analyzer(shape).IsValid()) if check_validity else None,
    }


def _declared_external_files(path):
    """Recognize AP214 DOCUMENT_FILE references without executing their paths."""
    text = path.read_text(encoding="utf-8", errors="replace")
    names = []
    for record in _DOCUMENT_FILE.finditer(text):
        for value in _STEP_STRING.findall(record.group(1)):
            name = value.replace("''", "'")
            if Path(name).suffix.lower() in {".step", ".stp"} and name not in names:
                names.append(name)
    return names


def _external_references(path, seen=None):
    """Review transitive sibling references before OCCT can follow them."""
    root = path.parent.resolve()
    seen = set() if seen is None else seen
    records = []

    def visit(source):
        if source.resolve() in seen:
            return
        seen.add(source.resolve())
        for name in _declared_external_files(source):
            normalized = name.replace("\\", "/")
            relative = PurePosixPath(normalized)
            unsafe = relative.is_absolute() or bool(PureWindowsPath(name).drive) or ".." in relative.parts
            candidate = source.parent / normalized
            safe = not unsafe and candidate.resolve().is_relative_to(root)
            available = safe and candidate.is_file()
            records.append({
                "source_file": source.name,
                "name": name,
                "safe_relative_path": safe,
                "available": available,
                "read_status": None,
                "transfer_status": None,
                "resolved": None,
                "reader_registered": None,
            })
            if available:
                visit(candidate)

    visit(path)
    return records


def inspect_step(path: Path, *, check_validity=True, max_occurrences=50000, max_depth=128) -> dict:
    """Read a STEP with XCAF; return JSON-safe inventory including explicit failures.

    External AP214 STEP files must remain in their published relative layout.
    Availability is not successful transfer. An ``ok`` status means geometry was
    transferred, not that all external geometry is complete. Current OCP bindings
    do not expose external-file load handles reliably, so unresolved load states
    remain null. Unsupported reference encodings cannot be proven complete. Use
    an outer process timeout: OCCT transfer cannot be interrupted here.
    """
    if max_occurrences < 1 or max_depth < 1:
        raise ValueError("Inventory limits must be positive")
    path = Path(path).resolve()
    result = {
        "sha256": None,
        "size_bytes": None,
        "status": "read_failure",
        "read_status": None,
        "transfer_status": None,
        "input_units": None,
        "input_units_scope": "root_file",
        "output_length_unit": "mm",
        "step_root_count": 0,
        "free_shape_count": 0,
        "assembly_definition_count": 0,
        "leaf_definition_count": 0,
        "geometric_leaf_definition_count": 0,
        "leaf_occurrence_count": 0,
        "occurrence_count": 0,
        "definitions": [],
        "occurrences": [],
        "external_references": [],
        "external_resolution_status": "no_external_references",
        "hierarchy_truncated": False,
        "validity_checked": check_validity,
        "errors": [],
        "assembly_sequence_available": False,
        "assembly_feasibility": "not_evaluated",
    }
    try:
        result["size_bytes"] = path.stat().st_size
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(block)
        result["sha256"] = digest.hexdigest()
        result["external_references"] = _external_references(path)
        if any(not r["safe_relative_path"] for r in result["external_references"]):
            result["status"] = "unsafe_external_reference"
            result["errors"].append("External STEP references may not escape the input directory")
            return result

        reader = STEPCAFControl_Reader()
        reader.SetNameMode(True)
        read_status = reader.ReadFile(str(path))
        result["read_status"] = str(read_status).split(".")[-1]
        if read_status != IFSelect_RetDone:
            result["errors"].append("OCCT could not read STEP")
            return result
        basic = reader.ChangeReader()
        basic.SetSystemLengthUnit(1.0)
        result["step_root_count"] = basic.NbRootsForTransfer()
        lengths, angles, solid_angles = (TColStd_SequenceOfAsciiString() for _ in range(3))
        basic.FileUnits(lengths, angles, solid_angles)
        result["input_units"] = {
            key: [values.Value(i).ToCString() for i in range(1, values.Length() + 1)]
            for key, values in (("length", lengths), ("angle", angles), ("solid_angle", solid_angles))
        }
        document = TDocStd_Document(TCollection_ExtendedString("BinXCAF"))
        transferred = bool(reader.Transfer(document))
        result["transfer_status"] = transferred
        for reference in result["external_references"]:
            external = STEPCAFControl_ExternFile()
            reference["reader_registered"] = bool(reader.ExternFile(reference["name"], external))
            if reference["reader_registered"] and external.GetWS() is not None:
                status = external.GetLoadStatus()
                reference["read_status"] = str(status).split(".")[-1]
                reference["transfer_status"] = bool(external.GetTransferStatus())
                reference["resolved"] = status == IFSelect_RetDone and reference["transfer_status"]
            elif not reference["available"] or not reference["reader_registered"]:
                reference["resolved"] = False
        if result["external_references"]:
            result["external_resolution_status"] = (
                "missing_or_unregistered" if any(r["resolved"] is False for r in result["external_references"])
                else "load_status_unavailable" if any(r["resolved"] is None for r in result["external_references"])
                else "confirmed"
            )

        shape_tool = XCAFDoc_DocumentTool.ShapeTool_s(document.Main())
        free = TDF_LabelSequence()
        shape_tool.GetFreeShapes(free)
        result["free_shape_count"] = free.Length()
        definitions = {}

        def walk(label, parent_id, parent_location, ancestry, depth):
            if len(result["occurrences"]) >= max_occurrences or depth > max_depth:
                result["hierarchy_truncated"] = True
                return
            definition = TDF_Label()
            is_reference = XCAFDoc_ShapeTool.GetReferredShape_s(label, definition)
            if not is_reference:
                definition = label
            definition_id = _label_id(definition)
            world = parent_location.Multiplied(XCAFDoc_ShapeTool.GetLocation_s(label))
            is_assembly = bool(XCAFDoc_ShapeTool.IsAssembly_s(definition))
            if definition_id not in definitions:
                definitions[definition_id] = {
                    "definition_id": definition_id,
                    "name": _name(definition),
                    "is_assembly": is_assembly,
                    **_topology(XCAFDoc_ShapeTool.GetShape_s(definition), check_validity),
                }
            occurrence_id = f"occ_{len(result['occurrences']) + 1}"
            result["occurrences"].append({
                "occurrence_id": occurrence_id,
                "parent_occurrence_id": parent_id,
                "label_id": _label_id(label),
                "definition_id": definition_id,
                "name": _name(label),
                "is_reference": bool(is_reference),
                "is_assembly": is_assembly,
                "world_placement_3x4": _placement(world),
            })
            if definition_id in ancestry:
                result["errors"].append(f"Cycle at definition {definition_id}")
                result["hierarchy_truncated"] = True
                return
            if is_assembly:
                children = TDF_LabelSequence()
                XCAFDoc_ShapeTool.GetComponents_s(definition, children, False)
                for i in range(1, children.Length() + 1):
                    walk(children.Value(i), occurrence_id, world, ancestry | {definition_id}, depth + 1)

        for i in range(1, free.Length() + 1):
            walk(free.Value(i), None, TopLoc_Location(), set(), 0)
        result["definitions"] = list(definitions.values())
        result["assembly_definition_count"] = sum(d["is_assembly"] for d in definitions.values())
        result["leaf_definition_count"] = sum(not d["is_assembly"] for d in definitions.values())
        result["geometric_leaf_definition_count"] = sum(
            not d["is_assembly"] and bool(d["vertices"] or d["edges"] or d["faces"])
            for d in definitions.values()
        )
        result["leaf_occurrence_count"] = sum(not o["is_assembly"] for o in result["occurrences"])
        result["occurrence_count"] = len(result["occurrences"])
        has_geometry = any(d["vertices"] > 0 or d["edges"] > 0 or d["faces"] > 0 for d in definitions.values())
        unresolved = any(r["resolved"] is False for r in result["external_references"])
        if not has_geometry:
            result["status"] = "unresolved_external_reference" if unresolved else "empty_geometry"
        elif result["hierarchy_truncated"]:
            result["status"] = "partial_inventory"
        elif unresolved:
            result["status"] = "unresolved_external_reference"
        else:
            result["status"] = "ok" if transferred else "transfer_failure"
        return result
    except OSError as error:
        result["status"] = "read_failure"
        result["errors"].append(f"{type(error).__name__}: {error}")
        return result
    except Exception as error:
        result["status"] = "inspection_failure"
        result["errors"].append(f"{type(error).__name__}: {error}")
        return result
