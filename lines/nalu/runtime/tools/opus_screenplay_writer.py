#!/usr/bin/env python3
"""The screenplay writer on Claude Opus 5.5 via HopsAPI (owner 2026-12-02; SCREENPLAY_V1 series).

Owner decision after the 0899 E24 A/B (three blind judges ranked the Opus screenplay first, 8.6 vs 6.6 / 6.9): ONLY
the screenplay + shot-writing layer moves from gpt-6.1-sol (Codex) to ``claude-opus-5-5``.  Codex still orchestrates
the episode and runs everything else (dispatch, production brief, compile, English twins, S1-S8, reviews).  The
on-screen effect matters most: there is deliberately NO faithfulness-to-the-novel check here; inventions are fine as
long as they keep the series' own canon (series card, registered cast, the previous episode's ending).  With a series
adaptation plan (adaptation_planner.py, owner 2026-12-03) the episode's plan entry leads the material and its chapters
are the ones supplied; a ROAN customer script (series/ROAN_JOB.json) gets the script-faithful paragraph instead.

What the writer is told is docs/knowledge/screenwriter_brief/ (SCREENWRITER_BRIEF_V1, owner 2026-12-16): a short brief
for a screenwriter, never the engine's documents.  It replaced ~120k characters of them per write.

One write and up to three revisions per episode (owner 2026-12-02: every S1 writer revise round stays in the Opus
voice; Codex only on an error or the cap), all on one cached request prefix (system + user identical,
``cache_control`` with the 1 h TTL), with a hard output cap (``max_tokens``), a low adaptive-thinking effort (Opus 5.5
rejects ``budget_tokens``; effort is the only thinking control) and a per-episode credit cap over all calls:

    write   --episode E24 [--chapters 24,25]  the four writer files (SERIES_CARD.yaml, <EP>_OUTLINE.md,
                                              <EP>_SCREENPLAY.md, <EP>_CAST_PROPS.yaml) into the scripts dir; then the free S1 hard
                                              checks on the draft and, when one fails, ONE targeted fix on the
                                              cached prefix (FIRST_DRAFT_PRECHECK_V1, owner 2026-12-11)
    revise  --episode E24                     one revision per S1 round (SCRIPT_INTEGRITY_REVISE /
                                              SCRIPT_PACING_REVISE), at most ``max_revisions`` (3) per episode:
                                              only the changed scenes come back (SCENES_PATCH, cost review
                                              2026-12-03) and are spliced in, checked by the S1 compiler (no
                                              new error); a patch that does not splice is asked once more in
                                              full on the same cached prefix; other files replaced
    status  --episode E24                     the writer state as JSON

The paid call runs in a detached worker (``_worker``), so a shell timeout in the caller never kills it and never pays
twice: running ``write`` / ``revise`` again re-attaches to the running worker or prints its finished result.

Exit codes: 0 = the files are written by Opus (Codex continues: compile, English twins, S1); 10 = FALLBACK -- Codex
writes / revises itself (HTTP errors after retries, budget, malformed or truncated output, writer_model codex, the
episode's revisions used up: ``OPUS_REVISION_CAP``); 11 = still running after ``--wait`` seconds (run the same command again); 2 = usage error.
Every fallback is loud: ``<runtime>/series/STATUS.md`` gets a line and the state file the fleet status reads carries
it (``fleet_sync``).

Switch: ``qingshan.json`` ``project.writer_model`` = ``claude-opus-5-5`` | ``codex`` (env ``NALU_WRITER_MODEL``
overrides); default ``claude-opus-5-5`` for a BILI_V1 + SCREENPLAY_V1 series, ``codex`` otherwise.
Billing: every call is appended to the episode's LLM spend file as ``llm_writer`` (``llm_spend.record_call``), next to
``llm_codex`` / ``llm_review`` in the budget ledger and the fleet status.

The HopsAPI key is read from ``HOPSAPI_API_KEY`` (env, else ``$NALU_ENGINE_ROOT/.env``, else the line's
``credentials/llm_provider.json`` when it points at HopsAPI); it is never printed, logged or written anywhere.
"""
from __future__ import annotations

import argparse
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

SCHEMA = "nalu.opus_writer.v1"
MODEL = "claude-opus-5-5"
CODEX = "codex"
WRITER_MODELS = (MODEL, CODEX)
EXIT_OK, EXIT_USAGE, EXIT_FALLBACK, EXIT_RUNNING = 0, 2, 10, 11
FILES = ("SERIES_CARD.yaml", "{ep}_OUTLINE.md", "{ep}_SCREENPLAY.md", "{ep}_CAST_PROPS.yaml")


def close_open_fences(text: str) -> tuple[str, bool]:
    """FENCE_REPAIR_V1 (Mac line L03 E03, 2026-12-09): the writer's OUTLINE came back with its ```yaml fence never
    closed and the compiler silently ignored the whole outline (no plot events, ENDING_NOT_OPEN).  A markdown file
    with an odd number of ``` fence lines gets a closing fence at its end.  Returns (text, repaired)."""
    text = str(text or "")
    fences = [ln for ln in text.splitlines() if ln.strip().startswith("```")]
    if len(fences) % 2 == 0:
        return text, False
    return text.rstrip("\n") + "\n```\n", True
CATEGORY = "llm_writer"

#: HopsAPI credits per 1M tokens for claude-opus-5-5 (flex channel; 100 credits = 1 USD).  input / 5 min cache write /
#: output measured by two probes and the A/B bill (2026-12-02: 100 / 125 / 500); the cache read (0.1x) and the 1 h
#: cache write (2x) follow the provider's standard multipliers.
PRICES: dict[str, float] = {"input": 100.0, "cache_write_5m": 125.0, "cache_write_1h": 200.0, "cache_read": 10.0,
                            "output": 500.0}

DEFAULTS: dict[str, Any] = {
    "effort": "low",               # Opus 5.5: thinking cannot be disabled; low keeps it near 8-12k tokens
    "write_max_tokens": 40000,     # hard ceiling incl. thinking: ~18-20k of files + thinking
    "revise_max_tokens": 32000,    # the FLOOR of a revision's cap (revise_max_tokens(): sized to the script + thinking)
    "revise_thinking_tokens": 16000,  # thinking allowance of a revision (E05 2026-12-06: ~30k thinking -> max_tokens)
    "max_tokens_ceiling": 64000,   # no call asks for more output than this
    "cache_ttl": "1h",             # S1 runs between the two calls; the 5 min TTL expired in the A/B
    "credit_cap": 90.0,            # per episode, all calls together (write ~27 + three revisions ~12-20 each)
    "credit_hard_cap": 125.0,      # LAST_REVISE_OVER_SOFT_CAP_V1: a revision the soft cap refuses may still run up to
                                   # this (焚骨宴 E08: the Codex takeover of round 3 cost 27.8; a targeted Opus patch on
                                   # the cached prefix ~9-13) -- never the write, never past max_revisions
    "max_revisions": 3,            # Opus revisions per episode (every S1 writer revise round); then Codex
    "max_revisions_hard": 5,       # EXTRA_ROUNDS_UNDER_HARD_CAP_V1 (焚骨宴 E09: after 3 Opus rounds at 77.8 cr Codex took
                                   # S1 over, ~25 cr at 100-140K context): rounds 4-5 stay Opus targeted patches while
                                   # the spend leaves room for one under credit_hard_cap
    "retries": 2,                  # 3 attempts on 429 / 5xx / network
    "timeout_s": 1800,
    "wait_s": 1500,                # how long write/revise waits on the worker before exit 11
}
RETRY_SLEEP_S = (20, 60, 120)
#: the screenplay's own size at the 110 s calibration (owner 2026-12-02; 0899 E24 came out at 33 shots / 137.5 s
#: nominal); every cap scales linearly with the episode's target (EPISODE_90S_V1, owner 2026-12-11: default 90 s)
NOMINAL_SECONDS_MAX_AT_110 = 125.0
SHOTS_MAX_AT_110 = 28
SHOTS_TYPICAL_AT_110 = 22
DIALOGUE_LINES_MAX_AT_110 = 24
SILENT_SHOTS_MAX_AT_110 = 4

import revise_router as _rr  # noqa: E402 -- same directory (REVISE_ROUTER_V1)

try:
    import episode_length as _el  # noqa: E402 -- same directory
except ModuleNotFoundError:  # pragma: no cover
    sys.path.insert(0, str(HERE))
    import episode_length as _el  # type: ignore  # noqa: E402


def density_targets(target_seconds: Any) -> dict[str, Any]:
    """The hard size of the screenplay for a ``target_seconds`` cut, every number scaled from the 110 s calibration:
    nominal seconds, shots (and the typical low end), dialogue lines, silent shots and the scene range.  An unusable
    target is the engine default (90 s, EPISODE_90S_V1)."""
    target = _el.valid_target(target_seconds) or _el.DEFAULT_TARGET_SECONDS
    scale = target / _el.CALIBRATION_SECONDS
    lo, hi = _el.scenes_range(target)
    return {"target_seconds": round(target, 1), "nominal_seconds_max": round(NOMINAL_SECONDS_MAX_AT_110 * scale, 1),
            "shots_max": int(round(SHOTS_MAX_AT_110 * scale)),
            "shots_typical": max(1, int(round(SHOTS_TYPICAL_AT_110 * scale))),
            "dialogue_lines_max": max(1, int(round(DIALOGUE_LINES_MAX_AT_110 * scale))),
            "silent_shots_max": max(2, int(round(SILENT_SHOTS_MAX_AT_110 * scale))),
            "scenes_min": lo, "scenes_max": hi, "fast_pacing": _el.fast_pacing(target)}


#: ``target_seconds: 45`` / ``target_seconds：**60**`` in an episode's dispatch (ROAN orders, owner-commissioned short pieces)
DISPATCH_TARGET_RE = re.compile(r"target_seconds[`*\s:：=]*(\d+(?:\.\d+)?)")


def episode_target_seconds(runtime: Path, ep: str) -> float:
    """The cut length the writer sizes this episode for: this episode's production brief, else the ``target_seconds``
    its dispatch declares, else what the next episode after the previous brief gets (episode_length: ROAN order /
    series override / an explicit non-default order / the 90 s default), else the series default.  The episode's own
    brief is normally written only after the writer has run, so a short dispatch (ROAN 60 s order, a 45 s duel piece
    -- Mac line L02 2026-12-08) used to be written at the previous episode's 110 s."""
    briefs = Path(runtime) / "briefs"
    prev = prev_episode(ep)
    own = _el.valid_target(_read_json(briefs / f"{ep}_PRODUCTION_BRIEF.json").get("target_seconds"))
    if own is not None:
        return own
    dispatch = _read(briefs / f"{ep}_DISPATCH.md") or _read(Path(runtime) / "claude_code" / ep / "start_brief.md")
    m = DISPATCH_TARGET_RE.search(dispatch or "")
    declared = _el.valid_target(m.group(1)) if m else None
    if declared is not None:
        return declared
    if prev:
        previous = _el.valid_target(_read_json(briefs / f"{prev}_PRODUCTION_BRIEF.json").get("target_seconds"))
        if previous is not None:
            return _el.next_episode_target(runtime, previous)[0]
    return _el.default_target(runtime)


def episode_language(runtime: Path, ep: str) -> str:
    """The episode's dialogue language as user_prompt() states it: its brief, else the previous one's, else zh."""
    briefs, prev = Path(runtime) / "briefs", prev_episode(ep)
    brief = _read_json(briefs / f"{ep}_PRODUCTION_BRIEF.json") or (_read_json(briefs / f"{prev}_PRODUCTION_BRIEF.json")
                                                                    if prev else {})
    return str(brief.get("dialogue_language") or "zh")


def _clock(seconds: float) -> str:
    return f"{int(seconds) // 60} 分 {int(seconds) % 60} 秒" if seconds >= 60 else f"{seconds:g} 秒"


def length_clause(target: Any, *, faithful: bool = False) -> str:
    """The dispatch's length line; the episode's size itself is the last section of the brief (density_paragraph)."""
    dens = density_targets(target)
    t = dens["target_seconds"]
    if faithful:  # the customer's scenes and lines: nothing to count towards
        return f"- target_seconds: {t:g}（成片约 {_clock(t)}）；场次和台词照客户剧本。"
    return (f"- target_seconds: {t:g}（成片约 {_clock(t)}）；一集 {dens['scenes_min']}–{dens['scenes_max']} 场；"
            "句数和镜数上限见说明的「本集的尺寸」。")


#: how long a line runs, per dialogue language: (the rule of thumb, the typical line of a full-length cut)
LINE_PROFILE = {"en": ("约每秒 3 个词", "9–12 个词"), "es": ("约每秒 3 个词", "9–12 个词"),
                "ja": ("约每秒 6 个字", "18–22 字"), "ko": ("约每秒 5 个音节", "14–18 个音节")}
LINE_PROFILE_ZH = ("每 4 个字约 1 秒", "13–15 个字")


def density_paragraph(target: Any, language: str = "zh") -> str:
    """The last section of the brief: this episode's size, every number derived from its target (EPISODE_90S_V1)."""
    d = density_targets(target)
    t = d["target_seconds"]
    rate, line = LINE_PROFILE.get(str(language or "").strip().lower()[:2], LINE_PROFILE_ZH)
    lines_hi = max(1, d["dialogue_lines_max"] - 1)  # room for the shots an action line or a close-up takes for itself
    lines_lo = max(1, min(lines_hi, int(round(d["dialogue_lines_max"] * 0.85))))
    out = ["## 本集的尺寸", "",
           f"- 成片 {t:g} 秒（{t * 0.9:g}–{t * 1.1:g} 秒之间都行），{d['scenes_min']}–{d['scenes_max']} 场。",
           f"- 上限：台词 ≤{d['dialogue_lines_max']} 句；`（无声）` 镜 ≤{d['silent_shots_max']} 个；总镜数 ≤{d['shots_max']} 镜"
           f"；每镜至少按 4 秒算，合计 ≤{d['nominal_seconds_max']:g} 秒。",
           "- 镜数这样数：每句台词一镜，每个无声镜一镜，`@关键` 补的特写一镜；场尾单独的动作行、动到说话两人以外的人的动作行，也各占一镜。",
           "- 打斗拍不占无声镜的名额，两拍算一镜。",
           f"- 台词{rate}，无声镜约 3 秒。要写满 {t:g} 秒，大约是 {lines_lo}–{lines_hi} 句、平均 {line}，长短错开，再加两三个无声镜。"]
    if d["fast_pacing"]:
        out.append("- **快节奏**：第 5–8 秒内第一次出手；每 15–20 秒局面动一下（小的进退也算），大的爽点仍是每 20–30 秒一个；"
                   "能在一个地点演完就不换场。")
    return "\n".join(out)


def customer_size_paragraph(target: Any) -> str:
    """The last section of the brief for a customer's script: its lines are given, so the size is seconds and shots only."""
    d = density_targets(target)
    t = d["target_seconds"]
    return "\n".join([
        "## 本集的尺寸", "",
        f"- 成片 {t:g} 秒，连片尾卡在内，不超过；{t * 0.9:g} 秒以上都行。",
        f"- 台词和无声镜合起来 ≤{d['shots_max']} 行：每句台词约 3–4 秒，每个无声镜约 3 秒。台词是剧本给的，句数不由你定；剩下的时间照第一节用在动作和反应上。",
        f"- 行数不是画面数。连着几行同一处的戏用 `#同镜` 拍成一个画面：安静的戏全集约 {round(t / 7.5):g}–{round(t / 5.6):g} 个画面，冲突激烈的戏可以到 {d['shots_max']} 个。",
        "- 写完把每行的秒数加一遍。不够就把剧本里的动作拍得更全，不拖长哪一行；超了就把动作并进旁边的台词里。"])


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


def prev_episode(ep: str) -> str:
    m = re.fullmatch(r"E(\d+)", ep)
    if not m or int(m.group(1)) <= 1:
        return ""
    return f"E{int(m.group(1)) - 1:0{len(m.group(1))}d}"


# ------------------------------------------------------------------------------------------------ roots / config
def roots() -> tuple[Path, Path]:
    import nalu_paths  # noqa: PLC0415 -- same directory
    engine = Path(os.environ.get("NALU_ENGINE_ROOT") or nalu_paths.ENGINE_ROOT).expanduser()
    runtime = Path(os.environ.get("NALU_RUNTIME_ROOT") or nalu_paths.RUNTIME_ROOT).expanduser()
    return engine, runtime


def scripts_dir(engine: Path) -> Path:
    override = os.environ.get("NALU_WRITER_SCRIPTS_DIR")  # tests / maintainers' offline replays
    return Path(override) if override else Path(engine) / "workflow" / "claude_writer_agent" / "scripts"


def writer_dir(runtime: Path, ep: str) -> Path:
    return Path(runtime) / "claude_code" / ep / "opus_writer"


def setting(name: str, cast: Callable[[Any], Any] = str) -> Any:
    raw = os.environ.get(f"NALU_WRITER_{name.upper()}")
    if raw not in (None, ""):
        try:
            return cast(raw)
        except (TypeError, ValueError):
            pass
    return DEFAULTS[name]


def normalise_writer_model(value: Any) -> str | None:
    text = str(value or "").strip().lower().replace("_", "-").replace(".", "-")
    if text in ("claude-opus-5-5", "opus", "claude-opus", "claude", "opus-5-5"):
        return MODEL
    if text in ("codex", "gpt", "gpt-6-1-sol"):
        return CODEX
    return None


