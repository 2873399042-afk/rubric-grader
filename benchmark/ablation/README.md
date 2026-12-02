# 同一模型的有无 Skill 对照

使用同一个 Codex CLI 默认模型开两个独立临时会话。两组共用题干、逐点细则、学生作答、JSON 输出结构和解析规则，唯一的提示差异是实验组读到 v0.2 的 `SKILL.md` 正文。参考标注只用于事后计算。样例均为自拟文本。

本轮包含材料概括、不等式分段、摩擦力做功 3 题，共 12 份作答、36 个得分点。覆盖材料关键词与结论相反、只写终值、不等号端点错误、前错后对、数量相同单位错误，以及模拟污损导致部分得分点无法判定。

| 条件 | 逐点一致 | 误给分 | 漏给分 | 漏复核 | 正分引用命中参考行 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 评分细则 + 简短指令 | 36/36 | 0 | 0 | 0 | 21/21 |
| 同样输入 + Skill v0.2 | 36/36 | 0 | 0 | 0 | 21/21 |

在这批题上，简短判分指令已达到满分，Skill 加入后逐点结果相同。这次对照没有观察到准确率增益。整题试判状态、人工复核耗时和真实手写 OCR 不在此次合成文本对照的指标内。

## 复现

在仓库根目录生成两组提示，分别送到同一模型的新会话。模型输出参照 `results/` 的 JSON 结构。

```bash
python3 benchmark/build_prompt.py --dataset-dir benchmark/ablation --baseline
python3 benchmark/build_prompt.py --dataset-dir benchmark/ablation
python3 benchmark/score.py benchmark/ablation/results/baseline-codex.json --dataset-dir benchmark/ablation
python3 benchmark/score.py benchmark/ablation/results/skill-codex.json --dataset-dir benchmark/ablation
```
