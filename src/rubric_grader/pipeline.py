"""Unified GradingPipeline shared by Streamlit Workbench and RubricBench Eval Harness."""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol

from .llm_client import LLMCallResponse, extract_json_object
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
    ) -> None:
        self.llm_client = llm_client
        self.skill_path = skill_path
        self.examples_path = examples_path
        self.verifier = verifier or DeterministicVerifier()

    def grade(
        self,
        question: QuestionSpec,
        answer: StudentAnswer,
        strategy: str = "skill_verifier",
    ) -> VerifiedGradingResult:
        if strategy not in VALID_STRATEGIES:
            raise ValueError(f"Unsupported strategy '{strategy}'. Expected one of {VALID_STRATEGIES}")

        messages = build_messages(
            question=question,
            answer=answer,
            strategy=strategy,
            skill_path=self.skill_path,
            examples_path=self.examples_path,
        )
        llm_resp = self.llm_client.chat(messages)
        parsed_payload, parse_status = extract_json_object(llm_resp.content)

        telemetry = UsageTelemetry(
            model=llm_resp.model,
            strategy=strategy,
            prompt_tokens=llm_resp.prompt_tokens,
            completion_tokens=llm_resp.completion_tokens,
            total_tokens=llm_resp.total_tokens,
            latency_ms=llm_resp.latency_ms,
            estimated_cost_usd=llm_resp.estimated_cost_usd,
            parse_status=parse_status,
        )

        if strategy == "skill_verifier":
            return self.verifier.verify(
                question=question,
                answer=answer,
                raw_payload=parsed_payload,
                telemetry=telemetry,
                raw_response=llm_resp.content,
            )

        return build_unverified_result(
            question=question,
            answer=answer,
            raw_payload=parsed_payload,
            telemetry=telemetry,
            raw_response=llm_resp.content,
        )

    @staticmethod
    def apply_human_override(
        result: VerifiedGradingResult,
        question: QuestionSpec,
        overrides: list[HumanOverride],
    ) -> VerifiedGradingResult:
        """Apply teacher overrides, recompute totals deterministically, and log audit trail."""
        updated = deepcopy(result)
        point_index = {p.point_id: p for p in updated.points}
        now_iso = datetime.now(timezone.utc).isoformat()

        for ov in overrides:
            if ov.point_id not in point_index:
                raise ValueError(f"Unknown point_id in override: {ov.point_id}")
            point = point_index[ov.point_id]

            if question.rubric_status == "provided" and ov.point_id in question.points:
                allowed = question.points[ov.point_id].allowed_scores
                if ov.new_score not in allowed:
                    raise ValueError(f"Override score {ov.new_score} not in allowed {allowed} for {ov.point_id}")
            elif not (0 <= ov.new_score <= question.max_score):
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

        # Once a teacher explicitly finalizes all remaining review points, transition to finalized.
        if all(p.score is not None for p in updated.points):
            updated.final_score = subtotal if question.rubric_status == "draft" else final_score
            updated.status = "finalized"
        else:
            updated.final_score = final_score
            updated.status = status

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
        expected_entry: dict[str, Any] = {
            "tags": tags or ["hitl_flywheel"],
            "what_it_tests": what_it_tests,
            "expected_rubric_status": question.rubric_status,
            "expected_status": "provisional" if question.rubric_status == "draft" else (
                "review" if any(p.score is None for p in finalized_result.points) else "scored"
            ),
            "expected_subtotal": finalized_result.subtotal,
            "expected_final_score": (
                None if question.rubric_status == "draft" else finalized_result.final_score
            ),
        }
        if question.rubric_status == "provided":
            expected_entry["scores"] = {p.point_id: p.score for p in finalized_result.points}
            expected_entry["positive_evidence_anchors"] = {
                p.point_id: [ev.location for ev in p.evidence]
                for p in finalized_result.points
                if p.score is not None and p.score > 0 and p.evidence
            }
        else:
            expected_entry["expected_subtotal_range"] = [finalized_result.subtotal, finalized_result.subtotal]
            expected_entry["must_have_review_point"] = any(p.score is None for p in finalized_result.points)

        return {
            "answer": answer.to_dict(),
            "expected": {answer.id: expected_entry},
            "audit_records": [r.to_dict() for r in finalized_result.audit_records],
        }
