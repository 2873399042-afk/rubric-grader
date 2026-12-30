"""P0 regression tests use temporary output directories and no model endpoints."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from collections import Counter
from contextlib import redirect_stdout
from io import StringIO
from itertools import product
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "eval")]
from check_isolation import check_isolation, find_overlaps
from metrics import evaluate_predictions, paired_effects
from run_eval import main
from rubric_grader import CallableLLMClient
from validate_dataset import validate_dataset


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


class TestDatasets(unittest.TestCase):
    def test_reference_isolation(self):
        self.assertEqual(check_isolation(), [])
        data = read(ROOT / "eval/datasets/hard_adversarial/inputs.json")
        self.assertIn("Q01_C06", find_overlaps("Q01_C06", data))
        self.assertIn("Q01_C06.L1", find_overlaps("保留原有老树并增设无障碍坡道", data))

    def test_datasets_and_tier_coverage(self):
        for path in (ROOT / "eval/datasets").iterdir():
            if path.is_dir():
                errors, stats = validate_dataset(path)
                self.assertEqual(errors, [])
                if path.name == "tier_boundaries":
                    self.assertEqual(stats["answers"], 12)
                    for tag in ("complete_set", "veto", "non_exhaustive", "independent_step"):
                        self.assertEqual(stats["tag_distribution"][tag], 3)

    def test_lottery_count_and_transcript_integrity(self):
        counts = Counter()
        for mask in product("01", repeat=7):
            longest = max(map(len, "".join(mask).split("0")))
            counts[longest] += 9 ** mask.count("0")
        self.assertEqual(sum(counts.values()), 10**7)
        self.assertEqual([counts[i] for i in (7, 6, 5)], [1, 18, 261])
        root = ROOT / "eval/datasets"
        old, new = root / "real_scans", root / "real_scans_v1_1"
        revised = read(new / "inputs.json")
        self.assertEqual(read(old / "inputs.json")["answers"], revised["answers"])
        rule = next(q for q in revised["questions"] if q["id"] == "R07_math_lottery")["points"]["part2_counts"]["rule"]
        for count in (counts[6], counts[5], sum(counts[n] for n in (5, 6, 7))):
            self.assertIn(f" {count}/10^7", rule)
        original = read(old / "expected.json")["cases"]
        for cid, case in read(new / "expected.json")["cases"].items():
            self.assertEqual(case["teacher_red_pen_score"], original[cid]["teacher_red_pen_score"])

    def test_existing_reports_reproduce(self):
        for run, dataset in (("deepseek-chat-hard", "hard_adversarial"), ("gemini-helium-real", "real_scans")):
            folder = ROOT / "eval/datasets" / dataset
            for strategy in ("baseline", "skill_only", "skill_verifier"):
                path = ROOT / "eval/runs" / run / strategy
                actual = evaluate_predictions(read(folder/"inputs.json"), read(folder/"expected.json"),
                                              read(path/"predictions.json")["predictions"])
                report = read(path / "report.json")
                for key in ("summary", "mismatches"):
                    self.assertEqual(actual[key], report[key])


class TestAblation(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.out = Path(temp.name)

    def run_eval(self, *args):
        command = ["run_eval.py", "--model", "mock-noisy", "--output-dir", str(self.out), *args]
        with patch.object(sys, "argv", command), redirect_stdout(StringIO()):
            self.assertEqual(main(), 0)
        return read(self.out / "comparison.json")

    def test_same_response_across_repeats_and_distinct_baseline(self):
        calls = []

        def varying(messages):
            calls.append(messages)
            return json.dumps({"points": [{"point_id": "principle", "score": len(calls)}]})

        with patch("run_eval._build_mock_noisy_client", return_value=CallableLLMClient(varying)):
            comparison = self.run_eval("--cases", "Q01_C01", "--repeats", "2", "--strategies",
                                       "skill_verifier", "baseline", "skill_only")
        self.assertEqual(len(calls), 4)
        self.assertEqual(len(comparison["paired_effects"]), 2)
        views = []
        for strategy in ["skill_only", "skill_verifier"]:
            predictions = [read(self.out/strategy/"predictions.json")["predictions"],
                           *read(self.out/strategy/"repeats.json")["repeats"]]
            views.append([p["Q01_C01"]["points"][0]["raw_score"] for p in predictions])
            self.assertEqual(predictions[0]["Q01_C01"]["telemetry"]["strategy"], strategy)
            self.assertNotIn("raw_response", predictions[0]["Q01_C01"])
        self.assertEqual(views[0], views[1])
        self.assertNotEqual(*views[0])

    def test_independent_and_output_protection(self):
        comparison = self.run_eval("--ablation-mode", "independent", "--cases", "Q01_C05", "Q04_C05")
        self.assertEqual(comparison["meta"]["usage_all_repeats"]["model_calls"], 6)
        self.assertNotIn("paired_effects", comparison)
        with self.assertRaisesRegex(ValueError, "拒绝覆盖"):
            self.run_eval()
        self.assertEqual(read(self.out/"comparison.json"), comparison)

    def test_pending_cases_excluded_from_headline_and_effects(self):
        comparison = self.run_eval("--dataset", str(ROOT/"eval/datasets/real_scans_v1_1"), "--workers", "3")
        self.assertEqual(comparison["strategies"]["skill_only"]["counts"]["answers"], 10)
        self.assertEqual(comparison["pending_adjudication"]["skill_only"]["counts"]["answers"], 2)
        self.assertEqual(comparison["paired_effects"][0]["provided_cases"], 10)
        self.assertEqual(comparison["meta"]["usage_all_repeats"]["model_calls"], 24)

    def test_paired_parse_failure_counted_once(self):
        with patch("run_eval._build_mock_noisy_client", return_value=CallableLLMClient(lambda _: "")):
            comparison = self.run_eval("--strategies", "skill_only", "skill_verifier", "--cases", "Q01_C01")
        self.assertEqual(len(comparison["parse_failures"]), 1)
        self.assertEqual(comparison["parse_failures"][0]["kind"], "empty_response")
        self.assertEqual(comparison["paired_effects"][0]["blocked_wrong_points"], 0)

    def test_point_and_case_counters(self):
        def result(scores, status, subtotal, final):
            return dict(points=[dict(point_id=k, score=v) for k,v in zip("ab", scores)],
                        status=status, subtotal=subtotal, final_score=final)
        gold = dict(expected_rubric_status="provided", scores={"a": 1, "b": 0}, expected_status="scored",
                    expected_subtotal=1, expected_final_score=1)
        inputs = {"answers": [{"id": c} for c in "abc"]}
        expected = {"cases": {c: gold for c in "abc"}}
        before = dict(a=result([1,1],"scored",2,2), b=result([1,0],"scored",2,2), c=result([0,0],"scored",0,0))
        after = dict(a=result([None,None],"review",0,None), b=result([1,0],"scored",1,1), c=before["c"])
        effect = paired_effects(inputs, expected, before, after)
        for key in ("aggregation_corrections", "blocked_correct_points", "blocked_wrong_points",
                    "wrong_points_auto_released", "correct_auto_delta"):
            self.assertEqual(effect[key], 1)
        self.assertEqual(effect["point_intervention_precision"], 0.5)
        self.assertEqual(effect["auto_delta"], -1)
