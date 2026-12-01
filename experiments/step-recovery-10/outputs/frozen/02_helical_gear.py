"""Profile-based, geometry-only recovery of the faceted gear STEP.

The compact involute-compatible fit below was inferred from STEP vertices, not
from a source program. The reference sides are ruled patches between two
faceted end profiles, not a smooth helical sweep.
"""

import math
import sys

import cadquery as cq
from OCP.BRepOffsetAPI import BRepOffsetAPI_ThruSections


PARAMETERS = {
    "axis": "X",
    "width": 11.65,
    "tooth_count": 26,
    "pitch_radius": 22.75,
    "tip_radius": 24.50,
    "root_radius": 20.9504,
    "pressure_angle_degrees": 20.0,
    "involute_segments": 5,
    "coordinate_decimals": 3,
    "end_rotation_degrees": 10.68,
    "loft_vertex_shift": -13,
    "satellite_hole_radius": 2.16,
    "satellite_hole_pitch_radius": 15.80,
    "bore_radius": 2.205,
    "keyway_width": 0.83,
    "keyway_top_z": 2.7055,
}

RECOVERY_NOTES = {
    "method": (
        "Profile-based recovery from STEP end vertices: a compact involute-compatible "
        "fit generates 14 straight-edge vertices per tooth, repeated 26 times. "
        "The measured endpoint correspondence defines a ruled two-section loft."
    ),
    "observations": [
        "The X-axis end faces are at x=0 and x=11.65; each outer wire has 364 line edges.",
        "A pitch radius of 22.75, pressure angle of 20 degrees, and five involute "
        "segments reproduce all non-root start vertices after rounding to 0.001.",
        "Root radius values in [20.9502769733, 20.9505] reproduce all quantized "
        "root vertices; 20.9504 is a representative fit inside that interval.",
        "The end contour is the rounded start contour rotated by 10.68 degrees, "
        "then rounded again to 0.001. Both recovered endpoint vertex sets match STEP.",
        "Every lateral outer face is a degree-(1,1) B-spline with two by two poles. "
        "Its end vertex is shifted by -13 indices relative to the rotated start list.",
        "Four axial holes of radius 2.16 lie on radius 15.80 at the Y/Z cardinal points.",
        "The axial bore has radius 2.205 and a +Z keyway, width 0.83, ending at z=2.7055.",
    ],
    "assumptions": [
        "STEP units are treated as millimeters; the original world orientation is retained.",
        "The chosen involute-compatible formula is one editable parameterization "
        "of the measured polygon, not evidence of a unique generating algorithm.",
        "Root-radius precision beyond the measured rounding interval is not identifiable.",
    ],
    "limitations": [
        "This preserves a faceted profile and ruled loft, including its nonuniform "
        "vertex correspondence; it is not a manufacturing-grade analytic helical gear.",
        "Geometry equivalence cannot recover the original program or feature history.",
    ],
}


def _rotate(point, angle):
    y, z = point
    return (y * math.cos(angle) - z * math.sin(angle), y * math.sin(angle) + z * math.cos(angle))


def _tooth_profile():
    """Generate one 14-vertex tooth in the measured Y/Z plane."""
    p = PARAMETERS
    pressure = math.radians(p["pressure_angle_degrees"])
    base_radius = p["pitch_radius"] * math.cos(pressure)
    half_tooth = math.pi / (2 * p["tooth_count"]) + math.tan(pressure) - pressure
    end_t = math.sqrt((p["tip_radius"] / base_radius) ** 2 - 1)
    half = [_rotate((p["root_radius"], 0), -math.pi / p["tooth_count"])]
    for i in range(p["involute_segments"] + 1):
        t = end_t * i / p["involute_segments"]
        involute = (
            base_radius * (math.cos(t) + t * math.sin(t)),
            base_radius * (math.sin(t) - t * math.cos(t)),
        )
        half.append(_rotate(involute, -half_tooth))
    half.append((p["tip_radius"], 0))
    return half + [(y, -z) for y, z in half[-2:0:-1]]


def _profile_sections():
    p = PARAMETERS
    digits = p["coordinate_decimals"]
    start = [
        tuple(round(value, digits) for value in _rotate(point, tooth * math.tau / p["tooth_count"]))
        for tooth in range(p["tooth_count"])
        for point in _tooth_profile()
    ]
    angle = math.radians(p["end_rotation_degrees"])
    rotated = [tuple(round(value, digits) for value in _rotate(point, angle)) for point in start]
    shift = p["loft_vertex_shift"]
    end = [rotated[(index + shift) % len(rotated)] for index in range(len(rotated))]
    return start, end


def build() -> cq.Shape:
    """Build a new solid from editable dimensions; never import reference geometry."""
    p = PARAMETERS
    sections = _profile_sections()
    wires = [
        cq.Wire.makePolygon([cq.Vector(x, y, z) for y, z in points], close=True)
        for x, points in zip((0.0, p["width"]), sections)
    ]
    loft = BRepOffsetAPI_ThruSections(True, True)
    # Automatic wire realignment would lose the measured vertex-to-vertex map.
    loft.CheckCompatibility(False)
    for wire in wires:
        loft.AddWire(wire.wrapped)
    loft.Build()
    shape = cq.Shape.cast(loft.Shape())

    pitch = p["satellite_hole_pitch_radius"]
    for y, z in ((pitch, 0), (0, pitch), (-pitch, 0), (0, -pitch)):
        hole = cq.Solid.makeCylinder(p["satellite_hole_radius"], p["width"], cq.Vector(0, y, z), cq.Vector(1, 0, 0))
        shape = shape.cut(hole)

    half_key = p["keyway_width"] / 2
    intersection_z = math.sqrt(p["bore_radius"] ** 2 - half_key**2)
    bore = (
        cq.Workplane("YZ")
        .moveTo(half_key, intersection_z)
        .threePointArc((0, -p["bore_radius"]), (-half_key, intersection_z))
        .lineTo(-half_key, p["keyway_top_z"])
        .lineTo(half_key, p["keyway_top_z"])
        .close()
        .extrude(p["width"])
        .val()
    )
    return shape.cut(bore)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: 02_helical_gear.py output.step")
    cq.exporters.export(build(), sys.argv[1])
