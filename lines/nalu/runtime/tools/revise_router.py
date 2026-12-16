#!/usr/bin/env python3
"""REVISE_ROUTER_V1 -- route a writer revise round by what its findings ask for (owner 2026-12-11, 「可以，接进去引擎吧」).

The A/B on 焚骨宴 E08-E10 (写手改稿方式AB/结论.md, 10 real rounds): an Opus revise round costs 7.5-12 cr on a warm cache
and 28-34 cr cold, almost all of it Opus output; a gpt-6.1-sol targeted SCENES_PATCH on a ~25k-token context (one
direct call + at most one repair) costs ~1.4 cr and cleared the local S1 hard checks more often (4/8 vs 1/8).  GPT is
poor at REWRITING DIALOGUE (it changes meaning, adds filler, dropped clue lines), so:

* **GPT** (one direct call, small context) -- findings that are fixed with markup / action lines / whole-shot cuts:
  continuity (SCRIPT_CRAFT_REVISE:CONTINUITY / PERFORMANCE_UNAUTHORED / RULE_TALK), entity contract, structure
  ``*_UNDECLARED``, continuity-state, compile errors, reaction / touch / action-line / visual-beat / signature
  business, ledger rows, inserts over, and size over the cap (whole shots deleted only).
* **Opus** (the existing targeted SCENES_PATCH path) -- anything that needs dialogue rewritten: runtime short (lines
  written fuller), report lines over, line too long, dialogue register, dialogue-only / talking-head share, turn gap,
  dead gap, rule talk in lines, series-card voice; and every code this table does not know.
* **Mixed** (chosen 2026-12-11): when the GPT part carries a HARD integrity code (continuity / entity / structure /
  continuity-state / compile / size over cap -- the codes both writers kept re-introducing or overshooting) the GPT part runs first, its result is
  written, and Opus then gets only the dialogue part on the patched script ("GPT+OPUS").  Everything goes to Opus
  ("OPUS") when the GPT part is taste only (splitting buys ~nothing: Opus fixes those in the same pass) or when a
  length fix (runtime short / 时长统一改法) meets size-over-cap (one coupled instruction: fuller lines in the same or
  fewer shots -- splitting it is unsafe).
* Neutral rows (round markers, scene-merge / adaptation-density taste, the EN twin) never decide the route.

GPT's result is guarded locally, free:
* **Dialogue lock** -- every original spoken line survives verbatim (speaker + text) unless its shot is named in the
  findings, or (size over cap) it is deleted whole; lines tagged #揭示 / #转折 / #爽点 / #结尾 are never changed or
  dropped.  A violation gets ONE cheap GPT re-ask, then Opus.
* **Local S1 check** after each patch (the engine's precheck_report + director pass + continuity-state gate; pacing
  taste count as tie-break).  Hard findings left -> ONE GPT repair with the named shots' compiled cast / entry state.
  The best of original / patch / repair (fewest hard, then fewest new hard codes, then fewest taste) is kept; when it
  is not better than the original (more hard, or the same non-zero hard count), or the answer is malformed / does not
  splice, the round goes to Opus.

Switch: ``NALU_REVISE_ROUTER=on|off`` (env wins) else ``qingshan.json`` ``project.revise_router`` (default OFF).
No new gate: every failure here falls back to the existing Opus path; a GPT round counts as a normal writer round
(max_revisions, credit caps)."""
from __future__ import annotations

import calendar
import difflib
import json
import os
import re
import shutil
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Callable

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

ENV = "NALU_REVISE_ROUTER"
GPT_MODEL = "gpt-6.1-sol"
GPT_EFFORT = "medium"
GPT_MAX_TOKENS = 30000
TOOL = "opus_screenplay_writer.revise_router"
KEY_TAGS = ("揭示", "转折", "爽点", "结尾")
#: a GPT call's worst case on the ~25-30k token context: (30k in x 12 + 30k out x 60) / 1M
GPT_CALL_WORST = 2.3

# ------------------------------------------------------------------------------------------------ switch
_ON = ("on", "1", "true", "yes")
_OFF = ("off", "0", "false", "no")


def enabled(runtime: Path | None) -> bool:
    """env NALU_REVISE_ROUTER (on/off) > qingshan.json project.revise_router > OFF.  Never raises."""
    raw = str(os.environ.get(ENV) or "").strip().lower()
    if raw in _ON:
        return True
    if raw in _OFF:
        return False
    try:
        project = json.loads((Path(runtime) / "qingshan.json").read_text(encoding="utf-8")).get("project") or {}
        value = project.get("revise_router") if isinstance(project, dict) else None
    except Exception:  # noqa: BLE001
        return False
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() in _ON


# ------------------------------------------------------------------------------------------------ classify
#: codes GPT fixes with markup / action lines / whole-shot cuts (matched as prefixes of the bare code)
GPT_CODES = ("SCRIPT_CRAFT_REVISE:CONTINUITY", "SCRIPT_CRAFT_REVISE:PERFORMANCE_UNAUTHORED",
             "SCRIPT_CRAFT_REVISE:RULE_TALK", "CHARACTER_ENTITY_CONTRACT_FAIL", "CONTINUITY_STATE_CONTRACT_FAIL",
             "SCRIPT_INTEGRITY_FAIL:COMPILE", "REACTION_BEAT_UNCOVERED", "NO_TOUCH",
             "VISUAL_ACTION_TOO_LOW", "LEDGER_", "INSERT_OVER",
             "SIZE_OVER_CAP", "SCRIPT_TOO_LONG", "STATIC_REACTION", "SCRIPT_CRAFT_REVISE:CUSTOMER_LINES")
