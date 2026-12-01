"use strict";

const {test} = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const {createHash, webcrypto} = require("node:crypto");
const {gzipSync} = require("node:zlib");
const vm = require("node:vm");
const api = require("../web/assembly-sequences.js");

const root = path.resolve(__dirname, ".."), base = "http://localhost:8877/reports/assembly-sequences.html";
const source = fs.readFileSync(path.join(root, "web/assembly-sequences.js"), "utf8");
const template = fs.readFileSync(path.join(root, "web/assembly-sequences.template.html"), "utf8");
const hash = bytes => createHash("sha256").update(bytes).digest("hex");
function encoded(values, kind) { const result = Buffer.alloc(values.length * 4); values.forEach((value, index) => result[kind === "float32" ? "writeFloatLE" : "writeUInt32LE"](value, index * 4)); return result.toString("base64"); }
function mesh() { return {encoding: "base64-le", vertex_dtype: "float32", vertex_count: 3, triangle_count: 1, vertices: encoded([-.5, -.5, 0, .5, -.5, 0, 0, .5, 0], "float32"), triangles: encoded([0, 1, 2], "uint32")}; }
function fixture(id = "assembly-a", dataset = "AssemblyBench") {
  const row = {id, source_id: "source-" + id, title: null, source_dataset: dataset, source_url: "https://github.com/example/AssemblyBench/tree/0123456789", format: "OBJ", part_instance_count: 2, distinct_part_definition_count: null, independent_part_file_count: 2, order: ["0", "1"], sequence_kind: "research_generated_trajectory", local_physics_verified: false, scene_url: "assembly-sequences/scenes/" + id + ".json.gz", scene_bytes: 1, scene_uncompressed_bytes: 1, scene_sha256: "a".repeat(64), scene_content_sha256: "b".repeat(64), thumbnail_url: "assembly-sequences/thumbnails/" + id + ".svg", order_url: "../datasets/assembly-sequences/originals/" + id + "/order.json", motions_url: "../datasets/assembly-sequences/originals/" + id + "/motions.json", manual_url: "../datasets/assembly-sequences/originals/" + id + "/manual.json", manifest_url: "../datasets/assembly-sequences/manifests/" + id + ".json", parts: [{id: "0", label: "Base <script>alert(1)</script>", url: "../datasets/assembly-sequences/originals/" + id + "/0.obj"}, {id: "1", label: "Cover", url: "../datasets/assembly-sequences/originals/" + id + "/1.obj"}], license_summary: "Source data terms recorded separately; local study only."};
  const scene = {schema_version: 1, id, source_id: row.source_id, unit: "source_normalized", order: row.order.slice(), sequence_kind: row.sequence_kind, local_physics_verified: false, parts: [{id: "0", label: row.parts[0].label, mesh: mesh(), poses: [[-3, 0, 0, 1, 0, 0, 0], [0, 0, 0, 1, 0, 0, 0]]}, {id: "1", label: "Cover", mesh: mesh(), poses: [[4, 0, 0, 1, 0, 0, 0], [2, 0, 0, Math.SQRT1_2, 0, 0, Math.SQRT1_2], [1, 0, 0, 0, 0, 0, 1]]}], bounds: {min: [-10, -10, -10], max: [10, 10, 10]}, assembly_bounds: {min: [-1, -1, -1], max: [2, 1, 1]}};
  row.step_instructions = [{part_id: "0", text: "Source-generated fixture annotation.\n<script>untrusted source text</script>"}, {part_id: "1", text: "Source-generated cover annotation, not an author manufacturing instruction."}];
  const raw = Buffer.from(JSON.stringify(scene)), packed = gzipSync(raw); Object.assign(row, {scene_bytes: packed.length, scene_uncompressed_bytes: raw.length, scene_sha256: hash(packed), scene_content_sha256: hash(raw)});
  return {row, scene, raw, packed};
}
function index(rows) { return {schema_version: 1, summary: {assembly_count: rows.length, part_instance_count: rows.reduce((sum, row) => sum + row.part_instance_count, 0), source_count: new Set(rows.map(row => row.source_dataset)).size, source_generated_trajectory_count: rows.length, author_manual_count: 0, local_physics_verified_count: 0}, cases: rows}; }
function stream(bytes) { return new ReadableStream({start(controller) { controller.enqueue(new Uint8Array(bytes)); controller.close(); }}); }
function response(bytes, expected = bytes.length) { return {ok: true, status: 200, headers: {get: name => name === "Content-Length" ? String(expected) : null}, body: stream(bytes)}; }

