"""Acquire a fixed, reviewed assembly catalog without executing upstream code."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import sys
import tempfile
from datetime import datetime, timezone


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "legacy" / "cad_corpus"))
from collect_public import PublicDownloader, digest_file, read_records, write_json
from unpack_reviewed import extract_archive


def safe_path(root: Path, name: str) -> Path:
    path = PurePosixPath(name)
    if not name or not path.parts or "\0" in name or path.is_absolute() or ".." in path.parts or "\\" in name or ":" in path.parts[0]:
        raise ValueError(f"Unsafe relative path: {name!r}")
    destination = root.joinpath(*path.parts)
    if not destination.resolve().is_relative_to(root.resolve()):
        raise ValueError(f"Path escapes collection: {name!r}")
    return destination


def verify_publisher_file(path: Path, item: dict) -> None:
    if path.stat().st_size != item["bytes"]:
        raise ValueError(f"Published size mismatch: {item['path']}")
    if item.get("sha256") and digest_file(path) != item["sha256"]:
        raise ValueError(f"Published SHA-256 mismatch: {item['path']}")
    if item.get("git_blob_sha1"):
        digest = hashlib.sha1()
        digest.update(f"blob {path.stat().st_size}\0".encode("ascii"))
        with path.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(block)
        if digest.hexdigest() != item["git_blob_sha1"]:
            raise ValueError(f"Git blob integrity mismatch: {item['path']}")


def link_verified(source: Path, destination: Path, sha256: str) -> None:
    """Install an independent copy atomically, without replacing another file."""
    if digest_file(source) != sha256:
        raise ValueError(f"Cached source hash mismatch: {source}")
    if destination.exists():
        if not destination.is_file() or digest_file(destination) != sha256:
            raise ValueError(f"Refusing to replace changed original: {destination}")
        return
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=destination.parent, prefix=".cadlearn-copy-", delete=False) as output:
            temporary = Path(output.name)
            with source.open("rb") as stream:
                shutil.copyfileobj(stream, output, length=1024 * 1024)
        if digest_file(temporary) != sha256:
            raise ValueError(f"Source changed while copying: {source}")
        try:
            # Link the new copy, not the cache inode. This install cannot overwrite.
            os.link(temporary, destination)
        except FileExistsError:
            if not destination.is_file() or digest_file(destination) != sha256:
                raise ValueError(f"Refusing to replace concurrently created original: {destination}")
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def reviewed_assets(cases: list[dict]) -> list[dict]:
    assets = []
    for case in cases:
        if case.get("public_download_reviewed") is not True:
            raise ValueError(f"Unreviewed case: {case['id']}")
        for item in case["files"]:
            suffix = Path(item["path"]).suffix.lower()
            if suffix not in {".step", ".stp", ".zip"}:
                raise ValueError(f"Unsupported catalog asset: {item['path']}")
            assets.append({
                **item,
                "case_id": case["id"],
                "source_path": item["path"],
                "title": f"{case['id']} :: {item['path']}",
                "source_url": case["source_url"],
                "source_commit": case.get("commit"),
                "license": case["license"],
                "public_download_reviewed": True,
                "training_permission": "unverified",
                "expected_suffix": suffix,
                "asset_role": item["role"],
            })
    return assets


def materialize(catalog_path: Path, cases: list[dict]) -> dict:
    base = catalog_path.parent
    cache = base / "cache"
    downloaded = {
        item["download_url"]: item
        for item in read_records(cache / "manifest.jsonl")
        if item.get("status") == "downloaded"
    }
    output_path = base / "collection.json"
    previous = json.loads(output_path.read_text()) if output_path.exists() else {"files": []}
    selected_ids = {case["id"] for case in cases}
    files = [item for item in previous["files"] if item["case_id"] not in selected_ids]
    failures = []
    for case in cases:
        original_root = safe_path(base / "originals", case["id"])
        for item in case["files"]:
            try:
                record = downloaded.get(item["download_url"])
                if not record:
                    raise ValueError("Asset was not successfully downloaded")
                cached = safe_path(cache, record["relative_path"])
                verify_publisher_file(cached, item)
                local = safe_path(original_root, item["path"])
                link_verified(cached, local, record["sha256"])
                common = {
                    "case_id": case["id"],
                    "source_path": item["path"],
                    "local_path": str(local.relative_to(base)),
                    "role": item["role"],
                    "sha256": record["sha256"],
                    "bytes": record["bytes"],
                    "download_url": item["download_url"],
                    "status": "materialized",
                    "origin": "publisher_original_file",
                }
                files.append(common)
                if Path(item["path"]).suffix.lower() != ".zip":
                    continue
                extracted = extract_archive(record, cache, max_total_bytes=1024**3)
                for member in extracted:
                    name = member["archive_member"]
                    destination = safe_path(original_root, name)
                    link_verified(safe_path(cache, member["relative_path"]), destination, member["sha256"])
                    files.append({
                        **common,
                        "source_path": item["path"] + "#" + name,
                        "local_path": str(destination.relative_to(base)),
                        "role": "assembly" if name == case["assembly_path"] else "reference",
                        "sha256": member["sha256"],
                        "bytes": member["bytes"],
                        "origin": "publisher_file_in_archive",
                        "parent_archive_sha256": record["sha256"],
                        "archive_member": name,
                    })
            except Exception as error:
                failures.append({"case_id": case["id"], "path": item["path"], "error": str(error)})
        assembly = safe_path(original_root, case["assembly_path"])
        if not assembly.is_file():
            failures.append({"case_id": case["id"], "path": case["assembly_path"], "error": "Primary assembly missing"})
    output = {
        "schema_version": 1,
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "catalog": catalog_path.name,
        "origin_policy": "Publisher original files only; no extracted or reconstructed part geometry",
        "files": sorted(files, key=lambda item: (item["case_id"], item["local_path"])),
        "failures": failures,
    }
    write_json(output_path, output)
    return output


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalog", type=Path, default=ROOT / "datasets/assemblies-public-10/catalog.json")
    parser.add_argument("--only", action="append", default=[])
    parser.add_argument("--download", action="store_true", help="Requires explicitly approved network access")
    parser.add_argument("--materialize", action="store_true")
    parser.add_argument("--delay", type=float, default=0.75)
    parser.add_argument("--max-file-bytes", type=int, default=64 * 1024**2)
    parser.add_argument("--max-total-bytes", type=int, default=512 * 1024**2)
    args = parser.parse_args()
    if args.delay < 0 or args.max_file_bytes <= 0 or args.max_total_bytes <= 0:
        parser.error("Download delay and budgets must be nonnegative/positive")
    catalog = json.loads(args.catalog.read_text(encoding="utf-8"))
    ids = [case["id"] for case in catalog["cases"]]
    if len(ids) != len(set(ids)):
        parser.error("Duplicate case IDs")
    if set(args.only) - set(ids):
        parser.error("Unknown --only case ID")
    cases = [case for case in catalog["cases"] if not args.only or case["id"] in args.only]
    assets = reviewed_assets(cases)
    if args.download:
        downloader = PublicDownloader(args.catalog.parent / "cache", args.delay, args.max_file_bytes, args.max_total_bytes)
        for asset in assets:
            downloader.download(asset)
        print(json.dumps(downloader.summarize(), indent=2), flush=True)
    if args.materialize:
        result = materialize(args.catalog, cases)
        print(json.dumps({"materialized_files": len(result["files"]), "failures": result["failures"]}, indent=2), flush=True)
        if result["failures"]:
            raise SystemExit(1)
    if not args.download and not args.materialize:
        print(json.dumps({"reviewed_assets": len(assets), "bytes": sum(item["bytes"] for item in assets)}, indent=2))


if __name__ == "__main__":
    main()
