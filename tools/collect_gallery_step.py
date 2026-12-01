#!/usr/bin/env python3
"""Bounded, explicit acquisition of one publisher STEP assembly archive.

Only a research subset will be installed. The large archive and range cache
remain local; no upstream executable is run and nothing is uploaded.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import tempfile
import time
import sys
from urllib.error import HTTPError
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]
URL = "https://fusion-360-gallery-dataset.s3-us-west-2.amazonaws.com/assembly/a1.0.0/a1.0.0_04.7z"
ARCHIVE_BYTES = 1_202_111_575
ETAG = '"760ff8d4f96523658d195a37a9743593-144"'
ARCHIVE_NAME = "a1.0.0_04.7z"
BLOCK_BYTES = 32 * 1024**2
MAX_NETWORK_BYTES = ARCHIVE_BYTES * 2
CACHE = ROOT / ".local/gallery-step"
SOURCE_URL = "https://github.com/AutodeskAILab/Fusion360GalleryDataset"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(path):
    result = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024**2), b""):
            result.update(block)
    return result.hexdigest()


def json_write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    require(not path.is_symlink(), "Refusing a symlink destination")
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".gallery-", suffix=".part", delete=False) as stream:
        temporary = Path(stream.name)
        stream.write((json.dumps(value, ensure_ascii=True, allow_nan=False, indent=2) + "\n").encode("utf-8"))
    try:
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def read_record(path):
    require(path.is_file() and not path.is_symlink() and path.stat().st_size < 128 * 1024,
            "Invalid cache metadata")
    return json.loads(path.read_text(encoding="utf-8"))


def range_record(offset, length, sha256):
    return {"url": URL, "etag": ETAG, "offset": offset, "bytes": length, "sha256": sha256}


def cached_range(cache, offset, length):
    path = cache / "ranges" / f"{offset:012d}-{length:010d}.bin"
    metadata = path.with_suffix(".json")
    if not path.exists() and not metadata.exists():
        return path, False
    require(path.is_file() and not path.is_symlink() and metadata.exists(), "Incomplete/untrusted range cache")
    actual = range_record(offset, length, digest(path))
    require(path.stat().st_size == length and read_record(metadata) == actual, "Range cache hash/identity differs")
    return path, True


def check_response(response, offset, length):
    require(response.status == 206 and response.geturl() == URL, "Range request redirected or did not return 206")
    require(response.headers.get("Content-Range") == f"bytes {offset}-{offset + length - 1}/{ARCHIVE_BYTES}",
            "Archive Content-Range differs")
    require(response.headers.get("Content-Length") == str(length) and response.headers.get("ETag") == ETAG,
            "Archive size or fixed ETag differs")
    require(response.headers.get("Content-Encoding", "identity") == "identity", "Unexpected response encoding")


def download_archive(cache=CACHE):
    cache.mkdir(parents=True, exist_ok=True)
    require(not cache.is_symlink(), "Cache directory cannot be a symlink")
    archive, receipt = cache / ARCHIVE_NAME, cache / "archive.json"
    if archive.exists():
        require(archive.is_file() and not archive.is_symlink() and receipt.exists(), "Unreceipted archive exists")
        record = read_record(receipt)
        require(record.get("url") == URL and record.get("etag") == ETAG and
                record.get("bytes") == ARCHIVE_BYTES == archive.stat().st_size and
                record.get("sha256") == digest(archive), "Existing archive differs from its receipt")
        print(json.dumps({"stage": "archive_cache_verified", "bytes": ARCHIVE_BYTES}), flush=True)
        return record
    requested = received = hits = 0
    chunks = []
    started = time.monotonic()
    for offset in range(0, ARCHIVE_BYTES, BLOCK_BYTES):
        length = min(BLOCK_BYTES, ARCHIVE_BYTES - offset)
        target, cached = cached_range(cache, offset, length)
        if cached:
            hits += 1
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            for attempt in range(3):
                requested += length
                require(requested <= MAX_NETWORK_BYTES, "Acquisition network budget exhausted")
                temporary = None
                try:
                    request = Request(URL, headers={"Range": f"bytes={offset}-{offset + length - 1}",
                                                    "If-Match": ETAG, "Accept-Encoding": "identity",
                                                    "User-Agent": "CADLearn/1.0 local non-commercial research"})
                    result = hashlib.sha256()
                    total = 0
                    with urlopen(request, timeout=60) as response:
                        check_response(response, offset, length)
                        with tempfile.NamedTemporaryFile(dir=target.parent, prefix=".range-", suffix=".part", delete=False) as stream:
                            temporary = Path(stream.name)
                            while True:
                                block = response.read(min(1024**2, length - total + 1))
                                if not block:
                                    break
                                total += len(block)
                                received += len(block)
                                require(total <= length, "Range response exceeded the requested bytes")
                                stream.write(block)
                                result.update(block)
                    require(total == length, "Truncated archive range")
                    require(not target.exists(), "Range cache appeared during acquisition")
                    os.link(temporary, target)
                    json_write(target.with_suffix(".json"), range_record(offset, length, result.hexdigest()))
                    break
                except Exception as error:
                    if isinstance(error, HTTPError) and error.code in {401, 403, 404, 412}:
                        raise
                    if attempt == 2:
                        raise
                    print(json.dumps({"stage": "range_retry", "offset": offset, "error": str(error)[:300]}), flush=True)
                    time.sleep(2 ** (attempt + 1))
                finally:
                    if temporary is not None:
                        temporary.unlink(missing_ok=True)
            time.sleep(0.25)
        chunks.append(target)
        print(json.dumps({"stage": "range_verified", "complete_bytes": offset + length,
                          "archive_bytes": ARCHIVE_BYTES, "cache_hits": hits,
                          "elapsed_seconds": round(time.monotonic() - started, 2)}), flush=True)
    temporary = None
    try:
        result = hashlib.sha256()
        total = 0
        with tempfile.NamedTemporaryFile(dir=cache, prefix=".archive-", suffix=".part", delete=False) as stream:
            temporary = Path(stream.name)
            for chunk in chunks:
                with chunk.open("rb") as source:
                    for block in iter(lambda: source.read(1024**2), b""):
                        stream.write(block)
                        result.update(block)
                        total += len(block)
        require(total == ARCHIVE_BYTES, "Assembled archive size differs")
        with temporary.open("rb") as stream:
            require(stream.read(6) == b"7z\xbc\xaf\x27\x1c", "Not a 7z archive")
        record = {"schema_version": 1, "url": URL, "source_url": SOURCE_URL, "etag": ETAG,
                  "bytes": total, "sha256": result.hexdigest(), "downloaded_at": datetime.now(timezone.utc).isoformat(),
                  "network_requested_bytes": requested, "network_received_bytes": received,
                  "range_cache_hits": hits, "whole_archive_sha256_locally_computed": True,
                  "publisher_sha256_verified": False,
                  "publisher_md5_verified": False, "etag_is_multipart_not_whole_file_md5": True}
        os.link(temporary, archive)
        json_write(receipt, record)
        print(json.dumps({"stage": "archive_complete", **record}), flush=True)
        return record
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--download", action="store_true", help="Explicitly acquire the reviewed publisher archive")
    parser.add_argument("--inspect", action="store_true", help="Inspect the local archive without installing original members")
    parser.add_argument("--extract", action="store_true", help="Install only the reviewed STEP/JSON/PNG subset from the local archive")
    parser.add_argument("--limit", type=int, default=600, help="Complete source assemblies to select, at most 750")
    args = parser.parse_args(argv)
    if not args.download and not args.inspect and not args.extract:
        print(json.dumps({"download": False, "url": URL, "bytes": ARCHIVE_BYTES,
                          "max_network_bytes": MAX_NETWORK_BYTES, "cached_archive": str(CACHE / ARCHIVE_NAME)}))
        return 0
    if args.download:
        archive_record = download_archive()
    else:
        archive_record = read_record(CACHE / "archive.json")
        require(archive_record.get("url") == URL and archive_record.get("etag") == ETAG and
                archive_record.get("bytes") == ARCHIVE_BYTES == (CACHE / ARCHIVE_NAME).stat().st_size and
                archive_record.get("sha256") == digest(CACHE / ARCHIVE_NAME), "Local archive verification failed")
    if args.inspect or args.extract:
        sys.path.insert(0, str(ROOT / "src"))
        from cadlearn.gallery_step import DATA, archive_index, candidate_groups, install_subset, write_json
        index = archive_index(CACHE / ARCHIVE_NAME, archive_record, CACHE / "archive-index.json")
        eligible, selected = candidate_groups(index["entries"], args.limit)
        print(json.dumps({"stage": "archive_inventory", "entry_count": len(index["entries"]),
                          "expanded_bytes": index["expanded_bytes"], "eligible_assemblies": len(eligible),
                          "selected_assemblies": len(selected), "first_members": index["entries"][:8]}), flush=True)
        if args.extract:
            require(selected, "No complete publisher STEP groups found; inspect archive layout before collecting")
            records = install_subset(CACHE / ARCHIVE_NAME, archive_record, selected)
            cases = []
            for group in sorted(selected, key=lambda item: item["id"]):
                files = sorted(records[group["id"]], key=lambda item: item["path"])
                cases.append({"id": group["id"], "source_id": group["source_id"],
                              "source_project_id": group["source_project_id"],
                              "title": "Fusion 360 Gallery / " + group["source_id"], "format": "STEP",
                              "source_dataset": "Fusion 360 Gallery Assembly a1.0.0",
                              "source_url": URL, "source_documentation_url": SOURCE_URL,
                              "source_archive_prefix": group["prefix"], "source_complete": True,
                              "independent_body_step_count": group["independent_body_step_count"],
                              "part_instance_count": None, "physical_bom_count": None,
                              "sequence_kind": "not_provided", "local_physics_verified": False,
                              "source_unit_claim": "cm", "cad_read_status": "pending",
                              "files": files})
            receipt = {"schema_version": 1, "source_dataset": "Fusion 360 Gallery Assembly a1.0.0",
                       "source_url": SOURCE_URL, "archive": archive_record,
                       "selected_count": len(selected), "downloaded_complete_count": len(cases),
                       "format": "STEP", "license": "Fusion360GalleryDataset non-commercial research terms",
                       "source_scripts_executed": False, "source_geometry_converted_from_obj": False,
                       "assembly_procedures_provided": False, "local_physics_verified": False,
                       "selection_policy": "fixed archive; complete STEP/JSON groups; one configuration per source project; SHA256 order; 64MiB per-case budget",
                       "cases": cases}
            write_json(ROOT / DATA / "collection.json", receipt)
            print(json.dumps({"stage": "subset_installed", "assembly_count": len(cases),
                              "independent_body_step_files": sum(case["independent_body_step_count"] for case in cases),
                              "source_file_count": sum(len(case["files"]) for case in cases)}), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
