"use strict";

const {test} = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const {createHash} = require("node:crypto");
const {gzipSync} = require("node:zlib");
const {spawnSync} = require("node:child_process");
const auditor = require("../tools/audit_sequence_viewer.cjs");

const ROOT = path.resolve(__dirname, ".."), COLLECTION = "datasets/assembly-sequences";
const hash = raw => createHash("sha256").update(raw).digest("hex");
const bytes = value => Buffer.from(JSON.stringify(value));
const OBJ = Buffer.from("o board\nv 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n");
function encoded(values, kind) {
  const result = Buffer.alloc(values.length * 4);
  values.forEach((value, index) => result[kind === "float32" ? "writeFloatLE" : "writeUInt32LE"](value, index * 4));
  return result.toString("base64");
}
function mesh() {
  return {encoding: "base64-le", vertex_dtype: "float32", vertex_count: 3, triangle_count: 1,
    vertices: encoded([0, 0, 0, 1, 0, 0, 0, 1, 0], "float32"), triangles: encoded([0, 1, 2], "uint32")};
}
function write(root, relative, raw) {
  const target = path.join(root, relative);
  fs.mkdirSync(path.dirname(target), {recursive: true}); fs.writeFileSync(target, raw);
}
function record(relative, raw) { return {path: relative, bytes: raw.length, sha256: hash(raw)}; }
function snapshot(root) {
  const records = {};
  function visit(relative = "") {
    for (const name of fs.readdirSync(path.join(root, relative))) {
      const next = relative ? relative + "/" + name : name, target = path.join(root, next), info = fs.lstatSync(target);
      if (info.isSymbolicLink()) records[next] = {link: fs.readlinkSync(target)};
      else if (info.isDirectory()) { records[next] = {directory: true}; visit(next); }
      else records[next] = {bytes: info.size, sha256: hash(fs.readFileSync(target))};
    }
  }
  visit(); return records;
}
function fixture(t, options = {}) {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "cadlearn-sequence-audit-"));
  t.after(() => fs.rmSync(root, {recursive: true, force: true}));
  const prefix = "originals/ab-1", order = ["0", "1"], sourceId = "1";
  const poses = {
    "0": [[0, 0, 0, 1, 0, 0, 0]],
    "1": [[-2, 0, 0, 1, 0, 0, 0], [1, 0, 0, Math.SQRT1_2, 0, 0, Math.SQRT1_2]],
  };
  if (options.tooManyFrames) poses["1"] = Array.from({length: 1001}, () => poses["1"].at(-1).slice());
  const cumulative = {"0": {"0": {"0": poses["0"].at(-1).slice()}, "1": {"0": poses["0"].at(-1).slice(), "1": poses["1"].at(-1).slice()}}};
  if (options.cumulativeMismatch) cumulative["0"]["0"]["0"][0] = .1;
  if (options.antipodal) cumulative["0"]["1"]["1"] = cumulative["0"]["1"]["1"].slice(0, 3).concat(cumulative["0"]["1"]["1"].slice(3).map(value => -value));
  const manual = order.map((partId, index) => ({step_idx: index, part_id: partId, shape_id: sourceId, text: "Source-generated fixture step " + index}));
  const documents = {
    order, motions: poses, poses: cumulative, manual, part_names: {"0": "Base", "1": "Cover"},
    meta: {"0": {similar_parts: ["0"]}, "1": {similar_parts: ["1"]}},
  };
  const files = [], parts = [];
  for (const [role, value] of Object.entries(documents)) {
    const relative = prefix + "/" + role + ".json", raw = bytes(value); write(root, COLLECTION + "/" + relative, raw);
    files.push({...record(relative, raw), role, archive_member: "data/AssemblyBench/merge/synthetic-stepwise/data/1/" + role + ".json"});
  }
  for (const partId of order) {
    const relative = prefix + "/objs_normalized/" + partId + ".obj"; write(root, COLLECTION + "/" + relative, OBJ);
    const item = {...record(relative, OBJ), role: "part", archive_member: "data/AssemblyBench/merge/synthetic-stepwise/data/1/objs_normalized/" + partId + ".obj"};
    files.push(item); parts.push({id: partId, local_path: relative, bytes: item.bytes, sha256: item.sha256, archive_member: item.archive_member});
  }
  const orderedRecords = files.map(item => ({bytes: item.bytes, path: item.path, sha256: item.sha256})).sort((a, b) => a.path < b.path ? -1 : a.path > b.path ? 1 : 0);
  const bundle = hash(Buffer.from(JSON.stringify(orderedRecords) + "\n")), fingerprint = "a".repeat(64);
  const acquired = {id: "ab-1", source_id: sourceId, part_instance_count: 2, parts, files};
  const receipt = {schema_version: 1, source: {...auditor.SOURCE}, cases: [acquired]}, receiptRaw = bytes(receipt);
  write(root, COLLECTION + "/collection.json", receiptRaw);
  const scene = {schema_version: 1, id: "ab-1", source_id: sourceId, source_bundle_sha256: bundle,
    sequence_kind: "research_generated_trajectory", unit: "source_normalized", local_physics_verified: false, order,
    bounds: {min: [-5, -5, -5], max: [5, 5, 5]}, assembly_bounds: {min: [-2, -2, -2], max: [2, 2, 2]},
    parts: order.map(partId => ({id: partId, label: documents.part_names[partId], poses: poses[partId],
      source_sha256: parts.find(part => part.id === partId).sha256, mesh: mesh()}))};
  const review = {schema_version: 1, id: "ab-1", source_id: sourceId, source_dataset: "AssemblyBench v1",
    source_url: auditor.SOURCE.record_url, source_bundle_sha256: bundle, geometry_fingerprint: fingerprint,
    part_instance_count: 2, independent_part_file_count: 2, distinct_part_definition_count: null,
    local_physics_verified: false, native_assembly_step_available: false, sequence_kind: scene.sequence_kind,
    source_order: order, files: orderedRecords, display_triangle_count: 2, display_removed_degenerate_triangles: 0,
    trajectory_frame_count: poses["0"].length + poses["1"].length};
  const reviewRaw = bytes(review), reviewRelative = COLLECTION + "/reviews/ab-1-" + hash(reviewRaw).slice(0, 16) + ".json";
  write(root, reviewRelative, reviewRaw);
  const thumbnail = Buffer.from('<svg xmlns="http://www.w3.org/2000/svg"></svg>\n'), thumbnailRelative = "reports/assembly-sequences/thumbnails/ab-1-" + hash(thumbnail).slice(0, 16) + ".svg";
  write(root, thumbnailRelative, thumbnail);
  const prefixURL = "../" + COLLECTION + "/" + prefix + "/";
  const row = {id: "ab-1", source_id: sourceId, title: "Fixture only", source_dataset: "AssemblyBench v1",
    source_url: auditor.SOURCE.record_url, source_bundle_sha256: bundle, geometry_fingerprint: fingerprint,
    format: "OBJ", part_instance_count: 2, distinct_part_definition_count: null, independent_part_file_count: 2,
    order, sequence_kind: scene.sequence_kind, local_physics_verified: false, parts: order.map(partId => ({
      id: partId, label: documents.part_names[partId], url: prefixURL + "objs_normalized/" + partId + ".obj",
    })), order_url: prefixURL + "order.json", motions_url: prefixURL + "motions.json", manual_url: prefixURL + "manual.json",
    manifest_url: "../" + reviewRelative, thumbnail_url: thumbnailRelative.slice("reports/".length),
    step_instructions: manual.map(step => ({part_id: step.part_id, text: step.text})), license_summary: "Fixture local study terms"};
  const summary = {assembly_count: 1, part_instance_count: 2, source_count: 1, source_generated_trajectory_count: 1,
    author_manual_count: 0, local_physics_verified_count: 0};
  const index = {schema_version: 1, summary, source_receipt_sha256: hash(receiptRaw), minimum_target: 1, cases: [row]};
  const auditRow = {id: row.id, geometry_fingerprint: fingerprint, part_instance_count: 2, review: record(reviewRelative, reviewRaw), thumbnail: record(thumbnailRelative, thumbnail)};
  const audit = {schema_version: 1, summary, source_receipt_sha256: hash(receiptRaw), accepted_assembly_count: 1, acquired_assembly_count: 1, excluded_invalid: [], excluded_duplicates: [], cases: [auditRow]};
  for (const relative of ["src/cadlearn/assembly_sequences.py", "web/assembly-sequences.js"]) write(root, relative, fs.readFileSync(path.join(ROOT, relative)));
  function publishScene() {
    const raw = bytes(scene), packed = gzipSync(raw), relative = "reports/assembly-sequences/scenes/ab-1-" + hash(packed).slice(0, 16) + ".json.gz";
    write(root, relative, packed);
    Object.assign(row, {scene_url: relative.slice("reports/".length), scene_bytes: packed.length,
      scene_uncompressed_bytes: raw.length, scene_sha256: hash(packed), scene_content_sha256: hash(raw)});
    auditRow.scene = record(relative, packed); write(root, "reports/assembly-sequences/index.json", bytes(index)); write(root, COLLECTION + "/audit.json", bytes(audit));
  }
  function publishMetadata() {
    const raw = bytes(receipt); write(root, COLLECTION + "/collection.json", raw); index.source_receipt_sha256 = hash(raw); audit.source_receipt_sha256 = hash(raw);
    write(root, "reports/assembly-sequences/index.json", bytes(index)); write(root, COLLECTION + "/audit.json", bytes(audit));
  }
  publishScene(); return {root, row, scene, receipt, index, audit, publishScene, publishMetadata};
}
async function readonlyAudit(value) {
  const before = snapshot(value.root), previousFetch = globalThis.fetch;
  globalThis.fetch = () => { throw new Error("Network forbidden"); };
  let result;
  try { result = await auditor.auditCollection(value.root, 1); }
  finally { globalThis.fetch = previousFetch; }
  assert.deepEqual(snapshot(value.root), before, "Successful or failed audit must not modify inputs");
  for (const key of ["network_downloads", "source_scripts_executed", "source_files_modified", "local_physics_verified"]) assert.equal(result[key], false);
  assert.equal(result.author_manual_count, 0); return result;
}
function failed(result, pattern) {
  assert.equal(result.passed, false); assert.ok(result.errors.length > 0); assert.match(result.errors.map(item => item.error).join("\n"), pattern);
}

