"""Index existing CAD controls without downloading or executing source programs.

Only frozen metadata, STEP/data files, and explicitly SHA-bound QA images are
read. Legacy originals are installed as independent verified copies. No geometry
kernel runs here: the atlas builder supplies isolated, bounded previews later.
"""

from __future__ import annotations

import base64
from collections import Counter, defaultdict
from functools import lru_cache
import hashlib
import importlib.util
import io
import json
import math
import os
from pathlib import Path, PurePosixPath
import re
import tempfile
from typing import Any
from urllib.parse import quote


_SHA = re.compile(r"[0-9a-f]{64}\Z")
_FORMATS = {"step", "stp", "stl", "obj", "off", "pdf", "dxf", "dwg", "zip"}
_COLLECTION = "assemblies-public-10"
_RECOVERY = "step-recovery-10"
_LEGACY = "legacy-local"
_XCAF_COUNT_FIELDS = ("assembly_definition_count", "leaf_definition_count", "geometric_leaf_definition_count",
                      "leaf_occurrence_count", "external_reference_count", "unresolved_external_reference_count",
                      "unconfirmed_external_reference_count")


def _digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _safe(base: Path, name: Any) -> Path:
    if not isinstance(name, str) or not name or "\0" in name or "\\" in name:
        raise ValueError("Unsafe relative data path")
    relative = PurePosixPath(name)
    if (not relative.parts or relative.is_absolute() or ".." in relative.parts
            or any(":" in part for part in relative.parts)):
        raise ValueError(f"Unsafe relative data path: {name!r}")
    path = base.joinpath(*relative.parts)
    if not path.resolve().is_relative_to(base.resolve()):
        raise ValueError(f"Data path escapes its collection: {name!r}")
    return path


def _reject_constant(value: str) -> None:
    raise ValueError(f"Non-finite JSON constant: {value}")


def _read_json(path: Path, default: Any = None) -> Any:
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"), parse_constant=_reject_constant)


def _notes(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value] if value.strip() else []
    if isinstance(value, list):
        return [note for item in value for note in _notes(item)]
    if isinstance(value, dict) and value:
        return [json.dumps(value, ensure_ascii=True, sort_keys=True)]
    return []


def _unique(values: list[Any]) -> list[Any]:
    result, seen = [], set()
    for value in values:
        key = json.dumps(value, sort_keys=True, ensure_ascii=True)
        if key not in seen:
            seen.add(key)
            result.append(value)
    return result


def _format(value: Any, path: Path) -> str:
    name = str(value or path.suffix.lstrip(".")).lower().lstrip(".")
    if name not in _FORMATS:
        raise ValueError(f"Unrecognized existing data format: {name!r}")
    if path.suffix.lower().lstrip(".") not in {name, "stp" if name == "step" else name,
                                              "step" if name == "stp" else name}:
        raise ValueError("Recorded format disagrees with the data suffix")
    return "step" if name == "stp" else name


def _verify(path: Path, record: dict) -> tuple[str, int]:
    sha, size = record.get("sha256"), record.get("bytes")
    if not isinstance(sha, str) or not _SHA.fullmatch(sha):
        raise ValueError("A complete recorded SHA-256 is required")
    if type(size) is not int or size <= 0:
        raise ValueError("A positive recorded byte count is required")
    if not path.is_file() or path.stat().st_size != size:
        raise ValueError(f"Existing file is missing or has a size mismatch: {path}")
    if _digest(path) != sha:
        raise ValueError(f"Existing file has a SHA-256 mismatch: {path}")
    return sha, size


@lru_cache(maxsize=1)
def _copy_helper():
    path = Path(__file__).resolve().parents[2] / "tools/collect_assembly_sources.py"
    spec = importlib.util.spec_from_file_location("cadlearn_atlas_collection", path)
    if spec is None or spec.loader is None:
        raise RuntimeError("The checked-in verified-copy helper is unavailable")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.link_verified


def _copy_verified(source: Path, destination: Path, sha: str) -> None:
    _copy_helper()(source, destination, sha)


def _url(root: Path, path: Path) -> str:
    relative = path.resolve().relative_to(root.resolve()).as_posix()
    return quote("../" + relative, safe="/")


