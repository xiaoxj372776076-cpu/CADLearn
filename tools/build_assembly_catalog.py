#!/usr/bin/env python3
"""Build the offline, explicit STEP/OBJ source-format catalog."""

import argparse
import json
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from cadlearn.assembly_catalog import build_catalog


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--check", action="store_true", help="Verify source hashes and deterministic outputs without writes or network")
    args = parser.parse_args(argv)
    try:
        result = build_catalog(args.root, args.check)
    except (OSError, ValueError, KeyError, TypeError, RecursionError) as error:
        result = {"passed": False, "errors": [type(error).__name__ + ": " + str(error)]}
    print(json.dumps(result, ensure_ascii=True, indent=2))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
