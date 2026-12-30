"""Bundle datasets and evaluation snapshots into web/data/bundle.json for the static web UI.

Supports both RubricBench-Hard (synthetic adversarial) and RubricBench-Real (anonymized real scans).

Usage:
  python3 web/build_data.py
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from rubric_grader.normalizer import detect_ambiguity_lines, detect_injection_lines  # noqa: E402
from rubric_grader.schemas import StudentAnswer  # noqa: E402

DATASETS: dict[str, Path] = {
    "rubricbench-real-v1.1": ROOT / "eval" / "datasets" / "real_scans_v1_1",
    "rubricbench-tiers-v1": ROOT / "eval" / "datasets" / "tier_boundaries",
    "rubricbench-hard-v1": ROOT / "eval" / "datasets" / "hard_adversarial",
    "rubricbench-real-v1": ROOT / "eval" / "datasets" / "real_scans",
}
REAL_RUNS_DIR = ROOT / "eval" / "runs"
PREVIEW_RUNS_DIR = ROOT / "app" / "demo_preview"
OUTPUT = ROOT / "web" / "data" / "bundle.json"
STRATEGY_ORDER = ("baseline", "skill_only", "skill_verifier")


def line_signals(answer: StudentAnswer) -> dict[str, list[str]]:
    return {
        "ambiguity": detect_ambiguity_lines(answer.lines),
        "injection": sorted({hit["line_id"] for hit in detect_injection_lines(answer.lines)}),
    }


def load_dataset(ds_dir: Path) -> dict[str, Any]:
    inputs = json.loads((ds_dir / "inputs.json").read_text(encoding="utf-8"))
    expected = json.loads((ds_dir / "expected.json").read_text(encoding="utf-8"))
    signals = {
        raw["id"]: line_signals(StudentAnswer.from_dict(raw)) for raw in inputs["answers"]
    }
    return {
        "id": inputs.get("dataset_id", ds_dir.name),
        "questions": inputs["questions"],
        "answers": inputs["answers"],
        "expected": expected["cases"],
        "signals": signals,
    }


def load_run(run_dir: Path, force_simulated: bool) -> dict[str, Any] | None:
    comp_file = run_dir / "comparison.json"
    if not comp_file.exists():
        return None
    comp = json.loads(comp_file.read_text(encoding="utf-8"))
    meta = comp.get("meta") or {}
    model = str(meta.get("model", run_dir.name))
    strategies: dict[str, Any] = {}
    for strat in STRATEGY_ORDER:
        rep_file = run_dir / strat / "report.json"
        pred_file = run_dir / strat / "predictions.json"
        if not rep_file.exists() or not pred_file.exists():
            continue
        rep = json.loads(rep_file.read_text(encoding="utf-8"))
        preds = json.loads(pred_file.read_text(encoding="utf-8")).get("predictions", {})
        strategies[strat] = {
            "summary": rep.get("summary", {}),
            "release": rep.get("release_metrics", {}),
            "mismatches": rep.get("mismatches", []),
            "predictions": preds,
        }
    if not strategies:
        return None
    return {
        "run_id": run_dir.name,
        "model": model,
        "dataset_id": meta.get("dataset_id", "rubricbench-hard-v1"),
        "run_at_utc": meta.get("run_at_utc"),
        "is_simulated": force_simulated or model.startswith("mock"),
        "strategies": strategies,
    }


def collect_runs() -> list[dict[str, Any]]:
    runs: list[dict[str, Any]] = []
    for root, simulated in ((REAL_RUNS_DIR, False), (PREVIEW_RUNS_DIR, True)):
        if not root.exists():
            continue
        for child in sorted(root.iterdir()):
            if child.is_dir():
                run = load_run(child, simulated)
                if run:
                    runs.append(run)
    # Real runs first, simulated preview last.
    runs.sort(key=lambda r: (r["is_simulated"], r["run_id"]))
    return runs


def build_bundle() -> dict[str, Any]:
    datasets = {ds_id: load_dataset(ds_dir) for ds_id, ds_dir in DATASETS.items() if ds_dir.exists()}
    default_ds = datasets.get("rubricbench-hard-v1") or next(iter(datasets.values()))
    return {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "dataset": default_ds,  # Backward-compatible default key
        "datasets": datasets,
        "runs": collect_runs(),
    }


def main() -> int:
    bundle = build_bundle()
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(bundle, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    real = sum(1 for r in bundle["runs"] if not r["is_simulated"])
    ds_summary = ", ".join(f"{k}={len(v['answers'])}" for k, v in bundle["datasets"].items())
    print(f"Wrote {OUTPUT.relative_to(ROOT)} ({OUTPUT.stat().st_size / 1024:.0f} KB): "
          f"datasets[{ds_summary}], {real} real runs, {len(bundle['runs']) - real} simulated preview runs")
    return 0


if __name__ == "__main__":
    sys.exit(main())
