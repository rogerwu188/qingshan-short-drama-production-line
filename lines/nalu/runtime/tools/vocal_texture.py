#!/usr/bin/env python3
"""Vocal texture tags: a fixed tag at the head of the writer's ``@演 声=`` becomes one fixed English Delivery sentence
that describes the physical act, plus one visible action that goes with it.

Lab 2026-12-04 (焚骨宴 E01 春杏, 「特殊声音质感」, 480p, 39.06 credits, blind Gemini passes 1-5): #432's
「Tearful and frightened」 inside a two-person unit never made the girl cry; a Delivery that names the physical act
(「抽噎、吸气哽住、最后几个字声音裂开」) with a visible action (chin trembling, tears) on a one-person shot scored 4/4 --
with or without a textured voice reference (a textured reference added nothing in any of the five textures, so there
is no per-line emotional reference clip).

=========  ========  ==========================================================================================
tag        level     lab result
=========  ========  ==========================================================================================
哭腔        OK        4/4 text only
发抖        OK        4/4 (the stutter on the first word was played)
气声        OK        4/4, but a hushed urgent whisper, not an unvoiced one
含着食物     SPARING   2-3/3: only as colour, never on a line the plot depends on
嘟囔        REMAPPED  2/2: H3 plays a clear complaint; mapped to a soft, low, under-the-breath line, words clear
=========  ========  ==========================================================================================

Writer format: ``@演 … | 声=哭腔：越说越碎，最后半句只剩气`` -- the tag first, then the free description (separator
「：」「，」 or a space).  The compiler (screenplay_compile) strips the tag before the free description is translated,
leads the line's ``delivery_en`` with :data:`TEXTURES` ``delivery_en`` (unless the line's own direction already says
it) and records ``performance.vocal_texture`` (the renderers add the visible action sentence).  A 哭腔 line is a
director-pass single (director_pass: it wins over the 9:16 coverage mix).  Pure helpers; 0 credits; never a gate.
"""
from __future__ import annotations

import re
from typing import Any

#: the tag a writer writes -> its canonical tag (aliases a writer may reach for)
ALIASES: dict[str, str] = {
    "哭腔": "哭腔", "带哭腔": "哭腔", "哭着": "哭腔", "哭声": "哭腔", "抽噎": "哭腔", "抽泣": "哭腔", "哽咽": "哭腔",
    "sobbing": "哭腔", "crying": "哭腔", "sob": "哭腔",
    "发抖": "发抖", "发颤": "发抖", "颤抖": "发抖", "颤声": "发抖", "哆嗦": "发抖",
    "trembling": "发抖", "shaking": "发抖", "quavering": "发抖",
    "气声": "气声", "耳语": "气声", "悄声": "气声", "压着气声": "气声",
    "whisper": "气声", "whispering": "气声", "breathy": "气声",
    "含着食物": "含着食物", "含着东西": "含着食物", "嘴里含着": "含着食物", "嘴里含着东西": "含着食物",
    "边嚼边说": "含着食物", "嚼着": "含着食物", "满嘴食物": "含着食物",
    "mouth full": "含着食物", "chewing": "含着食物",
    "嘟囔": "嘟囔", "嘀咕": "嘟囔", "咕哝": "嘟囔", "嘟哝": "嘟囔", "小声嘟囔": "嘟囔",
    "mumbling": "嘟囔", "muttering": "嘟囔", "mumble": "嘟囔", "mutter": "嘟囔",
}

OK, SPARING, REMAPPED = "OK", "SPARING", "REMAPPED"

#: canonical tag -> the fixed English Delivery (the physical act, voice only, no colon / word-pointing), the visible
#: action that goes with it (no subject: the renderer prefixes the speaker), and the words that mean the line's own
#: direction already says it (delivery / action) -- then that half is not added again (#432's with_attitude rule)
TEXTURES: dict[str, dict[str, Any]] = {
    "哭腔": {
        "level": OK, "single": True,
        "delivery_en": "crying as she speaks, sniffling, the breath catching in a sob, the voice wet and shaking, "
                       "cracking toward the end",
        "action_en": "tears running down the cheeks, chin trembling, a sharp wet breath between the words",
        "said_en": ("sob", "sniffl"),
        "action_said": (r"泪|哭|抽噎|抽泣|哽咽", r"\btears?\b|\bcr(?:y|ies|ying)\b|\bweep|\bsob"),
    },
    "发抖": {
        "level": OK, "single": False,
        "delivery_en": "the voice quavering throughout, stuttering as it begins, the breath short and shaky",
        "action_en": "shoulders hunched, hands trembling, the jaw unsteady",
        "said_en": ("quaver", "stutter", "stammer"),
        "action_said": (r"抖|颤|哆嗦|打战", r"trembl|shak|shiver|quiver"),
    },
    "气声": {
        "level": OK, "single": False,
        "delivery_en": "a hushed, breathy whisper, quick and urgent, barely voiced",
        "action_en": "leaning in close to whisper, eyes darting aside to check that no one is listening",
        "said_en": ("whisper",),
        "action_said": (r"凑近|附耳|贴近|俯身|压低身子|凑到", r"\blean(?:s|ing)? (?:in|close|toward)|whispers? (?:in|into)"),
    },
    "含着食物": {
        "level": SPARING, "single": False,
        "delivery_en": "speaking with the mouth full, chewing between words, the words muffled and mushy but "
                       "still understandable",
        "action_en": "taking a bite of food and chewing while talking, the cheek full",
        "said_en": ("mouth full", "mouthful", "chewing"),
        "action_said": (r"咬|嚼|吃|啃|塞进嘴|含着", r"\bbit(?:e|es|ing)\b|\bchew|\beat(?:s|ing)?\b"),
    },
    # H3 does not mumble (lab: both arms played a clear complaint, ASR error 0): a soft, low, under-the-breath line
    # whose words stay clear
    "嘟囔": {
        "level": REMAPPED, "single": False,
        "delivery_en": "muttering under the breath, soft, low and quick, half to oneself, every word still clear",
        "action_en": "eyes lowered, lips barely parting, speaking half to oneself",
        "said_en": ("mutter", "under the breath", "under her breath", "under his breath"),
        "action_said": (r"低头|垂眼|垂着眼|嘀咕|小声", r"eyes (?:lowered|down)|looks? down|mutter"),
    },
}

