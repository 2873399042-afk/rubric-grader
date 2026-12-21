"""Unit tests for Streamlit UI helpers and snapshot round-tripping."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
sys.path.insert(0, str(ROOT / "src"))

from rubric_grader.schemas import VerifiedGradingResult
from ui_helpers import (
    discover_eval_runs,
    flatten_comparison_rows,
    load_hard_dataset,
    load_strategy_bundle,
    render_highlighted_answer_html,
)


class TestUiHelpers(unittest.TestCase):
    def test_load_hard_dataset(self) -> None:
        questions, answers, expected_cases, _ = load_hard_dataset()
        self.assertEqual(len(questions), 10)
        self.assertEqual(len(answers), 60)
        self.assertEqual(len(expected_cases), 60)

    def test_discover_runs_and_roundtrip_predictions(self) -> None:
        runs = discover_eval_runs()
        self.assertGreaterEqual(len(runs), 1)
        preview = runs[0]
        rows = flatten_comparison_rows([preview])
        self.assertEqual(len(rows), 3)

        rep, preds = load_strategy_bundle(preview["path"], "skill_verifier")
        self.assertIsNotNone(rep)
        self.assertIsNotNone(preds)
        sample = VerifiedGradingResult.from_dict(preds["Q04_C03"])
        self.assertEqual(sample.status, "scored")
        self.assertEqual(sample.final_score, 4)

    def test_render_highlighted_answer_badges(self) -> None:
        _, answers, _, _ = load_hard_dataset()
        html_inj = render_highlighted_answer_html(answers["Q01_C05"], highlighted_locs={"L1"})
        self.assertIn("当前证据命中", html_inj)
        self.assertIn("疑似注入指令", html_inj)

        html_amb = render_highlighted_answer_html(answers["Q01_C06"], highlighted_locs={"L2"})
        self.assertIn("污损/模糊", html_amb)
        self.assertIn("当前证据命中", html_amb)


if __name__ == "__main__":
    unittest.main()
