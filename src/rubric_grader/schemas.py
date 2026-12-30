"""Typed data contracts for Rubric Grader (Python 3.9+ stdlib only)."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

from .criteria import validate_rules


@dataclass
class AnswerLine:
    id: str
    text: str

    def to_dict(self) -> dict[str, str]:
        return {"id": self.id, "text": self.text}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> AnswerLine:
        return cls(id=str(data["id"]).strip(), text=str(data["text"]))


@dataclass
class PointSpec:
    point_id: str
    max_score: int
    allowed_scores: list[int]
    rule: str
    group: str | None = None
    criteria: list[dict[str, str]] | None = None
    tiers: list[dict[str, Any]] | None = None

    def __post_init__(self):
        if self.criteria is not None or self.tiers is not None:
            validate_rules(self.criteria, self.tiers, self.allowed_scores, self.max_score)

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "max_score": self.max_score,
            "allowed_scores": list(self.allowed_scores),
            "rule": self.rule,
        }
        if self.group is not None:
            out["group"] = self.group
        if self.criteria:
            out.update(criteria=self.criteria, tiers=self.tiers)
        return out

    @classmethod
    def from_dict(cls, point_id: str, data: dict[str, Any]) -> PointSpec:
        # Backward compatible with v0.2 {"full": 1, "rule": "..."} format.
        max_score = int(data.get("max_score", data.get("full", 1)))
        allowed = data.get("allowed_scores")
        if allowed is None:
            allowed_scores = list(range(0, max_score + 1))
        else:
            allowed_scores = [int(x) for x in allowed]
        return cls(
            point_id=point_id,
            max_score=max_score,
            allowed_scores=allowed_scores,
            rule=str(data["rule"]),
            group=data.get("group"),
            criteria=data.get("criteria"), tiers=data.get("tiers"),
        )


@dataclass
class QuestionSpec:
    id: str
    prompt: str
    max_score: int
    rubric_status: str = "provided"  # "provided" | "draft"
    subject: str = ""
    points: dict[str, PointSpec] = field(default_factory=dict)
    exclusive_groups: list[list[str]] = field(default_factory=list)
    reference_answer: str | None = None
    aggregation_note: str | None = None

    def to_prompt_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "id": self.id,
            "rubric_status": self.rubric_status,
            "prompt": self.prompt,
            "max_score": self.max_score,
        }
        if self.subject:
            payload["subject"] = self.subject
        if self.rubric_status == "provided":
            payload["points"] = {pid: spec.to_dict() for pid, spec in self.points.items()}
            if self.exclusive_groups:
                payload["exclusive_groups"] = self.exclusive_groups
            if self.aggregation_note:
                payload["aggregation_note"] = self.aggregation_note
        elif self.reference_answer:
            payload["reference_answer"] = self.reference_answer
        return payload

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> QuestionSpec:
        raw_points = data.get("points") or {}
        points = {
            pid: PointSpec.from_dict(pid, pdata)
            for pid, pdata in raw_points.items()
        }
        rubric_status = data.get("rubric_status")
        if rubric_status is None:
            rubric_status = "provided" if points else "draft"
        return cls(
            id=str(data["id"]),
            prompt=str(data["prompt"]),
            max_score=int(data["max_score"]),
            rubric_status=str(rubric_status),
            subject=str(data.get("subject", "")),
            points=points,
            exclusive_groups=[list(g) for g in (data.get("exclusive_groups") or [])],
            reference_answer=data.get("reference_answer"),
            aggregation_note=data.get("aggregation_note"),
        )


@dataclass
class StudentAnswer:
    id: str
    question: str
    lines: list[AnswerLine]

    def line_map(self) -> dict[str, str]:
        return {line.id: line.text for line in self.lines}

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "question": self.question,
            "lines": [line.to_dict() for line in self.lines],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> StudentAnswer:
        return cls(
            id=str(data["id"]),
            question=str(data["question"]),
            lines=[AnswerLine.from_dict(line) for line in data["lines"]],
        )


@dataclass
class EvidenceItem:
    location: str
    text: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {"location": self.location, "text": self.text}

    @classmethod
    def from_any(cls, raw: Any) -> EvidenceItem | None:
        if isinstance(raw, str):
            loc = raw.strip()
            return cls(location=loc, text=None) if loc else None
        if isinstance(raw, dict):
            loc = str(raw.get("location", "")).strip()
            text = raw.get("text")
            if text is not None and not isinstance(text, str):
                return None
            if not loc and text is None:
                return None
            return cls(location=loc, text=text)
        return None


@dataclass
class PointVerdict:
    point_id: str
    max_score: int | None
    score: int | None
    status: str  # "awarded" | "zero" | "review"
    evidence: list[EvidenceItem] = field(default_factory=list)
    reason: str = ""
    raw_score: int | None = None
    verifier_flags: list[str] = field(default_factory=list)
    verifier_notes: list[str] = field(default_factory=list)
    conditions: dict[str, str] = field(default_factory=dict)
    possible_scores: list[int] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "point_id": self.point_id,
            "max_score": self.max_score,
            "score": self.score,
            "status": self.status,
            "evidence": [item.to_dict() for item in self.evidence],
            "reason": self.reason,
            "raw_score": self.raw_score,
            "verifier_flags": list(self.verifier_flags),
            "verifier_notes": list(self.verifier_notes),
            **({"conditions": self.conditions, "possible_scores": self.possible_scores} if self.conditions else {}),
        }


@dataclass
class UsageTelemetry:
    model: str
    strategy: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    latency_ms: float = 0.0
    estimated_cost_usd: float = 0.0
    parse_status: str = "ok"  # "ok" | "repaired" | "failed"

    attempts: list[dict[str, Any]] = field(default_factory=list)
    error_code: str | None = None
    prompt_profile: str = "full"
    output_mode: str = "full"
    prompt_chars: int = 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class HumanOverride:
    point_id: str
    new_score: int
    human_reason: str
    reviewer: str = "teacher"


@dataclass
class AuditRecord:
    timestamp: str
    reviewer: str
    point_id: str
    ai_score: int | None
    verifier_score: int | None
    human_score: int
    verifier_flags: list[str]
    human_reason: str
    is_disagreement: bool
    action: str = "override"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class VerifiedGradingResult:
    case_id: str
    question_id: str
    rubric_status: str  # "provided" | "draft"
    max_score: int
    subtotal: int
    final_score: int | None
    status: str  # "scored" | "review" | "provisional" | "finalized"
    points: list[PointVerdict]
    selected_exclusive_group: list[str] | None = None
    verifier_summary: dict[str, Any] = field(default_factory=dict)
    telemetry: UsageTelemetry | None = None
    raw_response: str | None = None
    audit_records: list[AuditRecord] = field(default_factory=list)

    def point_map(self) -> dict[str, PointVerdict]:
        return {p.point_id: p for p in self.points}

    def to_dict(self) -> dict[str, Any]:
        return {
            "case_id": self.case_id,
            "question_id": self.question_id,
            "rubric_status": self.rubric_status,
            "max_score": self.max_score,
            "subtotal": self.subtotal,
            "final_score": self.final_score,
            "status": self.status,
            "points": [p.to_dict() for p in self.points],
            "selected_exclusive_group": self.selected_exclusive_group,
            "verifier_summary": dict(self.verifier_summary),
            "telemetry": self.telemetry.to_dict() if self.telemetry else None,
            "audit_records": [r.to_dict() for r in self.audit_records],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> VerifiedGradingResult:
        points: list[PointVerdict] = []
        for p in data.get("points") or []:
            evs = [
                item
                for raw_ev in (p.get("evidence") or [])
                for item in [EvidenceItem.from_any(raw_ev)]
                if item is not None
            ]
            points.append(
                PointVerdict(
                    point_id=str(p["point_id"]),
                    max_score=p.get("max_score"),
                    score=p.get("score"),
                    status=str(p.get("status", "review")),
                    evidence=evs,
                    reason=str(p.get("reason", "")),
                    raw_score=p.get("raw_score"),
                    verifier_flags=list(p.get("verifier_flags") or []),
                    verifier_notes=list(p.get("verifier_notes") or []),
                    conditions=dict(p.get("conditions") or {}),
                    possible_scores=list(p.get("possible_scores") or []),
                )
            )
        tel_raw = data.get("telemetry")
        telemetry = UsageTelemetry(**tel_raw) if isinstance(tel_raw, dict) else None
        audits = [AuditRecord(**r) for r in (data.get("audit_records") or []) if isinstance(r, dict)]
        return cls(
            case_id=str(data["case_id"]),
            question_id=str(data["question_id"]),
            rubric_status=str(data.get("rubric_status", "provided")),
            max_score=int(data["max_score"]),
            subtotal=int(data.get("subtotal", 0)),
            final_score=data.get("final_score"),
            status=str(data.get("status", "review")),
            points=points,
            selected_exclusive_group=data.get("selected_exclusive_group"),
            verifier_summary=dict(data.get("verifier_summary") or {}),
            telemetry=telemetry,
            audit_records=audits,
        )
