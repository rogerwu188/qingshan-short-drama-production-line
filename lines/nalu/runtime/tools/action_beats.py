#!/usr/bin/env python3
"""ACTION_BEATS_V1: a fight is played as exchanged beats, not one silent paragraph (Mac test line L02 E01, owner
review 2026-12-08: 「动作戏时长太少，道具连贯错误很多」).

L02 is a sword-fight brief (「测试重点：刀剑战斗戏」).  The 116 s cut had about 12 s of physical action: the core duel
(S02 line 83: 掷弓、抽剑、踢刀、扇剑相撞、攥腕、甩开 -- seven moves in one ``（无声）`` paragraph) compiled to ONE
silent shot of 2.5 s (``h3_scene_chunk.SILENT_SHOT_SECONDS``), and H3 drew one swing and a spark.  Dialogue took the
rest of the runtime.  The rules here:

* :func:`split_beats` -- a silent paragraph that is a fight (moves of two sides, :data:`COMBAT`) is cut into its
  beats: every sentence (。；) is one, and inside a sentence a clause that starts with a new subject (a cast name,
  他 / 她 / 两人 ...) starts the next.  At most :data:`MAX_BEATS`; a beat shorter than :data:`MIN_BEAT_CHARS` joins
  the one before it.
* :func:`beat_seconds` -- a beat plays its moves: 1.0 s + 0.5 s per clause, between :data:`BEAT_MIN_SECONDS` and
  :data:`BEAT_MAX_SECONDS` (one silent shot used to get 2.5 s whatever it held).
* :func:`plan_splits` -- the engine-made split is bounded: the extra seconds it adds to an episode stay within
  :data:`EXTRA_SECONDS_MAX` (about 14 credits at the 768p rate), the densest fight first.  Beats the writer wrote
  as separate lines are the writer's runtime, not the engine's.
* :func:`action_heavy` / :func:`action_share` -- a brief whose style / genre is a fight genre wants a core action
  run of :data:`ACTION_CORE_SECONDS_MIN` s or more; below that S1 records ``ACTION_SHARE_LOW`` and the note rides
  along with the next writer revision (free, never a round of its own, never a gate).

Pure, stdlib only.
"""
from __future__ import annotations

import re
from typing import Any, Callable, Iterable

POLICY_ID = "ACTION_BEATS_V1"
#: a move of one side on the other (zh + en); a paragraph with two beats that carry one is a fight
COMBAT = re.compile(
    r"砍|劈|刺[向入穿中进]|挑[开穿下飞起断落]|撞[出开偏上在飞得]|格[开挡住]|架[住开]|踢|踹|攥住|扣住|甩开|挣开|挣脱|"
    r"射[向出中穿]|离弦|掷|斩|扫[向过]|挡[住开下]|拔剑|抽剑|拔刀|抽刀|出刀|出剑|出掌|出拳|交手|缠斗|"
    r"击[中飞落退]|打[在中偏飞落]|钉进|削[断开落]|绊|扑[向上]|闪[开身避过]|侧身|翻身|欺身|擦出|火星|"
    r"刀光|剑光|剑锋|刀锋|剑梢|剑尖[^，。；]{0,4}(?:挑|刺|划|抵|压)|"
    # SPELL_BLADE_KINDS_V1 (2026-12-09): spell / formation / beast moves are fight moves too (L01 xianxia monster fight)
    r"结印|掐诀|施法|念咒|布阵|阵纹|六芒星|光阵|剑气|掌风|气浪|声波|音波|震飞|震退|震开|弹飞|掀飞|扫飞|龙卷|旋风|符文|光圈|阵法|锁住|甩尾|摆尾|"
    r"敲在|敲中|缠住|缠上|绞[^，。；]{0,3}脱手|绞飞|跃上|跃起|腾空|翻身而起|"
    r"尾巴[^，。；]{0,4}(?:扫|甩|抽|卷|拍)|爪[^，。；]{0,3}(?:拍|扫|撕)|利爪|扑咬|咆哮|光柱|光刃|雷光|火球|喷火|困住|"
    r"(?i:\b(?:casts?|conjures?|sonic|tornado|tail (?:sweeps?|lashes?))\b)|"
    r"(?i:\b(?:strikes?|slash(?:es)?|stabs?|punch(?:es)?|kicks?|blocks?|parr(?:y|ies)|dodges?|swings?|thrusts?|"
    r"lunges?|clash(?:es)?|shoves?|tackles?|disarms?|deflects?|fires?|shoots?|hurls?)\b)")
