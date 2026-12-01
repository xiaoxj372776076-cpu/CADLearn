"""Geometry-only recovery of the smooth-bore flanged sleeve in 8_tee_nut.step.

Dimensions are in millimetres. The flange underside lies at Z=0.
"""

import sys

import cadquery as cq


PARAMETERS = {
    "flange_radius": 9.435,
    "flange_thickness": 1.13,
    "sleeve_radius": 3.775,
    "sleeve_length": 8.49,
    "bore_radius": 2.36,
    "flange_underside_z": 0.0,
}

RECOVERY_NOTES = {
    "method": "Two concentric annular extrusions joined at the measured flange underside.",
    "observations": [
        "The STEP contains one solid bounded by three cylindrical and three planar surfaces.",
        "A flange of radius 9.435 occupies Z=0 to 1.13; a sleeve of radius 3.775 occupies Z=-8.49 to 0.",
        "The centred bore has radius 2.36 and is continuous through the 9.62 overall height.",
        "No internal thread, prong, slot, chamfer, or fillet exists in the supplied geometry.",
    ],
    "assumptions": [
        "The supplied tee-nut label is descriptive only; reconstruction follows the plain flanged sleeve surfaces.",
    ],
    "limitations": [
        "The geometry does not establish a thread standard, nominal size, or manufactured anti-rotation mechanism.",
        "Two annular extrusions reproduce the observed shape but do not claim the original modelling history.",
    ],
}


def build() -> cq.Shape:
    p = PARAMETERS
    underside_z = p["flange_underside_z"]
    flange = (
        cq.Workplane("XY", origin=(0, 0, underside_z))
        .circle(p["flange_radius"])
        .circle(p["bore_radius"])
        .extrude(p["flange_thickness"])
        .val()
    )
    sleeve = (
        cq.Workplane("XY", origin=(0, 0, underside_z - p["sleeve_length"]))
        .circle(p["sleeve_radius"])
        .circle(p["bore_radius"])
        .extrude(p["sleeve_length"])
        .val()
    )
    return flange.fuse(sleeve).clean()


if __name__ == "__main__":
    cq.exporters.export(build(), sys.argv[1] if len(sys.argv) > 1 else "08_tee_nut.step")
