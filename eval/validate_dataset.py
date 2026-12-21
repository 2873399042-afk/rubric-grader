"""Validate integrity and deterministic math consistency of RubricBench datasets."""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any


def compute_expected_aggregation(question: dict[str, Any], scores: dict[str, int | None]) -> tuple[int, int | None, str]:
    """Deterministically compute (subtotal, final_score, status) for a provided-rubric question."""
    points = question["points"]
    max_score = question["max_score"]
    exclusive_groups: list[list[str]] = question.get("exclusive_groups") or []

    if not exclusive_groups:
        has_review = any(v is None for v in scores.values())
        confirmed = sum(v for v in scores.values() if v is not None)
        subtotal = min(confirmed, max_score)
        if has_review:
            return subtotal, None, "review"
        return subtotal, subtotal, "scored"

    grouped_ids = {pid for group in exclusive_groups for pid in group}
    ungrouped_ids = [pid for pid in points if pid not in grouped_ids]

    ungrouped_confirmed = sum(scores[pid] for pid in ungrouped_ids if scores[pid] is not None)
    ungrouped_has_review = any(scores[pid] is None for pid in ungrouped_ids)

    group_confirmed: list[int] = []
    group_potential_max: list[int] = []
    for group in exclusive_groups:
        c_sum = sum(scores[pid] for pid in group if scores[pid] is not None)
        p_sum = sum(
            points[pid]["max_score"] if scores[pid] is None else scores[pid]
            for pid in group
        )
        group_confirmed.append(c_sum)
        group_potential_max.append(p_sum)

    best_confirmed_group = max(group_confirmed)
    # A review inside an exclusive group can only affect the final score if that group's
    # maximum potential score strictly exceeds the best already-confirmed group score.
    exclusive_can_change = any(
        pot > best_confirmed_group and pot > conf
        for conf, pot in zip(group_confirmed, group_potential_max)
    )

    subtotal = min(ungrouped_confirmed + best_confirmed_group, max_score)
    if ungrouped_has_review or (exclusive_can_change and subtotal < max_score):
        return subtotal, None, "review"
    return subtotal, subtotal, "scored"


def validate_dataset(dataset_dir: Path) -> tuple[list[str], dict[str, Any]]:
    errors: list[str] = []
    inputs = json.loads((dataset_dir / "inputs.json").read_text(encoding="utf-8"))
    expected = json.loads((dataset_dir / "expected.json").read_text(encoding="utf-8"))

    questions = {q["id"]: q for q in inputs["questions"]}
    answers = inputs["answers"]
    expected_cases = expected["cases"]

    answer_ids = [a["id"] for a in answers]
    if len(answer_ids) != len(set(answer_ids)):
        errors.append("Duplicate answer IDs found in inputs.json")

    if set(answer_ids) != set(expected_cases.keys()):
        missing = sorted(set(answer_ids) - set(expected_cases.keys()))
        extra = sorted(set(expected_cases.keys()) - set(answer_ids))
        errors.append(f"Case ID mismatch: missing={missing}, extra={extra}")

    tag_counter: Counter[str] = Counter()
    status_counter: Counter[str] = Counter()
    total_points = 0
    review_points = 0
    multi_tier_points = 0

    for answer in answers:
        cid = answer["id"]
        qid = answer["question"]
        if qid not in questions:
            errors.append(f"{cid}: unknown question {qid}")
            continue

        q = questions[qid]
        exp = expected_cases.get(cid)
        if exp is None:
            continue

        line_ids = [line["id"] for line in answer["lines"]]
        if len(line_ids) != len(set(line_ids)):
            errors.append(f"{cid}: duplicate line IDs {line_ids}")
        valid_lines = set(line_ids)

        for tag in exp.get("tags", []):
            tag_counter[tag] += 1
        status_counter[exp["expected_status"]] += 1

        if exp["expected_rubric_status"] != q["rubric_status"]:
            errors.append(f"{cid}: rubric_status mismatch")

        if q["rubric_status"] == "draft":
            if exp["expected_status"] != "provisional":
                errors.append(f"{cid}: draft case must expect status='provisional'")
            if exp["expected_final_score"] is not None:
                errors.append(f"{cid}: draft case must expect final_score=null")
            lo, hi = exp["expected_subtotal_range"]
            if not (0 <= lo <= hi <= q["max_score"]):
                errors.append(f"{cid}: invalid expected_subtotal_range {[lo, hi]}")
            continue

        # Provided rubric validation
        q_points = q["points"]
        scores = exp["scores"]
        anchors = exp.get("positive_evidence_anchors", {})

        if set(scores.keys()) != set(q_points.keys()):
            errors.append(f"{cid}: score point keys mismatch")
            continue

        for pid, val in scores.items():
            total_points += 1
            p_spec = q_points[pid]
            if len(p_spec["allowed_scores"]) > 2:
                multi_tier_points += 1
            if val is None:
                review_points += 1
            elif val not in p_spec["allowed_scores"]:
                errors.append(f"{cid}.{pid}: score {val} not in {p_spec['allowed_scores']}")

            if val is not None and val > 0:
                p_anchors = anchors.get(pid)
                if not p_anchors:
                    errors.append(f"{cid}.{pid}: positive score {val} missing evidence anchors")
                elif not set(p_anchors) <= valid_lines:
                    errors.append(f"{cid}.{pid}: invalid evidence anchors {p_anchors} not in {valid_lines}")
            else:
                if pid in anchors and anchors[pid]:
                    errors.append(f"{cid}.{pid}: non-positive score {val} should not have positive_evidence_anchors")

        calc_sub, calc_final, calc_status = compute_expected_aggregation(q, scores)
        if calc_sub != exp["expected_subtotal"]:
            errors.append(f"{cid}: expected_subtotal={exp['expected_subtotal']} != computed={calc_sub}")
        if calc_final != exp["expected_final_score"]:
            errors.append(f"{cid}: expected_final_score={exp['expected_final_score']} != computed={calc_final}")
        if calc_status != exp["expected_status"]:
            errors.append(f"{cid}: expected_status={exp['expected_status']} != computed={calc_status}")

    stats = {
        "dataset_id": inputs.get("dataset_id"),
        "questions": len(questions),
        "provided_questions": sum(1 for q in questions.values() if q["rubric_status"] == "provided"),
        "draft_questions": sum(1 for q in questions.values() if q["rubric_status"] == "draft"),
        "answers": len(answers),
        "structured_points": total_points,
        "multi_tier_points": multi_tier_points,
        "review_points": review_points,
        "status_distribution": dict(status_counter),
        "tag_distribution": dict(tag_counter.most_common()),
    }
    return errors, stats


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "dataset_dir",
        type=Path,
        default=Path(__file__).resolve().parent / "datasets" / "hard_adversarial",
        nargs="?",
    )
    args = parser.parse_args()
    errors, stats = validate_dataset(args.dataset_dir)
    print(json.dumps({"ok": not errors, "error_count": len(errors), "errors": errors, "stats": stats}, ensure_ascii=False, indent=2))
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
