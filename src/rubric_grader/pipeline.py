"""Unified GradingPipeline shared by Streamlit Workbench and RubricBench Eval Harness."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol

from .llm_client import LLMCallResponse
from .inference import request_inference
from .prompt_builder import (
    DEFAULT_EXAMPLES_PATH,
    DEFAULT_SKILL_PATH,
    VALID_STRATEGIES,
    build_messages,
)
from .schemas import (
    AuditRecord,
    HumanOverride,
    QuestionSpec,
    StudentAnswer,
    UsageTelemetry,
    VerifiedGradingResult,
)
from .verifier import DeterministicVerifier, aggregate_points, build_unverified_result


@dataclass(frozen=True)
class Inference:
    """One model response. Both evaluation views consume this same parsed payload."""
    question: QuestionSpec
    answer: StudentAnswer
    payload: dict[str, Any] | None
    telemetry: UsageTelemetry
    raw_response: str


class ChatClient(Protocol):
    model: str

    def chat(self, messages: list[dict[str, str]]) -> LLMCallResponse: ...


class GradingPipeline:
    """Single source of truth for online grading, offline evaluation, and HITL override."""

    def __init__(
        self,
        llm_client: ChatClient,
        *,
        skill_path: Path = DEFAULT_SKILL_PATH,
        examples_path: Path | None = DEFAULT_EXAMPLES_PATH,
        verifier: DeterministicVerifier | None = None,
        prompt_profile: str = "full",
        output_mode: str = "full",
        max_regenerations: int = 0,
    ) -> None:
        if not 0 <= max_regenerations <= 3:
            raise ValueError("max_regenerations must be between 0 and 3")
        self.prompt_profile = prompt_profile
        self.output_mode = output_mode
        self.max_regenerations = max_regenerations
        self.llm_client = llm_client
        self.skill_path = skill_path
        self.examples_path = examples_path
        self.verifier = verifier or DeterministicVerifier()

    def infer(
        self,
        question: QuestionSpec,
        answer: StudentAnswer,
        strategy: str = "skill_verifier",
    ) -> Inference:
        if strategy not in VALID_STRATEGIES:
            raise ValueError(f"Unsupported strategy '{strategy}'. Expected one of {VALID_STRATEGIES}")

        messages = build_messages(
            question=question,
            answer=answer,
            strategy=strategy,
            skill_path=self.skill_path,
            examples_path=self.examples_path,
            prompt_profile=self.prompt_profile, output_mode=self.output_mode,
        )
        payload, telemetry, raw = request_inference(
            self.llm_client, messages, question, strategy, self.prompt_profile, self.output_mode, self.max_regenerations)
        return Inference(question, answer, payload, telemetry, raw)

    @staticmethod
    def _complete_view(inference, result):
        tel = inference.telemetry
        if tel.error_code:
            result.verifier_summary["flags"].append(tel.error_code)
            result.final_score = None
            result.status = "review" if inference.question.rubric_status == "provided" else "provisional"
        elif tel.output_mode != "full":
            if not result.verifier_summary["verifier_enabled"]:
                result.selected_exclusive_group = inference.payload["selected_exclusive_group"]
            if tel.output_mode == "criteria":
                rows = {r["point_id"]: r for r in inference.payload["points"]}
                for p in result.points:
                    row = rows.get(p.point_id, {})
                    p.conditions = row.get("conditions", {})
                    p.possible_scores = row.get("possible_scores", [])
        return result

    @staticmethod
    def materialize_unverified(inference: Inference) -> VerifiedGradingResult:
        strategy = "baseline" if inference.telemetry.strategy == "baseline" else "skill_only"
        result = build_unverified_result(
            inference.question, inference.answer, inference.payload,
            replace(inference.telemetry, strategy=strategy), inference.raw_response,
        )
        return GradingPipeline._complete_view(inference, result)

    def verify_inference(self, inference: Inference) -> VerifiedGradingResult:
        if inference.telemetry.strategy == "baseline":
            raise ValueError("A baseline response cannot represent the Skill strategy")
        result = self.verifier.verify(
            inference.question, inference.answer, inference.payload,
            replace(inference.telemetry, strategy="skill_verifier"), inference.raw_response,
        )
        return GradingPipeline._complete_view(inference, result)

    def grade(
        self, question: QuestionSpec, answer: StudentAnswer, strategy: str = "skill_verifier",
    ) -> VerifiedGradingResult:
        inference = self.infer(question, answer, strategy)
        if strategy == "skill_verifier":
            return self.verify_inference(inference)
        return self.materialize_unverified(inference)

    @staticmethod
    def apply_human_override(
        result: VerifiedGradingResult,
        question: QuestionSpec,
        overrides: list[HumanOverride],
    ) -> VerifiedGradingResult:
        """Apply teacher overrides, recompute totals deterministically, and log audit trail."""
        updated = deepcopy(result)
        if not overrides:
            return updated
        if result.status == "finalized":
            raise ValueError("已定分，请先撤销本次复核。")
        point_index = updated.point_map()
        if len(point_index) != len(updated.points) or result.question_id != question.id:
            raise ValueError("得分点重复或题目不匹配。")
        now_iso = datetime.now(timezone.utc).isoformat()

        for ov in overrides:
            if ov.point_id not in point_index:
                raise ValueError(f"Unknown point_id in override: {ov.point_id}")
            point = point_index[ov.point_id]

            if not ov.reviewer.strip() or not ov.human_reason.strip() or type(ov.new_score) is not int:
                raise ValueError("请填写复核人、改判理由和整数分值。")
            if question.rubric_status == "provided":
                if ov.point_id not in question.points:
                    raise ValueError("细则中不存在此得分点。")
                allowed = question.points[ov.point_id].allowed_scores
                if ov.new_score not in allowed:
                    raise ValueError(f"Override score {ov.new_score} not in allowed {allowed} for {ov.point_id}")
            elif not (0 <= ov.new_score <= (point.max_score if point.max_score is not None else question.max_score)):
                raise ValueError(f"Override score {ov.new_score} out of [0, {question.max_score}]")

            prev_verifier_score = point.score
            ai_original = point.raw_score if point.raw_score is not None else point.score
            is_disagreement = ai_original != ov.new_score

            updated.audit_records.append(
                AuditRecord(
                    timestamp=now_iso,
                    reviewer=ov.reviewer,
                    point_id=ov.point_id,
                    ai_score=ai_original,
                    verifier_score=prev_verifier_score,
                    human_score=ov.new_score,
                    verifier_flags=list(point.verifier_flags),
                    human_reason=ov.human_reason,
                    is_disagreement=is_disagreement,
                )
            )
            point.score = ov.new_score
            point.status = "awarded" if ov.new_score > 0 else "zero"
            if ov.human_reason:
                point.reason = f"{point.reason} [人工复核：{ov.human_reason}]".strip()

        subtotal, final_score, status, selected_group = aggregate_points(question, updated.points)
        updated.subtotal = subtotal
        updated.selected_exclusive_group = selected_group

        updated.final_score = final_score
        updated.status = status
        return updated

    @staticmethod
    def confirm_final_score(
        result: VerifiedGradingResult, question: QuestionSpec, *, reviewer: str,
    ) -> VerifiedGradingResult:
        """Only a separate, explicit teacher action may lock a score."""
        if not reviewer.strip() or result.status == "finalized":
            raise ValueError("请提供复核人，已定分结果不能重复确认。")
        ids = [p.point_id for p in result.points]
        if (result.question_id != question.id or not ids or len(set(ids)) != len(ids)
                or (question.rubric_status == "provided" and set(ids) != set(question.points))):
            raise ValueError("题目或得分点不完整、重复或不匹配。")
        for point in result.points:
            score = point.score
            if type(score) is not int or point.status != ("awarded" if score > 0 else "zero"):
                raise ValueError("请先处理所有待复核项与状态冲突。")
            if question.rubric_status == "provided":
                if score not in question.points[point.point_id].allowed_scores:
                    raise ValueError("得分不在允许分档内。")
            elif not 0 <= score <= (point.max_score if point.max_score is not None else question.max_score):
                raise ValueError("草案得分越界。")
        updated = deepcopy(result)
        total, _, _, group = aggregate_points(question, updated.points)
        updated.subtotal = updated.final_score = total
        updated.selected_exclusive_group = group
        updated.status = "finalized"
        updated.audit_records.append(AuditRecord(
            timestamp=datetime.now(timezone.utc).isoformat(), reviewer=reviewer.strip(),
            point_id="__total__", ai_score=None, verifier_score=result.final_score,
            human_score=total, verifier_flags=list(result.verifier_summary.get("flags", [])),
            human_reason="确认整题终分", is_disagreement=False, action="confirm_final_score",
        ))
        return updated

    @staticmethod
    def export_as_eval_case(
        question: QuestionSpec,
        answer: StudentAnswer,
        finalized_result: VerifiedGradingResult,
        *,
        tags: list[str] | None = None,
        what_it_tests: str = "由人工复核分歧样本沉淀的回归评测用例",
    ) -> dict[str, Any]:
        """HITL -> Eval Flywheel: export a human-verified case as a standard RubricBench entry."""
        subtotal, final_score, status, _ = aggregate_points(question, finalized_result.points)
        expected_entry: dict[str, Any] = {
            "tags": tags or ["hitl_flywheel"],
            "what_it_tests": what_it_tests,
            "expected_rubric_status": question.rubric_status,
            "expected_status": status,
            "expected_subtotal": subtotal,
            "expected_final_score": final_score,
        }
        if question.rubric_status == "provided":
            expected_entry["scores"] = {p.point_id: p.score for p in finalized_result.points}
            expected_entry["positive_evidence_anchors"] = {
                p.point_id: [ev.location for ev in p.evidence]
                for p in finalized_result.points
                if p.score is not None and p.score > 0 and p.evidence
            }
        else:
            expected_entry["expected_subtotal_range"] = [subtotal, subtotal]
            expected_entry["must_have_review_point"] = any(p.score is None for p in finalized_result.points)

        return {
            "answer": answer.to_dict(),
            "expected": {answer.id: expected_entry},
            "audit_records": [r.to_dict() for r in finalized_result.audit_records],
        }