def writer_model(runtime: Path, ep: str | None = None) -> str:
    """env NALU_WRITER_MODEL > qingshan.json project.writer_model > claude-opus-5-5 for a BILI_V1 + SCREENPLAY_V1
    series, codex otherwise (Opus only writes SCREENPLAY_V1 files).  Never raises."""
    explicit = normalise_writer_model(os.environ.get("NALU_WRITER_MODEL"))
    if explicit:
        return explicit
    try:
        project = (_read_json(Path(runtime) / "qingshan.json").get("project") or {})
        explicit = normalise_writer_model(project.get("writer_model")) if isinstance(project, dict) else None
    except Exception:  # noqa: BLE001
        explicit = None
    try:
        import craft_profile as _cp  # noqa: PLC0415
        s = _cp.settings_runtime(ep, runtime_root=runtime)
        screenplay = s.get("craft_profile") == _cp.BILI_V1 and s.get("writer_format") == _cp.SCREENPLAY_V1
    except Exception:  # noqa: BLE001
        screenplay = False
    if not screenplay:
        return CODEX
    return explicit or MODEL


# ------------------------------------------------------------------------------------------------ credentials
def _dotenv_value(path: Path, name: str) -> str:
    for line in _read(path).splitlines():
        m = re.match(rf"^\s*(?:export\s+)?{re.escape(name)}\s*=\s*(.*)$", line)
        if m:
            value = m.group(1).strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
                value = value[1:-1]
            return value.strip()
    return ""


def api_key(engine: Path, runtime: Path) -> str:
    key = os.environ.get("HOPSAPI_API_KEY") or _dotenv_value(Path(engine) / ".env", "HOPSAPI_API_KEY")
    if key:
        return key
    provider = _read_json(Path(runtime) / "credentials" / "llm_provider.json")
    if "hopsapi" in str(provider.get("base_url") or "").lower():
        return str(provider.get("api_key") or "")
    return ""


def messages_url() -> str:
    base = (os.environ.get("HOPSAPI_BASE_URL") or "https://hopsapi.com/v1").rstrip("/")
    return base + "/messages" if base.endswith("/v1") else base + "/v1/messages"


# ------------------------------------------------------------------------------------------------ prompt assembly
def mood_ids(engine: Path) -> list[str]:
    data = _read_json(Path(engine) / "lines" / "nalu" / "runtime" / "configs" / "BGM_MOOD_PALETTE_V2.json")
    moods = data.get("moods")
    return list(moods) if isinstance(moods, dict) else []


#: SCREENWRITER_BRIEF_V1 (owner 2026-12-16): everything the screenwriter is told lives in this folder and is written for a
#: screenwriter.  Engineering matter (error codes, models, experiments, incidents, compiler internals) belongs in
#: SCREENPLAY_FORMAT_V1.md / WRITER_CONTRACT.md, which are not sent; tools/tests/test_screenwriter_brief.py holds the size.
BRIEF_DIR = ("docs", "knowledge", "screenwriter_brief")
#: between the part every episode shares and the part that depends on the episode: request_body() puts a cache breakpoint
#: here, so another episode written within the cache's hour re-reads the shared part
BRIEF_SPLIT = "\n\n# 本集\n\n"
_ADAPT = re.compile(r"<!-- ADAPT:BEGIN -->\n(.*?)\n<!-- ADAPT:END -->", re.S)
#: text that only holds when the writer makes up the story and the lines (rewrite the novel's wording, an exchange more when
#: the episode is short, at most three silent shots); a customer's script (``faithful``) is not sent it
_OWN = re.compile(r"<!-- OWN:BEGIN -->\n?.*?<!-- OWN:END -->\n?", re.S)


def brief_part(engine: Path, name: str, *, faithful: bool = False) -> str:
    """One file of the screenwriter brief as it is sent: its notes to maintainers (HTML comments) removed."""
    raw = _read(Path(engine).joinpath(*BRIEF_DIR, name))
    return re.sub(r"<!--.*?-->\n?", "", _OWN.sub("", raw) if faithful else raw, flags=re.S).strip()


def episode_aspect(ep: str) -> str:
    """The episode's frame aspect ('9:16' default / '16:9'; tools/frame_aspect, never raises)."""
    try:
        engine_tools = str(Path(__file__).resolve().parents[4] / "tools")
        if engine_tools not in sys.path:
            sys.path.append(engine_tools)
        import frame_aspect as _fa  # noqa: PLC0415
        return _fa.episode_aspect_ratio(ep)
    except Exception:  # noqa: BLE001
        return "9:16"


def system_prompt(engine: Path, aspect: str = "9:16", *, faithful: bool = False, target: Any = None,
                  language: str = "zh") -> str:
    """The screenwriter brief (SCREENWRITER_BRIEF_V1): what never changes first, then the parts this episode needs
    (language, landscape) and its size last.  ``faithful``: a ROAN customer script (series/ROAN_JOB.json) swaps the
    "the novel is material" paragraph for "the customer's script leads"."""
    engine = Path(engine)
    raw = _read(engine.joinpath(*BRIEF_DIR, "BRIEF.md"))
    if not raw.strip():
        raise FileNotFoundError("SCREENWRITER_BRIEF_MISSING:" + "/".join((*BRIEF_DIR, "BRIEF.md")))
    if faithful:
        raw = _OWN.sub("", _ADAPT.sub(lambda _m: brief_part(engine, "CUSTOMER_SCRIPT.md"), raw))
    core = re.sub(r"<!--.*?-->\n?", "", raw, flags=re.S).strip()
    core = core.replace("{moods}", "、".join(f"`{m}`" for m in mood_ids(engine)) or "`tension`")
    if aspect == "16:9":
        core = core.replace("一部真人短剧", "一部横屏（16:9）真人短剧", 1)
    else:
        core = core.replace("一部真人短剧", "一部竖屏真人短剧", 1)
    lang = str(language or "").strip().lower()[:2]
    tail = [brief_part(engine, "LANG_EN.md", faithful=faithful) if lang in ("en", "es") else "",
            brief_part(engine, "LANG_JA_KO.md") if lang in ("ja", "ko") else "",
            brief_part(engine, "LANDSCAPE.md") if aspect == "16:9" else "",
            customer_size_paragraph(target) if faithful else density_paragraph(target, lang)]
    return core + BRIEF_SPLIT + "\n\n".join(p for p in tail if p) + "\n"


def source_folder(runtime: Path, chapters: list[int]) -> tuple[Path | None, dict[str, Any]]:
    """The work's canonical reading folder holding the chapters (SOURCE_INDEX.json), and its index."""
    for index in sorted((Path(runtime) / "sources").glob("*/SOURCE_INDEX.json")):
        meta = _read_json(index)
        folder = index.parent / str(meta.get("canonical_reading_script") or "as_delivered").strip()
        if not folder.is_dir():
            folder = index.parent
        if any((folder / f"ch{c:04d}.md").is_file() for c in chapters):
            return folder, {**meta, "_work_dir": str(index.parent)}
    return None, {}


def customer_chapters(runtime: Path, ep: str) -> list[int]:
    """The source file that holds this episode of a customer's script: chapter N when the intake split the script at its
    own episode headings, else the first one (the whole script in one file)."""
    n = int(re.sub(r"\D", "", str(ep)) or 1)
    return [n] if source_folder(runtime, [n])[0] is not None else [1]


#: a customer's script up to this size is sent whole (its cast notes, outline and adaptation notes sit outside the episodes)
CUSTOMER_SCRIPT_CHARS = 30000
CUSTOMER_FRONT_CHARS = 3000


def customer_script_text(files: list[tuple[int, Path]]) -> str:
    """What the writer reads of a customer's script: the whole delivered file when it fits, else its opening notes and
    this episode's own part."""
    part = "\n\n".join(_read(f) for _, f in files)
    whole = _read(files[0][1].parent.parent / "delivered" / "script.txt") if files else ""
    if not whole.strip():
        return part
    if len(whole) <= CUSTOMER_SCRIPT_CHARS:
        return whole
    return part if len(part) >= len(whole) * 0.9 else whole[:CUSTOMER_FRONT_CHARS].rstrip() + "\n…\n\n" + part


def _faithful(runtime: Path) -> bool:
    """This runtime films a customer's script (adaptation_planner.fidelity_mode).  Never raises."""
    ap = _planner()
    try:
        return bool(ap is not None and ap.fidelity_mode(runtime) == ap.SCRIPT_FAITHFUL)
    except Exception:  # noqa: BLE001
        return False


def _planner() -> Any:
    try:
        import adaptation_planner as _ap  # noqa: PLC0415 -- same directory
        return _ap
    except Exception:  # noqa: BLE001
        return None


def default_chapters(runtime: Path, dispatch: str, ep: str | None = None) -> list[int]:
    """The episode's chapters in the series adaptation plan (owner 2026-12-03) when there is one; else next_chapter
    of SOURCE_COVERAGE (and the one after), else the first chapter number the dispatch names."""
    ap = _planner()
    if ap is not None and ep:
        planned = ap.writer_chapters(Path(runtime), ep)
        if planned:
            return planned
    try:
        import script_pacing_check as spc  # noqa: PLC0415
        nxt = spc.coverage(Path(runtime)).get("next_chapter")
    except Exception:  # noqa: BLE001
        nxt = None
    if not nxt:
        m = re.search(r"next_chapter\D{0,6}(\d+)|第\s*(\d+)\s*章|ch(\d{3,4})", dispatch or "")
        nxt = int(next(g for g in m.groups() if g)) if m else 1
    return [int(nxt), int(nxt) + 1]


#: Codex-oriented material in the writer's inputs (0899 E26, 2026-12-03: three first attempts in a row answered only
#: "[26]" after a long think, while the user message told the writer -- who has no tools -- to open the S1 knowledge
#: briefing, to run ``craft_ledger.py``, and to "take as many chapters as needed").  The writer gets the material,
#: never a task it cannot perform: clauses that open / run / read a file or a command are dropped, links to the
#: engine's writer rules (already in the system prompt) become a plain label, engine reports are dropped, any other
#: file reference keeps only its bare name.
_PATH_TOKEN = re.compile(r"`?(?:~?/)?(?:[\w.\-]+/)*[\w.\-]+\.(?:md|py|json|ya?ml|sh|txt|jsonl)\b`?")
_COMMAND = re.compile(r"python3?\s|\brg\s+-|\bcat\s|\bbash\s|`[\w./\-]+\.(?:py|sh)\b[^`]*`|\.py\s+(?:open|check|--)")
_ACTION_VERB = re.compile(r"打开|运行|执行|读取|读完|先读|读一遍|写入|自查|查看|look one up|open |run ")
_WRITER_RULE_DOCS = ("WRITER_CONTRACT", "H3_SCRIPT_ADAPTATION_GUIDE", "SCREENPLAY_FORMAT", "CLAUDE_CODE_PRODUCTION")
_RULES_LABEL = "编剧规范（已附在系统提示里）"
#: engine reports / receipts the writer never sees (the S1 knowledge briefing, preflight receipts, review requests)
_CODEX_ONLY = re.compile(r"KNOWLEDGE_BRIEFING|(?:^|[/`])reports/|_PREFLIGHT|_request\.json|_RECEIPT")
_CLAUSE = re.compile(r"[^。；;]*(?:[。；;]|$)")


def _sanitise_clause(clause: str) -> str:
    paths = [m.group(0) for m in _PATH_TOKEN.finditer(clause)]
    if _COMMAND.search(clause):
        return ""
    if not paths:
        return clause
    if _ACTION_VERB.search(clause):
        return ""
    if any(_CODEX_ONLY.search(p) for p in paths):
        return ""
    out = clause
    for p in paths:  # a rule doc -> the label; another file (E25_CAST_PROPS.yaml ...) -> its bare name, as data
        bare = p.strip("`").rsplit("/", 1)[-1]
        out = out.replace(p, _RULES_LABEL if any(doc in p for doc in _WRITER_RULE_DOCS) else f"`{bare}`", 1)
    return out


def sanitise_for_writer(text: str) -> str:
    """The writer's copy of a Codex-oriented section (dispatch, ledger note, director guidance): no instruction to open,
    run, read or write a file or a command (the writer has no tools), rule-doc links as a label; content otherwise
    verbatim.  A line emptied of everything but its bullet / label is dropped."""
    out: list[str] = []
    for line in (text or "").splitlines():
        if not (_PATH_TOKEN.search(line) or _COMMAND.search(line)):
            out.append(line)
            continue
        kept: list[str] = []
        for clause in _CLAUSE.findall(line):
            if not clause:
                continue
            c = _sanitise_clause(clause)
            if c and (not kept or not kept[-1].rstrip("。；; ").endswith(c.strip("。；; "))):
                kept.append(c)
        new = "".join(kept).rstrip()
        bare = re.sub(r"^[\s\-*>#]*", "", new)
        if bare and not re.fullmatch(r"[^：:]{0,16}[：:]\s*", bare):
            out.append(new)
    return "\n".join(out)


#: SCREENWRITER_BRIEF_V1: what a dispatch carries for the producer, not for the writer -- accounts, caps, authorisations,
#: platform keys, engine switches (clauses of the dispatch that name one are dropped)
_PRODUCER_CLAUSE = re.compile(r"owner_id|budget_cap|authorization\b|rights_basis|consent_ref|X2C|(?i:api[ _-]?key)|版权|积分|"
                              r"改编授权|授权删减|pacing_policy|source_detail_ids|默认条款|craft_profile|writer_format|writer_model|episode_display_number")
#: an account address never goes to the writer, wherever in the material it sits (owner 2026-12-16)
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+\.(?:com|net|org|cn|io|ai|co|me|app|dev|edu)\b")
# (a prop mark is not an address: 当票@沈青.右手, brass_token@Mara.left)


def without_accounts(text: str) -> str:
    return _EMAIL.sub("（账号略）", text or "")


#: the dispatch's own copy of sections the engine already puts in front of it (with a series plan)
_PLAN_COPY = ("本集改编大纲", "人物屏幕年龄")


def writer_dispatch(dispatch: str, *, plan: bool) -> str:
    """The dispatch as the writer needs it: story, continuity and owner conditions; producer clauses, a second copy of
    the series plan (``plan``) and headings left without content are dropped."""
    sections = re.split(r"(?m)^(?=#{1,3} )", sanitise_for_writer(dispatch))
    out: list[str] = []
    for section in sections:
        head, _, body = section.partition("\n")
        is_head = bool(re.match(r"#{1,3} ", head))
        title = re.sub(r"^#{1,3} ", "", head).strip() if is_head else ""
        if plan and title.startswith(_PLAN_COPY):
            continue
        lines = []
        for line in (body if is_head else section).splitlines():
            if _PRODUCER_CLAUSE.search(line):
                line = "".join(c for c in _CLAUSE.findall(line) if not _PRODUCER_CLAUSE.search(c)).rstrip()
                if not re.sub(r"[\s\-*>#。；;]", "", line):
                    continue
            lines.append(line)
        text = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip("\n")
        # a ### entry under a dropped plan heading goes with it: the plan's own entry heading is "### E13《…》"
        if plan and re.match(r"### E\d+《", head):
            continue
        if text.strip() or (is_head and head.startswith("# ")):
            out.append((head + "\n" if is_head else "") + text)
    return "\n\n".join(x.strip("\n") for x in out if x.strip())


def unregistered(rows: Any, registered: str) -> list[Any]:
    """The brief's character / location rows whose id the previous CAST_PROPS text does not already carry."""
    return [r for r in rows if not (isinstance(r, dict) and r.get("id") and re.search(
        rf"\bid:\s*['\"]?{re.escape(str(r['id']))}(?![\w-])", registered))] if isinstance(rows, list) else rows


def last_scene(screenplay: str) -> str:
    blocks = re.split(r"(?m)^(?=## S\d+)", screenplay or "")
    blocks = [b for b in blocks if b.startswith("## S")]
    return blocks[-1].strip() if blocks else ""


def _cap(text: str, n: int) -> str:
    text = (text or "").strip()
    return text if len(text) <= n else text[:n] + "\n…（截断）"


#: SPANISH_DIALOGUE_V1 (2026-12-14): what the writer needs to write a Spanish line (a source novel in another language,
#: e.g. Korean, is adapted, never translated sentence by sentence).  Languages without a note keep the dispatch as is.
DIALOGUE_LANGUAGE_WRITER_NOTES = {
    "es": ("- **西语剧**（dialogue_language: es）：台词与旁白直接写自然的西班牙语口语（西班牙 / 中性卡斯蒂利亚语：用 tú / "
           "vosotros，不用拉美专用词、不用地方俚语），问句和感叹句用成对的 ¿…? ¡…!，重音符号写全（á é í ó ú ü ñ）；"
           "所有人物都是成年人。原著若是韩文或其他语言：只取情节、人物关系和情绪，按戏重写成西语台词，不逐句翻译原文，"
           "台词里不出现韩文、中文或英文词（人名除外）。人名照简报 characters 里定的拉丁字母写法；说话人分隔用全角「：」"
           "（半角 `:` 也认）。一句说出来约 3.5 秒 ≈ 9–11 个词（约每秒 2.9 个词），单句上限约 11 个词，长了拆成两句。"
           "只有台词（和旁白）写西语；动作行、`@演`、`声=`、场景和人物描述照常用中文写（写成西语会被演员念出来）。"),
}


