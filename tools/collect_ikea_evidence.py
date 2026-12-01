"""Collect a bounded, pinned IKEA geometry/manual subset using the standard library.

The default invocation is an offline dry run. Upstream files are data only;
archives are not executed and only reviewed OBJ members are extracted.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path, PurePosixPath
import re
import stat
import sys
import tempfile
import time
import unicodedata
from urllib.parse import quote
from urllib.request import HTTPRedirectHandler, Request, build_opener
import zipfile


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CATALOG = ROOT / "datasets/assembly-sequences-author-manuals/catalog.json"
REPOSITORY = "IKEA/IKEA3DAssemblyDataset"
COMMIT = "2c3f453a7ed7e3a056939ecca6a888ccfaf5695c"
MAX_DOWNLOAD_BYTES = 64 * 1024**2
MAX_EXTRACTED_BYTES = 512 * 1024**2
MAX_ARCHIVE_MEMBERS = 4096
MAX_OBJ_LINE_BYTES = 128 * 1024
CHUNK_BYTES = 1024 * 1024


class RejectRedirects(HTTPRedirectHandler):
    def redirect_request(self, request, response, code, message, headers, new_url):
        raise ValueError("Unexpected download redirect")


def open_url(request: Request, *, timeout: float):
    return build_opener(RejectRedirects()).open(request, timeout=timeout)


def safe_relative(name: str, *, directory: bool = False) -> PurePosixPath:
    if not isinstance(name, str) or not name or "\\" in name or ":" in name:
        raise ValueError(f"Unsafe path: {name!r}")
    if any(ord(character) < 32 or ord(character) == 127 for character in name):
        raise ValueError(f"Control character in path: {name!r}")
    trimmed = name[:-1] if directory and name.endswith("/") else name
    if not trimmed or any(part in {"", ".", ".."} for part in trimmed.split("/")):
        raise ValueError(f"Unsafe path component: {name!r}")
    path = PurePosixPath(trimmed)
    if path.is_absolute():
        raise ValueError(f"Absolute path: {name!r}")
    return path


def safe_destination(root: Path, name: str) -> Path:
    relative = safe_relative(name)
    destination = root.joinpath(*relative.parts)
    if root.is_symlink() or not destination.resolve().is_relative_to(root.resolve()):
        raise ValueError(f"Path escapes collection: {name!r}")
    current = root
    for part in relative.parts:
        current = current / part
        if current.is_symlink():
            raise ValueError(f"Refusing symlink destination: {current}")
    return destination


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(CHUNK_BYTES), b""):
            digest.update(block)
    return digest.hexdigest()


def verify_source(path: Path, item: dict) -> str:
    if path.is_symlink() or not path.is_file() or path.stat().st_size != item["bytes"]:
        raise ValueError(f"Published byte size mismatch: {item['source_path']}")
    git_digest = hashlib.sha1(f"blob {item['bytes']}\0".encode("ascii"))
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(CHUNK_BYTES), b""):
            git_digest.update(block)
            digest.update(block)
    if git_digest.hexdigest() != item["git_blob_sha1"]:
        raise ValueError(f"Git blob mismatch: {item['source_path']}")
    with path.open("rb") as stream:
        magic = stream.read(5)
    expected = b"%PDF-" if item["role"] == "author_manual_pdf" else b"PK\x03\x04"
    if not magic.startswith(expected):
        raise ValueError(f"Unexpected file format: {item['source_path']}")
    return digest.hexdigest()


def validate_catalog(catalog: dict) -> None:
    if catalog.get("schema_version") != 1 or catalog.get("source", {}).get("repository") != REPOSITORY:
        raise ValueError("Unsupported catalog/repository")
    if catalog["source"].get("commit") != COMMIT or catalog.get("public_download_reviewed") is not True:
        raise ValueError("Catalog must use the reviewed fixed commit")
    products = catalog.get("products")
    if not isinstance(products, list) or not 1 <= len(products) <= 5:
        raise ValueError("Catalog must contain one to five distinct products")
    ids: set[str] = set()
    paths: set[str] = set()
    total_variants = 0
    for product in products:
        product_id = product.get("id", "")
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", product_id) or product_id in ids:
            raise ValueError("Invalid or duplicate product ID")
        ids.add(product_id)
        process = product.get("process", {})
        if process.get("kind") != "author_manual" or process.get("machine_trajectory_available") is not False or process.get("factory_execution_validated") is not False:
            raise ValueError("Only source-provided author manuals are accepted")
        variants = product.get("variants")
        if not isinstance(variants, list) or not 1 <= len(variants) <= 2:
            raise ValueError("Invalid version count")
        total_variants += len(variants)
        variant_ids: set[str] = set()
        for variant in variants:
            variant_id = variant.get("id", "")
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", variant_id) or variant_id in variant_ids:
                raise ValueError("Invalid or duplicate version ID")
            variant_ids.add(variant_id)
            files = variant.get("files", [])
            if len(files) != 2 or {item.get("role") for item in files} != {"obj_archive", "author_manual_pdf"}:
                raise ValueError("Every version needs one OBJ ZIP and one author PDF")
            for item in files:
                path = str(safe_relative(item.get("source_path", "")))
                if not path.startswith("Dataset/") or path in paths:
                    raise ValueError("Invalid or duplicated source file")
                paths.add(path)
                expected_suffix = ".pdf" if item["role"] == "author_manual_pdf" else ".zip"
                if not path.lower().endswith(expected_suffix):
                    raise ValueError("Role does not match file suffix")
                expected_url = f"https://raw.githubusercontent.com/{REPOSITORY}/{COMMIT}/{quote(path, safe='/')}"
                if item.get("download_url") != expected_url:
                    raise ValueError("Download URL is not the fixed reviewed GitHub resource")
                size = item.get("bytes")
                if type(size) is not int or not 0 < size <= MAX_DOWNLOAD_BYTES:
                    raise ValueError("Invalid published byte size")
                if not re.fullmatch(r"[0-9a-f]{40}", item.get("git_blob_sha1", "")):
                    raise ValueError("Invalid published Git blob hash")
    if total_variants > 6:
        raise ValueError("At most six reviewed versions are supported")


def selected_products(catalog: dict, only: list[str]) -> list[dict]:
    validate_catalog(catalog)
    known = {product["id"] for product in catalog["products"]}
    if set(only) - known:
        raise ValueError(f"Unknown product ID: {sorted(set(only) - known)}")
    return [product for product in catalog["products"] if not only or product["id"] in only]


def download_plan(products: list[dict], *, max_download_bytes: int) -> dict:
    if not 0 < max_download_bytes <= MAX_DOWNLOAD_BYTES:
        raise ValueError("Download budget must be positive and cannot exceed 64 MiB")
    files = [item for product in products for variant in product["variants"] for item in variant["files"]]
    total = sum(item["bytes"] for item in files)
    if total > max_download_bytes:
        raise ValueError(f"Published files need {total} bytes, above download budget {max_download_bytes}")
    return {
        "status": "dry_run",
        "network_enabled": False,
        "distinct_products": len(products),
        "geometry_versions": sum(len(product["variants"]) for product in products),
        "source_files": len(files),
        "expected_download_bytes": total,
        "max_download_bytes": max_download_bytes,
        "process_kind": "author_manual",
        "machine_trajectories": False,
        "files": [{"download_url": item["download_url"], "bytes": item["bytes"], "git_blob_sha1": item["git_blob_sha1"]} for item in files],
    }


def fetch_file(item: dict, destination: Path, *, timeout: float = 60.0) -> str:
    if not 0 < timeout <= 120:
        raise ValueError("Invalid request timeout")
    request = Request(item["download_url"], headers={"User-Agent": "CADLearn/0.2 (bounded public research subset)", "Accept-Encoding": "identity"})
    with open_url(request, timeout=timeout) as response:
        if response.geturl() != item["download_url"]:
            raise ValueError("Unexpected download redirect")
        if response.headers.get("Content-Encoding", "identity").lower() not in {"", "identity"}:
            raise ValueError("Unexpected content encoding")
        content_length = response.headers.get("Content-Length")
        if content_length is not None and int(content_length) != item["bytes"]:
            raise ValueError("HTTP size differs from pinned Git blob metadata")
        remaining = item["bytes"]
        with destination.open("xb") as output:
            while remaining:
                block = response.read(min(CHUNK_BYTES, remaining))
                if not block:
                    raise ValueError("Truncated HTTP response")
                output.write(block)
                remaining -= len(block)
            if response.read(1):
                raise ValueError("HTTP response exceeds published byte size")
    return verify_source(destination, item)


def inspect_obj(path: Path) -> dict:
    vertices = faces = objects = groups = 0
    maximum_positive_index = 0
    object_names: list[str] = []
    with path.open("rb") as stream:
        while line := stream.readline(MAX_OBJ_LINE_BYTES + 1):
            if len(line) > MAX_OBJ_LINE_BYTES:
                raise ValueError("OBJ line exceeds bounded parsing size")
            fields = line.split(b"#", 1)[0].split()
            if not fields or fields[0].startswith(b"#"):
                continue
            if fields[0] == b"v":
                if len(fields) < 4 or not all(math.isfinite(float(value)) for value in fields[1:4]):
                    raise ValueError("OBJ has invalid vertex coordinates")
                vertices += 1
            elif fields[0] == b"f":
                if len(fields) < 4:
                    raise ValueError("OBJ face needs at least three vertices")
                for value in fields[1:]:
                    index = int(value.split(b"/", 1)[0])
                    if index == 0 or (index < 0 and -index > vertices):
                        raise ValueError("OBJ face has invalid vertex reference")
                    maximum_positive_index = max(maximum_positive_index, index)
                faces += 1
            elif fields[0] == b"o":
                objects += 1
                if len(object_names) < 256:
                    object_names.append(b" ".join(fields[1:]).decode("utf-8", errors="replace"))
            elif fields[0] == b"g":
                groups += 1
    if not vertices or not faces or maximum_positive_index > vertices:
        raise ValueError("OBJ is empty or references absent vertices")
    return {"vertices": vertices, "faces": faces, "object_definitions": objects, "group_definitions": groups, "object_names_sample": object_names}


def extract_objs(archive: Path, output_root: Path, *, max_bytes: int) -> list[dict]:
    if max_bytes < 0 or max_bytes > MAX_EXTRACTED_BYTES:
        raise ValueError("Invalid OBJ extraction budget")
    with zipfile.ZipFile(archive) as source:
        members = source.infolist()
        if len(members) > MAX_ARCHIVE_MEMBERS:
            raise ValueError("ZIP member count exceeds budget")
        normalized_names: set[str] = set()
        selected = []
        for member in members:
            relative = safe_relative(member.filename, directory=member.is_dir())
            normalized = unicodedata.normalize("NFC", str(relative)).casefold()
            if normalized in normalized_names:
                raise ValueError("ZIP has duplicate or case-colliding member names")
            normalized_names.add(normalized)
            mode = member.external_attr >> 16
            file_type = stat.S_IFMT(mode)
            if file_type not in {0, stat.S_IFREG, stat.S_IFDIR} or stat.S_ISLNK(mode):
                raise ValueError("ZIP contains a symlink or non-regular member")
            if file_type == stat.S_IFDIR and not member.is_dir():
                raise ValueError("ZIP directory mode does not match member path")
            if member.flag_bits & 1:
                raise ValueError("Encrypted ZIP members are unsupported")
            if not member.is_dir() and relative.suffix.lower() == ".obj":
                if member.compress_type not in {zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED}:
                    raise ValueError("Unsupported OBJ ZIP compression")
                selected.append((member, relative))
        if not selected:
            raise ValueError("ZIP contains no OBJ geometry")
        if sum(member.file_size for member, _ in selected) > max_bytes:
            raise ValueError("Uncompressed OBJ size exceeds extraction budget")
        records = []
        for member, relative in selected:
            destination = safe_destination(output_root, str(relative))
            destination.parent.mkdir(parents=True, exist_ok=True)
            digest = hashlib.sha256()
            written = 0
            with source.open(member) as stream, destination.open("xb") as output:
                while block := stream.read(CHUNK_BYTES):
                    written += len(block)
                    if written > member.file_size or written > max_bytes:
                        raise ValueError("OBJ stream exceeds declared size or extraction budget")
                    output.write(block)
                    digest.update(block)
            if written != member.file_size:
                raise ValueError("OBJ extraction size mismatch")
            records.append({
                "archive_member": member.filename,
                "relative_path": str(relative),
                "bytes": written,
                "sha256": digest.hexdigest(),
                "crc32": f"{member.CRC:08x}",
                "crc_verified": True,
                "geometry": inspect_obj(destination),
            })
        return records


def install_immutable(source: Path, destination: Path, expected_sha256: str) -> None:
    if destination.exists():
        if destination.is_symlink() or not destination.is_file() or sha256_file(destination) != expected_sha256:
            raise ValueError(f"Refusing to replace changed original: {destination}")
        return
    destination.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.link(source, destination)
    except FileExistsError:
        if destination.is_symlink() or not destination.is_file() or sha256_file(destination) != expected_sha256:
            raise ValueError(f"Refusing to replace concurrently changed original: {destination}")


def collect(catalog_path: Path, products: list[dict], *, max_download_bytes: int, max_extracted_bytes: int, delay: float = 0.5) -> dict:
    download_plan(products, max_download_bytes=max_download_bytes)
    if not 0 < max_extracted_bytes <= MAX_EXTRACTED_BYTES or not 0 <= delay <= 60:
        raise ValueError("Invalid extraction budget or request delay")
    base = catalog_path.parent
    output = safe_destination(base, "collection.json")
    previous = json.loads(output.read_text(encoding="utf-8")) if output.exists() else {"products": []}
    if previous.get("source_commit", COMMIT) != COMMIT or not isinstance(previous.get("products"), list):
        raise ValueError("Existing collection receipt is incompatible")
    selected_ids = {product["id"] for product in products}
    receipts = [product for product in previous["products"] if product.get("id") not in selected_ids]
    staged: list[tuple[Path, Path, str]] = []
    extracted_bytes = 0
    downloaded_bytes = 0
    with tempfile.TemporaryDirectory(prefix=".ikea-staging-", dir=base) as temporary:
        staging = Path(temporary)
        for product in products:
            versions = []
            for variant in product["variants"]:
                file_records = []
                obj_records = []
                prefix = f"originals/{product['id']}/{variant['id']}"
                for item in variant["files"]:
                    local_name = f"{prefix}/{PurePosixPath(item['source_path']).name}"
                    destination = safe_destination(base, local_name)
                    cached = destination.exists()
                    if cached:
                        sha256 = verify_source(destination, item)
                        source_path = destination
                    else:
                        source_path = staging / f"source-{len(staged)}{destination.suffix}"
                        sha256 = fetch_file(item, source_path)
                        downloaded_bytes += item["bytes"]
                        if downloaded_bytes > max_download_bytes:
                            raise ValueError("Actual download budget exceeded")
                        staged.append((source_path, destination, sha256))
                        if delay:
                            time.sleep(delay)
                    file_records.append({**item, "local_path": local_name, "sha256": sha256, "status": "verified", "origin": "publisher_original_file"})
                    if item["role"] == "obj_archive":
                        extracted_root = staging / f"extracted-{product['id']}-{variant['id']}"
                        entries = extract_objs(source_path, extracted_root, max_bytes=max_extracted_bytes - extracted_bytes)
                        for entry in entries:
                            extracted_bytes += entry["bytes"]
                            local_obj = f"{prefix}/obj/{entry['relative_path']}"
                            staged.append((safe_destination(extracted_root, entry["relative_path"]), safe_destination(base, local_obj), entry["sha256"]))
                            obj_records.append({
                                **entry,
                                "local_path": local_obj,
                                "source_url": item["download_url"],
                                "source_commit": COMMIT,
                                "parent_archive_sha256": sha256,
                                "origin": "publisher_obj_in_verified_archive",
                            })
                versions.append({
                    "id": variant["id"],
                    "article_number": variant["article_number"],
                    "manual_document": variant["manual_document"],
                    "status": "verified_geometry_and_author_manual",
                    "files": file_records,
                    "obj_members": obj_records,
                    "counts": {
                        "part_instances": None,
                        "unique_part_definitions": None,
                        "publisher_obj_files": len(obj_records),
                        "obj_object_definitions": sum(entry["geometry"]["object_definitions"] for entry in obj_records),
                        "obj_group_definitions": sum(entry["geometry"]["group_definitions"] for entry in obj_records),
                        "part_count_status": "unverified_against_manufacturer_manual",
                        "count_note": "OBJ object/group definitions are geometry labels, not verified part instances.",
                    },
                })
            receipts.append({"id": product["id"], "title": product["title"], "source_url": product["source_url"], "process": product["process"], "variants": versions})
        # Preflight every target before installing any originals. Changed files
        # are never overwritten, including when re-running a verified subset.
        for source, destination, digest in staged:
            if destination.exists() and (not destination.is_file() or destination.is_symlink() or sha256_file(destination) != digest):
                raise ValueError(f"Refusing to replace changed original: {destination}")
            if sha256_file(source) != digest:
                raise ValueError("Staged file integrity mismatch")
        for source, destination, digest in staged:
            install_immutable(source, destination, digest)
        receipt = {
            "schema_version": 1,
            "collection_id": "assembly-sequences-author-manuals",
            "updated_at": datetime.now(timezone.utc).isoformat(),
            "source_commit": COMMIT,
            "catalog_sha256": sha256_file(catalog_path),
            "process_kind": "author_manual",
            "machine_trajectories": False,
            "distinct_products": len(receipts),
            "geometry_versions": sum(len(product["variants"]) for product in receipts),
            "new_download_bytes": downloaded_bytes,
            "validated_obj_bytes_this_run": extracted_bytes,
            "products": sorted(receipts, key=lambda product: product["id"]),
        }
        temporary_receipt = staging / "collection.json"
        temporary_receipt.write_text(json.dumps(receipt, ensure_ascii=True, indent=2) + "\n", encoding="utf-8")
        os.replace(temporary_receipt, output)
    return receipt


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalog", type=Path, default=DEFAULT_CATALOG)
    parser.add_argument("--only", action="append", default=[], help="Reviewed product ID; repeat to select a subset")
    parser.add_argument("--download", action="store_true", help="Explicitly enable bounded public network downloads")
    parser.add_argument("--max-download-bytes", type=int, default=MAX_DOWNLOAD_BYTES)
    parser.add_argument("--max-extracted-bytes", type=int, default=MAX_EXTRACTED_BYTES)
    parser.add_argument("--delay", type=float, default=0.5)
    args = parser.parse_args(argv)
    try:
        catalog = json.loads(args.catalog.read_text(encoding="utf-8"))
        if not 0 < args.max_extracted_bytes <= MAX_EXTRACTED_BYTES or not 0 <= args.delay <= 60:
            raise ValueError("Invalid extraction budget or request delay")
        products = selected_products(catalog, args.only)
        plan = download_plan(products, max_download_bytes=args.max_download_bytes)
        if args.download:
            result = collect(args.catalog, products, max_download_bytes=args.max_download_bytes, max_extracted_bytes=args.max_extracted_bytes, delay=args.delay)
            print(json.dumps({"status": "downloaded_and_verified", "distinct_products": result["distinct_products"], "geometry_versions": result["geometry_versions"], "new_download_bytes": result["new_download_bytes"], "receipt": str(args.catalog.parent / "collection.json")}, indent=2))
        else:
            print(json.dumps(plan, indent=2))
        return 0
    except (OSError, ValueError, KeyError, TypeError, zipfile.BadZipFile) as error:
        print(json.dumps({"status": "failed", "error": str(error)}), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
