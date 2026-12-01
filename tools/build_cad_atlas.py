"""Build an offline CADLearn atlas from verified files, never example geometry."""

from __future__ import annotations

import argparse
import base64
from collections import Counter, defaultdict, deque
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import hashlib
import gzip
import json
import os
from pathlib import Path
import subprocess
import sys
import urllib.parse


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tools"))
from collect_cad_assets import digest_file, safe_path

NATIVE_FORMATS = {"step", "stp", "obj", "off"}
DRAWING_FORMATS = {"pdf", "dxf", "stl"}
PREVIEW_FORMATS = NATIVE_FORMATS | DRAWING_FORMATS
CATEGORY_LABELS = {
    "battery": "电池 / 电池座", "buzzer": "蜂鸣器", "relay": "继电器",
    "test-point": "测试点", "transformer": "变压器", "inductor": "电感 / 共模器件",
    "fuse": "保险丝 / 保险座", "crystal-resonator": "晶振 / 谐振器", "switch": "开关",
    "signal-connector": "信号连接器", "power-connector": "电源连接器", "sensor": "传感器",
    "thermal-mount": "散热 / 安装件", "power-module": "电源模块", "display": "显示器",
    "optoelectronics": "光电器件",
}
_LEGACY_DEFLECTION_NOTE = b"Display tessellation: linear deflection {tolerance:.6g} mm, angular tolerance {angular:.6g} rad"
_RELATIVE_DEFLECTION_NOTE = b"Display tessellation: relative linear deflection factor {tolerance:.6g}, angular tolerance {angular:.6g} rad"


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def relative_url(path: Path, report: Path):
    return urllib.parse.quote(os.path.relpath(path, report.parent).replace(os.sep, "/"), safe="/")


def load_new_assets(root: Path, report: Path):
    base = root / "datasets/cad-assets-100"
    collection = json.loads((base / "collection.json").read_text(encoding="utf-8"))
    assets = []
    for record in collection["assets"]:
        path = safe_path(base, record["local_path"])
        title = record["title"]
        if record["source_type"] == "research_mirror":
            title = record["category"].removeprefix("MCB / ") + " / " + title
        assets.append({
            **record, "title": title,
            "category": CATEGORY_LABELS.get(record["category"], record["category"]),
            "local_url": relative_url(path, report), "preview_status": "pending",
            "license_header_url": relative_url(safe_path(base, record["license_header_path"]), report)
                                  if record.get("license_header_path") else None,
            "thumbnail": None, "geometry": None, "mesh": None,
            "_path": str(path), "_xcaf": False, "_preview_priority": 0,
        })
    return assets, collection


def verify_asset_files(assets):
    seen_ids, seen_hashes = set(), set()
    for asset in assets:
        if asset["id"] in seen_ids or asset["sha256"] in seen_hashes:
            raise ValueError("Atlas must contain one record per unique file hash and ID")
        seen_ids.add(asset["id"])
        seen_hashes.add(asset["sha256"])
        path = Path(asset["_path"])
        if not path.is_file() or path.stat().st_size != asset["bytes"] or digest_file(path) != asset["sha256"]:
            raise ValueError("Input changed or is missing: " + str(path))


def mesh_digest(mesh):
    if not mesh:
        return None
    digest = hashlib.sha256()
    digest.update(mesh.get("vertices", "").encode("ascii"))
    digest.update(mesh.get("triangles", "").encode("ascii"))
    return digest.hexdigest()


def preview_key(asset, settings, code_hash):
    dependencies = []
    for item in asset.get("_dependencies", []):
        path = Path(item["path"])
        actual = digest_file(path) if path.is_file() else None
        if item.get("sha256") and item["sha256"] != actual:
            raise ValueError("Frozen preview dependency changed or is missing: " + str(path))
        dependencies.append({"path": str(path), "sha256": actual})
    return hashlib.sha256(json.dumps({
        "sha256": asset["sha256"], "path": asset["_path"], "xcaf": bool(asset.get("_xcaf")),
        "dependencies": dependencies, "settings": settings, "worker_code_sha256": code_hash,
    }, sort_keys=True).encode()).hexdigest()