#: the GPT codes that are hard S1 integrity fails (a mixed round splits only when one of these is in the GPT part)
GPT_HARD = ("SCRIPT_CRAFT_REVISE:CONTINUITY", "CHARACTER_ENTITY_CONTRACT_FAIL", "CONTINUITY_STATE_CONTRACT_FAIL",
            "SCRIPT_INTEGRITY_FAIL:COMPILE", "SCRIPT_STRUCTURE_CONTRACT_FAIL", "COMPILE_ERRORS", "SIZE_OVER_CAP",
            "SCRIPT_TOO_LONG")
#: codes that need dialogue written / rewritten (Opus)
OPUS_CODES = ("RUNTIME_ESTIMATE_SHORT", "RUNTIME_ESTIMATE_LONG", "SCRIPT_TOO_SHORT", "LENGTH_RECONCILE", "REPORT_LINES_OVER", "LINE_TOO_LONG",
              "DIALOGUE_REGISTER", "DIALOGUE_ONLY_TOO_HIGH", "TALKING_HEAD", "TURN_GAP_TOO_LONG",
              "SCRIPT_CRAFT_REVISE:DEAD_GAP", "SCRIPT_CRAFT_REVISE:STAGING_STILL", "SCRIPT_CRAFT_REVISE:SERIES_CARD_VOICE_MISSING", "BACK_TO_BACK_MONOLOGUE",
              "TOO_FEW_TURNS", "MINOR_SAFETY_REVISE", "SCENE_TALK_ONLY")
LENGTH_CODES = ("RUNTIME_ESTIMATE_SHORT", "SCRIPT_TOO_SHORT", "LENGTH_RECONCILE")
SIZE_CODES = ("SIZE_OVER_CAP", "SCRIPT_TOO_LONG")
#: rows that never decide the route (round markers, scene-merge / adaptation taste, the EN twin)
NEUTRAL_CODES = ("SCRIPT_INTEGRITY_REVISE", "SCRIPT_PACING_REVISE", "CONVERSATION_SPLIT_ACROSS_LOCATIONS",
                 "SCENE_SPLIT_SAME_LOCATION", "ADAPTATION_TOO_DENSE", "SCREENPLAY_EN_TRANSLATION_REQUIRED",
                 # WRITER_FINDINGS_ADVISORY_V1 (2026-12-12): advisory since; a stale row never routes a round
                 "ACTION_LINES_THIN", "VISUAL_BEATS_TOO_FEW", "SIGNATURE_BUSINESS_UNUSED")
_CODE = re.compile(r"^([A-Z][A-Z0-9_]+(?::[A-Z][A-Z0-9_]+)*)")
_WRAP = ("SCRIPT_PACING_REVISE:", "SCRIPT_INTEGRITY_REVISE:")


def finding_code(row: str) -> str:
    """The bare code of one demand row ('' = not a finding).  Free-text rows of s1_feedback map to pseudo codes."""
    text = str(row or "").strip().lstrip("-").strip()
    if text.startswith("现在："):
        return "SIZE_OVER_CAP"
    if text.startswith("时长："):
        return "LENGTH_RECONCILE"
    if text.startswith("台词门："):
        return "DIALOGUE_REGISTER"
    if text.startswith("编译错误："):
        return "COMPILE_ERRORS"
    for wrap in _WRAP:  # "SCRIPT_PACING_REVISE:REACTION_BEAT_UNCOVERED:..." -> the inner code
        if text.startswith(wrap) and _CODE.match(text[len(wrap):]):
            text = text[len(wrap):]
    m = _CODE.match(text)
    return m.group(1) if m else ""


def _starts(code: str, table: tuple[str, ...]) -> bool:
    return any(code == t or code.startswith(t) for t in table)


def classify_row(row: str) -> str:
    """'gpt' | 'opus' | 'neutral' for one demand row."""
    code = finding_code(row)
    if not code or re.match(r"^E\d", code):
        return "neutral"
    if _starts(code, NEUTRAL_CODES) and not any(code.startswith(w) and len(code) > len(w) for w in _WRAP):
        return "neutral"
    if code == "COMPILE_ERRORS":
        return "gpt"
    if code.startswith("SCRIPT_STRUCTURE_CONTRACT_FAIL"):
        body = str(row).split("SCRIPT_STRUCTURE_CONTRACT_FAIL:", 1)[-1]
        codes = [c.strip() for c in re.split(r"[,\s]+", body.split("（")[0].split("(")[0]) if c.strip()]
        return "gpt" if codes and all(c.endswith("_UNDECLARED") for c in codes) else "opus"
    if _starts(code, OPUS_CODES):
        return "opus"
    if _starts(code, GPT_CODES):
        return "gpt"
    return "opus"  # unknown: the writer who knows the whole script


