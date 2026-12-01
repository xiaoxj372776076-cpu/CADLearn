"""Freeze editable programs, build without references, then evaluate exported STEP."""

from __future__ import annotations

import importlib.util
import importlib.metadata
import json
import multiprocessing
import platform
import time
import traceback
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from cadlearn.program_policy import audit_program, digest_file


def now() -> str:
    return datetime.now(ZoneInfo("Asia/Shanghai")).isoformat()


def dump_json(path: Path, value: dict | list) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def resolve_inside(root: Path, relative: str) -> Path:
    candidate = (root / relative).resolve()
    if not candidate.is_relative_to(root.resolve()):
        raise ValueError(f"Experiment path escapes its root: {relative}")
    return candidate


def load_manifest(experiment: Path) -> dict:
    experiment = experiment.resolve()
    manifest = json.loads((experiment / "inputs/manifest.json").read_text(encoding="utf-8"))
    identifiers = [record["id"] for record in manifest["samples"]]
    if not identifiers or len(set(identifiers)) != len(identifiers):
        raise ValueError("Experiment sample IDs must be nonempty and unique")
    for record in manifest["samples"]:
        path = resolve_inside(experiment, record["input_step"])
        if digest_file(path) != record["input_sha256"]:
            raise ValueError(f"Input SHA-256 mismatch: {record['id']}")
        resolve_inside(experiment, record["program_path"])
    dataset = manifest.get("dataset", {})
    if dataset.get("license_evidence_sha256"):
        evidence = resolve_inside(experiment, dataset["license_evidence"])
        if digest_file(evidence) != dataset["license_evidence_sha256"]:
            raise ValueError("Dataset license evidence hash changed")
    return manifest


def freeze_programs(experiment: Path, samples: list[dict], replace: bool = False) -> dict:
    experiment = experiment.resolve()
    destination = experiment / "outputs/frozen"
    destination.mkdir(parents=True, exist_ok=True)
    manifest_path = destination / "freeze.json"
    previous = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.exists() else None
    old = {record["id"]: record for record in previous["programs"]} if previous else {}
    records = []
    for sample in samples:
        source = resolve_inside(experiment, sample["program_path"])
        policy = audit_program(source)
        if sample["id"] in old and old[sample["id"]]["program_sha256"] != policy["sha256"] and not replace:
            raise ValueError(f"Frozen code changed for {sample['id']}; use a new experiment or --replace-freeze")
        frozen = destination / f"{sample['id']}.py"
        if frozen.exists() and digest_file(frozen) != policy["sha256"] and not replace:
            raise ValueError(f"Frozen artifact differs: {frozen}")
        frozen.write_bytes(source.read_bytes())
        if digest_file(frozen) != policy["sha256"] or digest_file(source) != policy["sha256"]:
            raise ValueError(f"Program changed while being frozen: {sample['id']}")
        records.append({
            "id": sample["id"],
            "program_path": source.relative_to(experiment).as_posix(),
            "frozen_path": frozen.relative_to(experiment).as_posix(),
            "program_sha256": policy["sha256"],
            "code_lines": policy["line_count"],
            "source_policy": policy,
        })
    unchanged = previous and previous["programs"] == records
    result = {
        "frozen_at": previous["frozen_at"] if unchanged else now(),
        "protocol": "All selected programs are frozen before any reference is opened by evaluation.",
        "programs": records,
    }
    dump_json(manifest_path, result)
    return result


def evaluator_hashes() -> dict:
    root = Path(__file__).resolve().parent
    return {name: digest_file(root / name) for name in ("experiment.py", "geometry.py", "metrics.py", "program_policy.py")}


def environment_versions() -> dict:
    result = {"python": platform.python_version(), "platform": platform.platform()}
    for package in ("cadquery", "cadquery-ocp", "numpy", "scipy", "matplotlib", "Pillow"):
        result[package] = importlib.metadata.version(package)
    return result


