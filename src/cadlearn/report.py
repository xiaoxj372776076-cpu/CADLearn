"""True exported-STEP previews and self-contained comparison report data."""

from __future__ import annotations

import base64
import json
import os
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from cadlearn.experiment import check_experiment, dump_json, load_manifest, resolve_inside
from cadlearn.program_policy import digest_file


REPOSITORY = Path(__file__).resolve().parents[2]
DATA_MARKER = "__CADLEARN_REPORT_JSON__"
DEFAULT_LESSON = "Editable geometric recovery does not identify a unique construction history."


def _unique_lesson_keys(pairs: list[tuple[str, object]]) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate experiment lesson JSON key: {key}")
        result[key] = value
    return result


def load_experiment_lessons(experiment: Path) -> dict[str, str]:
    """Read optional, experiment-local descriptions keyed by explicit sample ID."""
    path = resolve_inside(experiment, "lessons.json")
    if not path.exists():
        return {}
    if not path.is_file():
        raise ValueError("Experiment lessons.json must be a JSON file")
    try:
        lessons = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_unique_lesson_keys)
    except (json.JSONDecodeError, UnicodeDecodeError) as error:
        raise ValueError(f"Invalid experiment lesson JSON: {error}") from error
    if not isinstance(lessons, dict):
        raise ValueError("Experiment lesson JSON must be an object keyed by sample ID")
    for identifier, lesson in lessons.items():
        if not identifier.strip() or not isinstance(lesson, str) or not lesson.strip():
            raise ValueError("Experiment lesson entries must have nonempty IDs and text descriptions")
    return lessons


def sample_lesson(source: dict, lessons: dict[str, str]) -> str:
    """Explicit sample text overrides the local registry; unknown IDs stay generic."""
    lesson = source["lesson"] if "lesson" in source else lessons.get(source.get("id"), DEFAULT_LESSON)
    if not isinstance(lesson, str) or not lesson.strip():
        raise ValueError("Sample lesson must be a nonempty text description")
    return lesson


def json_for_html(value: dict) -> str:
    """Keep untrusted notes and code from closing the application/json element."""
    return (json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
            .replace("&", "\\u0026").replace("<", "\\u003c").replace(">", "\\u003e")
            .replace("\u2028", "\\u2028").replace("\u2029", "\\u2029"))


def mesh_payload(vertices, triangles, bounds: dict) -> dict:
    import numpy as np

    points = np.asarray(vertices, dtype=float)
    indices = np.asarray(triangles, dtype=int)
    if points.ndim != 2 or points.shape[1] != 3 or not np.isfinite(points).all():
        raise ValueError("Preview vertices must be finite (N,3) coordinates")
    if indices.ndim != 2 or indices.shape[1] != 3 or (indices < 0).any() or (indices >= len(points)).any():
        raise ValueError("Preview triangle indices are invalid")
    return {"vertices": points.round(6).tolist(), "triangles": indices.tolist(), "bounds_mm": bounds,
            "scope": "Display tessellation of imported STEP, not a reconstruction input or an exact surface."}


