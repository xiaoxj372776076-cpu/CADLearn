"""Verify drawing integrity and DXF vectors; DWG checks only its format header."""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import re
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path


VECTOR_TYPES = {"LINE", "LWPOLYLINE", "POLYLINE", "SPLINE", "ARC", "CIRCLE", "ELLIPSE", "3DFACE", "SOLID", "TRACE", "HATCH", "LEADER", "MLEADER", "MESH", "REGION", "DIMENSION", "XLINE", "RAY", "POINT"}
IMAGE_TYPES = {"IMAGE", "OLE2FRAME", "PDFUNDERLAY", "DWFUNDERLAY", "DGNUNDERLAY"}
UNIT_NAMES = {0: "unitless", 1: "inch", 2: "foot", 3: "mile", 4: "mm", 5: "cm", 6: "m", 7: "km", 8: "microinch", 9: "mil", 10: "yard", 11: "angstrom", 12: "nm", 13: "micrometre", 14: "dm", 15: "decametre", 16: "hectometre", 17: "gigametre", 18: "astronomical_unit", 19: "light_year", 20: "parsec", 21: "US_survey_foot", 22: "US_survey_inch", 23: "US_survey_yard", 24: "US_survey_mile"}
SCOPE_NOTE = "CAD format/vector-entity checks only. Production provenance, drawing-to-STEP consistency, dimensional accuracy and manufacturing suitability were not verified."


def sha256_and_header(path: Path) -> tuple[str, int, bytes]:
    digest = hashlib.sha256()
    count = 0
    header = b""
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            if not header:
                header = chunk[:8192]
            count += len(chunk)
            digest.update(chunk)
    return digest.hexdigest(), count, header


def discover(root: Path) -> tuple[dict, list]:
    groups = {}
    rejected = []
    sources = (root / "sources").resolve()
    manifests = sorted(sources.rglob("manifest.jsonl")) + sorted(sources.rglob("extracted_manifest.jsonl"))
    for manifest in manifests:
        wanted = "extracted" if manifest.name == "extracted_manifest.jsonl" else "downloaded"
        for number, line in enumerate(manifest.read_text(encoding="utf-8").splitlines(), start=1):
            if not line.strip():
                continue
            try:
                record = json.loads(line)
                format_name = record.get("format", "").lower()
                if record.get("status") != wanted or format_name not in {"dxf", "dwg"}:
                    continue
                sha = record["sha256"]
                if not re.fullmatch(r"[0-9a-f]{64}", sha):
                    raise ValueError("invalid manifest hash")
                relative = Path(record["relative_path"])
                path = (manifest.parent / relative).resolve()
                if relative.is_absolute() or not path.is_relative_to(sources):
                    raise ValueError("asset path is outside corpus sources")
                if not isinstance(record["bytes"], int) or isinstance(record["bytes"], bool) or record["bytes"] < 0:
                    raise ValueError("invalid manifest byte count")
                groups.setdefault(sha, []).append({"path": str(path), "bytes": record["bytes"], "format": format_name, "manifest": str(manifest.relative_to(root)), "manifest_line": number, "product_id": record.get("product_id"), "title": record.get("title")})
            except (AttributeError, KeyError, TypeError, ValueError) as error:
                rejected.append({"manifest": str(manifest.relative_to(root)), "line": number, "error": str(error)})
    return groups, rejected


def check_dxf(path: Path) -> dict:
    import ezdxf

    doc = ezdxf.readfile(path)
    model_counts = Counter(entity.dxftype() for entity in doc.modelspace())
    definition_counts = Counter(entity.dxftype() for block in doc.blocks for entity in block)
    vectors = sum(count for kind, count in definition_counts.items() if kind in VECTOR_TYPES)
    images = sum(count for kind, count in definition_counts.items() if kind in IMAGE_TYPES)
    dimensions = definition_counts.get("DIMENSION", 0)
    insunits = doc.header.get("$INSUNITS", 0)
    return {
        "status": "readable",
        "semantic_parser": "ezdxf",
        "semantic_parser_version": ezdxf.__version__,
        "semantic_parse_verified": True,
        "dxf_version": doc.dxfversion,
        "modelspace_entity_count": sum(model_counts.values()),
        "modelspace_entity_types": dict(model_counts),
        "defined_entity_count": sum(definition_counts.values()),
        "defined_entity_types": dict(definition_counts),
        "dimension_count": dimensions,
        "dimension_count_note": "Counts native DIMENSION entities only. Exploded or manually drawn dimensions may be LINE/TEXT/INSERT; zero does not prove there are no visible size annotations.",
        "modelspace_dimension_count": model_counts.get("DIMENSION", 0),
        "vector_entity_count": vectors,
        "image_or_underlay_entity_count": images,
        "has_vector_entities": vectors > 0,
        "drawing_class": "dimensioned_vector_drawing" if dimensions and vectors else "vector_drawing_without_dimension_entities" if vectors else "image_or_underlay_only" if images else "no_recognized_vector_entities",
        "declared_insunits": insunits,
        "declared_unit_name": UNIT_NAMES.get(insunits, "unknown"),
        "measurement_header": doc.header.get("$MEASUREMENT"),
        "units_note": "INSUNITS is the file's insertion-unit declaration, not a verified scale for every dimension or block. Unitless drawings are not automatically invalid.",
        "counting_note": "Defined counts include modelspace, paperspace and block definitions, including unused definitions. They do not multiply INSERT instances. A cutting contour without DIMENSION entities is still valid vector CAD.",
    }


