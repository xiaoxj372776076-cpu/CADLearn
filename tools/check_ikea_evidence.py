"""Read-only, standard-library verification of the pinned IKEA manual subset.

Source ZIPs/PDFs must match the reviewed Git blobs and acquisition SHA-256s.
Every OBJ is re-extracted and inspected only in an external temporary directory.
One exact 119-MiB EKET OBJ may be absent from the checkout: its verified source
ZIP preserves the complete original. No other missing original is exempted.
No network, source mutation, manual interpretation or factory certification.
"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path, PurePosixPath
import re
import sys
import tempfile
from urllib.parse import quote
import zipfile

# Isolated Python removes the script directory; trust only this tool's own path.
TOOLS_ROOT = Path(__file__).resolve().parent
if str(TOOLS_ROOT) not in sys.path:
    sys.path.insert(0, str(TOOLS_ROOT))

from collect_ikea_evidence import (
    COMMIT, MAX_EXTRACTED_BYTES, REPOSITORY, extract_objs,
    safe_destination, safe_relative, sha256_file, validate_catalog, verify_source,
)


ROOT = TOOLS_ROOT.parent
COLLECTION = "datasets/assembly-sequences-author-manuals"
MAX_JSON_BYTES = 2 * 1024**2
SOURCE_TREE = "761a89d36bc59979c32a9ba6a6bf7cdce5488342"
SHA256 = re.compile(r"[0-9a-f]{64}\Z")
PINNED_VARIANTS = {
    "lack-30449908": {
        "30449908": {
            "folder": "LACK_30449908_55x55", "obj_archive": "LACK_30449908_55x55.zip",
            "manual_document": "AA-207276-4", "archive_bytes": 961473,
            "archive_git_blob_sha1": "a9ab9763dc0a43dccf53602bef142768c3941192",
            "manual_bytes": 240992, "manual_git_blob_sha1": "b9f598d3befb560178991b9ce39b5d41daf57965",
        },
    },
    "eket-70332124": {
        "70332124": {
            "folder": "EKET_70332124_35x25x35", "obj_archive": "EKET_70332124_35x25x35.zip",
            "manual_document": "AA-1914763-5", "archive_bytes": 6455011,
            "archive_git_blob_sha1": "caff1cd83755776575dccb4abda44a84050fbc9f",
            "manual_bytes": 3112517, "manual_git_blob_sha1": "b85c502e4da3fbfd1da5dac079cc7413675f15ba",
        },
    },
    "eket-00333947": {
        "00333947": {
            "folder": "EKET_00333947_70x35x35", "obj_archive": "EKET_00333947_70x35x35.zip",
            "manual_document": "AA-1914748-7", "archive_bytes": 20799973,
            "archive_git_blob_sha1": "a9eb9a477615bc408e7fcec11cc099cb72be5269",
            "manual_bytes": 5214775, "manual_git_blob_sha1": "5e922b39871a30811b72f7cc3ed38d8ac086da27",
        },
    },
    "bekvam-step-stool": {
        "30178884": {
            "folder": "BEKV\u00c4M_30178884", "obj_archive": "BEKVAM_30178884.zip",
            "manual_document": "AA-444158-9", "archive_bytes": 1210473,
            "archive_git_blob_sha1": "25b11d5ba1750af47e605dfec54b58b211606b2d",
            "manual_bytes": 634618, "manual_git_blob_sha1": "9e3e32dc00b981dc35162b145400d8fe4bd6a6c6",
        },
        "40463852": {
            "folder": "BEKV\u00c4M_40463852", "obj_archive": "BEKVAM_40463852.zip",
            "manual_document": "AA-323406-7", "archive_bytes": 2060371,
            "archive_git_blob_sha1": "94e8f38a6d8e9aaa87da734ecbe0e3299cc53366",
            "manual_bytes": 974727, "manual_git_blob_sha1": "0bdbb5fb2885eeedbac1641b398cfbb2311600bd",
        },
    },
    "dalfred-60155602": {
        "60155602": {
            "folder": "DALFRED_60155602", "obj_archive": "DALFRED_60155602.zip",
            "manual_document": "AA-399492-11", "archive_bytes": 5722553,
            "archive_git_blob_sha1": "aae62110f12982ae0c28496264cab85aff7bd592",
            "manual_bytes": 496830, "manual_git_blob_sha1": "3cbbe292f6fa0fc6d05ad3e8245f1137ab201221",
        },
    },
}
ARCHIVE_PRESERVED_ORIGINAL = {
    "product_id": "eket-00333947", "variant_id": "00333947",
    "archive_member": "EKET_00333947_70x35x35.obj",
    "local_path": "originals/eket-00333947/00333947/obj/EKET_00333947_70x35x35.obj",
    "bytes": 124309366, "sha256": "d19b71b46429177a82c6f63aa14886f8c6505dc6190e41b87dd5dfeb46f93ea9",
    "crc32": "f5ea428f", "parent_archive_sha256": "d40dd275b6d1322281f958a1b63a4788a2832aba0b30692b0bcc09a4c132ee33",
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, "Duplicate JSON object key: " + key)
        result[key] = value
    return result


def same_json(left, right):
    if type(left) is not type(right):
        return False
    if isinstance(left, dict):
        return set(left) == set(right) and all(same_json(left[key], right[key]) for key in left)
    if isinstance(left, list):
        return len(left) == len(right) and all(same_json(a, b) for a, b in zip(left, right))
    return left == right


def read_json(path):
    require(not path.is_symlink() and path.is_file(), "JSON source must be a regular file")
    require(0 < path.stat().st_size <= MAX_JSON_BYTES, "JSON source exceeds byte budget")
    def constant(value):
        raise ValueError("Non-finite JSON constant: " + value)
    def floating(value):
        number = float(value)
        require(math.isfinite(number), "Non-finite JSON exponent")
        return number
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_object,
                      parse_constant=constant, parse_float=floating)


def by_id(values, label):
    require(isinstance(values, list), label + " must be a list")
    result = {}
    for value in values:
        require(isinstance(value, dict) and isinstance(value.get("id"), str), "Invalid " + label + " entry")
        require(value["id"] not in result, "Duplicate " + label + " ID")
        result[value["id"]] = value
    return result


def pinned_files(pin):
    return {
        "obj_archive": {
            "source_path": f"Dataset/{pin['folder']}/obj/{pin['obj_archive']}",
            "bytes": pin["archive_bytes"], "git_blob_sha1": pin["archive_git_blob_sha1"],
        },
        "author_manual_pdf": {
            "source_path": f"Dataset/{pin['folder']}/pdf_documentation/{pin['manual_document']}.pdf",
            "bytes": pin["manual_bytes"], "git_blob_sha1": pin["manual_git_blob_sha1"],
        },
    }


def file_roles(files):
    require(isinstance(files, list) and len(files) == 2, "Each version must have two source files")
    roles = {}
    for item in files:
        require(isinstance(item, dict) and item.get("role") in {"obj_archive", "author_manual_pdf"},
                "Unsupported source file role")
        require(item["role"] not in roles, "Duplicate source file role")
        roles[item["role"]] = item
    require(set(roles) == {"obj_archive", "author_manual_pdf"}, "Missing geometry archive or author manual")
    return roles


def validate_contract(catalog, receipt, catalog_digest):
    validate_catalog(catalog)
    require(type(catalog.get("schema_version")) is int, "Catalog schema version must be an integer")
    require(catalog["source"].get("git_tree_sha1") == SOURCE_TREE, "Catalog Git tree is not reviewed")
    require(catalog["source"].get("url") == f"https://github.com/{REPOSITORY}", "Catalog source URL differs")
    require(type(receipt.get("schema_version")) is int and receipt["schema_version"] == 1,
            "Unsupported collection receipt schema")
    require(receipt.get("collection_id") == "assembly-sequences-author-manuals", "Wrong collection ID")
    require(receipt.get("source_commit") == COMMIT and receipt.get("catalog_sha256") == catalog_digest,
            "Receipt is not bound to this fixed-commit catalog")
    require(receipt.get("process_kind") == "author_manual" and receipt.get("machine_trajectories") is False,
            "Manual evidence cannot be promoted to machine trajectories")
    products = by_id(catalog["products"], "catalog product")
    collected = by_id(receipt.get("products"), "collected product")
    require(set(products) == set(PINNED_VARIANTS) == set(collected), "Expected exactly the five pinned products")
    require(type(receipt.get("distinct_products")) is int and receipt["distinct_products"] == len(products),
            "Distinct product count differs")
    require(type(receipt.get("geometry_versions")) is int and receipt["geometry_versions"] == 6,
            "Expected six geometry versions, not six different products")
    for product_id, product in products.items():
        original = collected[product_id]
        first_pin = PINNED_VARIANTS[product_id][sorted(PINNED_VARIANTS[product_id])[0]]
        expected_source = f"https://github.com/{REPOSITORY}/tree/{COMMIT}/" + quote("Dataset/" + first_pin["folder"], safe="/")
        require(product.get("source_url") == expected_source, "Catalog product source URL is not the pinned official directory")
        require(original.get("title") == product.get("title") and original.get("source_url") == product.get("source_url"),
                "Collected product identity/source differs")
        require(same_json(original.get("process"), product.get("process")), "Collected process/rights evidence differs")
        variants = by_id(product["variants"], "catalog version")
        versions = by_id(original.get("variants"), "collected version")
        require(set(variants) == set(PINNED_VARIANTS[product_id]) == set(versions), "Pinned version IDs differ")
        for variant_id, variant in variants.items():
            pin = PINNED_VARIANTS[product_id][variant_id]
            version = versions[variant_id]
            require(variant.get("article_number") == variant_id and version.get("article_number") == variant_id,
                    "Article number/version ID differs")
            require(variant.get("manual_document") == pin["manual_document"]
                    and version.get("manual_document") == pin["manual_document"], "Manual document/version mapping differs")
            require(version.get("status") == "verified_geometry_and_author_manual", "Version is not a verified source pair")
            expected, actual = file_roles(variant["files"]), file_roles(version.get("files"))
            for role, fixed in pinned_files(pin).items():
                for key, value in fixed.items():
                    require(expected[role].get(key) == value, "Catalog source metadata differs from fixed Git blob pin")
                for key in ("role", "source_path", "download_url", "bytes", "git_blob_sha1"):
                    require(actual[role].get(key) == expected[role].get(key), "Receipt source metadata differs from catalog")
                require(actual[role].get("status") == "verified" and actual[role].get("origin") == "publisher_original_file",
                        "Unsupported source provenance/status")
                require(isinstance(actual[role].get("sha256"), str) and SHA256.fullmatch(actual[role]["sha256"]),
                        "Invalid recorded source SHA-256")
                expected_local = f"originals/{product_id}/{variant_id}/{PurePosixPath(fixed['source_path']).name}"
                require(actual[role].get("local_path") == expected_local, "Source file belongs to another product/version")
    return products, collected


def archive_only_exception(product_id, variant_id, entry, archive_sha256):
    expected = ARCHIVE_PRESERVED_ORIGINAL
    return (product_id == expected["product_id"] and variant_id == expected["variant_id"]
            and entry.get("archive_member") == expected["archive_member"]
            and entry.get("local_path") == expected["local_path"]
            and type(entry.get("bytes")) is int and entry["bytes"] == expected["bytes"]
            and entry.get("sha256") == expected["sha256"] and entry.get("crc32") == expected["crc32"]
            and archive_sha256 == expected["parent_archive_sha256"])


def check_collection(root=ROOT, *, max_extracted_bytes=MAX_EXTRACTED_BYTES):
    result = {
        "schema_version": 1, "passed": False, "errors": [], "source_commit": COMMIT,
        "distinct_products": 0, "geometry_versions": 0, "source_files_verified": 0,
        "archive_obj_members_verified": 0, "expanded_obj_files_verified": 0,
        "archive_preserved_originals": 0, "archive_only_originals_absent": 0,
        "temporary_extraction_bytes": 0, "network_downloads": False,
        "source_scripts_executed": False, "source_files_modified": False,
        "factory_execution_validated": False,
    }
    try:
        require(type(max_extracted_bytes) is int and 0 < max_extracted_bytes <= MAX_EXTRACTED_BYTES,
                "Extraction budget must be positive and at most 512 MiB")
        root = Path(root)
        require(not root.is_symlink() and root.is_dir(), "Repository root must be a regular directory")
        root = root.resolve(strict=True)
        base = safe_destination(root, COLLECTION)
        catalog_path = safe_destination(base, "catalog.json")
        receipt_path = safe_destination(base, "collection.json")
        catalog, receipt = read_json(catalog_path), read_json(receipt_path)
        products, collected = validate_contract(catalog, receipt, sha256_file(catalog_path))
        result["distinct_products"] = len(products)
        result["geometry_versions"] = sum(len(product["variants"]) for product in products.values())
        temporary_parent = Path(tempfile.gettempdir()).resolve(strict=True)
        require(not temporary_parent.is_relative_to(root), "Temporary extraction directory must be outside repository")
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError) as error:
        result["errors"].append({"context": "catalog/receipt", "error": str(error)})
        return result
    for product_id in sorted(products):
        versions = by_id(collected[product_id]["variants"], "collected version")
        for variant_id in sorted(versions):
            version = versions[variant_id]
            context = product_id + "/" + variant_id
            roles = file_roles(version["files"])
            archive_path = None
            archive_sha256 = None
            for role, item in roles.items():
                try:
                    path = safe_destination(base, item["local_path"])
                    actual_sha256 = verify_source(path, item)
                    require(actual_sha256 == item["sha256"], "Source SHA-256 differs from acquisition receipt")
                    result["source_files_verified"] += 1
                    if role == "obj_archive":
                        archive_path, archive_sha256 = path, actual_sha256
                except (OSError, ValueError, TypeError, KeyError, zipfile.BadZipFile) as error:
                    result["errors"].append({"context": context + "/" + role, "error": str(error)})
            if archive_path is None:
                continue
            try:
                declared = version.get("obj_members")
                require(isinstance(declared, list) and 1 <= len(declared) <= 4096, "Invalid declared OBJ member set")
                declared_by_name = {}
                for entry in declared:
                    require(isinstance(entry, dict), "Invalid OBJ member receipt")
                    name = str(safe_relative(entry.get("archive_member", "")))
                    require(name not in declared_by_name, "Duplicate declared OBJ member")
                    declared_by_name[name] = entry
                with tempfile.TemporaryDirectory(prefix="cadlearn-ikea-check-", dir=temporary_parent) as temporary:
                    extracted = extract_objs(archive_path, Path(temporary),
                                             max_bytes=max_extracted_bytes - result["temporary_extraction_bytes"])
                    result["temporary_extraction_bytes"] += sum(entry["bytes"] for entry in extracted)
                    require({entry["archive_member"] for entry in extracted} == set(declared_by_name),
                            "ZIP OBJ member IDs differ from declared receipt")
                    for actual in extracted:
                        entry = declared_by_name[actual["archive_member"]]
                        for key in ("archive_member", "relative_path", "bytes", "sha256", "crc32", "crc_verified", "geometry"):
                            require(same_json(entry.get(key), actual[key]),
                                    "ZIP member " + key + " differs from acquisition receipt")
                        require(entry.get("source_commit") == COMMIT and entry.get("source_url") == roles["obj_archive"]["download_url"]
                                and entry.get("parent_archive_sha256") == archive_sha256
                                and entry.get("origin") == "publisher_obj_in_verified_archive", "OBJ parent archive/source binding differs")
                        local = f"originals/{product_id}/{variant_id}/obj/{actual['relative_path']}"
                        require(entry.get("local_path") == local, "OBJ local path belongs to another version")
                        path = safe_destination(base, local)
                        preserved = archive_only_exception(product_id, variant_id, entry, archive_sha256)
                        if preserved:
                            result["archive_preserved_originals"] += 1
                        result["archive_obj_members_verified"] += 1
                        if not path.exists():
                            require(preserved, "Required small expanded OBJ is missing: " + local)
                            result["archive_only_originals_absent"] += 1
                        else:
                            require(not path.is_symlink() and path.is_file() and path.stat().st_size == actual["bytes"],
                                    "Expanded original OBJ type/size differs")
                            require(sha256_file(path) == actual["sha256"], "Expanded original OBJ SHA-256 differs")
                            result["expanded_obj_files_verified"] += 1
                counts = version.get("counts")
                require(isinstance(counts, dict) and counts.get("part_instances") is None
                        and counts.get("unique_part_definitions") is None, "OBJ labels cannot become verified part instances/definitions")
                expected_counts = {
                    "publisher_obj_files": len(extracted),
                    "obj_object_definitions": sum(entry["geometry"]["object_definitions"] for entry in extracted),
                    "obj_group_definitions": sum(entry["geometry"]["group_definitions"] for entry in extracted),
                    "part_count_status": "unverified_against_manufacturer_manual",
                }
                for key, value in expected_counts.items():
                    require(type(counts.get(key)) is type(value) and counts.get(key) == value, "Recorded OBJ counts/status differ")
            except (OSError, ValueError, TypeError, KeyError, zipfile.BadZipFile, RuntimeError, EOFError) as error:
                result["errors"].append({"context": context + "/OBJ archive", "error": str(error)})
    result["passed"] = (not result["errors"] and result["distinct_products"] == 5
                        and result["geometry_versions"] == 6 and result["source_files_verified"] == 12
                        and result["archive_obj_members_verified"] == 6)
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT, help="Repository checkout to verify offline")
    parser.add_argument("--max-extracted-bytes", type=int, default=MAX_EXTRACTED_BYTES,
                        help="Global temporary OBJ extraction budget, at most 512 MiB")
    args = parser.parse_args(argv)
    result = check_collection(args.root, max_extracted_bytes=args.max_extracted_bytes)
    print(json.dumps(result, indent=2, ensure_ascii=True))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
