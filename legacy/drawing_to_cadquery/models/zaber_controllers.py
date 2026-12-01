"""PDF-only exterior proxies for the base E-MCC1, E-MCC2 and E-MCC3.

No reference STEP is read by this module.  Dimensions explicitly annotated in
the manufacturer PDFs are separated from projection estimates in SPECS.
The housing is a filled exterior proxy, not a recovered sheet-metal enclosure.
"""

from copy import deepcopy

import cadquery as cq


_COMMON_DIMENSIONS = {
    "flange_width": 160.0,
    "overall_width_with_estop_disabler": 162.0,
    "body_width": 136.0,
    "body_depth_including_flange": 98.0,
    "rear_flange_thickness": 3.2,
    "overall_depth_with_knob": 112.6,
    "mount_slot_horizontal_spacing": 150.0,
    "side_cable_clearance": 60.0,
    "front_cable_clearance": 90.0,
    "analog_terminal_pitch": 3.5,
    "digital_terminal_pitch": 3.5,
    "regen_terminal_pitch": 3.5,
    "estop_terminal_pitch": 3.5,
    "power_terminal_pitch": 5.0,
    "motor_thread_nominal_diameter": 12.0,
    "ground_thread_nominal_diameter": 4.0,
    "mount_slot_radius": 3.8,
    "flange_corner_radius": 3.0,
    "knob_center_x": -50.7,
    "knob_lowest_center_z": 32.2,
    "knob_mount_diameter": 15.0,
    "knob_diameter": 12.5,
    "knob_mount_projection": 2.0,
    "motor_center_x": -16.7,
    "motor_lowest_center_z": 33.6,
    "motor_flange_diameter": 16.0,
    "motor_flange_projection": 2.5,
    "motor_barrel_diameter": 14.0,
    "motor_total_projection": 13.0,
    "connector_row_pitch": 18.6,
    "dsub_center_x": 25.3,
    "dsub_lowest_center_z": 31.2,
    "dsub_top_width": 25.6,
    "dsub_bottom_width": 23.0,
    "dsub_height": 8.9,
    "dsub_projection": 6.0,
    "dsub_boss_pitch": 33.3,
    "dsub_boss_diameter": 5.5,
    "power_center_x": 54.7,
    "power_lowest_center_z": 30.0,
    "power_width": 11.0,
    "power_height": 8.5,
    "power_projection": 6.0,
    "analog_center_x": -42.3,
    "analog_width": 29.7,
    "digital_center_x": -8.0,
    "digital_width": 36.7,
    "regen_center_x": 21.0,
    "regen_width": 10.0,
    "io_center_z": 11.6,
    "io_height": 8.0,
    "io_projection": 2.0,
    "side_rj45_front_center_y": 37.0,
    "side_rj45_rear_center_y": 54.5,
    "side_rj45_center_z": 11.0,
    "side_rj45_width": 16.0,
    "side_rj45_height": 14.0,
    "side_usb_center_y": 17.3,
    "side_usb_center_z": 10.8,
    "side_usb_width": 11.0,
    "side_usb_height": 10.0,
    "estop_center_y": 72.0,
    "estop_center_z": 11.3,
    "estop_width_y": 14.0,
    "estop_height": 11.0,
    "outline_recess_depth": 1.0,
}

