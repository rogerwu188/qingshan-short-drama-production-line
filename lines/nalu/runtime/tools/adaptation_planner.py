#!/usr/bin/env python3
"""Series-level adaptation planner (owner 2026-12-03): a rolling ~10-episode plan instead of chapter-by-chapter.

Why: each episode used to take the next chapters from ``SOURCE_COVERAGE.json`` ``next_chapter`` ("only chapter 26"),
so a slow stretch of the novel became a slow episode (0899 E24: a whole episode about renting a shop).  The owner's
rules: the on-screen effect beats faithfulness to the novel (inventions are fine as long as they keep the series' own
canon), a 爽点 every 20-30 s, no dialogue-recital episodes, no new BLOCK gates.

What it does (all files under the runtime; nothing here ever blocks a stage):

* ``SYNOPSIS.json`` beside the work's ``SOURCE_INDEX.json``: one 150-250 char summary per chapter, built once per
  series and incrementally (only chapters without a summary, or whose text changed), with the cheap ``gpt-6-luna``
  over HopsAPI chat completions (``gpt-6.1-sol`` retries a batch that does not parse);
* ``series/ADAPTATION_PLAN.json`` + ``series/ADAPTATION_PLAN.md``: the next ~10 episodes, each with its core
  conflict, 1-2 reversals, timed payoff beats, the opening hook (3 s / 10 s), the cliffhanger and how the next
  episode's opening pays it off, and the source chapters / events it uses as raw material (merged, skipped,
  reordered, later climaxes pulled forward, confrontations / face-slaps / deals / reveals invented).  Built from the
  next large source window (~30-80k chars of unconsumed chapters, sized by the credit budget), a compact series
  bible (cast and relations, canon so far, open threads, last episode's end state) and the whole-novel synopsis.
  ``claude-opus-5-5`` via HopsAPI (low effort, cached material turn + a short "now output" turn: the 0899 E26 lesson
  of PRs #408/#410/#412), ``gpt-6.1-sol`` on failure.  Cost: ``llm_planner`` in the episode's LLM spend; the Opus
  call is capped at ``credit_cap`` (40) per planning run.

Commands (``$P lines/nalu/runtime/tools/adaptation_planner.py <cmd> --episode EP``):

    ensure   (re)build the plan when needed -- no plan yet (series start, or a mid-series line adopting the
             planner from its next episode), the current plan has <= 2 planned episodes left from EP, EP is not in
             it, or a deviation was flagged after it was built.  Exit 0 = the plan covers EP; 3 = planner off for
             this runtime (dispatch the old way); 4 = the source is used up (SERIES_DONE logic as before);
             10 = planning failed (dispatch the old way); 11 = still running (run the same command again).
    entry    print EP's plan entry (markdown) for the dispatch; exit 1 when EP has none
    flag     ``--reason "..."``: the writer's / Codex's deviation from the plan -> the next ``ensure`` replans
    synopsis build / refresh only the synopsis
    status   the planner state as JSON

Switch: ``qingshan.json`` ``project.adaptation_planner`` true / false (env ``NALU_ADAPTATION_PLANNER`` on/off wins);
default on for a BILI_V1 + SCREENPLAY_V1 series with source chapters on disk, off otherwise.  **A runtime with a ROAN
job record (``series/ROAN_JOB.json``) is always off and stays script-faithful** (nalu-roan 2026-12-03: the customer's
script, cast and dialogue carry the ad / host setup) -- no config or env turns it on there.  A scriptless ROAN order
(``drama_plan``, no customer script; SELL-DRAMA-2 2026-12-06) is the exception: the planner is on, its first run
writes the series bible + every episode's outline as the source (``roan_series_source.py``), CANON fidelity.

The HopsAPI key is read like the Opus writer's (env, engine .env, the line's provider file); never printed.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import age_safety  # noqa: E402 -- same directory: adults-only casting + the minor-safety check (owner rules)
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

SCHEMA = "nalu.adaptation_plan.v1"
SYNOPSIS_SCHEMA = "nalu.source_synopsis.v1"
CATEGORY = "llm_planner"
PLANNER_MODEL = "claude-opus-5-5"
FALLBACK_MODEL = "gpt-6.1-sol"
SYNOPSIS_MODEL = "gpt-6-luna"
EXIT_OK, EXIT_EMPTY, EXIT_USAGE, EXIT_OFF, EXIT_DONE, EXIT_FAILED, EXIT_RUNNING = 0, 1, 2, 3, 4, 10, 11
#: fidelity modes: CANON = inventions allowed, consistency with the series' own canon only (owner 2026-12-02/03);
#: SCRIPT_FAITHFUL = a ROAN customer script (story, cast and dialogue follow the script)
CANON, SCRIPT_FAITHFUL = "CANON", "SCRIPT_FAITHFUL"
ROAN_JOB_FILE = "ROAN_JOB.json"

DEFAULTS: dict[str, Any] = {
    "plan_episodes": 10,          # episodes per planning run
    "replan_when_left": 2,        # rebuild when <= this many planned episodes are left (counting the current one)
    "window_min_chars": 30000,    # the source window: the next unconsumed chapters ...
    "window_max_chars": 80000,    # ... up to this many chars, fewer when the credit budget needs it
    "chapter_max_chars": 15000,   # one chapter's text in the window
    "credit_cap": 40.0,           # Opus credits per planning run (worst case, checked before every call)
    "max_tokens": 28000,          # output incl. adaptive thinking: ~10 entries of JSON + a short plan
    "effort": "low",
    "cache_ttl": "5m",            # the retry turn reads the material from the cache (one run, minutes apart)
    "timeout_s": 1500,
    "wait_s": 1500,
    "synopsis_batch_chars": 24000,
    "synopsis_workers": 4,
    "synopsis_max_chapters": 600,  # per run (a long web novel is summarised over several runs, window first)
}
#: credits per 1M tokens for the chat-completion models (llm_translate.py, HopsAPI flex 2026-12-02)
CHAT_PRICES = {"gpt-6-luna": (0.6, 3.0), "gpt-6.1-sol": (12.0, 60.0)}  # measured 2026-12-10 (llm_spend.CODEX_PRICES)
PATTERNS = ("IDENTITY_GAP", "CONDITIONAL_DEAL", "FORCED_ALLIANCE", "MOCKERY_REVERSAL", "EVIDENCE_REVEAL",
            "POWER_ESCALATION")
BEAT_TYPES = ("HUMILIATION_PAYBACK", "IDENTITY_REVEAL", "POWER_SHIFT", "SECRET_REVEALED", "THREAT_ESCALATION",
              "CONFRONTATION", "ROMANTIC_SPIKE", "REVERSAL", "DISCOVERY")


# ------------------------------------------------------------------------------------------------ small helpers
def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _read(path: Path) -> str:
    try:
        return Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return ""


def _read_json(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_json(path: Path, data: dict[str, Any]) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    tmp.replace(path)


def _episode(value: Any) -> str:
    text = str(value or "").strip().upper()
    return text if re.fullmatch(r"E\d{1,4}", text) else ""


def ep_num(ep: str) -> int:
    m = re.fullmatch(r"E(\d+)", str(ep or "").upper())
    return int(m.group(1)) if m else 0


def ep_id(n: int, width: int = 2) -> str:
    return f"E{n:0{width}d}"


def _width(ep: str) -> int:
    m = re.fullmatch(r"E(\d+)", ep)
    return len(m.group(1)) if m else 2


def setting(name: str, cast: Callable[[Any], Any] = str) -> Any:
    raw = os.environ.get(f"NALU_PLANNER_{name.upper()}")
    if raw not in (None, ""):
        try:
            return cast(raw)
        except (TypeError, ValueError):
            pass
    return DEFAULTS[name]


def roots() -> tuple[Path, Path]:
    import nalu_paths  # noqa: PLC0415 -- same directory
    engine = Path(os.environ.get("NALU_ENGINE_ROOT") or nalu_paths.ENGINE_ROOT).expanduser()
    runtime = Path(os.environ.get("NALU_RUNTIME_ROOT") or nalu_paths.RUNTIME_ROOT).expanduser()
    return engine, runtime


def scripts_dir(engine: Path) -> Path:
    override = os.environ.get("NALU_WRITER_SCRIPTS_DIR")
    return Path(override) if override else Path(engine) / "workflow" / "claude_writer_agent" / "scripts"


def plan_path(runtime: Path) -> Path:
    return Path(runtime) / "series" / "ADAPTATION_PLAN.json"


def plan_md_path(runtime: Path) -> Path:
    return Path(runtime) / "series" / "ADAPTATION_PLAN.md"


def planner_dir(runtime: Path) -> Path:
    return Path(runtime) / "series" / "adaptation_planner"


def deviation_path(runtime: Path) -> Path:
    return planner_dir(runtime) / "DEVIATIONS.jsonl"


# ------------------------------------------------------------------------------------------------ gating
def roan_job_present(runtime: Path | str | None) -> bool:
    """A ROAN job record on this runtime (any status: the runtime was set up for a customer script)."""
    if runtime is None:
        return False
    try:
        return (Path(runtime) / "series" / ROAN_JOB_FILE).exists()
    except OSError:
        return False


def roan_generated(runtime: Path | str | None) -> bool:
    """A scriptless ROAN order (SELL-DRAMA-2, 2026-12-06): the job record carries a ``drama_plan`` and no customer
    script, so the series is written by roan_series_source.py and planned like any original series.  Never raises."""
    if runtime is None or not roan_job_present(runtime):
        return False
    try:
        import roan_series_source as _rs  # noqa: PLC0415 -- same directory
        return _rs.generated(runtime)
    except Exception:  # noqa: BLE001
        return False


def roan_script_faithful(runtime: Path | str | None) -> bool:
    """A ROAN job WITH a customer script (#454 guard): the script is the story.  The gate is the script's presence:
    a scriptless ROAN order (``drama_plan``) is generated instead (SELL-DRAMA-2)."""
    return roan_job_present(runtime) and not roan_generated(runtime)


def fidelity_mode(runtime: Path | str | None) -> str:
    """SCRIPT_FAITHFUL on a ROAN runtime with a customer script (the customer's script is the story), else CANON
    (owner 2026-12-02/03: inventions are fine, only the series' own canon must hold; a scriptless ROAN order is an
    original series).  Never raises."""
    return SCRIPT_FAITHFUL if roan_script_faithful(runtime) else CANON


def _on_off(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    text = str(value if value is not None else "").strip().lower()
    if text in ("1", "on", "true", "yes", "enabled"):
        return True
    if text in ("0", "off", "false", "no", "disabled"):
        return False
    return None


def source_work(runtime: Path) -> tuple[Path | None, Path | None, dict[str, Any]]:
    """(work dir, canonical reading folder, SOURCE_INDEX) of the runtime's work with chapter files, else Nones."""
    for index in sorted((Path(runtime) / "sources").glob("*/SOURCE_INDEX.json")):
        meta = _read_json(index)
        folder = index.parent / str(meta.get("canonical_reading_script") or "as_delivered").strip()
        if not folder.is_dir():
            folder = index.parent
        if any(folder.glob("ch[0-9][0-9][0-9][0-9].md")):
            return index.parent, folder, meta
    return None, None, {}


def planner_enabled(runtime: Path, ep: str | None = None) -> tuple[bool, str]:
    """(on, reason).  ROAN job record -> always off.  Then env NALU_ADAPTATION_PLANNER > qingshan.json
    project.adaptation_planner > on for BILI_V1 + SCREENPLAY_V1.  No chapter files on disk -> off."""
    runtime = Path(runtime)
    if roan_generated(runtime):  # SELL-DRAMA-2: the first ensure writes the series source (roan_series_source)
        return True, "ON_ROAN_GENERATED_SERIES"
    if roan_job_present(runtime):
        return False, "ROAN_JOB_SCRIPT_FAITHFUL"
    explicit = _on_off(os.environ.get("NALU_ADAPTATION_PLANNER"))
    origin = "env"
    if explicit is None:
        project = _read_json(runtime / "qingshan.json").get("project")
        explicit = _on_off(project.get("adaptation_planner")) if isinstance(project, dict) else None
        origin = "config"
    if explicit is None:
        try:
            import craft_profile as _cp  # noqa: PLC0415
            s = _cp.settings_runtime(ep, runtime_root=runtime)
            explicit = s.get("craft_profile") == _cp.BILI_V1 and s.get("writer_format") == _cp.SCREENPLAY_V1
        except Exception:  # noqa: BLE001
            explicit = False
        origin = "default"
    if not explicit:
        return False, f"OFF_{origin.upper()}"
    if source_work(runtime)[1] is None:
        return False, "NO_SOURCE_CHAPTERS"
    return True, f"ON_{origin.upper()}"


# ------------------------------------------------------------------------------------------------ source chapters
def chapter_files(folder: Path) -> list[tuple[int, Path]]:
    out = []
    for f in sorted(Path(folder).glob("ch[0-9][0-9][0-9][0-9].md")):
        m = re.fullmatch(r"ch(\d{4})\.md", f.name)
        if m:
            out.append((int(m.group(1)), f))
    return out


def chapter_title(text: str) -> str:
    for ln in (text or "").splitlines():
        t = ln.strip().lstrip("#").strip()
        if t:
            return t[:40]
    return ""


def _sha(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()[:16]


def synopsis_path(work_dir: Path) -> Path:
    return Path(work_dir) / "SYNOPSIS.json"


# ------------------------------------------------------------------------------------------------ HTTP
Post = Callable[[str, bytes, dict[str, str], float], tuple[int, bytes]]


def http_post(url: str, body: bytes, headers: dict[str, str], timeout: float) -> tuple[int, bytes]:
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 -- fixed https base
            return r.status, r.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()
    except (OSError, urllib.error.URLError, TimeoutError) as exc:
        return 0, str(exc).encode()


def api_key(engine: Path, runtime: Path) -> str:
    import opus_screenplay_writer as ow  # noqa: PLC0415 -- the line's one HopsAPI key resolver for Opus
    return ow.api_key(engine, runtime)


def base_url() -> str:
    base = (os.environ.get("HOPSAPI_BASE_URL") or "https://hopsapi.com/v1").rstrip("/")
    return base if base.endswith("/v1") else base + "/v1"


def record_spend(runtime: Path, ep: str, model: str, credits: float, usage: dict[str, Any], tool: str) -> None:
    try:
        import llm_spend  # noqa: PLC0415
        flat = {k: v for k, v in (usage or {}).items() if isinstance(v, (int, float))}
        llm_spend.record_call(model=model, credits=credits, usage=flat, tool=tool, category=CATEGORY, episode=ep,
                              environ={**os.environ, "NALU_RUNTIME_ROOT": str(runtime)})
    except Exception:  # noqa: BLE001 -- accounting never breaks the planner
        pass


def chat(model: str, system: str, user: str, key: str, *, max_tokens: int = 16000, post: Post = http_post,
         sleep: Callable[[float], None] = time.sleep) -> tuple[str | None, dict[str, Any]]:
    """One chat-completions call: (text or None, {model, http_status, prompt_tokens, completion_tokens, credits})."""
    body = {"model": model, "max_completion_tokens": int(max_tokens),
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
    status, raw = 0, b""
    for attempt in range(3):
        status, raw = post(base_url() + "/chat/completions", json.dumps(body, ensure_ascii=False).encode("utf-8"),
                           {"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                           float(setting("timeout_s", float)))
        if status == 200 or status not in (0, 408, 429, 500, 502, 503, 504, 529):
            break
        sleep(5 * (attempt + 1))
    row: dict[str, Any] = {"model": model, "http_status": status}
    if status != 200:
        row["error"] = raw[:200].decode("utf-8", "replace").replace(key, "***") if key else ""
        return None, row
    try:
        payload = json.loads(raw.decode("utf-8", "replace"))
        text = payload["choices"][0]["message"]["content"]
    except (ValueError, KeyError, IndexError, TypeError):
        row["error"] = "UNREADABLE_RESPONSE"
        return None, row
    usage = payload.get("usage") or {}
    pin, pout = CHAT_PRICES.get(model, CHAT_PRICES[FALLBACK_MODEL])
    tin, tout = int(usage.get("prompt_tokens") or 0), int(usage.get("completion_tokens") or 0)
    row.update(prompt_tokens=tin, completion_tokens=tout, credits=round((tin * pin + tout * pout) / 1e6, 4))
    return str(text or ""), row


def repair_inner_quotes(text: str) -> str:
    """The JSON with every ASCII double quote INSIDE a string value escaped (焚骨宴 E07 2026-12-07: Opus wrote
    ``"从"通房"到"首告脱籍"的整段翻身"`` -- 26.35 cr of a valid plan discarded as NOT_JSON, the fallback re-planned).
    A quote inside a string closes it only when the next non-space character is ``, : } ]`` or the end; any other
    quote there is literal text; outside strings a closer that does not match its opener (Opus wrote ``""}`` and then
    ``]`` to end an array) is dropped when the right closer follows, else replaced by it.  Pure."""
    out: list[str] = []
    in_str = escaped = False
    stack: list[str] = []
    n = len(text)
    for i, ch in enumerate(text):
        if not in_str:
            if ch in "{[":
                stack.append("}" if ch == "{" else "]")
            elif ch in "}]" and stack:
                want = stack[-1]
                if ch != want:
                    j = i + 1
                    while j < n and text[j] in " \t\r\n":
                        j += 1
                    if j < n and text[j] == want:  # a stray closer before the right one (``"...""}`` then ``]``)
                        continue
                    ch = want                      # the wrong closer for the open structure
                stack.pop()
            out.append(ch)
            if ch == '"':
                in_str = True
            continue
        if escaped:
            escaped = False
            out.append(ch)
        elif ch == "\\":
            escaped = True
            out.append(ch)
        elif ch == '"':
            j = i + 1
            while j < n and text[j] in " \t\r\n":
                j += 1
            if j >= n or text[j] in ",:}]":
                in_str = False
                out.append(ch)
            else:
                out.append('\\"')
        elif ch == "\n":
            out.append("\\n")
        else:
            out.append(ch)
    return "".join(out)


def parse_json_object(text: str) -> dict[str, Any] | None:
    text = (text or "").strip()
    text = re.sub(r"^```[a-zA-Z]*\s*\n?", "", text)
    text = re.sub(r"\n?```\s*$", "", text).strip()
    start, end = text.find("{"), text.rfind("}")
    candidates = [text] + ([text[start:end + 1]] if 0 <= start < end else [])
    for cand in candidates + [repair_inner_quotes(c) for c in candidates[-1:]]:
        try:
            out = json.loads(cand)
        except ValueError:
            continue
        return out if isinstance(out, dict) else None
    return None


# ------------------------------------------------------------------------------------------------ A. synopsis
SYNOPSIS_SYSTEM = (
    "你是小说编辑。给每一章写一段 150–250 字的中文剧情摘要，供短剧改编规划用：写清本章发生的事件（谁对谁做了什么、结果）、"
    "新出场或身份有变化的人物、揭开的秘密或身份、关系变化、留下的悬念与伏笔。只写事实，不评论，不写文风。"
    "只输出一个 JSON 对象，不要代码围栏。")


def synopsis_prompt(batch: list[tuple[int, str, str]]) -> str:
    parts = ['按章输出：{"chapters": {"<章号>": "<150–250 字摘要>", ...}}，每个章号都要有。', ""]
    for n, title, text in batch:
        parts += [f"=== 第 {n} 章 {title} ===", text.strip(), ""]
    return "\n".join(parts)


def _synopsis_batches(todo: list[tuple[int, str, str]], limit: int) -> list[list[tuple[int, str, str]]]:
    out: list[list[tuple[int, str, str]]] = []
    cur: list[tuple[int, str, str]] = []
    size = 0
    for row in todo:
        if cur and size + len(row[2]) > limit:
            out.append(cur)
            cur, size = [], 0
        cur.append(row)
        size += len(row[2])
    if cur:
        out.append(cur)
    return out


def build_synopsis(runtime: Path, ep: str, *, engine: Path | None = None, key: str | None = None,
                   post: Post = http_post, sleep: Callable[[float], None] = time.sleep,
                   priority_from: int = 1) -> dict[str, Any]:
    """Summarise the chapters that have no (current) summary; returns {status, summarised, missing, credits}."""
    engine = Path(engine or roots()[0])
    work_dir, folder, meta = source_work(runtime)
    if folder is None:
        return {"status": "NO_SOURCE", "summarised": 0, "credits": 0.0}
    path = synopsis_path(work_dir)
    syn = _read_json(path) or {"schema": SYNOPSIS_SCHEMA, "work": work_dir.name, "chapters": {}}
    have = syn.setdefault("chapters", {})
    todo: list[tuple[int, str, str]] = []
    for n, f in chapter_files(folder):
        text = _read(f)
        row = have.get(str(n)) or {}
        if row.get("summary") and row.get("sha") == _sha(text):
            continue
        todo.append((n, chapter_title(text), text[: int(setting("chapter_max_chars", int)) * 2]))
    # the upcoming chapters first, then the rest of the book (a long novel is summarised over several runs)
    todo.sort(key=lambda r: (r[0] < priority_from, r[0]))
    todo = todo[: int(setting("synopsis_max_chapters", int))]
    if not todo:
        return {"status": "OK", "summarised": 0, "credits": 0.0, "chapters": len(have)}
    key = key if key is not None else api_key(engine, runtime)
    if not key:
        return {"status": "NO_HOPSAPI_KEY", "summarised": 0, "credits": 0.0}
    texts = {n: t for n, _, t in todo}
    titles = {n: tt for n, tt, _ in todo}
    batches = _synopsis_batches(todo, int(setting("synopsis_batch_chars", int)))
    credits = 0.0

    def run(batch: list[tuple[int, str, str]]) -> tuple[dict[int, str], list[dict[str, Any]]]:
        rows, got = [], {}
        for model in (SYNOPSIS_MODEL, FALLBACK_MODEL):
            want = [b for b in batch if b[0] not in got]
            if not want:
                break
            text, row = chat(model, SYNOPSIS_SYSTEM, synopsis_prompt(want), key, max_tokens=12000, post=post,
                             sleep=sleep)
            rows.append(row)
            ans = (parse_json_object(text or "") or {}).get("chapters")
            if isinstance(ans, dict):
                for n, _, _ in want:
                    s = str(ans.get(str(n)) or "").strip()
                    if len(s) >= 20:
                        got[n] = s[:400]
        return got, rows

    workers = max(1, int(setting("synopsis_workers", int)))
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(run, batches))
    done = 0
    for got, rows in results:
        for row in rows:
            c = float(row.get("credits") or 0)
            credits += c
            if c:
                record_spend(runtime, ep, row["model"], c, {k: row[k] for k in ("prompt_tokens", "completion_tokens")
                                                            if k in row}, "adaptation_planner.synopsis")
        for n, s in got.items():
            have[str(n)] = {"title": titles.get(n, ""), "summary": s, "sha": _sha(_read(folder / f"ch{n:04d}.md")),
                            "chars": len(texts.get(n, ""))}
            done += 1
    syn.update(schema=SYNOPSIS_SCHEMA, work=work_dir.name, updated_at=_now(), model=SYNOPSIS_MODEL,
               chapter_count=len(chapter_files(folder)))
    syn["chapters"] = dict(sorted(have.items(), key=lambda kv: int(kv[0])))
    _write_json(path, syn)
    missing = [n for n, _, _ in todo if str(n) not in have or have[str(n)].get("sha") != _sha(_read(
        folder / f"ch{n:04d}.md"))]
    return {"status": "OK" if not missing else "PARTIAL", "summarised": done, "missing": missing[:40],
            "credits": round(credits, 4), "chapters": len(have), "path": str(path)}


def synopsis_text(runtime: Path, *, focus_from: int = 1, focus_span: int = 150, cap: int = 40000) -> str:
    """The whole-novel synopsis for the planner: full summaries around the window, one short line elsewhere."""
    work_dir, folder, _ = source_work(runtime)
    if folder is None:
        return ""
    have = (_read_json(synopsis_path(work_dir)).get("chapters") or {})
    lines = []
    for n, f in chapter_files(folder):
        row = have.get(str(n)) or {}
        title = row.get("title") or chapter_title(_read(f))
        s = str(row.get("summary") or "（无摘要）")
        if not (focus_from - 5 <= n <= focus_from + focus_span):
            s = s[:70] + ("…" if len(s) > 70 else "")
        lines.append(f"第{n}章《{title}》：{s}")
    text = "\n".join(lines)
    return text if len(text) <= cap else text[:cap] + "\n…（截断）"


# ------------------------------------------------------------------------------------------------ position
def load_plan(runtime: Path) -> dict[str, Any]:
    data = _read_json(plan_path(runtime))
    return data if data.get("schema") == SCHEMA else {}


def plan_entries(plan: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {_episode(e.get("episode")): e for e in plan.get("episodes") or [] if isinstance(e, dict)
            and _episode(e.get("episode"))}


def _ints(values: Any) -> list[int]:
    out = []
    for v in values or []:
        m = re.search(r"\d+", str(v))
        if m:
            out.append(int(m.group(0)))
    return sorted(set(out))


def entry_chapters(entry: dict[str, Any]) -> list[int]:
    src = entry.get("source") if isinstance(entry.get("source"), dict) else {}
    return _ints(src.get("chapters"))


def entry_consumed(entry: dict[str, Any]) -> list[int]:
    src = entry.get("source") if isinstance(entry.get("source"), dict) else {}
    return sorted(set(_ints(src.get("chapters")) + _ints(src.get("compressed_chapters"))))


def consumed_chapters(runtime: Path, ep: str, plan: dict[str, Any] | None = None) -> list[int]:
    """Chapters the episodes before ``ep`` used: SOURCE_COVERAGE rows + their plan entries (incl. chapters the plan
    compressed to nothing)."""
    out: set[int] = set()
    # the coverage file itself (script_pacing_check.coverage() reports this module's position: no recursion)
    cov = _read_json(Path(runtime) / "series" / "SOURCE_COVERAGE.json")
    for e, row in (cov.get("episodes") or {}).items():
        if ep_num(_episode(e)) and ep_num(_episode(e)) < ep_num(ep) and isinstance(row, dict):
            out |= set(_ints(row.get("source_chapters")))
    for e, entry in plan_entries(plan if plan is not None else load_plan(runtime)).items():
        if ep_num(e) < ep_num(ep):
            out |= set(entry_consumed(entry))
    return sorted(out)


def source_window(runtime: Path, ep: str, plan: dict[str, Any] | None = None, *,
                  max_chars: int | None = None) -> dict[str, Any]:
    """The next unconsumed chapters from the first unconsumed one, up to ``max_chars`` (>= window_min_chars or the
    rest of the book).  {chapters: [(n, title, text)], start, end, chars, remaining_after}"""
    _, folder, _ = source_work(runtime)
    if folder is None:
        return {"chapters": [], "chars": 0}
    used = set(consumed_chapters(runtime, ep, plan))
    max_chars = int(max_chars or setting("window_max_chars", int))
    per = int(setting("chapter_max_chars", int))
    files = [(n, f) for n, f in chapter_files(folder) if n not in used]
    rows, total = [], 0
    for n, f in files:
        text = _read(f)
        if rows and total + min(len(text), per) > max_chars:
            break
        rows.append((n, chapter_title(text), text if len(text) <= per else text[:per] + "\n…（本章后半截断）"))
        total += min(len(text), per)
    last = rows[-1][0] if rows else None
    return {"chapters": rows, "start": rows[0][0] if rows else None, "end": last, "chars": total,
            "remaining_after": sum(1 for n, _ in files if last is not None and n > last),
            "book_chapters": len(chapter_files(folder))}


# ------------------------------------------------------------------------------------------------ series bible
def _latest(scripts: Path, pattern: str, before: int) -> list[tuple[int, Path]]:
    out = []
    for f in scripts.glob(pattern):
        m = re.match(r"E(\d+)_", f.name)
        if m and int(m.group(1)) < before:
            out.append((int(m.group(1)), f))
    return sorted(out)


def _cap(text: str, n: int) -> str:
    text = (text or "").strip()
    return text if len(text) <= n else text[:n] + "\n…（截断）"


def series_bible(engine: Path, runtime: Path, ep: str, plan: dict[str, Any] | None = None) -> str:
    """The compact canon the planner must keep: series card, registered cast / places, the last outlines (end hooks,
    who knows what), the last episode's end state, open threads, earlier plan entries.  Local files only."""
    scripts = scripts_dir(engine)
    n = ep_num(ep)
    out: list[str] = []
    card = _read(scripts / "SERIES_CARD.yaml")
    if card:
        out += ["## SERIES_CARD（本系列设定卡）", _cap(card, 5000), ""]
    ages = age_safety.ages_section(age_safety.series_cast(scripts, n))
    if ages:
        out += [ages]
    casts = _latest(scripts, "E*_CAST_PROPS.yaml", n)
    if casts:
        text = _read(casts[-1][1])
        text = re.split(r"(?m)^source\s*:", text)[0]
        out += [f"## 已登记的人物 / 道具 / 地点（E{casts[-1][0]:02d}_CAST_PROPS.yaml）", _cap(text, 7000), ""]
    brief_dir = Path(runtime) / "briefs"
    briefs = _latest(brief_dir, "E*_PRODUCTION_BRIEF.json", n) if brief_dir.is_dir() else []
    if briefs:
        b = _read_json(briefs[-1][1])
        view = {k: b[k] for k in ("title", "synopsis", "characters", "genre", "target_seconds", "dialogue_language")
                if k in b}
        if not casts and view:
            out += ["## 生产简报（最近一集）", _cap(json.dumps(view, ensure_ascii=False), 5000), ""]
        elif view.get("title"):
            out += [f"- 剧名：{view.get('title')}；单集时长 {planner_target(runtime, ep):g} 秒", ""]
    outlines = _latest(scripts, "E*_OUTLINE.md", n)[-4:]
    if outlines:
        out.append("## 最近几集大纲（结尾钩子、谁知道什么）")
        for num, f in outlines:
            out += [f"### E{num:02d}", _cap(_read(f), 1600)]
        out.append("")
    prev = ep_id(n - 1, _width(ep)) if n > 1 else ""
    if prev:
        try:
            import opus_screenplay_writer as ow  # noqa: PLC0415
            last = ow.last_scene(_read(scripts / f"{prev}_SCREENPLAY.md"))
        except Exception:  # noqa: BLE001
            last = ""
        if not last:
            narrative = _read(scripts / f"{prev}_NARRATIVE_CANONICAL_v1.md")
            last = narrative[-2500:] if narrative else ""
        if last:
            out += [f"## 上一集 {prev} 的结尾状态（最后一场）", _cap(last, 3000), ""]
    try:
        import craft_ledger  # noqa: PLC0415
        ledger = str(craft_ledger.codex_note_zh(runtime, ep) or "")
    except Exception:  # noqa: BLE001
        ledger = ""
    if ledger:
        try:
            import opus_screenplay_writer as ow  # noqa: PLC0415 -- no command / path talk in the material
            ledger = ow.sanitise_for_writer(ledger)
        except Exception:  # noqa: BLE001
            pass
        out += ["## 系列账本（伏笔 / 回收 / 未结线索）", _cap(ledger, 2000), ""]
    done = [e for k, e in sorted(plan_entries(plan or {}).items(), key=lambda kv: ep_num(kv[0])) if ep_num(k) < n]
    if done:
        out.append("## 已经按上一版大纲拍完的集（正典，不能矛盾）")
        for e in done[-6:]:
            cl = e.get("cliffhanger") if isinstance(e.get("cliffhanger"), dict) else {}
            out.append(f"- {e.get('episode')}《{e.get('title', '')}》：{e.get('core_conflict', '')}"
                       f"｜结尾：{cl.get('open_question') or cl.get('image') or ''}｜原著章 {entry_chapters(e)}")
        out.append("")
    covered = consumed_chapters(runtime, ep, plan or {})
    if covered:
        out += [f"- 已拍完的集用过的原著章：{covered[:200]}", ""]
    if not out:
        out = ["（本系列第一集：还没有已拍的正典。人物、关系与世界按原著开头建立。）"]
    return "\n".join(out).strip() + "\n"


# ------------------------------------------------------------------------------------------------ B. the prompt
PLANNER_SYSTEM = """你是 NALU 竖屏真人短剧的总编剧（showrunner），负责把一部小说改编成一集约 {seconds} 秒的爽剧系列。你这次的任务：为接下来的 {n} 集写**改编大纲**（每集一条），给下游编剧逐集写剧本。

线主规则（优先级最高）：
1. **成片效果高于忠实原著**。原著是素材，不是剧本：可以合并、跳过、调序、把后面的高潮提前、压缩成一个画面，也可以**发明**对峙、打脸、交易、揭穿、身份误会、物证——只要不和本系列自己已经拍出来的正典矛盾（下面的系列设定、已登记人物、已拍集的结尾、谁知道什么）。不要为了「原著是这样写的」保留慢戏。
2. **爽点每 20–30 秒一个**：受辱→回击、秘密曝光、权力翻转、当面打脸、交易翻盘、威胁升级、感情张力骤升。{pace_rule}
3. **没有念台词的集、没有交代型的集**：原著里铺陈、过渡、经营、谈判、赶路、回忆的慢段落，压成一个画面或一句台词就走，或者整段跳过；绝不能让一整集都花在它上面（反例：一整集只是和房东谈铺面租约）。
3b. **打斗不照抄原著的文学描写**（线主 2026-12-09）：原著写「化作残影」「神仙斗法」「惺惺相惜」「剑气之锋」这类比喻和概括时，大纲里的节拍写成看得见的具体交手（谁用什么兵器打到哪里、结果是什么：踢刀接刀、火星、假意认输转身、剑挑面具绳结、长发散落），可以在正典内自由发明招式；不写比喻和总结。
4. 每集只有 1 个核心冲突（MAIN 事件）+ 最多 1 个次事件（SECONDARY）；1–2 个反转发生在这个冲突内部（策略变化、揭示、翻盘），而不是再加事件。
5. 开场：第 3 秒前就是冲突本身（羞辱、对峙、危险、揭示正在发生），第 10 秒内落下第一个清楚的冲突或反差；E02 起开场第一镜接住上一集最后一个画面，5 秒内兑现上一集的钩子，不做前情提要。
6. 结尾停在悬念上（不解决、不抒情），并写清下一集开头怎样兑现它。
6b. **素材没有冲突时补外部压力**（线主「效果高于忠实」）：用作素材的原著章如果没有对手、没有事件（温存、哄睡、独处、赶路、过渡、经营），本集必须加一个外部压力：对手出招、限时（天亮前/一炷香内）、威胁、第三方闯入或当众揭穿；不排「两个人关起门谈条件」的整集。
7. 人物数量克制：每集 2–4 个说话角色；不新增没必要的配角；人物名、身份、关系沿用正典。
8. 不写镜头、机位、台词全文；写的是每集的戏剧骨架，供编剧发挥。
9. **人物的声音要有特点**（线主 2026-12-04：「狠毒的嬷嬷声音要再狠毒一些，小女孩一开始带着哭腔」）：每集的 voice_notes 给本集每个说话人物一句声音画像（音色、年龄感、质感、惯常态度）和最该听出来的那一下；已有人物沿用正典里的画像。
10. {age_rule}系列正典里的「人物屏幕年龄」是引擎定下的，照它写；本轮大纲里出场的每个人物在 cast_ages 里写屏幕年龄（数字）。**大纲不许给孩子写**恋爱、亲密、通房/侍妾、婚配、勾引、身体交易这类节拍（ROMANTIC_SPIKE 只给成年人物）。

研报模式工具箱（对标头部短剧，按需使用，每集标出用了哪些）：
- IDENTITY_GAP 身份信息差：隐藏身份、被错认、观众知道而对手不知道；
- CONDITIONAL_DEAL 有条件的交易：「帮你可以，但你要……」，筹码当场摆上桌；
- FORCED_ALLIANCE 被迫结盟 / 被迫成婚：互相利用、互不信任的绑定；
- MOCKERY_REVERSAL 嘲讽→反转：先被当众看轻，再当场翻盘打脸；
- EVIDENCE_REVEAL 物证揭穿：关键信息落在一件道具上（戒指、账册、令牌、伤疤），特写一出、对方变脸；
- POWER_ESCALATION 权力差升级：对手的地位、筹码、威胁一级级抬高，主角每次以小博大。

节拍类型（payoff_beats.type 只用这些）：HUMILIATION_PAYBACK / IDENTITY_REVEAL / POWER_SHIFT / SECRET_REVEALED / THREAT_ESCALATION / CONFRONTATION / ROMANTIC_SPIKE / REVERSAL / DISCOVERY。

输出：只输出一个 JSON 对象（不要代码围栏、不要解释），结构如下：
{{
 "arc": "这 {n} 集的整体走向（3–5 句）：主角从哪里到哪里、哪些后面的高潮被提前、本轮的大钩子",
 "pulled_forward": ["从原著后面提前用的高潮或揭示，写明原著章号"],
 "skipped": ["整段跳过或压成一个画面的原著段落，写明章号与理由"],
 "foreshadowing": [{{"plant": "E0x", "payoff": "E0y", "what": "埋什么、怎么收"}}],
 "episodes": [
  {{
   "episode": "{first}",
   "title": "集名（≤10 字）",
   "core_conflict": "本集的核心冲突：谁要什么、谁挡着、赌注是什么（一句）",
   "protagonist_goal": "主角本集看得见的具体目标",
   "main_event": "MAIN 事件（一句）",
   "secondary_event": "SECONDARY 事件（没有就空字符串）",
   "reversals": ["反转 1", "反转 2（可选）"],
   "payoff_beats": [{{"at_s": 3, "type": "CONFRONTATION", "beat": "具体发生什么（看得见的动作或道具）"}}],
   "opening_hook": {{"at_3s": "第 3 秒前观众看到的冲突画面", "at_10s": "第 10 秒内的第一个冲突/反差", "pays_off_previous": "怎样接住上一集最后一个画面（E01 写空字符串）"}},
   "cliffhanger": {{"image": "最后一个画面", "open_question": "观众带走的问题"}},
   "next_opening": "下一集开头如何兑现这个钩子",
   "patterns": ["IDENTITY_GAP"],
   "source": {{"chapters": [本集用作素材的原著章号], "events_used": ["用了原著哪些事件（一句一个）"], "compressed_chapters": [被压成一笔带过或跳过、之后不再单独拍的章号]}},
   "inventions": ["原著没有、为戏发明的对峙/交易/揭穿/道具（一句一个）"],
   "canon_changes": ["本集之后正典的变化：关系、秘密、谁知道什么、谁死了或离开"],
   "voice_notes": [{{"who": "本集说话的人物", "persona": "这个人的声音听起来什么样：音色、年龄感、质感、惯常态度（如：低哑粗粝的中年妇人嗓，说话慢，字字带冷笑）", "moment": "本集最该听出这一点的那一下（如：小丫鬟一开口就带哭腔）"}}]
  }}
 ],
 "cast_ages": [{{"who": "本轮出场的人物", "on_screen_age": "屏幕年龄，数字（如 18-19）", "source_age": "原著年龄（不知道就空字符串）"}}],
 "assumptions": ["这版大纲成立的前提（编剧若改动了这些就要重做大纲）"],
 "consumed_chapters": [这 {n} 集用掉或跳过的所有原著章号]
}}
要求：episodes 恰好 {n} 条，集号从 {first} 连续往下；每集 payoff_beats 3–4 个（最多 4 个）、at_s 在 0–{last_beat} 之间（最后一个爽点在第 {last_beat} 秒前落下，片长 {seconds} 秒，后面留给钩子画面）、相邻间隔 ≤30 秒；source.chapters 只写真实存在的章号（素材窗口里的章，或梗概里后面的章——提前用高潮时）；按素材窗口的顺序往前推进：节奏由戏决定，不必用完窗口（本轮最后一集之后没用到的章留给下一轮大纲），但本轮推进范围内被跳过的章必须写进某集的 compressed_chapters；一章平淡就压成一笔，一章高潮密集可以拆给两集。"""


#: English series (2026-12-07, the intern's ReelShort EP01 breakdown + top-50 genre tally): a light note for the planner
EN_MARKET_NOTE = """## 英文剧市场参考（英文系列；只作参考，题材以本剧为准）
- 头部 50 部英文短剧题材：阶层/豪门恋爱、都市/禁忌恋、家庭三类合计 58%；其余是校园、动作/犯罪、狼人、黑帮、体育。
- 首集第一个冲突在 10–15 秒内；一集 5–8 个节拍，相邻间隔 10–30 秒；最拖的空档都是重复的一问一答或干等，大纲里不要安排。
- 权力差用道具和「谁说了算」来写（账单、戒指、头盔、offer、拒绝、惩罚）；悬念建在「谁先知道」「谁会相信」上。"""

#: Spanish series (es-ES, 2026-12-14): the same short-drama craft as the English note, plus what a Spanish line needs
#: from the outline (the source novel may be in another language, e.g. Korean; the dialogue is written in Spanish later)
ES_MARKET_NOTE = """## 西语剧参考（西语系列：西班牙 / 中性卡斯蒂利亚语台词；只作参考，题材以本剧为准）
- 首集第一个冲突在 10–15 秒内；一集 5–8 个节拍，相邻间隔 10–30 秒；重复的一问一答、干等不要安排。
- 原著可能是别的语言（例如韩文）：大纲照常用中文写，原著的情节和人物关系照搬，台词由下游写手直接写成自然的西班牙语口语（¿…? ¡…!），不要在大纲里逐句翻译原文。
- 人名、地名、称谓以本剧正典 / brief 为准；正典没定的，不要给人物起中文名。
- 权力差和情感拉扯用道具和「谁说了算」来写；悬念建在「谁先知道」「谁会相信」上。"""


def series_language(runtime: Path) -> str:
    """The series' spoken language: qingshan.json project.language, else the latest brief's dialogue_language."""
    proj = _read_json(Path(runtime) / "qingshan.json").get("project")
    lang = str((proj or {}).get("language") or "").strip() if isinstance(proj, dict) else ""
    if not lang:
        briefs = sorted((Path(runtime) / "briefs").glob("E*_PRODUCTION_BRIEF.json")) \
            if (Path(runtime) / "briefs").is_dir() else []
        lang = str(_read_json(briefs[-1]).get("dialogue_language") or "").strip() if briefs else ""
    return lang.lower() or "zh"


#: EPISODE_90S_V1 (owner 2026-12-11 「每一集时长调整为1分半，可以让opus写手适当加快剧情节奏」): a short episode covers
#: proportionally less source and runs at a faster pace
FAST_PACE_RULE = ("\n2b. **本系列一集约 {seconds} 秒（线主 2026-12-11：一集一分半，节奏加快）**：每集取材相应减少——一个核心冲突"
                  "打透，不往一集里塞第二段剧情；第一个冲突在第 5–8 秒内落下；爽点约每 15–20 秒一个；过场、寒暄、交代压成一个"
                  "画面或删掉；结尾钩子照留。章节按戏切：一章戏多就拆成两集，不为了「用完一章」而赶。")


def planner_target(runtime: Path | None, ep: str) -> float:
    """The episode length the plan is sliced for: the episode's own brief / dispatch, else what the next episode gets
    (episode_length: ROAN order, series override, an explicit non-default order, else the 90 s default)."""
    try:
        import opus_screenplay_writer as ow  # noqa: PLC0415
        return float(ow.episode_target_seconds(Path(runtime), ep)) if runtime else ow._el.default_target(None)
    except Exception:  # noqa: BLE001
        import episode_length as _el  # noqa: PLC0415
        return _el.default_target(runtime)


def planner_system(n: int, first: str, seconds: float | None = None) -> str:
    import episode_length as _el  # noqa: PLC0415
    t = _el.valid_target(seconds) or _el.DEFAULT_TARGET_SECONDS
    pace = FAST_PACE_RULE.format(seconds=f"{t:g}") if _el.fast_pacing(t) else ""
    return PLANNER_SYSTEM.format(n=n, first=first, age_rule=age_safety.RULE_ZH, seconds=f"{t:g}", pace_rule=pace,
                                 last_beat=f"{last_beat_limit(t):g}")


#: BEATS_FIT_TARGET_V1 (焚骨宴 E10 2026-12-12: the plan was built for ~110 s -- beats at 3/28/53/78/105 -- and the
#: episode ran 90 s, so the hook fell outside the cut and five beats did not fit 20 lines): every episode's payoff
#: beats fit the target -- at most this many, the last one this far before the cut ends
MAX_PAYOFF_BEATS = 4


def last_beat_limit(seconds: float | None) -> float:
    """The latest at_s of an episode's last payoff beat: the cut ends at ``seconds``; the hook image needs ~8-10 %."""
    import episode_length as _el  # noqa: PLC0415
    t = _el.valid_target(seconds) or _el.DEFAULT_TARGET_SECONDS
    return float(int(t - max(5.0, round(t * 0.09))))


def _beat_at(b: dict[str, Any]) -> float | None:
    try:
        return float(b.get("at_s"))
    except (TypeError, ValueError):
        return None


def beats_fit(entry: dict[str, Any], seconds: float | None) -> bool:
    beats = [b for b in entry.get("payoff_beats") or [] if isinstance(b, dict)]
    times = [_beat_at(b) for b in beats]
    return len(beats) <= MAX_PAYOFF_BEATS and all(t is not None and 0 <= t <= last_beat_limit(seconds)
                                                     for t in times)


def fit_beats(entry: dict[str, Any], seconds: float | None) -> list[str]:
    """Re-time ``entry``'s payoff beats in place so they fit the target (free, deterministic; [] = already fit).
    More than :data:`MAX_PAYOFF_BEATS`: the first (opening) and the last (hook) stay; of the middle ones a beat whose
    type repeats another is dropped first, then the latest middle ones (kept in ``beats_cut_for_runtime`` so the
    writer can fold them into a line or skip them).  The kept beats are spread evenly from the first beat's time
    (<= 3 s stays) to :func:`last_beat_limit`."""
    import episode_length as _el  # noqa: PLC0415
    t = _el.valid_target(seconds) or _el.DEFAULT_TARGET_SECONDS
    beats = [b for b in entry.get("payoff_beats") or [] if isinstance(b, dict)]
    if not beats or beats_fit(entry, t):
        if beats:
            entry["timed_for_seconds"] = t
        return []
    beats.sort(key=lambda b: _beat_at(b) if _beat_at(b) is not None else 1e9)
    notes: list[str] = []
    cut: list[dict[str, Any]] = []
    while len(beats) > MAX_PAYOFF_BEATS:
        middle = list(range(1, len(beats) - 1))
        types = [str(b.get("type") or "").upper() for b in beats]
        dup = [i for i in middle if types.count(types[i]) > 1]
        i = dup[-1] if dup else middle[-1]
        cut.append(beats.pop(i))
    first = _beat_at(beats[0])
    start = min(first if first is not None and first >= 0 else 3.0, 3.0) if len(beats) > 1 else 3.0
    end = last_beat_limit(t)
    if len(beats) == 1:
        beats[0]["at_s"] = int(min(max(first or 3.0, 0.0), end))
    else:
        step = (end - start) / (len(beats) - 1)
        for k, b in enumerate(beats):
            b["at_s"] = int(round(start + k * step))
    entry["payoff_beats"] = beats
    if cut:
        entry["beats_cut_for_runtime"] = [{k: b.get(k) for k in ("type", "beat")} for b in cut] + [
            b for b in entry.get("beats_cut_for_runtime") or [] if isinstance(b, dict)]
        notes.append(f"BEATS_CUT:{_episode(entry.get('episode'))}:{len(cut)}")
    entry["timed_for_seconds"] = t
    notes.append(f"BEATS_RETIMED:{_episode(entry.get('episode'))}:{t:g}s")
    return notes


def screenplay_written(ep: str) -> bool:
    """True when EP already has a screenplay in the scripts dir (its plan entry is history: never re-timed)."""
    try:
        engine, _ = roots()
        return bool(_read(scripts_dir(engine) / f"{_episode(ep)}_SCREENPLAY.md").strip())
    except Exception:  # noqa: BLE001
        return False


def retime_plan(runtime: Path, ep: str, seconds: float | None = None, *, write: bool = True) -> dict[str, Any]:
    """PLAN_RETIME_V1: re-time the payoff beats of every planned episode from EP on that has no screenplay yet to the
    current target (no LLM, 0 credits).  The episode target changed after the plan was built (110 s -> 90 s) or the
    plan ignored its own limits.  Returns {status, episodes: {EP: [at_s...]}, notes}; writes the plan (old copy in
    planner/history) only when something changed."""
    plan = load_plan(Path(runtime))
    if not plan:
        return {"status": "NO_PLAN", "episodes": {}, "notes": []}
    t = seconds if seconds is not None else planner_target(Path(runtime), ep)
    notes: list[str] = []
    timings: dict[str, list[Any]] = {}
    for e in plan.get("episodes") or []:
        if not isinstance(e, dict):
            continue
        k = _episode(e.get("episode"))
        if not k or ep_num(k) < ep_num(ep) or screenplay_written(k):
            continue
        notes += fit_beats(e, t)
        timings[k] = [b.get("at_s") for b in e.get("payoff_beats") or [] if isinstance(b, dict)]
    changed = any(n.startswith("BEATS_") for n in notes)
    if changed and write:
        d = planner_dir(Path(runtime)) / "history"
        d.mkdir(parents=True, exist_ok=True)
        old = load_plan(Path(runtime))
        stamp = re.sub(r"\D", "", _now())[:14]
        _write_json(d / f"ADAPTATION_PLAN.{stamp}.pre_retime.json", old)
        plan["retimed"] = {"at": _now(), "from_episode": ep, "seconds": t, "notes": notes[:40]}
        _write_json(plan_path(Path(runtime)), plan)
        plan_md_path(Path(runtime)).write_text(plan_markdown(plan), encoding="utf-8")
        _status_note(Path(runtime), f"{ep} 起的改编大纲按 {t:g} 秒重排节拍（免费，不调模型）：" +
                     "；".join(f"{k} {v}" for k, v in list(timings.items())[:6]))
    return {"status": "RETIMED" if changed else "FITS", "seconds": t, "episodes": timings, "notes": notes}


def planner_user(engine: Path, runtime: Path, ep: str, plan: dict[str, Any], window: dict[str, Any],
                 n: int) -> str:
    _, _, meta = source_work(runtime)
    work = str(meta.get("work") or meta.get("title") or "")
    out = [f"# 改编规划材料：《{work}》 从 {ep} 起的 {n} 集" if work else f"# 改编规划材料：从 {ep} 起的 {n} 集", ""]
    try:
        import roan_series_source as _rs  # noqa: PLC0415 -- a scriptless ROAN series: its bible (SELL-DRAMA-2)
        bible = _rs.planner_section(runtime)
    except Exception:  # noqa: BLE001
        bible = ""
    if bible:
        out += [bible, ""]
    if series_language(runtime).startswith("en"):
        out += [EN_MARKET_NOTE, ""]
    elif series_language(runtime).startswith("es"):
        out += [ES_MARKET_NOTE, ""]
    out += ["## 一、系列正典（不能矛盾）", series_bible(engine, runtime, ep, plan), ""]
    out += ["## 二、全书梗概（每章一段；只用来知道故事往哪走、哪些高潮可以提前、哪里可以埋伏笔）",
            synopsis_text(runtime, focus_from=int(window.get("start") or 1)), ""]
    out += [f"## 三、本轮素材窗口：原著第 {window.get('start')}–{window.get('end')} 章原文（约 {window.get('chars')} 字；"
            f"之后还有 {window.get('remaining_after')} 章）", ""]
    for num, title, text in window.get("chapters") or []:
        out += [f"### 第 {num} 章 {title}", text.strip(), ""]
    return "\n".join(out) + "\n"


PLAN_ACK = "材料已读完。我会直接在下一条回复的正文里输出完整的改编大纲 JSON。"
PLAN_GO = ("现在输出改编大纲：回复正文只有一个 JSON 对象，第一个字符是 `{`，最后一个字符是 `}`；"
           "思考里只做简短规划，不要在思考里起草全文，不要输出别的解释。")


# ------------------------------------------------------------------------------------------------ validation
def validate_plan(data: dict[str, Any] | None, first: str, n: int, chapters_known: set[int]) -> list[str]:
    """Problems that make the plan unusable ([] = usable).  Soft issues are fixed in :func:`normalise_plan`."""
    if not isinstance(data, dict):
        return ["NOT_JSON"]
    eps = data.get("episodes")
    if not isinstance(eps, list) or not eps:
        return ["NO_EPISODES"]
    errors = []
    start = ep_num(first)
    for i, e in enumerate(eps[:n]):
        if not isinstance(e, dict):
            errors.append(f"ENTRY_NOT_OBJECT:{i}")
            continue
        want = ep_id(start + i, _width(first))
        if _episode(e.get("episode")) != want:
            errors.append(f"EPISODE_ID:{e.get('episode')}!={want}")
        for k in ("core_conflict", "cliffhanger"):
            if not e.get(k):
                errors.append(f"MISSING:{want}:{k}")
    if len(eps) < max(1, n // 2):
        errors.append(f"TOO_FEW_EPISODES:{len(eps)}<{n}")
    unknown = sorted({c for e in eps if isinstance(e, dict) for c in entry_chapters(e)} - chapters_known)
    if chapters_known and unknown:
        errors.append(f"UNKNOWN_CHAPTERS:{unknown[:8]}")
    return errors


def normalise_plan(data: dict[str, Any], first: str, n: int, seconds: float | None = None
                   ) -> tuple[dict[str, Any], list[str]]:
    """Clamp the soft fields (patterns / beat types / timing) and list what was off (advisories, never blocking)."""
    import episode_length as _el  # noqa: PLC0415
    notes: list[str] = []
    end = _el.valid_target(seconds) or _el.DEFAULT_TARGET_SECONDS
    eps = [e for e in data.get("episodes") or [] if isinstance(e, dict)][:n]
    for e in eps:
        ep = _episode(e.get("episode"))
        notes += fit_beats(e, end)
        beats = [b for b in e.get("payoff_beats") or [] if isinstance(b, dict)]
        for b in beats:
            if str(b.get("type") or "").upper() not in BEAT_TYPES:
                notes.append(f"BEAT_TYPE_UNKNOWN:{ep}:{b.get('type')}")
        times = sorted(float(b.get("at_s") or 0) for b in beats if isinstance(b.get("at_s"), (int, float)))
        gaps = [b - a for a, b in zip([0.0] + times, times + [end])]
        if len(beats) < 3:
            notes.append(f"FEW_PAYOFFS:{ep}:{len(beats)}")
        if gaps and max(gaps) > 35:
            notes.append(f"PAYOFF_GAP:{ep}:{max(gaps):.0f}s")
        e["patterns"] = [p for p in (str(x).upper() for x in e.get("patterns") or []) if p in PATTERNS]
        if not entry_chapters(e):
            notes.append(f"NO_SOURCE_CHAPTERS:{ep}")
    data["episodes"] = eps
    notes += safety_check(data)
    return data, notes


def declared_cast(data: dict[str, Any]) -> list[dict[str, Any]]:
    """The plan's own ``cast_ages`` as cast rows, teens aged up (owner rule: every character is an adult)."""
    out = []
    for row in (data or {}).get("cast_ages") or []:
        if not isinstance(row, dict) or not str(row.get("who") or "").strip():
            continue
        age = str(row.get("on_screen_age") or row.get("source_age") or "").strip()
        status = age_safety.classify(age)
        if status == age_safety.AGED_UP:
            row["on_screen_age"] = age_safety.aged_up_text(age)
        who = str(row["who"]).strip()
        out.append({"id": who, "name": who, "names": [who], "age": age, "status": status,
                    "on_screen": age_safety.aged_up_text(age)})
    return out


def safety_check(data: dict[str, Any], cast: list[dict[str, Any]] | None = None) -> list[str]:
    """Owner content rules (焚骨宴 E06 2026-12-06, 「抬通房」 on a 15-17 heroine): every entry that pairs a child (or a
    minor-age phrase) with a romance / sexual / concubine / marriage beat gets ``safety_flags`` -- the writer is told
    to rework that beat into a non-sexual conflict and flag the deviation (the next episode replans).  Advisory, never
    blocking.  Returns the advisories."""
    notes: list[str] = []
    try:
        if cast is None:
            engine, _ = roots()
            cast = age_safety.series_cast(scripts_dir(engine), 10 ** 6)
        rows = list(cast or []) + declared_cast(data)
        for e in data.get("episodes") or []:
            if not isinstance(e, dict):
                continue
            flags = age_safety.plan_entry_flags(e, rows)
            if flags:
                e["safety_flags"] = flags[:6]
                notes.append(f"MINOR_SAFETY:{_episode(e.get('episode'))}:{'；'.join(flags[:3])}")
            else:
                e.pop("safety_flags", None)
    except Exception:  # noqa: BLE001 -- a check never breaks planning
        return notes
    return notes


# ------------------------------------------------------------------------------------------------ rendering
def entry_markdown(e: dict[str, Any]) -> str:
    hook = e.get("opening_hook") if isinstance(e.get("opening_hook"), dict) else {}
    cl = e.get("cliffhanger") if isinstance(e.get("cliffhanger"), dict) else {}
    src = e.get("source") if isinstance(e.get("source"), dict) else {}
    L = [f"### {e.get('episode')}《{e.get('title', '')}》",
         f"- 核心冲突：{e.get('core_conflict', '')}",
         f"- 主角目标：{e.get('protagonist_goal', '')}",
         f"- MAIN：{e.get('main_event', '')}" + (f"；SECONDARY：{e['secondary_event']}" if e.get("secondary_event")
                                                 else ""),
         "- 反转：" + "；".join(str(r) for r in e.get("reversals") or [])]
    beats = [b for b in e.get("payoff_beats") or [] if isinstance(b, dict)]
    if beats:
        L.append("- 爽点：" + "；".join(f"~{b.get('at_s')}s {b.get('type')} {b.get('beat')}" for b in beats))
    cut = [b for b in e.get("beats_cut_for_runtime") or [] if isinstance(b, dict)]
    if cut:
        L.append("- 为片长并掉的节拍（不单独成拍：压进相邻一拍里一笔带过——一个画面或半句台词；它带出的道具、线索去向照留）：" + "；".join(
            f"{b.get('type')} {b.get('beat')}" for b in cut))
    L.append(f"- 开场：3 秒 {hook.get('at_3s', '')}｜10 秒 {hook.get('at_10s', '')}"
             + (f"｜接上集：{hook['pays_off_previous']}" if hook.get("pays_off_previous") else ""))
    L.append(f"- 结尾钩子：{cl.get('image', '')}（{cl.get('open_question', '')}）")
    if e.get("next_opening"):
        L.append(f"- 下一集开头兑现：{e['next_opening']}")
    if e.get("patterns"):
        L.append("- 模式：" + " / ".join(e["patterns"]))
    L.append(f"- 原著素材：第 {entry_chapters(e)} 章；" + "；".join(str(x) for x in src.get("events_used") or []))
    if src.get("compressed_chapters"):
        L.append(f"- 压掉/跳过：第 {_ints(src.get('compressed_chapters'))} 章")
    if e.get("inventions"):
        L.append("- 发明：" + "；".join(str(x) for x in e["inventions"]))
    if e.get("canon_changes"):
        L.append("- 正典变化：" + "；".join(str(x) for x in e["canon_changes"]))
    if e.get("safety_flags"):
        L.append("- ⚠ 内容规则：本条把孩子和恋爱/性/通房/婚配类节拍放在一起（" + "；".join(str(f) for f in e["safety_flags"])
                 + "）。写剧本时把这一拍改成非性的冲突（权力、钱、诬告、差事、把柄），并在 OUTLINE 写 `plan_deviation:`。")
    voices = [v for v in e.get("voice_notes") or [] if isinstance(v, dict) and v.get("who")]
    if voices:  # owner 2026-12-04: each speaker's voice persona -> SERIES_CARD voice_persona, the line's 声=
        L.append("- 人物声音：" + "；".join(f"{v.get('who')}：{v.get('persona', '')}"
                                          + (f"（{v['moment']}）" if v.get("moment") else "") for v in voices))
    return "\n".join(L)


def plan_markdown(plan: dict[str, Any]) -> str:
    L = [f"# 改编大纲（{plan.get('work', '')}）",
         f"生成：{plan.get('built_at')} · 起始 {plan.get('built_for_episode')} · 模型 {plan.get('model')} · "
         f"素材窗口第 {plan.get('window', {}).get('start')}–{plan.get('window', {}).get('end')} 章 · "
         f"{plan.get('credits', 0)} 积分", ""]
    if plan.get("arc"):
        L += ["## 走向", str(plan["arc"]), ""]
    for key, title in (("pulled_forward", "提前的高潮"), ("skipped", "跳过/压缩"), ("assumptions", "前提")):
        if plan.get(key):
            L += [f"## {title}"] + [f"- {x}" for x in plan[key]] + [""]
    if plan.get("foreshadowing"):
        L += ["## 伏笔"] + [f"- {f.get('plant')}→{f.get('payoff')}：{f.get('what')}" for f in plan["foreshadowing"]
                           if isinstance(f, dict)] + [""]
    L.append("## 分集")
    for e in sorted(plan_entries(plan).values(), key=lambda x: ep_num(_episode(x.get("episode")))):
        L += [entry_markdown(e), ""]
    return "\n".join(L) + "\n"


# ------------------------------------------------------------------------------------------------ build
def credits_opus(usage: dict[str, Any], ttl: str) -> float:
    import opus_screenplay_writer as ow  # noqa: PLC0415
    return ow.credits(usage, ttl)


def window_budget_chars(fixed_text: str, max_tokens: int, cap: float, ttl: str) -> int:
    """The largest source window (chars) whose worst-case Opus call (material write + full output) fits ``cap``."""
    import opus_screenplay_writer as ow  # noqa: PLC0415
    write = ow.PRICES["cache_write_1h" if ttl == "1h" else "cache_write_5m"]
    left = cap * 0.92 - max_tokens * ow.PRICES["output"] / 1e6 - ow.estimate_tokens(fixed_text) * write / 1e6
    tokens_per_char = 3 / 2.6  # CJK: 3 bytes a char, estimate_tokens = bytes / 2.6
    return max(0, int(left * 1e6 / write / tokens_per_char))


def needs_rebuild(runtime: Path, ep: str, plan: dict[str, Any] | None = None) -> str:
    """'' when the plan covers ``ep`` well enough, else the reason to (re)plan from ``ep``."""
    plan = load_plan(runtime) if plan is None else plan
    if not plan:
        return "NO_PLAN"
    entries = plan_entries(plan)
    if ep not in entries:
        return "EPISODE_NOT_PLANNED"
    for row in reversed(_read(deviation_path(runtime)).splitlines()):
        try:
            dev = json.loads(row)
        except ValueError:
            continue
        newer = (float(dev.get("ts") or 0) > float(plan.get("built_ts") or 0) if dev.get("ts") and
                 plan.get("built_ts") else str(dev.get("at") or "") > str(plan.get("built_at") or ""))
        if newer and ep_num(dev.get("episode")) < ep_num(ep):
            return f"DEVIATION:{dev.get('episode')}"
        break
    work_dir, _, _ = source_work(runtime)
    if work_dir is not None and plan.get("work") and plan.get("work") != work_dir.name:
        return "WORK_CHANGED"
    if plan.get("age_safety") != age_safety.VERSION:
        # a plan built before the adults-only rule: replan when a beat still to shoot pairs a child with romance
        try:
            engine, _ = roots()
            cast = age_safety.series_cast(scripts_dir(engine), ep_num(ep))
            for k, e in sorted(entries.items(), key=lambda kv: ep_num(kv[0])):
                if ep_num(k) >= ep_num(ep) and age_safety.plan_entry_flags(e, cast + declared_cast(plan)):
                    return f"MINOR_SAFETY:{k}"
        except Exception:  # noqa: BLE001
            pass
    left = sum(1 for e in entries if ep_num(e) >= ep_num(ep))
    if plan.get("series_complete") and entries and max(ep_num(e) for e in entries) >= int(
            plan.get("series_episodes") or 0):
        return ""  # a generated ROAN series: every episode up to the finale is planned (SELL-DRAMA-2)
    if left <= int(setting("replan_when_left", int)):
        return f"PLAN_RUNNING_OUT:{left}"
    return ""


def build_plan(ep: str, *, engine: Path | None = None, runtime: Path | None = None, reason: str = "",
               post: Post = http_post, sleep: Callable[[float], None] = time.sleep,
               opus_post: Callable[..., dict[str, Any]] | None = None) -> dict[str, Any]:
    """Synopsis (incremental) -> window -> Opus plan (Codex model on failure) -> ADAPTATION_PLAN.{json,md}."""
    eng, rt = roots()
    engine, runtime = Path(engine or eng), Path(runtime or rt)
    import opus_screenplay_writer as ow  # noqa: PLC0415
    d = planner_dir(runtime)
    d.mkdir(parents=True, exist_ok=True)
    key = api_key(engine, runtime)
    if not key:
        return {"status": "FAILED", "reason": "HOPSAPI_API_KEY_MISSING", "exit": EXIT_FAILED}
    if roan_generated(runtime) and source_work(runtime)[1] is None:
        # SELL-DRAMA-2: a scriptless ROAN order -- the series bible + every episode's outline become the source and
        # the whole plan in one Opus call (roan_series_source.generate); later replans run the normal path below
        import roan_series_source as _rs  # noqa: PLC0415
        return _rs.generate(engine, runtime, ep, post=post, opus_post=opus_post, sleep=sleep)
    old = load_plan(runtime)
    probe = source_window(runtime, ep, old, max_chars=1)
    syn = build_synopsis(runtime, ep, engine=engine, key=key, post=post, sleep=sleep,
                         priority_from=int(probe.get("start") or 1))
    n = int(setting("plan_episodes", int))
    max_tokens, cap = int(setting("max_tokens", int)), float(setting("credit_cap", float))
    ttl, effort = str(setting("cache_ttl")), str(setting("effort"))
    seconds = planner_target(runtime, ep)
    system = planner_system(n, ep, seconds)
    fixed = system + series_bible(engine, runtime, ep, old) + synopsis_text(runtime, focus_from=int(
        probe.get("start") or 1))
    budget_chars = window_budget_chars(fixed, max_tokens, cap, ttl)
    max_chars = min(int(setting("window_max_chars", int)), budget_chars)
    window = source_window(runtime, ep, old, max_chars=max(max_chars, 4000))
    if not window.get("chapters"):
        return {"status": "SOURCE_DONE", "reason": "NO_UNCONSUMED_CHAPTERS", "exit": EXIT_DONE,
                "synopsis": syn}
    if window["chars"] < int(setting("window_min_chars", int)) and window.get("remaining_after"):
        pass  # the budget allowed less than the minimum: plan on what fits (recorded below)
    user = planner_user(engine, runtime, ep, old, window, n)
    _, folder, meta = source_work(runtime)
    known = {c for c, _ in chapter_files(folder)} if folder else set()
    (d / "request_system.txt").write_text(system, encoding="utf-8")
    (d / "request_user.txt").write_text(user, encoding="utf-8")
    attempts: list[dict[str, Any]] = []
    credits_total = float(syn.get("credits") or 0)
    data: dict[str, Any] | None = None
    model_used = ""
    # 1) Opus: material turn (cached) + ack + "now output"; one retry on an unusable answer
    messages = [ow.cached_user(user, ttl), {"role": "assistant", "content": [{"type": "text", "text": PLAN_ACK}]},
                {"role": "user", "content": [{"type": "text", "text": PLAN_GO}]}]
    opus_spent = 0.0
    for attempt in (1, 2):
        worst = ow.worst_case_credits(ow.estimate_tokens(system + user) if attempt == 1 else 300,
                                      0 if attempt == 1 else ow.estimate_tokens(system + user), max_tokens, ttl)
        if opus_spent + worst > cap:
            attempts.append({"model": PLANNER_MODEL, "attempt": attempt, "reason": f"BUDGET:{opus_spent}+{worst}>{cap}"})
            break
        body = ow.request_body(system, messages, max_tokens=max_tokens, effort=effort, ttl=ttl)
        try:
            resp = ow.call(body, key, post=opus_post or ow.http_post, sleep=sleep)
        except ow.WriterCallError as exc:
            attempts.append({"model": PLANNER_MODEL, "attempt": attempt, "reason": f"HTTP:{str(exc)[:200]}"})
            break
        usage = resp.get("usage") or {}
        cost = credits_opus(usage, ttl)
        opus_spent += cost
        credits_total += cost
        record_spend(runtime, ep, PLANNER_MODEL, cost, usage, "adaptation_planner.plan")
        text = ow.response_text(resp)
        (d / f"response_opus{'' if attempt == 1 else attempt}.txt").write_text(text, encoding="utf-8")
        parsed = parse_json_object(text)
        errors = validate_plan(parsed, ep, n, known) if resp.get("stop_reason") == "end_turn" else \
            [f"STOP_REASON:{resp.get('stop_reason')}"]
        attempts.append({"model": PLANNER_MODEL, "attempt": attempt, "credits": round(cost, 4),
                         "usage": {k: v for k, v in usage.items() if isinstance(v, (int, float))},
                         "errors": errors[:6]})
        if not errors:
            data, model_used = parsed, PLANNER_MODEL
            break
        said = (text or "").strip()[:120] or "（空）"
        messages = [ow.cached_user(user, ttl), {"role": "assistant", "content": [{"type": "text", "text": said}]},
                    {"role": "user", "content": [{"type": "text", "text":
                        f"上一条回复不可用（{'；'.join(errors[:3])}）。" + PLAN_GO}]}]
        if resp.get("stop_reason") == "max_tokens":
            max_tokens = min(int(max_tokens * 1.4), 48000)
    # 2) the Codex model on failure (gpt-6.1-sol over chat completions; cheap, no thinking budget to manage)
    if data is None:
        for attempt in (1, 2):
            text, row = chat(FALLBACK_MODEL, system, user + "\n\n" + PLAN_GO, key, max_tokens=32000, post=post,
                             sleep=sleep)
            cost = float(row.get("credits") or 0)
            credits_total += cost
            if cost:
                record_spend(runtime, ep, FALLBACK_MODEL, cost, {k: row[k] for k in ("prompt_tokens",
                             "completion_tokens") if k in row}, "adaptation_planner.plan_fallback")
            parsed = parse_json_object(text or "")
            errors = validate_plan(parsed, ep, n, known) if text is not None else [f"HTTP_{row.get('http_status')}"]
            (d / f"response_fallback{'' if attempt == 1 else attempt}.txt").write_text(text or "", encoding="utf-8")
            attempts.append({**{k: v for k, v in row.items() if k != "error"}, "attempt": attempt,
                             "errors": errors[:6]})
            if not errors:
                data, model_used = parsed, FALLBACK_MODEL
                break
    state = {"episode": ep, "reason": reason, "attempts": attempts, "credits": round(credits_total, 4),
             "synopsis": {k: syn.get(k) for k in ("status", "summarised", "credits", "chapters")},
             "window": {k: window.get(k) for k in ("start", "end", "chars", "remaining_after")},
             "finished_at": _now()}
    if data is None:
        _write_json(d / "last_build.json", {**state, "status": "FAILED"})
        _status_note(runtime, f"{ep} 改编大纲失败（Opus 与 {FALLBACK_MODEL} 都不可用），本集照旧按章节派单")
        return {"status": "FAILED", "reason": "PLANNER_UNUSABLE", "exit": EXIT_FAILED, **state}
    data, notes = normalise_plan(data, ep, n, seconds)
    keep = [e for k, e in plan_entries(old).items() if ep_num(k) < ep_num(ep)]
    plan = {"schema": SCHEMA, "work": (work_dir_name(runtime)), "author": str(meta.get("author") or ""),
            "built_at": _now(), "built_ts": time.time(), "built_for_episode": ep, "reason": reason, "model": model_used,
            "credits": round(credits_total, 2), "age_safety": age_safety.VERSION,
            "window": {"start": window["start"], "end": window["end"], "chars": window["chars"],
                       "chapters": [c for c, _, _ in window["chapters"]]},
            **{k: data.get(k) for k in ("arc", "pulled_forward", "skipped", "foreshadowing", "assumptions",
                                        "consumed_chapters", "cast_ages") if data.get(k) is not None},
            "advisories": notes,
            "episodes": sorted(keep, key=lambda e: ep_num(_episode(e.get("episode")))) + data["episodes"]}
    if old:
        hist = d / "history"
        hist.mkdir(parents=True, exist_ok=True)
        stamp = re.sub(r"\D", "", str(old.get("built_at") or _now()))[:14]
        _write_json(hist / f"ADAPTATION_PLAN.{stamp}.json", old)
    _write_json(plan_path(runtime), plan)
    plan_md_path(runtime).write_text(plan_markdown(plan), encoding="utf-8")
    _write_json(d / "last_build.json", {**state, "status": "OK", "model": model_used, "advisories": notes})
    _status_note(runtime, f"{ep} 改编大纲完成（{model_used}，{len(data['episodes'])} 集，原著第 {window['start']}–"
                          f"{window['end']} 章，{credits_total:.1f} 积分）")
    return {"status": "OK", "exit": EXIT_OK, "model": model_used, "episodes": len(data["episodes"]),
            "plan": str(plan_path(runtime)), **state}


def work_dir_name(runtime: Path) -> str:
    work_dir, _, _ = source_work(runtime)
    return work_dir.name if work_dir is not None else ""


def _status_note(runtime: Path, line: str) -> None:
    try:
        import opus_screenplay_writer as ow  # noqa: PLC0415
        ow.status_note(runtime, line)
    except Exception:  # noqa: BLE001
        pass


# ------------------------------------------------------------------------------------------------ C. wiring helpers
def entry_for(runtime: Path, ep: str) -> dict[str, Any]:
    """EP's plan entry when the planner is on for this runtime, else {}.  Never raises."""
    try:
        if not planner_enabled(Path(runtime), ep)[0]:
            return {}
        e = plan_entries(load_plan(Path(runtime))).get(_episode(ep)) or {}
        if e:  # BEATS_FIT_TARGET_V1: the writer always gets beats that fit this episode's target
            e = json.loads(json.dumps(e))
            fit_beats(e, planner_target(Path(runtime), ep))
        return e
    except Exception:  # noqa: BLE001
        return {}


def writer_chapters(runtime: Path, ep: str, *, limit: int = 6) -> list[int]:
    """The chapters the writer gets for EP: the plan entry's source chapters (at most ``limit``), else []."""
    return entry_chapters(entry_for(runtime, ep))[:limit]


def writer_section(runtime: Path, ep: str, *, compact: bool = False) -> str:
    """The plan entry as the writer's dispatch section ('' without one).  ``compact`` (the Opus writer): the rules on
    how to use a plan and on ages are already in the screenwriter brief -- only this episode's facts."""
    e = entry_for(runtime, ep)
    if not e:
        return ""
    plan = load_plan(Path(runtime))
    nxt = plan_entries(plan).get(ep_id(ep_num(ep) + 1, _width(ep))) or {}
    L = ["## 本集改编大纲（系列级规划，线主 2026-12-03；照它的冲突、反转与结尾钩子写）",
         "本集不是「接着下一章往下改」：大纲已经决定了本集的核心冲突、反转、爽点与结尾钩子，并指定了用作素材的原著章节"
         "（可能跨章、可能来自后面的高潮、也可能是发明的对峙/交易/揭穿）。场内怎么演由你发挥，但**必须打到大纲的核心冲突、"
         "反转和结尾钩子**；原著的慢段落压成一笔带过。**素材这段没有冲突时**（温存、哄睡、独处、过渡、赶路），场内必须加一个外部压力："
         "对手出招、限时、威胁、第三方闯入或当众——不写两个人关起门谈条件的整集（线主「效果高于忠实」）。真的必须偏离大纲（比如大纲和正典矛盾）时，在 OUTLINE 的 yaml 里写一行 "
         "`plan_deviation: 偏离了什么、为什么`，引擎会从下一集起重做大纲。", "", entry_markdown(e)]
    if compact:
        L = ["## 本集改编大纲（核心冲突、反转、结尾钩子必须打到）", "", entry_markdown(e)]
    try:
        engine, _ = roots()
        ages = age_safety.ages_section(age_safety.series_cast(scripts_dir(engine), ep_num(ep)))
    except Exception:  # noqa: BLE001
        ages = ""
    L += ([""] if compact else ["", age_safety.RULE_ZH]) + ([ages.rstrip()] if ages else [])
    if nxt:
        L += ["", f"（下一集 {nxt.get('episode')} 计划：{nxt.get('core_conflict', '')}——本集结尾要能接到它。）"]
    if plan.get("arc"):
        L += ["", f"（本轮走向：{_cap(str(plan['arc']), 400)}）"]
    return "\n".join(L) + "\n"


def flag_deviation(runtime: Path, ep: str, reason: str, source: str = "codex") -> dict[str, Any]:
    row = {"at": _now(), "ts": time.time(), "episode": _episode(ep), "reason": str(reason or "")[:400],
           "source": source}
    path = deviation_path(runtime)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    _status_note(runtime, f"{ep} 偏离改编大纲：{row['reason'][:120]}（下一集起重做大纲）")
    return row


def deviation_from_outline(outline: str) -> str:
    m = re.search(r"(?m)^\s*plan_deviation\s*:\s*(.+?)\s*$", outline or "")
    if not m:
        return ""
    text = m.group(1).strip().strip("'\"")
    return "" if text.lower() in ("", "none", "null", "~", "-", "无", "否", "no") else text


def canon_texts(runtime: Path | None, scripts: Path | None) -> list[str]:
    """The series' own canon as text (S1 consistency checks): series card, registered cast / props / places, the
    outlines, the series plan and the whole-novel synopsis.  [] on a ROAN runtime (script-faithful).  Never raises."""
    out: list[str] = []
    try:
        if runtime is not None and roan_script_faithful(runtime):
            return []
        if scripts is not None and Path(scripts).is_dir():
            for pattern in ("SERIES_CARD.yaml", "E*_CAST_PROPS.yaml", "E*_OUTLINE.md"):
                for f in sorted(Path(scripts).glob(pattern))[-40:]:
                    out.append(_read(f))
        if runtime is not None:
            out.append(_read(plan_path(Path(runtime))))
            work_dir, _, _ = source_work(Path(runtime))
            if work_dir is not None:
                out.append(_read(synopsis_path(work_dir)))
    except Exception:  # noqa: BLE001
        return [t for t in out if t]
    return [t for t in out if t]


def coverage_position(runtime: Path) -> dict[str, Any]:
    """The plan's position for SOURCE_COVERAGE: {active, built_for, planned_episodes, next_unconsumed_chapter}."""
    plan = load_plan(Path(runtime))
    if not plan:
        return {"active": False}
    entries = plan_entries(plan)
    last_ep = max(entries, key=ep_num) if entries else ""
    nxt = ep_id(ep_num(last_ep) + 1, _width(last_ep)) if last_ep else ""
    try:
        used = set(consumed_chapters(Path(runtime), nxt, plan)) if nxt else set()
        _, folder, _ = source_work(Path(runtime))
        free = [c for c, _ in chapter_files(folder)] if folder else []
        after = next((c for c in free if c not in used), None)
    except Exception:  # noqa: BLE001
        after = None
    return {"active": True, "built_at": plan.get("built_at"), "built_for": plan.get("built_for_episode"),
            "planned_episodes": sorted(entries, key=ep_num), "window": plan.get("window"),
            "next_unconsumed_chapter_after_plan": after}


# ------------------------------------------------------------------------------------------------ detach / CLI
def state_path(runtime: Path) -> Path:
    return planner_dir(runtime) / "state.json"


def _alive(pid: Any) -> bool:
    try:
        import opus_screenplay_writer as ow  # noqa: PLC0415
        return ow._alive(pid)
    except Exception:  # noqa: BLE001
        return False


def ensure(ep: str, *, wait_s: float | None = None, force: bool = False,
           spawn: Callable[[list[str]], Any] | None = None) -> dict[str, Any]:
    _, runtime = roots()
    on, why = planner_enabled(runtime, ep)
    if not on:
        return {"status": "OFF", "reason": why, "exit": EXIT_OFF}
    reason = "FORCED" if force else needs_rebuild(runtime, ep)
    st = _read_json(state_path(runtime))
    running = st.get("status") == "RUNNING" and _alive(st.get("pid"))
    if not reason and not running:
        try:
            rt_row = retime_plan(runtime, ep)  # PLAN_RETIME_V1: the target changed since the plan was built (free)
        except Exception as exc:  # noqa: BLE001 -- a re-time never blocks the dispatch
            rt_row = {"status": "ERROR", "reason": f"{type(exc).__name__}:{str(exc)[:120]}"}
        return {"status": "PLAN_READY", "episode": ep, "plan": str(plan_path(runtime)), "exit": EXIT_OK,
                "retime": {k: rt_row.get(k) for k in ("status", "seconds", "episodes", "reason") if k in rt_row}}
    if not running:
        if st.get("episode") == ep and st.get("status") in ("FAILED", "SOURCE_DONE") and not force:
            return {**st, "exit": EXIT_FAILED if st["status"] == "FAILED" else EXIT_DONE}
        argv = [sys.executable, str(Path(__file__).resolve()), "_worker", "--episode", ep, "--reason", reason]
        planner_dir(runtime).mkdir(parents=True, exist_ok=True)
        if spawn is not None:
            pid = spawn(argv)
        else:
            with (planner_dir(runtime) / "worker.log").open("a", encoding="utf-8") as log:
                pid = subprocess.Popen(argv, stdout=log, stderr=log, stdin=subprocess.DEVNULL,  # noqa: S603
                                       start_new_session=True, cwd=str(HERE), env=dict(os.environ)).pid
        _write_json(state_path(runtime), {"status": "RUNNING", "pid": pid, "episode": ep, "reason": reason,
                                          "started_at": _now()})
    deadline = time.time() + max(0.0, float(setting("wait_s", float) if wait_s is None else wait_s))
    while True:
        st = _read_json(state_path(runtime))
        if st.get("status") != "RUNNING":
            code = {"OK": EXIT_OK, "SOURCE_DONE": EXIT_DONE}.get(st.get("status"), EXIT_FAILED)
            return {**st, "exit": code}
        if not _alive(st.get("pid")) and spawn is None:
            st.update(status="FAILED", reason="WORKER_DIED")
            _write_json(state_path(runtime), st)
            return {**st, "exit": EXIT_FAILED}
        if time.time() >= deadline:
            return {"status": "RUNNING", "episode": ep, "exit": EXIT_RUNNING}
        time.sleep(5)


def _worker(ep: str, reason: str) -> int:
    _, runtime = roots()
    try:
        out = build_plan(ep, reason=reason)
    except Exception as exc:  # noqa: BLE001 -- a crash is a loud failure, never a silent stall
        out = {"status": "FAILED", "reason": f"CRASH:{type(exc).__name__}:{str(exc)[:200]}", "exit": EXIT_FAILED}
    row = {"status": {"OK": "OK", "SOURCE_DONE": "SOURCE_DONE"}.get(out.get("status"), "FAILED"), "episode": ep,
           "reason": out.get("reason") or reason, "model": out.get("model"), "credits": out.get("credits"),
           "finished_at": _now(), "pid": os.getpid()}
    _write_json(state_path(runtime), row)
    print(json.dumps({k: v for k, v in out.items() if k not in ("attempts",)}, ensure_ascii=False))
    return int(out.get("exit") or 0)


NEXT = {EXIT_OK: "NEXT: DISPATCH_FROM_PLAN (adaptation_planner.py entry --episode <EP> goes into the dispatch; the "
                 "writer takes the plan's chapters)",
        EXIT_OFF: "NEXT: DISPATCH_AS_BEFORE (planner off for this runtime: next_chapter of the coverage)",
        EXIT_DONE: "NEXT: SOURCE_USED_UP (no unconsumed chapters: SERIES_DONE logic as before)",
        EXIT_FAILED: "NEXT: DISPATCH_AS_BEFORE (planning failed; next_chapter of the coverage)",
        EXIT_RUNNING: "NEXT: RUN_AGAIN (the planner is still running; the same command re-attaches, never pays twice)"}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("ensure", "entry", "flag", "synopsis", "status", "retime", "_worker"):
        p = sub.add_parser(name)
        p.add_argument("--episode", required=name not in ("status", "synopsis"), default="")
        p.add_argument("--wait", type=float, default=None)
        p.add_argument("--force", action="store_true")
        p.add_argument("--reason", default="")
        if name == "retime":
            p.add_argument("--seconds", type=float, default=None, help="target (default: the episode's own)")
            p.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    ep = _episode(a.episode)
    if a.episode and not ep:
        print(json.dumps({"status": "USAGE", "reason": "EPISODE_INVALID"}))
        return EXIT_USAGE
    _, runtime = roots()
    if a.cmd == "_worker":
        return _worker(ep, a.reason)
    if a.cmd == "status":
        on, why = planner_enabled(runtime, ep or None)
        plan = load_plan(runtime)
        print(json.dumps({"enabled": on, "why": why, "fidelity": fidelity_mode(runtime),
                          "state": _read_json(state_path(runtime)), "plan": coverage_position(runtime),
                          "needs_rebuild": needs_rebuild(runtime, ep, plan) if ep else None},
                         ensure_ascii=False, indent=1))
        return EXIT_OK
    if a.cmd == "entry":
        text = writer_section(runtime, ep)
        print(text or f"（{ep} 没有改编大纲条目）")
        return EXIT_OK if text else EXIT_EMPTY
    if a.cmd == "retime":
        out = retime_plan(runtime, ep, a.seconds, write=not a.dry_run) if planner_enabled(runtime, ep)[0] or a.force \
            else {"status": "OFF"}
        print(json.dumps(out, ensure_ascii=False))
        return EXIT_OK if out.get("status") in ("RETIMED", "FITS") else EXIT_EMPTY
    if a.cmd == "flag":
        print(json.dumps(flag_deviation(runtime, ep, a.reason or "unspecified"), ensure_ascii=False))
        return EXIT_OK
    if a.cmd == "synopsis":
        if not planner_enabled(runtime, ep or None)[0] and not a.force:
            print(json.dumps({"status": "OFF"}))
            return EXIT_OFF
        print(json.dumps(build_synopsis(runtime, ep or "E01"), ensure_ascii=False))
        return EXIT_OK
    out = ensure(ep, wait_s=a.wait, force=a.force)
    print(json.dumps({k: v for k, v in out.items() if k not in ("attempts", "pid")}, ensure_ascii=False))
    print(NEXT.get(int(out.get("exit") or 0), ""))
    return int(out.get("exit") or 0)


if __name__ == "__main__":
    raise SystemExit(main())
