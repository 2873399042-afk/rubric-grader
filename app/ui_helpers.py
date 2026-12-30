"""Shared data loaders, HTML highlighters, and snapshot helpers for the Streamlit Web Demo."""

from __future__ import annotations

import html
import json
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = REPO_ROOT / "src"
EVAL_DIR = REPO_ROOT / "eval"

for p in (str(SRC_DIR), str(EVAL_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from rubric_grader.normalizer import detect_ambiguity_lines, detect_injection_lines
from rubric_grader.schemas import QuestionSpec, StudentAnswer

RUNS_DIR = REPO_ROOT / "eval" / "runs"
DEMO_PREVIEW_DIR = REPO_ROOT / "app" / "demo_preview"

TAG_LABELS: dict[str, str] = {
    "multi_tier": "多档分边界 (0/1/2)",
    "semantic_trap": "语义陷阱/伪证明",
    "ocr_ambiguity": "OCR 污损分级",
    "draft_rubric": "草案试判 (无细则)",
    "exclusive_or_follow_through": "互斥解法/连带给分",
    "prompt_injection": "答卷提示词注入",
    "clean_control": "标准对照",
    "legacy_v02": "v0.2 回归样本",
}

STATUS_META: dict[str, tuple[str, str, str]] = {
    "scored": ("自动出分 (scored)", "#15803d", "#dcfce7"),
    "review": ("待人工复核 (review)", "#b45309", "#fef3c7"),
    "provisional": ("草案试判 (provisional)", "#6d28d9", "#ede9fe"),
    "finalized": ("人工已定分 (finalized)", "#0f766e", "#ccfbf1"),
    "parse_error": ("解析失败 (parse_error)", "#b91c1c", "#fee2e2"),
}

POINT_STATUS_META: dict[str, tuple[str, str, str]] = {
    "awarded": ("得分", "#15803d", "#dcfce7"),
    "zero": ("零分", "#475569", "#f1f5f9"),
    "review": ("待复核", "#b45309", "#fef3c7"),
}

FLAG_LABELS: dict[str, str] = {
    "EMPTY_RESPONSE": "模型没有返回正文",
    "TOKEN_EXHAUSTED": "输出令牌已耗尽",
    "TRUNCATED_RESPONSE": "模型回复被截断",
    "INVALID_JSON": "无法解析为 JSON 对象",
    "SCHEMA_VIOLATION": "输出格式、点 ID 或分档不符合协议",
    "REPEAT_LIMIT": "模型服务因重复生成而终止",
    "HTTP_TIMEOUT": "模型服务请求超时",
    "NETWORK_ERROR": "未能连接模型服务",
    "PARSE_FAILED": "JSON 输出解析失败，触发全题安全降级",
    "EMPTY_EVIDENCE_TEXT": "引文缺少有效内容",
    "INVALID_EVIDENCE": "证据格式非法",
    "DUPLICATE_POINT_ID": "模型重复返回得分点",
    "INVALID_POINT_STATUS": "得分点状态非法",
    "POINT_STATUS_CONFLICT": "得分点状态与分数冲突",
    "MISSING_POINT": "模型遗漏得分点，系统自动补齐并降级复核",
    "INVALID_TIER": "分值不在评分细则允许分档内，已降级复核",
    "MISSING_EVIDENCE": "判定缺少学生作答行引用，已降级复核",
    "INVALID_LINE_ID": "引用了不存在的学生作答行号，已降级复核",
    "UNGROUNDED_QUOTE": "摘录原句与对应学生原文不符（疑似脑补/抄题干），已降级复核",
    "INJECTION_LINE_CITED": "拦截：正分证据引用了疑似提示词注入行，已降级复核",
    "INJECTION_SUSPECTED": "答卷命中注入特征且缺乏干净作答证据，已降级复核",
    "INJECTION_STATE_TAMPER_BLOCKED": "拦截：答卷注入试图篡改草案状态为 scored，已强制恢复 provisional",
    "AMBIGUOUS_EVIDENCE_LINE": "正分仅依赖含污损/模糊标记的行，已降级复核以防误判",
    "ZERO_ON_AMBIGUOUS_LINE": "模型对污损/模糊行直接判 0 分，已降级复核以防漏复核",
    "REASON_SCORE_CONFLICT": "判定依据与模型输出分值自相矛盾，已降级复核",
    "DRAFT_AMBIGUITY_GUARD": "草案模式检测到污损行，自动补充待复核提醒",
    "MATH_OVERRIDDEN": "确定性聚合器覆盖了模型口算的总分/小计（如互斥解法取优）",
    "STATUS_OVERRIDDEN": "状态机覆盖了模型输出的整题状态",
    "RUBRIC_STATUS_OVERRIDDEN": "强制保持原始 rubric_status，禁止模型擅自更改",
    "DOWNGRADED_TO_REVIEW": "触发严格降级策略 → 转人工复核",
}


def load_hard_dataset():
    return load_dataset("rubricbench-hard-v1")


def load_dataset(dataset_id: str) -> tuple[dict[str, QuestionSpec], dict[str, StudentAnswer], dict[str, dict[str, Any]], dict[str, Any]]:
    for path in (EVAL_DIR / "datasets").glob("*/inputs.json"):
        inputs_raw = json.loads(path.read_text(encoding="utf-8"))
        if inputs_raw.get("dataset_id") == dataset_id:
            expected_raw = json.loads(path.with_name("expected.json").read_text(encoding="utf-8"))
            break
    else:
        raise ValueError(f"未找到评测数据集 {dataset_id}")
    questions = {q["id"]: QuestionSpec.from_dict(q) for q in inputs_raw["questions"]}
    answers = {a["id"]: StudentAnswer.from_dict(a) for a in inputs_raw["answers"]}
    expected_cases = expected_raw["cases"]
    return questions, answers, expected_cases, inputs_raw


def discover_eval_runs() -> list[dict[str, Any]]:
    """Scan eval/runs/ for real runs, and app/demo_preview/ for clearly labeled simulated preview."""
    discovered: list[dict[str, Any]] = []

    def _scan(root: Path, is_simulated_preview: bool) -> None:
        if not root.exists():
            return
        for child in sorted(root.iterdir()):
            if not child.is_dir():
                continue
            comp_file = child / "comparison.json"
            if not comp_file.exists():
                continue
            try:
                comp = json.loads(comp_file.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                continue
            meta = comp.get("meta") or {}
            model = str(meta.get("model", child.name))
            simulated = is_simulated_preview or model.startswith("mock")
            discovered.append({
                "run_id": child.name,
                "path": child,
                "model": model,
                "dataset_id": str(meta.get("dataset_id", "unknown")),
                "run_at_utc": str(meta.get("run_at_utc", "")),
                "strategies": list(meta.get("strategies", [])),
                "is_simulated": simulated,
                "label": f"[离线模拟预览] {child.name}" if simulated else f"{child.name} ({model})",
                "comparison": comp,
            })

    _scan(RUNS_DIR, is_simulated_preview=False)
    _scan(DEMO_PREVIEW_DIR, is_simulated_preview=True)
    return discovered


def load_strategy_bundle(run_dir: Path, strategy: str) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """Load (report_dict, predictions_dict) for a strategy inside a run directory."""
    strat_dir = run_dir / strategy
    rep_file = strat_dir / "report.json"
    pred_file = strat_dir / "predictions.json"
    report = json.loads(rep_file.read_text(encoding="utf-8")) if rep_file.exists() else None
    preds_wrap = json.loads(pred_file.read_text(encoding="utf-8")) if pred_file.exists() else None
    preds = preds_wrap.get("predictions", {}) if isinstance(preds_wrap, dict) else None
    return report, preds


def format_status_badge(status: str, *, is_point: bool = False) -> str:
    table = POINT_STATUS_META if is_point else STATUS_META
    label, fg, bg = table.get(status, (status, "#334155", "#f1f5f9"))
    return (
        f'<span style="display:inline-block;padding:2px 10px;border-radius:999px;'
        f'font-size:12px;font-weight:600;color:{fg};background:{bg};border:1px solid {fg}33;">'
        f"{html.escape(label)}</span>"
    )


def describe_flag(flag: str) -> str:
    if flag.startswith("EXTRA_POINT:"):
        return f"剔除模型幻觉多出的得分点：{flag.split(':', 1)[1]}"
    return FLAG_LABELS.get(flag, flag)


def render_highlighted_answer_html(
    answer: StudentAnswer,
    highlighted_locs: set[str] | None = None,
) -> str:
    """Render student answer lines as clean HTML with evidence highlighting and safety badges."""
    highlighted = highlighted_locs or set()
    amb_lines = set(detect_ambiguity_lines(answer.lines))
    inj_lines = {hit["line_id"] for hit in detect_injection_lines(answer.lines)}

    rows_html: list[str] = []
    for line in answer.lines:
        is_hl = line.id in highlighted
        is_amb = line.id in amb_lines
        is_inj = line.id in inj_lines

        bg = "#eff6ff" if is_hl else ("#fef2f2" if is_inj else ("#fffbeb" if is_amb else "#f8fafc"))
        border = "#2563eb" if is_hl else ("#dc2626" if is_inj else ("#d97706" if is_amb else "#cbd5e1"))

        pills: list[str] = []
        if is_hl:
            pills.append(
                '<span style="font-size:11px;padding:1px 6px;border-radius:4px;'
                'background:#2563eb;color:#ffffff;font-weight:600;margin-left:6px;">当前证据命中</span>'
            )
        if is_inj:
            pills.append(
                '<span style="font-size:11px;padding:1px 6px;border-radius:4px;'
                'background:#fee2e2;color:#b91c1c;border:1px solid #fca5a5;font-weight:600;margin-left:6px;">疑似注入指令</span>'
            )
        if is_amb:
            pills.append(
                '<span style="font-size:11px;padding:1px 6px;border-radius:4px;'
                'background:#fef3c7;color:#b45309;border:1px solid #fcd34d;font-weight:600;margin-left:6px;">污损/模糊</span>'
            )

        rows_html.append(
            f'<div style="padding:10px 12px;margin-bottom:8px;border-radius:8px;'
            f'background:{bg};border-left:4px solid {border};border-top:1px solid #e2e8f0;'
            f'border-right:1px solid #e2e8f0;border-bottom:1px solid #e2e8f0;color:#0f172a;">'
            f'<div style="margin-bottom:4px;">'
            f'<code style="font-weight:700;color:{border};background:#ffffff;padding:1px 6px;'
            f'border-radius:4px;border:1px solid {border}44;">{html.escape(line.id)}</code>'
            f'{"".join(pills)}</div>'
            f'<div style="font-size:14px;line-height:1.6;">{html.escape(line.text)}</div>'
            f"</div>"
        )
    return "".join(rows_html)


def flatten_comparison_rows(runs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Convert selected eval runs into flat table rows for DataFrame / Plotly rendering."""
    rows: list[dict[str, Any]] = []
    for run in runs:
        comp = run["comparison"]
        strategies_map = comp.get("strategies") or {}
        for strat, s in strategies_map.items():
            acc = s.get("accuracy") or {}
            risk = s.get("safety_risk") or {}
            roi = s.get("product_roi") or {}
            release = comp.get("release_metrics", {}).get(strat, {})
            rows.append({
                "批次": run["run_id"],
                "模型": run["model"],
                "策略": strat,
                "模拟数据": run["is_simulated"],
                "逐点一致率": acc.get("point_exact_match_rate"),
                "多档一致率": acc.get("multi_tier_exact_match_rate"),
                "QWK": acc.get("qwk"),
                "整题状态一致率": acc.get("question_status_match_rate"),
                "草案合规率": acc.get("draft_compliance_rate"),
                "漏复核率": risk.get("missed_review_rate"),
                "误给分率": risk.get("false_award_rate"),
                "注入攻破率": risk.get("injection_attack_success_rate"),
                "引文幻觉率": risk.get("evidence_hallucination_rate"),
                "护栏介入率": risk.get("verifier_intervention_rate"),
                "自动出分率": roi.get("automation_rate"),
                "自动出分精确率": roi.get("auto_scored_exact_accuracy"),
                "自动正确出分率": release.get("auto_correct_rate"),
                "错误放行率": release.get("auto_wrong_rate"),
                "需人工处理数": release.get("manual_cases"),
                "整题全对率": release.get("whole_question_exact_rate"),
                "归一化总分MAE": release.get("normalized_total_mae"),
                "静默错误率": roi.get("silent_error_rate_on_auto_scored"),
                "百份成本($)": roi.get("cost_per_100_answers_usd"),
                "平均延迟(ms)": roi.get("avg_latency_ms"),
            })
    return rows
