"""Collect fixed public CAD files and a bounded, explicitly partial MCB sample.

This is not a website crawler. It never logs in, executes upstream code, or
relabels independent open hardware as assets from the requested commercial sites.
"""

from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
import gzip
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import sys
import tarfile
import urllib.parse
import urllib.request


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "legacy/cad_corpus"))
sys.path.insert(0, str(ROOT / "tools"))
from collect_public import (NoRedirectHandler, PublicDownloader, ReviewedRedirectHandler,
                            USER_AGENT, digest_file, read_records, write_json)
from collect_assembly_sources import link_verified, safe_path, verify_publisher_file


MCB_REVISION = "c610ca5a309832461c8501e1089f810ae386b867"
MCB_URL = ("https://huggingface.co/datasets/Shuhao88/MCB/resolve/"
           + MCB_REVISION + "/MCB_A.tar.gz")
MCB_ARCHIVE_BYTES = 2510660110
MCB_ARCHIVE_SHA256 = "6cc3b946f264fa6d68998c01f0aab1f4c0241c62050804d5500dcc14b5750ebb"
MCB_PAGE = "https://huggingface.co/datasets/Shuhao88/MCB/tree/" + MCB_REVISION
MCB_MAX_COMPRESSED_BYTES = 192 * 1024**2
MCB_MAX_DECOMPRESSED_BYTES = 1536 * 1024**2
MCB_MAX_MEMBERS = 12000


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def previous_hashes() -> set[str]:
    """Old downloads are controls, never new acquisitions for this request."""
    hashes = set()
    for record in read_records(ROOT.parent / "cad_corpus/inventory.jsonl"):
        if record.get("sha256"):
            hashes.add(record["sha256"])
    assembly = ROOT / "datasets/assemblies-public-10/collection.json"
    if assembly.exists():
        hashes.update(item["sha256"] for item in json.loads(assembly.read_text())["files"])
    experiment = ROOT / "experiments/step-recovery-10/inputs/manifest.json"
    if experiment.exists():
        hashes.update(item["input_sha256"] for item in json.loads(experiment.read_text())["samples"])
    return hashes


def step_license(raw: bytes, library_license: str) -> dict:
    """A library declaration is weaker evidence than an individual file header."""
    text = raw[:131072].decode("utf-8", errors="replace")
    header = re.split(r"\bDATA\s*;", text, maxsplit=1, flags=re.IGNORECASE)[0]
    lower = header.lower()
    exception = any(phrase in lower for phrase in ("exception", "pcb design", "printed circuit board"))
    if ("gpl-3.0" in lower or "gplv3" in lower or
            ("general public license" in lower and re.search(r"version\s+3", lower))):
        later = "gpl-3.0-or-later" in lower or "any later version" in lower or "or later" in lower
        label, basis = ("GPL-3.0-or-later" if later else "GPL-3.0 (header declaration)"), "individual_header"
    elif ("cc-by-sa-4.0" in lower or "creativecommons.org/licenses/by-sa/4.0" in lower or
          ("creative commons" in lower and "sharealike" in lower and "4.0" in lower)):
        label, basis = "CC-BY-SA-4.0", "individual_header"
    elif "cc-by-4.0" in lower or "creativecommons.org/licenses/by/4.0" in lower:
        label, basis = "CC-BY-4.0", "individual_header"
    else:
        label, basis = library_license, "library_declaration_only"
    warnings = []
    if basis == "library_declaration_only":
        warnings.append("文件头未找到明确许可；仅保留库级声明，需逐文件复核。")
    if exception:
        label += " + PCB/design exception"
    return {"license_label": label, "rights_status": basis,
            "license_exception_in_header": exception, "warnings": warnings,
            "header": header}