def _integer(value: Any) -> int | None:
    return value if type(value) is int and value >= 0 else None


def _geometry(report: Any) -> dict | None:
    if not isinstance(report, dict) or not report:
        return None
    valid = report.get("valid")
    if type(valid) is not bool:
        valid = report.get("shape_valid") if report.get("shape_validity_tested") is True else None
    if type(valid) is not bool:
        valid = None
    unit, bounds = "unknown", None
    mm = report.get("bounds_mm") or report.get("bbox_mm")
    if isinstance(mm, dict) and (report.get("output_length_unit") == "mm"
                                or report.get("import_length_unit") == "mm"):
        low, high = mm.get("min"), mm.get("max")
        if (isinstance(low, list) and isinstance(high, list) and len(low) == len(high) == 3
                and all(type(v) in {int, float} and math.isfinite(v) for v in low + high)
                and all(b >= a for a, b in zip(low, high))):
            bounds = {"min": low, "max": high, "size": [b - a for a, b in zip(low, high)]}
            unit = "mm"
    return {"valid": valid, "solids": _integer(report.get("solids")),
            "faces": _integer(report.get("faces")), "bounds": bounds, "unit": unit,
            "vertices": 0, "triangles": 0}


def _bound_report(report: Any, sha: str, warnings: list[str]) -> dict:
    if not isinstance(report, dict) or not report:
        return {}
    if report.get("sha256") != sha:
        warnings.append("Frozen validation does not match this file's SHA-256; its geometry was not reused.")
        return {}
    return report


def _assembly_validation(base: Path, report: Any, sha: str, warnings: list[str]) -> dict:
    report = dict(_bound_report(report, sha, warnings))
    if not report:
        return {}
    external_count = _integer(report.get("external_reference_count"))
    if external_count is None and report.get("external_resolution_status") == "no_external_references":
        external_count = 0
    if external_count is None and report.get("inventory_path"):
        try:
            detail = _read_json(_safe(base / "validation", report["inventory_path"]), {})
            detail = _bound_report(detail, sha, warnings)
            references = detail.get("external_references")
            external_count = _integer(detail.get("external_reference_count"))
            if external_count is None and isinstance(references, list):
                external_count = len(references)
            for key in _XCAF_COUNT_FIELDS + ("external_resolution_status",):
                if key not in report and key in detail:
                    report[key] = detail[key]
        except (OSError, ValueError) as error:
            warnings.append("Per-file frozen external-reference evidence could not be used: " + str(error))
    if external_count is not None:
        report["external_reference_count"] = external_count
    return report


def _xcaf_stats(report: dict) -> dict | None:
    if not report:
        return None
    stats = {key: _integer(report.get(key)) for key in _XCAF_COUNT_FIELDS}
    stats["external_resolution_status"] = report.get("external_resolution_status")
    stats["counting_scope"] = "XCAF definitions/occurrences, not independent source-part counts"
    return stats


def _external_hint(path: Path) -> bool:
    # Flattening an external-reference STEP would silently lose its neighbours.
    markers = (b"EXTERNAL_SOURCE", b"EXTERNALLY_DEFINED_ITEM", b"DOCUMENT_FILE")
    tail = b""
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            block = (tail + chunk).upper()
            if any(marker in block for marker in markers):
                return True
            tail = block[-64:]
    return False


def _png_thumbnail(base: Path, record: dict, sha: str) -> tuple[str | None, dict | None]:
    if (record.get("input_sha256") or record.get("sha256")) != sha:
        return None, None
    name = record.get("thumbnail_path") or record.get("preview_path") or record.get("path")
    if not name:
        return None, None
    path = _safe(base, name)
    if path.suffix.lower() != ".png" or not path.is_file() or path.stat().st_size > 8 * 1024**2:
        return None, None
    png_sha = _digest(path)
    if record.get("png_sha256") and record["png_sha256"] != png_sha:
        raise ValueError("SHA-bound QA image has changed")
    from PIL import Image

    with Image.open(path) as image:
        if image.format != "PNG" or image.width * image.height > 20_000_000:
            raise ValueError("QA PNG exceeds thumbnail safety limits")
        image.thumbnail((320, 224))
        image = image.convert("RGB")
        stream = io.BytesIO()
        image.save(stream, format="PNG", optimize=True)
    return ("data:image/png;base64," + base64.b64encode(stream.getvalue()).decode("ascii"),
            {"input_sha256": sha, "png_sha256": png_sha, "source_path": name})


