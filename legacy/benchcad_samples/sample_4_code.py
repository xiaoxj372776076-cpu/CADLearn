import cadquery as cq

result = (
    cq.Workplane("XZ")
    .circle(28.0)
    .extrude(4.0)
    .faces(">Y").workplane()
    .circle(15.5)
    .cutThruAll()
    .edges(">Z or <Z")
    .fillet(0.4)
)

# Export
show_object(result)