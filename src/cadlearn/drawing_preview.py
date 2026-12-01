"""Real, bounded PDF/DXF/STL previews without following external resources.

PDF and DXF thumbnails are 2D views, not CAD solids or feature-tree evidence.
STL is checked as triangle-surface data; units and watertightness remain unknown.
Run this worker inside the caller's process timeout for native drawing parsers.
"""

from __future__ import annotations

import argparse
import base64
import io
import json
import math
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile

import numpy as np
from PIL import Image, ImageOps

from .asset_preview import (
    MAX_INPUT_BYTES,
    MAX_LINE_BYTES,
    MAX_TRIANGLES,
    MAX_VERTICES,
    _check_mesh,
    _mesh_bounds,
    _thumbnail,
)


MAX_DXF_ENTITIES = 50_000
MAX_DXF_DEPTH = 32
PDF_RENDER_TIMEOUT = 60
_PNG_PREFIX = "data:image/png;base64,"
_EXTERNAL_DXF_TYPES = {
    "IMAGE", "PDFUNDERLAY", "DWFUNDERLAY", "DGNUNDERLAY",
    "OLE2FRAME", "ACAD_PROXY_ENTITY", "VIEWPORT",
}


def _empty_report():
    return {
        "preview_status": "failed",
        "thumbnail": None,
        "geometry": {
            "valid": None, "solids": None, "faces": None,
            "bounds": None, "unit": "unknown", "vertices": None, "triangles": None,
        },
        "mesh": None,
        "warnings": [],
    }


