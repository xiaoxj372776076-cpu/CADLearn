"""Geometry-only recovery of an annulus with one rounded axial end."""

import sys

import cadquery as cq


PARAMETERS = {
    "outer_radius": 46.53,
    "inner_radius": 26.30,
    "thickness": 8.09,
    "end_fillet_radius": 0.40,
    "axis": "X",
    "base_x": 0.0,
    "rounded_end": "+X",
}

RECOVERY_NOTES = {
    "method": "Analytic annular extrusion with two measured toroidal edge fillets.",
    "observations": [
        "The coaxial cylindrical radii are 46.53 and 26.30, on the X axis.",
        "The axial planar ends are x=0 and x=8.09.",
        "Only the +X inner and outer circular edges have radius-0.40 fillets.",
        "The fillet torus major radii are 26.70 and 46.13; tangency occurs at x=7.69.",
    ],
    "assumptions": ["STEP coordinate units are treated as millimeters."],
    "limitations": ["Equivalent geometry does not identify a unique original feature history."],
}


def build() -> cq.Shape:
    """Rebuild the analytic faces in the measured world-coordinate orientation."""
    p = PARAMETERS
    return (
        cq.Workplane("YZ", origin=(p["base_x"], 0, 0))
        .circle(p["outer_radius"])
        .circle(p["inner_radius"])
        .extrude(p["thickness"])
        .edges(">X")
        .fillet(p["end_fillet_radius"])
        .val()
    )


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: 09_washer.py output.step")
    cq.exporters.export(build(), sys.argv[1])
