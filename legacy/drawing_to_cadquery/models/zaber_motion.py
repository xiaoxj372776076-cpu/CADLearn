"""Drawing-only, explicitly approximate reconstructions of four Zaber products.

Dimensions were transcribed from the published PDF sheets. No reference STEP
file, file reader, or network access is used by these builders. The resulting
solids are interface/envelope baselines, not manufacturing-ready assemblies.
"""

from __future__ import annotations

import math

import cadquery as cq


_PDF_ROOT = "cad_corpus/sources/web_manufacturers/assets/"


def _evidence(annotations: dict, derived: dict, assumed: dict) -> dict:
    records = {
        key: {"page": 1, "status": "dimensioned", "annotation": note}
        for key, note in annotations.items()
    }
    records.update({
        key: {"page": 1, "status": "derived", "annotation": note}
        for key, note in derived.items()
    })
    records.update({
        key: {
            "page": 1,
            "status": "assumed_from_view",
            "annotation": note,
            "warning": "Not a dimensioned manufacturing value.",
        }
        for key, note in assumed.items()
    })
    return records


_HL04_DIMENSIONS = {
    "base_length": 146.9,
    "base_width": 68.9,
    "overall_height": 53.0,
    "window_diameter": 17.0,
    "window_center_x": 34.4,
    "window_center_z": 19.2,
    "window_front_y": 8.8,
    "minimum_cable_bend_radius": 25.0,
    "plate_thickness_assumed": 5.0,
    "housing_start_x_assumed": 12.0,
    "housing_length_assumed": 128.0,
    "housing_front_y_assumed": 15.8,
    "housing_width_assumed": 45.0,
    "front_flange_length_assumed": 75.0,
    "rear_flange_start_assumed": 92.0,
    "narrow_flange_front_y_assumed": 11.9,
    "front_flange_back_y_assumed": 60.9,
    "slot_clearance_width_assumed": 3.4,
    "slot_overall_length_assumed": 8.5,
    "slot_front_x_assumed": 6.0,
    "slot_front_y_assumed": 5.0,
    "slot_back_y_assumed": 55.0,
    "slot_middle_x_assumed": 66.0,
    "slot_rear_x_assumed": 104.0,
    "slot_rear_y_assumed": 65.0,
}

_NMS17_DIMENSIONS = {
    "motor_square_side": 42.0,
    "front_to_rear_tip": 107.5,
    "shaft_projection": 20.0,
    "shaft_diameter": 5.0,
    "shaft_flat_thickness": 4.5,
    "pilot_diameter": 22.0,
    "pilot_projection": 1.5,
    "mount_hole_pitch": 31.0,
    "mount_thread_nominal_diameter": 3.0,
    "mount_hole_depth": 4.5,
    "controller_start_x": 21.4,
    "motor_and_controller_height": 62.0,
    "height_including_sensor_connectors": 69.5,
    "sensor_thread_nominal_diameter": 5.0,
    "rear_bus_thread_nominal_diameter": 8.0,
    "motor_axial_length_assumed": 93.0,
    "motor_corner_chamfer_assumed": 2.0,
    "sensor_first_x_assumed": 52.5,
    "sensor_second_x_assumed": 77.5,
    "rear_bus_projection_assumed": 8.0,
    "rear_bus_first_y_assumed": -12.0,
    "rear_bus_second_y_assumed": 0.0,
    "rear_bus_center_z_assumed": 9.0,
    "rear_knob_diameter_assumed": 13.0,
    "rear_knob_center_y_assumed": -10.0,
    "terminal_center_y_assumed": 13.0,
    "terminal_width_assumed": 10.0,
    "terminal_height_assumed": 12.0,
    "rear_control_center_z_assumed": -10.0,
}