def _png_thumbnail(png, size):
    with Image.open(io.BytesIO(png)) as source:
        if source.width < 1 or source.height < 1 or source.width * source.height > 4096 * 4096:
            raise ValueError("Rendered image dimensions exceed the thumbnail limit")
        source.load()
        image = source.convert("RGBA")
        fitted = ImageOps.contain(image, (size, size), Image.Resampling.LANCZOS)
        canvas = Image.new("RGBA", (size, size), (245, 246, 239, 255))
        canvas.alpha_composite(fitted, ((size - fitted.width) // 2, (size - fitted.height) // 2))
        output = io.BytesIO()
        canvas.convert("RGB").save(output, format="PNG")
    return _PNG_PREFIX + base64.b64encode(output.getvalue()).decode("ascii")


def _pdf_thumbnail(path, size, report):
    report["warnings"].append(
        "PDF page 1 only: a document raster preview, not CAD 3D geometry or solid validity"
    )
    renderer = shutil.which("pdftoppm")
    if not renderer:
        raise RuntimeError("PDF preview requires pdftoppm; no alternate geometry was generated")
    with tempfile.TemporaryDirectory(prefix="cadlearn-pdf-") as directory:
        prefix = Path(directory) / "page"
        command = [
            renderer, "-f", "1", "-l", "1", "-singlefile", "-scale-to", str(size * 2),
            "-png", str(path), str(prefix),
        ]
        completed = subprocess.run(
            command, capture_output=True, timeout=PDF_RENDER_TIMEOUT, check=False,
        )
        if completed.returncode:
            stderr = completed.stderr.decode("utf-8", errors="replace")[:500]
            raise ValueError(f"pdftoppm could not render PDF page 1: {stderr}")
        rendered = prefix.with_suffix(".png")
        if not rendered.is_file() or rendered.stat().st_size > 16 * 1024 * 1024:
            raise ValueError("PDF renderer produced no bounded PNG output")
        if completed.stderr.strip():
            report["warnings"].append(
                "PDF renderer warning: " + completed.stderr.decode("utf-8", errors="replace")[:500]
            )
        return _png_thumbnail(rendered.read_bytes(), size)


def _dxf_thumbnail(path, size, report):
    # Use only user-private temporary caches when the normal home cache is absent.
    # This avoids font-cache rebuilds for every isolated worker, without editing
    # either the input CAD files or the repository's dependency configuration.
    cache = Path(tempfile.gettempdir()) / "cadlearn-drawing-matplotlib"
    cache.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.environ.setdefault("MPLCONFIGDIR", str(cache))
    os.environ.setdefault("XDG_CACHE_HOME", str(cache))

    import ezdxf
    import matplotlib

    matplotlib.use("Agg", force=True)
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure
    from ezdxf.addons.drawing import Frontend, RenderContext
    from ezdxf.addons.drawing.config import (
        BackgroundPolicy, ColorPolicy, Configuration, ImagePolicy, ProxyGraphicPolicy,
    )
    from ezdxf.addons.drawing.matplotlib import MatplotlibBackend

    document = ezdxf.readfile(path)
    modelspace = document.modelspace()
    if len(modelspace) > MAX_DXF_ENTITIES or len(document.entitydb) > MAX_DXF_ENTITIES * 4:
        raise ValueError("DXF entity database exceeds the preview entity budget")
    declared_units = document.units
    if declared_units == 4:
        report["geometry"]["unit"] = "mm"
    elif isinstance(declared_units, int) and 1 <= declared_units <= 24:
        report["geometry"]["unit"] = "source units"
        report["warnings"].append(
            f"DXF declares INSUNITS={declared_units}; coordinates were not converted to millimetres"
        )
    else:
        report["warnings"].append("DXF drawing units are unknown; coordinates were not rescaled")
    report["warnings"].append(
        "DXF modelspace only, rendered as a monochrome 2D XY view; not CAD 3D or solid-validity evidence"
    )
    report["warnings"].append(
        "DXF external images, underlays, XREF blocks, OLE and proxy graphics are not opened or rendered"
    )

    class BoundedFrontend(Frontend):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.seen_entities = 0
            self.drawing_depth = 0
            self.skipped = set()

        def _allow_entity(self, entity):
            self.seen_entities += 1
            if self.seen_entities > MAX_DXF_ENTITIES:
                raise ValueError("Expanded DXF entities exceed the preview entity budget")
            kind = entity.dxftype()
            if kind in _EXTERNAL_DXF_TYPES:
                self.skipped.add(kind)
                return False
            if kind == "INSERT":
                block = document.blocks.get(entity.dxf.name)
                if block is None:
                    self.skipped.add("missing block")
                    return False
                if block.block.dxf.flags & 12:
                    self.skipped.add("XREF")
                    return False
                if entity.mcount > MAX_DXF_ENTITIES:
                    raise ValueError("DXF multiple INSERT exceeds the preview entity budget")
            return True

        def draw_entities(self, entities, *, filter_func=None):
            self.drawing_depth += 1
            if self.drawing_depth > MAX_DXF_DEPTH:
                raise ValueError("DXF nested blocks exceed the preview recursion budget")
            try:
                def bounded_filter(entity):
                    return self._allow_entity(entity) and (filter_func is None or filter_func(entity))

                return super().draw_entities(entities, filter_func=bounded_filter)
            finally:
                self.drawing_depth -= 1

        def skip_entity(self, entity, reason):
            self.skipped.add(entity.dxftype() + ": " + str(reason))

    context = RenderContext(document)
    context.document_dir = None
    configuration = Configuration(
        background_policy=BackgroundPolicy.CUSTOM, custom_bg_color="#f5f6ef",
        color_policy=ColorPolicy.BLACK, image_policy=ImagePolicy.IGNORE,
        proxy_graphic_policy=ProxyGraphicPolicy.IGNORE, hatching_timeout=2.0,
    )
    figure = Figure(figsize=(size * 2 / 100, size * 2 / 100), dpi=100, facecolor="#f5f6ef")
    FigureCanvasAgg(figure)
    axes = figure.add_axes((0.03, 0.03, 0.94, 0.94))
    axes.set_axis_off()
    backend = MatplotlibBackend(axes, adjust_figure=False)
    frontend = BoundedFrontend(context, backend, config=configuration)
    try:
        frontend.draw_layout(modelspace, finalize=True)
        if not (axes.lines or axes.collections or axes.patches or axes.texts or axes.images):
            raise ValueError("DXF contains no supported visible modelspace entities to preview")
        limits = (*axes.get_xlim(), *axes.get_ylim())
        if not all(math.isfinite(value) for value in limits):
            raise ValueError("DXF rendering has non-finite plot bounds")
        axes.set_aspect("equal")
        axes.margins(0.05)
        output = io.BytesIO()
        figure.savefig(output, format="png", dpi=100, facecolor="#f5f6ef")
        if frontend.skipped:
            report["warnings"].append(
                "DXF omitted entities: " + ", ".join(sorted(frontend.skipped))[:500]
            )
        return _png_thumbnail(output.getvalue(), size)
    finally:
        figure.clear()


def _finite_values(fields):
    values = [float(value) for value in fields]
    if len(values) != 3 or not all(math.isfinite(value) for value in values):
        raise ValueError("STL contains invalid or non-finite three-coordinate records")
    return values


def _binary_stl(data, facet_count, max_triangles, report):
    if len(data) != 84 + facet_count * 50:
        raise ValueError("Binary STL byte length does not match its facet count")
    report["geometry"].update(faces=facet_count, triangles=facet_count)
    if facet_count > max_triangles:
        raise ValueError(f"STL is over the {max_triangles}-triangle budget ({facet_count} facets); no faces were discarded")
    if facet_count * 3 > MAX_VERTICES:
        raise ValueError("STL triangle-soup vertices exceed the parser vertex limit")
    vertices = np.empty((facet_count * 3, 3), dtype=np.float64)
    attributes = False
    for index in range(facet_count):
        values = struct.unpack_from("<12fH", data, 84 + index * 50)
        if not all(math.isfinite(value) for value in values[:12]):
            raise ValueError("Binary STL contains non-finite normal or vertex data")
        vertices[index * 3:index * 3 + 3] = np.asarray(values[3:12]).reshape(3, 3)
        attributes |= bool(values[12])
    if attributes:
        report["warnings"].append("Binary STL attribute/color fields are ignored; source vertices and all facets are retained")
    triangles = np.arange(facet_count * 3, dtype=np.int64).reshape(-1, 3)
    return vertices, triangles


def _ascii_stl(data, max_triangles):
    text = data.decode("utf-8-sig", errors="strict")
    vertices = []
    facet = []
    state = "outside"
    name = ""
    solids = 0
    for line in text.splitlines():
        if len(line) > MAX_LINE_BYTES:
            raise ValueError("ASCII STL line exceeds the parser line limit")
        fields = line.strip().split()
        if not fields:
            continue
        keyword = fields[0].lower()
        if state == "outside":
            if keyword != "solid":
                raise ValueError("ASCII STL must begin a named solid section")
            name = " ".join(fields[1:])
            solids += 1
            state = "facet_or_end"
        elif state == "facet_or_end":
            if keyword == "endsolid":
                end_name = " ".join(fields[1:])
                if name and end_name and name != end_name:
                    raise ValueError("ASCII STL solid names do not match")
                state = "outside"
            elif len(fields) == 5 and keyword == "facet" and fields[1].lower() == "normal":
                _finite_values(fields[2:])
                facet = []
                state = "outer_loop"
            else:
                raise ValueError("ASCII STL expects a facet normal or endsolid")
        elif state == "outer_loop":
            if [field.lower() for field in fields] != ["outer", "loop"]:
                raise ValueError("ASCII STL facet is missing outer loop")
            state = "vertices"
        elif state == "vertices":
            if len(fields) != 4 or keyword != "vertex":
                raise ValueError("ASCII STL facet must contain exactly three vertices")
            facet.append(_finite_values(fields[1:]))
            if len(facet) == 3:
                state = "endloop"
        elif state == "endloop":
            if [field.lower() for field in fields] != ["endloop"]:
                raise ValueError("ASCII STL facet is missing endloop")
            state = "endfacet"
        elif state == "endfacet":
            if [field.lower() for field in fields] != ["endfacet"]:
                raise ValueError("ASCII STL facet is missing endfacet")
            vertices.extend(facet)
            if len(vertices) // 3 > max_triangles:
                raise ValueError(f"ASCII STL exceeds the {max_triangles}-triangle budget; no faces were discarded")
            if len(vertices) > MAX_VERTICES:
                raise ValueError("ASCII STL vertices exceed the parser vertex limit")
            state = "facet_or_end"
    if state != "outside" or not solids:
        raise ValueError("ASCII STL is truncated or missing endsolid")
    points = np.asarray(vertices, dtype=np.float64).reshape(-1, 3)
    return points, np.arange(len(points), dtype=np.int64).reshape(-1, 3)


def _stl_preview(path, max_triangles, size, report):
    data = path.read_bytes()
    if len(data) > MAX_INPUT_BYTES:
        raise ValueError("STL input grew beyond the parser byte limit")
    facet_count = struct.unpack_from("<I", data, 80)[0] if len(data) >= 84 else None
    exact_binary = facet_count is not None and len(data) == 84 + facet_count * 50
    ascii_start = data.removeprefix(b"\xef\xbb\xbf").lstrip().lower().startswith(b"solid")
    if exact_binary:
        vertices, triangles = _binary_stl(data, facet_count, max_triangles, report)
    elif not ascii_start or b"\x00" in data[:84]:
        raise ValueError("Binary STL header, facet count or byte length is invalid/truncated")
    else:
        vertices, triangles = _ascii_stl(data, max_triangles)
    _check_mesh(vertices, triangles)
    report["geometry"].update(
        valid=True, faces=len(triangles), bounds=_mesh_bounds(vertices),
        vertices=len(vertices), triangles=len(triangles),
    )
    report["warnings"].append(
        "STL source length units are unknown; normals are recomputed from source vertices, without rescaling"
    )
    report["warnings"].append(
        "STL triangle validity is not watertightness, solid-material volume or CAD BRep validity"
    )
    if np.max(np.abs(vertices)) > np.finfo(np.float32).max:
        raise ValueError("STL coordinates cannot be represented by Float32")
    packed_vertices = np.ascontiguousarray(vertices, dtype="<f4")
    packed_triangles = np.ascontiguousarray(triangles, dtype="<u4")
    try:
        _check_mesh(packed_vertices.astype(np.float64), triangles)
    except ValueError as error:
        raise ValueError("Float32 encoding destroys STL mesh geometry; preview withheld") from error
    report["mesh"] = {
        "encoding": "base64-le",
        "vertices": base64.b64encode(packed_vertices.tobytes()).decode("ascii"),
        "triangles": base64.b64encode(packed_triangles.tobytes()).decode("ascii"),
        "vertex_count": len(vertices), "triangle_count": len(triangles),
        "bounds": _mesh_bounds(packed_vertices.astype(np.float64)),
    }
    report["thumbnail"] = _thumbnail(packed_vertices.astype(np.float64), triangles, size)


def preview_asset(path: Path, max_triangles=10000, thumbnail_size=280, xcaf=False) -> dict:
    """Preview the explicit local input, never external links or fabricated CAD.

    Files and expanded DXF entities are bounded. STL facets are never sampled
    or discarded to meet the budget. The caller still owns the outer timeout.
    """
    report = _empty_report()
    try:
        if isinstance(max_triangles, bool) or not isinstance(max_triangles, int) or not 1 <= max_triangles <= MAX_TRIANGLES:
            raise ValueError("max_triangles must be an integer within the preview safety limit")
        if isinstance(thumbnail_size, bool) or not isinstance(thumbnail_size, int) or not 32 <= thumbnail_size <= 1024:
            raise ValueError("thumbnail_size must be an integer from 32 to 1024")
        path = Path(path).resolve()
        if not path.is_file() or path.stat().st_size > MAX_INPUT_BYTES:
            raise ValueError("Input is missing, not a file, or exceeds the input byte limit")
        extension = path.suffix.lower()
        if xcaf:
            report["warnings"].append("xcaf is STEP-only and was ignored for this drawing/mesh input")
        if extension == ".pdf":
            report["thumbnail"] = _pdf_thumbnail(path, thumbnail_size, report)
        elif extension == ".dxf":
            report["thumbnail"] = _dxf_thumbnail(path, thumbnail_size, report)
        elif extension == ".stl":
            _stl_preview(path, max_triangles, thumbnail_size, report)
        else:
            raise ValueError("Drawing preview supports PDF, DXF and binary/text STL only")
        report["preview_status"] = "ok"
    except Exception as error:
        report["thumbnail"] = None
        report["mesh"] = None
        report["warnings"].append(f"{type(error).__name__}: {str(error)[:600]}")
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--max-triangles", type=int, default=10000)
    parser.add_argument("--thumbnail-size", type=int, default=280)
    parser.add_argument("--xcaf", action="store_true")
    args = parser.parse_args(argv)
    report = preview_asset(args.input, args.max_triangles, args.thumbnail_size, args.xcaf)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, allow_nan=False, separators=(",", ":")), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
