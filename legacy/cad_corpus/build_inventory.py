"""Build verified inventories and published drawing/STEP associations."""

from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath


MODEL_FORMATS = {"step", "stp", "iges", "igs", "stl", "dwg", "dxf", "sat", "x_t", "x_b", "sldprt", "sldasm", "prt", "asm", "catpart", "catproduct", "rvt", "rfa", "ifc", "obj"}
STEP_FORMATS = {"step", "stp"}
DRAWING_FORMATS = {"pdf", "dxf", "dwg"}
INTEGRITY_KEYS = {"sha256", "bytes", "format", "status", "relative_path", "retrieved_at", "final_url", "download_url"}
ORIGINAL_AUDIT_DIRS = {"catalogs", "fa", "portals", "yhdfa"}


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def json_records(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def save_json(path: Path, value) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def save_jsonl(path: Path, records) -> None:
    with path.open("w", encoding="utf-8") as stream:
        for record in records:
            stream.write(json.dumps(record, ensure_ascii=False) + "\n")


def reviewed_metadata(root: Path) -> tuple[dict, dict]:
    by_url = {}
    by_repository_path = {}
    for path in sorted(root.rglob("reviewed*.json")):
        payload = json.loads(path.read_text(encoding="utf-8"))
        items = payload if isinstance(payload, list) else payload.get("assets", [])
        for item in items:
            by_url[item["download_url"]] = item
            if item.get("source_repository") and item.get("source_path"):
                key = (item["source_repository"], item.get("source_revision"), item["source_path"])
                by_repository_path[key] = item
    return by_url, by_repository_path


def enrich_record(record: dict, by_url: dict, by_repository_path: dict) -> dict:
    annotation = by_url.get(record["download_url"], {})
    protected = INTEGRITY_KEYS | ({"title", "asset_role"} if record.get("archive_member") else set())
    result = {**record, **{key: value for key, value in annotation.items() if key not in protected}}
    member = record.get("archive_member")
    if member and record.get("source_repository"):
        parts = PurePosixPath(member).parts
        source_path = "/".join(parts[1:])
        key = (record["source_repository"], record.get("source_revision"), source_path)
        item = by_repository_path.get(key)
        if item:
            result.update({key: value for key, value in item.items() if key not in INTEGRITY_KEYS})
            result["published_download_url"] = item["download_url"]
            result["archive_source_path_matched"] = True
        elif record.get("format") in STEP_FORMATS and "master assembly" in member.lower():
            result["asset_role"] = "assembly_step_model"
            result["assembly_status"] = "publisher_declared_assembly_not_process_labels"
    if "OrlaMechCAD-Nano" in result.get("source_site", "") and result.get("product_id", "").startswith("ORL-"):
        result["pair_id"] = "orla:" + result["product_id"]
        result["pairing_scope"] = "provider_catalog_component"
    return result


def source_assets(root: Path) -> tuple[list[dict], list[dict]]:
    by_url, by_repository_path = reviewed_metadata(root)
    acquired = []
    events = []
    for name in ("manifest.jsonl", "extracted_manifest.jsonl"):
        for manifest in sorted((root / "sources").rglob(name)):
            for record in json_records(manifest):
                if record.get("status") not in {"downloaded", "extracted"}:
                    events.append(record)
                    continue
                path = manifest.parent / record["relative_path"]
                if not path.is_file() or path.stat().st_size != record["bytes"] or sha256_file(path) != record["sha256"]:
                    raise ValueError(f"Integrity check failed: {path}")
                enriched = enrich_record(record, by_url, by_repository_path)
                enriched["raw_file"] = str(path.relative_to(root))
                enriched["source_directory"] = str(manifest.parent.relative_to(root))
                acquired.append(enriched)
    return acquired, events


def published_pairs(acquired: list[dict]) -> list[dict]:
    groups = defaultdict(list)
    for record in acquired:
        if record.get("pair_id"):
            groups[record["pair_id"]].append(record)
    pairs = []
    for pair_id, records in sorted(groups.items()):
        steps = {record["raw_file"] for record in records if record["format"] in STEP_FORMATS}
        drawings = {record["raw_file"] for record in records if record["format"] in DRAWING_FORMATS and "manual" not in record.get("asset_role", "")}
        scope = next((record.get("pairing_scope") for record in records if record.get("pairing_scope")), None)
        profile = any(record.get("drawing_kind") == "2D_cutting_profile_not_dimensioned_engineering_sheet" for record in records)
        if scope is None and profile:
            scope = "published_cutting_profile_part_revision"
        pairs.append({
            "pair_id": pair_id,
            "product_id": records[0].get("product_id"),
            "part_id": records[0].get("part_id"),
            "association_status": "acquired_published_association" if steps and drawings else "incomplete",
            "pairing_scope": scope or "unspecified_published_association",
            "drawing_kind": "not_a_drawing" if not drawings else "cutting_profile" if profile else "published_dimensioned_drawing",
            "drawing_files": sorted(drawings),
            "step_files": sorted(steps),
            "step_unique_hashes": sorted({record["sha256"] for record in records if record["format"] in STEP_FORMATS}),
            "drawing_unique_hashes": sorted({record["sha256"] for record in records if record["format"] in DRAWING_FORMATS}),
            "source_pages": sorted({record["source_page"] for record in records if record.get("source_page")}),
            "licenses": sorted({record["license"] for record in records if record.get("license")}),
            "deprecated": any(record.get("deprecated") for record in records),
            "geometric_pair_consistency_verified": False,
            "cadquery_code": None,
            "assembly_process": None,
        })
    return pairs


def build(root: Path) -> dict:
    root = root.resolve()
    acquired, failures = source_assets(root)
    pdf_by_hash = {}
    for path in sorted((root / "sources").rglob("pdf_links.json")):
        for record in json.loads(path.read_text(encoding="utf-8")):
            if "pages" in record:
                pdf_by_hash[record["sha256"]] = record
    geometry_by_hash = {record["sha256"]: record for record in json_records(root / "geometry_checks.jsonl")}
    drawing_by_hash = {record["sha256"]: record for record in json_records(root / "drawing_checks.jsonl")}
    assets = {}
    for record in acquired:
        sha256 = record["sha256"]
        if sha256 not in assets:
            pdf = pdf_by_hash.get(sha256)
            pdf_metadata = {
                "pdf_pages": pdf["pages"],
                "drawing_page_candidates": pdf.get("drawing_page_candidates", []),
                "drawing_page_detection_note": "Best-effort keyword matching; image-only pages or font mappings can omit drawing pages.",
            } if pdf else {}
            manual = "manual" in record.get("asset_role", "")
            assembly = record.get("asset_role") == "assembly_step_model"
            assets[sha256] = {
                **record,
                **pdf_metadata,
                "step_validation": geometry_by_hash.get(sha256) if record["format"] in STEP_FORMATS else None,
                "drawing_validation": drawing_by_hash.get(sha256) if record["format"] in {"dxf", "dwg"} else None,
                "workflow_alignment": {
                    "drawing_reference": record["raw_file"] if record["format"] in DRAWING_FORMATS and not manual else None,
                    "cadquery_code": None,
                    "step_model": record["raw_file"] if record["format"] in STEP_FORMATS else None,
                    "assembly_process": None,
                    "assembly_process_reference": record["raw_file"] if manual else None,
                    "assembled_product_reference": record["raw_file"] if assembly else None,
                    "alignment_status": "published_reference_pending_geometry_and_process_alignment",
                },
                "allowed_for_training": False,
                "training_decision": "No blanket approval; review intended use, attribution, noncommercial, copyleft and third-party rights.",
                "provenance": [],
            }
        assets[sha256]["provenance"].append(record)
    inventory = list(assets.values())
    save_jsonl(root / "inventory.jsonl", inventory)
    pairs = published_pairs(acquired)
    save_jsonl(root / "pair_index.jsonl", pairs)
    audits = []
    audit_files = []
    original_audits = 0
    for path in sorted((root / "sources").rglob("*.json")):
        if path.name not in {"audit.json", "site_audit.json"}:
            continue
        payload = json.loads(path.read_text(encoding="utf-8"))
        entries = payload.get("sites", payload.get("datasets", []))
        audits.extend({**entry, "audit_file": str(path.relative_to(root))} for entry in entries)
        if path.parent.name in ORIGINAL_AUDIT_DIRS:
            original_audits += len(entries)
        audit_files.append(str(path.relative_to(root)))
    save_json(root / "site_audits.json", {"sites": audits, "audit_files": audit_files})
    downloaded = {record["sha256"]: record for record in acquired if record["status"] == "downloaded"}
    extracted = {record["sha256"]: record for record in acquired if record["status"] == "extracted"}
    formats = Counter(record["format"] for record in inventory)
    network_formats = Counter(record["format"] for record in downloaded.values())
    successful_urls = {record["download_url"] for record in acquired if record["status"] == "downloaded"}
    unresolved_urls = {record["download_url"] for record in failures} - successful_urls
    reviewed_by_url, _ = reviewed_metadata(root)
    available_source_urls = successful_urls | {record["published_download_url"] for record in acquired if record.get("published_download_url")}
    unacquired_urls = set(reviewed_by_url) - available_source_urls
    by_source = {}
    for directory in sorted({record["source_directory"] for record in acquired}):
        unique = {record["sha256"]: record for record in acquired if record["source_directory"] == directory}
        source_formats = Counter(record["format"] for record in unique.values())
        by_source[directory] = {"unique_assets_including_extracted": len(unique), "formats": dict(source_formats)}
    readable = sum(geometry_by_hash.get(record["sha256"], {}).get("status") == "readable" for record in inventory if record["format"] in STEP_FORMATS)
    complete_pairs = [pair for pair in pairs if pair["association_status"] == "acquired_published_association"]
    summary = {
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "collection_status": "public_cad_and_drawings_partial_corpus" if any(formats[name] for name in STEP_FORMATS) else "partial_reference_documents_only",
        "website_mirror_complete": False,
        "requested_sites_audited": original_audits,
        "audited_source_entries": len(audits),
        "unique_downloaded_files": len(downloaded),
        "unique_downloaded_bytes": sum(record["bytes"] for record in downloaded.values()),
        "unique_assets_including_extracted": len(inventory),
        "unique_asset_bytes_including_extracted": sum(record["bytes"] for record in inventory),
        "extracted_member_files": len(extracted),
        "downloaded_cad_or_model_files": sum(count for name, count in network_formats.items() if name in MODEL_FORMATS),
        "downloaded_step_files": sum(network_formats[name] for name in STEP_FORMATS),
        "available_step_files_including_extracted": sum(formats[name] for name in STEP_FORMATS),
        "available_pdf_documents": formats["pdf"],
        "available_dxf_files": formats["dxf"],
        "available_dwg_files": formats["dwg"],
        "catalog_excerpt_documents": sum(record.get("document_extent") == "catalog_excerpt" for record in inventory),
        "inspected_pdf_pages": sum(record.get("pdf_pages", 0) for record in inventory),
        "formats_including_extracted": dict(formats),
        "files_hash_verified": len(inventory),
        "step_kernel_readable_files": readable,
        "dxf_semantically_readable_files": sum(record["format"] == "dxf" and drawing_by_hash.get(record["sha256"], {}).get("semantic_parse_verified", False) for record in inventory),
        "dwg_header_verified_files": sum(record["format"] == "dwg" and drawing_by_hash.get(record["sha256"], {}).get("dwg_magic_verified", False) for record in inventory),
        "published_associations_with_local_step_and_drawing": len(complete_pairs),
        "exact_manufacturer_product_pairs": sum(pair["pairing_scope"] == "exact_product" for pair in complete_pairs),
        "cutting_profile_part_revision_pairs": sum(pair["pairing_scope"] == "published_cutting_profile_part_revision" for pair in complete_pairs),
        "provider_catalog_component_pairs": sum(pair["pairing_scope"] == "provider_catalog_component" for pair in complete_pairs),
        "product_family_associations": sum(pair["pairing_scope"] == "product_family" for pair in complete_pairs),
        "geometrically_validated_drawing_step_pairs": 0,
        "training_approved_files": 0,
        "failed_or_skipped_download_events": len(failures),
        "unresolved_reviewed_download_urls": sorted(unresolved_urls),
        "unacquired_reviewed_download_urls": sorted(unacquired_urls),
        "download_event_scope": "Manifest events only; historical sandbox/network/redirect failures are retained even after a successful retry. Audit restrictions are recorded separately.",
        "source_audit_files": audit_files,
        "by_source": by_source,
        "scope_note": "Counts exclude pre-existing BenchCAD samples. Network downloads and safely extracted members are counted separately. Published drawing/STEP associations are not independently verified geometric matches. Cutting DXF profiles are not dimensioned PDF engineering sheets.",
        "missing_workflow_stages": ["verified drawing-to-STEP geometry alignment", "CadQuery reconstruction programs", "structured assembly graph and process labels", "validated whole-product assemblies"],
    }
    save_json(root / "collection_summary.json", summary)
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parent)
    args = parser.parse_args()
    print(json.dumps(build(args.root), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
