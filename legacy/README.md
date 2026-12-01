# 以前的工作区代码

这里是原工作区源码的非破坏归档，不是本轮 10 件 STEP 恢复的实现或输入。

- `cad_corpus/`：公开 URL 采集、安全解压、PDF/STEP/DXF 检查、去重与图纸关联清单，以及原有测试和 FA 审计辅助脚本。
- `drawing_to_cadquery/`：原来的 11 件手工转录图纸尺寸基线、几何评价、测试和 Pololu 布尔诊断脚本。
- `benchcad_samples/`：以前的 5 个 CadQuery 小样例。

源码保持原样，原始路径和 SHA-256 可从 `../docs/workspace-import.json` 找到。旧大素材、固定路径引用和完整输出没有全部复制；需要继续旧实验时先核对父工作区数据和环境。不能把旧的 498 资产采集摘要或 11 件图纸基线摘要当成本轮结果。

未知代码的恢复任务不得把这里的旧示例或原始构造当作建模提示。当前实验的新代码位于 `../experiments/step-recovery-10/models/`。
