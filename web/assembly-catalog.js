(function (global) {
  "use strict";
  const structures = { component_tree: "组件层级装配", multi_body_design: "多实体设计" };
  const PAGE_SIZE = 24;
  function filterCases(cases, filters) {
    const search = String(filters.search || "").trim().toLowerCase();
    return cases.filter(row => (!filters.format || row.format === filters.format) &&
      (!filters.structure || row.structure_kind === filters.structure) &&
      (!filters.process || row.sequence_kind === filters.process) &&
      (!filters.read || (filters.read === "valid" ? row.brep_valid === true : row.cad_read_status === "failed" || row.brep_valid === false)) &&
      (!search || [row.id, row.title, row.source_dataset, ...(row.categories || []), ...(row.industries || [])].join(" ").toLowerCase().includes(search)));
  }
  function safeUrl(value) {
    if (typeof value !== "string" || !value || /[\\\x00-\x20]/.test(value)) return null;
    let decoded;
    try { decoded = decodeURIComponent(value); } catch (_) { return null; }
    if (/[\\\x00-\x1f\x7f]/.test(decoded)) return null;
    if (/^https?:\/\//.test(value)) {
      try { const parsed = new URL(value); return parsed.username || parsed.password ? null : value; } catch (_) { return null; }
    }
    if (/^(\.\.\/datasets\/|\.\.\/docs\/|assembly-(motion|sequences)[/.?]|assembly-catalog\/)/.test(value) &&
        !decoded.replace(/^\.\.\//, "").split(/[/?#]/).some(part => part === ".." || part === "." || part.startsWith("."))) return value;
    if (/^(hydraulic-cylinder|industrial-samples)\.html/.test(value)) return value;
    return null;
  }
  const core = { filterCases, safeUrl, PAGE_SIZE };
  if (typeof module !== "undefined" && module.exports) module.exports = core;
  if (typeof document === "undefined") return;
  const $ = id => document.getElementById(id);
  const data = JSON.parse($("catalog-data").textContent);
  const cases = data.cases;
  let page = 0, selected = null;
  function node(tag, text, className) {
    const element = document.createElement(tag);
    if (text != null) element.textContent = String(text);
    if (className) element.className = className;
    return element;
  }
  function link(parent, label, value) {
    const url = safeUrl(value);
    if (!url) return;
    const anchor = node("a", label);
    anchor.href = url;
    if (/^https?:/.test(url)) { anchor.target = "_blank"; anchor.rel = "noopener noreferrer"; }
    parent.append(anchor);
  }
  function image(parent, value, label, lazy = true) {
    const url = safeUrl(value);
    if (!url) return;
    const element = node("img");
    element.src = url;
    element.alt = label;
    element.loading = lazy ? "lazy" : "eager";
    element.addEventListener("error", () => element.replaceWith(node("p", "预览不可用；源文件仍可下载。", "notice")), { once: true });
    parent.append(element);
  }
  function value(number) { return number == null ? "未核实" : typeof number === "boolean" ? (number ? "通过" : "不通过") : String(number); }
  function show(row, scroll = false) {
    selected = row.id;
    $("detail-title").textContent = row.title;
    $("detail-format").textContent = row.format + " / " + row.geometry_kind + " / " + (structures[row.structure_kind] || row.source_dataset);
    const url = safeUrl(row.thumbnail_url);
    $("detail-image").hidden = !url;
    $("detail-image-empty").hidden = Boolean(url);
    $("detail-image").onerror = () => { $("detail-image").hidden = true; $("detail-image-empty").hidden = false; };
    if (url) $("detail-image").src = url; else $("detail-image").removeAttribute("src");
    $("detail-image-note").textContent = row.thumbnail_kind;
    $("detail-links").replaceChildren();
    link($("detail-links"), "总装 " + row.format + " 文件", row.assembly_url);
    link($("detail-links"), "原始元数据", row.metadata_url);
    link($("detail-links"), "流程 / 动画详情", row.detail_url);
    link($("detail-links"), "发布说明与来源", row.source_documentation_url || row.source_url);
    const counts = [[row.count_label, row.count_value], ["源零件实例", row.part_instance_count], ["制造 BOM 件数", row.physical_bom_count]];
    if (row.source_kind === "fusion360-gallery") counts.push(["全部几何体实例", row.geometry_body_instance_count], ["可见几何体实例", row.visible_geometry_body_instance_count], ["源报告 body_count", row.source_reported_body_instance_count], ["组件定义", row.component_definition_count], ["组件实例（不含根）", row.component_instance_count], ["总装实体 / CAD 面", value(row.cad_solids) + " / " + value(row.cad_faces)], ["B-Rep 有效性", row.brep_valid], ["关节 / 接触标签", row.joint_count + " / " + row.contact_count]);
    counts.push(["本地物理流程验证", "未验证"]);
    $("detail-counts").replaceChildren();
    counts.forEach(([label, number]) => $("detail-counts").append(node("dt", label), node("dd", value(number))));
    const issues = [];
    if (row.cad_read_status === "failed") issues.push("总装 STEP 读取失败：" + (row.cad_errors || []).join("；"));
    if (row.brep_valid === false) issues.push("总装能读出几何，但 OCCT B-Rep 检查不通过；不能当成有效 CAD。" );
    if (row.body_instance_count_agrees === false) issues.push("源 body_count 与全部实例统计不同；可见实例单列，未静默改写来源。" );
    issues.push(row.count_note);
    $("detail-warning").textContent = issues.join(" ");
    $("detail-process").textContent = "流程证据：" + row.sequence_label;
    $("detail-license").textContent = "许可：" + row.license;
    $("parts").replaceChildren();
    $("parts-note").textContent = row.parts.length ? row.parts.length + " 个独立 STEP 几何体定义；重复实例不重复文件，不等于制造 BOM。图片是发布者原始 PNG。" : "此来源的独立零件与流程请进入详情页查看。";
    row.parts.forEach(part => {
      const item = node("article", null, "part");
      image(item, part.thumbnail_url, part.label);
      const content = node("div");
      content.append(node("p", part.label));
      link(content, "STEP", part.file_url);
      item.append(content);
      $("parts").append(item);
    });
    const params = new URLSearchParams(location.search);
    params.set("case", row.id);
    history.replaceState(null, "", "?" + params.toString());
    document.querySelectorAll(".card").forEach(card => card.classList.toggle("selected", card.dataset.id === selected));
    if (scroll) $("detail-title").scrollIntoView({ block: "start", behavior: "auto" });
  }
  function filters() { return Object.fromEntries(["search", "format", "structure", "process", "read"].map(key => [key, $(key).value])); }
  function render() {
    const rows = filterCases(cases, filters());
    const pages = Math.max(1, Math.ceil(rows.length / PAGE_SIZE));
    page = Math.min(page, pages - 1);
    $("result").textContent = "匹配 " + rows.length + " / " + cases.length + " 条项目或版本记录；格式来自源文件，不来自显示网格。";
    $("page").textContent = (page + 1) + " / " + pages;
    $("previous").disabled = page === 0;
    $("next").disabled = page >= pages - 1;
    $("empty").hidden = rows.length !== 0;
    $("cards").replaceChildren();
    rows.slice(page * PAGE_SIZE, (page + 1) * PAGE_SIZE).forEach(row => {
      const card = node("article", null, "card" + (row.id === selected ? " selected" : ""));
      card.dataset.id = row.id;
      image(card, row.thumbnail_url, row.title + " 总装预览");
      const body = node("div", null, "card-body");
      body.append(node("span", row.format, "badge" + (row.format === "OBJ" ? " obj" : "")), node("h3", row.title),
        node("p", structures[row.structure_kind] || row.source_dataset), node("p", row.count_label + "：" + value(row.count_value)), node("p", row.sequence_label));
      if (row.brep_valid === false || row.cad_read_status === "failed") body.append(node("p", "CAD 异常，详见记录", "issue"));
      const button = node("button", "查看总装与零件");
      button.type = "button";
      button.addEventListener("click", () => show(row, true));
      body.append(button);
      card.append(body);
      $("cards").append(card);
    });
  }
  const summary = data.gallery_summary;
  [["源 STEP 项目", summary.assembly_count], ["有组件层级", summary.component_tree_count], ["多实体设计", summary.multi_body_design_count], ["独立几何体 STEP", summary.independent_body_step_files], ["原有 STEP 参考", data.summary.formats.STEP - summary.assembly_count], ["OBJ 项目 / 产品", data.summary.formats.OBJ || 0]].forEach(([label, number]) => {
    const stat = node("div", null, "stat");
    stat.append(node("strong", Number(number).toLocaleString("zh-CN")), node("span", label));
    $("stats").append(stat);
  });
  $("summary-note").textContent = "新增总装 STEP：" + summary.brep_read_ok_count + " 个读取成功，" + summary.brep_invalid_count + " 个 B-Rep 检查不通过，" + summary.brep_read_failed_count + " 个读取失败。未逐件 CAD 读取所有独立几何体；不宣称精确几何去重。IKEA 6 个版本对应 5 类产品，不当作 6 个不同产品。";
  $("filters").addEventListener("submit", event => event.preventDefault());
  ["format", "structure", "process", "read"].forEach(key => $(key).addEventListener("change", () => { if (key === "format" && $(key).value === "OBJ") $("structure").value = ""; page = 0; render(); }));
  $("search").addEventListener("input", () => { page = 0; render(); });
  $("reset").addEventListener("click", () => { ["search", "format", "structure", "process", "read"].forEach(key => $(key).value = ""); page = 0; render(); });
  $("previous").addEventListener("click", () => { page--; render(); });
  $("next").addEventListener("click", () => { page++; render(); });
  const requested = cases.find(row => row.id === new URLSearchParams(location.search).get("case"));
  const first = requested || filterCases(cases, filters())[0] || cases[0];
  if (requested) { $("format").value = requested.format; $("structure").value = requested.structure_kind || ""; }
  if (first) show(first);
  render();
})(typeof globalThis !== "undefined" ? globalThis : this);
