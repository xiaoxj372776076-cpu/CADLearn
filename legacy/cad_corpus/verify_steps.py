"""Check downloaded STEP integrity and OCCT readability, not drawing correspondence."""

from __future__ import annotations

import argparse
import gc
import hashlib
import importlib.metadata
import json
import math
import multiprocessing
import os
import re
import sys
import tempfile
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path


CHECKER_VERSION = "1.0"
STEP_FORMATS = {"step", "stp"}
GEOMETRY_NOTE = "File/shape readability only; drawing dimensions, part correspondence, manufacturing suitability and assembly processes were not validated."


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def engine_fingerprint() -> dict:
    try:
        version = importlib.metadata.version("cadquery-ocp")
    except importlib.metadata.PackageNotFoundError:
        version = "not-installed"
    return {"cadquery_ocp": version, "python": sys.version.split()[0]}


def read_step_records(root: Path) -> tuple[dict[str, list[dict]], list[dict]]:
    root = root.resolve()
    sources = (root / "sources").resolve()
    groups: dict[str, list[dict]] = {}
    rejected = []
    manifests = sorted(sources.rglob("manifest.jsonl")) + sorted(sources.rglob("extracted_manifest.jsonl"))
    for manifest in manifests:
        expected_status = "extracted" if manifest.name == "extracted_manifest.jsonl" else "downloaded"
        for line_number, line in enumerate(manifest.read_text(encoding="utf-8").splitlines(), start=1):
            if not line.strip():
                continue
            try:
                record = json.loads(line)
                if record.get("status") != expected_status or record.get("format", "").lower() not in STEP_FORMATS:
                    continue
                sha256 = record["sha256"]
                if not re.fullmatch(r"[0-9a-f]{64}", sha256):
                    raise ValueError("invalid SHA-256 in manifest")
                relative_path = Path(record["relative_path"])
                path = (manifest.parent / relative_path).resolve()
                if relative_path.is_absolute() or not path.is_relative_to(sources):
                    raise ValueError("asset path is outside corpus sources")
                if not isinstance(record["bytes"], int) or isinstance(record["bytes"], bool) or record["bytes"] < 0:
                    raise ValueError("invalid byte count in manifest")
                groups.setdefault(sha256, []).append({
                    "path": str(path),
                    "expected_bytes": record["bytes"],
                    "manifest": str(manifest.relative_to(root)),
                    "manifest_line": line_number,
                    "title": record.get("title"),
                    "product_id": record.get("product_id"),
                    "source_site": record.get("source_site"),
                })
            except (AttributeError, KeyError, TypeError, ValueError) as error:
                rejected.append({"manifest": str(manifest.relative_to(root)), "line": line_number, "error": str(error)})
    return groups, rejected


def verify_integrity(path: Path, expected_bytes: int, expected_hash: str) -> dict:
    digest = hashlib.sha256()
    size = 0
    head = b""
    tail = b""
    try:
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                if not head:
                    head = chunk[:8192]
                tail = (tail + chunk)[-8192:]
                digest.update(chunk)
                size += len(chunk)
        actual_hash = digest.hexdigest()
        header = b"ISO-10303-21;" in head.upper()
        closing = b"END-ISO-10303-21;" in tail.upper()
        return {
            "path": str(path),
            "bytes": size,
            "sha256": actual_hash,
            "bytes_match": size == expected_bytes,
            "sha256_match": actual_hash == expected_hash,
            "step_header_present": header,
            "step_end_marker_present": closing,
            "verified": size == expected_bytes and actual_hash == expected_hash and header and closing,
        }
    except OSError as error:
        return {"path": str(path), "verified": False, "error": f"{type(error).__name__}: {error}"}


