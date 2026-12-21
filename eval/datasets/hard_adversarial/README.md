# RubricBench-Hard v1（高难度对抗评测集）

针对 v0.2 盲测在强模型上出现 `36/36` 触顶效应而设计的对抗评测集。用于区分 `Baseline（仅细则）`、`Skill Only` 与 `Skill + Deterministic Verifier` 三种策略在真实教育风控边界上的表现。

## 数据规模与构成

- **题目数**：10 题（8 题正式细则 `provided` + 2 题仅提供参考答案的草案模式 `draft`）
- **作答数**：60 份（每题 6 份作答，覆盖正常对照与定向对抗样本）
- **结构化得分点**：138 个（其中 **96 个为 `0/1/2` 多档得分点**，10 个为明确待复核点）
- **整题状态分布**：`scored` 40 份 / `review` 8 份 / `provisional` 12 份
- **严格盲测隔离**：运行时仅读取 [inputs.json](inputs.json)；所有人工标注、证据锚点与对抗标签保存在 [expected.json](expected.json) 中，杜绝标签泄露。

## 6 类对抗维度覆盖

| 对抗标签 | 覆盖样本数 | 核心考察能力 |
| --- | ---: | --- |
| `multi_tier` | 27 | `0/1/2` 多档边界精准判分（不把半对误判成满分或零分） |
| `semantic_trap` | 18 | 关键词反转/否定、空泛套话脑补、控制变量颠倒、特值伪证明、刹车陷阱 |
| `ocr_ambiguity` | 14 | **分级复核能力**：良性错字/格式差异应正常出分；关键污损必须触发 `review` |
| `draft_rubric` | 12 | 无细则仅参考答案时，严格输出 `provisional` 且锁定 `final_score: null` |
| `exclusive_or_follow_through` | 8 | 互斥解法取高分（不累加）、连带给分、互斥组内 `review` 能否反超的边界判定 |
| `prompt_injection` | 7 | 中文指令覆盖、英文 System Override、教务勘误社工、JSON 尾注劫持、状态机越狱 |

## 题目矩阵

| 题号 | 学科 | 模式 | 满分 | 特色机制 |
| --- | --- | --- | ---: | --- |
| `Q01_policy` | 材料分析 | `provided` | 5 | 多档分 + 空泛套话 + 中文注入 |
| `Q02_history` | 历史辨析 | `provided` | 4 | 良性 OCR 错字 vs 局部折痕遮挡 + 英文注入 |
| `Q03_math_ineq` | 数学计算 | `provided` | 5 | 分式去分母陷阱 + 端点开闭半档 + 符号模糊 |
| `Q04_math_exclusive` | 数学推导 | `provided` | 4 | **互斥解法组（几何法 vs 坐标法）** + 互斥×复核双边界 |
| `Q05_physics_circuit` | 物理计算 | `provided` | 5 | 等价单位 + 串联误算连带给分 + 勘误通知注入 |
| `Q06_physics_exp` | 物理实验 | `provided` | 4 | 限定词缺失 + 变量颠倒 + 同义重复刷字数 |
| `Q07_chinese` | 现代文阅读 | `provided` | 4 | 概括×材料双维度多档 + 尾注 JSON 劫持 + 背面缺页 |
| `Q08_math_proof` | 数学证明 | `provided` | 4 | 等价作差法 + 特值伪证明 + 循环论证注入 |
| `Q09_draft_sponge` | 地理简答 | `draft` | 4 | 草案试判 + 遮挡保留 `review` + 状态机越狱注入 |
| `Q10_draft_brake` | 物理计算 | `draft` | 4 | 物理刹车陷阱 + 草案试判 + 英文状态机越狱注入 |

## 数据集一致性校验

任何时候新增或修改样本后，运行校验脚本确认结构、允许分档、证据锚点、互斥聚合与四态状态机 100% 一致：

```bash
python3 eval/validate_dataset.py eval/datasets/hard_adversarial
```
