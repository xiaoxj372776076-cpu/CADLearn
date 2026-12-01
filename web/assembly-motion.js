(() => {
  "use strict";
  const $ = id => document.getElementById(id);
  const index = JSON.parse($("motion-index").textContent);
  const cases = Array.isArray(index.cases) ? index.cases : [];
  const names = {"01_adjustabike": "模块化自行车", "02_scimitar": "环境监测无人机", "03_makair_filter": "医疗过滤盒", "04_oct_spectrometer": "OCT 光谱仪", "05_omi": "穿戴设备与充电座", "06_sprout": "搜救软体机器人", "07_lambda_cnc": "桌面数控机床", "08_so101": "SO101 机械臂", "09_hemy": "望远镜赤道仪", "10_axial_flux_motor": "轴向磁通电机"};
  const palette = [[.20, .43, .44], [.63, .46, .27], [.36, .56, .45], [.58, .64, .59], [.30, .47, .60], [.64, .36, .30]];
  const canvas = $("assembly-canvas"), video = $("assembly-video");
  const state = {row: null, scene: null, renderer: null, time: 0, playing: false, mode: "interactive", last: 0, request: null, load: null, token: 0};
  const camera = {azimuth: -.9, elevation: .58, zoom: 1};
  const smooth = value => { const x = Math.min(1, Math.max(0, value)); return x * x * (3 - 2 * x); };
  const vec = value => Array.isArray(value) && value.length === 3 && value.every(Number.isFinite);
  const count = value => Number.isFinite(value) ? new Intl.NumberFormat("zh-CN").format(value) : "未记录";
  const cross = (a, b) => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
  const dot = (a, b) => a.reduce((sum, value, axis) => sum + value * b[axis], 0);
  const normalize = a => { const length = Math.hypot(...a); if (!(length > 0)) throw new Error("无效视角向量"); return a.map(value => value / length); };
  function node(tag, text, className) { const result = document.createElement(tag); if (text != null) result.textContent = text; if (className) result.className = className; return result; }
  function localUrl(value, suffix) {
    if (typeof value !== "string" || !value) return null;
    const url = new URL(value, location.href);
    if (url.origin !== location.origin || !url.pathname.startsWith("/reports/assembly-motion/") || (suffix && !url.pathname.endsWith(suffix))) return null;
    return url.href;
  }
  function link(id, value, suffix) { const target = $(id), url = localUrl(value, suffix); target.hidden = !url; if (url) target.href = url; else target.removeAttribute("href"); }
  function status(message, warning = false) { $("study-status").textContent = message; $("study-status").classList.toggle("warning", warning); }
  function decode(encoded, countValue, width, kind) {
    if (!["float32", "float64", "uint32"].includes(kind)) throw new Error("不支持的场景数组精度");
    const floating = kind !== "uint32", itemSize = kind === "float64" ? 8 : 4;
    const maximum = floating ? 4000000 : 1500000;
    if (!Number.isInteger(countValue) || countValue < 0 || countValue > maximum || typeof encoded !== "string") throw new Error("场景数组超出显示预算");
    const bytesExpected = countValue * width * itemSize;
    if (encoded.length > Math.ceil(bytesExpected / 3) * 4 + 4) throw new Error("场景数组编码长度异常");
    const binary = atob(encoded);
    if (binary.length !== bytesExpected) throw new Error("场景数组字节数与声明不符");
    const bytes = new Uint8Array(binary.length);
    for (let i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i);
    const data = new DataView(bytes.buffer), ArrayType = kind === "float64" ? Float64Array : floating ? Float32Array : Uint32Array;
    const values = new ArrayType(countValue * width), getter = kind === "float64" ? "getFloat64" : floating ? "getFloat32" : "getUint32";
    for (let i = 0; i < values.length; i++) values[i] = data[getter](i * itemSize, true);
    return values;
  }
  function abortIfNeeded(signal) { if (signal?.aborted) throw new DOMException("场景读取已取消", "AbortError"); }
  async function boundedBytes(stream, maximum, expected, signal) {
    abortIfNeeded(signal);
    if (!stream) throw new Error("浏览器无法读取场景数据流");
    const reader = stream.getReader(), chunks = [];
    let length = 0;
    try {
      while (true) { abortIfNeeded(signal); const item = await reader.read(); abortIfNeeded(signal); if (item.done) break; length += item.value.length; if (length > maximum) throw new Error("场景数据超过安全预算"); chunks.push(item.value); }
    } catch (error) { await reader.cancel().catch(() => {}); throw error; }
    if (length !== expected) throw new Error("场景数据长度校验失败");
    const result = new Uint8Array(length);
    let offset = 0;
    for (const chunk of chunks) { result.set(chunk, offset); offset += chunk.length; }
    return result;
  }
  async function sha(bytes) { const result = await crypto.subtle.digest("SHA-256", bytes); return Array.from(new Uint8Array(result), value => value.toString(16).padStart(2, "0")).join(""); }
  async function loadScene(row, signal) {
    const url = localUrl(row.scene_url, ".json.gz");
    if (!url || !Number.isInteger(row.scene_bytes) || !Number.isInteger(row.scene_uncompressed_bytes) || row.scene_bytes < 1 || row.scene_bytes > 192 * 1024 * 1024 || row.scene_uncompressed_bytes < 1 || row.scene_uncompressed_bytes > 192 * 1024 * 1024) throw new Error("没有可验证的场景文件");
    if (!("DecompressionStream" in window) || !crypto.subtle) throw new Error("交互场景需要支持 gzip 和 WebCrypto 的现代浏览器，可改用视频");
    const response = await fetch(url, {signal, cache: "no-cache"});
    if (!response.ok) throw new Error("读取本地场景失败：HTTP " + response.status);
    const packed = await boundedBytes(response.body, row.scene_bytes, row.scene_bytes, signal);
    if (await sha(packed) !== row.scene_sha256) throw new Error("场景文件 SHA-256 不一致");
    abortIfNeeded(signal);
    const unpacked = await boundedBytes(new Blob([packed]).stream().pipeThrough(new DecompressionStream("gzip")), row.scene_uncompressed_bytes, row.scene_uncompressed_bytes, signal);
    if (await sha(unpacked) !== row.scene_content_sha256) throw new Error("场景内容 SHA-256 不一致");
    abortIfNeeded(signal);
    const data = JSON.parse(new TextDecoder("utf-8", {fatal: true}).decode(unpacked));
    if (data.schema_version !== 1 || data.source?.sha256 !== row.source_sha256 || data.source?.unit !== "mm" || !["ok", "partial"].includes(data.scene_status) || !Array.isArray(data.instances) || data.instances.length < 2 || data.instances.length > 3000 || !Array.isArray(data.meshes) || !Array.isArray(data.motion?.steps)) throw new Error("场景身份、单位或实例结构不符");
    if (data.motion.collision_checked !== false || data.motion.kind !== "illustrative_explode_assemble") throw new Error("未知的装配演示合同");
    return data;
  }
  function offsets(time) {
    const result = new Map();
    if (!state.scene) return result;
    const progress = time < 2 || time >= 16 ? 1 : time < 4 ? 0 : (time - 4) / 12;
    for (const step of state.scene.motion.steps) {
      if (!vec(step.offset) || !Number.isFinite(step.start) || !Number.isFinite(step.end) || step.end <= step.start) throw new Error("演示步骤位移无效");
      const fraction = time >= 2 && time < 4 ? smooth((time - 2) / 2) : 1 - smooth((progress - step.start) / (step.end - step.start));
      for (const id of step.instance_ids) { if (result.has(id)) throw new Error("同一实例出现在多个步骤"); result.set(id, step.offset.map(value => value * fraction)); }
    }
    if (result.size !== state.scene.instances.length || state.scene.instances.some(instance => !result.has(instance.id))) throw new Error("演示步骤没有覆盖全部源实例");
    return result;
  }
  function makeRenderer() {
    const gl = canvas.getContext("webgl", {alpha: false, antialias: true, depth: true, preserveDrawingBuffer: true});
    if (!gl) throw new Error("WebGL 不可用，可观看预生成视频");
    function shader(type, source) { const s = gl.createShader(type); gl.shaderSource(s, source); gl.compileShader(s); if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(s)); return s; }
    const program = gl.createProgram();
    const vertex = shader(gl.VERTEX_SHADER, "attribute vec3 a_position;attribute vec3 a_normal;uniform mat4 u_model;uniform mat4 u_view;uniform mat4 u_projection;varying vec3 v_normal;void main(){v_normal=mat3(u_view)*mat3(u_model)*a_normal;gl_Position=u_projection*u_view*u_model*vec4(a_position,1.0);}");
    const fragment = shader(gl.FRAGMENT_SHADER, "precision mediump float;varying vec3 v_normal;uniform vec3 u_color;uniform float u_wire;void main(){vec3 n=normalize(v_normal);float shade=u_wire>0.5?1.0:0.40+0.60*abs(dot(n,normalize(vec3(-0.35,0.6,1.0))));gl_FragColor=vec4(u_color*shade,1.0);}");
    gl.attachShader(program, vertex); gl.attachShader(program, fragment); gl.linkProgram(program); gl.deleteShader(vertex); gl.deleteShader(fragment);
    if (!gl.getProgramParameter(program, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(program));
    const locations = {position: gl.getAttribLocation(program, "a_position"), normal: gl.getAttribLocation(program, "a_normal"), model: gl.getUniformLocation(program, "u_model"), view: gl.getUniformLocation(program, "u_view"), projection: gl.getUniformLocation(program, "u_projection"), color: gl.getUniformLocation(program, "u_color"), wire: gl.getUniformLocation(program, "u_wire")};
    const buffers = new Map();
    let instances = [];
    return {
      clear() { for (const mesh of buffers.values()) gl.deleteBuffer(mesh.buffer); buffers.clear(); instances = []; gl.clearColor(.92, .945, .915, 1); gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT); },
      setScene(data) {
        this.clear();
        let total = 0, decodedBytes = 0;
        const wire = data.display_mode === "wireframe";
        for (const mesh of data.meshes) {
          if (buffers.has(mesh.id) || mesh.encoding !== "base64-le") throw new Error("网格标识或编码无效");
          const primitiveCount = wire ? mesh.segment_count : mesh.triangle_count, width = wire ? 2 : 3;
          const itemSize = mesh.vertex_dtype === "float64" ? 8 : 4;
          decodedBytes += mesh.vertex_count * 3 * itemSize + primitiveCount * width * 4;
          if (!Number.isFinite(decodedBytes) || decodedBytes > 192 * 1024 * 1024) throw new Error("场景解码超过内存预算");
          const points = decode(mesh.vertices, mesh.vertex_count, 3, mesh.vertex_dtype);
          if (!points.every(Number.isFinite)) throw new Error("网格包含非有限坐标");
          const indices = decode(wire ? mesh.segments : mesh.triangles, primitiveCount, width, "uint32");
          total += primitiveCount;
          if (total > 1500000 || !primitiveCount) throw new Error("场景图元超过预算或没有真实几何");
          const values = new Float32Array(primitiveCount * width * 6);
          let cursor = 0;
          for (let i = 0; i < indices.length; i += width) {
            const triangle = [];
            for (let k = 0; k < width; k++) { const p = indices[i + k]; if (p >= mesh.vertex_count) throw new Error("网格索引越界"); triangle.push([points[p * 3], points[p * 3 + 1], points[p * 3 + 2]]); }
            let normal = [0, 0, 1];
            if (!wire) normal = normalize(cross(triangle[1].map((v, k) => v - triangle[0][k]), triangle[2].map((v, k) => v - triangle[0][k])));
            else if (triangle[0].every((v, k) => v === triangle[1][k])) throw new Error("边线片段发生数值塌缩");
            // Keep source precision above; WebGL display coordinates are necessarily Float32.
            for (const point of triangle) { values.set(point, cursor); cursor += 3; values.set(normal, cursor); cursor += 3; }
          }
          const buffer = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, buffer); gl.bufferData(gl.ARRAY_BUFFER, values, gl.STATIC_DRAW);
          if (gl.getError() !== gl.NO_ERROR) throw new Error("GPU 网格上传失败");
          buffers.set(mesh.id, {buffer, vertexCount: primitiveCount * width, mode: wire ? gl.LINES : gl.TRIANGLES, wire});
        }
        const seen = new Set();
        instances = data.instances.map(instance => {
          if (seen.has(instance.id) || !buffers.has(instance.mesh_id) || !Array.isArray(instance.transform) || instance.transform.length !== 4 || instance.transform.some(row => !Array.isArray(row) || row.length !== 4 || !row.every(Number.isFinite)) || !vec(instance.bounds?.min) || !vec(instance.bounds?.max)) throw new Error("源实例位姿或包围盒无效");
          seen.add(instance.id); return instance;
        });
      },
      draw(time) {
        const rect = canvas.getBoundingClientRect();
        if (!rect.width || !rect.height || !instances.length) return;
        const ratio = Math.min(devicePixelRatio || 1, 1.5), width = Math.round(rect.width * ratio), height = Math.round(rect.height * ratio), aspect = width / height;
        if (canvas.width !== width || canvas.height !== height) { canvas.width = width; canvas.height = height; }
        const changes = offsets(time), low = [Infinity, Infinity, Infinity], high = [-Infinity, -Infinity, -Infinity];
        for (const instance of instances) { const off = changes.get(instance.id); for (let k = 0; k < 3; k++) { low[k] = Math.min(low[k], instance.bounds.min[k] + off[k]); high[k] = Math.max(high[k], instance.bounds.max[k] + off[k]); } }
        const center = low.map((v, k) => (v + high[k]) / 2);
        const direction = [Math.cos(camera.elevation) * Math.cos(camera.azimuth), Math.cos(camera.elevation) * Math.sin(camera.azimuth), Math.sin(camera.elevation)];
        const right = normalize(cross([0, 0, 1], direction)), up = cross(direction, right);
        const corners = [0, 1, 2, 3, 4, 5, 6, 7].map(mask => [0, 1, 2].map(k => ((mask >> k) & 1 ? high[k] : low[k]) - center[k]));
        const projectedX = corners.map(p => dot(p, right)), projectedY = corners.map(p => dot(p, up));
        const scale = 2 / Math.max(Math.max(...projectedY) - Math.min(...projectedY), (Math.max(...projectedX) - Math.min(...projectedX)) / aspect);
        const view = new Float32Array([right[0], up[0], direction[0], 0, right[1], up[1], direction[1], 0, right[2], up[2], direction[2], 0, 0, 0, -5, 1]);
        const extent = 1.18 / camera.zoom;
        const projection = new Float32Array([1 / (extent * aspect), 0, 0, 0, 0, 1 / extent, 0, 0, 0, 0, -2 / 20, 0, 0, 0, -1, 1]);
        gl.viewport(0, 0, width, height); gl.clearColor(.925, .948, .919, 1); gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT); gl.enable(gl.DEPTH_TEST); gl.depthFunc(gl.LEQUAL); gl.disable(gl.CULL_FACE); gl.useProgram(program);
        gl.uniformMatrix4fv(locations.view, false, view); gl.uniformMatrix4fv(locations.projection, false, projection);
        const active = currentStepIndex(time), stepById = new Map();
        state.scene.motion.steps.forEach((step, indexValue) => step.instance_ids.forEach(id => stepById.set(id, indexValue)));
        for (const instance of instances) {
          const mesh = buffers.get(instance.mesh_id), transform = instance.transform, off = changes.get(instance.id), model = new Float32Array(16);
          for (let row = 0; row < 3; row++) { for (let col = 0; col < 3; col++) model[col * 4 + row] = transform[row][col] * scale; model[12 + row] = (transform[row][3] + off[row] - center[row]) * scale; }
          model[15] = 1;
          gl.bindBuffer(gl.ARRAY_BUFFER, mesh.buffer); gl.enableVertexAttribArray(locations.position); gl.vertexAttribPointer(locations.position, 3, gl.FLOAT, false, 24, 0); gl.enableVertexAttribArray(locations.normal); gl.vertexAttribPointer(locations.normal, 3, gl.FLOAT, false, 24, 12);
          gl.uniformMatrix4fv(locations.model, false, model); gl.uniform1f(locations.wire, mesh.wire ? 1 : 0);
          const stepIndex = stepById.get(instance.id); gl.uniform3fv(locations.color, stepIndex === active ? [.80, .43, .23] : palette[stepIndex % palette.length]);
          gl.drawArrays(mesh.mode, 0, mesh.vertexCount);
        }
        if (gl.getError() !== gl.NO_ERROR) throw new Error("GPU 绘制失败");
      }
    };
  }
  function currentStepIndex(time) { if (!state.scene || time < 4 || time >= 16) return -1; const p = (time - 4) / 12; return state.scene.motion.steps.findIndex(step => p >= step.start && p < step.end); }
  function stepTitle(step) { if (step.fixed_reference) return "固定显示参考 · " + (step.names?.[0] || step.label).replace(" / solid ", " / 分体 "); if (step.instance_ids.length > 1) return "演示批次 · " + count(step.instance_ids.length) + " 个源实例"; return String(step.names?.[0] || step.label).replace(" / solid ", " / 分体 "); }
  function updateTimeline() {
    const time = state.time, active = currentStepIndex(time), phase = time < 2 || time >= 16 ? "最终整件" : time < 4 ? "展开全部组件" : "分步装回";
    $("motion-time").value = String(time); $("timeline-time").textContent = time.toFixed(2) + " / 18.00 s"; $("stage-time").textContent = time.toFixed(2) + " / 18.00 s"; $("phase-label").textContent = phase;
    $("play-motion").textContent = state.playing ? "暂停" : time >= 18 ? "重新播放" : "播放装配";
    let label = phase + " · 示意运动，未验证避碰";
    if (active >= 0) label = "步骤 " + (active + 1) + " / " + state.scene.motion.steps.length + " · " + stepTitle(state.scene.motion.steps[active]);
    if ($("current-step").textContent !== label) $("current-step").textContent = label;
    document.querySelectorAll(".step-button").forEach((button, i) => { if (i === active) button.setAttribute("aria-current", "step"); else button.removeAttribute("aria-current"); button.classList.toggle("done", time >= 16 || (time >= 4 && i < active)); });
  }
  function draw() { if (state.scene && state.renderer && state.mode === "interactive") state.renderer.draw(state.time); updateTimeline(); }
  function stop() { state.playing = false; if (state.request) cancelAnimationFrame(state.request); state.request = null; video.pause(); updateTimeline(); }
  function tick(now) { if (!state.playing) return; if (state.last) state.time = Math.min(18, state.time + (now - state.last) / 1000 * Number($("motion-speed").value)); state.last = now; try { draw(); } catch (error) { stop(); status(error.message, true); return; } if (state.time >= 18) { stop(); return; } state.request = requestAnimationFrame(tick); }
  function seek(time) { stop(); state.time = Math.max(0, Math.min(18, time)); if (state.mode === "video" && video.src) video.currentTime = state.time; else draw(); updateTimeline(); }
  function mode(value) { if (value === "interactive" && (!state.scene || !state.renderer || $("mode-interactive").disabled)) return; stop(); state.mode = value; canvas.hidden = value === "video"; video.hidden = value !== "video"; $("interactive-controls").hidden = value === "video"; $("stage-label").hidden = value === "video"; $("mode-interactive").setAttribute("aria-pressed", String(value === "interactive")); $("mode-video").setAttribute("aria-pressed", String(value === "video")); if (value === "video") video.currentTime = state.time; else draw(); }
  function evidence(row, scene) {
    const panel = $("evidence-content"); panel.replaceChildren();
    const dl = node("dl");
    const metrics = scene?.geometry || row.geometry || {}, complete = scene?.completeness || row.completeness || {};
    for (const [label, value] of [["源 SHA-256", row.source_sha256 || "未核验"], ["显示方式", row.display_mode === "wireframe" ? "全部已转移 CAD 边线；不是完整曲面" : "已转移曲面网格"], ["源 BRep 有效性", metrics.valid === true ? "通过源检查，不代表可制造" : metrics.valid === false ? "未通过；仅显示，不修复或认证" : "未记录"], ["显示分体 / 网格定义", count(row.instances) + " / " + count(row.meshes)], ["源叶实例（含空节点）", count(complete.leaf_occurrence_count)], ["空定义 / 空实例", count(complete.empty_definition_count || 0) + " / " + count(complete.empty_occurrence_count || 0)], ["点式标注实例", count(complete.point_occurrence_count || 0)], ["额外 Solid 分体", count(complete.synthetic_body_groups)], ["曲面 / 覆盖曲面", count(metrics.faces) + " / " + count(metrics.covered_faces)], ["三角面 / 线段", count(metrics.triangles) + " / " + count(metrics.segments || 0)], ["外参确认", complete.external_resolution_status || "未建立"], ["独立文件配准", "未执行，动画使用总装内部源位姿"], ["碰撞 / 配合 / 工具验证", "均未执行"], ["发布者许可声明", row.license || "未记录"]]) { dl.append(node("dt", label), node("dd", value)); }
    panel.append(dl);
    if (row.notes) panel.append(node("p", row.notes));
    const warnings = node("ul"); for (const warning of [...(row.warnings || []), "演示批次、色彩和展开方向为显示策略；不是源 BOM 或实际工艺。", "视频降低帧率和分辨率，但不裁掉源几何图元；线框只证明所转移边的显示覆盖。", "场景保留所需双精度边线；GPU 和视频像素仍可能无法区分极小线段，显示不是制造精度证明。"] ) warnings.append(node("li", warning)); panel.append(warnings);
    if (row.source_url?.startsWith("https://")) { const a = node("a", "查看固定版本来源"); a.href = row.source_url; a.target = "_blank"; a.rel = "noopener noreferrer"; panel.append(a); }
  }
  function enableControls(ready) { for (const id of ["play-motion", "previous-step", "next-step", "show-exploded", "show-final", "motion-time", "reset-camera", "mode-interactive"]) $(id).disabled = !ready; }
  async function selectCase(row) {
    stop(); if (state.load) state.load.abort(); const token = ++state.token; state.load = new AbortController();
    state.row = row; state.scene = null; state.time = 0; state.renderer?.clear(); enableControls(false);
    video.pause(); video.removeAttribute("src"); video.load(); $("mode-video").disabled = !localUrl(row.video_url, ".mp4");
    $("case-title").textContent = row.title; $("case-domain").textContent = row.domain;
    $("case-summary").textContent = count(row.instances) + " 个显示分体 · " + count(row.steps) + " 个演示步骤 · 最终位姿来自 STEP";
    $("display-kind").textContent = row.display_mode === "wireframe" ? "真实 CAD 边线 · 曲面未通过" : "真实 STEP 曲面";
    $("step-list").replaceChildren(); $("step-count").textContent = ""; $("final-image").hidden = true; $("final-empty").hidden = false;
    $("final-caption").textContent = row.display_mode === "wireframe" ? "真实 CAD 边线近似显示；不是闭合曲面或制造验证。" : "显示用分件色，不代表源材料或真实颜色。";
    $("source-download").hidden = !row.original_url;
    if (row.original_url) { const source = new URL(row.original_url, location.href); if (source.origin === location.origin && source.pathname.startsWith("/datasets/assemblies-public-10/originals/")) $("source-download").href = source.href; else $("source-download").hidden = true; }
    link("video-download", row.video_url, ".mp4"); link("scene-download", row.scene_url, ".json.gz"); evidence(row);
    document.querySelectorAll(".case-button").forEach(button => button.setAttribute("aria-pressed", String(button.dataset.case === row.id)));
    history.replaceState(null, "", "?case=" + encodeURIComponent(row.id));
    const poster = localUrl(row.poster_url, ".jpg"); if (poster) { $("final-image").src = poster; $("final-image").hidden = false; $("final-empty").hidden = true; video.poster = poster; } else video.removeAttribute("poster");
    const movie = localUrl(row.video_url, ".mp4"); if (movie) video.src = movie;
    canvas.hidden = false; video.hidden = true; $("interactive-controls").hidden = false; $("stage-label").hidden = false; state.mode = "interactive";
    $("mode-interactive").setAttribute("aria-pressed", "true"); $("mode-video").setAttribute("aria-pressed", "false");
    $("stage-empty").hidden = true;
    if (!row.scene_url) { status("此 case 未生成可验证场景，保留原始文件与失败记录。", true); $("stage-empty").textContent = (row.warnings || []).join(" · ") || "没有可用几何"; $("stage-empty").hidden = false; if (movie) mode("video"); return; }
    status("正在读取并校验本地场景 · 不访问外部接口");
    try {
      const data = await loadScene(row, state.load.signal); if (token !== state.token) return; state.scene = data;
      state.renderer ||= makeRenderer(); state.renderer.setScene(data); camera.azimuth = -.9; camera.elevation = .58; camera.zoom = 1;
      draw(); if (!poster) { $("final-image").src = canvas.toDataURL("image/png"); $("final-image").hidden = false; $("final-empty").hidden = true; }
      const steps = $("step-list");
      data.motion.steps.forEach((step, i) => { const item = node("li"), button = node("button", null, "step-button"); button.type = "button"; button.append(node("span", String(i + 1).padStart(2, "0"), "step-index")); const label = node("span", stepTitle(step), "step-text"); label.append(node("small", step.fixed_reference ? "固定参考，不移动" : "源实例 " + count(step.instance_ids.length) + " · 示意方向")); button.append(label); button.addEventListener("click", () => seek(4 + 12 * step.end)); item.append(button); steps.append(item); });
      $("step-count").textContent = data.motion.steps.length + " 步"; evidence(row, data); enableControls(true); updateTimeline();
      const partial = data.scene_status === "partial", external = data.completeness?.external_resolution_status;
      status(row.display_mode === "wireframe" ? "线框演示：已转移 CAD 边线已覆盖，曲面显示未通过；最终位姿来自源 STEP。" : "真实分件场景已校验 · 最终位姿来自源 STEP · 展开方向与顺序仅供观察", partial);
      if (external && !["no_external_references", "confirmed"].includes(external)) status("已转移几何可演示，但外部引用完整性未证实；不宣称完整 BOM 或可行装配。", true);
    } catch (error) { if (error.name === "AbortError" || token !== state.token) return; state.scene = null; state.renderer?.clear(); status(error.message, true); enableControls(false); if (movie) mode("video"); else { $("stage-empty").textContent = error.message; $("stage-empty").hidden = false; } }
  }
  $("play-motion").addEventListener("click", () => { if (!state.scene) return; if (state.playing) { stop(); return; } if (state.time >= 18) state.time = 0; state.playing = true; state.last = 0; state.request = requestAnimationFrame(tick); updateTimeline(); });
  $("motion-time").addEventListener("input", event => seek(Number(event.target.value)));
  $("show-final").addEventListener("click", () => seek(18)); $("show-exploded").addEventListener("click", () => seek(4));
  $("previous-step").addEventListener("click", () => { const ends = [4, ...state.scene.motion.steps.map(step => 4 + 12 * step.end)]; seek(ends.filter(t => t < state.time - .001).pop() ?? 4); });
  $("next-step").addEventListener("click", () => { const ends = state.scene.motion.steps.map(step => 4 + 12 * step.end); seek(ends.find(t => t > state.time + .001) ?? 18); });
  $("mode-interactive").addEventListener("click", () => mode("interactive")); $("mode-video").addEventListener("click", () => mode("video"));
  $("reset-camera").addEventListener("click", () => { camera.azimuth = -.9; camera.elevation = .58; camera.zoom = 1; draw(); });
  video.addEventListener("timeupdate", () => { if (state.mode === "video") { state.time = Math.min(18, video.currentTime); updateTimeline(); } });
  video.addEventListener("error", () => { if (state.row?.video_url) status("视频加载失败，仍可使用交互 3D 和本地 MP4 下载。", true); });
  let pointer = null;
  canvas.addEventListener("pointerdown", event => { if (!state.scene) return; pointer = [event.clientX, event.clientY, event.pointerId]; canvas.setPointerCapture(event.pointerId); canvas.classList.add("dragging"); canvas.focus({preventScroll: true}); });
  canvas.addEventListener("pointermove", event => { if (!pointer || pointer[2] !== event.pointerId) return; camera.azimuth -= (event.clientX - pointer[0]) * .008; camera.elevation = Math.max(-1.35, Math.min(1.35, camera.elevation + (event.clientY - pointer[1]) * .008)); pointer[0] = event.clientX; pointer[1] = event.clientY; draw(); });
  const release = () => { pointer = null; canvas.classList.remove("dragging"); }; canvas.addEventListener("pointerup", release); canvas.addEventListener("pointercancel", release); canvas.addEventListener("lostpointercapture", release);
  canvas.addEventListener("wheel", event => { if (!state.scene) return; event.preventDefault(); camera.zoom = Math.max(.4, Math.min(4, camera.zoom * Math.exp(-event.deltaY * .001))); draw(); }, {passive: false});
  canvas.addEventListener("keydown", event => { const changes = {ArrowLeft: [-.12, 0], ArrowRight: [.12, 0], ArrowUp: [0, .1], ArrowDown: [0, -.1]}; if (changes[event.key]) { event.preventDefault(); camera.azimuth += changes[event.key][0]; camera.elevation = Math.max(-1.35, Math.min(1.35, camera.elevation + changes[event.key][1])); draw(); } else if (event.key.toLowerCase() === "r") $("reset-camera").click(); });
  canvas.addEventListener("webglcontextlost", event => { event.preventDefault(); stop(); status("WebGL 上下文已失效，可观看预生成视频。", true); enableControls(false); });
  if ("ResizeObserver" in window) new ResizeObserver(() => draw()).observe($("main-stage"));
  document.addEventListener("visibilitychange", () => { if (document.hidden) stop(); });
  for (const row of cases) { const button = node("button", null, "case-button"); button.type = "button"; button.dataset.case = row.id; button.setAttribute("aria-pressed", "false"); button.setAttribute("aria-label", "查看装配动画：" + row.title); button.append(node("span", row.domain), node("strong", names[row.id] || row.title), node("span", row.video_url ? "18 秒视频 / 交互 3D" : row.scene_url ? "交互 3D" : "几何未通过")); button.addEventListener("click", () => selectCase(row)); $("case-list").append(button); }
  const wanted = new URLSearchParams(location.search).get("case"), selected = cases.find(row => row.id === wanted) || cases.find(row => row.id === "03_makair_filter") || cases[0];
  if (selected) selectCase(selected); else status("没有经过来源核验的装配场景。", true);
})();
