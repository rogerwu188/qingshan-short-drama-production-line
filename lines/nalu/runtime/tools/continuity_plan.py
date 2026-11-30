#!/usr/bin/env python3
"""CONTINUITY_V1: continuity-first storyboard for SCREENPLAY_V1 (0899 E20 S03-S04 review, 2026-11-30).

Owner on 0899 E20 (「剧本分镜有点问题，还是有点不连贯」).  Start / end frames of every unit showed:

1. every 4 s unit was a static tableau (first frame ~= last frame), one person saying one line -- the cuts were slide
   changes, not cut-on-action;
2. the scene's key moment (阿拾 sees her new face) was never shown: the mirror held the OLD MAN's face, no
   point-of-view insert of her face, no reaction;
3. space / props / blocking drifted: a different room per shot, seated <-> standing flips, the scroll became a book,
   the prayer beads named in the first line were nowhere, 陈七 appeared without an entrance;
4. the lines were standalone statements, not answers; nobody reacted; nothing bridged S03 (face) to S04 (papers).

The writer now declares, in the screenplay (``docs/knowledge/SCREENPLAY_FORMAT_V1.md`` *Continuity*):

* ``@站位 阿拾=坐·案左矮凳 | 缺耳老叟=站·案右 | 物=铜镜@案上;佛珠@阿拾.右手 | 门=后方石阶``: the scene's
  geography at its first frame (who sits / stands where, the set, where every key prop is);
* ``@接 应=… | 入=… | 出=… | 物=… | 姿=…`` under a line (or a silent shot): what in the previous line this one
  answers (directing only), the action already in progress at the first frame, the action still in progress at the
  last frame, where props are at the end (``铜镜@阿拾.左手``), an explicit posture change (``阿拾=站``);
* ``@关键 看见=… | 谁=… | 反应=… | 物=…`` after the line on which a character looks: the scene's key visual moment;
* ``@过场 …`` (scenes after the first): the passage of time / space the next scene opens on.

This module (pure, stdlib) turns them into data the director pass, the keyframe and the H3 renderers use:

* :func:`ensure_key_moment` (before the shot loop): the key moment gets a point-of-view INSERT of the thing seen
  (``#插入``) right after the look and a reaction -- the seer's lead-in reaction on their next line (cheap), else a
  dedicated ``#反应`` close-up (<= 3 per episode, the owner's reaction policy); shots the writer already wrote are kept;
* :func:`apply_scene` (after the shot loop): a per-scene blocking state walked shot by shot -- positions and posture
  are inherited (seated stays seated unless an action changes it), props keep their identity and holder (a prop named
  in a line or action is staged and visible), entrances are shown, each shot's entry is the previous shot's exit
  (matched action) and every exit is an action in progress (``prompt_spec.continuity``), the first shot of a
  multi-person scene is the master, the scene bridge rides on the first shot;
* warnings (never a gate) and one ``SCRIPT_CRAFT_REVISE:CONTINUITY`` code for the writer's existing one-revision loop.
"""
from __future__ import annotations

import re
from typing import Any, Callable

SCHEMA = "nalu.continuity.v1"
CRAFT_CODE = "CONTINUITY"
#: a shot exit that is a held pose, not an action still in progress (cut-on-action needs motion at the cut)
HELD_POSE = re.compile(r"(?:停住|定住|不动|静止|凝住|僵住|站定|坐定|保持不动|一动不动|定格|停在原处|停下(?:来)?$)\s*[。.]?$")
#: action words that change posture (the subject's posture in the blocking state)
POSTURE_CHANGE = (
    (re.compile(r"起身|站起|站了起来|立起|直起身"), "standing"),
    (re.compile(r"坐下|坐回|落座|坐到"), "seated"),
    (re.compile(r"跪下|跪倒|跪在"), "kneeling"),
    (re.compile(r"躺下|倒下|倒在"), "lying"),
)
POSTURE_WORDS = (("坐", "seated"), ("站", "standing"), ("立", "standing"), ("跪", "kneeling"), ("躺", "lying"),
                 ("蹲", "crouching"), ("倚", "leaning"), ("靠", "leaning"))
