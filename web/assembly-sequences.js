(() => {
  "use strict";
  const MAX_CASES = 20000, MAX_PARTS = 3000, MAX_VERTICES = 4000000;
  const MAX_TRIANGLES = 1500000, MAX_POSES = 1000000, MAX_BYTES = 192 * 1024 * 1024;
  const PAGE_SIZE = 24, STEP_SECONDS = 2, KIND = "research_generated_trajectory";
  const SHA256 = /^[0-9a-f]{64}$/;
  const palette = [[.20, .43, .44], [.63, .46, .27], [.36, .56, .45], [.58, .64, .59], [.30, .47, .60], [.64, .36, .30]];
  const clamp = (value, low, high) => Math.min(high, Math.max(low, value));
  const dot = (a, b) => a.reduce((sum, value, axis) => sum + value * b[axis], 0);
  const cross = (a, b) => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
  const vec = value => Array.isArray(value) && value.length === 3 && value.every(Number.isFinite);
  function requireValue(condition, message) { if (!condition) throw new Error(message); }
  function integer(value, minimum, maximum, label) { requireValue(Number.isSafeInteger(value) && value >= minimum && value <= maximum, label + "不是预算内的整数"); return value; }
  function text(value, label, maximum = 512) { requireValue(typeof value === "string" && value.length > 0 && value.length <= maximum && !/[\x00-\x1f\x7f]/.test(value), label + "不是安全文本"); return value; }
  function identifier(value, label) { text(value, label, 160); requireValue(/^[A-Za-z0-9][A-Za-z0-9_.-]*$/.test(value), label + "不是安全标识"); return value; }
  function baseURL(base) { return new URL(base || (typeof location !== "undefined" ? location.href : "http://localhost/reports/assembly-sequences.html")); }
  function localURL(value, base, suffix) {
    if (typeof value !== "string" || !value || value.length > 4096 || /[\x00-\x20\x7f\\?#]/.test(value)) return null;
    if (!value.startsWith("assembly-sequences/") && !value.startsWith("../datasets/assembly-sequences/")) return null;
    try {
      const decoded = decodeURIComponent(value), relative = decoded.startsWith("../datasets/") ? decoded.slice(3) : decoded;
      if (/[\x00-\x20\x7f\\?#]/.test(decoded) || relative.split("/").some(part => !part || part === "." || part === ".." || part.startsWith(".") || part.includes(":"))) return null;
      const origin = baseURL(base), url = new URL(value, origin);
      if (url.origin !== origin.origin || url.username || url.password || url.search || url.hash || (!url.pathname.startsWith("/reports/assembly-sequences/") && !url.pathname.startsWith("/datasets/assembly-sequences/")) || (suffix && !url.pathname.endsWith(suffix))) return null;
      return url.href;
    } catch (_) { return null; }
  }
  function sourceURL(value) {
    try { const url = new URL(value); return typeof value === "string" && value.length <= 4096 && !/[\x00-\x20\x7f\\]/.test(value) && ["http:", "https:"].includes(url.protocol) && !url.username && !url.password ? url.href : null; } catch (_) { return null; }
  }
  function validateRow(row, base) {
    requireValue(row && typeof row === "object" && !Array.isArray(row), "整件记录不是对象");
    identifier(row.id, "整件 ID"); text(row.source_id, "来源整件 ID"); text(row.source_dataset, "来源数据集");
    if (row.title != null && row.title !== "") text(row.title, "整件标题", 2048);
    requireValue(Boolean(sourceURL(row.source_url)), "来源 URL 无效");
    requireValue(row.format === "OBJ" && row.sequence_kind === KIND && row.local_physics_verified === false, "未知格式、轨迹类型或本地验证声明");
    const count = integer(row.part_instance_count, 2, MAX_PARTS, "零件实例数");
    if (row.distinct_part_definition_count !== null) integer(row.distinct_part_definition_count, 1, count, "不同零件定义数");
    integer(row.independent_part_file_count, 1, count, "独立零件文件数");
    requireValue(Array.isArray(row.parts) && row.parts.length === count && Array.isArray(row.order) && row.order.length === count, "零件或顺序数量不符");
    const ids = new Set(), files = new Set();
    for (const part of row.parts) {
      requireValue(part && typeof part === "object", "零件记录无效"); identifier(part.id, "零件 ID"); text(part.label, "零件名称", 2048);
      requireValue(!ids.has(part.id), "重复零件 ID"); ids.add(part.id);
      const url = localURL(part.url, base, ".obj"); requireValue(Boolean(url), "独立零件 URL 不在新集合内"); files.add(url);
    }
    requireValue(files.size === row.independent_part_file_count, "独立文件数量与零件 URL 去重数量不符");
    requireValue(new Set(row.order).size === count && row.order.every(id => typeof id === "string" && ids.has(id)), "来源顺序没有一一覆盖独立零件");
    if (row.step_instructions != null) {
      requireValue(Array.isArray(row.step_instructions) && row.step_instructions.length === count, "来源步骤注释数量不符");
      row.step_instructions.forEach((step, index) => requireValue(step && step.part_id === row.order[index] && typeof step.text === "string" && step.text.length > 0 && step.text.length <= 65536, "来源步骤注释与零件顺序不符"));
    }
    requireValue(Boolean(localURL(row.scene_url, base, ".json.gz")), "场景 URL 不在新集合内");
    integer(row.scene_bytes, 1, MAX_BYTES, "场景压缩字节数"); integer(row.scene_uncompressed_bytes, 1, MAX_BYTES, "场景解压字节数");
    requireValue(SHA256.test(row.scene_sha256) && SHA256.test(row.scene_content_sha256), "场景没有合法 SHA-256");
    for (const name of ["order_url", "motions_url", "manual_url", "manifest_url"]) requireValue(Boolean(localURL(row[name], base)), "来源文件 URL 不在新集合内：" + name);
    requireValue(row.thumbnail_url == null || Boolean(localURL(row.thumbnail_url, base)), "末帧参考图 URL 无效");
    text(row.license_summary, "许可说明", 8192);
    return row;
  }
  function validateIndex(value, base) {
    requireValue(value && typeof value === "object" && value.schema_version === 1 && Array.isArray(value.cases), "装配索引版本或结构无效");
    integer(value.cases.length, 1, MAX_CASES, "整件数");
    const ids = new Set(), sources = new Set(); let parts = 0;
    for (const row of value.cases) { validateRow(row, base); requireValue(!ids.has(row.id), "重复整件 ID"); ids.add(row.id); sources.add(row.source_dataset); parts += row.part_instance_count; }
    const summary = value.summary;
    requireValue(summary && typeof summary === "object", "缺少索引统计");
    const expected = {assembly_count: value.cases.length, part_instance_count: parts, source_count: sources.size, source_generated_trajectory_count: value.cases.length, author_manual_count: 0, local_physics_verified_count: 0};
    for (const [key, count] of Object.entries(expected)) requireValue(Number.isSafeInteger(summary[key]) && summary[key] === count, "统计与逐件证据不符：" + key);
    return value;
  }
  function bounds(value, label) {
    requireValue(value && vec(value.min) && vec(value.max) && value.min.every((number, axis) => number <= value.max[axis]) && value.max.some((number, axis) => number > value.min[axis]), label + "无效");
    return value;
  }
  function validatePose(pose) {
    requireValue(Array.isArray(pose) && pose.length === 7 && pose.every(Number.isFinite), "源姿态必须为有限的 xyz + qwxyz");
    const length = Math.hypot(...pose.slice(3)); requireValue(length > 0 && Math.abs(length - 1) <= .001, "源姿态四元数不是单位旋转"); return pose;
  }
  function decodeBuffer(encoded, count, width, kind) {
    integer(count, 1, kind === "float32" ? MAX_VERTICES : MAX_TRIANGLES, "网格数组数量");
    requireValue(["float32", "uint32"].includes(kind), "不支持的网格精度");
    const length = count * width * 4;
    requireValue(length <= MAX_BYTES && typeof encoded === "string" && encoded.length === Math.ceil(length / 3) * 4 && /^[A-Za-z0-9+/]*={0,2}$/.test(encoded), "网格 base64 长度或编码不符");
    const binary = atob(encoded); requireValue(binary.length === length, "网格原始字节数量不符");
    const bytes = new Uint8Array(length); for (let index = 0; index < length; index++) bytes[index] = binary.charCodeAt(index);
    const reader = new DataView(bytes.buffer), values = kind === "float32" ? new Float32Array(count * width) : new Uint32Array(count * width);
    for (let index = 0; index < values.length; index++) values[index] = kind === "float32" ? reader.getFloat32(index * 4, true) : reader.getUint32(index * 4, true);
    return values;
  }
  function decodeMesh(mesh) {
    requireValue(mesh && mesh.encoding === "base64-le" && mesh.vertex_dtype === "float32", "网格编码或精度不符");
    const vertices = decodeBuffer(mesh.vertices, mesh.vertex_count, 3, "float32"), triangles = decodeBuffer(mesh.triangles, mesh.triangle_count, 3, "uint32");
    requireValue(vertices.every(Number.isFinite), "网格含非有限坐标");
    requireValue(triangles.every(index => index < mesh.vertex_count), "网格索引越界");
    const low = [Infinity, Infinity, Infinity], high = [-Infinity, -Infinity, -Infinity];
    for (let index = 0; index < vertices.length; index++) { const axis = index % 3; low[axis] = Math.min(low[axis], vertices[index]); high[axis] = Math.max(high[axis], vertices[index]); }
    bounds({min: low, max: high}, "零件局部包围盒");
    return {vertices, triangles, bounds: {min: low, max: high}};
  }
  function validateScene(data, row) {
    requireValue(data && data.schema_version === 1 && data.id === row.id && data.source_id === row.source_id && data.unit === "source_normalized" && data.sequence_kind === KIND && data.local_physics_verified === false, "场景身份、单位或验证声明与目录不符");
    requireValue(Array.isArray(data.order) && data.order.length === row.order.length && data.order.every((id, index) => id === row.order[index]), "场景顺序与来源目录不符");
    requireValue(Array.isArray(data.parts) && data.parts.length === row.parts.length, "场景零件数量不符");
    const expected = new Map(row.parts.map(part => [part.id, part])), ids = new Set(); let vertices = 0, triangles = 0, poses = 0;
    for (const part of data.parts) {
      requireValue(part && expected.has(part.id) && !ids.has(part.id) && part.label === expected.get(part.id).label, "场景零件 ID 或名称不符"); ids.add(part.id);
      requireValue(Array.isArray(part.poses) && part.poses.length >= 1 && part.poses.length <= MAX_POSES, "源轨迹帧数无效");
      poses += part.poses.length; requireValue(poses <= MAX_POSES, "源轨迹帧数超过预算"); part.poses.forEach(validatePose);
      const mesh = part.mesh; requireValue(mesh && mesh.encoding === "base64-le" && mesh.vertex_dtype === "float32", "源网格合同无效");
      vertices += integer(mesh.vertex_count, 1, MAX_VERTICES, "源网格顶点数"); triangles += integer(mesh.triangle_count, 1, MAX_TRIANGLES, "源网格三角面数");
      requireValue(vertices <= MAX_VERTICES && triangles <= MAX_TRIANGLES, "整件显示网格超过预算");
    }
    bounds(data.bounds, "全轨迹包围盒"); bounds(data.assembly_bounds, "最终整件包围盒");
    requireValue(data.assembly_bounds.min.every((value, axis) => value >= data.bounds.min[axis] - 1e-5) && data.assembly_bounds.max.every((value, axis) => value <= data.bounds.max[axis] + 1e-5), "最终整件不在声明的全轨迹范围内");
    return data;
  }
  function slerp(first, last, fraction) {
    const a = first.map(value => value / Math.hypot(...first)), b = last.map(value => value / Math.hypot(...last));
    let cosine = dot(a, b); if (cosine < 0) { for (let axis = 0; axis < 4; axis++) b[axis] = -b[axis]; cosine = -cosine; }
    cosine = clamp(cosine, -1, 1); let result;
    if (cosine > .9995) result = a.map((value, axis) => value + fraction * (b[axis] - value));
    else { const angle = Math.acos(cosine), denominator = Math.sin(angle); result = a.map((value, axis) => (Math.sin((1 - fraction) * angle) * value + Math.sin(fraction * angle) * b[axis]) / denominator); }
    const norm = Math.hypot(...result); return result.map(value => value / norm);
  }
  function poseAt(poses, fraction) {
    requireValue(Number.isFinite(fraction), "插值进度不是有限数字");
    if (fraction <= 0 || poses.length === 1) return poses[0].slice();
    if (fraction >= 1) return poses[poses.length - 1].slice();
    const frame = fraction * (poses.length - 1), index = Math.floor(frame), p = frame - index, a = poses[index], b = poses[index + 1];
    return a.slice(0, 3).map((value, axis) => value + p * (b[axis] - value)).concat(slerp(a.slice(3), b.slice(3), p));
  }
  function duration(scene) { return scene.order.length * STEP_SECONDS; }
  function activeStep(scene, time) { const end = duration(scene); return time >= end ? -1 : Math.floor(clamp(time, 0, end) / STEP_SECONDS); }
  function timeline(scene, time) {
    requireValue(Number.isFinite(time), "展示时间不是有限数字");
    const t = clamp(time, 0, duration(scene)), parts = new Map(scene.parts.map(part => [part.id, part])), visible = new Map();
    scene.order.forEach((id, index) => { const local = (t - index * STEP_SECONDS) / STEP_SECONDS; if (local >= 0) visible.set(id, poseAt(parts.get(id).poses, clamp(local, 0, 1))); });
    return visible;
  }
  function nextStep(scene, time) { return clamp((Math.floor(clamp(time, 0, duration(scene)) / STEP_SECONDS) + 1) * STEP_SECONDS, 0, duration(scene)); }
  function previousStep(scene, time) { return clamp((Math.ceil(clamp(time, 0, duration(scene)) / STEP_SECONDS) - 1) * STEP_SECONDS, 0, duration(scene)); }
  function rotation(pose) {
    const norm = Math.hypot(...pose.slice(3)), [w, x, y, z] = pose.slice(3).map(value => value / norm);
    return new Float32Array([1 - 2 * (y * y + z * z), 2 * (x * y + w * z), 2 * (x * z - w * y), 2 * (x * y - w * z), 1 - 2 * (x * x + z * z), 2 * (y * z + w * x), 2 * (x * z + w * y), 2 * (y * z - w * x), 1 - 2 * (x * x + y * y)]);
  }
  function abortIfNeeded(signal) { if (signal?.aborted) throw new DOMException("场景读取已取消", "AbortError"); }
  async function boundedBytes(stream, expected, signal) {
    integer(expected, 1, MAX_BYTES, "数据流字节数"); abortIfNeeded(signal); requireValue(stream && typeof stream.getReader === "function", "浏览器无法读取场景数据流");
    const reader = stream.getReader(), chunks = []; let size = 0;
    const cancel = () => { reader.cancel().catch(() => {}); }; signal?.addEventListener("abort", cancel, {once: true});
    try {
      while (true) { abortIfNeeded(signal); const item = await reader.read(); abortIfNeeded(signal); if (item.done) break; size += item.value.byteLength; requireValue(size <= expected, "数据流超出声明字节预算"); chunks.push(item.value); }
      requireValue(size === expected, "场景数据流长度不符");
      const bytes = new Uint8Array(size); let offset = 0; for (const chunk of chunks) { bytes.set(chunk, offset); offset += chunk.byteLength; } return bytes;
    } catch (error) { await reader.cancel().catch(() => {}); throw error; }
    finally { signal?.removeEventListener("abort", cancel); reader.releaseLock(); }
  }
  async function digest(bytes, cryptoImpl) { const value = await cryptoImpl.subtle.digest("SHA-256", bytes); return Array.from(new Uint8Array(value), byte => byte.toString(16).padStart(2, "0")).join(""); }
  async function loadScene(row, signal, dependencies = {}) {
    const base = dependencies.base, fetchImpl = dependencies.fetch || globalThis.fetch, cryptoImpl = dependencies.crypto || globalThis.crypto, unzip = dependencies.DecompressionStream || globalThis.DecompressionStream;
    validateRow(row, base); requireValue(typeof fetchImpl === "function" && cryptoImpl?.subtle && typeof unzip === "function", "轨迹回放需要支持 gzip 和 WebCrypto 的现代浏览器"); abortIfNeeded(signal);
    const response = await fetchImpl(localURL(row.scene_url, base, ".json.gz"), {signal, cache: "no-cache", redirect: "error"});
    requireValue(response.ok, "读取本地场景失败：HTTP " + response.status); abortIfNeeded(signal);
    const declared = response.headers?.get("Content-Length"); if (declared != null) requireValue(declared === String(row.scene_bytes), "HTTP 场景字节数与索引不符");
    const packed = await boundedBytes(response.body, row.scene_bytes, signal); requireValue(await digest(packed, cryptoImpl) === row.scene_sha256, "压缩场景 SHA-256 与目录不符"); abortIfNeeded(signal);
    const unpacked = await boundedBytes(new Blob([packed]).stream().pipeThrough(new unzip("gzip")), row.scene_uncompressed_bytes, signal);
    requireValue(await digest(unpacked, cryptoImpl) === row.scene_content_sha256, "解压场景 SHA-256 与目录不符"); abortIfNeeded(signal);
    return validateScene(JSON.parse(new TextDecoder("utf-8", {fatal: true}).decode(unpacked)), row);
  }
  function selectionGate() {
    let token = 0, current = null;
    return {begin() { current?.controller.abort(); current = {token: ++token, controller: new AbortController()}; return current; }, isCurrent(request) { return current === request && request.token === token && !request.controller.signal.aborted; }, dispose() { current?.controller.abort(); current = null; token++; }};
  }
  async function acquireCurrent(gate, row, loader, create, accept) {
    const request = gate.begin(); let renderer = null;
    try {
      const scene = await loader(row, request.controller.signal); if (!gate.isCurrent(request)) return false;
      renderer = create(scene); if (!gate.isCurrent(request)) { renderer.dispose(); return false; }
      accept(scene, renderer); renderer = null; return true;
    } catch (error) { renderer?.dispose(); if (!gate.isCurrent(request) || error.name === "AbortError") return false; throw error; }
  }
  function makeRenderer(canvas, scene) {
    const geometry = scene.parts.map(part => {
      const mesh = decodeMesh(part.mesh), values = new Float32Array(part.mesh.triangle_count * 18); let cursor = 0;
      for (let index = 0; index < mesh.triangles.length; index += 3) {
        const points = Array.from(mesh.triangles.subarray(index, index + 3), vertex => Array.from(mesh.vertices.subarray(vertex * 3, vertex * 3 + 3)));
        const normal = cross(points[1].map((value, axis) => value - points[0][axis]), points[2].map((value, axis) => value - points[0][axis])), length = Math.hypot(...normal);
        const unit = length > 0 ? normal.map(value => value / length) : [0, 0, 1];
        for (const point of points) { values.set(point, cursor); cursor += 3; values.set(unit, cursor); cursor += 3; }
      }
      return {id: part.id, values, bounds: mesh.bounds};
    });
    requireValue(geometry.reduce((sum, part) => sum + part.values.byteLength, 0) <= MAX_BYTES, "GPU 网格超过显示预算");
    const gl = canvas.getContext("webgl", {alpha: false, antialias: true, depth: true, preserveDrawingBuffer: true}); requireValue(gl, "WebGL 不可用；保留真实末帧参考图与来源文件");
    const shaders = [], buffers = [], meshes = new Map(); let program = null, disposed = false;
    const release = (method, resource) => { try { gl[method](resource); } catch (_) {} };
    const releaseShaders = () => { while (shaders.length) release("deleteShader", shaders.pop()); };
    const dispose = () => { if (disposed) return; disposed = true; releaseShaders(); while (buffers.length) release("deleteBuffer", buffers.pop()); if (program) { release("useProgram", null); release("deleteProgram", program); program = null; } meshes.clear(); };
    try {
      const shader = (type, source) => { const item = gl.createShader(type); requireValue(item, "GPU 着色器创建失败"); shaders.push(item); gl.shaderSource(item, source); gl.compileShader(item); requireValue(gl.getShaderParameter(item, gl.COMPILE_STATUS), "GPU 着色器编译失败"); return item; };
      const vertex = shader(gl.VERTEX_SHADER, "precision highp float;attribute vec3 pos;attribute vec3 normal;uniform mat3 rotation;uniform vec3 translation;uniform vec3 center;uniform vec3 rightV;uniform vec3 upV;uniform vec3 backV;uniform vec2 scale;uniform float depthScale;varying vec3 viewNormal;void main(){vec3 p=rotation*pos+translation-center;gl_Position=vec4(dot(p,rightV)*scale.x,dot(p,upV)*scale.y,-dot(p,backV)*depthScale,1.0);vec3 n=rotation*normal;viewNormal=vec3(dot(n,rightV),dot(n,upV),dot(n,backV));}");
      const fragment = shader(gl.FRAGMENT_SHADER, "precision mediump float;varying vec3 viewNormal;uniform vec3 color;void main(){vec3 n=viewNormal/max(length(viewNormal),0.0001);float shade=0.42+0.58*abs(dot(n,normalize(vec3(-0.35,0.6,1.0))));gl_FragColor=vec4(color*shade,1.0);}");
      program = gl.createProgram(); requireValue(program, "GPU 程序创建失败"); gl.attachShader(program, vertex); gl.attachShader(program, fragment); gl.linkProgram(program); requireValue(gl.getProgramParameter(program, gl.LINK_STATUS), "GPU 程序链接失败"); releaseShaders();
      const uniforms = Object.fromEntries(["rotation", "translation", "center", "rightV", "upV", "backV", "scale", "depthScale", "color"].map(name => [name, gl.getUniformLocation(program, name)]));
      requireValue(Object.values(uniforms).every(value => value != null), "GPU uniform 位置无效");
      const attributes = {pos: gl.getAttribLocation(program, "pos"), normal: gl.getAttribLocation(program, "normal")}; requireValue(Object.values(attributes).every(value => Number.isInteger(value) && value >= 0), "GPU attribute 位置无效");
      for (const part of geometry) { const buffer = gl.createBuffer(); requireValue(buffer, "GPU 缓冲创建失败"); buffers.push(buffer); gl.bindBuffer(gl.ARRAY_BUFFER, buffer); gl.bufferData(gl.ARRAY_BUFFER, part.values, gl.STATIC_DRAW); requireValue(gl.getError() === gl.NO_ERROR, "GPU 网格上传失败"); meshes.set(part.id, {buffer, count: part.values.length / 6, bounds: part.bounds}); }
      return {
        draw(time, selectedPart, camera) {
          requireValue(!disposed && !gl.isContextLost?.(), "WebGL 场景已经释放或上下文丢失");
          const selected = selectedPart ? meshes.get(selectedPart) : null; requireValue(!selectedPart || selected, "所选零件不属于当前整件");
          const sourceBounds = selected ? selected.bounds : scene.bounds, half = sourceBounds.max.map((value, axis) => (value - sourceBounds.min[axis]) / 2), center = sourceBounds.min.map((value, axis) => (value + sourceBounds.max[axis]) / 2);
          const width = Math.max(1, Math.round(canvas.clientWidth * Math.min(globalThis.devicePixelRatio || 1, 2))), height = Math.max(1, Math.round(canvas.clientHeight * Math.min(globalThis.devicePixelRatio || 1, 2))), aspect = width / height;
          if (canvas.width !== width || canvas.height !== height) { canvas.width = width; canvas.height = height; }
          const back = [Math.cos(camera.elevation) * Math.cos(camera.azimuth), Math.cos(camera.elevation) * Math.sin(camera.azimuth), Math.sin(camera.elevation)], rightRaw = cross([0, 0, 1], back), right = rightRaw.map(value => value / Math.hypot(...rightRaw)), up = cross(back, right);
          let extentX = 0, extentY = 0; for (let mask = 0; mask < 8; mask++) { const corner = half.map((value, axis) => value * ((mask >> axis) & 1 ? 1 : -1)); extentX = Math.max(extentX, Math.abs(dot(corner, right))); extentY = Math.max(extentY, Math.abs(dot(corner, up))); }
          const scale = camera.zoom / (1.18 * Math.max(extentY, extentX / aspect, 1e-8)), visible = selected ? new Map([[selectedPart, [0, 0, 0, 1, 0, 0, 0]]]) : timeline(scene, time);
          gl.viewport(0, 0, width, height); gl.clearColor(.925, .948, .919, 1); gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT); gl.enable(gl.DEPTH_TEST); gl.depthFunc(gl.LEQUAL); gl.disable(gl.CULL_FACE); gl.useProgram(program);
          gl.uniform3fv(uniforms.center, center); gl.uniform3fv(uniforms.rightV, right); gl.uniform3fv(uniforms.upV, up); gl.uniform3fv(uniforms.backV, back); gl.uniform2f(uniforms.scale, scale / aspect, scale); gl.uniform1f(uniforms.depthScale, 1 / (Math.hypot(...half) * 3 + 1e-8));
          const active = activeStep(scene, time);
          for (const [id, pose] of visible) { const mesh = meshes.get(id), index = scene.order.indexOf(id); gl.bindBuffer(gl.ARRAY_BUFFER, mesh.buffer); gl.enableVertexAttribArray(attributes.pos); gl.vertexAttribPointer(attributes.pos, 3, gl.FLOAT, false, 24, 0); gl.enableVertexAttribArray(attributes.normal); gl.vertexAttribPointer(attributes.normal, 3, gl.FLOAT, false, 24, 12); gl.uniformMatrix3fv(uniforms.rotation, false, rotation(pose)); gl.uniform3fv(uniforms.translation, pose.slice(0, 3)); gl.uniform3fv(uniforms.color, !selected && index === active ? [.80, .43, .23] : palette[index % palette.length]); gl.drawArrays(gl.TRIANGLES, 0, mesh.count); }
          requireValue(gl.getError() === gl.NO_ERROR, "GPU 绘制失败");
        }, dispose
      };
    } catch (error) { dispose(); throw error; }
  }
  function filterCases(rows, query, source, range) {
    const search = String(query || "").trim().toLocaleLowerCase(), limits = range ? String(range).split("-").map(Number) : null;
    return rows.filter(row => (!source || row.source_dataset === source) && (!limits || (row.part_instance_count >= limits[0] && row.part_instance_count <= limits[1])) && (!search || [row.id, row.source_id, row.title || "", row.source_dataset, ...row.parts.map(part => part.label)].join(" ").toLocaleLowerCase().includes(search)));
  }
  function paginate(rows, requestedPage) { const pages = Math.max(1, Math.ceil(rows.length / PAGE_SIZE)), page = clamp(Number.isInteger(requestedPage) ? requestedPage : 0, 0, pages - 1); return {page, pages, rows: rows.slice(page * PAGE_SIZE, (page + 1) * PAGE_SIZE)}; }
  const api = {validateIndex, validateRow, validateScene, validatePose, decodeBuffer, decodeMesh, localURL, sourceURL, slerp, poseAt, rotation, duration, activeStep, timeline, nextStep, previousStep, boundedBytes, loadScene, selectionGate, acquireCurrent, makeRenderer, filterCases, paginate, PAGE_SIZE};
  if (typeof module !== "undefined" && module.exports) { module.exports = api; return; }
  if (typeof document === "undefined") return;

  const $ = id => document.getElementById(id), canvas = $("seq-canvas"), gate = selectionGate();
  const state = {data: null, row: null, scene: null, renderer: null, time: 0, selectedPart: "", page: 0, playing: false, last: 0, frame: null};
  const camera = {azimuth: -.9, elevation: .58, zoom: 1}, count = value => new Intl.NumberFormat("zh-CN").format(value);
  const titleOf = row => row.title || row.source_dataset + " / " + row.source_id;
  function node(tag, value, className) { const item = document.createElement(tag); if (value != null) item.textContent = value; if (className) item.className = className; return item; }
  function status(message, warning = false) { $("seq-study-status").textContent = message; $("seq-study-status").classList.toggle("warning", warning); }
  function image(id, value, description) { const target = $(id), url = localURL(value); target.hidden = !url; target.alt = description; if (url) target.src = url; else target.removeAttribute("src"); }
  function link(id, value) { const target = $(id), url = localURL(value); target.hidden = !url; if (url) target.href = url; else target.removeAttribute("href"); }
  function controls(enabled) { for (const id of ["seq-play", "seq-previous", "seq-next", "seq-start", "seq-final", "seq-time", "seq-reset-camera", "seq-part-select"]) $(id).disabled = !enabled; if (enabled && state.selectedPart) for (const id of ["seq-play", "seq-previous", "seq-next", "seq-start", "seq-time"]) $(id).disabled = true; }
  function resetCamera() { camera.azimuth = -.9; camera.elevation = .58; camera.zoom = 1; }
  function updateTimeline() {
    const end = state.scene ? duration(state.scene) : 0, active = state.scene ? activeStep(state.scene, state.time) : -1;
    $("seq-time").max = String(end || 1); $("seq-time").value = String(state.time); $("seq-time-label").textContent = end ? state.time.toFixed(2) + " / " + end.toFixed(2) + " s" : "尚未读取轨迹";
    $("seq-stage-time").textContent = state.scene && !state.selectedPart ? state.time.toFixed(2) + " / " + end.toFixed(2) + " s" : "";
    $("seq-play").textContent = state.playing ? "暂停" : state.time >= end && end ? "重新回放来源轨迹" : "回放来源轨迹";
    const part = state.row?.parts.find(item => item.id === (state.selectedPart || state.scene?.order[active]));
    const label = state.selectedPart ? "独立零件 · " + part.label + " · 真实局部网格" : active < 0 ? "最终整件 · 严格使用各源轨迹末帧" : "来源步骤 " + (active + 1) + " / " + state.scene.order.length + " · " + part.label;
    $("seq-phase-label").textContent = state.selectedPart ? "独立零件 · 局部坐标" : active < 0 ? "最终整件" : "来源步骤 " + (active + 1);
    if ($("seq-current-step").textContent !== label) $("seq-current-step").textContent = label;
    const instruction = state.row?.step_instructions?.find(item => item.part_id === part?.id);
    $("seq-instruction-panel").hidden = !instruction;
    if (instruction) { $("seq-instruction-part").textContent = "零件 " + instruction.part_id + " · 来源生成注释"; if ($("seq-instruction-text").textContent !== instruction.text) $("seq-instruction-text").textContent = instruction.text; }
    $("seq-step-list").querySelectorAll("button").forEach((button, index) => { if (!state.selectedPart && index === active) button.setAttribute("aria-current", "step"); else button.removeAttribute("aria-current"); button.classList.toggle("done", state.time >= (index + 1) * STEP_SECONDS); });
  }
  function stop() { state.playing = false; state.last = 0; if (state.frame != null) cancelAnimationFrame(state.frame); state.frame = null; updateTimeline(); }
  function fail(error) { stop(); state.renderer?.dispose(); state.renderer = null; canvas.hidden = true; $("seq-stage-poster").hidden = !localURL(state.row?.thumbnail_url); $("seq-stage-empty").hidden = !$("seq-stage-poster").hidden; $("seq-stage-empty").textContent = "交互场景未能加载；来源文件仍可下载。"; controls(false); status(error.message || "来源场景加载失败", true); }
  function draw() { if (state.renderer) { try { state.renderer.draw(state.time, state.selectedPart, camera); } catch (error) { fail(error); return; } } updateTimeline(); }
  function seek(time) { stop(); if (!state.scene) return; state.time = clamp(time, 0, duration(state.scene)); draw(); }
  function whole() { state.selectedPart = ""; $("seq-part-select").value = ""; link("seq-part-download", null); controls(Boolean(state.renderer)); }
  function tick(now) { if (!state.playing || !state.scene) return; if (state.last) state.time = Math.min(duration(state.scene), state.time + (now - state.last) / 1000 * Number($("seq-speed").value)); state.last = now; draw(); if (!state.playing) return; if (state.time >= duration(state.scene)) { stop(); return; } state.frame = requestAnimationFrame(tick); }
  function renderEvidence(row) {
    const panel = $("seq-evidence-content"), list = node("dl");
    const values = [["实际来源", row.source_dataset], ["来源整件 ID", row.source_id], ["零件实例", count(row.part_instance_count)], ["不同零件定义", row.distinct_part_definition_count === null ? "来源未提供；不把实例数当定义数" : count(row.distinct_part_definition_count)], ["独立零件文件", count(row.independent_part_file_count)], ["格式与单位", "OBJ / source_normalized，非工程毫米"], ["流程类型", "研究算法生成的来源装配轨迹；不是作者工艺"], ["本机物理复验", "未进行；插值回放不验证碰撞、配合或工具可达"], ["最终整件", "所有独立零件按各源 poses[-1] 组合"], ["场景 SHA-256", row.scene_sha256], ["许可与用途", row.license_summary]];
    for (const [name, value] of values) list.append(node("dt", name), node("dd", value));
    const source = node("a", "打开实际来源页面"); source.href = sourceURL(row.source_url); source.target = "_blank"; source.rel = "noreferrer noopener"; panel.replaceChildren(list, source);
  }
  function renderParts(row, scene) {
    const select = $("seq-part-select"), list = $("seq-step-list"), byId = new Map(row.parts.map(part => [part.id, part]));
    select.replaceChildren(node("option", "整件与来源装配轨迹")); select.children[0].value = "";
    for (const part of row.parts) { const option = node("option", part.label); option.value = part.id; select.append(option); }
    const fragment = document.createDocumentFragment();
    row.order.forEach((id, index) => { const part = byId.get(id), item = node("li"), button = node("button", null, "step-button"), label = node("span", part.label, "step-text"); button.type = "button"; label.append(node("small", scene ? count(scene.parts.find(value => value.id === id).poses.length) + " 个源姿态" : "来源轨迹待读取")); button.append(node("span", String(index + 1), "step-index"), label); button.disabled = !scene; button.addEventListener("click", () => { whole(); seek(index * STEP_SECONDS); }); item.append(button); fragment.append(item); });
    list.replaceChildren(fragment); $("seq-step-count").textContent = count(row.order.length) + " 个零件";
  }
  async function selectCase(id, scroll = false) {
    const row = state.data.cases.find(item => item.id === id); if (!row) return;
    stop(); state.renderer?.dispose(); state.renderer = null; state.row = row; state.scene = null; state.time = 0; state.selectedPart = ""; resetCamera(); controls(false);
    $("seq-case-title").textContent = titleOf(row); $("seq-case-source").textContent = row.source_dataset + " / " + row.source_id;
    $("seq-case-counts").textContent = count(row.part_instance_count) + " 个零件实例 · " + count(row.independent_part_file_count) + " 份独立 OBJ · 来源生成轨迹";
    canvas.hidden = true; image("seq-stage-poster", row.thumbnail_url, titleOf(row) + " 来源末帧组合的采样缩略图"); image("seq-final-image", row.thumbnail_url, titleOf(row) + " 各源零件末帧的采样缩略图");
    $("seq-final-empty").hidden = Boolean(localURL(row.thumbnail_url)); $("seq-stage-empty").hidden = Boolean(localURL(row.thumbnail_url)); $("seq-stage-empty").textContent = "正在读取当前整件的来源轨迹。";
    for (const [name, field] of [["seq-scene-download", "scene_url"], ["seq-order-download", "order_url"], ["seq-motions-download", "motions_url"], ["seq-manual-download", "manual_url"], ["seq-manifest-download", "manifest_url"]]) link(name, row[field]);
    link("seq-part-download", null); renderParts(row, null); renderEvidence(row); renderCatalog(); status("正在核验当前场景的字节数、SHA-256、零件与来源顺序。只加载这一件。"); updateTimeline();
    try {
      const accepted = await acquireCurrent(gate, row, loadScene, scene => makeRenderer(canvas, scene), (scene, renderer) => { state.scene = scene; state.renderer = renderer; state.time = duration(scene); renderParts(row, scene); canvas.hidden = false; $("seq-stage-poster").hidden = true; $("seq-stage-empty").hidden = true; controls(true); status("当前真实零件、源姿态与场景哈希已核验。来源轨迹插值回放，不是本地物理验证。固定相机范围覆盖全部来源轨迹。"); draw(); });
      if (!accepted) return;
    } catch (error) { fail(error); }
    if (scroll) $("sequence-study").scrollIntoView({behavior: "auto", block: "start"});
  }
  function renderCatalog() {
    if (!state.data) return;
    const rows = filterCases(state.data.cases, $("seq-search").value, $("seq-source-filter").value, $("seq-parts-filter").value), page = paginate(rows, state.page); state.page = page.page;
    const fragment = document.createDocumentFragment();
    for (const row of page.rows) {
      const article = node("article", null, "case-card" + (state.row?.id === row.id ? " selected" : "")), preview = node("button", null, "case-preview"), content = node("div", null, "case-content"); preview.type = "button"; preview.setAttribute("aria-label", "查看 " + titleOf(row) + " 的来源装配轨迹");
      const url = localURL(row.thumbnail_url);
      if (url) { const img = node("img"); img.src = url; img.alt = titleOf(row) + " 来源末帧采样缩略图"; img.loading = "lazy"; img.decoding = "async"; preview.append(img, node("span", "源末帧采样缩略图", "preview-label")); }
      else preview.append(node("span", "未提供末帧参考图", "preview-empty"));
      const open = node("button", "查看来源轨迹"); open.type = "button"; preview.addEventListener("click", () => selectCase(row.id, true)); open.addEventListener("click", () => selectCase(row.id, true));
      content.append(node("p", row.source_id, "case-id"), node("h3", titleOf(row)), node("p", count(row.part_instance_count) + " 个零件实例 / " + count(row.independent_part_file_count) + " 份独立件文件", "case-meta"), node("p", "来源生成轨迹 · 未做本地物理复验", "case-meta"), open);
      const source = node("a", "来源：" + row.source_dataset, "case-source"); source.href = sourceURL(row.source_url); source.target = "_blank"; source.rel = "noreferrer noopener"; content.append(source); article.append(preview, content); fragment.append(article);
    }
    $("seq-case-grid").replaceChildren(fragment); $("seq-cases-empty").hidden = rows.length > 0; $("seq-result-count").textContent = "匹配 " + count(rows.length) + " / " + count(state.data.cases.length) + " 个整件";
    $("seq-page-label").textContent = "第 " + (page.page + 1) + " / " + page.pages + " 页"; $("seq-page-previous").disabled = page.page === 0; $("seq-page-next").disabled = page.page >= page.pages - 1;
  }
  let drag = null;
  canvas.addEventListener("pointerdown", event => { if (!state.renderer) return; drag = [event.clientX, event.clientY]; canvas.setPointerCapture(event.pointerId); canvas.classList.add("dragging"); });
  canvas.addEventListener("pointermove", event => { if (!drag) return; camera.azimuth -= (event.clientX - drag[0]) * .008; camera.elevation = clamp(camera.elevation + (event.clientY - drag[1]) * .008, -1.4, 1.4); drag = [event.clientX, event.clientY]; draw(); });
  const endDrag = () => { drag = null; canvas.classList.remove("dragging"); }; canvas.addEventListener("pointerup", endDrag); canvas.addEventListener("pointercancel", endDrag); canvas.addEventListener("lostpointercapture", endDrag);
  canvas.addEventListener("wheel", event => { if (!state.renderer) return; event.preventDefault(); camera.zoom = clamp(camera.zoom * Math.exp(-event.deltaY * .001), .25, 8); draw(); }, {passive: false});
  canvas.addEventListener("keydown", event => { if (!state.renderer) return; const keys = {ArrowLeft: [-.12, 0], ArrowRight: [.12, 0], ArrowUp: [0, .12], ArrowDown: [0, -.12]}; if (keys[event.key]) { event.preventDefault(); camera.azimuth += keys[event.key][0]; camera.elevation = clamp(camera.elevation + keys[event.key][1], -1.4, 1.4); draw(); } else if (event.key.toLowerCase() === "r") { resetCamera(); draw(); } });
  $("seq-play").addEventListener("click", () => { if (!state.scene || !state.renderer || state.selectedPart) return; if (state.playing) { stop(); return; } if (state.time >= duration(state.scene)) state.time = 0; state.playing = true; state.last = 0; updateTimeline(); state.frame = requestAnimationFrame(tick); });
  $("seq-time").addEventListener("input", event => seek(Number(event.target.value)));
  $("seq-next").addEventListener("click", () => { if (state.scene) seek(nextStep(state.scene, state.time)); }); $("seq-previous").addEventListener("click", () => { if (state.scene) seek(previousStep(state.scene, state.time)); });
  $("seq-start").addEventListener("click", () => { whole(); seek(0); }); $("seq-final").addEventListener("click", () => { whole(); if (state.scene) seek(duration(state.scene)); }); $("seq-reset-camera").addEventListener("click", () => { resetCamera(); draw(); });
  $("seq-part-select").addEventListener("change", event => { stop(); state.selectedPart = event.target.value; resetCamera(); const part = state.row.parts.find(item => item.id === state.selectedPart); link("seq-part-download", part?.url); controls(Boolean(state.renderer)); draw(); });
  $("seq-filters").addEventListener("submit", event => event.preventDefault());
  for (const id of ["seq-search", "seq-source-filter", "seq-parts-filter"]) $(id).addEventListener(id === "seq-search" ? "input" : "change", () => { state.page = 0; renderCatalog(); });
  $("seq-reset-filters").addEventListener("click", () => { $("seq-search").value = ""; $("seq-source-filter").value = ""; $("seq-parts-filter").value = ""; state.page = 0; renderCatalog(); });
  $("seq-page-previous").addEventListener("click", () => { state.page--; renderCatalog(); }); $("seq-page-next").addEventListener("click", () => { state.page++; renderCatalog(); });
  $("seq-final-image").addEventListener("error", () => { $("seq-final-image").hidden = true; $("seq-final-empty").hidden = false; }); $("seq-stage-poster").addEventListener("error", () => { $("seq-stage-poster").hidden = true; $("seq-stage-empty").hidden = !canvas.hidden; });
  window.addEventListener("resize", draw); window.addEventListener("pagehide", () => { gate.dispose(); stop(); state.renderer?.dispose(); state.renderer = null; });
  if (typeof ResizeObserver === "function") new ResizeObserver(draw).observe(canvas);
  try {
    state.data = validateIndex(JSON.parse($("sequence-index").textContent));
    const fields = {"seq-assembly-count": "assembly_count", "seq-part-count": "part_instance_count", "seq-source-count": "source_count", "seq-trajectory-count": "source_generated_trajectory_count", "seq-manual-count": "author_manual_count", "seq-verified-count": "local_physics_verified_count"}; for (const [id, field] of Object.entries(fields)) $(id).textContent = count(state.data.summary[field]);
    for (const source of [...new Set(state.data.cases.map(row => row.source_dataset))].sort()) { const option = node("option", source); option.value = source; $("seq-source-filter").append(option); }
    const requested = new URL(location.href).searchParams.get("case"), row = state.data.cases.find(item => item.id === requested) || state.data.cases[0]; state.page = Math.floor(state.data.cases.indexOf(row) / PAGE_SIZE); renderCatalog(); selectCase(row.id);
  } catch (error) { controls(false); $("seq-catalog-status").hidden = false; $("seq-catalog-status").textContent = "装配目录校验失败：" + error.message; status("未加载未经核验的整件。", true); }
})();
