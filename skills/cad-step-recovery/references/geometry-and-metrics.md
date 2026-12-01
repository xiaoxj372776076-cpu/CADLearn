# Geometry and Metric Decisions

## Inspect Before Measuring

Use CadQuery/OCP or the project's existing geometry utilities. Record the STEP
import's unit interpretation, root B-rep type, solids, shells, faces, closure,
validity, and exact bounding box. Avoid mesh-inflated bounds after STL export;
OCP's optimal B-rep bounding routine without triangulation is appropriate when
exact dimension comparisons matter.

`isValid()` alone does not prove that an imported shape is a closed solid.
`Volume()` called on an arbitrary shape is not proof of material volume. A shell
may return a misleading quantity; compute material volumes only over suitable
solids and flag nonpositive values or invalid orientation/topology.

| Input | Evaluation interpretation |
| --- | --- |
| Valid positive-volume solid | Material-volume and surface metrics may apply |
| Several solids in a compound | Preserve components; distinguish volume sums from their material union |
| Shell or open surface, no solids | Surface/area/feature comparisons; solid volume and IoU are not applicable |
| Invalid or nonpositive-volume geometry | Record the defect; do not trust Boolean/occupancy material claims |

Do not silently heal the reference. If repair is useful and authorized, keep
the original and produce a distinct repaired asset with its transformation
record. A geometrically faithful surface recovery can be successful as a surface
without being manufacturing-ready.

## Infer Construction From Geometric Evidence

- Planar offsets and loops support thickness, prismatic sections, holes and slots.
- Cylinders/circles reveal axes, radii, centers, bolt-circle phases, and coaxial
  relationships. Circular edges are not guaranteed semantic holes; they may be
  bosses, counterbores, fillets, or other features.
- Cones, spheres, and tori support analytic parameters; B-splines may encode a
  simple ruled feature or a genuinely free-form surface. Inspect before choosing
  a complex approximation.
- End-face contours and correspondence between sections may support lofts.
  Extracting one repeated profile and instancing it can be more readable than
  copying the full boundary. State if this is measured-profile recovery rather
  than an analytic generating law such as an involute.
- Preserve observed component relationships. Do not fuse point-contact bodies,
  complete assemblies, or add unobserved threads because a name suggests them.

A runtime importer or complete serialized boundary is not an editable recovery.
Geometry-derived constants are acceptable only with clear provenance and a
construction that can be inspected and changed independently of the reference.

## Choose and Label Metrics

| Metric | What it answers | What it does not prove |
| --- | --- | --- |
| Exact AABB size/position error | Envelope agreement at a stated pose | Internal features or rotation-invariant shape equivalence |
| Positive-solid volume error | Material quantity agreement | Material placement or assembly union agreement |
| Exact Boolean IoU/difference volume | Material overlap at a stated pose | Globally optimal registration or recoverable feature history |
| Sampled bidirectional surface NN | Approximate surface proximity | Exact point-to-surface distance or a Hausdorff bound |
| Selected vertices to opposite B-rep | Kernel distance at the specified points | Full-surface Hausdorff bound, area weighting, or guaranteed worst-feature coverage |
| Voxel occupancy IoU | Discretized material overlap | Thin features below grid pitch or exact volume |
| Uniform sampled occupancy IoU | Estimated material overlap with sampling uncertainty | Kernel/pose error; a sampling interval does not cover them |
| Shell area/surface/feature errors | Surface recovery quality | Closed solid or manufacturing suitability |

For exact Boolean overlap, verify that the returned intersection is valid and
contains reliable solids where volume is expected. Errors, empty results that
contradict independent probes, or only-face/shell results are not evidence of
zero material overlap. Record the error and select a bounded applicable fallback
or leave that metric unavailable.

For approximations record method, tessellation tolerance, sample count/seed, grid
pitch/resolution where applicable, and the uncertainty scope. Do not compare an
approximate value against a gate requiring exact material overlap without changing
and explaining that gate.

The surface method must identify its target geometry. Deterministic unique
tessellation vertices queried against an opposite B-rep use the kernel's distance
for each selected point, not nearest neighbors in a sparse target cloud. The
finite vertex selection still is not area-weighted and does not bound the whole
surface. Do not call all sampling methods inexact point-to-B-rep queries merely
because their coverage is finite.

## Candidate Strategy for Contacting Multiple Solids

A point-contact sphere/stem compound in CADLearn's geometry-only experiment
produced an invalid result when cut as a whole compound. This is an observed
kernel case, not a rule that every compound Boolean fails or must be decomposed.

For similar problems, first obtain each input's valid exact material union. If
that union retains non-overlapping solid components, consider component-pair
Common results and local cuts only against tools with positive shared material
volume. Preserve lower-dimensional contact topology as diagnostics without
treating it as positive material. Apply later tools to every remaining solid
fragment instead of reintroducing a point-contact compound argument.

Check pair-intersection bounds, per-component Common/Cut conservation, and the
global material-volume identities before reporting IoU. Validate the strategy
with genuinely different equal-volume geometry and cases where a cut leaves
several fragments; equal input volumes alone are never equivalence evidence.
Keep the failed first-pass diagnostic separate from final corrected results.

Use a shared pose. Native coordinates are easiest to audit. If rigid registration
is needed, store rotation, translation, determinant, and the no-scale/no-reflection
constraint. Approximate ICP is not a guarantee of a globally optimal pose; symmetry
may make several poses equivalent.

## Conclusions

Keep separate statuses for program execution, exported STEP readability,
roundtrip preservation, geometry validity, surface agreement, material overlap,
and any engineering/manufacturing checks. Do not condense all of them into an
unqualified “recovered” percentage.
