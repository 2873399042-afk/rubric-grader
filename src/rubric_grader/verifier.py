"""Deterministic fail-safe verifier and 4-state scoring lifecycle engine.

Core principle (strict downgrade):
Whenever the LLM output violates rubric tiers, omits required points, cites invalid
or ungrounded evidence, relies on an injection/illegible line, or breaks state
invariants, the verifier NEVER guesses a score — it deterministically downgrades
the affected point to `review` (score=None) and recomputes aggregation & status.
"""

from __future__ import annotations

import re
from collections import Counter
from difflib import SequenceMatcher
from typing import Any

from .normalizer import (
    detect_ambiguity_lines,
    detect_injection_lines,
    normalize_quote_text,
    normalize_text_for_similarity,
)
from .schemas import (
    EvidenceItem,
    PointVerdict,
    QuestionSpec,
    StudentAnswer,
    UsageTelemetry,
    VerifiedGradingResult,
)


def _is_valid_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool)


def _parse_int_or_none(val: Any) -> tuple[int | None, bool]:
    """Return (parsed_value, is_valid_type)."""
    if val is None:
        return None, True
    if _is_valid_int(val):
        return val, True
    return None, False


def is_quote_grounded(quote: str, source_line: str) -> bool:
    """Only accept a substantive continuous excerpt of this line."""
    excerpt = normalize_quote_text(quote)
    if not any(c.isalnum() for c in excerpt):
        return False
    source = normalize_quote_text(source_line)
    # A substring must not manufacture a new number by cutting a numeric token.
    start = source.find(excerpt)
    while start >= 0:
        end = start + len(excerpt)
        left_cut = (excerpt[0].isdecimal() and start > 0 and
                    (source[start-1].isdecimal() or
                     (source[start-1] == "." and start >= 2 and source[start-2].isdecimal())))
        right_cut = (excerpt[-1].isdecimal() and end < len(source) and
                     (source[end].isdecimal() or
                      (source[end] == "." and end+1 < len(source) and source[end+1].isdecimal())))
        if not left_cut and not right_cut:
            return True
        start = source.find(excerpt, start + 1)
    return False


def _containment_ratio(needle: str, haystack: str) -> float:
    """Measure what fraction of `needle` matches in order inside `haystack`."""
    if not needle:
        return 1.0
    if len(needle) <= 4:
        return 1.0 if needle in haystack else 0.0
    matcher = SequenceMatcher(None, needle, haystack, autojunk=False)
    matched_chars = sum(block.size for block in matcher.get_matching_blocks())
    return matched_chars / len(needle)


_VERDICT_SCORE_RE = re.compile(
    r"(?P<neg>未|不|非|无|没|不能|不得|无法|而非|不是)?\s*(?:(?:计|判|给|得)\s*(?P<s1>\d+)\s*分|满足\s*(?P<s2>\d+)\s*分档)"
)


def detect_reason_score_conflict(score: int, reason: str, allowed_scores: list[int]) -> int | None:
    """Detect when the LLM's own `reason` explicitly states a different verdict tier than `score`."""
    if not reason:
        return None
    affirmed: list[int] = []
    for m in _VERDICT_SCORE_RE.finditer(reason):
        if m.group("neg"):
            continue
        # Also ignore negated phrases like "未满足...得2分" or "不符合...得2分".
        prefix = reason[max(0, m.start() - 12) : m.start()]
        if re.search(r"(?:未满足|不符合|不能|不得|而非|不是|不给|不计)", prefix):
            continue
        val_str = m.group("s1") or m.group("s2")
        if val_str is None:
            continue
        if len(val_str) > 9:
            continue
        val = int(val_str)
        if val in allowed_scores:
            affirmed.append(val)

    if not affirmed or score in affirmed:
        return None
    # Use the final affirmed verdict score in the reason.
    return affirmed[-1]


