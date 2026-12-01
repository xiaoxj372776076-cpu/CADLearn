"""Bounded, read-only acquisition of an AssemblyBench research subset.

Only JSON and plain OBJ members are materialized. Checkpoints, pickle files,
upstream scripts, embeddings and training images are never executed or installed.
The publisher's whole-archive MD5 is not claimed verified after range downloads.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import hashlib
import json
import math
import os
from pathlib import Path, PurePosixPath
import re
import stat
import struct
import tempfile
import threading
import time
from typing import Callable
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener
import zlib


GENERATOR = "cadlearn.assemblybench_download:v1"
ARCHIVE_BYTES = 4304483731
ARCHIVE_MD5 = "9b79eb2f87d0e9e6704ec97e81d2ecf6"
RECORD_URL = "https://zenodo.org/records/19742725"
DOWNLOAD_URL = RECORD_URL + "/files/AssemblyBench.zip?download=1"
PREFIX = "data/AssemblyBench/merge/synthetic-stepwise/data/"
JSON_ROLES = {name + ".json": name for name in (
    "order", "motions", "poses", "manual", "part_names", "meta",
)}
MAX_RANGE_BYTES = 16 * 1024**2
MAX_MEMBER_BYTES = 64 * 1024**2
LOCAL_EXTRA_LIMIT = 512
MIN_DELAY = 0.8
MAX_RETRIES = 3


class AcquisitionError(ValueError):
    """An integrity, safety, budget or provenance condition was not met."""


class NoArchiveRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, response, code, message, headers, new_url):
        # The fixed, reviewed file URL does not require a redirect. Do not follow
        # an unexpected host or create uncounted requests behind the byte gate.
        return None


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def safe_path(root: Path, relative: str) -> Path:
    name = PurePosixPath(relative)
    if (not relative or "\0" in relative or "\\" in relative or name.is_absolute()
            or ".." in name.parts or ":" in relative or str(name) != relative):
        raise AcquisitionError(f"Unsafe path: {relative!r}")
    if root.is_symlink():
        raise AcquisitionError(f"Symlink collection root: {root}")
    target = root.joinpath(*name.parts)
    for parent in (target, *target.parents):
        if parent.is_symlink():
            raise AcquisitionError(f"Symlink output component: {parent}")
        if parent == root:
            break
    if not target.resolve().is_relative_to(root.resolve()):
        raise AcquisitionError("Output escapes its root")
    return target


def install_original(path: Path, data: bytes) -> None:
    """Install verified bytes without overwriting an existing or racing file."""
    if path.is_symlink():
        raise AcquisitionError(f"Refusing symlink: {path}")
    if path.exists():
        if not path.is_file() or path.stat().st_size != len(data) or digest(path.read_bytes()) != digest(data):
            raise AcquisitionError(f"Refusing to replace changed file: {path}")
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".cadlearn-range-", delete=False) as output:
            temporary = Path(output.name)
            output.write(data)
        try:
            os.link(temporary, path)
        except FileExistsError:
            if path.is_symlink() or not path.is_file() or digest(path.read_bytes()) != digest(data):
                raise AcquisitionError(f"Refusing concurrent replacement: {path}")
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def write_generated_json(path: Path, value: dict, *, replace: bool = False) -> None:
    if path.is_symlink():
        raise AcquisitionError(f"Refusing symlink receipt: {path}")
    if path.exists():
        if not replace:
            raise AcquisitionError(f"Receipt exists; use --resume: {path}")
        previous = json.loads(path.read_text(encoding="utf-8"))
        if previous.get("generated_by") != GENERATOR:
            raise AcquisitionError(f"Not this collector's generated receipt: {path}")
    payload = (json.dumps(value, indent=2, ensure_ascii=True) + "\n").encode("utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".cadlearn-receipt-", delete=False) as output:
            temporary = Path(output.name)
            output.write(payload)
        if replace:
            os.replace(temporary, path)
        else:
            os.link(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


@dataclass(frozen=True)
class Span:
    start: int
    stop: int  # Exclusive; HTTP Range uses stop - 1.

    @property
    def size(self) -> int:
        return self.stop - self.start


@dataclass(frozen=True)
class Member:
    name: str
    flags: int
    method: int
    crc32: int
    compressed_size: int
    size: int
    offset: int
    name_bytes: int
    mode: int = 0

    def span(self, archive_bytes: int = ARCHIVE_BYTES) -> Span:
        return Span(self.offset, min(archive_bytes, self.offset + 30 + self.name_bytes
                                     + LOCAL_EXTRA_LIMIT + self.compressed_size))


class RangeClient:
    def __init__(self, cache: Path, *, max_total_bytes: int, delay: float = MIN_DELAY,
                 archive_bytes: int = ARCHIVE_BYTES, opener: Callable | None = None,
                 clock: Callable = time.monotonic, sleeper: Callable = time.sleep):
        if max_total_bytes <= 0 or delay < MIN_DELAY:
            raise AcquisitionError("Positive budget and request delay >= 0.8 seconds required")
        self.cache = cache
        self.max_total_bytes = max_total_bytes
        self.delay = delay
        self.archive_bytes = archive_bytes
        self.opener = opener if opener is not None else build_opener(NoArchiveRedirect()).open
        self.clock = clock
        self.sleeper = sleeper
        self.lock = threading.Lock()
        self.last_request = float("-inf")
        self.requested_bytes = 0
        self.downloaded_bytes = 0
        self.request_count = 0
        self.cache_hits = 0

    def cache_paths(self, span: Span) -> tuple[Path, Path]:
        key = f"ranges/{span.start}-{span.stop}.bin"
        return safe_path(self.cache, key), safe_path(self.cache, key + ".json")

    def cached(self, span: Span) -> bytes | None:
        path, receipt = self.cache_paths(span)
        if not path.exists() and not receipt.exists():
            return None
        if path.is_symlink() or receipt.is_symlink() or not path.is_file() or not receipt.is_file():
            raise AcquisitionError("Incomplete or unsafe range cache; do not trust unbound bytes")
        meta = json.loads(receipt.read_text(encoding="utf-8"))
        if (meta.get("generated_by") != GENERATOR or meta.get("url") != DOWNLOAD_URL
                or meta.get("archive_bytes") != self.archive_bytes
                or meta.get("start") != span.start or meta.get("stop") != span.stop
                or path.stat().st_size != span.size):
            raise AcquisitionError("Range cache provenance/size mismatch")
        data = path.read_bytes()
        if digest(data) != meta.get("sha256"):
            raise AcquisitionError("Range cache SHA-256 mismatch")
        return data

    def _before_request(self, size: int) -> None:
        # One gate shared by all worker threads, below the published 133/min limit.
        with self.lock:
            if self.requested_bytes + size > self.max_total_bytes:
                raise AcquisitionError("Network request byte budget exhausted (retries included)")
            wait = self.delay - (self.clock() - self.last_request)
            if wait > 0:
                self.sleeper(wait)
            self.last_request = self.clock()
            self.requested_bytes += size
            self.request_count += 1

    def _retry_delay(self, value: str | None, attempt: int) -> float:
        if value:
            try:
                seconds = float(value)
            except ValueError:
                try:
                    seconds = parsedate_to_datetime(value).timestamp() - time.time()
                except (ValueError, TypeError, OverflowError):
                    seconds = 60.0
            if not math.isfinite(seconds) or seconds < 0:
                raise AcquisitionError("Invalid server backoff value")
            if seconds > 120:
                raise AcquisitionError("Server requests a longer backoff; stop rather than ignore it")
            return max(0.0, seconds)
        return min(60.0, 2.0**attempt)

    def fetch(self, span: Span) -> bytes:
        if span.start < 0 or span.stop > self.archive_bytes or not 0 < span.size <= MAX_RANGE_BYTES:
            raise AcquisitionError("Range outside archive or per-request limit")
        cached = self.cached(span)
        if cached is not None:
            with self.lock:
                self.cache_hits += 1
            return cached
        request = Request(DOWNLOAD_URL, headers={
            "Range": f"bytes={span.start}-{span.stop - 1}",
            "Accept-Encoding": "identity",
            "User-Agent": "CADLearn/0.2 bounded non-commercial research subset",
        })
        data = None
        for attempt in range(MAX_RETRIES):
            self._before_request(span.size)
            try:
                with self.opener(request, timeout=180) as response:
                    if response.status != 206:
                        raise AcquisitionError("Server ignored Range; refusing a full-archive download")
                    if urlparse(response.geturl()).hostname != "zenodo.org":
                        raise AcquisitionError("Unexpected range redirect host")
                    expected = f"bytes {span.start}-{span.stop - 1}/{self.archive_bytes}"
                    if response.headers.get("Content-Range") != expected:
                        raise AcquisitionError("Content-Range does not match the requested range")
                    if response.headers.get("Content-Length") != str(span.size):
                        raise AcquisitionError("Content-Length does not match the requested range")
                    if response.headers.get("Content-Encoding", "identity").lower() != "identity":
                        raise AcquisitionError("Compressed HTTP response invalidates byte ranges")
                    chunks = []
                    remaining = span.size
                    while remaining:
                        block = response.read(min(1024**2, remaining))
                        if not block:
                            raise AcquisitionError("Truncated range response")
                        if len(block) > remaining:
                            raise AcquisitionError("Oversized range response")
                        chunks.append(block)
                        remaining -= len(block)
                        with self.lock:
                            self.downloaded_bytes += len(block)
                    if response.read(1):
                        raise AcquisitionError("Range body exceeds Content-Length")
                    data = b"".join(chunks)
                break
            except HTTPError as error:
                if error.code not in {429, 500, 502, 503, 504} or attempt + 1 >= MAX_RETRIES:
                    raise AcquisitionError(f"Range request HTTP {error.code}") from error
                backoff = error.headers.get("Retry-After")
                if error.code == 429 and backoff is None:
                    backoff = "60"
                self.sleeper(self._retry_delay(backoff, attempt))
            except (URLError, TimeoutError, ConnectionError) as error:
                if attempt + 1 >= MAX_RETRIES:
                    raise AcquisitionError(f"Range network failure: {error.reason if isinstance(error, URLError) else error}") from error
                self.sleeper(self._retry_delay(None, attempt))
        if data is None:
            raise AcquisitionError("No verified range body received")
        path, receipt = self.cache_paths(span)
        install_original(path, data)
        record = {"generated_by": GENERATOR, "url": DOWNLOAD_URL,
                  "archive_bytes": self.archive_bytes, "start": span.start,
                  "stop": span.stop, "bytes": len(data), "sha256": digest(data)}
        write_generated_json(receipt, record, replace=receipt.exists())
        return data


def parse_directory_tail(data: bytes, archive_bytes: int) -> tuple[Span, int]:
    end = data.rfind(b"PK\x05\x06")
    if end < 0 or end + 22 > len(data):
        raise AcquisitionError("ZIP end-of-central-directory not found")
    fields = struct.unpack_from("<4s4H2LH", data, end)
    if (fields[1:3] != (0, 0) or fields[3] != fields[4]
            or end + 22 + fields[7] != len(data)):
        raise AcquisitionError("Multi-disk or malformed ZIP end record")
    count, size, offset = fields[4:7]
    if count == 65535 or size == 0xFFFFFFFF or offset == 0xFFFFFFFF:
        locator = end - 20
        if locator < 0 or data[locator:locator + 4] != b"PK\x06\x07":
            raise AcquisitionError("ZIP64 locator missing")
        _, disk, position, disks = struct.unpack_from("<4sLQL", data, locator)
        local = position - (archive_bytes - len(data))
        if disk != 0 or disks != 1 or local < 0 or local + 56 > locator:
            raise AcquisitionError("Unsupported ZIP64 end record")
        zip64 = struct.unpack_from("<4sQ2H2L4Q", data, local)
        if zip64[0] != b"PK\x06\x06" or zip64[4:6] != (0, 0) or zip64[6] != zip64[7]:
            raise AcquisitionError("Invalid ZIP64 central directory")
        count, size, offset = zip64[7:10]
    if not 0 < count <= 1_000_000 or not 0 < size <= 128 * 1024**2:
        raise AcquisitionError("Central-directory count/size safety limit exceeded")
    if offset < 0 or offset + size > archive_bytes - 22:
        raise AcquisitionError("Central directory outside archive")
    return Span(offset, offset + size), count


def _zip64_values(extra: bytes, size: int, compressed: int, offset: int) -> tuple[int, int, int]:
    cursor = 0
    while cursor + 4 <= len(extra):
        tag, length = struct.unpack_from("<HH", extra, cursor)
        cursor += 4
        payload = extra[cursor:cursor + length]
        if len(payload) != length:
            raise AcquisitionError("Malformed ZIP extra field")
        cursor += length
        if tag != 1:
            continue
        values = [size, compressed, offset]
        index = 0
        for item, value in enumerate(values):
            if value == 0xFFFFFFFF:
                if index + 8 > len(payload):
                    raise AcquisitionError("ZIP64 member value missing")
                values[item] = struct.unpack_from("<Q", payload, index)[0]
                index += 8
        return tuple(values)
    if 0xFFFFFFFF in (size, compressed, offset):
        raise AcquisitionError("ZIP64 member extra field missing")
    return size, compressed, offset


def read_directory(data: bytes, expected_count: int) -> tuple[dict[str, dict[str, Member]], list[dict]]:
    cursor = 0
    count = 0
    cases: dict[str, dict[str, Member]] = {}
    excluded = []
    while cursor + 46 <= len(data):
        fields = struct.unpack_from("<4s6H3L5H2L", data, cursor)
        if fields[0] != b"PK\x01\x02":
            raise AcquisitionError("Malformed central-directory signature")
        name_size, extra_size, comment_size = fields[10:13]
        stop = cursor + 46 + name_size + extra_size + comment_size
        if stop > len(data):
            raise AcquisitionError("Truncated central-directory entry")
        raw_name = data[cursor + 46:cursor + 46 + name_size]
        try:
            name = raw_name.decode("utf-8" if fields[3] & 0x800 else "cp437")
        except UnicodeDecodeError as error:
            raise AcquisitionError("Invalid ZIP filename encoding") from error
        count += 1
        extra = data[cursor + 46 + name_size:cursor + 46 + name_size + extra_size]
        cursor = stop
        if not name.startswith(PREFIX) or name.endswith("/"):
            continue
        relative = name[len(PREFIX):]
        match = re.fullmatch(r"([0-9]{1,8})/(.+)", relative)
        if not match:
            continue
        source_id, leaf = match.groups()
        if leaf not in JSON_ROLES and not re.fullmatch(r"objs_normalized/[0-9]{3,6}\.obj", leaf):
            continue
        if source_id != str(int(source_id)):
            raise AcquisitionError("Ambiguous padded source ID in final dataset")
        size, compressed, offset = _zip64_values(extra, fields[9], fields[8], fields[16])
        mode = (fields[15] >> 16) if fields[1] >> 8 == 3 else 0
        member = Member(name, fields[3], fields[4], fields[7], compressed, size, offset, name_size, mode)
        reason = None
        if (fields[13] != 0 or offset < 0 or offset >= ARCHIVE_BYTES
                or offset + 30 + name_size + compressed > ARCHIVE_BYTES):
            reason = "multi_disk_or_bad_offset"
        elif member.flags & (1 | 0x40 | 0x2000) or member.method not in {0, 8}:
            reason = "encrypted_or_unsupported_compression"
        elif stat.S_IFMT(mode) not in {0, stat.S_IFREG}:
            reason = "non_regular_member"
        elif not 0 < size <= MAX_MEMBER_BYTES or compressed <= 0 or size > compressed * 1000:
            reason = "member_size_or_expansion_limit"
        elif member.span().size > MAX_RANGE_BYTES or member.span().stop > ARCHIVE_BYTES:
            reason = "compressed_member_too_large"
        if reason:
            excluded.append({"source_id": source_id, "archive_member": name, "reason": reason})
            continue
        files = cases.setdefault(source_id, {})
        if leaf in files:
            raise AcquisitionError(f"Duplicate essential ZIP member: {name}")
        files[leaf] = member
    if cursor != len(data) or count != expected_count:
        raise AcquisitionError("Central-directory size/count mismatch")
    invalid_ids = {item["source_id"] for item in excluded}
    eligible = {}
    for source_id, files in cases.items():
        part_count = sum(name.startswith("objs_normalized/") for name in files)
        missing = sorted(set(JSON_ROLES) - files.keys())
        if source_id in invalid_ids or missing or not 2 <= part_count <= 20:
            excluded.append({"source_id": source_id, "reason": "incomplete_or_out_of_part_range",
                             "missing": missing, "part_count": part_count})
        else:
            eligible[source_id] = files
    return eligible, excluded


def choose_cases(cases: dict[str, dict[str, Member]], count: int) -> list[str]:
    if not 1 <= count <= len(cases):
        raise AcquisitionError(f"Requested {count} cases, only {len(cases)} eligible source IDs")
    buckets: dict[int, list[str]] = {}
    for source_id, files in cases.items():
        parts = sum(name.startswith("objs_normalized/") for name in files)
        buckets.setdefault(parts, []).append(source_id)
    for values in buckets.values():
        values.sort(key=lambda value: hashlib.sha256(("CADLearn AssemblyBench v1 " + value).encode()).hexdigest())
    chosen = []
    while len(chosen) < count:
        for parts in sorted(buckets):
            if buckets[parts] and len(chosen) < count:
                chosen.append(buckets[parts].pop())
    return chosen


def plan_ranges(members: list[Member], *, merge_gap: int = 65536) -> list[tuple[Span, list[Member]]]:
    if not 0 <= merge_gap <= 256 * 1024:
        raise AcquisitionError("Merge gap must be between zero and 256 KiB")
    groups: list[tuple[Span, list[Member]]] = []
    for member in sorted(members, key=lambda item: item.offset):
        span = member.span()
        if groups and span.start <= groups[-1][0].stop + merge_gap:
            previous, items = groups[-1]
            stop = max(previous.stop, span.stop)
            if stop - previous.start <= MAX_RANGE_BYTES:
                groups[-1] = (Span(previous.start, stop), [*items, member])
                continue
        groups.append((span, [member]))
    return groups


def extract_member(member: Member, data: bytes, range_start: int) -> bytes:
    if (member.flags & (1 | 0x40 | 0x2000) or member.method not in {0, 8}
            or stat.S_IFMT(member.mode) not in {0, stat.S_IFREG}
            or not 0 < member.size <= MAX_MEMBER_BYTES
            or not 0 < member.compressed_size <= MAX_RANGE_BYTES
            or member.size > member.compressed_size * 1000):
        raise AcquisitionError("Unsafe essential ZIP member")
    offset = member.offset - range_start
    if offset < 0 or offset + 30 > len(data):
        raise AcquisitionError("Local header outside its verified range")
    local = struct.unpack_from("<4s5H3L2H", data, offset)
    if local[0] != b"PK\x03\x04" or local[2] != member.flags or local[3] != member.method:
        raise AcquisitionError("Local ZIP header does not match central directory")
    name_size, extra_size = local[9:11]
    if name_size != member.name_bytes or extra_size > LOCAL_EXTRA_LIMIT:
        raise AcquisitionError("Local filename/extra-field length exceeds reviewed bounds")
    start = offset + 30 + name_size + extra_size
    raw_name = data[offset + 30:offset + 30 + name_size]
    name = raw_name.decode("utf-8" if member.flags & 0x800 else "cp437")
    if name != member.name:
        raise AcquisitionError("Local ZIP filename differs from central directory")
    if not member.flags & 8 and (local[6] != member.crc32 or local[7] != member.compressed_size
                               or local[8] != member.size):
        raise AcquisitionError("Local ZIP CRC/size differs from central directory")
    stop = start + member.compressed_size
    if stop > len(data):
        raise AcquisitionError("Compressed member outside downloaded range")
    payload = data[start:stop]
    if member.method == 8:
        decompressor = zlib.decompressobj(-15)
        content = decompressor.decompress(payload, member.size + 1)
        if (not decompressor.eof or decompressor.unused_data or decompressor.unconsumed_tail
                or len(content) > member.size):
            raise AcquisitionError("Invalid or expanding deflate member")
    elif member.method == 0:
        content = payload
    else:
        raise AcquisitionError("Unsupported compression method")
    if len(content) != member.size or (zlib.crc32(content) & 0xFFFFFFFF) != member.crc32:
        raise AcquisitionError("Extracted member size/CRC-32 mismatch")
    return content


def source_record(central_sha256: str, central: Span, entry_count: int, tail_sha256: str) -> dict:
    return {
        "dataset": "AssemblyBench", "version": "v1", "record_url": RECORD_URL,
        "download_url": DOWNLOAD_URL, "archive_bytes": ARCHIVE_BYTES,
        "archive_publisher_md5": ARCHIVE_MD5,
        "archive_digest_verification": "publisher_md5_not_locally_verified",
        "central_directory_sha256": central_sha256,
        "central_directory_offset": central.start, "central_directory_bytes": central.size,
        "archive_member_count": entry_count, "zip_tail_sha256": tail_sha256,
        "code_revision": "a1ed6b8b70b963fc582744ae06eaad4de5633cfa",
        "code_url": "https://github.com/merlresearch/AssemblyBench",
        "license": {
            "new_annotations": "CC-BY-SA-4.0", "upstream_code": "MIT",
            "assemblybench_code": "AGPL-3.0-or-later; not copied or executed by this collector",
            "geometry_usage": "non_commercial_research_only; upstream terms apply",
            "whole_archive_redistributed": False,
            "evidence_urls": [RECORD_URL,
                "https://github.com/AutodeskAILab/Fusion360GalleryDataset/blob/master/LICENSE.md"],
        },
        "flow_type": "publisher_algorithm_generated_simulation_trajectory",
        "manual_origin": "publisher_generated_instruction_annotations; not original manufacturer process sheets",
        "manufacturing_or_robot_execution_certified_by_cadlearn": False,
    }


def acquire_index(client: RangeClient, workers: int) -> tuple[dict, dict, list[dict]]:
    if not 1 <= workers <= 4:
        raise AcquisitionError("Use between one and four network workers")
    tail = client.fetch(Span(ARCHIVE_BYTES - 65536, ARCHIVE_BYTES))
    central, entries = parse_directory_tail(tail, ARCHIVE_BYTES)
    pieces = [Span(start, min(start + 8 * 1024**2, central.stop))
              for start in range(central.start, central.stop, 8 * 1024**2)]
    with ThreadPoolExecutor(max_workers=workers) as pool:
        bodies = list(pool.map(client.fetch, pieces))
    data = b"".join(bodies)
    cases, excluded = read_directory(data, entries)
    source = source_record(digest(data), central, entries, digest(tail))
    return source, cases, excluded


def forecast(cases: dict, chosen: list[str], groups: list, source: dict) -> dict:
    selected = [member for source_id in chosen for member in cases[source_id].values()]
    distribution = {}
    for source_id in chosen:
        count = sum(name.startswith("objs_normalized/") for name in cases[source_id])
        distribution[str(count)] = distribution.get(str(count), 0) + 1
    return {
        "generated_by": GENERATOR, "schema_version": 1, "source": source,
        "eligible_source_ids": len(cases), "selected_source_ids": chosen,
        "selected_count": len(chosen), "part_count_distribution": distribution,
        "essential_file_count": len(selected), "essential_compressed_bytes": sum(m.compressed_size for m in selected),
        "essential_uncompressed_bytes": sum(m.size for m in selected),
        "range_request_count": len(groups), "range_requested_bytes": sum(span.size for span, _ in groups),
        "overfetch_policy": "Only essential members installed; small intervening archive bytes may be read under budget",
        "selection_policy": "deterministic_sha256_order_round_robin_by_2_to_20_OBJ_instance_count",
        "deduplication": "distinct_publisher_source_ids_only; geometric_deduplication_required_downstream",
    }


def materialize(client: RangeClient, output: Path, cases: dict, chosen: list[str], groups: list,
                source: dict, selection: dict, excluded: list, *, workers: int, resume: bool,
                progress: Callable[[str], None] | None = None) -> dict:
    if not 1 <= workers <= 4:
        raise AcquisitionError("Use between one and four network workers")
    receipt_path = safe_path(output, "collection.json")
    previous = None
    if receipt_path.exists():
        if not resume:
            raise AcquisitionError("Collection receipt already exists; explicit --resume required")
        previous = json.loads(receipt_path.read_text(encoding="utf-8"))
        if (previous.get("generated_by") != GENERATOR
                or previous.get("source", {}).get("central_directory_sha256") != source["central_directory_sha256"]):
            raise AcquisitionError("Cannot resume a collection with different provenance")
        previous_ids = [case["source_id"] for case in previous.get("cases", [])]
        if len(previous_ids) != len(set(previous_ids)):
            raise AcquisitionError("Duplicate previous source IDs; refuse inflated resume count")
    files = {}
    failures = {}

    def download_group(group):
        span, members = group
        body = client.fetch(span)
        result = []
        errors = []
        for member in members:
            try:
                content = extract_member(member, body, span.start)
                relative = member.name[len(PREFIX):]
                source_id, leaf = relative.split("/", 1)
                path = f"originals/ab-{source_id}/{leaf}"
                install_original(safe_path(output, path), content)
                role = "part" if leaf.startswith("objs_normalized/") else JSON_ROLES[leaf]
                result.append({"role": role, "path": path, "archive_member": member.name,
                               "archive_offset": member.offset, "compressed_bytes": member.compressed_size,
                               "bytes": len(content), "sha256": digest(content), "crc32": member.crc32,
                               "integrity": "member_size_crc32_verified_sha256_recorded"})
            except Exception as error:
                errors.append((member.name, str(error)))
        return result, errors

    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(download_group, group): group for group in groups}
        completed = 0
        for future in as_completed(futures):
            group = futures[future]
            try:
                results, errors = future.result()
                files.update((item["archive_member"], item) for item in results)
                failures.update(errors)
            except Exception as error:
                failures.update((member.name, str(error)) for member in group[1])
            completed += 1
            if progress and (completed % 25 == 0 or completed == len(groups)):
                progress(f"Verified ranges {completed}/{len(groups)}; received {client.downloaded_bytes} bytes")
    def case_record(source_id, items):
        parts = [{"id": PurePosixPath(item["path"]).stem, "local_path": item["path"],
                  "bytes": item["bytes"], "sha256": item["sha256"], "archive_member": item["archive_member"]}
                 for item in items if item["role"] == "part"]
        return {"id": "ab-" + source_id, "source_id": source_id,
                "parts": parts, "files": items, "part_instance_count": len(parts),
                "unique_cad_definition_count": None,
                "source_url": RECORD_URL + "#assembly-" + source_id,
                "flow_type": source["flow_type"]}

    result_cases = []
    case_failures = []
    for source_id in chosen:
        expected = cases[source_id]
        missing = [member.name for member in expected.values() if member.name not in files]
        if missing:
            case_failures.append({"source_id": source_id, "id": "ab-" + source_id,
                                  "errors": [{"archive_member": name, "error": failures.get(name, "not materialized")}
                                             for name in missing]})
            continue
        items = [files[member.name] for _, member in sorted(expected.items())]
        result_cases.append(case_record(source_id, items))
    if previous:
        selected_ids = set(chosen)
        for case in previous.get("cases", []):
            if case["source_id"] not in selected_ids:
                expected = cases.get(case["source_id"])
                if expected is None or case.get("id") != "ab-" + case["source_id"]:
                    raise AcquisitionError("Previous case is not in the verified publisher directory")
                actual_members = [item["archive_member"] for item in case["files"]]
                if (len(actual_members) != len(expected)
                        or set(actual_members) != {member.name for member in expected.values()}):
                    raise AcquisitionError("Previous case member set differs from publisher directory")
                expected_by_name = {member.name: (leaf, member) for leaf, member in expected.items()}
                for item in case["files"]:
                    leaf, member = expected_by_name[item["archive_member"]]
                    expected_path = f"originals/ab-{case['source_id']}/{leaf}"
                    expected_role = "part" if leaf.startswith("objs_normalized/") else JSON_ROLES[leaf]
                    if (item.get("path") != expected_path or item.get("role") != expected_role
                            or item.get("bytes") != member.size or item.get("crc32") != member.crc32):
                        raise AcquisitionError("Previous case receipt fields differ from publisher member")
                    path = safe_path(output, item["path"])
                    if not path.is_file() or path.stat().st_size != member.size:
                        raise AcquisitionError("Changed previous original; refuse resume")
                    content = path.read_bytes()
                    if digest(content) != item["sha256"] or (zlib.crc32(content) & 0xFFFFFFFF) != member.crc32:
                        raise AcquisitionError("Changed previous original; refuse resume")
                result_cases.append(case_record(case["source_id"], case["files"]))
    receipt = {
        "generated_by": GENERATOR, "schema_version": 1,
        "updated_at": datetime.now(timezone.utc).isoformat(), "source": source,
        "selection": selection, "cases": sorted(result_cases, key=lambda case: int(case["source_id"])),
        "failures": case_failures, "excluded_archive_records": excluded,
        "summary": {"requested_cases": len(chosen), "downloaded_complete_cases": len(result_cases),
                    "failed_cases": len(case_failures), "network_requested_bytes": client.requested_bytes,
                    "network_received_bytes": client.downloaded_bytes, "network_request_count": client.request_count,
                    "verified_cache_hits": client.cache_hits,
                    "part_instance_count": sum(case["part_instance_count"] for case in result_cases),
                    "geometry_deduplication": "not_yet_evaluated"},
    }
    history = list(previous.get("acquisition_history", [])) if previous else []
    if previous:
        history.append({"updated_at": previous.get("updated_at"),
                        "source_receipt_sha256": digest(receipt_path.read_bytes()),
                        "summary": previous.get("summary"), "failures": previous.get("failures", [])})
    receipt["acquisition_history"] = history
    write_generated_json(receipt_path, receipt, replace=previous is not None)
    return receipt
