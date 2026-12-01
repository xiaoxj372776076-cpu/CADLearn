# Assembly Sequence Collection Strategy

This strategy describes the reproducible local collection and acceptance
policy, not a declaration that a selection target has already been reached.
The acquisition receipt is
[`datasets/assembly-sequences/collection.json`](../datasets/assembly-sequences/collection.json);
the current accepted inventory is generated at
[`reports/assembly-sequences/index.json`](../reports/assembly-sequences/index.json).
Use those files for actual counts after the build finishes.

## Objective and Evidence Levels

The target is at least 500 complete, nonduplicate accepted assemblies with
independent part assets, visible final composition and source assembly-process
evidence. Do not satisfy it by counting parts, video frames, joints, alternative
orders, repeated file exports, download plans or failed acquisitions.

Three evidence levels must stay separate:

- `research_generated_trajectory`: publisher-planned normalized mesh
  trajectories and generated instruction annotations, used by the large
  AssemblyBench subset.
- `author_manual`: original manufacturer PDF diagram instructions, used by the
  small, separately audited IKEA collection. A PDF is not a machine trajectory
  or observed factory execution.
- Recorded or locally physics-validated execution: requires its own verified
  video, trajectory, collision/stability/tool-access results and provenance.
  Neither of the first two evidence levels establishes this level.

For native engineering CAD, STEP/B-Rep geometry plus final occurrence poses,
mates or a hierarchy still does not establish an executable manufacturing
procedure. The current large subset is explicitly OBJ research data, not a
claim that 500 original STEP assemblies with factory work instructions were
obtained. Source formats and uncertainty remain visible in the report.

## Fixed Source and Stratified Selection

