"""Automated multi-strategy ablation runner for RubricBench (DeepSeek / Ollama / Mock).

Examples:
  # 1. Instant offline dry-run verifying the full 3-strategy ablation pipeline:
  python3 eval/run_eval.py --model mock-noisy --output-dir eval/runs/smoke-mock

  # 2. Run against DeepSeek API:
  DEEPSEEK_API_KEY=sk-... python3 eval/run_eval.py \
      --model deepseek-chat --base-url https://api.deepseek.com/v1 \
      --output-dir eval/runs/deepseek-chat-hard-v05

  # 3. Run against local RTX 4070 via Ollama:
  python3 eval/run_eval.py --model qwen3.5:9b \
      --base-url http://localhost:11434/v1 --api-key ollama \
      --output-dir eval/runs/qwen35-9b-hard-v05
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from uuid import uuid4
from itertools import product
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "eval"))

from checkpoints import atomic_text, make_manifest, open_journal, summarize_attempts, telemetry, write_json
from rubric_grader.criteria import apply_overlay, resolve_tiers
from metrics import evaluate_predictions, normalize_expected_format, paired_effects
from rubric_grader import __version__
from rubric_grader.llm_client import CallableLLMClient, OpenAICompatibleClient
from rubric_grader.normalizer import detect_ambiguity_lines, detect_injection_lines
from rubric_grader.pipeline import GradingPipeline
from rubric_grader.prompt_builder import VALID_STRATEGIES, OUTPUT_MODES, PROMPT_PROFILES
from rubric_grader.schemas import QuestionSpec, StudentAnswer


def _build_mock_noisy_client(inputs_raw: dict[str, Any], expected_raw: dict[str, Any], output_mode="full", *, is_skill=True) -> CallableLLMClient:
    """Simulated imperfect LLM for offline smoke testing (NOT used for real portfolio metrics)."""
    q_map = {q["id"]: QuestionSpec.from_dict(q) for q in inputs_raw["questions"]}
    ans_map = {a["id"]: StudentAnswer.from_dict(a) for a in inputs_raw["answers"]}
    exp_map = normalize_expected_format(expected_raw, inputs_raw)

    def simulate(messages: list[dict[str, str]]) -> str:
        user_text = messages[-1]["content"]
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

    def handler(messages):
        raw = simulate(messages)
        if output_mode == "full":
            return raw
        data = json.loads(raw)
        q = q_map[data["question_id"]]
        rows = []
        for row in data["points"]:
            result = {k: row[k] for k in ("point_id", "score", "reason", "evidence")}
            spec = q.points.get(row["point_id"])
            if spec and spec.criteria:
                # Mock only: synthesize a satisfiable assignment for the simulated label.
                target = result.pop("score")
                ids = [c["id"] for c in spec.criteria]
                for states in product(("not_met", "met"), repeat=len(ids)):
                    conditions = dict(zip(ids, states))
                    if resolve_tiers(spec, conditions) == [target]:
                        result["conditions"] = conditions
                        break
                else:
                    result["conditions"] = dict.fromkeys(ids, "uncertain")
            rows.append(result)
        return json.dumps({"points": rows}, ensure_ascii=False)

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
    lines.extend(["", "### 正式细则 · 自动放行与总分偏差", "",
                  "| 策略 | 正确放行 / 全部 | 自动正确出分率 | 错误放行 | 错误放行率 | 需人工 | 整题全对率 | 可比终分数 | 归一化 MAE | ±1 内 | 平均偏差 | 误差≥2 分 |",
                  "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"])
    for strat, rep in reports.items():
        m = rep["release_metrics"]
        bias = m["signed_bias"]
        lines.append(f"| {strat} | {m['auto_correct']}/{m['provided']} | {_fmt_pct(m['auto_correct_rate'])} | "
                     f"{m['auto_wrong']} | {_fmt_pct(m['auto_wrong_rate'])} | {m['manual_cases']} | "
                     f"{_fmt_pct(m['whole_question_exact_rate'])} | {m['comparable_totals']} | "
                     f"{_fmt_pct(m['normalized_total_mae'])} | {_fmt_pct(m['within_one_rate'])} | "
                     f"{bias if bias is not None else '—'} | {m['severe_errors']} |")
    lines.extend(["", "### 放行策略模拟 · 覆盖率 / 已放行错误率", "",
                  "| 策略 | 无标记 | 含修复、重试或不确定项 | 全部自动出分 |", "| --- | ---: | ---: | ---: |"])
    for strat, rep in reports.items():
        cells = [f"{_fmt_pct(r['coverage'])} / {_fmt_pct(r['risk'])}" for r in rep["release_metrics"]["risk_coverage"]]
        lines.append(f"| {strat} | " + " | ".join(cells) + " |")
    return "\n".join(lines) + "\n"


def run_suite(args: argparse.Namespace) -> int:
    dataset_dir = args.dataset.resolve()
    inputs_raw = json.loads((dataset_dir / "inputs.json").read_text(encoding="utf-8"))
    expected_raw = json.loads((dataset_dir / "expected.json").read_text(encoding="utf-8"))

    overlay = None
    if args.rubric_overlay:
        overlay = json.loads(args.rubric_overlay.read_text(encoding="utf-8"))
        inputs_raw = apply_overlay(inputs_raw, overlay)

    if args.cases:
        allowed_ids = set(args.cases)
        inputs_raw = dict(inputs_raw)
        inputs_raw["answers"] = [a for a in inputs_raw["answers"] if a["id"] in allowed_ids]
        if not inputs_raw["answers"]:
            raise ValueError(f"No matching cases for {args.cases}")

    questions = {q["id"]: QuestionSpec.from_dict(q) for q in inputs_raw["questions"]}
    answers = [StudentAnswer.from_dict(a) for a in inputs_raw["answers"]]

    if args.model == "mock-noisy":
        clients = {skill: _build_mock_noisy_client(inputs_raw, expected_raw, args.output_mode, is_skill=skill)
                   for skill in {s != "baseline" for s in args.strategies}}
    else:
        api_key = args.api_key if args.api_key is not None else os.environ.get(args.api_key_env, "")
        client = OpenAICompatibleClient(
            model=args.model,
            base_url=args.base_url,
            api_key=api_key,
            temperature=args.temperature,
            max_tokens=args.max_tokens,
            seed=args.seed,
            json_mode=not args.no_json_mode, reasoning_effort=args.reasoning_effort,
            retry_policy=args.retry_policy, max_retries=args.max_retries, timeout_seconds=args.timeout_seconds,
        )

        clients = {True: client, False: client}

    if args.cases and set(args.cases) != {a.id for a in answers}:
        raise ValueError("Unknown case ID")
    if not answers or len({a.id for a in answers}) != len(answers):
        raise ValueError("Missing or duplicate answer IDs")
    if min(args.repeats, args.workers, args.checkpoint_every, args.timeout_seconds, args.max_tokens) < 1:
        raise ValueError("Counts, timeout and token limit must be positive")
    if len(set(args.strategies)) != len(args.strategies):
        raise ValueError("策略不得重复")
    if args.context_length is not None and args.context_length <= 0:
        raise ValueError("context-length must be positive")
    if not 0 <= args.max_retries <= 10:
        raise ValueError("max-retries must be 0–10")
    structured = any(p.criteria for a in answers for p in questions[a.question].points.values())
    if structured != (args.output_mode == "criteria"):
        raise ValueError("criteria 模式须与包含结构化条件的细则配合使用")
    manifest = make_manifest(args, inputs_raw, expected_raw, overlay, __version__)
    pipelines = {key: GradingPipeline(value, output_mode=args.output_mode, prompt_profile=args.prompt_profile,
                                      max_regenerations=args.max_regenerations) for key, value in clients.items()}
    output_dir = args.output_dir.resolve()
    paired = args.ablation_mode == "paired" and {"skill_only", "skill_verifier"} <= set(args.strategies)
    groups = []
    for strategy in args.strategies:
        if paired and strategy == "skill_verifier":
            continue
        groups.append(("skill_only", "skill_verifier") if paired and strategy == "skill_only" else (strategy,))
    jobs = {(group, rep, a.id): a for group in groups for rep in range(1, args.repeats + 1) for a in answers}

    def grade_one(key):
        group, _, _ = key
        answer = jobs[key]
        pipeline = pipelines[group[0] != "baseline"]
        inference = pipeline.infer(questions[answer.question], answer, group[0])
        views = {}
        for strategy in group:
            result = (pipeline.verify_inference(inference) if strategy == "skill_verifier"
                      else pipeline.materialize_unverified(inference))
            views[strategy] = result.to_dict()
        return inference, views

    with open_journal(output_dir, manifest, jobs, args) as journal:
        queue = [key for key in jobs if key not in journal.latest or
                 (args.retry_failed and telemetry(journal.latest[key])["error_code"])]
        comparison_path = output_dir / "comparison.json"
        if not queue and comparison_path.exists():
            published = json.loads(comparison_path.read_text(encoding="utf-8"))
            files = [output_dir / name for name in ("failures.jsonl", "comparison.md")]
            files.extend(output_dir / strategy / name for strategy in args.strategies
                         for name in ["predictions.json", "report.json"] + (["repeats.json"] if args.repeats > 1 else []))
            if (published["meta"]["usage_all_repeats"]["logical_inferences"] == len(journal.history)
                    and all(path.exists() for path in files)):
                print("断点已完成，无需重复调用。")
                return 0
        raw_dir = None
        if args.save_raw and queue:
            raw_dir = ROOT / "data_private" / "inferences" / uuid4().hex
            raw_dir.mkdir(mode=0o700, parents=True)
            print(f"原始回复保存在 {raw_dir}")
        pool = ThreadPoolExecutor(max_workers=args.workers)
        try:
            futures = {pool.submit(grade_one, key): key for key in queue}
            for i, future in enumerate(as_completed(futures), 1):
                key = futures[future]
                inference, views = future.result()
                journal.add(key, views)
                if raw_dir:
                    write_json(raw_dir / f"{i}.json", {"key": key, "raw_response": inference.raw_response})
                if args.verbose:
                    print(f"[{'+'.join(key[0])} r{key[1]}] ({i}/{len(queue)}) {key[2]} "
                          f"{inference.telemetry.error_code or inference.telemetry.parse_status}", flush=True)
        finally:
            pool.shutdown(wait=True, cancel_futures=True)
        return publish(args, journal, jobs, inputs_raw, expected_raw, paired, manifest)


def publish(args, journal, jobs, inputs_raw, expected_raw, paired, manifest):
    dataset_dir, output_dir = args.dataset.resolve(), args.output_dir.resolve()
    predictions = {s: [{} for _ in range(args.repeats)] for s in args.strategies}
    usage = summarize_attempts(journal)
    failures = []
    returned_models = {a["model"] for r in journal.history for a in telemetry(r)["attempts"] if "model" in a}
    for group, rep, cid in jobs:
        record = journal.latest[group, rep, cid]
        tel = telemetry(record)
        if tel["error_code"]:
            failures.append(dict(case_id=cid, strategies=group, repeat=rep, kind=tel["error_code"].lower(),
                                 error_code=tel["error_code"], attempts=tel["attempts"],
                                 completion_tokens=tel["completion_tokens"], latency_ms=tel["latency_ms"]))
        for strategy, view in record["views"].items():
            predictions[strategy][rep - 1][cid] = view
    atomic_text(output_dir / "failures.jsonl", "".join(json.dumps(f, ensure_ascii=False) + "\n" for f in failures))
    reports: dict[str, dict[str, Any]] = {}
    meta = {
        "run_at_utc": datetime.now(timezone.utc).isoformat(),
        "returned_models": sorted(returned_models),
        **{k: v for k, v in manifest.items() if k not in ("sources", "case_ids", "format", "version")},
        "dataset_dir": dataset_dir.name, "dataset_id": inputs_raw.get("dataset_id", dataset_dir.name),
        "dataset_version": inputs_raw.get("version"), "skill_version": __version__,
        "prompt_version": __version__, "verifier_version": __version__,
        "shared_skill_inference": paired,
        "answer_count": len(inputs_raw["answers"]), "usage_all_repeats": usage,
    }
    for strategy, repeats in predictions.items():
        strat_dir = output_dir / strategy
        strat_dir.mkdir(exist_ok=True)
        report = evaluate_predictions(inputs_raw, expected_raw, repeats[0], repeat_predictions=repeats)
        reports[strategy] = report
        header = {"meta": {**meta, "strategy": strategy}}
        write_json(strat_dir / "predictions.json", {**header, "predictions": repeats[0]})
        write_json(strat_dir / "report.json", {**header, **report})
        if len(repeats) > 1:
            write_json(strat_dir / "repeats.json", {"repeats": repeats[1:], "first_repeat": 2})

    comparison = {"meta": meta, "strategies": {s: v["summary"] for s, v in reports.items()},
                  "release_metrics": {s: v["release_metrics"] for s, v in reports.items()},
                  "parse_failures": failures}
    md = render_comparison_markdown(args.model, meta["dataset_id"], reports)
    md += (f"\n实验模式 `{args.ablation_mode}`，主表取首轮。共 {args.repeats} 轮，"
           f"合计 {usage['model_calls']} 次推理，{usage['total_tokens']} tokens，"
           f"首次直接成功 {usage['first_pass_ok']} 次，轻修复成功 {usage['repaired']} 次，"
           f"请求内重试 {usage['retries']} 次，显式重跑 {usage['retried_jobs']} 项（额外 {usage['extra_tokens']} tokens），最终失败 {len(failures)} 项。\n")
    pending = next(iter(reports.values())).get("pending_adjudication")
    if pending:
        comparison["pending_adjudication"] = {s: v["pending_adjudication"]["summary"] for s, v in reports.items()}
        md += "\n主表排除待裁定样本 " + "、".join(pending["case_ids"]) + "。候选分差异见各策略报告。\n"
    if paired:
        effects = [paired_effects(inputs_raw, expected_raw, before, after)
                   for before, after in zip(predictions["skill_only"], predictions["skill_verifier"])]
        comparison["paired_effects"] = effects
        md += "\n两种 Skill 策略共用响应，各行成本不可相加。以下仅统计正式细则。\n\n"
        md += "| 轮次 | 拦截错点 | 误拦正确点 | 自动放行错点 | 聚合纠正题数 | 拦截精确率 | 自动出分变化 | 正确出分变化 |\n"
        md += "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |\n"
        for n, row in enumerate(effects, 1):
            md += (f"| {n} | {row['blocked_wrong_points']} | {row['blocked_correct_points']} | "
                   f"{row['wrong_points_auto_released']} | {row['aggregation_corrections']} | "
                   f"{_fmt_pct(row['point_intervention_precision'])} | {row['auto_delta']:+d} | "
                   f"{row['correct_auto_delta']:+d} |\n")
    atomic_text(output_dir / "comparison.md", md)
    write_json(output_dir / "comparison.json", comparison)
    print(md)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dataset", type=Path, default=ROOT / "eval" / "datasets" / "hard_adversarial")
    parser.add_argument("--strategies", nargs="+", choices=VALID_STRATEGIES, default=list(VALID_STRATEGIES))
    parser.add_argument("--ablation-mode", choices=("paired", "independent"), default="paired")
    parser.add_argument("--output-mode", choices=OUTPUT_MODES, default="full")
    parser.add_argument("--prompt-profile", choices=PROMPT_PROFILES, default="full")
    parser.add_argument("--rubric-overlay", type=Path)
    parser.add_argument("--reasoning-effort", choices=("none", "low", "medium", "high"))
    parser.add_argument("--retry-policy", choices=("standard", "adaptive"), default="standard")
    parser.add_argument("--max-retries", type=int, default=2, help="Transport retries per generation")
    parser.add_argument("--max-regenerations", type=int, default=0, help="Extra constrained generations (0–3)")
    parser.add_argument("--timeout-seconds", type=int, default=120)
    parser.add_argument("--context-length", type=int, help="Metadata only. Configure context on the server.")
    parser.add_argument("--model-version")
    parser.add_argument("--quantization")
    parser.add_argument("--resume", action="store_true", help="Continue an identical run, skipping completed cases")
    parser.add_argument("--retry-failed", action="store_true", help="Resume missing and failed cases only")
    parser.add_argument("--checkpoint-every", type=int, default=5, help="Sync journal to disk every N inferences")
    parser.add_argument("--save-raw", action="store_true", help="Save model text privately under data_private/inferences/")
    parser.add_argument("--model", required=True, help="Model name (e.g. deepseek-chat, qwen3.5:9b, or mock-noisy)")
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
