---
name: cad-step-recovery
description: "从 STEP 几何恢复独立、可编辑的 CadQuery 程序，做几何评价并生成带真实行号代码的原件/重建件 HTML 对照。用于未知原始代码的 STEP 恢复与可视化学习实验，不用于单纯下载素材或把参考模型原样转存。"
---

# STEP Geometry Recovery

Recover an explainable construction, not a claim about the unique original CAD
feature history. Keep the user's requested samples, local/hosted destination,
and authorization scope unchanged.

## Input Boundary

- Use the requested STEP files and measurements derived from their geometry.
  Keep source programs, hidden parameters, labels that expose the construction,
  and earlier reconstructions out of the recovery context when unknown-code
  simulation is requested.
- Before unknown-code recovery, do not proactively load completed case reports,
  experiment lesson registries, or sample labels that reveal the target answer.
  If reusable tooling mixes in case-specific answers, isolate that content and
  record any exposure; do not replace this narrow fix with a blanket tool ban.
- If the coordinating context has seen original code, delegate reconstruction
  to a fresh context with only geometry inputs where possible. Describe the
  result as context-isolated simulation, not secure or strict double-blindness.
  If original-code content reaches a reconstructor, record the contamination
  rather than silently claiming blindness.
- Reuse already acquired inputs when appropriate. A local experiment does not
  authorize new scraping, publishing, repository pushes, or model training.
  Record source URLs, revision, acquisition method, and license evidence; a
  dataset-card declaration is not a completed rights review.

## Recover and Freeze

1. Inspect units, root shape type, solids/shells, closure, validity, exact bounds,
   and analytic faces/edges before deriving dimensions. Read
   [geometry-and-metrics.md](references/geometry-and-metrics.md) when inspecting
   non-solid inputs, assemblies, curved profiles, or choosing evaluation metrics.
2. Infer a small editable construction from measured planes, cylinders, circles,
   symmetry, sections, and feature relationships. Preserve real disconnected or
   point-touching components. Do not invent absent threads, pins, or mechanisms
   from a part name or a standards label.
3. The builder must construct its shape without runtime STEP/STL/BREP imports,
   complete serialized geometry, external reference files, or another recovery
   program. Measured dimensions and a sampled one-feature profile are allowed;
   state the profile source, sampling accuracy, repetition rule, and limitations.
4. Keep geometry observations, inferred parameters, and assumptions separate.
   Preserve defective reference inputs and give them a truthful evaluation mode
   instead of silently replacing samples or repairing originals in place.
5. Freeze the full program and hash its bytes before final evaluation. Record
   input hashes, tool versions, and evaluation configuration. Later edits require
   a new frozen program and corresponding evaluation, not relabeling old results.

Geometry measurements and development comparisons are part of STEP recovery.
Do not describe them as a hidden test set. Distinguish development diagnostics
from the final frozen-program evaluation.

## Evaluate and Present

- Execute the frozen builder independently; export and reimport its STEP before
  comparison and rendering. Verify that displayed source code, output STEP, and
  evaluation hashes refer to the same run.
- Only valid positive-volume solids support material-volume claims. No solids
  means volume/solid IoU is not applicable, not zero. Distinguish component-volume
  sums from an assembly material union. Handle Boolean failures as failures or
  explicitly approximate fallbacks, not zero intersection evidence.
- Use the same recorded pose for bounds, surface, and overlap metrics. Prefer
  native coordinates; if registration is needed, label rigid rotation/translation
  and prohibit scale fitting and reflections that hide errors.
- State whether surface queries target sampled points or the opposite B-rep.
  A kernel distance at selected vertices can be accurate for those queries while
  still not bounding the complete surface or being area-weighted. Do not label
  every surface-sampling method as sparse-cloud nearest-neighbor distance.
- Render each original STEP and its own generated/reimported STEP with a shared
  camera and scale. Do not use source-dataset thumbnails or reuse one asset in
  both columns. Interactive 3D supplements a reliable static rendering fallback.
- Present every requested sample, its full numbered program, actual line count,
  comparison metrics, status, and limitations. Read
  [report-and-records.md](references/report-and-records.md) for record structure,
  safe HTML embedding, offline delivery, and browser verification.
- Keep conclusions scoped: successful execution, valid geometry, surface match,
  material overlap, and manufacturing readiness are separate assertions. A close
  synthetic example is not evidence of real-product or manufacturing fidelity.

## Finish

Return usable paths/URLs to the report and code, summarize solid versus
surface-only or failed results, and state verification gaps. Update reusable
experience only from demonstrated behavior; do not turn one dataset's defect,
one part's representation, or the current sample count into a universal rule.
