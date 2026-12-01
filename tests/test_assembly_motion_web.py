"""Exercise the frozen frontend in Node VM, without a browser, network, or OCC."""

import json
from pathlib import Path
import shutil
import subprocess
import unittest


ROOT = Path(__file__).resolve().parents[1]
WEB_SOURCE = ROOT / "web/assembly-motion.js"
NODE = shutil.which("node")


HARNESS = r"""
const assert = require("node:assert/strict");
const crypto = require("node:crypto");
const fs = require("node:fs");
const vm = require("node:vm");
const zlib = require("node:zlib");
const source = fs.readFileSync(process.argv[1], "utf8");
const scenario = process.argv[2];
const bootstrap = source.indexOf("  for (const row of cases)");
assert.ok(bootstrap > 0, "frontend bootstrap marker changed");

function encode(values, kind) {
  const size = kind === "float64" ? 8 : 4;
  const bytes = Buffer.alloc(values.length * size);
  const method = kind === "float64" ? "writeDoubleLE" : kind === "float32" ? "writeFloatLE" : "writeUInt32LE";
  values.forEach((value, i) => bytes[method](value, i * size));
  return bytes.toString("base64");
}
function mesh(id = "mesh") {
  return {id, encoding:"base64-le", vertex_dtype:"float32", vertex_count:3,
    vertices:encode([0,0,0,10,0,0,0,10,0], "float32"), triangle_count:1,
    triangles:encode([0,1,2], "uint32")};
}
function scene() {
  const instances = ["reference", "moving"].map((id, i) => ({id, mesh_id:"mesh",
    transform:[[1,0,0,i*20],[0,1,0,0],[0,0,1,0],[0,0,0,1]],
    bounds:{min:[i*20,0,0], max:[i*20+10,10,1]}}));
  return {schema_version:1, source:{sha256:"a".repeat(64), unit:"mm"}, scene_status:"ok",
    display_mode:"surface", meshes:[mesh()], instances, geometry:{faces:1, covered_faces:1},
    completeness:{external_resolution_status:"no_external_references"}, motion:{
      kind:"illustrative_explode_assemble", collision_checked:false, steps:[
        {instance_ids:["reference"], offset:[0,0,0], start:0, end:.2, fixed_reference:true, names:["Reference"]},
        {instance_ids:["moving"], offset:[40,0,10], start:.2, end:1, names:["Moving"]}]}};
}
function fixture(data = scene(), id = "fixture") {
  const unpacked = Buffer.from(JSON.stringify(data)), packed = zlib.gzipSync(unpacked);
  const hash = bytes => crypto.createHash("sha256").update(bytes).digest("hex");
  return {data, packed, row:{id, title:id, domain:"fixture", status:data.scene_status,
    display_mode:data.display_mode, instances:data.instances.length, meshes:data.meshes.length,
    steps:data.motion.steps.length, source_sha256:data.source.sha256,
    scene_url:"assembly-motion/cache/"+id+".json.gz", scene_bytes:packed.length,
    scene_uncompressed_bytes:unpacked.length, scene_sha256:hash(packed), scene_content_sha256:hash(unpacked),
    video_url:"assembly-motion/media/"+id+"/animation.mp4", poster_url:"assembly-motion/media/"+id+"/final.jpg"}};
}
function environment(options = {}) {
  const stats = {parses:0, hashes:0, decompress:0, atob:0, buffers:0, uploads:[], draws:0};
  const created = [], elements = new Map();
  class Element {
    constructor() {
      this.children=[]; this.events=new Map(); this.attributes=new Map(); this.dataset={};
      this.textContent=""; this.className=""; this.value="1"; this.hidden=false; this.disabled=false;
      this.currentTime=0; this.src=""; const classes=new Set();
      this.classList={add:value=>classes.add(value), remove:value=>classes.delete(value),
        toggle:(value, enabled)=>enabled?classes.add(value):classes.delete(value)};
      created.push(this);
    }
    append(...children) { this.children.push(...children); }
    replaceChildren(...children) { this.children=children; this.textContent=""; }
    addEventListener(name, handler) { if(!this.events.has(name)) this.events.set(name,[]); this.events.get(name).push(handler); }
    dispatch(name, event={}) { for(const handler of this.events.get(name)||[]) handler({...event,target:this}); }
    click() { if(!this.disabled) this.dispatch("click"); }
    setAttribute(name, value) { this.attributes.set(name,String(value)); }
    getAttribute(name) { return this.attributes.get(name)??null; }
    removeAttribute(name) { this.attributes.delete(name); if(name==="src") this.src=""; }
    pause() { this.paused=true; }
    load() { this.currentTime=0; }
    focus() {}
    setPointerCapture() {}
    getBoundingClientRect() { return {width:640,height:400}; }
    toDataURL() { return "data:image/png;base64,Zml4dHVyZQ=="; }
    getContext() { return gl; }
  }
  const document = {hidden:false, addEventListener(){}, createElement:()=>new Element(),
    getElementById(id) {
      if(!elements.has(id)) { const element=new Element(); if(id==="motion-index") element.textContent='{"cases":[]}'; elements.set(id,element); }
      return elements.get(id);
    }, querySelectorAll(selector) { return created.filter(element=>element.className.split(" ").includes(selector.slice(1))); }};
  const gl = {NO_ERROR:0, LINES:1, TRIANGLES:4, ARRAY_BUFFER:34962, STATIC_DRAW:35044,
    createShader:()=>({}), createProgram:()=>({}), getShaderParameter:()=>true, getProgramParameter:()=>true,
    getAttribLocation:()=>0, getUniformLocation:()=>({}), getError:()=>0,
    createBuffer:()=>({id:++stats.buffers}), bufferData:(_target,values)=>stats.uploads.push(Array.from(values)),
    drawArrays:()=>stats.draws++};
  for(const name of ["shaderSource","compileShader","attachShader","linkProgram","deleteShader",
    "deleteBuffer","clearColor","clear","bindBuffer","viewport","enable","depthFunc","disable",
    "useProgram","uniformMatrix4fv","enableVertexAttribArray","vertexAttribPointer","uniform1f","uniform3fv"])
    gl[name]=()=>{};
  class GzipStream { constructor(format) { stats.decompress++; return new DecompressionStream(format); } }
  const globals = {document, window:{DecompressionStream:GzipStream}, location:new URL("http://127.0.0.1:8877/reports/assembly-motion.html"),
    history:{replaceState(){}}, URL, URLSearchParams, Blob, TextDecoder, DOMException, AbortController,
    DecompressionStream:GzipStream, devicePixelRatio:1, requestAnimationFrame:()=>1, cancelAnimationFrame(){},
    atob(value) { stats.atob++; return atob(value); },
    JSON:{parse(...args) { stats.parses++; return JSON.parse(...args); }, stringify:JSON.stringify},
    crypto:{subtle:{async digest(...args) {
      const digest=await crypto.webcrypto.subtle.digest(...args);
      if(++stats.hashes===options.abortHash) options.controller.abort();
      return digest;
    }}}, fetch:options.fetch||async function() { throw new Error("unexpected network access"); }};
  const context=vm.createContext(globals);
  // Export private functions only in this isolated VM; leave the frozen source untouched.
  const exports="globalThis.audit={state,decode,boundedBytes,loadScene,offsets,makeRenderer,mode,seek,selectCase,enableControls,currentStepIndex,"+
    "setLoader:loader=>{loadScene=loader;},setDecode:decoder=>{decode=decoder;}};})();";
  vm.runInContext(source.slice(0,bootstrap)+exports,context,{timeout:5000});
  stats.parses=0;
  return {api:context.audit, stats, element:id=>document.getElementById(id)};
}
const aborted = error => error.name==="AbortError";
async function abortHash(which) {
  const input=fixture(), controller=new AbortController();
  const env=environment({abortHash:which,controller,fetch:async()=>({ok:true,body:new Blob([input.packed]).stream()})});
  await assert.rejects(env.api.loadScene(input.row,controller.signal),aborted);
  assert.equal(env.stats.hashes,which); assert.equal(env.stats.decompress,which-1); assert.equal(env.stats.parses,0);
}
function failedRenderer(at="upload") {
  return {fail:true, clearCalls:0, drawCalls:0, scenes:[], clear(){this.clearCalls++;},
    setScene(data){if(this.fail&&at==="upload") throw new Error("fixture upload failure"); this.scenes.push(data);},
    draw(){this.drawCalls++; if(this.fail&&at==="draw") throw new Error("fixture draw failure");}};
}
async function failedCase(at) {
  const env=environment(), input=fixture(), renderer=failedRenderer(at);
  env.api.state.renderer=renderer; env.api.setLoader(async()=>input.data);
  await env.api.selectCase(input.row);
  assert.equal(env.api.state.scene,null); assert.equal(env.api.state.mode,"video"); assert.ok(renderer.clearCalls>=2);
  assert.equal(env.element("mode-interactive").disabled,true); assert.equal(env.element("play-motion").disabled,true);
  assert.equal(env.element("assembly-video").hidden,false);
  const draws=renderer.drawCalls; assert.doesNotThrow(()=>env.api.mode("interactive"));
  env.element("mode-interactive").click(); assert.equal(renderer.drawCalls,draws); assert.equal(env.api.state.mode,"video");
  return {env,renderer,input};
}
const scenarios = {
  abort_packed:()=>abortHash(1),
  abort_unpacked:()=>abortHash(2),
  async abort_before_read() {
    const env=environment(), controller=new AbortController(); let readers=0;
    controller.abort();
    await assert.rejects(env.api.boundedBytes({getReader(){readers++; throw new Error("must not read");}},4,4,controller.signal),aborted);
    assert.equal(readers,0);
  },
  async abort_during_read() {
    const env=environment(), controller=new AbortController(); let release, cancel=0;
    const reader={read:()=>new Promise(resolve=>{release=resolve;}),cancel:async()=>{cancel++;}};
    const pending=env.api.boundedBytes({getReader:()=>reader},4,4,controller.signal);
    controller.abort(); release({done:false,value:Uint8Array.of(1,2,3,4)});
    await assert.rejects(pending,aborted); assert.equal(cancel,1);
  },
  async stream_limits() {
    const env=environment(); let cancel=0, reads=0;
    const oversized={getReader:()=>({read:async()=>{reads++;return{done:false,value:Uint8Array.of(1,2,3,4,5)};},cancel:async()=>{cancel++;}})};
    await assert.rejects(env.api.boundedBytes(oversized,4,4)); assert.equal(reads,1); assert.equal(cancel,1);
    let chunk=0;
    const short={getReader:()=>({read:async()=>++chunk===1?{done:false,value:Uint8Array.of(1,2,3)}:{done:true},cancel:async()=>{}})};
    await assert.rejects(env.api.boundedBytes(short,4,4)); await assert.rejects(env.api.boundedBytes(null,4,4));
  },
  failed_upload:()=>failedCase("upload"),
  failed_draw:()=>failedCase("draw"),
  async next_case_recovers() {
    const {env,renderer}=await failedCase("upload"), next=fixture(scene(),"next");
    renderer.fail=false; env.api.setLoader(async()=>next.data); await env.api.selectCase(next.row);
    assert.equal(env.api.state.scene,next.data); assert.equal(env.api.state.row.id,"next"); assert.equal(env.api.state.mode,"interactive");
    for(const id of ["mode-interactive","play-motion","motion-time","show-final","previous-step","next-step"])
      assert.equal(env.element(id).disabled,false);
    assert.equal(env.element("assembly-canvas").hidden,false); assert.equal(env.element("assembly-video").hidden,true);
    assert.equal(env.element("step-list").children.length,2); assert.ok(renderer.drawCalls>0);
    env.api.mode("video"); env.api.mode("interactive"); assert.equal(env.api.state.mode,"interactive");
  },
  async stale_case_does_not_publish() {
    const env=environment(), old=fixture(scene(),"old"), next=fixture(scene(),"next"); let release, oldSignal;
    const renderer=failedRenderer(); renderer.fail=false; env.api.state.renderer=renderer;
    env.api.setLoader((row,signal)=>row.id==="old"?(oldSignal=signal,new Promise(resolve=>{release=resolve;})):Promise.resolve(next.data));
    const pending=env.api.selectCase(old.row); await env.api.selectCase(next.row); assert.equal(oldSignal.aborted,true);
    release(old.data); await pending; assert.equal(env.api.state.scene,next.data); assert.equal(env.api.state.row.id,"next");
    assert.deepEqual(renderer.scenes,[next.data]);
  },
  float32_decode() {
    const env=environment(), values=[1.5,-2.25,3.125], decoded=env.api.decode(encode(values,"float32"),1,3,"float32");
    assert.equal(decoded.BYTES_PER_ELEMENT,4); assert.deepEqual(Array.from(decoded),values);
  },
  float64_tiny_decode() {
    const env=environment(), end=1+2**-30, values=[1,0,0,end,0,0];
    const precise=env.api.decode(encode(values,"float64"),2,3,"float64");
    assert.equal(precise.BYTES_PER_ELEMENT,8); assert.deepEqual(Array.from(precise),values); assert.ok(precise[3]>precise[0]);
    const coarse=env.api.decode(encode(values,"float32"),2,3,"float32"); assert.equal(coarse[3],coarse[0]);
  },
  uint32_decode() {
    const env=environment(), values=[0x01020304,0x89abcdef,0xffffffff];
    assert.deepEqual(Array.from(env.api.decode(encode(values,"uint32"),1,3,"uint32")),values);
  },
  array_metadata_rejected() {
    const env=environment();
    for(const kind of ["float16","float128",undefined]) assert.throws(()=>env.api.decode("",0,3,kind));
    for(const value of [-1,1.5,NaN,Infinity,4000001]) assert.throws(()=>env.api.decode("",value,3,"float64"));
    assert.throws(()=>env.api.decode("",1500001,3,"uint32")); assert.throws(()=>env.api.decode(null,0,3,"float32"));
    assert.equal(env.stats.atob,0);
  },
  encoded_bytes_rejected() {
    const env=environment();
    assert.throws(()=>env.api.decode("A".repeat(24),1,3,"float32")); assert.equal(env.stats.atob,0);
    assert.throws(()=>env.api.decode("??",1,3,"float32"));
    assert.throws(()=>env.api.decode(encode([1],"float32"),1,3,"float32"));
    assert.throws(()=>env.api.decode(encode([1,2,3],"float32"),1,3,"float64"));
  },
  async scene_budgets_rejected() {
    let fetches=0; const env=environment({fetch:async()=>{fetches++;throw new Error("must not fetch");}}), input=fixture();
    for(const field of ["scene_bytes","scene_uncompressed_bytes"])
      for(const value of [0,-1,1.5,Infinity,192*1024*1024+1]) await assert.rejects(env.api.loadScene({...input.row,[field]:value}));
    for(const scene_url of ["https://example.invalid/reports/assembly-motion/x.json.gz","../docs/x.json.gz","assembly-motion/x.mp4"])
      await assert.rejects(env.api.loadScene({...input.row,scene_url}));
    assert.equal(fetches,0); assert.equal(env.stats.decompress,0);
  },
  async scene_contract_rejected() {
    for(const mutation of [data=>data.source.unit="m",data=>data.scene_status="failed",data=>data.schema_version=2,
      data=>data.instances=[],data=>data.instances=Array.from({length:3001},()=>({})),
      data=>data.motion.collision_checked=true,data=>data.motion.kind="verified_assembly"])
    { const data=scene(); mutation(data); const input=fixture(data), env=environment({fetch:async()=>({ok:true,body:new Blob([input.packed]).stream()})});
      await assert.rejects(env.api.loadScene(input.row)); }
    const input=fixture(), env=environment({fetch:async()=>({ok:true,body:new Blob([input.packed]).stream()})});
    await assert.rejects(env.api.loadScene({...input.row,source_sha256:"b".repeat(64)}));
  },
  renderer_memory_guard() {
    const env=environment(), data=scene(); data.meshes[0].vertex_dtype="float64"; data.meshes[0].vertex_count=8400000;
    assert.throws(()=>env.api.makeRenderer().setScene(data)); assert.equal(env.stats.atob,0); assert.equal(env.stats.buffers,0);
    // Stub only decoded arrays to test cumulative metadata budgets without allocating large buffers.
    let decoded=0; env.api.setDecode((_encoded,_count,_width,kind)=>{decoded++;return kind==="uint32"?new Uint32Array([0,1,2]):new Float64Array([0,0,0,1,0,0,0,1,0]);});
    data.meshes=["first","second","third"].map(id=>({...mesh(id),vertex_dtype:"float64",vertex_count:4000000}));
    assert.throws(()=>env.api.makeRenderer().setScene(data)); assert.equal(decoded,4); assert.equal(env.stats.buffers,2);
  },
  renderer_primitive_guard() {
    const env=environment(), data=scene();
    env.api.setDecode((_encoded,_count,_width,kind)=>kind==="uint32"?new Uint32Array([0,1,2]):new Float32Array([0,0,0,1,0,0,0,1,0]));
    data.meshes=[mesh("first"),{...mesh("second"),triangle_count:1500000}];
    assert.throws(()=>env.api.makeRenderer().setScene(data)); assert.equal(env.stats.buffers,1);
  },
  renderer_bad_geometry_rejected() {
    for(const mutation of [data=>data.meshes.push({...data.meshes[0]}),
      data=>data.meshes[0].triangles=encode([0,1,3],"uint32"),
      data=>data.meshes[0].vertices=encode([0,0,0,1,0,0,2,0,0],"float32"),
      data=>data.meshes[0].vertices=encode([Infinity,0,0,1,0,0,0,1,0],"float32"),
      data=>{data.meshes[0].triangle_count=0;data.meshes[0].triangles="";},
      data=>data.instances[0].transform=[]])
    { const env=environment(), data=scene(); mutation(data); assert.throws(()=>env.api.makeRenderer().setScene(data)); }
  },
  renderer_float64_wire() {
    const env=environment(), data=scene(); data.display_mode="wireframe";
    data.meshes=[{id:"mesh",encoding:"base64-le",vertex_dtype:"float64",vertex_count:2,
      vertices:encode([1,0,0,1+2**-30,0,0],"float64"),segment_count:1,segments:encode([0,1],"uint32")}];
    const renderer=env.api.makeRenderer(); assert.doesNotThrow(()=>renderer.setScene(data)); assert.equal(env.stats.buffers,1);
    assert.equal(env.stats.uploads[0].length,12);
    // Source precision survives decoding; Float32 GPU display may still merge tiny endpoints.
    assert.equal(env.stats.uploads[0][0],env.stats.uploads[0][6]);
    const coarse=scene(); coarse.display_mode="wireframe";
    coarse.meshes=[{...data.meshes[0],vertex_dtype:"float32",vertices:encode([1,0,0,1+2**-30,0,0],"float32")}];
    assert.throws(()=>renderer.setScene(coarse));
  },
  timeline_endpoints() {
    const env=environment(), data=scene(); env.api.state.scene=data;
    for(const time of [0,18]) {
      const changes=env.api.offsets(time); assert.equal(changes.size,2);
      for(const offset of changes.values()) assert.ok(Array.from(offset).every(value=>value===0));
      assert.equal(env.api.currentStepIndex(time),-1);
    }
    const exploded=env.api.offsets(4); assert.deepEqual(Array.from(exploded.get("reference")),[0,0,0]);
    assert.deepEqual(Array.from(exploded.get("moving")),[40,0,10]);
    const half=env.api.offsets(3); assert.deepEqual(Array.from(half.get("moving")),[20,0,5]);
  },
  timeline_coverage_rejected() {
    const env=environment(), data=scene(); env.api.state.scene=data;
    data.motion.steps[1].instance_ids=["reference"]; assert.throws(()=>env.api.offsets(18));
    data.motion.steps[1].instance_ids=[]; assert.throws(()=>env.api.offsets(4));
    data.motion.steps[1].instance_ids=["moving"]; data.motion.steps[1].offset=[NaN,0,0]; assert.throws(()=>env.api.offsets(4));
  },
  video_seek_sync() {
    const env=environment(); env.api.state.scene=scene(); env.api.state.renderer=failedRenderer();
    env.api.state.renderer.fail=false; env.api.enableControls(true);
    env.element("assembly-video").src="http://127.0.0.1:8877/reports/assembly-motion/media/fixture/animation.mp4";
    env.api.seek(4); env.api.mode("video"); assert.equal(env.element("assembly-video").currentTime,4);
    env.api.seek(18); assert.equal(env.element("assembly-video").currentTime,18);
    env.element("assembly-video").currentTime=7.5; env.element("assembly-video").dispatch("timeupdate");
    assert.equal(env.api.state.time,7.5); env.api.mode("interactive"); assert.equal(env.api.state.time,7.5);
  }
};
assert.ok(Object.hasOwn(scenarios,scenario),"unknown scenario");
Promise.resolve().then(()=>scenarios[scenario]()).then(()=>{
  console.log(JSON.stringify({scenario,ok:true}));
}).catch(error=>{console.error(error.stack||error);process.exitCode=1;});
"""