test("real viewer loader and full mesh decoder verify a read-only bounded source fixture", async t => {
  const value = fixture(t), result = await readonlyAudit(value);
  assert.equal(result.passed, true, JSON.stringify(result.errors)); assert.equal(result.assembly_count, 1);
  assert.equal(result.part_instance_count, 2); assert.equal(result.assemblies_verified, 1); assert.equal(result.cases[0].source_id, "1");
  assert.equal(result.totals.source_files_verified, 8); assert.equal(result.totals.vertices, 6); assert.equal(result.totals.triangles, 2);
  assert.equal(result.totals.decoded_mesh_bytes, 96); assert.equal(result.totals.trajectory_frames, 3);
  assert.equal(result.totals.cumulative_pose_checks, 3); assert.equal(result.totals.interpolated_midpoints_checked, 1);
  assert.equal(result.cases[0].maximum_cumulative_position_error, 0); assert.equal(result.cases[0].maximum_cumulative_orientation_error, 0);
  assert.equal(result.totals.compressed_scene_bytes, value.row.scene_bytes);
  assert.equal(result.totals.uncompressed_scene_bytes, value.row.scene_uncompressed_bytes);
});

test("antipodal source quaternions have the same physical terminal orientation", async t => {
  const result = await readonlyAudit(fixture(t, {antipodal: true})); assert.equal(result.passed, true, JSON.stringify(result.errors));
});