def reviewed_opener(downloader: PublicDownloader, url: str, hosts: set[str]):
    no_redirect = urllib.request.build_opener(NoRedirectHandler())
    allowed, reason = downloader.robots_allowed(url, no_redirect)
    if not allowed:
        raise ValueError("Robots review blocked this URL: " + reason)

    def guard(candidate):
        accepted, why = downloader.robots_allowed(candidate, no_redirect)
        if accepted:
            downloader.wait(urllib.parse.urlsplit(candidate).hostname or "")
        return accepted, why

    return urllib.request.build_opener(ReviewedRedirectHandler(hosts, guard))


def acquire_evidence(downloader, url: str, destination: Path, blob_sha1=None):
    if destination.exists():
        raw = destination.read_bytes()
    else:
        host = urllib.parse.urlsplit(url).hostname
        opener = reviewed_opener(downloader, url, {host})
        downloader.wait(host)
        with opener.open(urllib.request.Request(url, headers={"User-Agent": USER_AGENT}), timeout=45) as response:
            raw = response.read(262145)
        if not raw or len(raw) > 262144 or b"<html" in raw[:256].lower():
            raise ValueError("Evidence is empty, over budget, or an HTML challenge")
    if blob_sha1:
        actual = hashlib.sha1(f"blob {len(raw)}\0".encode() + raw).hexdigest()
        if actual != blob_sha1:
            raise ValueError("Evidence Git blob hash mismatch")
    destination.parent.mkdir(parents=True, exist_ok=True)
    if not destination.exists():
        destination.write_bytes(raw)
    return {"url": url, "local_path": destination.relative_to(downloader.output.parent).as_posix(),
            "bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest(),
            "git_blob_sha1": blob_sha1}


def collect_kicad(base: Path, delay: float, baseline: set[str]) -> tuple[list[dict], list[dict]]:
    catalog = json.loads((base / "kicad-catalog.json").read_text(encoding="utf-8"))
    ids = [item["id"] for item in catalog["assets"]]
    if len(ids) != len(set(ids)):
        raise ValueError("Duplicate KiCad candidate IDs")
    downloader = PublicDownloader(base / "cache", delay, 2 * 1024**2, 96 * 1024**2)
    repo, commit = catalog["repository"], catalog["commit"]
    license_url = (f"https://raw.githubusercontent.com/{repo}/{commit}/LICENSE.md")
    evidence = [acquire_evidence(downloader, license_url, base / "evidence/kicad-LICENSE.md",
                                 catalog["license"]["git_blob_sha1"])]
    readme = catalog.get("readme", {
        "url": f"https://raw.githubusercontent.com/{repo}/{commit}/README.md",
        "git_blob_sha1": "c342c073b08d7edc8997b4cc89ab5ac05e2d5bbc",
    })
    if readme:
        evidence.append(acquire_evidence(downloader, readme["url"], base / "evidence/kicad-README.md",
                                         readme.get("git_blob_sha1")))
    output = []
    for item in catalog["assets"]:
        downloader.download({
            "id": item["id"], "title": item["title"], "download_url": item["url"],
            "source_url": f"https://github.com/{repo}/blob/{commit}/" + urllib.parse.quote(item["path"], safe="/"),
            "public_download_reviewed": True, "expected_suffix": ".step",
            "source_type": "open_supplement", "training_permission": "unverified",
        })
        record = downloader.existing.get(item["url"])
        if not record:
            continue
        cached = safe_path(base / "cache", record["relative_path"])
        verify_publisher_file(cached, {**item, "bytes": item["expected_bytes"]})
        if record["sha256"] in baseline:
            print(json.dumps({"status": "old_hash_excluded", "id": item["id"]}), flush=True)
            continue
        local = safe_path(base / "originals/kicad", item["path"])
        link_verified(cached, local, record["sha256"])
        license_info = step_license(cached.read_bytes(), "CC-BY-SA-4.0 (library declaration + PCB exception)")
        header_file = safe_path(base / "evidence/headers", item["id"] + ".txt")
        header_file.parent.mkdir(parents=True, exist_ok=True)
        header_file.write_text(license_info.pop("header"), encoding="utf-8")
        output.append({
            **license_info, "id": item["id"], "title": item["title"], "category": item["category"],
            "collection": "kicad-open-step", "collection_label": "KiCad 开放 STEP 补充",
            "source_type": "open_supplement", "source_site": "GitHub / KiCad (独立来源)",
            "source_url": record["source_url"], "download_url": item["url"],
            "source_revision": commit, "source_path": item["path"],
            "git_blob_sha1": item["git_blob_sha1"], "format": "step",
            "local_path": local.relative_to(base).as_posix(), "bytes": record["bytes"],
            "sha256": record["sha256"], "acquired_at": record["retrieved_at"],
            "license_evidence_url": license_url, "license_header_path": header_file.relative_to(base).as_posix(),
            "status": "downloaded", "new_for_request": True,
            "training_approved": False, "website_origin_verified": False,
        })
    downloader.summarize()
    return output, evidence