@unittest.skipUnless(NODE, "Installed Node is required for isolated frontend tests")
class AssemblyMotionWebTests(unittest.TestCase):
    def run_scenario(self, scenario):
        result = subprocess.run(
            [NODE, "-e", HARNESS, str(WEB_SOURCE), scenario],
            cwd=ROOT, capture_output=True, text=True, timeout=20, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
        self.assertEqual(json.loads(result.stdout), {"scenario": scenario, "ok": True})

    def test_abort_after_packed_hash_does_not_decompress_or_parse(self):
        self.run_scenario("abort_packed")

    def test_abort_after_unpacked_hash_does_not_parse(self):
        self.run_scenario("abort_unpacked")

    def test_aborted_stream_is_not_read(self):
        self.run_scenario("abort_before_read")

    def test_abort_during_read_cancels_stream(self):
        self.run_scenario("abort_during_read")

    def test_stream_size_and_declared_length_are_checked(self):
        self.run_scenario("stream_limits")

    def test_failed_upload_clears_scene_and_disables_interactive_mode(self):
        self.run_scenario("failed_upload")

    def test_failed_first_draw_clears_scene_and_disables_interactive_mode(self):
        self.run_scenario("failed_draw")

    def test_next_successful_case_restores_controls(self):
        self.run_scenario("next_case_recovers")

    def test_cancelled_old_case_cannot_publish_over_new_case(self):
        self.run_scenario("stale_case_does_not_publish")

    def test_float32_decodes_little_endian(self):
        self.run_scenario("float32_decode")

    def test_float64_preserves_tiny_source_segment(self):
        self.run_scenario("float64_tiny_decode")

    def test_uint32_decodes_little_endian(self):
        self.run_scenario("uint32_decode")

    def test_invalid_dtype_and_array_counts_are_rejected(self):
        self.run_scenario("array_metadata_rejected")

    def test_invalid_encoding_and_byte_lengths_are_rejected(self):
        self.run_scenario("encoded_bytes_rejected")

    def test_scene_byte_budgets_and_nonlocal_urls_are_rejected(self):
        self.run_scenario("scene_budgets_rejected")

    def test_source_identity_units_and_illustrative_contract_are_checked(self):
        self.run_scenario("scene_contract_rejected")

    def test_renderer_checks_memory_budget_before_decoding(self):
        self.run_scenario("renderer_memory_guard")

    def test_renderer_aggregate_primitive_budget_is_bounded(self):
        self.run_scenario("renderer_primitive_guard")

    def test_renderer_rejects_invalid_geometry(self):
        self.run_scenario("renderer_bad_geometry_rejected")

    def test_renderer_handles_float64_wire_without_claiming_gpu_precision(self):
        self.run_scenario("renderer_float64_wire")

    def test_timeline_final_exploded_and_final_offsets(self):
        self.run_scenario("timeline_endpoints")

    def test_timeline_rejects_duplicate_missing_or_invalid_instances(self):
        self.run_scenario("timeline_coverage_rejected")

    def test_native_video_and_interactive_seek_remain_synchronized(self):
        self.run_scenario("video_seek_sync")


if __name__ == "__main__":
    unittest.main()
