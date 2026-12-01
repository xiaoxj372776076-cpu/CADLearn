"""Explicit geometry-format inventory across separate public assembly sources."""

from __future__ import annotations

from collections import Counter
import csv
import io
import json
from pathlib import Path
import tempfile
from urllib.parse import quote

from .gallery_step import DATA, MAX_MEMBER, metadata_counts, parse_json, require, safe_file, sha_file


INDEX = "reports/assembly-catalog/index.json"
PAGE = "reports/assembly-catalog.html"
CSV = "datasets/assembly-format-catalog.csv"
GALLERY_RECEIPT = DATA + "/collection.json"
GALLERY_AUDIT = DATA + "/brep-audit.json"


def load(root, name, maximum=32 * 1024**2):
    path = safe_file(root, name)
    require(0 < path.stat().st_size <= maximum, "Inventory metadata byte budget exceeded")
    return parse_json(path.read_bytes(), maximum)


def url(name):
    return "../" + quote(name, safe="/")


def verify_source(root, record):
    path = safe_file(root, record["path"])
    require(0 < record["bytes"] <= MAX_MEMBER and path.stat().st_size == record["bytes"] and
            sha_file(path) == record["sha256"], "Source bytes/hash differ: " + record["path"])
    suffix = path.suffix.lower()
    if suffix in {".step", ".stp"}:
        with path.open("rb") as stream:
            header = stream.read(4096)
            stream.seek(max(0, record["bytes"] - 4096))
            tail = stream.read()
        require(b"ISO-10303-21;" in header and b"END-ISO-10303-21;" in tail,
                "Not a complete STEP Part 21 file: " + record["path"])
    elif suffix == ".png":
        with path.open("rb") as stream:
            require(stream.read(8) == b"\x89PNG\r\n\x1a\n", "Invalid source PNG")
    else:
        require(suffix == ".json", "Unexpected gallery source format")
    return path


