# 装配观察室

把十组公开总装的实际几何、最终位姿和演示步骤放在同一页面：[装配动画与短视频](../reports/assembly-motion.html)。网站仍由本机 `http://127.0.0.1:8877/` 后台服务提供，没有上传、推送或发布资产到公网。

## 看什么

每个 case 提供最终整件参考、可旋转的分件场景、过程时间和分步查看。可用场景生成一段 18 秒视频：0–2 秒保持整件，2–4 秒展开，4–16 秒按演示步骤装回，16–18 秒再次保持整件。视频不含音轨，支持下载 MP4。

动画的零件来自总装内部的 XCAF 几何叶实例，或明确标出的 Solid 分体；它们不是拿发布者独立 STEP 文件猜测配准得到的件。独立件文件和修订变体继续保留在原来的样本目录，不能把总装提取出的几何自我对比当作独立件匹配证据。

显示分体可能多于源叶实例：某个源叶可以是多 Solid Compound。MakAir 的源总装展平为一个七实体 Compound，分体身份明确为 `body_split` / `synthetic_body_groups`，不是恢复了原作者 BOM。大型总装按源父级或空间演示批次压缩为至多 18 步，批次不被宣称为真实子总成。

## 几何与显示

`assembly_scene.py` 只读取本地 STEP / STP，不执行源仓库的代码、宏或构建脚本。每个源定义在局部居中坐标中三角化，累计刚体位姿保留为双精度矩阵；重复定义复用显示网格。绝对显示挠度按局部几何尺度选择，而不是把一个全总装的巨大容差套到所有小件上。

曲面显示需要所有正面积源叶面具有可用三角形，并通过有限坐标、索引、退化和预算检查。失败后重新遍历整个已读场景，离散真实 CAD 边，不混用残缺曲面，也不以三角面子集、方块或示例模型补齐。边线模式明确为 `partial` / `wireframe`，只说明所转移边的显示数据覆盖，不证明闭合曲面、材料体积、制造精度或完整 BOM。

非 NULL 的明确空 Compound 和点式标注单独记录在 `non_geometric_leaves` / `annotations` 中，保留源名称、标签、定义和位姿，标记 `physical_part=false`，不生成虚构网格。真正的 NULL / 未解析形状仍失败。源叶实例总数包含这些节点，显示分体数只计有真实曲面或边线的实例。

边线离散数据默认保存为 Float32；如果任何正长度线段的端点在单精度下合并，就把对应整组网格顶点提升为 Float64，保留全部线段和索引。网页读取两种精度；GPU 显示缓冲和视频像素仍可能合并极小特征，不把数据保留误称为每条线都肉眼可辨。

源 STEP、外部依赖和生成代码使用 SHA-256 绑定；缓存还明确绑定选定主总装的路径与哈希。动画策略在启动时固定哈希，规划前后和发布前复验，避免执行旧策略却记录新版代码。读取前检查普通文件、大小、路径与外参边界，读取后回验。原件不会被修改或修补。无可用几何、无法确认覆盖或超时仍作为失败记录保留，不生成假动画。

SPROUT 的外部引用在本地齐全且 reader 已登记，但当前 OCP 绑定不能确认全部 load / transfer 状态。即使已转移几何能够动画，也保留“外部引用完整性未证实”，不能把它称为完整 BOM 或完整制造装配。

## 演示不等于工艺

`assembly_motion.py` 选择一个固定显示参考，按确定性的分组和空间方向展开，再以平滑插值回到源最终位姿。源矩阵没有被修改，最终位移为零；所有有几何的显示实例均保留，不在最后一帧遗漏组件。

这里没有求解原始操作历史、配合约束、接触关系或真实避碰路径。`collision_checked=false`、`tool_access_checked=false`、`independent_part_registration=not_attempted` 都保留在场景中。需要实际可行顺序时，应另做独立件匹配、接触图、逆向拆解、连续碰撞检测、紧固件安装和工具可达性；绕线、软管、压装、胶接等还需要非刚体工艺知识。

显示色用于区分组件或演示批次，不表示源颜色、材料或制造工序。渲染可辨程度受视角、浮点和像素分辨率影响，不能将“能看见”提升为几何或制造通过。

## 复跑

在 CADLearn 仓库根目录：

```bash
make assembly-motion
make assembly-videos
make assembly-check
../.venv/bin/python -B tools/build_assembly_motion.py --only 03_makair_filter --videos
PYTHONPATH=src ../.venv/bin/python -B -m cadlearn.assembly_scene --input path/to/assembly.step --output .local/scene.json
../.venv/bin/python -B tools/render_assembly_videos.py --scene reports/assembly-motion/scenes/03_makair_filter.json.gz --output-dir reports/assembly-motion/media/03_makair_filter
```

直接运行视频脚本时，已有生成媒体默认拒绝覆盖；确认重建该 case 的生成产物后可加 `--replace`，不作用于原始 STEP。整套 `make assembly-videos` 明确重建固定媒体目录中的生成产物。`--only` 会生成只含选定 case 的报告；恢复十组展示时重新执行完整构建。

原件与已验证的缓存分开。原生读取在隔离进程中执行，默认两并发、每个场景 360 秒超时；SPROUT 的读取本身曾耗时约 126 秒。显示预算默认 1,500,000 个总场景图元、200,000 个每定义图元、3,000 个实例。预算不够时失败，而不是静默抽取部分几何。

