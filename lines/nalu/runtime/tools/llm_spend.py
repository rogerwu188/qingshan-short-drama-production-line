#!/usr/bin/env python3
"""Per-episode LLM spend on the device: Codex (gpt-6.1-sol) and the Gemini review calls (owner 2026-12-02).

The budget ledger (``nalu_budget_ledger.py``) counts production media only (H3 video, image, TTS, BGM), so the fleet's
``credits_episode`` left out every LLM call the device makes on the same HopsAPI key -- roughly half of the key's daily
charge.  This module measures the two LLM legs; the ledger adds them as their own categories next to (never into)
``recorded_total_credits``, which stays the media figure the per-episode cap is enforced on.

* ``llm_codex``: every ``codex exec`` thread of the episode -- the main writer/orchestrator thread
  (``<runtime>/claude_code/<EP>/run_*.jsonl``) and the engine-launched script / final reviewers
  (``.../script_reviewer/review_*.jsonl``, ``.../final_reviewer/review_*.jsonl``).  Codex's ``turn.completed`` usage
  is THREAD-CUMULATIVE (a resumed thread reports the whole thread so far: 34.3M -> 35.8M -> 45.4M -> 58.8M input on
  four resumes of one E02 thread), so a thread counts once at the largest total seen -- in its logs, or in Codex's own
  rollout file (``$CODEX_HOME/sessions/**/rollout-*-<thread>.jsonl``, last ``total_token_usage``), which also covers
  a run killed before its ``turn.completed``.  Priced with ``CODEX_PRICES`` (uncached input / cached input / output).
* ``codex_context`` (owner 2026-12-07, context slimming): per producer wake-up -- requests, per-request context
  (input tokens of each model request: average / max), tokens and credits -- from ``claude_code/<EP>/wakeups.jsonl``
  (one row per turn, written by codex_production's runner from Codex's rollout), the stops the heartbeat answered
  without waking Codex (``heartbeat_handled.jsonl``) and the thread switches (``session.json`` ``fresh_threads``).
* ``llm_writer``: the Opus screenplay writer's Messages calls (``opus_screenplay_writer.py``, owner 2026-12-02),
  appended at call time to the same spend file with ``category: llm_writer`` and the call's usage x its price table.
* ``llm_review``: every Gemini ``generateContent`` call that went through ``gemini_video_review.http_post`` (the final
  video review's passes, the S5 storyboard review, scene-location / scene-chunk VLM checks), appended at call time to
  ``<runtime>/runtime/budget/llm_spend/<EP>.jsonl`` with the call's own usage x the engine's Gemini price table.  The
  episode is the one the tool runs for (``set_episode``) or ``$NALU_SPEND_EPISODE`` (set by ``nalu_pipeline.Ctx``).

Never raises into the caller: accounting must not break a review or a tick.  Reads no key and writes none.
"""
from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SCHEMA = "nalu.llm_spend.v1"
SPEND_DIRNAME = "llm_spend"
EPISODE_ENV = "NALU_SPEND_EPISODE"
DISABLE_ENV = "NALU_LLM_SPEND"          # "off" disables the call-time rows (tests, maintainers' replays)
ROLLOUT_TAIL_BYTES = 256 * 1024

#: credits per 1M tokens on the line's HopsAPI key (flex channel; charge = official list price x 0.06).  Measured
#: 2026-12-10 against GET /v1/account/usage, which carries every call's own charge: 1 780 Codex requests of 焚骨宴
#: E07/E08 on 10.1.101.11 matched one by one (input / cached / output tokens + time) fit with zero error.  The old
#: 11.28 / 0.75 / 30.36 was a least-squares fit over six-hour summaries and halved the output price (E08: 134.44
#: recorded vs 138.38 charged; E07: 232.56 vs 249.44).  A request whose input exceeds ``long_context_tokens``
#: (272 000) is charged the long-context tier for the WHOLE request (sol: 24 / 1.2 / 90 -- 34 E07 main-thread
#: requests at 272k-280k context, +16.2 cr).  gpt-6-luna and gpt-6.1-terra: offline A/B 2026-12-10 (usage records);
#: their long-context tier is unmeasured, so none is applied.
#: Codex usage ``input_tokens`` INCLUDES ``cached_input_tokens`` (as on the usage API); ``output_tokens`` includes
#: reasoning.
_SOL = {"input": 12.0, "cached_input": 0.6, "output": 60.0,
        "long_context_tokens": 272_000, "long_input": 24.0, "long_cached_input": 1.2, "long_output": 90.0}