def plan(demands: list[str]) -> dict[str, Any]:
    """{route: GPT | OPUS | GPT+OPUS, why, gpt, opus, neutral} for the rows feedback_demands() returned."""
    out: dict[str, Any] = {"gpt": [], "opus": [], "neutral": []}
    for row in demands or []:
        out[classify_row(row)].append(str(row)[:300])
    gcodes = [finding_code(r) for r in out["gpt"]]
    ocodes = [finding_code(r) for r in out["opus"]]
    if not out["gpt"]:
        out.update(route="OPUS", why="no GPT-class finding" if out["opus"] else "nothing to route")
    elif not out["opus"]:
        out.update(route="GPT", why="markup / continuity / entity / size findings only")
    elif any(_starts(c, LENGTH_CODES) for c in ocodes) and any(_starts(c, SIZE_CODES) for c in gcodes):
        out.update(route="OPUS", why="length fix meets size-over-cap: one coupled instruction, not split")
    elif not any(_starts(c, GPT_HARD) for c in gcodes):
        out.update(route="OPUS", why="GPT part is taste only: Opus fixes it in the same dialogue pass")
    else:
        out.update(route="GPT+OPUS", why="hard markup findings to GPT first, then dialogue findings to Opus")
    return out


def _norm(text: str) -> str:
    return str(text or "").strip().replace("**", "")


def filter_feedback(feedback: str, drop: list[str], note: str = "") -> str:
    """The feedback without the rows in ``drop`` (matched on their first 120 characters; a dropped 时长： block takes
    its ``- `` detail rows with it), plus ``note`` right before the 改稿边界 / 交付 block."""
    keys = {_norm(d)[:120] for d in drop if _norm(d)}
    lines, in_block = [], False
    for raw in (feedback or "").splitlines():
        s = _norm(raw)
        body = s[2:] if s.startswith("- ") else s
        if in_block and s.startswith("- "):
            continue
        in_block = False
        if s and body[:120] in keys:
            in_block = s.startswith("时长：")
            continue
        lines.append(raw)
    text = "\n".join(lines)
    if note:
        cut = text.find("\n改稿边界")
        cut = cut if cut >= 0 else text.find("\n交付")
        text = (text[:cut] + "\n\n" + note + text[cut:]) if cut >= 0 else (text + "\n\n" + note)
    return text if text.endswith("\n") else text + "\n"


def findings_part(feedback: str) -> str:
    """The finding part of a revision request (the delivery / scope boilerplate the GPT prompt restates dropped)."""
    text = feedback or ""
    for stop in ("\n改稿边界", "\n交付"):
        i = text.find(stop)
        if i >= 0:
            text = text[:i]
    return text.strip()


# ------------------------------------------------------------------------------------------------ context
_RULE_SECTIONS = ("Reactions.", "Who is in frame.", "Props.", "Prop hand-overs", "Silent units", "Continuity (CONTINUITY_V1")


def rules_excerpt(system: str) -> str:
    """What a format fix needs from the writer's request system prompt: the brief's sections on performance, staging and
    file format (SCREENWRITER_BRIEF_V1).  A request written before the brief: the grammar, the compilation rules GPT's
    fixes touch and the anti-template table.  Neither: the first 24k characters."""
    t = system or ""
    i, j = t.find("\n## 三、"), t.find("\n## 七、")
    if 0 <= i < j:
        return t[i:j].strip()
    try:
        g0 = t.index("## Screenplay grammar")
        g1 = t.index("## Compilation", g0)
        out = [t[g0:g1]]
        s1 = t.find("## S1\n", g1)
        comp = t[g1:s1 if s1 > 0 else len(t)]
        for part in re.split(r"(?m)^(?=- \*\*)", comp):
            if any(part.startswith(f"- **{s}") for s in _RULE_SECTIONS):
                out.append(part.strip())
        a0 = t.find("## Anti-template checks")
        if a0 >= 0:
            a1 = t.find("## Cost", a0)
            out.append(t[a0:a1 if a1 > 0 else a0 + 6000])
        return "\n\n".join(out)
    except ValueError:
        return t[:24000]


def card_compact(card: str) -> str:
    m = re.search(r"(?ms)^characters:\n(.*?)(?=^\S)", (card or "") + "\nZZ:")
    return "characters:\n" + m.group(1) if m else (card or "")


def strip_source(cast: str) -> str:
    return re.sub(r"(?ms)^source:\n(?:[ \t].*\n?)*", "", cast or "")


def shot_map(contract: dict[str, Any] | None) -> str:
    """Shot id, screenplay line, start-end second, beat role and the line / silent content of every compiled shot."""
    rows, t = [], 0.0
    for s in (contract or {}).get("shots") or []:
        try:
            d = float(s.get("target_seconds") or s.get("duration_seconds") or 4)
        except (TypeError, ValueError):
            d = 4.0
        spec = s.get("prompt_spec") if isinstance(s.get("prompt_spec"), dict) else {}
        line = str(spec.get("dialogue") or s.get("dialogue") or "").replace("\n", " ")
        act = str(s.get("frame_content") or "")
        ln = (s.get("screenplay_ref") or {}).get("line_no")
        role = spec.get("beat_role") or s.get("beat_role") or ""
        rows.append(f"{s.get('shot_id')} 剧本第{ln}行 {t:5.1f}-{t + d:5.1f}s {role} | {(line or '（无声）' + act)[:40]}")
        t += d
    return "\n".join(rows)