_ANNOTATIONS = {
    "flange_width": (2, "Top view: 160.0 across the rear mounting flange."),
    "overall_width_with_estop_disabler": (
        2, "Top view: 162.0 includes the E-stop disabler on the left."
    ),
    "body_width": (2, "Top view: 136.0 across the main enclosure."),
    "body_depth_including_flange": (
        2, "Top view: 98.0 from the rear flange to the front enclosure face."
    ),
    "rear_flange_thickness": (2, "Top view: 3.2 on the rear mounting flange."),
    "overall_depth_with_knob": (
        2, "Side view: 112.6 from the rear flange to the knob extremity."
    ),
    "mount_slot_horizontal_spacing": (
        2, 'Front view: 150.0 [6 inches] between mounting slot centerlines.'
    ),
    "side_cable_clearance": (
        2, "60.0 minimum recommended cable clearance; not an entity dimension."
    ),
    "front_cable_clearance": (
        2, "90.0 minimum recommended cable clearance; not an entity dimension."
    ),
    "analog_terminal_pitch": (1, "Analog I/O: 8-pin, 3.5 mm pitch."),
    "digital_terminal_pitch": (1, "Digital I/O: 10-pin, 3.5 mm pitch."),
    "regen_terminal_pitch": (1, "External regen resistor: 2-pin, 3.5 mm pitch."),
    "estop_terminal_pitch": (1, "E-stop: 4-pin, 3.5 mm pitch."),
    "power_terminal_pitch": (1, "Power: 2-pin, 5 mm pitch."),
    "motor_thread_nominal_diameter": (
        1, "6 Amp motor connector: M12, 4-pin female; nominal thread only."
    ),
    "ground_thread_nominal_diameter": (
        1, "Chassis ground connection: M4 screw; nominal thread only."
    ),
}

_PDFS = {
    "E-MCC1": (
        "bb5870cb3dab0e6d6fb91d10b8e141a7cc6895db2370fbe1e641ad4563513874.pdf",
        "DWG 4514 R01B", 44.3, 25.0, 1,
    ),
    "E-MCC2": (
        "dfbbf9a52dae1719f3676934cda75b6bde26335c893533ce823c5b1fd139968a.pdf",
        "DWG 4815 R01A", 62.9, 50.0, 2,
    ),
    "E-MCC3": (
        "9607e142d76d7e2a7da5842d7b652eab194b40982860b51cad5e88dcb0e43a48.pdf",
        "DWG 4816 R01A", 81.5, 50.0, 3,
    ),
}


def _spec(product_id, pdf_name, revision, height, vertical_spacing, axes):
    dimensions = deepcopy(_COMMON_DIMENSIONS)
    dimensions.update({
        "height": height,
        "mount_slot_vertical_spacing": vertical_spacing,
        "knob_total_projection": (
            dimensions["overall_depth_with_knob"]
            - dimensions["body_depth_including_flange"]
        ),
    })
    evidence = {
        key: {
            "pdf_page": page,
            "kind": "explicit_annotation",
            "annotation": annotation,
        }
        for key, (page, annotation) in _ANNOTATIONS.items()
    }
    evidence["height"] = {
        "pdf_page": 2, "kind": "explicit_annotation",
        "annotation": f"Front view: overall height {height:.1f} mm.",
    }
    evidence["mount_slot_vertical_spacing"] = {
        "pdf_page": 2, "kind": "explicit_annotation",
        "annotation": (
            f"Front view: {vertical_spacing:.1f} mm between slot centerlines."
        ),
    }
    evidence["knob_total_projection"] = {
        "pdf_page": 2, "kind": "derived_from_explicit_annotations",
        "annotation": "112.6 minus 98.0 = 14.6 mm; projection of longest knob.",
    }
    for key in dimensions.keys() - evidence.keys():
        evidence[key] = {
            "pdf_page": 2,
            "kind": (
                "visualization_assumption" if key == "outline_recess_depth"
                else "scaled_projection_estimate"
            ),
            "annotation": (
                "Unannotated depth: 1 mm shallow exterior visualization cut; "
                "not a recovered wall thickness or socket cavity."
                if key == "outline_recess_depth"
                else "Unannotated front/side/top outline, scaled using the "
                "160/136/98 mm annotations; checked visually on all three PDFs."
            ),
            "manufacturing_dimension_verified": False,
            "estimated_uncertainty_mm": (
                None if key == "outline_recess_depth" else 0.5
            ),
        }
    return {
        "product_id": product_id,
        "drawing_path": "cad_corpus/sources/web_manufacturers/assets/" + pdf_name,
        "drawing_revision": revision,
        "dimensions_mm": dimensions,
        "dimension_evidence": evidence,
        "axis_count": axes,
        "reconstruction_scope": (
            "PDF-only exterior envelope, rear mounting flange with four open "
            "clearance slots, simplified knobs and connector outlines."
        ),
        "coordinate_system": {
            "origin": "Center of the lower edge of the main front face.",
            "x": "Left to right in the PDF front view.",
            "y": "From the front face toward the rear mounting flange.",
            "z": "From the lower edge toward the upper edge.",
            "front_face_y_mm": 0.0,
            "rear_extremity_y_mm": 98.0,
        },
        "assumptions": [
            "The enclosure is a filled exterior proxy. No housing wall "
            "thickness, internal volume or material mass is inferred.",
            "Unannotated slot width, corner radii, connector sizes and "
            "positions are scaled-projection estimates, not exact truth. "
            "The recorded 0.5 mm is a working digitization allowance, not "
            "a verified error bound.",
            "Mounting slot centers are symmetric in height, as shown; "
            "metric annotations take precedence over rounded inch labels.",
            "The 98 mm dimension includes the 3.2 mm rear flange; the "
            "remaining proxy enclosure depth is 94.8 mm.",
            "The 112.6 mm side-view extremity is the manual knob. "
            "Other connector projections are unannotated estimates.",
            "Side RJ45 and USB outlines are shallow 1 mm visualization "
            "cuts into the filled proxy, not actual socket cavities.",
            "Page 1 identifies the base model's encoder output as None. "
            "The optional T8 connectors shown in the drawing are excluded.",
            "The separately sold cables and 60/90 mm cable clearances "
            "are not part of the modeled physical envelope.",
        ],
        "omitted_features": [
            "Enclosure hollowing, sheet thickness, extrusion cross-section, "
            "cover seams, material and mass.",
            "Connector contacts, socket internals, keys, thread helices, "
            "mounting hardware and electrical functionality.",
            "Fastener heads, ground screw, LEDs and their unannotated holes.",
            "Optional encoder output connectors for T7/T8/T15/T16 variants.",
            "Unannotated exact edge fillets, connector corner radii and "
            "the small mounting-slot entry radii.",
            "Cables, external regen resistor and installation accessories.",
        ],
        "reference_step_used_for_reconstruction": False,
        "manufacturing_ready": False,
    }