def gallery_rows(root):
    receipt = load(root, GALLERY_RECEIPT)
    audit = load(root, GALLERY_AUDIT)
    require(receipt.get("schema_version") == 1 and receipt.get("format") == "STEP" and
            receipt.get("source_geometry_converted_from_obj") is False and
            audit.get("source_collection_sha256") == sha_file(safe_file(root, GALLERY_RECEIPT)),
            "Gallery provenance/audit mismatch")
    cases = receipt.get("cases")
    require(isinstance(cases, list) and 1 <= len(cases) <= 750 and
            receipt.get("downloaded_complete_count") == len(cases), "Invalid gallery acquisition count")
    audited = {item["id"]: item for item in audit["cases"]}
    require(len(audited) == len(cases) == audit.get("checked_assembly_count") and
            set(audited) == {case["id"] for case in cases}, "Gallery B-Rep audit is incomplete")
    rows, projects, paths = [], set(), set()
    for case in cases:
        require(case["source_project_id"] not in projects and case.get("format") == "STEP" and
                case.get("source_complete") is True and case.get("sequence_kind") == "not_provided" and
                case.get("local_physics_verified") is False, "Duplicate project or inaccurate gallery claim")
        projects.add(case["source_project_id"])
        files, by_name = case["files"], {}
        for record in files:
            require(record["path"].startswith(DATA + "/originals/" + case["id"] + "/") and record["path"] not in paths and
                    record.get("archive_sha256") == receipt["archive"]["sha256"], "Invalid/duplicate gallery file provenance")
            paths.add(record["path"])
            path = verify_source(root, record)
            require(path.name not in by_name, "Repeated source filename")
            by_name[path.name] = record
        primary, metadata = by_name.get("assembly.step"), by_name.get("assembly.json")
        require(primary is not None and metadata is not None, "Missing STEP assembly or metadata")
        names = {name for name in by_name if name.lower().endswith((".step", ".stp")) and name != "assembly.step"}
        require(len(names) == case["independent_body_step_count"] and len(names) >= 2, "Independent body STEP count differs")
        source = load(root, metadata["path"], 8 * 1024**2)
        counts = metadata_counts(source, names)
        properties = source.get("properties", {})
        review = audited[case["id"]]
        require(review.get("source_sha256") == primary["sha256"] and review.get("status") in {"ok", "failed"},
                "B-Rep read record belongs to another STEP")
        if review["status"] == "ok":
            require(type(review.get("faces")) is int and review["faces"] > 0 and
                    type(review.get("brep_valid")) is bool and sum(review["surface_types"].values()) == review["faces"],
                    "Invalid successful B-Rep read claim")
        parts = []
        for body_id, body in sorted(source["bodies"].items()):
            name = body.get("step")
            if name not in by_name:
                continue
            image = by_name.get(body.get("png"))
            parts.append({"id": body_id, "label": str(body.get("name", body_id))[:160], "format": "STEP",
                          "file_url": url(by_name[name]["path"]), "sha256": by_name[name]["sha256"],
                          "thumbnail_url": url(image["path"]) if image else None})
        image = by_name.get("assembly.png")
        rows.append({"id": case["id"], "source_id": case["source_id"], "title": case["title"],
                     "source_dataset": case["source_dataset"], "source_kind": "fusion360-gallery",
                     "source_url": case["source_url"], "format": "STEP", "geometry_kind": "B-Rep CAD",
                     "source_documentation_url": case["source_documentation_url"],
                     "categories": properties.get("categories", []), "industries": properties.get("industries", []),
                     "joint_count": len(source.get("joints") or {}) + len(source.get("as_built_joints") or {}),
                     "contact_count": len(source.get("contacts") or []),
                     "file_count": len(files), "independent_part_file_count": len(names),
                     "count_label": "独立几何体 STEP 文件", "count_value": len(names),
                     "part_instance_count": None, "physical_bom_count": None, **counts,
                     "cad_read_status": review["status"], "brep_valid": review.get("brep_valid"),
                     "cad_faces": review.get("faces"), "cad_solids": review.get("solids"),
                     "surface_types": review.get("surface_types", {}), "cad_errors": review.get("errors", []),
                     "sequence_kind": "not_provided", "sequence_label": "最终位姿 / 层级；未提供装配流程",
                     "local_physics_verified": False, "count_note": "几何体定义、实例与组件分别计数，不是制造 BOM。部件与总装精确配准和物理装配尚未验证。",
                     "thumbnail_url": url(image["path"]) if image else None,
                     "thumbnail_kind": "发布者原始 CAD 预览 PNG；未独立验证图像与 STEP 的几何一致性",
                     "assembly_url": url(primary["path"]), "metadata_url": url(metadata["path"]),
                     "assembly_sha256": primary["sha256"],
                     "detail_url": None, "parts": parts, "license": receipt["license"],
                     "source_files": [{"url": url(record["path"]), "format": record["format"],
                                       "bytes": record["bytes"], "sha256": record["sha256"]} for record in files]})
    summary = {"assembly_count": len(rows), "format": "STEP", "source_file_count": len(paths),
               "independent_body_step_files": sum(row["independent_part_file_count"] for row in rows),
               "step_file_coverage_complete_count": sum(row["body_step_file_coverage_complete"] for row in rows),
               "brep_read_ok_count": sum(row["cad_read_status"] == "ok" for row in rows),
               "brep_valid_count": sum(row["brep_valid"] is True for row in rows),
               "brep_invalid_count": sum(row["brep_valid"] is False for row in rows),
               "brep_read_failed_count": sum(row["cad_read_status"] == "failed" for row in rows),
               "component_tree_count": sum(row["structure_kind"] == "component_tree" for row in rows),
               "multi_body_design_count": sum(row["structure_kind"] == "multi_body_design" for row in rows),
               "geometry_body_instance_count": sum(row["geometry_body_instance_count"] for row in rows),
               "source_body_count_disagreement_count": sum(not row["body_instance_count_agrees"] for row in rows),
               "source_procedure_count": 0, "local_physics_verified_count": 0}
    return rows, summary


def legacy_rows(root):
    catalog = load(root, "datasets/assemblies-public-10/catalog.json")
    collection = load(root, "datasets/assemblies-public-10/collection.json")
    motion = load(root, "reports/assembly-motion/index.json")
    motions = {row["id"]: row for row in motion["cases"]}
    rows = []
    for case in catalog["cases"]:
        files = [item for item in collection["files"] if item["case_id"] == case["id"]]
        primary = next(item for item in files if item["local_path"] == "originals/" + case["id"] + "/" + case["assembly_path"])
        require(Path(primary["local_path"]).suffix.lower() in {".step", ".stp"}, "Legacy main geometry is not STEP")
        parts = [item for item in files if item["role"] == "part"]
        poster = motions.get(case["id"], {}).get("poster_url")
        rows.append({"id": case["id"], "source_id": case["id"], "title": case["title"], "source_kind": "public-step-10",
                     "source_dataset": "此前十组公开 STEP 参考", "source_url": case["source_url"], "format": "STEP",
                     "geometry_kind": "B-Rep CAD", "file_count": len(files), "count_label": "来源独立 STEP 文件",
                     "count_value": len(parts), "independent_part_file_count": len(parts), "part_instance_count": None,
                     "physical_bom_count": None, "cad_read_status": "ok", "brep_valid": None,
                     "sequence_kind": "inferred_demo", "sequence_label": "展开 / 装回示意，非可行流程验证",
                     "local_physics_verified": False, "count_note": case["notes"],
                     "thumbnail_url": poster, "thumbnail_kind": "由源 STEP 生成的显示预览",
                     "assembly_url": url("datasets/assemblies-public-10/" + primary["local_path"]),
                     "metadata_url": url("datasets/assemblies-public-10/catalog.json"),
                     "detail_url": "assembly-motion.html?case=" + case["id"], "parts": [],
                     "license": case["license"], "source_files": []})
    return rows