class _Index:
    def __init__(self, root: Path):
        self.root = root
        self.assets: dict[str, dict] = {}
        self.assemblies: list[dict] = []
        self.knowledge: list[dict] = []
        self.verified_records = 0

    def note(self, identifier: str, title: str, body: str, **extra: Any) -> None:
        self.knowledge.append({"id": identifier, "label": "EXISTING DATA", "title": title,
                               "body": body, **extra})

    def add(self, path: Path, record: dict, *, priority: int = 2, xcaf: bool = False,
            geometry: dict | None = None, xcaf_stats: dict | None = None, warnings: list[str] | None = None) -> dict:
        sha, size = _verify(path, record)
        file_format = _format(record.get("format"), path)
        collection, label = record["collection"], record["collection_label"]
        warning_list = _unique(_notes(record.get("warnings")) + (warnings or []))
        asset = {key: record.get(key) for key in (
            "title", "category", "source_site", "source_url", "download_url", "license_label",
            "rights_status", "license_evidence_url", "source_role", "recovery_sample_id", "recovery_role")}
        asset.update({"collection": collection, "collection_label": label,
                      "collections": [{"id": collection, "label": label}],
                      "collection_labels": [label], "source_type": "existing", "new_for_request": False,
                      "local_url": _url(self.root, path), "format": file_format, "bytes": size,
                      "sha256": sha, "preview_status": "pending", "thumbnail": None,
                      "warnings": warning_list, "geometry": geometry, "mesh": None, "xcaf_stats": xcaf_stats,
                      "source_roles": _notes(record.get("source_role")), "assembly_roles": {},
                      "_path": str(path.resolve()), "_xcaf": xcaf, "_preview_priority": priority,
                      "_dependencies": [], "_source_paths": [str(path.resolve())],
                      "_external_resolution_status": (xcaf_stats or {}).get("external_resolution_status", "unknown")})
        origin = {"collection": collection, "collection_label": label, "sha256": sha, "bytes": size,
                  "source_path": record.get("source_path") or record.get("source_raw_file"),
                  "source_role": record.get("source_role"), "source_url": record.get("source_url"),
                  "download_url": record.get("download_url"), "verification": "sha256_and_size_verified"}
        inherited = record.get("provenance")
        asset["provenance"] = _unique(([v for v in inherited if isinstance(v, dict)]
                                      if isinstance(inherited, list) else []) + [origin])
        if record.get("case_id"):
            asset["assembly_roles"][record["case_id"]] = _notes(record.get("source_role"))
        self.verified_records += 1
        current = self.assets.get(sha)
        if current is None:
            self.assets[sha] = asset
        else:
            combined = {key: _unique(current[key] + asset[key]) for key in
                        ("collections", "collection_labels", "warnings", "provenance", "source_roles", "_source_paths")}
            roles = {key: list(value) for key, value in current["assembly_roles"].items()}
            for case, value in asset["assembly_roles"].items():
                roles[case] = _unique(roles.get(case, []) + value)
            if (priority, not xcaf) < (current["_preview_priority"], not current["_xcaf"]):
                replacement = dict(asset)
                replacement["_dependencies"] = current["_dependencies"]
                current.clear()
                current.update(replacement)
            elif current["geometry"] is None:
                current["geometry"] = geometry
            current.update(combined)
            current["assembly_roles"] = roles
        return asset

    def finish(self) -> tuple[list[dict], list[dict], list[dict]]:
        prefixes = Counter(sha[:16] for sha in self.assets)
        ids = {sha: "existing-" + (sha[:16] if prefixes[sha[:16]] == 1 else sha) for sha in self.assets}
        for sha, asset in self.assets.items():
            asset["id"] = ids[sha]
            asset["_dependencies"] = sorted(_unique(asset["_dependencies"]), key=lambda v: (v["path"], v["sha256"]))
        for case in self.assemblies:
            case["primary_asset_id"] = ids.get(case.pop("_primary_sha"))
            for role, shas in case.pop("_role_shas").items():
                case[role + "_asset_ids"] = _unique([ids[sha] for sha in shas if sha in ids])
            case["related_asset_ids"] = _unique([ids[row["sha256"]] for row in case["related_files"]])
            for row in case["related_files"]:
                row["asset_id"] = ids[row.pop("sha256")]
        assets = sorted(self.assets.values(), key=lambda v: (v["_preview_priority"], v["title"] or "", v["id"]))
        self.note("existing-index-boundary", "Existing collection counting boundary",
                  f"{self.verified_records} verified source-file records become {len(assets)} distinct SHA-256 assets. "
                  "All are existing controls, never new downloads. Collection labels, source roles, and provenance "
                  "are preserved across duplicates. Readability, shape validity, part registration, and assembly "
                  "feasibility are separate claims.", stats={"verified_source_records": self.verified_records,
                  "unique_existing_assets": len(assets), "deduplicated_records": self.verified_records - len(assets)})
        return assets, self.assemblies, self.knowledge


