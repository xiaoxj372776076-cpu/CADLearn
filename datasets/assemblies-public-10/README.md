# 公开装配 STEP 与独立零件

十组跨领域学习输入：发布者同时提供总装 STEP 和单独的零件 STEP。单件是源端独立发布的文件，不是本地从总装拆出的替代品。这里的“配对”是来源与版本配对，不表示已经证明几何一致、全 BOM 覆盖或存在可行装配路径。

## 主选清单

数量是单独发布的 STEP 文件数，不是总装中的实例数。重复安装、子总成、制造态与成品态、leader/follower 配置和历史修订都需要后续匹配。

| 对象与原始来源 | 应用领域 | 独立文件范围 | 发布者许可声明 |
| --- | --- | --- | --- |
| [Adjustabike](https://github.com/JamieTaylor23/Adjustabike/tree/c7afd314d078b1848dce9b7ddc48dd6d3ab553fd) | 交通，自行车 | 基础整车 STEP 压缩包和37个部件/长度变体 STEP；排除货箱附件 | CC-BY-4.0 |
| [Modular Scimitar](https://github.com/Oscilous/Adapted-Modular-Scimitar/tree/24a5d5986ae11a63882004382576460844760700/CAD) | 航空，环境监测无人机 | 整机与35个部件 STEP；其中一个是空几何文件 | CC-BY-4.0 |
| [MakAir Filter Box V2](https://github.com/makers-for-life/makair-parts/tree/3542e9418ad26c2e812cfd71a0963c9d51283951/src/patient-filter-box/printing/step/Archives/Patient%20Filter%20Box%20V2) | 医疗设备，过滤盒机械子总成 | 同一历史版总装与10个独立件；不是完整呼吸机 | Unlicense |
| [OpenOCT Spectrometer](https://github.com/openoct/OCT-Spectrometer-800nm/tree/96fb9da04ce1f83af45841bdff575d180935f0c6/Mechanics/OCT_Spectrometer_v1) | 光学，成像光谱仪 | 总装与5个独立机械件；商业光学件不全 | CERN-OHL-S-2.0 |
| [Omi Consumer](https://github.com/BasedHardware/omi/tree/05ad6e83c216aa58f01d9b967a2c31b09e59850c/omi/hardware/consumer/mechanical) | 消费电子，可穿戴设备 | 设备及充电座总装与15个机械件/试制变体 STEP | MIT |
| [SPROUT](https://github.com/SPROUT-MITLL/sprout/tree/d9400fdcc08cf8ea81f35502ba69d7c70e9cf2d0/SPROUT_Design/CAD/STEP) | 搜救，软体机器人 | 完整86个 STEP 文件目录，含外部引用总装、子总成、零件和一个空分支 | MIT |
| [Lambda CNC V2](https://github.com/I-M-Robotics-Lab/Lambda_CNC_Router_V2/tree/c0540bc3970e6a5f96caa2f524b3766eb48d5ad1) | 制造，桌面数控机床 | 总装与10个打印结构件；购买件未全部独立提供 | CC-BY-NC-SA-4.0 |
| [SO101](https://github.com/TheRobotStudio/SO-ARM100/tree/141aea7bcac2744d92998e30268c413202a56f96/STEP/SO101) | 机器人，模仿学习机械臂 | 总装与15个定制件，含 leader/follower 与控制板安装变体 | Apache-2.0 |
| [HEMY v1.0](https://github.com/polvinc/HEMY/tree/7aa44d69e59a39bdee2a2c7ec68d987540c3de13/hardware/step/v1.0) | 天文，望远镜赤道仪 | 带底座总装、赤道仪子总装与19个同版结构件 | GPL-3.0 |
| [Axial Flux Motor V1](https://github.com/stijnsprojects/Axial-Flux-motor-V1/tree/0e34bcc6356d8f11a2a52e87a64ea16a5d8ba6f4/CAD/step) | 能源，轴向磁通电机 | 总装、转子/定子子总成与8个主要单件；标准轴承和螺钉未单独发布 | MIT |

每个总装的精确路径与所有单件下载 URL 在 [catalog.json](catalog.json) 中。原件留在 `originals/<case_id>/`，保留原路径与文件名；STEP 压缩包只是源端包装，不代表本地重建。输入没有运行任何源仓库中的 Python、宏或 CAD 构建程序。

## Clone 后直接使用

当前总装、发布者独立 STEP、原 ZIP、来源/许可证据和验证 JSON 都随普通 Git 提供，下载缓存不提交。另一个机器克隆后不必联系原站，即可查看网站中十组最终整件、交互装配示意与 MP4：

```bash
make site-check
make serve
```

`site-check` 不需要 CAD 依赖；详细的运行闭包、单个历史大型 STEP 的离线恢复、快照哈希与 HEAD 克隆验收见 [复现说明](../../docs/reproducibility.md)。装配曲面/边线和媒体已经生成，重建才需要研究环境。

## 显式重新采集与取证

以下是研发操作，不会在普通部署中自动执行。先通过 `make setup`、`make doctor` 建立本仓库 `.venv/`；联网操作需明确授权，默认限制单文件64 MiB、总下载512 MiB、请求间隔0.75秒：

```bash
.venv/bin/python -B tools/collect_assembly_sources.py
.venv/bin/python -B tools/collect_assembly_sources.py --download --materialize
.venv/bin/python -B tools/audit_assembly_sources.py --jobs 2 --timeout 180
```

脚本只读取已审阅的固定 URL，不扫描站点、绕过登录、执行上游代码或上传文件。下载前检查公开来源与 robots，完成后核验长度、Git blob 哈希与 SHA-256。ZIP 对全部成员先做路径、类型和解压预算检查，再跳过 AppleDouble 资源叉等非 CAD 元数据。

`originals/` 是独立副本，不与下载缓存共享文件 inode；同名已有文件哈希不同时会拒绝替换。原件、[collection.json](collection.json)、许可证据和验证 JSON 留在版本控制中，`cache/` 不提交。collection 保存源文件/ZIP成员的可追溯关系；版本化不批准公共托管或训练用途。

## 本次核验结果

2026-11-30 固定快照：252个公开下载 URL，物化后253个文件（252个 STEP 与1个原始 ZIP）。全部下载长度、Git blob 与本地副本 SHA-256 校验通过，无物化失败；10个主总装均成功读出几何。

252个 STEP 中，250个读出几何，2个为空几何。12个文件包含 OCP BRep 有效性告警，分布于自行车、无人机、Omi、SPROUT 和 SO101，详细路径见各组文件索引。`status=ok` 不表示其中每个定义都有效，更不表示零件已经配套或实物一定能装配；未自动修补原件，也未把这些告警直接判为错件。

空文件是 Scimitar 的 `CAD/019_Canopy_handle.STEP` 和 SPROUT 的 `Assem1^outlet_subassembly.STEP`。ZIP 附带的 macOS 资源叉另作非 CAD 元数据过滤，没有算入这两个空 STEP。

MakAir 的总装产品树展平为一个包含7个 Solid 的 Compound，不能用“1个叶定义”代表一个物理零件；后续需要结合独立件几何建立对应关系。其它模型也不能把文件数、定义数、实例数或 Solid 数直接互换为 BOM 数量。

工具及恢复实验 `make test` 共89项通过，旧采集/解包工具另49项通过；原十件恢复实验 `make check` 仍通过10个输入/程序/输出哈希检查。新增采集与装配取证未改变原恢复模型或其展示报告。

## 结构取证边界

[validation/summary.json](validation/summary.json) 汇总逐文件读取、哈希、空几何、BRep 有效性和异常；各组 `validation/<case_id>/inventory.json` 是文件索引与统计，详细定义、重复实例、树状结构与累计刚体位姿在其 `files/*_inventory.json` 中。每文件使用隔离进程和180秒超时，不做昂贵的材料布尔合并。

SPROUT 根 STEP 使用 AP214 外部文件引用，单独用普通 STEPControl/CadQuery 导入根文件可能没有实体。必须保留86个同目录文件，用 STEPCAF/XCAF 读取。当前 OCP 绑定不能完整读取外部文件的加载句柄，因此“文件在本地”和“reader 已登记”分别记录，无法确认的 `resolved` 是 `null`，不能把 `status=ok` 宣称为外参全部验证完毕。

SPROUT 的非主总装文件统一按 `component` 归类，包含叶零件与子总成，不能计作85个独立单件。是否包含装配定义以读取后的 XCAF 数据为准。

实体有效性、独立件与整件的配准、碰撞检查、装配顺序、工具可达性和真实制造工艺是不同检查。本次只收集输入并取证，不恢复配合约束或操作历史，不计算可行装配路径，也不认定某个发布者零件是错件。柔性线圈、软管、胶接、压装、绕线和焊接不能仅凭刚体模型完成全流程验证。

## 后续实验策略

可先用小型电机、过滤盒和光谱仪做结构件配准与子装配验证，再扩展到 HEMY、机械臂和自行车。Omi 的工艺/修订变体以及 Scimitar 的空几何文件适合学习“变体、缺失、无效输入”的分类，但不是已经发现制造缺陷。SPROUT 留作外部引用、大量购买件和软体工艺的高复杂度输入。

若要检测“微调或错件”，应将发布者独立件刚体配准到整件中的实例，并分别记录对称解、残差、容差、修订差异与缺件；不能直接用从总装拆出的件自我验证。自动调整尺寸应先生成候选差异报告，不静默改动原件。

## 备选与排除

| 来源 | 保留原因或未进入主十组的原因 |
| --- | --- |
| [BlueROV2 官方 CAD](https://bluerobotics.com/store/rov/bluerov2/) | 可公开下载整机与部分厂商件，但未找到完整独立零件集合；整机与部件版本跨2018至2024年，再分发许可不明确，仅保留官方链接 |
| [Hybrid FFF/CNC Spindle v2](https://data.mendeley.com/datasets/jvmd5p3rtx/2) | 已核验总装与独立件 STEP 的公开下载，兼有钻孔工装与第三方许可例外；制造领域的轻量备选 |
| [COSMIIC Power Module](https://github.com/COSMIIC-Community/Implantables-PM-Hardware) | 总装与丰富独立件存在，CERN-OHL-P-2.0；与医疗领域重叠且包含植入/包封工艺，暂未下载 |
| [Portable Gas Sensor Module](https://github.com/mckinnonm/gas_sensor_module) | 环境/消防领域总装存在，但独立 STEP 仅安装板，覆盖不足 |
| [OpenRAMAN 镜像](https://github.com/samyk/openraman) | 总装与独立件存在，CERN-OHL-W-v2；不是作者仓库，且与光谱仪领域重叠 |

NASA 部分总成、Poseidon 和4Pi显微镜存在原生 CAD 装配与单件 STEP，但不算现成的整件/零件 STEP 配对。Scimitar 的空件、SPROUT 的空分支与宏资源叉分别记录；2字节占位义手文件、未核验下载以及只有总装可提取零件的来源不用于补数。

这些是有目的的学习选样，不是随机工业装配基准。公开下载与许可证声明不自动证明全部第三方权利、训练准入、再分发权限或制造放行；本地使用边界见 [THIRD_PARTY.md](../../THIRD_PARTY.md)。