#: a clause that opens with a new subject starts a new beat (the cast names come from the caller)
SUBJECT_PRONOUN = re.compile(r"^(?:他|她|两人|二人|对方|众人|那人|此人|(?i:he|she|they)\b)")
SENTENCE_END = re.compile(r"(?<=[。；;！!？?])|(?<=[.!?;])\s+")
CLAUSE_END = re.compile(r"(?<=[，,、——])")
MAX_BEATS = 6
MIN_BEAT_CHARS = 6
BEAT_MIN_SECONDS = 2.0
BEAT_MAX_SECONDS = 3.0
#: the engine-made split adds at most this many seconds of H3 to an episode (1.56 cr/s at 768p ~= 15 cr, 480p ~= 10 cr)
EXTRA_SECONDS_MAX = 9.5
#: on a fight brief the split budget scales with the episode: :data:`EXTRA_SECONDS_ACTION_SHARE` of its target,
#: never below :data:`EXTRA_SECONDS_MAX`, never above :data:`EXTRA_SECONDS_ACTION_MAX` (~28 cr at 768p)
EXTRA_SECONDS_ACTION_SHARE = 0.3
EXTRA_SECONDS_ACTION_MAX = 18.0
#: the single silent shot the split replaces (h3_scene_chunk.SILENT_SHOT_SECONDS)
SINGLE_SILENT_SECONDS = 2.5
#: a fight brief: the core action run of the episode (seconds of beats the viewer sees as fighting)
ACTION_CORE_SECONDS_MIN = 25.0
ACTION_HEAVY = re.compile(r"武打|动作|打斗|武侠|格斗|战斗|对决|刀剑|剑斗|拳脚|功夫|厮杀|搏斗|斗法|法术|仙术|魔法|"
                          r"(?i:\b(?:action|fight(?:ing|s)?|martial|combat|kung ?fu|swordplay|duel|spell ?combat|"
                          r"magic battle)\b)")
#: one body changing form (化成小蛟龙): a transformation paragraph is played in its stages (light outlines the body ->
#: the shape changes -> the new form settles), each stage a beat, even with nobody else in it (SPELL_BLADE_KINDS_V1)
TRANSFORM = re.compile(r"化成|化作|化为|化身|化形|变身|幻化|现出原形|显出原形|变回人形|恢复人形|"
                       r"(?i:\b(?:transforms?|turns? into|shifts? into|morphs?)\b)")


def _clean(value: Any) -> str:
    return " ".join(str(value if value is not None else "").split())


#: NONCOMBAT_BUSINESS_V1 (焚骨宴 E10-S01-05, 2026-12-12): words of ordinary physical business that a fight also uses
#: (侧身让出半步 / 攥住袖口 / 挡住门 / 眼里闪过 / 撞上门框 / 打在窗纸上).  On their own they never make a line a fight move --
#: 「阿拾把残签收进袖口，侧身朝屋门让出半步」 became a writer fight beat and the whole quiet scene was rendered as a
#: fight (MOVEMENT_EXCHANGE_V1: "each contact visibly shakes the body", fight sound).  A real fight line carries a
#: strike / weapon / spell word; inside a scene that has one, these shots are still movement beats (h3_scene_chunk).
#: SWEEP_NOT_STRIKE_V1 (焚骨宴 E12-S04-04, 2026-12-14): 「光先扫过街边的湿石板」 / 「目光扫向门口」 -- light and eyes sweep
#: too; a lone 扫过 / 扫向 made a silent lamplight shot a fight (handheld, impact sound, "each contact shakes the body")
#: a curtain swings, somebody blocks a doorway, a lamp casts light ("Everyday finds" E03, 2026-12-17: "the curtain ...
#: swings back against the window" planned a whole family talk as a fight, 16 clips of 4-5 s)
AMBIGUOUS_BUSINESS = re.compile(r"侧身|翻身|闪过|攥住|扣住|挡[住下]|撞[上在]|打在|锁住|困住|火星|咆哮|扫[向过]|"
                                r"(?i:swings?|blocks?|casts?)")


#: PASSIVE_BURST_NOT_FIGHT_V1 (ROAN 「好物种草」 E01-S03-14, 2026-12-29): 「隔壁前门被人从外面撞开」 -- a door burst open by
#: somebody off screen is an event, not a move of anyone in the shot.  A lone passive 被…撞开 in its clause made a quiet
#: family dinner a fight scene (every silent shot of it an exchange: "each contact visibly shakes the body", impact
#: sound).  The active 「用左肩撞开会议室的门」 (L03 E02, the gunfight's opening beat) stays a move.
PASSIVE_BURST = re.compile(r"被[^，,。；;！!？?]{0,10}撞开")