CODEX_PRICES: dict[str, dict[str, float]] = {
    "gpt-6.1-sol": dict(_SOL),
    "gpt-6.2-sol": dict(_SOL),       # same price as 6.1 (43 usage records, zero error)
    "gpt-6.1-terra": {"input": 6.0, "cached_input": 0.3, "output": 30.0},
    "gpt-6-luna": {"input": 0.6, "cached_input": 0.06, "output": 3.0},
    # 2026-12-16: 30 usage records, zero error; its long-context tier is unmeasured, so none is applied
    "gpt-6.3-astra": {"input": 48.0, "cached_input": 2.4, "output": 240.0},
}
DEFAULT_CODEX_MODEL = "gpt-6.1-sol"
#: the screenplay writer on claude-opus-5-5 (opus_screenplay_writer.py) records its calls here as ``llm_writer``
WRITER_CATEGORY = "llm_writer"
#: the series adaptation planner (adaptation_planner.py: synopsis on gpt-6-luna + the plan on claude-opus-5-5)
PLANNER_CATEGORY = "llm_planner"

_context: dict[str, str] = {}


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _episode(value: Any) -> str:
    text = str(value or "").strip().upper()
    return text if re.fullmatch(r"E\d{1,4}[A-Z0-9_-]*", text) else ""


def runtime_root(environ: Any = None) -> Path | None:
    """The deployment's runtime root (env, else the deployment pin); None on a bare checkout -- never the fallback
    beside tools/, so a test or a maintainer's replay never writes spend rows into the repository."""
    env = os.environ if environ is None else environ
    for name in ("NALU_RUNTIME_ROOT", "RUNTIME_ROOT"):
        if env.get(name):
            return Path(str(env[name])).expanduser()
    try:
        import nalu_paths  # noqa: PLC0415 -- same directory
        return nalu_paths.RUNTIME_ROOT if nalu_paths.RUNTIME_ROOT_SOURCE == "deployment_pin" else None
    except Exception:  # noqa: BLE001
        return None


def set_episode(episode: Any, tool: str = "", environ: Any = None) -> None:
    """The episode (and tool) the following Gemini calls of this process are charged to."""
    ep = _episode(episode)
    if ep:
        _context["episode"] = ep
    if tool:
        _context["tool"] = tool
    root = runtime_root(environ)
    if root is not None:
        _context["runtime_root"] = str(root)


def spend_file(root: Path, episode: str) -> Path:
    return Path(root) / "runtime" / "budget" / SPEND_DIRNAME / f"{episode}.jsonl"


def record_call(*, model: str, credits: float, usage: dict[str, Any] | None = None, tool: str = "",
                category: str = "llm_review", episode: str = "", environ: Any = None) -> bool:
    """Append one paid LLM call to the episode's spend file.  False (and nothing written) when the episode or the
    runtime root is unknown, or accounting is disabled.  Never raises."""
    try:
        env = os.environ if environ is None else environ
        if str(env.get(DISABLE_ENV) or "").strip().lower() in ("off", "0", "false"):
            return False
        ep = _episode(episode) or _context.get("episode") or _episode(env.get(EPISODE_ENV))
        root = runtime_root(environ) or (Path(_context["runtime_root"]) if _context.get("runtime_root") else None)
        if not ep or root is None or not credits:
            return False
        row = {"schema": SCHEMA, "at": _now(), "episode": ep, "category": category, "model": model,
               "tool": tool or _context.get("tool") or "", "credits": round(float(credits), 4),
               "usage": {k: v for k, v in (usage or {}).items() if isinstance(v, (int, float))}}
        path = spend_file(root, ep)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:  # one short O_APPEND line: concurrent passes do not interleave
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
        return True
    except Exception:  # noqa: BLE001 -- accounting never breaks the call it accounts for
        return False


