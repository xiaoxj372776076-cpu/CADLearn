"""Download an explicitly reviewed list of public CAD assets, with provenance.

This does not discover hidden endpoints, authenticate, or crawl a website.
Only URLs copied from public pages or published documents belong in the input.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import urllib.robotparser
import zipfile
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path


USER_AGENT = "CadCorpusPublicDownloader/1.0"
ALLOWED_SUFFIXES = {
    ".step", ".stp", ".iges", ".igs", ".stl", ".dwg", ".dxf", ".pdf",
    ".zip", ".sat", ".x_t", ".x_b", ".sldprt", ".sldasm", ".prt",
    ".asm", ".catpart", ".catproduct", ".rvt", ".rfa", ".ifc", ".obj",
}


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def write_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def read_records(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def digest_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


class ReviewedRedirectHandler(urllib.request.HTTPRedirectHandler):
    def __init__(self, allowed_hosts: set[str], redirect_guard=None):
        self.allowed_hosts = allowed_hosts
        self.redirect_guard = redirect_guard

    def redirect_request(self, request, fp, code, message, headers, newurl):
        parsed = urllib.parse.urlsplit(newurl)
        if parsed.scheme not in {"http", "https"} or parsed.hostname not in self.allowed_hosts:
            raise ValueError(f"Unreviewed redirect host: {parsed.hostname}")
        if self.redirect_guard is None:
            raise ValueError("Redirect requires a separate robots review")
        allowed, reason = self.redirect_guard(newurl)
        if not allowed:
            raise ValueError(f"Redirect blocked by robots review: {reason}")
        return super().redirect_request(request, fp, code, message, headers, newurl)


class NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, message, headers, newurl):
        return None


class PublicDownloader:
    def __init__(self, output: Path, delay: float, max_file_bytes: int, max_total_bytes: int):
        self.output = output
        self.delay = delay
        self.max_file_bytes = max_file_bytes
        self.max_total_bytes = max_total_bytes
        self.robots_cache: dict[str, tuple[bool, object]] = {}
        self.last_request: dict[str, float] = {}
        self.blocked_hosts: set[str] = set()
        self.events_path = output / "manifest.jsonl"
        self.records = read_records(self.events_path)
        self.total_bytes = sum({
            r["sha256"]: r.get("bytes", 0)
            for r in self.records if r.get("status") == "downloaded"
        }.values())
        self.existing = {r["download_url"]: r for r in self.records if r.get("status") == "downloaded"}

    def wait(self, host: str) -> None:
        elapsed = time.monotonic() - self.last_request.get(host, 0)
        time.sleep(max(0, self.delay - elapsed))
        self.last_request[host] = time.monotonic()

    def append(self, record: dict) -> None:
        self.records.append(record)
        self.output.mkdir(parents=True, exist_ok=True)
        with self.events_path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(record, ensure_ascii=False) + "\n")
        print(json.dumps({k: record.get(k) for k in ("status", "title", "bytes", "reason")}, ensure_ascii=False), flush=True)

    def robots_allowed(self, url: str, opener) -> tuple[bool, str]:
        parsed = urllib.parse.urlsplit(url)
        origin = f"{parsed.scheme}://{parsed.netloc}"
        if origin not in self.robots_cache:
            robots_url = origin + "/robots.txt"
            self.wait(parsed.hostname or "")
            try:
                request = urllib.request.Request(robots_url, headers={"User-Agent": USER_AGENT})
                with opener.open(request, timeout=30) as response:
                    raw = response.read(2 * 1024 * 1024)
                    content_type = response.headers.get("Content-Type", "")
                if b"<html" in raw[:256].lower() or "text/html" in content_type.lower():
                    self.robots_cache[origin] = (False, "robots endpoint returned HTML/challenge")
                else:
                    parser = urllib.robotparser.RobotFileParser(robots_url)
                    parser.parse(raw.decode("utf-8", errors="replace").splitlines())
                    self.robots_cache[origin] = (True, parser)
                    evidence = self.output / "evidence" / (hashlib.sha256(origin.encode()).hexdigest()[:12] + "_robots.txt")
                    evidence.parent.mkdir(parents=True, exist_ok=True)
                    evidence.write_bytes(raw)
            except urllib.error.HTTPError as error:
                if error.code in {404, 410}:
                    self.robots_cache[origin] = (True, "robots_not_published")
                else:
                    self.robots_cache[origin] = (False, f"robots HTTP {error.code}")
            except Exception as error:
                self.robots_cache[origin] = (False, f"robots check failed: {type(error).__name__}: {error}")
        checked, result = self.robots_cache[origin]
        if not checked:
            return False, str(result)
        if isinstance(result, str):
            return True, result
        return result.can_fetch(USER_AGENT, url), "robots_checked"

    def download(self, item: dict) -> None:
        url = item["download_url"]
        parsed = urllib.parse.urlsplit(url)
        host = parsed.hostname or ""
        base = {
            **item,
            "retrieved_at": utc_now(),
            "generated_cadquery_available": False,
            "assembly_sequence_available": False,
            "training_permission": item.get("training_permission", "unverified"),
        }
        if parsed.scheme not in {"http", "https"} or parsed.username or parsed.password:
            self.append({**base, "status": "skipped", "reason": "not a public HTTP URL"})
            return
        if item.get("public_download_reviewed") is not True:
            self.append({**base, "status": "skipped", "reason": "public download not reviewed"})
            return
        if item.get("training_permission") == "explicitly_prohibited":
            self.append({**base, "status": "skipped", "reason": "source prohibits intended dataset use"})
            return
        if host in self.blocked_hosts:
            self.append({**base, "status": "skipped", "reason": "host access challenge or rate limit; stopped"})
            return
        previous = self.existing.get(url)
        if previous:
            path = self.output / previous["relative_path"]
            if path.is_file() and digest_file(path) == previous["sha256"]:
                print(json.dumps({"status": "already_downloaded", "title": item.get("title")}), flush=True)
                return
        if self.total_bytes >= self.max_total_bytes:
            self.append({**base, "status": "skipped", "reason": "disk safety budget reached; resumable"})
            return
        allowed_hosts = {host, *item.get("allowed_redirect_hosts", [])}
        robots_opener = urllib.request.build_opener(NoRedirectHandler())

        def review_redirect(candidate: str) -> tuple[bool, str]:
            accepted, reason = self.robots_allowed(candidate, robots_opener)
            if accepted:
                self.wait(urllib.parse.urlsplit(candidate).hostname or "")
            return accepted, reason

        opener = urllib.request.build_opener(ReviewedRedirectHandler(allowed_hosts, review_redirect))
        allowed, robots_reason = self.robots_allowed(url, robots_opener)
        if not allowed:
            self.append({**base, "status": "skipped", "reason": robots_reason})
            return
        temporary = self.output / "partial" / (hashlib.sha256(url.encode()).hexdigest() + ".part")
        temporary.parent.mkdir(parents=True, exist_ok=True)
        try:
            self.wait(host)
            request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with opener.open(request, timeout=90) as response:
                headers = dict(response.headers.items())
                final_url = response.geturl()
                length = int(response.headers.get("Content-Length", "0") or 0)
                if length > self.max_file_bytes or self.total_bytes + length > self.max_total_bytes:
                    raise ValueError("published file size exceeds disk safety budget")
                suffix = Path(urllib.parse.unquote(urllib.parse.urlsplit(final_url).path)).suffix.lower()
                disposition = response.headers.get("Content-Disposition", "")
                match = re.search(r'filename\s*=\s*"?([^";]+)', disposition, flags=re.IGNORECASE)
                if suffix not in ALLOWED_SUFFIXES and match:
                    suffix = Path(match.group(1).strip()).suffix.lower()
                if suffix not in ALLOWED_SUFFIXES:
                    suffix = item.get("expected_suffix", "").lower()
                if suffix not in ALLOWED_SUFFIXES:
                    raise ValueError("unsupported or unknown asset format")
                digest = hashlib.sha256()
                count = 0
                with temporary.open("wb") as stream:
                    while chunk := response.read(1024 * 1024):
                        count += len(chunk)
                        if count > self.max_file_bytes or self.total_bytes + count > self.max_total_bytes:
                            raise ValueError("download exceeds disk safety budget")
                        digest.update(chunk)
                        stream.write(chunk)
            with temporary.open("rb") as stream:
                head = stream.read(8192)
            if b"<html" in head[:1024].lower() or head.lstrip().lower().startswith(b"<!doctype html"):
                self.blocked_hosts.add(host)
                raise ValueError("download is an HTML login/challenge page, not a CAD file")
            if suffix == ".pdf" and b"%PDF-" not in head[:1024]:
                raise ValueError("invalid PDF signature")
            if suffix in {".step", ".stp"} and b"ISO-10303-21" not in head.upper():
                raise ValueError("invalid STEP signature")
            if count == 0 or (length and count != length):
                raise ValueError("empty or incomplete response")
            archive_entries = []
            if suffix == ".zip":
                with zipfile.ZipFile(temporary) as archive:
                    for entry in archive.infolist():
                        archive_entries.append({
                            "name": entry.filename,
                            "bytes": entry.file_size,
                            "compressed_bytes": entry.compress_size,
                            "encrypted": bool(entry.flag_bits & 1),
                            "format": Path(entry.filename).suffix.lower(),
                        })
            sha256 = digest.hexdigest()
            asset = self.output / "assets" / (sha256 + suffix)
            asset.parent.mkdir(parents=True, exist_ok=True)
            deduplicated = asset.exists()
            if deduplicated:
                if digest_file(asset) != sha256:
                    raise ValueError("existing content-addressed file hash mismatch")
                temporary.unlink()
            else:
                temporary.replace(asset)
            record = {
                **base,
                "status": "downloaded",
                "final_url": final_url,
                "bytes": count,
                "sha256": sha256,
                "format": suffix.removeprefix("."),
                "content_type": headers.get("Content-Type", ""),
                "relative_path": str(asset.relative_to(self.output)),
                "deduplicated": deduplicated,
                "robots_review": robots_reason,
                "archive_entries": archive_entries,
                "dataset_status": "raw_reference_only_pending_rights_review",
            }
            if not deduplicated:
                self.total_bytes += count
            self.existing[url] = record
            self.append(record)
        except urllib.error.HTTPError as error:
            if error.code in {401, 403, 429}:
                self.blocked_hosts.add(host)
            self.append({**base, "status": "failed", "reason": f"HTTP {error.code}; no bypass attempted"})
        except Exception as error:
            self.append({**base, "status": "failed", "reason": f"{type(error).__name__}: {error}"})

    def summarize(self) -> dict:
        downloaded = [r for r in self.records if r.get("status") == "downloaded"]
        summary = {
            "updated_at": utc_now(),
            "downloaded_urls": len({r["download_url"] for r in downloaded}),
            "unique_files": len({r["sha256"] for r in downloaded}),
            "unique_bytes": sum({r["sha256"]: r["bytes"] for r in downloaded}.values()),
            "formats": dict(Counter(r["format"] for r in downloaded)),
            "events": dict(Counter(r["status"] for r in self.records)),
            "scope": "only reviewed public links; not a full website mirror",
            "rights": "public download does not grant ML training or redistribution rights",
        }
        write_json(self.output / "summary.json", summary)
        return summary


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--delay", type=float, default=2.0)
    parser.add_argument("--max-file-bytes", type=int, default=1024**3)
    parser.add_argument("--max-total-bytes", type=int, default=20 * 1024**3)
    args = parser.parse_args()
    if args.delay < 0 or args.max_file_bytes <= 0 or args.max_total_bytes <= 0:
        parser.error("delay must be nonnegative and disk safety budgets must be positive")
    payload = json.loads(args.input.read_text(encoding="utf-8"))
    items = payload if isinstance(payload, list) else payload["assets"]
    downloader = PublicDownloader(args.output, args.delay, args.max_file_bytes, args.max_total_bytes)
    for item in items:
        downloader.download(item)
    print(json.dumps(downloader.summarize(), ensure_ascii=False, indent=2), flush=True)


if __name__ == "__main__":
    main()