SHOT_ID = re.compile(r"E\d+-S\d+-\d+")


def named_shot_ids(text: str) -> set[str]:
    return set(SHOT_ID.findall(text or ""))


def shot_detail(contract: dict[str, Any] | None, ids: set[str]) -> str:
    """For each named shot: its screenplay line, in-frame cast, entry state and frame (fixes
    ENTRY_STATE_NAMES_ABSENT_CHARACTER: the error code alone was not enough for either writer)."""
    out = []
    for s in (contract or {}).get("shots") or []:
        if s.get("shot_id") not in ids:
            continue
        cast = [c.get("character") for c in (s.get("prompt_spec") or {}).get("cast") or [] if isinstance(c, dict)]
        ref = s.get("screenplay_ref") or {}
        out.append(f"- {s['shot_id']}: 剧本第{ref.get('line_no')}行（{ref.get('kind')}）；入画人物={cast or '无人'}；"
                   f"起始状态=「{str(s.get('entry_state') or '')[:160]}」；画面=「{str(s.get('frame_content') or '')[:120]}」")
    if not out:
        return ""
    return ("点名镜头的编译结果（起始状态取自上一行 @接 出= 等；起始状态里点名了不在画面里的人就会报 "
            "ENTRY_STATE_NAMES_ABSENT_CHARACTER，改法：让那一行的 出= 只写这一镜入画的人/物，或把动作挪成独立动作行）：\n"
            + "\n".join(out))


GPT_SYSTEM = """你是这部竖屏短剧的改稿编辑。剧本初稿由主笔写成，已经定稿了故事、人物和台词风格；你的工作只是按引擎 S1 检查列出的问题做**定向修改**，让剧本通过检查。

硬规矩：
1. 故事、场次、人物关系、每场的事件和结局不变；没被点名的台词、动作行和标记逐字保留。
2. 只改解决问题所必需的行。能加一个动作行 / 一个 @接 / 一个 @站位 物= 解决的，就不要改台词。
3. 台词锁：没被问题点名的镜，台词一字不改；带 #揭示 / #转折 / #爽点 / #结尾 的台词一律不改、不删（标签也保留）。只有镜数 / 名义时长超上限时，可以整句删掉不带这些标签的台词或整个无声镜。
4. 剧本格式严格按「剧本格式规则」：每句台词下一行 @演 … | 声=…；动作和触碰写成独立的动作行；保留所有标记（@card/@see/@站位/@接/@关键/@演/@arc/@过场/（画面）/#标签）。
5. 出场、说话、被动作指向的人物都必须在 CAST_PROPS 的 cast 里登记；一句台词这一镜里只有说话人和听的人入画（括号动作和 @接 的 入= / 出= 不点名第三个人）；@站位 没放的道具不能在台词/动作里点名，先在 @站位 物= 或 {道具 …} 里放好；不在 @站位 里的人入画要写进场动作（走进/推门…）。
6. 镜数、名义时长有硬上限（见问题清单）：超了就删整句台词或整个无声镜；没超就不要加镜。
7. 原稿没有伏击、埋伏、截人的场面，就不要新写这类动作。不删场、不并场、不改场号。

输出格式（只输出改动，不要解释）：
=== FILE: {SP} ===
SCENES_PATCH
## Snn …（每个改动过的场，从标题行起整场写出，场号与原稿一致；没改动的场不要输出）
=== END ===
其余文件（{CP}、{OL}）只有确实要改时才输出完整文件，格式同上（=== FILE: 名字 === … === END ===）。"""

OPUS_SMALL_SYSTEM = """你是这部竖屏短剧的主笔，正在按引擎 S1 检查列出的问题对自己的剧本做**定向改稿**（缓存已过期，这一轮只附上改稿需要的材料）。

规矩：
1. 只改列出的问题；没点到的场、台词、动作行和标记逐字保留，不要顺手重写整场。故事、场次、人物关系和结局不变。
2. 写台词贴着人物卡的声口和原稿里同一人物的句式；带 #揭示 / #转折 / #爽点 / #结尾 的台词保住它的戏（可以改得更狠，不能丢掉这一拍）；补时长、补转折靠加交锋（顶回、反问、拒绝、开价），不加填充字，也不靠只贴 # 标签。
3. 剧本格式严格按「剧本格式规则」，保留所有标记；动作和触碰写成独立的动作行。
4. 出场、说话、被动作指向的人物都要在 CAST_PROPS 的 cast 里登记；一句台词这一镜里只有说话人和听的人入画。
5. 镜数、名义时长守住问题清单里的硬上限。
思考里只做简短规划，不要在思考里起草剧本，改动直接写在回复正文里。交付格式见用户消息末尾。"""


