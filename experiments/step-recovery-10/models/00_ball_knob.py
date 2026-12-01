"""Geometry-only reconstruction of a ball and a point-tangent stem."""

import cadquery as cq


PARAMETERS = {
    "ball_radius": 14.71,
    "stem_radius": 5.3,
    "stem_length": 58.84,
    "stem_bottom_z": -73.55,
}

RECOVERY_NOTES = {
    "method": "Analytic sphere and coaxial cylinder measured from STEP surfaces.",
    "observations": "The input contains two solids, not one fused solid. The stem top is z=-14.71, exactly the sphere's bottom pole.",
    "assumptions": "Dimensions are retained in the input's native coordinates and units.",
    "limitations": "Point contact is intentional in this replica; it is not a mechanically joined knob. Geometry does not identify a unique feature history.",
}


def build() -> cq.Shape:
    p = PARAMETERS
    ball = cq.Workplane("XY").sphere(p["ball_radius"]).val()
    stem = cq.Solid.makeCylinder(
        p["stem_radius"], p["stem_length"],
        cq.Vector(0, 0, p["stem_bottom_z"]), cq.Vector(0, 0, 1),
    )
    return cq.Compound.makeCompound([stem, ball])


if __name__ == "__main__":
    import sys
    cq.exporters.export(build(), sys.argv[1])
