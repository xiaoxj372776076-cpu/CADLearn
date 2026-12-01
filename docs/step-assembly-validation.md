# STEP / OBJ Catalog Validation

Verified locally on 2026-12-01. This page records source-format and website
checks, not manufacturing-process certification.

- Download receipt: 600 source projects, 6,846 original STEP files including
  total models and independent bodies. Installed JSON/PNG/STEP member hashes
  are checked by the catalog builder.
- Metadata: 240 component-tree projects, 360 multi-body designs, 6,246 body
  STEP files covering all source body references. All/visible geometry
  instances and unknown manufacturing BOM quantities are separate.
- CAD audit: all 600 total-model files read, 593 valid B-Reps, seven invalid
  B-Reps retained with warnings. No proof for every independent body import,
  exact part-to-assembly matching or physically executable assembly order.
- Unified index: 610 STEP and 561 OBJ rows, including five IKEA product
  classes rather than six geometry versions. Cross-source geometric/product
  uniqueness is not certified.
- Python regression: 796 tests successful, one skipped, using the repository
  Python 3.12 environment. Standard-library-only helper checks also pass.
- Node.js regression: 144 tests pass, including format filtering, CAD error
  separation, safe source URLs, template targets and existing viewer tests.
- Browser: the STEP component-tree filter returns 240 records; OBJ returns
  561 without relabeling source meshes. CAD error filtering returns seven.
  The 53078 example shows the original total-model PNG, 26 independent STEP
  definitions, 37 body instances, 35 component instances and no certified
  assembly procedure.
- Browser: the main atlas links to the new format catalog and shows the
  source-format/counting boundaries. The narrow in-app viewport has no
  horizontal overflow in the inspected model/count/part sections.
- HTTP: the running local service returns 200 for the catalog. Startup and
  source downloads remain separate; no runtime remote CAD API is needed.

Saved [browser screenshot](../reports/assembly-catalog-preview.jpg).
The picture is a publisher-original PNG, not a locally validated STEP render.
The license remains restricted to non-commercial research; no public
publication, creator identification or remote Git upload is performed.

Recheck with `make assembly-catalog-check`, `make assembly-catalog-ui-check`,
`make site-check`, and after committing the complete intended snapshot,
`make clone-check`. The latter now checks the new catalog and downloads
sample total/body originals through an isolated temporary local server.
