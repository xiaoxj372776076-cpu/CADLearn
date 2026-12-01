"""Pololu hub reconstructions transcribed from the four dimension PDFs only.

No reference STEP, raster tracing, external file or network access is used by
the builders. Undimensioned thread profiles and edge breaks are not modeled.
"""

from __future__ import annotations

import math

import cadquery as cq


_PDF_DIRECTORY = "/Users/bytedance/Desktop/anti-cad/cad_corpus/sources/web_manufacturers/assets/"
_TAP_DRILL_MM = 2.5


def _spec(pdf_name: str, dimensions: dict, annotations: dict, *, hole_count: int,
          hole_phase_deg: float, radial_azimuth_deg: float, radius_note: str,
          radial_note: str, extra_assumptions: tuple[str, ...] = ()) -> dict:
    source_pdf = _PDF_DIRECTORY + pdf_name
    dimensions = {
        **dimensions,
        "mount_thread_nominal_diameter": 3.0,
        "radial_thread_nominal_diameter": 3.0,
        "mount_tap_drill_diameter_assumed": _TAP_DRILL_MM,
        "radial_tap_drill_diameter_assumed": _TAP_DRILL_MM,
    }
    annotations = {
        **annotations,
        "mount_thread_nominal_diameter": "Axial mounting-hole leader is labeled 4xM3 or 6xM3; M3 denotes nominal diameter 3 mm.",
        "radial_thread_nominal_diameter": "Side-view radial-hole leader is labeled M3 or 2xM3; M3 denotes nominal diameter 3 mm.",
        "mount_tap_drill_diameter_assumed": "NOT dimensioned: approximate 2.5 mm tap-drill cylinder for assumed coarse M3x0.5; no thread helix.",
        "radial_tap_drill_diameter_assumed": "NOT dimensioned: approximate 2.5 mm tap-drill cylinder for assumed coarse M3x0.5; no thread helix.",
    }
    evidence = {
        key: {"pdf": source_pdf, "page": 1, "annotation": annotation}
        for key, annotation in annotations.items()
    }
    evidence["mounting_hole_pattern"] = {"pdf": source_pdf, "page": 1, "annotation": radius_note}
    evidence["radial_hole_placement"] = {"pdf": source_pdf, "page": 1, "annotation": radial_note}
    return {
        "source_pdf": source_pdf,
        "dimensions_mm": dimensions,
        "dimension_evidence": evidence,
        "mounting_hole_count": hole_count,
        "mounting_hole_phase_deg": hole_phase_deg,
        "radial_hole_azimuth_deg": radial_azimuth_deg,
        "thread_pitch_assumed_mm": 0.5,
        "reconstruction_scope": "Single aluminum hub body: dimensioned cylindrical envelope and shaft bore, plus cylindrical approximations of the indicated tapped holes. Not the product's two-pack or a screw assembly.",
        "assumptions": [
            "M3 holes use an assumed standard coarse 0.5 mm pitch and 2.5 mm pre-tapping drill diameter; the PDF does not specify pitch, tap class or finished thread-root geometry.",
            "Axial M3 mounting holes pass through the flange because the drawing gives no blind-hole depth and the mounting application and views depict through holes.",
            "Radial tapped holes connect the outer wall to the shaft bore; their centers are placed midway up their cylindrical tier as depicted, but no numeric height ordinate is given.",
            "The radial-hole azimuth is transcribed approximately from the dashed orthographic projection, not from an angular dimension.",
            *extra_assumptions,
        ],
        "omitted_features": [
            "Helical thread teeth, crest/root radii, thread run-out and tapping/drill-tip geometry.",
            "Any undimensioned chamfers, edge breaks, countersinks and fillets.",
            "Set screws, an Allen key, the second packaged hub and manufacturing surface finish.",
        ],
        "coordinate_system": "mm; Z is the shaft axis from the bottom flange face (Z=0) toward the raised boss. X points right and Y up in the PDF's lower orthographic view. Hole azimuths are counterclockwise from +X looking from +Z.",
    }