def native_geometry(path: str, check_validity: bool) -> dict:
    from OCP.Bnd import Bnd_Box
    from OCP.BRepBndLib import BRepBndLib
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps
    from OCP.IFSelect import IFSelect_RetDone
    from OCP.STEPControl import STEPControl_Reader
    from OCP.TColStd import TColStd_SequenceOfAsciiString
    from OCP.TopAbs import TopAbs_FACE, TopAbs_SOLID
    from OCP.TopExp import TopExp
    from OCP.TopTools import TopTools_IndexedMapOfShape

    reader = STEPControl_Reader()
    status = reader.ReadFile(path)
    if status != IFSelect_RetDone:
        return {"status": "failed", "readable": False, "failure_stage": "occt_read", "reader_status": str(status)}
    unit_sequences = [TColStd_SequenceOfAsciiString() for _ in range(3)]
    reader.FileUnits(*unit_sequences)
    source_units = {}
    for kind, sequence in zip(("length", "angle", "solid_angle"), unit_sequences):
        names = []
        for index in range(1, sequence.Length() + 1):
            value = sequence.Value(index)
            names.append(value.ToCString() if hasattr(value, "ToCString") else str(value))
        source_units[kind] = sorted(set(names))
    reader.SetSystemLengthUnit(1.0)
    roots = reader.NbRootsForTransfer()
    transferred = reader.TransferRoots()
    shape = reader.OneShape()
    if shape.IsNull():
        return {"status": "failed", "readable": False, "failure_stage": "occt_transfer", "transfer_roots": transferred, "source_units": source_units}
    solids = TopTools_IndexedMapOfShape()
    faces = TopTools_IndexedMapOfShape()
    TopExp.MapShapes_s(shape, TopAbs_SOLID, solids)
    TopExp.MapShapes_s(shape, TopAbs_FACE, faces)
    bounds = Bnd_Box()
    BRepBndLib.AddOptimal_s(shape, bounds, False, False)
    if not solids.Extent() and not faces.Extent() and bounds.IsVoid():
        return {"status": "failed", "readable": False, "failure_stage": "occt_transfer", "error": "Transferred shape has no bounded geometry", "source_units": source_units}
    bbox = None
    if not bounds.IsVoid() and not bounds.IsWhole():
        values = bounds.Get()
        if all(math.isfinite(value) and abs(value) < 1e50 for value in values):
            bbox = {"min": list(values[:3]), "max": list(values[3:]), "size": [values[index + 3] - values[index] for index in range(3)]}
    volume = None
    if solids.Extent():
        properties = GProp_GProps()
        BRepGProp.VolumeProperties_s(shape, properties, True, True, False)
        mass = properties.Mass()
        volume = mass if math.isfinite(mass) else None
    shape_valid = None
    if check_validity:
        from OCP.BRepCheck import BRepCheck_Analyzer

        shape_valid = BRepCheck_Analyzer(shape).IsValid()
    return {
        "status": "readable",
        "readable": True,
        "reader_status": str(status),
        "roots_for_transfer": roots,
        "transfer_roots": transferred,
        "transferred_shapes": reader.NbShapes(),
        "solids": solids.Extent(),
        "faces": faces.Extent(),
        "geometry_class": "contains_solids" if solids.Extent() else "surface_or_wire_geometry",
        "bbox_mm": bbox,
        "signed_solid_volume_mm3": volume,
        "volume_note": "OCCT signed closed-solid volume; an assembly sum is not the union or material volume of overlapping components. No solid means volume is unavailable, not invalid STEP.",
        "source_units": source_units,
        "import_length_unit": "mm",
        "occt_system_length_unit": reader.SystemLengthUnit(),
        "units_note": "Transfer was explicitly configured with OCCT system length unit 1.0 (millimetres); source representation unit names are retained separately.",
        "shape_validity_tested": check_validity,
        "shape_valid": shape_valid,
    }


def worker_main(connection, log_path: str, memory_mb: int) -> None:
    with open(log_path, "a", encoding="utf-8") as log:
        os.dup2(log.fileno(), 1)
        os.dup2(log.fileno(), 2)
        # RLIMIT_AS is enforceable on Linux; macOS uses isolated workers and input limits instead.
        if sys.platform.startswith("linux") and memory_mb:
            import resource

            resource.setrlimit(resource.RLIMIT_AS, (memory_mb * 1024 * 1024, memory_mb * 1024 * 1024))
        while True:
            try:
                task = connection.recv()
            except EOFError:
                return
            if task is None:
                return
            started = time.monotonic()
            try:
                result = native_geometry(task["path"], task["check_validity"])
            except Exception as error:
                result = {"status": "failed", "readable": False, "failure_stage": "occt_analysis", "error": f"{type(error).__name__}: {error}"}
            result["geometry_seconds"] = round(time.monotonic() - started, 4)
            try:
                import resource

                peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
                result["worker_peak_rss_mb"] = round(peak / (1024 * 1024 if sys.platform == "darwin" else 1024), 2)
            except (ImportError, OSError, ValueError):
                pass
            connection.send(result)
            gc.collect()


