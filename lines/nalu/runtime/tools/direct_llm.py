#!/usr/bin/env python3
"""One direct HopsAPI chat/completions call for a review the engine used to give a Codex agent thread (owner
2026-12-10, Codex cost cut 「都ok」: the still-image reviews).

A Codex review thread re-sends its whole context (contract, request, every image it opened) on each of its 10-30
model steps; one direct multimodal call sends it once.  The A/B on 焚骨宴 E08 (Codex模型分级AB/结论.md, 21 still
reviews): the same gpt-6.1-sol, one direct call vs the sub-thread -- 6/6 identical verdicts, 0 missed P1, -58..61 %
credits.  The model stays a sol model; nothing here picks a cheaper reviewer.

* ``Client.chat(model, messages)`` -- retries 429 / 5xx / connection errors 3x; returns (text, row); ``row`` has
  the usage, cached tokens and credits, and the call is appended to the episode's LLM spend file
  (llm_spend.record_call, per-call ``model`` tag) under ``category``.
* ``image_part(path)`` -- a data-URL image part (JPEG/PNG/WEBP).
* ``ask_json(...)`` -- one call + up to ``max_repairs`` repair turns driven by the caller's validator.

The HopsAPI key is resolved by gemini_video_review.resolve_key (env, engine .env, the Codex provider) into this
process only and never printed or logged.
"""
from __future__ import annotations

import base64
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))

#: credits per 1M tokens on the line's HopsAPI key: (uncached input, cached input, output).  Least squares over
#: the account usage records (Codex模型分级AB/GPT6.2对比.md: 43 + 300 records, residual 0): gpt-6.1-sol and
#: gpt-6.2-sol 12 / 0.6 / 60 (= list price x 0.06); luna / terra from /account/usage/summary (结论.md).
PRICES: dict[str, tuple[float, float, float]] = {
    "gpt-6.1-sol": (12.0, 0.6, 60.0),
    "gpt-6.2-sol": (12.0, 0.6, 60.0),
    "gpt-6.1-terra": (6.0, 0.3, 30.0),
    "gpt-6-luna": (0.6, 0.06, 3.0),
}
DEFAULT_PRICE_MODEL = "gpt-6.1-sol"
HTTP_TIMEOUT_S = 900
RETRY_STATUSES = (0, 429, 500, 502, 503, 504)
TOO_LARGE_RE = re.compile(r"payload too large|request entity too large|request too large", re.I)

Post = Callable[[str, bytes, dict[str, str], float], tuple[int, bytes]]


def http_post(url: str, body: bytes, headers: dict[str, str], timeout: float) -> tuple[int, bytes]:
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 -- fixed https base
            return r.status, r.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()
    except (OSError, urllib.error.URLError) as exc:
        return 0, str(exc).encode()


def credits_for(model: str, prompt_tokens: int, cached: int, completion_tokens: int) -> float:
    try:   # one price table for the line: llm_spend.CODEX_PRICES (#577), this table only as a fallback
        import llm_spend  # noqa: PLC0415
        row = llm_spend.CODEX_PRICES.get(model)
    except Exception:  # noqa: BLE001
        row = None
    pin, pcached, pout = ((row["input"], row["cached_input"], row["output"]) if row
                          else PRICES.get(model) or PRICES[DEFAULT_PRICE_MODEL])
    cached = max(0, min(int(cached), int(prompt_tokens)))
    return round(((int(prompt_tokens) - cached) * pin + cached * pcached + int(completion_tokens) * pout) / 1e6, 4)


def image_part(path: Path | str) -> dict[str, Any]:
    p = Path(path)
    suffix = p.suffix.lower()
    mime = "image/png" if suffix == ".png" else "image/webp" if suffix == ".webp" else "image/jpeg"
    return {"type": "image_url",
            "image_url": {"url": f"data:{mime};base64,{base64.b64encode(p.read_bytes()).decode()}"}}