def _assemblies(index: _Index) -> None:
    base = _safe(index.root, "datasets/" + _COLLECTION)
    catalog = _read_json(_safe(base, "catalog.json"), {})
    collection = _read_json(_safe(base, "collection.json"), {})
    if not catalog or not collection:
        index.note("existing-assemblies-missing", "Existing assembly collection unavailable",
                   "No materialized catalog/collection pair was found; no assembly files were invented.")
        return
    cases = {case["id"]: case for case in catalog.get("cases", []) if isinstance(case, dict) and case.get("id")}
    grouped: dict[str, list[dict]] = defaultdict(list)
    for record in collection.get("files", []):
        if isinstance(record, dict):
            grouped[record.get("case_id", "")].append(record)
    for case_id, case in cases.items():
        warnings = ["Source-file association only: no part registration or feasible assembly sequence has been solved.",
                    "XCAF product definitions and occurrences are not independently downloadable part counts."]
        warnings.extend(_notes(case.get("notes")))
        warnings.extend(_notes(case.get("coverage")))
        validated = _read_json(_safe(base, "validation/" + case_id + "/inventory.json"), {})
        validation_by_path = {row.get("local_path"): row for row in validated.get("files", []) if isinstance(row, dict)}
        rows, primary_sha, roles = [], None, defaultdict(list)
        primary_validation = {}
        for source in grouped.get(case_id, []):
            try:
                if source.get("status") != "materialized":
                    raise ValueError("Source file is not marked materialized")
                path = _safe(base, source["local_path"])
                role = source.get("role", "reference")
                is_primary = source.get("local_path") == "originals/" + case_id + "/" + case.get("assembly_path", "")
                asset_warnings = ["Existing assembly source; not a new acquisition."]
                meta = _assembly_validation(base, validation_by_path.get(source["local_path"], {}),
                                            source.get("sha256"), asset_warnings)
                if role in {"component", "reference"}:
                    asset_warnings.append(f"Publisher role is {role!r}, not a confirmed independent part.")
                if meta.get("invalid_geometric_definition_count"):
                    asset_warnings.append(f"Frozen audit found {meta['invalid_geometric_definition_count']} invalid BRep definitions.")
                if meta.get("external_resolution_status") not in {None, "no_external_references", "resolved"}:
                    asset_warnings.append("External STEP geometry resolution was not fully confirmed: " + meta["external_resolution_status"])
                license_url = case.get("license_url")
                if not license_url and case.get("license_path") and case.get("repo") and case.get("commit"):
                    license_url = (f"https://github.com/{case['repo']}/blob/{case['commit']}/"
                                   + quote(case["license_path"], safe="/"))
                record = {**source, "collection": _COLLECTION, "collection_label": "Existing public assembly sources",
                          "title": (case.get("title") if is_primary else Path(source["local_path"]).name),
                          "category": "assembly" if is_primary else role, "source_role": role, "case_id": case_id,
                          "source_site": "GitHub / " + str(case.get("repo", "existing assembly")),
                          "source_url": case.get("source_url"), "license_label": case.get("license", "unverified"),
                          "rights_status": case.get("training_permission", "unverified"), "license_evidence_url": license_url}
                candidate = index.add(path, record, priority=0 if is_primary else 2,
                                      xcaf=role == "assembly" or (_integer(meta.get("external_reference_count")) or 0) > 0,
                                      xcaf_stats=_xcaf_stats(meta), warnings=asset_warnings)
                rows.append({"sha256": candidate["sha256"], "role": role, "source_path": source.get("source_path"),
                             "local_url": candidate["local_url"], "path": candidate["_path"], "format": candidate["format"],
                             "is_primary": is_primary})
                if is_primary:
                    primary_sha, primary_validation = candidate["sha256"], meta
                else:
                    roles[role].append(candidate["sha256"])
            except (OSError, ValueError, KeyError) as error:
                warnings.append(f"Unverified source file omitted: {source.get('local_path')}: {error}")
        dependencies = [{"path": row["path"], "sha256": row["sha256"]} for row in rows if row["format"] == "step"]
        for row in rows:
            asset = index.assets[row["sha256"]]
            if asset["_xcaf"]:
                asset["_dependencies"].extend(dep for dep in dependencies if dep["path"] != asset["_path"])
        if primary_sha is None:
            warnings.append("Primary assembly is missing or its hash/size could not be verified.")
        if primary_validation.get("external_resolution_status") not in {None, "no_external_references", "resolved"}:
            warnings.append("Primary external geometry remains unconfirmed; an imported partial shape is not complete assembly evidence.")
        role_counts = dict(Counter(row["role"] for row in rows))
        xcaf = _xcaf_stats(primary_validation) or {}
        index.assemblies.append({"id": case_id, "title": case.get("title", case_id), "domain": case.get("domain", "unknown"),
                                 "description": "Same-group publisher files retain assembly/part/component/reference/archive roles; "
                                                "association does not establish complete part coverage or an executable assembly process.",
                                 "_primary_sha": primary_sha,
                                 "_role_shas": {role: roles.get(role, []) for role in ("part", "component", "reference", "archive")},
                                 "related_files": [{key: value for key, value in row.items()
                                                    if key not in {"path", "format", "is_primary"}}
                                                   for row in rows if not row["is_primary"]],
                                 "file_count": len(rows), "step_count": sum(row["format"] == "step" for row in rows),
                                 "expected_file_count": len(grouped.get(case_id, [])), "role_counts": role_counts,
                                 "validation_status_counts": validated.get("status_counts", {}),
                                 "files_with_invalid_brep": validated.get("files_with_invalid_brep"), "xcaf_stats": xcaf,
                                 "warnings": _unique(warnings), "source_url": case.get("source_url"),
                                 "readme_url": case.get("readme_url") or (_url(index.root, base / "README.md") if (base / "README.md").is_file() else None)})
    index.note("existing-assemblies", "Existing assembly source-file boundary",
               f"{len(index.assemblies)} catalog groups were indexed. Parts, components, references, and archives are distinct "
               "roles. Frozen XCAF counts describe definitions/occurrences, not part-to-assembly matching or a recovered process.",
               link=_url(index.root, base / "collection.json"),
               stats={"groups": len(index.assemblies), "materialized_file_records": sum(case["file_count"] for case in index.assemblies),
                      "step_file_records": sum(case["step_count"] for case in index.assemblies)})