def preview_worker(asset):
    if asset.get("_xcaf") and asset["format"].lower() in {"step", "stp"}:
        return "cadlearn.assembly_preview"
    return "cadlearn.drawing_preview" if asset["format"].lower() in DRAWING_FORMATS else "cadlearn.asset_preview"


def cache_compatible_code(source):
    # This exact annotation-only correction cannot change any geometry code.
    if _RELATIVE_DEFLECTION_NOTE in source:
        if source.count(_RELATIVE_DEFLECTION_NOTE) != 1 or _LEGACY_DEFLECTION_NOTE in source:
            raise ValueError("Unexpected native deflection-label change; refuse cache compatibility")
        return source.replace(_RELATIVE_DEFLECTION_NOTE, _LEGACY_DEFLECTION_NOTE, 1)
    return source


def corrected_preview_warnings(warnings):
    corrected = []
    for warning in warnings:
        if warning.startswith("Display tessellation: linear deflection ") and " mm, angular tolerance " in warning:
            warning = warning.replace("Display tessellation: linear deflection ",
                                      "Display tessellation: relative linear deflection factor ", 1)
            warning = warning.replace(" mm, angular tolerance ", ", angular tolerance ", 1)
        corrected.append(warning)
    return corrected


def preview_one(asset, root, python, settings, code_hash, timeout, producer_hash=None):
    producer_hash = producer_hash or code_hash
    cache = root / ".local/atlas-previews"
    cache.mkdir(parents=True, exist_ok=True)
    key = preview_key(asset, settings, code_hash)
    output = cache / (key + ".json")
    reused = output.exists()
    if not reused:
        command = [str(python), "-B", "-m", preview_worker(asset), "--input", asset["_path"],
                   "--output", str(output), "--max-triangles", str(settings["max_triangles"]),
                   "--thumbnail-size", str(settings["thumbnail_size"])]
        if asset.get("_xcaf"):
            command.append("--xcaf")
        environment = {**os.environ, "PYTHONPATH": str(root / "src"),
                       "MPLCONFIGDIR": str(root / ".local/matplotlib")}
        log_path = cache / (key + ".log")
        error = None
        try:
            with log_path.open("wb") as log:
                run = subprocess.run(command, cwd=root, env=environment, stdout=log,
                                     stderr=subprocess.STDOUT, timeout=timeout, check=False)
            if run.returncode != 0:
                error = f"Isolated preview worker exited {run.returncode}; no substitute model was used"
        except subprocess.TimeoutExpired:
            error = f"Isolated preview exceeded {timeout:g}s; no partial or substitute model was used"
        if error or not output.exists():
            report = {"preview_status": "failed", "thumbnail": None, "mesh": None,
                      "geometry": None, "warnings": [error or "Preview worker wrote no result"]}
            output.write_text(json.dumps(report), encoding="utf-8")
    report = json.loads(output.read_text(encoding="utf-8"))
    if not reused:
        report["_producer_code_sha256"] = producer_hash
        output.write_text(json.dumps(report, allow_nan=False, separators=(",", ":")), encoding="utf-8")
    if digest_file(Path(asset["_path"])) != asset["sha256"]:
        raise ValueError("Source changed during preview: " + asset["id"])
    if preview_key(asset, settings, code_hash) != key:
        raise ValueError("External dependency changed during preview: " + asset["id"])
    original_warnings = report.get("warnings", [])
    preview_warnings = corrected_preview_warnings(original_warnings)
    label_corrected = preview_warnings != original_warnings
    if preview_worker(asset) == "cadlearn.asset_preview" and asset["format"].lower() in {"step", "stp"} and report.get("mesh"):
        preview_warnings = preview_warnings + ["普通 STEP 显示采用相对挠度参数，未逐 CAD 面确认三角化覆盖；渲染不是完整几何或制造精度证明。"]
    return {**asset, **{k: report.get(k) for k in ("preview_status", "thumbnail", "geometry", "mesh")},
            "warnings": list(dict.fromkeys(asset.get("warnings", []) + preview_warnings)),
            "display_mesh_sha256": mesh_digest(report.get("mesh")),
            "preview_receipt": {"worker_module": preview_worker(asset),
                                "worker_code_sha256": report.get("_producer_code_sha256", code_hash),
                                "current_worker_code_sha256": producer_hash,
                                "cache_algorithm_sha256": code_hash, "cache_key": key,
                                "annotation_migration": "relative-deflection-label-only-v1" if label_corrected else None,
                                "settings": settings, "isolated_timeout_seconds": timeout},
            "_cache_reused": reused}


