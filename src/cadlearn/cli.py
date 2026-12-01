"""Command-line interface for offline CAD experiments."""

from __future__ import annotations

import argparse
import json
from pathlib import Path


REPOSITORY = Path(__file__).resolve().parents[2]
DEFAULT_EXPERIMENT = REPOSITORY / "experiments/step-recovery-10"


def main() -> None:
    parser = argparse.ArgumentParser(prog="cadlearn", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    inspect = commands.add_parser("inspect", help="Inspect STEP topology, units, and analytic geometry")
    inspect.add_argument("paths", nargs="*", type=Path)
    inspect.add_argument("--experiment", type=Path, default=DEFAULT_EXPERIMENT)
    inspect.add_argument("--output", type=Path)
    run = commands.add_parser("run", help="Freeze, independently rebuild, export, and evaluate")
    run.add_argument("--experiment", type=Path, default=DEFAULT_EXPERIMENT)
    run.add_argument("--timeout", type=float, default=240)
    run.add_argument("--surface-samples", type=int, default=128,
                     help="Total requested BRep-distance sample points across both directions")
    run.add_argument("--only", nargs="+")
    run.add_argument("--replace-freeze", action="store_true",
                     help="Explicitly replace frozen artifacts after an intentional model revision")
    report = commands.add_parser("report", help="Generate a fully offline HTML comparison page")
    report.add_argument("--experiment", type=Path, default=DEFAULT_EXPERIMENT)
    report.add_argument("--output", type=Path, default=REPOSITORY / "reports/step-recovery-10.html")
    check = commands.add_parser("check", help="Verify frozen programs, sources, exports, and evaluation hashes")
    check.add_argument("--experiment", type=Path, default=DEFAULT_EXPERIMENT)
    arguments = parser.parse_args()
    if arguments.command == "inspect":
        from cadlearn.experiment import dump_json, load_manifest, resolve_inside
        from cadlearn.geometry import inspect_step

        paths = arguments.paths
        if not paths:
            manifest = load_manifest(arguments.experiment)
            paths = [resolve_inside(arguments.experiment, sample["input_step"]) for sample in manifest["samples"]]
        result = [inspect_step(path.resolve()) for path in paths]
        if arguments.output:
            dump_json(arguments.output, result)
        else:
            print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
    elif arguments.command == "run":
        from cadlearn.experiment import run_experiment

        if arguments.timeout <= 0 or arguments.surface_samples < 2:
            parser.error("--timeout must be positive and --surface-samples must be at least 2")
        result = run_experiment(arguments.experiment, arguments.timeout, arguments.surface_samples,
                                arguments.replace_freeze, arguments.only)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        if result["failed_samples"] or result["metric_failures"]:
            raise SystemExit(1)
    elif arguments.command == "report":
        from cadlearn.report import build_report

        result = build_report(arguments.experiment, arguments.output)
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        from cadlearn.experiment import check_experiment

        result = check_experiment(arguments.experiment)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        if not result["passed"]:
            raise SystemExit(1)


if __name__ == "__main__":
    main()
