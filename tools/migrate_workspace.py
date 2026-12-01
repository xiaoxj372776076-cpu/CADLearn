"""Copy selected local controls and source archives without editing the workspace."""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo


REPOSITORY = Path(__file__).resolve().parents[1]
DATASET_REVISION = "5919f578ab09ec283603a082fab07c7639ab56eb"
SAMPLES = (
    ("ball_knob", "球头手柄", 16567),
    ("bolt", "六角头螺栓", 2250),
    ("helical_gear", "斜齿轮轮廓", 1000),
    ("hex_nut", "六角螺母壳", 6493),
    ("hinge", "铰链简化几何", 8530),
    ("knob", "锥台旋钮", 15285),
    ("pipe_elbow", "带法兰弯管", 4948),
    ("spacer_ring", "薄隔圈", 1584),
    ("tee_nut", "法兰筒形螺母", 16521),
    ("washer", "圆角垫圈", 14606),
)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def copy_verified(source: Path, destination: Path, receipts: list[dict]) -> None:
    if not source.is_file() or source.is_symlink():
        raise ValueError(f"Expected a regular source file: {source}")
    digest = sha256(source)
    if destination.exists() and sha256(destination) != digest:
        raise ValueError(f"Refusing to overwrite different data: {destination}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    if not destination.exists():
        shutil.copy2(source, destination)
    if sha256(destination) != digest:
        raise ValueError(f"Copied file failed SHA-256 verification: {destination}")
    receipts.append({
        "source": str(source.resolve()),
        "destination": destination.relative_to(REPOSITORY).as_posix(),
        "sha256": digest,
        "bytes": destination.stat().st_size,
    })


def migrate(workspace: Path, include_legacy: bool = False) -> dict:
    workspace = workspace.resolve()
    experiment = REPOSITORY / "experiments" / "step-recovery-10"
    receipts: list[dict] = []
    records = []
    # The fixed list stores only selection metadata, never the original program.
    for number, (family, title, row) in enumerate(SAMPLES):
        identifier = f"{number:02d}_{family}"
        relative = Path("inputs/original") / f"{identifier}.step"
        source = workspace / "reverse_eng/original_step" / f"{number}_{family}.step"
        destination = experiment / relative
        copy_verified(source, destination, receipts)
        records.append({
            "id": identifier,
            "family": family,
            "title": title,
            "source_row_index": row,
            "source_kind": "synthetic_cadquery_exported_to_step",
            "input_step": relative.as_posix(),
            "input_sha256": sha256(destination),
            "input_bytes": destination.stat().st_size,
            "program_path": f"models/{identifier}.py",
        })
    cached_card = (Path.home() / ".cache/huggingface/hub/datasets--BenchCAD--BenchCAD"
                   / "snapshots" / DATASET_REVISION / "README.md")
    card_path = experiment / "inputs/provenance/BenchCAD_dataset_card.md"
    if cached_card.exists():
        # This is a known, read-only cache symlink; copy the resolved public card.
        copy_verified(cached_card.resolve(), card_path, receipts)
    manifest = {
        "schema_version": 1,
        "experiment_id": "step-recovery-10",
        "created_at": datetime.now(ZoneInfo("Asia/Shanghai")).isoformat(),
        "dataset": {
            "name": "BenchCAD/BenchCAD",
            "url": "https://huggingface.co/datasets/BenchCAD/BenchCAD",
            "revision": DATASET_REVISION,
            "config": "code_gen",
            "split": "code_gen",
            "declared_license": "CC-BY-4.0",
            "license_evidence": "inputs/provenance/BenchCAD_dataset_card.md",
            "license_evidence_sha256": sha256(card_path) if card_path.exists() else None,
            "provenance_scope": (
                "Previously selected synthetic public dataset programs were exported to STEP in the parent "
                "workspace. This import copies those existing STEP controls, not manufacturer downloads. "
                "Dataset row indices and revision are preserved from the earlier selection/cache; historical "
                "export execution was not independently audited. The current reconstruction does not read "
                "the source programs. The dataset-card license is a publisher declaration, not legal approval."
            ),
            "training_approved": False,
            "manufacturer_provenance_verified": False,
        },
        "protocol": {
            "mode": "context_isolated_geometry_only_reconstruction",
            "allowed_inputs": ["selected STEP geometry", "geometry-only measurements"],
            "original_programs_available_to_reconstructors": False,
            "coordinator_had_prior_source_context": True,
            "security_scope": "Simulated unknown-code experiment, not an OS-enforced or cryptographic blind study.",
            "evaluation_pose": "native STEP coordinates; no scaling or registration fit",
        },
        "samples": records,
    }
    manifest_path = experiment / "inputs/manifest.json"
    if not manifest_path.exists():
        write_json(manifest_path, manifest)
    else:
        existing = json.loads(manifest_path.read_text(encoding="utf-8"))
        if existing["samples"] != records:
            raise ValueError("Existing experiment selection differs; use a new experiment directory")
        manifest = existing
    if include_legacy:
        for folder in ("cad_corpus", "drawing_to_cadquery", "benchcad_samples"):
            source_root = workspace / folder
            for source in source_root.rglob("*.py"):
                relative = source.relative_to(source_root)
                if "outputs" in relative.parts or "__pycache__" in relative.parts:
                    continue
                if "qa" in relative.parts and source.name != "diagnose_overlap.py":
                    continue
                copy_verified(source, REPOSITORY / "legacy" / folder / relative, receipts)
        audit = workspace / "cad_corpus/sources/fa/build_fa_audit.mjs"
        copy_verified(audit, REPOSITORY / "legacy/cad_corpus/sources/fa/build_fa_audit.mjs", receipts)
        for relative in ("cad_corpus/collection_summary.json", "drawing_to_cadquery/summary.json"):
            source = workspace / relative
            copy_verified(source, REPOSITORY / "legacy" / relative, receipts)
    receipt = {
        "imported_at": datetime.now(ZoneInfo("Asia/Shanghai")).isoformat(),
        "source_workspace": str(workspace),
        "original_files_modified": False,
        "selected_reference_programs_imported": False,
        "earlier_unrelated_example_programs_archived": include_legacy,
        "legacy_included": include_legacy,
        "files": receipts,
    }
    write_json(REPOSITORY / "docs/workspace-import.json", receipt)
    return {"samples": len(records), "copied_files": len(receipts), "legacy_included": include_legacy}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, default=REPOSITORY.parent)
    parser.add_argument("--include-legacy", action="store_true",
                        help="Archive earlier source only after current reconstruction programs are frozen")
    arguments = parser.parse_args()
    print(json.dumps(migrate(arguments.workspace, arguments.include_legacy), ensure_ascii=False))


if __name__ == "__main__":
    main()