def render_preview(vertices, triangles, common_bounds: dict, destination: Path, color: str) -> None:
    import numpy as np

    os.environ.setdefault("MPLCONFIGDIR", str(REPOSITORY / ".local/matplotlib"))
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.colors import to_rgb
    from mpl_toolkits.mplot3d.art3d import Poly3DCollection

    points = np.asarray(vertices, dtype=float)
    faces = points[np.asarray(triangles, dtype=int)]
    normals = np.cross(faces[:, 1] - faces[:, 0], faces[:, 2] - faces[:, 0])
    lengths = np.linalg.norm(normals, axis=1)
    keep = lengths > 1e-12
    faces, normals, lengths = faces[keep], normals[keep], lengths[keep]
    if not len(faces):
        raise ValueError("Cannot render an empty surface mesh")
    normals /= lengths[:, None]
    light = np.array([-0.3, -0.65, 0.7])
    light /= np.linalg.norm(light)
    brightness = 0.43 + 0.57 * np.abs(normals @ light)
    face_colors = np.clip(np.array(to_rgb(color))[None, :] * brightness[:, None], 0, 1)
    figure = plt.figure(figsize=(5.2, 4.0), dpi=150, facecolor="#eef1ef")
    axis = figure.add_subplot(111, projection="3d", computed_zorder=False)
    axis.set_facecolor("#eef1ef")
    axis.set_proj_type("ortho")
    axis.add_collection3d(Poly3DCollection(faces, facecolors=face_colors, edgecolors="none", antialiased=False))
    low = np.asarray(common_bounds["min"], dtype=float)
    high = np.asarray(common_bounds["max"], dtype=float)
    center = (low + high) / 2
    radius = max(float(np.max(high - low)) * 0.56, 0.01)
    axis.set_xlim(center[0] - radius, center[0] + radius)
    axis.set_ylim(center[1] - radius, center[1] + radius)
    axis.set_zlim(center[2] - radius, center[2] + radius)
    axis.set_box_aspect((1, 1, 1))
    axis.view_init(elev=23, azim=-56)
    axis.set_axis_off()
    figure.subplots_adjust(left=0, right=1, bottom=0, top=1)
    destination.parent.mkdir(parents=True, exist_ok=True)
    figure.savefig(destination, facecolor=figure.get_facecolor(), pad_inches=0)
    plt.close(figure)


def image_data_url(path: Path) -> str:
    return "data:image/png;base64," + base64.b64encode(path.read_bytes()).decode("ascii")


def link_from_report(report: Path, artifact: Path) -> str:
    return Path(os.path.relpath(artifact, report.parent)).as_posix()


