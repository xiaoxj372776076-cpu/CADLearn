# AssemblyBench Dataset

## Introduction

AssemblyBench is a synthetic dataset for multimodal 3D assembly understanding.  
It targets tasks that require models to:

- read step-by-step assembly manuals (text + diagrams),
- link instructions to 3D parts, and
- predict physically plausible 6-DoF part motions/trajectories.

The dataset contains **2,789** industrial assemblies spanning categories such as furniture, appliances, and mechanical components.  
Each assembly includes per-part geometry, multimodal manual steps, assembly order, and trajectory annotations.

This dataset, together with the model weights of a trained assembly model, was introduced in our paper [AssemblyBench: Physics-Aware Assembly of Complex Industrial Objects]() by Danrui Li, Jiahao Zhang, Bernhard Egger, Moitreya Chatterjee, Suhas Lohit, Tim K. Marks, and Anoop Cherian, CVPR 2026.

## At a Glance

- Total assemblies: **2,789**
- Dataset file size: **2.3 GB** (zipped), **4.6 GB** (extracted)
- Split sizes:
  - Train: **2,231** (`all.train.txt`)
  - Val: **278** (`all.val.txt`)
  - Test: **280** (`all.test.txt`)
- Steps (parts) per assembly:
  - Min: **2**
  - Max: **20**
  - Mean: **6.7**


## Files in this folder

- `README.md`: this file.
- `AssemblyBench/merge/synthetic-stepwise/`: dataset content and split files.
- `checkpoints/`: the model weight checkpoint files for our trained model, AssemblyDyno.

The main dataset is organized as:

```text
root/AssemblyBench/merge/synthetic-stepwise/
├── data/
│   ├── 3/         # one assembly instance (assembly id)
│   │   ├── gte_embeddings.pt
│   │   ├── manual.json
│   │   ├── order.json
│   │   ├── part_names.json
│   │   ├── meta.json
│   │   ├── motions.json
│   │   ├── poses.json
│   │   ├── objs_normalized/
│   │   ├── point_clouds_normalized/
│   │   ├── imgs/
│   │   ├── arrow_imgs/
│   │   └── masks/
│   └── ...
└── splits/
    ├── all.txt
    ├── all.train.txt
    ├── all.val.txt
    └── all.test.txt
```


## File Format Details

### motions.json

Format: `dict[str, list[list[float]]]`

Key:
- object/part id (same as filename stem in `objs_normalized/`, e.g. `"005"`).
- keys are not sorted by assembly order.

Value:
- per-part trajectory with shape `(T, 7)`.
- default `T = 12` keyframes.
- each pose is a WXYZ quaternion as `[tx, ty, tz, qw, qx, qy, qz]`.

Example:
```json
{
  "005": [
    [0.1541, -0.3142, 0.1503, 0.6394, -0.2996, 0.2982, -0.6422],
    [0.1541, -0.3142, 0.1503, 0.6394, -0.2996, 0.2982, -0.6422],
    // ... more time steps
  ],
  "008": [
    [-0.1398, -0.2788, -0.1555, 0.6420, -0.2983, 0.2993, -0.6397],
    [-0.1398, -0.2848, -0.1555, 0.6420, -0.2983, 0.2993, -0.6397],
    // ... more time steps
  ]
}
```

### part_names.json

Format: `dict[str, str]`

Mapping:
- object file name without extension to semantic name.
- multiple ids can map to the same semantic name.

Example:
```json
{
  "000": "Shell",
  "001": "Securing Band",
  "004": "Bracket",
  "007": "Clamp",
  "009": "Filter Grid",
  "010": "Filter Grid"
}
```

### manual.json

Format: `list[dict[str, str | int]]`

Text annotations in step order.  
Typical keys per item:
- `shape_id`: shape id string (e.g. `"08130"`),
- `part_id`: part id for this step,
- `step_idx`: 0-based step index in integer,
- `text`: short instruction,
- `text_lod_2`, `text_lod_3`, `text_lod_4`: richer instruction variants.

