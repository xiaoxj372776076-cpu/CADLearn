"""Geometry-only recovery of the annular spacer in 7_spacer_ring.step."""

import sys

import cadquery as cq


PARAMETERS = {
    "outer_radius": 10.34,
    "inner_radius": 6.46,
    "thickness": 0.86,
    "axis": "Z",
    "base_z": 0.0,
}

RECOVERY_NOTES = {
    "method": "Analytic annular extrusion measured from STEP circles and planes.",
    "observations": [
        "Two coaxial cylindrical faces have radii 10.34 and 6.46.",
        "The planar annular ends lie at z=0 and z=0.86.",
        "The source contains four faces and no chamfers or fillets.",
    ],
    "assumptions": ["STEP coordinate units are treated as millimeters."],
    "limitations": ["Equivalent geometry does not identify a unique original feature history."],
}


def build() -> cq.Shape:
    """Build the spacer without reading the reference or any serialized shape."""
    p = PARAMETERS
    return (
        cq.Workplane("XY", origin=(0, 0, p["base_z"]))
        .circle(p["outer_radius"])
        .circle(p["inner_radius"])
        .extrude(p["thickness"])
        .val()
    )


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: 07_spacer_ring.py output.step")
    cq.exporters.export(build(), sys.argv[1])
