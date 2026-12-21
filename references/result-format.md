# 逐点评分结果格式规范（v0.3）

本规范同时服务于原生 Agent Skill 输出与 Python 核心引擎（`src/rubric_grader/verifier.py`）的确定性校验与人工复核台渲染。

## 字段约束

- 得分点状态 `points[].status`：
  - `awarded`：`score` 为该得分点 `allowed_scores` 内的正整数（支持多档如 `1`、`2`），且 `evidence` 必须非空并逐字溯源至学生作答行。
  - `zero`：`score` 为 `0`。
  - `review`：`score` 必须为 `null`。原卷存在但无法辨认时保留 `location`，`text` 可为 `null`。
- 整题状态 `status`（四态生命周期）：
  - `scored`：正式细则（`rubric_status: "provided"`）且无影响终分的待复核点 → `final_score` 为按规则聚合后的整数。
  - `review`：正式细则且存在可能改变终分的待复核点（模型自报或确定性校验层降级） → `final_score` 必须为 `null`，`subtotal` 仅汇总已确认得分。
  - `provisional`：草案细则（`rubric_status: "draft"`） → `final_score` 必须为 `null`，`subtotal` 为试判小计；答卷若含污损行，仍保留 `review` 子项。
  - `finalized`：仅在教师于人工复核台完成改判确认后由系统写入，锁定 `final_score` 并附带 `audit_records`。

## 标准 JSON 示例（含多档分与待复核）

```json
{
  "question_id": "Q01_policy",
  "rubric_status": "provided",
  "max_score": 5,
  "subtotal": 4,
  "final_score": null,
  "status": "review",
  "points": [
    {
      "point_id": "principle",
      "max_score": 2,
      "score": 2,
      "status": "awarded",
      "evidence": [
        {"location": "L1", "text": "保留原有老树并增设无障碍坡道"}
      ],
      "reason": "同时明确答出保留原有大树与增设无障碍坡道两方面，满足 2 分档。"
    },
    {
      "point_id": "negotiation",
      "max_score": 2,
      "score": 2,
      "status": "awarded",
      "evidence": [
        {"location": "L2", "text": "居民议事会投票决定停车位与绿化比例"}
      ],
      "reason": "明确写出了协商投票方式及空间分配议题，满足 2 分档。"
    },
    {
      "point_id": "sustainability",
      "max_score": 1,
      "score": null,
      "status": "review",
      "evidence": [
        {"location": "L3", "text": null}
      ],
      "reason": "第 3 行被水渍晕染无法辨认是否写清共管机制，置为待复核。"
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
- `audit_records`：教师人工复核改判后生成的不可变审计日志。
