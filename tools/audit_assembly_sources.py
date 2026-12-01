"""Offline, process-isolated audit of a reviewed public assembly collection."""

from __future__ import annotations

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import threading
import time


REPOSITORY = Path(__file__).resolve().parents[1]
LOG_BYTE_LIMIT = 16384


def _write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def _digest(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _execute_bounded(command, timeout, log_path):
    """Drain native diagnostics but retain only a fixed-size log."""
    retained = bytearray()
    total = 0
    started = time.monotonic()
    process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)

    def drain():
        nonlocal total
        for block in iter(lambda: process.stdout.read(8192), b""):
            total += len(block)
            retained.extend(block[:max(0, LOG_BYTE_LIMIT - len(retained))])

    thread = threading.Thread(target=drain, daemon=True)
    thread.start()
    timed_out = False
    try:
        try:
            process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            process.kill()
            process.wait()
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
        thread.join(timeout=5)
        process.stdout.close()
    diagnostics = bytes(retained).decode("utf-8", errors="replace")
    if total > len(retained):
        diagnostics += f"\n[truncated: retained {len(retained)} of {total} diagnostic bytes]\n"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_path.write_text(diagnostics, encoding="utf-8")
    return {
        "returncode": process.returncode,
        "timed_out": timed_out,
        "elapsed_seconds": round(time.monotonic() - started, 3),
        "diagnostic_bytes": total,
        "diagnostics_truncated": total > len(retained),
    }


def _worker(path, result):
    sys.path.insert(0, str(REPOSITORY / "src"))
    from cadlearn.assembly_inventory import inspect_step

    _write_json(result, inspect_step(path, check_validity=True))


def _is_primary(entry, case):
    expected = case.get("assembly_path")
    if not isinstance(expected, str):
        return False
    local = Path(entry["local_path"])
    try:
        relative = local.relative_to(Path("originals") / case["id"]).as_posix()
    except ValueError:
        relative = None
    return relative == expected or entry.get("source_path") == expected


