# Real STEP Collection and Format Catalog

This local research portion contains publisher-original STEP files from
[Fusion 360 Gallery Assembly a1.0.0](https://github.com/AutodeskAILab/Fusion360GalleryDataset).
It is not the complete upstream dataset and is not converted from OBJ.
Acquired on 2026-12-01 from the fixed publisher archive
`assembly/a1.0.0/a1.0.0_04.7z`.

Website and regression checks are recorded in
[step-assembly-validation.md](step-assembly-validation.md).

## Actual Acquired Content

[`collection.json`](../datasets/step-assemblies-gallery/collection.json)
records **600 source projects**, one configuration per project,
**600 total-model STEP files**, **6,246 independent body STEP files**,
JSON metadata and original PNG previews. There are 14,292 retained source
files, totaling 1,558,459,801 bytes. Each retains its archive path, source
archive SHA-256, exact bytes and local SHA-256.

These 600 projects must not all be called hierarchical assemblies:

- 240 have an occurrence/component tree in the released JSON.
- 360 are single-root multi-body designs without component occurrences.
- All 600 have complete body-to-STEP filename coverage against their JSON.
- 6,892 geometric body instances are counted across the complete metadata.
  Definitions, repeated instances, visible instances and manufacturing BOM
  parts are not interchangeable. Manufacturing BOM counts remain unknown.
- 72 source `properties.body_count` values differ from the count of all
  root/occurrence body references. Visibility-aware counts are shown too;
  discrepancies are preserved rather than silently correcting the publisher.

The OCCT audit reads the **600 total-model STEP files**, with millimeter
reader units, and checks transferred faces, solids, surface types and B-Rep
validity. All 600 read successfully; seven fail B-Rep validity. The initial
90-second timeout on one case succeeded with a 180-second retry budget.
It does not independently read all 6,246 body STEP files, prove exact
body-to-total-model alignment, validate fits, or certify production assembly.
See [`brep-audit.json`](../datasets/step-assemblies-gallery/brep-audit.json).

## Selection and Integrity

`collect_gallery_step.py` fixes the URL, archive size and multipart ETag.
Explicit downloads require HTTP 206, exact range/length, identity encoding
and unchanged ETag. Network traffic is bounded at twice the expected archive
size, with at most three attempts per range.

The full archive is 1,202,111,575 bytes. Its locally computed SHA-256 is
`308b2456c98f25da7fa3998805985674a5498c4e1822c205846aef88a8fb75d7`.
This is not an authenticated publisher checksum: no publisher SHA-256 or MD5
was independently verified, and a multipart ETag is not whole-file MD5.

Each selected group has a total STEP, at least two body STEP files and one
JSON. Body files are limited to 60, members to 64 MiB, per-case content to
64 MiB and installed content to 3 GiB. Stable SHA-256 ordering selects one
configuration per numeric source project. This is a bounded research
selection, not uniform sampling, cross-domain certification or exact
geometric duplicate detection.

The libarchive reader rejects traversal, links, special files, duplicate or
case-colliding names and unexpected expansion. Only STEP, JSON and PNG are
installed. Different existing originals are never overwritten. No publisher
executable or serialized Python object is executed.

## Format and Procedure Labels

The [format catalog](../reports/assembly-catalog.html) and
[CSV](../datasets/assembly-format-catalog.csv) separate:

| Source | Source geometry | Procedure evidence |
| --- | --- | --- |
| 600 newly acquired Gallery projects | STEP / B-Rep | Final poses, hierarchy, optional joints/contacts; no published assembly procedure |
| Previous 10 public STEP references | STEP / B-Rep | Local exploded/reassembly display demo; not certified insertion paths |
| 556 accepted AssemblyBench assemblies | OBJ / normalized mesh | Publisher research-generated order/trajectories; not factory instructions |
| 5 IKEA product classes / 6 versions | OBJ / mesh archive | Original PDF manual; no machine trajectories; product classes are catalog rows |

There are 610 STEP rows and 561 OBJ rows. This is a source/project index,
**not proof of 1,171 unique manufactured products**. Acceptance/counting rules
differ between sources; cross-source exact geometric deduplication is not
performed. User-supplied private industrial/hydraulic packages remain
separate, with STEP/native/mesh formats in their existing reviews, not
relabeled OBJ or counted as public downloads.

Joint timeline indices are CAD joint-creation indices, not manufacturing
order. Contact labels and hierarchy do not establish collision-free
insertion, gravity stability, grasp feasibility or tool access. No new STEP
case has a locally verified executable process. See the publisher's
[format documentation](https://github.com/AutodeskAILab/Fusion360GalleryDataset/blob/master/docs/assembly.md).

## Reproduction

Originals, receipts, audit, license, CSV, JSON and HTML travel together in the
repository snapshot. Runtime uses the standard-library HTTP server and
repository-relative images/links. It needs neither 7z/range caches nor a
remote download, CadQuery or libarchive. Total/body PNGs are original
publisher previews, not independently validated STEP renders; the page says
so. Uncommitted additions do not travel in a clone of the old HEAD.

```bash
make assembly-catalog
make assembly-catalog-check
make assembly-catalog-ui-check
make serve
```

Research re-audit needs the locked repository Python 3.12/OCP environment:

```bash
make step-audit
```

Acquisition is opt-in, never part of serving:

```bash
.venv/bin/python tools/collect_gallery_step.py --download --inspect --extract --limit 600
```

macOS has libarchive; Linux extraction needs a system libarchive installation.
Caches stay in ignored `.local/gallery-step/`. Source/template changes need
a new checked catalog and intentional `make snapshot-refresh`.

## License Boundary

Retain the original [Autodesk license](../datasets/step-assemblies-gallery/LICENSE.md).
This portion is restricted to non-commercial research. The whole dataset
must not be redistributed. Permitted portions must retain the required
attribution, downstream restrictions and protections. Public hosting,
commercial use and training approval are not inferred from public download.
Do not associate models with identifiable creators. These terms are distinct
from local executable code, AssemblyBench annotations and IKEA geometry/PDFs.
