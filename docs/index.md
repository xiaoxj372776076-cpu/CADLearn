# CADLearn 知识入口

公开版存放 CAD 数据学习代码、公开来源的输入、策略、实验和经验。外形相似、公开可下载或代码能运行，都不直接等于制造可用、训练获批或恢复原始设计历史。

| 问题 | 阅读入口 |
| --- | --- |
| 怎样 clone 后直接部署？ | [跨机器复现合同](reproducibility.md) / [启动说明](../README.md) |
| 怎样获取 CAD、筛选并保留来源？ | [数据策略](data-strategy.md) / [资产采集策略](cad-asset-strategy.md) |
| 全部公开资产怎么浏览？ | [CAD 可视化档案](../reports/cad-atlas.html) / [验收记录](cad-atlas-validation.md) |
| 原始 STEP 和 OBJ 怎样区分、每套多少件？ | [装配目录](../reports/assembly-catalog.html) / [CSV](../datasets/assembly-format-catalog.csv) / [STEP 收集边界](step-assembly-collection.md) |
| 哪里有整件 STEP 与作者独立件？ | [十组公开装配](../datasets/assemblies-public-10/README.md) |
| 怎样看整件、分件动画和视频？ | [装配观察室](../reports/assembly-motion.html) / [动画策略](assembly-motion.md) |
| 哪些样本有来源轨迹？ | [556 套 OBJ 轨迹](../reports/assembly-sequences.html) / [采集策略](assembly-sequence-collection-strategy.md) |
| 原厂说明书和生成轨迹有什么区别？ | [来源调查](assembly-sequence-source-survey.md) / [IKEA 审计](ikea-assembly-manual-audit.md) |
| 怎样不看原始程序，从 STEP 恢复可编辑代码？ | [恢复方法](step-recovery.md) / [学习记录](learning-log.md) |
| 十份原件、代码和重建结果是什么？ | [离线对照报告](../reports/step-recovery-10.html) / [实验说明](../experiments/step-recovery-10/README.md) |
| 怎样复用工作流？ | [cad-step-recovery skill](../skills/cad-step-recovery/SKILL.md) / [skill 验证](skill-validation.md) |
| 网站交互有哪些已知限制？ | [网页验收](browser-validation.md) / [来源轨迹验收](assembly-sequences-validation/README.md) |
| 发布范围和许可是什么？ | [排除策略](../publication/policy.json) / [第三方记录](../THIRD_PARTY.md) |

十件恢复实验有目的地选取 BenchCAD 合成样本，不是厂商制造模型，也不是随机总体基准。重建代理只使用 STEP 和几何取证，但协调者此前见过原程序，因此是上下文隔离的模拟未知代码实验，不是严格双盲。几何等价不能唯一识别原始特征历史。

输入、代码、冻结和结果分别在 [输入清单](../experiments/step-recovery-10/inputs/manifest.json)、[冻结记录](../experiments/step-recovery-10/outputs/frozen/freeze.json)、[逐件评价](../experiments/step-recovery-10/evaluation/results.json) 中绑定。文档中的历史计数与验收只对应当时快照；当前结果以实际命令和收据为准。

最后五个 ALE/BD case 及更早的用户私有样包没有进入公开版本。其原件和派生预览仍留在原机器，不能从这个仓库 clone 得到；通用解析器不携带私有模型。公开数据的许可、结构、格式、几何有效性和装配可行性必须分别判断。
