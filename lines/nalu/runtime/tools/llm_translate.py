#!/usr/bin/env python3
"""Answer the engine's two English translation requests outside the Codex thread (owner 2026-12-02, cost item 3).

The writer's Codex thread used to translate both requests itself: every zh row / unit plan went into its context and
was re-sent on every later model step of the episode.  This tool answers them with ONE short direct call per batch:

* ``screenplay --episode EP``  -- ``<scripts>/<EP>_SCREENPLAY_EN_REQUEST.json`` (SCREENPLAY_V1 English twins) into
  ``<EP>_SCREENPLAY_EN.json`` (``{"schema", "rows": {key: english}}``, existing rows kept);
* ``h3 --request <…_H3_ENGLISH_CONTRACTS.REQUEST.json>`` -- the H3 per-unit English contracts into the request's
  ``answers_file`` (``{"schema", "units": {answer_key: {execution_semantics_sha256, source_digest, english}}}``).

Model: ``gpt-6-luna`` (A/B 2026-12-02 on E23's 65-row twin set: complete, valid JSON, left/right-hand details kept,
same as gpt-6.1-sol on spot checks, 1/20 of the price); a batch whose answer does not parse or does not validate
(every key present, non-empty, no Chinese; H3: the template's exact shape, ``english_problems``) is asked again of
``gpt-6.1-sol``; what still fails stays unanswered and is listed -- the compiler then asks for it again, as before.
``NALU_TRANSLATE_MODEL`` / ``NALU_TRANSLATE_FALLBACK_MODEL`` override the models.  Each call's cost is recorded in the
episode's LLM spend (llm_spend.py, category ``llm_translate``).  The HopsAPI key is read by gemini_video_review's
resolver (env, engine .env, the Codex provider) into this process only; never printed.

Exit: 0 every requested row answered, 1 some rows left unanswered (listed), 2 nothing to do / unusable input.
"""
from __future__ import annotations

import argparse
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
import nalu_paths as _np  # noqa: E402

PRIMARY_MODEL = "gpt-6-luna"
FALLBACK_MODEL = "gpt-6.1-sol"
CATEGORY = "llm_translate"
TOOL_ID = "llm_translate.v1"
CJK = re.compile(r"[㐀-鿿]")
SCREENPLAY_BATCH = 60
H3_BATCH = 6
HTTP_TIMEOUT_S = 300
MAX_TOKENS = 16000
#: credits per 1M tokens (uncached input, output) -- HopsAPI flex, measured 2026-12-02 (study, 开发测试记录.md)
#: credits per 1M (uncached input, output) on HopsAPI, measured from /v1/account/usage 2026-12-10 (llm_spend.CODEX_PRICES)
PRICES = {"gpt-6-luna": (0.6, 3.0), "gpt-6.1-terra": (6.0, 30.0), "gpt-6.1-sol": (12.0, 60.0), "gpt-6.2-sol": (12.0, 60.0)}
SYSTEM = ("You are a precise Chinese-to-English translator for a short-drama video pipeline. Translate literally and "
          "visibly: keep every object, which hand, the verb and who acts on whom; never add or drop an event; no mood "
          "words in place of actions; character names exactly as the given glossary writes them, any other name in "
          "pinyin. Output one JSON object only, no prose, no code "
          "fences.")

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
    def __init__(self, key: str, *, base_url: str, episode: str, post: Post = http_post) -> None:
        self.key, self.base, self.episode, self.post = key, base_url.rstrip("/"), episode, post
        self.calls: list[dict[str, Any]] = []

    def ask(self, model: str, prompt: str) -> dict[str, Any] | None:
        body = {"model": model, "max_completion_tokens": MAX_TOKENS,
                "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": prompt}]}
        started = time.time()
        status, raw = 0, b""
        for attempt in range(3):
            status, raw = self.post(f"{self.base}/chat/completions", json.dumps(body, ensure_ascii=False).encode(),
                                    {"Authorization": f"Bearer {self.key}", "Content-Type": "application/json"},
                                    HTTP_TIMEOUT_S)
            if status == 200 or status not in (0, 429, 500, 502, 503, 504):
                break
            time.sleep(5 * (attempt + 1))
        row: dict[str, Any] = {"model": model, "http_status": status, "secs": round(time.time() - started, 1)}
        if status != 200:
            self.calls.append(row)
            return None
        try:
            payload = json.loads(raw.decode("utf-8", "replace"))
            text = payload["choices"][0]["message"]["content"]
        except (ValueError, KeyError, IndexError, TypeError):
            self.calls.append({**row, "error": "UNREADABLE_RESPONSE"})
            return None
        usage = payload.get("usage") or {}
        pin, pout = PRICES.get(model, PRICES[FALLBACK_MODEL])
        tin, tout = int(usage.get("prompt_tokens") or 0), int(usage.get("completion_tokens") or 0)
        credits = round((tin * pin + tout * pout) / 1e6, 4)
        row.update(prompt_tokens=tin, completion_tokens=tout, credits=credits)
        self.calls.append(row)
        try:
            import llm_spend  # noqa: PLC0415
            llm_spend.record_call(model=model, credits=credits, usage={"prompt_tokens": tin, "completion_tokens": tout},
                                  tool=TOOL_ID, category=CATEGORY, episode=self.episode)
        except Exception:  # noqa: BLE001
            pass
        return parse_json_object(text)


