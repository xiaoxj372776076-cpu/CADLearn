"""Geometry-only recovery of the three separate solids in 4_hinge.step.

Dimensions are in millimetres. The native STEP coordinate system is retained.
"""

import math
import sys

import cadquery as cq


PARAMETERS = {
    "leaf_width": 68.61,
    "leaf_thickness": 3.43,
    "leaf_height": 102.92,
    "hole_centres_xz": ((17.152, -17.153), (17.152, 17.153)),
    "hole_radius": 1.8,
    "countersink_radius": 3.6,
    "countersink_included_angle_deg": 82.0,
    "barrel_axis_x": 40.31,
    "barrel_outer_radius": 6.005,
    "barrel_bore_radius": 3.0,
    "barrel_z_intervals": ((3.43, 44.6), (-44.6, -3.43)),
}

RECOVERY_NOTES = {
    "method": "Analytic box, cylindrical bores, conical countersinks, and two annular extrusions recovered from STEP faces.",
    "observations": [
        "Three solids are present: a centred rectangular leaf and two hollow barrels sharing the Z axis at X=40.31, Y=0.",
        "Both barrels have length 41.17 and radii 6.005/3.0. They only touch the leaf along a tangent and remain independent solids.",
        "The two 1.8-radius holes run along Y at X=17.152, Z=+/-17.153. Their +Y entries have 3.6-radius, 82-degree countersinks.",
        "All boundary surfaces are planar, cylindrical, or conical; there are no inferred blend or spline surfaces.",
    ],
    "assumptions": [
        "The measured cone half-angle is interpreted as 41 degrees, giving an 82-degree included angle.",
        "The named hinge is reconstructed as the simplified three-solid STEP rather than a complete mechanical hinge.",
    ],
    "limitations": [
        "No second leaf, pin, or knuckle attachment is supplied by the STEP, so none is added.",
        "The original feature ordering and the split semicylindrical seam faces cannot be uniquely inferred from geometry.",
    ],
}


def build() -> cq.Shape:
    p = PARAMETERS
    half_thickness = p["leaf_thickness"] / 2.0
    leaf = (
        cq.Workplane("XY")
        .box(p["leaf_width"], p["leaf_thickness"], p["leaf_height"])
        .val()
    )
    countersink_depth = (
        p["countersink_radius"] - p["hole_radius"]
    ) / math.tan(math.radians(p["countersink_included_angle_deg"] / 2.0))
    for x, z in p["hole_centres_xz"]:
        bore = cq.Solid.makeCylinder(
            p["hole_radius"],
            p["leaf_thickness"],
            cq.Vector(x, -half_thickness, z),
            cq.Vector(0, 1, 0),
        )
        sink = cq.Solid.makeCone(
            p["countersink_radius"],
            p["hole_radius"],
            countersink_depth,
            cq.Vector(x, half_thickness, z),
            cq.Vector(0, -1, 0),
        )
        leaf = leaf.cut(bore).cut(sink)

    solids = [leaf]
    for z_start, z_end in p["barrel_z_intervals"]:
        barrel = (
            cq.Workplane("XY", origin=(p["barrel_axis_x"], 0, z_start))
            .circle(p["barrel_outer_radius"])
            .circle(p["barrel_bore_radius"])
            .extrude(z_end - z_start)
            .val()
        )
        solids.append(barrel)
    # Tangency is not a volumetric connection; preserve the measured three solids.
    return cq.Compound.makeCompound(solids)


if __name__ == "__main__":
    cq.exporters.export(build(), sys.argv[1] if len(sys.argv) > 1 else "04_hinge.step")