`render_assembly_videos.py` 用 NumPy / Numba 对全部源三角面或边线进行深度缓冲光栅化，降低分辨率或帧率不等于裁掉几何。视频由 ffmpeg 编码，ffprobe 实际回验 H264、尺寸、帧数与时长，收据保存场景 / 视频 / 图片 / 工具哈希、所有实例和图元数量、位移变化与首末回位证据。网页只挂载与当前场景哈希匹配的媒体。

## 验收记录

2026-11-30 完成十组场景、十段 MP4，最终网页构建于 17:09:02（上海时间）。结果以 [index.json](../reports/assembly-motion/index.json)、[独立只读复验](../reports/assembly-motion/validation.json) 和各 case 的 `media/<case_id>/receipt.json` 为准。

| Case | 领域 | 显示方式 | 显示分体 | 网格定义 | 演示步骤 | MP4 |
| --- | --- | --- | ---: | ---: | ---: | --- |
| Adjustabike | 自行车 | 真实边线 / partial | 164 | 118 | 18 | 18 秒 |
| Scimitar | 环境监测无人机 | 曲面 / ok | 25 | 20 | 13 | 18 秒 |
| MakAir Filter Box | 医疗过滤盒 | 曲面 / ok | 7 | 7 | 7 | 18 秒 |
| OpenOCT | 光学光谱仪 | 真实边线 / partial | 46 | 44 | 16 | 18 秒 |
| Omi | 可穿戴设备 | 真实边线 / partial | 292 | 143 | 18 | 18 秒 |
| SPROUT | 搜救软体机器人 | 真实边线 / partial | 825 | 472 | 18 | 18 秒 |
| Lambda CNC | 桌面数控机床 | 曲面 / ok | 571 | 109 | 18 | 18 秒 |
| SO101 | 机械臂 | 真实边线 / partial | 267 | 91 | 18 | 18 秒 |
| HEMY | 望远镜赤道仪 | 曲面 / ok | 190 | 71 | 17 | 18 秒 |
| Axial Flux Motor | 轴向磁通电机 | 真实边线 / partial | 81 | 18 | 17 | 18 秒 |

`ok` 指显示级曲面覆盖，不指 BRep、配合或制造通过。Adjustabike、Scimitar、Omi、SPROUT、SO101 的源 BRep 有效性检查未通过；显示提取不修复或认证它们。Omi、SPROUT、Lambda CNC、SO101 分别保留 1、1、2、11 个明确空实例，未把它们补成物理零件。自行车的两个边线网格按需使用 Float64。

独立校验逐件回验原始文件、外部依赖、gzip 长度与哈希、全部网格图元、刚体矩阵、显示分组、重复 occurrence 数量及未验证标记。十个 MP4 经实际 `ffprobe` 确认为 H264 / yuv420p、768 × 432、12 fps、18 秒、216 个实际解码帧。全部 216 帧的位移重新计算，首末哈希一致且中间发生真实几何位移变化；这不是可行装配证明。

本版完整执行 `CADLEARN_REAL_ASSET_SMOKE=1 make test`：359 项工具测试和 16 项实验测试，合计 375 项全部通过，无跳过，分别耗时 29.046 秒和 0.881 秒；完整日志保留在 `.local/assembly-motion-tests.log`。`make check` 的十件冻结恢复校验、`make assets-check`、两个网页脚本的 `node --check` 与 `git diff --check` 均通过。此记录是新增装配管线后的回归结果，不替代历史验收数字，也不将演示顺序认证为可行工艺。

实际浏览器检查覆盖十个 case 的加载、完整展开、最终回位、最终整件图片和视频播放，所有视频达到 `readyState=4` 且播放时间递增。MakAir 另操作了 2 倍速播放至结束、上一步 / 下一步、时间轴键盘 seek、方向键旋转和重置。总览十张新封面实际加载，案例链接在新标签页打开对应动画。390 × 844 视口下复验页面与视频，文档没有横向溢出；测试后已恢复默认视口。这是桌面浏览器的响应式检查，不是实体手机性能测试。最终页面的 warning / error 日志为空。

从网页实际下载 MakAir MP4 后，与生成媒体均为 SHA256 `e72e22a7fd7b9f3585d4ac1e9887da7c6d74c2fa688319524d7b61f6f3a0e945`，没有用下载成功提示代替文件核验。

实际截图：[桌面完整页面](../reports/assembly-motion-desktop-preview.jpg)、[交互展开与整件对照](../reports/assembly-motion-stage-preview.jpg)、[视频播放](../reports/assembly-motion-video-preview.jpg)、[自行车线框](../reports/assembly-motion-bike-preview.jpg)、[窄屏](../reports/assembly-motion-mobile-preview.jpg)、[总览入口](../reports/assembly-motion-atlas-preview.jpg)。

动画 HTML 为 114,950 字节，SHA256 `5eecb16bd745c5602e481e76cb6a5e610e657ad80ea2faf6d91c0477d3b8c479`。HTML 通过本地相邻文件读取压缩场景与媒体，不是把全部视频内嵌进一个可单独移动的文件；请保留仓库目录和本机 HTTP 服务。

原十件独立 CadQuery 恢复程序、其冻结输出与恢复报告不因新增装配动画而改变。原装配输入许可与来源限制继续适用，见 [装配样本说明](../datasets/assemblies-public-10/README.md) 与 [第三方边界](../THIRD_PARTY.md)。