test("source cumulative and animation terminal pose mismatch is rejected without repair", async t => {
  failed(await readonlyAudit(fixture(t, {cumulativeMismatch: true})), /cumulative\/terminal pose mismatch/);
});

test("all source OBJ hashes are checked and changed originals are never overwritten", async t => {
  const value = fixture(t), target = path.join(value.root, COLLECTION, value.receipt.cases[0].parts[0].local_path);
  fs.writeFileSync(target, Buffer.concat([OBJ, Buffer.from("# changed\n")])); failed(await readonlyAudit(value), /Source byte\/hash mismatch/);
});

test("source leaf symlinks and unsafe source file paths are refused", async t => {
  const value = fixture(t), target = path.join(value.root, COLLECTION, value.receipt.cases[0].parts[0].local_path), outside = path.join(value.root, "external.obj");
  fs.writeFileSync(outside, OBJ); fs.unlinkSync(target); fs.symlinkSync(outside, target);
  failed(await readonlyAudit(value), /symlink/);
  const other = fixture(t); other.receipt.cases[0].files[0].path = "originals/ab-1/../other/order.json"; other.publishMetadata();
  failed(await readonlyAudit(other), /ZIP member belongs to another|role\/path differs/);
  for (const relative of ["../outside.obj", "/absolute.obj", "double//slash.obj", "bad\\slash.obj", "bad:drive.obj"]) assert.throws(() => auditor.safeRead(other.root, relative));
});

test("index source pins and acquisition digest cannot be reassigned", async t => {
  const value = fixture(t); value.receipt.source.record_url = "https://example.com/other"; value.publishMetadata();
  failed(await readonlyAudit(value), /Source pin differs/);
  const other = fixture(t); other.index.source_receipt_sha256 = "0".repeat(64); write(other.root, "reports/assembly-sequences/index.json", bytes(other.index));
  failed(await readonlyAudit(other), /not bound to the current acquisition/);
});