def _models() -> tuple[str, str]:
    return (os.environ.get("NALU_TRANSLATE_MODEL") or PRIMARY_MODEL,
            os.environ.get("NALU_TRANSLATE_FALLBACK_MODEL") or FALLBACK_MODEL)


def _batches(items: list[Any], size: int) -> list[list[Any]]:
    return [items[i:i + size] for i in range(0, len(items), size)]


# ------------------------------------------------------------------------------------------------ screenplay twins
def screenplay_prompt(request: dict[str, Any], rows: list[dict[str, Any]]) -> str:
    fields = sorted({str(r.get("field") or "") for r in rows})
    by_field = {f: (request.get("instruction_by_field") or {}).get(f) for f in fields
                if (request.get("instruction_by_field") or {}).get(f)}
    return "\n".join([
        "Task: " + str(request.get("instruction") or ""),
        "Per-field rules: " + json.dumps(by_field, ensure_ascii=False) if by_field else "",
        ("Character names: write each name exactly as this English name, never a description of the person: "
         + json.dumps(request.get("names"), ensure_ascii=False)) if request.get("names") else "",
        "Translate every row's zh into ONE English sentence or clause following its field's rule. No Chinese "
        "characters in the answers.",
        'Answer exactly: {"rows": {"<key>": "<english>", ...}} with every key below.',
        "Rows:",
        json.dumps([{"key": r["key"], "field": r.get("field"), "zh": r.get("zh")} for r in rows], ensure_ascii=False),
    ])


def screenplay_valid(answer: dict[str, Any] | None, rows: list[dict[str, Any]]) -> dict[str, str]:
    got = (answer or {}).get("rows") if isinstance(answer, dict) else None
    out: dict[str, str] = {}
    for r in rows:
        value = str((got or {}).get(r["key"]) or "").strip() if isinstance(got, dict) else ""
        if value and not CJK.search(value):
            out[r["key"]] = value
    return out