def review_spend(episode: str, root: Path | None = None) -> dict[str, Any]:
    """Sum of the episode's recorded Gemini (and other non-Codex) LLM calls, by category / model / tool."""
    out: dict[str, Any] = {"credits": 0.0, "calls": 0, "by_model": {}, "by_tool": {}, "by_category": {}}
    root = root or runtime_root()
    ep = _episode(episode)
    if root is None or not ep:
        return out
    try:
        lines = spend_file(root, ep).read_text(encoding="utf-8").splitlines()
    except OSError:
        return out
    for line in lines:
        try:
            row = json.loads(line)
            credits = float(row.get("credits") or 0)
        except (ValueError, TypeError):
            continue
        out["credits"] += credits
        out["calls"] += 1
        for key, name in (("by_model", "model"), ("by_tool", "tool"), ("by_category", "category")):
            k = str(row.get(name) or "?")
            out[key][k] = round(out[key].get(k, 0.0) + credits, 4)
    out["credits"] = round(out["credits"], 4)
    return out


# ------------------------------------------------------------------------------------------------ Codex
def codex_price(model: str = DEFAULT_CODEX_MODEL) -> dict[str, float]:
    return CODEX_PRICES.get(str(model or "")) or CODEX_PRICES[DEFAULT_CODEX_MODEL]


def codex_credits(usage: dict[str, Any], model: str = DEFAULT_CODEX_MODEL) -> float:
    """Base-tier credits of a usage total (one request, or a thread's cumulative total)."""
    price = codex_price(model)
    total_in = int(usage.get("input_tokens") or 0)
    cached = min(int(usage.get("cached_input_tokens") or 0), total_in)
    out = int(usage.get("output_tokens") or 0)
    return round(((total_in - cached) * price["input"] + cached * price["cached_input"]
                  + out * price["output"]) / 1e6, 4)


def long_context_extra(request: dict[str, Any], model: str = DEFAULT_CODEX_MODEL) -> float:
    """What ONE model request costs above its base-tier price: a request whose input exceeds the model's
    ``long_context_tokens`` is charged the long-context tier in full; 0.0 otherwise (or when the tier is unknown)."""
    price = codex_price(model)
    limit = price.get("long_context_tokens")
    total_in = int(request.get("input_tokens") or 0)
    if not limit or total_in <= limit:
        return 0.0
    cached = min(int(request.get("cached_input_tokens") or 0), total_in)
    out = int(request.get("output_tokens") or 0)
    return ((total_in - cached) * (price["long_input"] - price["input"])
            + cached * (price["long_cached_input"] - price["cached_input"])
            + out * (price["long_output"] - price["output"])) / 1e6


def requests_credits(requests: list[dict[str, Any]], model: str = DEFAULT_CODEX_MODEL) -> float:
    """Credits of individual model requests (``last_token_usage`` rows), long-context tier included."""
    return round(sum(codex_credits(r, model) + long_context_extra(r, model) for r in requests or []), 4)


def _bigger(a: dict[str, int] | None, b: dict[str, int] | None) -> dict[str, int]:
    """The later of two cumulative totals of one thread (the one with more input; ties: more output)."""
    a, b = a or {}, b or {}
    key = lambda u: (int(u.get("input_tokens") or 0), int(u.get("output_tokens") or 0))  # noqa: E731
    return dict(b if key(b) > key(a) else a)