class BudgetExceeded(ValueError):
    pass


class BoundedReader:
    """Count exactly the bytes read, never the published whole-archive size."""

    def __init__(self, source, limit: int, max_read=1024 * 1024):
        self.source, self.limit, self.max_read = source, limit, max_read
        self.count = 0
        self.digest = hashlib.sha256()

    def read(self, size=-1):
        if size < 0 or size > self.max_read:
            size = self.max_read
        if self.count >= self.limit:
            raise BudgetExceeded("Stream read budget reached")
        chunk = self.source.read(min(size, self.limit - self.count))
        self.count += len(chunk)
        self.digest.update(chunk)
        return chunk


def checked_member_path(base: Path, member: tarfile.TarInfo) -> Path:
    if not member.isfile() or member.issym() or member.islnk():
        raise ValueError("Only regular TAR data members may be saved")
    return safe_path(base, member.name)


def member_category(name: str) -> str:
    parts = PurePosixPath(name).parts
    return parts[-2] if len(parts) > 1 else "unclassified"


def recorded_categories(records: list[dict]) -> dict:
    return dict(Counter(member_category(record.get("archive_member", record.get("source_path", "")))
                        for record in records))


def append_member_receipt(path: Path, record: dict):
    encoded = (json.dumps(record, ensure_ascii=False) + "\n").encode("utf-8")
    with path.open("a+b") as receipt:
        receipt.seek(0, 2)
        if receipt.tell():
            receipt.seek(-1, 2)
            if receipt.read(1) != b"\n":
                # Keep a killed worker's partial line, but isolate the next
                # complete receipt rather than joining it onto invalid JSON.
                receipt.write(b"\n")
        receipt.write(encoded)


