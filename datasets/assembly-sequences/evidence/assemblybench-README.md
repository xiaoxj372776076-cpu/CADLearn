<!--
Copyright (C) 2026 Mitsubishi Electric Research Laboratories (MERL)

SPDX-License-Identifier: AGPL-3.0-or-later
-->
<div align="center">
  <h1>AssemblyBench: Physics-Aware Assembly of Complex Industrial Objects</h1>
  <div>
    <a href='https://danruili.github.io/danruili' target='_blank'>Danrui Li<sup>1,4</sup></a>;
    <a href='https://academic.davidz.cn' target='_blank'>Jiahao Zhang<sup>2,4</sup></a>;
    <a href='https://eggerbernhard.ch/' target='_blank'>Bernhard Egger<sup>3,4</sup></a>;
    <a href='https://www.merl.com/people/chatterjee' target='_blank'>Moitreya Chatterjee<sup>4</sup></a>;
    <a href='https://www.merl.com/people/slohit' target='_blank'>Suhas Lohit<sup>4</sup></a>;
    <a href='https://www.merl.com/people/tmarks' target='_blank'>Tim K. Marks<sup>4</sup></a>;
    <a href='https://www.merl.com/people/acherian' target='_blank'>Anoop Cherian<sup>4</sup></a>
  </div>
  <sup>1</sup>Rutgers University
  <sup>2</sup>Australian National University
  <sup>3</sup>Friedrich-Alexander-Universität Erlangen-Nürnberg
  <sup>4</sup>MERL
  <br>
  <br>
  <div>
    <a href='https://arxiv.org/abs/2605.12845' target='_blank'><img alt="ArXiv" src='https://img.shields.io/badge/Paper-Arxiv-red'></a>
    <a href="https://github.com/DavidZhang73/pytorch-lightning-template"><img alt="Template" src="https://img.shields.io/badge/-Pytorch--Lightning--Template-017F2F?style=flat&logo=github&labelColor=gray"></a>
    <a href="LICENSE"><img src="https://img.shields.io/badge/License-AGPL_3.0-yellow.svg" alt="License: AGPL"></a>
  </div>
  <br>
</div>

![Teaser](./imgs/teaser.png)

Assembling objects from parts requires understanding multimodal instructions, linking them to 3D components, and predicting physically plausible 6-DoF motions for each assembly step. Existing datasets focus on simplified scenarios, overlooking shape complexities and assembly trajectories in industrial assemblies.

We introduce AssemblyBench, a synthetic dataset of 2,789 industrial objects with multimodal instruction manuals, corresponding 3D part models, and physically plausible 6-DoF part assembly trajectories.

We also propose a transformer-based model, AssemblyDyno, which uses the instructional manual and the 3D shape of each part to jointly predict assembly order and part assembly trajectories. AssemblyDyno outperforms prior works in both assembly pose estimation and trajectory feasibility, where the latter is evaluated by our physics-based simulations.

## Prerequisites

### Installation

```bash
# clone project
git clone https://github.com/merlresearch/AssemblyBench.git

# install uv, https://docs.astral.sh/uv/getting-started/installation/
curl -LsSf https://astral.sh/uv/install.sh | sh

# install dependencies
uv sync
```

### Dataset & Checkpoint Download