def _recovery(index: _Index) -> None:
    base = _safe(index.root, "experiments/" + _RECOVERY)
    manifest = _read_json(_safe(base, "inputs/manifest.json"), {})
    if not manifest:
        index.note("existing-recovery-missing", "Recovery controls unavailable", "No frozen recovery-input manifest was found.")
        return
    dataset = manifest.get("dataset", {})
    freeze = _read_json(_safe(base, "outputs/frozen/freeze.json"), {})
    frozen = {row["id"]: row for row in freeze.get("programs", []) if isinstance(row, dict) and row.get("id")}
    count, problems = Counter(), []
    for sample in manifest.get("samples", []):
        try:
            sample_id = sample["id"]
            output = _safe(base, "outputs/" + sample_id)
            validation = _read_json(_safe(output, "validation.json"), {})
            for role, report_name in (("original", "original-inspection.json"), ("rebuilt", "rebuilt-inspection.json")):
                report = _read_json(_safe(output, report_name), {})
                if role == "original":
                    path = _safe(base, sample["input_step"])
                    sha, size = sample["input_sha256"], sample["input_bytes"]
                else:
                    artifacts = validation.get("artifacts", {})
                    path = _safe(base, artifacts.get("step", "outputs/" + sample_id + "/reconstructed.step"))
                    sha = artifacts.get("step_sha256") or report.get("sha256")
                    size = report.get("size_bytes") if report.get("sha256") == sha else path.stat().st_size
                warnings = ["Existing synthetic STEP recovery control, not a manufacturer download.",
                            "Geometry equivalence does not recover a unique original feature history or manufacturing approval."]
                bound = _bound_report(report, sha, warnings)
                if role == "rebuilt":
                    recorded = validation.get("frozen_program", {})
                    program_sha = recorded.get("program_sha256")
                    if (not isinstance(program_sha, str) or not _SHA.fullmatch(program_sha)
                            or not frozen.get(sample_id) or program_sha != frozen[sample_id].get("program_sha256")):
                        warnings.append("Frozen program metadata could not be bound; no program source was opened to infer it.")
                    if any(value is False for value in validation.get("source_integrity", {}).values()):
                        warnings.append("Frozen evaluation reported changed source/input integrity; this is not a confirmed frozen recovery result.")
                record = {"sha256": sha, "bytes": size, "format": "step", "collection": _RECOVERY,
                          "collection_label": "Existing STEP recovery controls", "title": sample.get("title", sample_id) + " / " + role,
                          "category": "recovery-" + role, "source_role": "recovery-" + role,
                          "recovery_sample_id": sample_id, "recovery_role": role, "source_path": str(path.relative_to(base)),
                          "source_site": dataset.get("name", "existing recovery experiment"), "source_url": dataset.get("url"),
                          "download_url": None, "license_label": dataset.get("declared_license", "unverified"),
                          "rights_status": "publisher_declaration_only", "license_evidence_url": dataset.get("url")}
                index.add(path, record, priority=1, geometry=_geometry(bound), warnings=warnings)
                count[role] += 1
        except (OSError, ValueError, KeyError) as error:
            problems.append(f"Recovery control omitted: {sample.get('id')}: {error}")
    index.note("existing-recovery", "Frozen STEP recovery controls",
               f"{count['original']} original and {count['rebuilt']} rebuilt STEP files were verified from existing artifacts. "
               + str(dataset.get("provenance_scope", "")) + ("\n" + "\n".join(problems) if problems else ""),
               link=_url(index.root, index.root / "reports/step-recovery-10.html")
               if (index.root / "reports/step-recovery-10.html").is_file() else None,
               stats={"original_records": count["original"], "rebuilt_records": count["rebuilt"], "issues": len(problems)})


