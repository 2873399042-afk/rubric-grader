"""Append-only, single-writer journal for a versioned evaluation run."""
from __future__ import annotations

import hashlib
import json
import os
from collections import Counter
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]


def digest(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def make_manifest(args, inputs, expected, overlay, version):
    paths = [ROOT / "SKILL.md", *(ROOT / "references").glob("*.md"),
             *(ROOT / "src/rubric_grader").glob("*.py"), *(ROOT / "eval").glob("*.py")]
    sources = {p.relative_to(ROOT).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}
    url = "mock://offline" if args.model == "mock-noisy" else args.base_url.rstrip("/")
    parsed = urlsplit(url)
    if args.model != "mock-noisy" and (parsed.scheme not in ("http", "https") or not parsed.hostname):
        raise ValueError("Invalid base URL")
    if parsed.username is not None or parsed.query or parsed.fragment:
        raise ValueError("Use --api-key-env instead of embedding credentials in base-url")
    keys = ("model", "model_version", "quantization", "context_length", "temperature", "seed", "max_tokens",
            "reasoning_effort", "retry_policy", "max_retries", "max_regenerations", "timeout_seconds",
            "strategies", "ablation_mode", "repeats", "prompt_profile", "output_mode")
    return {
        "format": 1, "version": version, "base_url": url, "json_mode": not args.no_json_mode,
        "inputs_sha256": hashlib.sha256(json.dumps(inputs, ensure_ascii=False).encode()).hexdigest(),
        "expected_sha256": digest(expected),
        "overlay_sha256": digest(overlay) if overlay else None,
        "overlay_version": overlay.get("version") if overlay else None,
        "case_ids": [a["id"] for a in inputs["answers"]], "sources": sources,
        **{key: getattr(args, key) for key in keys},
    }


def atomic_text(path, content):
    tmp = path.with_name(f".{path.name}-{uuid4().hex}.tmp")
    try:
        with tmp.open("x", encoding="utf-8", newline="\n") as f:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink()


def write_json(path, data):
    atomic_text(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def _lock(f):
    # OS locks disappear on process exit, including after an interrupted run.
    if os.name == "nt":
        import msvcrt
        f.seek(0)
        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)


class Journal:
    def __init__(self, stream, manifest, jobs, every):
        self.stream, self.every = stream, every
        self.run_id = digest(manifest)
        self.history = []
        self.latest = {}
        stream.seek(0)
        while True:
            start = stream.tell()
            line = stream.readline()
            if not line:
                break
            if not line.endswith(b"\n"):
                # A torn last write was never committed. No earlier record may be discarded.
                stream.truncate(start)
                break
            record = json.loads(line)
            key = (tuple(record["strategies"]), record["repeat"], record["case_id"])
            if (record["run_id"] != self.run_id or key not in jobs or set(record["views"]) != set(key[0])
                    or any(view["case_id"] != key[2] for view in record["views"].values())):
                raise ValueError("Incompatible checkpoint record")
            self.history.append(record)
            self.latest[key] = record

    def add(self, key, views):
        group, repeat, cid = key
        record = dict(run_id=self.run_id, strategies=group, repeat=repeat, case_id=cid, views=views)
        self.stream.write((json.dumps(record, ensure_ascii=False) + "\n").encode())
        self.stream.flush()
        self.history.append(record)
        self.latest[key] = record
        if len(self.history) % self.every == 0:
            os.fsync(self.stream.fileno())


@contextmanager
def open_journal(folder: Path, manifest, jobs, args):
    path = folder / "manifest.json"
    resume = args.resume or args.retry_failed
    if resume:
        if not path.is_file() or json.loads(path.read_text(encoding="utf-8")) != manifest:
            raise ValueError("无法续跑：清单缺失或模型、参数、样本、代码版本不一致")
    else:
        if folder.exists() and any(folder.iterdir()):
            raise ValueError(f"拒绝覆盖已有文件，请指定新的评测目录：{folder}")
        folder.mkdir(parents=True, exist_ok=True)
        with path.open("x", encoding="utf-8") as f:
            json.dump(manifest, f, ensure_ascii=False, indent=2)
    checkpoint = folder / "checkpoint.jsonl"
    if resume and not checkpoint.is_file() and (folder / "comparison.json").exists():
        raise ValueError("已完成的目录缺少断点，拒绝覆盖")
    with checkpoint.open("a+b") as stream:
        _lock(stream)
        try:
            yield Journal(stream, manifest, jobs, args.checkpoint_every)
        finally:
            stream.flush()
            os.fsync(stream.fileno())


def telemetry(record):
    return record["views"][record["strategies"][0]]["telemetry"]


def summarize_attempts(journal):
    history = [telemetry(r) for r in journal.history]
    first = [t["attempts"][0] for t in history]
    calls = [a for t in history for a in t["attempts"]]
    extra = [a for t in history for a in t["attempts"][1:]]
    # First calls of explicitly re-run jobs are also additional spend.
    seen = set()
    rerun_calls = []
    for record in journal.history:
        key = (tuple(record["strategies"]), record["repeat"], record["case_id"])
        if key in seen:
            rerun_calls.append(telemetry(record)["attempts"][0])
        seen.add(key)
    return {
        "model_calls": len(calls), "logical_inferences": len(history),
        "retried_jobs": len(history) - len(journal.latest), "retries": len(extra),
        "first_pass_ok": sum(a.get("parse_status") == "ok" for a in first),
        "first_pass_repaired": sum(a.get("parse_status") == "repaired" for a in first),
        "first_pass_failed": sum(bool(a.get("error_code")) for a in first),
        "attempt_errors": dict(Counter(a["error_code"] for a in calls if a.get("error_code"))),
        "regenerations": sum(max(a["generation"] for a in t["attempts"]) for t in history),
        "repaired": sum(t["parse_status"] == "repaired" for t in history),
        "recovered": sum(len(t["attempts"]) > 1 and not t["error_code"] for t in history),
        "final_failures": sum(bool(telemetry(r)["error_code"]) for r in journal.latest.values()),
        "total_tokens": sum(t["total_tokens"] for t in history),
        "estimated_cost_usd": round(sum(t["estimated_cost_usd"] for t in history), 6),
        "extra_tokens": sum(a.get("total_tokens", 0) for a in extra + rerun_calls),
        "extra_cost_usd": round(sum(a.get("estimated_cost_usd", 0) for a in extra + rerun_calls), 6),
    }
