# CADLearn Working Rules

This repository is a local CAD learning notebook and reproducible experiment.
Do not configure a remote or publish its assets unless the user requests it.
Keep the parent workspace's original files unchanged.

## STEP recovery experiment

- Reconstructors may inspect only the selected STEP geometry and geometry-only
  measurements. Do not read `reverse_eng/selections.json`, earlier sample code,
  source-program archives, or the parent conversation's original program text.
- Write editable CadQuery programs. The builder must not import STEP, STL, BREP,
  serialized shapes, or call another reconstruction at runtime.
- Extracted geometric dimensions and reusable analytic profiles are allowed.
  Explain when a measured spline profile is used instead of an analytic model.
- Freeze and hash the reconstruction program before evaluation. Evaluation can
  read both STEP files; building cannot read the reference.
- Report geometric error, model validity, uncertainty, and failure separately.
  Geometry equivalence does not recover a unique original feature history.
- Public access is not proof of training or redistribution permission. Keep
  source URLs, license evidence, and provenance gaps visible.

## Implementation

Use `apply_patch` for manual source edits. Generated experiment outputs may be
written by the checked-in pipeline. Keep network actions explicit and bounded.
Normal commands must not depend on the parent workspace or its virtual
environment. Serve the checked-in site with the Python standard library; use
this repository's `.venv` and locked dependencies for research rebuilds. Keep
the hash-bound offline archive restoration and snapshot checks reproducible.
Do not commit virtual environments, caches, secrets, or unrelated files.