def mesh_rows(root):
    index = load(root, "reports/assembly-sequences/index.json")
    rows = []
    for case in index["cases"]:
        require(case.get("format") == "OBJ", "Source mesh cannot be labelled STEP")
        rows.append({"id": case["id"], "source_id": case["source_id"], "title": case["title"],
                     "source_kind": "assemblybench", "source_dataset": case["source_dataset"],
                     "source_url": case["source_url"], "format": "OBJ", "geometry_kind": "三角网格",
                     "file_count": case["independent_part_file_count"] + 6,
                     "count_label": "来源零件实例", "count_value": case["part_instance_count"],
                     "independent_part_file_count": case["independent_part_file_count"],
                     "part_instance_count": case["part_instance_count"], "physical_bom_count": None,
                     "cad_read_status": "not_applicable_mesh", "brep_valid": None,
                     "sequence_kind": case["sequence_kind"], "sequence_label": "研究生成装配轨迹，非原厂工艺",
                     "local_physics_verified": False, "count_note": "归一化 OBJ 网格，工程尺寸未知，不是 STEP。",
                     "thumbnail_url": case["thumbnail_url"], "thumbnail_kind": "源末帧三角面采样预览",
                     "assembly_url": None, "metadata_url": case["manifest_url"],
                     "detail_url": "assembly-sequences.html?case=" + case["id"], "parts": [],
                     "license": case["license_summary"], "source_files": []})
    return rows


def author_rows(root):
    from .sequence_inventory import author_links
    author = author_links(root)
    rows = []
    for case in author["cases"]:
        count = case.get("model_part_instance_count")
        rows.append({"id": case["id"], "source_id": case["id"], "title": case["title"], "source_kind": "ikea",
                     "source_dataset": author["source_dataset"], "source_url": case["source_url"], "format": "OBJ",
                     "geometry_kind": "多对象网格", "file_count": None,
                     "count_label": "模型显示实例" if count is not None else "OBJ 几何标签（不是零件数）",
                     "count_value": count if count is not None else case["obj_object_count"],
                     "independent_part_file_count": None, "part_instance_count": count, "physical_bom_count": None,
                     "cad_read_status": "not_applicable_mesh", "brep_valid": None,
                     "sequence_kind": "author_manual", "sequence_label": "原厂 PDF 说明书，没有机器轨迹",
                     "local_physics_verified": False, "count_note": case["count_note"],
                     "thumbnail_url": case["thumbnail_url"], "thumbnail_kind": "原厂 PDF 装配图，不是三维 CAD 预览",
                     "assembly_url": case["model_archive_url"], "metadata_url": author["audit_url"],
                     "detail_url": case["manual_url"], "parts": [], "license": "CC-BY-NC-SA-4.0; PDF rights not verified",
                     "source_files": []})
    return rows


def inventory(root):
    gallery, summary = gallery_rows(root)
    rows = gallery + legacy_rows(root) + mesh_rows(root) + author_rows(root)
    ids = [row["id"] for row in rows]
    require(len(ids) == len(set(ids)) and all(row["format"] in {"STEP", "OBJ"} for row in rows),
            "Duplicate assembly or unverified format")
    return {"schema_version": 1, "gallery_summary": summary,
            "summary": {"assembly_count": len(rows), "formats": dict(sorted(Counter(row["format"] for row in rows).items())),
                        "step_with_locally_verified_process_count": 0},
            "source_receipts": {name: sha_file(safe_file(root, name)) for name in (
                GALLERY_RECEIPT, GALLERY_AUDIT, "datasets/assemblies-public-10/catalog.json",
                "datasets/assembly-sequences/evidence/fusion360-gallery-LICENSE.md",
                "datasets/assemblies-public-10/collection.json", "reports/assembly-sequences/index.json",
                "datasets/assembly-sequences-author-manuals/collection.json",
                "datasets/assembly-sequences-author-manuals/manual-audit.json")},
            "cases": rows}