def generate_previews(assets, root, python, workers, max_triangles, assembly_max_triangles, timeout):
    source_paths = [root / "src/cadlearn" / name for name in ("asset_preview.py", "geometry.py", "assembly_inventory.py")]
    native_code = b"".join(path.read_bytes() for path in source_paths)
    compatible_code = cache_compatible_code(native_code)
    worker_hashes = {}
    for module, extra in (("cadlearn.asset_preview", b""),
                          ("cadlearn.drawing_preview", (root / "src/cadlearn/drawing_preview.py").read_bytes()),
                          ("cadlearn.assembly_preview", (root / "src/cadlearn/assembly_preview.py").read_bytes())):
        worker_hashes[module] = (hashlib.sha256(compatible_code + extra).hexdigest(),
                                 hashlib.sha256(native_code + extra).hexdigest())
    jobs = [asset for asset in assets if asset["format"].lower() in PREVIEW_FORMATS
            and not asset.get("_preview_blocked")]
    jobs.sort(key=lambda asset: (asset.get("_preview_priority", 2), asset["id"]))
    replacements, completed = {}, 0
    with ThreadPoolExecutor(max_workers=workers) as executor:
        futures = {}
        for asset in jobs:
            settings = {"max_triangles": assembly_max_triangles if asset.get("_xcaf") else max_triangles,
                        "thumbnail_size": 280}
            code_hash, producer_hash = worker_hashes[preview_worker(asset)]
            future = executor.submit(preview_one, asset, root, python, settings, code_hash, timeout, producer_hash)
            futures[future] = asset["id"]
        for future in as_completed(futures):
            result = future.result()
            replacements[result["id"]] = result
            completed += 1
            if completed <= 3 or completed % 25 == 0 or completed == len(jobs):
                print(json.dumps({"previewed": completed, "total": len(jobs), "id": result["id"],
                                  "status": result["preview_status"], "cache_reused": result["_cache_reused"]}), flush=True)
    for asset in assets:
        if asset["format"].lower() not in PREVIEW_FORMATS and not asset.get("_preview_blocked"):
            note = "Archive retained as a source file; no fabricated or extracted preview was used" if asset["format"].lower() == "zip" else "No supported offline renderer for this format; original file and provenance retained"
            replacements[asset["id"]] = {**asset, "preview_status": "unsupported", "thumbnail": None,
                                         "mesh": None, "warnings": list(dict.fromkeys(asset.get("warnings", []) + [note]))}
    return [replacements.get(asset["id"], asset) for asset in assets]


def interleave_categories(assets):
    groups = defaultdict(deque)
    for asset in assets:
        groups[asset["category"]].append(asset)
    ordered = []
    while any(groups.values()):
        for group in groups.values():
            if group:
                ordered.append(group.popleft())
    return ordered


