"""Geometry-only reconstruction of a plain shank and chamfered hex head."""

import cadquery as cq


PARAMETERS = {
    "shank_radius": 3.21,
    "shank_length": 32.1,
    "head_corner_diameter": 12.36,
    "head_height": 4.28,
    "top_chamfer": 0.64,
}

RECOVERY_NOTES = {
    "method": "Cylinder plus a six-sided prism with a 45-degree top chamfer.",
    "observations": "Shank z=0..32.1; head z=32.1..36.38; head flats end at z=35.74. A hex vertex lies on +X.",
    "assumptions": "The head diameter is across corners, not across flats.",
    "limitations": "No helical or cosmetic thread is present in the input geometry. This does not establish the original feature history.",
}


def build() -> cq.Shape:
    p = PARAMETERS
    shank = cq.Workplane("XY").circle(p["shank_radius"]).extrude(p["shank_length"])
    head = (
        cq.Workplane("XY").workplane(offset=p["shank_length"])
        .polygon(6, p["head_corner_diameter"]).extrude(p["head_height"])
        .faces(">Z").edges().chamfer(p["top_chamfer"])
    )
    return shank.union(head).val()


if __name__ == "__main__":
    import sys
    cq.exporters.export(build(), sys.argv[1])
