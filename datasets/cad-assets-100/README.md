# 新增公开CAD资产

这是一套本地学习输入，目标为新增至少100个完整模型文件。目录名表示目标，不硬编码最终数量；实际新增、格式、来源分类、字节数和去重结果以 [collection.json](collection.json) 为准。

## 内容

| 路径 | 用途 |
| --- | --- |
| `kicad-catalog.json` | 120件固定Git版本STEP候选、原始路径、精确字节数与Git blob |
| `source-reviews.json` | 八个原站的本轮下载边界、0下载原因和公开证据 |
| `collection.json` | 真正下载并核验后的原始模型文件，不含旧文件、母包、候选或重建件 |
| `mcb-acquisition.json`、`mcb-members.jsonl` | 部分压缩流读取与每个完整成员的独立收据 |
| `evidence/` | 原始库许可、README、逐文件STEP头部和robots证据 |
| `originals/kicad/` | 保留发布者目录/文件名的原始STEP独立副本 |
| `originals/mcb-a/` | 保留TAR成员路径的原始OBJ/OFF独立副本 |
| `cache/` | 有哈希校验的内容缓存，不与原件共享inode |

原始数据、来源/许可证据、清单和网站产物纳入本地普通 Git，以便另一处克隆后完整复现；下载与显示缓存、虚拟环境和服务状态被忽略。当前不上传、不公开发布，也不因此重新授予数据使用或分享许可。这些目录不修改父工作区原有文件。

## 来源不是同一种证明

指定八站的本轮原站CAD下载为0，详情见核验记录。KiCad是独立开放补充，不是它们的镜像。MCB A有Purdue与TraceParts官方合作证据，但还混合GrabCAD和3D Warehouse；HF镜像不是作者官方，逐模型原站来源未核验。

MCB是归一化网格，不是原生STEP，不携带可信制造毫米尺寸。只保留完整原始成员，没有完整下载或验证2.51GB压缩包。镜像声明CC-BY-NC-ND-4.0；原站权利链、训练及再分发仍有缺口。

KiCad根许可声明CC-BY-SA-4.0及设计例外，逐文件头部可能使用不同许可。文件头未明确许可时只标注库级声明，不默认为统一、不受限制的授权。

## 复跑

克隆后直接看已携带的快照只需 Python 3.10+ 标准库（Linux/macOS/WSL），不用父目录环境、CadQuery、源站下载或 LFS：

```bash
make site-check
make serve
```

当前本轮新增为 120 个 KiCad STEP 和 200 个 MCB 原始网格，共 320 个；指定八站直接 CAD 下载仍为 0，不能用补充来源改写这一事实。完整运行闭包与无 `make` 的启动路径见 [跨机器复现](../../docs/reproducibility.md)。

从原始文件重新生成目录预览时，在 CADLearn 根目录建立自己的研究环境：

```bash
make setup
make doctor
make test
make atlas
make assets-check
```

`make atlas` 默认只读仓库内已核验原件和历史快照，不从父 `cad_corpus` 自动迁入数据。预览缓存只是加速，不是运行闭包；更换机器可重新生成。初次或新增采集需要显式联网，下载前核验URL、robots、许可与预算：

```bash
.venv/bin/python -B tools/collect_cad_assets.py --download-kicad
.venv/bin/python -B tools/collect_cad_assets.py --download-mcb --mcb-count 100 --compressed-budget-mib 192
```

已经登记的MCB样本不能普通重复下载来计数。显式追加可设每类最多5件，旧哈希排除后只有新完整成员计入：

```bash
.venv/bin/python -B tools/collect_cad_assets.py --download-mcb --extend-mcb --max-per-category 5 --mcb-count 100 --compressed-budget-mib 192
```

成功写出预览JSON不等于解析成功；查看 `preview_status`、BRep/源网格检查和警告。HTML入口为 [cad-atlas.html](../../reports/cad-atlas.html)，采集与显示的详细边界见 [资产策略](../../docs/cad-asset-strategy.md)。
