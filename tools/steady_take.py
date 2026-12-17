#!/usr/bin/env python3
"""One picture held over several script rows, and who stands on which side of the frame (STEADY_TAKE_V1, 2026-12-16).

The owner watched ROAN "Everyday finds" E02, a family talking at a kitchen table: "the cuts are far too frequent, it made
me dizzy" -- 23 shots in 77 s.  Nothing had asked for speed.  A row of the screenplay (a line, a silent action) always
became a shot of its own, so a conversation was cut at every line; the camera direction followed the speaker, so nearly
every cut also turned the camera; and the start frame of each clip was drawn without saying who is on which side, so
people swapped places at about 7, 37 and 59 s.

Two things the writer may now say, both read here and by nobody else:

* ``#同镜`` at the end of a row -> ``prompt_spec.same_take``: the picture of the row above goes on, no cut.  Rows joined
  this way are one *take*: one size, one camera side, one set of people.
* ``侧=Lead:左;Len:右`` in ``@站位`` (and in ``@接`` of the row in which somebody crosses) ->
  ``prompt_spec.continuity.sides``: carried from shot to shot, stated in every start frame and video prompt.

A script that says neither is planned and worded exactly as before.
"""
from __future__ import annotations

import re
from typing import Any, Iterable

TAG = "同镜"
FIELD = "same_take"
SIDES = "sides"
SIDE_KEYS = {"侧", "左右", "sides", "side"}
_WORD = {"左": "left", "画左": "left", "画面左": "left", "left": "left", "右": "right", "画右": "right", "画面右": "right",
         "right": "right", "中": "middle", "画中": "middle", "中间": "middle", "画面中": "middle", "middle": "middle",
         "centre": "middle", "center": "middle"}
_ZH = {"left": "左侧", "middle": "中间", "right": "右侧"}
_ORDER = {"left": 0, "middle": 1, "right": 2}


def _spec(shot: Any) -> dict[str, Any]:
    if not isinstance(shot, dict):
        return {}
    return shot["prompt_spec"] if isinstance(shot.get("prompt_spec"), dict) else shot


def held(shot: Any) -> bool:
    """The shot goes on in the picture of the shot before it."""
    return bool(_spec(shot).get(FIELD))


def takes(shots: list[dict[str, Any]]) -> list[list[int]]:
    """The shots' indices by take: a new one starts at every shot that is not held."""
    out: list[list[int]] = []
    for i, shot in enumerate(shots):
        if out and held(shot):
            out[-1].append(i)
        else:
            out.append([i])
    return out


def parse_sides(text: str) -> dict[str, str]:
    """``Lead:左;Len:右`` -> {label: left | middle | right}; unreadable parts are left out."""
    out: dict[str, str] = {}
    for part in re.split(r"\s*[;；,，、]\s*", str(text or "").strip()):
        who, sep, where = re.sub(r"[：＝=]", ":", part).rpartition(":")
        side = _WORD.get(re.sub(r"侧$", "", where.strip()).lower())
        if sep and who.strip() and side:
            out[who.strip()] = side
    return out


def sides(shot: Any) -> dict[str, str]:
    block = _spec(shot).get("continuity")
    value = block.get(SIDES) if isinstance(block, dict) else None
    return dict(value) if isinstance(value, dict) else {}


def placed(shot: Any, people: Iterable[str]) -> list[tuple[str, str]]:
    """[(person, side)] left to right for the people of one frame, [] unless the writer placed at least two of them.  The
    side is the one in THIS frame: with the third person out of it, whoever stood in the middle is now at one side.  People
    on the same side of the room stand in the order the writer named them."""
    known = sides(shot)
    written = list(known)
    here = sorted((cid for cid in dict.fromkeys(people) if known.get(cid) in _ORDER),
                  key=lambda c: (_ORDER[known[c]], written.index(c)))
    if len(here) < 2:
        return []
    return [(cid, "left" if i == 0 else "right" if i == len(here) - 1 else "middle") for i, cid in enumerate(here)]


