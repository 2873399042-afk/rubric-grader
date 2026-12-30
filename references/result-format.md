# 逐点评分结果格式规范（v0.4）

本规范同时服务于原生 Agent Skill 输出与 Python 核心引擎（`src/rubric_grader/verifier.py`）的确定性校验与人工复核台渲染。

## 字段约束

- 正式细则中每个 ID 恰好出现一次，草案自拟 ID 也不得重复。重复项和显式分值状态冲突转复核。旧结果缺省点状态时可从分值推断。
- 得分点状态 `points[].status`：
  - `awarded`：`score` 为该得分点 `allowed_scores` 内的正整数（支持多档如 `1`、`2`），且每条证据必须给出有效行号和含实质内容的连续原文。保留小数点、大小写、否定词和运算符。
  - `zero`：`score` 为 `0`。
  - `review`：`score` 必须为 `null`。原卷存在但无法辨认时保留 `location`，`text` 可为 `null`。
- 整题状态 `status`（四态生命周期）：
  - `scored`：正式细则（`rubric_status: "provided"`）且无影响终分的待复核点 → `final_score` 为按规则聚合后的整数。
  - `review`：正式细则且存在可能改变终分的待复核点（模型自报或确定性校验层降级） → `final_score` 必须为 `null`，`subtotal` 仅汇总已确认得分。
  - `provisional`：草案细则（`rubric_status: "draft"`） → `final_score` 必须为 `null`，`subtotal` 为试判小计；答卷若含污损行，仍保留 `review` 子项。
  - `finalized`：仅在教师于人工复核台明确确认整题且各点均已定分后由系统写入，锁定 `final_score` 并附带 `audit_records`。

## 标准 JSON 示例（含多档分与待复核）

```json
{
  "question_id": "EXAMPLE_001",
  "rubric_status": "provided",
  "max_score": 5,
  "subtotal": 4,
  "final_score": null,
  "status": "review",
  "points": [
    {
      "point_id": "observation",
      "max_score": 2,
      "score": 2,
      "status": "awarded",
      "evidence": [
        {"location": "L1", "text": "玻璃杯外壁出现小水滴，杯内水位未变"}
      ],
      "reason": "同时指出外壁水滴和杯内水位不变，满足 2 分档。"
    },
    {
      "point_id": "explanation",
      "max_score": 2,
      "score": 2,
      "status": "awarded",
      "evidence": [
        {"location": "L2", "text": "空气中的水蒸气遇冷液化"}
      ],
      "reason": "指出水蒸气来源与物态变化，满足 2 分档。"
    },
    {
      "point_id": "instrument",
      "max_score": 1,
      "score": null,
      "status": "review",
      "evidence": [
        {"location": "L3", "text": null}
      ],
      "reason": "第 3 行被水渍晕染无法辨认是否写明测量仪器，置为待复核。"
    }
  ]
}
```

## 确定性校验层扩展字段（由 `verifier.py` 附加）

接入 Hybrid 引擎后，输出对象会额外包含可审计字段，便于人工复核台展示护栏拦截原因：

- `points[].raw_score`：模型原始给分（若被护栏严格降级为 `review`，保留原判以便对照）。
- `points[].verifier_flags`：机器可读护栏标签（如 `UNGROUNDED_QUOTE`、`INJECTION_LINE_CITED`、`INVALID_TIER`、`AMBIGUOUS_EVIDENCE_LINE`、`DOWNGRADED_TO_REVIEW`）。
- `selected_exclusive_group`：互斥解法题中最终胜出的解法组。
- `verifier_summary`：整题护栏介入摘要（含 `downgraded_points`、`math_overridden`、`status_overridden`、`injection_signals`）。
- `audit_records`：教师人工复核改判后生成的审计记录（含逐点改判和整题确认）。

## Python 引擎的精简输出协议（v0.5）

仅在调用方明确指定 `point_only` 或 `criteria` 时使用。普通点必须返回唯一 ID、分档、证据数组和理由。省略所有满分、状态、合计及互斥组选择字段。明确的待复核用 `null`，未作答按细则判。草案点自行指定唯一 ID，程序按整题满分限制试判小计。

```json
{"points":[{"point_id":"formula","score":1,"evidence":[{"location":"L2","text":"P=UI"}],"reason":"列出所需功率关系式"}]}
```

在 `criteria` 模式下，带结构化细则的点以 `conditions` 替代 `score`，未配置条件的点仍按上述格式输出。每个条件必须明确为 `met`、`not_met` 或 `uncertain`，分别表示满足、不满足、关键信息无法辨认。证据和理由仍按点提供。

```json
{"points":[{"point_id":"formula","conditions":{"relation":"met","value":"uncertain"},"evidence":[{"location":"L2","text":"P=UI"}],"reason":"关系式明确，计算结果被遮挡"}]}
```

每个条件点允许 1 至 12 个条件、1 至 64 个规则。程序按 `priority` 从小到大检查，首个命中的 `score` 生效，未命中为 0。`when` 中 `all` 为全部满足，`any` 为任一满足，`none` 为全部不满足。多种谓词同时出现时必须同时成立。否决规则应排在加分规则前。程序枚举不可辨条件的所有取值，只有唯一可能分档才可判分。多档可能时该点待复核。缺少条件、条件 ID 不存在、额外提交分值等均为协议错误。

结果中的 `conditions` 与 `possible_scores` 记录判断及其分档范围。此时 `raw_score` 表示程序在证据校验前解析出的分档。核对原始作答时仍须检查语义、证据对应关系和细则本身。引文校验只能确认文字来源。
