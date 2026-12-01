#!/usr/bin/env python3
"""Clone the committed local repository and verify an offline, isolated deployment.

The temporary checkout has no inherited venv, caches or service state. Only a
child started by this script is stopped; the user's running site is untouched.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import http.client
import io
import json
import math
import os
from pathlib import Path
import re
import socket
import stat
import subprocess
import sys
import tempfile
import time
from urllib.parse import quote
import uuid


ROOT = Path(__file__).resolve().parents[1]
MANIFEST = "datasets/site-snapshot.json"
HTTP_TIMEOUT = 30
ORIGINAL_HEAD_INTERVAL = 0.01
GENERATOR = "cadlearn.clone_validation"
INDUSTRIAL_PAGE = "reports/industrial-samples.html"
INDUSTRIAL_CASE_MESHES = {
    "S01": ("s01-asm", "s01-ks", "s01-zr"),
    "S02": ("s02",),
    "S03": ("s03",),
    "S04": ("s04",),
    "S05": ("s05",),
}
SEQUENCE_PAGE = "reports/assembly-sequences.html"
SEQUENCE_DATA = "datasets/assembly-sequences"
SEQUENCE_INDEX = "reports/assembly-sequences/index.json"
SEQUENCE_RECEIPT = SEQUENCE_DATA + "/collection.json"
SEQUENCE_AUDIT = SEQUENCE_DATA + "/audit.json"
SEQUENCE_CSV = SEQUENCE_DATA + "/assemblies.csv"
SEQUENCE_SOURCE = "https://zenodo.org/records/19742725"
SEQUENCE_JSON_ROLES = ("order", "motions", "poses", "manual", "part_names", "meta")
SEQUENCE_CSV_FIELDS = (
    "id", "source_id", "source_dataset", "source_url", "format", "part_instance_count",
    "distinct_part_definition_count", "independent_part_file_count", "sequence_kind",
    "local_physics_verified", "order_url", "motions_url", "manual_url", "manifest_url",
)
IKEA_DATA = "datasets/assembly-sequences-author-manuals"
IKEA_COMMIT = "2c3f453a7ed7e3a056939ecca6a888ccfaf5695c"
IKEA_TREE = "761a89d36bc59979c32a9ba6a6bf7cdce5488342"
IKEA_VARIANTS = {
    ("lack-30449908", "30449908"): ("LACK_30449908_55x55", "AA-207276-4", "lack-30449908", (1,)),
    ("bekvam-step-stool", "30178884"): ("BEKVAM_30178884", "AA-444158-9", "bekvam-30178884", (2, 3)),
    ("bekvam-step-stool", "40463852"): ("BEKVAM_40463852", "AA-323406-7", "bekvam-40463852", (7, 2)),
    ("dalfred-60155602", "60155602"): ("DALFRED_60155602", "AA-399492-11", "dalfred-60155602", (8, 3)),
    ("eket-70332124", "70332124"): ("EKET_70332124_35x25x35", "AA-1914763-5", "eket-70332124", (1, 7)),
    ("eket-00333947", "00333947"): ("EKET_00333947_70x35x35", "AA-1914748-7", "eket-00333947", (1, 7)),
}
IKEA_ARCHIVE_ONLY = {
    "path": IKEA_DATA + "/originals/eket-00333947/00333947/obj/EKET_00333947_70x35x35.obj",
    "bytes": 124309366,
    "sha256": "d19b71b46429177a82c6f63aa14886f8c6505dc6190e41b87dd5dfeb46f93ea9",
    "archive_member": "EKET_00333947_70x35x35.obj", "crc32": "f5ea428f",
    "archive_path": IKEA_DATA + "/originals/eket-00333947/00333947/EKET_00333947_70x35x35.zip",
    "archive_sha256": "d40dd275b6d1322281f958a1b63a4788a2832aba0b30692b0bcc09a4c132ee33",
}
JSON_BUDGET = 32 * 1024**2
SHA256 = re.compile(r"[0-9a-f]{64}\Z")
IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,79}\Z")


class CloneVerificationError(ValueError):
    pass


def clean_environment():
    blocked = {"PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV", "CONDA_PREFIX", "CONDA_DEFAULT_ENV"}
    environment = {key: value for key, value in os.environ.items()
                   if key not in blocked and not key.startswith(("CADLEARN_", "GIT_"))}
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    environment["GIT_TERMINAL_PROMPT"] = "0"
    return environment


def run_checked(command, cwd, environment, timeout=180):
    result = subprocess.run(command, cwd=cwd, env=environment, capture_output=True,
                            text=True, timeout=timeout, check=False)
    if result.returncode:
        raise CloneVerificationError("Command failed: " + " ".join(map(str, command)) + "\n" +
                                     (result.stdout + result.stderr)[-6000:])
    return result.stdout


def checked_json(text, label, field="passed", expected=True):
    try:
        value = json.loads(text)
    except (ValueError, TypeError) as error:
        raise CloneVerificationError(label + " did not return JSON") from error
    if not isinstance(value, dict) or type(value.get(field)) is not type(expected) or value.get(field) != expected:
        raise CloneVerificationError(label + " reported a failed or unsupported result")
    if value.get("errors") != []:
        raise CloneVerificationError(label + " reported errors")
    return value


def request(port, path, expected_status, record=None, method="GET", host=None, *, instance=None, pid=None, content_type=None):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=HTTP_TIMEOUT)
    try:
        headers = {"Host": host} if host is not None else {}
        connection.request(method, path, headers=headers)
        response = connection.getresponse()
        if response.status != expected_status:
            raise CloneVerificationError(f"HTTP {method} {path}: {response.status}, expected {expected_status}")
        if instance is not None and response.getheader("X-CADLearn-Instance") != instance:
            raise CloneVerificationError("HTTP response is not from the temporary site instance: " + path)
        if pid is not None and response.getheader("X-CADLearn-Pid") != str(pid):
            raise CloneVerificationError("HTTP response is not from the temporary site process: " + path)
        result = {"status": response.status, "content_type": response.getheader("Content-Type"),
                  "content_length": response.getheader("Content-Length")}
        if content_type is not None and (result["content_type"] or "").split(";", 1)[0].strip().lower() != content_type:
            raise CloneVerificationError("Unexpected HTTP content type: " + path)
        if record is not None:
            if result["content_length"] != str(record["bytes"]):
                raise CloneVerificationError("HTTP length differs from snapshot: " + path)
            if method != "HEAD":
                digest, size = hashlib.sha256(), 0
                for chunk in iter(lambda: response.read(1024 * 1024), b""):
                    size += len(chunk)
                    if size > record["bytes"]:
                        raise CloneVerificationError("HTTP response exceeded snapshot length: " + path)
                    digest.update(chunk)
                if size != record["bytes"] or digest.hexdigest() != record["sha256"]:
                    raise CloneVerificationError("HTTP bytes differ from snapshot: " + path)
                result["sha256"] = digest.hexdigest()
        return result
    except (OSError, http.client.HTTPException) as error:
        raise CloneVerificationError(
            f"HTTP {method} {path}: {type(error).__name__}: {error}"
        ) from error
    finally:
        connection.close()


def free_port():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def require(condition, message):
    if not condition:
        raise CloneVerificationError(message)


def valid_digest(value):
    return isinstance(value, str) and SHA256.fullmatch(value) is not None


def repository_path(value):
    require(isinstance(value, str) and value and not any(
        char in value for char in "\\:%?#") and not any(ord(char) < 32 or ord(char) == 127 for char in value),
        "Unsafe cloned resource path")
    require(all(part and not part.startswith(".") for part in value.split("/")),
            "Cloned resource path must be relative and traversal-free")
    return value


def snapshot_record(files, relative, maximum=100 * 1024**2):
    repository_path(relative)
    item = files.get(relative)
    require(isinstance(item, dict) and item.get("path") == relative
            and type(item.get("bytes")) is int and 0 < item["bytes"] <= maximum
            and valid_digest(item.get("sha256")),
            "Cloned resource is missing or invalid in snapshot: " + relative)
    return item


def bind_record(files, declared, relative, maximum=100 * 1024**2):
    item = snapshot_record(files, relative, maximum)
    require(isinstance(declared, dict) and declared.get("path") == relative
            and type(declared.get("bytes")) is int and declared["bytes"] == item["bytes"]
            and declared.get("sha256") == item["sha256"],
            "Resource metadata differs from snapshot: " + relative)
    return item


def read_snapshot(checkout, files, relative, maximum=JSON_BUDGET):
    item = snapshot_record(files, relative, maximum)
    target = checkout
    try:
        for index, part in enumerate(relative.split("/")):
            target = target / part
            info = target.lstat()
            require(not stat.S_ISLNK(info.st_mode) and
                    (stat.S_ISREG(info.st_mode) if index == len(relative.split("/")) - 1 else stat.S_ISDIR(info.st_mode)),
                    "Cloned resource is not a regular, symlink-free file: " + relative)
        descriptor = os.open(target, os.O_RDONLY | os.O_NOFOLLOW | getattr(os, "O_NONBLOCK", 0))
        with os.fdopen(descriptor, "rb") as stream:
            info = os.fstat(stream.fileno())
            require(stat.S_ISREG(info.st_mode) and info.st_size == item["bytes"],
                    "Cloned resource type/size differs: " + relative)
            raw = stream.read(maximum + 1)
        require(len(raw) == item["bytes"] and hashlib.sha256(raw).hexdigest() == item["sha256"],
                "Cloned resource bytes differ from snapshot: " + relative)
        return raw
    except OSError as error:
        raise CloneVerificationError("Cloned resource could not be read: " + relative) from error


def read_snapshot_json(checkout, files, relative, maximum=JSON_BUDGET):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            require(key not in result, "Duplicate JSON resource key: " + key)
            result[key] = value
        return result

    def constant(value):
        raise CloneVerificationError("Non-finite JSON resource value: " + value)

    def floating(value):
        number = float(value)
        require(math.isfinite(number), "Non-finite JSON resource number")
        return number

    try:
        value = json.loads(read_snapshot(checkout, files, relative, maximum).decode("utf-8"),
                           object_pairs_hook=unique, parse_constant=constant, parse_float=floating)
    except (UnicodeError, ValueError, RecursionError) as error:
        raise CloneVerificationError("Invalid cloned resource JSON: " + relative) from error
    require(isinstance(value, dict) and type(value.get("schema_version")) is int and value["schema_version"] == 1,
            "Unsupported cloned resource schema: " + relative)
    return value


def indexed_rows(values, label, key="id"):
    require(isinstance(values, list), label + " must be a list")
    result = {}
    for value in values:
        require(isinstance(value, dict) and isinstance(value.get(key), str) and value[key] not in result,
                "Missing, invalid or duplicate " + label)
        result[value[key]] = value
    return result


def exact_counts(value, expected, label):
    require(isinstance(value, dict) and all(type(value.get(key)) is int and value[key] == count
                                           for key, count in expected.items()), label + " counts differ")


def branch_enabled(checkout, files, page, prefixes):
    return (page in files if page is not None else False) or any(
        relative == prefix or relative.startswith(prefix + "/") for relative in files for prefix in prefixes
    ) or any((checkout / relative).exists() or (checkout / relative).is_symlink()
             for relative in ((*prefixes, page) if page is not None else prefixes))


def sequence_resources(checkout, files):
    required = [SEQUENCE_PAGE, SEQUENCE_INDEX, SEQUENCE_RECEIPT, SEQUENCE_AUDIT, SEQUENCE_CSV]
    for relative in required:
        snapshot_record(files, relative)
    index = read_snapshot_json(checkout, files, SEQUENCE_INDEX)
    receipt = read_snapshot_json(checkout, files, SEQUENCE_RECEIPT)
    audit = read_snapshot_json(checkout, files, SEQUENCE_AUDIT)
    source = receipt.get("source")
    require(isinstance(source, dict) and source.get("dataset") == "AssemblyBench" and source.get("version") == "v1"
            and source.get("record_url") == SEQUENCE_SOURCE, "Sequence receipt source is not AssemblyBench v1")
    receipt_hash = files[SEQUENCE_RECEIPT]["sha256"]
    require(index.get("source_receipt_sha256") == audit.get("source_receipt_sha256") == receipt_hash,
            "Sequence index/audit is not bound to the cloned acquisition receipt")
    rows = indexed_rows(index.get("cases"), "sequence case")
    acquired = indexed_rows(receipt.get("cases"), "acquired sequence case")
    reviewed = indexed_rows(audit.get("cases"), "sequence audit case")
    require(500 <= len(rows) <= 10000 and set(rows) == set(reviewed) and set(rows) <= set(acquired),
            "Expected at least 500 complete, distinct source assemblies with matching audit cases")
    require(type(index.get("minimum_target")) is int and index["minimum_target"] == 500
            and type(audit.get("minimum_target")) is int and audit["minimum_target"] == 500,
            "Sequence collection minimum target differs")
    source_ids, source_records = set(), {}
    for case_id, case in acquired.items():
        source_id = case.get("source_id")
        require(isinstance(source_id, str) and IDENTIFIER.fullmatch(source_id) and case_id == "ab-" + source_id
                and source_id not in source_ids, "Acquired sequence/source identity is invalid or duplicated")
        source_ids.add(source_id)
        declared = case.get("files")
        require(isinstance(declared, list) and 8 <= len(declared) <= 26, "Invalid acquired sequence file set")
        records = {}
        prefix = "originals/" + case_id + "/"
        for item in declared:
            require(isinstance(item, dict), "Invalid acquired sequence file record")
            path = repository_path(item.get("path"))
            require(path.startswith(prefix) and path not in records, "Source file is duplicate, unsafe or cross-case")
            relative = SEQUENCE_DATA + "/" + path
            records[path] = bind_record(files, {**item, "path": relative}, relative, 64 * 1024**2)
        source_records[case_id] = records
    exclusions = []
    for key in ("excluded_invalid", "excluded_duplicates"):
        exclusions.extend(indexed_rows(audit.get(key), "sequence " + key).keys())
    require(len(exclusions) == len(set(exclusions)) and not set(exclusions).intersection(rows)
            and set(rows) | set(exclusions) == set(acquired), "Sequence acquisition/audit partition differs")
    exact_counts(audit, {"accepted_assembly_count": len(rows), "acquired_assembly_count": len(acquired)}, "Sequence audit")
    require(audit.get("local_physics_verified") is False, "Source trajectories cannot become locally certified plans")
    scenes, thumbnails, reviews, originals, fingerprints, total_parts = [], [], [], {}, set(), 0
    for case_id, row in rows.items():
        source_id = acquired[case_id]["source_id"]
        count, order = row.get("part_instance_count"), row.get("order")
        require(row.get("source_id") == source_id and row.get("source_dataset") == "AssemblyBench v1"
                and row.get("source_url") == SEQUENCE_SOURCE and row.get("format") == "OBJ"
                and row.get("sequence_kind") == "research_generated_trajectory"
                and row.get("local_physics_verified") is False and row.get("distinct_part_definition_count") is None,
                "Sequence source/format/evidence identity differs: " + case_id)
        require(type(count) is int and 2 <= count <= 20 and isinstance(order, list) and len(order) == count
                and all(isinstance(part, str) and IDENTIFIER.fullmatch(part) for part in order)
                and len(set(order)) == count, "Sequence part/order count is invalid: " + case_id)
        exact_counts(row, {"independent_part_file_count": count}, "Sequence independent parts")
        exact_counts(acquired[case_id], {"part_instance_count": count}, "Acquired sequence parts")
        fingerprint = row.get("geometry_fingerprint")
        require(valid_digest(fingerprint) and fingerprint not in fingerprints and valid_digest(row.get("source_bundle_sha256")),
                "Sequence geometry/source fingerprint is invalid or duplicated: " + case_id)
        fingerprints.add(fingerprint)
        detail = reviewed[case_id]
        require(detail.get("geometry_fingerprint") == fingerprint, "Sequence audit fingerprint differs: " + case_id)
        exact_counts(detail, {"part_instance_count": count}, "Sequence audit parts")
        for field, folder, extension, destinations in (
            ("scene", "reports/assembly-sequences/scenes/", ".json.gz", scenes),
            ("thumbnail", "reports/assembly-sequences/thumbnails/", ".svg", thumbnails),
            ("review", SEQUENCE_DATA + "/reviews/", ".json", reviews),
        ):
            declaration = detail.get(field)
            require(isinstance(declaration, dict) and valid_digest(declaration.get("sha256")), "Invalid sequence " + field)
            relative = folder + case_id + "-" + declaration["sha256"][:16] + extension
            bind_record(files, declaration, relative, 64 * 1024**2 if field == "scene" else JSON_BUDGET)
            url_field = "manifest_url" if field == "review" else field + "_url"
            expected_url = "../" + relative if field == "review" else relative.removeprefix("reports/")
            require(row.get(url_field) == expected_url, "Sequence media URL is unsafe or cross-case: " + case_id)
            destinations.append(relative)
        scene_record = files[scenes[-1]]
        require(type(row.get("scene_bytes")) is int and row["scene_bytes"] == scene_record["bytes"]
                and row.get("scene_sha256") == scene_record["sha256"]
                and type(row.get("scene_uncompressed_bytes")) is int and 0 < row["scene_uncompressed_bytes"] <= 64 * 1024**2
                and valid_digest(row.get("scene_content_sha256")), "Sequence scene byte/hash metadata differs: " + case_id)
        prefix = SEQUENCE_DATA + "/originals/" + case_id + "/"
        expected_originals = [prefix + role + ".json" for role in SEQUENCE_JSON_ROLES]
        for role in ("order", "motions", "manual"):
            require(row.get(role + "_url") == "../" + prefix + role + ".json", "Sequence source JSON URL is cross-case")
        parts = row.get("parts")
        require(isinstance(parts, list) and len(parts) == count, "Sequence independent part list differs")
        for part_id, part in zip(order, parts):
            relative = prefix + "objs_normalized/" + part_id + ".obj"
            require(isinstance(part, dict) and part.get("id") == part_id and part.get("url") == "../" + relative
                    and isinstance(part.get("label"), str) and 0 < len(part["label"]) <= 512
                    and not any(ord(char) < 32 or ord(char) == 127 for char in part["label"]),
                    "Sequence independent part is unsafe, duplicate or cross-case")
            expected_originals.append(relative)
        records = source_records[case_id]
        require(set(records) == {relative.removeprefix(SEQUENCE_DATA + "/") for relative in expected_originals},
                "Sequence source file set differs from its parts and six JSON roles")
        review = read_snapshot_json(checkout, files, reviews[-1])
        require(all(review.get(key) == row.get(key) for key in (
            "id", "source_id", "source_dataset", "source_url", "source_bundle_sha256", "geometry_fingerprint",
            "format", "sequence_kind")) and review.get("local_physics_verified") is False
            and review.get("source_order") == order and review.get("distinct_part_definition_count") is None,
            "Sequence review identity/order differs")
        exact_counts(review, {"part_instance_count": count, "independent_part_file_count": count}, "Sequence review parts")
        review_files = indexed_rows(review.get("files"), "sequence review file", key="path")
        require(set(review_files) == set(records), "Sequence review/source file set differs")
        for path, declaration in review_files.items():
            bind_record(files, {**declaration, "path": SEQUENCE_DATA + "/" + path}, SEQUENCE_DATA + "/" + path)
        originals[case_id] = expected_originals
        total_parts += count
    summary = {"assembly_count": len(rows), "part_instance_count": total_parts, "source_count": 1,
               "source_generated_trajectory_count": len(rows), "author_manual_count": 0, "local_physics_verified_count": 0}
    exact_counts(index.get("summary"), summary, "Sequence summary")
    exact_counts(audit.get("summary"), summary, "Sequence audit summary")
    try:
        table = csv.DictReader(io.StringIO(read_snapshot(checkout, files, SEQUENCE_CSV).decode("utf-8")))
        require(table.fieldnames == list(SEQUENCE_CSV_FIELDS), "Sequence CSV fields differ")
        table_rows = indexed_rows(list(table), "sequence CSV case")
        require(set(table_rows) == set(rows), "Sequence CSV cases differ")
        for case_id, row in rows.items():
            require(all(table_rows[case_id].get(field) == ("" if row.get(field) is None else str(row[field]))
                        for field in SEQUENCE_CSV_FIELDS), "Sequence CSV metadata differs: " + case_id)
    except (UnicodeError, csv.Error) as error:
        raise CloneVerificationError("Sequence CSV could not be read") from error
    selected = sorted(rows)
    selected = [selected[number] for number in sorted({0, len(selected) // 2, len(selected) - 1})]
    selected_set = set(selected)
    return {"required": required, "scenes": scenes, "thumbnails": thumbnails, "reviews": reviews,
            "sample_media": [path for path in scenes + thumbnails + reviews
                             if any(path == reviewed[case_id][role]["path"] for case_id in selected_set
                                    for role in ("scene", "thumbnail", "review"))],
            "sample_originals": [path for case_id in selected for path in originals[case_id]],
            "generated_resource_count": 3 * len(rows) + 4,
            "generated_bytes": sum(files[path]["bytes"] for path in scenes + thumbnails + reviews + required
                                   if path != SEQUENCE_RECEIPT),
            "acquired_assembly_count": len(acquired),
            "acquired_source_file_records": sum(map(len, source_records.values())), **summary}


def ikea_resources(checkout, files):
    required = [IKEA_DATA + "/" + name for name in ("catalog.json", "collection.json", "manual-audit.json")]
    catalog, receipt, audit = [read_snapshot_json(checkout, files, relative, 2 * 1024**2) for relative in required]
    source = catalog.get("source")
    require(isinstance(source, dict) and source.get("repository") == "IKEA/IKEA3DAssemblyDataset"
            and source.get("commit") == IKEA_COMMIT and source.get("git_tree_sha1") == IKEA_TREE
            and source.get("url") == "https://github.com/IKEA/IKEA3DAssemblyDataset",
            "IKEA evidence source is not the pinned official repository")
    for value in (catalog, receipt, audit):
        require(value.get("collection_id") == "assembly-sequences-author-manuals", "Wrong IKEA evidence collection ID")
    require(receipt.get("catalog_sha256") == files[required[0]]["sha256"]
            and audit.get("source_collection_path") == required[1]
            and audit.get("source_collection_sha256") == files[required[1]]["sha256"],
            "IKEA acquisition/manual audit is not bound to the cloned catalog/receipt")
    for value in (receipt, audit):
        exact_counts(value, {"distinct_products": 5, "geometry_versions": 6}, "IKEA evidence")
        require(value.get("source_commit") == IKEA_COMMIT and value.get("process_kind") == "author_manual"
                and value.get("machine_trajectories") is False, "IKEA author diagrams cannot become machine trajectories")
    require(audit.get("factory_execution_validated") is False, "IKEA manual audit cannot certify factory execution")
    generation = audit.get("preview_generation")
    require(isinstance(generation, dict) and generation.get("kind") == "original_manufacturer_pdf_render"
            and generation.get("format") == "PNG", "IKEA previews must remain original PDF diagrams")
    exact_counts(generation, {"file_count": 11, "max_dimension_px": 1500}, "IKEA manual preview")
    products = indexed_rows(catalog.get("products"), "IKEA catalog product")
    collected = indexed_rows(receipt.get("products"), "IKEA collected product")
    expected_products = {product_id for product_id, _ in IKEA_VARIANTS}
    require(set(products) == set(collected) == expected_products, "Expected exactly five pinned IKEA products")
    audit_variants = audit.get("variants")
    require(isinstance(audit_variants, list) and len(audit_variants) == 6, "Expected exactly six IKEA audited geometry versions")
    audited = {}
    for variant in audit_variants:
        require(isinstance(variant, dict) and isinstance(variant.get("product_id"), str)
                and isinstance(variant.get("variant_id"), str), "Invalid IKEA audited version")
        key = (variant["product_id"], variant["variant_id"])
        require(key in IKEA_VARIANTS and key not in audited, "IKEA audited version is duplicate or cross-product")
        audited[key] = variant
    originals, previews, archive_only = [], [], []
    for product_id, product in products.items():
        planned = indexed_rows(product.get("variants"), "IKEA catalog version")
        versions = indexed_rows(collected[product_id].get("variants"), "IKEA collected version")
        expected_versions = {variant_id for current_product, variant_id in IKEA_VARIANTS if current_product == product_id}
        require(set(planned) == set(versions) == expected_versions, "IKEA product versions differ from the pin")
        for variant_id, version in versions.items():
            basename, document, preview_name, pages = IKEA_VARIANTS[product_id, variant_id]
            prefix = IKEA_DATA + "/originals/" + product_id + "/" + variant_id + "/"
            require(version.get("status") == "verified_geometry_and_author_manual"
                    and version.get("manual_document") == document, "IKEA version lacks a verified model/manual pair")
            declared = indexed_rows(version.get("files"), "IKEA source role", key="role")
            expected = indexed_rows(planned[variant_id].get("files"), "IKEA catalog source role", key="role")
            require(set(declared) == set(expected) == {"obj_archive", "author_manual_pdf"}, "IKEA source file roles differ")
            for role, name in (("obj_archive", basename + ".zip"), ("author_manual_pdf", document + ".pdf")):
                item, pin = declared[role], expected[role]
                relative = prefix + name
                require(item.get("local_path") == relative.removeprefix(IKEA_DATA + "/")
                        and item.get("status") == "verified" and item.get("origin") == "publisher_original_file"
                        and all(item.get(field) == pin.get(field) for field in (
                            "source_path", "download_url", "bytes", "git_blob_sha1")), "IKEA source file is cross-version or unverified")
                bind_record(files, {**item, "path": relative}, relative, 64 * 1024**2)
                originals.append(relative)
            members = version.get("obj_members")
            require(isinstance(members, list) and len(members) == 1 and isinstance(members[0], dict),
                    "Expected one original OBJ member per IKEA version")
            member = members[0]
            model_path = prefix + "obj/" + basename + ".obj"
            archive_path = prefix + basename + ".zip"
            require(member.get("archive_member") == member.get("relative_path") == basename + ".obj"
                    and member.get("local_path") == model_path.removeprefix(IKEA_DATA + "/")
                    and member.get("crc_verified") is True and member.get("source_commit") == IKEA_COMMIT
                    and member.get("source_url") == declared["obj_archive"].get("download_url")
                    and member.get("parent_archive_sha256") == files[archive_path]["sha256"]
                    and member.get("origin") == "publisher_obj_in_verified_archive"
                    and type(member.get("bytes")) is int and 0 < member["bytes"] <= 512 * 1024**2
                    and valid_digest(member.get("sha256")), "IKEA OBJ parent-archive/version binding differs")
            if model_path in files:
                bind_record(files, {**member, "path": model_path}, model_path, 512 * 1024**2)
                originals.append(model_path)
            else:
                exception = IKEA_ARCHIVE_ONLY
                require(model_path == exception["path"] and type(member["bytes"]) is int
                        and member["bytes"] == exception["bytes"] and member["sha256"] == exception["sha256"]
                        and member["archive_member"] == exception["archive_member"] and member.get("crc32") == exception["crc32"]
                        and archive_path == exception["archive_path"] and files[archive_path]["sha256"] == exception["archive_sha256"]
                        and not (checkout / model_path).exists() and not (checkout / model_path).is_symlink(),
                        "Missing IKEA original is not the single pinned archive-preserved OBJ: " + model_path)
                archive_only.append(model_path)
            detail = audited[product_id, variant_id]
            manual = detail.get("manual")
            manual_path = prefix + document + ".pdf"
            bind_record(files, manual, manual_path)
            require(manual.get("document") == document and type(manual.get("pdf_page_count")) is int
                    and 1 <= manual["pdf_page_count"] <= 1000, "IKEA manual document/page count differs")
            model = detail.get("model")
            require(isinstance(model, dict) and model.get("path") == model_path
                    and type(model.get("bytes")) is int and model["bytes"] == member["bytes"]
                    and model.get("sha256") == member["sha256"], "IKEA manual audit/model identity differs")
            images = indexed_rows(detail.get("previews"), "IKEA manual preview", key="path")
            expected_images = {"reports/assembly-author-manuals/previews/" + preview_name + f"-manual-p{page:03d}.png": page
                               for page in pages}
            require(set(images) == set(expected_images), "IKEA manual preview is missing, duplicate or cross-version")
            for path, page in expected_images.items():
                image = images[path]
                bind_record(files, image, path, 4 * 1024**2)
                require(type(image.get("pdf_page_number")) is int and image["pdf_page_number"] == page
                        and page <= manual["pdf_page_count"] and image.get("pdf_sha256") == files[manual_path]["sha256"],
                        "IKEA preview is not bound to its exact author PDF/page")
                previews.append(path)
    require(len(originals) == 18 - len(archive_only) and len(previews) == 11 and len(set(previews)) == 11,
            "IKEA original/preview coverage differs")
    return {"required": required, "originals": originals, "previews": previews, "archive_only": archive_only,
            "distinct_products": 5, "geometry_versions": 6, "source_files_verified": 12,
            "archive_obj_members_verified": 6}


def validate_sequence_check(value, resources):
    require(isinstance(value, dict) and value.get("passed") is True and value.get("errors") == [],
            "Sequence collection requires a successful independent checker")
    expected = {key: resources[key] for key in (
        "assembly_count", "part_instance_count", "source_count", "source_generated_trajectory_count",
        "author_manual_count", "local_physics_verified_count", "acquired_assembly_count", "acquired_source_file_records")}
    expected.update({"files_verified": resources["generated_resource_count"],
                     "generated_bytes_verified": resources["generated_bytes"],
                     "source_files_verified": resources["part_instance_count"] + 6 * resources["assembly_count"]})
    exact_counts(value, expected, "Independent sequence checker")
    require(value.get("network_downloads") is False and value.get("source_scripts_executed") is False
            and value.get("local_physics_verified") is False, "Sequence checker did not preserve the read-only validation boundary")


def validate_ikea_check(value, resources):
    require(isinstance(value, dict) and value.get("passed") is True and value.get("errors") == [],
            "IKEA archive exception requires a successful independent checker")
    exact_counts(value, {"distinct_products": 5, "geometry_versions": 6, "source_files_verified": 12,
                         "archive_obj_members_verified": 6, "expanded_obj_files_verified": 6 - len(resources["archive_only"]),
                         "archive_only_originals_absent": len(resources["archive_only"]), "archive_preserved_originals": 1},
                 "Independent IKEA checker")
    require(value.get("source_commit") == IKEA_COMMIT and all(value.get(key) is False for key in (
        "network_downloads", "source_scripts_executed", "source_files_modified", "factory_execution_validated")),
        "IKEA checker did not preserve fixed-source/read-only evidence boundaries")


def industrial_resources(checkout, files):
    review_path = "reports/industrial-samples/review.json"
    resources = [INDUSTRIAL_PAGE, review_path, "reports/industrial-samples/step-validation.json"]
    resources.extend("reports/industrial-samples/meshes/" + mesh_id + ".json"
                     for mesh_ids in INDUSTRIAL_CASE_MESHES.values() for mesh_id in mesh_ids)
    for relative in resources:
        item = files.get(relative)
        if (not isinstance(item, dict) or item.get("path") != relative
                or type(item.get("bytes")) is not int or item["bytes"] < 0
                or not isinstance(item.get("sha256"), str) or len(item["sha256"]) != 64
                or any(char not in "0123456789abcdef" for char in item["sha256"])):
            raise CloneVerificationError("Industrial review resource is missing or invalid in snapshot: " + relative)
    try:
        review = json.loads((checkout / review_path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise CloneVerificationError("Industrial review JSON could not be read") from error
    if (not isinstance(review, dict) or type(review.get("schema_version")) is not int
            or review["schema_version"] != 1 or review.get("generator") != "cadlearn.industrial_review"
            or not isinstance(review.get("cases"), list)
            or any(not isinstance(case, dict) or not isinstance(case.get("id"), str) for case in review["cases"])):
        raise CloneVerificationError("Industrial review has unsupported or invalid cases")
    cases = review["cases"]
    if len(cases) != len(INDUSTRIAL_CASE_MESHES) or {case["id"] for case in cases} != set(INDUSTRIAL_CASE_MESHES):
        raise CloneVerificationError("Expected all five distinct industrial sample cases")
    by_id = {case["id"]: case for case in cases}
    for case_id, expected_ids in INDUSTRIAL_CASE_MESHES.items():
        meshes = by_id[case_id].get("meshes")
        if (not isinstance(meshes, list) or len(meshes) != len(expected_ids)
                or any(not isinstance(mesh, dict) or not isinstance(mesh.get("id"), str) for mesh in meshes)
                or {mesh["id"] for mesh in meshes} != set(expected_ids)):
            raise CloneVerificationError("Industrial mesh references are missing, duplicate or cross-case: " + case_id)
        for mesh in meshes:
            relative = "reports/industrial-samples/meshes/" + mesh["id"] + ".json"
            if mesh.get("path") != relative or mesh.get("url") != relative.removeprefix("reports/"):
                raise CloneVerificationError("Industrial mesh URL is not bound to its case: " + mesh["id"])
            if (type(mesh.get("bytes")) is not int or mesh["bytes"] != files[relative]["bytes"]
                    or mesh.get("sha256") != files[relative]["sha256"]):
                raise CloneVerificationError("Industrial mesh metadata differs from snapshot: " + mesh["id"])
    return resources


def verify_http(checkout, environment, files, *, ikea_check=None):
    port = free_port()
    instance = uuid.uuid4().hex
    process = None
    with tempfile.TemporaryFile() as log:
        try:
            process = subprocess.Popen([sys.executable, "-I", "-S", "-B", "tools/serve_cad_atlas.py", "serve",
                                        "--port", str(port), "--instance", instance], cwd=checkout,
                                       env=environment, stdin=subprocess.DEVNULL, stdout=log, stderr=log)
            ready = False
            for _ in range(100):
                if process.poll() is not None:
                    log.seek(0)
                    raise CloneVerificationError("Temporary site exited: " + log.read(4000).decode(errors="replace"))
                connection = http.client.HTTPConnection("127.0.0.1", port, timeout=1)
                try:
                    connection.request("HEAD", "/")
                    response = connection.getresponse()
                    ready = (response.status == 302 and response.getheader("X-CADLearn-Instance") == instance
                             and response.getheader("X-CADLearn-Pid") == str(process.pid))
                except (OSError, http.client.HTTPException):
                    pass
                finally:
                    connection.close()
                if ready:
                    break
                time.sleep(0.1)
            if not ready:
                raise CloneVerificationError("Temporary site did not become ready")

            def checked_request(path, expected_status, record=None, method="GET", host=None, content_type=None):
                return request(port, path, expected_status, record, method, host, instance=instance,
                               pid=process.pid, content_type=content_type)

            result = {"home": checked_request("/", 302, method="HEAD"), "pages": {},
                      "scene_count": 0, "video_count": 0, "original_download_paths": 0,
                      "original_gets_verified": []}
            for path in ("reports/cad-atlas.html", "reports/assembly-motion.html", "reports/step-recovery-10.html"):
                result["pages"][path] = checked_request("/" + path, 200, files[path], content_type="text/html")
            private_review = "reports/hydraulic-cylinder.html"
            if private_review in files:
                result["pages"][private_review] = checked_request("/" + private_review, 200, files[private_review], content_type="text/html")
                for relative in ("reports/hydraulic-cylinder/review.json",
                                 "datasets/local-hydraulic-cylinder/originals/assets/render/assembly.glb"):
                    checked_request("/" + relative, 200, files[relative],
                                    content_type="application/json" if relative.endswith(".json") else None)
            if INDUSTRIAL_PAGE in files:
                for relative in industrial_resources(checkout, files):
                    response = checked_request("/" + relative, 200, files[relative],
                                               content_type="text/html" if relative == INDUSTRIAL_PAGE else "application/json")
                    if relative == INDUSTRIAL_PAGE:
                        result["pages"][relative] = response
                result["industrial_case_count"] = len(INDUSTRIAL_CASE_MESHES)
                result["industrial_mesh_count"] = sum(map(len, INDUSTRIAL_CASE_MESHES.values()))
            if branch_enabled(checkout, files, SEQUENCE_PAGE, (SEQUENCE_DATA, "reports/assembly-sequences")):
                sequence = sequence_resources(checkout, files)
                for relative in sequence["required"]:
                    mime = "text/html" if relative == SEQUENCE_PAGE else "text/csv" if relative == SEQUENCE_CSV else "application/json"
                    response = checked_request("/" + relative, 200, files[relative], content_type=mime)
                    if relative == SEQUENCE_PAGE:
                        result["pages"][relative] = response
                for relative in sequence["scenes"] + sequence["thumbnails"] + sequence["reviews"]:
                    checked_request("/" + relative, 200, files[relative], method="HEAD")
                result["sequence_media_gets_verified"] = []
                result["sequence_original_gets_verified"] = []
                for key, targets in (("sequence_media_gets_verified", sequence["sample_media"]),
                                     ("sequence_original_gets_verified", sequence["sample_originals"])):
                    for relative in targets:
                        checked_request("/" + relative, 200, files[relative],
                                        content_type="image/svg+xml" if relative.endswith(".svg") else
                                        "application/json" if relative.endswith(".json") else None)
                        result[key].append({field: files[relative][field] for field in ("path", "bytes", "sha256")})
                result.update({"sequence_assembly_count": sequence["assembly_count"],
                               "sequence_part_instance_count": sequence["part_instance_count"],
                               "sequence_scene_count": len(sequence["scenes"]),
                               "sequence_thumbnail_count": len(sequence["thumbnails"])})
            if branch_enabled(checkout, files, None, (IKEA_DATA, "reports/assembly-author-manuals")):
                ikea = ikea_resources(checkout, files)
                validate_ikea_check(ikea_check, ikea)
                for relative in ikea["required"]:
                    checked_request("/" + relative, 200, files[relative], content_type="application/json")
                for relative in ikea["previews"]:
                    checked_request("/" + relative, 200, files[relative], content_type="image/png")
                result["ikea_original_gets_verified"] = []
                targets = [relative for relative in ikea["originals"] if relative.endswith(".pdf")]
                targets.append(IKEA_ARCHIVE_ONLY["archive_path"])
                for relative in targets:
                    checked_request("/" + relative, 200, files[relative],
                                    content_type="application/pdf" if relative.endswith(".pdf") else None)
                    result["ikea_original_gets_verified"].append({field: files[relative][field]
                                                                 for field in ("path", "bytes", "sha256")})
                result.update({"ikea_author_product_count": 5, "ikea_author_geometry_version_count": 6,
                               "ikea_author_preview_count": len(ikea["previews"]),
                               "ikea_archive_only_original_paths": ikea["archive_only"]})
            if branch_enabled(checkout, files, "reports/assembly-catalog.html", ("datasets/step-assemblies-gallery", "reports/assembly-catalog")):
                format_index = json.loads(read_snapshot(checkout, files, "reports/assembly-catalog/index.json"))
                for relative in ("reports/assembly-catalog.html", "reports/assembly-catalog/index.json",
                                 "datasets/assembly-format-catalog.csv", "datasets/step-assemblies-gallery/collection.json",
                                 "datasets/step-assemblies-gallery/brep-audit.json", "datasets/step-assemblies-gallery/LICENSE.md"):
                    response = checked_request("/" + relative, 200, files[relative],
                                               content_type="text/html" if relative.endswith(".html") else
                                               "text/csv" if relative.endswith(".csv") else
                                               "application/json" if relative.endswith(".json") else None)
                    if relative.endswith(".html"):
                        result["pages"][relative] = response
                result["step_original_gets_verified"] = []
                rows = [row for row in format_index["cases"] if row["source_kind"] == "fusion360-gallery"]
                targets = []
                for structure in ("component_tree", "multi_body_design"):
                    targets.append(next(row for row in rows if row["structure_kind"] == structure))
                for row in targets:
                    prefix = "datasets/step-assemblies-gallery/originals/" + row["id"] + "/"
                    body = next(path for path in files if path.startswith(prefix) and path.endswith(".step")
                                and not path.endswith("/assembly.step"))
                    resources = [prefix + "assembly.step", prefix + "assembly.json", body]
                    if prefix + "assembly.png" in files:
                        resources.append(prefix + "assembly.png")
                    for relative in resources:
                        checked_request("/" + relative, 200, files[relative])
                        result["step_original_gets_verified"].append({field: files[relative][field] for field in ("path", "bytes", "sha256")})
                result["assembly_format_counts"] = format_index["summary"]["formats"]
            index = json.loads((checkout / "reports/assembly-motion/index.json").read_text(encoding="utf-8"))
            catalog = json.loads((checkout / "datasets/assemblies-public-10/catalog.json").read_text(encoding="utf-8"))
            expected_ids = {row["id"] for row in catalog["cases"]}
            ids = [row["id"] for row in index["cases"]]
            if len(catalog["cases"]) != 10 or len(expected_ids) != 10 or len(ids) != 10 or set(ids) != expected_ids:
                raise CloneVerificationError("Expected all ten assembly cases in the cloned site")
            for case in index["cases"]:
                expected_urls = {"scene_url": "assembly-motion/scenes/" + case["id"] + ".json.gz",
                                 "video_url": "assembly-motion/media/" + case["id"] + "/animation.mp4",
                                 "poster_url": "assembly-motion/media/" + case["id"] + "/poster.jpg",
                                 "video_receipt_url": "assembly-motion/media/" + case["id"] + "/receipt.json"}
                if any(case.get(field) != url for field, url in expected_urls.items()):
                    raise CloneVerificationError("Assembly media URL is not bound to its case: " + case["id"])
                for field, counter in (("scene_url", "scene_count"), ("video_url", "video_count")):
                    relative = "reports/" + case[field]
                    checked_request("/" + relative, 200, files[relative],
                                    content_type="video/mp4" if field == "video_url" else None)
                    result[counter] += 1
                for field in ("poster_url", "video_receipt_url"):
                    relative = "reports/" + case[field]
                    checked_request("/" + relative, 200, files[relative],
                                    content_type="image/jpeg" if field == "poster_url" else "application/json")
            for path, record in files.items():
                is_dataset_original = path.startswith("datasets/") and "/originals/" in path
                is_experiment_step = path.startswith("experiments/") and path.lower().endswith((".step", ".stp"))
                if is_dataset_original or is_experiment_step:
                    # Bound connection churn across tens of thousands of originals.
                    time.sleep(ORIGINAL_HEAD_INTERVAL)
                    checked_request("/" + quote(path, safe="/"), 200, record, method="HEAD")
                    result["original_download_paths"] += 1
            manifest = json.loads((checkout / MANIFEST).read_text(encoding="utf-8"))
            originals = [row["path"] for row in manifest["restored_files"]]
            originals.append(next(path for path in files
                                  if path.startswith("datasets/assemblies-public-10/originals/03_makair_filter/")
                                  and path.lower().endswith((".step", ".stp"))))
            for path in originals:
                checked_request("/" + quote(path, safe="/"), 200, files[path])
                result["original_gets_verified"].append({"path": path, "sha256": files[path]["sha256"],
                                                        "bytes": files[path]["bytes"]})
            for path in ("/.git/config", "/.local/state.json", "/datasets/", "/datasets/cache/missing.step",
                         "/reports/%2e%2e/README.md"):
                checked_request(path, 404, method="HEAD")
            checked_request("/", 404, method="HEAD", host="unapproved.example:" + str(port))
            result["path_and_host_guards"] = "passed"
            return result
        finally:
            if process is not None and process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)


def verify_clone(source=ROOT, research_python=None):
    source = Path(source).resolve(strict=True)
    environment = clean_environment()
    if sys.version_info < (3, 10):
        raise CloneVerificationError("Clone verification requires Python 3.10 or newer")
    interpreter = None
    if research_python is not None:
        # Resolving a venv's launcher symlink loses its pyvenv.cfg identity.
        interpreter = Path(research_python).absolute()
        if not interpreter.is_file() or not os.access(interpreter, os.X_OK):
            raise CloneVerificationError("Research interpreter must be an existing executable file: " + str(interpreter))
    dirty = run_checked(["git", "status", "--porcelain", "--untracked-files=normal"], source, environment)
    if dirty.strip():
        raise CloneVerificationError("Commit the intended snapshot before clone-check; the source has uncommitted files")
    head = run_checked(["git", "rev-parse", "HEAD"], source, environment).strip()
    result = {"passed": False, "source_commit": head, "network_downloads": False,
              "inherited_venv_or_cache": False, "site_python": sys.version.split()[0], "errors": []}
    with tempfile.TemporaryDirectory(prefix="cadlearn-clone-") as directory:
        checkout = Path(directory) / "CADLearn"
        started = time.monotonic()
        run_checked(["git", "clone", "--no-hardlinks", "--dissociate", str(source), str(checkout)], source, environment, timeout=300)
        clone_head = run_checked(["git", "rev-parse", "HEAD"], checkout, environment).strip()
        if (clone_head != head or any((checkout / name).exists() for name in (".venv", ".local"))
                or (checkout / ".git/objects/info/alternates").exists()):
            raise CloneVerificationError("Clone inherited runtime state or does not match the committed snapshot")
        result["clone_commit"] = clone_head
        prefix = [sys.executable, "-I", "-S", "-B"]
        result["preparation"] = checked_json(run_checked(prefix + ["tools/prepare_site.py"], checkout, environment),
                                             "Offline preparation", field="status", expected="ok")
        result["snapshot"] = checked_json(run_checked(prefix + ["tools/check_repository.py", "--require-git"],
                                                        checkout, environment), "Committed snapshot verification")
        doctor = checked_json(run_checked(prefix + ["tools/doctor.py", "--profile", "site"], checkout, environment), "Site prerequisites")
        if doctor.get("profile") != "site" or result["snapshot"].get("git_verified") is not True:
            raise CloneVerificationError("Site prerequisites or Git snapshot were not independently verified")
        manifest = json.loads((checkout / MANIFEST).read_text(encoding="utf-8"))
        snapshot = result["snapshot"]
        expected_counts = {"files_verified": len(manifest["files"]), "direct_file_count": len(manifest["files"]),
                           "tracked_file_count": len(manifest["files"]) + 1,
                           "restored_files_verified": len(manifest["restored_files"]),
                           "restored_file_count": len(manifest["restored_files"])}
        for name, expected_count in expected_counts.items():
            if type(snapshot.get(name)) is not int or snapshot[name] != expected_count:
                raise CloneVerificationError("Clone verification did not cover every recorded file")
        prepared = result["preparation"]
        if (any(type(prepared.get(name)) is not int or prepared[name] < 0 for name in ("restored", "verified"))
                or prepared["restored"] + prepared["verified"] != len(manifest["restored_files"])):
            raise CloneVerificationError("Offline preparation did not cover every restored file")
        files = {row["path"]: row for row in manifest["files"] + manifest["restored_files"]}
        ikea_check = None
        if branch_enabled(checkout, files, SEQUENCE_PAGE, (SEQUENCE_DATA, "reports/assembly-sequences")):
            sequence = sequence_resources(checkout, files)
            checked = checked_json(run_checked(prefix + ["tools/build_assembly_sequences.py", "--check", "--minimum", "500", "--progress"],
                                               checkout, environment, timeout=600), "AssemblyBench sequence collection")
            validate_sequence_check(checked, sequence)
            result["assembly_sequence_collection"] = checked
        if branch_enabled(checkout, files, None, (IKEA_DATA, "reports/assembly-author-manuals")):
            ikea = ikea_resources(checkout, files)
            ikea_check = checked_json(run_checked(prefix + ["tools/check_ikea_evidence.py"], checkout, environment, timeout=300),
                                      "IKEA author-manual evidence")
            validate_ikea_check(ikea_check, ikea)
            result["ikea_author_manuals"] = ikea_check
        if branch_enabled(checkout, files, "reports/assembly-catalog.html", ("datasets/step-assemblies-gallery", "reports/assembly-catalog")):
            result["assembly_format_catalog"] = checked_json(
                run_checked(prefix + ["tools/build_assembly_catalog.py", "--check"], checkout, environment, timeout=180),
                "STEP/OBJ original-format catalog")
        result["http"] = verify_http(checkout, environment, files, ikea_check=ikea_check)
        if "reports/hydraulic-cylinder.html" in files:
            result["private_hydraulic_review"] = checked_json(
                run_checked(prefix + ["tools/build_hydraulic_review.py", "--check"], checkout, environment),
                "Private hydraulic sample review")
        if INDUSTRIAL_PAGE in files:
            result["industrial_sample_review"] = checked_json(
                run_checked(prefix + ["tools/build_industrial_review.py", "--check"], checkout, environment),
                "Industrial sample review")
        if interpreter is not None:
            checked_json(run_checked([str(interpreter), "-I", "-B", "tools/doctor.py", "--profile", "rebuild"],
                                      checkout, environment), "Research prerequisites")
            research_environment = {**environment, "CADLEARN_REAL_ASSET_SMOKE": "1"}
            output = run_checked(["make", "test", "check", "assets-check", "assembly-check", "PYTHON=" + str(interpreter)],
                                 checkout, research_environment, timeout=600)
            result["research_checks"] = {"passed": True, "interpreter": str(interpreter),
                                          "log_tail": output[-2400:], "setup_scope": "Explicit supplied locked environment"}
        result["elapsed_seconds"] = round(time.monotonic() - started, 3)
        result["temporary_checkout_removed"] = True
        result["passed"] = True
    return result


def write_receipt(source, requested, result):
    source = Path(source).resolve(strict=True)
    value = str(requested) if requested is not None else ".local/clone-validation.json"
    if Path(value).is_absolute():
        try:
            value = Path(value).relative_to(source).as_posix()
        except ValueError as error:
            raise CloneVerificationError("Clone receipts must remain in this repository's .local directory") from error
    parts = value.split("/")
    if (len(parts) != 2 or parts[0] != ".local" or not parts[1].startswith("clone-")
            or not parts[1].endswith(".json") or "\\" in value or any(ord(char) < 32 for char in value)):
        raise CloneVerificationError("Use .local/clone-<name>.json for generated validation, never versioned artifacts")
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    root_fd = os.open(source, flags)
    parent = None
    temporary = None
    try:
        try:
            os.mkdir(".local", mode=0o700, dir_fd=root_fd)
        except FileExistsError:
            pass
        parent = os.open(".local", flags, dir_fd=root_fd)
        parent_info = os.fstat(parent)
        original_receipt = None
        try:
            existing = os.open(parts[1], os.O_RDONLY | os.O_NOFOLLOW | getattr(os, "O_NONBLOCK", 0), dir_fd=parent)
        except FileNotFoundError:
            existing = None
        if existing is not None:
            with os.fdopen(existing, "rb") as stream:
                info = os.fstat(stream.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_size > 1024 * 1024:
                    raise CloneVerificationError("Existing receipt is not a bounded generated validation")
                previous = json.loads(stream.read(1024 * 1024 + 1))
                if not isinstance(previous, dict) or previous.get("generator") != GENERATOR:
                    raise CloneVerificationError("Refusing to overwrite an unrelated local file")
                original_receipt = (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
                current = os.fstat(stream.fileno())
                if original_receipt != (current.st_dev, current.st_ino, current.st_size, current.st_mtime_ns, current.st_ctime_ns):
                    raise CloneVerificationError("Existing receipt changed while reading")
        if not isinstance(result, dict):
            raise CloneVerificationError("Clone validation receipt must be an object")
        data = (json.dumps({**result, "generator": GENERATOR}, ensure_ascii=True, indent=2) + "\n").encode("utf-8")
        if len(data) > 1024 * 1024:
            raise CloneVerificationError("Clone validation receipt exceeds its size limit")
        temporary = ".clone-validation-" + uuid.uuid4().hex + ".part"
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                             0o600, dir_fd=parent)
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        current_parent = os.stat(".local", dir_fd=root_fd, follow_symlinks=False)
        if (not stat.S_ISDIR(current_parent.st_mode)
                or (current_parent.st_dev, current_parent.st_ino) != (parent_info.st_dev, parent_info.st_ino)):
            raise CloneVerificationError("Local receipt directory changed before publication")
        try:
            current = os.stat(parts[1], dir_fd=parent, follow_symlinks=False)
        except FileNotFoundError:
            current = None
        current_receipt = ((current.st_dev, current.st_ino, current.st_size, current.st_mtime_ns, current.st_ctime_ns)
                           if current is not None else None)
        if current_receipt != original_receipt or (current is not None and not stat.S_ISREG(current.st_mode)):
            raise CloneVerificationError("Local receipt changed before publication; it was preserved")
        os.replace(temporary, parts[1], src_dir_fd=parent, dst_dir_fd=parent)
        temporary = None
    finally:
        if temporary is not None:
            os.unlink(temporary, dir_fd=parent)
        if parent is not None:
            os.close(parent)
        os.close(root_fd)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=ROOT, help="Local committed repository; no remote downloads")
    parser.add_argument("--research-python", type=Path, help="Optional explicit, already installed Python 3.12 research environment")
    parser.add_argument("--receipt", type=Path, help="Generated .local/clone-<name>.json only; defaults to .local/clone-validation.json")
    args = parser.parse_args(argv)
    try:
        result = verify_clone(args.source, args.research_python)
    except (OSError, ValueError, KeyError, TypeError, StopIteration, subprocess.SubprocessError, http.client.HTTPException) as error:
        result = {"passed": False, "errors": [type(error).__name__ + ": " + str(error)]}
    result["generator"] = GENERATOR
    try:
        write_receipt(args.source, args.receipt, result)
    except (OSError, ValueError, AttributeError) as error:
        result["passed"] = False
        result.setdefault("errors", []).append("Receipt write failed: " + str(error))
    print(json.dumps(result, ensure_ascii=True, indent=2))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