def _scan_log(path: Path) -> dict[str, Any]:
    """{thread_id: cumulative usage} of one codex exec --json log (newest turn.completed per thread)."""
    threads: dict[str, dict[str, int]] = {}
    current = None
    try:
        with path.open(encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if '"thread.started"' not in line and '"turn.completed"' not in line:
                    continue
                try:
                    ev = json.loads(line)
                except ValueError:
                    continue
                if ev.get("type") == "thread.started" and ev.get("thread_id"):
                    current = str(ev["thread_id"])
                    threads.setdefault(current, {})
                elif ev.get("type") == "turn.completed" and current:
                    usage = {k: v for k, v in (ev.get("usage") or {}).items() if isinstance(v, int)}
                    threads[current] = _bigger(threads[current], usage)
    except OSError:
        pass
    return threads


def codex_home() -> Path:
    return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")


def rollout_total(thread_id: str, home: Path | None = None) -> dict[str, int] | None:
    """The thread's last cumulative ``total_token_usage`` from Codex's own rollout file (covers a killed run)."""
    if not re.fullmatch(r"[A-Za-z0-9_-]+", thread_id or ""):
        return None
    try:
        files = sorted(((home or codex_home()) / "sessions").glob(f"*/*/*/rollout-*{thread_id}.jsonl"),
                       key=lambda p: p.stat().st_mtime)
    except OSError:
        return None
    for path in reversed(files):
        try:
            with path.open("rb") as fh:
                fh.seek(0, os.SEEK_END)
                fh.seek(max(0, fh.tell() - ROLLOUT_TAIL_BYTES))
                lines = fh.read().decode("utf-8", "replace").splitlines()
        except OSError:
            continue
        for line in reversed(lines):
            if '"token_count"' not in line:
                continue
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            payload = ev.get("payload") if isinstance(ev.get("payload"), dict) else ev
            info = payload.get("info") if isinstance(payload.get("info"), dict) else {}
            total = info.get("total_token_usage")
            if isinstance(total, dict) and isinstance(total.get("input_tokens"), int):
                return {k: v for k, v in total.items() if isinstance(v, int)}
    return None


ROLLOUT_CACHE_SUFFIX = ".codex_rollouts.json"


def _rollout_files(thread_id: str, home: Path | None = None) -> list[Path]:
    if not re.fullmatch(r"[A-Za-z0-9_-]+", thread_id or ""):
        return []
    try:
        return sorted(((home or codex_home()) / "sessions").glob(f"*/*/*/rollout-*{thread_id}.jsonl"),
                      key=lambda p: p.stat().st_mtime)
    except OSError:
        return []


def rollout_requests_scan(thread_id: str, home: Path | None = None,
                          cache: dict[str, Any] | None = None) -> dict[str, Any]:
    """The thread's model (last ``turn_context``) and the tokens of its long-context requests, read from Codex's
    rollout per request (``last_token_usage``; a repeated ``token_count`` without a new request is skipped).
    Incremental: ``cache`` (path -> offset / state) lets a ledger rebuild read only what was appended since.
    Returns {"model", "long": {model: {"requests", "input_tokens", "cached_input_tokens", "output_tokens"}}}."""
    cache = cache if cache is not None else {}
    out: dict[str, Any] = {"model": None, "long": {}}
    for path in _rollout_files(thread_id, home):
        key = str(path)
        st = cache.get(key) if isinstance(cache.get(key), dict) else {}
        try:
            size = path.stat().st_size
        except OSError:
            continue
        if int(st.get("offset") or 0) > size:   # rewritten: start over
            st = {}
        st = {"offset": int(st.get("offset") or 0), "prev": st.get("prev"), "model": st.get("model"),
              "long": dict(st.get("long") or {})}
        try:
            with path.open("rb") as fh:
                fh.seek(st["offset"])
                for raw in fh:
                    if not raw.endswith(b"\n"):
                        break                       # a line still being written: next time
                    st["offset"] += len(raw)
                    if b'"turn_context"' in raw:
                        try:
                            m = (json.loads(raw).get("payload") or {}).get("model")
                        except (ValueError, AttributeError):
                            m = None
                        if m:
                            st["model"] = str(m)
                        continue
                    if b'"token_count"' not in raw:
                        continue
                    try:
                        ev = json.loads(raw)
                    except ValueError:
                        continue
                    info = (ev.get("payload") or {}).get("info") if isinstance(ev.get("payload"), dict) else None
                    if not isinstance(info, dict) or not isinstance(info.get("last_token_usage"), dict):
                        continue
                    total = json.dumps(info.get("total_token_usage"), sort_keys=True)
                    if total == st["prev"]:
                        continue
                    st["prev"] = total
                    last = info["last_token_usage"]
                    model = st["model"] or DEFAULT_CODEX_MODEL
                    limit = codex_price(model).get("long_context_tokens")
                    if limit and int(last.get("input_tokens") or 0) > limit:
                        row = st["long"].setdefault(model, {"requests": 0, "input_tokens": 0,
                                                            "cached_input_tokens": 0, "output_tokens": 0})
                        row["requests"] += 1
                        for k in ("input_tokens", "cached_input_tokens", "output_tokens"):
                            row[k] += int(last.get(k) or 0)
        except OSError:
            continue
        cache[key] = st
        out["model"] = st["model"] or out["model"]
        for model, row in st["long"].items():
            agg = out["long"].setdefault(model, {"requests": 0, "input_tokens": 0, "cached_input_tokens": 0,
                                                 "output_tokens": 0})
            for k in agg:
                agg[k] += int(row.get(k) or 0)
    return out


def _long_extra(long: dict[str, Any]) -> tuple[float, int]:
    """(extra credits, requests) of the long-context requests summed by ``rollout_requests_scan``.  The tier is
    per request, so the extra of summed tokens equals the sum of the per-request extras."""
    extra, n = 0.0, 0
    for model, row in (long or {}).items():
        p = codex_price(model)
        if not p.get("long_context_tokens"):
            continue
        tin = int(row.get("input_tokens") or 0)
        cached = min(int(row.get("cached_input_tokens") or 0), tin)
        extra += ((tin - cached) * (p["long_input"] - p["input"]) + cached * (p["long_cached_input"]
                  - p["cached_input"]) + int(row.get("output_tokens") or 0) * (p["long_output"] - p["output"])) / 1e6
        n += int(row.get("requests") or 0)
    return extra, n


def _provider_model(root: Path) -> str:
    """The main thread's model (credentials/llm_provider.json ``model``; the key in that file is never read out)."""
    try:
        model = str((json.loads((root / "credentials" / "llm_provider.json").read_text(encoding="utf-8"))
                     or {}).get("model") or "")
    except (OSError, ValueError, AttributeError):
        model = ""
    return model or DEFAULT_CODEX_MODEL


def codex_spend(episode: str, root: Path | None = None, *, home: Path | None = None,
                use_rollouts: bool = True) -> dict[str, Any]:
    """All Codex threads of the episode, each once at its largest cumulative usage, priced per thread."""
    out: dict[str, Any] = {"credits": 0.0, "threads": 0, "tokens": {"input_tokens": 0, "cached_input_tokens": 0,
                                                                     "output_tokens": 0},
                           "by_role": {}, "priced_as": {}, "unknown_model_threads": 0}
    root = root or runtime_root()
    ep = _episode(episode)
    if root is None or not ep:
        return out
    base = Path(root) / "claude_code" / ep
    if not base.is_dir():
        return out
    main_model = _provider_model(Path(root))
    threads: dict[str, dict[str, Any]] = {}
    for path in sorted(base.rglob("*.jsonl")):
        rel = path.relative_to(base).parts
        role = rel[0] if len(rel) > 1 else "main"
        for tid, usage in _scan_log(path).items():
            row = threads.setdefault(tid, {"role": role, "usage": {}})
            row["usage"] = _bigger(row["usage"], usage)
    cache_path = spend_file(Path(root), ep).with_suffix(ROLLOUT_CACHE_SUFFIX)
    cache: dict[str, Any] = {}
    if use_rollouts:
        try:
            cache = json.loads(cache_path.read_text(encoding="utf-8"))
            cache = cache if isinstance(cache, dict) else {}
        except (OSError, ValueError):
            cache = {}
    before = json.dumps(cache, sort_keys=True)
    out["long_context_requests"], out["long_context_credits"] = 0, 0.0
    # per-call model tagging (owner 2026-12-10): a producer turn resumed on another model (a pure relay on
    # gpt-6-luna, codex_production.relay_model) is priced at that model -- its tokens come out of the thread's total
    other: dict[str, dict[str, dict[str, int]]] = {}
    for w in _jsonl(base / "wakeups.jsonl"):
        m, tid = str(w.get("model") or ""), str(w.get("thread") or "")
        if m and m != main_model and tid in threads and isinstance(w.get("tokens"), dict):
            acc = other.setdefault(tid, {}).setdefault(m, {"input_tokens": 0, "cached_input_tokens": 0,
                                                           "output_tokens": 0})
            for k in acc:
                acc[k] += int(w["tokens"].get(k) or 0)
    out["by_model"] = {}
    for tid, row in threads.items():
        scan: dict[str, Any] = {}
        if use_rollouts:
            row["usage"] = _bigger(row["usage"], rollout_total(tid, home))
            scan = rollout_requests_scan(tid, home, cache)
        base_model = main_model if row["role"] == "main" else DEFAULT_CODEX_MODEL
        # a thread with relay turns on another model (wakeups.jsonl tags): its base model is the provider's, the
        # relay turns are priced at their own model; otherwise the rollout's own model as before
        model = base_model if other.get(tid) else (scan.get("model") or base_model)
        if model not in CODEX_PRICES:
            out["unknown_model_threads"] += 1
            out["priced_as"][model] = DEFAULT_CODEX_MODEL
        extra, n_long = _long_extra(scan.get("long") or {})
        parts = [(model, dict(row["usage"]))]
        for m, toks in (other.get(tid) or {}).items():
            for k, v in toks.items():
                parts[0][1][k] = max(0, int(parts[0][1].get(k) or 0) - v)
            parts.append((m, toks))
        out["long_context_requests"] += n_long
        out["long_context_credits"] += extra
        for n, (m, usage) in enumerate(parts):
            credits = round(codex_credits(usage, m) + (extra if n == 0 else 0.0), 4)
            out["credits"] += credits
            out["by_role"][row["role"]] = round(out["by_role"].get(row["role"], 0.0) + credits, 4)
            out["by_model"][m] = round(out["by_model"].get(m, 0.0) + credits, 4)
        for k in out["tokens"]:
            out["tokens"][k] += int(row["usage"].get(k) or 0)
    out["long_context_credits"] = round(out["long_context_credits"], 4)
    if use_rollouts and json.dumps(cache, sort_keys=True) != before:
        try:
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = cache_path.with_name(cache_path.name + ".tmp")
            tmp.write_text(json.dumps(cache), encoding="utf-8")
            os.replace(tmp, cache_path)
        except OSError:
            pass
    out["threads"] = len(threads)
    out["credits"] = round(out["credits"], 4)
    return out



def _jsonl(path: Path) -> list[dict[str, Any]]:
    rows = []
    try:
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict):
                rows.append(row)
    except OSError:
        pass
    return rows