def _evaluate_one(experiment: Path, sample: dict, frozen: dict, surface_samples: int) -> dict:
    import cadquery as cq

    from cadlearn.geometry import inspect_step, read_step, shape_statistics
    from cadlearn.metrics import compare_shapes

    started = time.monotonic()
    initial_evaluator_hashes = evaluator_hashes()
    output = experiment / "outputs" / sample["id"]
    output.mkdir(parents=True, exist_ok=True)
    program = resolve_inside(experiment, frozen["frozen_path"])
    if digest_file(program) != frozen["program_sha256"]:
        raise ValueError("Frozen program changed before build")
    specification = importlib.util.spec_from_file_location(f"cadlearn_recovery_{sample['id']}", program)
    if specification is None or specification.loader is None:
        raise ValueError("Cannot load frozen reconstruction program")
    module = importlib.util.module_from_spec(specification)
    specification.loader.exec_module(module)
    built = module.build()
    if isinstance(built, cq.Workplane):
        built = built.val()
    if not isinstance(built, cq.Shape):
        raise TypeError("build() must return a CadQuery Shape or Workplane")
    built_statistics = shape_statistics(built)
    step_path = output / "reconstructed.step"
    stl_path = output / "reconstructed.stl"
    cq.exporters.export(built, str(step_path))
    cq.exporters.export(built, str(stl_path), tolerance=0.12, angularTolerance=0.12)
    export_frozen_at = now()
    artifact_hashes = {"step": digest_file(step_path), "stl": digest_file(stl_path)}
    # The builder and export are complete before any reference geometry is opened.
    rebuilt = read_step(step_path)
    reference_path = resolve_inside(experiment, sample["input_step"])
    if digest_file(reference_path) != sample["input_sha256"]:
        raise ValueError("Input changed between selection and evaluation")
    reference = read_step(reference_path)
    metrics = compare_shapes(rebuilt, reference, samples=surface_samples)
    rebuilt_statistics = shape_statistics(rebuilt)
    built_bounds = built_statistics["bounds_mm"]
    imported_bounds = rebuilt_statistics["bounds_mm"]
    bbox_roundtrip = max(abs(a - b) for key in ("min", "max")
                         for a, b in zip(built_bounds[key], imported_bounds[key]))
    roundtrip_passed = (
        rebuilt_statistics["valid"]
        and rebuilt_statistics["solids"] == built_statistics["solids"]
        and bbox_roundtrip <= 1e-5
    )
    if digest_file(program) != frozen["program_sha256"]:
        raise ValueError("Frozen program changed during evaluation")
    if evaluator_hashes() != initial_evaluator_hashes:
        raise ValueError("Evaluator code changed during this sample; rerun with stable sources")
    record = {
        **sample,
        "status": "completed",
        "frozen_program": frozen,
        "built_before_reference_at": export_frozen_at,
        "evaluated_at": now(),
        "duration_seconds": round(time.monotonic() - started, 3),
        "parameters": getattr(module, "PARAMETERS", {}),
        "recovery_notes": getattr(module, "RECOVERY_NOTES", {}),
        "builder_statistics": built_statistics,
        "step_roundtrip": {"passed": roundtrip_passed, "maximum_bbox_coordinate_error_mm": bbox_roundtrip},
        "artifacts": {
            "step": step_path.relative_to(experiment).as_posix(),
            "stl": stl_path.relative_to(experiment).as_posix(),
            "step_sha256": artifact_hashes["step"],
            "stl_sha256": artifact_hashes["stl"],
        },
        "metrics": metrics,
        "source_integrity": {"program_unchanged": True, "input_unchanged": True},
        "evaluator_sha256": initial_evaluator_hashes,
    }
    dump_json(output / "original-inspection.json", inspect_step(reference_path))
    dump_json(output / "rebuilt-inspection.json", inspect_step(step_path))
    dump_json(output / "validation.json", record)
    return record


def _worker(connection, experiment: str, sample: dict, frozen: dict, surface_samples: int) -> None:
    try:
        result = _evaluate_one(Path(experiment), sample, frozen, surface_samples)
    except Exception as error:
        result = {**sample, "status": "failed", "error": f"{type(error).__name__}: {error}",
                  "traceback": traceback.format_exc(), "evaluated_at": now()}
    try:
        connection.send(result)
    finally:
        connection.close()


def run_one(experiment: Path, sample: dict, frozen: dict, surface_samples: int, timeout: float) -> dict:
    context = multiprocessing.get_context("spawn")
    receiver, sender = context.Pipe(duplex=False)
    process = context.Process(target=_worker, args=(sender, str(experiment), sample, frozen, surface_samples))
    process.start()
    sender.close()
    started = time.monotonic()
    result = None
    while time.monotonic() - started < timeout:
        if receiver.poll(0.2):
            try:
                result = receiver.recv()
            except EOFError:
                pass
            break
        if not process.is_alive():
            break
    if process.is_alive():
        process.join(timeout=3)
    if process.is_alive():
        process.terminate()
        process.join(timeout=5)
    receiver.close()
    if result is None:
        timed_out = time.monotonic() - started >= timeout
        result = {**sample, "status": "failed", "evaluated_at": now(),
                  "error": f"Evaluation {'timed out' if timed_out else 'process exited without a result'}; exit={process.exitcode}"}
    return result