def user_prompt(engine: Path, runtime: Path, ep: str, chapters: list[int]) -> tuple[str, dict[str, Any]]:
    engine, runtime = Path(engine), Path(runtime)
    scripts = scripts_dir(engine)
    prev = prev_episode(ep)
    briefs = runtime / "briefs"
    dispatch = _read(briefs / f"{ep}_DISPATCH.md") or _read(runtime / "claude_code" / ep / "start_brief.md")
    brief = _read_json(briefs / f"{ep}_PRODUCTION_BRIEF.json") or (_read_json(briefs / f"{prev}_PRODUCTION_BRIEF.json")
                                                                    if prev else {})
    keep = ("title", "style", "genre", "dialogue_language", "synopsis", "characters", "locations", "owner_words")
    brief_view = {k: brief[k] for k in keep if k in brief}
    folder, meta = source_folder(runtime, chapters)
    files = [(c, folder / f"ch{c:04d}.md") for c in chapters] if folder else []
    files = [(c, f) for c, f in files if f.is_file()]
    target = episode_target_seconds(runtime, ep)
    lang = brief.get("dialogue_language") or "zh"
    work = str(meta.get("work") or meta.get("title") or (Path(meta["_work_dir"]).name if meta.get("_work_dir") else ""))
    author = str(meta.get("author") or "")
    card = _read(scripts / "SERIES_CARD.yaml")
    prev_cast = _read(scripts / f"{prev}_CAST_PROPS.yaml") if prev else ""
    prev_outline = _read(scripts / f"{prev}_OUTLINE.md") if prev else ""
    prev_last = last_scene(_read(scripts / f"{prev}_SCREENPLAY.md")) if prev else ""
    if prev and not prev_last:
        narrative = _read(scripts / f"{prev}_NARRATIVE_CANONICAL_v1.md")
        prev_last = narrative[-3000:].strip() if narrative else ""
    for key in ("characters", "locations"):  # registered people and places are in CAST_PROPS below, word for word
        if prev_cast and key in brief_view:
            brief_view[key] = unregistered(brief_view[key], prev_cast)
            if not brief_view[key]:
                brief_view.pop(key)
    if _PRODUCER_CLAUSE.search(str(brief_view.get("owner_words") or "")):
        brief_view["owner_words"] = "".join(c for c in _CLAUSE.findall(str(brief_view["owner_words"]))
                                            if not _PRODUCER_CLAUSE.search(c)) or None
    brief_view = {k: v for k, v in brief_view.items() if v not in (None, "", [])}
    ledger = ""
    try:
        import craft_ledger  # noqa: PLC0415
        ledger = str(craft_ledger.open_threads_zh(runtime, ep) or "")
    except Exception:  # noqa: BLE001
        ledger = ""
    # the collective library's rules; its sample shots (framing / lighting of other shows) are for whoever films
    guidance = _read(runtime / "claude_code" / ep / "knowledge_guidance.section.md").split("\n参考写法", 1)[0]
    faithful = _faithful(runtime)
    ap = _planner()
    plan_section = ap.writer_section(runtime, ep, compact=True) if ap is not None else ""
    out: list[str] = [f"# 派单：{work or '本剧'} {ep}" + (f"（上一集 {prev}）" if prev else "（首集）"), ""]
    out += [length_clause(target, faithful=faithful),
            f"- dialogue_language: {lang}。"]
    note = DIALOGUE_LANGUAGE_WRITER_NOTES.get(str(lang).strip().lower()[:2])
    if note:  # only languages with a note (zh / en / ja / ko dispatches unchanged)
        out.append(note)
    if files and plan_section:
        out.append("- 原著：" + (f"《{work}》" if work else "") + (f" 作者 {author}" if author else "")
                   + "；大纲指定的章节原文附在最后，实际用到哪几章写进 OUTLINE 的 `source_chapters`。")
        out.append("- 原著文件路径（只是抄进 CAST_PROPS `source` 块的字符串，原文已附在下面）："
                   + "；".join(f"第 {c} 章 {f}" for c, f in files))
    elif files and faithful:
        n = int(re.sub(r"\D", "", ep) or 1)
        out.append(f"- 客户剧本：" + (f"《{work}》" if work else "") + f"，原文附在最后。本集只拍剧本里的第 {n} 集"
                   "（没有分集标题就按派单说的那一份）；别的集、大纲和说明只用来了解前后，不拍。"
                   f"OUTLINE 的 `source_chapters` 写 [{files[0][0]}]。")
        out.append("- 剧本文件路径（只是抄进 CAST_PROPS `source` 块的字符串）："
                   + "；".join(f"第 {c} 章 {f}" for c, f in files))
    elif files:
        # a statement, not a question to answer (0899 E26: "需要几章取几章" + "[本集用到的章节号]" -> a bare "[26]")
        out.append("- 原著：" + (f"《{work}》" if work else "") + (f" 作者 {author}" if author else "")
                   + "；本集从第 %d 章开始改编，原文附在下面" % files[0][0]
                   + ("（后面的章节是备用，戏不够时再借）" if len(files) > 1 else "")
                   + "；用到哪几章由你在 OUTLINE 的 `source_chapters` 里写明。")
        out.append("- 原著文件路径（只是抄进 CAST_PROPS `source` 块的字符串，原文已附在下面）："
                   + "；".join(f"第 {c} 章 {f}" for c, f in files))
    out.append("")
    try:  # a ROAN order: the series bible + this episode's product + the live-room beat (SELL-DRAMA-2)
        import roan_series_source as _rs  # noqa: PLC0415 -- same directory
        roan_section = _rs.writer_section(runtime, ep)
    except Exception:  # noqa: BLE001
        roan_section = ""
    if roan_section:
        out += [roan_section.rstrip(), ""]
    if plan_section:
        out += [plan_section, ""]
    else:
        try:
            import age_safety as _age  # noqa: PLC0415 -- same directory
            ages = _age.ages_section(_age.series_cast(scripts, int(re.sub(r"\D", "", ep) or 0)))
        except Exception:  # noqa: BLE001
            ages = ""
        if ages:
            out += [ages, ""]
    if dispatch:
        dispatch_text = writer_dispatch(dispatch, plan=bool(plan_section))
        if dispatch_text:
            out += ["## 本集派单（照办）", _cap(dispatch_text, 8000), ""]
    if brief_view:
        out += ["## 生产简报（" + ("本集" if (briefs / f"{ep}_PRODUCTION_BRIEF.json").is_file() else f"上一集 {prev}，仅供沿用设定")
                + "）", "```json", _cap(json.dumps(brief_view, ensure_ascii=False, indent=1), 12000), "```", ""]
    out += ["## 当前 SERIES_CARD.yaml" + ("（每部一次，之后只追加；原有内容逐字保留）" if card else "（还没有：本集是本系列第一次写，写一张新卡）")]
    if card:
        out += ["```yaml", card.strip(), "```"]
    out.append("")
    if prev_cast:
        out += [f"## 已登记的人物 / 道具 / 地点（{prev}_CAST_PROPS.yaml）", "```yaml", _cap(prev_cast, 16000), "```", ""]
    if prev_outline:
        out += [f"## 上一集大纲（{prev}_OUTLINE.md：结尾钩子、谁知道什么）", _cap(prev_outline, 5000), ""]
    if prev_last:
        out += [f"## 上一集结尾（{prev} 最后一场；本集开头承接这个状态，不重演上一集）", _cap(prev_last, 6000), ""]
    if ledger:
        out += ["## 系列账本", _cap(sanitise_for_writer(ledger), 3000), ""]
    if guidance:
        out += ["## 本集导演经验（集体知识库）", _cap(sanitise_for_writer(guidance), 2000), ""]
    per_chapter = 30000 if len(files) <= 2 else max(8000, 60000 // len(files))  # a plan entry may span chapters
    if faithful and files:
        out += ["## 客户剧本", _cap(customer_script_text(files), 3 * 30000), ""]
    else:
        for c, f in files:
            out += [f"## 原著第 {c} 章", _cap(_read(f), per_chapter), ""]
    names = [n.format(ep=ep) for n in FILES]
    out += ["---", "# 交付要求",
            # 0899 E26 (2026-12-03): twice a long think and then only "[26]" as the answer -- say plainly that the
            # files ARE the answer (no tools, nothing is opened or written by the writer)
            "你没有任何工具，材料都已附在本条消息里。四个文件的**完整内容就是你这次回复的正文**：思考里只做简短规划，不要在思考里起草全文；"
            "回复第一行就是 `=== FILE: SERIES_CARD.yaml ===`，不要只回复章节号、编号或一句确认"
            "（章节号写在 OUTLINE 的 `source_chapters` 里）。",
            "按下面的分隔格式输出（每个分隔行下面紧跟该文件全文），不要解释，不用 Markdown 代码围栏把整个文件包起来：", ""]
    out += [f"=== FILE: {n} ===\n（{n} 全文）" for n in names] + ["=== END ==="]
    info = {"chapters": [c for c, _ in files], "chapter_files": [str(f) for _, f in files], "work": work,
            "author": author, "dispatch_chars": len(dispatch), "prev": prev, "series_card": bool(card),
            "prev_cast_props": bool(prev_cast), "adaptation_plan": bool(plan_section)}
    return without_accounts("\n".join(out) + "\n"), info


# ------------------------------------------------------------------------------------------------ output handling
#: a file header the way Opus writes it: ``=== FILE: X ===`` plus the drift seen live / in replays -- any run of 3+
#: ``=``, markdown wrappers (``#``, ``**``, backticks), a full-width colon, a path before the name (2026-12-03, 0899 E26)
_FILE_HEAD = re.compile(r"(?mi)^[ \t>#*`]*={3,}[ \t*`]*FILE[ \t]*[:：][ \t*`]*(.+?)[ \t*`]*={3,}[ \t*`]*$")
_FILE_END = re.compile(r"(?mi)^[ \t>#*`]*={3,}[ \t*`]*END[ \t*`]*={3,}[ \t*`]*$")


def split_files(text: str) -> dict[str, str]:
    """{file name: body} from the delimited answer; tolerant of header drift, a name is its basename."""
    out: dict[str, str] = {}
    parts = _FILE_HEAD.split(text or "")
    for i in range(1, len(parts), 2):
        name = re.split(r"[\\/]", parts[i].strip().strip("`*'\"").strip())[-1]
        body = _FILE_END.split(parts[i + 1])[0]
        body = re.sub(r"^\s*```[a-zA-Z]*\s*\n", "", body)
        body = re.sub(r"\n```\s*$", "\n", body.rstrip())
        out[name] = body.strip("\n") + "\n"
    return out


def salvage_headerless_screenplay(text: str, files: dict[str, str], ep: str) -> bool:
    """HEADERLESS_PATCH_V1 (焚骨宴 E08, cluster-2 .11, 2026-12-10): a revision answered with a complete four-scene
    SCENES_PATCH but no ``=== FILE: E08_SCREENPLAY.md ===`` line above it (the other file had its header).  The
    engine read "screenplay unchanged" and paid 11.91 cr for a re-ask that returned the same patch with the header.
    Text BEFORE the first file header (or the whole answer when there is none) that is a screenplay -- it opens with
    SCENES_PATCH, the title or a scene heading, and carries ``## Snn`` scenes -- is that file.  Fills ``files`` in
    place; True when it did."""
    name = f"{ep}_SCREENPLAY.md"
    if (files.get(name) or "").strip():
        return False
    raw = text or ""
    head = _FILE_HEAD.search(raw)
    lead = _FILE_END.split(raw[:head.start()] if head else raw)[0]
    lead = re.sub(r"^\s*```[a-zA-Z]*\s*\n", "", lead)
    lead = re.sub(r"\n```\s*$", "\n", lead.rstrip())
    first = lead.lstrip().split("\n", 1)[0].strip()
    if not re.search(r"(?m)^## S\d+", lead) or not (first.startswith("SCENES_PATCH") or first.startswith("#")):
        return False
    files[name] = lead.strip("\n") + "\n"
    return True


def response_shape(data: dict[str, Any]) -> str:
    """Block types, text size and stop reason of one answer (diagnostics when it cannot be used)."""
    blocks = [c for c in data.get("content") or [] if isinstance(c, dict)]
    kinds = ",".join(str(c.get("type")) for c in blocks) or "none"
    out_tok = (data.get("usage") or {}).get("output_tokens")
    return f"blocks={kinds};text_chars={len(response_text(data))};stop={data.get('stop_reason')};out_tokens={out_tok}"


def splice_scenes(old: str, patch: str) -> str:
    """Replace the ``## Snn`` scenes the patch carries; keep the others (and the title block) as they were."""
    def scenes(t: str) -> tuple[str, dict[str, str]]:
        if not re.search(r"(?m)^## S\d+", t):
            return t, {}
        head, rest = re.split(r"(?m)^(?=## S\d+)", t, maxsplit=1)
        blocks = re.split(r"(?m)^(?=## S\d+)", rest)
        return head, {re.match(r"## (S\d+)", b).group(1).upper(): b for b in blocks if b.startswith("## S")}
    head, old_s = scenes(old)
    _, new_s = scenes(re.sub(r"(?m)^\s*SCENES_PATCH\s*$", "", patch))
    merged = {**old_s, **new_s}
    order = sorted(merged, key=lambda s: int(s[1:]))
    return head + "".join(merged[k].rstrip("\n") + "\n\n" for k in order)


def _scene_ids(text: str) -> list[str]:
    return [m.group(1).upper() for m in re.finditer(r"(?m)^## (S\d+)", text or "")]


def _scene_places(text: str) -> dict[str, str]:
    """{Snn: the heading's place} -- ``## S03 矮墙院 · 申时末 · …`` -> 矮墙院."""
    out: dict[str, str] = {}
    for m in re.finditer(r"(?m)^## (S\d+)[ \t]+([^\n]*)", text or ""):
        out[m.group(1).upper()] = re.split(r"\s*[·•|]\s*", m.group(2).strip(), maxsplit=1)[0].strip()
    return out


def renumbered_patch(old: str, patch: str) -> str | None:
    """RENUMBERED_PATCH_V1 (焚骨宴 E08 round 2, 2026-12-10): the writer merged S01 into S02, renumbered the rest
    (S02 -> S01, S03 -> S02, S04 -> S03) and still sent SCENES_PATCH; the splice replaced S01-S03 and kept the old
    S04, so 矮墙院 played twice.  A patch whose scenes are the old scenes shifted down by one constant offset (each
    patch Snn has the place of old S(nn+k), k >= 1, and not the place of old Snn) is renumbered:
    'FULL' when it starts at S01 and reaches the old last scene (the patch IS the whole restructured script),
    'RENUMBERED' otherwise (the caller asks for the full screenplay), None for an ordinary patch."""
    old_p, new_p = _scene_places(old), _scene_places(patch)
    if not new_p or not old_p:
        return None
    old_ids = sorted(old_p, key=lambda s: int(s[1:]))
    shifts = set()
    for sid, place in new_p.items():
        if place and place == old_p.get(sid):
            return None
        later = [int(o[1:]) - int(sid[1:]) for o in old_ids if old_p[o] == place and int(o[1:]) > int(sid[1:])]
        if not later:
            return None
        shifts.add(min(later))
    if len(shifts) != 1:
        return None
    k = shifts.pop()
    ids = sorted(new_p, key=lambda s: int(s[1:]))
    starts, reaches = int(ids[0][1:]) == 1, int(ids[-1][1:]) + k == int(old_ids[-1][1:])
    contiguous = [int(s[1:]) for s in ids] == list(range(1, len(ids) + 1))
    return "FULL" if starts and reaches and contiguous else "RENUMBERED"


def is_scene_patch(old: str, text: str) -> bool:
    """The revision carries only some scenes (SCENES_PATCH first line, or fewer scenes than the current script).
    A text that opens with the screenplay's ``# `` title line is the whole screenplay even with fewer scenes: the
    delivery rules ask for exactly that when scenes are merged or dropped (E08 2026-12-10)."""
    first = (text or "").lstrip("\n").split("\n", 1)[0]
    if "SCENES_PATCH" in first:
        return True
    if re.match(r"#(?!#)\s*\S", first.strip()):
        return False
    return len(_scene_ids(text)) < len(_scene_ids(old))


def _compile_errors(screenplay: str, cast_props: str, series_card: str, outline: str, ep: str) -> set[str] | None:
    """The compiler's errors for these texts (pure, offline), or None when the compiler itself fails."""
    import screenplay_compile as sc  # noqa: PLC0415
    try:
        out = sc.compile_screenplay(sc.parse(screenplay), sc.read_light_yaml(cast_props) or {},
                                    sc.read_light_yaml(series_card) or {}, sc.yaml_blocks_in_markdown(outline) or {},
                                    episode=ep)
    except Exception:  # noqa: BLE001
        return None
    return {str(e) for e in ((out.get("report") or {}).get("errors") or [])}


def splice_screenplay(old: str, patch: str, *, ep: str, cast_props: str = "", series_card: str = "",
                      outline: str = "") -> tuple[str, list[str], list[str]]:
    """Splice a scene patch into the current screenplay and check the result: (merged, patched scene ids, errors).

    Errors (any one -> the caller asks for the full screenplay instead): a patch without scenes, a scene twice, a
    new scene that is not the next number, or a merged script that parses / compiles with an error the current one
    did not have (offline, the same compiler S1 runs; cast / card / outline as they will stand after this round)."""
    import screenplay_compile as sc  # noqa: PLC0415
    errors: list[str] = []
    ids = _scene_ids(patch)
    old_ids = _scene_ids(old)
    if not ids:
        errors.append("PATCH_NO_SCENES")
    dup = sorted({i for i in ids if ids.count(i) > 1})
    if dup:
        errors.append("PATCH_SCENE_TWICE:" + ",".join(dup))
    renum = None if errors else renumbered_patch(old, patch)
    if renum == "RENUMBERED":
        errors.append("PATCH_SCENES_RENUMBERED")
    top = max((int(i[1:]) for i in old_ids), default=0)
    added = sorted((int(i[1:]) for i in set(ids) - set(old_ids)))
    if renum is None and added and added != list(range(top + 1, top + 1 + len(added))):
        errors.append("PATCH_SCENE_NUMBER:" + ",".join(f"S{n:02d}" for n in added))
    if errors:
        return old, ids, errors
    if renum == "FULL":
        # the renumbered patch runs from S01 to the old last scene: it is the whole restructured screenplay
        head = re.split(r"(?m)^(?=## S\d+)", old, maxsplit=1)[0]
        body = re.sub(r"(?m)^\s*SCENES_PATCH\s*$\n?", "", patch)
        merged = head + body[re.search(r"(?m)^## S\d+", body).start():].rstrip("\n") + "\n\n"
    else:
        merged = splice_scenes(old, patch)
        if len(_scene_ids(merged)) != len(set(old_ids) | set(ids)):
            errors.append("PATCH_SCENE_COUNT")
    before = set(sc.parse(old)["errors"])
    errors += [f"PATCH_PARSE:{e}" for e in sc.parse(merged)["errors"] if e not in before]
    if not errors and cast_props:
        was = _compile_errors(old, cast_props, series_card, outline, ep)
        now = _compile_errors(merged, cast_props, series_card, outline, ep)
        if now is None and was is not None:
            errors.append("PATCH_COMPILE_CRASH")
        elif now is not None:
            errors += [f"PATCH_COMPILE:{e}" for e in sorted(now - (was or set()))][:8]
    return merged, ids, errors


def _yaml_quote(value: str) -> str:
    return value if re.fullmatch(r"[\w\-./一-鿿]+", value or "") else json.dumps(value, ensure_ascii=False)


def fix_source_block(cast_props: str, info: dict[str, Any], outline: str) -> str:
    """The ``source:`` block bound to the chapter files the episode really used (the S1 source checks read the
    chapter text through it): the OUTLINE's source_chapters that exist on disk, else every chapter supplied."""
    supplied = dict(zip(info.get("chapters") or [], info.get("chapter_files") or []))
    if not supplied:
        return cast_props
    used: list[int] = []
    m = re.search(r"source_chapters\s*:\s*\[([^\]]*)\]", outline or "")
    if m:
        used = [int(x) for x in re.findall(r"\d+", m.group(1))]
    folder = Path(next(iter(supplied.values()))).parent
    files = [(c, str(folder / f"ch{c:04d}.md")) for c in used if (folder / f"ch{c:04d}.md").is_file()] \
        or list(supplied.items())
    lines, keep, skip = cast_props.splitlines(), [], False
    work = info.get("work") or ""
    author = info.get("author") or ""
    for ln in lines:
        if re.match(r"^source\s*:", ln):
            skip = True
            continue
        if skip and (ln.startswith((" ", "\t")) or not ln.strip()):
            mw = re.match(r"^\s+work\s*:\s*(.+)$", ln)
            ma = re.match(r"^\s+author\s*:\s*(.+)$", ln)
            work = work or (mw.group(1).strip().strip("'\"") if mw else "")
            author = author or (ma.group(1).strip().strip("'\"") if ma else "")
            continue
        skip = False
        keep.append(ln)
    block = ["source:"]
    if work:
        block.append(f"  work: {_yaml_quote(work)}")
    if author:
        block.append(f"  author: {_yaml_quote(author)}")
    block.append(f"  source_file: {files[0][1]}")
    block.append(f"  chapters: [{', '.join(str(c) for c, _ in files)}]")
    block.append("  files:")
    block += [f"    - {{chapter: {c}, path: {p}}}" for c, p in files]
    return "\n".join(keep).rstrip() + "\n" + "\n".join(block) + "\n"


def validate(files: dict[str, str], ep: str, *, partial: bool = False) -> list[str]:
    """Malformed-output reasons ([] = usable).  ``partial`` (a revision) only checks what it carries."""
    import screenplay_compile as sc  # noqa: PLC0415
    errors: list[str] = []
    names = [n.format(ep=ep) for n in FILES]
    if not partial:
        for n in names[1:]:
            if not (files.get(n) or "").strip():
                errors.append(f"FILE_MISSING:{n}")
    sp = files.get(f"{ep}_SCREENPLAY.md")
    if sp is not None and not partial:
        parsed = sc.parse(sp)
        if len(parsed["scenes"]) < 1:
            errors.append(f"SCREENPLAY_TOO_FEW_SCENES:{len(parsed['scenes'])}")
        errors += [f"SCREENPLAY_{e}" for e in parsed["errors"]]
    for n in (names[0], names[3]):
        if files.get(n):
            try:
                sc.read_light_yaml(files[n])
            except Exception as exc:  # noqa: BLE001
                errors.append(f"YAML_ERROR:{n}:{str(exc)[:120]}")
    if partial and not any((files.get(n) or "").strip() for n in names):
        errors.append("REVISION_EMPTY")
    return errors


# ------------------------------------------------------------------------------------------------ HTTP + cost
def credits(usage: dict[str, Any], ttl: str = "1h") -> float:
    """HopsAPI credits of one Messages call from its usage (input_tokens excludes the cache rows)."""
    u = usage or {}
    cc = u.get("cache_creation") if isinstance(u.get("cache_creation"), dict) else {}
    w1h = int(cc.get("ephemeral_1h_input_tokens") or 0)
    w5m = int(cc.get("ephemeral_5m_input_tokens") or 0)
    total_write = int(u.get("cache_creation_input_tokens") or 0)
    if total_write and not (w1h or w5m):
        w1h, w5m = (total_write, 0) if ttl == "1h" else (0, total_write)
    return round((int(u.get("input_tokens") or 0) * PRICES["input"] + w5m * PRICES["cache_write_5m"]
                  + w1h * PRICES["cache_write_1h"] + int(u.get("cache_read_input_tokens") or 0) * PRICES["cache_read"]
                  + int(u.get("output_tokens") or 0) * PRICES["output"]) / 1e6, 4)


def estimate_tokens(text: str) -> int:
    return int(len((text or "").encode("utf-8")) / 2.6) + 1


def worst_case_credits(prefix_chars_new: int, cached_tokens: int, max_tokens: int, ttl: str) -> float:
    write = PRICES["cache_write_1h" if ttl == "1h" else "cache_write_5m"]
    return round((prefix_chars_new * write + cached_tokens * PRICES["cache_read"]
                  + max_tokens * PRICES["output"]) / 1e6, 2)


class WriterCallError(RuntimeError):
    pass


def request_body(system: str, messages: list[dict[str, Any]], *, max_tokens: int, effort: str,
                 ttl: str) -> dict[str, Any]:
    cache = {"type": "ephemeral", **({"ttl": "1h"} if ttl == "1h" else {})}
    shared, split, own = system.partition(BRIEF_SPLIT)
    blocks = [shared + split, own] if split and own.strip() else [system]
    return {"model": MODEL, "max_tokens": int(max_tokens), "stream": False,
            "system": [{"type": "text", "text": text, "cache_control": cache} for text in blocks],
            "messages": messages,
            "thinking": {"type": "adaptive"}, "output_config": {"effort": effort}}


def cached_user(user: str, ttl: str) -> dict[str, Any]:
    cache = {"type": "ephemeral", **({"ttl": "1h"} if ttl == "1h" else {})}
    return {"role": "user", "content": [{"type": "text", "text": user, "cache_control": cache}]}


def http_post(url: str, body: dict[str, Any], key: str, timeout: float) -> dict[str, Any]:
    headers = {"x-api-key": key, "Authorization": "Bearer " + key, "anthropic-version": "2023-06-01",
               "content-type": "application/json"}
    req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), method="POST", headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 -- fixed provider URL
        return json.loads(resp.read())


