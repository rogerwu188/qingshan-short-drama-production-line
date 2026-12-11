#!/usr/bin/env python3
"""BILI_V1 L5 carry-through (CHANGE_SPEC WP4): what the screenplay says reaches the H3 English prompt.

Owner 2026-11-23 (Bilibili benchmark ep2 + ep3): the action, prop, listener reaction, lead-in reaction and delivery
the writer authors in Chinese reach MiniMax-H3 as the writer's own literal English twin (``*_en``), never a mood
paraphrase and never dropped.  Everything here is used only when the unit / contract runs the ``BILI_V1`` craft
profile (``craft_profile.py``); a LEGACY series never reaches these helpers, so its prompts stay byte-identical.

Fields (all optional for LEGACY; under BILI_V1 every Chinese one needs its ``_en`` twin, ``EN_TWIN_MISSING``):

* ``prompt_spec.action.primary_action`` (zh)       -> ``action.business_en`` (or ``action.performance.business_en``)
* ``prompt_spec.action.listener_reaction`` (zh)    -> ``action.listener_reaction_en`` (str or {id/name: str})
* ``prompt_spec.action.lead_in_reaction`` (zh)     -> ``action.lead_in_reaction_en`` (str or {id/name: str}): what the
  next speaker visibly does in the first ~1.5 s of the unit, before the line (the owner's cheap reaction rule b)
* ``prompt_spec.action.performance.delivery`` (zh) -> ``action.performance.delivery_en``
* ``prompt_spec.props[]`` / ``non_character_entities[]`` ``description`` (zh) -> ``description_en``; a shot prop row
  may name who holds it: ``holder_id`` (or ``owner_id`` / ``held_by``) and ``hand`` (left | right | both).

Pure functions, stdlib only.
"""
from __future__ import annotations

import re
from typing import Any, Iterable

try:
    from tools import craft_profile as _cp
except ModuleNotFoundError:  # pragma: no cover - flat tools/ on sys.path
    import craft_profile as _cp  # type: ignore

CJK = re.compile(r"[㐀-鿿]")
#: owner rule (b): the next speaker's reaction plays in the first 1-2 s of their own unit, before the line
LEAD_IN_SECONDS = 1.5
LEAD_IN_TEMPLATE = "For the first {seconds:g} seconds, before speaking, {label} {reaction}."
#: the instruction every EN_TWIN_MISSING finding carries back to the writer
TRANSLATE_RULE = ("translate literally; keep the object, the hand, the verb; no paraphrase into mood words")
HOLDER_KEYS = ("holder_id", "owner_id", "held_by", "holder")
#: action fields whose Chinese text is a template the preproduction builder wrote when the writer gave none
FALLBACK_FIELDS = ("motion_direction", "physical_causality", "microexpression_design", "physical_action_design",
                   "contact_point")


def active(payload: Any) -> bool:
    """True when a compiled unit / contract dict runs BILI_V1 (the grouped compiler stamps ``craft_profile``)."""
    try:
        return isinstance(payload, dict) and _cp.is_bili_v1(payload)
    except Exception:  # noqa: BLE001 - a prompt render never fails on the profile lookup
        return False


def english(value: Any, limit: int = 300) -> str:
    """One clean English sentence body ('' for empty or Chinese text)."""
    text = " ".join(str(value or "").split()).strip().rstrip(".;,")
    if not text or CJK.search(text):
        return ""
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0].rstrip(",;")


def _lower_first(text: str) -> str:
    return text[:1].lower() + text[1:] if text and not text[:2].isupper() else text


def _strip_label(text: str, label: str) -> str:
    return re.sub(rf"^{re.escape(label)}(?:'s|\s*:)?\s+", "", text, flags=re.IGNORECASE) if label else text


