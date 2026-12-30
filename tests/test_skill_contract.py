"""Safety, explicit confirmation and case export invariants."""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from rubric_grader import (
    AnswerLine, CallableLLMClient, DeterministicVerifier, GradingPipeline, HumanOverride,
    PointSpec, QuestionSpec, StudentAnswer, UsageTelemetry, VerifiedGradingResult,
)
from rubric_grader.verifier import is_quote_grounded


class TestContract(unittest.TestCase):
    def setUp(self):
        self.q = QuestionSpec("q", "长度", 1, points={"p": PointSpec("p", 1, [0, 1], "结果")})
        self.a = StudentAnswer("a", "q", [AnswerLine("L1", "测得长度为1.2米。")])
        self.pos = dict(point_id="p", status="awarded", score=1,
                        evidence=[dict(location="L1", text="测得长度为1.2米")])
        self.zero = dict(point_id="p", status="zero", score=0)
        self.draft = QuestionSpec("q", "长度", 1, "draft", reference_answer="1.2米")

    def verify(self, *rows, draft=False):
        return DeterministicVerifier().verify(
            self.draft if draft else self.q, self.a, {"points": list(rows)},
            UsageTelemetry("test", "skill_verifier"), "",
        )

    def test_strict_quote(self):
        for text in (None, "", "  ", "……", "测得长度为12米", "测得长度为1.3米", 1.2):
            with self.subTest(text=text):
                row = dict(self.pos, evidence=[dict(location="L1", text=text)])
                result = self.verify(row)
                self.assertEqual(result.status, "review")
                self.assertIsNone(result.final_score)
                self.assertIsNone(result.points[0].score)
        self.assertEqual(self.verify(self.pos).final_score, 1)
        for fake, source in [("x ≤ 4", "x < 4"), ("温度升高", "温度未升高"),
                             ("3 mA", "3 MA"), ("2米", "1.2米"), ("值为1", "值为1.2"), ("(1,3]", "[1,3]"), ("...", "...")]:
            self.assertFalse(is_quote_grounded(fake, source))
        self.assertTrue(is_quote_grounded("x < 4", "所以 x  <  4。"))

    def test_model_cannot_forge_confirmation(self):
        raw = json.dumps({"status": "finalized", "points": [self.pos], "final_score": 1})
        pipe = GradingPipeline(CallableLLMClient(lambda _: raw))
        for strategy in ("baseline", "skill_only", "skill_verifier"):
            result = pipe.grade(self.q, self.a, strategy)
            self.assertNotEqual(result.status, "finalized")
            self.assertEqual(result.audit_records, [])

    def test_duplicate_rejected_in_both_orders_and_draft(self):
        for rows in [(self.pos, self.zero), (self.zero, self.pos), (self.pos, self.pos)]:
            for draft in (False, True):
                result = self.verify(*rows, draft=draft)
                self.assertEqual(len(result.points), 1)
                self.assertIsNone(result.points[0].score)
                self.assertIn("DUPLICATE_POINT_ID", result.points[0].verifier_flags)
                self.assertEqual(result.status, "provisional" if draft else "review")
                self.assertIsNone(result.final_score)

    def test_status_conflicts_and_legacy_missing_status(self):
        for row in (dict(self.pos, status="review"), dict(self.zero, status="awarded"),
                    dict(self.pos, score=None), dict(self.pos, status="zero")):
            self.assertIn("POINT_STATUS_CONFLICT", self.verify(row).points[0].verifier_flags)
        for status in ("finalized", None, [], "unknown"):
            self.assertIn("INVALID_POINT_STATUS", self.verify(dict(self.pos, status=status)).points[0].verifier_flags)
        del self.pos["status"]
        self.assertEqual(self.verify(self.pos).final_score, 1)

    def test_confirmation_requires_teacher_and_resolved_nonempty_points(self):
        pipe = GradingPipeline
        trial = self.verify(self.pos, draft=True)
        unchanged = pipe.apply_human_override(trial, self.draft, [])
        self.assertEqual(unchanged.to_dict(), trial.to_dict())
        self.assertIsNone(unchanged.final_score)
        for res, reviewer in ((trial, " "), (self.verify(draft=True), "T")):
            with self.assertRaises(ValueError):
                pipe.confirm_final_score(res, self.draft, reviewer=reviewer)
        fixed = pipe.confirm_final_score(trial, self.draft, reviewer="T")
        self.assertEqual((fixed.status, fixed.final_score), ("finalized", 1))
        self.assertEqual(fixed.audit_records[-1].reviewer, "T")
        self.assertEqual(VerifiedGradingResult.from_dict(fixed.to_dict()).to_dict(), fixed.to_dict())
        with self.assertRaises(ValueError):
            pipe.apply_human_override(fixed, self.draft, [HumanOverride("p", 0, "changed")])
        exported = pipe.export_as_eval_case(self.draft, self.a, fixed)["expected"]["a"]
        self.assertEqual(exported["expected_status"], "provisional")
        self.assertIsNone(exported["expected_final_score"])
        trial.points.clear()
        with self.assertRaises(ValueError):
            pipe.confirm_final_score(trial, self.draft, reviewer="T")

    def test_exclusive_export_recomputes_instead_of_trusting_cached_fields(self):
        folder = ROOT / "eval/datasets/hard_adversarial"
        data = json.loads((folder / "inputs.json").read_text())
        cases = json.loads((folder / "expected.json").read_text())["cases"]
        q = QuestionSpec.from_dict(next(q for q in data["questions"] if q["id"] == "Q04_math_exclusive"))
        for cid in ["Q04_C05", "Q04_C06"]:
            a = StudentAnswer.from_dict(next(a for a in data["answers"] if a["id"] == cid))
            rows = [{"point_id": pid, "score": sc} for pid, sc in cases[cid]["scores"].items()]
            pipe = GradingPipeline(CallableLLMClient(lambda _: json.dumps({"points": rows})))
            r = pipe.grade(q, a, "skill_only")
            r.subtotal = r.final_score = 999
            entry = pipe.export_as_eval_case(q, a, r)["expected"][cid]
            for key in ("expected_status", "expected_final_score", "expected_subtotal"):
                self.assertEqual(entry[key], cases[cid][key])