The large subset uses
[AssemblyBench v1, Zenodo record 19742725](https://zenodo.org/records/19742725),
not the moving concept/latest-version endpoint. Its original archive is
`AssemblyBench.zip`, 4,304,483,731 bytes, published MD5
`9b79eb2f87d0e9e6704ec97e81d2ecf6`. The archive description's older 2.3 GB claim
does not replace the observed file-table size.

The reviewed ZIP central directory contains 600,372 archive members and
provides 2,789 eligible assembly IDs with the six required JSON files and
2-20 independent normalized OBJ files per ID. Its pinned byte range is
offset 4,215,570,580, length 88,913,053, SHA-256
`3e95ab71b76f84e4c156b4de93d6063b06e60e26a57d950f5f6e6b4d4807643a`.
This inventory establishes eligible archive content, not successful downloaded
or accepted content.

Select 560 distinct publisher IDs as headroom for the 500 acceptance target.
The collector partitions IDs by independent OBJ count from 2 through 20,
uses a stable SHA-256 ordering seeded with `CADLearn AssemblyBench v1`, and
round-robins the part-count buckets. The policy and selected IDs are stored in
`collection.json` under `selection`. The method is deterministic for the
fixed directory; it is not uniform random sampling of the full corpus.

Part-count coverage is a complexity heuristic, not a verified domain taxonomy.
The publisher mentions industrial objects including furniture, appliances and
mechanical components, but the local index uses `domain: null`. Do not infer
an industry from a generated part name, thumbnail appearance or source ID and
claim audited cross-domain coverage. Add semantic categories only after a
separate evidence-backed annotation and duplicate review.

## What Is Retained

Each selected assembly's essential subset is:

- `objs_normalized/<part_id>.obj`: independent source part meshes.
- `order.json`: released ordered part IDs.
- `motions.json`: released per-part poses `[tx, ty, tz, qw, qx, qy, qz]`.
- `poses.json`: released cumulative assembled poses by stage and view.
- `manual.json`: publisher-generated instruction annotations in step order.
- `part_names.json` and `meta.json`: released semantic labels and similarity
  metadata, not certified manufacturer part definitions.

Only these source members are installed, byte-for-byte. The collector does
not execute upstream programs, load pickle/PyTorch objects, retrieve model
checkpoints, import material resources, or download the entire ZIP. Essential
nearby members may share a bounded range, but intervening bytes are not
extracted or counted. Original image/point-cloud/embedding folders are not
needed for the locally generated mesh viewer.

The publisher's generation description, original archive README, source
normalization/order text and layered license notices are preserved in
`datasets/assembly-sequences/evidence/`, with URLs, revisions, byte counts and
SHA-256 in `evidence.json`. Evidence is read as data, not run as instructions.
The associated AssemblyBench repository revision is
`a1ed6b8b70b963fc582744ae06eaad4de5633cfa`.

The locally preserved generation documentation establishes generated
instruction annotations, not original manufacturer authorship. It does not
identify a certified instruction-generating LLM model. Its embedding model
reference is an embedding stage, not proof of which model authored the text.
Additional annotation-pipeline evidence should be recorded before assigning
more specific LLM provenance.

## Acquisition and Integrity Boundary

Network acquisition is explicit and budgeted. `collect_assemblybench.py`
requires `--download`; its `--index-only` mode is still a network action.
Use at most four workers, respect the shared request delay and server backoff,
and forecast the range transfer before materializing the selected members.
Requests and retries consume the total network-byte budget.

The integrity chain separates the following checks:

- Fixed record URL, expected archive size, reviewed ZIP tail and central
  directory hashes bind the selection to the inspected release.
- HTTP ranges require `206`, exact `Content-Range` and `Content-Length`,
  identity encoding and the expected host. Truncated, extra or full-archive
  responses are not accepted as valid ranges.
- Range caches bind offset/length and archive identity to their local SHA-256.
  These caches are disposable acquisition helpers, not required deployment
  assets.
- ZIP extraction checks local header/name/method against the directory, bounds
  decompression, verifies member length and CRC-32, rejects unsafe members and
  records each installed member's SHA-256 and archive offset.
- Existing original bytes are hash/CRC checked and not overwritten with
  different content. `--resume` retains earlier acquisition history; complete
  current cases, failed attempts and the requested selection stay separate.
- The downstream builder rechecks installed bytes/SHA-256 against the
  acquisition receipt before deriving scenes, reviews and the accepted index.

The whole upstream archive was not downloaded, so its publisher MD5 is
**recorded but not locally verified**. Per-member CRC, self-recorded SHA-256 and
central-directory hashes cannot prove the MD5 of unread archive bytes and are
not an authenticated publisher signature. Do not claim full-archive integrity
or full-dataset completeness from the range subset.

## Acceptance and Quarantine

The builder requires unique assembly/source IDs and checks each case's source
part IDs, declared part files and all six JSON roles. OBJ vertices/faces and
JSON numbers must be finite, indexed correctly and within explicit display
budgets. Poses must have near-unit WXYZ quaternions. The part order must match
the files one-to-one, cumulative stages must cover the correct order prefixes,
instructions must refer to the correct assembly/part/step, and a non-static
source trajectory must exist.

Every cumulative-stage pose is compared with that part's released trajectory
terminal pose. The known source-error example `ab-1989` fails this consistency
requirement. It belongs in `audit.json` under `excluded_invalid`, with the
source pose mismatch diagnostics; its original conflicting files remain
unchanged. Quarantine means exclusion from the accepted report, not repair,
deletion or a declaration that the source part is physically invalid.

After structural validation, the builder fingerprints final-pose original
triangle geometry. It ignores IDs, OBJ comments and vertex numbering, sorts
the canonical triangle data, and quantizes coordinates to 1e-6 normalized
source units. Equal fingerprints are excluded as duplicate final meshes.
This is not invariant under arbitrary remeshing or global rigid alignment,
and quantization is an approximation. It does **not** prove semantic product
uniqueness, exact B-Rep equivalence, distinct engineering part definitions,
original feature trees or correspondence to a real manufactured assembly.

`part_instance_count` therefore means released independent OBJ instances,
not factory BOM pieces. `distinct_part_definition_count` remains `null`.
`distinct_mesh_sha256_count` is a file-hash count, not a substitute definition
count. Invalid cases and equal-fingerprint cases are recorded separately in
the audit and are not added to accepted totals.

The acceptance gate is a source-consistency and display check. It does not run
collision simulation, stable-grasp analysis, tool reachability, contact/fit
checks, tolerance analysis or robot/worker execution. The source's claim of
physically plausible planned trajectories remains a publisher claim;
`local_physics_verified` stays `false`.

## Reproducible Report and Statistics

The report renders the final composition from the independent OBJ meshes at
their released terminal poses and replays the released per-part keyframes.
Source units are `source_normalized`, not certified mm/m dimensions. Display
interpolation is uniformly timed because source timestamps are not supplied;
it must not be labeled a recorded video or production cycle-time estimate.
SVG thumbnails sample at most 2,400 terminal-pose triangles; the interactive
scene retains all nondegenerate source triangles within the display budget.

Content-addressed scene gzip files, review JSON and SVG thumbnails are bound
to original-file SHA-256 and a source-bundle hash. The collection also exports
`assemblies.csv`, `audit.json`, `reports/assembly-sequences/index.json` and the
static HTML report. Build and validation use local Python standard-library
code only; source data must not depend on a previous Downloads path, another
workspace's virtual environment or a live remote API.

Run from CADLearn after the accepted snapshot has been generated:

```bash
python3 tools/build_assembly_sequences.py --check --minimum 500 --progress
python3 -c "import json; print(json.load(open('reports/assembly-sequences/index.json'))['summary'])"
```

The index summary supplies accepted assembly count, total independent part
instances and process/physics evidence counts. Read `collection.json` for
acquisition-complete counts; read the audit for rejected or duplicate cases.
Do not copy a download-progress count into the final accepted summary. A
changed receipt or template requires a new verified build; successful offline
`--check` binds the generated snapshot to those local sources without network
downloads or rewriting them.

## License and Publication Policy

AssemblyBench new annotations/modifications use CC-BY-SA-4.0. Inherited
Assemble-Them-All material retains MIT notices, while its underlying Fusion
360 Gallery geometry is restricted to non-commercial research. Upstream
AssemblyBench executable code has AGPL-3.0-or-later terms. Selected source
excerpts are retained only as original read-only evidence text with notices;
they are not imported, executed or incorporated into the local executable
implementation. Keep each license layer visible rather than relabeling all
assets under the local repository's code license.

The complete underlying dataset must not be made available to others. A
permitted research portion/modification must be identified as a subset,
retain attribution/notices and carry the applicable non-commercial,
ShareAlike and downstream protections. Public hosting, commercial use or
training approval is not inferred merely from public download access. Do not
try to associate models with identifiable original creators.

For the full upstream corpus, link to the official download rather than
rehosting it. Treat any public release of the local subset as a separate
license/attribution review, not an automatic consequence of building a local
website. The
[IKEA original-manufacturer manual subset](../datasets/assembly-sequences-author-manuals/README.md)
has a different evidence type and its own geometry/PDF rights audit; do not
merge its versions, diagrams or counts into the large generated-trajectory
target without an explicit unified counting policy.
