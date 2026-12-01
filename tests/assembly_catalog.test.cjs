"use strict";
const {test} = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const api = require("../web/assembly-catalog.js");
const rows = [
  {id:"step-tree",format:"STEP",structure_kind:"component_tree",brep_valid:true,sequence_kind:"not_provided",categories:["Robotics"]},
  {id:"step-multi",format:"STEP",structure_kind:"multi_body_design",brep_valid:false,sequence_kind:"not_provided"},
  {id:"mesh",format:"OBJ",sequence_kind:"research_generated_trajectory"},
  {id:"author",format:"OBJ",sequence_kind:"author_manual"}
];
test("STEP and OBJ remain separate from structure and procedure", () => {
  assert.deepEqual(api.filterCases(rows,{format:"STEP",structure:"component_tree"}).map(row=>row.id),["step-tree"]);
  assert.equal(api.filterCases(rows,{format:"OBJ"}).length,2);
  assert.equal(api.filterCases(rows,{format:"OBJ",structure:"component_tree"}).length,0);
  assert.equal(api.filterCases(rows,{process:"research_generated_trajectory"})[0].format,"OBJ");
});
test("CAD failure filter never treats mesh as invalid CAD", () => {
  assert.deepEqual(api.filterCases(rows,{read:"issues"}).map(row=>row.id),["step-multi"]);
  assert.equal(api.filterCases(rows,{read:"valid"})[0].id,"step-tree");
});
test("search includes publisher category tags and IDs", () => {
  assert.equal(api.filterCases(rows,{search:" ROBOTICS "})[0].id,"step-tree");
  assert.equal(api.filterCases(rows,{search:"missing"}).length,0);
  assert.equal(api.PAGE_SIZE,24);
});
test("local and external URLs cannot inject scripts or escape data paths", () => {
  assert.equal(api.safeUrl("../datasets/a%20part.step"),"../datasets/a%20part.step");
  assert.equal(api.safeUrl("assembly-sequences.html?case=ab-1"),"assembly-sequences.html?case=ab-1");
  assert.equal(api.safeUrl("https://example.org/data"),"https://example.org/data");
  for (const value of ["javascript:alert(1)","//evil.org/x","../datasets/../../.git/config","../datasets/%2e%2e/x","../datasets/a%00.step","../datasets/.secret/x","https://user:pass@example.org/x","../datasets/x\\y","../datasets/%xy.step"]) assert.equal(api.safeUrl(value),null,value);
});
test("template has all DOM targets and renders source strings only as text", () => {
  const root = path.resolve(__dirname,"..");
  const source = fs.readFileSync(path.join(root,"web/assembly-catalog.js"),"utf8");
  const template = fs.readFileSync(path.join(root,"web/assembly-catalog.template.html"),"utf8");
  const ids = [...template.matchAll(/\bid="([^"]+)"/g)].map(match=>match[1]);
  assert.equal(ids.length,new Set(ids).size);
  for (const match of source.matchAll(/\$\("([^"]+)"\)/g)) assert.ok(ids.includes(match[1]),match[1]);
  for (const marker of ["__CATALOG_CSS__","__CATALOG_JS__","__CATALOG_DATA__"]) assert.equal(template.split(marker).length-1,1);
  assert.doesNotMatch(source,/\.innerHTML\b|\beval\s*\(/);
  assert.doesNotMatch(template,/<script[^>]*\bsrc=/i);
});
