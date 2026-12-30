"""Compile trusted rubric conditions and resolve all possible tiers without model arithmetic."""
from __future__ import annotations

import re
from copy import deepcopy
from itertools import product


def validate_rules(criteria, tiers, allowed, maximum):
    if not isinstance(criteria, list) or not 1 <= len(criteria) <= 12:
        raise ValueError("Each structured point needs 1–12 criteria")
    ids = set()
    for c in criteria:
        if (not isinstance(c, dict) or set(c) != {"id", "description"}
                or not isinstance(c["id"], str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,31}", c["id"])
                or c["id"] in ids or not isinstance(c["description"], str) or not c["description"].strip()):
            raise ValueError("Invalid or duplicate criterion")
        ids.add(c["id"])
    if (not isinstance(tiers, list) or not 1 <= len(tiers) <= 64 or 0 not in allowed
            or maximum not in allowed or any(type(n) is not int or not 0 <= n <= maximum for n in allowed)):
        raise ValueError("Invalid structured score range or tier list")
    priorities = set()
    used = set()
    for tier in tiers:
        if (not isinstance(tier, dict) or set(tier) != {"priority", "score", "when"}
                or type(tier["score"]) is not int or tier["score"] not in allowed
                or type(tier["priority"]) is not int or tier["priority"] in priorities):
            raise ValueError("Invalid tier score or duplicate priority")
        priorities.add(tier["priority"])
        when = tier["when"]
        if not isinstance(when, dict) or not when or set(when) - {"all", "any", "none"}:
            raise ValueError("Unknown or empty tier predicate")
        for refs in when.values():
            if not isinstance(refs, list) or not refs or any(type(k) is not str or k not in ids for k in refs):
                raise ValueError("Unknown criterion reference")
            used.update(refs)
    if used != ids:
        raise ValueError("Unused criterion")


def resolve_tiers(spec, conditions):
    """A lower priority number wins. An unmatched assignment scores zero."""
    if not isinstance(conditions, dict) or set(conditions) != {c["id"] for c in spec.criteria}:
        raise ValueError("Missing or extra condition")
    if any(v not in ("met", "not_met", "uncertain") for v in conditions.values()):
        raise ValueError("Invalid condition state")
    known = {k for k, v in conditions.items() if v == "met"}
    unknown = [k for k, v in conditions.items() if v == "uncertain"]
    scores = set()
    tiers = sorted(spec.tiers, key=lambda t: t["priority"])
    for bits in product((False, True), repeat=len(unknown)):
        met = known.union(k for k, bit in zip(unknown, bits) if bit)
        score = 0
        for tier in tiers:
            when = tier["when"]
            if (met.issuperset(when.get("all", [])) and met.isdisjoint(when.get("none", []))
                    and ("any" not in when or not met.isdisjoint(when["any"]))):
                score = tier["score"]
                break
        scores.add(score)
    return sorted(scores)


def apply_overlay(inputs, overlay):
    """Merge explicit question/point rules only. Never read student lines or gold labels."""
    if (overlay.get("approved") is not True or not overlay.get("version")
            or not overlay.get("dataset_id") or overlay["dataset_id"] != inputs.get("dataset_id")
            or not overlay.get("questions")):
        raise ValueError("Rubric overlay needs approval, version and matching dataset")
    data = deepcopy(inputs)
    questions = {q["id"]: q for q in data["questions"]}
    for qid, overrides in overlay["questions"].items():
        if qid not in questions or questions[qid].get("rubric_status", "provided") != "provided":
            raise ValueError(f"Unknown or draft question {qid}")
        for pid, rules in overrides.items():
            if pid not in questions[qid]["points"] or set(rules) != {"criteria", "tiers"}:
                raise ValueError(f"Invalid rubric overlay for {qid}/{pid}")
            questions[qid]["points"][pid].update(deepcopy(rules))
    return data
