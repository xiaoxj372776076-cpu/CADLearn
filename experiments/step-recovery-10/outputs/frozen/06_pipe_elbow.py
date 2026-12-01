"""Analytic recovery of the hollow flanged 90-degree pipe elbow.

Dimensions are in millimetres. Positive Z inlet turns towards positive X.
"""

import math
import sys

import cadquery as cq


PARAMETERS = {
    "bend_radius": 29.87,
    "bend_start_z": 27.88,
    "bend_angle_deg": 90.0,
    "pipe_outer_radius": 13.94,
    "bore_radius": 10.94,
    "collar_radius": 17.44,
    "flange_radius": 27.88,
    "inlet_straight_length": 26.486,
    "outlet_straight_length": 27.183,
    "collar_length": 7.697,
    "flange_thickness": 5.53,
}

RECOVERY_NOTES = {
    "method": "Annular profile revolved through 90 degrees about the measured bend axis, joined to analytic annular straight sections and stepped end flanges.",
    "observations": [
        "The curved surfaces are exact concentric tori with major radius 29.87 and minor radii 13.94/10.94.",
        "The bend axis is parallel to Y through (29.87, 0, 27.88). Its centreline runs from (0, 0, 27.88) to (29.87, 0, 57.75).",
        "Straight tube, collar, and flange radii are 13.94, 17.44, and 27.88. The bore remains 10.94 through both ends.",
        "The inlet straight length is 26.486 and the outlet straight length is 27.183; the 0.697 asymmetry is retained.",
        "Both collars have length 7.697 and both flanges have thickness 5.53. No bolt holes, threads, or blends are visible.",
    ],
    "assumptions": [
        "Circular face intervals differing from pi/2 by STEP round-off are treated as exactly 90 degrees.",
        "The measured straight lengths are independent rather than constrained to match each other.",
    ],
    "limitations": [
        "This represents the supplied smooth-bore stepped flange geometry, not a standardised fitting with unobserved bolt holes or threads.",
        "The source feature history is ambiguous; revolve plus annular extrusions is one editable equivalent construction.",
    ],
}


def _annulus(radius, bore_radius, start, direction, length):
    outer = cq.Solid.makeCylinder(radius, length, cq.Vector(*start), cq.Vector(*direction))
    inner = cq.Solid.makeCylinder(bore_radius, length, cq.Vector(*start), cq.Vector(*direction))
    return outer.cut(inner)


def build() -> cq.Shape:
    p = PARAMETERS
    radius = p["bend_radius"]
    start_z = p["bend_start_z"]
    body = (
        cq.Workplane("XY", origin=(0, 0, start_z))
        .circle(p["pipe_outer_radius"])
        .circle(p["bore_radius"])
        .revolve(p["bend_angle_deg"], (radius, 0), (radius, 1))
        .val()
    )

    z3 = start_z
    z2 = z3 - p["inlet_straight_length"]
    z1 = z2 - p["collar_length"]
    z0 = z1 - p["flange_thickness"]
    inlet_sections = (
        (p["flange_radius"], z0, z1),
        (p["collar_radius"], z1, z2),
        (p["pipe_outer_radius"], z2, z3),
    )
    for outer_radius, begin, end in inlet_sections:
        body = body.fuse(
            _annulus(outer_radius, p["bore_radius"], (0, 0, begin), (0, 0, 1), end - begin)
        )

    angle = math.radians(p["bend_angle_deg"])
    outlet_start = cq.Vector(radius * (1 - math.cos(angle)), 0, start_z + radius * math.sin(angle))
    outlet_direction = cq.Vector(math.sin(angle), 0, math.cos(angle))
    outlet_sections = (
        (p["pipe_outer_radius"], p["outlet_straight_length"]),
        (p["collar_radius"], p["collar_length"]),
        (p["flange_radius"], p["flange_thickness"]),
    )
    for outer_radius, length in outlet_sections:
        body = body.fuse(
            _annulus(outer_radius, p["bore_radius"], outlet_start.toTuple(), outlet_direction.toTuple(), length)
        )
        outlet_start = outlet_start + outlet_direction * length
    return body.clean()


if __name__ == "__main__":
    cq.exporters.export(build(), sys.argv[1] if len(sys.argv) > 1 else "06_pipe_elbow.step")