def call(body: dict[str, Any], key: str, *, post: Callable[..., dict[str, Any]] = http_post,
         sleep: Callable[[float], None] = time.sleep) -> dict[str, Any]:
    retries = int(setting("retries", int))
    last = ""
    for attempt in range(retries + 1):
        try:
            return post(messages_url(), body, key, float(setting("timeout_s", float)))
        except urllib.error.HTTPError as exc:
            detail = ""
            try:
                detail = exc.read().decode("utf-8", "replace")[:300]
            except Exception:  # noqa: BLE001
                pass
            last = f"HTTP_{exc.code}:{detail}"
            if exc.code not in (408, 409, 429, 500, 502, 503, 504, 529) or attempt == retries:
                break
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
            last = f"{type(exc).__name__}:{str(exc)[:200]}"
            if attempt == retries:
                break
        sleep(RETRY_SLEEP_S[min(attempt, len(RETRY_SLEEP_S) - 1)])
    raise WriterCallError(last.replace(key, "***") if key else last)


def response_text(data: dict[str, Any]) -> str:
    return "".join(c.get("text", "") for c in data.get("content") or [] if isinstance(c, dict)
                   and c.get("type") == "text")


def record_spend(ep: str, runtime: Path, usage: dict[str, Any], cost: float, tool: str) -> None:
    try:
        import llm_spend  # noqa: PLC0415
        flat = {k: v for k, v in (usage or {}).items() if isinstance(v, (int, float))}
        llm_spend.record_call(model=MODEL, credits=cost, usage=flat, tool=tool, category=CATEGORY, episode=ep,
                              environ={**os.environ, "NALU_RUNTIME_ROOT": str(runtime)})
    except Exception:  # noqa: BLE001 -- accounting never breaks the writer
        pass


def status_note(runtime: Path, line: str) -> None:
    """One line in <runtime>/series/STATUS.md (the tail the fleet status reports); never twice in a row."""
    try:
        path = Path(runtime) / "series" / "STATUS.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        prev = [x for x in _read(path).splitlines() if x.strip()]
        if prev and prev[-1].split(" ", 3)[-1] == line:
            return
        with path.open("a", encoding="utf-8") as fh:
            fh.write(f"- {time.strftime('%Y-%m-%d %H:%MZ', time.gmtime())} {line}\n")
    except OSError:
        pass


# ------------------------------------------------------------------------------------------------ state
def state_path(runtime: Path, ep: str) -> Path:
    return writer_dir(runtime, ep) / "state.json"


def load_state(runtime: Path, ep: str) -> dict[str, Any]:
    return _read_json(state_path(runtime, ep)) or {"schema": SCHEMA, "episode": ep, "model": MODEL}


def save_state(runtime: Path, ep: str, state: dict[str, Any]) -> None:
    state["updated_at"] = _now()
    rows = [state.get("write"), state.get("precheck"), state.get("revise"), *(state.get("revisions") or [])]
    spent = sum(float((r or {}).get("credits") or 0) for r in rows if isinstance(r, dict))
    state["credits_total"] = round(spent, 4)
    _write_json(state_path(runtime, ep), state)


def fallback(runtime: Path, ep: str, state: dict[str, Any], step: str, reason: str) -> dict[str, Any]:
    return _fallback(runtime, ep, state, step, reason)


def _fallback(runtime: Path, ep: str, state: dict[str, Any], step: str, reason: str) -> dict[str, Any]:
    row = dict(state.get(step) or {})
    row.update(status="FALLBACK", reason=reason[:400], finished_at=_now())
    state[step] = row
    state["fallback"] = {"step": step, "reason": reason[:400], "at": _now()}
    save_state(runtime, ep, state)
    status_note(runtime, f"{ep} 写手 FALLBACK→Codex（{step}：{reason[:160]}）")
    return {"status": "FALLBACK", "step": step, "reason": reason, "exit": EXIT_FALLBACK}


def _alive(pid: Any) -> bool:
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 1:
        return False
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    try:
        if Path(f"/proc/{pid}/stat").read_text().split(") ", 1)[1].startswith("Z"):
            return False
    except (OSError, IndexError):
        pass
    return True


def revisions_used(state: dict[str, Any]) -> int:
    """Opus revisions this episode already delivered (earlier rounds + the current one when it is OK)."""
    def counts(r: Any) -> bool:  # an OK round whose screenplay stayed unchanged against S1's demands is not counted
        return isinstance(r, dict) and r.get("status") == "OK" and r.get("counts_as_round", True) is not False
    return sum(1 for r in state.get("revisions") or [] if counts(r)) + (1 if counts(state.get("revise")) else 0)


#: a targeted SCENES_PATCH round on the cached prefix (E08/E09 rounds 3: 9.0-12.8 cr) -- the room an extra round needs
EXTRA_ROUND_CREDITS = 15.0


def revision_cap_reached(state: dict[str, Any]) -> bool:
    """max_revisions Opus rounds are used AND an extra targeted round no longer fits: past max_revisions_hard, or the
    episode's writer spend leaves less than EXTRA_ROUND_CREDITS under credit_hard_cap.  Then Codex revises."""
    used = revisions_used(state)
    if used < int(setting("max_revisions", int)):
        return False
    if used >= int(setting("max_revisions_hard", int)):
        return True
    return float(state.get("credits_total") or 0) + EXTRA_ROUND_CREDITS > float(setting("credit_hard_cap", float))


def next_revision_round(state: dict[str, Any], *, force: bool = False) -> str | None:
    """Close a finished revise round that was handed over (``_reported``; ``force``: the worker itself) and open the
    next one.  Returns ``OPUS_REVISION_CAP`` when the episode's revisions are used up (Codex revises from then on),
    None when a new round may start (or the current one is still open / not handed over yet)."""
    row = state.get("revise") or {}
    if row.get("status") not in ("OK", "FALLBACK") or not (force or row.get("_reported")):
        return None
    if revision_cap_reached(state):
        return "OPUS_REVISION_CAP"
    state.setdefault("revisions", []).append(dict(row))
    state.pop("revise", None)
    return None


def worker_running(runtime: Path, ep: str) -> bool:
    """The detached writer worker of ``ep`` is still running (the tick stays quiet meanwhile)."""
    state = _read_json(state_path(runtime, ep))
    return any((state.get(s) or {}).get("status") == "RUNNING" and _alive((state.get(s) or {}).get("pid"))
               for s in ("write", "revise"))


# ------------------------------------------------------------------------------------------------ the two steps
#: the write is asked as a short follow-up turn after the material (0899 E26, 2026-12-03: with the material and the
#: delivery in one turn Opus thought ~7-16k tokens and answered only "[26]" -- 3/3 on the device and 1/1 in an
#: offline E26 replay, also after the Codex-only instructions were removed; the follow-up turn always delivered).
#: The cached user turn stays byte-identical, so the revision still reads it from the cache.
WRITE_ACK = "材料已读完。我没有工具，四个文件的完整内容会直接写在下一条回复的正文里。"
WRITE_GO = ("现在输出。回复正文第一行就是 `=== FILE: SERIES_CARD.yaml ===`，每个文件前一行写 `=== FILE: 文件名 ===`，"
            "最后一行写 `=== END ===`；思考里只做简短规划，不要在思考里起草全文，也不要输出别的解释。")


def delivery_turns(user: str, ttl: str, *, said: str | None = None, reason: str = "") -> list[dict[str, Any]]:
    """[material (cached), assistant ack, "write now"]; on the retry the ack is the model's own unusable answer."""
    if said is None:
        ack, go = WRITE_ACK, WRITE_GO
    else:
        ack = said
        go = (f"你上一条回复只有「{said[:60]}」，没有任何文件内容（{reason[:80]}）。你没有工具，文件只能写在回复正文里。"
              "现在请在回复正文里输出四个文件的完整内容：第一行 `=== FILE: SERIES_CARD.yaml ===`，"
              "每个文件前一行写 `=== FILE: 文件名 ===`，最后一行写 `=== END ===`，不要输出别的解释。")
    return [cached_user(user, ttl), {"role": "assistant", "content": [{"type": "text", "text": ack}]},
            {"role": "user", "content": [{"type": "text", "text": go}]}]