def extract_mesh_sample(stream, base: Path, metadata: dict, baseline: set[str],
                        target: int, max_file_bytes: int, max_total_bytes: int,
                        max_members=MCB_MAX_MEMBERS, max_per_category=0) -> tuple[list[dict], dict]:
    """Save complete original members, with a quota on newly accepted categories.

    TAR streaming still consumes skipped bytes, but a saturated category is
    rejected before extractfile/read/hash/allocation of its complete member.
    Progress survives a bounded-stream exception so receipts can be recovered.
    """
    if target < 1 or not 1 <= max_members <= MCB_MAX_MEMBERS or max_per_category < 0:
        raise ValueError("Invalid bounded sample target, member limit or category quota")
    records, seen = [], set(baseline)
    saved_bytes, visited, completed = 0, 0, False
    categories = Counter()
    stats = metadata["sample_progress"] = {
        "members_visited": 0, "members_saved": 0, "member_bytes": 0,
        "categories": {}, "category_quota_skipped": 0, "duplicate_sha256_skipped": 0,
        "max_per_category": max_per_category, "category_quota_scope": "new members in this run",
        "tar_end_reached": False, "target_requested": target, "target_reached": False,
        "stop_reason": None,
    }
    with tarfile.open(fileobj=stream, mode="r|", bufsize=64 * 1024) as archive:
        members = iter(archive)
        while True:
            if visited >= max_members:
                stats["stop_reason"] = "member_budget_reached"
                raise BudgetExceeded("TAR member budget reached")
            try:
                member = next(members)
            except StopIteration:
                completed = True
                stats["stop_reason"] = "tar_end_reached"
                break
            visited += 1
            stats["members_visited"] = visited
            # A dangerous member is never extracted, even if it has a CAD suffix.
            if not member.isfile() or member.issym() or member.islnk():
                continue
            destination = checked_member_path(base / "originals/mcb-a", member)
            suffix = destination.suffix.lower()
            if suffix not in {".obj", ".off"}:
                continue
            category = member_category(member.name)
            if max_per_category and categories[category] >= max_per_category:
                stats["category_quota_skipped"] += 1
                continue
            if member.size <= 0 or member.size > max_file_bytes:
                continue
            if saved_bytes + member.size > max_total_bytes:
                stats["stop_reason"] = "member_byte_budget_reached"
                break
            extracted = archive.extractfile(member)
            if extracted is None:
                continue
            raw = extracted.read(member.size + 1)
            if len(raw) != member.size:
                raise ValueError("Incomplete TAR data member")
            sha = hashlib.sha256(raw).hexdigest()
            if sha in seen:
                stats["duplicate_sha256_skipped"] += 1
                continue
            lines = raw[:65536].decode("utf-8", errors="replace")
            if suffix == ".obj" and not re.search(r"(?m)^\s*v\s+[-+\d.]", lines):
                continue
            if suffix == ".off" and not lines.lstrip().startswith("OFF"):
                continue
            cached = base / "cache/mesh-members" / (sha + suffix)
            cached.parent.mkdir(parents=True, exist_ok=True)
            if not cached.exists():
                cached.write_bytes(raw)
            elif digest_file(cached) != sha:
                raise ValueError("Existing member cache changed")
            link_verified(cached, destination, sha)
            parts = PurePosixPath(member.name).parts
            normalized = "dataset_org_norm" in parts
            identifier = "mcb-a-" + sha[:16]
            records.append({
                "id": identifier, "title": destination.stem, "category": "MCB / " + category,
                "collection": "mcb-a-research", "collection_label": "MCB A 研究镜像样本",
                "source_type": "research_mirror", "source_site": "Hugging Face / MCB A (混合来源)",
                "source_url": MCB_PAGE, "download_url": metadata["url"],
                "source_revision": MCB_REVISION, "source_path": member.name,
                "archive_member": member.name, "local_path": destination.relative_to(base).as_posix(),
                "format": suffix[1:], "bytes": len(raw), "sha256": sha,
                "license_label": "CC-BY-NC-ND-4.0 (HF 镜像声明)",
                "rights_status": "mirror_declaration_origin_gaps",
                "license_evidence_url": "https://huggingface.co/datasets/Shuhao88/MCB/blob/" + MCB_REVISION + "/README.md",
                "status": "downloaded", "new_for_request": True, "acquired_at": now(),
                "training_approved": False, "website_origin_verified": False,
                "coordinate_unit": "unknown",
                "coordinate_normalization": "dataset_org_norm_indicated" if normalized else "unverified",
                "mechanical_dimensions_verified": False,
                "warnings": [
                    "MCB A 混合 TraceParts / GrabCAD / 3D Warehouse；本成员原站未逐件确认。",
                    "非作者官方 HF 镜像；许可是镜像声明，不代表逐件权利链已核验。",
                    "这是网格而非原生 STEP；坐标单位未知，不能用于精密尺寸推断。",
                    ("dataset_org_norm 路径指示归一化坐标；归一化细节未核验，不代表真实机械尺寸。"
                     if normalized else "坐标归一化细节未核验；不能宣称真实机械尺寸。"),
                    "只保存完整原始成员；整体压缩包未下载完整、未验证全包 SHA256。",
                ],
            })
            seen.add(sha)
            # A timeout or interrupted gzip stream must not orphan complete data.
            append_member_receipt(base / "mcb-members.jsonl", records[-1])
            saved_bytes += len(raw)
            categories[category] += 1
            stats.update(members_saved=len(records), member_bytes=saved_bytes, categories=dict(categories))
            if len(records) <= 3 or len(records) % 20 == 0:
                print(json.dumps({"status": "mesh_member_saved", "count": len(records),
                                  "member": member.name, "bytes": len(raw)}), flush=True)
            if len(records) >= target:
                stats.update(target_reached=True, stop_reason="target_reached")
                break
    stats["tar_end_reached"] = completed
    return records, dict(stats)