def run_experiment(experiment: Path, timeout: float = 240, surface_samples: int = 128,
                   replace_freeze: bool = False, only: list[str] | None = None) -> dict:
    experiment = experiment.resolve()
    manifest = load_manifest(experiment)
    selected = [sample for sample in manifest["samples"] if not only or sample["id"] in only]
    if not selected or (only and set(only) - {sample["id"] for sample in selected}):
        raise ValueError("Requested sample ID is missing from the input manifest")
    # Freeze the whole experiment, including when evaluating a selected subset.
    freeze = freeze_programs(experiment, manifest["samples"], replace_freeze)
    frozen = {record["id"]: record for record in freeze["programs"]}
    results_path = experiment / "evaluation/results.json"
    previous = json.loads(results_path.read_text(encoding="utf-8")) if results_path.exists() else []
    records = {record["id"]: record for record in previous}
    for sample in selected:
        print(f"Evaluating {sample['id']} from frozen code", flush=True)
        record = run_one(experiment, sample, frozen[sample["id"]], surface_samples, timeout)
        records[sample["id"]] = record
        dump_json(results_path, [records[sample["id"]] for sample in manifest["samples"] if sample["id"] in records])
        print(f"  {record['status']}: {record.get('error', 'STEP exported, re-imported, and independently evaluated')}", flush=True)
    ordered = [records[sample["id"]] for sample in manifest["samples"] if sample["id"] in records]
    summary = {
        "experiment_id": manifest["experiment_id"],
        "completed_at": now(),
        "requested_samples": len(manifest["samples"]),
        "evaluated_samples": len(ordered),
        "completed_samples": sum(record["status"] == "completed" for record in ordered),
        "failed_samples": sum(record["status"] != "completed" for record in ordered),
        "metric_failures": sum(record.get("metrics", {}).get("status") == "failure" for record in ordered),
        "step_roundtrips_passed": sum(record.get("step_roundtrip", {}).get("passed", False) for record in ordered),
        "frozen_programs": len(freeze["programs"]),
        "frozen_at": freeze["frozen_at"],
        "surface_samples_requested_total": surface_samples,
        "environment": environment_versions(),
        "evaluator_sha256": evaluator_hashes(),
        "material_comparisons_completed": sum(record.get("metrics", {}).get("boolean_status") == "ok" for record in ordered),
        "surface_only_samples": sum(record.get("metrics", {}).get("status") == "surface_only" for record in ordered),
        "within_tolerance_samples": sum(record.get("metrics", {}).get("within_tolerance") is True for record in ordered),
        "full_manufacturing_models_verified": 0,
        "training_approved": False,
        "scope": "Independent geometry-only programs in native coordinates; no unique feature-history claim.",
    }
    dump_json(experiment / "evaluation/summary.json", summary)
    return summary


def check_experiment(experiment: Path) -> dict:
    experiment = experiment.resolve()
    manifest = load_manifest(experiment)
    freeze = json.loads((experiment / "outputs/frozen/freeze.json").read_text(encoding="utf-8"))
    frozen = {record["id"]: record for record in freeze["programs"]}
    results = json.loads((experiment / "evaluation/results.json").read_text(encoding="utf-8"))
    evaluated = {record["id"]: record for record in results}
    failures = []
    for sample in manifest["samples"]:
        identifier = sample["id"]
        if identifier not in frozen or identifier not in evaluated:
            failures.append(f"missing frozen/evaluated sample {identifier}")
            continue
        program = frozen[identifier]
        for key in ("program_path", "frozen_path"):
            if digest_file(resolve_inside(experiment, program[key])) != program["program_sha256"]:
                failures.append(f"program hash changed: {identifier}/{key}")
        record = evaluated[identifier]
        if record["status"] != "completed":
            failures.append(f"sample not completed: {identifier}")
            continue
        if record["frozen_program"]["program_sha256"] != program["program_sha256"]:
            failures.append(f"stale evaluation program: {identifier}")
        if record["input_sha256"] != sample["input_sha256"]:
            failures.append(f"stale evaluation input: {identifier}")
        if record.get("evaluator_sha256") != evaluator_hashes():
            failures.append(f"stale evaluator code: {identifier}")
        for format_name in ("step", "stl"):
            artifact = resolve_inside(experiment, record["artifacts"][format_name])
            if digest_file(artifact) != record["artifacts"][f"{format_name}_sha256"]:
                failures.append(f"artifact hash changed: {identifier}/{format_name}")
        if not record.get("step_roundtrip", {}).get("passed"):
            failures.append(f"STEP roundtrip failed: {identifier}")
    return {"passed": not failures, "checked_samples": len(manifest["samples"]), "failures": failures}