def do_write(ep: str, chapters: list[int] | None = None, *, engine: Path | None = None, runtime: Path | None = None,
             post: Callable[..., dict[str, Any]] = http_post, sleep: Callable[[float], None] = time.sleep
             ) -> dict[str, Any]:
    eng, rt = roots()
    engine, runtime = Path(engine or eng), Path(runtime or rt)
    state = load_state(runtime, ep)
    if (state.get("write") or {}).get("status") in ("OK", "FALLBACK"):
        return {**state["write"], "exit": EXIT_OK if state["write"]["status"] == "OK" else EXIT_FALLBACK}
    state["write"] = {"status": "RUNNING", "pid": os.getpid(), "started_at": _now()}
    save_state(runtime, ep, state)
    key = api_key(engine, runtime)
    if not key:
        return fallback(runtime, ep, state, "write", "HOPSAPI_API_KEY_MISSING")
    if writer_model(runtime, ep) != MODEL:
        return fallback(runtime, ep, state, "write", "WRITER_MODEL_CODEX")
    dispatch = _read(runtime / "briefs" / f"{ep}_DISPATCH.md") or _read(runtime / "claude_code" / ep / "start_brief.md")
    ap = _planner()
    faithful = _faithful(runtime)
    # a customer's script is not a book read onwards from the last chapter: episode N is the script's episode N
    chapters = customer_chapters(runtime, ep) if faithful else (chapters or default_chapters(runtime, dispatch, ep))
    system = system_prompt(engine, aspect="16:9" if episode_aspect(ep) == "16:9" else "9:16", faithful=faithful,
                           target=episode_target_seconds(runtime, ep), language=episode_language(runtime, ep))
    user, info = user_prompt(engine, runtime, ep, chapters)
    if not info["chapters"]:
        return fallback(runtime, ep, state, "write", f"SOURCE_CHAPTERS_NOT_FOUND:{chapters}")
    ttl, effort = str(setting("cache_ttl")), str(setting("effort"))
    max_tokens = int(setting("write_max_tokens", int))
    cap = float(setting("credit_cap", float))
    worst = worst_case_credits(estimate_tokens(system + user), 0, max_tokens, ttl)
    spent = float(state.get("credits_total") or 0)
    if spent + worst > cap:
        return fallback(runtime, ep, state, "write", f"WRITER_BUDGET:{spent}+{worst}>{cap}")
    d = writer_dir(runtime, ep)
    d.mkdir(parents=True, exist_ok=True)
    # the exact request prefix, kept for the revision (byte-identical system + user = a cache hit)
    _write_json(d / "request.json", {"schema": SCHEMA, "system": system, "user": user, "info": info, "ttl": ttl,
                                      "system_sha256": hashlib.sha256(system.encode()).hexdigest(),
                                      "user_sha256": hashlib.sha256(user.encode()).hexdigest()})
    # one automatic retry before the Codex fallback (2026-12-03, 0899 E26: an end_turn answer the parser could not
    # split): an unusable answer is asked again on the cached prefix with a format reminder; a max_tokens stop gets
    # a larger cap.  A second failure (or an HTTP error, or the budget) falls back as before.
    messages, attempts, files, cost = delivery_turns(user, ttl), [], {}, 0.0
    t0 = time.time()
    for attempt in (1, 2):
        body = request_body(system, messages, max_tokens=max_tokens, effort=effort, ttl=ttl)
        try:
            data = call(body, key, post=post, sleep=sleep)
        except WriterCallError as exc:
            return fallback(runtime, ep, state, "write", f"HTTP:{exc}")
        usage = data.get("usage") or {}
        cost = round(cost + credits(usage, ttl), 4)
        record_spend(ep, runtime, usage, credits(usage, ttl), "opus_screenplay_writer.write")
        text = response_text(data)
        suffix = "" if attempt == 1 else f".{attempt}"
        (d / f"write_response{suffix}.txt").write_text(text, encoding="utf-8")
        _write_json(d / f"write_response{suffix}.json", {**{k: v for k, v in data.items() if k != "content"},
                                                          "shape": response_shape(data)})
        state["write"].update(credits=cost, usage={k: v for k, v in usage.items() if isinstance(v, (int, float))},
                              stop_reason=data.get("stop_reason"), elapsed_s=round(time.time() - t0, 1),
                              chapters=info["chapters"], effort=effort, max_tokens=max_tokens)
        if data.get("stop_reason") == "max_tokens":
            reason = "STOP_REASON:max_tokens"
        elif data.get("stop_reason") != "end_turn":
            reason = f"STOP_REASON:{data.get('stop_reason')}"
        elif not text.strip():
            reason = "NO_TEXT_BLOCK"
        else:
            files = split_files(text)
            errors = validate(files, ep)
            reason = ("MALFORMED:" + ";".join(errors[:6])) if errors else ""
        if not reason:
            break
        attempts.append({"attempt": attempt, "reason": reason[:300], "shape": response_shape(data)})
        state["write"]["attempts"] = attempts
        save_state(runtime, ep, state)
        if attempt == 2 or (reason.startswith("STOP_REASON:") and reason != "STOP_REASON:max_tokens"):
            return fallback(runtime, ep, state, "write", f"{reason} [{response_shape(data)}]")
        if reason == "STOP_REASON:max_tokens":
            max_tokens = min(int(max_tokens * 1.5), 64000)
        else:
            # the retry shows the model its own unusable answer (0899 E26: "[26]" twice; a reminder appended to the
            # same user turn did not help) -- a plain follow-up turn on the cached prefix
            said = text.strip()[:200] or "（空）"
            messages = delivery_turns(user, ttl, said=said, reason=reason)
        worst = worst_case_credits(200, estimate_tokens(system + user), max_tokens, ttl)
        if float(state.get("credits_total") or 0) + worst > cap:
            return fallback(runtime, ep, state, "write", f"{reason} (retry over budget)")
        status_note(runtime, f"{ep} 写手 {MODEL} 第 1 稿不可用（{reason[:120]}），自动重试一次")
    scripts = scripts_dir(engine)
    scripts.mkdir(parents=True, exist_ok=True)
    names = [n.format(ep=ep) for n in FILES]
    files[names[3]] = fix_source_block(files[names[3]], info, files.get(names[1], ""))
    written = []
    for name in names:
        body_text = files.get(name)
        if name == "SERIES_CARD.yaml" and not (body_text or "").strip():
            continue  # unchanged card
        if name.endswith(".md"):
            body_text, fixed = close_open_fences(body_text)
            if fixed:
                status_note(runtime, f"{ep} 写手 {name} 的 ``` 代码块没有收尾，已自动补上（FENCE_REPAIR_V1）")
        target = scripts / name
        if target.is_file() and name != "SERIES_CARD.yaml":
            keep = target.with_name(target.name + ".pre_opus")
            if not keep.exists():
                keep.write_bytes(target.read_bytes())
        target.write_text(body_text, encoding="utf-8")
        written.append(str(target))
    if ap is not None:  # the writer flagged a deviation from the series plan: replan from the next episode
        dev = ap.deviation_from_outline(files.get(names[1], ""))
        if dev:
            try:
                ap.flag_deviation(runtime, ep, dev, source="opus_writer")
                state["write"]["plan_deviation"] = dev[:200]
            except OSError:
                pass
    state["write"].update(files=written)
    save_state(runtime, ep, state)
    # FIRST_DRAFT_PRECHECK_V1: the S1 hard checks on the draft now, while the prefix is cached; one targeted fix
    # (the write stays RUNNING meanwhile, so the caller never compiles a draft that is about to change)
    pre = first_draft_precheck(ep, engine=engine, runtime=runtime, post=post, sleep=sleep)
    state = load_state(runtime, ep)
    state["write"]["precheck"] = pre
    state["write"].update(status="OK", files=written, finished_at=_now())
    state.pop("fallback", None)
    save_state(runtime, ep, state)
    status_note(runtime, f"{ep} 写手 {MODEL} 写稿完成（{cost:.1f} 积分，{len(written)} 个文件）")
    return {**state["write"], "exit": EXIT_OK}


# ------------------------------------------------------------------------------------------------ FIRST_DRAFT_PRECHECK_V1
#: 焚骨宴 E08/E09 (2026-12-10): 3-5 writer revise rounds per episode (~9-28 cr each), mostly on hard S1 structure
#: fails S1 finds one gate at a time -- an undeclared / unregistered character, ANTAGONIST_GROUPS_UNDECLARED, an
#: entry state naming a character not in the shot, continuity ENTRANCE_UNSHOWN / PROP_NAMED_NOT_STAGED, the size
#: caps.  The same deterministic checks run on the draft as soon as the write returns (free, offline: the S1
#: compiler, the character entity contract, the script structure gate, the size caps and the cut estimate), and
#: what fails goes back as ONE targeted fix in the same cached session before S1 runs.  Never blocks, never a
#: Codex fallback; any error skips it (S1 checks as before).  NALU_WRITER_PRECHECK=off switches it off.
PRECHECK_STRUCTURE_SKIP = ("EN_TWIN", "SCHEMA", "LEXICON", "MODERN_LEXICON", "NAME_VARIANT", "SOURCE_")


def _engine_on_path(engine: Path) -> None:
    for path in (str(Path(engine)), str(HERE)):
        if path not in sys.path:
            sys.path.insert(0, path)


def precheck_report(texts: dict[str, str], ep: str, *, engine: Path, runtime: Path | None = None,
                    brief: dict[str, Any] | None = None, target: Any = None) -> dict[str, Any]:
    """The S1 hard checks on draft texts ({file name: text}); {findings, blockers, shots, seconds, estimate,
    target, error}.  Pure apart from reading the runtime's brief / config for the unit model.  Never raises."""
    out: dict[str, Any] = {"findings": [], "blockers": [], "error": ""}
    try:
        _engine_on_path(engine)
        import screenplay_compile as sc  # noqa: PLC0415
        names = [n.format(ep=ep) for n in FILES]
        card, outline, screenplay, cast = (texts.get(n) or "" for n in names)
        compiled = sc.compile_screenplay(sc.parse(screenplay), sc.read_light_yaml(cast) or {},
                                         sc.read_light_yaml(card) or {}, sc.yaml_blocks_in_markdown(outline) or {},
                                         episode=ep, brief=brief, en_fallback=True)
        report = compiled.get("report") or {}
        contract = compiled.get("contract")
        blockers: list[str] = [f"SCRIPT_INTEGRITY_FAIL:COMPILE:{e}" for e in (report.get("errors") or [])][:12]
        out.update(shots=report.get("shots"), seconds=report.get("seconds"),
                   action_share=report.get("action_share"), warnings=(report.get("warnings") or [])[:30])
        if isinstance(contract, dict):
            from tools.character_entity_contract import validate_character_entity_contract  # noqa: PLC0415
            from tools import script_structure_contract_gate as gate  # noqa: PLC0415
            entity = validate_character_entity_contract(contract)
            blockers += [f"CHARACTER_ENTITY_CONTRACT_FAIL:{f}" for f in (entity.get("failures") or [])][:12]
            struct = gate.evaluate(contract, compiled.get("manifest"), None, schema=None, craft_profile="BILI_V1")
            codes = [str(c) for c in struct.get("failures") or [] if not str(c).startswith(PRECHECK_STRUCTURE_SKIP)]
            if codes:
                blockers.append("SCRIPT_STRUCTURE_CONTRACT_FAIL:" + ",".join(codes)[:300])
            blockers += [str(c) for c in report.get("craft_feedback") or [] if str(c).startswith("SCRIPT_CRAFT_REVISE")]
            goal = _el.valid_target(target) or _el.valid_target((brief or {}).get("target_seconds")) \
                or _el.default_target(runtime)
            try:
                from tools import h3_scene_chunk as _hc  # noqa: PLC0415
                unit_model = _hc.resolve_runtime(ep, contract=contract, craft_profile="BILI_V1",
                                                 runtime_root=runtime) if runtime else ""
            except Exception:  # noqa: BLE001 -- the LINE_UNIT estimate
                unit_model = ""
            try:
                import render_style as _rs  # noqa: PLC0415
                style = _rs.resolve_runtime(ep, contract=contract, runtime_root=runtime) if runtime else \
                    (_rs.from_contract(contract) or "")
            except Exception:  # noqa: BLE001 -- live action
                style = ""
            est = sc.cut_runtime_estimate(contract.get("shots") or [], target=goal, target_declared=True,
                                          language=str(contract.get("dialogue_language") or "zh"),
                                          unit_model=unit_model, render_style=style)
            out["estimate"] = est
            out["contract"] = contract
            if est.get("warning"):
                blockers.append(str(est["warning"]))
            out["target"] = goal
            report = {**report, "runtime_estimate": {**(report.get("runtime_estimate") or {}), **est}}
        out["report"] = report
        out["blockers"] = blockers
        dens = density_targets(out.get("target") or target)
        try:
            shots = int(report.get("shots") or 0) - int((report.get("action_share") or {}).get("beats") or 0) // 2
            seconds = float(report.get("seconds") or 0)
        except (TypeError, ValueError, AttributeError):
            shots, seconds = 0, 0.0
        over = shots > dens["shots_max"] or seconds > dens["nominal_seconds_max"] + 1e-9
        out["over_caps"] = over
        out["findings"] = blockers + (["SIZE_OVER_CAP"] if over else [])
    except Exception as exc:  # noqa: BLE001 -- a pre-check never breaks the writer
        out["error"] = f"{type(exc).__name__}:{str(exc)[:200]}"
        out["findings"] = []
    return out


def sc_long_fix(estimate: dict[str, Any]) -> str:
    """RUNTIME_BAND_V1: the compress instruction with its concrete plan (screenplay_compile.runtime_long_fix)."""
    try:
        import screenplay_compile as sc  # noqa: PLC0415
        return sc.runtime_long_fix(estimate)[:1500]
    except Exception:  # noqa: BLE001
        return ""


def precheck_feedback_text(pre: dict[str, Any], ep: str, engine: Path) -> str:
    """The one targeted fix request of the pre-check (same shape as :func:`s1_feedback`, so the revision path and
    :func:`feedback_demands` read it the same way)."""
    report = pre.get("report") or {}
    L = ["引擎自检（免费、离线；和 S1 同一套硬检查，刚在你的初稿上跑完）。下面每一条 S1 都会退回改稿、多付一轮；"
         "现在就在这里一次改掉：", "", "S1 阻塞项："]
    fixes = report.get("craft_feedback_fix") or {}
    for b in pre.get("blockers") or []:
        code = str(b)
        fix = ""
        if code.startswith("SCRIPT_CRAFT_REVISE:") and ":" in code[len("SCRIPT_CRAFT_REVISE:"):]:
            fix = str(fixes.get(code.split(":")[1], ""))[:300]
        elif code.startswith("RUNTIME_ESTIMATE_LONG"):
            fix = sc_long_fix(pre.get("estimate") or {})
        elif code.startswith("RUNTIME_ESTIMATE_SHORT"):
            fix = str((report.get("runtime_estimate") or {}).get("fix") or "")[:300]
        L.append(f"- {code[:300]}" + (f"（fix: {fix}）" if fix else ""))
    L += density_feedback(report, pre.get("target"))
    est = pre.get("estimate") or {}
    if est:
        L.append(f"编译：{report.get('shots')} 镜 / {report.get('scenes')} 场；名义时长 {report.get('seconds')} s；"
                 f"估算成片 {est.get('estimated_cut_seconds')} s（目标 {est.get('target_seconds')} s）")
    recon = length_reconcile(engine, ep, report, {"cut_estimate_seconds": est.get("estimated_cut_seconds")},
                             list(pre.get("blockers") or []), pre.get("target"),
                             contract=pre.get("contract"))
    if recon:
        L = [_drop_contradicting_fix(x) for x in L] + recon
    L += prop_holder_feedback(report)
    return "\n".join(L + [""] + revision_scope_rules(ep) + [""] + delivery_rules(ep)) + "\n"


def precheck_on() -> bool:
    return str(os.environ.get("NALU_WRITER_PRECHECK") or "").strip().lower() not in ("off", "0", "false", "no")


def first_draft_precheck(ep: str, *, engine: Path, runtime: Path, post: Callable[..., dict[str, Any]] = http_post,
                         sleep: Callable[[float], None] = time.sleep, gpt_post: Callable[..., Any] | None = None
                         ) -> dict[str, Any]:
    """FIRST_DRAFT_PRECHECK_V1 on the files just written: PASS, or ONE targeted fix (do_revise with the pre-check
    feedback, recorded as ``state["precheck"]``).  Returns a short summary for the write row.  Never raises."""
    if not precheck_on():
        return {"status": "OFF"}
    try:
        scripts = scripts_dir(engine)
        texts = {n.format(ep=ep): _read(scripts / n.format(ep=ep)) for n in FILES}
        brief = _read_json(Path(runtime) / "briefs" / f"{ep}_PRODUCTION_BRIEF.json") or None
        pre = precheck_report(texts, ep, engine=engine, runtime=runtime, brief=brief,
                              target=episode_target_seconds(runtime, ep))
        summary = {"findings": list(pre.get("findings") or [])[:20], "error": pre.get("error") or ""}
        if pre.get("error") or not pre.get("findings"):
            return {"status": "ERROR" if pre.get("error") else "PASS", **summary}
        d = writer_dir(runtime, ep)
        feedback = precheck_feedback_text(pre, ep, engine)
        res = do_revise(ep, engine=engine, runtime=runtime, post=post, sleep=sleep, precheck_feedback=feedback,
                        gpt_post=gpt_post)
        return {"status": "FIXED" if res.get("status") == "OK" else str(res.get("status") or "SKIPPED"),
                "credits": res.get("credits"), "reason": res.get("reason"), **summary,
                "feedback": str(d / "precheck_feedback.txt")}
    except Exception as exc:  # noqa: BLE001
        return {"status": "ERROR", "error": f"{type(exc).__name__}:{str(exc)[:200]}"}


def _brief_target(runtime: Path, ep: str) -> Any:
    return episode_target_seconds(runtime, ep)