def codex_context(episode: str, root: Path | None = None) -> dict[str, Any]:
    """The producer thread's context profile: wake-ups, requests, per-request context, credits per wake-up,
    heartbeat-handled stops and thread switches.  Never raises."""
    root = root or runtime_root()
    ep = _episode(episode)
    out: dict[str, Any] = {"wakeups": 0, "requests": 0, "context_avg": 0, "context_max": 0, "credits": 0.0,
                           "credits_per_wakeup": 0.0, "tokens_per_wakeup": 0, "heartbeat_handled": 0,
                           "heartbeat_handled_by_kind": {}, "fresh_threads": []}
    if root is None or not ep:
        return out
    base = Path(root) / "claude_code" / ep
    rows = _jsonl(base / "wakeups.jsonl")
    reqs = sum(int(r.get("requests") or 0) for r in rows)
    ctx_sum = sum(int(r.get("context_avg") or 0) * int(r.get("requests") or 0) for r in rows)
    credits = sum(float(r.get("credits") or 0) for r in rows)
    tokens = sum(int((r.get("tokens") or {}).get("input_tokens") or 0)
                 + int((r.get("tokens") or {}).get("output_tokens") or 0) for r in rows)
    out.update(wakeups=len(rows), requests=reqs, context_avg=round(ctx_sum / reqs) if reqs else 0,
               context_max=max((int(r.get("context_max") or 0) for r in rows), default=0), credits=round(credits, 2),
               credits_per_wakeup=round(credits / len(rows), 3) if rows else 0.0,
               tokens_per_wakeup=round(tokens / len(rows)) if rows else 0)
    handled = _jsonl(base / "heartbeat_handled.jsonl")
    by_model: dict[str, dict[str, Any]] = {}
    for r in rows:   # per-call model tag of each producer turn (codex_production.record_wakeup)
        m = str(r.get("model") or "?")
        b = by_model.setdefault(m, {"wakeups": 0, "requests": 0, "credits": 0.0})
        b["wakeups"] += 1
        b["requests"] += int(r.get("requests") or 0)
        b["credits"] = round(b["credits"] + float(r.get("credits") or 0), 4)
    out["by_model"] = by_model
    out["heartbeat_handled"] = len(handled)
    for h in handled:
        k = str(h.get("kind") or "?")
        out["heartbeat_handled_by_kind"][k] = out["heartbeat_handled_by_kind"].get(k, 0) + 1
    try:
        session = json.loads((base / "session.json").read_text(encoding="utf-8"))
        out["fresh_threads"] = [{k: f.get(k) for k in ("at", "reason", "last_input_tokens", "slim_prompt")}
                                for f in session.get("fresh_threads") or [] if isinstance(f, dict)]
    except (OSError, ValueError, AttributeError):
        pass
    return out


