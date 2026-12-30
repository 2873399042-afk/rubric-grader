"""Zero-dependency local server for the Rubric Grader web UI.

Serves the static UI from web/ and exposes a small JSON API for live grading
against DeepSeek / Ollama / any OpenAI-compatible endpoint.

Usage:
  python3 web/server.py            # http://127.0.0.1:8600
  python3 web/server.py --port 9000
"""

from __future__ import annotations

import argparse
import json
import sys
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

WEB_DIR = Path(__file__).resolve().parent
ROOT = WEB_DIR.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(WEB_DIR))

from build_data import build_bundle, line_signals  # noqa: E402
from rubric_grader.llm_client import OpenAICompatibleClient  # noqa: E402
from rubric_grader.normalizer import normalize_lines  # noqa: E402
from rubric_grader.pipeline import GradingPipeline  # noqa: E402
from rubric_grader.prompt_builder import VALID_STRATEGIES  # noqa: E402
from rubric_grader.schemas import QuestionSpec, StudentAnswer  # noqa: E402

MAX_BODY_BYTES = 256 * 1024


BUNDLE = build_bundle()
QUESTIONS = {
    ds_id: {q["id"]: QuestionSpec.from_dict(q) for q in dataset["questions"]}
    for ds_id, dataset in BUNDLE["datasets"].items()
}


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, directory=str(WEB_DIR), **kwargs)

    def log_message(self, fmt: str, *args: Any) -> None:  # quieter logs
        if self.path.startswith("/api/"):
            super().log_message(fmt, *args)

    def end_headers(self) -> None:
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def _json(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802
        if self.path.split("?", 1)[0] == "/data/bundle.json":
            self._json(HTTPStatus.OK, BUNDLE)
            return
        if self.path == "/api/health":
            self._json(HTTPStatus.OK, {"live": True})
            return
        super().do_GET()

    def do_POST(self) -> None:  # noqa: N802
        if self.path != "/api/grade":
            self._json(HTTPStatus.NOT_FOUND, {"error": "Unknown endpoint"})
            return
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0 or length > MAX_BODY_BYTES:
            self._json(HTTPStatus.BAD_REQUEST, {"error": "Invalid request body size"})
            return
        try:
            req = json.loads(self.rfile.read(length).decode("utf-8"))
            question = QUESTIONS[req.get("dataset_id", "rubricbench-hard-v1")][req["question_id"]]
            strategy = req.get("strategy", "skill_verifier")
            if strategy not in VALID_STRATEGIES:
                raise ValueError(f"Unknown strategy {strategy}")
            lines = normalize_lines(str(req["answer_text"]))
            if not lines:
                raise ValueError("学生作答为空")
            answer = StudentAnswer(id=str(req.get("case_id", "custom")), question=question.id, lines=lines)
            client = OpenAICompatibleClient(
                model=str(req["model"]),
                base_url=str(req["base_url"]),
                api_key=str(req.get("api_key", "")),
                timeout_seconds=180,
                reasoning_effort="none" if req.get("nonthinking") is True else None,
                retry_policy="adaptive" if req.get("adaptive_retry") is True else "standard",
            )
            pipeline = GradingPipeline(client, prompt_profile=req.get("prompt_profile", "full"),
                                       output_mode=req.get("output_mode", "full"))
            result = pipeline.grade(question, answer, strategy=strategy)
        except KeyError as exc:
            self._json(HTTPStatus.BAD_REQUEST, {"error": f"缺少字段或题目不存在：{exc}"})
            return
        except ValueError as exc:
            self._json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            return
        except Exception as exc:  # noqa: BLE001
            self._json(HTTPStatus.BAD_GATEWAY, {"error": f"模型调用失败：{exc}"})
            return
        self._json(HTTPStatus.OK, {
            "answer": answer.to_dict(),
            "signals": line_signals(answer),
            "result": result.to_dict(),
        })


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8600)
    args = parser.parse_args()

    server = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"Rubric Grader UI → http://{args.host}:{args.port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
