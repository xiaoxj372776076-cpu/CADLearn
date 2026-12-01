"""Isolated STEP/B-Rep read check, not assembly-process certification."""

from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path

from .gallery_step import sha_file


def inspect(path):
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.BRepCheck import BRepCheck_Analyzer
    from OCP.IFSelect import IFSelect_RetDone
    from OCP.STEPControl import STEPControl_Reader
    from OCP.TopAbs import TopAbs_FACE, TopAbs_SOLID
    from OCP.TopExp import TopExp
    from OCP.TopTools import TopTools_IndexedMapOfShape
    from OCP.TopoDS import TopoDS

    result = {"source_sha256": sha_file(path), "status": "failed", "errors": [],
              "faces": 0, "solids": 0, "surface_types": {}, "brep_valid": None,
              "assembly_process_verified": False, "part_to_assembly_matching_verified": False}
    reader = STEPControl_Reader()
    if reader.ReadFile(str(path)) != IFSelect_RetDone:
        result["errors"].append("OCCT STEP reader failed")
        return result
    reader.SetSystemLengthUnit(1.0)
    reader.TransferRoots()
    shape = reader.OneShape()
    if shape.IsNull():
        result["errors"].append("STEP transferred no geometry")
        return result
    faces, solids = TopTools_IndexedMapOfShape(), TopTools_IndexedMapOfShape()
    TopExp.MapShapes_s(shape, TopAbs_FACE, faces)
    TopExp.MapShapes_s(shape, TopAbs_SOLID, solids)
    result["faces"], result["solids"] = faces.Extent(), solids.Extent()
    if faces.Extent() == 0:
        result["errors"].append("No B-Rep faces in STEP")
        return result
    types = Counter()
    for index in range(1, faces.Extent() + 1):
        face = TopoDS.Face_s(faces.FindKey(index))
        types[str(BRepAdaptor_Surface(face).GetType()).split(".")[-1].removeprefix("GeomAbs_")] += 1
    result["surface_types"] = dict(sorted(types.items()))
    result["brep_valid"] = bool(BRepCheck_Analyzer(shape).IsValid())
    result["status"] = "ok"
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path)
    args = parser.parse_args(argv)
    try:
        result = inspect(args.path)
    except Exception as error:
        result = {"source_sha256": sha_file(args.path), "status": "failed", "errors": [str(error)[:500]]}
    print(json.dumps(result, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