def _per_subject(value: Any, subjects: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """[(label, english text)] of an authored ``*_en`` value for the given [(entity id, label)].

    A string goes to the only subject (or to every one when several are given); a dict is keyed by id or label."""
    if isinstance(value, dict):
        out = []
        for cid, label in subjects:
            text = english(value.get(cid) or value.get(label) or value.get(label.lower()))
            if text:
                out.append((label, text))
        return out
    text = english(value)
    if not text or not subjects:
        return []
    return [(label, text) for _, label in subjects]


# --------------------------------------------------------------------------- lead-in reaction (rule b)
def lead_in_sentences(action: Any, subjects: list[tuple[str, str]]) -> list[str]:
    """"For the first 1.5 seconds, before speaking, <label> <reaction>." for each authored lead-in reaction.

    ``subjects``: [(entity id, label)] who may carry it; a plain string belongs to the first (the beat's speaker)."""
    value = action.get("lead_in_reaction_en") if isinstance(action, dict) else None
    if not value:
        return []
    # the contract names who reacts (lead_in_reaction_by, Mac line L01 E01-S01-03: 商余烬's coughing blood was
    # credited to the speaking Hunt Leader as "Hunt Leader shang Yujin: He coughs blood ...")
    owners = _owners(action, "lead_in_reaction_by", subjects)
    rows = _per_subject(value, owners if owners is not None else
                        (subjects if isinstance(value, dict) else subjects[:1]))
    out = []
    for label, text in rows:
        if text.lower().startswith("for the first"):
            out.append(text[:1].upper() + text[1:] + ".")
            continue
        reaction = re.sub(r"^(?:he|she|they)\s+", "", _strip_label(text, label), flags=re.IGNORECASE)
        out.append(LEAD_IN_TEMPLATE.format(seconds=LEAD_IN_SECONDS, label=label, reaction=_lower_first(reaction)))
    return out


# --------------------------------------------------------------------------- listener reaction (V1 renderer)
def _owners(action: Any, key: str, subjects: list[tuple[str, str]]) -> list[tuple[str, str]] | None:
    """The subjects the contract's ``*_by`` list names (in that order), or None when the action carries no list."""
    by = action.get(key) if isinstance(action, dict) else None
    if not isinstance(by, list) or not by:
        return None
    ids = [str(x) for x in by]
    return sorted([s for s in subjects if s[0] in ids], key=lambda s: ids.index(s[0]))


def listener_reaction_sentences(action: Any, listeners: list[tuple[str, str]]) -> list[str]:
    """The authored listener reaction for the visible listeners: "<Label>: <reaction>." (V2's own wording)."""
    owners = _owners(action, "listener_reaction_by", listeners)
    if owners is not None:  # only whoever the contract names reacts (Mac line L01 E01-S01-01: the leader's knife)
        listeners = owners
    value = action.get("listener_reaction_en") if isinstance(action, dict) else None
    if not value or not listeners:
        return []
    if not isinstance(value, dict) and len(listeners) > 1:
        text = english(value)
        return [f"{_join([label for _, label in listeners])}: {text}."] if text else []
    out = []
    for label, text in _per_subject(value, listeners):
        out.append(f"{text[:1].upper() + text[1:]}." if text.lower().startswith(label.lower())
                   else f"{label}: {text}.")
    return out


# --------------------------------------------------------------------------- micro-performance timeline (E27)
#: E28 2026-11-26 (device 1101, RELEASE_HELD:BURN_UNRESOLVED): the time-coded timeline ("1.8–2.4 s, Alpha: on the
#: stressed word at about 1.8 s: ... the word comes out ...") reads like a subtitle track -- H3 burned the spoken line
#: as large mid-frame text and as a second subtitle row in 12 of 31 speaking units (E27, same lines without the
#: timeline: none).  The performance is now rendered as an untimed face-and-body sequence: no seconds, no reference
#: to the line, its words, syllables or voice, no FACS codes (letters + digits); the voice belongs to "Delivery:".
_SPOKEN_CLAUSE = re.compile(r"\{trigger\}|\b(?:words?|syllables?|sentences?|speech|speak\w*|spoken|says?|said|"
                            r"talk\w*|voice[sd]?|stress(?:ed)?|trigger\w*|pronounc\w*|utter\w*|subtitles?|captions?)\b|"
                            # "the line" / "her line" is the spoken line; "a thin line" / "in a line" is not (E28 review)
                            r"\b(?:the|this|that|his|her|their|its|each|every|last|next|first|spoken|whole)\s+lines?\b",
                            re.I)
_FACS = re.compile(r"\s*\((?:one-sided\s+)?AU\s*\d+[A-E]?(?:\s*\+\s*AU\s*\d+[A-E]?)*\)|\bAU\s*\d+[A-E]?\b", re.I)
_BEAT_PREFIX = re.compile(r"^(?:on \{trigger\}|during the line|end frame|carried over from the (?:last line|previous "
                          r"shot))\s*:\s*", re.I)


def silent_performance_text(text: str) -> str:
    """One beat's English with every clause that names the spoken line (its words, syllables, voice, the trigger
    word) dropped, FACS codes removed and time / trigger prefixes stripped: what the face and body do, only."""
    text = _FACS.sub("", " ".join(str(text or "").split()))
    while True:
        stripped = _BEAT_PREFIX.sub("", text)
        if stripped == text:
            break
        text = stripped
    clauses = [c.strip() for c in re.split(r"[;,]\s+", text) if c.strip()]
    kept = list(dict.fromkeys(re.sub(r"\s+with it$", "", c) for c in clauses if not _SPOKEN_CLAUSE.search(c)))
    return ", ".join(kept).strip().rstrip(".;,: ")


def performance_timeline_sentences(action: Any, who: str, listener: str = "",
                                   window: tuple[float, float] | None = None) -> list[str]:
    """The compiled micro-performance (``action.performance.timeline``, lines/nalu/runtime/tools/
    performance_timeline.py) as an untimed sequence of visible face / body states: entry -> change -> end frame.

    ``who``: the speaker's English label; ``listener``: the listener's label ("" -> "the other person");
    ``window`` is accepted for call compatibility and ignored (E28: no seconds in the performance).  [] when there
    is no timeline or the text is not English."""
    del window
    performance = action.get("performance") if isinstance(action, dict) else None
    timeline = performance.get("timeline") if isinstance(performance, dict) else None
    beats = timeline.get("beats") if isinstance(timeline, dict) else None
    if not who or not isinstance(beats, list) or not beats:
        return []
    other = listener or "the other person"
    out: list[str] = []
    for beat in beats:
        if not isinstance(beat, dict):
            continue
        raw = str(beat.get("en") or "").replace("{listener}", other).replace("{who}", who)
        text = visible_only(raw)  # 1205 E17: "then choice becomes the gift" was voiced by H3
        if not text or CJK.search(text):
            continue
        out.append(text)
    return out


def performance_timeline_line(action: Any, who: str, listener: str = "",
                              window: tuple[float, float] | None = None) -> str:
    """"<who>'s face and body, as visible changes ...: at first ...; then ...; at the end ..." ('' when none)."""
    rows = performance_timeline_sentences(action, who, listener, window)
    if not rows:
        return ""
    steps = ["at first", "then", "at the end"] if len(rows) == 3 else (["at first", "at the end"] if len(rows) == 2
                                                                        else ["throughout"])
    if len(rows) > 3:
        steps = ["at first"] + ["then"] * (len(rows) - 2) + ["at the end"]
    body = "; ".join(f"{step}, {row}" for step, row in zip(steps, rows))
    return f"{who}'s face and body change visibly, never a held pose: {body}."


# --------------------------------------------------------------------------- writer-authored performance (E28 review)
#: E28 review (2026-11-26): the writer's own acting for the line (screenplay ``@演``, English twins in
#: ``performance.authored_en``) is the bulk of the prompt -- what the character wants from the other right now, what
#: they hold back, the physical leak, where the guard cracks, the visible face / eyes / hands / breath, the end state.
#: Untimed, never a reference to the spoken words (#352): every clause naming the line, a word, the voice or a time is
#: dropped (``silent_performance_text``).
PERFORMANCE_HEAD = ("{who}'s visible acting against {other}, seen only in the face, eyes, hands, breath and "
                    "posture through small, resisted changes, never a held pose:")
#: the writer's @演 keys (要 压 漏 裂 做 收 + the carried entry) and the stage-direction head each renders under
AUTHORED_ROWS = (("entry", "At first"), ("want", "Wants right now"), ("hide", "Holding back"),
                 ("leak", "Then"), ("crack", "Then"), ("visible", "Throughout"), ("end", "At the end"))
#: 1205 E17 2026-11-29 (engine 17c0377, OFFICIAL_REF_V1): MiniMax-H3 SPOKE the inner-state rows aloud -- "Underneath
#: we are sorry", "I am make the difference plain. Underneath he how ... trusted. Choice becomes the gift": 要 (what
#: the character wants) and 压 (what they hold back) are psychology by definition and never reach H3; 漏 / 裂 / 做 / 收
#: and the carried entry reach it only as visible physical description (``visible_only``).  The writer's full
#: performance stays in the contract for directing and review.
VISIBLE_KEYS = ("entry", "leak", "crack", "visible", "end")
#: a clause H3 could read as speech or thought: intention, feeling, meaning, the spoken exchange (dropped)
_INNER = re.compile(
    r"\b(?:wants?|wanted|wanting|wish\w*|hopes?|hoped|hopeful\w*|hoping|fears?|feared|afraid|terror|panic\w*|dread\w*|"
    r"scared|trust\w*|choice|choos\w*|chose|chosen|decid\w*|decision|truth|lie|lies|lying|feels?|feeling|felt|guard|"
    r"mind|realis\w*|realiz\w*|knows?|knowing|knew|think\w*|thought|believ\w*|means?|meaning|admit\w*|apolog\w*|"
    r"sorry|blame\w*|forgiv\w*|names?|named|naming|calls?|called|asks?|asked|tells?|told|questions?|answers?|"
    r"answering|sounds?|sounded|plain|gift|prid\w*|proud|shame\w*|guilt\w*|love\w*|hate\w*|anger|angry|grief|"
    r"regret\w*|pain|needs?|needed|pretend\w*|refus\w*|accept\w*|absolv\w*|defend\w*|boundar\w*|terms|family|"
    r"relationship|becomes?|became|makes?|made|real|silence|distance|performance|loses|despite|selling|sells?|"
    r"intends?|intention|purpose|secret\w*|courage|resolve|determin\w*|desperat\w*|relief|"
    r"calm|composure|dignity|hurt|lonel\w*|ashamed|hopeless\w*|doubt\w*|suspic\w*|weigh\w*|instead)\b", re.I)
#: what a camera can see a body or a hand-held thing do
_PHYSICAL = re.compile(
    r"\b(?:eyes?|eyelids?|lids?|lashes|brows?|eyebrows?|forehead|gaze|glanc\w*|looks?|looking|looked|star\w*|"
    r"faces?|facing|jaw|chin|lips?|mouth|smil\w*|frown\w*|nose|nostrils?|cheeks?|tears?|head|neck|throat|"
    r"shoulders?|chest|breath\w*|exhal\w*|inhal\w*|sigh\w*|swallow\w*|hands?|fingers?|fingertips?|knuckles?|"
    r"thumbs?|palms?|fists?|wrists?|arms?|elbows?|knees?|lap|legs?|feet|foot|toes|spine|posture|body|hips?|"
    r"blink\w*|nod\w*|shrug\w*|trembl\w*|shak\w*|shiver\w*|flinch\w*|wince\w*|lean\w*|lift\w*|rais\w*|"
    r"lower\w*|drops?|dropped|dropping|push\w*|pull\w*|grip\w*|grab\w*|hold\w*|held|releas\w*|touch\w*|"
    r"fold\w*|lays?|laid|sets?|places?|placed|puts?|steps?|stepp\w*|stand\w*|stood|sits?|sitting|seated|turn\w*|"
    r"ris\w*|rose|tighten\w*|clench\w*|press\w*|rub\w*|taps?|tapp\w*|pinch\w*|clamp\w*|reach\w*|pick\w*|"
    r"opens?|opened|clos\w*|peel\w*|walk\w*|exits?|enters?|mov\w*|slid\w*|stops?|stopp\w*|paus\w*|freez\w*|"
    r"froze|still|tilt\w*|checks?|slip\w*|click\w*|circl\w*|rests?|resting|cross\w*|drag\w*|trac\w*|"
    r"smooth\w*|draws?|drew|gather\w*|straighten\w*|jumps?|flick\w*|knot\w*|steadies|hug\w*|kneel\w*|"
    r"sway\w*|bow\w*|grin\w*|redden\w*|whiten\w*|clutch\w*|squeez\w*|wip\w*|scratch\w*|bit\w*|chew\w*|"
    r"fall\w*|fell|pac\w*|shift\w*|lands?|tuck\w*|twist\w*|pat\w*|stroke\w*|hand\w*|offer\w*|keys?|bag|door\w*)\b", re.I)
#: an interpretive tail inside one clause ("his shoulders drop as he makes up his mind")
_TAIL = re.compile(r"\s+(?=(?:as if|as though|as|like|because|so that|despite|instead of|before he|before she)\b)",
                   re.I)


def not_inner(text: str) -> str:
    """``text`` without the clauses that state intention, feeling or meaning (``_INNER``): what stays is scene fact."""
    clauses = [c for c in re.split(r"(?<=[;,])\s+", str(text or "")) if c.strip()]
    return " ".join(c for c in clauses if not _INNER.search(c)).strip().rstrip(".;,")


def visible_only(text: str) -> str:
    """The clauses of one performance row a camera can see (face, eyes, hands, posture, breath, a held thing),
    with every spoken / inner-state clause and interpretive tail dropped ('' when nothing visible is left)."""
    text = silent_performance_text(text)
    kept = []
    for clause in (c.strip() for c in re.split(r"[;,]\s+|\s+then\s+", text) if c.strip()):
        parts = _TAIL.split(clause)
        head = parts[0]
        tails = [t for t in parts[1:] if not (_INNER.search(t) or re.match(r"(?:as if|as though|like)\b", t, re.I))]
        clause = " ".join([head, *tails]).strip()
        if re.match(r"(?:as if|as though|like)\b", clause, re.I):
            continue
        if clause and _PHYSICAL.search(clause) and not _INNER.search(clause):
            kept.append(clause)
    return ", ".join(dict.fromkeys(kept)).strip().rstrip(".;,: ")


def visible_performance_rows(action: Any, who: str, listener: str = "") -> list[tuple[str, str]]:
    """[(key, visible text)] of the writer's ``performance.authored_en`` in playback order (entry, 漏, 裂, 做, 收):
    want / hide never; every other row only through ``visible_only``.  The ENTRY is the timeline's first beat (the
    character's previous exit in the scene, or the scene arc's entry), when it is not the same as what they hold."""
    performance = action.get("performance") if isinstance(action, dict) else None
    authored = performance.get("authored_en") if isinstance(performance, dict) else None
    if not who or not isinstance(authored, dict) or not authored:
        return []
    other = listener or "the other person"
    rows = dict(authored)
    timeline = performance.get("timeline") if isinstance(performance.get("timeline"), dict) else {}
    beats = timeline.get("beats") if isinstance(timeline.get("beats"), list) else []
    if beats and isinstance(beats[0], dict) and timeline.get("curve") in ("carried", "arc_entry"):
        entry = str(beats[0].get("en") or "")
        if entry and entry != rows.get("hide"):
            rows["entry"] = entry
    out: list[tuple[str, str]] = []
    # AUTHORED_BUSINESS_WINS_V1: when PERFORMANCE_VARIETY made the @演 做 row the beat's business, the renderers say
    # it in the business sentence ("While speaking, ..."); stating it a second time here asks H3 to do it twice
    business = _bare(action.get("performance_business_en")) if isinstance(action, dict) else ""
    for key in VISIBLE_KEYS:
        if key == "visible" and business and _bare(rows.get(key)) == business:
            continue
        text = visible_only(str(rows.get(key) or "").replace("{listener}", other).replace("{who}", who))
        if not text or CJK.search(text) or any(_same_words(text, t) for _, t in out):
            continue
        keep = text[:2].isupper() or any(n and text.startswith(n) for n in (who, listener))  # never "ling Yao"
        out.append((key, text if keep else text[:1].lower() + text[1:]))
    return out


def _bare(text: Any) -> str:
    """Lower-case words only, with a leading "Name:" label dropped (for comparing one business across fields)."""
    value = " ".join(str(text or "").split())
    value = re.sub(r"^(?:[A-Z][\w'.-]*\s?){1,4}:\s+", "", value)
    return re.sub(r"\W+", " ", value).strip().lower()


def _same_words(a: str, b: str) -> bool:
    return re.sub(r"\W+", " ", a).strip().lower() == re.sub(r"\W+", " ", b).strip().lower()


def authored_performance_lines(action: Any, who: str, listener: str = "") -> list[str]:
    """[head, "- At first: ...", "- Then: ...", ...]: the writer's authored performance as visible stage direction
    (``visible_performance_rows``); [] when the writer authored none or nothing visible is left (the lexicon
    timeline line is the fallback)."""
    rows = visible_performance_rows(action, who, listener)
    if not rows:
        return []
    heads = dict(AUTHORED_ROWS)
    other = listener or "the other person"
    return [PERFORMANCE_HEAD.format(who=who, other=other)] + [f"- {heads[key]}: {text}." for key, text in rows]


# --------------------------------------------------------------------------- 脑补: what the viewer must see (E27)
#: all visual sentences of one beat together (the H3 boundary is 10 000 runes; a typical BILI unit renders ~4-6 k)
VISUAL_MAX_CHARS = 600
#: identity comes from the reference images (#342): appearance words are dropped from the visual sentences
_APPEARANCE = re.compile(r"\b(?:handsome|beautiful|pretty|gorgeous|cute|complexion|skin|jawline|cheekbones?|"
                         r"facial features|face shape|features|make-?up|freckles?|eye colou?r|hair colou?r|"
                         r"hairstyle|slender|delicate|youthful|aged|wrinkled|appearance|looks like)\b", re.I)
#: E28: never "while the line is spoken ... the first word ... the last" -- it points H3 at the words (burned text)
FOLDED_WHILE_SPEAKING = ("All of this action flows on without a pause from the first frame to the last; nothing "
                         "waits for a still moment.")


def _no_appearance(text: str) -> str:
    """Drop the clauses that re-describe a face or a look (the references own identity)."""
    clauses = [c for c in re.split(r"(?<=[;,])\s+", text) if c.strip()]
    kept = [c for c in clauses if not _APPEARANCE.search(c)]
    return " ".join(kept).strip().rstrip(".;,")


#: E28: a visual clause that refers to the spoken words or to writing (H3 renders it as text) is dropped; "line"
#: (a red line, a line of soldiers) and "speaking" (timing a gesture against the speech act) are kept here
_SPOKEN_VISUAL = re.compile(r"\b(?:words?|syllables?|sentences?|says?|said|spoken|subtitles?|captions?|lettering|written|"
                            r"inscri\w*|reads? aloud)\b", re.I)


def _not_spoken(text: str) -> str:
    clauses = [c for c in re.split(r"(?<=[;,])\s+", text) if c.strip()]
    return " ".join(c for c in clauses if not _SPOKEN_VISUAL.search(c)).strip().rstrip(".;,")


def visual_sentences(spec: Any, subjects: list[tuple[str, str]], *, speaking: bool = False,
                     skip: Iterable[str] = ()) -> list[tuple[str, str]]:
    """[(key, sentence)] from ``prompt_spec.visual`` (screenplay ``@see`` / ``（画面）``, the writer's English twins):
    the stakes made visible, the shot's concrete detail, each visible character's own business, the environment;
    plus, on a speaking beat that absorbed a silent step (``action.folded_silent``), that it plays during the line.

    ``subjects``: [(entity id, label)] in frame; ``skip``: keys already stated in this unit (the environment is
    said once).  Appearance clauses are dropped; the sentences stop at VISUAL_MAX_CHARS.  [] without the block."""
    spec = spec if isinstance(spec, dict) else {}
    visual = spec.get("visual") if isinstance(spec.get("visual"), dict) else {}
    action = spec.get("action") if isinstance(spec.get("action"), dict) else {}
    skip = set(skip)
    rows: list[tuple[str, str]] = []
    # 1205 E17: an intention clause ("Bry leaves the choice in her hands") is prose H3 may voice; scene facts stay
    stakes = not_inner(_not_spoken(_no_appearance(english(visual.get("stakes_en"), 420))))
    if stakes:
        rows.append(("STAKES", f"In the frame: {stakes}."))  # E28: no "viewer must see" (burned text)
    detail = not_inner(_not_spoken(_no_appearance(english(visual.get("detail_en"), 420))))
    if detail:
        rows.append(("DETAIL", f"Visible detail: {detail}."))
    # scene card result_shot (2026-12-07): the scene's last shot ends on the image that lands the outcome
    result = not_inner(_not_spoken(_no_appearance(english(visual.get("result_en"), 300))))
    if result:
        rows.append(("RESULT", f"The shot ends on this image: {_lower_first(result)}."))
    if speaking and action.get("folded_silent"):
        rows.append(("FOLDED", FOLDED_WHILE_SPEAKING))
    business = visual.get("business_en")
    if isinstance(business, dict):
        for label, text in _per_subject(business, subjects):
            text = _not_spoken(_no_appearance(_strip_label(text, label)))
            if text:
                rows.append((f"BUSINESS.{label}", f"{label}'s own way of moving here: {_lower_first(text)}."))
    environment = _no_appearance(english(visual.get("environment_en"), 320))
    if environment:
        rows.append(("ENVIRONMENT", f"Around them: {_lower_first(environment)}."))
    out: list[tuple[str, str]] = []
    used = 0
    for key, sentence in rows:
        if key in skip or CJK.search(sentence):
            continue
        if used + len(sentence) > VISUAL_MAX_CHARS:
            continue
        out.append((key, sentence))
        used += len(sentence) + 1
    return out


def _join(names: list[str]) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


# --------------------------------------------------------------------------- props in hand (roster)
def _hand_words(hand: Any) -> str:
    value = str(hand or "").strip().lower()
    return {"left": "left hand", "l": "left hand", "right": "right hand", "r": "right hand",
            "both": "hands", "two": "hands", "both_hands": "hands"}.get(value, "hand")


def held_prop_sentences(unit: dict[str, Any], labels: dict[str, str]) -> list[str]:
    """"<Owner>'s <hand> holds <description_en>" for each declared prop of the unit that names its holder.

    ``labels``: entity id -> English label of the people in frame; a holder not in frame is skipped (H3 would invent
    the person).  One sentence per prop, first declaration wins."""
    out: list[str] = []
    seen: set[str] = set()
    for spec in unit.get("ordered_prompt_specs") or []:
        for prop in (spec.get("props") or []) if isinstance(spec, dict) else []:
            if not isinstance(prop, dict):
                continue
            key = str(prop.get("prop_id") or prop.get("prop") or "")
            holder = next((str(prop[k]) for k in HOLDER_KEYS if prop.get(k)), "")
            label = labels.get(holder, "")
            if not key or key in seen or not label:
                continue
            what = english(prop.get("description_en"), 160) or english(prop.get("english_name"), 60)
            if not what:
                continue
            seen.add(key)
            what = re.sub(r"^(?:a|an|the)\s+", "", what, flags=re.IGNORECASE)
            out.append(f"{label}'s {_hand_words(prop.get('hand'))} holds the {_lower_first(what)}")
    return out


# --------------------------------------------------------------------------- authored vs fallback
def field_source(action: Any, field: str) -> str:
    """"authored" | "fallback" | "" (unknown: a LEGACY editorial manifest never records it)."""
    sources = action.get("field_sources") if isinstance(action, dict) else None
    return str((sources or {}).get(field) or "") if isinstance(sources, dict) else ""


def authored(action: Any, field: str) -> bool:
    return field_source(action, field) == "authored"


def field_sources(source_action: dict[str, Any]) -> dict[str, str]:
    """For the editorial builder: which template-backed action fields the writer authored (BILI_V1 only)."""
    return {field: ("authored" if str(source_action.get(field) or "").strip() else "fallback")
            for field in FALLBACK_FIELDS}


# --------------------------------------------------------------------------- S1: EN_TWIN_MISSING
def _has_cjk(value: Any) -> bool:
    if isinstance(value, dict):
        return any(_has_cjk(v) for v in value.values())
    if isinstance(value, (list, tuple)):
        return any(_has_cjk(v) for v in value)
    return bool(CJK.search(str(value or "")))


def _is_english(value: Any) -> bool:
    if isinstance(value, dict):
        return bool(value) and all(_is_english(v) for v in value.values())
    return bool(english(value))


def _twin_rows(action: dict[str, Any], spec: dict[str, Any]) -> Iterable[tuple[Any, list[Any], str]]:
    performance = action.get("performance") if isinstance(action.get("performance"), dict) else {}
    spec_perf = spec.get("performance") if isinstance(spec.get("performance"), dict) else {}
    yield (action.get("primary_action"),
           [action.get("business_en"), performance.get("business_en"), spec_perf.get("business_en")], "business_en")
    yield action.get("listener_reaction"), [action.get("listener_reaction_en")], "listener_reaction_en"
    yield action.get("lead_in_reaction"), [action.get("lead_in_reaction_en")], "lead_in_reaction_en"
    yield (performance.get("delivery") or action.get("delivery") or spec_perf.get("delivery"),
           [performance.get("delivery_en"), action.get("delivery_en"), spec_perf.get("delivery_en")], "delivery_en")


def en_twin_failures(contract: dict[str, Any]) -> list[str]:
    """``EN_TWIN_MISSING:<shot or entity>:<field>`` for every Chinese field the H3 prompt needs whose English twin is
    missing or not English (BILI_V1, S1 integrity; the caller decides the profile)."""
    failures: list[str] = []
    for shot in contract.get("shots") or []:
        if not isinstance(shot, dict):
            continue
        sid = str(shot.get("shot_id") or "?")
        spec = shot.get("prompt_spec") if isinstance(shot.get("prompt_spec"), dict) else {}
        action = spec.get("action") if isinstance(spec.get("action"), dict) else {}
        for source, twins, field in _twin_rows(action, spec):
            if _has_cjk(source) and not any(_is_english(t) for t in twins if t):
                failures.append(f"EN_TWIN_MISSING:{sid}:{field}")
        for prop in spec.get("props") or []:
            if isinstance(prop, dict) and _has_cjk(prop.get("description")) and not _is_english(prop.get("description_en")):
                failures.append(f"EN_TWIN_MISSING:{sid}:props[{prop.get('prop_id') or prop.get('prop') or '?'}]"
                                ".description_en")
    for row in [*(contract.get("non_character_entities") or []),
                *((contract.get("props") or {}).get("reference_cards") or []
                  if isinstance(contract.get("props"), dict) else [])]:
        if isinstance(row, dict) and _has_cjk(row.get("description")) and not _is_english(row.get("description_en")):
            failures.append(f"EN_TWIN_MISSING:{row.get('entity_id') or '?'}:description_en")
    return list(dict.fromkeys(failures))


def en_twin_check(contract: dict[str, Any]) -> dict[str, Any]:
    """The structure-gate check row (failures block as S1 integrity; the writer gets ``TRANSLATE_RULE``)."""
    failures = en_twin_failures(contract)
    return {"failures": failures, "warnings": [], "unverified": [],
            "measurements": {"missing": len(failures), "rule": TRANSLATE_RULE} if failures else {"missing": 0}}


__all__ = [
    "active", "english", "lead_in_sentences", "listener_reaction_sentences", "held_prop_sentences",
    "field_source", "authored", "field_sources", "en_twin_failures", "en_twin_check", "LEAD_IN_SECONDS",
    "TRANSLATE_RULE", "FALLBACK_FIELDS", "performance_timeline_sentences", "performance_timeline_line",
           "authored_performance_lines", "PERFORMANCE_HEAD",
    "visual_sentences", "VISUAL_MAX_CHARS", "FOLDED_WHILE_SPEAKING", "silent_performance_text",
]
