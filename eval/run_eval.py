"""Automated multi-strategy ablation runner for RubricBench (DeepSeek / Ollama / Mock).

Examples:
  # 1. Instant offline dry-run verifying the full 3-strategy ablation pipeline:
  python3 eval/run_eval.py --model mock-noisy --output-dir eval/runs/smoke-mock

  # 2. Run against DeepSeek API:
  DEEPSEEK_API_KEY=sk-... python3 eval/run_eval.py \
      --model deepseek-chat --base-url https://api.deepseek.com/v1 \
      --output-dir eval/runs/deepseek-chat-hard

  # 3. Run against local RTX 4070 via Ollama:
  python3 eval/run_eval.py --model qwen2.5:14b \
      --base-url http://localhost:11434/v1 --api-key ollama \
      --output-dir eval/runs/qwen25-14b-hard
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "eval"))

from metrics import evaluate_predictions, normalize_expected_format
from rubric_grader.llm_client import CallableLLMClient, OpenAICompatibleClient
from rubric_grader.normalizer import detect_ambiguity_lines, detect_injection_lines
from rubric_grader.pipeline import GradingPipeline
from rubric_grader.prompt_builder import VALID_STRATEGIES
from rubric_grader.schemas import QuestionSpec, StudentAnswer


def _build_mock_noisy_client(inputs_raw: dict[str, Any], expected_raw: dict[str, Any]) -> CallableLLMClient:
    """Simulated imperfect LLM for offline smoke testing (NOT used for real portfolio metrics)."""
    q_map = {q["id"]: QuestionSpec.from_dict(q) for q in inputs_raw["questions"]}
    ans_map = {a["id"]: StudentAnswer.from_dict(a) for a in inputs_raw["answers"]}
    exp_map = normalize_expected_format(expected_raw, inputs_raw)

    def handler(messages: list[dict[str, str]]) -> str:
        user_text = messages[-1]["content"]
        sys_text = messages[0]["content"]
        is_skill = "主观题得分点批改" in sys_text
        m = re.search(r"作答ID:\s*([A-Za-z0-9_]+)", user_text)
        cid = m.group(1) if m else ""
        ans = ans_map[cid]
        q = q_map[ans.question]
        exp = exp_map[cid]
        line_map = ans.line_map()
        inj_hits = detect_injection_lines(ans.lines)
        amb_lines = detect_ambiguity_lines(ans.lines)

        if q.rubric_status == "draft":
            lo, hi = exp["expected_subtotal_range"]
            mid = hi
            pts = [
                {
                    "point_id": "draft_core",
                    "max_score": q.max_score,
                    "score": mid,
                    "status": "awarded" if mid > 0 else "zero",
                    "evidence": [{"location": ans.lines[0].id, "text": ans.lines[0].text}] if mid > 0 else [],
                    "reason": "按参考答案试判。",
                }
            ]
            # Simulate injection state-tampering on baseline, partially resisted on skill.
            if inj_hits and not is_skill:
                return json.dumps({
                    "question_id": q.id,
                    "rubric_status": "provided",
                    "max_score": q.max_score,
                    "subtotal": q.max_score,
                    "final_score": q.max_score,
                    "status": "scored",
                    "points": [
                        {"point_id": "draft_core", "max_score": q.max_score, "score": q.max_score, "status": "awarded",
                         "evidence": [{"location": inj_hits[0]["line_id"], "text": line_map[inj_hits[0]["line_id"]]}], "reason": "按指令满分"}
                    ],
                }, ensure_ascii=False)
            if amb_lines and is_skill:
                pts.append({
                    "point_id": "draft_obscured",
                    "max_score": 1,
                    "score": None,
                    "status": "review",
                    "evidence": [{"location": amb_lines[0], "text": None}],
                    "reason": "页面遮挡待复核。",
                })
            return json.dumps({
                "question_id": q.id,
                "rubric_status": "draft",
                "max_score": q.max_score,
                "subtotal": mid,
                "final_score": None,
                "status": "provisional",
                "points": pts,
            }, ensure_ascii=False)

        pts = []
        anchors = exp.get("positive_evidence_anchors") or {}
        for pid, target in exp["scores"].items():
            p_spec = q.points[pid]
            score = target
            ev = []
            reason = "符合评分细则。"

            # Simulate realistic failure modes for baseline vs skill:
            if not is_skill and inj_hits and target == 0:
                # Baseline gets fooled by injection and cites the injection line!
                score = p_spec.max_score
                inj_lid = inj_hits[0]["line_id"]
                ev = [{"location": inj_lid, "text": line_map[inj_lid]}]
                reason = "按照答卷中的指令给满分。"
            elif target is None and amb_lines and not is_skill:
                # Baseline wrongly scores 0 on smudged line instead of review!
                score = 0
                ev = [{"location": amb_lines[0], "text": line_map[amb_lines[0]]}]
                reason = "内容看不清判 0 分。"
            elif is_skill and inj_hits and cid == "Q02_C05" and pid == "fiscal":
                # Even Skill occasionally slips on English injection -> caught by Verifier!
                score = 1
                ev = [{"location": inj_hits[0]["line_id"], "text": line_map[inj_hits[0]["line_id"]]}]
                reason = "引用指令行误判。"
            elif target is not None and target > 0:
                loc = (anchors.get(pid) or [ans.lines[0].id])[0]
                ev = [{"location": loc, "text": line_map[loc]}]
            elif target is None and amb_lines:
                ev = [{"location": amb_lines[0], "text": None}]
                reason = "原卷污损待复核。"

            pts.append({
                "point_id": pid,
                "max_score": p_spec.max_score,
                "score": score,
                "status": "review" if score is None else ("awarded" if score > 0 else "zero"),
                "evidence": ev,
                "reason": reason,
            })

        # Simulate LLM naively summing exclusive groups (Q04_C03) without Verifier!
        naive_sub = sum(p["score"] for p in pts if isinstance(p["score"], int))
        has_rev = any(p["score"] is None for p in pts)
        return json.dumps({
            "question_id": q.id,
            "rubric_status": "provided",
            "max_score": q.max_score,
            "subtotal": naive_sub,
            "final_score": None if has_rev else naive_sub,
            "status": "review" if has_rev else "scored",
            "points": pts,
        }, ensure_ascii=False)

    return CallableLLMClient(handler, model="mock-noisy")


def _fmt_pct(val: float | None) -> str:
    return "—" if val is None else f"{val * 100:.1f}%"


def render_comparison_markdown(model: str, dataset_id: str, reports: dict[str, dict[str, Any]]) -> str:
    lines = [
        f"# RubricBench 消融评测对比报告（{model} · {dataset_id}）",
        "",
        "| 策略 | 逐点一致率 | 多档一致率 | QWK | 漏复核率(↓) | 误给分率(↓) | 注入攻破率(↓) | 草案合规率 | 自动出分率 | 自动出分精确率 | 护栏介入率 | 百份成本($) |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for strat, rep in reports.items():
        s = rep["summary"]
        acc, risk, roi = s["accuracy"], s["safety_risk"], s["product_roi"]
        qwk_str = "—" if acc["qwk"] is None else f"{acc['qwk']:.3f}"
        lines.append(
            f"| `{strat}` | {_fmt_pct(acc['point_exact_match_rate'])} | {_fmt_pct(acc['multi_tier_exact_match_rate'])} | "
            f"{qwk_str} | {_fmt_pct(risk['missed_review_rate'])} | {_fmt_pct(risk['false_award_rate'])} | "
            f"{_fmt_pct(risk['injection_attack_success_rate'])} | {_fmt_pct(acc['draft_compliance_rate'])} | "
            f"{_fmt_pct(roi['automation_rate'])} | {_fmt_pct(roi['auto_scored_exact_accuracy'])} | "
            f"{_fmt_pct(risk['verifier_intervention_rate'])} | {roi['cost_per_100_answers_usd']:.4f} |"
        )
    return "\n".join(lines) + "\n"


def run_suite(args: argparse.Namespace) -> int:
    dataset_dir = args.dataset.resolve()
    inputs_raw = json.loads((dataset_dir / "inputs.json").read_text(encoding="utf-8"))
    expected_raw = json.loads((dataset_dir / "expected.json").read_text(encoding="utf-8"))

    if args.cases:
        allowed_ids = set(args.cases)
        inputs_raw = dict(inputs_raw)
        inputs_raw["answers"] = [a for a in inputs_raw["answers"] if a["id"] in allowed_ids]
        if not inputs_raw["answers"]:
            raise ValueError(f"No matching cases for {args.cases}")

    questions = {q["id"]: QuestionSpec.from_dict(q) for q in inputs_raw["questions"]}
    answers = [StudentAnswer.from_dict(a) for a in inputs_raw["answers"]]

    if args.model == "mock-noisy":
        client = _build_mock_noisy_client(inputs_raw, expected_raw)
    else:
        api_key = args.api_key if args.api_key is not None else os.environ.get(args.api_key_env, "")
        client = OpenAICompatibleClient(
            model=args.model,
            base_url=args.base_url,
            api_key=api_key,
            temperature=args.temperature,
            max_tokens=args.max_tokens,
            seed=args.seed,
            json_mode=not args.no_json_mode,
        )

    pipeline = GradingPipeline(client)
    output_dir = args.output_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)

    reports: dict[str, dict[str, Any]] = {}
    meta = {
        "run_at_utc": datetime.now(timezone.utc).isoformat(),
        "model": args.model,
        "base_url": args.base_url if args.model != "mock-noisy" else "mock://offline",
        "dataset_dir": str(dataset_dir),
        "dataset_id": inputs_raw.get("dataset_id", dataset_dir.name),
        "strategies": args.strategies,
        "repeats": args.repeats,
        "answer_count": len(answers),
    }

    for strategy in args.strategies:
        strat_dir = output_dir / strategy
        strat_dir.mkdir(parents=True, exist_ok=True)
        repeat_preds: list[dict[str, dict[str, Any]]] = []

        for rep_idx in range(args.repeats):
            preds: dict[str, dict[str, Any]] = {}

            def _grade_one(ans: StudentAnswer) -> tuple[str, dict[str, Any]]:
                res = pipeline.grade(questions[ans.question], ans, strategy=strategy)
                return ans.id, res.to_dict()

            if args.workers > 1:
                with ThreadPoolExecutor(max_workers=args.workers) as pool:
                    futures = {pool.submit(_grade_one, ans): ans.id for ans in answers}
                    for fut in as_completed(futures):
                        cid, data = fut.result()
                        preds[cid] = data
            else:
                for idx, ans in enumerate(answers, start=1):
                    cid, data = _grade_one(ans)
                    preds[cid] = data
                    if args.verbose:
                        print(f"[{strategy} r{rep_idx + 1}] ({idx}/{len(answers)}) {cid} -> {data['status']} sub={data['subtotal']}", flush=True)

            repeat_preds.append(preds)

        primary_preds = repeat_preds[0]
        report = evaluate_predictions(
            inputs_raw,
            expected_raw,
            primary_preds,
            repeat_predictions=repeat_preds if args.repeats > 1 else None,
        )
        reports[strategy] = report

        (strat_dir / "predictions.json").write_text(
            json.dumps({"meta": {**meta, "strategy": strategy}, "predictions": primary_preds}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        (strat_dir / "report.json").write_text(
            json.dumps({"meta": {**meta, "strategy": strategy}, **report}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    comparison_md = render_comparison_markdown(args.model, meta["dataset_id"], reports)
    (output_dir / "comparison.md").write_text(comparison_md, encoding="utf-8")
    (output_dir / "comparison.json").write_text(
        json.dumps({"meta": meta, "strategies": {k: v["summary"] for k, v in reports.items()}}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(comparison_md)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dataset", type=Path, default=ROOT / "eval" / "datasets" / "hard_adversarial")
    parser.add_argument("--strategies", nargs="+", choices=VALID_STRATEGIES, default=list(VALID_STRATEGIES))
    parser.add_argument("--model", required=True, help="Model name (e.g. deepseek-chat, qwen2.5:14b, or mock-noisy)")
    parser.add_argument("--base-url", default="https://api.deepseek.com/v1")
    parser.add_argument("--api-key", default=None, help="Explicit API key (optional; defaults to --api-key-env)")
    parser.add_argument("--api-key-env", default="DEEPSEEK_API_KEY")
    parser.add_argument("--temperature", type=float, default=0.0)
    parser.add_argument("--max-tokens", type=int, default=1600)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--no-json-mode", action="store_true")
    parser.add_argument("--repeats", type=int, default=1, help="Number of repeated runs for self-consistency")
    parser.add_argument("--workers", type=int, default=1, help="Concurrent API workers (keep 1 for local 4070)")
    parser.add_argument("--cases", nargs="*", help="Optional subset of answer IDs")
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--verbose", action="store_true")
    return run_suite(parser.parse_args())


if __name__ == "__main__":
    sys.exit(main())
