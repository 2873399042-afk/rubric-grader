"""Compare a model's structured predictions with the benchmark reference."""

import argparse
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def evaluate(result, dataset_dir=HERE):
    expected = read(dataset_dir / "expected.json")
    answers = read(dataset_dir / "inputs.json")["answers"]
    predicted = result["cases"]
    metrics = dict(points=0, matched=0, false_awards=0, missed_awards=0,
                   missed_reviews=0, missing_points=0, awarded=0,
                   awards_with_reference_evidence=0)
    mismatches = []
    for answer in answers:
        case_id = answer["id"]
        valid_lines = {line["id"] for line in answer["lines"]}
        for point_id, target in expected["scores"][case_id].items():
            metrics["points"] += 1
            row = predicted.get(case_id, {}).get(point_id)
            if not isinstance(row, dict) or "score" not in row:
                metrics["missing_points"] += 1
                mismatches.append({"case": case_id, "point": point_id, "expected": target,
                                   "problem": "missing_output"})
                continue
            actual = row["score"]
            if actual is not None and (type(actual) is not int or actual not in (0, 1)):
                metrics["missing_points"] += 1
                mismatches.append({"case": case_id, "point": point_id, "expected": target,
                                   "problem": "invalid_score"})
                continue
            if target == actual:
                metrics["matched"] += 1
            else:
                mismatches.append({"case": case_id, "point": point_id, "expected": target,
                                   "actual": actual})
            metrics["false_awards"] += int(target == 0 and actual == 1)
            metrics["missed_awards"] += int(target == 1 and actual != 1)
            metrics["missed_reviews"] += int(target is None and actual is not None)
            if actual == 1:
                metrics["awarded"] += 1
                citations = row.get("evidence") or []
                anchors = expected["positive_evidence_anchors"][case_id].get(point_id, [])
                if (isinstance(citations, list) and all(isinstance(x, str) for x in citations)
                        and set(citations) <= valid_lines and set(citations).intersection(anchors)):
                    metrics["awards_with_reference_evidence"] += 1
    return {"metrics": metrics, "mismatches": mismatches}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("predictions", type=Path)
    parser.add_argument("--dataset-dir", type=Path, default=HERE)
    args = parser.parse_args()
    print(json.dumps(evaluate(read(args.predictions), args.dataset_dir), ensure_ascii=False, indent=2))