SPECS = {
    "1994": _spec(
        "c70e4dfd63e88d40c0d310bf3c295b222f13c4cb6775f5e9aabc3d89436c81a9.pdf",
        {
            "flange_diameter": 25.4,
            "flange_thickness": 5.0,
            "boss_diameter": 12.0,
            "boss_height": 4.2,
            "bore_diameter_nominal": 6.35,
            "bore_diameter_model": 6.35,
            "mounting_pitch_radius": 19.05 / 2,
            "radial_hole_center_heights": (2.5, 5.0 + 4.2 / 2),
        },
        {
            "flange_diameter": "Side view: flange outside diameter is explicitly diameter 25.4 [1].",
            "flange_thickness": "Side view: flange thickness is explicitly 5 [0.2].",
            "boss_diameter": "Side view: boss outside diameter is explicitly diameter 12 [0.47].",
            "boss_height": "Side view: raised boss height above flange is explicitly 4.2 [0.17].",
            "bore_diameter_nominal": "Lower orthographic view: shaft bore is explicitly diameter 6.35 [0.25].",
            "bore_diameter_model": "Uses the dimensioned nominal bore 6.35; no bore tolerance is stated in this sheet.",
            "mounting_pitch_radius": "Lower view: six M3 holes lie on the explicitly dimensioned diameter 19.05 [0.75] pitch circle; radius is derived as 9.525.",
            "radial_hole_center_heights": "NOT ordinate-dimensioned: two radial M3 holes shown at mid-height of the 5 mm flange and 4.2 mm boss; inferred Z=2.5 and Z=7.1.",
        },
        hole_count=6, hole_phase_deg=15.0, radial_azimuth_deg=225.0,
        radius_note="Six M3 positions shown evenly around a diameter-19.05 pitch circle. Their 60-degree spacing and approximately 15-degree page phase are inferred from the depicted symmetry; no angular dimension is stated.",
        radial_note="The 2xM3 side-view callout and common dashed lower-left radial passage indicate two coaxial-direction holes at different heights. Their approximate page azimuth is 225 degrees.",
        extra_assumptions=("Six mounting holes are equally spaced at 60 degrees as depicted; their approximately 15-degree phase in the page is not a dimensioned datum.",),
    ),
    "1996": _spec(
        "8fd51a50af43618195e183104884d9295e582fd3710a557240cb66c5a2a54ecb.pdf",
        {
            "flange_diameter": 17.5,
            "flange_thickness": 5.0,
            "bore_diameter_nominal": 3.0,
            "bore_diameter_model": 3.0,
            "mounting_pitch_radius": 6.35,
            "radial_hole_center_heights": (2.5,),
        },
        {
            "flange_diameter": "Side view: flat hub outside diameter is explicitly diameter 17.5 [0.69].",
            "flange_thickness": "Side view: flat hub thickness is explicitly 5 [0.2]; no raised boss is shown.",
            "bore_diameter_nominal": "Lower orthographic view: shaft bore is explicitly diameter 3 [0.12].",
            "bore_diameter_model": "Uses the dimensioned nominal bore 3.0; no bore tolerance is stated in this sheet.",
            "mounting_pitch_radius": "Lower view: vertical distance from shaft center to the lower M3 mounting-hole center is explicitly 6.35 [0.25].",
            "radial_hole_center_heights": "NOT ordinate-dimensioned: the single side M3 hole is depicted centered in the 5 mm wall; inferred Z=2.5.",
        },
        hole_count=4, hole_phase_deg=0.0, radial_azimuth_deg=225.0,
        radius_note="4xM3 holes are depicted on the left/right/top/bottom axes. Radius 6.35 is dimensioned for the lower hole; equal radius and 90-degree spacing for the other three are inferred from the depicted symmetry.",
        radial_note="The single M3 side callout and dashed lower-left radial passage show an approximately 225-degree hole between the axial mounting holes; no angle or axial-height ordinate is stated.",
        extra_assumptions=("Four mounting holes have equal 6.35 mm radial offsets and 90-degree spacing as depicted, although only the lower offset is numerically dimensioned.",),
    ),
    "1999": _spec(
        "4ed762e5c68b95a267903c7153095700a18d9b02707ccb3b075462f077c4f856.pdf",
        {
            "flange_diameter": 25.4,
            "flange_thickness": 5.0,
            "boss_diameter": 12.0,
            "boss_height": 4.2,
            "bore_diameter_nominal": 6.0,
            "bore_diameter_model": 6.0,
            "mounting_pitch_radius": 9.5,
            "radial_hole_center_heights": (2.5, 5.0 + 4.2 / 2),
        },
        {
            "flange_diameter": "Side view: flange outside diameter is explicitly diameter 25.4 [1].",
            "flange_thickness": "Side view: flange thickness is explicitly 5 [0.2].",
            "boss_diameter": "Side view: boss outside diameter is explicitly diameter 12 [0.47].",
            "boss_height": "Side view: raised boss height above flange is explicitly 4.2 [0.17].",
            "bore_diameter_nominal": "Lower orthographic view: shaft bore is explicitly diameter 6 [0.24].",
            "bore_diameter_model": "Uses the dimensioned nominal bore 6.0; no bore tolerance is stated in this sheet.",
            "mounting_pitch_radius": "Lower view: the radial dimension leader points to the six-hole pitch circle and explicitly says R9.5 [0.38]. This is radius 9.5, not the diameter-19.05 value from product 1994.",
            "radial_hole_center_heights": "NOT ordinate-dimensioned: two radial M3 holes shown at mid-height of the 5 mm flange and 4.2 mm boss; inferred Z=2.5 and Z=7.1.",
        },
        hole_count=6, hole_phase_deg=15.0, radial_azimuth_deg=225.0,
        radius_note="Six M3 positions shown evenly around the explicitly dimensioned R9.5 circle. Their 60-degree spacing and approximately 15-degree page phase are inferred from depiction, not angular callouts.",
        radial_note="The 2xM3 side-view callout and common dashed lower-left radial passage indicate two coaxial-direction holes at different heights; approximate page azimuth is 225 degrees.",
        extra_assumptions=("Six mounting holes are equally spaced at 60 degrees as depicted; their approximately 15-degree phase in the page is not a dimensioned datum.",),
    ),
    "2693": _spec(
        "2dcbe29139202564ea8c19f1fdb16cde288b99845a90c3efa1db15027901ea36.pdf",
        {
            "flange_diameter": 25.4,
            "flange_thickness": 5.0,
            "boss_diameter": 14.0,
            "boss_height": 4.2,
            "bore_diameter_nominal": 8.0,
            "bore_lower_allowance": 0.01,
            "bore_upper_allowance": 0.05,
            "bore_diameter_model": 8.0 + (0.01 + 0.05) / 2,
            "mounting_pitch_radius": 19.05 / 2,
            "radial_hole_center_heights": (2.5, 5.0 + 4.2 / 2),
        },
        {
            "flange_diameter": "Side view: flange outside diameter is explicitly diameter 25.4 [1.00].",
            "flange_thickness": "Side view: flange thickness is explicitly 5.0 [0.20].",
            "boss_diameter": "Side view: boss outside diameter is explicitly diameter 14.0 [0.55].",
            "boss_height": "Side view: raised boss height above flange is explicitly 4.2 [0.17].",
            "bore_diameter_nominal": "Lower view: shaft bore is diameter 8.00 with +0.05 / +0.01 mm allowances.",
            "bore_lower_allowance": "Lower view: the lower positive bore allowance is explicitly +0.01 mm.",
            "bore_upper_allowance": "Lower view: the upper positive bore allowance is explicitly +0.05 mm.",
            "bore_diameter_model": "Modeling choice, not an independently dimensioned true diameter: 8.03 is the midpoint of the allowable 8.01 to 8.05 mm bore range.",
            "mounting_pitch_radius": "Lower view: six M3 mounting holes lie on the explicitly dimensioned diameter 19.05 [0.750] circle; radius is derived as 9.525.",
            "radial_hole_center_heights": "NOT ordinate-dimensioned: two radial M3 holes shown at mid-height of the 5 mm flange and 4.2 mm boss; inferred Z=2.5 and Z=7.1.",
        },
        hole_count=6, hole_phase_deg=0.0, radial_azimuth_deg=90.0,
        radius_note="Lower view explicitly dimensions 60 degrees between adjacent mounting holes on the diameter-19.05 circle. One hole lies on the page's rightward axis.",
        radial_note="Front view shows two radial M3 holes centered on the view; lower view dashed lines run up from the shaft bore between two mounting holes. Azimuth +Y (90 degrees) follows that depiction, not an angular datum.",
        extra_assumptions=("The shaft bore is modeled at 8.03 mm, within the drawing's 8.01-8.05 range; its unique manufactured diameter is not determined by this tolerance callout.",),
    ),
}


