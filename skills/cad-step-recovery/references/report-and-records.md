# Report and Records

## Traceable Record Structure

Use the project's existing schema when available. The following fields illustrate
the evidence needed; equivalent structures are fine and sample counts are not fixed.

```json
{
  "sample_id": "part-identifier",
  "source": {
    "url": "stable-source-page",
    "revision": "source-version",
    "acquisition_method": "direct-step-or-program-export",
    "license_evidence": "evidence-path-or-url"
  },
  "input": {"step_path": "inputs/part.step", "sha256": "input-hash"},
  "program": {
    "frozen_path": "frozen/part.py",
    "sha256": "program-hash",
    "line_count": 1,
    "method": "analytic-or-profile-based",
    "observations": [],
    "assumptions": [],
    "limitations": []
  },
  "output": {"step_path": "outputs/part.step", "sha256": "output-hash"},
  "evaluation": {
    "input_kind": "solid-or-surface",
    "output_kind": "solid-or-surface",
    "pose": "native-or-recorded-rigid-pose",
    "metrics": {},
    "method_configuration": {},
    "status": "applicable-result-or-explicit-failure"
  }
}
```

Record timestamps and tool versions alongside the sample records. Freeze bytes,
not just a mutable source path. If a program or input hash changes, rebuild and
reevaluate affected artifacts before republishing the report. A final report must
not mix old measurements with a newly edited program.

## Original, Program, Generated STEP

Render from the actual reference STEP and the generated STEP after reimport. Keep
asset paths and hashes distinct even when identical geometry produces identical
images. Compare with a shared camera, framing domain, projection, and scale;
independent auto-fit can visually erase dimension errors.

Present each requested sample with its full code. Use the real source's
`splitlines()` to determine displayed lines, including blank lines consistently.
If displaying excerpts, label them as excerpts and show the full program separately.
Do not abbreviate a long profile and still claim its complete program line count.

Include the sample's metric mode and applicable quantities. A shell should say
surface-only and “solid IoU not applicable,” not display a green `0%` volume-error
badge. Invalid inputs, failed builders, or unavailable metrics must remain visible.

## Safe, Usable HTML

- Escape code and metadata as text. For inline JSON inside a `<script>` element,
  escape `<` (for example as `\u003c`) or otherwise safely prevent `</script>`
  termination. Never insert raw programs through `innerHTML` without encoding.
- For local/offline delivery, embed or package all required render assets and
  scripts. Do not require a CDN or network-only thumbnail to see the core report.
  A moved single HTML file only has working downloads if those downloads are also
  embedded; otherwise clearly keep downloads relative to the delivered folder.
- Use real static renderings as a fallback. Interactive 3D is optional; unavailable
  WebGL must not erase shapes, code, metrics, or limitations.
- Reuse a small number of rendering contexts when many samples are listed.
  Shared orbit/zoom controls should preserve the comparison camera and scale.
- Keep code line numbers readable at long line lengths. Scrolling or wrapping
  must not detach the number from its line. Provide full-code viewing/downloading
  when useful, without silently changing the displayed program.
- Make core comparison labels, units, assumptions and statuses readable on desktop
  and narrow/mobile layouts. A collapsed code area must have an accessible control
  and still show a genuine line count.

## Verify the Report

1. Check the requested item count and IDs against the frozen experiment manifest.
2. Confirm every numbered program matches its frozen hash and real line count.
3. Confirm both render columns use their own intended STEP-derived assets, with
   shared camera/scale rather than only similar CSS dimensions.
4. Check shell/invalid/fallback statuses, unavailable values, and approximation
   labels. Ensure summary counts have the same definitions as per-item records.
5. Load the report without external dependencies. Check images, fonts, code,
   anchors, downloads where packaged, and useful static behavior without WebGL.
6. Use an available browser/UI tool to inspect desktop and narrow layouts and
   exercise actual 3D/selection controls. Do not treat JSON/text checks as visual QA.
7. Report browser, runtime, or verification gaps if tools cannot complete a check.

A complete report is readable and honest even when one sample is surface-only or
one evaluation method fails. Do not fabricate a clean ten-for-ten result merely
because the requested presentation has ten cards.
