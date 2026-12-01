"""Strictly offline verification of atlas files, receipts, JSON and real previews.

No browser, network, eval, source-model execution or geometry kernel is used.
PNG checks establish a nonblank valid image, not source-geometry equivalence.
"""

from __future__ import annotations

import argparse
import base64
from collections import Counter
import hashlib
from html.parser import HTMLParser
import io
import json
import math
from pathlib import Path, PurePosixPath
import re
import sys
from urllib.parse import unquote, urlsplit
import zlib

import numpy as np
from PIL import Image


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from cadlearn.repository_paths import resolve_recorded_path

MAX_HTML_BYTES = 512 * 1024**2
MAX_JSON_BYTES = 64 * 1024**2
MAX_ENCODED_ENVELOPE_BYTES = 256 * 1024**2
MAX_UNCOMPRESSED_EMBEDDED_BYTES = 512 * 1024**2
GZIP_CHUNK_BYTES = 64 * 1024
MAX_VERTICES = 250000
MAX_TRIANGLES = 500000
MAX_PNG_BYTES = 8 * 1024**2
KICAD_REVISION = "b8b3cfdfad88ba66f21002b3de51dc6f7d55ba5a"
_SHA256 = re.compile(r"[0-9a-f]{64}\Z")
_SHA1 = re.compile(r"[0-9a-f]{40}\Z")
_URL_FIELDS = {"url", "href", "src", "link", "local_url", "report_url"}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, "Duplicate JSON key: " + key)
        result[key] = value
    return result


def _constant(value):
    raise ValueError("Non-finite JSON constant: " + value)


def _float(value):
    number = float(value)
    require(math.isfinite(number), "Non-finite JSON number")
    return number


def parse_json(text):
    return json.loads(text, object_pairs_hook=_pairs, parse_constant=_constant, parse_float=_float)


def read_json(path):
    require(path.is_file() and path.stat().st_size <= MAX_JSON_BYTES,
            "Missing or oversized JSON file: " + str(path))
    return parse_json(path.read_text(encoding="utf-8"))


def _same_json(actual, expected):
    return json.dumps(actual, sort_keys=True, allow_nan=False) == json.dumps(expected, sort_keys=True, allow_nan=False)


def _same_count(actual, expected):
    if type(expected) is int:
        return type(actual) is int and actual == expected
    if isinstance(expected, dict):
        return (isinstance(actual, dict) and set(actual) == set(expected)
                and all(type(value) is int for value in actual.values()) and actual == expected)
    return actual == expected


def _inside(path, root):
    path = Path(path).resolve()
    require(path.is_relative_to(root), "Path escapes CADLearn: " + str(path))
    return path


def _relative_file(base, name, root):
    require(isinstance(name, str) and name and "\\" not in name and "\0" not in name,
            "Unsafe recorded local path")
    relative = PurePosixPath(name)
    require(not relative.is_absolute() and ".." not in relative.parts
            and all(":" not in part for part in relative.parts), "Unsafe recorded local path: " + name)
    return _inside(base.joinpath(*relative.parts), root)


def local_url(value, origin, root, *, required=False, resource=False):
    """Resolve browser-local links once, rejecting schemes, drives and symlinks."""
    require(isinstance(value, str), "URL is not a string")
    if not value:
        require(not required, "Missing required original-file URL")
        return None
    require(not any(ord(char) < 32 or ord(char) == 127 for char in value) and "\\" not in value,
            "Unsafe URL characters: " + repr(value))
    split = urlsplit(value)
    if split.scheme in {"http", "https", "mailto"}:
        require(not required and not resource, "Original/runtime resource must be local: " + value)
        if split.scheme != "mailto":
            require(bool(split.hostname), "External URL has no hostname")
        return None
    if split.scheme == "data":
        require(not required and value.startswith("data:image/png;base64,"), "Unsupported data URL")
        check_png(value)
        return None
    require(not split.scheme and not split.netloc, "Unsafe or unsupported URL scheme: " + value)
    decoded = unquote(split.path, encoding="utf-8", errors="strict")
    require(not decoded.startswith("/") and "\\" not in decoded and "\0" not in decoded
            and all(":" not in part for part in PurePosixPath(decoded).parts),
            "Unsafe local URL path: " + value)
    require(not re.search(r"%(?:2e|2f|5c|00|3a)", decoded, flags=re.I),
            "Double-encoded unsafe local URL: " + value)
    path = _inside(origin.parent / decoded, root) if decoded else _inside(origin, root)
    require(path.is_file() if required else path.exists(), "Local link is missing: " + value)
    return path


