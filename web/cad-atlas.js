(async () => {
  "use strict";

  const byId = id => document.getElementById(id);
  const array = value => Array.isArray(value) ? value : [];
  const object = value => value && typeof value === "object" && !Array.isArray(value) ? value : {};
  const string = value => typeof value === "string" ? value : "";
  const number = value => typeof value === "number" && Number.isFinite(value) ? value : null;
  const strings = value => array(value).filter(item => typeof item === "string" && item.trim());
  const count = value => number(value) !== null && value >= 0 ? Math.floor(value).toLocaleString("zh-CN") : "--";
  const clamp = (value, low, high) => Math.max(low, Math.min(high, value));
  const sourceTypeLabels = { site_direct: "原站下载", research_mirror: "研究镜像", open_supplement: "开放补充", existing: "旧资产" };
  const previewLabels = { ok: "已解析", failed: "解析失败", pending: "尚未解析", unsupported: "格式暂不支持" };
  async function readEmbeddedData() {
    const source = byId("atlas-data");
    const encoded = object(JSON.parse(source.textContent));
    source.textContent = "";
    if (encoded.encoding !== "gzip-base64") return encoded;
    if (typeof DecompressionStream !== "function" || !window.crypto || !window.crypto.subtle) throw new Error("浏览器不支持离线解压或摘要校验。请使用现代浏览器，或用 --plain-data 重建网页");
    const expected = encoded.uncompressed_bytes;
    if (!Number.isInteger(expected) || expected <= 0 || expected > 512 * 1024 * 1024 ||
        !/^[a-f0-9]{64}$/.test(string(encoded.payload_sha256)) || string(encoded.content).length > 256 * 1024 * 1024) throw new Error("内嵌压缩数据的大小或摘要无效");
    const binary = atob(string(encoded.content));
    const bytes = new Uint8Array(binary.length);
    for (let index = 0; index < binary.length; index++) bytes[index] = binary.charCodeAt(index);
    const reader = new Blob([bytes]).stream().pipeThrough(new DecompressionStream("gzip")).getReader();
    const chunks = [];
    let total = 0;
    for (;;) {
      const chunk = await reader.read();
      if (chunk.done) break;
      total += chunk.value.length;
      if (total > expected) { await reader.cancel(); throw new Error("内嵌数据解压超出声明的大小"); }
      chunks.push(chunk.value);
    }
    if (total !== expected) throw new Error("内嵌数据解压字节数不一致");
    const raw = new Uint8Array(total);
    let offset = 0;
    for (const chunk of chunks) { raw.set(chunk, offset); offset += chunk.length; }
    const digest = new Uint8Array(await crypto.subtle.digest("SHA-256", raw));
    const hex = Array.from(digest, value => value.toString(16).padStart(2, "0")).join("");
    if (hex !== encoded.payload_sha256) throw new Error("内嵌数据 SHA-256 校验失败");
    return object(JSON.parse(new TextDecoder("utf-8", {fatal: true}).decode(raw)));
  }
  let data = {};
  let dataError = "";
  try {
    data = await readEmbeddedData();
  } catch (error) {
    dataError = "内嵌数据读取失败：" + error.message + "。未使用示例数据补齐目录。";
  }
  const meta = object(data.meta);
  const assets = array(data.assets).map(object);
  const sources = array(data.sources).map(object);
  const assemblies = array(data.assemblies).map(object);
  const sequenceCollection = object(data.sequence_collection);
  const authorManualCollection = object(data.author_manual_collection);
  const galleryCollection = object(data.gallery_collection);
  const knowledge = array(data.knowledge).map(object);
  const recovery = object(data.recovery);
  const assetById = new Map();
  assets.forEach(asset => { if (string(asset.id) && !assetById.has(asset.id)) assetById.set(asset.id, asset); });
  const tabs = Array.from(document.querySelectorAll("[data-tab]"));
  const filters = {
    search: byId("asset-search"),
    category: byId("asset-category"),
    source: byId("asset-source"),
    format: byId("asset-format"),
    preview: byId("asset-preview")
  };
  const pageSize = 24;
  let visibleLimit = pageSize;
  let activeTab = "assets";
  let activeScope = "all";
  let assemblyContext = null;
  let recoveryMounted = false;
  let filterFrame = 0;

  function element(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }
  function safeUrl(value, allowDownloadData = false) {
    const candidate = string(value).trim();
    if (!candidate || /[\u0000-\u001f]/.test(candidate) || candidate.startsWith("//")) return "";
    if (/^data:/i.test(candidate)) {
      return allowDownloadData && /^data:application\/(?:octet-stream|step|stl|pdf|zip);base64,[A-Za-z0-9+/=\s]+$/i.test(candidate) ? candidate : "";
    }
    if (/^[a-z][a-z0-9+.-]*:/i.test(candidate) && !/^(?:https?|file):/i.test(candidate)) return "";
    try {
      const parsed = new URL(candidate, window.location.href);
      if (!["http:", "https:", "file:"].includes(parsed.protocol)) return "";
      return candidate;
    } catch (_) {
      return "";
    }
  }
  function imageSource(value) {
    const candidate = string(value);
    return /^data:image\/png;base64,[A-Za-z0-9+/=\s]+$/.test(candidate) ? candidate : "";
  }
  function makeLink(label, url, className, downloadName) {
    const href = safeUrl(url, Boolean(downloadName));
    if (!href) return null;
    const link = element("a", className, label);
    link.href = href;
    if (downloadName) {
      link.download = downloadName;
    } else {
      link.target = "_blank";
      link.rel = "noopener noreferrer";
    }
    return link;
  }
  function assetTitle(asset) {
    return string(asset.title) || string(asset.id) || "未命名资产";
  }
  function formatOf(asset) {
    return string(asset.format).toUpperCase() || "未知格式";
  }
  function typeLabel(asset) {
    return sourceTypeLabels[string(asset.source_type)] || "来源类型未确认";
  }
  function bytesLabel(value) {
    const size = number(value);
    if (size === null || size < 0) return "大小未记录";
    if (size < 1024) return size.toLocaleString("zh-CN") + " B";
    if (size < 1024 * 1024) return (size / 1024).toFixed(1) + " KB";
    if (size < 1024 * 1024 * 1024) return (size / (1024 * 1024)).toFixed(1) + " MB";
    return (size / (1024 * 1024 * 1024)).toFixed(2) + " GB";
  }
  function decimal(value) {
    return number(value) !== null ? value.toLocaleString("zh-CN", { maximumFractionDigits: 3 }) : "--";
  }
  function dateLabel(value) {
    if (!string(value)) return "时间未记录";
    const date = new Date(value);
    return Number.isFinite(date.getTime()) ? date.toLocaleString("zh-CN", {
      year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hour12: false, timeZone: "Asia/Shanghai"
    }) : value;
  }
  function vector(value) {
    return Array.isArray(value) && value.length === 3 && value.every(item => number(item) !== null) ? value : null;
  }
  function boundsOf(asset) {
    const geometryBounds = object(object(asset.geometry).bounds);
    const meshBounds = object(object(asset.mesh).bounds);
    return vector(geometryBounds.min) && vector(geometryBounds.max) ? geometryBounds : meshBounds;
  }
  function sizeOf(asset) {
    const bounds = boundsOf(asset);
    if (vector(bounds.size) && bounds.size.every(value => value >= 0)) return bounds.size;
    const low = vector(bounds.min), high = vector(bounds.max);
    return low && high && high.every((value, axis) => value >= low[axis]) ? high.map((value, axis) => value - low[axis]) : null;
  }
  function unitLabel(asset) {
    const unit = string(object(asset.geometry).unit);
    return unit === "mm" ? "mm" : unit === "source units" ? "源单位" : "单位未确认";
  }
  function externalStatus(stats) {
    const labels = {no_external_references: "无外部引用", resolved: "外部几何已确认", load_status_unavailable: "外部加载状态不可见，完整性未证实", unresolved: "仍有未解析外部引用"};
    return labels[string(stats.external_resolution_status)] || string(stats.external_resolution_status) || "未确认";
  }
  function externalUnconfirmed(stats) {
    return Boolean(string(stats.external_resolution_status)) && !["no_external_references", "resolved"].includes(stats.external_resolution_status);
  }
  function dimensionLabel(asset) {
    const size = sizeOf(asset);
    return size ? size.map(decimal).join(" × ") + " " + unitLabel(asset) : "尺寸未记录";
  }
  function hasMesh(asset) {
    const mesh = object(asset.mesh);
    return mesh.encoding === "base64-le" && string(mesh.vertices) && string(mesh.triangles) &&
      Number.isInteger(mesh.vertex_count) && mesh.vertex_count > 0 &&
      Number.isInteger(mesh.triangle_count) && mesh.triangle_count > 0;
  }
  function canPreview(asset) {
    return asset.preview_status === "ok" && Boolean(hasMesh(asset) || imageSource(asset.thumbnail));
  }
  function stateLabel(asset) {
    if (asset.preview_status === "failed") return "解析失败";
    if (hasMesh(asset) && asset.preview_status === "ok") return "可旋转 3D";
    if (imageSource(asset.thumbnail)) return "真实静态预览";
    return previewLabels[string(asset.preview_status)] || "未有解析记录";
  }
  function appendWarnings(container, values) {
    strings(values).forEach(value => container.append(element("p", "", value)));
  }
  function thumbnail(asset, emptyLabel) {
    const frame = element("span", "asset-thumbnail");
    const src = imageSource(asset && asset.thumbnail);
    if (src) {
      const image = element("img");
      image.src = src;
      image.alt = assetTitle(asset) + "的实际解析缩略图";
      image.loading = "lazy";
      image.decoding = "async";
      image.addEventListener("error", () => {
        image.remove();
        frame.append(emptyThumbnail("缩略图无法显示", "未用示意几何替代"));
      }, { once: true });
      frame.append(image);
    } else {
      frame.append(emptyThumbnail(emptyLabel || (asset && asset.preview_status === "failed" ? "解析失败" : "暂无真实预览"), "保留文件与来源记录"));
    }
    return frame;
  }
  function emptyThumbnail(label, note) {
    const empty = element("span", "thumbnail-empty");
    empty.append(element("strong", "", label), element("span", "", note));
    return empty;
  }
  function fillSelect(control, values, firstLabel) {
    control.replaceChildren();
    const all = element("option", "", firstLabel);
    all.value = "";
    control.append(all);
    Array.from(new Set(values.filter(Boolean))).sort((a, b) => a.localeCompare(b, "zh-CN")).forEach(value => {
      const option = element("option", "", value);
      option.value = value;
      control.append(option);
    });
  }
  function renderMeta() {
    byId("stat-new").textContent = count(meta.new_assets);
    byId("stat-direct").textContent = count(meta.site_direct_assets);
    const mirror = number(meta.research_mirror_assets), supplement = number(meta.open_supplement_assets);
    byId("stat-open").textContent = mirror !== null && supplement !== null ? count(mirror + supplement) : "--";
    byId("stat-legacy").textContent = count(meta.existing_assets);
    const newNotes = [];
    if (number(meta.target_new_assets) !== null) newNotes.push("本轮目标 " + count(meta.target_new_assets));
    if (number(meta.new_unique_sha256) !== null) newNotes.push("独立 SHA-256 " + count(meta.new_unique_sha256));
    byId("stat-new-note").textContent = newNotes.join(" · ") || "经文件收据核验";
    const boundary = ["原站、研究镜像与开放补充是本轮新下载的分项；旧资产单列，不计入本轮目标。"];
    if (mirror !== null && supplement !== null) boundary.push("镜像 " + count(mirror) + "，开放补充 " + count(supplement) + "。");
    if (number(meta.preview_assets) !== null) boundary.push("可预览记录 " + count(meta.preview_assets) + "。");
    byId("count-boundary").textContent = boundary.join(" ");
    const notes = strings(meta.notes);
    byId("meta-notes-wrap").hidden = !notes.length;
    notes.forEach(note => byId("meta-notes").append(element("li", "", note)));
    if (string(meta.built_at)) {
      byId("build-date").textContent = "构建于 " + dateLabel(meta.built_at);
      byId("footer-build").textContent = dateLabel(meta.built_at) + "（上海时间） · 不调用外部接口";
    }
    byId("tab-count-assets").textContent = count(assets.length);
    byId("tab-count-assemblies").textContent = count(assemblies.length + (number(object(sequenceCollection.summary).assembly_count) || 0) + (number(authorManualCollection.product_count) || 0) + (number(object(galleryCollection.summary).component_tree_count) || 0));
    byId("tab-count-recovery").textContent = number(recovery.count) !== null ? count(recovery.count) : "";
    byId("tab-count-sources").textContent = count(sources.length);
    if (dataError) {
      byId("app-status").hidden = false;
      byId("app-status").textContent = dataError;
    }
  }
  function matchesFilters(asset) {
    if (activeScope === "existing" && asset.source_type !== "existing") return false;
    if (activeScope === "new" && !["site_direct", "research_mirror", "open_supplement"].includes(asset.source_type)) return false;
    if (assemblyContext && !assemblyContext.ids.has(string(asset.id))) return false;
    if (filters.category.value && string(asset.category) !== filters.category.value) return false;
    if (filters.source.value && string(asset.source_site) !== filters.source.value) return false;
    if (filters.format.value && formatOf(asset) !== filters.format.value) return false;
    if (filters.preview.checked && !canPreview(asset)) return false;
    const term = filters.search.value.trim().toLocaleLowerCase();
    const text = [asset.title, asset.id, asset.category, asset.collection, asset.collection_label, asset.source_site, asset.source_url, asset.local_url, asset.format, asset.sha256, asset.license_label, typeLabel(asset)].filter(value => typeof value === "string").join(" ").toLocaleLowerCase();
    return !term || text.includes(term);
  }
  function makeAssetCard(asset) {
    const card = element("article", "asset-card");
    if (canPreview(asset)) card.classList.add("previewable");
    if (asset.preview_status === "failed") card.classList.add("failed");
    const open = element("button", "asset-open");
    open.type = "button";
    open.setAttribute("aria-label", "查看资产：" + assetTitle(asset));
    const preview = thumbnail(asset);
    preview.append(element("span", "asset-format", formatOf(asset)));
    const body = element("span", "asset-body");
    body.append(element("span", "asset-title", assetTitle(asset)));
    body.append(element("span", "asset-source", string(asset.source_site) || "来源未记录"));
    open.append(preview, body);
    open.addEventListener("click", () => openDetail(asset, open));
    const details = element("div", "asset-metadata");
    const category = element("div", "asset-category");
    category.append(element("span", "", string(asset.category) || "分类未记录"), element("span", "", bytesLabel(asset.bytes)));
    details.append(category, element("span", "asset-dimensions", dimensionLabel(asset)));
    const state = element("div", "asset-state");
    state.append(element("span", "asset-state-label", stateLabel(asset)), element("span", "small-label", typeLabel(asset)));
    details.append(state);
    card.append(open, details);
    return card;
  }
  function applyFilters(resetPage = false) {
    if (resetPage) visibleLimit = pageSize;
    const matching = assets.filter(matchesFilters);
    // Existing files stay visible, but never pad the new-download batch.
    matching.sort((a, b) => Number(a.source_type === "existing") - Number(b.source_type === "existing"));
    const fragment = document.createDocumentFragment();
    matching.slice(0, visibleLimit).forEach(asset => fragment.append(makeAssetCard(asset)));
    byId("asset-grid").replaceChildren(fragment);
    byId("assets-empty").hidden = matching.length > 0;
    byId("asset-result-count").textContent = count(matching.length) + " 项匹配 / " + count(assets.length) + " 项目录记录";
    byId("load-more-assets").hidden = visibleLimit >= matching.length;
    byId("load-more-assets").textContent = "显示更多资产（剩余 " + count(Math.max(0, matching.length - visibleLimit)) + "）";
    byId("asset-page-note").textContent = matching.length ? "当前显示 " + count(Math.min(visibleLimit, matching.length)) + " 项；搜索和筛选覆盖全部目录。" : "";
    byId("asset-context").hidden = !assemblyContext;
    if (assemblyContext) {
      const included = assets.filter(asset => assemblyContext.ids.has(string(asset.id))).length;
      byId("asset-context-label").textContent = assemblyContext.title + " · 相关文件筛选（目录中 " + count(included) + " / 引用 " + count(assemblyContext.ids.size) + "）";
    }
    document.querySelectorAll("[data-scope]").forEach(button => button.setAttribute("aria-pressed", String(button.dataset.scope === activeScope)));
  }
  function scheduleFilters() {
    if (filterFrame) cancelAnimationFrame(filterFrame);
    filterFrame = requestAnimationFrame(() => { filterFrame = 0; applyFilters(true); });
  }
  function resetFilters(clearContext = true) {
    filters.search.value = "";
    filters.category.value = "";
    filters.source.value = "";
    filters.format.value = "";
    filters.preview.checked = false;
    activeScope = "all";
    if (clearContext) assemblyContext = null;
    applyFilters(true);
  }
  function selectTab(name, focus = false, updateHash = true) {
    if (!tabs.some(tab => tab.dataset.tab === name)) name = "assets";
    activeTab = name;
    tabs.forEach(tab => {
      const selected = tab.dataset.tab === name;
      tab.setAttribute("aria-selected", String(selected));
      tab.tabIndex = selected ? 0 : -1;
      byId("panel-" + tab.dataset.tab).hidden = !selected;
      if (selected && focus) tab.focus({ preventScroll: true });
    });
    if (name === "recovery") mountRecovery();
    if (updateHash && window.location.hash !== "#" + name) {
      try { window.history.replaceState(null, "", "#" + name); } catch (_) { /* Sandboxed local files may not expose history. */ }
    }
  }
  function viewParts(assembly) {
    const ids = new Set(strings(assembly.related_asset_ids || assembly.part_asset_ids));
    resetFilters();
    assemblyContext = { ids, title: string(assembly.title) || "装配样本" };
    applyFilters(true);
    selectTab("assets");
    byId("panel-assets").scrollIntoView({ behavior: "auto", block: "start" });
    filters.search.focus({ preventScroll: true });
  }
  function makeAssemblyCard(assembly) {
    const card = element("article", "assembly-card");
    const primary = assetById.get(string(assembly.primary_asset_id));
    const cover = element("div", "assembly-cover");
    if (string(assembly.motion_poster).startsWith("data:image/jpeg;base64,")) {
      const preview = element("div", "asset-thumbnail");
      const image = element("img");
      image.src = assembly.motion_poster;
      image.alt = string(assembly.title) + "的真实分件场景最终整件预览";
      image.loading = "lazy";
      preview.append(image);
      cover.append(preview);
    } else cover.append(thumbnail(primary || {}, "初版主文件曲面预览未通过"));
    const heading = element("div", "assembly-title-wrap");
    heading.append(element("span", "small-label", string(assembly.domain) || "领域未记录"));
    heading.append(element("h3", "", string(assembly.title) || string(assembly.id) || "未命名装配样本"));
    heading.append(element("p", "subtle", primary ? assetTitle(primary) : "主文件尚未收入可视化目录"));
    cover.append(heading);
    const body = element("div", "assembly-body");
    const measures = element("dl", "assembly-counts");
    [["来源文件", assembly.file_count], ["STEP 文件", assembly.step_count], ["明确独立件", strings(assembly.part_asset_ids).length]].forEach(([label, value]) => {
      const item = element("div");
      item.append(element("dt", "", label), element("dd", "", count(value)));
      measures.append(item);
    });
    body.append(measures);
    const xcafStats = object(assembly.xcaf_stats);
    if (externalUnconfirmed(xcafStats)) body.append(element("p", "pill warning", externalStatus(xcafStats)));
    if (string(assembly.description)) body.append(element("p", "assembly-summary", assembly.description));
    const actions = element("div", "assembly-actions");
    const motionLink = makeLink("装配动画 / 视频", assembly.motion_url, "button");
    if (motionLink) actions.append(motionLink);
    const mainButton = element("button", "button", primary ? "查看主文件" : "主文件未收录");
    mainButton.type = "button";
    mainButton.disabled = !primary;
    if (primary) mainButton.addEventListener("click", () => openDetail(primary, mainButton));
    actions.append(mainButton);
    const ids = strings(assembly.related_asset_ids || assembly.part_asset_ids);
    if (ids.length) {
      const partsButton = element("button", "button button-quiet", "浏览相关文件");
      partsButton.type = "button";
      partsButton.addEventListener("click", () => viewParts(assembly));
      actions.append(partsButton);
    }
    const sourceLink = makeLink("来源", assembly.source_url, "text-link");
    const readmeLink = makeLink("样本说明", assembly.readme_url, "text-link");
    if (sourceLink) actions.append(sourceLink);
    if (readmeLink) actions.append(readmeLink);
    body.append(actions);
    const warnings = element("div", "warning-notes");
    appendWarnings(warnings, assembly.warnings);
    if (warnings.childElementCount) body.append(warnings);
    if (ids.length) {
      const details = element("details", "card-details");
      details.append(element("summary", "", "相关文件与来源角色"));
      const parts = element("ul", "part-list");
      const relatedRows = array(assembly.related_files).map(object);
      const rows = relatedRows.length ? relatedRows : ids.map(id => ({asset_id: id}));
      rows.forEach(sourceRow => {
        const row = element("li");
        const id = string(sourceRow.asset_id);
        const part = assetById.get(id);
        if (part) {
          const roles = {part: "独立件", component: "组件", reference: "参考", assembly: "总装", archive: "压缩包"};
          const sourceRole = string(sourceRow.role) || string(part.source_role);
          const role = roles[sourceRole] || sourceRole || "来源角色未确认";
          let filename = string(sourceRow.source_path).split("/").pop() || string(sourceRow.local_url).split("/").pop() || assetTitle(part);
          try { filename = decodeURIComponent(filename); } catch (_) { /* Preserve the published literal filename. */ }
          const selected = {...part, title: filename, source_role: sourceRole, source_path: sourceRow.source_path || part.source_path, local_url: sourceRow.local_url || part.local_url};
          const button = element("button", "text-button", filename + " · " + formatOf(part) + " · " + role);
          button.type = "button";
          button.addEventListener("click", () => openDetail(selected, button));
          row.append(button);
        } else {
          row.textContent = id + " · 此文件未嵌入资产目录";
        }
        parts.append(row);
      });
      details.append(parts);
      body.append(details);
    }
    if (Object.keys(xcafStats).length) {
      const details = element("details", "card-details");
      details.append(element("summary", "", "XCAF 结构与完整性记录"));
      const record = element("dl", "detail-measures");
      detailMeasure(record, "装配 / 几何叶定义", count(xcafStats.assembly_definition_count) + " / " + count(xcafStats.geometric_leaf_definition_count), true);
      detailMeasure(record, "叶实例", count(xcafStats.leaf_occurrence_count), true);
      detailMeasure(record, "外部引用状态", externalStatus(xcafStats));
      detailMeasure(record, "未解析 / 未证实外部引用", count(xcafStats.unresolved_external_reference_count) + " / " + count(xcafStats.unconfirmed_external_reference_count), true);
      details.append(record, element("p", "assembly-summary", "来自冻结的源文件审计；产品定义、实例和BRep实体均不等于独立物理零件。能预览已转移几何不证明装配完整或流程可行。"));
      body.append(details);
    }
    card.append(cover, body);
    return card;
  }
  function renderAssemblies() {
    const gallerySummary = object(galleryCollection.summary);
    if (number(gallerySummary.assembly_count) > 0) {
      byId("gallery-collection").hidden = false;
      const summary = byId("gallery-collection-summary");
      summary.append(element("strong", "", count(gallerySummary.assembly_count) + " 个项目带原始 STEP，不是 OBJ 转换"));
      summary.append(element("p", "", count(gallerySummary.component_tree_count) + " 个有组件层级、" + count(gallerySummary.multi_body_design_count) + " 个为多实体设计；共 " + count(gallerySummary.independent_body_step_files) + " 个独立几何体 STEP。全部总模型读取成功，" + count(gallerySummary.brep_invalid_count) + " 个 B-Rep 检查不通过。没有发布者装配流程，实例不等于制造 BOM。多实体设计不计入本栏装配数量。"));
      const actions = byId("gallery-collection-actions");
      for (const [label, url] of [["进入 STEP / OBJ 格式目录", galleryCollection.report_url], ["逐套格式与数量 CSV", galleryCollection.csv_url], ["总模型 CAD 检查", galleryCollection.audit_url]]) {
        const link = makeLink(label, url, "button"); if (link) actions.append(link);
      }
      const fragment = document.createDocumentFragment();
      array(galleryCollection.featured_cases).map(object).forEach(row => {
        const card = element("article", "assembly-card"), cover = element("div", "assembly-cover");
        const imageUrl = safeUrl(row.thumbnail_url);
        if (imageUrl) { const image = element("img"); image.src = imageUrl; image.loading = "lazy"; image.alt = string(row.title) + "发布者原始 CAD 预览"; cover.append(image); }
        const body = element("div", "assembly-body");
        body.append(element("span", "small-label", "STEP / B-Rep / 组件层级"), element("h3", "", row.title));
        body.append(element("p", "assembly-summary", count(row.count_value) + " 个独立几何体 STEP，" + count(row.geometry_body_instance_count) + " 个几何实例；" + array(row.categories).join(" / ") + "（发布者标签，非行业认证）。"));
        const link = makeLink("查看总模型与独立 STEP", galleryCollection.report_url + "?case=" + encodeURIComponent(row.id), "button"); if (link) body.append(link);
        card.append(cover, body); fragment.append(card);
      });
      byId("gallery-featured-grid").replaceChildren(fragment);
    }
    const seqSummary = object(sequenceCollection.summary);
    const seqCount = number(seqSummary.assembly_count) || 0;
    if (seqCount >= 500) {
      byId("sequence-collection").hidden = false;
      const summary = byId("sequence-collection-summary");
      summary.append(element("strong", "", count(seqCount) + " 个整件带来源装配轨迹"));
      summary.append(element("p", "", "共 " + count(seqSummary.part_instance_count) + " 个独立零件实例；按零件数分层采集，逐件核对来源顺序与末帧。隔离不一致 " + count(sequenceCollection.excluded_invalid_count) + " 件、重复末帧网格 " + count(sequenceCollection.excluded_duplicate_count) + " 件。原厂工艺、本地物理复验均不由此自动成立。"));
      const actions = byId("sequence-collection-actions");
      for (const [label, url] of [["浏览全部整件与来源轨迹", sequenceCollection.report_url], ["下载逐件来源 / 零件数 CSV", sequenceCollection.csv_url], ["查看入库质量审计", sequenceCollection.audit_url]]) {
        const link = makeLink(label, url, "button"); if (link) actions.append(link);
      }
      const featured = document.createDocumentFragment();
      array(sequenceCollection.featured_cases).map(object).forEach(row => {
        const card = element("article", "assembly-card"), cover = element("div", "assembly-cover");
        const imageUrl = safeUrl(row.thumbnail_url);
        if (imageUrl) { const image = element("img"); image.src = imageUrl; image.loading = "lazy"; image.alt = string(row.title) + "源末帧网格抽样缩略图"; cover.append(image); }
        const body = element("div", "assembly-body"); body.append(element("span", "small-label", "ASSEMBLYBENCH / 来源生成轨迹"), element("h3", "", row.title));
        body.append(element("p", "assembly-summary", count(row.part_instance_count) + " 个零件实例 / " + count(row.independent_part_file_count) + " 个独立 OBJ。真实零件沿来源轨迹回放，未做本地物理复验。"));
        const link = makeLink("查看整件 / 零件 / 装配轨迹", sequenceCollection.report_url + "?case=" + encodeURIComponent(row.id), "button"); if (link) body.append(link);
        card.append(cover, body); featured.append(card);
      });
      byId("sequence-featured-grid").replaceChildren(featured);
    }
    if (number(authorManualCollection.product_count) > 0) {
      byId("author-manual-collection").hidden = false;
      const fragment = document.createDocumentFragment();
      array(authorManualCollection.cases).map(object).forEach(row => {
        const card = element("article", "assembly-card"), body = element("div", "assembly-body");
        const imageUrl = safeUrl(row.thumbnail_url);
        if (imageUrl) { const cover = element("div", "assembly-cover"), image = element("img"); image.src = imageUrl; image.loading = "lazy"; image.alt = string(row.title) + "原厂装配说明图，不是三维模型预览"; cover.append(image); card.append(cover); }
        body.append(element("span", "small-label", "IKEA / 作者说明书"), element("h3", "", row.title));
        const physical = number(row.model_part_instance_count);
        body.append(element("p", "assembly-summary", physical !== null ? count(physical) + " 个模型显示实例；核对范围与未解问题见下方计数记录。" : "OBJ 有 " + count(row.obj_object_count) + " 个几何标签；模型零件数尚未核实，标签数不当作 BOM。"));
        const manualCount = number(row.manual_bom_count);
        if (manualCount !== null) body.append(element("p", "assembly-summary", "原厂说明书口径：" + count(manualCount) + " 个客户装配单元，由审阅者汇总；不是制造用完整 BOM。"));
        if (string(row.count_note)) {
          const detail = element("details");
          detail.append(element("summary", "", "零件数量口径与未解问题"), element("p", "assembly-summary", row.count_note));
          body.append(detail);
        }
        body.append(element("p", "assembly-summary", "产品保留 " + count(row.variant_count) + " 个版本，整件只计一次。原厂 PDF 提供装配步骤，没有机器可执行轨迹。"));
        const actions = element("div", "assembly-actions");
        for (const [label, url] of [["查看原厂装配 PDF", row.manual_url], ["下载原始 OBJ 压缩包", row.model_archive_url], ["来源", row.source_url]]) { const link = makeLink(label, url, "button"); if (link) actions.append(link); }
        body.append(actions); card.append(body); fragment.append(card);
      });
      byId("author-manual-grid").replaceChildren(fragment);
    }
    const fragment = document.createDocumentFragment();
    assemblies.forEach(assembly => fragment.append(makeAssemblyCard(assembly)));
    byId("assembly-grid").replaceChildren(fragment);
    byId("assemblies-empty").hidden = assemblies.length > 0;
  }
  function statusClass(source) {
    const status = string(source.status).toLowerCase();
    return /block|restrict|login|account|stop|captcha|fail|denied|limit/.test(status) ? "pill warning" : "pill neutral";
  }
  function renderSources() {
    const fragment = document.createDocumentFragment();
    sources.forEach(source => {
      const card = element("article", "source-card");
      const header = element("div", "source-header");
      const heading = element("div");
      heading.append(element("h3", "", string(source.name) || string(source.id) || "未命名来源"));
      const url = makeLink(string(source.url) || "来源主页", source.url, "subtle");
      if (url) heading.append(url);
      const measured = element("div", "source-count");
      measured.append(element("strong", "", count(source.downloaded_assets)), element("span", "", "记录下载数"));
      header.append(heading, measured);
      const body = element("div", "source-body");
      body.append(element("span", statusClass(source), string(source.status_label) || string(source.status) || "状态未核实"));
      if (string(source.reason)) body.append(element("p", "", source.reason));
      const links = element("div", "source-links");
      array(source.evidence).map(object).forEach(evidence => {
        const link = makeLink(string(evidence.label) || "核验依据", evidence.url);
        if (link) links.append(link);
      });
      if (links.childElementCount) body.append(links);
      body.append(element("div", "source-evidence", "核验时间：" + dateLabel(source.checked_at) + "。数量以该来源记录为准，不与其它来源替换计数。"));
      card.append(header, body);
      fragment.append(card);
    });
    byId("source-grid").replaceChildren(fragment);
    byId("sources-empty").hidden = sources.length > 0;
  }
  function appendInline(container, text) {
    const pieces = string(text).split(/(\x60[^\x60]+\x60|\*\*[^*]+\*\*)/g);
    pieces.forEach(piece => {
      if (/^\x60[^\x60]+\x60$/.test(piece)) container.append(element("code", "", piece.slice(1, -1)));
      else if (/^\*\*[^*]+\*\*$/.test(piece)) container.append(element("strong", "", piece.slice(2, -2)));
      else container.append(document.createTextNode(piece));
    });
  }
  function markdownBody(text) {
    const wrapper = element("div", "knowledge-content");
    const lines = string(text).replace(/\r\n/g, "\n").split("\n");
    let paragraph = [];
    let list = null;
    let fence = false;
    let code = [];
    const flushParagraph = () => {
      if (!paragraph.length) return;
      const node = element("p");
      appendInline(node, paragraph.join(" "));
      wrapper.append(node);
      paragraph = [];
    };
    const flushCode = () => {
      const pre = element("pre");
      pre.append(element("code", "", code.join("\n")));
      wrapper.append(pre);
      code = [];
    };
    lines.forEach(line => {
      if (/^\s*\x60{3}/.test(line)) {
        flushParagraph();
        list = null;
        if (fence) flushCode();
        fence = !fence;
        return;
      }
      if (fence) { code.push(line); return; }
      if (!line.trim()) { flushParagraph(); list = null; return; }
      const heading = line.match(/^#{1,6}\s+(.+)$/);
      const unordered = line.match(/^\s*[-*]\s+(.+)$/);
      const ordered = line.match(/^\s*\d+\.\s+(.+)$/);
      if (heading) {
        flushParagraph();
        list = null;
        const node = element("h4");
        appendInline(node, heading[1]);
        wrapper.append(node);
      } else if (unordered || ordered) {
        flushParagraph();
        const tag = unordered ? "UL" : "OL";
        if (!list || list.tagName !== tag) { list = element(tag.toLowerCase()); wrapper.append(list); }
        const item = element("li");
        appendInline(item, (unordered || ordered)[1]);
        list.append(item);
      } else {
        list = null;
        paragraph.push(line.trim());
      }
    });
    flushParagraph();
    if (fence) flushCode();
    return wrapper;
  }
  function renderKnowledge() {
    const fragment = document.createDocumentFragment();
    knowledge.forEach(entry => {
      const card = element("article", "knowledge-card");
      card.append(element("span", "small-label", string(entry.label) || "KNOWLEDGE NOTE"));
      card.append(element("h3", "", string(entry.title) || "未命名知识条目"));
      if (string(entry.body)) card.append(markdownBody(entry.body));
      const link = makeLink(string(entry.label) || "打开完整文档", entry.link);
      if (link) {
        const links = element("div", "knowledge-links");
        links.append(link);
        card.append(links);
        card.append(element("span", "knowledge-path", string(entry.link)));
      }
      fragment.append(card);
    });
    byId("knowledge-grid").replaceChildren(fragment);
    byId("knowledge-empty").hidden = knowledge.length > 0;
  }
  function prepareRecovery() {
    const actions = byId("recovery-actions");
    const link = makeLink("打开完整 STEP 恢复报告", recovery.report_url, "button");
    if (link) actions.append(link);
    actions.append(element("p", "", "内嵌报告保留原件 / 重建件、真实代码行号与原有同步 3D 对照。"));
    const notes = strings(recovery.notes);
    notes.push("内嵌报告用于查看与对照；原件、重建程序和生成件请打开完整报告下载。复制结果受浏览器剪贴板权限影响，若内容未更新，请下载 .py 文件。");
    if (notes.length) {
      const list = element("ul", "recovery-notes");
      notes.forEach(note => list.append(element("li", "", note)));
      byId("recovery-intro").append(list);
    }
    byId("recovery-empty").hidden = Boolean(string(recovery.html));
  }
  function mountRecovery() {
    if (recoveryMounted || !string(recovery.html)) return;
    recoveryMounted = true;
    const frame = element("iframe", "recovery-embed");
    frame.title = "STEP 恢复实验完整离线报告";
    frame.setAttribute("sandbox", "allow-scripts allow-downloads allow-popups");
    frame.setAttribute("referrerpolicy", "no-referrer");
    frame.srcdoc = recovery.html;
    byId("recovery-grid").append(frame);
  }

  const dialog = byId("asset-dialog");
  const canvas = byId("detail-canvas-a");
  const fallbackImage = byId("detail-fallback-a");
  const emptyView = byId("detail-empty-a");
  const defaultCamera = () => ({ azimuth: -56 * Math.PI / 180, elevation: 23 * Math.PI / 180, zoom: 1 });
  let camera = defaultCamera();
  let renderer = null;
  let rendererAttempted = false;
  let renderFailure = "";
  let currentAsset = null;
  let opener = null;
  let ready = false;
  let frameRequested = false;
  let viewerGeneration = 0;
  const pointers = new Map();
  let pinchDistance = 0;

  function detailMeasure(container, label, value, numeric = false) {
    container.append(element("dt", "", label), element("dd", numeric ? "numeric" : "", value));
  }
  function validityLabel(value) {
    return value === true ? "有效" : value === false ? "无效 / 需修复" : "未验证";
  }
  function displayRecord(asset) {
    return {
      id: asset.id, title: asset.title, category: asset.category,
      collection: asset.collection, collection_label: asset.collection_label,
      source_type: asset.source_type, source_site: asset.source_site, source_url: asset.source_url,
      local_url: asset.local_url, download_url: asset.download_url,
      format: asset.format, bytes: asset.bytes, sha256: asset.sha256,
      source_revision: asset.source_revision, source_path: asset.source_path,
      source_role: asset.source_role, source_roles: asset.source_roles,
      assembly_roles: asset.assembly_roles, provenance: asset.provenance,
      xcaf_stats: asset.xcaf_stats,
      license_label: asset.license_label, rights_status: asset.rights_status,
      license_evidence_url: asset.license_evidence_url,
      license_header_url: asset.license_header_url,
      preview_status: asset.preview_status, warnings: asset.warnings, geometry: asset.geometry,
      preview_receipt: asset.preview_receipt,
      mesh: asset.mesh ? { encoding: object(asset.mesh).encoding, vertex_count: object(asset.mesh).vertex_count, triangle_count: object(asset.mesh).triangle_count, bounds: object(asset.mesh).bounds, note: "显示记录省略网格与缩略图 base64 内容。" } : null
    };
  }
  function renderDetailInfo(asset) {
    const geometry = object(asset.geometry);
    const isDrawing = ["PDF", "DXF"].includes(formatOf(asset));
    const xcafStats = object(asset.xcaf_stats);
    const incomplete = externalUnconfirmed(xcafStats);
    byId("detail-title").textContent = assetTitle(asset);
    byId("detail-kicker").textContent = typeLabel(asset) + " / " + formatOf(asset);
    byId("detail-subtitle").textContent = [asset.category, asset.collection_label || asset.collection, bytesLabel(asset.bytes)].filter(value => typeof value === "string" && value).join(" · ");
    byId("detail-visual-label-a").textContent = isDrawing ? (formatOf(asset) === "PDF" ? "真实文档首页 · 二维预览" : "真实模型空间 · 二维预览") : (incomplete ? "已转移几何 · 装配完整性未证实 · " : "实际解析网格 · ") + unitLabel(asset);
    fallbackImage.alt = assetTitle(asset) + "的真实静态预览";
    const measures = byId("detail-measures");
    measures.replaceChildren();
    detailMeasure(measures, "包围盒尺寸 X × Y × Z", dimensionLabel(asset), true);
    const isBrep = ["STEP", "STP"].includes(formatOf(asset));
    detailMeasure(measures, isBrep ? "BRep 有效性" : "源网格 / 格式检查", validityLabel(geometry.valid));
    detailMeasure(measures, "实体 / 面", count(geometry.solids) + " / " + count(geometry.faces), true);
    detailMeasure(measures, "显示顶点 / 三角形", count(geometry.vertices) + " / " + count(geometry.triangles), true);
    detailMeasure(measures, "解析状态", stateLabel(asset));
    if (Object.keys(xcafStats).length) {
      detailMeasure(measures, "外部引用完整性", externalStatus(xcafStats));
      detailMeasure(measures, "冻结审计：未解析 / 未证实外部引用", count(xcafStats.unresolved_external_reference_count) + " / " + count(xcafStats.unconfirmed_external_reference_count), true);
    }
    const provenance = byId("detail-provenance");
    provenance.replaceChildren();
    detailMeasure(provenance, "实际来源", string(asset.source_site) || "来源未记录");
    detailMeasure(provenance, "收集口径", typeLabel(asset));
    detailMeasure(provenance, "许可标签", string(asset.license_label) || "许可未确认");
    detailMeasure(provenance, "权利状态", string(asset.rights_status) || "未确认");
    detailMeasure(provenance, "SHA-256", string(asset.sha256) || "未记录", true);
    const warnings = byId("detail-warnings");
    warnings.replaceChildren();
    appendWarnings(warnings, asset.warnings);
    if (incomplete) warnings.append(element("p", "", "XCAF外部几何完整性未证实。画面仅展示实际已转移的几何，不宣称它是完整整件；完整零件对应和装配顺序尚未验证。"));
    if (!string(asset.license_label) || !string(asset.rights_status)) warnings.append(element("p", "", "许可或权利状态未完整确认；不要默认用于训练或再发布。"));
    if (geometry.valid === false) warnings.append(element("p", "", isBrep ? "BRep记录为无效。能显示网格不代表原始CAD已通过有效性检查。" : "源网格含问题面。显示仅清理零面积退化片，不代表原始文件已修复，也不证明闭合/流形或制造有效性。"));
    if (!hasMesh(asset)) warnings.append(element("p", "", isDrawing ? "此资产是二维文档或图纸，仅展示真实静态预览，不推定三维形状。" : "此资产没有可用的内嵌显示网格；不生成替代形状。"));
    if (geometry.unit !== "mm" && formatOf(asset) !== "PDF") warnings.append(element("p", "", "坐标单位未确认是毫米；尺寸按来源单位显示，未擅自转换。"));
    const actions = byId("detail-actions");
    actions.replaceChildren();
    const localUrl = safeUrl(asset.local_url, true);
    let downloadName = string(asset.local_url).split("/").pop() || assetTitle(asset) + "." + formatOf(asset).toLowerCase();
    try { downloadName = decodeURIComponent(downloadName); } catch (_) { /* Keep the literal source filename. */ }
    const localLink = localUrl ? makeLink("下载本地原始文件", localUrl, "button", downloadName) : null;
    const remoteLink = !localLink ? makeLink("打开下载入口", asset.download_url, "button") : null;
    if (localLink) actions.append(localLink);
    if (remoteLink) actions.append(remoteLink);
    const sourceLink = makeLink("查看来源页", asset.source_url, "button button-quiet");
    const evidenceLink = makeLink("查看许可依据", asset.license_evidence_url, "button button-quiet");
    const headerLink = makeLink("查看文件头声明", asset.license_header_url, "button button-quiet");
    if (sourceLink) actions.append(sourceLink);
    if (evidenceLink) actions.append(evidenceLink);
    if (headerLink) actions.append(headerLink);
    if (!localLink && !remoteLink) actions.append(element("p", "subtle", "没有可确认的下载链接。"));
    byId("detail-record").textContent = JSON.stringify(displayRecord(asset), null, 2);
    byId("detail-record-wrap").open = false;
  }
  function decodeArray(encoded, expectedCount, stride, kind) {
    if (!Number.isInteger(expectedCount) || expectedCount <= 0 || expectedCount > 1000000) throw new Error("显示网格计数无效或过大");
    const binary = atob(string(encoded));
    const count = expectedCount * stride;
    if (binary.length !== count * 4) throw new Error("显示网格 base64 字节数与计数不一致");
    const buffer = new ArrayBuffer(binary.length);
    const bytes = new Uint8Array(buffer);
    for (let index = 0; index < binary.length; index++) bytes[index] = binary.charCodeAt(index);
    const view = new DataView(buffer);
    const result = kind === "float" ? new Float32Array(count) : new Uint32Array(count);
    for (let index = 0; index < count; index++) result[index] = kind === "float" ? view.getFloat32(index * 4, true) : view.getUint32(index * 4, true);
    return result;
  }
  const dot = (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
  const cross = (a, b) => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
  const normalize = value => {
    const length = Math.hypot(...value) || 1;
    return value.map(item => item / length);
  };
  function multiply(a, b) {
    const out = new Float32Array(16);
    for (let column = 0; column < 4; column++) for (let row = 0; row < 4; row++) for (let index = 0; index < 4; index++) out[column * 4 + row] += a[index * 4 + row] * b[column * 4 + index];
    return out;
  }
  function viewMatrix() {
    const direction = [Math.cos(camera.elevation) * Math.cos(camera.azimuth), Math.cos(camera.elevation) * Math.sin(camera.azimuth), Math.sin(camera.elevation)];
    const eye = direction.map(value => value * 5);
    const right = normalize(cross([0, 0, 1], direction));
    const up = cross(direction, right);
    return new Float32Array([
      right[0], up[0], direction[0], 0, right[1], up[1], direction[1], 0, right[2], up[2], direction[2], 0,
      -dot(right, eye), -dot(up, eye), -dot(direction, eye), 1
    ]);
  }
  function orthographic(aspect) {
    const extent = 1.85 / camera.zoom;
    const x = aspect >= 1 ? extent * aspect : extent;
    const y = aspect >= 1 ? extent : extent / aspect;
    const near = 0.1, far = 12;
    return new Float32Array([1 / x, 0, 0, 0, 0, 1 / y, 0, 0, 0, 0, -2 / (far - near), 0, 0, 0, -(far + near) / (far - near), 1]);
  }
  function createRenderer() {
    const gl = canvas.getContext("webgl", { alpha: false, antialias: true, depth: true });
    if (!gl) throw new Error("浏览器没有可用的 WebGL 上下文");
    function shader(type, source) {
      const result = gl.createShader(type);
      if (!result) throw new Error("GPU 无法创建着色器");
      gl.shaderSource(result, source);
      gl.compileShader(result);
      if (!gl.getShaderParameter(result, gl.COMPILE_STATUS)) {
        const message = gl.getShaderInfoLog(result);
        gl.deleteShader(result);
        throw new Error(message || "着色器编译失败");
      }
      return result;
    }
    const vertex = shader(gl.VERTEX_SHADER, "attribute vec3 a_position; attribute vec3 a_normal; uniform mat4 u_mvp; uniform mat3 u_normal; varying vec3 v_normal; void main(){ v_normal=u_normal*a_normal; gl_Position=u_mvp*vec4(a_position,1.0); }");
    const fragment = shader(gl.FRAGMENT_SHADER, "precision mediump float; varying vec3 v_normal; uniform vec3 u_color; void main(){ vec3 n=normalize(v_normal); vec3 light=normalize(vec3(-0.3,0.55,1.0)); float shade=0.34+0.66*abs(dot(n,light)); gl_FragColor=vec4(u_color*shade,1.0); }");
    const program = gl.createProgram();
    if (!program) throw new Error("GPU 无法创建显示程序");
    gl.attachShader(program, vertex);
    gl.attachShader(program, fragment);
    gl.linkProgram(program);
    gl.deleteShader(vertex);
    gl.deleteShader(fragment);
    if (!gl.getProgramParameter(program, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(program) || "显示程序链接失败");
    const positions = gl.getAttribLocation(program, "a_position");
    const normals = gl.getAttribLocation(program, "a_normal");
    const mvp = gl.getUniformLocation(program, "u_mvp");
    const normalMatrix = gl.getUniformLocation(program, "u_normal");
    const color = gl.getUniformLocation(program, "u_color");
    let buffer = null;
    let vertexCount = 0;
    return {
      clearMesh() {
        if (buffer) gl.deleteBuffer(buffer);
        buffer = null;
        vertexCount = 0;
      },
      setMesh(asset) {
        this.clearMesh();
        const mesh = object(asset.mesh);
        if (mesh.encoding !== "base64-le") throw new Error("网格编码不是 base64-le");
        const points = decodeArray(mesh.vertices, mesh.vertex_count, 3, "float");
        const triangles = decodeArray(mesh.triangles, mesh.triangle_count, 3, "uint");
        if (!points.every(Number.isFinite)) throw new Error("显示顶点含无效坐标");
        const bounds = object(mesh.bounds);
        const low = vector(bounds.min), high = vector(bounds.max);
        if (!low || !high || high.some((value, axis) => value < low[axis])) throw new Error("显示网格包围盒缺失或无效");
        const extent = Math.max(...high.map((value, axis) => value - low[axis]));
        if (!(extent > 0)) throw new Error("显示网格包围盒没有有效尺寸");
        const center = low.map((value, axis) => (value + high[axis]) / 2);
        const scale = 2 / extent;
        const values = new Float32Array(mesh.triangle_count * 18);
        let cursor = 0;
        for (let index = 0; index < triangles.length; index += 3) {
          const vertices = [];
          for (let corner = 0; corner < 3; corner++) {
            const pointIndex = triangles[index + corner];
            if (pointIndex >= mesh.vertex_count) throw new Error("显示三角形引用不存在的顶点");
            vertices.push([0, 1, 2].map(axis => (points[pointIndex * 3 + axis] - center[axis]) * scale));
          }
          const first = vertices[1].map((value, axis) => value - vertices[0][axis]);
          const second = vertices[2].map((value, axis) => value - vertices[0][axis]);
          const normal = cross(first, second);
          const length = Math.hypot(...normal);
          if (!Number.isFinite(length) || length === 0) throw new Error("显示网格包含退化三角形；不静默丢弃有效表面");
          for (const point of vertices) {
            values.set(point, cursor); cursor += 3;
            values.set(normal.map(value => value / length), cursor); cursor += 3;
          }
        }
        if (!cursor) throw new Error("显示网格没有非退化三角形");
        vertexCount = cursor / 6;
        buffer = gl.createBuffer();
        if (!buffer) throw new Error("GPU 无法分配网格缓冲区");
        gl.bindBuffer(gl.ARRAY_BUFFER, buffer);
        gl.bufferData(gl.ARRAY_BUFFER, values.subarray(0, cursor), gl.STATIC_DRAW);
        const uploadError = gl.getError();
        if (uploadError !== gl.NO_ERROR) throw new Error("GPU 网格上传失败，GL 错误 " + uploadError);
      },
      draw() {
        if (gl.isContextLost()) throw new Error("WebGL 上下文已失效");
        const rect = canvas.getBoundingClientRect();
        if (rect.width < 1 || rect.height < 1) return;
        const ratio = Math.min(window.devicePixelRatio || 1, 2);
        const width = Math.max(1, Math.round(rect.width * ratio));
        const height = Math.max(1, Math.round(rect.height * ratio));
        if (canvas.width !== width || canvas.height !== height) { canvas.width = width; canvas.height = height; }
        gl.viewport(0, 0, width, height);
        gl.clearColor(0.9294, 0.9412, 0.9137, 1);
        gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
        if (!buffer || !vertexCount) return;
        gl.enable(gl.DEPTH_TEST);
        gl.depthFunc(gl.LEQUAL);
        gl.disable(gl.CULL_FACE);
        gl.useProgram(program);
        gl.bindBuffer(gl.ARRAY_BUFFER, buffer);
        gl.enableVertexAttribArray(positions);
        gl.vertexAttribPointer(positions, 3, gl.FLOAT, false, 24, 0);
        gl.enableVertexAttribArray(normals);
        gl.vertexAttribPointer(normals, 3, gl.FLOAT, false, 24, 12);
        const view = viewMatrix();
        gl.uniformMatrix4fv(mvp, false, multiply(orthographic(width / height), view));
        gl.uniformMatrix3fv(normalMatrix, false, new Float32Array([view[0], view[1], view[2], view[4], view[5], view[6], view[8], view[9], view[10]]));
        gl.uniform3fv(color, new Float32Array([0.22, 0.43, 0.43]));
        gl.drawArrays(gl.TRIANGLES, 0, vertexCount);
        const drawError = gl.getError();
        if (drawError !== gl.NO_ERROR) throw new Error("GPU 绘制失败，GL 错误 " + drawError);
      }
    };
  }
  function isDialogOpen() {
    return dialog.hasAttribute("open");
  }
  function setFallback(message) {
    ready = false;
    canvas.hidden = true;
    const src = imageSource(currentAsset && currentAsset.thumbnail);
    fallbackImage.hidden = !src;
    emptyView.hidden = Boolean(src);
    if (src) {
      fallbackImage.onerror = () => {
        if (!currentAsset || !isDialogOpen() || ready) return;
        fallbackImage.hidden = true;
        emptyView.hidden = false;
        emptyView.textContent = "静态缩略图无法解码，不生成替代几何。";
        byId("viewer-status").textContent = message + " 静态缩略图也无法显示；保留文件与解析记录。";
      };
      fallbackImage.src = src;
    }
    else {
      fallbackImage.removeAttribute("src");
      emptyView.textContent = message + " 不生成替代几何。";
    }
    byId("viewer-status").textContent = message + (src ? " 已显示此文件的真实静态缩略图；当前不可旋转缩放。" : " 无可用静态预览。");
    ["zoom-in", "zoom-out", "reset-view"].forEach(id => { byId(id).disabled = true; });
  }
  function activateMesh() {
    if (!currentAsset || !isDialogOpen()) return;
    if (!hasMesh(currentAsset)) { setFallback("该资产没有内嵌可用网格。"); return; }
    try {
      if (!rendererAttempted) {
        rendererAttempted = true;
        renderer = createRenderer();
      }
      if (!renderer) throw new Error(renderFailure || "WebGL 不可用");
      renderer.setMesh(currentAsset);
      ready = true;
      canvas.hidden = false;
      fallbackImage.hidden = true;
      emptyView.hidden = true;
      ["zoom-in", "zoom-out", "reset-view"].forEach(id => { byId(id).disabled = false; });
      byId("viewer-status").textContent = "仅显示此资产的实际解析三角网格；" + unitLabel(currentAsset) + "，以包围盒居中适配视窗。可旋转缩放不代表几何有效性或装配可行性。";
      requestDraw();
    } catch (error) {
      renderFailure = error.message;
      setFallback("3D 显示失败：" + error.message + "。");
    }
  }
  function requestDraw() {
    if (frameRequested || !ready || !renderer || !isDialogOpen()) return;
    frameRequested = true;
    requestAnimationFrame(() => {
      frameRequested = false;
      if (!ready || !renderer || !isDialogOpen()) return;
      try { renderer.draw(); } catch (error) { setFallback("3D 绘制失败：" + error.message + "。"); }
    });
  }
  function openDetail(asset, button) {
    currentAsset = asset;
    opener = button;
    camera = defaultCamera();
    ready = false;
    pointers.clear();
    pinchDistance = 0;
    viewerGeneration++;
    const generation = viewerGeneration;
    renderDetailInfo(asset);
    canvas.hidden = true;
    fallbackImage.hidden = true;
    fallbackImage.onerror = null;
    fallbackImage.removeAttribute("src");
    emptyView.hidden = false;
    emptyView.textContent = "正在读取此文件的实际解析网格…";
    byId("viewer-status").textContent = "显示结果以此文件的内嵌数据为准。";
    ["zoom-in", "zoom-out", "reset-view"].forEach(id => { byId(id).disabled = true; });
    if (!isDialogOpen()) {
      if (typeof dialog.showModal === "function") dialog.showModal();
      else {
        dialog.setAttribute("open", "");
        document.body.classList.add("dialog-fallback-open");
        byId("dialog-backdrop").hidden = false;
      }
    }
    document.body.style.overflow = "hidden";
    byId("close-detail").focus({ preventScroll: true });
    requestAnimationFrame(() => { if (generation === viewerGeneration && currentAsset === asset) activateMesh(); });
  }
  function finishClose() {
    viewerGeneration++;
    document.body.classList.remove("dialog-fallback-open");
    byId("dialog-backdrop").hidden = true;
    document.body.style.overflow = "";
    currentAsset = null;
    ready = false;
    pointers.clear();
    pinchDistance = 0;
    canvas.classList.remove("dragging");
    if (renderer) { try { renderer.clearMesh(); } catch (_) { /* Context loss already released GPU resources. */ } }
    if (opener && document.contains(opener)) opener.focus({ preventScroll: true });
  }
  function closeDetail() {
    if (!isDialogOpen()) return;
    if (typeof dialog.close === "function") dialog.close();
    else { dialog.removeAttribute("open"); finishClose(); }
  }
  function zoom(factor) {
    if (!ready) return;
    camera.zoom = clamp(camera.zoom * factor, 0.35, 6);
    requestDraw();
  }
  function pointerDistance() {
    const values = Array.from(pointers.values());
    return values.length >= 2 ? Math.hypot(values[0].x - values[1].x, values[0].y - values[1].y) : 0;
  }

  tabs.forEach(tab => {
    tab.addEventListener("click", () => selectTab(tab.dataset.tab));
    tab.addEventListener("keydown", event => {
      const current = tabs.indexOf(tab);
      let next = null;
      if (event.key === "ArrowRight") next = (current + 1) % tabs.length;
      else if (event.key === "ArrowLeft") next = (current - 1 + tabs.length) % tabs.length;
      else if (event.key === "Home") next = 0;
      else if (event.key === "End") next = tabs.length - 1;
      if (next !== null) { event.preventDefault(); selectTab(tabs[next].dataset.tab, true); }
    });
  });
  document.querySelectorAll("[data-go-tab]").forEach(link => link.addEventListener("click", event => {
    event.preventDefault();
    selectTab(link.dataset.goTab);
    byId("panel-" + activeTab).scrollIntoView({ behavior: "auto", block: "start" });
  }));
  byId("asset-filters").addEventListener("submit", event => event.preventDefault());
  filters.search.addEventListener("input", scheduleFilters);
  [filters.category, filters.source, filters.format, filters.preview].forEach(control => control.addEventListener("change", scheduleFilters));
  document.querySelectorAll("[data-scope]").forEach(button => button.addEventListener("click", () => { activeScope = button.dataset.scope; applyFilters(true); }));
  byId("reset-filters").addEventListener("click", () => resetFilters());
  byId("empty-reset").addEventListener("click", () => resetFilters());
  byId("clear-asset-context").addEventListener("click", () => { assemblyContext = null; applyFilters(true); });
  byId("load-more-assets").addEventListener("click", () => { visibleLimit += pageSize; applyFilters(); });
  byId("close-detail").addEventListener("click", closeDetail);
  byId("dialog-backdrop").addEventListener("click", closeDetail);
  dialog.addEventListener("close", finishClose);
  dialog.addEventListener("cancel", event => { event.preventDefault(); closeDetail(); });
  dialog.addEventListener("click", event => {
    if (event.target !== dialog) return;
    const rect = dialog.getBoundingClientRect();
    if (event.clientX < rect.left || event.clientX > rect.right || event.clientY < rect.top || event.clientY > rect.bottom) closeDetail();
  });
  dialog.addEventListener("keydown", event => {
    if (event.key === "Escape") { event.preventDefault(); closeDetail(); }
    if (event.key !== "Tab" || !document.body.classList.contains("dialog-fallback-open")) return;
    const focusable = Array.from(dialog.querySelectorAll("button, a[href], canvas[tabindex], summary")).filter(node => !node.hidden && !node.disabled && node.getClientRects().length);
    if (!focusable.length) return;
    const first = focusable[0], last = focusable[focusable.length - 1];
    if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
    else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
  });
  byId("zoom-in").addEventListener("click", () => zoom(1.2));
  byId("zoom-out").addEventListener("click", () => zoom(1 / 1.2));
  byId("reset-view").addEventListener("click", () => { camera = defaultCamera(); requestDraw(); });
  canvas.addEventListener("pointerdown", event => {
    if (!ready || event.button !== 0) return;
    pointers.set(event.pointerId, { x: event.clientX, y: event.clientY });
    canvas.setPointerCapture(event.pointerId);
    canvas.classList.add("dragging");
    canvas.focus({ preventScroll: true });
    pinchDistance = pointerDistance();
    event.preventDefault();
  });
  canvas.addEventListener("pointermove", event => {
    const previous = pointers.get(event.pointerId);
    if (!ready || !previous) return;
    pointers.set(event.pointerId, { x: event.clientX, y: event.clientY });
    if (pointers.size >= 2) {
      const distance = pointerDistance();
      if (pinchDistance > 0 && distance > 0) zoom(distance / pinchDistance);
      pinchDistance = distance;
    } else {
      camera.azimuth -= (event.clientX - previous.x) * 0.009;
      camera.elevation = clamp(camera.elevation + (event.clientY - previous.y) * 0.009, -1.54, 1.54);
      requestDraw();
    }
    event.preventDefault();
  });
  function endPointer(event) {
    pointers.delete(event.pointerId);
    pinchDistance = pointerDistance();
    if (!pointers.size) canvas.classList.remove("dragging");
  }
  canvas.addEventListener("pointerup", endPointer);
  canvas.addEventListener("pointercancel", endPointer);
  canvas.addEventListener("lostpointercapture", endPointer);
  canvas.addEventListener("wheel", event => {
    if (!ready || !isDialogOpen()) return;
    event.preventDefault();
    zoom(Math.exp(-event.deltaY * 0.0015));
  }, { passive: false });
  canvas.addEventListener("keydown", event => {
    if (!ready) return;
    if (event.key === "ArrowLeft") camera.azimuth -= 0.09;
    else if (event.key === "ArrowRight") camera.azimuth += 0.09;
    else if (event.key === "ArrowUp") camera.elevation = clamp(camera.elevation + 0.09, -1.54, 1.54);
    else if (event.key === "ArrowDown") camera.elevation = clamp(camera.elevation - 0.09, -1.54, 1.54);
    else if (event.key === "+" || event.key === "=") zoom(1.12);
    else if (event.key === "-" || event.key === "_") zoom(1 / 1.12);
    else if (event.key.toLowerCase() === "r") camera = defaultCamera();
    else return;
    event.preventDefault();
    requestDraw();
  });
  canvas.addEventListener("webglcontextlost", event => {
    event.preventDefault();
    renderer = null;
    rendererAttempted = false;
    renderFailure = "WebGL 上下文已失效";
    if (currentAsset) setFallback("WebGL 上下文已失效。");
  });
  canvas.addEventListener("webglcontextrestored", () => {
    renderer = null;
    rendererAttempted = false;
    renderFailure = "";
    if (isDialogOpen()) activateMesh();
  });
  window.addEventListener("resize", requestDraw);
  if ("ResizeObserver" in window) new ResizeObserver(requestDraw).observe(canvas.parentElement);
  window.addEventListener("hashchange", () => selectTab(window.location.hash.slice(1), false, false));

  renderMeta();
  fillSelect(filters.category, assets.map(asset => string(asset.category)), "全部分类");
  fillSelect(filters.source, assets.map(asset => string(asset.source_site)), "全部来源");
  fillSelect(filters.format, assets.map(formatOf), "全部格式");
  applyFilters();
  renderAssemblies();
  renderSources();
  renderKnowledge();
  prepareRecovery();
  selectTab(window.location.hash.slice(1) || "assets", false, false);
})();