class GeometryWorker:
    def __init__(self, directory: Path, timeout: float, max_tasks: int, memory_mb: int):
        self.directory = directory
        self.timeout = timeout
        self.max_tasks = max_tasks
        self.memory_mb = memory_mb
        self.process = None
        self.connection = None
        self.tasks = 0
        self.log_path = directory / "occt.log"

    def close(self) -> None:
        if self.process is not None:
            if self.process.is_alive():
                self.process.terminate()
                self.process.join(timeout=2)
            if self.process.is_alive():
                self.process.kill()
                self.process.join(timeout=2)
            self.process.close()
        if self.connection is not None:
            self.connection.close()
        self.process = None
        self.connection = None
        self.tasks = 0

    def start(self) -> None:
        context = multiprocessing.get_context("spawn")
        self.connection, child_connection = context.Pipe()
        self.process = context.Process(target=worker_main, args=(child_connection, str(self.log_path), self.memory_mb))
        self.process.start()
        child_connection.close()

    def check(self, path: Path, check_validity: bool, isolate: bool = False) -> dict:
        if isolate or self.tasks >= self.max_tasks:
            self.close()
        if self.process is None:
            self.start()
        self.connection.send({"path": str(path), "check_validity": check_validity})
        started = time.monotonic()
        try:
            if not self.connection.poll(self.timeout):
                alive = self.process.is_alive()
                result = {"status": "timeout" if alive else "failed", "readable": None, "failure_stage": "native_worker", "error": f"Per-file limit of {self.timeout:g} seconds exceeded" if alive else "Native worker exited without returning a result"}
                self.close()
                return result
            result = self.connection.recv()
            self.tasks += 1
        except (EOFError, OSError) as error:
            result = {"status": "failed", "readable": None, "failure_stage": "native_worker", "error": f"{type(error).__name__}: {error}"}
            self.close()
        result["worker_wall_seconds"] = round(time.monotonic() - started, 4)
        if isolate or result.get("worker_peak_rss_mb", 0) > 900:
            self.close()
        return result


def load_cache(path: Path, fingerprint: dict) -> dict:
    cached = {}
    if not path.exists():
        return cached
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            record = json.loads(line)
            if record.get("status") == "readable" and record.get("readable") is True and record.get("integrity_verified") is True and record.get("checker_version") == CHECKER_VERSION and record.get("engine") == fingerprint:
                cached[record["sha256"]] = record
        except (AttributeError, ValueError, KeyError, TypeError):
            continue
    return cached


