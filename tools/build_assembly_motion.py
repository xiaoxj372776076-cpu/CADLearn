"""Build sourced assembly scenes and a local motion/video study page."""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import urllib.parse


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tools"))

from collect_cad_assets import digest_file, safe_path


MAX_SCENE_BYTES = 192 * 1024 * 1024
CASE_ID = re.compile(r"\d{2}_[a-z0-9_]+\Z")
MOTION_SOURCE = ROOT / "src/cadlearn/assembly_motion.py"
MOTION_CODE_SHA256 = digest_file(MOTION_SOURCE)

from cadlearn.assembly_motion import make_motion

if digest_file(MOTION_SOURCE) != MOTION_CODE_SHA256:
    raise RuntimeError("Motion implementation changed while it was imported")


def json_bytes(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")


def relative_url(path, report):
    return urllib.parse.quote(os.path.relpath(path, report.parent).replace(os.sep, "/"), safe="/")


def verified_inputs(root, case, records):
    base = root / "datasets/assemblies-public-10"
    primary_relative = "originals/" + case["id"] + "/" + case["assembly_path"]
    primary, hashes = None, []
    for record in records:
        if record.get("case_id") != case["id"]:
            continue
        path = safe_path(base, record["local_path"])
        info = path.stat()
        if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= 128 * 1024 * 1024:
            raise ValueError("Source must be a bounded regular file: " + str(path))
        if info.st_size != record["bytes"] or digest_file(path) != record["sha256"]:
            raise ValueError("Source no longer matches the collection receipt: " + str(path))
        hashes.append({"path": record["local_path"], "sha256": record["sha256"]})
        if record["local_path"] == primary_relative:
            primary = (path, record)
    if primary is None:
        raise ValueError("No verified primary assembly in the source collection")
    return primary, sorted(hashes, key=lambda value: value["path"])


def scene_code_hash(root):
    source = b"".join((root / "src/cadlearn" / filename).read_bytes() for filename in (
        "assembly_scene.py", "assembly_preview.py", "assembly_inventory.py", "asset_preview.py", "geometry.py"))
    return hashlib.sha256(source).hexdigest()


def verify_motion_source(root, expected):
    if digest_file(root / "src/cadlearn/assembly_motion.py") != expected:
        raise ValueError("Motion implementation changed during generation")


def build_case(root, case, records, settings, code_hash, timeout, videos, motion_hash=None):
    motion_hash = MOTION_CODE_SHA256 if motion_hash is None else motion_hash
    phase, phase_timeout = "Scene extraction", timeout
    report = root / "reports/assembly-motion.html"
    row = {"id": case["id"], "title": case["title"], "domain": case["domain"],
           "source_url": case["source_url"], "license": case["license"],
           "notes": case.get("notes", ""), "status": "failed", "warnings": [],
           "independent_parts": sum(record.get("case_id") == case["id"] and record.get("role") == "part"
                                    for record in records),
           "scene_url": None, "video_url": None, "poster_url": None}
    try:
        verify_motion_source(root, motion_hash)
        (source, record), inputs = verified_inputs(root, case, records)
        row.update(original_url=relative_url(source, report), source_sha256=record["sha256"],
                   source_bytes=record["bytes"])
        primary = {"path": record["local_path"], "sha256": record["sha256"]}
        key = hashlib.sha256(json_bytes({"primary": primary, "inputs": inputs,
                                        "settings": settings, "code": code_hash})).hexdigest()
        cache = root / ".local/assembly-scenes"
        cache.mkdir(parents=True, exist_ok=True)
        output, log_path = cache / (key + ".json"), cache / (key + ".log")
        if not output.exists():
            command = [sys.executable, "-B", "-m", "cadlearn.assembly_scene", "--input", str(source),
                       "--output", str(output), "--max-triangles", str(settings["max_triangles"]),
                       "--max-definition-triangles", str(settings["max_definition_triangles"]),
                       "--max-instances", str(settings["max_instances"])]
            environment = {**os.environ, "PYTHONPATH": str(root / "src"),
                           "MPLCONFIGDIR": str(root / ".local/matplotlib")}
            with log_path.open("wb") as log:
                worker = subprocess.run(command, cwd=root, env=environment, stdout=log,
                                        stderr=subprocess.STDOUT, timeout=timeout, check=False)
            if worker.returncode:
                raise ValueError(f"Scene worker failed ({worker.returncode}); inspect {log_path.name}")
        if not output.is_file() or not 0 < output.stat().st_size <= MAX_SCENE_BYTES:
            raise ValueError("Scene output is missing or exceeds its byte limit")
        scene = json.loads(output.read_text(encoding="utf-8"))
        _, confirmed = verified_inputs(root, case, records)
        if confirmed != inputs or scene_code_hash(root) != code_hash:
            raise ValueError("Source or scene implementation changed during generation")
        row["warnings"] = list(dict.fromkeys(scene.get("warnings", [])))
        row["warnings"].extend("Scene extraction: " + str(error) for error in scene.get("errors", []))
        candidate_status = scene.get("scene_status", "failed")
        row.update(geometry=scene.get("geometry", {}),
                   completeness=scene.get("completeness", {}), display_mode=scene.get("display_mode", "surface"),
                   bounds=scene.get("bounds"), cache_key=key, scene_worker_sha256=code_hash)
        if candidate_status not in {"ok", "partial"} or not scene.get("meshes"):
            row["status"] = "failed"
            return row
        if scene.get("source", {}).get("sha256") != record["sha256"]:
            raise ValueError("Scene is not bound to its actual primary STEP")
        verify_motion_source(root, motion_hash)
        scene["case"] = {"id": case["id"], "title": case["title"], "domain": case["domain"]}
        scene["motion"] = make_motion(scene)
        verify_motion_source(root, motion_hash)
        scene["provenance"] = {"inputs": inputs, "worker_code_sha256": code_hash,
                               "motion_code_sha256": motion_hash,
                               "independent_part_registration": "not_attempted"}
        raw = json_bytes(scene)
        if len(raw) > MAX_SCENE_BYTES:
            raise ValueError("Planned scene exceeds its uncompressed byte limit")
        compressed = gzip.compress(raw, compresslevel=6, mtime=0)
        artifact = root / "reports/assembly-motion/scenes" / (case["id"] + ".json.gz")
        artifact.parent.mkdir(parents=True, exist_ok=True)
        temporary = artifact.with_suffix(".part")
        temporary.write_bytes(compressed)
        verify_motion_source(root, motion_hash)
        temporary.replace(artifact)
        row.update(status=candidate_status, scene_url=relative_url(artifact, report), scene_bytes=len(compressed),
                   scene_sha256=hashlib.sha256(compressed).hexdigest(),
                   scene_uncompressed_bytes=len(raw), scene_content_sha256=hashlib.sha256(raw).hexdigest(),
                   instances=len(scene["instances"]), meshes=len(scene["meshes"]),
                   steps=len(scene["motion"]["steps"]), motion_kind=scene["motion"]["kind"], duration_seconds=18,
                   collision_checked=False, independent_part_registration="not_attempted")
        media = root / "reports/assembly-motion/media" / case["id"]
        if videos:
            phase, phase_timeout = "Video rendering", 300
            media.mkdir(parents=True, exist_ok=True)
            with (cache / (key + "-video.log")).open("wb") as log:
                render = subprocess.run(
                    [sys.executable, "-B", str(root / "tools/render_assembly_videos.py"),
                     "--scene", str(artifact), "--output-dir", str(media),
                     "--width", "768", "--height", "432", "--fps", "12", "--duration", "18", "--replace"],
                    cwd=root, stdout=log, stderr=subprocess.STDOUT, timeout=300, check=False,
                    env={**os.environ, "PYTHONPATH": str(root / "src"), "MPLCONFIGDIR": str(root / ".local/matplotlib")},
                )
            if render.returncode:
                row["warnings"].append("Video rendering failed; interactive source motion remains available")
        verify_motion_source(root, motion_hash)
        receipt_path = media / "receipt.json"
        if receipt_path.is_file():
            receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
            video, poster = media / "animation.mp4", media / "poster.jpg"
            if (video.is_file() and poster.is_file()
                    and receipt.get("scene_file_sha256") == row["scene_sha256"]
                    and receipt.get("video_sha256") == digest_file(video)
                    and receipt.get("poster_sha256") == digest_file(poster)
                    and receipt.get("codec") == "h264"
                    and receipt.get("changed_frames", 0) > 0):
                row.update(video_url=relative_url(video, report), poster_url=relative_url(poster, report),
                           video_receipt_url=relative_url(receipt_path, report),
                           video_bytes=video.stat().st_size, video_sha256=digest_file(video),
                           video_receipt=receipt)
            else:
                row["warnings"].append("Existing media is not verified against this scene; it is not shown")
        return row
    except subprocess.TimeoutExpired:
        row["warnings"].append(f"{phase} exceeded its isolated timeout ({phase_timeout:g}s); no substitute geometry")
    except Exception as error:
        row["warnings"].append(type(error).__name__ + ": " + str(error)[:700])
    return row


def render_page(root, index):
    template = (root / "web/assembly-motion.template.html").read_text(encoding="utf-8")
    replacements = {"__MOTION_CSS__": (root / "web/assembly-motion.css").read_text(encoding="utf-8"),
                    "__MOTION_JS__": (root / "web/assembly-motion.js").read_text(encoding="utf-8"),
                    "__MOTION_INDEX__": json_bytes(index).decode().replace("<", "\\u003c")}
    for marker, replacement in replacements.items():
        if template.count(marker) != 1:
            raise ValueError("Expected one template marker: " + marker)
        template = template.replace(marker, replacement)
    path = root / "reports/assembly-motion.html"
    temporary = path.with_suffix(".html.part")
    temporary.write_text(template, encoding="utf-8")
    temporary.replace(path)
    return path


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--only", action="append", default=[])
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--timeout", type=float, default=360)
    parser.add_argument("--videos", action="store_true")
    parser.add_argument("--max-triangles", type=int, default=1500000)
    parser.add_argument("--max-definition-triangles", type=int, default=200000)
    parser.add_argument("--max-instances", type=int, default=3000)
    args = parser.parse_args(argv)
    if not 1 <= args.workers <= 3 or not 10 <= args.timeout <= 900:
        parser.error("Use 1..3 workers and a bounded 10..900 second timeout")
    if not 1 <= args.max_triangles <= 1500000 or not 1 <= args.max_definition_triangles <= 200000 or not 1 <= args.max_instances <= 3000:
        parser.error("Scene budgets exceed the validated triangle, definition or instance limits")
    catalog = json.loads((ROOT / "datasets/assemblies-public-10/catalog.json").read_text())
    collection = json.loads((ROOT / "datasets/assemblies-public-10/collection.json").read_text())
    cases = catalog["cases"]
    if any(not CASE_ID.fullmatch(case["id"]) for case in cases):
        parser.error("Unsafe case identifier")
    if set(args.only) - {case["id"] for case in cases}:
        parser.error("Unknown assembly case")
    cases = [case for case in cases if not args.only or case["id"] in args.only]
    settings = {"max_triangles": args.max_triangles,
                "max_definition_triangles": args.max_definition_triangles, "max_instances": args.max_instances}
    code_hash = scene_code_hash(ROOT)
    motion_hash = MOTION_CODE_SHA256
    verify_motion_source(ROOT, motion_hash)
    rows = {}
    with ThreadPoolExecutor(max_workers=args.workers) as executor:
        pending = {executor.submit(build_case, ROOT, case, collection["files"], settings, code_hash,
                                   args.timeout, args.videos, motion_hash): case for case in cases}
        for future in as_completed(pending):
            row = future.result()
            rows[row["id"]] = row
            print(json.dumps({"case": row["id"], "status": row["status"], "instances": row.get("instances"),
                              "meshes": row.get("meshes"), "mode": row.get("display_mode"),
                              "video": bool(row.get("video_url")), "warnings": row["warnings"][-2:]},
                             ensure_ascii=False), flush=True)
    index = {"schema_version": 1, "built_at": datetime.now(timezone.utc).isoformat(),
             "cases": [rows[case["id"]] for case in cases],
             "scope": "Source STEP final poses and illustrative motion, not a verified assembly process",
             "local_only": True, "collision_checked": False}
    verify_motion_source(ROOT, motion_hash)
    target = ROOT / "reports/assembly-motion/index.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(json_bytes(index))
    report = render_page(ROOT, index)
    print(json.dumps({"report": str(report), "cases": len(index["cases"]),
                      "animated": sum(bool(row.get("scene_url")) for row in index["cases"]),
                      "videos": sum(bool(row.get("video_url")) for row in index["cases"])}), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
