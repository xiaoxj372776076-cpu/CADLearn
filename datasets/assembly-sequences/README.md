# AssemblyBench Source-Trajectory Research Subset

This directory contains a bounded, local non-commercial research subset of
[AssemblyBench v1, fixed Zenodo record 19742725](https://zenodo.org/records/19742725).
The publisher describes 2,789 synthetic industrial assemblies with 2-20
independent part meshes per assembly. CADLearn selects 560 source IDs using
deterministic part-count strata as a safety margin for a minimum target of
500 accepted assemblies. **Selected, downloaded and accepted counts are
different quantities.** Read the generated receipts and index for actual
counts; do not advertise all 560 selected IDs as successfully validated.

The 2026-12-01 snapshot has **557 acquisition-complete assemblies and 556
accepted assemblies containing 6,132 independent OBJ part instances**. Its
[accepted index](../../reports/assembly-sequences/index.json) and
[audit](audit.json) record one source-pose inconsistency (`ab-1989`) excluded
and zero equal-final-mesh-fingerprint exclusions. These are snapshot results,
not semantic uniqueness or local physical-execution certification.

The three incomplete downloads (`ab-1911`, `ab-627` and `ab-5317`) are retained
only in the ignored `.local/assemblybench/incomplete-originals/` cache. Their
failure records remain in `collection.json`; their 27 downloaded OBJ files
belong to incomplete assembly acquisitions, not versioned source assemblies,
and are not included in the accepted count.

The displayed assembled object is a composition of the released independent
OBJ meshes at their released trajectory terminal poses. It is **not** an
independently published STEP assembly, exact B-Rep reconstruction, recovered
native feature tree or verified manufacturer BOM. Physical dimensions are
unknown because the release uses normalized geometry and poses.

## Process and Count Meaning

- `part_instance_count` counts released part IDs matched one-to-one with
  independent `objs_normalized/<part_id>.obj` files. It does not count OBJ
  groups, connected components or factory-level subcomponents.
- `distinct_part_definition_count` is `null`: neither repeated semantic names,
  similar bounding boxes nor file/mesh hashes certify engineering definitions.
- `sequence_kind` is `research_generated_trajectory`. The publisher's planning
  pipeline generates assembly trajectories; these are not original factory
  process sheets or recorded manufacturing execution.
- `manual.json` contains publisher-generated instruction annotations. A
  specific instruction-generating LLM is not established by the local
  receipt. The documented Qwen text-embedding model must not be mistaken for
  the model that generated the instructions.
- The browser interpolates the source keyframes for visualization. Uniform
  display timing is not an original timestamp, cycle time or robot command.
- `local_physics_verified` is `false`: file/pose consistency checks are not
  collision, stability, tool-access, tolerance or fabrication validation.
- Part-count stratification improves complexity coverage, not industry/domain
  diversity. The generated `domain` field remains `null`; furniture/appliance/
  mechanical categories advertised upstream are not locally audited labels.

The known source conflict `ab-1989` has disagreeing cumulative and trajectory
terminal poses. The builder isolates such cases in `audit.json` under
`excluded_invalid`; it does not silently move a part, rewrite its source
poses or count the inconsistent case as accepted. Isolation is logical
exclusion from the accepted report, not deletion of the original files.

## Files and Derived Outputs

```text
datasets/assembly-sequences/
  collection.json                  Acquisition receipt and retry history
  evidence/evidence.json           Provenance/hashes for upstream documents
  evidence/*                      Original descriptions and license notices
  originals/ab-<source-id>/
    objs_normalized/<part-id>.obj  Independent released part meshes
    order.json                    Released part order
    motions.json                  Released per-part keyframe trajectories
    poses.json                    Released cumulative assembly states
    manual.json                   Generated instruction annotations
    part_names.json               Released part-label mapping
    meta.json                     Released similarity metadata
  audit.json                      Generated acceptance/exclusion audit
  assemblies.csv                  Generated source/count manifest
  reviews/ab-<id>-<hash>.json       Generated per-assembly provenance review

reports/assembly-sequences.html    Generated interactive collection report
reports/assembly-sequences/
  index.json                      Generated accepted-case index and summary
  scenes/*.json.gz                Content-addressed mesh/trajectory scenes
  thumbnails/*.svg                Sampled final-pose mesh thumbnails
```

The six JSON files and independent OBJ files are the essential source subset.
Model checkpoints, executable scripts, serialized embeddings, point clouds,
original rendered image folders and the complete upstream ZIP are not installed
by this collector. Small intervening archive bytes can be read when nearby
essential members share a bounded HTTP range; those bytes are not extracted
as assets or counted as downloaded assemblies.

Actual acquisition and acceptance statistics can be read without rebuilding:

```bash
python3 -c "import json; print(json.load(open('datasets/assembly-sequences/collection.json'))['summary'])"
python3 -c "import json; print(json.load(open('reports/assembly-sequences/index.json'))['summary'])"
```

The first reports downloaded-complete cases before downstream geometry and
pose validation. The second reports accepted cases after validation and
final-mesh fingerprint filtering. `assemblies.csv` lists the source URL and
independent part count of each accepted assembly; `audit.json` records invalid
and duplicate exclusions rather than hiding them.

## Offline Reproduction

Run from the CADLearn repository root. The source-trajectory builder and the
static server use Python's standard library, not upstream AssemblyBench code,
Blender, CadQuery or a network API. For an already checked-in snapshot:

```bash
python3 tools/build_assembly_sequences.py --check --minimum 500 --progress
python3 -m http.server 8765 --bind 127.0.0.1
```

Open [the local report](http://127.0.0.1:8765/reports/assembly-sequences.html).
Use HTTP, not `file://`, so the browser can fetch its local compressed scenes.
The checked-in originals, evidence, generated scenes and report are sufficient;
`.local/assemblybench` range caches and the original Downloads directory are
not required for offline viewing or validation.

To rebuild the derived snapshot after an intentional source/template change:

```bash
python3 tools/build_assembly_sequences.py --minimum 500 --progress
```

The builder verifies the source receipt, per-file bytes/SHA-256, part coverage,
trajectory/cumulative poses and generated scene budgets before writing the
report. Existing changed content-addressed artifacts are not overwritten.
The read-only `--check` operation binds generated content to the original
sources and accepts recorded gzip encodings with the same validated content
across zlib versions. A successful check is still not physical certification.

## Explicit Network Acquisition

Acquisition is separate from serving or rebuilding and requires explicit
public-network authorization. These commands are not offline dry runs:

```bash
python3 tools/collect_assemblybench.py --download --index-only --count 560
python3 tools/collect_assemblybench.py --download --count 560 --workers 4 --max-total-bytes 1073741824
```

If this collector already owns `collection.json`, use `--resume` only when
intentionally verifying/retrying acquisition. A resume updates the acquisition
receipt and history, so its bound derived snapshot must subsequently be
rebuilt. It does not authorize replacing original files with different bytes.

The ZIP tail/central directory and HTTP ranges are source-pinned. Responses
must be `206` with the exact `Content-Range`, total archive size, byte length
and identity encoding. Ranges have SHA-256-bound local cache receipts; members
have verified local ZIP headers, decompressed lengths and CRC-32, with their
SHA-256 recorded in `collection.json`. Requests, retries, expansion and
per-member sizes are bounded; path traversal, symlinks, encryption and
unsupported compression are rejected. A server ignoring Range does not cause
a fallback download of the entire archive.

The publisher's whole ZIP is 4,304,483,731 bytes with MD5
`9b79eb2f87d0e9e6704ec97e81d2ecf6`. **The whole-archive MD5 has not been locally
verified**, because the entire ZIP was not acquired. Member CRC/SHA checks and
central-directory hashes must not be promoted to a complete-archive digest
verification or to an authenticated publisher signature.

## Rights and Attribution

Retain the notices in `evidence/` and all downstream conditions. New
AssemblyBench annotations/modifications are CC-BY-SA-4.0; inherited material
retains its Assemble-Them-All MIT notices **and** the underlying Fusion 360
Gallery non-commercial-research restrictions. The upstream AssemblyBench
code is AGPL-3.0-or-later. Selected original source excerpts are retained as
read-only provenance text with their notices; they are not imported, executed
or incorporated into the local executable implementation. No single
permissive code license clears the entire geometry corpus.

The entire underlying dataset must not be redistributed. A permitted portion
or modification must be identified as such, attributed and restricted for
downstream non-commercial research under the applicable terms. This local
subset is not a blanket commercial, public-hosting or model-training approval.
Do not attempt to identify original creators. Direct users to the official
source for the full dataset, rather than rehosting it.

See [the collection strategy](../../docs/assembly-sequence-collection-strategy.md),
[source survey](../../docs/assembly-sequence-source-survey.md) and
[separate original-manufacturer manual collection](../assembly-sequences-author-manuals/README.md).