def _passive_burst(text: str, match: re.Match[str]) -> bool:
    if match.group(0) != "撞开":
        return False
    start = max(text.rfind(mark, 0, match.start()) for mark in "，,。；;！!？?") + 1
    return bool(PASSIVE_BURST.search(text[start:match.end()]))


def combat_words(text: str, *, loose: bool = False) -> list[str]:
    """The fight-move words of ``text``; ordinary business words (:data:`AMBIGUOUS_BUSINESS`) and a passive
    被…撞开 (:data:`PASSIVE_BURST`) count only ``loose`` (inside a fight: 「苏长今侧身闪过」 in a duel is a move)."""
    text = _clean(text)
    return [m.group(0) for m in COMBAT.finditer(text)
            if loose or not (AMBIGUOUS_BUSINESS.fullmatch(m.group(0)) or _passive_burst(text, m))]


def is_combat(text: str, *, loose: bool = False) -> bool:
    return bool(combat_words(text, loose=loose))


def clause_count(text: str) -> int:
    return len([c for c in re.split(r"[，,、；;。！!？?]|——", _clean(text)) if c.strip()]) or 1


def beat_seconds(text: str) -> float:
    """1.0 s + 0.5 s per clause, clamped to [BEAT_MIN_SECONDS, BEAT_MAX_SECONDS], rounded to 0.5 s."""
    raw = 1.0 + 0.5 * clause_count(text)
    return max(BEAT_MIN_SECONDS, min(BEAT_MAX_SECONDS, round(raw * 2) / 2))


def _starts_with_subject(clause: str, names: Iterable[str]) -> bool:
    clause = clause.lstrip("，,、 ")
    return bool(SUBJECT_PRONOUN.match(clause)) or any(n and clause.startswith(n) for n in names)


def split_beats(text: str, names: Iterable[str] = (), *, loose: bool = False) -> list[str]:
    """The beats of an action paragraph (see the module doc); [text] when it is one beat or no fight."""
    text = _clean(text)
    names = sorted({n for n in names if n}, key=len, reverse=True)
    beats: list[str] = []
    for sentence in [s for s in SENTENCE_END.split(text) if s and s.strip()]:
        current = ""
        for clause in [c for c in CLAUSE_END.split(sentence) if c]:
            if current.strip() and _starts_with_subject(clause, names):
                beats.append(current.strip())
                current = clause
            else:
                current += clause
        if current.strip():
            beats.append(current.strip())
    merged: list[str] = []
    for beat in beats:
        if merged and len(re.sub(r"[，,。；;！!？?、\s]", "", beat)) < MIN_BEAT_CHARS:
            merged[-1] += beat
        else:
            merged.append(beat)
    while len(merged) > MAX_BEATS:  # the overflow joins the shortest neighbour pair
        i = min(range(len(merged) - 1), key=lambda k: len(merged[k]) + len(merged[k + 1]))
        merged[i:i + 2] = [merged[i] + merged[i + 1]]
    if len(merged) < 2:
        return [text]
    if sum(1 for b in merged if is_combat(b, loose=loose)) < 2 and not TRANSFORM.search(text):
        return [text]
    return merged


def plan_splits(candidates: list[dict[str, Any]], budget: float = EXTRA_SECONDS_MAX) -> dict[Any, list[str]]:
    """``candidates``: [{key, beats}] (beats from :func:`split_beats`, >= 2).  The ones granted within ``budget``
    extra seconds over the single silent shot, the densest fight first (most combat beats, then script order)."""
    order = sorted(range(len(candidates)),
                   key=lambda i: (-sum(1 for b in candidates[i]["beats"] if is_combat(b)), i))
    granted: dict[Any, list[str]] = {}
    spent = 0.0
    for i in order:
        beats = candidates[i]["beats"]
        extra = sum(beat_seconds(b) for b in beats) - SINGLE_SILENT_SECONDS
        if spent + extra <= budget + 1e-9:
            granted[candidates[i]["key"]] = beats
            spent += extra
    return granted


def split_budget(brief: dict[str, Any] | None, target_seconds: Any = None) -> float:
    """The extra seconds the engine-made split may add to an episode: :data:`EXTRA_SECONDS_MAX` (sized for a
    dialogue episode with one fight); on a fight brief 0.3 x target within [9.5, 18] s (Mac line L02 E02 2026-12-08:
    a 45 s duel piece is mostly fight lines, the 9.5 s budget split two of eight)."""
    try:
        if not action_heavy(brief):
            return EXTRA_SECONDS_MAX
        target = float(target_seconds or (brief or {}).get("target_seconds") or 0)
        return max(EXTRA_SECONDS_MAX, min(EXTRA_SECONDS_ACTION_MAX, round(EXTRA_SECONDS_ACTION_SHARE * target, 1)))
    except (TypeError, ValueError):
        return EXTRA_SECONDS_MAX