def _stage_spec(product_id: str, pdf_hash: str, large: bool) -> dict:
    dimensions = {
        "left_extent_from_stage_center": 240.5 if large else 180.5,
        "right_extent_from_stage_center": 261.4 if large else 201.4,
        "overall_length": 501.9 if large else 381.9,
        "overall_width": 280.5,
        "back_extent_from_stage_center": 150.5,
        "front_extent_from_stage_center": 130.0,
        "carriage_right_extent": 190.0 if large else 130.0,
        "controller_back_extent": 115.0,
        "controller_front_offset_from_base_edge": 118.7,
        "top_surface_height": 29.6,
        "insert_mounting_height": 25.3,
        "bottom_below_mount_datum": 1.0,
        "raised_feature_projection": 5.3,
        "controller_projection_above_top": 7.0,
        "minimum_sample_height": 20.1,
        "insert_nominal_width": 283.0 if large else 160.0,
        "insert_nominal_depth": 110.0,
        "insert_hole_pitch_x": 225.0 if large else 125.0,
        "insert_hole_pitch_y": 106.2,
        "insert_thread_nominal_diameter": 2.0,
        "insert_hole_depth": 3.0 if large else 5.0,
        "top_hole_pitch_x": 25.0,
        "top_hole_pitch_y": 150.0,
        "top_thread_nominal_diameter": 6.0,
        "top_hole_depth": 9.5,
        "base_metric_hole_pitch_x": 225.0,
        "base_metric_hole_pitch_y": 125.0,
        "base_imperial_hole_pitch_x": 228.6,
        "base_imperial_hole_pitch_y": 127.0,
        "base_opening_height": 135.0,
        "cable_guide_hole_pitch_x": 8.0,
        "cable_guide_thread_nominal_diameter": 3.0,
        "cable_guide_hole_depth": 6.0,
        "nominal_upper_travel": 100.0,
        "nominal_lower_travel": 250.0 if large else 130.0,
        "max_upper_hard_stop_travel": 105.0,
        "min_upper_hard_stop_travel": 55.0,
        "max_lower_hard_stop_travel": 260.0 if large else 140.0,
        "min_lower_hard_stop_travel": 140.0 if large else 40.0,
        "base_left_extent_assumed": 228.0 if large else 168.0,
        "base_top_z_assumed": 8.0,
        "base_opening_width_assumed": 220.0,
        "base_mount_clearance_diameter_assumed": 6.6,
        "insert_aperture_width_assumed": 273.0 if large else 150.0,
        "insert_aperture_depth_assumed": 100.0,
        "insert_corner_radius_assumed": 5.0,
        "rail_width_assumed": 12.0,
        "left_wing_front_y_assumed": -52.0,
        "left_wing_back_y_assumed": 78.0,
        "controller_bottom_z_assumed": 10.0,
        "cable_guide_hole_right_inset_assumed": 15.0,
        "cable_guide_hole_y_inset_assumed": 5.0,
    }
    annotated = {
        "left_extent_from_stage_center": "Top view: 240.5 or 180.5 from stage centre to left body edge.",
        "right_extent_from_stage_center": "Top view: 261.4 or 201.4 from stage centre to controller edge.",
        "overall_length": "Top-view overall body dimension: 501.9 or 381.9; undimensioned connectors excluded.",
        "overall_width": "Top-view overall body dimension 280.5.",
        "back_extent_from_stage_center": "Top view: 150.5 from stage centre to back edge.",
        "front_extent_from_stage_center": "Top view: 130.0 from stage centre to front edge.",
        "carriage_right_extent": "Top view: 190.0 or 130.0 from stage centre to right carriage/rail edge.",
        "controller_back_extent": "Top view: 115.0 from stage centre to controller back edge.",
        "controller_front_offset_from_base_edge": "Top view: 118.7 from base front edge to controller front edge.",
        "top_surface_height": "Side view: stage mounting to top surface 29.6.",
        "insert_mounting_height": "Side view: stage mounting to insert mounting surface 25.3.",
        "bottom_below_mount_datum": "Side view: stage mounting to bottom surface 1.0.",
        "raised_feature_projection": "Side view: projection above top surface 5.3.",
        "controller_projection_above_top": "Side view: controller projection above top surface 7.0.",
        "minimum_sample_height": "Side view: minimum stage mounting to sample distance 20.1; recorded clearance, not a solid feature.",
        "insert_nominal_width": "Recess supports 283 x 110 or 160 x 110 microscope stage inserts; nominal supported insert size.",
        "insert_nominal_depth": "Recess supports microscope stage inserts of nominal depth 110.",
        "insert_hole_pitch_x": "4X M2X0.4 on a 106.2 x 225 or 106.2 x 125 grid; long grid direction follows X.",
        "insert_hole_pitch_y": "4X M2X0.4 on a grid with 106.2 transverse spacing.",
        "insert_thread_nominal_diameter": "4X M2X0.4; only nominal major-diameter bore, no helical thread.",
        "insert_hole_depth": "M2 insertion holes: depth 3.0 on ADR250, depth 5.0 on ADR130.",
        "top_hole_pitch_x": "18X or 14X M6X1.0 at 25 x 150 grid spacing; long-axis spacing 25.",
        "top_hole_pitch_y": "Two M6 rows spaced 150.",
        "top_thread_nominal_diameter": "18X or 14X M6X1.0; nominal major-diameter bore only.",
        "top_hole_depth": "Top M6 holes have nominal depth 9.5.",
        "base_metric_hole_pitch_x": "Underside: 225.0 metric mounting grid, 4X holes for M6 screws.",
        "base_metric_hole_pitch_y": "Underside: 125.0 metric mounting grid.",
        "base_imperial_hole_pitch_x": "Underside: 228.6 [9.0 inch] mounting grid for 1/4-20 screws.",
        "base_imperial_hole_pitch_y": "Underside: 127.0 [5.0 inch] mounting grid.",
        "base_opening_height": "Underside-view central opening height 135.0.",
        "cable_guide_hole_pitch_x": "4X M3X0.5 optional cable guide mounting; illustrated paired spacing 8.0.",
        "cable_guide_thread_nominal_diameter": "4X M3X0.5 optional cable guide mounting; nominal bore only.",
        "cable_guide_hole_depth": "Optional cable-guide M3 holes nominal depth 6.0.",
    }
    assumed = {
        key: "Unlabelled envelope or interface detail approximated from the PDF view; see assumptions."
        for key in dimensions if key.endswith("_assumed")
    }
    derived = {
        key: "Page 2 travel table; does not define an internal rail, motor, or alternate solid pose."
        for key in dimensions if "travel" in key
    }
    evidence = _evidence(annotated, {}, assumed)
    for key, note in derived.items():
        evidence[key] = {"page": 2, "status": "dimensioned", "annotation": note}
    return {
        "product_id": product_id,
        "drawing_pdf": _PDF_ROOT + pdf_hash + ".pdf",
        "dimensions_mm": dimensions,
        "dimension_evidence": evidence,
        "top_hole_columns": 9 if large else 7,
        "reconstruction_scope": "Centered-pose external envelope, insert interface and nominal mounting-hole baseline; not an internal XY mechanism or manufacturing assembly.",
        "assumptions": [
            "The central aperture is centered on the drawn stage centre and the carriage is symmetric about X; only the right carriage extent is explicitly dimensioned.",
            "The lower frame top is approximated at Z=8.0; its left edge is estimated from the top view. Internal rails, coils and bearings are not reverse engineered.",
            "The nominal supported insert size is used as a simplified recess. Aperture clearance, 5 mm corner radius and exact counterbore edge geometry are not dimensioned.",
            "Four base slots span the corresponding metric and imperial grid centres; the unlabelled clearance diameter is assumed to be 6.6 mm.",
            "M2/M3/M6 threaded features are represented as nominal-diameter blind cylindrical bores, not thread-profile geometry or verified tap-drill diameters.",
            "The raised rail covers and controller are visible-envelope blocks with explicitly assumed widths, lower height and cable-hole edge offsets.",
            "The PDF specifies motion limits, but only the centered pose is modeled. No assembly sequence, mechanical joint model or internal component identity is inferred.",
        ],
        "omitted_features": [
            "Linear-motor coils, magnets, bearing races, crossed-roller guides, encoder internals and screw hardware.",
            "Undimensioned electrical connectors, their pins and cable chains; optional encoder debris guard.",
            "Manufacturing fillets, tiny repeated rail screws, exact bottom opening scallops and optional adaptor/insert plates.",
            "Motion to page-2 hard-stop poses and structured assembly-process labels.",
        ],
        "coordinate_system": "Millimetres; origin is the page-1 stage-centre crosshair at the recessed stage-mounting datum. +X points to the controller, +Y to the back edge, +Z upwards; bottom surface is Z=-1.",
    }


