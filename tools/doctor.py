#!/usr/bin/env python3
"""Check site or research prerequisites without installing or downloading anything."""

from __future__ import annotations

import argparse
from importlib import metadata
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]
PIN = re.compile(r"([A-Za-z0-9_.-]+)==([A-Za-z0-9_.+!-]+)\Z")
BASELINE_TOOLS = {"ffmpeg": "7.1.1", "ffprobe": "7.1.1", "pdftoppm": "26.05.0", "node": "24.22.0"}


def supports_site_platform():
    return os.name == "posix"


def safe_site_file(root, relative):
    current = root
    try:
        parts = relative.split("/")
        for index, part in enumerate(parts):
            current = current / part
            mode = current.lstat().st_mode
            if stat.S_ISLNK(mode):
                return False
            if not (stat.S_ISDIR(mode) if index < len(parts) - 1 else stat.S_ISREG(mode)):
                return False
        return True
    except OSError:
        return False


def locked_dependencies(path):
    pins = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        match = PIN.fullmatch(line)
        if not match:
            raise ValueError("The research lock must contain only exact name==version pins")
        name, version = match.groups()
        key = name.lower().replace("_", "-")
        if key in pins:
            raise ValueError("Duplicate dependency pin: " + name)
        pins[key] = version
    if not pins:
        raise ValueError("Research dependency lock is empty")
    return pins


def tool_info(name):
    executable = shutil.which(name)
    if not executable:
        return {"available": False, "path": None, "version_output": None}
    flag = "--version" if name == "node" else "-version" if name in {"ffmpeg", "ffprobe"} else "-v"
    result = subprocess.run([executable, flag], capture_output=True, text=True, timeout=15, check=False)
    output = (result.stdout + result.stderr).strip().splitlines()
    return {"available": result.returncode == 0, "path": executable,
            "version_output": output[0][:400] if output else "", "baseline": BASELINE_TOOLS[name]}


def check_environment(root=ROOT, profile="site"):
    root = Path(root).resolve()
    result = {"passed": False, "profile": profile, "python": sys.version.split()[0],
              "platform": sys.platform, "root": str(root), "dependencies": {}, "tools": {}, "errors": []}
    if sys.version_info < (3, 10):
        result["errors"].append("Site commands require Python 3.10 or newer; Python 3.12 is recommended")
    if not supports_site_platform():
        result["errors"].append("Safe archive preparation supports Linux/macOS/WSL, not native Windows")
    for relative in ("reports/cad-atlas.html", "reports/assembly-motion.html",
                     "datasets/legacy-local/rehydration.json", "tools/serve_cad_atlas.py"):
        if not safe_site_file(root, relative):
            result["errors"].append("Site file is missing or unsafe: " + relative)
    if profile == "rebuild":
        if sys.version_info[:2] != (3, 12):
            result["errors"].append("The locked research environment requires Python 3.12; run make setup")
        try:
            pins = locked_dependencies(root / "requirements.lock")
            for name, expected in pins.items():
                try:
                    actual = metadata.version(name)
                except metadata.PackageNotFoundError:
                    actual = None
                result["dependencies"][name] = {"expected": expected, "installed": actual}
                if actual != expected:
                    result["errors"].append(f"Dependency mismatch: {name}, expected {expected}, installed {actual}")
        except (OSError, ValueError) as error:
            result["errors"].append(str(error))
        for name in BASELINE_TOOLS:
            try:
                info = tool_info(name)
            except (OSError, subprocess.SubprocessError) as error:
                info = {"available": False, "error": str(error)}
            result["tools"][name] = info
            if not info["available"]:
                result["errors"].append("Required research tool is unavailable: " + name)
        if result["tools"].get("ffmpeg", {}).get("available"):
            try:
                encoder = subprocess.run([result["tools"]["ffmpeg"]["path"], "-hide_banner", "-encoders"],
                                         capture_output=True, text=True, timeout=15, check=False)
                if encoder.returncode != 0 or not re.search(r"\blibx264\b", encoder.stdout):
                    result["errors"].append("ffmpeg must provide the libx264 encoder")
            except (OSError, subprocess.SubprocessError) as error:
                result["errors"].append("Cannot check ffmpeg libx264: " + str(error))
        result["rebuild_equivalence"] = "Geometry/motion checks, not cross-platform byte-identical rendering"
    result["passed"] = not result["errors"]
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--profile", choices=("site", "rebuild"), default="site")
    args = parser.parse_args(argv)
    result = check_environment(args.root, args.profile)
    print(json.dumps(result, ensure_ascii=True, indent=2))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