def translate_screenplay(episode: str, client: Client, *, scripts: Path | None = None) -> dict[str, Any]:
    scripts = scripts or Path(f"{_np.ENGINE_ROOT}") / "workflow" / "claude_writer_agent" / "scripts"
    req_path = scripts / f"{episode}_SCREENPLAY_EN_REQUEST.json"
    ans_path = scripts / f"{episode}_SCREENPLAY_EN.json"
    try:
        request = json.loads(req_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"status": "NO_REQUEST", "request": str(req_path)}
    try:
        answers = json.loads(ans_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        answers = {}
    have = dict((answers.get("rows") or {}) if isinstance(answers, dict) else {})
    todo = [r for r in request.get("rows") or [] if isinstance(r, dict) and r.get("key") and not have.get(r["key"])]
    if not todo:
        return {"status": "NOTHING_TO_DO", "answers": str(ans_path)}
    primary, fallback = _models()
    for batch in _batches(todo, SCREENPLAY_BATCH):
        got = screenplay_valid(client.ask(primary, screenplay_prompt(request, batch)), batch)
        left = [r for r in batch if r["key"] not in got]
        if left and fallback and fallback != primary:
            got.update(screenplay_valid(client.ask(fallback, screenplay_prompt(request, left)), left))
        have.update(got)
        _write(ans_path, {"schema": request.get("answer_schema") or "nalu.screenplay_en.v1", "rows": have})
    missing = [r["key"] for r in todo if not have.get(r["key"])]
    return {"status": "OK" if not missing else "PARTIAL", "answers": str(ans_path), "requested": len(todo),
            "answered": len(todo) - len(missing), "missing": missing[:50], "calls": client.calls}


# ------------------------------------------------------------------------------------------------ H3 contracts
def h3_prompt(request: dict[str, Any], units: list[dict[str, Any]]) -> str:
    rows = [{"answer_key": u["answer_key"], "unit_id": u.get("unit_id"), "source": u.get("source"),
             "english": u.get("english"),
             **({"previous_english": u["previous_english"], "problems": u.get("problems")}
                if u.get("previous_english") else {})} for u in units]
    return "\n".join([
        "Task: " + str(request.get("instructions") or ""),
        "For each unit, return `english` with EXACTLY the shape of the given `english` template (same keys, same "
        "list lengths), every string non-empty English, no Chinese characters. Where `problems` are listed, fix them.",
        'Answer exactly: {"units": {"<answer_key>": {"english": {...}}, ...}} with every answer_key below.',
        "Units:",
        json.dumps(rows, ensure_ascii=False),
    ])


def _english_problems(english: Any, template: Any) -> list[str]:
    try:
        from tools.h3_english_contract_io import english_problems  # noqa: PLC0415
    except ModuleNotFoundError:
        sys.path.insert(0, str(Path(f"{_np.ENGINE_ROOT}") / "tools"))
        from h3_english_contract_io import english_problems  # noqa: PLC0415
    return english_problems(english, template)


def h3_valid(answer: dict[str, Any] | None, units: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    got = (answer or {}).get("units") if isinstance(answer, dict) else None
    out: dict[str, dict[str, Any]] = {}
    for u in units:
        english = ((got or {}).get(u["answer_key"]) or {}).get("english") if isinstance(got, dict) else None
        if isinstance(english, dict) and not _english_problems(english, u.get("english") or {}):
            out[u["answer_key"]] = {"execution_semantics_sha256": u.get("execution_semantics_sha256"),
                                    "source_digest": u.get("source_digest"), "english": english}
    return out


def translate_h3(request_path: Path, client: Client) -> dict[str, Any]:
    try:
        request = json.loads(Path(request_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"status": "NO_REQUEST", "request": str(request_path)}
    ans_path = Path(str(request.get("answers_file") or Path(request_path).with_name(
        Path(request_path).name.replace(".REQUEST.json", ".json"))))
    try:
        answers = json.loads(ans_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        answers = {}
    have = dict((answers.get("units") or {}) if isinstance(answers, dict) else {})
    todo = [u for u in request.get("units") or [] if isinstance(u, dict) and u.get("answer_key")]
    if not todo:
        return {"status": "NOTHING_TO_DO", "answers": str(ans_path)}
    primary, fallback = _models()
    done: set[str] = set()
    for batch in _batches(todo, H3_BATCH):
        got = h3_valid(client.ask(primary, h3_prompt(request, batch)), batch)
        left = [u for u in batch if u["answer_key"] not in got]
        if left and fallback and fallback != primary:
            got.update(h3_valid(client.ask(fallback, h3_prompt(request, left)), left))
        have.update(got)
        done |= set(got)
        _write(ans_path, {"schema": request.get("answers_schema") or "nalu.h3_english_contracts.v1", "units": have})
    missing = [u["answer_key"] for u in todo if u["answer_key"] not in done]
    return {"status": "OK" if not missing else "PARTIAL", "answers": str(ans_path), "requested": len(todo),
            "answered": len(todo) - len(missing), "missing": missing[:50], "calls": client.calls}


def _write(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".part")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def _episode_of(request_path: Path) -> str:
    m = re.search(r"(E\d{2,4})", str(request_path))
    return m.group(1) if m else ""


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("screenplay")
    s.add_argument("--episode", required=True)
    h = sub.add_parser("h3")
    h.add_argument("--request", type=Path, required=True)
    a = ap.parse_args(argv)
    import gemini_video_review as gvr  # noqa: PLC0415 -- the line's one HopsAPI key resolver
    key, source = gvr.resolve_key()
    if not key:
        print(json.dumps({"status": "NO_HOPSAPI_KEY"}))
        return 2
    episode = a.episode.upper() if a.cmd == "screenplay" else _episode_of(a.request)
    client = Client(key, base_url=os.environ.get("HOPSAPI_BASE_URL") or gvr.DEFAULT_BASE_URL, episode=episode)
    out = translate_screenplay(episode, client) if a.cmd == "screenplay" else translate_h3(a.request, client)
    out["key_source"] = source
    out["credits"] = round(sum(float(c.get("credits") or 0) for c in client.calls), 4)
    out.pop("calls", None)
    print(json.dumps(out, ensure_ascii=False))
    return 0 if out["status"] in ("OK", "NOTHING_TO_DO") else (1 if out["status"] == "PARTIAL" else 2)


if __name__ == "__main__":
    raise SystemExit(main())