POSTURE_EN = {"seated": "seated", "standing": "standing", "kneeling": "kneeling", "lying": "lying down",
              "crouching": "crouching", "leaning": "leaning"}
POSTURE_STAY_EN = {"seated": "stays seated", "standing": "stays standing", "kneeling": "stays kneeling",
                   "lying": "stays lying down", "crouching": "stays crouching", "leaning": "keeps leaning"}
#: someone arriving on screen (the screenplay lexicon's entrance words + steps / doors)
ENTRANCE = re.compile(r"走进|进门|进来|闯进|赶到|走下|走入|下到|推门|掀帘|踏进|跨进|从[^，。；]{0,8}(?:走|下|进)")
HAND_ZH = {"左手": "left", "右手": "right", "双手": "both", "两手": "both", "左": "left", "右": "right"}
HAND_EN = {"left": "left hand", "right": "right hand", "both": "both hands"}
#: a scene with this many people needs @站位; the share of shots without @接 that triggers the writer feedback
FLOW_MISSING_SHARE = 1 / 3
RESPONSE_MISSING_SHARE = 1 / 3
SET_KEYS = {"门", "出口", "入口", "案", "案上", "桌", "桌上", "窗", "床", "set", "door"}
PROP_KEYS = {"物", "道具", "props"}


# =========================================================================== parsing
def _clean(value: Any) -> str:
    return " ".join(str(value if value is not None else "").split())


def _pairs(body: str) -> list[tuple[str, str]]:
    out = []
    for part in re.split(r"\s*[|｜]\s*", str(body or "").strip()):
        key, sep, value = part.partition("=")
        if not sep:
            key, sep, value = part.partition("＝")
        if sep and key.strip() and value.strip():
            out.append((key.strip(), _clean(value)))
    return out


def parse_prop_states(text: str) -> list[dict[str, str]]:
    """``铜镜@阿拾.左手;户籍卷@案上`` -> [{name, holder (a label), hand, place}] (holder or place)."""
    rows = []
    for part in re.split(r"\s*[;；、，,]\s*", str(text or "").strip()):
        name, sep, where = part.partition("@")
        name, where = name.strip(), where.strip()
        if not name:
            continue
        row = {"name": name, "holder": "", "hand": "", "place": ""}
        if sep and where:
            who, dot, hand = where.partition(".")
            if dot and HAND_ZH.get(hand.strip()) is not None:
                row.update(holder=who.strip(), hand=HAND_ZH[hand.strip()])
            elif HAND_ZH.get(where[-2:]) and len(where) > 2 and not dot:
                row.update(holder=where[:-2], hand=HAND_ZH[where[-2:]])
            else:
                row["place"] = where
        rows.append(row)
    return rows


def posture_of(text: str) -> str:
    text = str(text or "")
    for word, posture in POSTURE_WORDS:
        if word in text[:6]:
            return posture
    return ""


def parse_blocking(body: str) -> dict[str, Any]:
    """``@站位`` body -> {people: {label: text}, props: [...], set: {key: text}}."""
    out: dict[str, Any] = {"people": {}, "props": [], "set": {}}
    for key, value in _pairs(body):
        if key in PROP_KEYS:
            out["props"].extend(parse_prop_states(value))
        elif key in SET_KEYS:
            out["set"][key] = value
        else:
            out["people"][key] = value
    return out


FLOW_KEYS = {"应": "answer", "答": "answer", "answer": "answer", "入": "in", "进": "in", "in": "in",
             "出": "out", "out": "out", "物": "props", "道具": "props", "props": "props",
             "姿": "posture", "posture": "posture"}
KEY_KEYS = {"看见": "seen", "看到": "seen", "见": "seen", "seen": "seen", "谁": "who", "who": "who",
            "反应": "reaction", "reaction": "reaction", "物": "prop", "prop": "prop"}