def parse_json_object(text: str) -> dict[str, Any] | None:
    text = (text or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\n?|\n?```$", "", text).strip()
    try:
        out = json.loads(text)
    except ValueError:
        start, end = text.find("{"), text.rfind("}")
        if start < 0 or end <= start:
            return None
        try:
            out = json.loads(text[start:end + 1])
        except ValueError:
            return None
    return out if isinstance(out, dict) else None


class Client:
    def __init__(self, key: str, *, base_url: str, episode: str = "", tool: str = "", category: str = "llm_review",
                 post: Post = http_post) -> None:
        self.key, self.base, self.episode, self.post = key, base_url.rstrip("/"), episode, post
        self.tool, self.category = tool, category
        self.calls: list[dict[str, Any]] = []

    @property
    def credits(self) -> float:
        return round(sum(float(c.get("credits") or 0) for c in self.calls), 4)

    def chat(self, model: str, messages: list[dict[str, Any]], *, max_tokens: int = 24000,
             tag: str = "", reasoning_effort: str = "") -> tuple[str | None, dict[str, Any]]:
        req: dict[str, Any] = {"model": model, "max_completion_tokens": max_tokens, "messages": messages}
        if reasoning_effort:
            req["reasoning_effort"] = reasoning_effort
        body = json.dumps(req, ensure_ascii=False).encode()
        started = time.time()
        status, raw = 0, b""
        for attempt in range(3):
            status, raw = self.post(f"{self.base}/chat/completions", body,
                                    {"Authorization": f"Bearer {self.key}", "Content-Type": "application/json"},
                                    HTTP_TIMEOUT_S)
            if status == 200 or status not in RETRY_STATUSES:
                break
            time.sleep(5 * (attempt + 1))
        row: dict[str, Any] = {"model": model, "tag": tag, "http_status": status, "secs": round(time.time() - started, 1),
                               "request_bytes": len(body)}
        if status != 200:
            text = raw[:300].decode("utf-8", "replace")
            row.update(error=text, too_large=status == 413 or bool(TOO_LARGE_RE.search(text)), credits=0.0)
            self.calls.append(row)
            return None, row
        try:
            payload = json.loads(raw.decode("utf-8", "replace"))
            text = payload["choices"][0]["message"].get("content") or ""
        except (ValueError, KeyError, IndexError, TypeError, AttributeError):
            row.update(error="UNREADABLE_RESPONSE", credits=0.0)
            self.calls.append(row)
            return None, row
        usage = payload.get("usage") or {}
        tin, tout = int(usage.get("prompt_tokens") or 0), int(usage.get("completion_tokens") or 0)
        cached = int(((usage.get("prompt_tokens_details") or {}).get("cached_tokens")) or 0)
        reasoning = int(((usage.get("completion_tokens_details") or {}).get("reasoning_tokens")) or 0)
        credits = credits_for(model, tin, cached, tout)
        row.update(prompt_tokens=tin, cached_tokens=cached, completion_tokens=tout, reasoning_tokens=reasoning,
                   credits=credits, response_id=payload.get("id"))
        self.calls.append(row)
        try:
            import llm_spend  # noqa: PLC0415
            llm_spend.record_call(model=model, credits=credits, tool=self.tool, category=self.category,
                                  episode=self.episode,
                                  usage={"prompt_tokens": tin, "cached_tokens": cached, "completion_tokens": tout,
                                         "reasoning_tokens": reasoning})
        except Exception:  # noqa: BLE001 -- accounting never breaks the call
            pass
        return text, row

    def ask_json(self, model: str, messages: list[dict[str, Any]],
                 validate: Callable[[dict[str, Any] | None], list[str]], *, max_repairs: int = 2,
                 max_tokens: int = 24000, tag: str = "",
                 fix: Callable[[dict[str, Any]], dict[str, Any]] | None = None) -> dict[str, Any]:
        """One call, then up to ``max_repairs`` repair turns with the validator's failures.  ``fix`` normalises the
        parsed answer (engine-filled fields) before validation.  Returns {status, answer, failures, first_try_valid,
        calls}; status VALID / INVALID / HTTP_ERROR / TOO_LARGE."""
        msgs = list(messages)
        failures: list[str] = []
        answer: dict[str, Any] | None = None
        first_valid: bool | None = None
        for attempt in range(max_repairs + 1):
            text, row = self.chat(model, msgs, max_tokens=max_tokens, tag=f"{tag}#{attempt}")
            if text is None:
                return {"status": "TOO_LARGE" if row.get("too_large") else "HTTP_ERROR", "answer": None,
                        "failures": [f"HTTP_{row.get('http_status')}:{str(row.get('error') or '')[:160]}"],
                        "first_try_valid": first_valid, "calls": self.calls}
            answer = parse_json_object(text)
            if answer is not None and fix is not None:
                try:
                    answer = fix(answer)
                except Exception as exc:  # noqa: BLE001
                    failures = [f"ENGINE_FILL_FAILED:{type(exc).__name__}"]
                    answer = None
            failures = ["UNPARSEABLE_JSON"] if answer is None else list(validate(answer))
            row["failures"] = failures[:20]
            if first_valid is None:
                first_valid = not failures
            if not failures:
                return {"status": "VALID", "answer": answer, "failures": [], "first_try_valid": first_valid,
                        "calls": self.calls}
            msgs = msgs + [{"role": "assistant", "content": text or ""},
                           {"role": "user", "content": "提交校验失败（退出码 2），按下列失败逐条修正后重新输出完整答案 JSON"
                                                       "（只输出 JSON）：\n" + "\n".join(failures[:60])}]
        return {"status": "INVALID", "answer": answer, "failures": failures, "first_try_valid": first_valid,
                "calls": self.calls}


def client_from_env(*, episode: str = "", tool: str = "", category: str = "llm_review",
                    post: Post = http_post) -> Client | None:
    """The line's HopsAPI client, or None when no key is configured."""
    import gemini_video_review as gvr  # noqa: PLC0415 -- the line's one HopsAPI key resolver
    key, _source = gvr.resolve_key()
    if not key:
        return None
    return Client(key, base_url=os.environ.get("HOPSAPI_BASE_URL") or gvr.DEFAULT_BASE_URL, episode=episode,
                  tool=tool, category=category, post=post)
