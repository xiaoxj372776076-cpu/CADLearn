"""Diagnose frozen Pololu overlap metrics without changing their evaluation pose."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from pathlib import Path

import cadquery as cq
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

from drawing_to_cadquery.geometry import shape_statistics, transform_shape, voxel_union_iou


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def inspect_boolean_input(shape: cq.Shape) -> dict:
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Check

    started = time.monotonic()
    check = BRepAlgoAPI_Check(shape.wrapped, True, True)
    return {
        "method": "BRepAlgoAPI_Check with short-edge and self-intersection tests enabled",
        "valid_for_boolean": bool(check.IsValid()),
        "has_errors": bool(check.HasErrors()),
        "has_warnings": bool(check.HasWarnings()),
        "seconds": round(time.monotonic() - started, 3),
        "faults": [
            {
                "status": str(fault.GetCheckStatus()),
                "faulty_shapes_1": len(list(fault.GetFaultyShapes1())),
                "faulty_shapes_2": len(list(fault.GetFaultyShapes2())),
            }
            for fault in check.Result()
        ],
    }


def inspect_common(source: cq.Shape, target: cq.Shape, construction: str = "constructor_then_rebuild") -> dict:
    from OCP.TopTools import TopTools_ListOfShape

    started = time.monotonic()
    if construction == "fresh_configured_once":
        arguments = TopTools_ListOfShape()
        arguments.Append(source.wrapped)
        tools = TopTools_ListOfShape()
        tools.Append(target.wrapped)
        operation = BRepAlgoAPI_Common()
        operation.SetArguments(arguments)
        operation.SetTools(tools)
        operation.SetFuzzyValue(1e-7)
        operation.Build()
    else:
        operation = BRepAlgoAPI_Common(source.wrapped, target.wrapped)
        if construction == "constructor_then_rebuild":
            operation.SetFuzzyValue(1e-7)
            operation.Build()
        elif construction != "constructor_only":
            raise ValueError(f"Unknown Boolean construction: {construction}")
    result = {
        "done": bool(operation.IsDone()),
        "seconds": round(time.monotonic() - started, 3),
        "construction": construction,
        "fuzzy_tolerance_mm": float(operation.FuzzyValue()),
        "source_root_type": str(source.wrapped.ShapeType()),
        "target_root_type": str(target.wrapped.ShapeType()),
    }
    if hasattr(operation, "HasErrors"):
        result["has_errors"] = bool(operation.HasErrors())
    if hasattr(operation, "HasWarnings"):
        result["has_warnings"] = bool(operation.HasWarnings())
    if not operation.IsDone():
        return result
    wrapped = operation.Shape()
    result["null"] = bool(wrapped.IsNull())
    if wrapped.IsNull():
        return result
    shape = cq.Shape.cast(wrapped)
    solids = shape.Solids()
    result.update(
        root_shape_type=str(wrapped.ShapeType()),
        valid=bool(shape.isValid()),
        solids=len(solids),
        shells=len(shape.Shells()),
        faces=len(shape.Faces()),
        wires=len(shape.Wires()),
        edges=len(shape.Edges()),
        vertices=len(shape.Vertices()),
        solid_volume_sum_mm3=sum(float(solid.Volume()) for solid in solids),
        raw_shape_mass_volume_mm3=float(shape.Volume()),
    )
    source_volume = sum(float(solid.Volume()) for solid in source.Solids())
    target_volume = sum(float(solid.Volume()) for solid in target.Solids())
    if result["valid"] and solids:
        intersection = result["solid_volume_sum_mm3"]
        result["valid_solid_iou"] = intersection / (source_volume + target_volume - intersection)
    elif result["faces"] or result["shells"]:
        result["diagnostic"] = "Non-solid or invalid common output is not evidence of zero material overlap."
    else:
        result["diagnostic"] = "Empty common output needs an independent occupancy check."
    return result


def diagnose(product_id: str, resolutions: list[int], validation: dict | None = None, variants: bool = False) -> dict:
    validation_path = ROOT / "drawing_to_cadquery" / "outputs" / f"pololu_{product_id}" / "validation.json"
    if validation is None:
        validation = json.loads(validation_path.read_text())
    generated_path = Path(validation["artifacts"]["step"])
    reference_path = Path(validation["reference_step"])
    source = cq.importers.importStep(str(generated_path)).val()
    target = cq.importers.importStep(str(reference_path)).val()
    registration = validation["metrics"]["registration"]
    aligned = transform_shape(source, registration)
    result = {
        "product_id": product_id,
        "scope": "Evaluation debugging only. Re-imported frozen STEP artifacts at their stored rigid pose; no registration search or builder changes.",
        "validation_path": str(validation_path),
        "validation_sha256": sha256(validation_path),
        "generated_step": str(generated_path),
        "generated_step_sha256": sha256(generated_path),
        "reference_step": str(reference_path),
        "reference_step_sha256": sha256(reference_path),
        "builder_source_sha256": validation["builder_source_sha256"],
        "stored_registration": registration,
        "stored_overlap": validation["metrics"]["overlap"],
        "stored_exact_overlap_error": validation["metrics"]["exact_overlap_error"],
        "aligned_reimported_statistics": shape_statistics(aligned),
        "reference_reimported_statistics": shape_statistics(target),
        "raw_common": inspect_common(aligned, target),
        "approximate_occupancy": [],
    }
    print(json.dumps({"product_id": product_id, "raw_common": result["raw_common"]}), flush=True)
    if variants:
        result["solid_container_common"] = inspect_common(aligned.Solids()[0], target.Solids()[0])
        print(json.dumps({"product_id": product_id, "solid_container_common": result["solid_container_common"]}), flush=True)
        for construction in ("constructor_only", "fresh_configured_once"):
            result[construction] = inspect_common(aligned, target, construction)
            print(json.dumps({"product_id": product_id, construction: result[construction]}), flush=True)
        result["boolean_input_checks"] = {
            "aligned_generated": inspect_boolean_input(aligned),
            "reference": inspect_boolean_input(target),
        }
        print(json.dumps({"product_id": product_id, "boolean_input_checks": result["boolean_input_checks"]}), flush=True)
    for resolution in resolutions:
        overlap = voxel_union_iou(aligned, target, resolution)
        overlap["resolution"] = resolution
        result["approximate_occupancy"].append(overlap)
        print(json.dumps({"product_id": product_id, "occupancy": overlap}), flush=True)
    if sha256(validation_path) != result["validation_sha256"]:
        result["warning"] = "Validation file changed concurrently after diagnostic inputs were captured."
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--products", nargs="+", default=["1994", "1999"])
    parser.add_argument("--resolutions", nargs="+", type=int, default=[32, 48])
    parser.add_argument("--raw-only", action="store_true")
    parser.add_argument("--boolean-variants", action="store_true")
    parser.add_argument("--output", type=Path, default=Path(__file__).with_name("overlap_diagnostic.json"))
    args = parser.parse_args()
    snapshots = {
        product_id: json.loads((ROOT / "drawing_to_cadquery" / "outputs" / f"pololu_{product_id}" / "validation.json").read_text())
        for product_id in args.products
    }
    resolutions = [] if args.raw_only else args.resolutions
    results = [diagnose(product_id, resolutions, snapshots[product_id], args.boolean_variants) for product_id in args.products]
    args.output.write_text(json.dumps({"products": results}, indent=2) + "\n")
    print(f"Wrote {args.output}", flush=True)


if __name__ == "__main__":
    main()