class _Document(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=False)
        self.json_scripts = []
        self.links = []
        self.styles = []
        self.scripts = []
        self._script = None
        self._style = None
        self.has_base = False

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if tag == "base":
            self.has_base = True
        for key in ("href", "src", "poster", "action", "data"):
            if attributes.get(key):
                resource = key != "href" or tag in {"link", "script"}
                self.links.append((attributes[key], resource))
        if attributes.get("srcset"):
            for candidate in attributes["srcset"].split(","):
                self.links.append((candidate.strip().split()[0], True))
        if attributes.get("style"):
            self.styles.append(attributes["style"])
        if tag == "script":
            require(self._script is None, "Nested script element")
            self._script = [attributes, []]
        elif tag == "style":
            self._style = []

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)

    def handle_data(self, data):
        if self._script is not None:
            self._script[1].append(data)
        if self._style is not None:
            self._style.append(data)

    def handle_endtag(self, tag):
        if tag == "script" and self._script is not None:
            attrs, fragments = self._script
            text = "".join(fragments)
            if attrs.get("type", "").strip().lower() == "application/json":
                self.json_scripts.append((attrs.get("id"), text))
            else:
                self.scripts.append(text)
            self._script = None
        elif tag == "style" and self._style is not None:
            self.styles.append("".join(self._style))
            self._style = None


def document(html):
    parser = _Document()
    parser.feed(html)
    parser.close()
    require(parser._script is None, "Unclosed script element")
    require(not parser.has_base, "Offline report must not change its local URL base")
    return parser


def _inflate_gzip_payload(envelope):
    expected, expected_sha = envelope.get("uncompressed_bytes"), envelope.get("payload_sha256")
    require(_integer(expected, 1, MAX_UNCOMPRESSED_EMBEDDED_BYTES), "Invalid gzip uncompressed byte limit")
    require(isinstance(expected_sha, str) and _SHA256.fullmatch(expected_sha), "Invalid gzip payload SHA256")
    encoded = envelope.get("content")
    require(isinstance(encoded, str) and 0 < len(encoded) <= MAX_ENCODED_ENVELOPE_BYTES,
            "Gzip base64 envelope exceeds its encoded byte limit")
    compressed = base64.b64decode(encoded, validate=True)
    require(len(compressed) >= 18 and compressed.startswith(b"\x1f\x8b"), "Envelope is not a gzip stream")
    decoder = zlib.decompressobj(wbits=16 + zlib.MAX_WBITS)
    output = bytearray()
    digest = hashlib.sha256()
    limit = min(expected, MAX_UNCOMPRESSED_EMBEDDED_BYTES)
    try:
        for position in range(0, len(compressed), GZIP_CHUNK_BYTES):
            pending = compressed[position:position + GZIP_CHUNK_BYTES]
            end = position + len(pending)
            while True:
                remaining = limit - len(output)
                # max_length=0 would disable zlib's output bound. A one-byte
                # probe can consume the footer, but excess output is rejected
                # before it is appended to the bounded payload buffer.
                maximum = min(GZIP_CHUNK_BYTES, remaining) if remaining else 1
                previous_input = len(pending)
                block = decoder.decompress(pending, maximum)
                require(len(block) <= remaining, "Gzip output exceeds its declared uncompressed byte limit")
                output.extend(block)
                digest.update(block)
                tail = decoder.unconsumed_tail
                if decoder.eof:
                    require(not decoder.unused_data and not tail and end == len(compressed),
                            "Gzip contains trailing bytes or concatenated members")
                    break
                if tail:
                    require(block or len(tail) < previous_input, "Gzip decompression made no progress")
                    pending = tail
                elif len(block) == maximum:
                    pending = b""
                else:
                    break
            if decoder.eof:
                break
    except zlib.error as error:
        raise ValueError("Invalid gzip stream or CRC: " + str(error)) from error
    require(decoder.eof and not decoder.unused_data and not decoder.unconsumed_tail,
            "Gzip stream is truncated or its footer is incomplete")
    require(len(output) == expected, "Gzip uncompressed byte count mismatch")
    require(digest.hexdigest() == expected_sha, "Gzip payload SHA256 mismatch")
    payload = parse_json(output.decode("utf-8"))
    require(isinstance(payload, dict), "Decompressed atlas JSON must be an object")
    return payload