def build(product_id: str | int) -> cq.Shape:
    """Build one hub body using the PDF-derived specification, without I/O."""
    key = str(product_id)
    if key not in SPECS:
        raise KeyError(f"Unsupported Pololu hub product: {product_id}")
    spec = SPECS[key]
    dims = spec["dimensions_mm"]
    thickness = dims["flange_thickness"]
    radius = dims["flange_diameter"] / 2
    height = thickness + dims.get("boss_height", 0.0)
    hub = cq.Solid.makeCylinder(radius, thickness)
    if dims.get("boss_height", 0.0):
        boss = cq.Solid.makeCylinder(
            dims["boss_diameter"] / 2, dims["boss_height"], cq.Vector(0, 0, thickness)
        )
        hub = hub.fuse(boss)
    # Small cutter overrun only avoids coplanar Boolean boundaries.
    overrun = 0.01
    shaft_bore = cq.Solid.makeCylinder(
        dims["bore_diameter_model"] / 2, height + 2 * overrun, cq.Vector(0, 0, -overrun)
    )
    hub = hub.cut(shaft_bore)
    count = spec["mounting_hole_count"]
    for index in range(count):
        angle = math.radians(spec["mounting_hole_phase_deg"] + index * 360 / count)
        point = cq.Vector(
            dims["mounting_pitch_radius"] * math.cos(angle),
            dims["mounting_pitch_radius"] * math.sin(angle),
            -overrun,
        )
        mounting_bore = cq.Solid.makeCylinder(
            dims["mount_tap_drill_diameter_assumed"] / 2, thickness + 2 * overrun, point
        )
        hub = hub.cut(mounting_bore)
    radial_angle = math.radians(spec["radial_hole_azimuth_deg"])
    radial_direction = cq.Vector(math.cos(radial_angle), math.sin(radial_angle), 0)
    for z in dims["radial_hole_center_heights"]:
        radial_bore = cq.Solid.makeCylinder(
            dims["radial_tap_drill_diameter_assumed"] / 2,
            radius + overrun,
            cq.Vector(0, 0, z),
            radial_direction,
        )
        hub = hub.cut(radial_bore)
    result = hub.clean()
    if not result.isValid():
        raise RuntimeError(f"Invalid reconstructed Pololu hub: {key}")
    return result
