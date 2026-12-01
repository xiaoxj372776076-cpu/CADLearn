"""Geometry-only reconstruction of the X-axis conical frustum."""

import cadquery as cq


PARAMETERS = {
    "large_radius": 9.38,
    "small_radius": 5.160211124915,
    "length": 25.78,
}

RECOVERY_NOTES = {
    "method": "Analytic conical frustum measured from one cone and two circular planar caps.",
    "observations": "Large cap is at x=0; small cap is at x=25.78. The cone half-angle is 0.162245807265 radians.",
    "assumptions": "The measured small radius is retained rather than rounded to a nominal dimension.",
    "limitations": "There is no hole, grip feature, or fillet in the input. Equivalent cone geometry does not recover a unique feature history.",
}


def build() -> cq.Shape:
    p = PARAMETERS
    return cq.Solid.makeCone(
        p["large_radius"], p["small_radius"], p["length"],
        cq.Vector(0, 0, 0), cq.Vector(1, 0, 0),
    )


if __name__ == "__main__":
    import sys
    cq.exporters.export(build(), sys.argv[1])
