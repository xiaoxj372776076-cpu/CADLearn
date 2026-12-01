"""Build eleven drawing-only baselines, then independently compare their STEP references.

Run from the workspace with:
    .venv/bin/python -B -m drawing_to_cadquery.run_validation
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import html
import importlib.util
import json
import multiprocessing
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo


ROOT = Path(__file__).resolve().parent
WORKSPACE = ROOT.parent
CORPUS = WORKSPACE / "cad_corpus"
BUILDERS = {
    **{f"pololu:{product}": "pololu" for product in ("1994", "1996", "1999", "2693")},
    **{f"zaber:{product}": "zaber_controllers" for product in ("E-MCC1", "E-MCC2", "E-MCC3")},
    **{f"zaber:{product}": "zaber_motion" for product in ("HL04", "X-NMS17", "X-ADR130B100B-SAE53D12", "X-ADR250B100B-SAE53D12")},
}
THRESHOLDS = {"single_solid_iou_at_least": 0.98, "maximum_aligned_bbox_error_mm_at_most": 0.1}


def digest_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def dump_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=True, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def slug(pair_id: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", pair_id.lower()).strip("_")


def verify_builder_source(source: str) -> None:
    allowed_imports = {"__future__", "cadquery", "math", "typing", "dataclasses", "copy"}
    prohibited_attributes = {"importers", "importStep", "ReadFile", "read_text", "read_bytes", "open", "load", "read", "write_text", "write_bytes"}
    prohibited_calls = {"open", "eval", "exec", "__import__"}
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.split(".")[0] not in allowed_imports:
                    raise ValueError(f"builder import is not permitted: {alias.name}")
        if isinstance(node, ast.ImportFrom) and (node.module or "").split(".")[0] not in allowed_imports:
            raise ValueError(f"builder import is not permitted: {node.module}")
        if isinstance(node, ast.Attribute) and node.attr in prohibited_attributes:
            raise ValueError(f"builder contains a file/reference API: {node.attr}")
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in prohibited_calls:
            raise ValueError(f"builder contains a prohibited dynamic/file call: {node.func.id}")


def load_pairs() -> list[dict]:
    pairs = {}
    with (CORPUS / "pair_index.jsonl").open(encoding="utf-8") as stream:
        for line in stream:
            record = json.loads(line)
            if record.get("pair_id") in BUILDERS:
                if record["pair_id"] in pairs:
                    raise ValueError("duplicate pair ID")
                pairs[record["pair_id"]] = record
    if set(pairs) != set(BUILDERS):
        raise ValueError("the selected eleven published pairs are incomplete")
    for record in pairs.values():
        if record["pairing_scope"] != "exact_product" or record["association_status"] != "acquired_published_association":
            raise ValueError("only acquired exact-product associations may be used")
        if len(record["drawing_files"]) != 1 or len(record["step_files"]) != 1:
            raise ValueError("this experiment requires one drawing PDF and one STEP per product")
        for relative in record["drawing_files"] + record["step_files"]:
            path = (CORPUS / relative).resolve()
            if not path.is_relative_to(CORPUS.resolve()) or not path.is_file():
                raise ValueError("asset path is missing or outside the corpus")
            if not re.fullmatch(r"[0-9a-f]{64}", path.stem) or digest_file(path) != path.stem:
                raise ValueError(f"source integrity check failed: {path.name}")
    return [pairs[pair_id] for pair_id in BUILDERS]


def read_reference(path: Path):
    import cadquery as cq
    from OCP.IFSelect import IFSelect_RetDone
    from OCP.STEPControl import STEPControl_Reader
    from OCP.TColStd import TColStd_SequenceOfAsciiString

    reader = STEPControl_Reader()
    if reader.ReadFile(str(path)) != IFSelect_RetDone:
        raise ValueError("reference STEP cannot be read")
    sequences = [TColStd_SequenceOfAsciiString() for _ in range(3)]
    reader.FileUnits(*sequences)
    length_units = [sequences[0].Value(index).ToCString() for index in range(1, sequences[0].Length() + 1)]
    reader.SetSystemLengthUnit(1.0)
    reader.TransferRoots()
    shape = reader.OneShape()
    if shape.IsNull():
        raise ValueError("reference STEP has no shape")
    return cq.Shape.cast(shape), {"declared_length_units": length_units, "import_length_unit": "mm"}


def render_comparison(output: Path, product_id: str, metrics: dict, source_mesh: tuple, target_mesh: tuple) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import numpy as np
    from mpl_toolkits.mplot3d.art3d import Poly3DCollection

    rotation = np.asarray(metrics["registration"]["rotation"])
    translation = np.asarray(metrics["registration"]["translation_mm"])
    reconstructed_vertices = source_mesh[0] @ rotation.T + translation
    all_vertices = np.vstack((reconstructed_vertices, target_mesh[0]))
    center = (all_vertices.min(axis=0) + all_vertices.max(axis=0)) / 2
    extent = max(float(np.ptp(all_vertices, axis=0).max()) * 0.58, 1.0)
    fig = plt.figure(figsize=(11, 4.4), facecolor="#f2f0e8")
    meshes = [(target_mesh[0], target_mesh[1], "Published STEP reference", "#426b83"),
              (reconstructed_vertices, source_mesh[1], "Drawing-only CadQuery", "#bc6b37")]
    for index, (vertices, triangles, label, color) in enumerate(meshes, start=1):
        axis = fig.add_subplot(1, 2, index, projection="3d", computed_zorder=False)
        axis.set_facecolor("#f2f0e8")
        collection = Poly3DCollection(vertices[triangles], facecolor=color, edgecolor="#24343c", linewidth=0.07, alpha=1)
        axis.add_collection3d(collection)
        axis.set_xlim(center[0] - extent, center[0] + extent)
        axis.set_ylim(center[1] - extent, center[1] + extent)
        axis.set_zlim(center[2] - extent, center[2] + extent)
        axis.set_box_aspect((1, 1, 1))
        axis.view_init(elev=24, azim=38)
        axis.set_axis_off()
        axis.set_title(label, fontsize=12, color="#24343c", pad=1)
    overlap = metrics["overlap"]
    method = ("sample estimate" if "sampled_points" in overlap else "grid estimate") if overlap["approximate"] else "Boolean volume"
    fig.suptitle(f"{product_id}  |  IoU {overlap['iou']:.3f} ({method})", fontsize=14, color="#24343c", y=0.98)
    fig.text(0.5, 0.015, "Same rigidly aligned pose and scale. Orange is constructed from PDF dimensions only.", ha="center", fontsize=9, color="#526269")
    fig.subplots_adjust(left=0, right=1, bottom=0.035, top=0.88, wspace=0)
    fig.savefig(output, dpi=145, facecolor=fig.get_facecolor())
    plt.close(fig)


def validate_pair(pair: dict, destination: Path, source_digest: str, samples: int, resolution: int, evaluator_hashes: dict) -> dict:
    import cadquery as cq
    from drawing_to_cadquery.geometry import compare_shapes, shape_statistics

    started = time.monotonic()
    pair_id = pair["pair_id"]
    product_id = pair["product_id"]
    directory = destination / "outputs" / slug(pair_id)
    directory.mkdir(parents=True, exist_ok=True)
    record = {
        "pair_id": pair_id, "product_id": product_id,
        "status": "failed", "baseline_tier": "nominal_single_part" if pair_id.startswith("pololu:") else "partial_external_geometry",
        "source_pdf": str(CORPUS / pair["drawing_files"][0]),
        "reference_step": str(CORPUS / pair["step_files"][0]),
        "source_pages": pair["source_pages"], "licenses": pair["licenses"],
        "drawing_sha256": Path(pair["drawing_files"][0]).stem,
        "reference_step_sha256": Path(pair["step_files"][0]).stem,
        "builder_source_sha256": source_digest,
        "evaluator_sha256": evaluator_hashes,
        "allowed_for_training": False,
        "training_note": "Local experimental reference; intended-use and redistribution rights are not approved.",
        "complete_drawing_to_step_consistency_verified": False,
        "structured_assembly_process": None,
    }
    try:
        for name, expected_hash in evaluator_hashes.items():
            if digest_file(ROOT / name) != expected_hash:
                raise ValueError(f"evaluator changed during the frozen run: {name}")
        module_path = ROOT / "models" / f"{BUILDERS[pair_id]}.py"
        source = module_path.read_text(encoding="utf-8")
        if digest_file(module_path) != source_digest:
            raise ValueError("builder changed after the validation run was frozen")
        verify_builder_source(source)
        module_spec = importlib.util.spec_from_file_location(f"drawing_builder_{slug(pair_id)}", module_path)
        module = importlib.util.module_from_spec(module_spec)
        sys.modules[module_spec.name] = module
        module_spec.loader.exec_module(module)
        model_spec = json.loads(json.dumps(module.SPECS[product_id], allow_nan=False))
        for required in ("dimensions_mm", "dimension_evidence", "reconstruction_scope", "assumptions", "omitted_features", "coordinate_system"):
            if required not in model_spec:
                raise ValueError(f"builder lacks specification field: {required}")
        shape = module.build(product_id)
        if not isinstance(shape, cq.Shape) or not shape.Solids() or not shape.isValid():
            raise ValueError("builder must return a valid cq.Shape containing solids")
        record["drawing_specification"] = model_spec
        record["reconstructed_statistics_before_reference_import"] = shape_statistics(shape)
        step_path = directory / "reconstructed.step"
        stl_path = directory / "reconstructed.stl"
        code_path = directory / "reconstruction.py"
        # Freeze the actual program and output before any reference geometry is read.
        standalone = (f"# Drawing-only reconstruction for {pair_id}.\n"
                      f"# Drawing SHA-256: {record['drawing_sha256']}\n"
                      "# Original source rights still apply; not approved for dataset redistribution.\n" + source +
                      f"\n\nresult = build({product_id!r})\n"
                      "if 'show_object' in globals():\n    show_object(result)\n"
                      "if __name__ == '__main__':\n    import sys\n"
                      "    target = sys.argv[1] if len(sys.argv) > 1 else 'reconstructed.step'\n"
                      "    cq.exporters.export(result, target)\n")
        compile(standalone, str(code_path), "exec")
        code_path.write_text(standalone, encoding="utf-8")
        namespace = {"__name__": "cadquery_reconstruction_artifact"}
        exec(compile(standalone, str(code_path), "exec"), namespace)
        independent_shape = namespace["result"]
        independent_statistics = shape_statistics(independent_shape)
        expected_statistics = record["reconstructed_statistics_before_reference_import"]
        if (not independent_statistics["valid"] or independent_statistics["solids"] != expected_statistics["solids"]
                or abs(independent_statistics["sum_of_solid_volumes_mm3"] - expected_statistics["sum_of_solid_volumes_mm3"]) > 1e-6):
            raise ValueError("standalone CadQuery artifact does not reproduce the builder output")
        record["standalone_code_rebuild"] = {"passed": True, "statistics": independent_statistics}
        cq.exporters.export(shape, str(step_path))
        cq.exporters.export(shape, str(stl_path), tolerance=0.05, angularTolerance=0.15)
        record["artifacts"] = {"cadquery_code": str(code_path), "step": str(step_path), "stl": str(stl_path)}
        record["artifact_sha256"] = {name: digest_file(Path(path)) for name, path in record["artifacts"].items()}
        record["build_frozen_before_reference_import"] = True
        record["build_frozen_at"] = datetime.now(ZoneInfo("Asia/Shanghai")).isoformat()
        dump_json(directory / "drawing_specification.json", model_spec)
        dump_json(directory / "build_snapshot.json", record)
        reference_path = Path(record["reference_step"])
        if digest_file(reference_path) != record["reference_step_sha256"]:
            raise ValueError("reference changed after the source-integrity audit")
        record["reference_import_started_at"] = datetime.now(ZoneInfo("Asia/Shanghai")).isoformat()
        reference, unit_record = read_reference(reference_path)
        metrics, aligned, source_mesh, target_mesh = compare_shapes(shape, reference, samples, resolution)
        record["reference_units"] = unit_record
        record["metrics"] = metrics
        reimported, output_units = read_reference(step_path)
        roundtrip = shape_statistics(reimported)
        expected = record["reconstructed_statistics_before_reference_import"]
        volume_difference = abs(roundtrip["sum_of_solid_volumes_mm3"] - expected["sum_of_solid_volumes_mm3"])
        if not roundtrip["valid"] or roundtrip["solids"] != expected["solids"] or volume_difference > max(expected["sum_of_solid_volumes_mm3"] * 1e-6, 1e-5):
            raise ValueError("exported reconstruction failed STEP round-trip validation")
        record["step_roundtrip"] = {"passed": True, "units": output_units, "volume_difference_mm3": volume_difference, "statistics": roundtrip}
        close = (record["baseline_tier"] == "nominal_single_part" and not metrics["overlap"]["approximate"]
                 and metrics["overlap"]["iou"] >= THRESHOLDS["single_solid_iou_at_least"]
                 and metrics["maximum_aligned_bbox_size_error_mm"] <= THRESHOLDS["maximum_aligned_bbox_error_mm_at_most"])
        record["status"] = "close_single_solid_baseline" if close else "partial_or_mismatched_baseline"
        record["nominal_geometry_close_threshold_passed"] = close
        record["thresholds"] = THRESHOLDS
        preview = directory / "comparison.png"
        render_comparison(preview, product_id, metrics, source_mesh, target_mesh)
        record["artifacts"]["comparison"] = str(preview)
    except Exception as error:
        record["status"] = "failed"
        record["error"] = f"{type(error).__name__}: {error}"
    record["elapsed_seconds"] = round(time.monotonic() - started, 3)
    dump_json(directory / "validation.json", record)
    return record


def worker_entry(connection, pair: dict, destination: str, source_digest: str, samples: int, resolution: int, evaluator_hashes: dict) -> None:
    log_path = Path(destination) / "outputs" / slug(pair["pair_id"]) / "worker.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("a", encoding="utf-8") as log:
        os.dup2(log.fileno(), 1)
        os.dup2(log.fileno(), 2)
        try:
            connection.send(validate_pair(pair, Path(destination), source_digest, samples, resolution, evaluator_hashes))
        finally:
            connection.close()


def run_isolated(pair: dict, destination: Path, source_digest: str, samples: int, resolution: int, timeout: float, evaluator_hashes: dict) -> dict:
    context = multiprocessing.get_context("spawn")
    receiver, sender = context.Pipe(duplex=False)
    process = context.Process(target=worker_entry, args=(sender, pair, str(destination), source_digest, samples, resolution, evaluator_hashes))
    process.start()
    sender.close()
    deadline = time.monotonic() + timeout
    record = None
    while time.monotonic() < deadline:
        if receiver.poll(min(0.25, max(deadline - time.monotonic(), 0))):
            try:
                record = receiver.recv()
            except EOFError:
                break
            break
        if not process.is_alive():
            break
    if record is None:
        snapshot = destination / "outputs" / slug(pair["pair_id"]) / "build_snapshot.json"
        record = json.loads(snapshot.read_text(encoding="utf-8")) if snapshot.exists() else {"pair_id": pair["pair_id"], "product_id": pair["product_id"]}
        record.update({"status": "failed", "error": "isolated worker timed out or exited without a result", "worker_timeout_seconds": timeout})
        dump_json(destination / "outputs" / slug(pair["pair_id"]) / "validation.json", record)
    if process.is_alive():
        process.terminate()
    process.join(10)
    if process.is_alive():
        process.kill()
        process.join(5)
    receiver.close()
    return record


def write_report(destination: Path, records: list[dict], summary: dict) -> None:
    def link(path: str, label: str) -> str:
        relative = os.path.relpath(path, destination)
        return f'<a href="{html.escape(relative, quote=True)}">{html.escape(label)}</a>'

    cards = []
    for record in records:
        artifacts = record.get("artifacts", {})
        metrics = record.get("metrics", {})
        overlap = metrics.get("overlap", {})
        value = f"{overlap['iou']:.4f}" if "iou" in overlap else "Not measured"
        method = ("sample estimate" if "sampled_points" in overlap else "voxel estimate") if overlap.get("approximate") else "Boolean volume"
        preview = link(artifacts["comparison"], "Full-size comparison") if "comparison" in artifacts else ""
        image = (f'<img loading="lazy" src="{html.escape(os.path.relpath(artifacts["comparison"], destination), quote=True)}" alt="Reference and reconstruction of {html.escape(record["product_id"])}">' if "comparison" in artifacts else "")
        artifact_links = " | ".join(link(path, name) for name, path in artifacts.items() if name != "comparison")
        source = link(record["source_pdf"], "Published drawing") if "source_pdf" in record else ""
        error = f'<p class="warning">{html.escape(record["error"])}</p>' if record.get("error") else ""
        specification = record.get("drawing_specification", {})
        omissions = " ".join(specification.get("omitted_features", []))
        metric_notice = (f'<p class="warning">Boolean fallback: {html.escape(metrics["exact_overlap_error"])}</p>' if metrics.get("exact_overlap_error") else "")
        cards.append(f'<article><h2>{html.escape(record["product_id"])}</h2>{image}<p class="measure">IoU {value} <small>{method}</small></p><p>{html.escape(record["status"])}</p><p>{html.escape(specification.get("reconstruction_scope", ""))}</p><p class="links">{artifact_links}</p><p>{source} | {preview}</p><details><summary>Omitted or underdetermined features</summary><p>{html.escape(omissions)}</p></details>{metric_notice}{error}</article>')
    document = f'''<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Drawing to CadQuery Validation</title><style>
:root{{--paper:#f2f0e8;--ink:#23343b;--line:#b9c3c0;--blue:#426b83;--rust:#bc6b37}}
body{{margin:0;background:linear-gradient(140deg,var(--paper),#e2e9e8);color:var(--ink);font-family:Georgia,serif;line-height:1.5}}
main{{max-width:1280px;margin:auto;padding:32px 24px}}h1{{font-size:clamp(28px,5vw,48px);line-height:1.1;margin:10px 0 18px}}h2{{font-size:20px;margin:0 0 12px;overflow-wrap:anywhere}}
.eyebrow{{letter-spacing:.12em;text-transform:uppercase;font-size:12px;color:var(--blue)}}.intro{{max-width:900px}}.warning{{color:#944514}}.grid{{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:20px;margin-top:30px}}
article{{background:#ffffffc4;border:1px solid var(--line);padding:20px;min-width:0}}img{{display:block;width:100%;height:auto}}a{{color:var(--blue)}}.measure{{font-size:24px;margin:12px 0}}small{{font-size:13px;color:var(--rust)}}.links{{font-family:monospace;font-size:13px}}details{{font-size:14px}}@media(max-width:750px){{.grid{{grid-template-columns:1fr}}main{{padding:20px 14px}}}}
</style></head><body><main><p class="eyebrow">Local engineering experiment / {html.escape(summary['completed_at'])}</p>
<h1>Drawing to CadQuery Validation</h1><div class="intro"><p>{summary['built_models']} drawing-only baselines built; {summary['comparisons_completed']} independent STEP comparisons completed. {summary['close_single_solid_baselines']} meet the preliminary single-solid IoU/envelope threshold.</p>
<p>Blue: published STEP. Orange: executable CadQuery reconstructed from the published PDF. Pose registration permits rotation and translation only, never scaling. Builder programs and exports are frozen before reference geometry is imported.</p>
<p class="warning">These are nominal or partial baselines, not fully verified manufacturing models. Threads, undimensioned geometry and internal assembly details remain underdetermined. Coarse voxel IoU can miss thin features. Public download does not establish training or redistribution permission.</p>
<p><a href="results.json">Complete measurements and assumptions</a> | <a href="summary.json">Summary</a></p></div><section class="grid">{''.join(cards)}</section></main></body></html>'''
    (destination / "report.html").write_text(document, encoding="utf-8")
    index = []
    for record in records:
        artifacts = record.get("artifacts", {})
        paths = {name: os.path.relpath(path, destination) for name, path in artifacts.items()}
        entry = {
            "pair_id": record["pair_id"], "product_id": record["product_id"],
            "drawing": os.path.relpath(record["source_pdf"], destination) if "source_pdf" in record else None,
            "reference_step": os.path.relpath(record["reference_step"], destination) if "reference_step" in record else None,
            "cadquery_code": paths.get("cadquery_code"), "reconstructed_step": paths.get("step"),
            "stl": paths.get("stl"), "comparison": paths.get("comparison"),
            "specification": f"outputs/{slug(record['pair_id'])}/drawing_specification.json",
            "validation": f"outputs/{slug(record['pair_id'])}/validation.json",
            "status": record["status"], "baseline_tier": record.get("baseline_tier"),
            "licenses": record.get("licenses"), "source_pages": record.get("source_pages"),
            "allowed_for_training": False, "assembly_process": None,
        }
        index.append(json.dumps(entry, ensure_ascii=True, allow_nan=False))
    (destination / "dataset_index.jsonl").write_text("\n".join(index) + "\n", encoding="utf-8")
    from PIL import Image, ImageOps
    previews = [record["artifacts"]["comparison"] for record in records if "comparison" in record.get("artifacts", {})]
    if previews:
        canvas = Image.new("RGB", (1800, 260 * ((len(previews) + 2) // 3)), "#f2f0e8")
        for index, path in enumerate(previews):
            with Image.open(path) as image:
                thumbnail = ImageOps.contain(image.convert("RGB"), (600, 260))
                canvas.paste(thumbnail, (600 * (index % 3), 260 * (index // 3)))
        canvas.save(destination / "comparison_gallery.png")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pair-id", action="append", choices=list(BUILDERS))
    parser.add_argument("--output-root", type=Path, default=ROOT)
    parser.add_argument("--samples", type=int, default=5000)
    parser.add_argument("--grid-resolution", type=int, default=64)
    parser.add_argument("--timeout", type=float, default=240)
    args = parser.parse_args()
    if args.samples < 500 or args.samples > 50000 or args.timeout <= 0:
        parser.error("samples must be 500..50000 and timeout must be positive")
    if not 4 <= args.grid_resolution <= 128:
        parser.error("grid resolution must be 4..128")
    destination = args.output_root.resolve()
    destination.mkdir(parents=True, exist_ok=True)
    pairs = load_pairs()
    selected = [pair for pair in pairs if not args.pair_id or pair["pair_id"] in args.pair_id]
    fingerprints = {}
    evaluator_hashes = {name: digest_file(ROOT / name) for name in ("run_validation.py", "geometry.py", "circular_pose.py")}
    for pair in selected:
        path = ROOT / "models" / f"{BUILDERS[pair['pair_id']]}.py"
        verify_builder_source(path.read_text(encoding="utf-8"))
        fingerprints[pair["pair_id"]] = digest_file(path)
    records = []
    for pair in selected:
        print(json.dumps({"event": "starting", "pair_id": pair["pair_id"]}), flush=True)
        record = run_isolated(pair, destination, fingerprints[pair["pair_id"]], args.samples, args.grid_resolution, args.timeout, evaluator_hashes)
        records.append(record)
        print(json.dumps({"event": "finished", "pair_id": pair["pair_id"], "status": record["status"], "iou": record.get("metrics", {}).get("overlap", {}).get("iou"), "error": record.get("error")}), flush=True)
    dump_json(destination / "results.json", {"schema_version": "1.0", "records": records})
    summary = {
        "completed_at": datetime.now(ZoneInfo("Asia/Shanghai")).isoformat(),
        "requested_pairs": len(selected),
        "built_models": sum(bool(record.get("build_frozen_before_reference_import")) for record in records),
        "comparisons_completed": sum("metrics" in record for record in records),
        "step_roundtrips_passed": sum(record.get("step_roundtrip", {}).get("passed", False) for record in records),
        "standalone_program_rebuilds_passed": sum(record.get("standalone_code_rebuild", {}).get("passed", False) for record in records),
        "boolean_volume_comparisons": sum(record.get("metrics", {}).get("overlap", {}).get("approximate") is False for record in records),
        "voxel_occupancy_comparisons": sum("pitch_mm" in record.get("metrics", {}).get("overlap", {}) for record in records),
        "sampling_fallback_comparisons": sum("sampled_points" in record.get("metrics", {}).get("overlap", {}) for record in records),
        "close_single_solid_baselines": sum(record.get("nominal_geometry_close_threshold_passed", False) for record in records),
        "failed_records": sum(record["status"] == "failed" for record in records),
        "complete_manufacturing_models_verified": 0,
        "training_approved_models": 0,
        "samples_per_shape": args.samples, "grid_longest_axis_resolution": args.grid_resolution,
        "thresholds": THRESHOLDS,
        "scope": "Drawing-only, manually transcribed parametric baselines. References are used only after build/export freeze for rigid-pose evaluation. No scale fitting, hidden geometry reconstruction or assembly-process labels.",
        "cadquery_version": __import__("cadquery").__version__,
        "evaluator_sha256": evaluator_hashes,
    }
    dump_json(destination / "summary.json", summary)
    write_report(destination, records, summary)
    print(json.dumps(summary), flush=True)
    if summary["failed_records"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
