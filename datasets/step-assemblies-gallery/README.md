# Fusion 360 Gallery STEP Research Subset

Publisher-original CAD, **not OBJ converted to STEP**. This is a portion of
the Fusion 360 Gallery Dataset, not its complete release. Restricted to
non-commercial research; retain [LICENSE.md](LICENSE.md) and downstream terms.

- 600 source projects, one selected configuration each.
- 600 total-model STEP files and 6,246 independent body STEP files.
- 240 component-tree projects; 360 single-root multi-body designs.
- All total-model STEP files read successfully; seven fail OCCT B-Rep validity.
- JSON hierarchy, occurrence poses, original total/body PNGs and byte hashes.
- No provided assembly procedure; no local physics or part-matching certification.

See [collection.json](collection.json), [brep-audit.json](brep-audit.json),
[source format CSV](../assembly-format-catalog.csv),
[visual catalog](../../reports/assembly-catalog.html) and
[strategy / verification boundaries](../../docs/step-assembly-collection.md).

The fixed source archive is
[a1.0.0_04.7z](https://fusion-360-gallery-dataset.s3-us-west-2.amazonaws.com/assembly/a1.0.0/a1.0.0_04.7z).
Originals retain publisher archive paths, bytes and SHA-256 in the receipt.
No upstream executable was run; no original geometry was altered.