def build_payload(assets, collection, root, assemblies=None, extra_knowledge=None, new_only=False):
    assemblies = assemblies or []
    from cadlearn.sequence_inventory import sequence_links, author_links
    sequence_collection, author_manual_collection = sequence_links(root), author_links(root)
    from cadlearn.assembly_catalog import gallery_links
    gallery_collection = gallery_links(root)
    motion_index = root / "reports/assembly-motion/index.json"
    if motion_index.is_file():
        motion_rows = {row["id"]: row for row in json.loads(motion_index.read_text(encoding="utf-8")).get("cases", [])}
        primary_assets = {asset["id"]: asset for asset in assets}
        linked = []
        for assembly in assemblies:
            motion = motion_rows.get(assembly["id"])
            primary = primary_assets.get(assembly.get("primary_asset_id"), {})
            if motion and motion.get("scene_url") and motion.get("source_sha256") == primary.get("sha256"):
                assembly = {**assembly, "motion_url": "assembly-motion.html?case=" + assembly["id"],
                            "motion_status": motion["status"], "motion_display_mode": motion.get("display_mode"),
                            "motion_video_url": motion.get("video_url"), "motion_source_sha256": motion["source_sha256"]}
                if motion.get("poster_url"):
                    poster = safe_path(root / "reports", motion["poster_url"])
                    if poster.is_file() and poster.stat().st_size <= 2 * 1024 * 1024:
                        assembly["motion_poster"] = "data:image/jpeg;base64," + base64.b64encode(poster.read_bytes()).decode("ascii")
            linked.append(assembly)
        assemblies = linked
    new = [asset for asset in assets if asset["source_type"] != "existing"]
    previous = [asset for asset in assets if asset["source_type"] == "existing"]
    source_counts = Counter(asset["source_type"] for asset in new)
    recovery_path = root / "reports/step-recovery-10.html"
    notes = [
        "新增只计本轮完整原始模型文件；SHA256跨本轮与历史数据去重。120个KiCad文件另校验固定Git blob和精确字节数。",
        "文件哈希不同不保证几何形状唯一；型号、方向、封装、颜色或头部元数据可能不同，不宣称完成精确几何去重。",
        "原站直接下载为0；研究镜像与独立开放补充分别计数。网站候选、ZIP母包、旧资产和生成的重建件不计本轮100目标。",
        "历史目录包含PDF/DXF/DWG/ZIP等，不全是3D模型。没有可用解析器的文件保留目录与下载入口，不造可视化几何。",
        "STEP显示网格来自真实BRep，允许粗化显示容差；显示网格不是精密尺寸、质量或制造评价。OBJ/OFF长度单位未知。",
        "普通STEP走CadQuery相对挠度网格接口，不把参数标成毫米精度；旧缓存仅修正说明文字，生产者版本与当前版本分开记录。装配专用预览才使用绝对毫米挠度并检查正面积CAD面覆盖。",
        "所有资产仅用于本地学习；公开可下载、镜像声明和库级许可不代表逐件训练或再分发批准。",
    ]
    if new_only:
        notes.append("这是新增资产预览版；历史资产正在接入，暂不展示未接入的旧资产计数。")
    mcb = collection.get("mcb_acquisition")
    if mcb:
        runs = mcb.get("runs") or [mcb]
        compressed_bytes = sum(run.get("compressed_bytes_read", 0) for run in runs)
        notes.append(f"MCB A 经 {len(runs)} 次前缀采样，合计读取压缩流 {compressed_bytes:,} 字节（重复前缀不是额外完整档案）；整体2.51GB档案未完整下载，全包SHA256未核验。原始成员分别有完整SHA256。")
        if mcb.get("error"):
            notes.append("MCB受预算或读取限制停止：" + mcb["error"])
    reviews = json.loads((root / "datasets/cad-assets-100/source-reviews.json").read_text())
    sources = [{**source, "checked_at": reviews["checked_at"]} for source in reviews["sources"]]
    sources.extend([
        {"id": "kicad-open", "name": "GitHub / KiCad（独立开放补充）",
         "url": "https://github.com/KiCad/kicad-packages3D/tree/b8b3cfdfad88ba66f21002b3de51dc6f7d55ba5a",
         "status": "downloaded", "status_label": "固定版本已校验",
         "downloaded_assets": source_counts["open_supplement"], "checked_at": reviews["checked_at"],
         "reason": "不是八网站镜像。覆盖16类，原始STEP逐文件对照固定Git blob、字节数与SHA256；文件头许可与库级声明分开保留。",
         "evidence": [{"label": "固定目录与下载清单", "url": "../datasets/cad-assets-100/kicad-catalog.json"},
                      {"label": "原始库许可证", "url": "../datasets/cad-assets-100/evidence/kicad-LICENSE.md"}]},
        {"id": "mcb-a-mirror", "name": "Hugging Face / MCB A（研究镜像）",
         "url": "https://huggingface.co/datasets/Shuhao88/MCB/tree/c610ca5a309832461c8501e1089f810ae386b867",
         "status": "downloaded" if source_counts["research_mirror"] else "not_acquired",
         "status_label": "完整成员 / 部分档案" if source_counts["research_mirror"] else "未取得CAD成员",
         "downloaded_assets": source_counts["research_mirror"], "checked_at": reviews["checked_at"],
         "reason": "Purdue的MCB A与TraceParts有官方合作关系，但也聚合GrabCAD和3D Warehouse。HF镜像非作者官方，逐成员原站不明；网格不是STEP，首部顺序样本不代表完整类别分布。",
         "evidence": [{"label": "Purdue官方A/B来源说明", "url": reviews["repository_leads"][0]["official_evidence_url"]},
                      {"label": "部分档案采集收据", "url": "../datasets/cad-assets-100/mcb-acquisition.json"}]},
    ])
    if gallery_collection:
        summary = gallery_collection["summary"]
        sources.append({"id": "fusion360-original-step", "name": "Autodesk / Fusion 360 Gallery 原始 STEP",
                        "url": gallery_collection["source_url"], "status": "downloaded",
                        "status_label": "原始 STEP / 组件树与多实体分开",
                        "downloaded_assets": summary["assembly_count"],
                        "reason": f"600 个项目原始总模型 STEP；其中 {summary['component_tree_count']} 个有组件层级，{summary['multi_body_design_count']} 个是多实体设计。独立几何体 STEP 文件与实例、制造 BOM 分开计。没有发布者装配工序，未做本地物理验证；非商业研究子集，不是 OBJ 转换。",
                        "evidence": [{"label": "逐套 STEP / OBJ 与数量", "url": gallery_collection["csv_url"]},
                                     {"label": "原始 STEP 采集收据", "url": gallery_collection["collection_url"]},
                                     {"label": "总模型 B-Rep 检查", "url": gallery_collection["audit_url"]}]})
    if sequence_collection:
        sources.append({"id": "assemblybench-v1", "name": "Zenodo / MERL AssemblyBench v1",
                        "url": sequence_collection["source_url"], "status": "downloaded",
                        "status_label": "整件与来源轨迹已核验",
                        "downloaded_assets": sequence_collection["summary"]["assembly_count"],
                        "reason": "此处数量按完整整件计，不按零件文件计。OBJ零件、来源顺序与6-DoF轨迹一一对应；说明文字由发布者流水线生成，不是原厂工艺。本机未做碰撞、稳定性或工具可达复验。底层几何限非商业研究，不公开再分发。",
                        "evidence": [{"label": "逐整件来源与零件数 CSV", "url": sequence_collection["csv_url"]},
                                     {"label": "完整采集与校验收据", "url": sequence_collection["acquisition_url"]},
                                     {"label": "缺件与重复隔离审计", "url": sequence_collection["audit_url"]}]})
    if author_manual_collection:
        sources.append({"id": "ikea-author-manuals", "name": "GitHub / IKEA 官方模型与说明书",
                        "url": author_manual_collection["source_url"], "status": "downloaded",
                        "status_label": "原厂说明书单列",
                        "downloaded_assets": author_manual_collection["product_count"],
                        "reason": "5个产品、6个几何版本；版本与视频次数不作为新整件。保留原厂PDF和OBJ压缩包，说明书是作者流程证据，不是机器轨迹；3D数据的非商业许可与PDF版权缺口分别记录。",
                        "evidence": [{"label": "原厂模型与PDF采集清单", "url": author_manual_collection["collection_url"]}]})
    knowledge = [
        {"title": "这次下载与计数", "body": f"新下载 {len(new)} 个完整模型文件：原站 {source_counts['site_direct']}、研究镜像 {source_counts['research_mirror']}、独立开放补充 {source_counts['open_supplement']}。历史资产 {len(previous)} 单列。零下载的网站仍保留失败原因和证据；不绕过账号、验证码或配额。", "link": "../datasets/cad-assets-100/collection.json", "label": "查看逐文件采集清单"},
        {"title": "STEP与网格不是一回事", "body": "STEP可承载解析曲面、拓扑、单位与装配实例；OBJ/OFF主要是离散表面。真实网格可用于视觉学习，但未知单位、网格误差、非闭合表面或颜色差异不能用来认定精确机械匹配。", "link": "../docs/cad-asset-strategy.md", "label": "阅读资产与可视化策略"},
        {"title": "示意动画与可行装配分开", "body": "装配动画保留真实源STEP的最终位姿，分组展开与装回；曲面预览未通过时只显示真实CAD边线并标明。演示顺序不等于可行工艺，独立文件仍需配准，碰撞、间隙和工具可达仍需求解。", "link": "assembly-motion.html" if motion_index.is_file() else "../datasets/assemblies-public-10/README.md", "label": "查看装配动画与验证边界"},
        {"title": "独立CadQuery重建", "body": "已有十件模拟未知代码实验：几何取证、独立可编辑CadQuery程序、冻结哈希、原件/生成件可视化及误差评价。几何等价不证明恢复了原始操作历史；表面壳的材料体积和IoU不可用。", "link": "step-recovery-10.html", "label": "打开完整十件代码对照"},
        {"title": "将恢复经验沉淀为skill", "body": "可复用流程明确允许的输入、禁止导入原件的构建边界、程序冻结、单位/有效性/不确定性、真实代码行号和离线报告验收。采集流程另保留哈希、预算、权限缺口及失败，不混成训练批准。", "link": "../skills/cad-step-recovery/SKILL.md", "label": "查看现有CAD恢复skill"},
        {"title": "本地仓库与复现入口", "body": "源码、策略、证据、清单和生成报告均在CADLearn。原工作区保持不变，原始素材用独立副本或原装配目录保存；没有配置远程、没有上传或推送。", "link": "../README.md", "label": "查看代码与复跑命令"},
    ] + (extra_knowledge or [])
    if sequence_collection:
        knowledge.insert(0, {"title": "大规模来源装配轨迹", "body": f"新增 {sequence_collection['summary']['assembly_count']} 个完整、末帧网格去重的整件，每件记录独立OBJ、来源顺序、姿态轨迹及零件数量。序列和轨迹是研究流水线生成；源帧插值回放不是新增物理验证。", "link": sequence_collection["report_url"], "label": "查看整件、独立零件与来源轨迹"})
    if gallery_collection:
        knowledge.insert(0, {"title": "真实 STEP 与 OBJ 分开入库", "body": "600 个项目带发布者原始 STEP，240 个有组件层级，360 个为多实体设计。B-Rep 读取、独立文件覆盖、实例数、源统计差异和流程证据分开核验，不把有总模型写成可执行装配。", "link": gallery_collection["report_url"], "label": "查看 STEP / OBJ 逐套目录"})
    return {
        "meta": {"built_at": utc_now(), "target_new_assets": 100, "new_assets": len(new),
                 "new_unique_sha256": len({asset["sha256"] for asset in new}),
                 "site_direct_assets": source_counts["site_direct"],
                 "research_mirror_assets": source_counts["research_mirror"],
                 "open_supplement_assets": source_counts["open_supplement"],
                 "existing_assets": len(previous),
                 "preview_assets": sum(asset.get("preview_status") == "ok" for asset in assets),
                 "interactive_models": sum(bool(asset.get("mesh")) for asset in assets),
                 "new_model_previews": sum(bool(asset.get("mesh")) for asset in new),
                 "preview_status_counts": dict(Counter(asset.get("preview_status", "pending") for asset in assets)),
                 "new_formats": dict(Counter(asset["format"] for asset in new)),
                 "existing_formats": dict(Counter(asset["format"] for asset in previous)),
                 "formats": dict(Counter(asset["format"] for asset in assets)), "notes": notes},
        "assets": [{k: v for k, v in asset.items() if not k.startswith("_")}
                   for asset in interleave_categories(new) + previous],
        "sources": sources, "assemblies": assemblies,
        "sequence_collection": sequence_collection, "author_manual_collection": author_manual_collection,
        "gallery_collection": gallery_collection,
        "recovery": {"count": 10 if recovery_path.exists() else 0, "report_url": "step-recovery-10.html",
                     "html": recovery_path.read_text(encoding="utf-8") if recovery_path.exists() else None,
                     "notes": ["保持原有真实代码行号、原件/重建件标签和冻结/评价记录；这不是本轮新增下载。"]},
        "knowledge": knowledge,
    }


