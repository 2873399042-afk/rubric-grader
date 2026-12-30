"""Catch copied case IDs and full, distinctive answer lines in grading instructions."""
from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def compact(text: str) -> str:
    return re.sub(r"[\s，。；、,.!?！？：:「」]", "", text)


def find_overlaps(text: str, inputs: dict) -> list[str]:
    tokens = set(re.findall(r"[a-zA-Z0-9_]+", text))
    normalized = compact(text)
    hits = []
    for obj in inputs["questions"] + inputs["answers"]:
        # Legacy question IDs like "math" also occur as ordinary subject names.
        if obj["id"] in tokens and ("lines" in obj or re.search(r"[0-9_]", obj["id"])):
            hits.append(obj["id"])
        for line in obj.get("lines", []):
            excerpt = compact(line["text"])
            if len(excerpt) >= 12 and excerpt in normalized:
                hits.append(f"{obj['id']}.{line['id']}")
    return hits


def check_isolation() -> list[str]:
    instructions = [ROOT / "SKILL.md", *sorted((ROOT / "references").rglob("*.md")),
                    ROOT / "src/rubric_grader/prompt_builder.py"]
    datasets = [*sorted((ROOT / "eval/datasets").glob("*/inputs.json")),
                *sorted((ROOT / "benchmark").rglob("inputs.json"))]
    errors = []
    for path in datasets:
        inputs = json.loads(path.read_text(encoding="utf-8"))
        for source in instructions:
            hits = find_overlaps(source.read_text(encoding="utf-8"), inputs)
            if hits:
                errors.append(f"{source.name} / {path.parent.name}: {', '.join(hits)}")
    return errors


if __name__ == "__main__":
    issues = check_isolation()
    print("\n".join(issues) or "No case IDs or distinctive answer lines found in grading instructions.")
    raise SystemExit(int(bool(issues)))
