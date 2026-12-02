# 逐点评分结果

`awarded` 使用评分细则允许的正分档。 `zero` 的分数为 0。 `review` 的分数为 null。证据存在但无法辨认时，保留位置，`text` 可为 null。材料或根本缺少学生证据时，使用空证据数组并说明原因。每项 `reason` 说明引用的作答如何满足当前点，或这一点为何待复核。

```json
{
  "question_id": "Q1",
  "rubric_status": "provided",
  "max_score": 2,
  "subtotal": 1,
  "final_score": null,
  "status": "review",
  "points": [
    {
      "point_id": "method",
      "max_score": 1,
      "score": 1,
      "status": "awarded",
      "evidence": [{"location": "L1", "text": "两式相加消去 y"}],
      "reason": "实际写出合法的消元操作。"
    },
    {
      "point_id": "value",
      "max_score": 1,
      "score": null,
      "status": "review",
      "evidence": [{"location": "第 1 页，第 2 行", "text": null}],
      "reason": "最终值的符号无法辨认。"
    }
  ]
}
```

- 已有指定细则且所有得分点均确定时，`status` 为 `scored`，`final_score` 为依规则汇总后的分数。
- 已有指定细则且存在待定点时，`status` 为 `review`，`final_score` 为 null，`subtotal` 只加总已确认的得分。
- 采用评分草案时，`rubric_status` 为 `draft`，`status` 为 `provisional`，`final_score` 为 null，`subtotal` 是试判小计。待定点仍保留各自的 `review` 状态。