UNSPLIT_FIX = ("这些 `（无声）` 行一行写了好几拍（出招、格挡、反击挤在一行），引擎拆拍的额度已用完，它们只能拍成一个 2–3 秒的镜头，"
               "大部分动作拍不出来。把每行拆成每行一拍：一拍 = 一个人的一个动作、一次接触（视频一个 4 秒交手单元只演第一下接触，"
               "应招、反击、第二下各自单独一行），每拍点名谁、用哪件道具、打到哪里；删掉同等时长的对白或合并重复的拍，"
               "总时长不变（免费建议，不是门禁）。")


def unsplit_note(beat_split: dict[str, Any] | None, heavy: Any) -> dict[str, str]:
    """{warning, fix} naming the fight lines left unsplit for budget (``ACTION_BEATS_UNSPLIT``), {} otherwise."""
    rows = (beat_split or {}).get("skipped_budget") or [] if heavy else []
    if not rows:
        return {}
    where = ",".join(f"{r.get('scene')}:L{r.get('line_no')}({r.get('beats')}拍)" for r in rows)
    return {"warning": f"ACTION_BEATS_UNSPLIT:{where}", "fix": UNSPLIT_FIX}


def action_heavy(brief: dict[str, Any] | None) -> bool:
    """The brief asks for a fight episode (style / genre / title words)."""
    brief = brief if isinstance(brief, dict) else {}
    blob = " ".join(_clean(brief.get(k)) for k in ("style", "genre", "genre_lang", "focus", "test_focus"))
    return bool(ACTION_HEAVY.search(blob))


def action_share(shots: list[dict[str, Any]], seconds_of: Callable[[dict[str, Any]], float],
                 heavy: bool) -> dict[str, Any]:
    """{action_seconds, total_seconds, share, beats, core_run_seconds, heavy, warning}: the seconds of silent
    fight / interaction shots (a reaction close-up, an insert and the music passage are not action) and the
    longest run of them inside one scene.  ``warning`` ``ACTION_SHARE_LOW:<core>s<25s`` on a fight brief."""
    total = action = 0.0
    beats = 0
    core = run = 0.0
    last_scene = None
    for shot in shots or []:
        spec = shot.get("prompt_spec") if isinstance(shot.get("prompt_spec"), dict) else {}
        try:
            sec = float(seconds_of(shot))
        except Exception:  # noqa: BLE001
            sec = 0.0
        total += sec
        act = spec.get("action") if isinstance(spec.get("action"), dict) else {}
        line = _clean(spec.get("dialogue") or shot.get("dialogue")).split("：", 1)[-1].strip()
        role = _clean(spec.get("beat_role")).upper()
        scene = shot.get("scene_id")
        fight = (not line and role not in ("REACTION", "INSERT", "MUSIC_PASSAGE")
                 and (bool(act.get("action_beat")) or is_combat(act.get("primary_action"))))
        if scene != last_scene:
            run = 0.0
            last_scene = scene
        if fight:
            action += sec
            beats += 1
            run += sec
            core = max(core, run)
        elif line:
            run = 0.0
    warning = (f"ACTION_SHARE_LOW:{core:g}s<{ACTION_CORE_SECONDS_MIN:g}s(action {action:g}s/{total:g}s)"
               if heavy and core < ACTION_CORE_SECONDS_MIN else "")
    return {"policy": POLICY_ID, "action_seconds": round(action, 1), "total_seconds": round(total, 1),
            "share": round(action / total, 3) if total else 0.0, "beats": beats, "core_run_seconds": round(core, 1),
            "heavy": heavy, "warning": warning}


# =========================================================================== LITERAL_FIGHT_PROSE_V1
#: owner 2026-12-09 (Mac line L02, 30 s benchmark from ch36): the novel's fight prose is literary -- 「化作了肉眼难辨的残影」
#: 「神仙斗法」「惺惺相惜」「剑气之锋」「墨发如瀑」.  A shot that carries such words (or a fight beat that names no concrete
#: move or contact) gives the video model nothing to film; the result is weak.  Free advisory, never a gate or a round.
FIGURATIVE_FIGHT = re.compile(
    r"残影|虚影|幻影|肉眼难辨|看不清|难以看清|神仙斗法|惺惺相惜|势均力敌|不相上下|难分高下|难分胜负|难解难分|旗鼓相当|"
    r"你来我往|刀光剑影|剑气之锋|剑气纵横|铿锵之声不绝|不绝于耳|如瀑|如雨|如电|如风|宛如|犹如|仿佛|好似|恍若|"
    r"像是月色|似是|一般无二|打作一团|战作一团|斗在一起|缠斗在一起|几十招|数十招|上百招|过了[几数十百]+招|"
    r"(?i:\b(?:afterimages?|a blur of|evenly matched|like lightning|as if|trade blows for|dozens of moves)\b)")
