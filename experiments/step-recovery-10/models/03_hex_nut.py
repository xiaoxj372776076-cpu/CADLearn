"""Surface replica of the input's non-solid, doubly rounded hex-nut shell."""

import cadquery as cq


PARAMETERS = {
    "corner_diameter": 20.78,
    "height": 12.52,
    "hole_radius": 6.955,
    "top_fillet": 1.88,
}

RECOVERY_NOTES = {
    "method": "Six-sided annular extrusion; round all upper perimeter and bore edges; retain the resulting faces as a shell.",
    "observations": "Input is an open Shell with 17 faces and zero solids. Upper exterior blends have radius 1.88, and the upper bore has a torus with major/minor radii 8.835/1.88.",
    "assumptions": "Preserve the measured surface set rather than silently repairing the non-manifold upper rim.",
    "limitations": "The opposing upper rounds overlap and leave incompatible top planar patches. This is not a watertight manufacturing solid; physical volume and solid Boolean IoU are undefined. Shell validity must not be confused with solid validity.",
}


def build() -> cq.Shape:
    p = PARAMETERS
    rounded = (
        cq.Workplane("XY").polygon(6, p["corner_diameter"])
        .circle(p["hole_radius"]).extrude(p["height"])
        .edges(">Z").fillet(p["top_fillet"])
    ).val()
    # Keep the source's surface geometry without claiming a valid closed solid.
    return cq.Shell.makeShell(rounded.Faces())


if __name__ == "__main__":
    import sys
    cq.exporters.export(build(), sys.argv[1])
