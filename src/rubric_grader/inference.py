"""One logical inference with bounded transport retries and optional schema regeneration."""
from __future__ import annotations

from .llm_client import RequestFailure, extract_json_object
from .output import expand_points
from .schemas import UsageTelemetry


def decode_response(response, question, mode, token_limit):
    text = response.content.strip()
    if response.finish_reason in ("length", "max_tokens"):
        return None, "failed", "TOKEN_EXHAUSTED"
    if not text:
        code = "TOKEN_EXHAUSTED" if token_limit and response.completion_tokens >= token_limit else "EMPTY_RESPONSE"
        return None, "failed", code
    try:
        payload, status = extract_json_object(text)
    except (ValueError, RecursionError):
        payload, status = None, "failed"
    if payload is None:
        if token_limit and response.completion_tokens >= token_limit:
            return None, "failed", "TOKEN_EXHAUSTED"
        truncated = "{" in text and (text.count("{") > text.count("}") or text.count("[") > text.count("]"))
        return None, "failed", "TRUNCATED_RESPONSE" if truncated else "INVALID_JSON"
    try:
        if mode != "full":
            payload = expand_points(question, payload, mode)
        else:
            # Legacy full responses may omit derived fields or use a point map.
            rows = payload.get("points")
            if not isinstance(rows, (list, dict)) or not rows:
                raise ValueError("Missing points")
            if isinstance(rows, dict):
                if any(not isinstance(row, dict) or row.get("point_id", pid) != pid for pid, row in rows.items()):
                    raise ValueError("Conflicting point map")
                rows = [dict(row, point_id=pid) for pid, row in rows.items()]
            if any(not isinstance(r, dict) or not isinstance(r.get("point_id"), str)
                   or not r["point_id"].strip() or "score" not in r for r in rows):
                raise ValueError("Malformed points")
            for row in rows:
                value = row["score"]
                spec = question.points.get(row["point_id"])
                allowed = spec.allowed_scores if spec else range(question.max_score + 1)
                if value is not None and (type(value) is not int or value not in allowed):
                    return payload, "failed", "SCHEMA_VIOLATION"
            ids = [r["point_id"] for r in rows]
            if len(set(ids)) != len(ids) or (question.rubric_status == "provided" and set(ids) != set(question.points)):
                # Retain partial evidence and raw scores for diagnostics. Never auto-release this response.
                return payload, "failed", "SCHEMA_VIOLATION"
    except ValueError:
        return None, "failed", "SCHEMA_VIOLATION"
    return payload, status, None


def request_inference(client, messages, question, strategy, profile, mode, regenerations):
    attempts = []
    raw, payload = "", None
    for generation in range(regenerations + 1):
        request = messages
        if generation:
            constraint = "\n请重新独立判定。严格按上述结构返回单个完整 JSON，覆盖全部必需项，理由简短，不要解释或代码围栏。"
            request = [dict(messages[0], content=messages[0]["content"] + constraint), *messages[1:]]
        try:
            response = client.chat(request)
        except (RequestFailure, OSError, RuntimeError) as exc:
            code = "HTTP_TIMEOUT" if isinstance(exc, TimeoutError) else "REQUEST_FAILED"
            records = exc.attempts if isinstance(exc, RequestFailure) else [{"error_code": code}]
            attempts.extend(dict(r, generation=generation) for r in records)
            payload, status, code, raw = None, "failed", records[-1]["error_code"], ""
            break
        raw = response.content
        payload, status, code = decode_response(response, question, mode, getattr(client, "max_tokens", None))
        records = response.attempts or [{"latency_ms": response.latency_ms}]
        attempts.extend(dict(r, generation=generation) for r in records)
        attempts[-1].update(model=response.model, prompt_tokens=response.prompt_tokens,
                            completion_tokens=response.completion_tokens, total_tokens=response.total_tokens,
                            estimated_cost_usd=response.estimated_cost_usd, parse_status=status,
                            finish_reason=response.finish_reason, error_code=code)
        if code is None:
            break
    tel = UsageTelemetry(
        model=attempts[-1].get("model", client.model), strategy=strategy, prompt_profile=profile, output_mode=mode,
        attempts=attempts, error_code=code, parse_status=status,
        prompt_chars=sum(len(m["content"]) for m in messages),
        **{k: sum(a.get(k, 0) for a in attempts) for k in
           ("prompt_tokens", "completion_tokens", "total_tokens", "estimated_cost_usd", "latency_ms")},
    )
    return payload, tel, raw