#: a concrete contact / result (beyond COMBAT's move verbs): what touches what, where it lands
CONTACT = re.compile(r"打在|砸在|撞在|撞上|落在|钉在|插进|刺进|抵住|抵在|压住|压在|擦过|擦着|划开|割开|割断|挑断|挑穿|"
                     r"碰上|碰到|磕在|弹开|震开|接住|握住|抓住|夺过|踢中|踢飞|踹中|拍在|贴着|卡住|绞住|缠住|"
                     r"(?i:\b(?:hits?|lands? on|catches|grabs?|knocks?|smashes|slams?|cuts? (?:open|through)|snaps?)\b)")
FIGHT_PROSE_FIX = ("打斗写成了文学描写或概括（LITERAL_FIGHT_PROSE_V1，免费建议，不是门禁）：残影、如瀑、势均力敌、剑气之锋、"
                   "斗了几十招这类比喻和总结视频拍不出来。改成看得见的招式：每拍写谁、往哪里移动、用哪件兵器、碰到对方哪里、"
                   "看得见的结果（火星、断发、面具落地、人被撞退几步）；比喻和总结一律删掉。可以在正典内自由发明具体招式"
                   "（效果高于忠实原著），台词改成短、有力的一两句。")


def abstract_fight_lines(shots: list[dict[str, Any]], heavy: bool = True) -> list[dict[str, str]]:
    """LITERAL_FIGHT_PROSE_V1: [{shot_id, why}] -- an action line with literary / summary fight prose
    (``FIGURATIVE:<word>``), or (on a fight brief) a silent fight beat with no concrete move or contact
    (``NO_CONTACT``).  Pure; never raises."""
    out: list[dict[str, str]] = []
    for shot in shots or []:
        try:
            spec = shot.get("prompt_spec") if isinstance(shot.get("prompt_spec"), dict) else {}
            act = spec.get("action") if isinstance(spec.get("action"), dict) else {}
            text = " ".join(_clean(act.get(k)) for k in ("primary_action", "completion_state"))
            if not text:
                continue
            m = FIGURATIVE_FIGHT.search(text)
            if m:
                out.append({"shot_id": str(shot.get("shot_id") or ""), "why": f"FIGURATIVE:{m.group(0)}"})
                continue
            line = _clean(spec.get("dialogue") or shot.get("dialogue")).split("：", 1)[-1].strip()
            role = _clean(spec.get("beat_role")).upper()
            beat = bool(act.get("action_beat")) or role in ("ATTACK", "CONFRONTATION")
            if heavy and beat and not line and not (COMBAT.search(text) or CONTACT.search(text)):
                out.append({"shot_id": str(shot.get("shot_id") or ""), "why": "NO_CONTACT"})
        except Exception:  # noqa: BLE001
            continue
    return out


def abstract_note(shots: list[dict[str, Any]], heavy: bool) -> dict[str, Any]:
    """{warning, fix, shots} (``FIGHT_PROSE_ABSTRACT:<shot>(<why>),...``), {} when every fight line is concrete."""
    rows = abstract_fight_lines(shots, heavy)
    if not rows:
        return {}
    where = ",".join(f"{r['shot_id'].rsplit('-', 2)[-2] + '-' + r['shot_id'].rsplit('-', 1)[-1] if r['shot_id'].count('-') >= 2 else r['shot_id']}({r['why']})"
                     for r in rows[:12])
    return {"warning": f"FIGHT_PROSE_ABSTRACT:{where}", "fix": FIGHT_PROSE_FIX, "shots": rows}


ACTION_SHARE_FIX = ("动作戏太短（ACTION_BEATS_V1，免费建议，不是门禁）：这是打斗题材，本集核心打斗段至少 25–35 秒。把核心打斗写成"
                    " 4–6 个交替的 `（无声）` 拍，每拍单独一行：出招 → 对方应招 → 反击 → 结果，写清谁、用哪件道具、打到哪里、"
                    "对方身体怎么动；一拍只写一个动作、一次接触（视频一个 4 秒交手单元只演第一下接触，第二个动作另起一行）；"
                    "每拍行尾标 `#攻击` 或 `#爽点:CONFRONTATION`。总时长不变：删掉同等时长的对白（重复的威胁、"
                    "解释），不要加镜头总数。")