CSV_FIELDS = ("id", "title", "format", "source_dataset", "source_url", "geometry_kind", "structure_kind",
              "count_label", "count_value", "independent_part_file_count", "geometry_body_instance_count",
              "visible_geometry_body_instance_count", "component_definition_count", "component_instance_count",
              "part_instance_count", "physical_bom_count", "cad_read_status", "brep_valid", "cad_solids", "cad_faces",
              "sequence_kind", "local_physics_verified", "assembly_url", "metadata_url", "count_note", "license")


def csv_report(data):
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=CSV_FIELDS, lineterminator="\n", extrasaction="ignore")
    writer.writeheader()
    for case in data["cases"]:
        # Spreadsheet programs can execute formula-like source names on opening CSV.
        row = {key: ("'" + value if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")) else value)
               for key, value in case.items() if key in CSV_FIELDS}
        writer.writerow(row)
    return stream.getvalue().encode("utf-8-sig")


def render_report(root, data):
    template = safe_file(root, "web/assembly-catalog.template.html").read_text(encoding="utf-8")
    payload = {**data, "cases": [{key: value for key, value in case.items() if key != "source_files"}
                                for case in data["cases"]]}
    serialized = json.dumps(payload, ensure_ascii=True, allow_nan=False, separators=(",", ":"))
    replacements = {"__CATALOG_CSS__": safe_file(root, "web/assembly-catalog.css").read_text(encoding="utf-8"),
                    "__CATALOG_JS__": safe_file(root, "web/assembly-catalog.js").read_text(encoding="utf-8"),
                    "__CATALOG_DATA__": serialized.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")}
    require(all(template.count(marker) == 1 for marker in replacements), "Catalog template markers must occur once")
    for marker, value in replacements.items():
        template = template.replace(marker, value)
    return template.encode("utf-8")


def build_catalog(root, check=False):
    data = inventory(root)
    generated = {INDEX: (json.dumps(data, ensure_ascii=True, allow_nan=False, indent=2) + "\n").encode("utf-8"),
                 CSV: csv_report(data), PAGE: render_report(root, data),
                 DATA + "/LICENSE.md": safe_file(root, "datasets/assembly-sequences/evidence/fusion360-gallery-LICENSE.md").read_bytes()}
    if check:
        for name, raw in generated.items():
            require(safe_file(root, name).read_bytes() == raw, "Generated catalog is stale: " + name)
    else:
        for name, raw in generated.items():
            destination = safe_file(root, name, missing=True)
            destination.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=destination.parent, prefix=".catalog-", suffix=".part", delete=False) as stream:
                temporary = Path(stream.name)
                stream.write(raw)
            try:
                temporary.replace(destination)
            finally:
                temporary.unlink(missing_ok=True)
    return {"passed": True, "errors": [], "report": PAGE, "csv": CSV, "summary": data["summary"], "gallery_summary": data["gallery_summary"]}


def gallery_links(root):
    if not (root / INDEX).exists():
        return None
    data = load(root, INDEX)
    require(data.get("schema_version") == 1, "Unsupported STEP format catalog")
    for name, digest in data["source_receipts"].items():
        require(sha_file(safe_file(root, name)) == digest, "STEP format catalog source changed: " + name)
    rows = [row for row in data["cases"] if row["source_kind"] == "fusion360-gallery"]
    summary = data["gallery_summary"]
    require(len(rows) == summary["assembly_count"] and all(row["format"] == "STEP" for row in rows) and
            sum(row["structure_kind"] == "component_tree" for row in rows) == summary["component_tree_count"] and
            sum(row["structure_kind"] == "multi_body_design" for row in rows) == summary["multi_body_design_count"],
            "STEP format catalog counts differ")
    candidates = [row for row in rows if row["structure_kind"] == "component_tree" and row["brep_valid"] is True]
    featured, categories = [], set()
    for row in candidates:
        category = tuple(row["categories"])
        if category not in categories and len(featured) < 8:
            categories.add(category)
            featured.append(row)
    return {"summary": summary, "report_url": "assembly-catalog.html", "csv_url": "../" + CSV,
            "collection_url": "../" + GALLERY_RECEIPT, "audit_url": "../" + GALLERY_AUDIT,
            "source_url": "https://github.com/AutodeskAILab/Fusion360GalleryDataset",
            "featured_cases": [{key: row[key] for key in ("id", "title", "thumbnail_url", "count_value", "categories",
                                                          "geometry_body_instance_count", "component_instance_count")}
                               for row in featured]}