def parse_flow(body: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for key, value in _pairs(body):
        field = FLOW_KEYS.get(key) or FLOW_KEYS.get(key.lower())
        if field:
            out[field] = "；".join(x for x in (out.get(field), value) if x)
    return out


def parse_key(body: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for key, value in _pairs(body):
        field = KEY_KEYS.get(key) or KEY_KEYS.get(key.lower())
        if field:
            out[field] = value
    return out


# =========================================================================== key moment (before the shot loop)
def _tag_heads(shot: dict[str, Any]) -> set[str]:
    return {str(t).partition(":")[0] for t in shot.get("tags") or []}


def ensure_key_moment(shots: list[dict[str, Any]], scene: dict[str, Any], resolve: Callable[[str], str],
                      warnings: list[str]) -> list[dict[str, Any]]:
    """Guarantee the coverage of the scene's ``@关键`` moment on the grouped shots (in place; returns them).

    After the look (the shot the ``@关键`` follows): a point-of-view INSERT of the thing seen, then the seer's
    reaction -- a lead-in reaction on the seer's next line when that line follows the insert, else a dedicated
    ``#反应`` close-up.  Shots the writer already wrote there (an ``#插入`` / ``#反应`` silent shot) are kept."""
    i = 0
    while i < len(shots):
        sh = shots[i]
        key = sh.get("key")
        if not key or sh.get("key_done"):
            i += 1
            continue
        sh["key_done"] = True
        seer = resolve(key.get("who") or "") or sh.get("speaker") or ""
        if not seer:
            warnings.append(f"KEY_MOMENT_WHO_UNKNOWN:{scene['num']}")
            i += 1
            continue
        seen = _clean(key.get("seen"))
        sh.setdefault("key_moment", {"role": "LOOK", "seer": seer})
        nxt = shots[i + 1] if i + 1 < len(shots) else None
        if nxt is not None and nxt["kind"] == "silent" and "插入" in _tag_heads(nxt):
            insert = nxt
        else:
            if not seen:
                warnings.append(f"KEY_MOMENT_UNSEEN:{scene['num']}")
                i += 1
                continue
            insert = {"kind": "silent", "actions": [{"kind": "action", "text": seen, "subject": seer, "tags": [],
                                                     "line_no": sh.get("line_no"), "key_insert": True}],
                      "reactions": [], "lead_in": [], "props": [], "visual": [], "tags": ["插入", "关键"],
                      "line_no": sh.get("line_no"), "synth": "KEY_INSERT"}
            shots.insert(i + 1, insert)
            warnings.append(f"KEY_MOMENT_INSERT_ADDED:{scene['num']}")
        insert["key_moment"] = {"role": "POV_INSERT", "seer": seer, "seen": seen, "prop": _clean(key.get("prop"))}
        reaction = _clean(key.get("reaction"))
        after = shots[i + 2] if i + 2 < len(shots) else None
        if after is not None and after["kind"] == "silent" and "反应" in _tag_heads(after):
            after["key_moment"] = {"role": "REACTION", "seer": seer}
        elif after is not None and after["kind"] == "dialogue" and after.get("speaker") == seer:
            if reaction and not after.get("lead_in"):
                after["lead_in"] = [{"kind": "reaction", "who_id": seer, "text": reaction, "tags": [],
                                     "line_no": after.get("line_no"), "key_reaction": True}]
            after["key_moment"] = {"role": "REACTION", "seer": seer}
        elif reaction:
            shots.insert(i + 2, {"kind": "silent", "actions": [{"kind": "action", "text": reaction, "subject": seer,
                                                                "tags": [], "line_no": sh.get("line_no")}],
                                 "reactions": [], "lead_in": [], "props": [], "visual": [], "tags": ["反应", "关键"],
                                 "line_no": sh.get("line_no"), "synth": "KEY_REACTION",
                                 "key_moment": {"role": "REACTION", "seer": seer}})
            warnings.append(f"KEY_MOMENT_REACTION_CLOSEUP_ADDED:{scene['num']}")
        else:
            warnings.append(f"KEY_MOMENT_NO_REACTION:{scene['num']}")
        i += 2
    return shots


# =========================================================================== the per-scene walk (after the loop)
class Ctx:
    """What the walk needs from the compiler: name resolution, English twins, prop rows."""

    def __init__(self, *, resolve: Callable[[str], str], name: Callable[[str], str], en_name: Callable[[str], str],
                 translate: Callable[[str, str, str], str], prop_rows: dict[str, dict[str, Any]]) -> None:
        self.resolve = resolve
        self.name = name
        self.en_name = en_name
        self.translate = translate  # (field, zh, where) -> English ('' when unanswered)
        self.prop_rows = prop_rows

    def prop_id(self, name: str) -> str:
        name = _clean(name)
        for pid, row in self.prop_rows.items():
            names = [_clean(row.get("name"))] + [_clean(a) for a in row.get("aliases") or []]
            if name and any(n and (n == name or n in name or name in n) for n in names):
                return pid
        return ""

    def prop_names(self, pid: str) -> list[str]:
        row = self.prop_rows.get(pid) or {}
        return [n for n in [_clean(row.get("name"))] + [_clean(a) for a in row.get("aliases") or []] if n]


def _place_state(ctx: Ctx, row: dict[str, str], where: str) -> dict[str, str]:
    holder = ctx.resolve(row.get("holder") or "") if row.get("holder") else ""
    if row.get("holder") and not holder:  # "铜镜@案上" parsed as a holder when the place is a cast-less word
        return {"holder": "", "hand": "", "place": row["holder"]}
    return {"holder": holder, "hand": row.get("hand") or "", "place": "" if holder else (row.get("place") or "")}


def _english(ctx: Ctx, field: str, zh: str, where: str) -> str:
    zh = _clean(zh)
    return ctx.translate(field, zh, where) if zh else ""


def apply_scene(scene: dict[str, Any], pairs: list[tuple[dict[str, Any], dict[str, Any]]], ctx: Ctx, *,
                scene_index: int) -> dict[str, Any]:
    """Walk one compiled scene shot by shot; writes ``prompt_spec.continuity`` + the action-in-progress entry /
    exit states.  Returns {warnings, codes (craft), stats}.  Scenes without any continuity markup get only the
    warnings (and no ``continuity`` block), so a legacy screenplay compiles as before."""
    warnings: list[str] = []
    num = scene["num"]
    blocking_raw = scene.get("blocking") or {}
    bridge = _clean(scene.get("bridge"))
    authored = bool(blocking_raw.get("people") or blocking_raw.get("props") or bridge
                    or any(sh.get("flow") or sh.get("key_moment") for sh, _ in pairs))
    present_ids: list[str] = []
    for _sh, shot in pairs:
        for row in (shot.get("prompt_spec") or {}).get("cast") or []:
            cid = row.get("character_id")
            if cid and cid not in present_ids:
                present_ids.append(cid)
    stats = {"authored": authored, "shots": len(pairs), "flow_missing": 0, "held_pose": 0, "response_missing": 0,
             "lines_answering": 0}
    if not authored:
        if len(present_ids) >= 2:
            warnings.append(f"CONTINUITY_UNAUTHORED:{num}")
        return {"warnings": warnings, "codes": ["UNAUTHORED"] if len(present_ids) >= 2 else [], "stats": stats}
    # ---- the scene's first-frame state
    people: dict[str, dict[str, str]] = {}
    for label, text in (blocking_raw.get("people") or {}).items():
        cid = ctx.resolve(label)
        if not cid:
            warnings.append(f"BLOCKING_WHO_UNKNOWN:{num}:{label}")
            continue
        people[cid] = {"where": text, "posture": posture_of(text)}
    if len(present_ids) >= 2 and not people:
        warnings.append(f"BLOCKING_MISSING:{num}")
    props: dict[str, dict[str, str]] = {}
    for row in blocking_raw.get("props") or []:
        pid = ctx.prop_id(row["name"])
        if not pid:
            warnings.append(f"BLOCKING_PROP_UNDECLARED:{num}:{row['name']}")
            continue
        props[pid] = _place_state(ctx, row, num)
    set_zh = dict(blocking_raw.get("set") or {})
    if scene_index > 0 and not bridge:
        warnings.append(f"SCENE_BRIDGE_MISSING:{num}")
    on_stage = set(people)
    prev_exit = ""
    prev_exit_en = ""
    prev_shot = ""
    prev_speaker = ""
    codes: list[str] = []
    for index, (sh, shot) in enumerate(pairs):
        sid = shot["shot_id"]
        spec = shot.setdefault("prompt_spec", {})
        flow = dict(sh.get("flow") or {})
        visible = [r.get("character_id") for r in spec.get("cast") or [] if r.get("character_id")]
        texts = " ".join([_clean(a.get("text")) for a in sh.get("actions") or []] + [flow.get("in", ""),
                                                                                       flow.get("out", "")])
        line = _clean(sh.get("line"))
        speaker = sh.get("speaker") or ""
        # ---- entrances: someone on screen who was not on stage needs an entrance shown in this shot
        entrance: list[str] = []
        for cid in visible:
            if cid in on_stage or not people:
                continue
            if ENTRANCE.search(texts) and (ctx.name(cid) in texts or cid == speaker or len(visible) == 1):
                entrance.append(cid)
            else:
                warnings.append(f"ENTRANCE_UNSHOWN:{sid}:{cid}")
            on_stage.add(cid)
        start_people = {cid: dict(people.get(cid) or {}) for cid in visible}
        # ---- posture: explicit 姿=阿拾=站, else a posture verb in this shot's own action / exit
        changes: dict[str, tuple[str, str]] = {}
        for part in re.split(r"\s*[;；,，]\s*", flow.get("posture", "")):
            who, sep, value = part.partition("=")
            if not sep:
                who, sep, value = part.partition("：")
            cid = ctx.resolve(who.strip()) if sep else ""
            if cid and posture_of(value):
                changes[cid] = ((people.get(cid) or {}).get("posture", ""), posture_of(value))
        subject = (spec.get("action") or {}).get("subject_id") or speaker
        for pattern, posture in POSTURE_CHANGE:
            if subject and subject not in changes and pattern.search(texts):
                before = (people.get(subject) or {}).get("posture", "")
                if before != posture:
                    changes[subject] = (before, posture)
        for cid, (_before, after) in changes.items():
            people.setdefault(cid, {"where": "", "posture": ""})["posture"] = after
        # ---- props: named in the line / actions / flow -> staged and visible; flow 物= -> the end state
        named: list[str] = []
        blob = " ".join([line, texts] + [_clean(r.get("text")) for r in (sh.get("reactions") or [])
                                         + (sh.get("lead_in") or [])])
        for pid in ctx.prop_rows:
            if any(n in blob for n in ctx.prop_names(pid)):
                named.append(pid)
        for row in parse_prop_states(flow.get("props", "")):
            pid = ctx.prop_id(row["name"])
            if pid and pid not in named:
                named.append(pid)
        for pid in named:
            if pid not in props:
                row = ctx.prop_rows.get(pid) or {}
                owner = ctx.resolve(_clean(row.get("owner"))) or _clean(row.get("owner"))
                if line and any(n in line for n in ctx.prop_names(pid)):
                    warnings.append(f"PROP_NAMED_NOT_STAGED:{sid}:{_clean(row.get('name'))}")
                props[pid] = {"holder": owner if owner in on_stage else "",
                              "hand": HAND_ZH.get(_clean(row.get("hand")), ""),
                              "place": "" if owner in on_stage else (set_zh.get("案上") or "")}
        start_props = {pid: dict(state) for pid, state in props.items()}
        for row in parse_prop_states(flow.get("props", "")):
            pid = ctx.prop_id(row["name"])
            if pid:
                props[pid] = _place_state(ctx, row, num)
            else:
                warnings.append(f"FLOW_PROP_UNDECLARED:{sid}:{row['name']}")
        # ---- cut-on-action: entry = the action in progress (else the previous exit), exit = an action in progress
        entry_zh = _clean(flow.get("in"))
        exit_zh = _clean(flow.get("out"))
        if not entry_zh and not exit_zh and not sh.get("synth"):  # a compiler-added key shot carries the look
            stats["flow_missing"] += 1
            warnings.append(f"FLOW_MISSING:{sid}")
        if exit_zh and HELD_POSE.search(exit_zh):
            stats["held_pose"] += 1
            warnings.append(f"EXIT_HELD_POSE:{sid}")
        entry_en = _english(ctx, "flow", entry_zh, sid)
        exit_en = _english(ctx, "flow", exit_zh, sid)
        carried = not entry_zh and bool(prev_exit)
        if carried:
            entry_zh, entry_en = prev_exit, prev_exit_en
        # ---- response chain: a line after someone else's line says what it answers (directing / review only)
        if speaker and prev_speaker and prev_speaker != speaker:
            if flow.get("answer"):
                stats["lines_answering"] += 1
            else:
                stats["response_missing"] += 1
        # ---- write the shot
        key_moment = dict(sh.get("key_moment") or {})
        if key_moment.get("role") == "POV_INSERT":
            key_moment["seen_en"] = _english(ctx, "key", key_moment.get("seen", ""), sid)
        block: dict[str, Any] = {
            "schema": SCHEMA, "scene_id": shot.get("scene_id"),
            "people": {cid: {"where": state.get("where", ""), "posture": state.get("posture", ""),
                             **({"where_en": _english(ctx, "blocking", state.get("where", ""), sid)}
                                if state.get("where") else {})}
                       for cid, state in start_people.items() if state},
            "posture_changes": {cid: {"from": a, "to": b} for cid, (a, b) in changes.items()},
            "props": [_prop_row(ctx, pid, start_props.get(pid) or props[pid], props[pid], sid) for pid in named
                      if pid in props],
            "held": [_prop_row(ctx, pid, state, props[pid], sid) for pid, state in start_props.items()
                     if state.get("holder") in visible and pid not in named],
            **({"entry": entry_zh} if entry_zh else {}), **({"entry_en": entry_en} if entry_en else {}),
            **({"exit": exit_zh} if exit_zh else {}), **({"exit_en": exit_en} if exit_en else {}),
            **({"entry_carried_from": prev_shot} if carried and prev_shot else {}),
            **({"answers": flow["answer"]} if flow.get("answer") else {}),
            **({"entrance": entrance} if entrance else {}),
            **({"key_moment": key_moment} if key_moment else {}),
        }
        if index == 0:
            block["master"] = len([c for c in people if c in present_ids]) >= 2 and \
                key_moment.get("role") != "POV_INSERT"
            block["master_people"] = [c for c in people if c in present_ids]
            if set_zh:
                block["set"] = set_zh
                block["set_en"] = {k: _english(ctx, "blocking", v, sid) for k, v in set_zh.items()}
            if bridge:
                block["bridge"] = bridge
                block["bridge_en"] = _english(ctx, "bridge", bridge, sid)
        spec["continuity"] = block
        # the action-in-progress states reach the keyframe (entry) and every exit check (completion)
        if entry_zh:
            head = "承上一拍动作：" if carried else "动作进行中："
            shot["entry_state"] = shot["first_frame_motion_state"] = head + entry_zh.rstrip("。")
            spec.setdefault("action", {})["start_state"] = shot["entry_state"]
        if exit_zh:
            shot["completion_state"] = "收在动作中：" + exit_zh.rstrip("。")
            spec.setdefault("action", {})["completion_state"] = shot["completion_state"]
        for holder in (shot, spec.get("action") or {}):
            ev = holder.get("state_delta_evidence")
            if isinstance(ev, dict):
                for row in ev.values():
                    if isinstance(row, dict):
                        row.update(entry=shot["entry_state"], exit=shot["completion_state"])
        if key_moment.get("role") == "POV_INSERT":
            cam = spec.setdefault("camera_plan", {})
            cam.update(shot_scale="CLOSE_UP", scale_source="continuity_key_insert")
            seer_name = ctx.name(key_moment.get("seer") or "")
            cam["start_framing"] = cam["end_framing"] = f"{seer_name}的视线特写：{key_moment.get('seen') or ''}"
            if key_moment.get("seen_en"):
                cam["start_framing_en"] = f"what {ctx.en_name(key_moment.get('seer') or '')} sees: {key_moment['seen_en']}"
            shot["shot_size"] = "CLOSE_UP"
            spec["beat_role"] = "INSERT"
        elif entrance:
            cam = spec.setdefault("camera_plan", {})
            cam.update(shot_scale="MEDIUM_WIDE", scale_source="continuity_entrance")
            shot["shot_size"] = "MEDIUM_WIDE"
        # the shot's props carry the CURRENT holder / hand (a prop handed over stays in the new hand)
        refs = spec.get("props") or []
        for ref in refs:
            state = start_props.get(ref.get("prop_id")) or props.get(ref.get("prop_id"))
            if state and state.get("holder"):
                ref.update(owner_id=state["holder"], owner_name=ctx.name(state["holder"]),
                           **({"hand": state["hand"]} if state.get("hand") else {}))
            elif state and state.get("place"):
                ref.pop("owner_id", None)
                ref.pop("owner_name", None)
                ref["place"] = state["place"]
        known = {r.get("prop_id") for r in refs}
        for pid in named:
            if pid not in known:
                row = ctx.prop_rows.get(pid) or {}
                state = start_props.get(pid) or props.get(pid) or {}
                refs.append({"prop": _clean(row.get("name")), "prop_id": pid, "entity_id": pid,
                             **({"owner_id": state["holder"], "owner_name": ctx.name(state["holder"])}
                                if state.get("holder") else {}),
                             **({"hand": state["hand"]} if state.get("hand") else {}),
                             **({"place": state["place"]} if state.get("place") else {}),
                             "continuity_staged": True})
        spec["props"] = refs
        for cid in entrance:  # the newcomer is on stage from here on (standing unless an action changes it)
            people.setdefault(cid, {"where": "", "posture": "standing"})
        prev_exit, prev_exit_en, prev_shot = exit_zh, exit_en, sid
        if speaker:
            prev_speaker = speaker
    # ---- exchanges: >= 2 consecutive lines between two people need >= 1 in-frame listener reaction
    run: list[dict[str, Any]] = []
    runs: list[list[dict[str, Any]]] = []
    for sh, shot in pairs:
        if sh["kind"] != "dialogue":
            continue
        pair = {sh.get("speaker"), (shot.get("prompt_spec") or {}).get("role_semantic_disambiguation", {})
                .get("dialogue_listener_id")}
        if run and pair != run[-1]["pair"]:
            runs.append(run)
            run = []
        run.append({"pair": pair, "shot": shot})
    if run:
        runs.append(run)
    for rows in runs:
        if len(rows) < 2:
            continue
        reacted = any(((r["shot"].get("prompt_spec") or {}).get("action") or {}).get("listener_reaction")
                      and len((r["shot"].get("prompt_spec") or {}).get("cast") or []) >= 2 for r in rows)
        if not reacted:
            warnings.append(f"EXCHANGE_NO_LISTENER_REACTION:{rows[0]['shot']['shot_id']}")
            codes.append("EXCHANGE_NO_LISTENER_REACTION")
    lines = sum(1 for sh, _ in pairs if sh["kind"] == "dialogue")
    if stats["flow_missing"] and stats["flow_missing"] > len(pairs) * FLOW_MISSING_SHARE:
        codes.append("FLOW_MISSING")
    if stats["held_pose"]:
        codes.append("EXIT_HELD_POSE")
    answers_owed = stats["response_missing"] + stats["lines_answering"]
    if answers_owed >= 2 and stats["response_missing"] > answers_owed * RESPONSE_MISSING_SHARE:
        warnings.append(f"RESPONSE_CHAIN_UNDECLARED:{num}:{stats['response_missing']}/{answers_owed}")
        codes.append("RESPONSE_CHAIN_UNDECLARED")
    if any(w.startswith(("ENTRANCE_UNSHOWN", "BLOCKING_MISSING", "PROP_NAMED_NOT_STAGED")) for w in warnings):
        codes.extend(w.split(":")[0] for w in warnings
                     if w.startswith(("ENTRANCE_UNSHOWN", "BLOCKING_MISSING", "PROP_NAMED_NOT_STAGED")))
    if scene_index > 0 and not bridge:
        codes.append("SCENE_BRIDGE_MISSING")
    stats["lines"] = lines
    return {"warnings": warnings, "codes": list(dict.fromkeys(codes)), "stats": stats}


def _prop_row(ctx: Ctx, pid: str, start: dict[str, str], end: dict[str, str], where: str) -> dict[str, Any]:
    row = ctx.prop_rows.get(pid) or {}
    desc_en = _clean(row.get("description_en")) or (
        _english(ctx, "prop", _clean(row.get("description") or row.get("name")), pid))
    out = {"prop_id": pid, "name": _clean(row.get("name")), **({"what_en": desc_en} if desc_en else {}),
           "start": {k: v for k, v in start.items() if v}, "end": {k: v for k, v in end.items() if v}}
    for key, state in (("start", start), ("end", end)):
        if state.get("place"):
            out[key]["place_en"] = _english(ctx, "place", state["place"], where)
    return out


# =========================================================================== English rendering (H3)
def _hand(value: str) -> str:
    return HAND_EN.get(str(value or ""), "hand")


def _what(row: dict[str, Any]) -> str:
    what = _clean(row.get("what_en")) or "the prop"
    what = re.sub(r"^(?:a|an|the)\s+", "", what, flags=re.I)
    return "the " + what[:1].lower() + what[1:]


def prop_sentence(rows: list[dict[str, Any]], labels: dict[str, str]) -> str:
    """'The same objects all through: Ashi's right hand holds the dark incense beads; the bronze hand mirror lies
    face down on the table.' -- where each staged prop is at the first frame (holder / hand, else its place)."""
    parts = []
    for row in rows:
        start = row.get("start") or {}
        holder = labels.get(start.get("holder") or "")
        if holder:
            parts.append(f"{holder}'s {_hand(start.get('hand'))} holds {_what(row)}")
        elif start.get("place_en"):
            parts.append(f"{_what(row)} is {start['place_en'].rstrip('.')}")
    if not parts:
        return ""
    return ("Each object stays the same single object, with the same shape, from the first frame to the last: "
            + "; ".join(parts) + ".")


def blocking_sentence(block: dict[str, Any], labels: dict[str, str]) -> str:
    rows = []
    for cid, state in (block.get("people") or {}).items():
        label = labels.get(cid)
        where = _clean(state.get("where_en")).rstrip(".")
        if label and where:
            rows.append(f"{label} is {where[:1].lower() + where[1:]}" if not where.lower().startswith(
                label.lower()) else where)
    return ("Positions in the room: " + "; ".join(rows) + ".") if rows else ""


def posture_sentence(block: dict[str, Any], labels: dict[str, str]) -> str:
    """Specific posture continuity in place of the generic hold: who stays seated / standing, and the ONE posture
    change an action makes (the blocking state's own)."""
    stays, moves = [], []
    changes = block.get("posture_changes") or {}
    for cid, state in (block.get("people") or {}).items():
        label = labels.get(cid)
        if not label:
            continue
        if cid in changes:
            to = POSTURE_EN.get(changes[cid].get("to") or "", "")
            if to:
                moves.append(f"{label} goes from {POSTURE_EN.get(changes[cid].get('from') or '', 'the first-frame pose')}"
                             f" to {to} during the clip")
            continue
        stay = POSTURE_STAY_EN.get(state.get("posture") or "")
        if stay:
            stays.append(f"{label} {stay}")
    text = "; ".join(moves + stays)
    return (text + "; nobody else changes posture.") if text else ""


CONTINUOUS_MOTION = ("The movement is continuous from the first frame to the last; nobody settles into a still pose, "
                     "and the clip ends while the motion is still under way.")