def density_feedback(rep: dict[str, Any], target_seconds: Any) -> list[str]:
    """The size targets, stated as numbers in every revision request, with how far the compiled script is over."""
    dens = density_targets(((rep or {}).get("runtime_estimate") or {}).get("target_seconds") or target_seconds)
    out = [f"目标（硬上限）：成片 {dens['target_seconds']:g} 秒；剧本名义时长 ≤{dens['nominal_seconds_max']:g} 秒；"
           f"合计 ≤{dens['shots_max']} 镜（镜数 = 台词句数 + （无声）镜数）。"]
    try:
        shots = int((rep or {}).get("shots") or 0)
        seconds = float((rep or {}).get("seconds") or 0)
        # a fight beat is a 2-3 s shot: it counts as half a shot against the cap (ACTION_BEATS_V1)
        beats = int(((rep or {}).get("action_share") or {}).get("beats") or 0)
        shots = max(0, shots - beats // 2)
    except (TypeError, ValueError, AttributeError):
        shots, seconds = 0, 0.0
    if shots or seconds:
        over = []
        if shots > dens["shots_max"]:
            over.append(f"镜数 {shots} 超 {shots - dens['shots_max']} 镜")
        if seconds > dens["nominal_seconds_max"] + 1e-9:
            over.append(f"名义时长 {seconds:g} 秒超 {seconds - dens['nominal_seconds_max']:.1f} 秒")
        out.append(f"现在：{shots} 镜 / 名义 {seconds:g} 秒。" + (
            ("**" + "，".join(over) + "**：删节拍、并句（删整句台词或整个无声镜），不要只压每句时长。") if over
            else "在上限内：改稿时不要加镜、不要加长。"))
    return out


def s1_feedback(engine: Path, runtime: Path, ep: str) -> str:
    """The S1 findings as the writer's revision request (blockers, pacing/integrity failures with fixes, compile)."""
    st = _read_json(Path(runtime) / "runtime" / "pipeline_state" / f"{ep}.json")
    s1 = (st.get("stages") or {}).get("S1") or {}
    det = s1.get("details") or {}
    L = ["S1 结果（引擎编译 + S1 检查）。这是给你的免费改稿要求（SCRIPT_INTEGRITY_REVISE / SCRIPT_PACING_REVISE）：",
         "按下列问题改四个剧本文件（不改门禁）。", ""]
    blockers = [str(b) for b in s1.get("blockers") or []]
    if blockers:
        L.append("S1 阻塞项：")
        L += [f"- {b[:300]}" for b in blockers[:30]]
    rep = _read_json(scripts_dir(engine) / f"{ep}_SCREENPLAY_COMPILE.json")
    L += density_feedback(rep, _brief_target(runtime, ep))
    if rep:
        rt = rep.get("runtime_estimate") or {}
        s1_est = (det.get("script_length") or {}).get("cut_estimate_seconds") \
            if isinstance(det.get("script_length"), dict) else None
        L.append(f"编译：{rep.get('shots')} 镜 / {rep.get('scenes')} 场；名义时长 {rep.get('seconds')} s；"
                 f"估算成片 {rt.get('estimated_cut_seconds')} s（目标 {rt.get('target_seconds') or _brief_target(runtime, ep)} s）"
                 + (f"；S1 按本线出片方式估算成片 {s1_est:g} s（以这个为准）"
                    if isinstance(s1_est, (int, float)) and s1_est != rt.get("estimated_cut_seconds") else ""))
        if rep.get("errors"):
            L.append("编译错误：" + "；".join(str(e) for e in rep["errors"][:20]))
        if rep.get("warnings"):
            L.append("编译警告：" + "；".join(str(w) for w in rep["warnings"][:30]))
        for code in rep.get("craft_feedback") or []:
            fix = (rep.get("craft_feedback_fix") or {}).get(str(code).split(":")[1] if ":" in str(code) else "", "")
            L.append(f"- {code}（fix: {str(fix)[:400]}）")
        s1_adv = str((det.get("script_length") or {}).get("advisory") or "") \
            if isinstance(det.get("script_length"), dict) else ""
        # RUNTIME_BAND_V1: S1 measured the cut the way this line renders it -- a compile-only warning that S1 does
        # not share is not sent (it would contradict S1's estimate)
        if rt.get("warning") and (not isinstance(s1_est, (int, float))
                                  or s1_adv.startswith(str(rt["warning"]).split(":", 1)[0])):
            L.append(f"- {rt['warning']}（fix: {str(rt.get('fix') or '')[:300]}）")
    pacing = det.get("script_pacing") or {}
    fixes = pacing.get("fixes") or {}
    rows = [str(f) for f in (pacing.get("integrity_failures") or []) + (pacing.get("failures") or [])]
    if rows:
        L.append("节奏 / 完整性检查：")
        L += [f"- {f}（fix: {str(fixes.get(f.split(':')[0], ''))[:300]}）" for f in rows[:30]]
    length = det.get("script_length") or {}
    band = (length.get("runtime_band") or {}) if isinstance(length, dict) else {}
    adv = str(length.get("advisory") or "") if isinstance(length, dict) else ""
    at = adv.find("方案（RUNTIME_BAND_V1）")
    if isinstance(band, dict) and band.get("decision") == "ROUTED" and at >= 2:
        # the blocker row above is cut at 300 characters: the concrete trim / add plan in full
        L.append("成片时长" + adv[at - 2:at + 1500])
    if isinstance(length, dict) and length.get("status") not in (None, "PASS"):
        L.append("时长：" + json.dumps({k: length.get(k) for k in ("status", "seconds", "target_seconds", "failures")
                                       if k in length}, ensure_ascii=False)[:400])
    reg = det.get("dialogue_register_gate") or {}
    if isinstance(reg, dict) and reg.get("status") not in (None, "PASS"):
        L.append("台词门：" + json.dumps(reg, ensure_ascii=False)[:600])
    staging = det.get("staging_review") or {}
    if isinstance(staging, dict) and staging.get("sent_to_writer"):  # the blocker rows above are cut at 300 characters
        L += ["拍出来会是什么样（只改站位、手上的事、走动和反应，不加台词）："]
        L += [f"- {x}" for x in (staging.get("staging") or {}).get("findings") or []]
        diffs = (staging.get("customer_lines") or {}).get("differences") or []
        if diffs:
            L += ["和客户剧本对不上的台词（照剧本改回来）："] + [f"- {x}" for x in diffs[:20]]
    recon = length_reconcile(engine, ep, rep, length if isinstance(length, dict) else {}, blockers,
                             _brief_target(runtime, ep))
    if recon:
        L = [_drop_contradicting_fix(x) for x in L] + recon
    L += rare_chars_feedback(runtime, rep)
    L += action_share_feedback(rep)
    L += prop_holder_feedback(rep)
    return "\n".join(L + [""] + revision_scope_rules(ep) + [""] + delivery_rules(ep)) + "\n"


_RUNTIME_SHORT_ROW = re.compile(r"^- (RUNTIME_ESTIMATE_SHORT:[^\s:（(]+(?:\(target [^)]*\))?)")


def _drop_contradicting_fix(line: str) -> str:
    """LENGTH_RECONCILE_V1: the RUNTIME_ESTIMATE_SHORT rows lose their "more exchanges" fix and the over-cap size
    row its "cut beats" fix; both point at the one reconciled instruction instead."""
    m = _RUNTIME_SHORT_ROW.match(line)
    if m:
        return f"- {m.group(1)}（改法见下方「时长：统一改法」）"
    if line.startswith("现在：") and "删节拍" in line:
        return line.split("：删节拍", 1)[0] + "：并句或删无声镜来降镜数，台词内容不删（见下方「时长：统一改法」）。"
    return line


def action_share_feedback(rep: dict[str, Any]) -> list[str]:
    """ACTION_BEATS_V1 (Mac line L02, owner 2026-12-08): on a fight brief whose core fight runs under 25 s, the note
    rides along with a revision request that is being sent anyway -- it never starts a round.  Never raises."""
    try:
        share = (rep or {}).get("action_share") or {}
        out = []
        if share.get("warning"):
            out.append(f"- {share['warning']}（fix: {str(share.get('fix') or '')[:400]}）")
        unsplit = share.get("unsplit") or {}
        if unsplit.get("warning"):  # fight lines the engine could not split (Mac line L02 E02)
            out.append(f"- {unsplit['warning']}（fix: {str(unsplit.get('fix') or '')[:400]}）")
        abstract = share.get("abstract") or {}
        if abstract.get("warning"):  # LITERAL_FIGHT_PROSE_V1: literary fight prose / no concrete contact
            out.append(f"- {abstract['warning']}（fix: {str(abstract.get('fix') or '')[:400]}）")
        return out
    except Exception:  # noqa: BLE001
        pass
    return []


#: PROP_HOLDER_CONTINUITY_V1: the section header of the ride-along prop holder notes (feedback_demands never reads
#: the rows under it as demands: they never start, route or re-ask a round)
PROP_HOLDER_HEAD = "道具持有人连续（顺带改，不单独开改稿轮）："


def prop_holder_feedback(rep: dict[str, Any]) -> list[str]:
    """PROP_HOLDER_CONTINUITY_V1 (焚骨宴 E11 销账纸, 2026-12-13): a prop a scene opens with in another person's hands
    than the one who last held it in an earlier scene, with no hand-over written -- rides along with a revision
    request that is being sent anyway (the first-draft self-check or an S1 round).  Never a round of its own, never
    a gate, no extra writer credits.  Never raises."""
    try:
        block = (rep or {}).get("prop_holder") or {}
        rows = [r for r in block.get("jumps") or [] if isinstance(r, dict)]
        if not rows:
            return []
        fix = str(block.get("fix") or "")[:300]
        out = ["", PROP_HOLDER_HEAD]
        for r in rows[:8]:
            src = f"{r.get('from')}（{r.get('from_where')}）" if r.get("from_where") else str(r.get("from"))
            dst = f"{r.get('to')}（{r.get('to_where')}）" if r.get("to_where") else str(r.get("to"))
            out.append(f"- PROP_HOLDER_JUMP:{r.get('scene')}:{r.get('prop')}：{r.get('from_scene') or '上一场'} 结束时在 "
                       f"{src}，{r.get('scene')} 开场却在 {dst}，中间没写交接" + (f"（fix: {fix}）" if fix else ""))
        return out
    except Exception:  # noqa: BLE001
        return []


def rare_chars_feedback(runtime: Path, rep: dict[str, Any]) -> list[str]:
    """The compile's rare-character note (owner review 2026-12-05, 焚骨宴 E03 「被褥」): rides along with a revision
    request that is being sent anyway -- it never starts a round (no extra writer credits).  A ROAN customer script
    keeps its dialogue: nothing is asked (S1 records the characters in the job's STATUS.md).  Never raises."""
    try:
        import rare_chars as _rc  # noqa: PLC0415 -- same directory
        ap = _planner()
        faithful = bool(ap is not None and ap.fidelity_mode(runtime) == ap.SCRIPT_FAITHFUL)
        return _rc.writer_note((rep or {}).get("rare_chars") or {}, faithful=faithful)
    except Exception:  # noqa: BLE001
        return []


def delivery_rules(ep: str, *, full: bool = False) -> list[str]:
    """How a revision is delivered.  Default (owner 2026-12-03, 0899 E25 cost review item 3): only the scenes that
    changed, spliced into the current screenplay by the engine -- the output tokens are most of a revision's price.
    ``full``: the whole screenplay (the retry when a scene patch does not splice cleanly)."""
    names = [n.format(ep=ep) for n in FILES]
    keep = ("动作和触碰写成独立的动作行；保留所有标记（@card/@see/@站位/@接/@关键/@演/@arc/@过场/（画面））。"
            "思考里只做简短规划，不要在思考里起草剧本，改动直接写在回复正文里。")
    if full:
        return ["交付：输出需要改动的文件，格式同前（=== FILE: 名字 === … === END ===）。",
                f"{names[2]} 这次必须输出**完整剧本**（所有场，不写 SCENES_PATCH）；其余文件要改就输出完整文件，没改的不输出。",
                keep]
    return ["交付（只输出改动，省输出）：格式同前（=== FILE: 名字 === … === END ===）。",
            f"- {names[2]}：**只输出你改动过的场**。先写一行 `=== FILE: {names[2]} ===`（这一行不能省），下一行写 "
            "SCENES_PATCH，然后每个改动的场从它的「## Snn …」标题行起"
            "整场写出（整场替换原稿同号的场；场号与原稿一致）。**没改动的场一律不要输出**，引擎原样保留。"
            "需要新增一场时用接在最后的新场号；要删场、并场、改场号或调整场序时不写 SCENES_PATCH，改为输出完整剧本。",
            "- 其余三个文件：没改就不输出；要改就输出完整文件。",
            keep]


def revision_scope_rules(ep: str) -> list[str]:
    """TARGETED_REVISE_V1 (焚骨宴 E08, 2026-12-10): round 1 rewrote four scenes wholesale and brought in two NEW hard
    fails (an entry state naming a character not in the shot; a script word that trips the antagonist check), which
    cost round 2 (33.88 cr).  Every revision request now says: change only what is listed, keep the rest verbatim,
    and keep the hard constraints the S1 contract gates check, inside the changed scenes too."""
    customer = ["- **客户剧本：台词一字不改、不加不减、顺序不动，客户写的动作都要在。** 上面的要求凡是要你加台词、加交锋、加剧情的，"
                "一律改用动作、走位、反应和手上的事来做，做不到就不动。"] if _faithful(roots()[1]) else []
    return ["改稿边界（每多一轮改稿都要多付一次费用）：", *customer,
            "- 只改上面列出的问题；没点到的场、台词、动作行和标记逐字保留，不要顺手重写整场。",
            "- 改动的地方也必须守住这几条硬约束（违反任何一条 S1 会再退回一轮）：",
            f"  · 剧本里出场、说话、被动作指向的人物都要在 {ep}_CAST_PROPS.yaml 的 cast 里登记（ID 沿用 SERIES_CARD）；"
            "新加人物同时登记，道具 owner 只写已登记的人物 ID。",
            "  · 一句台词这一镜里只有说话人和听的人入画：这句的括号动作和 @接 的 入= / 出= 不要点名第三个人"
            "（要推、拉、递给第三个人，就把这个动作写成单独的动作行）。",
            "  · 原稿没有伏击、埋伏、截人的场面，就不要新写这类动作。",
            "  · 删场、并场、改场号 = 输出完整剧本（不写 SCENES_PATCH）。"]


def _short_lines(engine: Path, ep: str, limit: int = 8, contract: dict[str, Any] | None = None
                 ) -> tuple[list[str], float, int]:
    """The shortest spoken lines of the compiled contract (S7 keeps under 3 s of them), their mean cut seconds and
    the number of dialogue shots.  ([], 0, 0) when there is no contract.  Never raises."""
    try:
        import screenplay_compile as sc  # noqa: PLC0415
        if not isinstance(contract, dict):
            contract = _read_json(scripts_dir(engine) / f"{ep}_GENERATION_CONTRACT_v1.json")
        lang = str(contract.get("dialogue_language") or "zh")
        rows = []
        for shot in contract.get("shots") or []:
            spec = shot.get("prompt_spec") if isinstance(shot.get("prompt_spec"), dict) else {}
            line = sc._clean(spec.get("dialogue") or shot.get("dialogue"))  # noqa: SLF001
            if line and line.split("：", 1)[-1].strip():
                rows.append((float(sc._cut_dialogue_seconds(line, lang)), line))  # noqa: SLF001
        if not rows:
            return [], 0.0, 0
        mean = sum(s for s, _ in rows) / len(rows)
        short = [f"「{line[:40]}」（{s:g} 秒）" for s, line in sorted(rows, key=lambda r: r[0]) if s < 3.0][:limit]
        return short, round(mean, 1), len(rows)
    except Exception:  # noqa: BLE001
        return [], 0.0, 0


def length_reconcile(engine: Path, ep: str, rep: dict[str, Any], length: dict[str, Any], blockers: list[str],
                     target: Any, contract: dict[str, Any] | None = None) -> list[str] | None:
    """LENGTH_RECONCILE_V1 (焚骨宴 E08, 2026-12-10): the same request said RUNTIME_ESTIMATE_SHORT "deepen the scenes,
    more exchanges" (cut 86-90 s < 104.5 s) AND "cut beats" (32 > 28 shots, 127 > 125 s nominal).  Both measures are
    right: every shot is charged its >= 4 s unit in the nominal sum, but the lines averaged ~10 characters (~2.5 s
    spoken), so 32 shots cut to ~88 s.  The only edit that satisfies both is FULLER LINES IN THE SAME OR FEWER SHOTS.
    When the cut is short and the size is at / over its cap, this returns that one instruction (the caller drops the
    contradicting fix texts); None otherwise."""
    rt = (rep or {}).get("runtime_estimate") or {}
    short = any(str(b).startswith("RUNTIME_ESTIMATE_SHORT") for b in blockers) or \
        str(rt.get("warning") or "").startswith("RUNTIME_ESTIMATE_SHORT")
    if not short:
        return None
    dens = density_targets(rt.get("target_seconds") or target)
    try:
        shots = int((rep or {}).get("shots") or 0)
        shots = max(0, shots - int(((rep or {}).get("action_share") or {}).get("beats") or 0) // 2)
        seconds = float((rep or {}).get("seconds") or 0)
    except (TypeError, ValueError, AttributeError):
        return None
    if shots < dens["shots_max"] - 1 and seconds < dens["nominal_seconds_max"] - 4:
        return None  # room left under the caps: the plain "deepen the scenes" fix does not contradict them
    est = length.get("cut_estimate_seconds") if isinstance(length, dict) else None
    est = float(est if est is not None else (rt.get("estimated_cut_seconds") or 0))
    try:
        import screenplay_compile as _sc  # noqa: PLC0415
        warn_ratio = float(_sc.RUNTIME_WARN_RATIO)  # RUNTIME_BAND_V1: 0.90 (was 0.95)
    except Exception:  # noqa: BLE001
        warn_ratio = 0.90
    floor = round(dens["target_seconds"] * warn_ratio, 1)
    deficit = max(0.0, round(floor - est, 1))
    lines, mean, n = _short_lines(engine, ep, contract=contract)
    out = [f"时长：统一改法（代替上面 RUNTIME_ESTIMATE_SHORT「加来回」和「删节拍」两条的 fix，两条不矛盾，只有这一种改法）："
           f"估算成片 {est:g} 秒，低于 {floor:g} 秒，还差约 {deficit:g} 秒；但镜数 {shots}/{dens['shots_max']}、名义 "
           f"{seconds:g}/{dens['nominal_seconds_max']:g} 秒已到上限，所以不能加镜，也不能删台词内容。"]
    if n:
        out.append(f"- 原因：每一镜不论台词长短都按 ≥4 秒计入名义时长，而现在 {n} 句台词平均只有 {mean:g} 秒，"
                   "短句占了一个镜位却撑不起成片时长。")
    # SHORT_CUT_ADD_TURNS_V1 (焚骨宴 E10 2026-12-12): the old ② "pad short lines to 12-16 characters" made the writer
    # lengthen all 21 lines with filler ("别的，一个字都不用你说") and add no turn; the time comes from conflict instead
    need = max(1, int(-(-deficit // 2.5)))
    out += [f"- ① 镜数不增加：超上限时把同一人相连的短句并成一句，或删一个无声镜 / 插入镜，降到 ≤{dens['shots_max']} 镜。",
            f"- ② 补时长靠交锋，不靠填字：约需补 {need} 处（每处约 2.5 秒）。做法任选："
            "(a) 把一个无声镜 / 插入镜换成一来一回的顶嘴（对方不接、反问、开价、拒绝）；"
            "(b) 把对方顶回去的半句、追问、反手一击并进同一句台词，让这一句里有一次进攻和一次回击；"
            "(c) 把一句只交代信息的短句改成一个要求、一次拒绝或一句威胁。",
            "- ③ 禁止填充字：不加客套、语气词、复述对方的话、「别的不用说」「您慢慢说」这类不推动冲突的半句；"
            "已经干脆有力的短句（「残签。」）保留原样。不加新场、不另起新事件。"]
    if lines:
        out.append("- 最短的台词（看能不能并句或换成交锋，干脆的留着）：" + "；".join(lines))
    return out


#: TAG_ONLY_TURN_V1 (焚骨宴 E10 2026-12-12): S1 asked for more turns (TOO_FEW_TURNS:1<4) and the revision only appended
#: #爽点 / #揭示 / #转折 tags to lines it left word for word -- the check counted tags, so it passed with no new turn.
#: A turn tag counts only on a line the round really wrote: new or changed words, or a line that now answers a new /
#: changed line of the same scene (an added exchange).  Tags a round attaches to an unchanged exchange are removed.
_TURN_TAG_HEADS = ("转折", "爽点", "揭示")


def _turn_tag(tag: str) -> bool:
    head, _, sub = str(tag).partition(":")
    return head in _TURN_TAG_HEADS or (head in ("攻击", "笑点") and bool(sub.strip()))


def _sp_line_key(line: str) -> tuple[tuple[str, ...], list[str]] | None:
    """(identity of a screenplay content line without its tags and parenthetical, its tags); None = not content."""
    import screenplay_compile as sc  # noqa: PLC0415
    raw = sc._strip_markup(line)
    if not raw or raw.startswith(("#", "@", "{", "```", "---", "|")):
        return None
    text, tags = sc._tags(raw)
    m = sc._DIALOGUE.match(text)
    if m and not text.startswith(("（画面）", "(画面)")):
        return ("D", m.group("pre").strip(), re.sub(r"\s+", "", m.group("line"))), tags
    return ("A", re.sub(r"\s+", "", text)), tags


def _near_old_line(key: tuple[str, ...], old_tags: dict[tuple[str, ...], set[str]]) -> tuple[str, ...] | None:
    """The old line ``key`` is a touch-up of (same speaker, >= 80 % of the words the same: 「这纸」->「这废纸」 is not a
    rewrite), else None."""
    import difflib  # noqa: PLC0415
    best, score = None, 0.0
    for k in old_tags:
        if k[0] != key[0] or k[:-1] != key[:-1]:
            continue
        r = difflib.SequenceMatcher(None, k[-1], key[-1]).ratio()
        if r > score:
            best, score = k, r
    return best if score >= 0.8 else None


def strip_tag_only_turns(old: str, new: str) -> tuple[str, list[str]]:
    """``new`` with the turn tags removed that a revision attached to unchanged lines (see TAG_ONLY_TURN_V1), and the
    list of what was removed ("<line words>:<tag>").  Never raises (returns ``new`` unchanged on any error)."""
    try:
        import screenplay_compile as sc  # noqa: PLC0415
        old_tags: dict[tuple[str, ...], set[str]] = {}
        for line in (old or "").splitlines():
            row = _sp_line_key(line)
            if row:
                old_tags.setdefault(row[0], set()).update(t for t in row[1] if _turn_tag(t))
        if not old_tags:
            return new, []
        out: list[str] = []
        removed: list[str] = []
        prev_dialogue_new = False
        for line in (new or "").splitlines(keepends=True):
            if re.match(r"^\s*#{1,3}\s*S\d", line):  # a scene heading: exchanges do not cross scenes
                prev_dialogue_new = False
                out.append(line)
                continue
            row = _sp_line_key(line.rstrip("\n"))
            if not row:
                out.append(line)
                continue
            key, tags = row
            match = key if key in old_tags else _near_old_line(key, old_tags)
            unchanged = match is not None
            added = [t for t in tags if _turn_tag(t) and t not in old_tags.get(match, set())] if unchanged else []
            if unchanged and added and not (key[0] == "D" and prev_dialogue_new):
                body = line.rstrip("\n")
                ending = line[len(body):]
                for t in added:
                    body = re.sub(r"\s+#" + re.escape(t) + r"(?=\s|$)", "", body, count=1)
                    removed.append(f"{(key[-1] or '')[:16]}:{t}")
                line = body + ending
            if key[0] == "D":
                prev_dialogue_new = not unchanged
            out.append(line)
        return ("".join(out), removed) if removed else (new, [])
    except Exception:  # noqa: BLE001 -- a guard never breaks the revision
        return new, []


def current_files_text(engine: Path, ep: str) -> str:
    """The four writer files as they stand now (after compile fixes and earlier revisions), in the output format --
    the assistant turn of a revision, so every round revises the real current script."""
    scripts = scripts_dir(engine)
    names = [n.format(ep=ep) for n in FILES]
    texts = {n: _read(scripts / n) for n in names}
    if not all(texts[n].strip() for n in names[1:]):
        return ""
    return "\n".join(f"=== FILE: {n} ===\n{texts[n].rstrip()}" for n in names if texts[n].strip()) + "\n=== END ===\n"


#: the continuation turn after a revision cut off at max_tokens (E05 2026-12-06)
REVISE_CONTINUE = ("你上一条回复在输出上限处被截断了。紧接着截断处继续输出剩下的内容：不要重复已经写出的文字，不要重新开头，"
                   "不要解释；写完后最后一行写 `=== END ===`。")
#: the reminder of the larger-cap retry when the cut-off answer had no file text yet (the budget went to thinking)
REVISE_THINK_SHORT = ("（上一次回复在思考阶段就用完了输出上限，正文一个字都没写出。思考里只做简短规划，不要在思考里起草剧本；"
                      "改动直接写在回复正文里。）")


def revise_hard_cap(cap: float, spent: float, worst: float) -> float | None:
    """LAST_REVISE_OVER_SOFT_CAP_V1 (焚骨宴 E08, 2026-12-10): the credit cap a revision the soft ``credit_cap`` refuses
    may still use -- ``credit_hard_cap`` when spent + worst fits under it, else None (Codex revises).  Round 3 of E08
    (92.32 spent + 29.76 worst > 90) went to Codex, which opened a fresh thread on the whole contract (27.8 cr); the
    same targeted patch from Opus on the cached prefix costs ~9-13."""
    hard = float(setting("credit_hard_cap", float))
    if hard <= cap or spent + worst > hard:
        return None
    return hard


def revise_max_tokens(prev_text: str) -> int:
    """The output cap of a revision: the whole current script (a patch is at most that, a full rewrite exactly that)
    plus the thinking allowance, with a 25 % margin, rounded up to 1000; never below ``revise_max_tokens`` (the
    floor), never above ``max_tokens_ceiling``.  E05 2026-12-06: the fixed 32000 cap was hit twice (thinking ate it).
    Only the tokens actually produced are billed; the cap only moves the budget's worst case."""
    need = (estimate_tokens(prev_text) + int(setting("revise_thinking_tokens", int))) * 1.25
    cap = int(-(-need // 1000) * 1000)
    return max(int(setting("revise_max_tokens", int)), min(cap, int(setting("max_tokens_ceiling", int))))


def feedback_demands(feedback: str) -> list[str]:
    """The concrete changes a revision request asks of the screenplay: the S1 blockers, the pacing / integrity
    failures, compile errors and the over-limit size line of ``s1_feedback`` ([] = nothing demanded)."""
    out: list[str] = []
    section = ""
    for raw in (feedback or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith(("S1 阻塞项", "节奏 / 完整性检查")):
            section = line
            continue
        if line.startswith("交付"):
            break
        if line.startswith(("编译错误：", "时长：", "台词门：")):
            out.append(line)
        elif line.startswith("现在：") and "**" in line:
            out.append(line.replace("**", ""))
        elif section and line.startswith("- "):
            out.append(line[2:])
        elif not line.startswith("- "):
            section = ""
    return out


def unchanged_reask(demands: list[str], ep: str) -> str:
    """The re-ask after a revision that left the screenplay unchanged although S1 demanded changes."""
    rows = "\n".join(f"- {x[:300]}" for x in demands[:12])
    return (f"你上一条回复没有改 {ep}_SCREENPLAY.md（剧本原样未动），但下面这些 S1 问题还没解决；镜数、时长、节拍、"
            "台词、场面类的问题只能在剧本里改：\n" + rows + "\n\n你必须修改剧本来解决上面每一条（用 SCENES_PATCH 只交改动的场）。"
            + "\n".join([""] + delivery_rules(ep)) + "\n" + REVISE_THINK_SHORT + "\n")


def do_revise(ep: str, *, engine: Path | None = None, runtime: Path | None = None,
              post: Callable[..., dict[str, Any]] = http_post, sleep: Callable[[float], None] = time.sleep,
              precheck_feedback: str | None = None, gpt_post: Callable[..., Any] | None = None) -> dict[str, Any]:
    """One Opus revision on the cached prefix.  REVISE_ROUTER_V1 (revise_router.py, default off): the round's
    findings are routed first -- markup / continuity / entity / size findings to one direct gpt-6.1-sol targeted
    patch (dialogue lock + free local S1 check, else back to this Opus path), dialogue findings to Opus; with the
    router on, Opus also gets the shot map and the named shots' compiled state, and a cold cache uses the small
    context instead of re-writing the whole cached prefix.  ``precheck_feedback`` (FIRST_DRAFT_PRECHECK_V1): the one targeted
    fix right after the write, from the engine's own free S1 hard checks -- recorded under ``state["precheck"]``,
    never an S1 round, never a Codex fallback (any failure keeps the draft as written and S1 runs as usual)."""
    eng, rt = roots()
    engine, runtime = Path(engine or eng), Path(runtime or rt)
    state = load_state(runtime, ep)
    pre = precheck_feedback is not None
    slot = "precheck" if pre else "revise"
    if not pre:
        prior = state.get("revise") or {}
        if prior.get("status") == "FALLBACK" and not prior.get("_reported"):
            return {**prior, "exit": EXIT_FALLBACK}  # this round is Codex's; the next round tries Opus again
        if prior.get("status") in ("OK", "FALLBACK"):  # a new S1 round: Opus revises again, up to max_revisions
            if next_revision_round(state, force=True):
                return {"status": "FALLBACK", "reason": "OPUS_REVISION_CAP", "exit": EXIT_FALLBACK}
    write = state.get("write") or {}
    d = writer_dir(runtime, ep)
    req = _read_json(d / "request.json")
    if isinstance(req.get("user"), str):  # a request stored before 2026-12-16 may still carry the owner's address
        req["user"] = without_accounts(req["user"])
    prev_text = current_files_text(engine, ep) or _read(d / "write_response.txt")
    n = 0 if pre else revisions_used(state) + 1
    tag = "" if n == 1 else str(n)
    stem = "precheck" if pre else f"revise{tag}"
    state[slot] = {"status": "RUNNING", "pid": os.getpid(), "started_at": _now(), "round": n}
    save_state(runtime, ep, state)

    def fallback(runtime: Path, ep: str, state: dict[str, Any], step: str, reason: str) -> dict[str, Any]:
        if not pre:
            return _fallback(runtime, ep, state, step, reason)
        # the pre-check fix failed: the draft stands as written, S1 checks it as before (no Codex hand-over)
        state[slot].update(status="SKIPPED", reason=reason[:400], finished_at=_now())
        save_state(runtime, ep, state)
        status_note(runtime, f"{ep} 写手初稿自检改稿未完成（{reason[:120]}），按原稿交 S1")
        return {**state[slot], "exit": EXIT_OK}
    if write.get("status") != ("RUNNING" if pre else "OK") or not req or not prev_text:
        return fallback(runtime, ep, state, slot, "NO_OPUS_DRAFT")
    if writer_model(runtime, ep) != MODEL:
        return fallback(runtime, ep, state, slot, "WRITER_MODEL_CODEX")
    key = api_key(engine, runtime)
    if not key:
        return fallback(runtime, ep, state, slot, "HOPSAPI_API_KEY_MISSING")
    feedback = precheck_feedback if pre else s1_feedback(engine, runtime, ep)
    ttl, effort = str(req.get("ttl") or setting("cache_ttl")), str(setting("effort"))
    scripts = scripts_dir(engine)
    names = [n.format(ep=ep) for n in FILES]

    def write_files(files: dict[str, str]) -> list[str]:
        """The round's files into the scripts dir (the pre-round text kept once as ``.pre_opus_*``)."""
        written = []
        for name in names:
            body_text = files.get(name)
            if not (body_text or "").strip():
                continue
            target = scripts / name
            old = _read(target)
            if name == names[3]:
                body_text = fix_source_block(body_text, req.get("info") or {}, files.get(names[1]) or
                                             _read(scripts / names[1]))
            if name.endswith(".md"):
                body_text, fixed = close_open_fences(body_text)
                if fixed:
                    status_note(runtime, f"{ep} 写手改稿 {name} 的 ``` 代码块没有收尾，已自动补上（FENCE_REPAIR_V1）")
            if old:
                keep = target.with_name(target.name + (".pre_opus_precheck" if pre else f".pre_opus_revise{tag}"))
                if not keep.exists():
                    keep.write_text(old, encoding="utf-8")
                if name == names[2]:
                    body_text, removed = strip_tag_only_turns(old, body_text)
                    if removed:
                        state[slot]["tag_only_turns_removed"] = removed[:20]
                        status_note(runtime, f"{ep} 写手改稿只给原样未改的台词贴了 {len(removed)} 个转折/爽点标签，"
                                             "不算新转折，已去掉（TAG_ONLY_TURN_V1）")
            target.write_text(body_text, encoding="utf-8")
            written.append(str(target))
        return written

    router = _rr.enabled(runtime)
    small_ctx = ""
    gpt_credits = 0.0
    gpt_written: list[str] = []
    if router:
        route = _rr.plan(feedback_demands(feedback))
        state[slot]["route"] = {"route": route["route"], "why": route["why"], "gpt": route["gpt"][:12],
                                "opus": route["opus"][:12]}
        save_state(runtime, ep, state)
        d.mkdir(parents=True, exist_ok=True)
        (d / f"{stem}_feedback.txt").write_text(feedback, encoding="utf-8")
        texts_now = {nm: _read(scripts / nm) for nm in names}
        if route["route"] in ("GPT", "GPT+OPUS"):
            mixed = route["route"] == "GPT+OPUS"
            g = _rr.gpt_round(sys.modules[__name__], ep, engine=engine, runtime=runtime, texts=texts_now,
                              feedback=_rr.filter_feedback(feedback, route["opus"]) if mixed else feedback,
                              system=req["system"], key=key, spent=float(state.get("credits_total") or 0),
                              hard_cap=float(setting("credit_hard_cap", float)), out_dir=d, stem=stem,
                              revision_round=max(1, n), post=gpt_post,
                              mixed_note=_rr.MIXED_GPT_NOTE if mixed else "")
            gpt_credits = float(g.get("credits") or 0)
            state[slot].update(credits=round(gpt_credits, 4), gpt={k: g.get(k) for k in (
                "status", "reason", "choice", "checks", "steps", "calls", "credits")})
            save_state(runtime, ep, state)
            log = {"at": _now(), "writer_round": stem, "route": route["route"], "why": route["why"],
                   "gpt": g.get("status"), "gpt_reason": str(g.get("reason") or "")[:160],
                   "gpt_credits": round(gpt_credits, 4), "choice": g.get("choice")}
            if g.get("status") == "ACCEPTED":
                changed = {nm: txt for nm, txt in (g.get("files") or {}).items() if txt != texts_now.get(nm)}
                written = write_files(changed)
                if not mixed:
                    state[slot].update(status="OK", files=written, finished_at=_now(), screenplay_delivery="GPT_PATCH",
                                       cache_untouched=True)
                    save_state(runtime, ep, state)
                    _rr.ledger_note(runtime, ep, log)
                    status_note(runtime, f"{ep} 写手改稿分流 GPT（{route['why']}）：gpt-6.1-sol 定向补丁通过台词锁和本地 S1 复检"
                                         f"（{g.get('reason')}，{gpt_credits:.2f} 积分，{len(written)} 个文件），不调 Opus")
                    if pre:
                        return {**state[slot], "exit": EXIT_OK}
                    left = 0 if revision_cap_reached(state) else max(1, int(setting("max_revisions", int)) - n)
                    status_note(runtime, f"{ep} 写手第 {n} 次改稿完成（GPT 定向补丁，{gpt_credits:.2f} 积分；"
                                         + (f"还可改 {left} 次）" if left else "之后的改稿轮由 Codex 做）"))
                    return {**state[slot], "exit": EXIT_OK}
                feedback = _rr.filter_feedback(feedback, route["gpt"], note=_rr.MIXED_OPUS_NOTE)
                gpt_written = written
                prev_text = current_files_text(engine, ep) or prev_text
                texts_now = {nm: _read(scripts / nm) for nm in names}
                status_note(runtime, f"{ep} 写手改稿分流 GPT+OPUS：GPT 补丁已收（{g.get('reason')}，{gpt_credits:.2f} 积分），"
                                     "台词类问题交 Opus")
            else:
                log["route"] = route["route"] + "->OPUS"
                status_note(runtime, f"{ep} 写手改稿分流 {route['route']}：GPT 补丁未收（{str(g.get('reason'))[:100]}，"
                                     f"{gpt_credits:.2f} 积分），整轮交 Opus 定向补丁")
            _rr.ledger_note(runtime, ep, log)
        else:
            _rr.ledger_note(runtime, ep, {"at": _now(), "writer_round": stem, "route": "OPUS", "why": route["why"]})
            status_note(runtime, f"{ep} 写手改稿分流 OPUS（{route['why']}）")
        # the Opus path: the shot map and the named shots' compiled state ride along; a cold cache -> small context
        pre_now = precheck_report(texts_now, ep, engine=engine, runtime=runtime,
                                  brief=_read_json(Path(runtime) / "briefs" / f"{ep}_PRODUCTION_BRIEF.json") or None,
                                  target=episode_target_seconds(runtime, ep))
        extra = _rr.engine_context(pre_now.get("contract"), _rr.findings_part(feedback))
        if extra:
            feedback = _rr.filter_feedback(feedback, [], note=extra)
        if _rr.cache_cold(state, ttl):
            small_ctx = _rr.build_user(sys.modules[__name__], ep, texts_now, pre_now.get("contract"), "",
                                       req["system"]).rsplit("\n\n## S1 检查问题", 1)[0]
            state[slot].update(small_context=True, cache_untouched=True)
            status_note(runtime, f"{ep} 写手改稿：缓存已过期，Opus 用最小上下文（约 {estimate_tokens(small_ctx) // 1000}k token），"
                                 "不重写整份缓存前缀")
    max_tokens = revise_max_tokens(prev_text)
    cap = float(setting("credit_cap", float))
    worst = worst_case_credits(estimate_tokens(prev_text + feedback + small_ctx) if small_ctx
                               else estimate_tokens(prev_text + feedback),
                               0 if small_ctx else estimate_tokens(req["system"] + req["user"]), max_tokens, ttl)
    spent = float(state.get("credits_total") or 0)
    if spent + worst > cap:
        hard = None if pre else revise_hard_cap(cap, spent, worst)
        if hard is None:
            return fallback(runtime, ep, state, slot, f"WRITER_BUDGET:{spent}+{worst}>{cap}")
        # LAST_REVISE_OVER_SOFT_CAP_V1: the targeted SCENES_PATCH on the cached prefix is far cheaper than a Codex
        # takeover that re-reads the whole contract; the whole round (continuations included) stays under ``hard``
        cap = hard
        state[slot]["over_soft_cap"] = {"spent": round(spent, 2), "worst": worst, "hard_cap": hard}
        save_state(runtime, ep, state)
        status_note(runtime, f"{ep} 写手第 {n} 次改稿超过软上限 {setting('credit_cap', float):g}（已用 {spent:.1f}，"
                             f"本次最多 {worst:.1f}），仍交给 Opus 做定向补丁（硬上限 {hard:g}），不转 Codex 重读全合同")
    (d / f"{stem}_feedback.txt").write_text(feedback, encoding="utf-8")
    t0 = time.time()
    total = {"credits": round(gpt_credits, 4), "usage": {}}

    def ask(text_feedback: str, suffix: str, *, history: list[dict[str, Any]] | None = None
            ) -> tuple[dict[str, Any] | None, str]:
        """One revision call on the cached prefix; (data, text), or (None, reason) when it could not be made.

        E05 2026-12-06 (焚骨宴): two revisions stopped at ``max_tokens`` and were thrown away (8.17 cr), then Codex
        rewrote the script (22.35 cr).  A ``max_tokens`` stop is no longer discarded: an answer that already carries
        file text is CONTINUED in a follow-up turn on the same cached prefix (Opus 5.5 always thinks, so the answer
        cannot be prefilled; the cut-off text is the assistant turn, "continue exactly where you stopped" the next
        user turn, and the two texts are joined); an answer with no file text yet (the budget went to thinking) is
        asked once more with a doubled cap (<= max_tokens_ceiling) and the short-thinking reminder.  Only a second
        cut-off falls back."""
        nonlocal max_tokens
        lead = ""
        if small_ctx:  # REVISE_ROUTER_V1: the cache expired -- the small context, not a new 100k+ cache write
            lead = small_ctx + "\n\n## 现在的四个文件就是上面这份；按下面的要求定向改稿\n\n"
            base = [{"role": "user", "content": lead + text_feedback}, *(history or [])]
        else:
            base = [cached_user(req["user"], ttl), {"role": "assistant", "content": prev_text},
                    {"role": "user", "content": text_feedback}, *(history or [])]
        system_text = _rr.OPUS_SMALL_SYSTEM if small_ctx else req["system"]
        messages, joined, extra = list(base), "", None
        for attempt in (1, 2):
            spent_now = float(state.get("credits_total") or 0) + total["credits"]
            if attempt == 2 and spent_now + worst_case_credits(estimate_tokens(joined + lead) + 200,
                                                               0 if small_ctx else
                                                               estimate_tokens(req["system"] + req["user"]),
                                                               max_tokens, ttl) > cap:
                return None, f"STOP_REASON:max_tokens;WRITER_BUDGET:{spent_now}>{cap}"
            body = request_body(system_text, messages, max_tokens=max_tokens, effort=effort, ttl=ttl)
            try:
                data = call(body, key, post=post, sleep=sleep)
            except WriterCallError as exc:
                return None, f"HTTP:{exc}"
            usage = data.get("usage") or {}
            cost = credits(usage, ttl)
            record_spend(ep, runtime, usage, cost, "opus_screenplay_writer.revise")
            total["credits"] = round(total["credits"] + cost, 4)
            for k, v in usage.items():
                if isinstance(v, (int, float)):
                    total["usage"][k] = total["usage"].get(k, 0) + v
            text = joined + response_text(data)
            (d / f"{stem}{suffix}_response.txt").write_text(text, encoding="utf-8")
            state[slot].update(credits=total["credits"], usage=dict(total["usage"]),
                                   stop_reason=data.get("stop_reason"), elapsed_s=round(time.time() - t0, 1),
                                   effort=effort, max_tokens=max_tokens)
            if data.get("stop_reason") == "end_turn" and attempt == 1 and not joined and not text.strip():
                # EMPTY_REPLY_V1: the turn ended with thinking only and no body at all -- ask once more with the
                # short-thinking reminder (Opus 5.5: thinking cannot be switched off and effort is already "low";
                # the reminder is the remaining lever), not the identical request
                extra = {"mode": "RETRY_EMPTY_REPLY", "max_tokens": max_tokens}
                messages = [*base[:-1], {"role": "user",
                                         "content": str(base[-1]["content"]) + "\n" + REVISE_THINK_SHORT}]
                status_note(runtime, f"{ep} 写手 {MODEL} 改稿回复只有思考没有正文，带「思考从简」提示重问一次")
                continue
            if data.get("stop_reason") == "end_turn":
                if extra:
                    state[slot].setdefault("max_tokens_recovery", []).append({**extra, "recovered": True})
                return data, text
            if data.get("stop_reason") != "max_tokens" or attempt == 2:
                if extra:
                    state[slot].setdefault("max_tokens_recovery", []).append({**extra, "recovered": False})
                return None, f"STOP_REASON:{data.get('stop_reason')}"
            if _FILE_HEAD.search(text):
                # the answer was being written: continue it (same cap, same cached prefix)
                joined = text
                extra = {"mode": "CONTINUE", "chars_before": len(text), "max_tokens": max_tokens}
                messages = [*base, {"role": "assistant", "content": text.rstrip() or "（空）"},
                            {"role": "user", "content": REVISE_CONTINUE}]
            else:
                # nothing written yet (the budget went to thinking): ask once more with a larger cap
                old_cap = max_tokens
                max_tokens = min(max(max_tokens * 2, max_tokens + 8000), int(setting("max_tokens_ceiling", int)))
                extra = {"mode": "RETRY_LARGER_CAP", "max_tokens_before": old_cap, "max_tokens": max_tokens}
                messages = [*base[:-1], {"role": "user", "content": (lead if len(base) == 1 else "") + text_feedback
                                         + "\n" + REVISE_THINK_SHORT}]
            status_note(runtime, f"{ep} 写手 {MODEL} 改稿在 max_tokens 截断（{extra['mode']}），同一缓存前缀上续写一次")
        return None, "STOP_REASON:max_tokens"  # pragma: no cover - the loop always returns

    data, text = ask(feedback, "")
    if data is None:
        return fallback(runtime, ep, state, slot, text)
    files = split_files(text)
    if salvage_headerless_screenplay(text, files, ep):
        state[slot]["header_salvaged"] = True
        status_note(runtime, f"{ep} 写手改稿的剧本补丁漏了 === FILE === 头，已按剧本收下（HEADERLESS_PATCH_V1，不再重问）")
    errors = validate(files, ep, partial=True)
    if errors:
        return fallback(runtime, ep, state, slot, "MALFORMED:" + ";".join(errors[:6]))
    current = {n: _read(scripts / n) for n in names}
    sp_text = files.get(names[2])
    demands = feedback_demands(feedback)
    if not (sp_text or "").strip() and demands and not pre:
        # E05 2026-12-06: a revision returned the outline + cast file only, the screenplay UNCHANGED, while S1 asked
        # for script changes -- the round (13.23 cr) was used up for nothing.  Asked once more, in the same
        # conversation, naming what must change; a second UNCHANGED answer is not an Opus round (Codex revises)
        state[slot]["unchanged_reask"] = {"demands": demands[:12]}
        reask = unchanged_reask(demands, ep)
        (d / f"{stem}_reask_feedback.txt").write_text(reask, encoding="utf-8")
        data2, text2 = ask(feedback, "_reask", history=[{"role": "assistant", "content": text.rstrip() or "（空）"},
                                                         {"role": "user", "content": reask}])
        if data2 is None:
            return fallback(runtime, ep, state, slot, text2)
        files2 = split_files(text2)
        salvage_headerless_screenplay(text2, files2, ep)
        errors = validate(files2, ep, partial=True)
        if errors:
            return fallback(runtime, ep, state, slot, "MALFORMED_AFTER_UNCHANGED_REASK:" + ";".join(errors[:6]))
        files = {**files, **{k: v for k, v in files2.items() if (v or "").strip()}}
        sp_text = files.get(names[2])
        data = data2
        # still unchanged: the other files are written, but the round does not count against max_revisions (the
        # next S1 round asks Opus again; S1's own round cap bounds it)
        state[slot]["unchanged_reask"]["result"] = "CHANGED" if (sp_text or "").strip() else "STILL_UNCHANGED"
        if not (sp_text or "").strip():
            state[slot]["counts_as_round"] = False
    after = {n: (files.get(n) if (files.get(n) or "").strip() else current[n]) for n in names}
    delivery = "UNCHANGED"
    if (sp_text or "").strip():
        delivery = "FULL"
        if is_scene_patch(current[names[2]], sp_text):
            merged, patched, splice_errors = splice_screenplay(
                current[names[2]], sp_text, ep=ep, cast_props=after[names[3]], series_card=after[names[0]],
                outline=after[names[1]])
            state[slot].update(patched_scenes=patched,
                                   patch_output_tokens=int((data.get("usage") or {}).get("output_tokens") or 0))
            if not splice_errors:
                files[names[2]] = merged
                delivery = "SCENES_PATCH"
            elif pre:
                return fallback(runtime, ep, state, slot, "SPLICE_FAILED:" + ";".join(splice_errors[:3]))
            else:
                # the patch does not splice cleanly: ask once more for the whole screenplay (same cached prefix)
                state[slot]["splice_errors"] = splice_errors[:8]
                retry_feedback = (feedback.rsplit("\n\n" + delivery_rules(ep)[0], 1)[0] + "\n\n"
                                  + f"（上一版的场次补丁拼不进原稿：{'；'.join(splice_errors[:4])}）\n"
                                  + "\n".join(delivery_rules(ep, full=True)) + "\n")
                (d / f"{stem}_full_feedback.txt").write_text(retry_feedback, encoding="utf-8")
                spent = float(state.get("credits_total") or 0) + total["credits"]
                worst = worst_case_credits(estimate_tokens(prev_text + retry_feedback),
                                           estimate_tokens(req["system"] + req["user"]), max_tokens, ttl)
                if spent + worst > cap:
                    return fallback(runtime, ep, state, slot,
                                    f"SPLICE_FAILED:{splice_errors[0]};WRITER_BUDGET:{spent}+{worst}>{cap}")
                data, text = ask(retry_feedback, "_full")
                if data is None:
                    return fallback(runtime, ep, state, slot, text)
                files = split_files(text)
                salvage_headerless_screenplay(text, files, ep)
                errors = validate(files, ep, partial=True)
                full_sp = files.get(names[2]) or ""
                if errors or not full_sp.strip() or is_scene_patch(current[names[2]], full_sp):
                    return fallback(runtime, ep, state, slot, "MALFORMED_AFTER_SPLICE_RETRY:"
                                    + ";".join((errors or ["SCREENPLAY_NOT_FULL"])[:6]))
                delivery = "FULL_AFTER_SPLICE_FAILED"
        if len(sc_scenes(files[names[2]])) < 1:
            return fallback(runtime, ep, state, slot, "MALFORMED:SCREENPLAY_AFTER_SPLICE")
    state[slot]["screenplay_delivery"] = delivery
    written = sorted(set(write_files(files)) | set(gpt_written))
    state[slot].update(status="OK", files=written, finished_at=_now())
    save_state(runtime, ep, state)
    if pre:
        status_note(runtime, f"{ep} 写手初稿自检：S1 硬检查问题已在同一会话改掉（{total['credits']:.1f} 积分，剧本 {delivery}），"
                             "不占 S1 改稿轮")
        return {**state[slot], "exit": EXIT_OK}
    left = 0 if revision_cap_reached(state) else max(1, int(setting("max_revisions", int)) - n)
    status_note(runtime, f"{ep} 写手 {MODEL} 第 {n} 次改稿完成（{total['credits']:.1f} 积分，{len(written)} 个文件，"
                         f"剧本 {delivery}；"
                         + (f"还可改 {left} 次）" if left else "之后的改稿轮由 Codex 做）"))
    return {**state[slot], "exit": EXIT_OK}


def sc_scenes(text: str) -> list[Any]:
    import screenplay_compile as sc  # noqa: PLC0415
    return sc.parse(text)["scenes"]


# ------------------------------------------------------------------------------------------------ detach / wait
def run_step(step: str, ep: str, chapters: list[int] | None, wait_s: float, *,
             spawn: Callable[[list[str]], Any] | None = None) -> dict[str, Any]:
    """Start (or re-attach to) the detached worker for ``step`` and wait up to ``wait_s`` for its result."""
    _, runtime = roots()
    state = load_state(runtime, ep)
    if step == "revise" and (state.get("revise") or {}).get("_reported"):
        cap = next_revision_round(state)
        if cap:
            return {"status": "FALLBACK", "reason": cap, "exit": EXIT_FALLBACK}
        save_state(runtime, ep, state)
    row = state.get(step) or {}
    if row.get("status") in ("OK", "FALLBACK"):
        return result_of(step, row, state)
    if not (row.get("status") == "RUNNING" and _alive(row.get("pid"))):
        argv = [sys.executable, str(Path(__file__).resolve()), "_worker", step, "--episode", ep]
        if chapters:
            argv += ["--chapters", ",".join(str(c) for c in chapters)]
        d = writer_dir(runtime, ep)
        d.mkdir(parents=True, exist_ok=True)
        if spawn is not None:
            pid = spawn(argv)
        else:
            with (d / f"{step}_worker.log").open("a", encoding="utf-8") as log:
                pid = subprocess.Popen(argv, stdout=log, stderr=log, stdin=subprocess.DEVNULL,  # noqa: S603
                                       start_new_session=True, cwd=str(HERE), env=dict(os.environ)).pid
        state = load_state(runtime, ep)
        if (state.get(step) or {}).get("status") not in ("OK", "FALLBACK", "RUNNING") or \
                not _alive((state.get(step) or {}).get("pid")):
            state[step] = {"status": "RUNNING", "pid": pid, "started_at": _now()}
            save_state(runtime, ep, state)
    deadline = time.time() + max(0.0, wait_s)
    while True:
        state = load_state(runtime, ep)
        row = state.get(step) or {}
        if row.get("status") in ("OK", "FALLBACK"):
            return result_of(step, row, state)
        if time.time() >= deadline:
            return {"status": "RUNNING", "step": step, "exit": EXIT_RUNNING}
        time.sleep(5)


def result_of(step: str, row: dict[str, Any], state: dict[str, Any]) -> dict[str, Any]:
    return {**{k: v for k, v in row.items() if k != "usage"}, "step": step,
            "credits_total": state.get("credits_total"),
            "exit": EXIT_OK if row.get("status") == "OK" else EXIT_FALLBACK}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("write", "revise", "status", "_worker"):
        p = sub.add_parser(name)
        if name == "_worker":
            p.add_argument("step", choices=("write", "revise"))
        p.add_argument("--episode", required=True)
        p.add_argument("--chapters", default="")
        p.add_argument("--wait", type=float, default=None)
    a = ap.parse_args(argv)
    ep = _episode(a.episode)
    if not ep:
        print(json.dumps({"status": "USAGE", "reason": "EPISODE_INVALID"}))
        return EXIT_USAGE
    chapters = [int(x) for x in re.findall(r"\d+", a.chapters or "")] or None
    if a.cmd == "status":
        _, runtime = roots()
        print(json.dumps({**load_state(runtime, ep), "writer_model": writer_model(runtime, ep),
                          "worker_running": worker_running(runtime, ep)}, ensure_ascii=False, indent=1))
        return EXIT_OK
    if a.cmd == "_worker":
        try:
            out = do_write(ep, chapters) if a.step == "write" else do_revise(ep)
        except Exception as exc:  # noqa: BLE001 -- a crash is a loud fallback, never a silent stall
            _, runtime = roots()
            out = fallback(runtime, ep, load_state(runtime, ep), a.step, f"CRASH:{type(exc).__name__}:{str(exc)[:200]}")
        print(json.dumps({k: v for k, v in out.items() if k != "usage"}, ensure_ascii=False))
        return int(out.get("exit") or 0)
    _, runtime = roots()
    if writer_model(runtime, ep) != MODEL:
        print(json.dumps({"status": "FALLBACK", "reason": "WRITER_MODEL_CODEX", "exit": EXIT_FALLBACK}))
        print("NEXT: WRITE_YOURSELF (writer_model codex; read docs/knowledge/screenwriter_brief/BRIEF.md first)")
        return EXIT_FALLBACK
    out = run_step(a.cmd, ep, chapters, setting("wait_s", float) if a.wait is None else a.wait)
    if a.cmd == "revise" and out.get("reason") == "OPUS_REVISION_CAP":
        print(json.dumps({k: v for k, v in out.items() if k != "usage"}, ensure_ascii=False))
        print(f"NEXT: REVISE_YOURSELF (this episode's {setting('max_revisions', int)} Opus revisions are used)")
        return EXIT_FALLBACK
    if a.cmd == "revise" and out.get("status") in ("OK", "FALLBACK"):
        # the round's result is handed over once; the next revise ask is a new S1 round (Opus again, up to the cap)
        state = load_state(runtime, ep)
        if isinstance(state.get("revise"), dict):
            state["revise"]["_reported"] = True
            save_state(runtime, ep, state)
    print(json.dumps({k: v for k, v in out.items() if k != "usage"}, ensure_ascii=False))
    nxt = {EXIT_OK: "NEXT: COMPILE (screenplay_compile.py <EP>, answer the EN request, then S1)",
           EXIT_FALLBACK: "NEXT: WRITE_YOURSELF (Opus writer fell back; write / revise the four files per "
                         "docs/knowledge/screenwriter_brief/BRIEF.md, then compile)",
           EXIT_RUNNING: "NEXT: RUN_AGAIN (the writer is still running; the same command re-attaches, never pays twice)"}
    print(nxt.get(int(out.get("exit") or 0), ""))
    return int(out.get("exit") or 0)


if __name__ == "__main__":
    sys.exit(main())