SPECS = {
    "HL04": {
        "product_id": "HL04",
        "drawing_pdf": _PDF_ROOT + "77cc1436d366ceac8ad886af245bc659407ea1e9d8e141c4354ebf64cfa38c55.pdf",
        "dimensions_mm": _HL04_DIMENSIONS,
        "dimension_evidence": _evidence({
            "base_length": "Top-view plate length 146.9.",
            "base_width": "End-view plate width 68.9.",
            "overall_height": "Side-view height 53.0 from plate underside to housing top.",
            "window_diameter": "Laser output window diameter 17.0; not an outside bezel diameter.",
            "window_center_x": "Side-view window axis is 34.4 from the plate's left edge.",
            "window_center_z": "Side-view window axis is 19.2 above the plate underside.",
            "window_front_y": "End-view 8.8 from plate edge to window front plane.",
            "minimum_cable_bend_radius": "Top-view R25.0 MIN cable bend radius; cable is omitted.",
        }, {}, {
            key: "Unlabelled flange, housing or M3-clearance slot detail approximated from orthographic views."
            for key in _HL04_DIMENSIONS if key.endswith("_assumed")
        }),
        "reconstruction_scope": "External sensor envelope, laser-window location and four approximate M3 mounting slots, excluding cable and optical internals.",
        "assumptions": [
            "Plate thickness 5, housing length 128, housing width 45 and their offsets are visual approximations, not dimensioned values.",
            "The stepped base flange is simplified to straight edges; its unlabelled transitions are approximate.",
            "Four unlabelled M3 mounting slots use an assumed 3.4 x 8.5 clearance profile and approximate positions recorded in dimensions_mm.",
            "The laser window is represented as a flat nominal 17 mm disk reaching the dimensioned front plane; undimensioned bezel geometry is omitted.",
        ],
        "omitted_features": ["Cable, strain relief, electrical connector, exact flange corner radii, bezel, optical cavity and internal components."],
        "coordinate_system": "Millimetres; plate spans X=0..146.9 longitudinally and Y=0..68.9 from the window-side edge, with its underside at Z=0.",
    },
    "X-NMS17": {
        "product_id": "X-NMS17",
        "drawing_pdf": _PDF_ROOT + "728a1bbe2783b7fbc27b9c4808d610695acd525e6dd71c59f2933a2eef15a92b.pdf",
        "dimensions_mm": _NMS17_DIMENSIONS,
        "dimension_evidence": _evidence({
            "motor_square_side": "Front/top views: square 42.0 motor cross-section.",
            "front_to_rear_tip": "Top view: 107.5 from mounting face to farthest rear control/connector projection, not bare motor length.",
            "shaft_projection": "Top view: shaft projects 20.0 from the mounting face.",
            "shaft_diameter": "Shaft diameter 5.0, tolerance +0/-0.012; nominal geometry used.",
            "shaft_flat_thickness": "Side-view D-shaft thickness 4.5 +/-0.15; nominal geometry used.",
            "pilot_diameter": "Front-view pilot diameter 22.0, tolerance +0/-0.033; nominal geometry used.",
            "pilot_projection": "Top view: pilot projection 1.5.",
            "mount_hole_pitch": "Front-view four M3 mounting centres on square 31.0 +/-0.1 grid.",
            "mount_thread_nominal_diameter": "4X M3X0.5; nominal-diameter bore, thread profile not reproduced.",
            "mount_hole_depth": "Front-view M3 mounting-hole depth 4.5.",
            "controller_start_x": "Side view: controller housing begins 21.4 from motor mounting plane.",
            "motor_and_controller_height": "Side view: 62.0 excluding downward sensor plugs.",
            "height_including_sensor_connectors": "Side view: 69.5 including downward sensor connectors.",
            "sensor_thread_nominal_diameter": "Home/Away sensor connectors M5 4 pin female; only nominal envelope cylinders used.",
            "rear_bus_thread_nominal_diameter": "RS-232 next/prev + power connectors M8; only nominal envelope cylinders used.",
        }, {}, {
            key: "Unlabelled motor/controller/connector envelope dimension estimated from the orthographic view."
            for key in _NMS17_DIMENSIONS if key.endswith("_assumed")
        }),
        "reconstruction_scope": "Nominal motor face, D-shaft, pilot and four blind mounting bores; approximate integrated-controller and connector envelopes.",
        "assumptions": [
            "Bare housing length is unlabelled; 93 mm is an explicit visual estimate. 107.5 includes the rear control projection and is not extruded as the motor body length.",
            "The integrated controller extends below the 42 mm motor by 62-42=20 mm; sensor connectors extend another 69.5-62=7.5 mm.",
            "The shaft is centered in the square motor face; its flat is placed on +Z as shown in the side view.",
            "Motor corner chamfers and sensor/rear control positions and outlines are unlabelled approximations recorded in dimensions_mm.",
            "M3 holes and M5/M8 connector envelopes use nominal thread diameters, not tap-drill geometry or detailed electrical connectors.",
        ],
        "omitted_features": ["Windings, rotor, bearing interiors, PCB, helical threads, connector pins, controller seams, LEDs, screw hardware and knob indexing details."],
        "coordinate_system": "Millimetres; front mounting face X=0, rear is +X, shaft is -X. Motor spans Y=-21..21, Z=0..42; shaft centre is Y=0,Z=21 and controller is below the motor.",
    },
    "X-ADR130B100B-SAE53D12": _stage_spec(
        "X-ADR130B100B-SAE53D12",
        "c2aee127411135f2670ff82f8a770a56aed24b90ad57ff6e7a5ed916ab7a21c2",
        False,
    ),
    "X-ADR250B100B-SAE53D12": _stage_spec(
        "X-ADR250B100B-SAE53D12",
        "2b7864a99f334c0258f8b0302bc9cdf718d9a79726d0ad9be0dc2bdaecd84970",
        True,
    ),
}


