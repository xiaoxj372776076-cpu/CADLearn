"use strict";

// Exercise the real browser contract offline, one source assembly at a time.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const {createHash, webcrypto} = require("node:crypto");
const {gunzipSync} = require("node:zlib");
const api = require("../web/assembly-sequences.js");

const ROOT = path.resolve(__dirname, "..");
const BASE = "http://localhost/reports/assembly-sequences.html";
const COLLECTION = "datasets/assembly-sequences";
const SOURCE = {
  dataset: "AssemblyBench", version: "v1", record_url: "https://zenodo.org/records/19742725",
  download_url: "https://zenodo.org/records/19742725/files/AssemblyBench.zip?download=1",
  archive_bytes: 4304483731, archive_publisher_md5: "9b79eb2f87d0e9e6704ec97e81d2ecf6",
  central_directory_sha256: "3e95ab71b76f84e4c156b4de93d6063b06e60e26a57d950f5f6e6b4d4807643a",
  central_directory_offset: 4215570580, central_directory_bytes: 88913053,
  archive_member_count: 600372, archive_digest_verification: "publisher_md5_not_locally_verified",
};
const SOURCE_PREFIX = "data/AssemblyBench/merge/synthetic-stepwise/data/";
const ROLES = ["order", "motions", "poses", "manual", "part_names", "meta"];
const MAX_JSON = 32 * 1024 * 1024, MAX_FILE = 64 * 1024 * 1024, MAX_SCENE = MAX_FILE;
const MAX_CASES = 10000, MAX_PARTS = 20, MAX_VERTICES = 300000;
const MAX_CASE_VERTICES = 4000000, MAX_TRIANGLES = 500000, MAX_FRAMES = 1000;
const ID = /^[A-Za-z0-9][A-Za-z0-9_-]{0,79}$/, SHA = /^[0-9a-f]{64}$/;
const hash = raw => createHash("sha256").update(raw).digest("hex");
function requireValue(condition, message) { if (!condition) throw new Error(message); }
function integer(value, low, high, label) { requireValue(Number.isSafeInteger(value) && value >= low && value <= high, "Invalid " + label); return value; }
function id(value) { requireValue(typeof value === "string" && ID.test(value), "Invalid source identifier"); return value; }
function safeRead(root, relative, maximum = MAX_FILE) {
  requireValue(typeof relative === "string" && relative.length > 0 && !/[\\:\x00-\x1f\x7f]/.test(relative), "Unsafe local file path");
  const pieces = relative.split("/");
  requireValue(pieces.every(piece => piece && piece !== "." && piece !== ".." && !piece.startsWith(".")), "Unsafe local path component");
  let target = root;
  pieces.forEach((piece, index) => {
    target = path.join(target, piece);
    const item = fs.lstatSync(target);
    requireValue(!item.isSymbolicLink(), "Refusing local symlink");
    requireValue(index === pieces.length - 1 ? item.isFile() : item.isDirectory(), "Local file path is not regular");
  });
  requireValue(fs.realpathSync(target) === target, "Local file escaped its canonical checkout path");
  const descriptor = fs.openSync(target, fs.constants.O_RDONLY | (fs.constants.O_NOFOLLOW || 0));
  try {
    const item = fs.fstatSync(descriptor);
    requireValue(item.isFile(), "Local source is not a regular file");
    integer(item.size, 1, maximum, "local file byte budget");
    const raw = Buffer.alloc(item.size); let offset = 0;
    while (offset < raw.length) { const count = fs.readSync(descriptor, raw, offset, raw.length - offset, null); requireValue(count > 0, "Local file became truncated"); offset += count; }
    requireValue(fs.readSync(descriptor, Buffer.alloc(1), 0, 1, null) === 0, "Local file grew past its byte budget");
    requireValue(fs.fstatSync(descriptor).size === item.size && fs.realpathSync(target) === target, "Local source changed during read");
    return raw;
  } finally { fs.closeSync(descriptor); }
}
function json(raw) { return JSON.parse(new TextDecoder("utf-8", {fatal: true}).decode(raw)); }
function localRelative(value, suffix) {
  const url = api.localURL(value, BASE, suffix); requireValue(Boolean(url), "URL is outside the sequence collection");
  const relative = decodeURIComponent(new URL(url).pathname).slice(1);
  requireValue(!relative.includes("%"), "Ambiguous percent-encoded local path");
  return relative;
}
function checkedRecord(root, item, prefix) {
  requireValue(item && typeof item === "object" && typeof item.path === "string" && item.path.startsWith(prefix + "/"), "File record belongs to another source assembly");
  integer(item.bytes, 1, MAX_FILE, "recorded source file bytes");
  requireValue(typeof item.sha256 === "string" && SHA.test(item.sha256), "Invalid source file SHA-256");
  const raw = safeRead(root, COLLECTION + "/" + item.path);
  requireValue(raw.length === item.bytes && hash(raw) === item.sha256, "Source byte/hash mismatch: " + item.path);
  return raw;
}
function recordMatches(item, relative, raw) {
  requireValue(item && item.path === relative && item.bytes === raw.length && item.sha256 === hash(raw), "Artifact audit record differs from its actual bytes");
}
function mapById(items, label) {
  requireValue(Array.isArray(items), label + " must be an array");
  const result = new Map();
  for (const item of items) { requireValue(item && typeof item === "object" && !result.has(id(item.id)), "Duplicate " + label + " ID"); result.set(item.id, item); }
  return result;
}
function keysMatch(value, expected, label) {
  requireValue(value && typeof value === "object" && !Array.isArray(value), "Invalid " + label);
  assert.deepEqual(Object.keys(value).sort(), expected.slice().sort(), label + " IDs differ");
}
function normalizedPose(value) {
  api.validatePose(value);
  requireValue(value.every(number => Math.abs(number) <= 1000), "Source pose exceeds normalized budget");
  const norm = Math.hypot(...value.slice(3));
  return value.slice(0, 3).concat(value.slice(3).map(number => number / norm));
}
function poseError(a, b) {
  const first = normalizedPose(a), last = normalizedPose(b);
  const position = Math.max(...first.slice(0, 3).map((value, axis) => Math.abs(value - last[axis])));
  const orientation = Math.min(
    Math.max(...first.slice(3).map((value, axis) => Math.abs(value - last[axis + 3]))),
    Math.max(...first.slice(3).map((value, axis) => Math.abs(value + last[axis + 3]))),
  );
  return {position, orientation};
}
function rotated(point, pose) {
  const [, , , w, x, y, z] = normalizedPose(pose), u = [x, y, z];
  const uv = u.reduce((sum, value, axis) => sum + value * point[axis], 0), uu = x*x + y*y + z*z;
  const cross = [y*point[2] - z*point[1], z*point[0] - x*point[2], x*point[1] - y*point[0]];
  return point.map((value, axis) => 2*uv*u[axis] + (w*w - uu)*value + 2*w*cross[axis]);
}
function checkRotation(pose) {
  const actual = api.rotation(pose);
  for (let column = 0; column < 3; column++) {
    const basis = [0, 0, 0]; basis[column] = 1; const expected = rotated(basis, pose);
    requireValue(expected.every((value, axis) => Math.abs(value - actual[column * 3 + axis]) < 1e-6), "qwxyz orientation differs from WebGL column-major matrix");
  }
}
function checkPoseBounds(local, pose, declared) {
  for (let mask = 0; mask < 8; mask++) {
    const point = local.min.map((value, axis) => mask & (1 << axis) ? local.max[axis] : value), world = rotated(point, pose).map((value, axis) => value + pose[axis]);
    requireValue(world.every((value, axis) => value >= declared.min[axis] - 1e-5 && value <= declared.max[axis] + 1e-5), "Actual source or interpolated pose exceeds declared display bounds");
  }
}
function sourceMesh(raw) {
  const vertices = [], triangles = [];
  for (const line of new TextDecoder("utf-8", {fatal: true}).decode(raw).split(/\r?\n/)) {
    const text = line.split("#", 1)[0].trim(); if (!text) continue;
    const fields = text.split(/\s+/);
    if (fields[0] === "v") {
      requireValue(fields.length === 4 || fields.length === 5, "Unsupported OBJ vertex width");
      const point = fields.slice(1, 4).map(Number);
      requireValue(point.every(value => Number.isFinite(value) && Math.abs(value) <= 1000) && (fields.length === 4 || Number(fields[4]) === 1), "Invalid normalized OBJ vertex");
      vertices.push(...point); requireValue(vertices.length / 3 <= MAX_VERTICES, "OBJ vertex budget exceeded");
    } else if (fields[0] === "f") {
      requireValue(fields.length >= 4 && fields.length <= 17, "Unsupported OBJ face width");
      const face = fields.slice(1).map(field => {
        const text = field.split("/", 1)[0]; requireValue(/^[+-]?\d+$/.test(text), "Invalid OBJ integer index");
        const number = Number(text); requireValue(Number.isSafeInteger(number) && number !== 0, "Invalid OBJ vertex index");
        const index = number > 0 ? number - 1 : vertices.length / 3 + number;
        requireValue(index >= 0, "OBJ negative index precedes vertices"); return index;
      });
      for (let index = 1; index < face.length - 1; index++) triangles.push(face[0], face[index], face[index + 1]);
      requireValue(triangles.length / 3 <= MAX_TRIANGLES, "OBJ triangle budget exceeded");
    }
  }
  requireValue(vertices.length >= 9 && triangles.length > 0 && triangles.every(index => index < vertices.length / 3), "Invalid source triangle geometry");
  const kept = []; let degenerate = 0;
  for (let index = 0; index < triangles.length; index += 3) {
    const points = triangles.slice(index, index + 3).map(vertex => vertices.slice(vertex * 3, vertex * 3 + 3));
    const [u, v] = points.slice(1).map(point => point.map((value, axis) => value - points[0][axis]));
    if (Math.hypot(u[1]*v[2] - u[2]*v[1], u[2]*v[0] - u[0]*v[2], u[0]*v[1] - u[1]*v[0]) <= 1e-20) degenerate++;
    else kept.push(triangles[index], triangles[index + 1], triangles[index + 2]);
  }
  requireValue(kept.length > 0, "Source OBJ contains only degenerate faces");
  return {vertices, triangles: kept, source_triangles: triangles.length / 3, degenerate};
}
function auditPart(part, raw, scene) {
  const decoded = api.decodeMesh(part.mesh), original = sourceMesh(raw);
  requireValue(decoded.vertices.length === original.vertices.length && decoded.triangles.length === original.triangles.length, "Decoded mesh counts differ from source OBJ");
  requireValue(decoded.vertices.every((value, index) => value === Math.fround(original.vertices[index])), "Decoded float32 vertex differs from complete source OBJ");
  requireValue(decoded.triangles.every((value, index) => value === original.triangles[index]), "Decoded triangle differs from complete nondegenerate source OBJ");
  integer(part.poses.length, 1, MAX_FRAMES, "per-part source pose count");
  for (const pose of part.poses) { checkRotation(pose); checkPoseBounds(decoded.bounds, pose, scene.bounds); }
  checkPoseBounds(decoded.bounds, part.poses.at(-1), scene.assembly_bounds);
  let interpolated = 0;
  for (let index = 0; index < part.poses.length - 1; index++) {
    const fraction = (index + .5) / (part.poses.length - 1), pose = api.poseAt(part.poses, fraction);
    normalizedPose(pose); checkRotation(pose); checkPoseBounds(decoded.bounds, pose, scene.bounds); interpolated++;
  }
  assert.deepEqual(api.poseAt(part.poses, 0), part.poses[0], "First source pose was not preserved");
  assert.deepEqual(api.poseAt(part.poses, 1), part.poses.at(-1), "Terminal source pose was not preserved");
  return {vertices: decoded.vertices.length / 3, triangles: decoded.triangles.length / 3,
    source_triangles: original.source_triangles, removed_degenerate_triangles: original.degenerate,
    decoded_mesh_bytes: decoded.vertices.byteLength + decoded.triangles.byteLength,
    trajectory_frames: part.poses.length, interpolated_midpoints_checked: interpolated};
}
async function auditCase(root, row, acquired, auditRow) {
  requireValue(row.id === "ab-" + row.source_id && acquired.source_id === row.source_id && acquired.id === row.id, "Source/index assembly identity differs");
  requireValue(row.source_dataset === "AssemblyBench v1" && row.source_url === SOURCE.record_url, "Only the AssemblyBench source belongs to this trajectory collection");
  integer(row.part_instance_count, 2, MAX_PARTS, "source part count");
  requireValue(row.part_instance_count === acquired.part_instance_count && row.distinct_part_definition_count === null && row.independent_part_file_count === row.part_instance_count, "Source/index counts or unknown CAD definitions differ");
  const prefix = "originals/" + row.id, jsonFiles = new Map(), partFiles = new Map(), records = new Map();
  requireValue(Array.isArray(acquired.files) && acquired.files.length === row.part_instance_count + ROLES.length, "Source file count differs");
  for (const item of acquired.files) {
    requireValue(item && !records.has(item.path), "Duplicate source file path");
    requireValue(typeof item.path === "string" && item.path.startsWith(prefix + "/"), "Source file path belongs to another case");
    integer(item.bytes, 1, MAX_FILE, "recorded source file bytes"); requireValue(typeof item.sha256 === "string" && SHA.test(item.sha256), "Invalid source record SHA-256");
    requireValue(item.archive_member === SOURCE_PREFIX + row.source_id + "/" + item.path.slice(prefix.length + 1), "Source ZIP member belongs to another assembly");
    records.set(item.path, {bytes: item.bytes, path: item.path, sha256: item.sha256});
    if (ROLES.includes(item.role)) {
      requireValue(!jsonFiles.has(item.role) && item.path === prefix + "/" + item.role + ".json", "Source JSON role/path differs");
      const raw = checkedRecord(root, item, prefix); requireValue(raw.length <= MAX_JSON, "Source JSON exceeds parsing budget"); jsonFiles.set(item.role, json(raw));
    } else {
      requireValue(item.role === "part", "Unsupported source file role");
      const name = id(path.posix.basename(item.path, ".obj")); requireValue(item.path === prefix + "/objs_normalized/" + name + ".obj" && !partFiles.has(name), "Part OBJ role/path differs"); partFiles.set(name, item);
    }
  }
  assert.deepEqual([...jsonFiles.keys()].sort(), ROLES.slice().sort(), "Missing source JSON role");
  const order = jsonFiles.get("order"); assert.deepEqual(order, row.order, "Source/index order differs");
  assert.deepEqual([...partFiles.keys()].sort(), order.slice().sort(), "Source OBJ/order IDs differ");
  const declared = mapById(acquired.parts, "acquired part"); requireValue(declared.size === row.part_instance_count, "Declared independent source parts differ");
  for (const part of row.parts) { const item = partFiles.get(part.id), declaration = declared.get(part.id); requireValue(item && declaration && declaration.local_path === item.path && declaration.sha256 === item.sha256 && declaration.bytes === item.bytes && localRelative(part.url, ".obj") === COLLECTION + "/" + item.path, "Part URL/declaration is not its acquired original"); }
  for (const role of ["order", "motions", "manual"]) requireValue(localRelative(row[role + "_url"]) === COLLECTION + "/" + prefix + "/" + role + ".json", "Source evidence URL points to another assembly");
  const orderedRecords = [...records.values()].sort((a, b) => a.path < b.path ? -1 : a.path > b.path ? 1 : 0);
  const bundle = hash(Buffer.from(JSON.stringify(orderedRecords) + "\n")); requireValue(row.source_bundle_sha256 === bundle, "Index source bundle hash differs");
  const relative = localRelative(row.scene_url, ".json.gz"); requireValue(relative === "reports/assembly-sequences/scenes/" + row.id + "-" + row.scene_sha256.slice(0, 16) + ".json.gz", "Scene path is not bound to source ID/content hash");
  integer(row.scene_bytes, 1, MAX_SCENE, "compressed scene budget"); integer(row.scene_uncompressed_bytes, 1, MAX_SCENE, "uncompressed scene budget");
  const packed = safeRead(root, relative, MAX_SCENE); requireValue(packed.length === row.scene_bytes && hash(packed) === row.scene_sha256, "Compressed scene byte/hash differs");
  const unpacked = gunzipSync(packed, {maxOutputLength: row.scene_uncompressed_bytes}); requireValue(unpacked.length === row.scene_uncompressed_bytes && hash(unpacked) === row.scene_content_sha256, "Uncompressed scene byte/hash differs");
  // A filesystem-backed fetch stub also exercises the real browser hash/gzip loader.
  const scene = await api.loadScene(row, undefined, {base: BASE, crypto: webcrypto, fetch: async url => {
    requireValue(url === api.localURL(row.scene_url, BASE), "Viewer requested an unindexed scene");
    return {ok: true, status: 200, headers: {get: key => key === "Content-Length" ? String(packed.length) : null},
      body: new ReadableStream({start(controller) { controller.enqueue(packed); controller.close(); }})};
  }});
  api.validateScene(scene, row); requireValue(scene.source_bundle_sha256 === bundle, "Scene source bundle hash differs");
  const reviewRelative = localRelative(row.manifest_url, ".json"), reviewRaw = safeRead(root, reviewRelative, MAX_JSON), review = json(reviewRaw);
  requireValue(reviewRelative.startsWith(COLLECTION + "/reviews/" + row.id + "-") && reviewRelative.endsWith(hash(reviewRaw).slice(0, 16) + ".json"), "Review path is not content addressed");
  requireValue(review.id === row.id && review.source_id === row.source_id && review.source_dataset === row.source_dataset && review.source_url === row.source_url && review.source_bundle_sha256 === bundle, "Review source identity/bundle differs");
  requireValue(review.part_instance_count === row.part_instance_count && review.independent_part_file_count === row.part_instance_count && review.distinct_part_definition_count === null && review.local_physics_verified === false && review.native_assembly_step_available === false && review.sequence_kind === row.sequence_kind, "Review counts/verification claims differ");
  assert.deepEqual(review.source_order, order, "Review source order differs"); assert.deepEqual(review.files, orderedRecords, "Review file records differ from acquisition");
  requireValue(typeof row.geometry_fingerprint === "string" && SHA.test(row.geometry_fingerprint) && review.geometry_fingerprint === row.geometry_fingerprint && auditRow.geometry_fingerprint === row.geometry_fingerprint, "Recorded geometry fingerprint identities differ");
  recordMatches(auditRow.review, reviewRelative, reviewRaw); recordMatches(auditRow.scene, relative, packed);
  const thumbnailRelative = localRelative(row.thumbnail_url, ".svg"), thumbnail = safeRead(root, thumbnailRelative);
  requireValue(thumbnailRelative === "reports/assembly-sequences/thumbnails/" + row.id + "-" + hash(thumbnail).slice(0, 16) + ".svg", "Thumbnail path is not content addressed"); recordMatches(auditRow.thumbnail, thumbnailRelative, thumbnail);
  requireValue(auditRow.id === row.id && auditRow.part_instance_count === row.part_instance_count, "Audit case ID/count differs");
  const motions = jsonFiles.get("motions"), names = jsonFiles.get("part_names"), cumulative = jsonFiles.get("poses"), metadata = jsonFiles.get("meta"), manual = jsonFiles.get("manual");
  keysMatch(motions, order, "source motions"); keysMatch(names, order, "source part names"); keysMatch(metadata, order, "source similarity metadata"); keysMatch(cumulative, ["0"], "source cumulative views"); keysMatch(cumulative["0"], order.map((_, index) => String(index)), "source cumulative stages");
  requireValue(Array.isArray(manual) && manual.length === order.length, "Source manual length differs");
  const instructions = manual.map((step, index) => { requireValue(step && step.part_id === order[index] && step.step_idx === index && (step.shape_id === row.source_id || /^\d+$/.test(step.shape_id) && /^\d+$/.test(row.source_id) && BigInt(step.shape_id) === BigInt(row.source_id)), "Source manual refers to another assembly/stage"); return {part_id: step.part_id, text: step.text}; });
  assert.deepEqual(row.step_instructions, instructions, "Index source-generated instruction text changed");
  const stats = {id: row.id, source_id: row.source_id, source_dataset: row.source_dataset, passed: true,
    part_instance_count: row.part_instance_count, independent_part_file_count: row.independent_part_file_count,
    source_files_verified: records.size, source_bytes_verified: orderedRecords.reduce((sum, item) => sum + item.bytes, 0),
    source_bundle_sha256: bundle, geometry_fingerprint: row.geometry_fingerprint,
    compressed_scene_bytes: packed.length, uncompressed_scene_bytes: unpacked.length,
    vertices: 0, triangles: 0, source_triangles: 0, removed_degenerate_triangles: 0,
    decoded_mesh_bytes: 0, trajectory_frames: 0, interpolated_midpoints_checked: 0,
    cumulative_pose_checks: 0, maximum_cumulative_position_error: 0, maximum_cumulative_orientation_error: 0};
  const terminal = api.timeline(scene, api.duration(scene));
  for (const part of scene.parts) {
    requireValue(part.label === names[part.id] && part.source_sha256 === partFiles.get(part.id).sha256, "Scene part label/source SHA differs");
    assert.deepEqual(part.poses, motions[part.id], "Source trajectory poses changed"); assert.deepEqual(terminal.get(part.id), part.poses.at(-1), "Final animation pose differs from exact source terminal");
    const similar = metadata[part.id].similar_parts; requireValue(Array.isArray(similar) && similar.includes(part.id) && new Set(similar).size === similar.length && similar.every(name => order.includes(name)), "Invalid source similarity metadata");
    const current = auditPart(part, checkedRecord(root, partFiles.get(part.id), prefix), scene);
    for (const [key, value] of Object.entries(current)) stats[key] += value;
    requireValue(stats.vertices <= MAX_CASE_VERTICES && stats.triangles <= MAX_TRIANGLES, "Whole source case exceeds display mesh budget");
  }
  order.forEach((_, index) => {
    const stage = cumulative["0"][String(index)]; keysMatch(stage, order.slice(0, index + 1), "cumulative source order prefix");
    for (const [partId, pose] of Object.entries(stage)) {
      const error = poseError(pose, terminal.get(partId)); stats.cumulative_pose_checks++;
      stats.maximum_cumulative_position_error = Math.max(stats.maximum_cumulative_position_error, error.position); stats.maximum_cumulative_orientation_error = Math.max(stats.maximum_cumulative_orientation_error, error.orientation);
      requireValue(error.position <= 1e-6 && error.orientation <= 1e-6, "Source cumulative/terminal pose mismatch");
    }
  });
  requireValue(review.display_triangle_count === stats.triangles && review.display_removed_degenerate_triangles === stats.removed_degenerate_triangles && review.trajectory_frame_count === stats.trajectory_frames, "Review geometry/frame counts differ from actual source decoder");
  return stats;
}
async function auditCollection(root = ROOT, minimum = 500) {
  const started = Date.now(), result = {schema_version: 1, passed: false, errors: [],
    network_downloads: false, source_scripts_executed: false, source_files_modified: false,
    local_physics_verified: false, author_manual_count: 0, cases: []};
  let index, acquired, audited;
  try {
    integer(minimum, 1, MAX_CASES, "minimum target"); requireValue(fs.lstatSync(root).isDirectory() && !fs.lstatSync(root).isSymbolicLink(), "Checkout root must be a regular directory"); root = fs.realpathSync(root);
    const indexRaw = safeRead(root, "reports/assembly-sequences/index.json", MAX_JSON), receiptRaw = safeRead(root, COLLECTION + "/collection.json", MAX_JSON), auditRaw = safeRead(root, COLLECTION + "/audit.json", MAX_JSON);
    index = api.validateIndex(json(indexRaw), BASE); integer(index.cases.length, minimum, MAX_CASES, "actual source assembly count");
    const receipt = json(receiptRaw), audit = json(auditRaw); requireValue(receipt.schema_version === 1 && audit.schema_version === 1, "Unsupported source/audit schema");
    for (const [key, value] of Object.entries(SOURCE)) requireValue(receipt.source?.[key] === value, "Source pin differs: " + key);
    requireValue(index.source_receipt_sha256 === hash(receiptRaw) && audit.source_receipt_sha256 === hash(receiptRaw), "Index/audit is not bound to the current acquisition receipt");
    acquired = mapById(receipt.cases, "acquired assembly"); audited = mapById(audit.cases, "audited assembly");
    const sourceIds = new Set(); for (const item of acquired.values()) { id(item.source_id); requireValue(!sourceIds.has(item.source_id) && item.id === "ab-" + item.source_id, "Duplicate or mismatched acquired source ID"); sourceIds.add(item.source_id); }
    requireValue(audit.accepted_assembly_count === index.cases.length && audit.acquired_assembly_count === acquired.size && audited.size === index.cases.length, "Acquired/accepted/audited assembly counts differ"); assert.deepEqual(audit.summary, index.summary, "Index/audit summaries differ");
    const partition = new Set(index.cases.map(row => row.id));
    for (const item of [...audit.excluded_invalid, ...audit.excluded_duplicates]) { requireValue(!partition.has(item.id) && acquired.has(item.id), "Rejected assembly partition overlaps or refers to an unknown source"); partition.add(item.id); }
    assert.deepEqual([...partition].sort(), [...acquired.keys()].sort(), "Acquired sources are not partitioned by accepted/rejected evidence");
    result.source = {dataset: "AssemblyBench v1", record_url: receipt.source.record_url, code_url: receipt.source.code_url || null, code_revision: receipt.source.code_revision || null, full_archive_digest_locally_verified: false};
    result.index_sha256 = hash(indexRaw); result.acquisition_receipt_sha256 = hash(receiptRaw); result.generator_sha256 = hash(safeRead(root, "src/cadlearn/assembly_sequences.py", MAX_JSON)); result.viewer_sha256 = hash(safeRead(root, "web/assembly-sequences.js", MAX_JSON));
    result.assembly_count = index.cases.length; result.part_instance_count = index.summary.part_instance_count; result.acquired_assembly_count = acquired.size; result.excluded_invalid_ids = audit.excluded_invalid.map(item => item.id); result.excluded_duplicate_ids = audit.excluded_duplicates.map(item => item.id);
  } catch (error) { result.errors.push({context: "index/source contract", error: error.message}); return result; }
  const seenFingerprints = new Set();
  for (const row of index.cases) {
    try {
      requireValue(!seenFingerprints.has(row.geometry_fingerprint), "Duplicate recorded final-mesh fingerprint"); seenFingerprints.add(row.geometry_fingerprint);
      const source = acquired.get(row.id), auditRow = audited.get(row.id); requireValue(source && auditRow, "Indexed case is missing from source/audit evidence");
      result.cases.push(await auditCase(root, row, source, auditRow));
    } catch (error) { result.errors.push({context: row.id, error: error.message}); result.cases.push({id: row.id, source_id: row.source_id, passed: false, part_instance_count: row.part_instance_count}); }
    if (global.gc) global.gc();
  }
  const verified = result.cases.filter(item => item.passed), totals = ["part_instance_count", "source_files_verified", "source_bytes_verified", "compressed_scene_bytes", "uncompressed_scene_bytes", "vertices", "triangles", "source_triangles", "removed_degenerate_triangles", "decoded_mesh_bytes", "trajectory_frames", "interpolated_midpoints_checked", "cumulative_pose_checks"];
  result.assemblies_verified = verified.length; result.totals = Object.fromEntries(totals.map(key => [key, verified.reduce((sum, item) => sum + item[key], 0)]));
  result.maximums = Object.fromEntries(["vertices", "triangles", "compressed_scene_bytes", "uncompressed_scene_bytes", "decoded_mesh_bytes"].map(key => { const item = verified.reduce((best, item) => !best || item[key] > best[key] ? item : best, null); return [key, item ? {id: item.id, value: item[key]} : null]; }));
  result.elapsed_seconds = (Date.now() - started) / 1000;
  result.passed = result.errors.length === 0 && verified.length === index.cases.length && result.totals.part_instance_count === index.summary.part_instance_count;
  if (!result.passed && result.errors.length === 0) result.errors.push({context: "totals", error: "Verified case/part totals differ from index"});
  return result;
}
async function main(argv = process.argv.slice(2)) {
  let root = ROOT, minimum = 500;
  try {
    for (let index = 0; index < argv.length; index++) {
      const argument = argv[index];
      if (argument === "--root") { requireValue(index + 1 < argv.length, "Missing --root path"); root = path.resolve(argv[++index]); }
      else if (argument === "--minimum") { requireValue(index + 1 < argv.length && /^\d+$/.test(argv[index + 1]), "Missing integer --minimum"); minimum = Number(argv[++index]); }
      else throw new Error("Unknown argument: " + argument);
    }
    const result = await auditCollection(root, minimum); process.stdout.write(JSON.stringify(result, null, 2) + "\n"); return result.passed ? 0 : 1;
  } catch (error) { process.stdout.write(JSON.stringify({schema_version: 1, passed: false, errors: [{context: "arguments", error: error.message}]}, null, 2) + "\n"); return 1; }
}

module.exports = {auditCollection, auditCase, safeRead, sourceMesh, poseError, SOURCE, MAX_FILE, MAX_SCENE, main};
if (require.main === module) main().then(status => { process.exitCode = status; });