def props_out_of_frame(shot: Any, *, whole_shot: bool = False) -> set[str]:
    """The shot's props nobody can see: in the hand of somebody who is not in the picture, or still inside another thing
    ("Everyday finds" E03, 2026-12-17: the reviewer had to find Len's dishcloth in a picture of Jo and Miri, and the
    letter in a sealed envelope; four good frames were rejected).  ``whole_shot``: out of the picture at the start AND at
    the end -- what a clip is judged by.  From the writer's ledger; nothing is left out without one."""
    spec = _spec(shot)
    block = spec.get("continuity") if isinstance(spec.get("continuity"), dict) else {}
    if not block or str(spec.get("beat_role") or "").upper() == "INSERT" or \
            any(str(r.get("face_visibility") or "").startswith("HANDS_ONLY") for r in spec.get("cast") or [] if isinstance(r, dict)):
        return set()  # an insert shows the thing, whoever holds it
    cast = [r for r in spec.get("cast") or [] if isinstance(r, dict) and r.get("character_id")
            and str(r.get("face_visibility") or "") != "OFFSCREEN_VOICE_ONLY"]
    out: set[str] = set()
    for row in block.get("props") or []:
        if not isinstance(row, dict) or not row.get("name"):
            continue
        hidden = []
        for phase in ("start", "end"):
            at = row.get(phase) if isinstance(row.get(phase), dict) else {}
            here = {str(r["character_id"]) for r in cast if phase == "end" or r.get("first_frame_visible", True) is not False}
            inside = re.match(r"\s*(?:inside|in)\s+the\s", str(at.get("place_en") or ""), re.I) and "里" in str(at.get("place") or "")
            hidden.append(bool((at.get("holder") and str(at["holder"]) not in here) or inside))
        if hidden[0] and (hidden[1] or not whole_shot):
            out.add(str(row["name"]))
    # a thing whose owner has not come in yet (a clip's first row lists what the whole clip will show)
    known = {str(r.get("name")) for key in ("props", "held") for r in block.get(key) or [] if isinstance(r, dict)}
    around = {str(c) for c in block.get("present") or {}} | {str(r["character_id"]) for r in cast}
    for row in spec.get("props") or []:
        if isinstance(row, dict) and row.get("prop") and str(row["prop"]) not in known and row.get("owner_id") \
                and str(row["owner_id"]) not in around:
            out.add(str(row["prop"]))
    return out


def map_slots(shot: Any, people: list[str], camera_facing: Any) -> list[int]:
    """Which of the map's evenly spaced slots each person of a frame stands in.  The writer's sides decide it, so the map
    coordinates and the layout picture sent with a start frame say the same as its words ("Everyday finds" E03: the words
    put Miri on the right, the map drew her first, at the left).  Cast order when there are no sides or the camera does not
    look along the map's depth axis."""
    order = [cid for cid, _ in placed(shot, people)]
    facing = str(camera_facing or "north").strip().lower()
    if sorted(order) != sorted(people) or facing not in ("north", "south"):
        return list(range(len(people)))
    if facing == "south":
        order.reverse()
    return [order.index(cid) for cid in people]


def side_words(shot: Any, people: Iterable[str], names: dict[str, str]) -> str:
    """'the lead on the left of the frame, Len on the right' ('' when the writer gave no sides)."""
    rows = [(names.get(cid) or "", side) for cid, side in placed(shot, people)]
    if len([1 for name, _ in rows if name]) < 2:
        return ""
    out = [f"{name} {'in the middle' if side == 'middle' else 'on the ' + side}" for name, side in rows if name]
    return out[0] + " of the frame" + "".join(f", {x}" for x in out[1:])


def keyframe_line(shot: Any, people: Iterable[str], names: dict[str, str]) -> str:
    """The same for the start frame's prompt, in Chinese with the English picture instruction."""
    rows = placed(shot, people)
    english = side_words(shot, people, names)
    if not rows or not english:
        return ""
    where = "，".join(f"{names.get(cid) or cid}在画面{_ZH[side]}" for cid, side in rows)
    return f"左右（整场不变，照画）：{where}（{english}; nobody changes sides）。"


def listener_side(shot: Any, speaker: str, listener: str) -> str:
    """The side of the frame the speaker looks towards ('' when the writer gave no sides)."""
    rows = dict(placed(shot, [speaker, listener]))
    if len(rows) < 2:
        return ""
    return "left" if _ORDER[rows[listener]] < _ORDER[rows[speaker]] else "right"


def carry(now: dict[str, str], text: str, resolve: Any) -> dict[str, str]:
    """The sides after a row's ``侧=``: the people it names move, everybody else stays."""
    out = dict(now)
    for label, side in parse_sides(text).items():
        cid = resolve(label)
        if cid:
            out.pop(cid, None)  # named again: behind the others of that side, in the order of this row
            out[cid] = side
    return out