def audit_collection(catalog_path, collection_path, output, *, timeout=180, jobs=1):
    if timeout <= 0 or jobs < 1:
        raise ValueError("Timeout and jobs must be positive")
    catalog_path, collection_path, output = (Path(p).resolve() for p in (catalog_path, collection_path, output))
    catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
    collection = json.loads(collection_path.read_text(encoding="utf-8"))
    base = catalog_path.parent
    cases = {}
    for case in catalog["cases"]:
        identifier = case["id"]
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", identifier) or identifier in cases:
            raise ValueError(f"Unsafe or duplicate case id: {identifier}")
        cases[identifier] = case
    entries = collection["files"]
    if any(entry.get("case_id") not in cases for entry in entries):
        raise ValueError("Collection contains an unknown case id")
    paths = [entry.get("local_path") for entry in entries if entry.get("status") == "materialized"]
    if any(not isinstance(path, str) for path in paths) or len(paths) != len(set(paths)):
        raise ValueError("Materialized local paths must be unique strings")
    started = datetime.now(timezone.utc).isoformat()

    def inspect_entry(entry):
        case_id = entry["case_id"]
        local = entry.get("local_path")
        token = hashlib.sha256(str(local or entry.get("source_path")).encode()).hexdigest()[:16]
        file_dir = output / case_id / "files"
        result_path = file_dir / f"{token}_inventory.json"
        log_path = file_dir / f"{token}_diagnostics.txt"
        item = {
            "case_id": case_id,
            "source_path": entry.get("source_path"),
            "local_path": local,
            "role": entry.get("role"),
            "is_primary_assembly": _is_primary(entry, cases[case_id]) if isinstance(local, str) else False,
            "collection_status": entry.get("status"),
            "status": "not_materialized",
            "inventory_path": None,
            "diagnostics_path": None,
            "sha256": entry.get("sha256"),
            "bytes": entry.get("bytes"),
            "invalid_geometric_definition_count": 0,
            "empty_definition_count": 0,
            "errors": [],
        }
        if entry.get("status") != "materialized":
            return item
        path = (base / local).resolve()
        if not path.is_relative_to(base):
            item.update(status="unsafe_local_path", errors=["Local path escapes collection root"])
            return item
        if path.suffix.lower() not in {".step", ".stp"}:
            item["status"] = "non_step_asset"
            return item
        if not path.is_file():
            item.update(status="missing_file", errors=["Materialized STEP file is missing"])
            return item
        try:
            actual_bytes, actual_hash = path.stat().st_size, _digest(path)
        except OSError as error:
            item.update(status="read_failure", errors=[f"Cannot hash local STEP: {error}"])
            return item
        if actual_bytes != entry.get("bytes") or actual_hash != entry.get("sha256"):
            item.update(
                status="integrity_mismatch",
                actual_bytes=actual_bytes,
                actual_sha256=actual_hash,
                errors=["STEP differs from collection bytes or SHA256"],
            )
            return item
        try:
            result_path.unlink(missing_ok=True)
            execution = _execute_bounded(
                [sys.executable, "-B", str(Path(__file__).resolve()), "--worker", str(path), "--result", str(result_path)],
                timeout,
                log_path,
            )
        except OSError as error:
            item.update(status="worker_failure", errors=[f"Cannot run isolated worker: {error}"])
            return item
        item.update(execution)
        item["diagnostics_path"] = log_path.relative_to(output).as_posix()
        if execution["timed_out"]:
            item.update(status="timeout", errors=[f"OCCT inspection exceeded {timeout} seconds"])
            return item
        if execution["returncode"] != 0 or not result_path.is_file():
            item.update(status="worker_failure", errors=["Worker failed or did not write inventory JSON"])
            return item
        try:
            inventory = json.loads(result_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            item.update(status="worker_failure", errors=[f"Invalid inventory JSON: {error}"])
            return item
        item["inventory_path"] = result_path.relative_to(output).as_posix()
        item.update(
            status=inventory["status"],
            read_status=inventory.get("read_status"),
            transfer_status=inventory.get("transfer_status"),
            free_shape_count=inventory.get("free_shape_count"),
            assembly_definition_count=inventory.get("assembly_definition_count"),
            leaf_definition_count=inventory.get("leaf_definition_count"),
            geometric_leaf_definition_count=inventory.get("geometric_leaf_definition_count"),
            leaf_occurrence_count=inventory.get("leaf_occurrence_count"),
            external_resolution_status=inventory.get("external_resolution_status"),
            unresolved_external_reference_count=sum(r.get("resolved") is False for r in inventory.get("external_references", [])),
            unconfirmed_external_reference_count=sum(r.get("resolved") is None for r in inventory.get("external_references", [])),
            hierarchy_truncated=inventory.get("hierarchy_truncated"),
            errors=inventory.get("errors", []),
        )
        for definition in inventory.get("definitions", []):
            geometric = bool(definition.get("vertices") or definition.get("edges") or definition.get("faces"))
            item["invalid_geometric_definition_count"] += geometric and definition.get("valid") is False
            item["empty_definition_count"] += not geometric
        if inventory.get("sha256") != actual_hash or inventory.get("size_bytes") != actual_bytes:
            item.update(status="integrity_mismatch", errors=["STEP changed during inspection"])
        return item

    with ThreadPoolExecutor(max_workers=jobs) as executor:
        records = list(executor.map(inspect_entry, entries))
    case_summaries = []
    for case_id, case in cases.items():
        files = [record for record in records if record["case_id"] == case_id]
        primary = [record for record in files if record["is_primary_assembly"]]
        summary = {
            "case_id": case_id,
            "assembly_path": case.get("assembly_path"),
            "primary_assemblies": primary,
            "file_count": len(files),
            "status_counts": dict(Counter(record["status"] for record in files)),
            "files_with_invalid_brep": sum(record["invalid_geometric_definition_count"] > 0 for record in files),
            "files": files,
            "assembly_feasibility": "not_evaluated",
            "part_to_assembly_geometry_matching": "not_evaluated",
        }
        _write_json(output / case_id / "inventory.json", summary)
        case_summaries.append({key: value for key, value in summary.items() if key != "files"})
    summary = {
        "started_at": started,
        "completed_at": datetime.now(timezone.utc).isoformat(),
        "catalog_path": str(catalog_path),
        "collection_path": str(collection_path),
        "timeout_seconds_per_file": timeout,
        "jobs": jobs,
        "case_count": len(cases),
        "file_count": len(records),
        "materialized_file_count": sum(record["collection_status"] == "materialized" for record in records),
        "step_file_count": sum(
            isinstance(record["local_path"], str) and Path(record["local_path"]).suffix.lower() in {".step", ".stp"}
            for record in records
        ),
        "status_counts": dict(Counter(record["status"] for record in records)),
        "files_with_invalid_brep": sum(record["invalid_geometric_definition_count"] > 0 for record in records),
        "primary_assembly_count": sum(record["is_primary_assembly"] for record in records),
        "primary_assemblies_read_ok": sum(record["is_primary_assembly"] and record["status"] == "ok" for record in records),
        "cases": case_summaries,
        "assembly_feasibility": "not_evaluated",
        "part_to_assembly_geometry_matching": "not_evaluated",
    }
    _write_json(output / "summary.json", summary)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalog", type=Path, default=REPOSITORY / "datasets/assemblies-public-10/catalog.json")
    parser.add_argument("--collection", type=Path, default=REPOSITORY / "datasets/assemblies-public-10/collection.json")
    parser.add_argument("--output", type=Path, default=REPOSITORY / "datasets/assemblies-public-10/validation")
    parser.add_argument("--timeout", type=float, default=180)
    parser.add_argument("--jobs", type=int, default=1)
    parser.add_argument("--worker", type=Path)
    parser.add_argument("--result", type=Path)
    args = parser.parse_args()
    if args.worker:
        if not args.result:
            parser.error("--worker requires --result")
        _worker(args.worker, args.result)
        return
    summary = audit_collection(args.catalog, args.collection, args.output, timeout=args.timeout, jobs=args.jobs)
    print(json.dumps({
        "case_count": summary["case_count"],
        "file_count": summary["file_count"],
        "status_counts": summary["status_counts"],
        "files_with_invalid_brep": summary["files_with_invalid_brep"],
        "primary_assemblies_read_ok": summary["primary_assemblies_read_ok"],
        "output": str(args.output),
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()
