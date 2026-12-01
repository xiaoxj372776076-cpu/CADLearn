"""Small, source-bound links from the existing atlas to new assembly collections."""

from __future__ import annotations

import hashlib
from pathlib import Path
from urllib.parse import quote

from .assembly_sequences import (
    AUDIT, COLLECTION, INDEX, JSON_ROLES, MAX_JSON, RECEIPT, SHA256,
    parse_json, read_bytes, require, safe_file,
)


AUTHOR_COLLECTION = "datasets/assembly-sequences-author-manuals"
AUTHOR_RECEIPT = AUTHOR_COLLECTION + "/collection.json"
AUTHOR_AUDIT = AUTHOR_COLLECTION + "/manual-audit.json"
IKEA_COMMIT = "2c3f453a7ed7e3a056939ecca6a888ccfaf5695c"


def optional_json(root, relative):
    try:
        raw = read_bytes(root, relative, MAX_JSON)
    except FileNotFoundError:
        return None, None
    return parse_json(raw), hashlib.sha256(raw).hexdigest()


def sequence_links(root):
    index, index_digest = optional_json(root, INDEX)
    if index is None:
        return None
    require(isinstance(index, dict) and index.get("schema_version") == 1,
            "Unsupported sequence index in atlas")
    cases, summary = index.get("cases"), index.get("summary")
    require(isinstance(cases, list) and len(cases) >= 500 and isinstance(summary, dict),
            "Atlas sequence collection must contain at least 500 verified assemblies")
    audit, audit_digest = optional_json(root, AUDIT)
    _, receipt_digest = optional_json(root, RECEIPT)
    require(isinstance(audit, dict) and receipt_digest is not None and
            audit.get("source_receipt_sha256") == receipt_digest == index.get("source_receipt_sha256"),
            "Atlas sequence index/audit/acquisition provenance differs")
    ids, fingerprints, part_total, sources = set(), set(), 0, set()
    for case in cases:
        require(isinstance(case, dict) and isinstance(case.get("id"), str) and case["id"] not in ids,
                "Duplicate sequence assembly ID in atlas")
        ids.add(case["id"])
        fingerprint = case.get("geometry_fingerprint")
        require(isinstance(fingerprint, str) and SHA256.fullmatch(fingerprint) and fingerprint not in fingerprints,
                "Duplicate final-mesh fingerprint in atlas")
        fingerprints.add(fingerprint)
        count = case.get("part_instance_count")
        require(type(count) is int and 2 <= count <= 20 and case.get("independent_part_file_count") == count and
                case.get("sequence_kind") == "research_generated_trajectory" and
                case.get("local_physics_verified") is False, "Invalid sequence counts or verification claim in atlas")
        part_total += count
        sources.add(case.get("source_dataset"))
    expected = {"assembly_count": len(cases), "part_instance_count": part_total,
                "source_count": len(sources), "source_generated_trajectory_count": len(cases),
                "author_manual_count": 0, "local_physics_verified_count": 0}
    require(summary == expected and audit.get("summary") == expected and
            {case["id"] for case in audit.get("cases", [])} == ids,
            "Atlas sequence summary differs from individual records")
    ordered = sorted(cases, key=lambda case: (case["part_instance_count"], case["id"]))
    featured = [ordered[round(index * (len(ordered) - 1) / 11)] for index in range(12)]
    return {"schema_version": 1, "summary": summary, "source_dataset": "AssemblyBench v1",
            "index_url": "assembly-sequences/index.json", "index_sha256": index_digest,
            "audit_url": "../" + AUDIT, "audit_sha256": audit_digest,
            "acquisition_url": "../" + RECEIPT, "acquisition_sha256": receipt_digest,
            "report_url": "assembly-sequences.html", "csv_url": "../" + COLLECTION + "/assemblies.csv",
            "source_url": "https://zenodo.org/records/19742725",
            "excluded_invalid_count": len(audit.get("excluded_invalid", [])),
            "excluded_duplicate_count": len(audit.get("excluded_duplicates", [])),
            "featured_cases": [{key: case[key] for key in (
                "id", "source_id", "title", "source_url", "part_instance_count", "independent_part_file_count",
                "thumbnail_url", "sequence_kind", "local_physics_verified")}
                for case in featured]}