#: the GPT leg of a mixed round (the dialogue rows were taken out of its findings)
MIXED_GPT_NOTE = ("（台词类问题由主笔在下一步单独改；这一步你不要改任何台词，只修上面列出的标记 / 连续性 / 动作 / 镜数类问题。）")
#: the Opus leg of a mixed round, after the GPT patch was kept
MIXED_OPUS_NOTE = ("（标记 / 连续性 / 动作 / 镜数类问题引擎已用定向补丁改好，就是你下面看到的现稿：保留现在的 @站位 / @接 / 动作行和镜数，"
                   "只改上面列出的台词类问题。）")


def names(W: Any, ep: str) -> list[str]:
    return [n.format(ep=ep) for n in W.FILES]


def build_user(W: Any, ep: str, texts: dict[str, str], contract: dict[str, Any] | None, findings: str,
               system: str, extra: str = "") -> str:
    nm = names(W, ep)
    return "\n\n".join(x for x in [
        "## 剧本格式规则（摘录）\n" + rules_excerpt(system),
        "## 人物卡（SERIES_CARD 摘录）\n" + card_compact(texts.get(nm[0]) or ""),
        f"## 本集登记（{nm[3]}，source 块省略）\n" + strip_source(texts.get(nm[3]) or ""),
        f"## 本集大纲（{nm[1]}）\n" + (texts.get(nm[1]) or ""),
        "## 引擎编译后的镜头表（镜号 剧本行号 起止秒 节拍 | 台词或无声镜内容），用来定位问题里的镜号和时间段\n" + shot_map(contract),
        f"## 当前剧本（{nm[2]}）\n" + (texts.get(nm[2]) or ""),
        "## S1 检查问题（逐条解决；fix 是引擎给的改法）\n" + findings + (("\n\n" + extra) if extra else ""),
    ] if x)


def engine_context(contract: dict[str, Any] | None, findings: str) -> str:
    """The shot map and the named shots' compiled state, appended to an Opus revision request."""
    detail = shot_detail(contract, named_shot_ids(findings))
    return ("引擎编译结果（帮你定位问题里的镜号）：\n镜头表（镜号 剧本行号 起止秒 节拍 | 台词或无声镜内容）：\n" + shot_map(contract)
            + ("\n" + detail if detail else "")) if contract else ""


# ------------------------------------------------------------------------------------------------ dialogue lock
def dialogue_rows(screenplay: str) -> list[dict[str, Any]]:
    import screenplay_compile as sc  # noqa: PLC0415
    rows = []
    for scene in sc.parse(screenplay or "").get("scenes") or []:
        for it in scene.get("items") or []:
            if it.get("kind") == "dialogue_candidate" and str(it.get("line") or "").strip():
                tags = [str(t) for t in it.get("tags") or []]
                rows.append({"speaker": str(it.get("pre") or "").strip(), "line": str(it.get("line")).strip(),
                             "tags": tags, "line_no": it.get("line_no"),
                             "key": sorted({t.split(":")[0] for t in tags if t.split(":")[0] in KEY_TAGS})})
    return rows


def line_shots(contract: dict[str, Any] | None) -> dict[int, str]:
    out: dict[int, str] = {}
    for s in (contract or {}).get("shots") or []:
        ln = (s.get("screenplay_ref") or {}).get("line_no")
        if isinstance(ln, int) and s.get("shot_id"):
            out.setdefault(ln, str(s["shot_id"]))
    return out


def lock_violations(old_sp: str, new_sp: str, contract: dict[str, Any] | None, findings: str, *,
                    size_cap: bool) -> list[str]:
    """DIALOGUE_LOCK_V1: the original lines GPT may not change.  [] = the lock holds."""
    old, new = dialogue_rows(old_sp), dialogue_rows(new_sp)
    shots = line_shots(contract)
    named = named_shot_ids(findings)
    pool: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for r in new:
        pool.setdefault((r["speaker"], r["line"]), []).append(r)
    old_keys = {(r["speaker"], r["line"]) for r in old}
    novel = [r for r in new if (r["speaker"], r["line"]) not in old_keys]
    out = []
    for r in old:
        hit = pool.get((r["speaker"], r["line"])) or []
        if hit:
            kept = hit.pop(0)
            lost = [k for k in r["key"] if k not in kept["key"]]
            if lost:
                out.append(f"KEY_TAG_DROPPED:{r['speaker']}：{r['line'][:30]}（#{'/#'.join(lost)}）")
            continue
        sid = shots.get(r["line_no"]) or ""
        if r["key"]:
            out.append(f"KEY_LINE_CHANGED:{sid}:{r['speaker']}：{r['line'][:40]}（#{'/#'.join(r['key'])}，不许改不许删）")
            continue
        if sid and sid in named:
            continue
        rewritten = any(n["speaker"] == r["speaker"] and difflib.SequenceMatcher(None, n["line"], r["line"]).ratio() >= 0.5
                        for n in novel)
        if size_cap and not rewritten:
            continue  # deleted whole to bring the size under its cap
        out.append(f"LINE_CHANGED:{sid or '?'}:{r['speaker']}：{r['line'][:40]}（这一镜没被点名，原句逐字保留）")
    return out