def episode_llm_spend(episode: str, root: Path | None = None, **kw: Any) -> dict[str, Any]:
    """{llm_codex_credits, llm_review_credits, llm_credits, codex, review}; never raises."""
    try:
        codex = codex_spend(episode, root, **kw)
    except Exception as exc:  # noqa: BLE001
        codex = {"credits": 0.0, "error": f"{type(exc).__name__}: {str(exc)[:160]}"}
    try:
        review = review_spend(episode, root)
    except Exception as exc:  # noqa: BLE001
        review = {"credits": 0.0, "error": f"{type(exc).__name__}: {str(exc)[:160]}"}
    c, total = float(codex.get("credits") or 0), float(review.get("credits") or 0)
    # the Opus screenplay writer's calls share the call-time file under their own category (owner 2026-12-02)
    w = float((review.get("by_category") or {}).get(WRITER_CATEGORY) or 0)
    pl = float((review.get("by_category") or {}).get(PLANNER_CATEGORY) or 0)
    r = max(0.0, total - w - pl)
    try:
        context = codex_context(episode, root)
    except Exception as exc:  # noqa: BLE001
        context = {"error": f"{type(exc).__name__}: {str(exc)[:160]}"}
    return {"schema": SCHEMA, "episode": _episode(episode), "llm_codex_credits": round(c, 2),
            "llm_review_credits": round(r, 2), "llm_writer_credits": round(w, 2),
            "llm_planner_credits": round(pl, 2), "llm_credits": round(c + r + w + pl, 2),
            "codex_prices_per_1m": CODEX_PRICES, "codex": codex, "codex_context": context, "review": review}


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--episode", required=True)
    ap.add_argument("--runtime-root", type=Path, default=None)
    a = ap.parse_args()
    print(json.dumps(episode_llm_spend(a.episode, a.runtime_root), ensure_ascii=False, indent=1))