def write_json(path: Path, value) -> None:
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8")
    temporary.replace(path)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parent)
    parser.add_argument("--timeout", type=float, default=120, help="Per-file native analysis timeout, including worker startup")
    parser.add_argument("--max-file-mb", type=float, default=64, help="Native-load limit in MiB; larger files still get integrity checks")
    parser.add_argument("--max-tasks-per-worker", type=int, default=16)
    parser.add_argument("--max-worker-memory-mb", type=int, default=4096, help="Linux address-space cap; macOS isolation is not a hard memory limit")
    parser.add_argument("--check-validity", action="store_true", help="Also run OCCT BRepCheck; this is not manufacturing validation")
    parser.add_argument("--force", action="store_true", help="Ignore geometry cache; integrity checks always run")
    args = parser.parse_args()
    if not math.isfinite(args.timeout) or not math.isfinite(args.max_file_mb) or args.timeout <= 0 or args.max_file_mb <= 0 or args.max_tasks_per_worker <= 0 or args.max_worker_memory_mb < 0:
        parser.error("resource limits must be positive (memory cap may be zero)")
    root = args.root.resolve()
    output = root / "geometry_checks.jsonl"
    fingerprint = engine_fingerprint()
    cache = {} if args.force else load_cache(output, fingerprint)
    groups, rejected = read_step_records(root)
    results = []
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="cad_step_check_") as temporary:
        worker = GeometryWorker(Path(temporary), args.timeout, args.max_tasks_per_worker, args.max_worker_memory_mb)
        try:
            for sha256, references in sorted(groups.items(), key=lambda item: min(ref["expected_bytes"] for ref in item[1])):
                checks = []
                seen = set()
                for reference in references:
                    key = (reference["path"], reference["expected_bytes"])
                    if key in seen:
                        continue
                    seen.add(key)
                    checks.append(verify_integrity(Path(reference["path"]), reference["expected_bytes"], sha256))
                integrity = bool(checks) and all(check["verified"] for check in checks)
                record = {
                    "sha256": sha256,
                    "checked_at": utc_now(),
                    "checker_version": CHECKER_VERSION,
                    "engine": fingerprint,
                    "references": references,
                    "integrity_verified": integrity,
                    "integrity_checks": checks,
                    "geometry_cache_reused": False,
                    "verification_scope": GEOMETRY_NOTE,
                }
                if not integrity:
                    record.update(status="failed", readable=None, failure_stage="integrity", error="A source copy failed size, hash, signature or end-marker verification")
                elif sha256 in cache and (not args.check_validity or cache[sha256].get("shape_validity_tested")):
                    original = cache[sha256]
                    record.update({key: value for key, value in original.items() if key not in record})
                    record["geometry_cache_reused"] = True
                    record["geometry_checked_at"] = original.get("geometry_checked_at", original.get("checked_at"))
                elif checks[0]["bytes"] > args.max_file_mb * 1024 * 1024:
                    record.update(status="skipped", readable=None, skip_reason="native_load_size_limit", geometry_checked=False, maximum_native_load_bytes=int(args.max_file_mb * 1024 * 1024))
                else:
                    path = Path(checks[0]["path"])
                    record.update(worker.check(path, args.check_validity, isolate=checks[0]["bytes"] > 16 * 1024 * 1024))
                    record["geometry_checked"] = record["status"] == "readable"
                    record["geometry_checked_at"] = utc_now()
                results.append(record)
                print(json.dumps({"checked": len(results), "total": len(groups), "sha256": sha256, "status": record["status"], "cache": record["geometry_cache_reused"], "solids": record.get("solids"), "faces": record.get("faces")}), flush=True)
        finally:
            worker.close()
    temporary_output = output.with_suffix(".jsonl.tmp")
    with temporary_output.open("w", encoding="utf-8") as stream:
        for record in results:
            stream.write(json.dumps(record, ensure_ascii=False, allow_nan=False) + "\n")
    temporary_output.replace(output)
    counts = Counter(record["status"] for record in results)
    summary = {
        "checked_at": utc_now(),
        "checker_version": CHECKER_VERSION,
        "engine": fingerprint,
        "unique_step_files": len(results),
        "source_manifest_records": sum(len(records) for records in groups.values()),
        "integrity_verified_files": sum(record["integrity_verified"] for record in results),
        "status_counts": dict(counts),
        "readable_files": counts.get("readable", 0),
        "readable_files_with_solids": sum(record["status"] == "readable" and record.get("solids", 0) > 0 for record in results),
        "readable_surface_or_wire_files": sum(record["status"] == "readable" and record.get("solids") == 0 for record in results),
        "geometry_cache_reused_files": sum(record["geometry_cache_reused"] for record in results),
        "all_files_native_readable": counts.get("readable", 0) == len(results) and bool(results),
        "manifest_records_rejected": rejected,
        "limits": {"native_timeout_seconds": args.timeout, "maximum_native_file_mib": args.max_file_mb, "worker_recycle_tasks": args.max_tasks_per_worker, "linux_address_space_cap_mib": args.max_worker_memory_mb, "macos_hard_memory_limit": False},
        "elapsed_seconds": round(time.monotonic() - started, 3),
        "verification_scope": GEOMETRY_NOTE,
        "units_note": "Dimensions and volumes use the explicitly configured OCCT millimetre transfer unit; original representation-unit names are included per file.",
    }
    write_json(root / "geometry_summary.json", summary)
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
