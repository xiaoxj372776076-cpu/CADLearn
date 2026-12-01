#!/usr/bin/env python3
"""Build or read-only verify the source-trajectory assembly research subset."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
import time


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from cadlearn.assembly_sequences import build_collection, check_collection


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--minimum", type=int, default=500)
    parser.add_argument("--check", action="store_true", help="Read-only, offline source and generated-content verification")
    parser.add_argument("--progress", action="store_true")
    parser.add_argument("--measure-resources", action="store_true", help="Report this process's elapsed time and peak resident memory")
    args = parser.parse_args(argv)
    if not 1 <= args.minimum <= 10_000:
        parser.error("--minimum must be between 1 and 10000")
    progress = (lambda value: print(json.dumps(value), file=sys.stderr, flush=True)) if args.progress else None
    started = time.monotonic()
    try:
        operation = check_collection if args.check else build_collection
        result = operation(args.root, args.minimum, progress)
    except (OSError, ValueError, KeyError, TypeError, OverflowError, RecursionError) as error:
        result = {"passed": False, "errors": [type(error).__name__ + ": " + str(error)]}
    if args.measure_resources:
        import resource
        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        result["peak_resident_bytes"] = peak if sys.platform == "darwin" else peak * 1024
        result["elapsed_seconds"] = round(time.monotonic() - started, 3)
    print(json.dumps(result, ensure_ascii=True, indent=2), flush=True)
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
