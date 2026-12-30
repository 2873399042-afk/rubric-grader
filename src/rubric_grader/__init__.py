"""Core rubric grading engine shared by the Web Demo and RubricBench eval harness."""

__version__ = "0.5.0"

from .llm_client import CallableLLMClient, OpenAICompatibleClient, extract_json_object
from .pipeline import GradingPipeline
from .schemas import (
    AnswerLine,
    AuditRecord,
    EvidenceItem,
    HumanOverride,
    PointSpec,
    PointVerdict,
    QuestionSpec,
    StudentAnswer,
    UsageTelemetry,
    VerifiedGradingResult,
)
from .verifier import DeterministicVerifier

__all__ = [
    "AnswerLine",
    "AuditRecord",
    "CallableLLMClient",
    "DeterministicVerifier",
    "EvidenceItem",
    "GradingPipeline",
    "HumanOverride",
    "OpenAICompatibleClient",
    "PointSpec",
    "PointVerdict",
    "QuestionSpec",
    "StudentAnswer",
    "UsageTelemetry",
    "VerifiedGradingResult",
    "extract_json_object",
]