def render_atlas(payload, template, css, javascript, compress=False):
    serialized = json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(",", ":")).replace("<", "\\u003c")
    if compress:
        raw = serialized.encode("utf-8")
        serialized = json.dumps({"encoding": "gzip-base64", "uncompressed_bytes": len(raw),
                                 "payload_sha256": hashlib.sha256(raw).hexdigest(),
                                 "content": base64.b64encode(gzip.compress(raw, compresslevel=6, mtime=0)).decode("ascii")},
                                separators=(",", ":"))
    markers = {"__ATLAS_CSS__": css, "__ATLAS_JS__": javascript,
               "__ATLAS_DATA__": serialized}
    for marker in markers:
        if template.count(marker) != 1:
            raise ValueError("Expected one HTML placeholder: " + marker)
    for marker, replacement in markers.items():
        template = template.replace(marker, replacement)
    return template


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--new-only", action="store_true", help="First preview while historical import is being prepared")
    parser.add_argument("--import-legacy", action="store_true",
                        help="Explicitly import verified files from the parent cad_corpus; otherwise use the repository snapshot")
    parser.add_argument("--skip-previews", action="store_true")
    parser.add_argument("--plain-data", action="store_true", help="Larger uncompressed payload for browsers without DecompressionStream")
    parser.add_argument("--workers", type=int, default=3)
    parser.add_argument("--max-triangles", type=int, default=10000)
    parser.add_argument("--assembly-max-triangles", type=int, default=120000)
    parser.add_argument("--timeout", type=float, default=90)
    parser.add_argument("--output", type=Path, default=ROOT / "reports/cad-atlas.html")
    args = parser.parse_args(argv)
    if not 1 <= args.workers <= 4 or not 1 <= args.max_triangles <= 500000 or not 1 <= args.assembly_max_triangles <= 500000 or args.timeout <= 0:
        parser.error("Invalid preview concurrency, triangle budget or timeout")
    report = args.output.resolve()
    if report.parent != ROOT / "reports":
        parser.error("Keep the report in CADLearn/reports for stable local asset links")
    assets, collection = load_new_assets(ROOT, report)
    assemblies, knowledge = [], []
    if not args.new_only:
        from cadlearn.atlas_inventory import build_existing_assets
        old, assemblies, knowledge = build_existing_assets(ROOT, import_legacy=args.import_legacy)
        assets.extend(old)
    primary_stats = {case["primary_asset_id"]: case.get("xcaf_stats", {}) for case in assemblies}
    for asset in assets:
        if asset["id"] in primary_stats:
            asset["xcaf_stats"] = primary_stats[asset["id"]]
    verify_asset_files(assets)
    if not args.skip_previews:
        assets = generate_previews(assets, ROOT, Path(sys.executable), args.workers,
                                  args.max_triangles, args.assembly_max_triangles, args.timeout)
    payload = build_payload(assets, collection, ROOT, assemblies, knowledge, args.new_only)
    template = (ROOT / "web/cad-atlas.template.html").read_text(encoding="utf-8")
    css = (ROOT / "web/cad-atlas.css").read_text(encoding="utf-8")
    javascript = (ROOT / "web/cad-atlas.js").read_text(encoding="utf-8")
    html = render_atlas(payload, template, css, javascript, compress=not args.plain_data)
    report.parent.mkdir(parents=True, exist_ok=True)
    temporary = report.with_suffix(".html.part")
    temporary.write_text(html, encoding="utf-8")
    temporary.replace(report)
    receipt = {"built_at": payload["meta"]["built_at"], "report": report.relative_to(ROOT).as_posix(),
               "report_sha256": digest_file(report), "report_bytes": report.stat().st_size,
               "meta": payload["meta"], "assembly_count": len(assemblies),
               "inputs": [{"id": asset["id"], "sha256": asset["sha256"], "source_type": asset["source_type"],
                           "preview_status": asset.get("preview_status"), "mesh": bool(asset.get("mesh")),
                           "warnings": asset.get("warnings", [])} for asset in assets]}
    (report.parent / "cad-atlas-build.json").write_text(json.dumps(receipt, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"report": str(report), "bytes": report.stat().st_size,
                      "meta": payload["meta"], "assemblies": len(assemblies)}, ensure_ascii=False, indent=2), flush=True)


if __name__ == "__main__":
    main()