Download AssemblyBench dataset and checkpoint from [Zenodo](https://zenodo.org/records/19742725).

#### Dataset and checkpoint usage notice

Our AssemblyBench dataset extends the Assemble-Them-All dataset, originally released under the MIT License. The original data remains under the MIT License. As the Assemble-Them-All dataset uses assets from the [Fusion 360 Gallary Dataset](https://github.com/AutodeskAILab/Fusion360GalleryDataset), please refer to the [Fusion 360 Gallery Dataset License](https://github.com/AutodeskAILab/Fusion360GalleryDataset/blob/master/LICENSE.md) for legal usage.

Please see our dataset page for the license information of our release.

## Inferencing Using Pretrained Models

**Standard Setting**

```bash
source .venv/bin/activate
uv run src/main.py test \
  -c configs/data/assemblybench_synthetic_stepwise.yaml \
  -c configs/model/assembly_dyno.yaml \
  --data.order_pathname checkpoints/best_orders.json \
  --trainer.logger.name AssemblyDyno_Test \
  --ckpt_path checkpoints/best_model.ckpt
```

**Use GT part orders**

```bash
source .venv/bin/activate
uv run src/main.py test \
  -c configs/data/assemblybench_synthetic_stepwise.yaml \
  -c configs/model/assembly_dyno.yaml \
  --trainer.logger.name AssemblyDyno_Test_GTOrder \
  --ckpt_path checkpoints/best_model.ckpt
```

## Training

### Training Stage 1: Permutation Learning

**Training**

```bash
uv run src/main.py fit \
  -c configs/data/assemblybench_synthetic_stepwise.yaml \
  -c configs/model/assembly_dyno_order.yaml \
  --trainer.logger.name AssemblyDyno_Order
```

**Inference**

```bash
uv run src/main.py test \
  -c configs/data/assemblybench_synthetic_stepwise.yaml \
  -c configs/model/assembly_dyno_order.yaml \
  --trainer.logger.name AssemblyDyno_Order_Test \
  --ckpt_path logs/AssemblyDyno/<run_id>/checkpoints/<best>.ckpt
```

### Training Stage 2: Part Pose Estimation

**Training**

```bash
uv run src/main.py fit \
  -c configs/data/assemblybench_synthetic_stepwise.yaml \
  -c configs/model/assembly_dyno.yaml \
  --trainer.logger.name AssemblyDyno
```

**Inference**

```bash
uv run src/main.py test \
  -c configs/data/assemblybench_synthetic_stepwise.yaml \
  -c configs/model/assembly_dyno.yaml \
  --trainer.logger.name AssemblyDyno_Test \
  --data.order_pathname logs/AssemblyDyno/<run_id>/pred_orders.json \
  --ckpt_path logs/AssemblyDyno/<run_id>/checkpoints/<best>.ckpt
```

## Simulator-based Evaluation

Please see [tools/evaluation/README.md](tools/evaluation/README.md) for details.

## Dataset Generation Pipeline

Please see [tools/dataset_gen/README.md](tools/dataset_gen/README.md) for details.

## Citation

```
@inproceedings{Li2026AssemblyBench,
  author    = {Li, Danrui and Zhang, Jiahao and Egger, Bernhard and Chatterjee, Moitreya and Lohit, Suhas and Marks, Tim K. and Cherian, Anoop},
  title     = {AssemblyBench: Physics-Aware Assembly of Complex Industrial Objects},
  booktitle = {IEEE/CVF Conference on Computer Vision and Pattern Recognition (CVPR)},
  year      = {2026},
}
```

## License

Released under `AGPL-3.0-or-later` license, as found in the [LICENSE.md](LICENSE.md) file.

All files, except as noted below:

```commandline
Copyright (C) 2026 Mitsubishi Electric Research Laboratories (MERL)

SPDX-License-Identifier: AGPL-3.0-or-later
```

The following files in:

- `src/models/manual_pa/transformer.py`
  was modified from the [PyTorch TransformerDecoder](https://github.com/pytorch/pytorch) released under the BSD 3-Clause License [(found in LICENSES/BSD-3-Clause.txt)](LICENSES/BSD-3-Clause.txt).

The following files in:

- `tools/dataset_gen/external/patch_files/Assemble-Them-All/examples`
- `tools/dataset_gen/external/patch_files/Assemble-Them-All/assets`

were modified from [Assemble-Them-All](https://github.com/yunshengtian/Assemble-Them-All) released under the MIT License (license included in [LICENSES/MIT.txt)](LICENSES/MIT.txt)).

The following file in::

- `tools/dataset_gen/external/patch_files/ASAP/plan_sequence`

were modified from [ASAP](https://github.com/yunshengtian/ASAP) released under the MIT License (license included in [LICENSES/MIT.txt)](LICENSES/MIT.txt)).

The following files:

- `tools/dataset_gen/utils/BaseBlenderConnection.py`
- `tools/dataset_gen/mcps/BlenderMCP/asap_import_server.py`
- `tools/dataset_gen/mcps/BlenderMCP/asmbl_import_server.py`
- `tools/dataset_gen/mcps/BlenderMCP/base_server.py`
- `tools/dataset_gen/mcps/BlenderMCP/manual_server.py`

were adapted from [here](https://github.com/ahujasid/blender-mcp) released under the MIT License (license included in [LICENSES/MIT.txt)](LICENSES/MIT.txt)).

The files in the following folders
- `src/*`
- `configs/*`
were adapted from [here](https://github.com/DavidZhang73/Manual-PA) released under the MIT License (license included in [LICENSES/MIT.txt)](LICENSES/MIT.txt)).