def author_links(root):
    collection, digest = optional_json(root, AUTHOR_RECEIPT)
    if collection is None:
        return None
    products = collection.get("products")
    require(collection.get("schema_version") == 1 and collection.get("source_commit") == IKEA_COMMIT and
            collection.get("process_kind") == "author_manual" and collection.get("machine_trajectories") is False and
            isinstance(products, list) and len(products) == 5 and collection.get("distinct_products") == 5,
            "Unsupported author manual collection in atlas")
    audit, audit_digest = optional_json(root, AUTHOR_AUDIT)
    if audit is not None:
        require(audit.get("schema_version") == 1 and audit.get("source_collection_sha256") == digest,
                "Author manual audit is not bound to its source collection")
    audits = {(item["product_id"], item["variant_id"]): item for item in audit.get("variants", [])} if audit else {}
    rows, ids, versions = [], set(), 0
    for product in products:
        require(isinstance(product.get("id"), str) and product["id"] not in ids,
                "Duplicate author product in atlas")
        ids.add(product["id"])
        variants = product.get("variants")
        require(isinstance(variants, list) and 1 <= len(variants) <= 2,
                "Invalid author product variant count")
        versions += len(variants)
        variant = variants[0]
        files = variant.get("files", [])
        by_role = {item["role"]: item for item in files}
        require(set(by_role) == {"obj_archive", "author_manual_pdf"} and len(files) == 2,
                "Author product needs its original model archive and manual")
        for item in files:
            relative = AUTHOR_COLLECTION + "/" + item["local_path"]
            raw = read_bytes(root, relative, 64 * 1024**2)
            require(len(raw) == item["bytes"] and hashlib.sha256(raw).hexdigest() == item["sha256"],
                    "Author product original differs from its source receipt")
        counts = variant.get("counts", {})
        evidence = audits.get((product["id"], variant["id"]), {})
        preview_url = None
        for preview in evidence.get("previews", []):
            if preview.get("role") == "assembled_diagram":
                raw = read_bytes(root, preview["path"], 8 * 1024**2)
                require(len(raw) == preview["bytes"] and hashlib.sha256(raw).hexdigest() == preview["sha256"],
                        "Author source-diagram preview differs from its audit")
                preview_url = preview["path"].removeprefix("reports/")
                break
        rows.append({"id": product["id"], "title": product["title"], "source_url": product["source_url"],
                     "variant_count": len(variants), "display_variant_id": variant["id"],
                     "sequence_kind": "author_manual", "machine_trajectories": False,
                     "model_part_instance_count": evidence.get("model_part_instance_count"),
                     "manual_bom_count": evidence.get("manual_bom_count"),
                     "distinct_part_definition_count": evidence.get("distinct_part_definition_count"),
                     "obj_object_count": counts.get("obj_object_definitions"),
                     "count_status": evidence.get("count_status", "unverified_against_manufacturer_manual"),
                     "count_note": evidence.get("count_note", counts.get("count_note")),
                     "thumbnail_url": preview_url,
                     "manual_url": "../" + quote(AUTHOR_COLLECTION + "/" + by_role["author_manual_pdf"]["local_path"], safe="/"),
                     "model_archive_url": "../" + quote(AUTHOR_COLLECTION + "/" + by_role["obj_archive"]["local_path"], safe="/"),
                     "manual_rights_status": product["process"]["rights_status"]})
    require(versions == 6 and collection.get("geometry_versions") == 6,
            "Author product versions are not the reviewed six")
    return {"schema_version": 1, "product_count": len(rows), "version_count": versions,
            "machine_trajectory_count": 0, "collection_sha256": digest,
            "collection_url": "../" + AUTHOR_RECEIPT, "audit_url": "../" + AUTHOR_AUDIT if audit else None,
            "audit_sha256": audit_digest, "source_dataset": "IKEA official 3D Assembly Dataset",
            "source_url": "https://github.com/IKEA/IKEA3DAssemblyDataset/tree/" + IKEA_COMMIT,
            "cases": rows}