def check_one(sha: str, references: list, parser_available: bool, max_bytes: int) -> dict:
    result = {"sha256": sha, "checked_at": datetime.now(timezone.utc).isoformat(), "format": references[0]["format"], "references": references, "verification_scope": SCOPE_NOTE}
    integrity = []
    header = b""
    seen = set()
    for reference in references:
        key = (reference["path"], reference["bytes"])
        if key in seen:
            continue
        seen.add(key)
        try:
            actual_sha, size, current_header = sha256_and_header(Path(reference["path"]))
            if not header:
                header = current_header
            integrity.append({"path": reference["path"], "bytes": size, "sha256": actual_sha, "verified": actual_sha == sha and size == reference["bytes"]})
        except OSError as error:
            integrity.append({"path": reference["path"], "verified": False, "error": str(error)})
    result["integrity_checks"] = integrity
    result["integrity_verified"] = bool(integrity) and all(record["verified"] for record in integrity)
    if not result["integrity_verified"]:
        return {**result, "status": "failed", "failure_stage": "integrity", "semantic_parse_verified": False}
    path = Path(references[0]["path"])
    if result["format"] == "dwg":
        magic = header[:6].decode("ascii", errors="replace")
        matched = re.fullmatch(r"AC10\d{2}", magic) is not None
        return {**result, "status": "header_verified" if matched else "failed", "dwg_magic": magic, "dwg_magic_verified": matched, "semantic_parse_verified": False, "dimension_count": None, "declared_unit_name": None, "dwg_note": "AC10xx header only; no DWG entity, unit, dimension or geometry decoding was performed."}
    binary = header.startswith(b"AutoCAD Binary DXF\r\n\x1a\x00")
    ascii_section = re.search(rb"(?:^|[\r\n])\s*0\s*[\r\n]+\s*SECTION(?:[\r\n]|$)", header) is not None
    result["dxf_format_marker_present"] = binary or ascii_section
    result["dxf_binary"] = binary
    if not parser_available:
        return {**result, "status": "header_verified" if binary or ascii_section else "unverified", "semantic_parse_verified": False, "reason": "ezdxf is not installed; no installation attempted"}
    if integrity[0]["bytes"] > max_bytes:
        return {**result, "status": "skipped", "semantic_parse_verified": False, "reason": "parser input-size limit", "maximum_parser_bytes": max_bytes}
    try:
        return {**result, **check_dxf(path)}
    except Exception as error:
        return {**result, "status": "failed", "semantic_parse_verified": False, "failure_stage": "dxf_parse", "error": f"{type(error).__name__}: {error}"}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parent)
    parser.add_argument("--max-file-mb", type=int, default=64)
    args = parser.parse_args()
    if args.max_file_mb <= 0:
        parser.error("--max-file-mb must be positive")
    root = args.root.resolve()
    parser_available = importlib.util.find_spec("ezdxf") is not None
    groups, rejected = discover(root)
    started = time.monotonic()
    results = [check_one(sha, references, parser_available, args.max_file_mb * 1024 * 1024) for sha, references in groups.items()]
    output = root / "drawing_checks.jsonl"
    temporary = output.with_suffix(".jsonl.tmp")
    with temporary.open("w", encoding="utf-8") as stream:
        for record in results:
            stream.write(json.dumps(record, ensure_ascii=False, allow_nan=False) + "\n")
    temporary.replace(output)
    counts = Counter(record["status"] for record in results)
    summary = {
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "unique_drawing_files": len(results),
        "formats": dict(Counter(record["format"] for record in results)),
        "integrity_verified_files": sum(record["integrity_verified"] for record in results),
        "status_counts": dict(counts),
        "ezdxf_available": parser_available,
        "dxf_semantically_readable_files": sum(record["format"] == "dxf" and record.get("semantic_parse_verified", False) for record in results),
        "dxf_files_with_vector_entities": sum(record["format"] == "dxf" and record.get("has_vector_entities", False) for record in results),
        "dxf_files_with_dimension_entities": sum(record["format"] == "dxf" and record.get("dimension_count", 0) > 0 for record in results if record.get("dimension_count") is not None),
        "dxf_dimension_entities": sum(record.get("dimension_count") or 0 for record in results),
        "dimension_count_note": "Counts native DIMENSION entities, not all visually readable annotations. A zero count is not proof of an undimensioned or invalid drawing.",
        "dwg_header_verified_files": sum(record.get("dwg_magic_verified", False) for record in results),
        "dwg_semantic_decoding_performed": False,
        "declared_dxf_units": dict(Counter(record["declared_unit_name"] for record in results if record["format"] == "dxf" and record.get("semantic_parse_verified"))),
        "manifest_records_rejected": rejected,
        "elapsed_seconds": round(time.monotonic() - started, 3),
        "verification_scope": SCOPE_NOTE,
    }
    (root / "drawing_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
