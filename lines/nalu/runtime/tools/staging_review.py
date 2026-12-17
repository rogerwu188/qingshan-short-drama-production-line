#!/usr/bin/env python3
"""What the planned pictures look like before anything is paid for, told to whoever plans the shots -- once.

Everyday finds E01 (a customer's script, 2026-12-16): all 21 shots were planned on a locked camera, all 11 spoken lines as
one person facing the lens with the listener out of frame, and eight shots whose whole action was a face ("presses one
cheek inward").  ``static_design_gate`` counted 11 failures; on an episode 01 it only reports, so nobody read them.

Two free findings, both advice to the writer and never a gate (S1 sends each back for one revision, then records it):

* :func:`staging` -- lines spoken with nobody else in frame, long runs of one-person shots, silent shots in which only a face
  moves, plus the static-design findings that episode 01 / 02 only report;
* :func:`customer_lines` -- a customer's script on screen word for word: spoken lines missing, changed, added or moved.
"""
from __future__ import annotations

import difflib
import re
from typing import Any

try:
    import director_pass as _dp
except ModuleNotFoundError:  # pragma: no cover - package import
    from tools import director_pass as _dp  # type: ignore

STAGING = "SCRIPT_CRAFT_REVISE:STAGING_STILL"
LINES = "SCRIPT_CRAFT_REVISE:CUSTOMER_LINES"
ALONE_SHARE = 0.5      # more than this share of a scene's lines spoken with the listener out of frame
ALONE_MIN_LINES = 4
ONE_PERSON_RUN = 5     # consecutive one-person shots on a camera that does not move
FACE_ONLY_MIN = 2

_FACE = re.compile(r"\b(?:face|brows?|eyebrows?|lips?|mouth|eyes?|gaze|breath\w*|chin|jaw|cheeks?|blink\w*|smiles?|nostrils?|"
                   r"throat|swallow\w*|expression)\b|眉|唇|嘴|眼|目光|呼吸|下巴|下颌|脸|神色|表情|喉", re.I)
_WALKS = re.compile(r"\b(?:walk\w*|step\w*|cross\w*|comes?|coming|goes|going|moves?|moving|rounds?|circl\w*|enters?|passes|passing)\b|"
                    r"走|绕|迈|步|过去|过来|凑|冲|退|进来|出来", re.I)
_DOES = re.compile(r"\b(?:hands?|fingers?|fingertips?|palms?|arms?|puts?|sets?|takes?|lays?|lifts? the|carr\w+|pours?|folds?|hangs?|"
                   r"drapes?|pulls?|pushes|opens? the|closes? the|shuts?|steps?|walks?|cross\w*|sits?|stands? up|rises|leans?|"
                   r"turns? (?:away|back|to the|off)|reach\w*|hands? over|wipes?|picks?)\b|"
                   r"手|指|掌|臂|走|坐|站起|起身|蹲|推|拉|拿|放|递|接过|端|按|转身|靠|退|迈|倒|擦|挂|掀|捡", re.I)


def _alone(shot: dict[str, Any]) -> bool:
    return len(_dp.visible_cast(shot)) == 1


def _face_only(shot: dict[str, Any]) -> bool:
    text = str((_dp._action(shot)).get("primary_action") or "")
    return bool(text) and _alone(shot) and not _dp.speaking(shot) and bool(_FACE.search(text)) and not _DOES.search(text)


#: STEADY_TAKE_V1: the moods a scene is talked through in, not fought through
QUIET_MOODS = frozenset({"tender", "heartbreak", "mystery", "grief_anger", "relief", "romance_tension"})
QUIET_CUTS_MIN = 8        # fewer cuts than this are no rhythm yet
QUIET_SECONDS = 4.5       # a quiet scene whose pictures run shorter than this on average is cut like an argument


def _moods(contract: dict[str, Any]) -> dict[str, str]:
    out: dict[str, str] = {}
    for rows in (contract.get("scene_states"), contract.get("pacing_scene_plan")):
        for row in rows if isinstance(rows, list) else []:
            card = row.get("scene_card") if isinstance(row, dict) and isinstance(row.get("scene_card"), dict) else row
            if isinstance(card, dict) and isinstance(row, dict) and card.get("mood"):
                out.setdefault(str(row.get("scene_id") or ""), str(card["mood"]))
    return out