def embedded_json(parser, identifier, *, summary=None):
    blocks = [text for name, text in parser.json_scripts if name == identifier]
    require(len(blocks) == 1 and len(parser.json_scripts) == 1,
            "Expected exactly one application/json script: " + identifier)
    data = parse_json(blocks[0])
    require(isinstance(data, dict), "Embedded JSON must be an object")
    if identifier == "atlas-data":
        if data.get("encoding") == "gzip-base64":
            envelope = data
            data = _inflate_gzip_payload(envelope)
            if summary is not None:
                summary.update(embedded_encoding="gzip-base64", uncompressed_bytes=envelope["uncompressed_bytes"])
        elif summary is not None:
            summary.update(embedded_encoding="plain-json", uncompressed_bytes=len(blocks[0].encode("utf-8")))
    return data


def _walk_links(value, *, inside_links=False):
    if isinstance(value, dict):
        for key, child in value.items():
            if isinstance(child, str) and (key in _URL_FIELDS or key.endswith(("_url", "_href")) or inside_links):
                yield child
            elif key != "html":
                yield from _walk_links(child, inside_links=key == "links")
    elif isinstance(value, list):
        for child in value:
            yield from _walk_links(child, inside_links=inside_links)


def check_links(parser, payload, origin, root, seen):
    for value, resource in parser.links:
        path = local_url(value, origin, root, resource=resource)
        if path is not None:
            seen.add(str(path))
    for css in parser.styles:
        require(not re.search(r"@import\b", css, flags=re.I), "Offline report contains a CSS import")
        for value in re.findall(r"url\((.*?)\)", css, flags=re.I | re.S):
            path = local_url(value.strip().strip("\"'"), origin, root, resource=True)
            if path is not None:
                seen.add(str(path))
    for script in parser.scripts:
        require(not re.search(r"\b(?:fetch|XMLHttpRequest|WebSocket)\s*\(", script),
                "Offline report contains a runtime network request")
    for value in _walk_links(payload):
        path = local_url(value, origin, root)
        if path is not None:
            seen.add(str(path))


def _integer(value, minimum=0, maximum=None):
    return type(value) is int and value >= minimum and (maximum is None or value <= maximum)


def _rows(value, name):
    require(isinstance(value, list) and all(isinstance(row, dict) for row in value), name + " must be an object list")
    return value


def index_rows(rows, name):
    result = {}
    seen_hashes = set()
    for row in rows:
        identifier, sha = row.get("id"), row.get("sha256")
        require(isinstance(identifier, str) and identifier and identifier not in result, name + " has duplicate/missing ID")
        require(isinstance(sha, str) and _SHA256.fullmatch(sha) and sha not in seen_hashes,
                name + " has duplicate/invalid SHA256")
        result[identifier] = row
        seen_hashes.add(sha)
    return result


def _hash_file(path, size, *, git_blob=False):
    require(_integer(size, 1), "Original byte count must be a positive integer")
    require(path.is_file() and path.stat().st_size == size, "Original is missing or has a byte mismatch: " + str(path))
    sha = hashlib.sha256()
    blob = hashlib.sha1(f"blob {size}\0".encode()) if git_blob else None
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            sha.update(chunk)
            if blob is not None:
                blob.update(chunk)
    return sha.hexdigest(), blob.hexdigest() if blob is not None else None


def _bounds(value, vertices=None):
    require(isinstance(value, dict), "Mesh bounds must be an object")
    arrays = []
    for key in ("min", "max", "size"):
        row = value.get(key)
        require(isinstance(row, list) and len(row) == 3
                and all(type(number) in {int, float} and math.isfinite(number) for number in row),
                "Invalid finite bounds: " + key)
        arrays.append(np.asarray(row, dtype=np.float64))
    low, high, size = arrays
    require(np.all(high >= low) and np.array_equal(size, high - low), "Bounds size/min/max mismatch")
    if vertices is not None:
        require(np.array_equal(low, vertices.min(axis=0)) and np.array_equal(high, vertices.max(axis=0)),
                "Mesh bounds disagree with encoded vertices")


