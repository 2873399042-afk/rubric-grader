"""Emit the grading prompt without loading the reference labels."""

import argparse
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULT_SKILL = HERE.parent / "SKILL.md"


def build(skill_path, case_id=None, *, dataset_dir=None):
    skill = skill_path.read_text(encoding="utf-8").split("---", 2)[-1].strip() if skill_path else ""
    data = json.loads(((dataset_dir or HERE) / "inputs.json").read_text(encoding="utf-8"))
    answers = [answer for answer in data["answers"] if case_id is None or answer["id"] == case_id]
    if not answers:
        raise ValueError(f"Unknown case {case_id}")
    question_ids = {answer["question"] for answer in answers}
    payload = json.dumps({
        "questions": [question for question in data["questions"] if question["id"] in question_ids],
        "answers": answers,
    }, ensure_ascii=False)
    instruction = (
        "按题目提供的评分细则逐项批改。只使用本消息，不调用工具。"
        if dataset_dir is not None or skill_path is None
        else "按下面的 Skill 规则批改，独立判断每个得分点。只使用本消息，不调用工具。"
    )
    format_instruction = "输出指定 JSON 结构，正分1、零分0、不确定为null；evidence写学生作答行号。"
    return instruction + format_instruction + "\n\n" + skill + "\n\n数据：\n" + payload


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--skill", type=Path, default=DEFAULT_SKILL)
    selection.add_argument("--baseline", action="store_true")
    parser.add_argument("--dataset-dir", type=Path)
    parser.add_argument("--case")
    args = parser.parse_args()
    print(build(None if args.baseline else args.skill, args.case, dataset_dir=args.dataset_dir))