SPECS = {product: _spec(product, *data) for product, data in _PDFS.items()}


def _box(x0, x1, y0, y1, z0, z1):
    return (
        cq.Workplane("XY")
        .box(x1 - x0, y1 - y0, z1 - z0, centered=(False, False, False))
        .translate((x0, y0, z0))
        .val()
    )


def _front_plane(x, z, y=0.0):
    return cq.Plane(origin=(x, y, z), xDir=(1, 0, 0), normal=(0, -1, 0))


def _circle(x, z, diameter, projection, y=0.0):
    return (
        cq.Workplane(_front_plane(x, z, y))
        .circle(diameter / 2.0).extrude(projection).val()
    )


def _front_box(x, z, width, height, projection):
    return (
        cq.Workplane(_front_plane(x, z))
        .rect(width, height).extrude(projection).val()
    )


def build(product_id) -> cq.Shape:
    """Build only from SPECS; no file reads, network calls or STEP imports."""
    if product_id not in SPECS:
        raise ValueError(f"Unsupported base controller: {product_id!r}")
    spec = SPECS[product_id]
    d = spec["dimensions_mm"]
    h = d["height"]
    half_body = d["body_width"] / 2.0
    half_flange = d["flange_width"] / 2.0
    rear = d["body_depth_including_flange"]
    flange_front = rear - d["rear_flange_thickness"]
    body = _box(-half_body, half_body, 0.0, flange_front, 0.0, h)
    flange = _box(-half_flange, half_flange, flange_front, rear, 0.0, h)
    flange = (
        cq.Workplane(obj=flange).edges("|Y")
        .fillet(d["flange_corner_radius"]).val()
    )

    slot_r = d["mount_slot_radius"]
    for side in (-1, 1):
        x = side * d["mount_slot_horizontal_spacing"] / 2.0
        for vertical in (-1, 1):
            z = h / 2.0 + vertical * d["mount_slot_vertical_spacing"] / 2.0
            round_end = cq.Solid.makeCylinder(
                slot_r, d["rear_flange_thickness"] + 2.0,
                cq.Vector(x, flange_front - 1.0, z), cq.Vector(0, 1, 0),
            )
            outer_x = side * (half_flange + 1.0)
            opening = _box(
                min(x, outer_x), max(x, outer_x), flange_front - 1.0,
                rear + 1.0, z - slot_r, z + slot_r,
            )
            flange = flange.cut(round_end.fuse(opening))

    # Only the visible exterior silhouettes are cut; their depths are unknown.
    side_profiles = [
        (
            d["side_rj45_front_center_y"], d["side_rj45_center_z"],
            d["side_rj45_width"], d["side_rj45_height"],
        ),
        (
            d["side_rj45_rear_center_y"], d["side_rj45_center_z"],
            d["side_rj45_width"], d["side_rj45_height"],
        ),
        (
            d["side_usb_center_y"], d["side_usb_center_z"],
            d["side_usb_width"], d["side_usb_height"],
        ),
    ]
    for y, z, width, height in side_profiles:
        body = body.cut(_box(
            -half_body - 1.0, -half_body + d["outline_recess_depth"],
            y - width / 2.0, y + width / 2.0,
            z - height / 2.0, z + height / 2.0,
        ))

    body = body.fuse(flange)
    estop_min_x = (
        half_flange - d["overall_width_with_estop_disabler"]
    )
    features = [_box(
        estop_min_x, -half_body,
        d["estop_center_y"] - d["estop_width_y"] / 2.0,
        d["estop_center_y"] + d["estop_width_y"] / 2.0,
        d["estop_center_z"] - d["estop_height"] / 2.0,
        d["estop_center_z"] + d["estop_height"] / 2.0,
    )]

    for row in range(spec["axis_count"]):
        row_offset = row * d["connector_row_pitch"]
        knob_z = d["knob_lowest_center_z"] + row_offset
        features.append(_circle(
            d["knob_center_x"], knob_z, d["knob_mount_diameter"],
            d["knob_mount_projection"],
        ))
        features.append(_circle(
            d["knob_center_x"], knob_z, d["knob_diameter"],
            d["knob_total_projection"] - d["knob_mount_projection"],
            y=-d["knob_mount_projection"],
        ))
        motor_z = d["motor_lowest_center_z"] + row_offset
        features.append(
            cq.Workplane(_front_plane(d["motor_center_x"], motor_z))
            .polygon(6, d["motor_flange_diameter"])
            .extrude(d["motor_flange_projection"]).val()
        )
        features.append(_circle(
            d["motor_center_x"], motor_z, d["motor_barrel_diameter"],
            d["motor_total_projection"] - d["motor_flange_projection"],
            y=-d["motor_flange_projection"],
        ))
        dsub_z = d["dsub_lowest_center_z"] + row_offset
        top = d["dsub_top_width"] / 2.0
        bottom = d["dsub_bottom_width"] / 2.0
        hh = d["dsub_height"] / 2.0
        features.append(
            cq.Workplane(_front_plane(d["dsub_center_x"], dsub_z))
            .polyline([(-bottom, -hh), (bottom, -hh), (top, hh), (-top, hh)])
            .close().extrude(d["dsub_projection"]).val()
        )
        for side in (-1, 1):
            boss_x = d["dsub_center_x"] + side * d["dsub_boss_pitch"] / 2.0
            features.append(
                cq.Workplane(_front_plane(boss_x, dsub_z))
                .polygon(6, d["dsub_boss_diameter"])
                .extrude(d["dsub_projection"]).val()
            )
        features.append(_front_box(
            d["power_center_x"], d["power_lowest_center_z"] + row_offset,
            d["power_width"], d["power_height"], d["power_projection"],
        ))

    for terminal in ("analog", "digital", "regen"):
        features.append(_front_box(
            d[f"{terminal}_center_x"], d["io_center_z"],
            d[f"{terminal}_width"], d["io_height"], d["io_projection"],
        ))
    return body.fuse(*features).clean()