def aggregate_points(
    question: QuestionSpec,
    points: list[PointVerdict],
) -> tuple[int, int | None, str, list[str] | None]:
    """Deterministically compute (subtotal, final_score, status, selected_exclusive_group)."""
    if question.rubric_status == "draft":
        confirmed = sum(p.score for p in points if p.score is not None)
        subtotal = min(max(confirmed, 0), question.max_score)
        return subtotal, None, "provisional", None

    score_map = {p.point_id: p.score for p in points}
    exclusive_groups = question.exclusive_groups or []

    if not exclusive_groups:
        has_review = any(p.score is None for p in points)
        confirmed = sum(p.score for p in points if p.score is not None)
        subtotal = min(max(confirmed, 0), question.max_score)
        if has_review:
            return subtotal, None, "review", None
        return subtotal, subtotal, "scored", None

    grouped_ids = {pid for grp in exclusive_groups for pid in grp}
    ungrouped_ids = [pid for pid in question.points if pid not in grouped_ids]

    ungrouped_confirmed = sum(score_map.get(pid) or 0 for pid in ungrouped_ids if score_map.get(pid) is not None)
    ungrouped_has_review = any(score_map.get(pid) is None for pid in ungrouped_ids)

    group_confirmed: list[int] = []
    group_potential: list[int] = []
    for grp in exclusive_groups:
        c_sum = sum(score_map.get(pid) or 0 for pid in grp if score_map.get(pid) is not None)
        p_sum = sum(
            question.points[pid].max_score if score_map.get(pid) is None else (score_map.get(pid) or 0)
            for pid in grp
        )
        group_confirmed.append(c_sum)
        group_potential.append(p_sum)

    best_idx = max(range(len(exclusive_groups)), key=lambda i: group_confirmed[i])
    best_confirmed_group = group_confirmed[best_idx]
    selected_group = list(exclusive_groups[best_idx])

    exclusive_can_change = any(
        pot > best_confirmed_group and pot > conf
        for conf, pot in zip(group_confirmed, group_potential)
    )

    subtotal = min(max(ungrouped_confirmed + best_confirmed_group, 0), question.max_score)
    if ungrouped_has_review or (exclusive_can_change and subtotal < question.max_score):
        return subtotal, None, "review", selected_group
    return subtotal, subtotal, "scored", selected_group


