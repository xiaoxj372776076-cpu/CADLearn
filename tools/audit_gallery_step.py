#!/usr/bin/env python3
"""Read each collected source assembly with OCCT in bounded child processes."""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import os
from pathlib import Path
import subprocess
import sys
import time


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from cadlearn.gallery_step import DATA, parse_json, require, safe_file, sha_file, write_json


def audit_one(case, previous, timeout):
    record = next(item for item in case["files"] if Path(item["path"]).name == "assembly.step")
    path = safe_file(ROOT, record["path"])
    require(sha_file(path) == record["sha256"], "STEP source differs from its acquisition receipt")
    old = previous.get(case["id"])
    if old and old.get("source_sha256") == record["sha256"] and old.get("status") == "ok":
        return old
    started = time.monotonic()
    environment = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
    try:
        process = subprocess.run([sys.executable, "-B", "-m", "cadlearn.gallery_step_inspect", str(path)],
                                 cwd=ROOT, env=environment, capture_output=True, text=True, timeout=timeout)
        require(process.returncode == 0 and len(process.stdout) < 1024**2, "STEP worker failed or output exceeded budget")
        # OCCT may write bounded diagnostics before the final JSON object.
        result = json.loads(process.stdout.strip().splitlines()[-1])
        require(result.get("source_sha256") == record["sha256"], "STEP worker checked another source")
    except Exception as error:
        result = {"source_sha256": record["sha256"], "status": "failed", "errors": [str(error)[:500]],
                  "faces": 0, "solids": 0, "brep_valid": None, "surface_types": {}}
    return {"id": case["id"], **result, "elapsed_seconds": round(time.monotonic() - started, 3)}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--jobs", type=int, default=3)
    parser.add_argument("--timeout", type=int, default=90)
    args = parser.parse_args(argv)
    require(1 <= args.jobs <= 4 and 1 <= args.timeout <= 180, "Audit limits exceeded")
    receipt_path = ROOT / DATA / "collection.json"
    receipt = parse_json(receipt_path.read_bytes(), 32 * 1024**2)
    destination = ROOT / DATA / "brep-audit.json"
    previous = {}
    if destination.exists():
        old = parse_json(destination.read_bytes())
        require(old.get("source_collection_sha256") == sha_file(receipt_path), "Previous audit belongs to another receipt")
        previous = {item["id"]: item for item in old["cases"]}
    results = {}
    with ThreadPoolExecutor(max_workers=args.jobs) as executor:
        futures = [executor.submit(audit_one, case, previous, args.timeout) for case in receipt["cases"]]
        for future in as_completed(futures):
            result = future.result()
            results[result["id"]] = result
            document = {"schema_version": 1, "source_collection_sha256": sha_file(receipt_path),
                        "checked_assembly_count": len(results), "source_geometry_format": "STEP",
                        "source_geometry_converted_from_obj": False, "all_independent_parts_cad_read_checked": False,
                        "assembly_process_verified": False,
                        "cases": sorted(results.values(), key=lambda item: item["id"])}
            write_json(destination, document)
            print(json.dumps({"id": result["id"], "status": result["status"], "faces": result.get("faces"),
                              "brep_valid": result.get("brep_valid"), "completed": len(results),
                              "total": len(receipt["cases"])}), flush=True)
    print(json.dumps({"completed": len(results), "read_ok": sum(item["status"] == "ok" for item in results.values()),
                      "invalid_brep": sum(item.get("brep_valid") is False for item in results.values())}), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
