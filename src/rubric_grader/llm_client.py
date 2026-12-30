"""Zero-dependency OpenAI-compatible LLM adapter, JSON repair, and cost telemetry."""

from __future__ import annotations

import http.client
import json
import os
import re
import socket
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Callable

# Approximate USD per 1M tokens (input, output) for ROI benchmarking. Local models = 0.
MODEL_PRICING_PER_1M: dict[str, tuple[float, float]] = {
    "deepseek-chat": (0.27, 1.10),
    "deepseek-reasoner": (0.55, 2.19),
    "gpt-4o": (2.50, 10.00),
    "gpt-4o-mini": (0.15, 0.60),
    "qwen-plus": (0.40, 1.20),
    "qwen-turbo": (0.05, 0.20),
}


def estimate_cost_usd(model: str, prompt_tokens: int, completion_tokens: int) -> float:
    key = model.lower()
    for prefix, (in_price, out_price) in MODEL_PRICING_PER_1M.items():
        if key == prefix or key.startswith(prefix):
            return round((prompt_tokens * in_price + completion_tokens * out_price) / 1_000_000, 6)
    return 0.0


def _unique_keys(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("Duplicate JSON key")
    return obj


def extract_json_object(raw_text: str) -> tuple[dict[str, Any] | None, str]:
    """Extract and lightly repair a JSON object from model output.

    Returns:
        (parsed_dict_or_none, parse_status) where parse_status in {"ok", "repaired", "failed"}.
    """
    if not raw_text or not raw_text.strip():
        return None, "failed"

    cleaned = raw_text.strip()
    # Strip <think>...</think> blocks emitted by reasoning models (e.g. Qwen3 / DeepSeek-R1).
    cleaned = re.sub(r"<think>.*?</think>", "", cleaned, flags=re.DOTALL | re.IGNORECASE).strip()

    # Fast path: clean JSON directly.
    try:
        obj = json.loads(cleaned, object_pairs_hook=_unique_keys)
        if isinstance(obj, dict):
            return obj, "ok"
        return None, "failed"
    except (ValueError, RecursionError):
        pass

    repaired = False
    # Strip markdown code fences if present.
    fence = re.search(r"```(?:json)?\s*(\{.*\})\s*```", cleaned, flags=re.DOTALL | re.IGNORECASE)
    if fence:
        candidate = fence.group(1).strip()
        repaired = True
    else:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start == -1 or end == -1 or end <= start:
            return None, "failed"
        candidate = cleaned[start : end + 1]
        if start > 0 or end < len(cleaned) - 1:
            repaired = True

    try:
        obj = json.loads(candidate, object_pairs_hook=_unique_keys)
        if isinstance(obj, dict):
            return obj, ("repaired" if repaired else "ok")
    except (ValueError, RecursionError):
        pass

    # Lightweight structural repair: remove trailing commas before '}' or ']'.
    fixed = re.sub(r'"(?:[^"\\]|\\.)*"|,\s*(?=[}\]])',
                   lambda m: m.group() if m.group().startswith('"') else "", candidate)
    try:
        obj = json.loads(fixed, object_pairs_hook=_unique_keys)
        if isinstance(obj, dict):
            return obj, "repaired"
    except (ValueError, RecursionError):
        return None, "failed"

    return None, "failed"


@dataclass
class LLMCallResponse:
    content: str
    model: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    latency_ms: float = 0.0
    estimated_cost_usd: float = 0.0
    finish_reason: str | None = None
    attempts: list[dict[str, Any]] = field(default_factory=list)


class RequestFailure(RuntimeError):
    def __init__(self, attempts):
        self.attempts = attempts
        super().__init__(attempts[-1]["error_code"])


class OpenAICompatibleClient:
    """Stdlib client for DeepSeek API, Ollama (localhost:11434/v1), llama.cpp, or OpenAI."""

    def __init__(
        self,
        model: str,
        base_url: str = "https://api.deepseek.com/v1",
        api_key: str | None = None,
        *,
        temperature: float = 0.0,
        max_tokens: int = 1600,
        timeout_seconds: int = 120,
        seed: int | None = 42,
        json_mode: bool = True,
        max_retries: int = 2,
        reasoning_effort: str | None = None,
        retry_policy: str = "standard",
    ) -> None:
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key if api_key is not None else os.environ.get("DEEPSEEK_API_KEY", "")
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.timeout_seconds = timeout_seconds
        self.seed = seed
        self.json_mode = json_mode
        if max_retries < 0 or retry_policy not in ("standard", "adaptive"):
            raise ValueError("Invalid retry configuration")
        self.max_retries = max_retries
        self.reasoning_effort = reasoning_effort
        self.retry_policy = retry_policy

    def chat(self, messages: list[dict[str, str]]) -> LLMCallResponse:
        endpoint = f"{self.base_url}/chat/completions"
        is_reasoner = "reasoner" in self.model.lower()

        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "max_tokens": self.max_tokens,
        }
        if self.reasoning_effort is not None:
            payload["reasoning_effort"] = self.reasoning_effort
        if not is_reasoner:
            payload["temperature"] = self.temperature
            if self.seed is not None:
                payload["seed"] = self.seed
            if self.json_mode:
                payload["response_format"] = {"type": "json_object"}

        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"

        attempts = []
        for index in range(self.max_retries + 1):
            record = {"parameters": {k: v for k, v in payload.items() if k != "messages"}}
            attempts.append(record)
            t0 = time.perf_counter()
            retry = True
            try:
                req = urllib.request.Request(endpoint, data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                                             headers=headers, method="POST")
                with urllib.request.urlopen(req, timeout=self.timeout_seconds) as resp:
                    body = json.loads(resp.read().decode("utf-8"))
                choice = body["choices"][0]
                content = choice["message"].get("content") or ""
                if not isinstance(content, str):
                    raise ValueError("Invalid content")
                usage = body.get("usage") or {}
                p_tok, c_tok = int(usage.get("prompt_tokens") or 0), int(usage.get("completion_tokens") or 0)
                return LLMCallResponse(
                    content=content, model=str(body.get("model") or self.model),
                    prompt_tokens=p_tok, completion_tokens=c_tok,
                    total_tokens=int(usage.get("total_tokens") or p_tok + c_tok),
                    estimated_cost_usd=estimate_cost_usd(self.model, p_tok, c_tok),
                    latency_ms=round((time.perf_counter() - t0) * 1000, 2),
                    finish_reason=choice.get("finish_reason"), attempts=attempts,
                )
            except urllib.error.HTTPError as exc:
                code = f"HTTP_{exc.code}"
                retry = exc.code in (408, 429) or exc.code >= 500
                try:
                    detail = exc.read(8192).decode("utf-8", errors="replace").lower()
                except (OSError, http.client.HTTPException):
                    detail = ""
                if exc.code == 400 and "response_format" in payload and "response_format" in detail:
                    payload.pop("response_format")
                    retry = True
                if exc.code == 500 and "repeat limit" in detail:
                    code = "REPEAT_LIMIT"
                    if self.retry_policy == "adaptive":
                        for name in ("frequency_penalty", "presence_penalty"):
                            payload[name] = min(2.0, payload.get(name, 0.0) + 0.25)
            except (OSError, http.client.HTTPException) as exc:
                cause = getattr(exc, "reason", exc)
                code = "HTTP_TIMEOUT" if isinstance(cause, (TimeoutError, socket.timeout)) else "NETWORK_ERROR"
            except (KeyError, ValueError, IndexError, TypeError, AttributeError, OverflowError, RecursionError):
                code = "INVALID_API_RESPONSE"
            finally:
                record["latency_ms"] = round((time.perf_counter() - t0) * 1000, 2)
            record["error_code"] = code
            if not retry or index == self.max_retries:
                break
            time.sleep(min(6, 1.5 * (index + 1)))
        raise RequestFailure(attempts)


class CallableLLMClient:
    """Deterministic mock/callable client for unit tests and offline dry-run evaluation."""

    def __init__(self, handler: Callable[[list[dict[str, str]]], str], model: str = "mock-llm") -> None:
        self.handler = handler
        self.model = model

    def chat(self, messages: list[dict[str, str]]) -> LLMCallResponse:
        t0 = time.perf_counter()
        content = self.handler(messages)
        latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        p_tok = sum(len(m["content"]) // 2 for m in messages)
        c_tok = len(content) // 2
        return LLMCallResponse(
            content=content,
            model=self.model,
            prompt_tokens=p_tok,
            completion_tokens=c_tok,
            total_tokens=p_tok + c_tok,
            latency_ms=latency_ms,
            estimated_cost_usd=0.0,
        )