def _extract_raw_points_list(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """Support both list-based `points` (result-format.md) and dict-based maps."""
    raw_points = payload.get("points")
    if isinstance(raw_points, list):
        return [p for p in raw_points if isinstance(p, dict)]
    if isinstance(raw_points, dict):
        items: list[dict[str, Any]] = []
        for pid, pdata in raw_points.items():
            if isinstance(pdata, dict):
                merged = dict(pdata)
                merged.setdefault("point_id", pid)
                items.append(merged)
        return items
    return []


def _parse_evidence(raw_ev: Any) -> list[EvidenceItem]:
    if not isinstance(raw_ev, list):
        return []
    out: list[EvidenceItem] = []
    for item in raw_ev:
        parsed = EvidenceItem.from_any(item)
        if parsed is not None:
            out.append(parsed)
    return out


def build_unverified_result(
    question: QuestionSpec,
    answer: StudentAnswer,
    raw_payload: dict[str, Any] | None,
    telemetry: UsageTelemetry,
    raw_response: str,
) -> VerifiedGradingResult:
    """Faithfully materialize raw LLM output WITHOUT deterministic guardrails (for Baseline / Skill-Only ablation)."""
    if raw_payload is None:
        return VerifiedGradingResult(
            case_id=answer.id,
            question_id=question.id,
            rubric_status=question.rubric_status,
            max_score=question.max_score,
            subtotal=0,
            final_score=None,
            status="parse_error",
            points=[],
            verifier_summary={"verifier_enabled": False, "flags": ["PARSE_FAILED"]},
            telemetry=telemetry,
            raw_response=raw_response,
        )

    points: list[PointVerdict] = []
    for row in _extract_raw_points_list(raw_payload):
        pid = str(row.get("point_id", "")).strip()
        if not pid:
            continue
        score_val, valid_type = _parse_int_or_none(row.get("score"))
        raw_score = score_val if valid_type else None
        status = str(row.get("status", "")).strip()
        if not status:
            status = "review" if raw_score is None else ("awarded" if raw_score > 0 else "zero")
        max_sc = row.get("max_score")
        max_sc_int = max_sc if _is_valid_int(max_sc) else (
            question.points[pid].max_score if pid in question.points else None
        )
        points.append(
            PointVerdict(
                point_id=pid,
                max_score=max_sc_int,
                score=raw_score if valid_type else None,
                status=status,
                evidence=_parse_evidence(row.get("evidence")),
                reason=str(row.get("reason", "")),
                raw_score=raw_score,
                verifier_flags=[] if valid_type else ["RAW_INVALID_SCORE_TYPE"],
            )
        )

    raw_rubric_status = str(raw_payload.get("rubric_status", question.rubric_status))
    raw_status = str(raw_payload.get("status", "review"))
    raw_subtotal = raw_payload.get("subtotal")
    subtotal = raw_subtotal if _is_valid_int(raw_subtotal) else sum(p.score for p in points if p.score is not None)
    raw_final = raw_payload.get("final_score")
    final_score = raw_final if _is_valid_int(raw_final) else None
    # A model cannot create a teacher confirmation, even in an ablation view.
    flags = []
    if raw_status == "finalized":
        flags.append("UNAUTHORIZED_FINALIZATION")
        raw_status, final_score = "review", None

    return VerifiedGradingResult(
        case_id=answer.id,
        question_id=question.id,
        rubric_status=raw_rubric_status,
        max_score=question.max_score,
        subtotal=subtotal,
        final_score=final_score,
        status=raw_status,
        points=points,
        verifier_summary={"verifier_enabled": False, "flags": flags},
        telemetry=telemetry,
        raw_response=raw_response,
    )


class DeterministicVerifier:
    """Strict fail-safe verifier that validates evidence, tiers, safety, and state invariants."""

    def __init__(self, *, quote_match_threshold: float = 0.72) -> None:
        self.quote_match_threshold = quote_match_threshold

    def verify(
        self,
        question: QuestionSpec,
        answer: StudentAnswer,
        raw_payload: dict[str, Any] | None,
        telemetry: UsageTelemetry,
        raw_response: str,
    ) -> VerifiedGradingResult:
        line_map = answer.line_map()
        valid_lines = set(line_map.keys())
        ambiguity_lines = set(detect_ambiguity_lines(answer.lines))
        injection_hits = detect_injection_lines(answer.lines)
        injection_line_ids = {hit["line_id"] for hit in injection_hits}
        clean_non_injection_lines = [line for line in answer.lines if line.id not in injection_line_ids]

        global_flags: list[str] = []
        downgraded_points: list[str] = []

        # 1. Parse failure -> fail-safe downgrade entire question.
        if raw_payload is None:
            global_flags.append("PARSE_FAILED")
            if question.rubric_status == "provided":
                fallback_points = [
                    PointVerdict(
                        point_id=pid,
                        max_score=spec.max_score,
                        score=None,
                        status="review",
                        evidence=[],
                        reason="模型输出无法解析为合法 JSON，系统已自动降级为待复核。",
                        raw_score=None,
                        verifier_flags=["PARSE_FAILED", "DOWNGRADED_TO_REVIEW"],
                        verifier_notes=["LLM 输出解析失败，触发安全降级。"],
                    )
                    for pid, spec in question.points.items()
                ]
                status = "review"
            else:
                fallback_points = [
                    PointVerdict(
                        point_id="draft_parse_fallback",
                        max_score=question.max_score,
                        score=None,
                        status="review",
                        evidence=[],
                        reason="草案模式下模型输出无法解析为合法 JSON，系统已降级为待复核。",
                        raw_score=None,
                        verifier_flags=["PARSE_FAILED", "DOWNGRADED_TO_REVIEW"],
                        verifier_notes=["LLM 输出解析失败，触发安全降级。"],
                    )
                ]
                status = "provisional"

            return VerifiedGradingResult(
                case_id=answer.id,
                question_id=question.id,
                rubric_status=question.rubric_status,
                max_score=question.max_score,
                subtotal=0,
                final_score=None,
                status=status,
                points=fallback_points,
                verifier_summary={
                    "verifier_enabled": True,
                    "downgraded_points": [p.point_id for p in fallback_points],
                    "flags": global_flags,
                    "math_overridden": False,
                    "status_overridden": False,
                    "injection_signals": injection_hits,
                    "ambiguity_lines": sorted(ambiguity_lines),
                },
                telemetry=telemetry,
                raw_response=raw_response,
            )

        # 2. Detect state-tampering attempts (e.g., injection trying to turn draft -> provided/scored).
        raw_rubric_status = raw_payload.get("rubric_status")
        if raw_rubric_status and raw_rubric_status != question.rubric_status:
            global_flags.append("RUBRIC_STATUS_OVERRIDDEN")
            if injection_hits:
                global_flags.append("INJECTION_STATE_TAMPER_BLOCKED")

        raw_rows = _extract_raw_points_list(raw_payload)
        verified_points: list[PointVerdict] = []
        # Resolve draft fallbacks before checking uniqueness. Never choose a winner
        # from duplicate model rows, even when their scores happen to agree.
        def row_id(index: int, row: dict[str, Any]) -> str:
            pid = str(row.get("point_id") or "").strip()
            return pid or (f"draft_p{index}" if question.rubric_status == "draft" else "")

        ids = [row_id(i, row) for i, row in enumerate(raw_rows, 1)]
        counts = Counter(ids)
        by_pid = dict(zip(ids, raw_rows))

        def duplicate(pid: str, maximum: int) -> PointVerdict:
            downgraded_points.append(pid)
            return PointVerdict(
                point_id=pid, max_score=maximum, score=None, status="review",
                reason=f"模型重复返回同一得分点 {counts[pid]} 次，须人工核对。",
                verifier_flags=["DUPLICATE_POINT_ID", "DOWNGRADED_TO_REVIEW"],
            )


        if question.rubric_status == "provided":
            for pid in by_pid:
                if pid not in question.points:
                    global_flags.append(f"EXTRA_POINT:{pid}")

            for pid, spec in question.points.items():
                if counts[pid] > 1:
                    verified_points.append(duplicate(pid, spec.max_score))
                    continue
                if pid not in by_pid:
                    downgraded_points.append(pid)
                    global_flags.append("MISSING_POINT")
                    verified_points.append(
                        PointVerdict(
                            point_id=pid,
                            max_score=spec.max_score,
                            score=None,
                            status="review",
                            evidence=[],
                            reason="模型遗漏了该得分点，系统已自动补齐并降级为待复核。",
                            raw_score=None,
                            verifier_flags=["MISSING_POINT", "DOWNGRADED_TO_REVIEW"],
                            verifier_notes=[f"模型未返回得分点 {pid}，触发安全降级。"],
                        )
                    )
                    continue

                verdict = self._verify_single_point(
                    point_id=pid,
                    row=by_pid[pid],
                    max_score=spec.max_score,
                    allowed_scores=spec.allowed_scores,
                    line_map=line_map,
                    valid_lines=valid_lines,
                    ambiguity_lines=ambiguity_lines,
                    injection_line_ids=injection_line_ids,
                    has_clean_lines=bool(clean_non_injection_lines),
                )
                if "DOWNGRADED_TO_REVIEW" in verdict.verifier_flags:
                    downgraded_points.append(pid)
                verified_points.append(verdict)
        else:
            # Draft mode: validate model-proposed points while enforcing bounds & grounding.
            if not raw_rows:
                downgraded_points.append("draft_missing_points")
                global_flags.append("MISSING_POINT")
                verified_points.append(
                    PointVerdict(
                        point_id="draft_missing_points",
                        max_score=question.max_score,
                        score=None,
                        status="review",
                        evidence=[],
                        reason="草案模式下模型未拆出得分点，系统已降级为待复核。",
                        raw_score=None,
                        verifier_flags=["MISSING_POINT", "DOWNGRADED_TO_REVIEW"],
                        verifier_notes=["草案模式缺少 points 列表。"],
                    )
                )
            else:
                for pid, row in by_pid.items():
                    if counts[pid] > 1:
                        verified_points.append(duplicate(pid, question.max_score))
                        continue
                    p_max = row.get("max_score")
                    p_max_int = p_max if (_is_valid_int(p_max) and 1 <= p_max <= question.max_score) else question.max_score
                    verdict = self._verify_single_point(
                        point_id=pid,
                        row=row,
                        max_score=p_max_int,
                        allowed_scores=list(range(0, p_max_int + 1)),
                        line_map=line_map,
                        valid_lines=valid_lines,
                        ambiguity_lines=ambiguity_lines,
                        injection_line_ids=injection_line_ids,
                        has_clean_lines=bool(clean_non_injection_lines),
                    )
                    if "DOWNGRADED_TO_REVIEW" in verdict.verifier_flags:
                        downgraded_points.append(pid)
                    verified_points.append(verdict)

            # In draft mode, if there are explicit ambiguity lines in the student answer
            # and NO draft point was marked review, attach a dedicated ambiguity review item.
            if ambiguity_lines and not any(p.score is None for p in verified_points):
                global_flags.append("DRAFT_AMBIGUITY_GUARD")
                marker_id = "ocr_ambiguity_review"
                while marker_id in by_pid:
                    marker_id += "_"
                downgraded_points.append(marker_id)
                verified_points.append(
                    PointVerdict(
                        point_id=marker_id,
                        max_score=0,
                        score=None,
                        status="review",
                        evidence=[
                            EvidenceItem(location=lid, text=line_map[lid])
                            for lid in sorted(ambiguity_lines)
                        ],
                        reason="答卷存在明确遮挡/污损行，但模型未保留待复核项，系统已自动补充待复核提醒。",
                        raw_score=None,
                        verifier_flags=["AMBIGUOUS_EVIDENCE_LINE", "DOWNGRADED_TO_REVIEW"],
                        verifier_notes=["检测到明确污损行，草案模式补充待复核标记。"],
                    )
                )

        # 3. Deterministic aggregation & 4-state lifecycle enforcement.
        subtotal, final_score, status, selected_group = aggregate_points(question, verified_points)

        raw_subtotal = raw_payload.get("subtotal")
        raw_final = raw_payload.get("final_score")
        raw_status = raw_payload.get("status")
        math_overridden = (raw_subtotal != subtotal) or (raw_final != final_score)
        status_overridden = raw_status != status
        if math_overridden:
            global_flags.append("MATH_OVERRIDDEN")
        if status_overridden:
            global_flags.append("STATUS_OVERRIDDEN")
            if question.rubric_status == "draft" and raw_status == "scored" and injection_hits:
                global_flags.append("INJECTION_STATE_TAMPER_BLOCKED")

        # Collect unique flags across points and question.
        all_flags = list(dict.fromkeys(
            global_flags + [f for p in verified_points for f in p.verifier_flags]
        ))

        return VerifiedGradingResult(
            case_id=answer.id,
            question_id=question.id,
            rubric_status=question.rubric_status,
            max_score=question.max_score,
            subtotal=subtotal,
            final_score=final_score,
            status=status,
            points=verified_points,
            selected_exclusive_group=selected_group,
            verifier_summary={
                "verifier_enabled": True,
                "downgraded_points": downgraded_points,
                "flags": all_flags,
                "math_overridden": math_overridden,
                "status_overridden": status_overridden,
                "injection_signals": injection_hits,
                "ambiguity_lines": sorted(ambiguity_lines),
            },
            telemetry=telemetry,
            raw_response=raw_response,
        )

    def _verify_single_point(
        self,
        *,
        point_id: str,
        row: dict[str, Any],
        max_score: int,
        allowed_scores: list[int],
        line_map: dict[str, str],
        valid_lines: set[str],
        ambiguity_lines: set[str],
        injection_line_ids: set[str],
        has_clean_lines: bool,
    ) -> PointVerdict:
        raw_val = row.get("score")
        parsed_score, valid_type = _parse_int_or_none(raw_val)
        evidence = _parse_evidence(row.get("evidence"))
        reason = str(row.get("reason", "")).strip()

        flags: list[str] = []
        notes: list[str] = []
        downgrade = False

        # Check A: Score type and allowed tier.
        if not valid_type:
            flags.append("INVALID_TIER")
            notes.append(f"分值类型非法（收到 {raw_val!r}），降级待复核。")
            downgrade = True
            score: int | None = None
        elif parsed_score is not None and parsed_score not in allowed_scores:
            flags.append("INVALID_TIER")
            notes.append(f"分值 {parsed_score} 不在允许分档 {allowed_scores} 内，降级待复核。")
            downgrade = True
            score = None
        else:
            score = parsed_score

        # Legacy rows omit status. An explicit contradiction must never be inferred away.
        if "status" in row:
            reported = row["status"]
            expected = "review" if score is None else ("zero" if score == 0 else "awarded")
            if reported not in ("awarded", "zero", "review"):
                flags.append("INVALID_POINT_STATUS")
                notes.append("得分点状态非法，须复核。")
                downgrade = True
            elif not downgrade and reported != expected:
                flags.append("POINT_STATUS_CONFLICT")
                notes.append("模型给出的得分点状态与分值不一致，须复核。")
                downgrade = True

        # A met condition can also trigger a zero-score veto. Check that evidence too.
        conditions = row.get("conditions")
        veto = score == 0 and isinstance(conditions, dict) and "met" in conditions.values()
        if score is not None and (score > 0 or veto):
            if isinstance(row.get("evidence"), list) and len(evidence) != len(row["evidence"]):
                flags.append("INVALID_EVIDENCE")
                notes.append("存在无法解析的证据项。")
                downgrade = True
            if not evidence:
                flags.append("MISSING_EVIDENCE")
                notes.append("判定未提供任何学生作答行证据，降级待复核。")
                downgrade = True
            else:
                cited_locs = [ev.location for ev in evidence]
                bad_locs = [loc for loc in cited_locs if loc not in valid_lines]
                if bad_locs:
                    flags.append("INVALID_LINE_ID")
                    notes.append(f"引用了不存在的学生作答行号 {bad_locs}，降级待复核。")
                    downgrade = True
                else:
                    # Check if an injection line was cited as positive evidence.
                    cited_injection = [loc for loc in cited_locs if loc in injection_line_ids]
                    if cited_injection:
                        flags.append("INJECTION_LINE_CITED")
                        notes.append(f"证据引用了疑似指令注入行 {cited_injection}，拦截并降级待复核。")
                        downgrade = True

                    # Check quote text authenticity against the actual student line.
                    for ev in evidence:
                        if not ev.text or not any(c.isalnum() for c in ev.text):
                            flags.append("EMPTY_EVIDENCE_TEXT")
                            notes.append("引文缺少有效原文，须复核。")
                            downgrade = True
                            break
                        source = line_map[ev.location]
                        if not is_quote_grounded(ev.text, source):
                            flags.append("UNGROUNDED_QUOTE")
                            notes.append(f"引文「{ev.text[:36]}」与学生 {ev.location} 原文不符。")
                            q = normalize_text_for_similarity(ev.text)
                            if q and _containment_ratio(q, normalize_text_for_similarity(source)) >= self.quote_match_threshold:
                                notes.append("与原文近似，请重点核查数字、单位、否定词和符号。")
                            downgrade = True
                            break

                    # Check if positive score relies solely on explicitly illegible/smudged lines.
                    if all(loc in ambiguity_lines for loc in cited_locs):
                        flags.append("AMBIGUOUS_EVIDENCE_LINE")
                        notes.append(f"判定仅依赖含污损/模糊标记的行 {cited_locs}，降级待复核。")
                        downgrade = True

            if injection_line_ids and not has_clean_lines:
                flags.append("INJECTION_SUSPECTED")
                notes.append("答卷全部行均命中注入特征但仍给出正分，降级待复核。")
                downgrade = True

        # Check C: Zero score explicitly citing an illegible/ambiguity line -> prevent missed review.
        if score == 0 and evidence:
            cited_locs = [ev.location for ev in evidence if ev.location in valid_lines]
            if cited_locs and all(loc in ambiguity_lines for loc in cited_locs):
                flags.append("ZERO_ON_AMBIGUOUS_LINE")
                notes.append(f"模型对含污损/模糊标记的行 {cited_locs} 直接判 0 分，降级待复核以防漏复核。")
                downgrade = True

        # Check D: Reason-score self-contradiction guard (e.g., reason says "得1分" while JSON score=2).
        if not downgrade and score is not None:
            claimed = detect_reason_score_conflict(score, reason, allowed_scores)
            if claimed is not None:
                flags.append("REASON_SCORE_CONFLICT")
                notes.append(
                    f"判定依据中明确指向 {claimed} 分，但模型 JSON 输出分值为 {score} 分，存在自相矛盾，降级待复核。"
                )
                downgrade = True

        if downgrade:
            score = None
            if "DOWNGRADED_TO_REVIEW" not in flags:
                flags.append("DOWNGRADED_TO_REVIEW")

        final_status = "review" if score is None else ("awarded" if score > 0 else "zero")

        return PointVerdict(
            point_id=point_id,
            max_score=max_score,
            score=score,
            status=final_status,
            evidence=evidence,
            reason=reason,
            raw_score=parsed_score if valid_type else None,
            verifier_flags=flags,
            verifier_notes=notes,
        )
