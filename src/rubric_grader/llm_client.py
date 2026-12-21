"""Zero-dependency OpenAI-compatible LLM adapter, JSON repair, and cost telemetry."""

from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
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
        obj = json.loads(cleaned)
        if isinstance(obj, dict):
            return obj, "ok"
    except json.JSONDecodeError:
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
        obj = json.loads(candidate)
        if isinstance(obj, dict):
            return obj, ("repaired" if repaired else "ok")
    except json.JSONDecodeError:
        pass

    # Lightweight structural repair: remove trailing commas before '}' or ']'.
    fixed = re.sub(r",\s*([}\]])", r"\1", candidate)
    try:
        obj = json.loads(fixed)
        if isinstance(obj, dict):
            return obj, "repaired"
    except json.JSONDecodeError:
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
    ) -> None:
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key if api_key is not None else os.environ.get("DEEPSEEK_API_KEY", "")
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.timeout_seconds = timeout_seconds
        self.seed = seed
        self.json_mode = json_mode
        self.max_retries = max_retries

    def chat(self, messages: list[dict[str, str]]) -> LLMCallResponse:
        endpoint = f"{self.base_url}/chat/completions"
        is_reasoner = "reasoner" in self.model.lower()

        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "max_tokens": self.max_tokens,
        }
        if not is_reasoner:
            payload["temperature"] = self.temperature
            if self.seed is not None:
                payload["seed"] = self.seed
            if self.json_mode:
                payload["response_format"] = {"type": "json_object"}

        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"

        last_error: Exception | None = None
        for attempt in range(self.max_retries + 1):
            t0 = time.perf_counter()
            req = urllib.request.Request(
                endpoint,
                data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                headers=headers,
                method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=self.timeout_seconds) as resp:
                    body = json.loads(resp.read().decode("utf-8"))
                latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                choice = body["choices"][0]["message"]
                content = choice.get("content") or ""
                usage = body.get("usage") or {}
                p_tok = int(usage.get("prompt_tokens", 0))
                c_tok = int(usage.get("completion_tokens", 0))
                t_tok = int(usage.get("total_tokens", p_tok + c_tok))
                return LLMCallResponse(
                    content=content,
                    model=str(body.get("model", self.model)),
                    prompt_tokens=p_tok,
                    completion_tokens=c_tok,
                    total_tokens=t_tok,
                    latency_ms=latency_ms,
                    estimated_cost_usd=estimate_cost_usd(self.model, p_tok, c_tok),
                )
            except urllib.error.HTTPError as exc:
                err_body = exc.read().decode("utf-8", errors="replace")
                # Fallback gracefully if a local server rejects response_format=json_object.
                if exc.code == 400 and "response_format" in payload:
                    payload.pop("response_format", None)
                    continue
                last_error = RuntimeError(f"HTTP {exc.code} from {endpoint}: {err_body[:400]}")
            except Exception as exc:  # noqa: BLE001
                last_error = exc

            if attempt < self.max_retries:
                time.sleep(1.5 * (attempt + 1))

        raise RuntimeError(f"LLM request failed after retries: {last_error}")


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