def _box(x0: float, x1: float, y0: float, y1: float, z0: float, z1: float) -> cq.Workplane:
    return (
        cq.Workplane("XY")
        .box(x1 - x0, y1 - y0, z1 - z0, centered=(False, False, False))
        .translate((x0, y0, z0))
    )


def _z_holes(shape: cq.Workplane, points: list, diameter: float, z: float, depth: float) -> cq.Workplane:
    cutters = cq.Workplane("XY", origin=(0, 0, z)).pushPoints(points).circle(diameter / 2).extrude(-depth)
    return shape.cut(cutters)


def _x_cylinder(diameter: float, x0: float, x1: float, y: float, z: float) -> cq.Workplane:
    return cq.Workplane("YZ", origin=(x0, 0, 0)).center(y, z).circle(diameter / 2).extrude(x1 - x0)


def _build_hl04(d: dict) -> cq.Shape:
    outline = [
        (0, 0),
        (d["front_flange_length_assumed"], 0),
        (d["front_flange_length_assumed"], d["narrow_flange_front_y_assumed"]),
        (d["base_length"], d["narrow_flange_front_y_assumed"]),
        (d["base_length"], d["base_width"]),
        (d["rear_flange_start_assumed"], d["base_width"]),
        (d["rear_flange_start_assumed"], d["front_flange_back_y_assumed"]),
        (0, d["front_flange_back_y_assumed"]),
    ]
    t = d["plate_thickness_assumed"]
    plate = cq.Workplane("XY").polyline(outline).close().extrude(t)
    slot_points = [
        (d["slot_front_x_assumed"], d["slot_front_y_assumed"]),
        (d["slot_front_x_assumed"], d["slot_back_y_assumed"]),
        (d["slot_middle_x_assumed"], d["slot_front_y_assumed"]),
        (d["slot_rear_x_assumed"], d["slot_rear_y_assumed"]),
    ]
    slots = (
        cq.Workplane("XY").pushPoints(slot_points)
        .slot2D(d["slot_overall_length_assumed"], d["slot_clearance_width_assumed"])
        .extrude(t)
    )
    plate = plate.cut(slots)
    x0, y0 = d["housing_start_x_assumed"], d["housing_front_y_assumed"]
    housing = _box(x0, x0 + d["housing_length_assumed"], y0, y0 + d["housing_width_assumed"], t, d["overall_height"])
    # XZ's normal points toward -Y, so the disk terminates at the drawn front plane.
    window = (
        cq.Workplane("XZ", origin=(0, y0, 0))
        .center(d["window_center_x"], d["window_center_z"])
        .circle(d["window_diameter"] / 2)
        .extrude(y0 - d["window_front_y"])
    )
    return plate.union(housing).union(window).val()


