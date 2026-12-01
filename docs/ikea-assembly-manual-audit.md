# IKEA Manufacturer Manual and Part Count Audit

Reviewed on 2026-12-01 against the twelve downloaded original files and six
extracted OBJ files in `datasets/assembly-sequences-author-manuals/`. Their
SHA-256 values were rechecked without modifying the original bytes. The
machine-readable audit is
[`manual-audit.json`](../datasets/assembly-sequences-author-manuals/manual-audit.json),
bound to acquisition receipt SHA-256
`f2939fe54e2a9cfab50e419b97a227126158b34511af23efd446afa2699cd61c`.

Source: [official fixed IKEA release](https://github.com/IKEA/IKEA3DAssemblyDataset/tree/2c3f453a7ed7e3a056939ecca6a888ccfaf5695c).
There are five distinct products and six geometry versions. The two BEKVAM
market versions belong to one product, not two additional products. This
collection is separate from the large algorithm-generated trajectory corpus.

## What Is Counted

The count is **customer assembly units**, not a factory manufacturing BOM.
Supplied side frames and slide assemblies count once each, rather than once
per factory component. Supplied hardware is included; tools, paper templates,
instruction stickers, optional feet/bases, separate suspension rails and
wall-specific fasteners are excluded. All manual totals below are reviewer
aggregations of original diagrams, not publisher-declared aggregate totals.

| Product / geometry version | OBJ objects | Model customer units | Manual customer BOM | Audit status |
| --- | ---: | ---: | ---: | --- |
| LACK 30449908 | 9 | 9 | Not fully enumerated | Labels support 1 tabletop + 4 legs + 4 screws; PDF explicitly confirms only the 4 screws. |
| BEKVAM 30178884 | 21 | 21 | 21 | Quantities match, but eight model screw labels do not match the manual identifiers. |
| BEKVAM 40463852 | 21 | 21 | 21 | Eight structural units + thirteen hardware units; quantities and identifier alternatives match. |
| DALFRED 60155602 | 33 | 33 | 33 | Eleven structural units + twenty-two hardware units; quantities and labels match. |
| EKET 70332124 | 21 | 21 | 21 | Five boards + sixteen hardware units; excludes complete wall installation. |
| EKET 00333947 | 105 | Uncertified grouping | 81 | Fifteen boards + sixty-six customer hardware/slide units; internal model subcomponents prevent direct OBJ-to-BOM counting. |

No distinct engineering part-definition count is certified. Repeated names,
matching meshes, mirror images or factory subcomponents do not by themselves
establish engineering identity. Equal quantities also do not certify geometry
accuracy, tolerance, load capacity, tool access, collision-free motion or fit.

## Important Differences

### BEKVAM Screw Identifiers

In version 30178884, the original manual `AA-444158-9` clearly lists alternatives
`100215` / `105251` for eight screws. The model calls these `105215_01` through
`105215_08`. Quantity agreement must not be promoted to exact part-number
agreement. The different version 40463852 uses `10044407`, one of the
`10044407` / `100086` alternatives shown by its own manual `AA-323406-7`.
Do not substitute the later manual to silently resolve the older mismatch.

Both versions use two **preassembled** side frames, four rails, a step and a
top, giving eight structural units. The thirteen supplied fasteners/dowels
are distinct from the two pictured tools. The instruction sticker at step 8
in version 40463852 is absent from the OBJ and is excluded by the stated scope.

The 30178884 PDF contains four imposed sheets representing eight printed
booklet pages. For example, PDF page 2 combines printed pages 2 and 7; PDF
page 3 combines printed pages 6 and 3. PDF page order is not execution order.
The JSON preserves both numbering systems for previews.

### EKET Slide Assemblies

The two-drawer manual `AA-1914748-7` lists 48 hardware units on page 7 and 18
more on page 8. The latter includes four supplied slides (`150592` x 2 and
`150593` x 2). Five cabinet boards and two five-board drawers add fifteen
structural units, giving **81 customer assembly units**. The paper template is
not an assembled part. Optional bases and wall rails have separate manuals;
the article's finished geometry is not proof of complete wall fastening.

The 105 OBJ objects use a different granularity. Each supplied slide has
Cabinet/Middle/Drawer segment objects, so four slides produce twelve segment
objects. Eight other named plastic slide subobjects (`147219`, `145568`,
`145569`, `147221`, each x 2) are also represented separately. Finally,
`128918` occurs eight times but is not individually listed in the customer
hardware table; these appear to be preinstalled in drawer boards. The
candidate bookkeeping is `105 - 8 - 8 - 8 = 81`, but this is **not a certified
engineering grouping**. The model customer-part count remains `null`.

Pages 24-27 show drawer construction and insertion; pages 28-31 show push-to-
open operation, front adjustment and removal. These are original authored
process diagrams, not acquired 6-DoF trajectories or factory execution video.

### Physical Units Need Verification

The [source README](https://github.com/IKEA/IKEA3DAssemblyDataset/blob/2c3f453a7ed7e3a056939ecca6a888ccfaf5695c/README.md)
says OBJ is in millimeters and GLB is in meters. The unchanged OBJ numeric
extents contradict the expected physical millimeter scale:

| Model | OBJ X/Y/Z extents, original numbers |
| --- | --- |
| LACK 30449908 | 0.550000 / 0.550000 / 0.449000 |
| BEKVAM 30178884 | 0.388474 / 0.427735 / 0.497434 |
| BEKVAM 40463852 | 0.388480 / 0.428009 / 0.497546 |
| DALFRED 60155602 | 0.495512 / 0.495512 / 0.776088 |
| EKET 70332124 | 0.267000 / 0.350000 / 0.350000 |
| EKET 00333947 | 0.367000 / 0.700000 / 0.350000 |

These numbers suggest meters, but no physical-unit certification or rescaling
was performed. Retain both the documented claim and the observed discrepancy.
Shape-normalized viewing must not silently assert millimeter dimensions.

## Preview Provenance

Eleven complete original PDF pages were rendered with Poppler `pdftoppm`
26.05.0 to PNG, maximum side 1500 pixels, and visually reviewed. They occupy
1,058,614 bytes under
[`reports/assembly-author-manuals/previews/`](../reports/assembly-author-manuals/previews/).
Each variant has at most two previews. Each preview in the JSON has a
repo-relative path, exact byte count, SHA-256, parent PDF SHA-256, PDF page
index, printed page numbers, role and caption.

These images must be labeled **original manufacturer manual diagrams**, not
CAD mesh renders, generated assembly animations or proof of physical
execution. LACK's only manual page shows screw/leg attachment, not the complete
table. The two-drawer EKET page 7 preview is explicitly a partial hardware
table; the complete BOM also requires page 8 of the linked original PDF.

To reproduce one preview from the unchanged local original, run from CADLearn:

```bash
pdftoppm -png -scale-to 1500 -f 7 -l 7 -singlefile \
  datasets/assembly-sequences-author-manuals/originals/eket-00333947/00333947/AA-1914748-7.pdf \
  reports/assembly-author-manuals/previews/eket-00333947-manual-p007
```

Different Poppler versions can change rendered PNG bytes. In that case the
original PDF remains the authoritative source; re-review the images and update
their derived-file hashes, not the original acquisition receipt.

The explicitly licensed 3D data is CC-BY-NC-SA-4.0 for non-commercial research.
A separate PDF copyright grant was not established. Original notices are
retained, and these local previews do not establish public redistribution,
commercial or model-training permission.
