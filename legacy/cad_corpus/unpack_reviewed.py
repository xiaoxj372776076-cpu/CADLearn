"""Extract only CAD and drawing data from reviewed ZIPs, retaining provenance."""

from __future__ import annotations

import argparse
import hashlib
import json
import stat
import zipfile
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

from collect_public import ALLOWED_SUFFIXES, digest_file, read_records


DATA_SUFFIXES = ALLOWED_SUFFIXES - {".zip"}


def checked_member(entry: zipfile.ZipInfo, max_file_bytes: int, max_ratio: float) -> str:
    name = entry.filename
    path = PurePosixPath(name)
    if not name or not path.parts or "\\" in name or "\x00" in name or path.is_absolute() or ".." in path.parts or ":" in path.parts[0]:
        raise ValueError(f"unsafe archive member path: {name!r}")
    mode = entry.external_attr >> 16
    if stat.S_ISLNK(mode) or (stat.S_IFMT(mode) and not stat.S_ISREG(mode) and not entry.is_dir()):
        raise ValueError(f"archive member is not a regular file: {name}")
    if entry.flag_bits & 1:
        raise ValueError(f"encrypted archive member: {name}")
    if entry.file_size > max_file_bytes:
        raise ValueError(f"archive member exceeds file budget: {name}")
    if entry.file_size / max(entry.compress_size, 1) > max_ratio:
        raise ValueError(f"archive member exceeds compression-ratio budget: {name}")
    return path.suffix.lower()


def extract_archive(record: dict, source: Path, *, max_file_bytes: int = 512 * 1024**2,
                    max_total_bytes: int = 2 * 1024**3, max_ratio: float = 1000,
                    max_members: int = 10000) -> list[dict]:
    archive_path = source / record["relative_path"]
    if digest_file(archive_path) != record["sha256"]:
        raise ValueError(f"archive hash mismatch: {archive_path}")
    manifest = source / "extracted_manifest.jsonl"
    previous = {(r.get("parent_archive_sha256"), r.get("archive_member")): r
                for r in read_records(manifest) if r.get("status") == "extracted"}
    existing_bytes = sum({r["sha256"]: r["bytes"] for r in previous.values()}.values())
    results = []
    with zipfile.ZipFile(archive_path) as archive:
        members = archive.infolist()
        if len(members) > max_members:
            raise ValueError("archive exceeds member-count budget")
        names = [entry.filename for entry in members if not entry.is_dir()]
        if len(names) != len(set(names)):
            raise ValueError("archive contains duplicate member names")
        # Validate every member before extracting anything, including unsupported types.
        selected = [(entry, checked_member(entry, max_file_bytes, max_ratio)) for entry in members]
        if record.get("archive_path_rule"):
            paths = [PurePosixPath(entry.filename) for entry in members if not entry.is_dir()]
            if not paths or any(len(path.parts) < 2 for path in paths) or len({path.parts[0] for path in paths}) != 1:
                raise ValueError("repository archive must have one top-level directory")
        # AppleDouble resource forks inherit CAD suffixes but contain no geometry.
        selected = [(entry, suffix) for entry, suffix in selected
                    if not entry.is_dir() and suffix in DATA_SUFFIXES
                    and "__MACOSX" not in PurePosixPath(entry.filename).parts
                    and not PurePosixPath(entry.filename).name.startswith("._")]
        declared_new = sum(entry.file_size for entry, _ in selected
                           if (record["sha256"], entry.filename) not in previous)
        if existing_bytes + declared_new > max_total_bytes:
            raise ValueError("archive exceeds total extraction budget")
        for entry, suffix in selected:
            key = (record["sha256"], entry.filename)
            prior = previous.get(key)
            if prior:
                path = source / prior["relative_path"]
                if not path.is_file() or path.stat().st_size != prior["bytes"] or digest_file(path) != prior["sha256"]:
                    raise ValueError(f"existing extracted asset failed integrity check: {path}")
                results.append(prior)
                continue
            temporary = source / "partial" / (hashlib.sha256((record["sha256"] + entry.filename).encode()).hexdigest() + ".extract.part")
            temporary.parent.mkdir(parents=True, exist_ok=True)
            count = 0
            digest = hashlib.sha256()
            try:
                with archive.open(entry) as stream, temporary.open("wb") as output:
                    while chunk := stream.read(1024 * 1024):
                        count += len(chunk)
                        if count > max_file_bytes or existing_bytes + count > max_total_bytes:
                            raise ValueError("streamed archive data exceeded extraction budget")
                        digest.update(chunk)
                        output.write(chunk)
                if not count or count != entry.file_size:
                    raise ValueError("empty or incomplete archive member")
                with temporary.open("rb") as stream:
                    head = stream.read(8192)
                if b"<html" in head[:1024].lower() or head.lstrip().lower().startswith(b"<!doctype html"):
                    raise ValueError("archive member is HTML, not CAD data")
                if suffix in {".step", ".stp"} and b"ISO-10303-21" not in head.upper():
                    raise ValueError("invalid STEP archive-member signature")
                if suffix == ".pdf" and b"%PDF-" not in head[:1024]:
                    raise ValueError("invalid PDF archive-member signature")
                sha256 = digest.hexdigest()
                destination = source / "extracted" / (sha256 + suffix)
                destination.parent.mkdir(parents=True, exist_ok=True)
                if destination.exists():
                    if digest_file(destination) != sha256:
                        raise ValueError("extracted content-addressed file hash mismatch")
                    temporary.unlink()
                else:
                    temporary.replace(destination)
                    existing_bytes += count
                extracted = {
                    **record,
                    "status": "extracted",
                    "title": f"{record.get('title', archive_path.name)} :: {entry.filename}",
                    "extracted_at": datetime.now(timezone.utc).isoformat(),
                    "parent_archive_sha256": record["sha256"],
                    "parent_archive_relative_path": record["relative_path"],
                    "archive_member": entry.filename,
                    "sha256": sha256,
                    "bytes": count,
                    "format": suffix.lstrip("."),
                    "relative_path": str(destination.relative_to(source)),
                    "content_type": None,
                    "archive_entries": [],
                    "asset_role": "assembly_step_model" if "assembly" in record.get("asset_role", "") and suffix in {".step", ".stp"} else "archive_cad_or_drawing_member",
                    "extraction_note": "Only data files were extracted; no included scripts or CAD programs were executed.",
                }
                with manifest.open("a", encoding="utf-8") as output:
                    output.write(json.dumps(extracted, ensure_ascii=False) + "\n")
                previous[key] = extracted
                results.append(extracted)
            finally:
                if temporary.exists():
                    temporary.unlink()
    return results


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--max-total-bytes", type=int, default=2 * 1024**3)
    parser.add_argument("--max-file-bytes", type=int, default=512 * 1024**2)
    args = parser.parse_args()
    failures = []
    processed = []
    for record in read_records(args.source / "manifest.jsonl"):
        if record.get("status") != "downloaded" or record.get("format") != "zip":
            continue
        try:
            results = extract_archive(record, args.source, max_file_bytes=args.max_file_bytes,
                                      max_total_bytes=args.max_total_bytes)
            processed.append({"archive": record["relative_path"], "extracted_members": len(results)})
        except Exception as error:
            failures.append({"archive": record["relative_path"], "error": f"{type(error).__name__}: {error}"})
    summary = {"archives": processed, "failures": failures}
    (args.source / "extraction_summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2))
    if failures:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