def check_mesh(mesh, geometry, receipt=None):
    require(isinstance(mesh, dict) and mesh.get("encoding") == "base64-le", "Unsupported mesh encoding")
    count, triangle_count = mesh.get("vertex_count"), mesh.get("triangle_count")
    require(_integer(count, 3, MAX_VERTICES) and _integer(triangle_count, 1, MAX_TRIANGLES), "Invalid mesh counts")
    arrays = []
    for key, rows, dtype in (("vertices", count, "<f4"), ("triangles", triangle_count, "<u4")):
        encoded = mesh.get(key)
        expected = rows * 3 * 4
        require(isinstance(encoded, str) and len(encoded) <= 4 * ((expected + 2) // 3), "Oversized/missing base64 mesh array")
        raw = base64.b64decode(encoded, validate=True)
        require(len(raw) == expected, "Mesh byte length mismatch: " + key)
        arrays.append(np.frombuffer(raw, dtype=dtype).reshape(-1, 3))
    vertices, triangles = arrays
    vertices = vertices.astype(np.float64)
    require(np.isfinite(vertices).all(), "Mesh has non-finite coordinates")
    require(int(triangles.max()) < count, "Mesh triangle index is out of bounds")
    points = vertices[triangles]
    normals = np.cross(points[:, 1] - points[:, 0], points[:, 2] - points[:, 0])
    require(np.isfinite(normals).all() and np.all(np.linalg.norm(normals, axis=1) > 0),
            "Mesh contains zero-area or non-finite display triangles")
    _bounds(mesh.get("bounds"), vertices)
    require(isinstance(geometry, dict) and _integer(geometry.get("vertices"), 3)
            and _integer(geometry.get("triangles"), 1) and geometry["vertices"] == count
            and geometry["triangles"] == triangle_count, "Geometry/display mesh counts mismatch")
    require(geometry.get("unit") in {"mm", "source units", "unknown"}, "Unknown geometry unit label")
    require(geometry.get("valid") is None or type(geometry.get("valid")) is bool, "Invalid geometry validity flag")
    if isinstance(receipt, dict) and isinstance(receipt.get("settings"), dict):
        budget = receipt["settings"].get("max_triangles")
        require(_integer(budget, 1, MAX_TRIANGLES) and triangle_count <= budget, "Mesh exceeds recorded triangle budget")


def check_png(value):
    require(isinstance(value, str) and value.startswith("data:image/png;base64,"), "Thumbnail is not an embedded PNG")
    encoded = value.split(",", 1)[1]
    require(len(encoded) <= 4 * ((MAX_PNG_BYTES + 2) // 3), "Thumbnail is oversized")
    raw = base64.b64decode(encoded, validate=True)
    require(raw.startswith(b"\x89PNG\r\n\x1a\n") and len(raw) <= MAX_PNG_BYTES, "Thumbnail has an invalid PNG signature")
    with Image.open(io.BytesIO(raw)) as image:
        require(image.format == "PNG" and 16 <= image.width <= 4096 and 16 <= image.height <= 4096
                and image.width * image.height <= 20_000_000, "Invalid thumbnail format or dimensions")
        image.verify()
    with Image.open(io.BytesIO(raw)) as image:
        extrema = image.convert("RGB").getextrema()
        require(any(low != high for low, high in extrema), "Thumbnail is blank/uniform, not a real preview")


def _formats(rows):
    return dict(Counter(row["format"] for row in rows))


def _matching(actual, expected, fields, identifier):
    for key in fields:
        require(_same_json(actual.get(key), expected.get(key)), f"{identifier}: manifest/HTML mismatch for {key}")


def check_atlas(root: Path = ROOT, output: Path | None = None, *, receipt: Path | None = None) -> dict:
    """Return a JSON-safe summary; every integrity discrepancy is a failure."""
    summary = {"status": "failed", "errors": [], "new_assets": 0, "existing_assets": 0,
               "originals_verified": 0, "git_blobs_verified": 0, "meshes_verified": 0,
               "thumbnails_verified": 0, "local_links_verified": 0, "recovery_samples": 0}
    try:
        root = Path(root).resolve()
        require(root.is_dir(), "CADLearn root is missing")
        report = _inside((root / output if output is not None else root / "reports/cad-atlas.html"), root)
        receipt_path = _inside(root / receipt if receipt is not None else report.parent / "cad-atlas-build.json", root)
        summary.update(root=str(root), report=str(report))
        require(report.is_file() and report.stat().st_size <= MAX_HTML_BYTES, "Atlas HTML is missing or oversized")
        with report.open("rb") as stream:
            raw_html = stream.read(MAX_HTML_BYTES + 1)
        require(len(raw_html) <= MAX_HTML_BYTES, "Atlas HTML exceeds its byte limit")
        actual_sha, actual_bytes = hashlib.sha256(raw_html).hexdigest(), len(raw_html)
        html = raw_html.decode("utf-8")
        del raw_html
        for marker in ("__ATLAS_DATA__", "__ATLAS_CSS__", "__ATLAS_JS__"):
            require(marker not in html, "Atlas still contains an unrendered template marker")
        parsed = document(html)
        payload = embedded_json(parsed, "atlas-data", summary=summary)
        build = read_json(receipt_path)
        require(isinstance(build, dict), "Build receipt must be an object")
        require(resolve_recorded_path(root, build.get("report")) == report,
                "Build receipt targets a different report")
        require(_integer(build.get("report_bytes"), 1) and actual_bytes == build["report_bytes"],
                "Build receipt report byte mismatch")
        require(actual_sha == build.get("report_sha256"), "Build receipt report SHA256 mismatch")
        summary.update(report_sha256=actual_sha, report_bytes=build["report_bytes"])

        collection_base = root / "datasets/cad-assets-100"
        collection = read_json(collection_base / "collection.json")
        recorded = index_rows(_rows(collection.get("assets"), "New manifest assets"), "New manifest")
        assets = _rows(payload.get("assets"), "Atlas assets")
        indexed = index_rows(assets, "Atlas")
        new = [asset for asset in assets if asset.get("source_type") != "existing"]
        old = [asset for asset in assets if asset.get("source_type") == "existing"]
        summary.update(new_assets=len(new), existing_assets=len(old), formats=_formats(assets),
                       preview_status_counts=dict(Counter(asset.get("preview_status") for asset in assets)))
        require(set(recorded) == {asset["id"] for asset in new}, "New manifest and HTML IDs/counts disagree")
        require(_integer(collection.get("target_new_assets"), 100)
                and len(new) >= collection["target_new_assets"], "New acquisition target of at least 100 is not met")
        for key, expected in (("new_assets", len(new)), ("new_unique_sha256", len(new)),
                              ("new_bytes", sum(asset["bytes"] for asset in new)),
                              ("counts_by_format", _formats(new)),
                              ("counts_by_source_type", dict(Counter(asset["source_type"] for asset in new)))):
            require(_same_count(collection.get(key), expected), "New manifest aggregate mismatch: " + key)

        from cadlearn.atlas_inventory import build_existing_assets
        expected_old, expected_assemblies, _ = build_existing_assets(root, import_legacy=False)
        old_index = index_rows(expected_old, "Existing manifests")
        require(set(old_index) == {asset["id"] for asset in old}, "Existing manifests and HTML IDs/counts disagree")
        kicad_catalog = read_json(collection_base / "kicad-catalog.json") if any(
            row.get("collection") == "kicad-open-step" for row in new) else None
        kicad_rows = {row["id"]: row for row in kicad_catalog["assets"]} if kicad_catalog else {}
        if kicad_catalog:
            require(kicad_catalog.get("commit") == KICAD_REVISION, "KiCad catalog is not the fixed reviewed revision")
        links = set()
        for asset in assets:
            identifier = asset["id"]
            require(_integer(asset.get("bytes"), 1) and isinstance(asset.get("format"), str), "Invalid original metadata: " + identifier)
            path = local_url(asset.get("local_url"), report, root, required=True)
            links.add(str(path))
            fmt = asset["format"]
            suffix = path.suffix.lower().lstrip(".")
            require(fmt == fmt.lower() and suffix in ({"step", "stp"} if fmt in {"step", "stp"} else {fmt}),
                    "Original format/suffix mismatch: " + identifier)
            if asset.get("source_type") == "existing":
                expected = old_index[identifier]
                require(asset.get("new_for_request") is False, "Existing asset is counted as new: " + identifier)
                _matching(asset, expected, ("sha256", "bytes", "format", "source_type"), identifier)
                require(path == _inside(expected["_path"], root), "Existing original URL differs from its manifest")
            else:
                expected = recorded[identifier]
                require(asset.get("source_type") in {"open_supplement", "research_mirror", "site_direct"}
                        and asset.get("new_for_request") is True and expected.get("status") == "downloaded",
                        "Invalid new/existing classification: " + identifier)
                _matching(asset, expected, ("sha256", "bytes", "format", "source_type", "collection",
                                           "source_revision", "source_path", "git_blob_sha1"), identifier)
                require(path == _relative_file(collection_base, expected["local_path"], root), "New original URL differs from its manifest")
            is_kicad = asset.get("collection") == "kicad-open-step" and asset.get("source_type") != "existing"
            sha, blob = _hash_file(path, asset["bytes"], git_blob=is_kicad)
            require(sha == asset["sha256"], "Original SHA256 mismatch: " + identifier)
            summary["originals_verified"] += 1
            if is_kicad:
                oid = expected.get("git_blob_sha1")
                require(isinstance(oid, str) and _SHA1.fullmatch(oid) and blob == oid,
                        "KiCad Git blob SHA1 mismatch: " + identifier)
                require(identifier in kicad_rows and kicad_rows[identifier].get("git_blob_sha1") == oid
                        and kicad_rows[identifier].get("expected_bytes") == asset["bytes"]
                        and kicad_rows[identifier].get("path") == expected.get("source_path")
                        and expected.get("source_revision") == KICAD_REVISION,
                        "KiCad fixed catalog/blob metadata mismatch: " + identifier)
                summary["git_blobs_verified"] += 1
            status, mesh, thumbnail = asset.get("preview_status"), asset.get("mesh"), asset.get("thumbnail")
            require(status in {"ok", "failed", "unsupported"}, "Unfinished/invalid preview status: " + identifier)
            if status != "ok":
                require(mesh is None and thumbnail is None, "Failed/unsupported asset contains substitute preview data: " + identifier)
            else:
                require(thumbnail is not None, "Successful preview has no thumbnail: " + identifier)
                if mesh is None:
                    require(fmt in {"pdf", "dxf"}, "Successful 3D preview is missing its real mesh: " + identifier)
                else:
                    check_mesh(mesh, asset.get("geometry"), asset.get("preview_receipt"))
                    require(fmt not in {"pdf", "dxf", "dwg", "zip"}, "Drawing/archive is being presented as a 3D mesh")
                    if fmt in {"obj", "off", "stl"}:
                        require(asset["geometry"]["unit"] in {"unknown", "source units"}, "Mesh source units are falsely marked mm")
                    display_sha = hashlib.sha256((mesh["vertices"] + mesh["triangles"]).encode("ascii")).hexdigest()
                    require(asset.get("display_mesh_sha256") == display_sha, "Display mesh SHA256 mismatch: " + identifier)
                    summary["meshes_verified"] += 1
            if thumbnail is not None:
                check_png(thumbnail)
                summary["thumbnails_verified"] += 1

        meta = payload.get("meta")
        require(isinstance(meta, dict) and _same_json(build.get("meta"), meta) and build.get("built_at") == meta.get("built_at"),
                "Build receipt and HTML metadata differ")
        source_counts = Counter(asset["source_type"] for asset in new)
        computed = {
            "target_new_assets": collection["target_new_assets"], "new_assets": len(new),
            "new_unique_sha256": len(new), "existing_assets": len(old),
            "site_direct_assets": source_counts["site_direct"], "research_mirror_assets": source_counts["research_mirror"],
            "open_supplement_assets": source_counts["open_supplement"],
            "preview_assets": sum(asset.get("preview_status") == "ok" for asset in assets),
            "interactive_models": summary["meshes_verified"],
            "new_model_previews": sum(asset.get("mesh") is not None for asset in new), "formats": _formats(assets),
        }
        for key, expected in computed.items():
            require(_same_count(meta.get(key), expected), "HTML aggregate count mismatch: " + key)
        for key, expected in (("new_formats", _formats(new)), ("existing_formats", _formats(old)),
                              ("preview_status_counts", summary["preview_status_counts"])):
            if key in meta:
                require(_same_count(meta[key], expected), "HTML aggregate count mismatch: " + key)
        inputs = index_rows(_rows(build.get("inputs"), "Build receipt inputs"), "Build receipt")
        require(set(inputs) == set(indexed), "Build receipt inputs and HTML IDs/counts disagree")
        for identifier, asset in indexed.items():
            _matching(inputs[identifier], asset, ("sha256", "source_type", "preview_status", "warnings"), identifier)
            require(type(inputs[identifier].get("mesh")) is bool and inputs[identifier]["mesh"] == (asset.get("mesh") is not None),
                    "Build receipt mesh flag mismatch: " + identifier)

        assemblies = _rows(payload.get("assemblies"), "Assemblies")
        require(_integer(build.get("assembly_count")) and build["assembly_count"] == len(assemblies), "Assembly receipt count mismatch")
        require({case.get("id") for case in assemblies} == {case.get("id") for case in expected_assemblies}
                and len(assemblies) == len(expected_assemblies), "Assembly manifests and HTML groups disagree")
        for case in assemblies:
            expected = next(row for row in expected_assemblies if row.get("id") == case.get("id"))
            _matching(case, expected, ("primary_asset_id", "part_asset_ids", "component_asset_ids", "reference_asset_ids",
                                       "archive_asset_ids", "related_asset_ids", "related_files", "file_count", "step_count",
                                       "expected_file_count", "role_counts"), str(case.get("id")))
            for key, value in case.items():
                if key.endswith("_asset_ids"):
                    require(isinstance(value, list) and all(identifier in indexed for identifier in value), "Assembly refers to a missing asset")
            require(case.get("primary_asset_id") is None or case["primary_asset_id"] in indexed, "Assembly primary asset is missing")

        from cadlearn.sequence_inventory import sequence_links, author_links
        expected_sequences, expected_author = sequence_links(root), author_links(root)
        require(_same_json(payload.get("sequence_collection"), expected_sequences),
                "Atlas sequence collection differs from its verified index")
        require(_same_json(payload.get("author_manual_collection"), expected_author),
                "Atlas author manual collection differs from its source receipt")
        if expected_sequences:
            summary["source_trajectory_assemblies"] = expected_sequences["summary"]["assembly_count"]
        if expected_author:
            summary["author_manual_products"] = expected_author["product_count"]

        recovery = payload.get("recovery")
        require(isinstance(recovery, dict), "Missing recovery section")
        recovery_path = _inside(root / "reports/step-recovery-10.html", root)
        require(recovery_path.is_file(), "Existing recovery report is missing")
        recovery_html = recovery_path.read_text(encoding="utf-8")
        require(recovery.get("html") == recovery_html, "Embedded recovery HTML differs from the existing frozen report")
        require(local_url(recovery.get("report_url"), report, root, required=True) == recovery_path, "Recovery URL targets a different report")
        recovery_document = document(recovery_html)
        recovery_data = embedded_json(recovery_document, "report-data")
        samples = _rows(recovery_data.get("samples"), "Recovery samples")
        require(_integer(recovery.get("count")) and recovery["count"] == len(samples), "Recovery count differs from the original report")
        summary["recovery_samples"] = len(samples)
        check_links(parsed, payload, report, root, links)
        check_links(recovery_document, recovery_data, recovery_path, root, links)
        summary["local_links_verified"] = len(links)
        summary["status"] = "ok"
    except Exception as error:
        summary["errors"].append({"type": type(error).__name__, "message": str(error)[:1000]})
    return summary


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--output", "--report", dest="output", type=Path,
                        help="Atlas HTML to check; defaults to ROOT/reports/cad-atlas.html")
    parser.add_argument("--receipt", type=Path, help="Build receipt; defaults to the report directory's cad-atlas-build.json")
    args = parser.parse_args(argv)
    summary = check_atlas(args.root, args.output, receipt=args.receipt)
    print(json.dumps(summary, ensure_ascii=False, allow_nan=False, indent=2))
    return 0 if summary["status"] == "ok" else 1


if __name__ == "__main__":
    raise SystemExit(main())