Example:
```json
[
    {
        "shape_id": "00003",
        "part_id": "000",
        "step_idx": 0,
        "text": "Place Main Frame in the center.",
        "text_lod_2": "Place Main Frame in the center.",
        "text_lod_3": "Place Main Frame in the center.",
        "text_lod_4": "Place Main Frame in the center."
    },
    {
        "shape_id": "00003",
        "part_id": "001",
        "step_idx": 1,
        "text": "Attach the mount cylinder to the main frame as shown.",
        "text_lod_2": "Insert the Mount Cylinder from the left through the upper pivot bore left to right until the flange seats on the outer left face",
        "text_lod_3": "Insert the Mount Cylinder horizontally through the circular bore at the upper front arch of the Main Frame from the right side, orienting it left\u2013right with its flange remaining on the right side of the bore and its narrower end projecting toward the front bracket on the left.",
        "text_lod_4": "From the left exterior side of the Main Frame, align the Mount Cylinder with the circular bore in the upper pivot housing behind the square mounting plate. Keep the cylinder on a horizontal axis, orienting its wider flanged shoulder toward the outside (left) and its narrower end pointing inward (right) into the arch. Slide it left-to-right through the bore until the shoulder seats against the outer face of the mounting plate and the inner end lies within the frame cavity."
    },
    // ... more steps
]
```

### order.json

Format: `list[str]`

Assembly order as a sequence of `part_id` values.  
Length is the number of assembly steps.

Example:
```json
["005", "008", "007", "001", "003", "000", "004", "006", "009", "002"]
```

### meta.json

Format: `dict[str, dict[str, list[str]]]`

Currently used metadata:
- `similar_parts`: ids that share similar bounding box dimensions to this part.

Example:
```json
{
  "003": { "similar_parts": ["003", "004"] },
  "005": { "similar_parts": ["005", "006", "007", "008"] }
}
```

### poses.json

Format: `dict[str, dict[str, dict[str, dict[str, list[float]]]]]`

Hierarchy:
- level 1 key: view id (`"0"` in this release),
- level 2 key: step id (`"0"` to `"Step number-1"`),
- level 3 key: assembled-part id,
- value: final pose `[tx, ty, tz, qw, qx, qy, qz]` for that step.

This file encodes cumulative assembly state: at step `k`, it stores poses for all parts assembled up to `k`.

### gte_embeddings.pt

Precomputed text embeddings for assembly step instructions. We used [`Qwen3-Embedding-4B`](https://huggingface.co/Qwen/Qwen3-Embedding-4B) here.


### objs_normalized/

Format: one mesh per part, `objs_normalized/<part_id>.obj`.

### point_clouds_normalized/

Format: one point cloud per part, `point_clouds_normalized/<part_id>.ply`.

Point clouds are normalized (moved to the origin and rotated using PCA)

### imgs/

Format: rendered RGB images, filename pattern `%03d_%03d.png`.
- first index: view id,
- second index: step id.

Most assemblies have 6 views per step; a small number of assemblies contain a different number of views.

### arrow_imgs/

Format: arrow images that can be overlayed to `imgs/`, pattern `%03d_%03d.png`.
- one image per assembly step (view id is usually `000`).

### masks/

Format: binary mask images, pattern `%03d_%03d_%03d.png`.
- indices correspond to `(view_id, step_id, part_id)`.
- per assembly with `S` steps, count is `S*(S+1)/2` (single-view cumulative masks).



## Contact
Anoop Cherian (cherian@merl.com), 

## Citation

If you use AssemblyBench in your research, please cite the corresponding paper for this project.
```bibtex
@inproceedings{Li2026AssemblyBench,
  author    = {Li, Danrui and Zhang, Jiahao and Egger, Bernhard and Chatterjee, Moitreya and Lohit, Suhas and Marks, Tim K. and Cherian, Anoop},
  title     = {AssemblyBench: Physics-Aware Assembly of Complex Industrial Objects},
  booktitle = {Conference on Computer Vision and Pattern Recognition (CVPR)},
  year      = {2026},
}
```

## License

Our AssemblyBench dataset extends the Assemble-Them-All dataset, originally released under the MIT License. The original data remains under the MIT License. 

As the Assemble-Them-All dataset uses assets from the [Fusion 360 Gallary Dataset](https://github.com/AutodeskAILab/Fusion360GalleryDataset), please refer to the [Fusion 360 Gallery Dataset License](https://github.com/AutodeskAILab/Fusion360GalleryDataset/blob/master/LICENSE.md) for legal usage.

All new annotations and modifications introduced in our release are licensed under the `CC-BY-SA-4.0`.

Created by Mitsubishi Electric Research Laboratories (MERL), 2026

SPDX-License-Identifier: CC-BY-SA-4.0
