"""Decode the small-model output contract before creating either ablation view."""
from __future__ import annotations

from .criteria import resolve_tiers
from .schemas import PointVerdict
from .verifier import aggregate_points


def expand_points(question, payload, mode):
    rows = payload.get("points")
    if set(payload) != {"points"} or not isinstance(rows, list) or not rows:
        raise ValueError("Expected only a non-empty points array")
    seen, normalized, points = set(), [], []
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("Invalid row")
        pid = row.get("point_id")
        if not isinstance(pid, str) or not pid.strip() or pid.strip() != pid or pid in seen:
            raise ValueError("Invalid or duplicate point ID")
        seen.add(pid)
        spec = question.points.get(pid)
        if question.rubric_status == "provided" and spec is None:
            raise ValueError("Unknown point")
        structured = mode == "criteria" and spec and spec.criteria
        field = "conditions" if structured else "score"
        if (set(row) != {"point_id", field, "reason", "evidence"} or not isinstance(row["reason"], str)
                or not row["reason"].strip() or not isinstance(row["evidence"], list)):
            raise ValueError("Invalid point fields")
        for item in row["evidence"]:
            if (not isinstance(item, dict) or not isinstance(item.get("location"), str)
                    or (item.get("text") is not None and not isinstance(item["text"], str))):
                raise ValueError("Invalid evidence format")
        out = dict(row)
        maximum = spec.max_score if spec else question.max_score
        if structured:
            possible = resolve_tiers(spec, row["conditions"])
            out["possible_scores"] = possible
            score = possible[0] if len(possible) == 1 else None
        else:
            score = row["score"]
            allowed = spec.allowed_scores if spec else range(maximum + 1)
            if score is not None and (type(score) is not int or score not in allowed):
                raise ValueError("Invalid tier")
        status = "review" if score is None else ("zero" if score == 0 else "awarded")
        out.update(max_score=maximum, score=score, status=status)
        normalized.append(out)
        points.append(PointVerdict(pid, maximum, score, status))
    if question.rubric_status == "provided" and seen != set(question.points):
        raise ValueError("Missing point")
    subtotal, final, status, selected = aggregate_points(question, points)
    return dict(question_id=question.id, rubric_status=question.rubric_status, max_score=question.max_score,
                points=normalized, subtotal=subtotal, final_score=final, status=status, selected_exclusive_group=selected)