# ------------------------------------------------------------------------------------------------ local check
def local_check(W: Any, texts: dict[str, str], ep: str, *, engine: Path, runtime: Path,
                revision_round: int = 1) -> dict[str, Any]:
    """The free S1 hard checks on draft texts: precheck_report (compile / entity / structure / craft continuity /
    runtime / size) + director integrity + continuity-state gate; the pacing taste failures as a count.  {hard,
    taste, shots, seconds, contract, error}.  Never raises."""
    brief = W._read_json(Path(runtime) / "briefs" / f"{ep}_PRODUCTION_BRIEF.json") or None
    pre = W.precheck_report(texts, ep, engine=engine, runtime=runtime, brief=brief,
                            target=W.episode_target_seconds(runtime, ep))
    out: dict[str, Any] = {"hard": list(pre.get("findings") or []), "taste": [], "shots": pre.get("shots"),
                           "seconds": pre.get("seconds"), "error": pre.get("error") or "",
                           "contract": pre.get("contract"), "warnings": pre.get("warnings") or []}
    contract = pre.get("contract")
    if not isinstance(contract, dict):
        out["hard"].append("NO_CONTRACT")
        return out
    try:
        import director_pass as dp  # noqa: PLC0415
        directed, rep = dp.direct(contract, force=True)
        out["hard"] += [f"DIRECTOR:{c}" for c in rep.get("integrity_failures") or []]
        contract = directed
    except Exception:  # noqa: BLE001
        pass
    try:
        from tools import continuity_state_contract_gate as cg  # noqa: PLC0415
        c = cg.evaluate(contract)
        if str(c.get("status")) != "PASS":
            out["hard"].append("CONTINUITY_STATE:" + ",".join(map(str, c.get("failures") or c.get("blockers") or []))[:200])
    except Exception:  # noqa: BLE001
        pass
    tmp = Path(tempfile.mkdtemp(prefix="rr_s1_"))
    try:
        import script_pacing_check as pace  # noqa: PLC0415
        import adaptation_planner as ap  # noqa: PLC0415
        for n in W.FILES:
            (tmp / n.format(ep=ep)).write_text(texts.get(n.format(ep=ep)) or "", encoding="utf-8")
        rep = pace.evaluate(contract, "zh", in_flight=False,
                            source_texts=pace.source_texts_for(contract, runtime, craft_profile="BILI_V1"),
                            craft_profile="BILI_V1", revision_round=revision_round,
                            fidelity=ap.fidelity_mode(runtime), canon_texts=ap.canon_texts(runtime, tmp))
        try:
            import craft_ledger as led  # noqa: PLC0415
            rep = led.s1_report(rep, contract, episode=ep, runtime_root=runtime, scripts_dir=tmp, language="zh")
        except Exception:  # noqa: BLE001
            pass
        out["taste"] = [str(f) for f in rep.get("failures") or []]
    except Exception:  # noqa: BLE001
        pass
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return out


def _codes(rows: list[str]) -> set[str]:
    return {re.split(r"[\s（(]", str(r), maxsplit=1)[0] for r in rows}


def choose(original: dict[str, Any], candidates: list[tuple[str, dict[str, Any]]]) -> tuple[str | None, str]:
    """The kept candidate name (None = none beats the original) and why.  Rank: fewest hard, fewest hard codes the
    original did not have, fewest taste; later candidates win ties.  A candidate must have fewer hard findings than
    the original when the original had any (the same hard set back means S1 rejects again), never more."""
    h0 = len(original.get("hard") or [])
    base = _codes(original.get("hard") or [])
    best, key = None, None
    for i, (name, chk) in enumerate(candidates):
        k = (len(chk.get("hard") or []), len(_codes(chk.get("hard") or []) - base), len(chk.get("taste") or []), -i)
        if key is None or k < key:
            best, key = name, k
    if best is None or key is None:
        return None, "NO_CANDIDATE"
    if key[0] > h0:
        return None, f"WORSE_THAN_ORIGINAL:{key[0]}>{h0}"
    if h0 and key[0] >= h0:
        return None, f"HARD_NOT_REDUCED:{key[0]}>={h0}"
    return best, f"hard {h0}->{key[0]}"


# ------------------------------------------------------------------------------------------------ GPT round
def apply_answer(W: Any, ep: str, base: dict[str, str], text: str) -> tuple[dict[str, str], str, list[str]]:
    """Engine splice of one answer onto ``base`` (the four texts): (after, delivery, errors)."""
    nm = names(W, ep)
    files = W.split_files(text or "")
    W.salvage_headerless_screenplay(text or "", files, ep)
    files = {k: v for k, v in files.items() if k in nm and (v or "").strip()}
    errs = W.validate(files, ep, partial=True) if files else ["REVISION_EMPTY"]
    if errs:
        return dict(base), "MALFORMED", errs
    after = {n: files.get(n) or base[n] for n in nm}
    sp = files.get(nm[2])
    if not (sp or "").strip():
        return after, ("UNCHANGED" if after == base else "OTHER_FILES"), []
    if W.is_scene_patch(base[nm[2]], sp):
        merged, _ids, errs = W.splice_screenplay(base[nm[2]], sp, ep=ep, cast_props=after[nm[3]],
                                                 series_card=after[nm[0]], outline=after[nm[1]])
        if errs:
            return dict(base), "SPLICE_FAILED", errs
        after[nm[2]] = merged
        return after, "SCENES_PATCH", []
    if W.renumbered_patch(base[nm[2]], sp) or len(W._scene_ids(sp)) != len(W._scene_ids(base[nm[2]])):
        return dict(base), "SPLICE_FAILED", ["FULL_SCREENPLAY_CHANGES_SCENES"]
    return after, "FULL", []


