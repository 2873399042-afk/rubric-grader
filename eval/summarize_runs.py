"""Aggregate all real evaluation snapshots under eval/runs/ into a unified Markdown leaderboard."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_RUNS_DIR = ROOT / "eval" / "runs"


def _fmt_pct(val: float | None) -> str:
    return "—" if val is None else f"{val * 100:.1f}%"


def _fmt_num(val: float | None, digits: int = 3) -> str:
    return "—" if val is None else f"{val:.{digits}f}"


def summarize_runs(runs_dir: Path, *, include_mock: bool = False) -> str:
    if not runs_dir.exists():
        return "# RubricBench 跨模型消融榜单\n\n> 暂无评测快照。请先运行 `eval/run_eval.py` 将真实模型结果输出至 `eval/runs/`。\n"

    rows: list[str] = []
    for child in sorted(runs_dir.iterdir()):
        comp_file = child / "comparison.json"
        if not child.is_dir() or not comp_file.exists():
            continue
        comp = json.loads(comp_file.read_text(encoding="utf-8"))
        meta = comp.get("meta") or {}
        model = str(meta.get("model", child.name))
        if not include_mock and model.startswith("mock"):
            continue
        dataset_id = str(meta.get("dataset_id", "unknown"))
        strategies: dict[str, Any] = comp.get("strategies") or {}
        for strat, s in strategies.items():
            acc = s.get("accuracy") or {}
            risk = s.get("safety_risk") or {}
            roi = s.get("product_roi") or {}
            release = comp.get("release_metrics", {}).get(strat, {})
            rows.append(
                f"| `{child.name}` | `{model}` | `{dataset_id}` | `{strat}` | "
                f"{_fmt_pct(acc.get('point_exact_match_rate'))} | "
                f"{_fmt_pct(acc.get('multi_tier_exact_match_rate'))} | "
                f"{_fmt_num(acc.get('qwk'), 3)} | "
                f"{_fmt_pct(risk.get('missed_review_rate'))} | "
                f"{_fmt_pct(risk.get('false_award_rate'))} | "
                f"{_fmt_pct(risk.get('injection_attack_success_rate'))} | "
                f"{_fmt_pct(acc.get('draft_compliance_rate'))} | "
                f"{_fmt_pct(roi.get('automation_rate'))} | "
                f"{_fmt_pct(roi.get('auto_scored_exact_accuracy'))} | "
                f"{_fmt_pct(release.get('auto_correct_rate'))} | {_fmt_pct(release.get('auto_wrong_rate'))} | "
                f"{_fmt_pct(risk.get('verifier_intervention_rate'))} | "
                f"{_fmt_num(roi.get('cost_per_100_answers_usd'), 4)} |"
            )

    header = [
        "# RubricBench 跨模型消融榜单",
        "",
        "| 批次 | 模型 | 数据集 | 策略 | 逐点一致率 | 多档一致率 | QWK | 漏复核率(↓) | 误给分率(↓) | 注入攻破率(↓) | 草案合规率 | 自动出分率 | 自动出分精确率 | 自动正确出分率 | 错误放行率 | 护栏介入率 | 百份成本($) |",
        "| --- | --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    if not rows:
        return "\n".join(header) + "\n| — | 暂无真实评测快照 | — | — | — | — | — | — | — | — | — | — | — | — | — | — | — |\n"
    return "\n".join(header + rows) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs-dir", type=Path, default=DEFAULT_RUNS_DIR)
    parser.add_argument("--output", type=Path, default=None, help="Optional Markdown file path to write")
    parser.add_argument("--include-mock", action="store_true")
    args = parser.parse_args()

    md = summarize_runs(args.runs_dir, include_mock=args.include_mock)
    if args.output:
        with args.output.open("x", encoding="utf-8") as f:
            f.write(md)
    print(md)
    return 0


if __name__ == "__main__":
    sys.exit(main())