def recover_complete_members(base: Path, baseline: set[str], target: int, max_per_category=0) -> list[dict]:
    """Recover only new, unique, independently verified complete member receipts."""
    path = base / "mcb-members.jsonl"
    if not path.exists():
        return []
    records, seen, categories = [], set(baseline), Counter()
    with path.open("r", encoding="utf-8") as stream:
        for line in stream:
            try:
                receipt = json.loads(line)
                sha = receipt["sha256"]
                if sha in seen:
                    continue
                category = member_category(receipt.get("archive_member", receipt.get("source_path", "")))
                if max_per_category and categories[category] >= max_per_category:
                    continue
                local = safe_path(base, receipt["local_path"])
                if not local.is_file() or local.stat().st_size != receipt["bytes"] or digest_file(local) != sha:
                    continue
            except (OSError, ValueError, TypeError, KeyError):
                # An interrupted final JSONL write is not a complete receipt.
                continue
            records.append(receipt)
            seen.add(sha)
            categories[category] += 1
            if len(records) >= target:
                break
    return records


def collect_mcb(base: Path, baseline: set[str], target=100, compressed_budget=MCB_MAX_COMPRESSED_BYTES,
                max_per_category=0, previous_acquisition=None, existing_assets=None):
    if not 1 <= target <= 200 or not 1 <= compressed_budget <= MCB_MAX_COMPRESSED_BYTES or max_per_category < 0:
        raise ValueError("MCB sample exceeds hard target, category or 192 MiB compressed limits")
    existing_mcb = [asset for asset in (existing_assets or []) if asset.get("collection") == "mcb-a-research"]
    baseline = set(baseline) | {asset["sha256"] for asset in (existing_assets or [])}
    previous_count = (len({asset["sha256"] for asset in existing_mcb}) if existing_assets is not None
                      else int((previous_acquisition or {}).get("assets_recorded", 0)))
    metadata = {"url": MCB_URL, "revision": MCB_REVISION,
                "published_archive_bytes": MCB_ARCHIVE_BYTES,
                "published_archive_sha256": MCB_ARCHIVE_SHA256,
                "archive_complete": False, "whole_archive_sha256_verified": False,
                "sampling": ("complete unique mesh members in archive order, capped per new-run category; not representative"
                             if max_per_category else "first complete unique mesh members in archive order; not balanced or representative"),
                "target_requested": target, "max_per_category": max_per_category,
                "category_quota_scope": "new members in this run",
                "limits": {"compressed_bytes": compressed_budget,
                           "decompressed_bytes": MCB_MAX_DECOMPRESSED_BYTES,
                           "tar_members": MCB_MAX_MEMBERS,
                           "member_bytes": 8 * 1024**2, "saved_member_bytes": 128 * 1024**2},
                "coordinate_unit": "unknown",
                "coordinate_normalization": "dataset_org_norm naming indicates normalized coordinates; method unverified",
                "mechanical_dimensions_verified": False,
                "warnings": ["dataset_org_norm 命名反映归一化坐标，单位和归一化细节未知；不得宣称真实机械尺寸。"],
                "purpose": "local noncommercial inspection, not training or redistribution"}
    downloader = PublicDownloader(base / "cache", 0.4, compressed_budget, compressed_budget)
    card_url = MCB_URL.rsplit("/", 1)[0] + "/README.md"
    request = urllib.request.Request(MCB_URL, headers={"User-Agent": USER_AGENT})
    records, stats, compressed, uncompressed = [], {}, None, None
    try:
        card = acquire_evidence(downloader, card_url, base / "evidence/mcb-hf-README.md")
        metadata["license_evidence"] = card
        opener = reviewed_opener(downloader, MCB_URL, {"huggingface.co", "us.aws.cdn.hf.co"})
        with opener.open(request, timeout=90) as response:
            published = int(response.headers.get("Content-Length", "0") or 0)
            if published != MCB_ARCHIVE_BYTES:
                raise ValueError("MCB published archive size changed")
            metadata["resolved_host"] = urllib.parse.urlsplit(response.geturl()).hostname
            compressed = BoundedReader(response, compressed_budget)
            uncompressed = BoundedReader(gzip.GzipFile(fileobj=compressed), MCB_MAX_DECOMPRESSED_BYTES)
            records, stats = extract_mesh_sample(uncompressed, base, metadata, baseline,
                                                target, 8 * 1024**2, 128 * 1024**2,
                                                max_per_category=max_per_category)
    except Exception as error:
        metadata["error"] = f"{type(error).__name__}: {error}"
        # Recover only members with their own complete hash-and-size receipt.
        records = recover_complete_members(base, baseline, target, max_per_category)
        metadata["recovered_complete_members"] = len(records)
    progress = metadata.pop("sample_progress", {})
    if not stats:
        stats = progress
    if uncompressed:
        metadata["decompressed_bytes_read"] = uncompressed.count
    if compressed:
        metadata["compressed_bytes_read"] = compressed.count
        metadata["compressed_prefix_sha256"] = compressed.digest.hexdigest()
        metadata["prefix_hash_is_not_full_archive_hash"] = True
    metadata.update(stats)
    metadata.update(members_saved=len(records), member_bytes=sum(record["bytes"] for record in records),
                    categories=recorded_categories(records), target_reached=len(records) >= target)
    metadata["assets_recorded"] = len(records)
    metadata["collected_at"] = now()
    prior = previous_acquisition or {}
    if "runs" in prior:
        runs = [dict(run) for run in prior["runs"]]
    else:
        runs = [dict(prior)] if prior else []
    for run in runs:
        run.update(archive_complete=False, whole_archive_sha256_verified=False)
    runs.append(dict(metadata))
    aggregate = {
        **metadata, "runs": runs, "assets_recorded_before_run": previous_count,
        "assets_added_this_run": len(records), "assets_recorded": previous_count + len(records),
        "categories": recorded_categories(existing_mcb + records),
        "compressed_bytes_read_total": sum(run.get("compressed_bytes_read", 0) for run in runs),
        "decompressed_bytes_read_total": sum(run.get("decompressed_bytes_read", 0) for run in runs),
        "archive_complete": False, "whole_archive_sha256_verified": False,
    }
    write_json(base / "mcb-acquisition.json", aggregate)
    if metadata.get("error"):
        print(json.dumps({"status": "mcb_stopped", "reason": metadata["error"]}), flush=True)
    if not metadata["target_reached"]:
        print(json.dumps({"status": "mcb_sample_short", "target": target, "assets_added": len(records)}), flush=True)
    return records, aggregate