#: separators allowed right after the tag (「哭腔：越说越碎」「哭腔，越说越碎」「哭腔 越说越碎」「哭腔」)
_SEP = r"[：:，,、；;。\s]"
_BY_LENGTH = sorted(ALIASES, key=len, reverse=True)


def split_tag(voice: Any) -> tuple[str, str]:
    """(canonical tag, the free description after it) for a ``声=`` value that starts with a texture tag; ("", voice)
    when it does not.  「哭腔：越说越碎」 -> ("哭腔", "越说越碎"); 「一开口就带哭腔」 -> ("", "一开口就带哭腔")."""
    text = " ".join(str(voice or "").split())
    head = re.sub(r"^[「“\"'\[【（(]", "", text)
    low = head.lower()
    for alias in _BY_LENGTH:
        if low.startswith(alias.lower()):
            after = head[len(alias):]
            rest = re.sub(r"^[」”\"'\]】）)]", "", after)
            if rest and rest == after and not re.match(_SEP, rest):
                continue  # 「哭着说完」 is prose, not the tag 哭着 + a description
            return ALIASES[alias], rest.strip("：:，,、；;。 ")
    return "", text


def _said(text: str, words: tuple[str, ...]) -> bool:
    low = (text or "").lower()
    return any(w in low for w in words)


def delivery_en(tag: str, delivery: str, gender: str = "") -> str:
    """The line's English delivery led by the tag's fixed sentence (``"<fixed>; <the writer's own>"``); unchanged when
    the line's direction already says it or the tag is unknown."""
    row = TEXTURES.get(tag)
    body = " ".join(str(delivery or "").split()).strip(" .;,")
    if not row or _said(body, row["said_en"]):
        return delivery
    fixed = gendered(row["delivery_en"], gender)
    if not body:
        return fixed
    if not re.match(r"I\b|[A-Z]{2}", body):
        body = body[:1].lower() + body[1:]
    return f"{fixed}; {body}"


def action_needed(tag: str, *texts: Any) -> bool:
    """True when none of the line's own texts (the action line, @演 做 / 漏 / 收, the parenthetical, their English
    twins) already shows the tag's visible action."""
    row = TEXTURES.get(tag)
    if not row:
        return False
    zh, en = row["action_said"]
    blob = " ".join(str(t or "") for t in texts)
    return not (re.search(zh, blob) or re.search(en, blob, re.I))


def gendered(text: str, gender: str) -> str:
    """The fixed sentence with the speaker's pronoun (she / he; "they" when unknown)."""
    g = str(gender or "").strip().lower()
    if g in ("male", "m", "man", "男"):
        return re.sub(r"\bshe\b", "he", text)
    if g in ("female", "f", "woman", "女"):
        return text
    return re.sub(r"\bshe speaks\b", "they speak", text)


def record(tag: str, *, gender: str = "", delivery_before: str = "", delivery_after: str = "",
           action: bool = True) -> dict[str, Any]:
    """``performance.vocal_texture``: the tag, its level, the fixed Delivery (when it was added) and the visible action
    the renderers add (when the line does not already show it)."""
    row = TEXTURES[tag]
    out: dict[str, Any] = {"tag": tag, "level": row["level"]}
    if delivery_after != delivery_before:
        out["delivery_en"] = gendered(row["delivery_en"], gender)
    else:
        out["delivery_kept"] = "the line's own direction already says it"
    if action:
        out["action_en"] = row["action_en"]
    else:
        out["action_kept"] = "the line's own action already shows it"
    if row["single"]:
        out["single"] = True
    return out


def wants_single(shot: dict[str, Any]) -> bool:
    """A 哭腔 line plays on its own face (director_pass: a single, ahead of the coverage mix)."""
    spec = shot.get("prompt_spec") if isinstance(shot.get("prompt_spec"), dict) else {}
    action = spec.get("action") if isinstance(spec.get("action"), dict) else {}
    perf = action.get("performance") if isinstance(action.get("performance"), dict) else {}
    tex = perf.get("vocal_texture") if isinstance(perf.get("vocal_texture"), dict) else {}
    return bool(tex.get("single"))


def action_sentence(label: str, perf: Any, already: str = "") -> str:
    """``"<label>: tears running down the cheeks, chin trembling."`` for a line with a texture action; "" when none or
    when ``already`` (the business sentence the renderer just wrote) shows it."""
    tex = perf.get("vocal_texture") if isinstance(perf, dict) else None
    act = str((tex or {}).get("action_en") or "").strip(" .") if isinstance(tex, dict) else ""
    if not act or not label:
        return ""
    if already and not action_needed(tex.get("tag", ""), already):
        return ""
    return f"{label}: {act}."