def rhythm(contract: dict[str, Any], seconds_of: Any) -> dict[str, Any]:
    """The scene's pictures (takes) and how long they run, and a word to the writer about a quiet scene that is cut at
    every line.  {findings, scenes: {scene: {mood, rows, pictures, average, shortest}}}"""
    shots = [s for s in (contract or {}).get("shots") or [] if isinstance(s, dict)]
    moods = _moods(contract or {})
    scenes: dict[str, Any] = {}
    findings: list[str] = []
    for scene, idx in _dp._scenes(shots):
        rows = [shots[i] for i in idx]
        lengths = [round(sum(float(seconds_of(rows[i])) for i in take), 1) for take in _dp._take.takes(rows)]
        average = round(sum(lengths) / len(lengths), 1)
        scenes[scene] = {"mood": moods.get(scene, ""), "rows": len(rows), "pictures": len(lengths), "average": average,
                         "shortest": min(lengths)}
        if moods.get(scene) in QUIET_MOODS and len(lengths) >= QUIET_CUTS_MIN and average < QUIET_SECONDS:
            findings.append(f"{scene} 是安静的戏，却切了 {len(lengths)} 个画面，平均 {average:g} 秒一个，看着晕。同一处连着说话、做事的几行标 `#同镜` "
                            "拍成一个画面，两个人都留在画面里、手上都有事；只在要看别的东西时才切")
        swaps = [str(rows[i].get("shot_id") or "") for i in range(1, len(rows))
                 if any(a != b for a, b in _changed(rows[i - 1], rows[i])) and not _walks(rows[i - 1])]
        if swaps:
            findings.append(f"没看见人走动就换了左右（{_ids(swaps)}）。保持原来的 `侧=`，或先写一行他走过去")
    return {"findings": findings, "scenes": scenes}


def _changed(before: dict[str, Any], after: dict[str, Any]) -> list[tuple[str, str]]:
    a, b = _dp._take.sides(before), _dp._take.sides(after)
    return [(a[c], b[c]) for c in a if c in b]


def _walks(shot: dict[str, Any]) -> bool:
    return bool(_WALKS.search(" ".join(str(_dp._action(shot).get(k) or "") for k in ("primary_action", "completion_state"))))


def staging(contract: dict[str, Any], static_report: dict[str, Any] | None = None) -> dict[str, Any]:
    """{findings: [text], shots, ...}; ``findings`` empty = nothing to tell the writer."""
    shots = [s for s in (contract or {}).get("shots") or [] if isinstance(s, dict)]
    ids = {id(s): str(s.get("shot_id") or "") for s in shots}
    findings: list[str] = []
    alone_all: list[str] = []
    for _scene, idx in _dp._scenes(shots):
        people: set[str] = set()
        for i in idx:
            people |= set(_dp.visible_cast(shots[i]))
        lines = [shots[i] for i in idx if _dp.speaking(shots[i]) and _dp.speaker_id(shots[i]) in _dp.visible_cast(shots[i])]
        alone = [ids[id(s)] for s in lines if _alone(s)]
        if len(people) >= 2 and len(lines) >= ALONE_MIN_LINES and len(alone) > ALONE_SHARE * len(lines):
            alone_all += alone
    if alone_all:
        findings.append(f"说话时画面里没有听的人（{len(alone_all)} 句：{_ids(alone_all)}）。给两个人都安排手上的事，写出听的人当时身体在做什么，"
                        "让他留在画面里")
    run: list[str] = []
    longest: list[str] = []
    for s in shots:
        still = _alone(s) and _dp._locked(_dp._camera_plan(s))
        run = run + [ids[id(s)]] if still else []
        longest = run if len(run) > len(longest) else longest
    if len(longest) >= ONE_PERSON_RUN:
        findings.append(f"连着 {len(longest)} 镜都是一个人站着（{_ids(longest)}）。中间插进走动、递东西、两个人同在画面里的镜头")
    face = [ids[id(s)] for s in shots if _face_only(s)]
    if len(face) >= FACE_ONLY_MIN:
        findings.append(f"没人说话的镜头里只有表情（{_ids(face)}）。换成一件看得见变化的事，或并进旁边的镜头")
    report = static_report or {}
    seen: list[str] = []
    if report.get("status") == "REPORT_ONLY_FAIL":  # a blocking episode gets these as S1 blockers already
        seen = [str(f) for f in report.get("failures") or []]
        runs = sorted({f.split(":", 1)[0] for f in seen if ":R5_" in f})
        short = sorted({f.split(":", 1)[0] for f in seen if ":R8_" in f})
        if runs:
            findings.append(f"同一个方向、同一个远近连着用（{_ids(runs)}）。一处说完的几行标 `#同镜` 一个画面拍完；真要切，就换人的位置或远近")
        if len(short) >= 3:
            findings.append(f"给的时间不够把话说完（{_ids(short)}）")
    return {"status": "FOUND" if findings else "PASS", "findings": findings, "spoken_alone": alone_all,
            "one_person_run": longest if len(longest) >= ONE_PERSON_RUN else [], "face_only": face,
            "static_design_report_only": seen[:20]}