test("template markers, DOM targets and text-only source rendering are complete", () => {
  const ids = Array.from(template.matchAll(/\bid="([^"]+)"/g), match => match[1]);
  assert.equal(new Set(ids).size, ids.length);
  for (const id of Array.from(source.matchAll(/\$\("([^"]+)"\)/g), match => match[1])) assert.ok(ids.includes(id), "Missing DOM target " + id);
  for (const marker of ["__SEQUENCE_CSS__", "__SEQUENCE_JS__", "__SEQUENCE_INDEX__"]) assert.equal(template.split(marker).length - 1, 1);
  assert.doesNotMatch(source, /\.innerHTML\b|\b(?:eval|Function)\s*\(|\bimport\s*\(/);
  assert.doesNotMatch(template, /<script\b[^>]*\bsrc\s*=/i);
  assert.doesNotMatch(template, /\b(?:src|href)="https?:/i);
  assert.match(template, /不是作者制造工艺/);
  assert.match(template, /源数据没有时间戳/);
  assert.match(template, /source-generated annotation/);
  assert.match(template, /缩略图采样源三角面/);
  assert.match(source, /固定相机范围覆盖全部来源轨迹/);
});

test("valid source records preserve a distinct assembly and its two independent parts", () => {
  const value = fixture(); assert.equal(api.validateRow(value.row, base), value.row); assert.equal(api.validateIndex(index([value.row]), base).summary.assembly_count, 1); assert.equal(api.validateScene(value.scene, value.row), value.scene);
  assert.equal(api.validateRow(value.row, base).distinct_part_definition_count, null);
});

const badRows = [
  ["unknown schema process", row => { row.sequence_kind = "illustrative_explode_assemble"; }],
  ["false local physics certification", row => { row.local_physics_verified = true; }],
  ["STEP format inflation", row => { row.format = "STEP"; }],
  ["single part is not an assembly", row => { row.part_instance_count = 1; }],
  ["unknown definition count not zero", row => { row.distinct_part_definition_count = 0; }],
  ["duplicate part id", row => { row.parts[1].id = "0"; }],
  ["missing ordered part", row => { row.order = ["0"]; }],
  ["repeated ordered part", row => { row.order = ["0", "0"]; }],
  ["unknown ordered part", row => { row.order = ["0", "other"]; }],
  ["independent file count mismatch", row => { row.parts[1].url = row.parts[0].url; }],
  ["unsafe source URL", row => { row.source_url = "javascript:alert(1)"; }],
  ["unbounded mesh request", row => { row.scene_uncompressed_bytes = 193 * 1024 * 1024; }],
  ["scene hash missing", row => { row.scene_sha256 = "bad"; }],
  ["part control character", row => { row.parts[0].label = "bad\nlabel"; }],
  ["unsafe manifest", row => { row.manifest_url = "../datasets/assembly-sequences/../../README.md"; }]
];
for (const [name, change] of badRows) test("rejects " + name, () => { const {row} = fixture(); change(row); assert.throws(() => api.validateRow(row, base)); });

test("summary counters cannot inflate assembly, part, source, author or validation totals", () => {
  for (const name of ["assembly_count", "part_instance_count", "source_count", "source_generated_trajectory_count", "author_manual_count", "local_physics_verified_count"]) { const value = index([fixture().row]); value.summary[name]++; assert.throws(() => api.validateIndex(value, base), undefined, name); }
  const duplicate = fixture().row; assert.throws(() => api.validateIndex(index([duplicate, duplicate]), base));
});

test("source-generated annotations remain bound to source order and never count as author manuals", () => {
  const row = fixture().row;
  assert.equal(api.validateRow(row, base), row);
  assert.equal(api.validateIndex(index([row]), base).summary.author_manual_count, 0);
  for (const change of [value => { value.step_instructions.pop(); }, value => { value.step_instructions[0].part_id = "1"; }, value => { value.step_instructions[0].text = ""; }, value => { value.step_instructions[0].text = "x".repeat(65537); }]) { const value = fixture().row; change(value); assert.throws(() => api.validateRow(value, base)); }
  const absent = fixture().row; delete absent.step_instructions; assert.equal(api.validateRow(absent, base), absent);
});

test("local URLs accept only canonical relative paths under the new collection", () => {
  assert.equal(api.localURL("assembly-sequences/scenes/a.json.gz", base, ".json.gz"), "http://localhost:8877/reports/assembly-sequences/scenes/a.json.gz");
  assert.equal(api.localURL("../datasets/assembly-sequences/originals/a/0.obj", base, ".obj"), "http://localhost:8877/datasets/assembly-sequences/originals/a/0.obj");
  for (const value of ["https://localhost:8877/reports/assembly-sequences/a.json.gz", "//evil.example/a.json.gz", "/reports/assembly-sequences/a.json.gz", "assembly-sequences/../../README.md", "assembly-sequences/%2e%2e/x", "assembly-sequences/.local/x", "assembly-sequences/a//x", "assembly-sequences/a\\x", "assembly-sequences/a%00x", "assembly-sequences/a%20x", "assembly-sequences/a%5cx", "assembly-sequences/a%2fx/../x", "assembly-sequences/a.json.gz#fragment", "assembly-sequences/a.json.gz?query=1", "assembly-motion/scenes/a.json.gz", "../datasets/assemblies-public-10/originals/x.obj", "../datasets/assembly-sequences/a/../../../.git/config", "assembly-sequences/a%", "assembly-sequences/a:port/x"]) assert.equal(api.localURL(value, base), null, value);
  assert.equal(api.localURL("assembly-sequences/a.obj", base, ".json.gz"), null);
  assert.equal(api.sourceURL("https://user:password@example.com/private"), null);
});

test("scene identity, source order, poses and quaternion certification are bound", () => {
  const changes = [scene => { scene.id = "another"; }, scene => { scene.source_id = "another-source"; }, scene => { scene.unit = "mm"; }, scene => { scene.order.reverse(); }, scene => { scene.parts[1].id = "0"; }, scene => { scene.parts[1].label = "wrong"; }, scene => { scene.local_physics_verified = true; }, scene => { scene.parts[0].poses = []; }, scene => { scene.parts[0].poses[0][0] = Infinity; }, scene => { scene.parts[0].poses[0] = [0, 0, 0, 0, 0, 0, 0]; }, scene => { scene.parts[0].poses[0] = [0, 0, 0, 2, 0, 0, 0]; }, scene => { scene.assembly_bounds.max[0] = 100; }, scene => { scene.bounds.min[0] = 20; }];
  for (const change of changes) { const value = fixture(); change(value.scene); assert.throws(() => api.validateScene(value.scene, value.row)); }
  assert.equal(api.validatePose([0, 0, 0, 1.0000001, 0, 0, 0]).length, 7);
});

test("mesh decoder retains complete little-endian vertices and bounds-checks every triangle", () => {
  const decoded = api.decodeMesh(mesh()); assert.deepEqual(Array.from(decoded.vertices), [-.5, -.5, 0, .5, -.5, 0, 0, .5, 0]); assert.deepEqual(Array.from(decoded.triangles), [0, 1, 2]);
  const invalidIndex = mesh(); invalidIndex.triangles = encoded([0, 1, 3], "uint32"); assert.throws(() => api.decodeMesh(invalidIndex));
  const nan = mesh(); nan.vertices = encoded([NaN, -.5, 0, .5, -.5, 0, 0, .5, 0], "float32"); assert.throws(() => api.decodeMesh(nan));
  const short = mesh(); short.vertices = short.vertices.slice(0, -4); assert.throws(() => api.decodeMesh(short));
  const falsePrecision = mesh(); falsePrecision.vertex_dtype = "float64"; assert.throws(() => api.decodeMesh(falsePrecision));
});

test("source frame interpolation uses linear position and shortest-arc quaternion slerp", () => {
  const {scene} = fixture(), poses = scene.parts[1].poses;
  assert.deepEqual(api.poseAt(poses, 0), poses[0]); assert.deepEqual(api.poseAt(poses, 1), poses[2]);
  const middle = api.poseAt(poses, .25); assert.equal(middle[0], 3); assert.ok(Math.abs(middle[3] - Math.cos(Math.PI / 8)) < 1e-12); assert.ok(Math.abs(middle[6] - Math.sin(Math.PI / 8)) < 1e-12);
  const antipodal = api.slerp([1, 0, 0, 0], [-1, 0, 0, 0], .5); assert.deepEqual(antipodal, [1, 0, 0, 0]);
  const matrix = api.rotation([0, 0, 0, Math.SQRT1_2, 0, 0, Math.SQRT1_2]); assert.ok(Math.abs(matrix[0]) < 1e-6); assert.ok(Math.abs(matrix[1] - 1) < 1e-6);
  assert.throws(() => api.poseAt(poses, NaN));
});

test("timeline hides unstarted parts and ends at each exact source final pose", () => {
  const {scene} = fixture(); assert.equal(api.duration(scene), 4);
  const start = api.timeline(scene, 0); assert.deepEqual([...start.keys()], ["0"]); assert.deepEqual(start.get("0"), scene.parts[0].poses[0]);
  const second = api.timeline(scene, 2); assert.deepEqual([...second.keys()], ["0", "1"]); assert.deepEqual(second.get("0"), scene.parts[0].poses.at(-1)); assert.deepEqual(second.get("1"), scene.parts[1].poses[0]);
  const final = api.timeline(scene, 4); for (const part of scene.parts) assert.deepEqual(final.get(part.id), part.poses.at(-1));
  assert.equal(api.activeStep(scene, 0), 0); assert.equal(api.activeStep(scene, 2), 1); assert.equal(api.activeStep(scene, 4), -1);
  assert.equal(api.nextStep(scene, .1), 2); assert.equal(api.nextStep(scene, 2), 4); assert.equal(api.nextStep(scene, 4), 4); assert.equal(api.previousStep(scene, 4), 2); assert.equal(api.previousStep(scene, 1), 0);
  const fixed = structuredClone(scene); fixed.parts[0].poses = [fixed.parts[0].poses.at(-1)]; assert.deepEqual(api.timeline(fixed, 0).get("0"), fixed.parts[0].poses[0]);
});

test("500 assemblies paginate in 24-item pages without inflating counts or duplicate results", () => {
  const rows = Array.from({length: 500}, (_, number) => fixture("a" + number, number % 2 ? "Source B" : "Source A").row);
  assert.equal(api.paginate(rows, 0).rows.length, 24); assert.equal(api.paginate(rows, 0).pages, 21); assert.equal(api.paginate(rows, 20).rows.length, 20); assert.equal(api.paginate(rows, 999).page, 20);
  assert.equal(api.filterCases(rows, "", "Source A", "2-5").length, 250); assert.equal(api.filterCases(rows, "Cover", "", "").length, 500); assert.equal(api.filterCases(rows, "source-a499", "", "")[0].id, "a499"); assert.equal(api.filterCases(rows, "", "", "6-10").length, 0);
  assert.equal(api.paginate([], 3).page, 0);
});

test("scene loading verifies compressed and decompressed hashes before accepting source data", async () => {
  const value = fixture(); let calls = 0;
  const scene = await api.loadScene(value.row, new AbortController().signal, {base, crypto: webcrypto, fetch: async (url, options) => { calls++; assert.equal(url, api.localURL(value.row.scene_url, base)); assert.equal(options.redirect, "error"); assert.ok(options.signal); return response(value.packed); }});
  assert.equal(calls, 1); assert.equal(scene.id, value.row.id);
  const wrongHash = structuredClone(value.row); wrongHash.scene_sha256 = "0".repeat(64); await assert.rejects(api.loadScene(wrongHash, undefined, {base, crypto: webcrypto, fetch: async () => response(value.packed)}), /SHA-256/);
  const wrongContent = structuredClone(value.row); wrongContent.scene_content_sha256 = "0".repeat(64); await assert.rejects(api.loadScene(wrongContent, undefined, {base, crypto: webcrypto, fetch: async () => response(value.packed)}), /SHA-256/);
  await assert.rejects(api.loadScene(value.row, undefined, {base, crypto: webcrypto, fetch: async () => response(value.packed, value.packed.length + 1)}), /HTTP/);
});

test("bounded streaming rejects oversized and short bodies and cancels an in-flight read", async () => {
  await assert.rejects(api.boundedBytes(stream([1, 2, 3]), 2), /预算/); await assert.rejects(api.boundedBytes(stream([1]), 2), /长度/);
  let cancelled = false; const controller = new AbortController(), pending = new ReadableStream({cancel() { cancelled = true; }}), result = api.boundedBytes(pending, 2, controller.signal); controller.abort(); await assert.rejects(result, error => error.name === "AbortError"); assert.equal(cancelled, true);
  const aborted = new AbortController(); aborted.abort(); let fetched = false; await assert.rejects(api.loadScene(fixture().row, aborted.signal, {base, crypto: webcrypto, fetch: async () => { fetched = true; }}), error => error.name === "AbortError"); assert.equal(fetched, false);
});

test("new selections abort old loads and stale successful responses cannot create or commit GPU state", async () => {
  const gate = api.selectionGate(), pending = []; let creates = 0; const accepted = [];
  const loader = (row, signal) => new Promise(resolve => pending.push({id: row.id, signal, resolve}));
  const create = () => { creates++; return {dispose() {}}; };
  const first = api.acquireCurrent(gate, fixture("a").row, loader, create, scene => accepted.push(scene.id));
  const second = api.acquireCurrent(gate, fixture("b").row, loader, create, scene => accepted.push(scene.id)); assert.equal(pending[0].signal.aborted, true);
  pending[1].resolve(fixture("b").scene); assert.equal(await second, true); pending[0].resolve(fixture("a").scene); assert.equal(await first, false); assert.equal(creates, 1); assert.deepEqual(accepted, ["b"]);
  const stale = api.acquireCurrent(gate, fixture("c").row, loader, create, scene => accepted.push(scene.id)); gate.dispose(); pending[2].resolve(fixture("c").scene); assert.equal(await stale, false); assert.equal(creates, 1);
});

test("renderer created during a stale selection is disposed without a commit", async () => {
  const gate = api.selectionGate(); let disposed = 0, accepted = false;
  assert.equal(await api.acquireCurrent(gate, fixture().row, async () => fixture().scene, () => { gate.begin(); return {dispose() { disposed++; }}; }, () => { accepted = true; }), false);
  assert.equal(disposed, 1); assert.equal(accepted, false); gate.dispose();
});

function fakeGL(failure = {}) {
  const kinds = ["shader", "program", "buffer"], live = Object.fromEntries(kinds.map(kind => [kind, new Set()])), created = Object.fromEntries(kinds.map(kind => [kind, []])), deleted = Object.fromEntries(kinds.map(kind => [kind, []]));
  const counts = new Map(), drawCalls = [], uniformValues = [], uploads = []; let currentProgram = null;
  const fails = stage => { const count = (counts.get(stage) || 0) + 1; counts.set(stage, count); return failure.stage === stage && count === (failure.at || 1); };
  const throwAt = stage => { if (fails(stage)) throw new Error("fakeGL " + stage); };
  const allocate = (kind, attributes = {}) => { const item = {kind, id: created[kind].length, ...attributes}; created[kind].push(item); live[kind].add(item); return item; };
  const release = (kind, item) => { assert.ok(live[kind].delete(item), "Release an owned " + kind); deleted[kind].push(item); };
  const shaderStage = item => item.type === gl.VERTEX_SHADER ? "vertex" : "fragment";
  const gl = {VERTEX_SHADER: 0x8b31, FRAGMENT_SHADER: 0x8b30, COMPILE_STATUS: 0x8b81, LINK_STATUS: 0x8b82, ARRAY_BUFFER: 0x8892, STATIC_DRAW: 0x88e4, FLOAT: 0x1406, NO_ERROR: 0, COLOR_BUFFER_BIT: 0x4000, DEPTH_BUFFER_BIT: 0x0100, DEPTH_TEST: 0x0b71, LEQUAL: 0x0203, CULL_FACE: 0x0b44, TRIANGLES: 4,
    createShader(type) { const name = type === gl.VERTEX_SHADER ? "vertex" : "fragment"; return fails(name + "-create") ? null : allocate("shader", {type}); },
    shaderSource(item) { throwAt(shaderStage(item) + "-source"); }, compileShader(item) { throwAt(shaderStage(item) + "-compile-throw"); }, getShaderParameter(item) { return !fails(shaderStage(item) + "-compile"); }, deleteShader(item) { release("shader", item); },
    createProgram() { return fails("program-create") ? null : allocate("program"); }, attachShader() { throwAt("program-attach"); }, linkProgram() { throwAt("program-link-throw"); }, getProgramParameter() { return !fails("program-link"); }, deleteProgram(item) { assert.notEqual(currentProgram, item); release("program", item); },
    getUniformLocation(item, name) { throwAt("uniform"); return fails("uniform-null") ? null : {name}; }, getAttribLocation(item, name) { throwAt("attribute"); return fails("attribute-invalid") ? -1 : {pos: 0, normal: 1}[name]; },
    createBuffer() { return fails("buffer-create") ? null : allocate("buffer"); }, bindBuffer(target, item) { throwAt("buffer-bind"); assert.ok(live.buffer.has(item)); }, bufferData(target, values) { throwAt("buffer-upload"); uploads.push(values); }, deleteBuffer(item) { release("buffer", item); }, getError() { return fails("gpu-error") ? 0x0505 : 0; },
    isContextLost() { return failure.stage === "context-lost"; }, useProgram(item) { if (item) assert.ok(live.program.has(item)); currentProgram = item; },
    uniform3fv(location, values) { assert.ok(Array.from(values).every(Number.isFinite)); uniformValues.push({name: location.name, values: Array.from(values)}); }, uniform2f(location, ...values) { assert.ok(values.every(Number.isFinite)); uniformValues.push({name: location.name, values}); }, uniform1f(location, value) { assert.ok(Number.isFinite(value)); }, uniformMatrix3fv(location, transpose, values) { assert.equal(transpose, false); assert.ok(Array.from(values).every(Number.isFinite)); uniformValues.push({name: location.name, values: Array.from(values)}); },
    drawArrays(mode, offset, count) { throwAt("draw"); drawCalls.push({mode, offset, count}); }
  };
  for (const method of ["viewport", "clearColor", "clear", "enable", "depthFunc", "disable", "enableVertexAttribArray", "vertexAttribPointer"]) gl[method] = () => {};
  return {gl, live, created, deleted, drawCalls, uniformValues, uploads, get currentProgram() { return currentProgram; }};
}
function canvas(gpu) { return {clientWidth: 800, clientHeight: 500, getContext: kind => kind === "webgl" ? gpu.gl : null}; }
function released(gpu) { for (const kind of ["shader", "program", "buffer"]) { assert.equal(gpu.live[kind].size, 0, "No live " + kind); assert.equal(gpu.deleted[kind].length, gpu.created[kind].length, "Release every " + kind); } assert.equal(gpu.currentProgram, null); }

test("GPU renderer draws all final parts with exact source translations and fixed all-path framing", () => {
  const gpu = fakeGL(), {scene} = fixture(), renderer = api.makeRenderer(canvas(gpu), scene), camera = {azimuth: -.9, elevation: .58, zoom: 1};
  renderer.draw(0, "", camera); const firstCenter = gpu.uniformValues.filter(value => value.name === "center").at(-1).values, firstScale = gpu.uniformValues.filter(value => value.name === "scale").at(-1).values; assert.equal(gpu.drawCalls.length, 1);
  renderer.draw(4, "", camera); assert.equal(gpu.drawCalls.length, 3); assert.deepEqual(gpu.uniformValues.filter(value => value.name === "center").at(-1).values, firstCenter); assert.deepEqual(gpu.uniformValues.filter(value => value.name === "scale").at(-1).values, firstScale); assert.deepEqual(gpu.uniformValues.filter(value => value.name === "translation").slice(-2).map(value => value.values), [[0, 0, 0], [1, 0, 0]]);
  renderer.draw(0, "1", camera); assert.deepEqual(gpu.uniformValues.filter(value => value.name === "translation").at(-1).values, [0, 0, 0]); assert.deepEqual(gpu.uniformValues.filter(value => value.name === "rotation").at(-1).values, [1, 0, 0, 0, 1, 0, 0, 0, 1]);
  renderer.dispose(); renderer.dispose(); released(gpu); assert.throws(() => renderer.draw(4, "", camera));
});

const gpuFailures = ["vertex-create", "vertex-source", "vertex-compile-throw", "vertex-compile", "fragment-create", "fragment-source", "fragment-compile-throw", "fragment-compile", "program-create", "program-attach", "program-link-throw", "program-link", "uniform", "uniform-null", "attribute", "attribute-invalid", "buffer-create", "buffer-bind", "buffer-upload", "gpu-error"];
for (const stage of gpuFailures) test("GPU initialization releases every owned resource after " + stage, () => { const gpu = fakeGL({stage}); assert.throws(() => api.makeRenderer(canvas(gpu), fixture().scene)); released(gpu); });
for (const stage of ["buffer-create", "buffer-bind", "buffer-upload", "gpu-error"]) test("later-part GPU failure releases earlier uploads after " + stage, () => { const gpu = fakeGL({stage, at: 2}); assert.throws(() => api.makeRenderer(canvas(gpu), fixture().scene)); released(gpu); });

test("runtime GPU failures remain disposable and never replace source geometry", () => {
  const gpu = fakeGL({stage: "draw"}), renderer = api.makeRenderer(canvas(gpu), fixture().scene); assert.throws(() => renderer.draw(4, "", {azimuth: -.9, elevation: .58, zoom: 1}), /fakeGL/); renderer.dispose(); released(gpu);
  assert.throws(() => api.makeRenderer({getContext: () => null}, fixture().scene), /WebGL/);
});

class Element {
  constructor(tagName = "") { this.tagName = tagName; this.children = []; this.textContent = ""; this.hidden = false; this.disabled = false; this.value = ""; this.attributes = new Map(); this.events = new Map(); this.classes = new Set(); this.classList = {add: name => this.classes.add(name), remove: name => this.classes.delete(name), toggle: (name, enabled) => { if (enabled) this.classes.add(name); else this.classes.delete(name); }}; }
  append(...items) { for (const item of items) { if (item.tagName === "fragment") this.children.push(...item.children); else this.children.push(item); } }
  replaceChildren(...items) { this.children = []; this.append(...items); }
  setAttribute(name, value) { this.attributes.set(name, value); }
  removeAttribute(name) { this.attributes.delete(name); }
  addEventListener(name, listener) { if (!this.events.has(name)) this.events.set(name, []); this.events.get(name).push(listener); }
  dispatch(name, additions = {}) { const event = {target: this, preventDefault() {}, ...additions}; for (const listener of this.events.get(name) || []) listener(event); }
  querySelectorAll(tagName) { const found = []; for (const child of this.children) { if (child.tagName === tagName) found.push(child); found.push(...child.querySelectorAll(tagName)); } return found; }
  scrollIntoView() { this.scrolled = true; }
  setPointerCapture() {}
}
function uiHarness({fixtures = [fixture("a"), fixture("b")], defer = false, failure, catalog} = {}) {
  const htmlIds = Array.from(template.matchAll(/\bid="([^"]+)"/g), match => match[1]), elements = new Map(htmlIds.map(id => [id, new Element()])), gpu = fakeGL(failure), frames = new Map(), fetches = [], waiting = [];
  const canvasElement = elements.get("seq-canvas"); canvasElement.clientWidth = 800; canvasElement.clientHeight = 500; canvasElement.getContext = kind => kind === "webgl" ? gpu.gl : null;
  elements.get("sequence-index").textContent = JSON.stringify(catalog || index(fixtures.map(value => value.row))); elements.get("seq-speed").value = "1";
  const context = {document: {getElementById: id => elements.get(id), createElement: tagName => new Element(tagName), createDocumentFragment: () => new Element("fragment")}, window: new Element("window"), location: new URL(base), URL, Blob, TextDecoder, DecompressionStream, AbortController, DOMException, atob, Uint8Array, Float32Array, Uint32Array, DataView, crypto: webcrypto, requestAnimationFrame: callback => { const id = frames.size ? Math.max(...frames.keys()) + 1 : 1; frames.set(id, callback); return id; }, cancelAnimationFrame: id => frames.delete(id), fetch: (url, options) => { const value = fixtures.find(item => api.localURL(item.row.scene_url, base) === url); assert.ok(value, "Fetch only an indexed local scene"); fetches.push({url, options}); if (defer) return new Promise(resolve => waiting.push({value, resolve})); return Promise.resolve(response(value.packed)); }};
  const anchor = "  try {\n    state.data = validateIndex"; assert.equal(source.split(anchor).length - 1, 1);
  vm.runInNewContext(source.replace(anchor, "  globalThis.sequenceUI = {state, selectCase, renderCatalog};\n" + anchor), context, {timeout: 3000});
  return {elements, gpu, frames, fetches, waiting, context, ui: context.sequenceUI, tick(now) { const entry = [...frames.entries()][0]; assert.ok(entry); frames.delete(entry[0]); entry[1](now); }};
}
async function settled(predicate) { for (let index = 0; index < 100 && !predicate(); index++) await new Promise(resolve => setImmediate(resolve)); assert.ok(predicate(), "Async UI condition became ready"); }

test("browser startup loads one current scene, paginates cards, and filtering never prefetches more scenes", async () => {
  const values = Array.from({length: 50}, (_, number) => fixture("a" + number, number % 2 ? "Source B" : "Source A")), ui = uiHarness({fixtures: values}); await settled(() => Boolean(ui.ui.state.renderer));
  assert.equal(ui.fetches.length, 1); assert.equal(ui.elements.get("seq-case-grid").children.length, 24); assert.equal(ui.elements.get("seq-assembly-count").textContent, "50"); assert.equal(ui.elements.get("seq-manual-count").textContent, "0"); assert.equal(ui.elements.get("seq-verified-count").textContent, "0");
  ui.elements.get("seq-source-filter").value = "Source B"; ui.elements.get("seq-source-filter").dispatch("change"); assert.equal(ui.elements.get("seq-case-grid").children.length, 24); ui.elements.get("seq-page-next").dispatch("click"); assert.equal(ui.elements.get("seq-case-grid").children.length, 1); assert.equal(ui.fetches.length, 1);
  ui.elements.get("seq-search").value = "source-a49"; ui.elements.get("seq-search").dispatch("input"); assert.equal(ui.elements.get("seq-case-grid").children.length, 1); assert.equal(ui.fetches.length, 1); ui.context.window.dispatch("pagehide"); released(ui.gpu);
});

test("browser transport controls, source steps and independent-part selector preserve source endpoint poses", async () => {
  const ui = uiHarness(); await settled(() => Boolean(ui.ui.state.renderer)); assert.equal(ui.ui.state.time, 4); assert.equal(ui.elements.get("seq-canvas").hidden, false);
  ui.elements.get("seq-play").dispatch("click"); assert.equal(ui.ui.state.time, 0); assert.equal(ui.ui.state.playing, true); ui.tick(100); ui.tick(1100); assert.equal(ui.ui.state.time, 1); assert.equal(ui.elements.get("seq-instruction-panel").hidden, false); assert.match(ui.elements.get("seq-instruction-text").textContent, /<script>untrusted source text<\/script>/);
  ui.elements.get("seq-time").value = "3"; ui.elements.get("seq-time").dispatch("input"); assert.equal(ui.ui.state.playing, false); assert.equal(ui.ui.state.time, 3); assert.equal(ui.frames.size, 0);
  ui.elements.get("seq-part-select").value = "1"; ui.elements.get("seq-part-select").dispatch("change"); assert.equal(ui.ui.state.selectedPart, "1"); assert.equal(ui.elements.get("seq-play").disabled, true); assert.equal(ui.elements.get("seq-part-download").hidden, false); assert.match(ui.elements.get("seq-current-step").textContent, /独立零件/); assert.match(ui.elements.get("seq-instruction-text").textContent, /cover annotation/);
  ui.elements.get("seq-final").dispatch("click"); assert.equal(ui.ui.state.selectedPart, ""); assert.equal(ui.ui.state.time, 4); assert.equal(ui.elements.get("seq-part-download").hidden, true); assert.equal(ui.elements.get("seq-instruction-panel").hidden, true); assert.deepEqual(ui.gpu.uniformValues.filter(value => value.name === "translation").slice(-2).map(value => value.values), [[0, 0, 0], [1, 0, 0]]);
  ui.elements.get("seq-start").dispatch("click"); ui.elements.get("seq-next").dispatch("click"); assert.equal(ui.ui.state.time, 2); ui.elements.get("seq-next").dispatch("click"); assert.equal(ui.ui.state.time, 4); ui.elements.get("seq-previous").dispatch("click"); assert.equal(ui.ui.state.time, 2);
  const step = ui.elements.get("seq-step-list").querySelectorAll("button")[0]; step.dispatch("click"); assert.equal(ui.ui.state.time, 0); ui.context.window.dispatch("pagehide"); released(ui.gpu);
});

test("browser scene switches abort pending requests and stale response completion cannot overwrite the selected case", async () => {
  const ui = uiHarness({defer: true}); assert.equal(ui.waiting.length, 1); const second = ui.ui.selectCase("b"); assert.equal(ui.waiting.length, 2); assert.equal(ui.fetches[0].options.signal.aborted, true);
  ui.waiting[1].resolve(response(ui.waiting[1].value.packed)); await second; assert.equal(ui.ui.state.row.id, "b"); assert.equal(ui.ui.state.scene.id, "b");
  ui.waiting[0].resolve(response(ui.waiting[0].value.packed)); await settled(() => ui.fetches.length === 2); await new Promise(resolve => setImmediate(resolve)); assert.equal(ui.ui.state.scene.id, "b"); assert.equal(ui.elements.get("seq-case-title").textContent, "AssemblyBench / source-b"); ui.context.window.dispatch("pagehide"); released(ui.gpu);
});

test("browser GPU failure disables transport and keeps only a clearly labelled real final reference", async () => {
  const ui = uiHarness({failure: {stage: "draw"}}); await settled(() => Boolean(ui.ui.state.scene)); assert.equal(ui.ui.state.renderer, null); assert.equal(ui.elements.get("seq-canvas").hidden, true); assert.equal(ui.elements.get("seq-stage-poster").hidden, false); assert.equal(ui.elements.get("seq-play").disabled, true); assert.equal(ui.elements.get("seq-motions-download").hidden, false); assert.match(ui.elements.get("seq-study-status").textContent, /fakeGL/); released(ui.gpu);
});

test("browser refuses an inflated evidence summary without fetching or activating controls", () => {
  const catalog = index([fixture("a").row]); catalog.summary.author_manual_count = 1; const ui = uiHarness({fixtures: [fixture("a")], catalog}); assert.equal(ui.fetches.length, 0); assert.equal(ui.elements.get("seq-catalog-status").hidden, false); assert.equal(ui.elements.get("seq-play").disabled, true); ui.elements.get("seq-search").dispatch("input"); assert.equal(ui.fetches.length, 0);
});