def _build_nms17(d: dict) -> cq.Shape:
    side = d["motor_square_side"]
    half = side / 2
    length = d["motor_axial_length_assumed"]
    motor = _box(0, length, -half, half, 0, side).edges("|X").chamfer(d["motor_corner_chamfer_assumed"])
    under = d["motor_and_controller_height"] - side
    controller = _box(d["controller_start_x"], length, -half, half, -under, 0)
    model = motor.union(controller)
    pilot = _x_cylinder(d["pilot_diameter"], -d["pilot_projection"], 0, 0, half)
    shaft = _x_cylinder(d["shaft_diameter"], -d["shaft_projection"], 0, 0, half)
    flat_z = half - d["shaft_diameter"] / 2 + d["shaft_flat_thickness"]
    shaft = shaft.cut(_box(-d["shaft_projection"], 0, -half, half, flat_z, side))
    model = model.union(pilot).union(shaft)
    pitch = d["mount_hole_pitch"] / 2
    holes = [(y, half + dz) for y in (-pitch, pitch) for dz in (-pitch, pitch)]
    bore = cq.Workplane("YZ").pushPoints(holes).circle(d["mount_thread_nominal_diameter"] / 2).extrude(d["mount_hole_depth"])
    model = model.cut(bore)
    sensor_z = side - d["height_including_sensor_connectors"]
    for x in (d["sensor_first_x_assumed"], d["sensor_second_x_assumed"]):
        connector = cq.Workplane("XY", origin=(x, 0, sensor_z)).circle(d["sensor_thread_nominal_diameter"] / 2).extrude(-under - sensor_z)
        model = model.union(connector)
    for y in (d["rear_bus_first_y_assumed"], d["rear_bus_second_y_assumed"]):
        model = model.union(_x_cylinder(
            d["rear_bus_thread_nominal_diameter"], length,
            length + d["rear_bus_projection_assumed"], y, d["rear_bus_center_z_assumed"],
        ))
    model = model.union(_x_cylinder(
        d["rear_knob_diameter_assumed"], length, d["front_to_rear_tip"],
        d["rear_knob_center_y_assumed"], d["rear_control_center_z_assumed"],
    ))
    terminal_y = d["terminal_center_y_assumed"]
    terminal_z = d["rear_control_center_z_assumed"]
    model = model.union(_box(
        length, d["front_to_rear_tip"],
        terminal_y - d["terminal_width_assumed"] / 2,
        terminal_y + d["terminal_width_assumed"] / 2,
        terminal_z - d["terminal_height_assumed"] / 2,
        terminal_z + d["terminal_height_assumed"] / 2,
    ))
    return model.val()


