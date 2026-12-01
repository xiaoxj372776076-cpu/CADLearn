# Dataset Generation Pipeline for AssemblyBench

This pipeline turns assembly trajectories (from Assemble-Them-All and ASAP) into AssemblyBench-ready instruction dataset. It orchestrates Blender-based rendering, motion/mesh export, and instruction annotation generation, then validates and merges source outputs into a final split dataset.

## Prerequisite

Install the Python environment for dataset generation pipeline.
```bash
uv venv --python 3.12 tools/dataset_gen/.venv
uv sync --project tools/dataset_gen
source tools/dataset_gen/.venv/bin/activate
```

All commands below are expected to run from the repository root (`AssemblyBench`).

We use Assemble-Them-All and ASAP to precompute assembly trajectories using their dataset. Please navigate to [tools/dataset_gen/external/README.md](external/README.md) for installation and compute details.

## Configure Blender MCP

First-time use:
1. Install Blender from its official website,

    For Windows & WSL User:
    Install Blender 4.5 LTS from winget or official website.

    For Linux User:
    ```bash
    cd tools/dataset_gen/external
    wget https://download.blender.org/release/Blender4.5/blender-4.5.7-linux-x64.tar.xz
    tar -xf blender-4.5.7-linux-x64.tar.xz
    cd blender-4.5.7-linux-x64
    ./blender
    ```

2. Open Blender
3. Go to Edit > Preferences > Add-ons
4. Click "Install..." and select the addon.py file at `tools/dataset_gen/mcps/BlenderMCP/addon.py`
5. Enable the addon by checking the box next to "Interface: Blender MCP"


Every time when you open Blender:
1. In Blender, go to the 3D View sidebar (press N if not visible)
2. Find the "BlenderMCP" tab
3. Click "Connect to ASAP Server" or "Connect to Assemble Server", based on which data source you are handling right now.

Every time you change the code in Blender MCP:
1. Run the following command to use the code from the repo to overwrite the addon script in Blender, where you need to adapt `--target-dir` to your context.
    ```bash
    uv run --project tools/dataset_gen python tools/dataset_gen/mcps/addon_update.py \
    --source-dir tools/dataset_gen/mcps/BlenderMCP \
    --target-dir "C:/Users/<UserName>/AppData/Roaming/Blender Foundation/Blender/4.5/scripts/addons"
    ```
2. Restart Blender
3. Reconnect to MCP server.


## Usage

Workflow summary: run the source-specific asset pipeline first (AssemblyBench and/or ASAP) to produce per-project folders, then run the final dataset builder to validate, merge, deduplicate by root priority, and create dataset splits.

### Blender MCP Setup

1. Open Blender, go to the 3D View sidebar (press N if not visible)
2. Find the "BlenderMCP" tab
3. Click "Connect to ASAP Server" or "Connect to Assemble Server", based on which data source you are handling right now.
4. Open the template `tools/dataset_gen/rendering/assets/asap_temp.blend` using Blender.
5. You can open multiple Blender windows for parallel computation, but you need to set different port number in "BlenderMCP" tab.

### Asset Generation
This command runs the per-project pipeline for `assmbl` or `asap`: it enumerates project IDs, renders ManualPA/segment/arrow views through Blender MCP, selects a camera, extracts normalized motion/meshes, exports resized imgs/masks/arrow overlays, and writes `part_names.json` + `manual.json` into each project folder under `--final-dataset-dir`.

```bash
# AssemblyBench source
uv run --project tools/dataset_gen python tools/dataset_gen/pipelines/cli/pipeline_common.py \
  --source assmbl \
  --motion-dir "tools/dataset_gen/external/Assemble-Them-All/output/for_blender_import" \
  --source-mesh-dir "tools/dataset_gen/external/Assemble-Them-All/assets/multi_assembly" \
  --intermediate-data-dir "tools/dataset_gen/outputs/intermediate_dataset/assemble_them_all" \
  --final-dataset-dir "tools/dataset_gen/outputs/final_dataset/assemble_them_all" \
  --port 9876 9877 \
  --img-overwrite \
  --processes 2 \
  --skip-by-meta


# ASAP source
uv run --project tools/dataset_gen python tools/dataset_gen/pipelines/cli/pipeline_common.py \
  --source asap \
  --motion-dir "tools/dataset_gen/external/ASAP/logs/all_assemblies_dense_no_arm/g3/dfs-heur-out/s0" \
  --source-root "tools/dataset_gen/external/ASAP/results/all_assemblies" \
  --stats-root "tools/dataset_gen/external/ASAP/logs/all_assemblies_dense_no_arm/g3/dfs-heur-out/s0" \
  --intermediate-data-dir "tools/dataset_gen/outputs/intermediate_dataset/asap" \
  --final-dataset-dir "tools/dataset_gen/outputs/final_dataset/asap" \
  --port 9876 9877 \
  --processes 2 \
  --skip-by-meta
```

Optional: if you want to run for a specific project id (single asset):

```bash
# AssemblyBench source, project id 0
uv run --project tools/dataset_gen python tools/dataset_gen/pipelines/cli/pipeline_common.py \
  --source assmbl \
  --project-ids 0 \
  --motion-dir "tools/dataset_gen/external/Assemble-Them-All/output/for_blender_import" \
  --source-mesh-dir "tools/dataset_gen/external/Assemble-Them-All/assets/multi_assembly" \
  --intermediate-data-dir "tools/dataset_gen/outputs/intermediate_dataset/assemble_them_all" \
  --final-dataset-dir "tools/dataset_gen/outputs/final_dataset/assemble_them_all" \
  --port 9876 \
  --img-overwrite
```

### Create final dataset
This command validates project folders from multiple sources, keeps only valid ones, resolves duplicate project IDs by input order (earlier `--input-roots` win), copies them into `--output-root/data`, and writes deterministic train/val/test split files plus `summary.json`.

```bash
uv run --project tools/dataset_gen python tools/dataset_gen/pipelines/cli/build_dataset_pipeline.py \
  --input-roots "tools/dataset_gen/outputs/final_dataset/assemble_them_all" "tools/dataset_gen/outputs/final_dataset/asap" \
  --output-root "tools/dataset_gen/outputs/final_dataset/AssemblyBench" \
  --seed 42 \
  --overwrite
```

### Precompute text embedding
Run `tools/dataset_gen/export_text_emb.py`

## License
See the README.md in the root folder for the license.
