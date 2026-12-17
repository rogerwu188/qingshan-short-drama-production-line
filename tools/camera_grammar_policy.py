#!/usr/bin/env python3
"""CAMERA_GRAMMAR_V1 switch (line owner 2026-10-22, Twelve Gazes viewer review).

Never retroactive: an episode is under the policy only when its generation contract declares
``camera_grammar_policy = CAMERA_GRAMMAR_V1`` (storyclaw finalize stamps every newly sealed
contract) or configs/CAMERA_GRAMMAR_V1.json lists the episode.  Any other declared value
(``LEGACY_FORCED_MOTION``) is an explicit opt-out.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

POLICY_ID = "CAMERA_GRAMMAR_V1"
FIELD = "camera_grammar_policy"
POLICY_PATH = Path(__file__).resolve().parents[1] / "configs" / "CAMERA_GRAMMAR_V1.json"


def active(contract: dict[str, Any] | None, *, episode: str | None = None) -> bool:
    declared = str((contract or {}).get(FIELD) or "").strip().upper()
    if declared:
        return declared == POLICY_ID
    match = re.match(r"E\d+", str(episode or (contract or {}).get("episode") or "").strip().upper())
    try:
        listed = json.loads(POLICY_PATH.read_text(encoding="utf-8")).get("enabled_episodes") or []
    except (OSError, ValueError):
        listed = []
    return bool(match and match.group(0) in {str(v).upper() for v in listed})


def stamp_contract(contract: dict[str, Any]) -> bool:
    """Insert the field right after ``episode`` unless the writer declared one; True when changed."""
    if not isinstance(contract, dict) or FIELD in contract:
        return False
    items = list(contract.items())
    contract.clear()
    for key, value in items:
        contract[key] = value
        if key == "episode":
            contract[FIELD] = POLICY_ID
    contract.setdefault(FIELD, POLICY_ID)
    return True


#: Keyframe framing vs. the mapped fixed elements (line owner 2026-10-24, lab Holmes E03: a
#: MEDIUM_CLOSE_UP keyframe prompt demanded all five room fixed elements, so the image model drew a
#: wide room with Helen small at the left and H3 panned away from her).  Scale-aware for stamped
#: contracts only: close scales require no fixed element, MEDIUM at most two, wider scales unchanged.
CLOSE_SCALES = ("CLOSE_UP", "EXTREME_CLOSE_UP", "MEDIUM_CLOSE_UP")
MEDIUM_SCALES = ("MEDIUM",)
MEDIUM_MAX_FIXED_ELEMENTS = 2

#: Close-scale depth of field (2026-11-23 Bilibili benchmark, BV1JnsS6uEdG: a well-received AI drama shoots
#: ~75 % of its shots as CU/ECU on a long lens -- sharp face, background melted into soft bokeh -- which reads as
#: premium TV and hides background drift / clutter; our close shots render the whole room sharp).  Stated in the
#: keyframe picture range (the start frame H3 animates) and in the CAMERA_GRAMMAR_V1 H3 camera line.
SHALLOW_DOF_ZH = "浅景深（shallow depth of field）：脸部清晰，背景柔和虚化"
SHALLOW_DOF_EN = "shallow depth of field: the face is sharp, the background falls into a soft blur"

#: explicit picture range per close/medium scale (the keyframe prompt states it, the reviewer reads it)
PICTURE_RANGE = {
    "EXTREME_CLOSE_UP": ("只取脸部或一个局部（face or one detail only），主体位于画面中央并占满画面；" + SHALLOW_DOF_ZH,
                         "face or one detail only, centred and filling the frame; " + SHALLOW_DOF_EN),
    "CLOSE_UP": ("头肩（framed head and shoulders），脸位于画面中央三分之一，人物占满画面；" + SHALLOW_DOF_ZH,
                 "head and shoulders, face in the central third, the person fills the frame; " + SHALLOW_DOF_EN),
    "MEDIUM_CLOSE_UP": ("胸口中部以上（framed from mid-chest up），脸位于画面中央三分之一，人物占满画面；" + SHALLOW_DOF_ZH,
                        "framed from mid-chest up, face in the central third, the person fills the frame; "
                        + SHALLOW_DOF_EN),
    "MEDIUM": ("腰部以上（framed from the waist up），人物位于画面中部",
               "framed from the waist up, the person in the middle of the frame"),
}


#: the same close / medium scales on a frame with nobody in it (a POV insert of an object, an empty-room cut-in):
#: the picture range names the object, never "head and shoulders" / "the person fills the frame" (焚骨宴 E10-S02-06,
#: 2026-12-11: an object insert's keyframe said 人物：无 and 空镜 and, two lines up, 头肩、人物占满画面)
SHALLOW_DOF_OBJECT_ZH = "浅景深（shallow depth of field）：物件清晰，背景柔和虚化"
SHALLOW_DOF_OBJECT_EN = "shallow depth of field: the object is sharp, the background falls into a soft blur"
PICTURE_RANGE_NO_PERSON = {
    "EXTREME_CLOSE_UP": ("只取物件的一个局部（one detail of the object only），细节位于画面中央并占满画面；画面内无人物；"
                         + SHALLOW_DOF_OBJECT_ZH,
                         "one detail of the object only, centred and filling the frame; no person in frame; "
                         + SHALLOW_DOF_OBJECT_EN),
    "CLOSE_UP": ("物件特写（the object in close-up），物件位于画面中央并占满画面；画面内无人物；" + SHALLOW_DOF_OBJECT_ZH,
                 "the object in close-up, centred and filling the frame; no person in frame; " + SHALLOW_DOF_OBJECT_EN),
    "MEDIUM_CLOSE_UP": ("物件及其所在台面局部（the object and the surface it rests on），物件位于画面中央；画面内无人物；"
                        + SHALLOW_DOF_OBJECT_ZH,
                        "the object and the surface it rests on, the object centred; no person in frame; "
                        + SHALLOW_DOF_OBJECT_EN),
    "MEDIUM": ("物件所在的一角（the corner of the room around the object），物件位于画面中部；画面内无人物",
               "the corner of the room around the object, the object in the middle of the frame; no person in frame"),
}


#: FRAME_EDGE_V1 (ROAN "Everyday finds" E03, 2026-12-17): five of nine start frames planned as MEDIUM / MEDIUM_WIDE came
#: back full length, the people evenly spaced in a row and a third of the picture floor.  The prompt said "from the
#: waist up" once and then asked for feet on the ground, every piece of the room and each pair of shoes; MEDIUM_WIDE
#: had no lower edge at all.  Six redraws with the edge stated last and the floor demands gone were all close enough.
CUT_SCALES = CLOSE_SCALES + MEDIUM_SCALES + ("MEDIUM_WIDE",)
FRAME_EDGE_ZH = {
    "CLOSE_UP": "画面下边缘在肩部或上胸", "MEDIUM_CLOSE_UP": "画面下边缘在胸口", "MEDIUM": "画面下边缘在腰或胯",
    "MEDIUM_WIDE": "画面下边缘在膝盖或大腿（framed from the knees up）",
}
#: a wider medium shot whose own text needs the feet, the ground or the whole body keeps its full length
NEEDS_FEET = re.compile(r"脚|足尖|鞋|靴|跪|倒地|躺|趴|地上|地面|台阶|楼梯|门槛|奔跑|跑|跳|踢|全身|"
                        r"\b(?:foot|feet|shoes?|boots?|kneel\w*|floor|ground|stairs?|stairway|threshold|"
                        r"(?:down|up|on|off) (?:the |a |one )?(?:low )?steps?|running|runs|jump\w*|kick\w*|lying|"
                        r"full[- ]length|full[- ]body)\b", re.I)


def frame_edge(shot_size: Any, people: Any = True, text: str = "") -> str:
    """Where the frame cuts the people ('' = no cut: wider scales, nobody / only hands in frame, feet are the story)."""
    scale = normalise_scale(shot_size)
    if people is not True or scale not in FRAME_EDGE_ZH:
        return ""
    if scale == "MEDIUM_WIDE" and NEEDS_FEET.search(str(text or "")):
        return ""
    return FRAME_EDGE_ZH[scale]


def shot_fixed_element_rule(shot: dict[str, Any], spec: dict[str, Any], people: Any) -> dict[str, Any]:
    """:func:`fixed_element_rule` of one shot with its frame edge -- one rule for the prompt and for its reviewer."""
    size = shot.get("shot_size") or (spec.get("camera_plan") or {}).get("shot_scale")
    action = spec.get("action") if isinstance(spec.get("action"), dict) else {}
    # what the shot shows, never its wardrobe or room text: those name shoes and floors in every shot
    text = " ".join(str(v or "") for v in (shot.get("entry_state"), shot.get("completion_state"),
                                           action.get("primary_action")))
    edge = frame_edge(size, people, text)
    return {**fixed_element_rule(size, people=people, edge=edge), **({"frame_edge_zh": edge} if edge else {})}


def normalise_scale(value: Any) -> str:
    return re.sub(r"[^A-Z]+", "_", str(value or "").strip().upper()).strip("_")


HANDS = "hands"


def framed_people(cast: Any) -> Any:
    """True (somebody to frame), False (nobody visible) or :data:`HANDS` (HAND_INSERT_V1, ROAN "Everyday finds"
    E02-S01-07: only a hand is in the frame -- its picture range said "head and shoulders, the face is sharp")."""
    rows = [m for m in cast or [] if isinstance(m, dict) and (m.get("character_id") or m.get("character"))
            and str(m.get("face_visibility") or "").upper() != "OFFSCREEN_VOICE_ONLY"]
    if rows and all(str(m.get("face_visibility") or "").upper().startswith("HANDS_ONLY") for m in rows):
        return HANDS
    return bool(rows)


def fixed_element_rule(shot_size: Any, people: Any = True, edge: str = "") -> dict[str, Any]:
    """{scale, mode, max_required, picture_range_zh/en, rule_en, people} for one keyframe's shot size.

    mode: NONE_REQUIRED (close scales), AT_MOST_TWO (MEDIUM), AS_FRAMED (MEDIUM_WIDE with an ``edge``
    from :func:`frame_edge`), ALL_MAPPED (anything wider / unknown).  ``people``
    False (nobody visible in the frame): the picture range frames the object, never a person."""
    scale = normalise_scale(shot_size)
    hands = people == HANDS
    people = bool(people) and not hands
    zh, en = (PICTURE_RANGE if people else PICTURE_RANGE_NO_PERSON).get(scale, ("", ""))
    if hands:
        zh = zh.replace("画面内无人物", "人物只露出手和小臂，不见脸和身体")
        en = en.replace("no person in frame", "only the person's hand and forearm in frame, no face, no body")
    subject = "the person" if people else "the object"
    if scale in CLOSE_SCALES:
        return {"scale": scale, "mode": "NONE_REQUIRED", "max_required": 0,
                "picture_range_zh": zh, "picture_range_en": en, "people": bool(people),
                "rule_en": (f"{scale}: no mapped fixed element is required; at most one or two may show partly or "
                            f"soft behind {subject}; the frame is {en}. A frame filled by {subject} is correct.")}
    if scale in MEDIUM_SCALES:
        return {"scale": scale, "mode": "AT_MOST_TWO", "max_required": MEDIUM_MAX_FIXED_ELEMENTS,
                "picture_range_zh": zh, "picture_range_en": en,
                "rule_en": (f"MEDIUM: at most {MEDIUM_MAX_FIXED_ELEMENTS} of the mapped fixed elements need to "
                            f"show (in their mapped relationship); the frame is {en}.")}
    if scale == "MEDIUM_WIDE" and people and not hands and edge:
        return {"scale": scale, "mode": "AS_FRAMED", "max_required": None,
                "picture_range_zh": "膝盖以上（framed from the knees up），人物占画面高度的大半",
                "picture_range_en": "framed from the knees up, the people take most of the frame's height",
                "rule_en": ("MEDIUM_WIDE: the frame is from the knees up; only the mapped fixed elements that fall "
                            "inside it need to show (in their mapped relationship). Feet and floor are out of frame; "
                            "a fixed element outside the frame is not missing.")}
    return {"scale": scale, "mode": "ALL_MAPPED", "max_required": None, "picture_range_zh": "",
            "picture_range_en": "", "rule_en": "Every mapped fixed element shows in its mapped relationship."}


#: Speaking-shot eyeline (line owner 2026-10-26, lab Holmes E05): "eyes on the listener" alone let the speaker
#: stare into the lens.  The speaker looks just off the lens toward the listener's screen side; shot/reverse
#: singles of one pair look to opposite sides so the two singles face each other.
GAZE_SIDES = ("left", "right")
_SIDE_WORDS = {"LEFT": "left", "SCREEN_LEFT": "left", "FRAME_LEFT": "left", "L": "left",
               "RIGHT": "right", "SCREEN_RIGHT": "right", "FRAME_RIGHT": "right", "R": "right"}
#: optional writer fields naming the listener's screen side (role_semantic_disambiguation or prompt_spec)
LISTENER_SIDE_FIELDS = ("dialogue_listener_screen_side", "listener_screen_side", "listener_side")


def _side_word(value: Any) -> str:
    return _SIDE_WORDS.get(normalise_scale(value), "")


def speaker_gaze_side(speaker_id: Any, listener_id: Any = None, *, declared: Any = None,
                      cast_ids: list[Any] | None = None) -> dict[str, str]:
    """{side, method} of a speaker's off-lens eyeline.

    1. a declared listener screen side (writer field) wins;
    2. a speaker/listener pair: the two ids in sorted order — the first looks right, the second left (stable across
       every unit of the scene, so the shot and its reverse face each other);
    3. no listener: alternate by the speaker's position among the unit's declared cast (first right)."""
    side = _side_word(declared)
    if side:
        return {"side": side, "method": "DECLARED_LISTENER_SIDE"}
    speaker, listener = str(speaker_id or "").strip(), str(listener_id or "").strip()
    if speaker and listener and speaker != listener:
        return {"side": "right" if sorted([speaker, listener])[0] == speaker else "left",
                "method": "PAIR_ORDER_SHOT_REVERSE"}
    cast = sorted({str(v) for v in cast_ids or [] if str(v or "").strip()} | ({speaker} if speaker else set()))
    index = cast.index(speaker) if speaker in cast else 0
    return {"side": GAZE_SIDES[1 - index % 2], "method": "SPEAKER_ORDER_DEFAULT"}


def declared_listener_side(*rows: Any) -> str:
    for row in rows:
        if isinstance(row, dict):
            for key in LISTENER_SIDE_FIELDS:
                if _side_word(row.get(key)):
                    return _side_word(row.get(key))
    return ""


def speaker_gaze_sentence(label: str, side: str, listener: str = "") -> str:
    """The H3 speaking-unit eyeline sentence."""
    target = listener.strip() or "the other person"
    return (f"{label} looks just off the lens to the {side}, at {target}, never into the camera; "
            "the camera does not follow the gaze.")


def landscape_position_sentence(label: str, side: str, listener: str = "") -> str:
    """16:9 only (docs/knowledge/LANDSCAPE_16x9_CRAFT_V1.md §2): who holds which side of the wide frame.  The speaker
    who looks right stands left of centre and the listener is on the right (and the reverse), so the shot, its reverse
    and the side-by-side two-shot of one pair all keep one 180-degree axis."""
    other = listener.strip() or "the other person"
    here, there = ("left", "right") if side == "right" else ("right", "left")
    return (f"In the wide 16:9 frame {label} is on the {here} side and {other} on the {there} side; they keep these "
            "sides for the whole scene, on one 180-degree axis that the camera never crosses.")


def keyframe_landscape_position_line(speaker: str, side: str, listener: str = "") -> str:
    """The keyframe twin of :func:`landscape_position_sentence` (zh + English picture instruction)."""
    target = listener.strip() or "对方"
    here_zh, there_zh = ("左", "右") if side == "right" else ("右", "左")
    here, there = ("left", "right") if side == "right" else ("right", "left")
    return (f"站位（横屏 16:9）：{speaker}在画面{here_zh}侧，{target}在{there_zh}侧，整场不越轴"
            f"（{speaker} on the {here} side of the wide frame, {target} on the {there} side）。")


def keyframe_eyeline_line(speaker: str, side: str, listener: str = "", listener_in_frame: bool = False) -> str:
    """The keyframe prompt's eyeline line for a speaking shot (zh + the English picture instruction).

    ``listener_in_frame``: the listener is one of the shot's visible, identity-locked people (two-shot / master),
    so the line must not call them off-screen -- that contradicted the cast list (0899 E26 PROMPT_CONTRADICTION)."""
    side_zh = "左" if side == "left" else "右"
    target = listener.strip() or "对方"
    if listener_in_frame and listener.strip():
        return (f"视线：{speaker}看向画面中位于镜头{side_zh}侧的{target}（{target}同在画内），不直视镜头"
                f"（eyes on {target}, who is in the frame on the {side}, not looking into the lens）。"
                # LISTENER_NOT_BEHIND_V1 (ROAN "Everyday finds" E03 clip 2, 2026-12-17): the listener stood at the door
                # behind the speaker, so the speaker said both lines into the lens; face to face it played at once
                f"{target}不站在{speaker}身后；两人隔着画面相对，{speaker}身体和脸已经朝着{target}那一侧"
                f"（{target} is never behind {speaker}'s back; they face each other across the picture）。")
    return (f"视线：{speaker}的眼睛看向镜头{side_zh}侧略偏处、看着画外的{target}，不直视镜头"
            f"（eyes just off-camera to the {side}, not looking into the lens）。")