def save_collection(base: Path, assets: list[dict], evidence: list[dict], mcb=None):
    old = previous_hashes()
    hashes = [asset["sha256"] for asset in assets]
    if len(hashes) != len(set(hashes)):
        raise ValueError("A repeated byte-identical file cannot count as a second asset")
    if set(hashes) & old:
        raise ValueError("Existing assets cannot count as new downloads")
    for asset in assets:
        path = safe_path(base, asset["local_path"])
        if path.stat().st_size != asset["bytes"] or digest_file(path) != asset["sha256"]:
            raise ValueError("Materialized asset integrity check failed: " + asset["id"])
    result = {"schema_version": 1, "updated_at": now(), "target_new_assets": 100,
              "new_assets": len(assets), "new_unique_sha256": len(set(hashes)),
              "new_bytes": sum(asset["bytes"] for asset in assets),
              "counts_by_source_type": dict(Counter(asset["source_type"] for asset in assets)),
              "counts_by_format": dict(Counter(asset["format"] for asset in assets)),
              "baseline_unique_sha256_excluded": len(old), "site_direct_assets": 0,
              "count_policy": "New complete original model files, deduplicated by SHA256 against this run and prior corpus; not necessarily unique geometry",
              "rights_policy": "Local learning only; no blanket training, manufacturing, publication or redistribution approval",
              "evidence": evidence, "assets": assets, "mcb_acquisition": mcb}
    write_json(base / "collection.json", result)
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", type=Path, default=ROOT / "datasets/cad-assets-100")
    parser.add_argument("--download-kicad", action="store_true")
    parser.add_argument("--download-mcb", action="store_true")
    parser.add_argument("--extend-mcb", action="store_true",
                        help="Explicitly append a new MCB prefix sample while preserving recorded assets")
    parser.add_argument("--max-per-category", type=int, default=0,
                        help="Maximum newly accepted MCB members per TAR parent category (0: no cap)")
    parser.add_argument("--mcb-count", type=int, default=100)
    parser.add_argument("--compressed-budget-mib", type=int, default=192)
    parser.add_argument("--delay", type=float, default=0.35)
    args = parser.parse_args(argv)
    if args.delay < 0 or not 1 <= args.mcb_count <= 200 or not 1 <= args.compressed_budget_mib <= 192 or args.max_per_category < 0:
        parser.error("Invalid delay or bounded sample limits")
    if args.extend_mcb and not args.download_mcb:
        parser.error("--extend-mcb requires --download-mcb")
    if args.extend_mcb and args.download_kicad:
        parser.error("MCB extension preserves existing collections; do not combine it with --download-kicad")
    base = args.base.resolve()
    if not base.is_relative_to(ROOT):
        parser.error("Output must remain within CADLearn")
    existing = base / "collection.json"
    result = json.loads(existing.read_text()) if existing.exists() else {}
    assets, evidence = list(result.get("assets", [])), result.get("evidence", [])
    mcb = result.get("mcb_acquisition")
    baseline = previous_hashes()
    has_mcb = any(asset["collection"] == "mcb-a-research" for asset in assets)
    if args.extend_mcb and not has_mcb:
        parser.error("--extend-mcb requires an already recorded MCB sample")
    if args.download_mcb and has_mcb and not args.extend_mcb:
        raise ValueError("MCB sample already recorded; explicit --extend-mcb is required to append another bounded sample")
    if args.download_kicad:
        downloaded, new_evidence = collect_kicad(base, args.delay, baseline)
        assets = [a for a in assets if a["collection"] != "kicad-open-step"] + downloaded
        evidence = new_evidence
    if args.download_mcb:
        downloaded, mcb = collect_mcb(base, baseline | {a["sha256"] for a in assets},
                                     args.mcb_count, args.compressed_budget_mib * 1024**2,
                                     max_per_category=args.max_per_category,
                                     previous_acquisition=mcb if args.extend_mcb else None,
                                     existing_assets=assets)
        assets.extend(downloaded)
    result = save_collection(base, assets, evidence, mcb)
    print(json.dumps({k: result[k] for k in ("new_assets", "new_unique_sha256", "new_bytes", "counts_by_source_type", "counts_by_format", "site_direct_assets")}, ensure_ascii=False, indent=2))
    return result


if __name__ == "__main__":
    main()