def _qa_bindings(base: Path) -> dict[str, dict]:
    result = {}
    for name in ("qa/manifest.json", "qa/index.json"):
        value = _read_json(_safe(base, name), {})
        if isinstance(value, list):
            rows = value
        elif isinstance(value, dict):
            rows = value.get("files", value.get("images", []))
            if not rows:
                rows = [{"sha256": sha, "path": path} for sha, path in value.items()
                        if isinstance(sha, str) and _SHA.fullmatch(sha) and isinstance(path, str)]
        else:
            rows = []
        for row in rows:
            if isinstance(row, dict):
                sha = row.get("input_sha256") or row.get("sha256")
                if isinstance(sha, str) and _SHA.fullmatch(sha):
                    result[sha] = row
    return result


def _snapshot(index: _Index, files: list[dict], stats: dict, source_sha: str) -> None:
    target = _safe(index.root, "datasets/legacy-local/collection.json")
    value = {"schema_version": 1, "generator": "cadlearn.atlas_inventory", "source_inventory_sha256": source_sha,
             "origin_policy": "Existing verified independent local copies; not new downloads", "stats": stats, "files": files}
    encoded = json.dumps(value, ensure_ascii=True, indent=2, sort_keys=True, allow_nan=False) + "\n"
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        if target.read_text(encoding="utf-8") != encoded:
            index.note("existing-snapshot-preserved", "Existing offline snapshot preserved",
                       "The offline snapshot already exists with different contents and was not overwritten. "
                       "Current atlas results were independently verified from the source inventory.")
        return
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=target.parent, mode="w", encoding="utf-8",
                                         prefix=".cadlearn-atlas-", delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(encoded)
        try:
            os.link(temporary, target)
        except FileExistsError:
            index.note("existing-snapshot-race", "Concurrent snapshot preserved", "Another writer created the snapshot; it was not replaced.")
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _legacy(index: _Index, import_legacy: bool) -> None:
    copied = _safe(index.root, "datasets/legacy-local/collection.json")
    source = _safe(index.root.parent, "cad_corpus") if import_legacy else None
    inventory_path = _safe(source, "inventory.jsonl") if source is not None else None
    from_source = inventory_path is not None and inventory_path.is_file()
    problems, records = [], []
    if from_source:
        with inventory_path.open("r", encoding="utf-8") as stream:
            for number, line in enumerate(stream, 1):
                if not line.strip():
                    continue
                try:
                    row = json.loads(line, parse_constant=_reject_constant)
                    if not isinstance(row, dict):
                        raise ValueError("Inventory row is not an object")
                    records.append(row)
                except (ValueError, json.JSONDecodeError) as error:
                    problems.append(f"Inventory line {number}: {error}")
        bindings = _qa_bindings(source)
    elif copied.is_file():
        snapshot = _read_json(copied, {})
        if snapshot.get("generator") != "cadlearn.atlas_inventory":
            index.note("existing-legacy-untrusted", "Unrecognized offline legacy snapshot",
                       "The snapshot was not produced by this inventory generator; it was not used.")
            return
        records = snapshot.get("files", [])
        bindings = {}
    else:
        index.note("existing-legacy-missing", "Parent legacy corpus unavailable" if import_legacy else "Legacy import disabled",
                   "No verified offline legacy snapshot was indexed. No placeholder count or invented files were added.",
                   stats={"inventory_records": 0, "verified_file_records": 0, "unique_sha256": 0})
        return
    snapshot_files, counts, sha_set = [], Counter(), set()
    thumbnail_count = 0
    for row in records:
        try:
            if from_source:
                path = _safe(source, row["raw_file"])
                sha, size = _verify(path, row)
                file_format = _format(row.get("format"), path)
                local = _safe(index.root, f"datasets/legacy-local/originals/{sha}.{file_format}")
                _copy_verified(path, local, sha)
                warnings = ["Existing parent-workspace asset, not a new download."]
                for key in ("pairing_note", "reality_note", "training_permission", "dataset_status"):
                    warnings.extend(_notes(row.get(key)))
                report = _bound_report(row.get("step_validation"), sha, warnings)
                geo = _geometry(report) if file_format == "step" else None
                thumbnail, proof = None, None
                if file_format in {"pdf", "dxf"}:
                    qa = bindings.get(sha) or row.get("drawing_validation") or {}
                    try:
                        thumbnail, proof = _png_thumbnail(source, qa, sha)
                    except (OSError, ValueError) as error:
                        warnings.append("SHA-bound QA thumbnail was not reused: " + str(error))
                blocked = file_format == "step" and _external_hint(local)
                if blocked:
                    geo = None
                    warnings.append("Legacy STEP declares external sources, but neighbours were not imported as a verified graph; "
                                    "complete assembly preview is blocked rather than showing partial geometry.")
                if file_format in {"pdf", "dxf", "dwg", "zip"}:
                    warnings.append("A 2D drawing/document or archive is not a recovered 3D solid. No synthetic mesh was substituted.")
                record = {**row, "collection": _LEGACY, "collection_label": "Existing local CAD corpus",
                          "title": row.get("title", path.name), "category": "legacy-" + file_format,
                          "source_role": row.get("asset_role", "reference"), "format": file_format,
                          "source_raw_file": row["raw_file"], "source_url": row.get("source_page"),
                          "license_label": row.get("license", "unverified"),
                          "rights_status": row.get("training_permission", "unverified"),
                          "license_evidence_url": row.get("license_url")}
                candidate = index.add(local, record, geometry=geo, warnings=warnings)
                candidate["thumbnail"], candidate["qa_image_provenance"] = thumbnail, proof
                candidate["preview_blocked_reason"] = "Unverified legacy external-reference graph" if blocked else None
            else:
                local = _safe(index.root, row["local_path"])
                candidate = index.add(local, row, geometry=row.get("geometry"), warnings=_notes(row.get("warnings")))
                candidate["thumbnail"] = row.get("thumbnail")
                candidate["qa_image_provenance"] = row.get("qa_image_provenance")
                candidate["preview_blocked_reason"] = row.get("preview_blocked_reason")
            current = index.assets[candidate["sha256"]]
            if candidate["thumbnail"] and current["format"] == candidate["format"]:
                if current["thumbnail"] is None:
                    current["thumbnail"] = candidate["thumbnail"]
                    current["qa_image_provenance"] = candidate["qa_image_provenance"]
                current["preview_status"] = "ok"
            if candidate["preview_blocked_reason"] and current["_path"] == candidate["_path"]:
                current["_preview_blocked"] = True
                current["preview_blocked_reason"] = candidate["preview_blocked_reason"]
                current["preview_status"], current["geometry"] = "failed", None
            counts[candidate["format"]] += 1
            sha_set.add(candidate["sha256"])
            thumbnail_count += bool(candidate["thumbnail"])
            if from_source:
                saved = {key: value for key, value in candidate.items() if not key.startswith("_") and key != "id"}
                saved["local_path"] = str(local.relative_to(index.root))
                snapshot_files.append(json.loads(json.dumps(saved, ensure_ascii=True, allow_nan=False)))
        except (OSError, ValueError, KeyError) as error:
            problems.append(f"Legacy file omitted: {row.get('raw_file', row.get('local_path'))}: {error}")
    stats = {"inventory_records": len(records), "verified_file_records": sum(counts.values()),
             "unique_sha256": len(sha_set), "formats": dict(counts), "qa_thumbnails": thumbnail_count,
             "issues": len(problems), "source": "parent_inventory" if from_source else "offline_snapshot"}
    if from_source:
        try:
            _snapshot(index, snapshot_files, stats, _digest(inventory_path))
        except (OSError, ValueError) as error:
            problems.append("Offline snapshot was not created: " + str(error))
    stats["issues"] = len(problems)
    body = (f"{stats['inventory_records']} inventory records; {stats['verified_file_records']} hash/size-verified existing files; "
            f"{stats['unique_sha256']} unique SHA-256 values. Formats: {json.dumps(stats['formats'], sort_keys=True)}. "
            "These are old controls, not new acquisitions. Provider/catalog drawing-to-STEP pairing, readability, "
            "production provenance, and assembly-process labels remain separate and unverified where the source says so. "
            f"{thumbnail_count} SHA-bound QA thumbnails were reused; unnamed or title/sequence-only QA images were not guessed.")
    if problems:
        body += "\n\n" + "\n".join(problems[:20])
        if len(problems) > 20:
            body += f"\n{len(problems) - 20} additional issues were recorded."
    index.note("existing-legacy", "Legacy local corpus integrity and drawing boundary", body,
               link=_url(index.root, copied) if copied.is_file() else None, stats=stats, issues=problems)


def build_existing_assets(root: Path, import_legacy: bool = False) -> tuple[list[dict], list[dict], list[dict]]:
    """Return SHA-deduplicated assets, role-preserving assemblies, and knowledge.

    ``root`` is CADLearn. The default reads its verified offline legacy snapshot
    without inspecting the parent directory. ``import_legacy=True`` explicitly
    permits verified copying from the parent's cad_corpus.
    Only the three explicit existing collections are indexed. New acquisition
    catalogs and source/reconstruction programs are never discovered or opened.
    ``_path``, ``_xcaf``, ``_preview_priority``, ``_dependencies`` and optional
    ``_preview_blocked`` are internal inputs to the atlas preview coordinator.
    """
    index = _Index(Path(root).resolve())
    for identifier, loader in (("assemblies", _assemblies), ("recovery", _recovery)):
        try:
            loader(index)
        except (OSError, ValueError, KeyError, TypeError) as error:
            index.note("existing-" + identifier + "-error", "Existing " + identifier + " metadata unavailable", str(error))
    try:
        _legacy(index, import_legacy)
    except (OSError, ValueError, KeyError, TypeError) as error:
        index.note("existing-legacy-error", "Legacy import unavailable", str(error))
    return index.finish()