def build_report(experiment: Path, output: Path) -> dict:
    from cadlearn.geometry import bounds, read_step, tessellate

    experiment = experiment.resolve()
    output = output.resolve()
    manifest = load_manifest(experiment)
    lessons = load_experiment_lessons(experiment)
    integrity = check_experiment(experiment)
    critical = [failure for failure in integrity["failures"]
                if not failure.startswith("sample not completed:") and not failure.startswith("STEP roundtrip failed:")]
    if critical:
        raise ValueError("Refusing to visualize stale or altered artifacts: " + "; ".join(critical))
    results = json.loads((experiment / "evaluation/results.json").read_text(encoding="utf-8"))
    summary = json.loads((experiment / "evaluation/summary.json").read_text(encoding="utf-8"))
    freeze = json.loads((experiment / "outputs/frozen/freeze.json").read_text(encoding="utf-8"))
    frozen = {record["id"]: record for record in freeze["programs"]}
    evaluated = {record["id"]: record for record in results}
    samples = []
    for source in manifest["samples"]:
        print(f"Rendering real STEP pair {source['id']}", flush=True)
        record = evaluated[source["id"]]
        program = resolve_inside(experiment, frozen[source["id"]]["frozen_path"])
        code = program.read_text(encoding="utf-8")
        original_path = resolve_inside(experiment, source["input_step"])
        original = read_step(original_path)
        original_bounds = bounds(original)
        original_mesh = tessellate(original, tolerance=0.1)
        generated = None
        generated_mesh = None
        generated_bounds = None
        if record["status"] == "completed":
            generated_path = resolve_inside(experiment, record["artifacts"]["step"])
            generated = read_step(generated_path)
            generated_bounds = bounds(generated)
            generated_mesh = tessellate(generated, tolerance=0.1)
        common = {
            "min": [min(original_bounds["min"][axis], generated_bounds["min"][axis] if generated_bounds else original_bounds["min"][axis]) for axis in range(3)],
            "max": [max(original_bounds["max"][axis], generated_bounds["max"][axis] if generated_bounds else original_bounds["max"][axis]) for axis in range(3)],
        }
        folder = experiment / "outputs" / source["id"]
        original_png = folder / "original-preview.png"
        render_preview(*original_mesh, common, original_png, "#39718a")
        original_visual = {
            "image": image_data_url(original_png),
            "mesh": mesh_payload(*original_mesh, original_bounds),
            "step_href": link_from_report(output, original_path),
        }
        reconstructed_visual = None
        render_receipt = {
            "input_step_sha256": digest_file(original_path),
            "original_preview_sha256": digest_file(original_png),
            "shared_camera": {"projection": "orthographic", "elevation": 23, "azimuth": -56, "bounds_mm": common},
            "rendered_from": "Independently imported original and exported reconstructed STEP, never source-dataset images.",
            "tessellation_tolerance_mm": 0.1,
        }
        if generated_mesh is not None:
            reconstructed_png = folder / "reconstructed-preview.png"
            render_preview(*generated_mesh, common, reconstructed_png, "#bd6943")
            reconstructed_visual = {
                "image": image_data_url(reconstructed_png),
                "mesh": mesh_payload(*generated_mesh, generated_bounds),
                "step_href": link_from_report(output, generated_path),
            }
            render_receipt.update({"reconstructed_step_sha256": digest_file(generated_path),
                                   "reconstructed_preview_sha256": digest_file(reconstructed_png)})
        dump_json(folder / "render-receipt.json", render_receipt)
        samples.append({
            **source,
            "status": record["status"],
            "error": record.get("error"),
            "code": code,
            "code_lines": code.splitlines(),
            "line_count": len(code.splitlines()),
            "program_sha256": frozen[source["id"]]["program_sha256"],
            "program_href": link_from_report(output, program),
            "original": original_visual,
            "reconstructed": reconstructed_visual,
            "common_bounds_mm": common,
            "metrics": record.get("metrics", {}),
            "parameters": record.get("parameters", {}),
            "recovery_notes": record.get("recovery_notes", {}),
            "lesson": sample_lesson(source, lessons),
        })
    payload = {
        "meta": {
            "name": "CADLearn",
            "experiment_id": manifest["experiment_id"],
            "generated_at": datetime.now(ZoneInfo("Asia/Shanghai")).isoformat(),
            "source": manifest["dataset"],
            "protocol": manifest["protocol"],
            "offline": True,
            "links": {
                "knowledge": link_from_report(output, REPOSITORY / "docs/index.md"),
                "strategy": link_from_report(output, REPOSITORY / "docs/data-strategy.md"),
                "skill": link_from_report(output, REPOSITORY / "skills/cad-step-recovery/SKILL.md"),
                "summary": link_from_report(output, experiment / "evaluation/summary.json"),
            },
        },
        "summary": {**summary,
                    "solid_reference_samples": sum(sample["metrics"].get("reference", {}).get("solids", 0) > 0 for sample in samples),
                    "surface_only_samples": sum(sample["metrics"].get("reference", {}).get("solids", 0) == 0 for sample in samples),
                    "within_tolerance_samples": sum(sample["metrics"].get("within_tolerance", False) for sample in samples),
                    "total_program_lines": sum(sample["line_count"] for sample in samples)},
        "integrity": integrity,
        "samples": samples,
    }
    template = (REPOSITORY / "web/report.template.html").read_text(encoding="utf-8")
    if template.count(DATA_MARKER) != 1:
        raise ValueError("Report template must contain exactly one JSON data marker")
    html = template.replace(DATA_MARKER, json_for_html(payload))
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(html, encoding="utf-8")
    receipt = {
        "output": str(output), "sha256": digest_file(output), "bytes": output.stat().st_size,
        "sample_count": len(samples), "original_visualizations": len(samples),
        "reconstructed_visualizations": sum(sample["reconstructed"] is not None for sample in samples),
        "code_panels": len(samples), "offline_assets_embedded": True,
        "integrity_check_passed": integrity["passed"],
        "total_program_lines": payload["summary"]["total_program_lines"],
    }
    dump_json(experiment / "evaluation/report-build.json", receipt)
    return receipt