def _ids(ids: list[str], limit: int = 8) -> str:
    return "、".join(ids[:limit]) + ("…" if len(ids) > limit else "")


# ------------------------------------------------------------------------------------------------ the customer's running time
#: the engine gives a silent shot 2.5 s, which suits our own talk-heavy series.  A customer's 90 s script may hold eleven short
#: lines: its actions then carry the rest of the time, each for as long as the work it describes takes and no longer.
FILM_SHARE = 0.92            # of the ordered length; the end card takes the rest
SILENT_SECONDS_MAX = 6.0
LINE_SECONDS = 2.5
LEAD_SECONDS_MAX = 2.0       # an action written in front of a line plays before it
WORDS_PER_SECOND = 5.0       # English action text; about 2.2 characters of Chinese count as one word


def _work(shot: dict[str, Any]) -> float:
    """How much the action line describes, in words."""
    action = _dp._action(shot)
    text = str(action.get("primary_action_en") or action.get("primary_action") or "")
    cjk = len(re.findall(r"[\u3400-\u9fff\u3040-\u30ff\uac00-\ud7af]", text))
    return len(re.findall(r"[A-Za-z']+", text)) + cjk / 2.2


def _authored_action(shot: dict[str, Any]) -> bool:
    return not re.search(r"说出「|\bsays\b", str(_dp._action(shot).get("primary_action") or ""))


def fit_timing(contract: dict[str, Any], target: float, seconds_of: Any) -> dict[str, Any]:
    """Give the customer's actions the time the order leaves them (``prompt_spec.action_seconds`` of a silent shot,
    ``action_lead_seconds`` of a line with an action in front of it).  ``seconds_of(shot)`` is the planner's own shot length.
    Never past what the action describes: a script that stays short is reported by the length check.  Changes ``contract``;
    running it again gives the same numbers."""
    shots = [s for s in (contract or {}).get("shots") or [] if isinstance(s, dict)]
    for s in shots:
        spec = s.setdefault("prompt_spec", {})
        spec.pop("action_seconds", None)
        spec.pop("action_lead_seconds", None)
    base = [float(seconds_of(s)) for s in shots]
    goal = float(target) * FILM_SHARE
    room: list[tuple[dict[str, Any], str, float, float]] = []
    for s, sec in zip(shots, base):
        if _dp.beat_role(s) == "INSERT" or (_dp._action(s).get("action_beat") or {}):
            continue
        words = _work(s)
        if not _dp.speaking(s):
            most = min(SILENT_SECONDS_MAX, max(sec, words / WORDS_PER_SECOND + 1.0))
            room.append((s, "action_seconds", sec, most - sec))
        elif _authored_action(s):
            room.append((s, "action_lead_seconds", 0.0, min(LEAD_SECONDS_MAX, words / WORDS_PER_SECOND)))
        elif sec < LINE_SECONDS:  # two words still need the breath before them and the face after
            room.append((s, "action_lead_seconds", 0.0, 2 * (LINE_SECONDS - sec)))
    spare, missing = sum(r[3] for r in room), goal - sum(base)
    share = min(1.0, max(0.0, missing / spare)) if spare > 0 else 0.0
    if share > 0:
        for s, key, start, extra in room:
            s["prompt_spec"][key] = round((start + extra * share) * 2) / 2
    after = round(sum(float(seconds_of(s)) for s in shots), 1)
    return {"goal_seconds": round(goal, 1), "before_seconds": round(sum(base), 1), "after_seconds": after,
            "share_of_room_used": round(share, 2)}