def gpt_round(W: Any, ep: str, *, engine: Path, runtime: Path, texts: dict[str, str], feedback: str,
              system: str, key: str, spent: float, hard_cap: float, out_dir: Path, stem: str,
              revision_round: int = 1, post: Callable[..., Any] | None = None, base_url: str = "",
              mixed_note: str = "") -> dict[str, Any]:
    """One GPT targeted round (patch, at most one dialogue-lock re-ask, at most one repair) on the four ``texts``.
    {status: ACCEPTED | FALLBACK, reason, files (the four texts kept), choice, checks, calls, credits}."""
    import direct_llm  # noqa: PLC0415
    try:
        import llm_spend  # noqa: PLC0415
        llm_spend.set_episode(ep, TOOL, environ={"NALU_RUNTIME_ROOT": str(runtime)})
    except Exception:  # noqa: BLE001
        pass
    client = direct_llm.Client(key, base_url=base_url or W.messages_url().rsplit("/messages", 1)[0],
                               episode=ep, tool=TOOL, category=W.CATEGORY,
                               **({"post": post} if post is not None else {}))
    nm = names(W, ep)
    res: dict[str, Any] = {"status": "FALLBACK", "reason": "", "files": dict(texts), "choice": "original",
                           "checks": {}, "steps": []}

    def done(status: str, reason: str) -> dict[str, Any]:
        res.update(status=status, reason=reason, calls=[{k: c.get(k) for k in ("tag", "model", "prompt_tokens",
                   "cached_tokens", "completion_tokens", "reasoning_tokens", "credits", "secs", "http_status")}
                   for c in client.calls], credits=client.credits)
        return res

    def can_pay() -> bool:
        return spent + client.credits + GPT_CALL_WORST <= hard_cap

    def ask(messages: list[dict[str, Any]], tag: str) -> str | None:
        text, row = client.chat(GPT_MODEL, messages, max_tokens=GPT_MAX_TOKENS, tag=tag, reasoning_effort=GPT_EFFORT)
        if text is not None:
            (out_dir / f"{stem}_gpt_{tag}_response.txt").write_text(text, encoding="utf-8")
        return text

    findings = findings_part(feedback) + (("\n\n" + mixed_note) if mixed_note else "")
    chk0 = local_check(W, texts, ep, engine=engine, runtime=runtime, revision_round=revision_round)
    res["checks"]["original"] = {"hard": chk0["hard"][:20], "taste": len(chk0["taste"]), "shots": chk0["shots"],
                                 "seconds": chk0["seconds"]}
    contract0 = chk0.get("contract")
    size_cap = any(finding_code(r) in SIZE_CODES for r in findings.splitlines()) or "SIZE_OVER_CAP" in chk0["hard"] \
        or bool(re.search(r"(?m)^现在：.*超", findings))
    sys_text = GPT_SYSTEM.replace("{SP}", nm[2]).replace("{CP}", nm[3]).replace("{OL}", nm[1])
    detail = shot_detail(contract0, named_shot_ids(findings))
    user = build_user(W, ep, texts, contract0, findings, system, extra=detail)
    (out_dir / f"{stem}_gpt_prompt.txt").write_text(sys_text + "\n\n=====USER=====\n" + user, encoding="utf-8")
    if not can_pay():
        return done("FALLBACK", f"WRITER_BUDGET:{spent}+{GPT_CALL_WORST}>{hard_cap}")
    msgs = [{"role": "system", "content": sys_text}, {"role": "user", "content": user}]
    text1 = ask(msgs, "patch")
    if text1 is None:
        return done("FALLBACK", "GPT_HTTP:" + str((client.calls[-1] if client.calls else {}).get("error") or "")[:160])
    cand1, deliv1, errs1 = apply_answer(W, ep, texts, text1)
    res["steps"].append({"step": "patch", "delivery": deliv1, "errors": errs1[:6]})
    if errs1:
        return done("FALLBACK", f"GPT_{deliv1}:" + ";".join(errs1[:3]))
    if deliv1 == "UNCHANGED":
        return done("FALLBACK", "GPT_UNCHANGED")
    viol = lock_violations(texts[nm[2]], cand1[nm[2]], contract0, findings, size_cap=size_cap)
    if viol:
        res["steps"].append({"step": "lock", "violations": viol[:12]})
        if not can_pay():
            return done("FALLBACK", "DIALOGUE_LOCK:" + viol[0][:120])
        reask = ("台词锁校验没过：下面这些原稿台词被你改了或删了（没被问题点名的镜，原句必须逐字保留；带 #揭示/#转折/#爽点/#结尾 的台词一律不改不删）。"
                 "把它们逐字恢复（说话人、台词原文、标签和原来一样），其余你的修改保留。用 SCENES_PATCH 只交涉及的场：\n"
                 + "\n".join(f"- {v}" for v in viol[:20]))
        text_r = ask(msgs + [{"role": "assistant", "content": text1}, {"role": "user", "content": reask}], "lock")
        if text_r is None:
            return done("FALLBACK", "DIALOGUE_LOCK:" + viol[0][:120])
        cand_r, deliv_r, errs_r = apply_answer(W, ep, cand1, text_r)
        viol2 = [] if errs_r else lock_violations(texts[nm[2]], cand_r[nm[2]], contract0, findings, size_cap=size_cap)
        res["steps"].append({"step": "lock_reask", "delivery": deliv_r, "errors": errs_r[:6], "violations": viol2[:12]})
        if errs_r or viol2:
            return done("FALLBACK", "DIALOGUE_LOCK:" + ((errs_r or viol2)[0])[:120])
        cand1 = cand_r
    chk1 = local_check(W, cand1, ep, engine=engine, runtime=runtime, revision_round=revision_round)
    res["checks"]["patch"] = {"hard": chk1["hard"][:20], "taste": len(chk1["taste"]), "shots": chk1["shots"],
                              "seconds": chk1["seconds"]}
    candidates: list[tuple[str, dict[str, Any]]] = [("patch", chk1)]
    kept = {"patch": cand1}
    if chk1["hard"] and can_pay():
        rep = ("引擎复查（免费，本地）：你的补丁合进去后还有这些硬问题，继续用 SCENES_PATCH 只交改动的场，以你上一版为底改：\n"
               + "\n".join(f"- {x}" for x in chk1["hard"][:20])
               + ("\n编译警告：" + "；".join(map(str, chk1["warnings"][:20])) if chk1.get("warnings") else "")
               + f"\n现在：{chk1['shots']} 镜 / 名义 {chk1['seconds']} 秒。")
        det = shot_detail(chk1.get("contract"), named_shot_ids(" ".join(chk1["hard"])))
        user2 = build_user(W, ep, cand1, chk1.get("contract"), findings, system) + "\n\n" + rep + (("\n" + det) if det else "")
        text2 = ask([{"role": "system", "content": sys_text}, {"role": "user", "content": user2}], "repair")
        if text2 is not None:
            cand2, deliv2, errs2 = apply_answer(W, ep, cand1, text2)
            viol3 = [] if errs2 else lock_violations(texts[nm[2]], cand2[nm[2]], contract0, findings, size_cap=size_cap)
            res["steps"].append({"step": "repair", "delivery": deliv2, "errors": errs2[:6], "violations": viol3[:12]})
            if not errs2 and not viol3 and deliv2 != "UNCHANGED":
                chk2 = local_check(W, cand2, ep, engine=engine, runtime=runtime, revision_round=revision_round)
                res["checks"]["repair"] = {"hard": chk2["hard"][:20], "taste": len(chk2["taste"]),
                                           "shots": chk2["shots"], "seconds": chk2["seconds"]}
                candidates.append(("repair", chk2))
                kept["repair"] = cand2
    name, why = choose(chk0, candidates)
    res["why"] = why
    if name is None:
        return done("FALLBACK", why)
    res["choice"] = name
    res["files"] = kept[name]
    return done("ACCEPTED", why)