def _build_stage(spec: dict) -> cq.Shape:
    d = spec["dimensions_mm"]
    y0, y1 = -d["front_extent_from_stage_center"], d["back_extent_from_stage_center"]
    x_half = d["carriage_right_extent"]
    base_top = d["base_top_z_assumed"]
    z0 = -d["bottom_below_mount_datum"]
    base = _box(-d["base_left_extent_assumed"], x_half, y0, y1, z0, base_top)
    opening = (
        cq.Workplane("XY", origin=(0, 0, z0))
        .slot2D(d["base_opening_width_assumed"], d["base_opening_height"])
        .extrude(base_top - z0)
    )
    base = base.cut(opening)
    # Four oblique slots accommodate the two drawn mounting grids, not eight holes.
    for sx in (-1, 1):
        for sy in (-1, 1):
            mx, my = sx * d["base_metric_hole_pitch_x"] / 2, sy * d["base_metric_hole_pitch_y"] / 2
            ix, iy = sx * d["base_imperial_hole_pitch_x"] / 2, sy * d["base_imperial_hole_pitch_y"] / 2
            span = math.hypot(ix - mx, iy - my)
            slot = (
                cq.Workplane("XY", origin=(0, 0, z0)).center((mx + ix) / 2, (my + iy) / 2)
                .slot2D(span + d["base_mount_clearance_diameter_assumed"], d["base_mount_clearance_diameter_assumed"], math.degrees(math.atan2(iy - my, ix - mx)))
                .extrude(base_top - z0)
            )
            base = base.cut(slot)
    wing = _box(
        -d["left_extent_from_stage_center"], -d["base_left_extent_assumed"],
        d["left_wing_front_y_assumed"], d["left_wing_back_y_assumed"], z0, base_top,
    )
    carriage = _box(-x_half, x_half, y0, d["controller_back_extent"], base_top, d["top_surface_height"])
    aperture = (
        cq.Workplane("XY", origin=(0, 0, base_top))
        .rect(d["insert_aperture_width_assumed"], d["insert_aperture_depth_assumed"])
        .extrude(d["top_surface_height"] - base_top)
        .edges("|Z").fillet(d["insert_corner_radius_assumed"])
    )
    pocket = (
        cq.Workplane("XY", origin=(0, 0, d["insert_mounting_height"]))
        .rect(d["insert_nominal_width"], d["insert_nominal_depth"])
        .extrude(d["top_surface_height"] - d["insert_mounting_height"])
        .edges("|Z").fillet(d["insert_corner_radius_assumed"])
    )
    carriage = carriage.cut(aperture).cut(pocket)
    count = spec["top_hole_columns"]
    top_points = [
        ((column - (count - 1) / 2) * d["top_hole_pitch_x"], row * d["top_hole_pitch_y"] / 2)
        for column in range(count) for row in (-1, 1)
    ]
    carriage = _z_holes(carriage, top_points, d["top_thread_nominal_diameter"], d["top_surface_height"], d["top_hole_depth"])
    insert_points = [
        (sx * d["insert_hole_pitch_x"] / 2, sy * d["insert_hole_pitch_y"] / 2)
        for sx in (-1, 1) for sy in (-1, 1)
    ]
    carriage = _z_holes(carriage, insert_points, d["insert_thread_nominal_diameter"], d["insert_mounting_height"], d["insert_hole_depth"])
    model = base.union(wing).union(carriage)
    rail_z = d["top_surface_height"] + d["raised_feature_projection"]
    for sx in (-1, 1):
        rail_x0 = -x_half if sx < 0 else x_half - d["rail_width_assumed"]
        model = model.union(_box(rail_x0, rail_x0 + d["rail_width_assumed"], y0, d["controller_back_extent"], d["top_surface_height"], rail_z))
    control_y0 = y0 + d["controller_front_offset_from_base_edge"]
    control_top = d["top_surface_height"] + d["controller_projection_above_top"]
    controller = _box(x_half, d["right_extent_from_stage_center"], control_y0, d["controller_back_extent"], d["controller_bottom_z_assumed"], control_top)
    cable_right_x = d["right_extent_from_stage_center"] - d["cable_guide_hole_right_inset_assumed"]
    cable_points = [
        (x, y)
        for x in (cable_right_x, cable_right_x - d["cable_guide_hole_pitch_x"])
        for y in (control_y0 + d["cable_guide_hole_y_inset_assumed"], d["controller_back_extent"] - d["cable_guide_hole_y_inset_assumed"])
    ]
    controller = _z_holes(controller, cable_points, d["cable_guide_thread_nominal_diameter"], control_top, d["cable_guide_hole_depth"])
    return model.union(controller).val()


def build(product_id: str) -> cq.Shape:
    """Build from the PDF-derived SPECS only; never load a reference model."""
    if product_id not in SPECS:
        raise ValueError(f"Unsupported Zaber product: {product_id}")
    spec = SPECS[product_id]
    if product_id == "HL04":
        return _build_hl04(spec["dimensions_mm"])
    if product_id == "X-NMS17":
        return _build_nms17(spec["dimensions_mm"])
    return _build_stage(spec)
