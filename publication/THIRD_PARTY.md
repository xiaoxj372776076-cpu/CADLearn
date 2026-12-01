# 来源与许可记录

公开版按用户要求发布公开渠道收集的数据、代码与可视化，排除用户私有样包及最后五个本地案例；范围见 [发布策略](publication/policy.json)。本文件记录发布者许可声明和权利缺口，不授予新的权利。公开可下载、用户要求发布或技术上可 clone 都不等于商业、训练、制造或无限制再分发授权。

## STEP 恢复输入

发布方为 [BenchCAD/BenchCAD](https://huggingface.co/datasets/BenchCAD/BenchCAD)，固定 revision `5919f578ab09ec283603a082fab07c7639ab56eb`，配置/split `code_gen`。[原数据卡](experiments/step-recovery-10/inputs/provenance/BenchCAD_dataset_card.md) 声明 [CC-BY-4.0](https://creativecommons.org/licenses/by/4.0/)，17,900 个合成 CadQuery 样本、106 个零件族。

十份输入是先前选取程序的 STEP 导出件，行索引、revision、哈希和来源局限见 [输入清单](experiments/step-recovery-10/inputs/manifest.json)。新程序从 STEP 几何独立推导，变更与局限在各程序 `RECOVERY_NOTES` 中记录；不是厂商制造发布模型，不声称恢复了唯一原始特征历史。

## Fusion 360 Gallery 原始 STEP

[Fusion 360 Gallery Dataset](https://github.com/AutodeskAILab/Fusion360GalleryDataset) 子集位于 `datasets/step-assemblies-gallery/`，包含 600 项原始 STEP/JSON/PNG，不是完整源库或 OBJ 转换。保留 [完整许可](datasets/step-assemblies-gallery/LICENSE.md)、来源收据和 [核验边界](docs/step-assembly-collection.md)。

源条款限定非商业研究，并约束再分发、通知和保护；不得公开完整源库。子集也必须遵守下游条款，不能推断商业或模型训练获批。240 项有组件树，360 项为多实体设计，没有发布者装配工序或本地物理可行认证；元数据、B-Rep 有效性与制造 BOM 分别判断。

## 十组公开 STEP 项目

[十组输入](datasets/assemblies-public-10/README.md) 来自十个不同发布者，固定提交、实际路径、URL 和 Git blob 在 [catalog.json](datasets/assemblies-public-10/catalog.json)，实际获取/解压与 SHA256 在 [collection.json](datasets/assemblies-public-10/collection.json)。原许可与声明保存在 `datasets/assemblies-public-10/evidence/`，不沿用 BenchCAD 许可。

Adjustabike、Scimitar 声明 CC-BY-4.0；MakAir 声明 Public Domain/Unlicense；OpenOCT 硬件声明 CERN-OHL-S-2.0；Omi、SPROUT、Axial Flux Motor 声明 MIT；Lambda CNC 声明 CC-BY-NC-SA-4.0；SO101 声明 Apache-2.0；HEMY 声明 GPL-3.0。Lambda 保持非商业条件，相同方式共享和硬件/copyleft 义务不能由本项目统一覆盖。

这是发布者声明，不是第三方购买件、专利、商标、医疗用途、训练与再分发的完整法律审核。厂商器件 CAD 要分别核验。显示网格和 MP4 是源模型派生展示，不因生成过程而解除原件的限制；展开/装回顺序是示意，独立件配准和工艺尚未验证。

## OBJ 来源轨迹

主集合来自 [MERL AssemblyBench v1](https://merl.com/research/downloads/AssemblyBench)，固定于 [Zenodo 19742725](https://zenodo.org/records/19742725)。上游发布 2,789 套、每套 2–20 个独立 OBJ；本仓库仅收集分层子集。逐文件 URL、ZIP member、字节、CRC 和 SHA256 在 [采集收据](datasets/assembly-sequences/collection.json)，声明/许可在 [证据清单](datasets/assembly-sequences/evidence/evidence.json)。完整 4,304,483,731 字节源 ZIP 未完整下载，源 MD5 未在本机验证，不能把 Range 成员核验说成完整档案验证。

新增注释声明 CC-BY-SA-4.0，源几何同时涉及上游 MIT 声明与 Fusion 360 Gallery 的**非商业研究**条款。不得只用 MIT 或注释 CC 统一重新许可全部数据；上游不允许整套源库再分发，子集仍须保留来源条件和归因，不据此批准商业、训练或任意镜像。

顺序与 6-DoF 轨迹来自 Assemble-Them-All / ASAP 研究规划流水线；文字是发布者生成注释，不是原厂制造指令。网页显示源 OBJ 沿来源轨迹运动及末帧整件，不冒称 STEP 总装、毫米工程尺寸或本机物理认证。结构核验、逐件保真和派生预览都不解除底层权利限制。

## IKEA 作者模型与说明书

来源为 [IKEA3DAssemblyDataset](https://github.com/IKEA/IKEA3DAssemblyDataset/tree/2c3f453a7ed7e3a056939ecca6a888ccfaf5695c)，固定提交 `2c3f453a7ed7e3a056939ecca6a888ccfaf5695c`，5 产品、6 几何版本、12 原始 ZIP/PDF。

3D 数据声明 CC-BY-NC-SA-4.0；该许可不自动覆盖原厂 PDF，**PDF 再分发授权未确认**。说明书及预览保留原版权、页码与父 PDF 哈希，不能解释为本项目重新授权。模型标签、客户装配清单、料号和预装子件分开计数；单位声明矛盾见 [审计](docs/ikea-assembly-manual-audit.md)。该集合只有图文步骤，没有机器轨迹。

## 新增 CAD 与历史素材

[新增集合](datasets/cad-assets-100/README.md) 区分指定原站、研究镜像和独立开放补充。八站本轮直接 CAD 下载为 0；登录、配额、robots、自动化和用途限制在 [source-reviews.json](datasets/cad-assets-100/source-reviews.json)，未绕过。公开候选与旧怡合达 PDF 不计本轮新增 CAD。

KiCad 来自官方 GitHub 固定版本 `b8b3cfdfad88ba66f21002b3de51dc6f7d55ba5a`，保留 [根许可](datasets/cad-assets-100/evidence/kicad-LICENSE.md)、README、逐件 STEP 头部与哈希。设计例外不是分发库集合时免除归因/ShareAlike；部分成员可有 GPL 等声明，逐件与库级许可分开，不能把它们冒称八站资产。

MCB Dataset A 镜像为 [Shuhao88/MCB](https://huggingface.co/datasets/Shuhao88/MCB)，固定 revision `c610ca5a309832461c8501e1089f810ae386b867`。Purdue 页面和 TraceParts 公告能证明混合来源/合作，但不能逐件溯源。镜像声明 CC-BY-NC-ND-4.0，**不是原站权利链审核**；不可据此批准训练、模型衍生再分发、厂商标识或制造，ND/NC 条件仍适用。

历史素材在字节和 SHA256 核验后复制，沿用原记录的许可及缺口，不因迁入而重新授权。Voron 大型 STEP 从已版本化的原 ZIP 离线恢复，仍是原件，不是新下载或新许可。

`legacy/` 保存早期 Python/Node 源码和摘要，逐文件来源在 [迁入记录](docs/workspace-import.json)。没有擅自给全部历史代码添加统一开源许可证，也未复跑全部旧实验；用户允许代码发布不等于赋予每个第三方文件新许可证。

## 排除与用途边界

用户提供的液压缸包、工业样包及最后五个 ALE/BD case 不进入公开版本或其 Git 历史。原生文件、图纸、模型、网格、截图、媒体和案例审查均排除；本机保留的原文件与公开版不同。通用安全解析代码及合成测试不包含那些私有几何。

公开版本保留各来源署名、NC/ND/ShareAlike/copyleft 及未知权利警示。仓库没有统一覆盖第三方资产的根许可，不能把 HF 镜像声明代替原站逐模型权利链；用于公司/商业环境、训练、进一步再发布或制造前应独立审查。GitHub 上传和网站可运行不是法律或工程放行。

CadQuery、OpenCascade 包装、NumPy、Matplotlib 和其他依赖保留各自许可；虚拟环境、wheel、缓存、凭据和依赖二进制不纳入 Git。显示可用、哈希完整、CAD 有效和实际装配可行是四个独立结论。
