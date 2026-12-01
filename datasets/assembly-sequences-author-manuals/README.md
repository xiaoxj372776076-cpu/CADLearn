# Manufacturer Manual Evidence: IKEA

This is a separate, bounded collection of manufacturer-authored assembly
manuals and the matching source geometry. It is **not** the trajectory corpus
and is not included in the AssemblyBench 500-target count.

`catalog.json` is an offline, reviewed download plan, not evidence that files
have been acquired. It contains five product types and six geometry versions:
LACK, two different EKET cabinets, BEKVAM and DALFRED. The two BEKVAM market
versions are retained under one product; they are not counted as two products.

## Reproduce Acquisition

Run from the CADLearn repository. The tool needs only Python's standard
library; it does not load CAD packages or execute upstream scripts.

```bash
python3 tools/collect_ikea_evidence.py
python3 tools/collect_ikea_evidence.py --only lack-30449908
```

Both commands are dry runs: no network request, new directories, downloaded
files or collection receipt. The complete plan requests twelve source files
at official commit `2c3f453a7ed7e3a056939ecca6a888ccfaf5695c`, with a total
47,884,313 bytes: 37,209,854 bytes of OBJ ZIPs and 10,674,459 bytes of PDFs.

Explicitly enable public network downloads after reviewing the plan:

```bash
python3 tools/collect_ikea_evidence.py --download --only lack-30449908
python3 tools/collect_ikea_evidence.py --download
```

The aggregate source-file download hard limit is 64 MiB and cannot be raised.
The separate OBJ extraction hard limit is 512 MiB across all versions in a
run, with at most 4,096 members per archive. `--max-download-bytes` and
`--max-extracted-bytes` can only tighten those limits. This separation prevents
compressed ZIP size from being mistaken for uncompressed memory/disk cost.

For every source file, validate exact byte length and its pinned Git blob
SHA-1, then record SHA-256. Reject unexpected URLs, redirects, content
encodings and file signatures. All versions are staged and checked before
installation. Existing original files are hash-checked and never overwritten
with different bytes.

ZIP processing rejects traversal, absolute paths, control characters,
symlinks, special files, encryption and normalized/case-colliding members.
Only `.obj` members are extracted. Each extracted member has its ZIP CRC
checked, bounded geometry parsing, byte count and SHA-256 recorded. Material,
texture and other archive members remain in the untouched original ZIP; they
are not executed or followed as external resources.

## Output and Schema

After successful acquisition:

```text
collection.json
originals/<product-id>/<version-id>/<original-archive-name>.zip
originals/<product-id>/<version-id>/<original-manual-name>.pdf
originals/<product-id>/<version-id>/obj/<original-OBJ-member-path>
```

`collection.json` records each product and version, source URLs and commit,
original-file byte/hash evidence, OBJ archive member path/CRC/hash, manual
revision and process kind. The process kind is `author_manual`: a PDF diagram
sequence, not a machine trajectory, collision-validated insertion plan, or
certification of factory execution.

Count fields are deliberately separate:

- `publisher_obj_files`: actual extracted independent OBJ files.
- `obj_object_definitions` and `obj_group_definitions`: actual OBJ `o` and `g`
  geometry labels, not manufacturing part counts.
- `part_instances` and `unique_part_definitions`: `null` until a reviewer maps
  geometry to the manual/BOM and establishes the counting convention.

The publisher says interacting assembly parts are included. That does not
allow the collector to equate every mesh group or connected component with
one part. GLB is not downloaded by this small collector; OBJ units are
millimeters according to the source README.
Measured coordinate extents appear meter-scaled, however, so physical units
remain unverified. Do not rescale for engineering use from the README claim
alone; see [the model/manual audit](../../docs/ikea-assembly-manual-audit.md).

## Provenance and Rights

[Official source](https://github.com/IKEA/IKEA3DAssemblyDataset) and
[fixed-commit license](https://github.com/IKEA/IKEA3DAssemblyDataset/blob/2c3f453a7ed7e3a056939ecca6a888ccfaf5695c/LICENSE.md).
Inter IKEA Systems B.V. licenses the explicitly listed 3D modeling data under
CC-BY-NC-SA-4.0 for non-commercial research. Retain attribution and downstream
conditions. The catalog does not establish a separate copyright grant for
the PDFs or product designs; PDF reuse permission remains an explicit gap.
Do not publicly upload this collection or treat access as commercial/training
permission without reviewing all applicable terms.

The PDFs are original manufacturer instructions at fixed revisions. Later
product or market variations may have different geometry and procedures.
The linked IKEAObjectStateDataset is currently a placeholder and has not
provided videos or RGB-D poses through this acquisition route.

See [the source survey](../../docs/assembly-sequence-source-survey.md) for
candidate comparisons and the distinction between products and video runs.