test("compressed and uncompressed scene length/hash bindings are enforced", async t => {
  const value = fixture(t), target = path.join(value.root, "reports", value.row.scene_url), raw = fs.readFileSync(target);
  raw[raw.length - 1] ^= 1; fs.writeFileSync(target, raw); failed(await readonlyAudit(value), /Compressed scene byte\/hash/);
  const other = fixture(t); other.row.scene_uncompressed_bytes--; write(other.root, "reports/assembly-sequences/index.json", bytes(other.index));
  failed(await readonlyAudit(other), /larger than|Uncompressed scene byte\/hash/);
});

test("scene and source numeric budgets can only be tightened", async t => {
  const value = fixture(t); value.row.scene_uncompressed_bytes = auditor.MAX_SCENE + 1; write(value.root, "reports/assembly-sequences/index.json", bytes(value.index));
  failed(await readonlyAudit(value), /uncompressed scene budget/);
  const other = fixture(t); other.receipt.cases[0].files[0].bytes = auditor.MAX_FILE + 1; other.publishMetadata();
  failed(await readonlyAudit(other), /recorded source file bytes/);
  failed(await readonlyAudit(fixture(t, {tooManyFrames: true})), /per-part source pose count/);
});

test("browser decoder rejects an out-of-range triangle and complete source comparison rejects edited vertices", async t => {
  const value = fixture(t); value.scene.parts[0].mesh.triangles = encoded([0, 1, 3], "uint32"); value.publishScene();
  failed(await readonlyAudit(value), /索引越界/);
  const other = fixture(t); other.scene.parts[0].mesh.vertices = encoded([0, 0, 0, .9, 0, 0, 0, 1, 0], "float32"); other.publishScene();
  failed(await readonlyAudit(other), /vertex differs from complete source OBJ/);
});

test("all source and interpolated orientations must remain in declared display bounds", async t => {
  const value = fixture(t); value.scene.bounds = {min: [0, 0, 0], max: [1, 1, 1]}; value.scene.assembly_bounds = {min: [0, 0, 0], max: [1, 1, 1]}; value.publishScene();
  failed(await readonlyAudit(value), /exceeds declared display bounds/);
});

test("other sources and author manual pages cannot inflate the primary trajectory collection", async t => {
  const value = fixture(t); value.row.source_dataset = "IKEA author manuals"; write(value.root, "reports/assembly-sequences/index.json", bytes(value.index));
  failed(await readonlyAudit(value), /Only the AssemblyBench source/);
  const other = fixture(t); other.index.summary.author_manual_count = 1; write(other.root, "reports/assembly-sequences/index.json", bytes(other.index));
  failed(await readonlyAudit(other), /统计与逐件证据不符/);
});

test("source/index part counts and accepted/rejected partitions must agree", async t => {
  const value = fixture(t); value.receipt.cases[0].part_instance_count = 3; value.publishMetadata();
  failed(await readonlyAudit(value), /Source\/index counts/);
  const other = fixture(t); other.audit.excluded_invalid.push({id: "ab-1", error: "overlap"}); write(other.root, COLLECTION + "/audit.json", bytes(other.audit));
  failed(await readonlyAudit(other), /partition overlaps/);
});

test("the command emits an offline JSON receipt from a foreign working directory", async t => {
  const value = fixture(t), before = snapshot(value.root);
  const completed = spawnSync(process.execPath, [path.join(ROOT, "tools/audit_sequence_viewer.cjs"), "--root", value.root, "--minimum", "1"], {cwd: value.root, encoding: "utf8", timeout: 30000});
  assert.equal(completed.status, 0, completed.stderr + completed.stdout); assert.equal(JSON.parse(completed.stdout).passed, true); assert.deepEqual(snapshot(value.root), before);
  const invalid = spawnSync(process.execPath, [path.join(ROOT, "tools/audit_sequence_viewer.cjs"), "--download"], {cwd: value.root, encoding: "utf8", timeout: 30000});
  assert.equal(invalid.status, 1); assert.equal(JSON.parse(invalid.stdout).passed, false); assert.deepEqual(snapshot(value.root), before);
});

test("OBJ fan triangulation, negative indices and degenerate filtering match the source builder", () => {
  const quad = Buffer.from("v 0 0 0\nv 1 0 0\nv 1 1 0\nv 0 1 0\nf -4 -3 -2 -1 # quad\nf 1 1 1\n");
  const parsed = auditor.sourceMesh(quad); assert.equal(parsed.vertices.length / 3, 4); assert.deepEqual(parsed.triangles, [0, 1, 2, 0, 2, 3]);
  assert.equal(parsed.source_triangles, 3); assert.equal(parsed.degenerate, 1);
  assert.throws(() => auditor.sourceMesh(Buffer.from("v nan 0 0\nf 1 1 1\n")));
});