# ------------------------------------------------------------------------------------------------ cache / logs
def _ts(value: Any) -> float:
    try:
        return float(calendar.timegm(time.strptime(str(value), "%Y-%m-%dT%H:%M:%SZ")))
    except (TypeError, ValueError):
        return 0.0


def cache_cold(state: dict[str, Any], ttl: str, now: float | None = None) -> bool:
    """The writer's cached prefix has expired: the last Opus call on it ended more than the TTL ago (2 min margin).
    Calls through GPT or the small context do not refresh it."""
    rows = [state.get("write"), state.get("precheck"), *(state.get("revisions") or []), state.get("revise")]
    last = 0.0
    for r in rows:
        if isinstance(r, dict) and r.get("status") == "OK" and not r.get("cache_untouched"):
            last = max(last, _ts(r.get("finished_at")))
    if not last:
        return False
    life = 3600 if ttl == "1h" else 300
    return (now if now is not None else time.time()) - last > life - 120


def ledger_note(runtime: Path, ep: str, row: dict[str, Any]) -> None:
    """The routing decision on the S1 rounds file: appended to the latest round row of S1_INTEGRITY_ROUNDS.json
    (else SCRIPT_PACING_ROUNDS.json) as ``writer_routes``; the pipeline keeps row fields.  Never raises."""
    try:
        d = Path(runtime) / "runtime" / "pipeline_logs" / ep
        for name in ("S1_INTEGRITY_ROUNDS.json", "SCRIPT_PACING_ROUNDS.json"):
            path = d / name
            if not path.is_file():
                continue
            data = json.loads(path.read_text(encoding="utf-8"))
            rows = [r for r in data.get("rounds") or [] if isinstance(r, dict)]
            if not rows:
                continue
            rows[-1].setdefault("writer_routes", []).append(row)
            tmp = path.with_name(path.name + ".tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
            os.replace(tmp, path)
            return
    except Exception:  # noqa: BLE001
        pass