# ------------------------------------------------------------------------------------------------ the customer's words
_HEADING = re.compile(r"(?mi)^[\s#*]*(?:第\s*[0-9一二三四五六七八九十百零〇两]{1,5}\s*集|(?:episode|ep)\.?\s*\d{1,4}\b)")
_ROW = re.compile(r"^[\s>*_#-]*([^:：\n]{1,40}?)[\s*_]*[:：][\s*_]*(\S.*?)[\s*_]*$")
_PARENS = re.compile(r"[（(][^）)]*[）)]")


def _norm(text: str) -> str:
    return re.sub(r"[\W_]+", "", _PARENS.sub("", str(text or "")), flags=re.U).lower()


def _names(contract: dict[str, Any]) -> dict[str, str]:
    out: dict[str, str] = {}
    for row in (contract or {}).get("character_entities") or []:
        if not isinstance(row, dict):
            continue
        cid = str(row.get("character_id") or row.get("entity_id") or "")
        for name in (row.get("canonical_name"), row.get("name"), row.get("english_name"), *(row.get("aliases") or []),
                     *(row.get("short_names") or []), cid.removeprefix("CHAR-")):
            if name and _norm(str(name)):
                out.setdefault(_norm(str(name)), cid)
    return out


def _merge(rows: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """One speaker's consecutive lines joined: a long line may be filmed as two shots."""
    out: list[tuple[str, str]] = []
    for who, text in rows:
        if out and out[-1][0] == who:
            out[-1] = (who, out[-1][1] + " " + text)
        else:
            out.append((who, text))
    return out


def customer_lines(contract: dict[str, Any], source_text: str) -> dict[str, Any]:
    """Compare the spoken lines with the part of the customer's script this episode films.  Scripts in another language, or
    without 「NAME: line」 rows, are not compared."""
    names = _names(contract)
    spoken = []
    for shot in (contract or {}).get("shots") or []:
        if isinstance(shot, dict) and _dp.speaking(shot):
            for line in str(_dp.dialogue_text(shot)).splitlines():
                head, sep, text = line.partition("：")
                spoken.append((_dp.speaker_id(shot) or names.get(_norm(head), ""), text if sep else line))
    starts = [m.start() for m in _HEADING.finditer(source_text or "")]
    parts = [source_text[a:b] for a, b in zip([0] + starts, starts + [None])] if starts else [source_text or ""]
    said = {_norm(t) for _, t in spoken if _norm(t)}
    best: list[tuple[str, str]] = []
    score = 0
    for part in parts:
        rows = []
        for line in part.splitlines():
            m = _ROW.match(line)
            who = names.get(_norm(m.group(1))) if m else None
            if who:
                rows.append((who, m.group(2)))
        hit = sum(1 for _, t in rows if _norm(t) in said)
        if hit > score:
            best, score = rows, hit
    if not best:
        return {"status": "NOT_COMPARED", "spoken": len(spoken), "differences": []}
    a, b = _merge(best), _merge(spoken)
    diffs: list[str] = []
    ka, kb = [_norm(t) for _, t in a], [_norm(t) for _, t in b]
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(a=ka, b=kb, autojunk=False).get_opcodes():
        if op == "equal":
            diffs += [f"说话人不对：「{b[j][1].strip()}」" for i, j in zip(range(i1, i2), range(j1, j2))
                      if a[i][0] and b[j][0] and a[i][0] != b[j][0]]
            continue
        diffs += [f"剧本有、这里没有：「{a[i][1].strip()}」" for i in range(i1, i2)]
        diffs += [f"这里有、剧本没有：「{b[j][1].strip()}」" for j in range(j1, j2)]
    return {"status": "DIFFERENT" if diffs else "PASS", "script_lines": len(best), "spoken": len(spoken),
            "differences": diffs}
