# Public Assembly Sequence Source Survey

Checked on 2026-12-01. This document records source research, not a downloaded
corpus receipt. None of the candidate counts below is added to CADLearn's
acquired assembly count merely because a source advertises that count.

## Counting and Evidence Rules

- Count independent products/assemblies, not video runs, frames, joints, parts,
  construction steps, alternative trajectories, or duplicate exports.
- Record part instances separately from unique part definitions and supplier
  part files. A connected solid, B-Rep body, mesh object, or hierarchy node is
  not automatically a manufacturing part.
- A source-provided sequence may be human-authored, manually annotated, or
  algorithmically generated. Keep those labels separate.
- A mating graph, assembly hierarchy, final pose, or joint-creation timeline
  does not establish a physically executable manufacturing procedure.
- Mesh formats are useful assembly evidence but must not be advertised as
  STEP/B-Rep engineering data. Final poses do not encode insertion paths.
- Retain upstream licenses. A code repository license or newly added
  annotation license does not replace the license on the original geometry,
  manuals, or videos.

## Source Summary

| Source | Advertised/verified scale | Geometry and process evidence | Suitability |
| --- | --- | --- | --- |
| [AssemblyBench](https://zenodo.org/records/19742725) | Publisher reports 2,789 assemblies, 2-20 parts/steps each | Synthetic industrial objects, separate 3D parts, generated multimodal manuals and 6-DoF assembly trajectories | Main large-scale candidate; acquire and validate actual files before counting. Not original factory work instructions. |
| [Fusion 360 Gallery Assembly](https://github.com/AutodeskAILab/Fusion360GalleryDataset) | Publisher reports 8,251 assemblies / 154,468 parts | STEP/SMT/OBJ, hierarchy, occurrence transforms, joints and contacts | Strong native CAD/BOM source; no published manufacturing sequence established by these fields. |
| [AutoMate](https://zenodo.org/records/7776208) | Publisher reports 255,211 assemblies / 451,967 unique CAD parts | STEP/Parasolid parts, flattened assembly JSON, mate constraints and Parquet metadata | Strong CAD source, not a sequence corpus. Completeness requires per-assembly checks. |
| [ICRA_ASP](https://github.com/AIR-DISCOVER/ICRA_ASP) | Current complete Git tree has 100 `output_seq_ID.txt` files | LEGO graph/position/type files and search-generated, manually adjusted order labels | Missing original `.io` geometry and license in the checked tree; not adopted as complete assets. |
| [IKEA 3D Assembly Dataset](https://github.com/IKEA/IKEA3DAssemblyDataset) | 5 product types, 6 geometry versions | Final-state GLB/OBJ with interacting parts and corresponding original manufacturer PDF instructions | Small, credible human-authored manual source. BEKVAM market variants must be identified explicitly. |
| [IKEA Manuals at Work](https://github.com/yunongLiu1/IKEA-Manuals-at-Work) | 36 annotated furniture products / 98 videos / 34,441 annotated frames | Separate OBJ parts, manual images/PDFs, video-step alignment, 6D pose annotations | Small real-world process source. The repository also carries 102 inherited part folders; do not count all of them as 36-product video annotations. |
| [IndustReal](https://timschoonbeek.github.io/industreal.html) | One construction-toy car, 84 recordings, 27 participants, 48 execution orders | Published FBX/3MF parts, procedure/state labels, real videos with omissions and execution errors | Useful for error detection and alternate orders; not 84 distinct products. |

## Large-Scale CAD Sources Without Demonstrated Procedures

### Fusion 360 Gallery

Primary documentation:

- [Assembly format](https://github.com/AutodeskAILab/Fusion360GalleryDataset/blob/master/docs/assembly.md)
- [Download tool and instructions](https://github.com/AutodeskAILab/Fusion360GalleryDataset/tree/master/tools/assembly_download)
- [Dataset license](https://github.com/AutodeskAILab/Fusion360GalleryDataset/blob/master/LICENSE.md)

The format distinguishes `components`, `occurrences`, and `bodies`; nested
occurrence transforms establish final placement. Joint `timeline_index` is
the CAD timeline index at which a joint was created. It is not a promise about
factory assembly order or free insertion motion. The separate reconstruction
dataset's sketch/extrude sequences concern building a part's shape, not
assembling a multi-part product.

The dataset license limits use, reproduction and modification to
non-commercial research. It prohibits redistribution of the complete dataset
and allows portions/modifications only with the stated restrictions, retained
notices and downstream terms. It also prohibits attempts to associate a model
with its identifiable creator. Do not use a permissive downstream code license
to discard these conditions or try to resolve original author identities.

### AutoMate

Primary sources:

- [Dryad dataset and methodology](https://datadryad.org/dataset/doi%3A10.5061/dryad.2547d7wvw)
- [Fixed Zenodo record](https://zenodo.org/records/7776208)
- [Original project download description](https://grail.cs.washington.edu/projects/automate/data.html)

Zenodo lists `assemblies.zip` (911.4 MB), `step.zip` (13.2 GB),
`parts.parquet` (211.7 MB), `assemblies.parquet` (13.6 MB),
`mates.parquet` (91.5 MB), configuration encodings and a README. The record
declares CC0. These are observed file-table sizes, not verified downloaded
byte counts.

The original project explicitly distinguishes complete assemblies from an
all-assemblies set that removes missing parts. The release flattens hierarchy
and references deduplicated parts. Matching assembly JSON IDs to downloaded
STEP files is necessary before claiming a complete product. The published
mate constraints do not by themselves provide assembly order or trajectories.

### ICRA_ASP

Checked Git tree:
[`ca1e31b50e0cf46e39a5c9bcd83cd6c0826a22ad`](https://github.com/AIR-DISCOVER/ICRA_ASP/tree/ca1e31b50e0cf46e39a5c9bcd83cd6c0826a22ad).
The non-truncated recursive tree contains 876 entries, 100 text order files,
zero `.io` files and no license file. The README refers to a `LEGO_models`
directory that is absent from that tree.

For example, `data_in_txt/52/output_seq_ID.txt` contains a three-part order
`[1, 2, 0]`, with matching three-row position and type descriptions. This is
an order/graph record, not downloaded independent part geometry. The README
states that order ground truth was obtained by brute-force search followed by
manual adjustment. Do not unpickle the supplied `.data` files to inspect them;
the text equivalents are sufficient and avoid executing serialized objects.

## Real Manufacturer Manuals and Recorded Execution

### IKEA 3D Assembly Dataset and Object State Dataset

Checked geometry/manual tree:
[`2c3f453a7ed7e3a056939ecca6a888ccfaf5695c`](https://github.com/IKEA/IKEA3DAssemblyDataset/tree/2c3f453a7ed7e3a056939ecca6a888ccfaf5695c).
It contains six GLB files, six OBJ ZIPs and six manufacturer PDFs:

| Product/version | Manual document | Public source directory |
| --- | --- | --- |
| LACK 30449908 | AA-207276-4 | [LACK](https://github.com/IKEA/IKEA3DAssemblyDataset/tree/main/Dataset/LACK_30449908_55x55) |
| EKET 70332124 | AA-1914763-5 | [Small cabinet](https://github.com/IKEA/IKEA3DAssemblyDataset/tree/main/Dataset/EKET_70332124_35x25x35) |
| EKET 00333947 | AA-1914748-7 | [Two-drawer cabinet](https://github.com/IKEA/IKEA3DAssemblyDataset/tree/main/Dataset/EKET_00333947_70x35x35) |
| BEKVAM 30178884 | AA-444158-9 | [Market version 30178884](https://github.com/IKEA/IKEA3DAssemblyDataset/tree/main/Dataset/BEKV%C3%84M_30178884) |
| BEKVAM 40463852 | AA-323406-7 | [Market version 40463852](https://github.com/IKEA/IKEA3DAssemblyDataset/tree/main/Dataset/BEKV%C3%84M_40463852) |
| DALFRED 60155602 | AA-399492-11 | [Bar stool](https://github.com/IKEA/IKEA3DAssemblyDataset/tree/main/Dataset/DALFRED_60155602) |

The six OBJ ZIP entries total 37,209,854 bytes and the PDF entries total
10,674,459 bytes in the Git tree. Geometry is in final assembly state. The
publisher README declares GLB meters and OBJ millimeters, but the unchanged
downloaded OBJ extents (for example LACK width/depth 0.55 and two-drawer EKET
width 0.70) suggest meters, not millimeters. Physical units are therefore
unverified; do not automatically rescale the originals. Parts a customer
interacts with are included, but per-product counts require scene/manual
review rather than filename or connected-component guesses. See the
[independent manual and unit audit](ikea-assembly-manual-audit.md) for reviewed
counts, the BEKVAM identifier mismatch and the unresolved EKET subcomponents.

The [license](https://github.com/IKEA/IKEA3DAssemblyDataset/blob/main/LICENSE.md)
is CC-BY-NC-SA-4.0 for the specified 3D modeling data. The README does not
explicitly extend that grant to all product designs or PDF copyright, so keep
the original notices and identify PDF reuse rights separately. Instructions
are release-time revisions and may differ from later product versions.

The linked [IKEAObjectStateDataset](https://github.com/mxllmx/IKEAObjectStateDataset)
currently has only a placeholder README saying that the dataset will appear
when available. Its current GitHub state does not supply the promised RGB-D
videos or poses. Do not claim those videos were obtained through this link.

### IKEA Manuals at Work

Primary [README](https://github.com/yunongLiu1/IKEA-Manuals-at-Work/blob/main/README.md),
[datasheet](https://github.com/yunongLiu1/IKEA-Manuals-at-Work/blob/main/datasheet.md)
and [project page](https://yunongliu1.github.io/ikea-video-manual/).
Checked Git tree:
[`6f5f40115591ab425e820e2ab4e7f2f2d5d85eba`](https://github.com/yunongLiu1/IKEA-Manuals-at-Work/tree/6f5f40115591ab425e820e2ab4e7f2f2d5d85eba).

The repository has 102 `data/parts/<category>/<product>` roots, 754 part files,
36 manual-image product roots and 133 manual-image files. Only the 36 products
with the published alignments should count in this video's process corpus.
Repeated performances and alternate orders remain children of the same
product, not new products. The publisher declares CC-BY-4.0 and cites upstream
IKEA-Manual and IAW data; retain upstream notices and media provenance.

`data/data.json` is a Git LFS pointer, not a usable 134-byte JSON annotation
file. Its LFS object size is 206,570,773 bytes and its SHA-256 is
`48da3106f4e23d7eb139c8bc7493a59285030e98e0b8b0d039539ae128a8ba3c`.
Acquisition must explicitly obtain and hash the LFS object. The README points
to the [Stanford Digital Repository video record](https://purl.stanford.edu/sg200ps4374).
That record returned HTTP 403 through the research tool in this audit;
availability of its video bytes was not verified. Do not bypass access checks
or substitute a video URL list for downloaded videos.

### IndustReal

Primary [project](https://timschoonbeek.github.io/industreal.html),
[code/data README](https://github.com/TimSchoonbeek/IndustReal/blob/main/readme.md)
and [4TU data record](https://data.4tu.nl/datasets/b008dd74-020d-4ea4-a8ba-7bb60769d224).
The published geometry bundle includes `fbx_files`, `3mf_files` and
`overview_of_states.pdf`. Video annotations include `PSR_labels.csv`,
`PSR_labels_with_errors.csv`, `PSR_labels_raw.csv`, action labels and COCO
assembly-state labels.

The corpus uses one construction-toy car, not 84 industrial products. Its
84 recordings and 48 execution orders are valuable for studying omitted
steps, wrong nuts/pins and incorrectly installed subassemblies. Correctly
completed steps and deliberately erroneous demonstrations must be separated.
The README declares Apache-2.0; underlying STEMFIE part notices must also be
preserved. Geometry uses a 200% scale relative to the upstream STEMFIE parts,
and the README warns that later upstream versions may differ.

The 4TU record returned HTTP 403 through the research tool. No video archive,
part bundle or byte-level completeness was obtained or claimed in this
source-only audit.

## AssemblyBench License Caution

The [MERL download page](https://merl.com/research/downloads/AssemblyBench)
links the official [code](https://github.com/merlresearch/AssemblyBench) and
Zenodo concept DOI `10.5281/zenodo.19742724`; the checked fixed record is
`10.5281/zenodo.19742725`, version v1, published 2026-04-24.

Zenodo declares CC-BY-SA-4.0 for new annotations/modifications, preserves the
Assemble-Them-All MIT license for original material, and explicitly refers
consumers to the underlying Fusion 360 Gallery license. Therefore, the
geometry remains subject to the non-commercial research restrictions above.
Record all three license layers; do not label the entire corpus simply MIT
or simply CC-BY-SA-4.0.

The description says a 2.3 GB ZIP, while the observed file table lists
`AssemblyBench.zip` as 4.3 GB with MD5
`9b79eb2f87d0e9e6704ec97e81d2ecf6`. Treat the actual response size, byte hashes
and extracted inventory as authoritative rather than repeating the conflicting
description size. File-level validation and acquisition are handled by the
collection pipeline, not by this survey.
