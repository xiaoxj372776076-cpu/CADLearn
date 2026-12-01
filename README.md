# CADLearn

CAD 数据学习与可视化仓库，公开版地址为 <https://github.com/xiaoxj372776076-cpu/CADLearn>，发布分支为 `master`。代码、公开来源的原始模型、来源/许可证据、重建实验、动画和网站快照一起版本化。网站启动不依赖原机器、Downloads、CadQuery、CDN 或源站重下载。

## Clone 后启动

需要 Git、Python 3.10+ 和 Linux/macOS/WSL。网站只用 Python 标准库；不用安装研究依赖，也不需要 Git LFS。

```bash
git clone --branch master https://github.com/xiaoxj372776076-cpu/CADLearn.git
cd CADLearn
make serve
```

打开 <http://127.0.0.1:8877/>。`make serve` 先离线恢复已登记的大 STEP、核验快照，再以前台进程提供网站；Ctrl+C 停止。端口占用时用 `make serve ATLAS_PORT=8878`。仓库含较多真实资产，完整克隆需要数 GiB 磁盘空间。

没有 `make` 时运行：

```bash
python3 -B tools/prepare_site.py
python3 -B tools/check_repository.py
python3 -B tools/serve_cad_atlas.py serve --port 8877
```

服务仅监听本机回环地址。GitHub 仓库存储代码和数据，不代表已经部署到 GitHub Pages；公网发布需要另行配置托管并审查资产许可。

## 可视化入口

| 内容 | 入口与边界 |
| --- | --- |
| CAD 数据总览 | [统一档案](reports/cad-atlas.html)：1,090 个历史/新增资产，含 120 个 KiCad STEP 和 200 个 MCB 研究网格。指定八站本轮直接 CAD 下载为 0，限制如实保留。 |
| STEP / OBJ 装配目录 | [逐套目录](reports/assembly-catalog.html) / [CSV](datasets/assembly-format-catalog.csv)：1,171 套，610 STEP、561 OBJ，逐套标来源、计数口径、原始总件/零件预览和流程证据。 |
| 600 个原始 STEP 项目 | [收集与核验](docs/step-assembly-collection.md)：600 个总模型 STEP、6,246 个独立几何体 STEP；240 项有组件树、360 项为多实体设计，不全是制造装配。593 个总模型 B-Rep 有效，7 个无效。没有来源装配工序。 |
| 十组公开 STEP 装配 | [装配观察室](reports/assembly-motion.html)：真实整件、逐件展开/装回和十段 18 秒 MP4；四组曲面、六组 CAD 边线。动作是示意，不是验证过的工艺。 |
| 556 个 OBJ 装配轨迹 | [来源轨迹档案](reports/assembly-sequences.html)：6,132 个零件实例，独立 OBJ、来源顺序与 6-DoF 回放；研究规划生成，不是 STEP 或原厂流程，未在本机做物理复验。 |
| 原厂图文说明书 | [IKEA 集合](datasets/assembly-sequences-author-manuals/README.md)：5 产品、6 几何版本，原始 OBJ ZIP/PDF 与数量审计，没有机器轨迹。 |
| 十件 STEP 代码恢复 | [原件/重建对照](reports/step-recovery-10.html)：原始 STEP、带真实行号的可编辑 CadQuery 程序、生成 STEP、共享视角 3D 与几何误差。 |
| 方法和经验 | [知识入口](docs/index.md) / [恢复 skill](skills/cad-step-recovery/SKILL.md)。 |

600 个项目中的“独立几何体文件数”、组件实例数、制造零件数是不同口径。STEP 保存 B-Rep 交换几何，不保证保留特征树；OBJ 是三角网格。几何一致、能显示、能执行动画都不能证明装配可行或恢复了原始操作顺序。

## 发布范围

公开版只包含公开渠道收集的数据和相关代码。最后五个本地 ALE/BD case 不上传：原件、图纸、网格、视频、截图、审查文档和专用生成脚本均排除。更早的用户液压缸/工业私有样包也不在公开仓库；本机原文件不删除。

公开版使用独立的新 Git 根历史，未复制含本地样包的旧历史。[发布策略](publication/policy.json) 维护排除范围；通用安全解析器和合成测试可保留，但没有对应的私有数据页面。公开获取不等于不受许可限制，NC/ND/SA/copyleft 和权利缺口仍见 [THIRD_PARTY.md](THIRD_PARTY.md)，不代表训练或商业授权。

## 验证与维护

```bash
make site-check
python3 -B tools/check_repository.py --require-git
python3 -B tools/export_public.py --audit
make clone-check
```

快照绑定直接文件与离线恢复配方的长度和 SHA256。`clone-check` 对已提交 HEAD 做真实本地克隆、隔离标准库检查和 HTTP 验证，不继承 `.venv`/缓存，不影响已有网站；结果在 `.local/clone-validation.json`。运行快照的字节一致、从源码重建成功和制造可行是不同结论。[详细合同](docs/reproducibility.md)。

大型 Voron STEP 从版本化原 ZIP 离线恢复；一个大型 IKEA OBJ 保留在其原 ZIP 中，网站不要求展开。普通 Git 单文件均小于 100 MiB。原始 CAD、场景、短视频和文档用仓库相对链接，必须保留目录结构并通过 HTTP 打开，不能只复制 HTML。

需要重建 CAD 预览而不是只看网站时：

```bash
make setup
make doctor
make test
make check
make atlas
make assets-check
make assembly-videos
make assembly-check
```

研究环境需要 Python 3.12 和 `requirements.lock` 中 44 个固定依赖；`make setup` 在仓库创建自己的 `.venv`。另需 ffmpeg/ffprobe、Poppler 和 Node.js，具体由 doctor 检查；这些不是网站快照的运行依赖。源码重建可能受内核、字体和编码器影响，不承诺跨平台逐字节相同。

来源轨迹与目录核验只需要标准库：`make assembly-sequences-check`、`make author-manuals-check`、`make assembly-catalog-check`。新增或修改内容后先完成相应检查，再 `make snapshot-refresh`、提交、`make clone-check`，不要把刷新哈希当成修复损坏。原始程序恢复实验应保持输入、冻结代码和指标的绑定。

## 仓库组织

`src/cadlearn/` 和 `tools/` 是解析、采集、评估、构建与服务工具；`datasets/` 保存公开原件和证据；`experiments/step-recovery-10/` 保存十份独立恢复程序及冻结结果；`web/` 是模板，`reports/` 是可部署的网站与媒体；`docs/`、`skills/` 是策略和经验；`legacy/` 保存早期代码及来源记录。

`.venv`、`.local`、下载缓存、凭据和被排除的本地样包不提交。历史收据中的原机器绝对路径只是来源记录；运行使用 [明确映射](datasets/snapshot-origins.json) 的仓库内副本。
