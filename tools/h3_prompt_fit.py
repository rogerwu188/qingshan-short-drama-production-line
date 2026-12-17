#!/usr/bin/env python3
"""Fit a rendered MiniMax-H3 provider prompt into the provider rune limit (10 000) by trimming boilerplate.

焚骨宴 E08 VU-005 (2026-12-10): a Q2 auto-redo (extra_speech) added the redo-finding sentence to a three-speaker
SCENE_CHUNK unit; the prompt came out at 10 048 runes, the redo revision was skipped, and the unit's final render
still raised PROVIDER_PROMPT_RUNE_LIMIT_EXCEEDED, blocking S6.  Nothing in the chain made the final text fit.

:func:`fit_to_limit` removes or compacts engine-written restatements in a fixed priority order (lowest value first),
one step at a time, stopping as soon as the text fits.  Every step only touches text the engine writes twice: a fact
already stated in full elsewhere in the same prompt.  It never touches story, action, dialogue (``<d>`` spans),
delivery, subject / identity definitions, wardrobe, voice definitions, shot markers or picture / audio bindings --
every ``<Audio n>``, ``<Picture n>``, ``<Subject n>`` and ``[Shot k]`` token that was in the text stays in it.
Deterministic and pure; a text that is already within the limit is returned unchanged (byte-identical).
"""
from __future__ import annotations

import os
import re
from typing import Callable

PROVIDER_RUNE_LIMIT = 10_000

#: ADDITION_RESERVE_V1 (焚骨宴 E13, 2026-12-15): runes every unit's base prompt leaves free for the additions a later
#: take puts on it -- S6 line-QA / Q2 corrections (one 211-268 with their heading), the burned-text retry sentence
#: (170-247), the final-fix sentence (166 for EXTRA_SPEECH) and their short forms.  Measured on the real E13 stacks:
#: VU-008 wrong voice 211, VU-005 two line corrections 268, VU-006 burn retry + line correction 323, VU-005 burn retry +
#: two corrections + final fix 443 (the four blockers #621 #627 #635 #639).  600 holds the largest with room for the
#: camera-wobble retry variant or a third correction.  ``NALU_H3_ADDITION_RESERVE`` overrides it (0 = no reserve).
ADDITION_RESERVE_RUNES = 600


def addition_reserve() -> int:
    raw = os.environ.get("NALU_H3_ADDITION_RESERVE", "").strip()
    try:
        return max(0, min(2_000, int(raw))) if raw else ADDITION_RESERVE_RUNES
    except ValueError:
        return ADDITION_RESERVE_RUNES


def first_take_budget() -> int:
    """The rune budget a unit's base prompt is compiled to: the provider limit less the addition reserve."""
    return PROVIDER_RUNE_LIMIT - addition_reserve()

#: scene chunk retention line of one voice reference; the voice itself is defined in full in subject_definitions
#: ("<Audio n> is the voice-timbre reference for <Subject k> ...; every line Sk speaks uses this one voice ...")
_AUDIO_RETENTION = re.compile(
    r"^(<Audio \d+>): reference - only [^\n;]+?'s voice timbre is followed, unchanged from [^\n;]+?'s first line to "
    r"the last; the reference recording's own words are not spoken\.$", re.M)
_AUDIO_RETENTION_SHORT = r"\1: reference - voice timbre only; its own words are never spoken."
#: scene chunk retention line of the first frame; [Shot 1] says "The shot begins exactly on <Picture 1>"
_FIRST_FRAME_RETENTION = re.compile(
    r"^<Picture 1> \(\[Shot 1\] first frame\): fully_preserved - the video opens exactly on this frame\.$", re.M)
_FIRST_FRAME_RETENTION_SHORT = "<Picture 1>: fully_preserved - the first frame."
#: the opening sentence that already puts every shot in one location plate
_ONE_ROOM = re.compile(r"Every shot is in the same (room|place) as (<Picture \d+>); the camera only looks")
#: scene chunk overall_soundscape tail (h3_scene_chunk.PERFORMED_VOICES); every line keeps its own Delivery sentence
_PERFORMED_VOICES = ("The dialogue is acted, not read: every line carries its emotion in the voice, with clear changes "
                     "in pitch, pace and volume; each person keeps one unchanged voice from the first line to the last.")
_PERFORMED_VOICES_SHORT = "Every line is acted with its emotion in the voice."


def _audio_retention(text: str) -> str:
    return _AUDIO_RETENTION.sub(_AUDIO_RETENTION_SHORT, text)


def _first_frame_retention(text: str) -> str:
    return _FIRST_FRAME_RETENTION.sub(_FIRST_FRAME_RETENTION_SHORT, text)


def _shot_same_room(text: str) -> str:
    """", the same room as <Picture n>" after each shot head, when the opening already says every shot is in that one
    room (a single plate only: with two plates the per-shot binding says which wall the shot sees)."""
    found = _ONE_ROOM.findall(text)
    if len(found) != 1:
        return text
    noun, picture = found[0]  # "place": an outdoor / vehicle chunk (OPEN_LOCATION_WORDING_V1)
    return text.replace(f", the same {noun} as {picture}.", ".")


def _performed_voices(text: str) -> str:
    return text.replace(_PERFORMED_VOICES, _PERFORMED_VOICES_SHORT)


#: a prop's place that restates its holder's whole position ("-- at Qiu Yan's left hand, standing half a step inside
#: the courtyard gate, holding a tea tray in both hands"): the person's position is stated in full in the first frame
_PROP_HOLDER_WHERE = re.compile(r"(-- at [^;,.\n]{1,60}?'s (?:left|right) hands?|-- in [^;,.\n]{1,60}?'s (?:left|right|both) "
                                r"hands?), [^;\n]*?(?=; |\. )")


def _prop_holder_where(text: str) -> str:
    return _PROP_HOLDER_WHERE.sub(r"\1", text)


_PICTURE1 = re.compile(r"^<Picture 1> is the first frame of \[Shot 1\]: (?P<body>.+)$", re.M)
_SHOT1 = re.compile(r"^\[Shot 1\] .+$", re.M)


def _shot1_start_repeat(text: str) -> str:
    """REDO_REVISION_FITS_V1 (焚骨宴 E10-VU-001, 2026-12-12): [Shot 1]'s "X is Standing ..." sentences that repeat,
    word for word, a person's first-frame state already given in full in the <Picture 1> definition."""
    pic, shot = _PICTURE1.search(text), _SHOT1.search(text)
    if not pic or not shot:
        return text
    body = pic.group("body")
    line = shot.group(0)
    sentences = re.split(r"(?<=\.) (?=[A-Z<])", line)
    kept = [x for x in sentences if not (re.match(r"^[A-Z][\w' -]{0,40} is [A-Z]", x) and x.rstrip(".") in body)]
    if len(kept) == len(sentences):
        return text
    return text.replace(line, " ".join(kept), 1)


#: 焚骨宴 E13 VU-006 (2026-12-15, 10 035 runes after every trim above): the scene chunk retention line of a subject
#: names the person again ("fully_preserved - Shen Che's face, hair and clothing."); <Subject n> already names them
_SUBJECT_RETENTION_NAME = re.compile(
    r"^(<Subject \d+> \(appears in [^\n)]*\): fully_preserved - )[^\n]{1,80}?'s (face, hair and clothing\.)$", re.M)
#: the tail of a voice definition: "every line Sk speaks uses this one voice" already says the voice never changes
_VOICE_SAME_TAIL = re.compile(r"(; every line S\d+ speaks uses this one voice), with the same timbre, pitch,? (?:accent )?and age\.$",
                              re.M)


def _subject_retention_name(text: str) -> str:
    return _SUBJECT_RETENTION_NAME.sub(r"\1\2", text)


def _voice_same_tail(text: str) -> str:
    return _VOICE_SAME_TAIL.sub(r"\1.", text)


_SUBJECT_NAME = re.compile(r"^<Subject (\d+)> is ([^,\n]+?), whose face", re.M)
_SHOT_LINE = re.compile(r"^\[Shot \d+\] .+$", re.M)
_SPEAKER_TAG_EYES = re.compile(r"<Subject (\d+)> \(S\d+\), eyes on ([^,\n]+?), not the lens")


def _speaker_eyeline_repeat(text: str) -> str:
    """SPEAKER_EYELINE_REPEAT_V1 (焚骨宴 E13-VU-006, 2026-12-15): within one shot, a speaker's "X's eyes stay on Y,
    never on the lens." restates the eyeline that the same shot's dialogue tag for X already gives in full
    ("<Subject n> (Sn), eyes on Y, not the lens").  Only that exact pair is dropped; a listener's eyeline, and a
    speaker whose tag looks elsewhere, stay."""
    names = {m.group(1): m.group(2).strip() for m in _SUBJECT_NAME.finditer(text)}
    if not names:
        return text
    out = text
    for shot in _SHOT_LINE.finditer(text):
        line = shot.group(0)
        new = line
        for subject, target in _SPEAKER_TAG_EYES.findall(line):
            name = names.get(subject)
            if not name:
                continue
            sentence = f"{name}'s eyes stay on {target.strip()}, never on the lens."
            for form in (sentence + " ", " " + sentence):
                if form in new:
                    new = new.replace(form, "", 1)
                    break
        if new != line:
            out = out.replace(line, new, 1)
    return out


#: ADDITION_RESERVE_V1 restatements (焚骨宴 E13 VU-005 / VU-006, 2026-12-15) -- each only drops words another line of
#: the same prompt already says in full:
#: the summary's "; <Audio 1> and <Audio 2> give the voices" (every <Audio n> has its own voice definition line)
_SUMMARY_VOICES = re.compile(r"( speak in turn); ((?:<Audio \d+>)(?: and <Audio \d+>)*) give the voices\.")
#: the plate's retention line "(background of [Shot 1], [Shot 2], ...)" when the opening says every shot is in it
_PLATE_SHOTS = re.compile(r"^(<Picture (\d+)>) \(background of \[Shot \d+\](?:, \[Shot \d+\])*\)(: fully_preserved)",
                          re.M)
#: "Ashi speaks her line to Du Tuiguan." -- the shot's own dialogue tag says who speaks and whom they look at
_SPEAKS_LINE_TO = re.compile(r"(?<=\.) [A-Z][\w'-]*(?: [A-Z][\w'-]*){0,3} speaks (?:his|her|their) line to "
                             r"[A-Z][\w'-]*(?: [A-Z][\w'-]*){0,3}\.(?= )")
#: "Only Ashi speaks." in a two-shot whose listener sentence already says "<listener> does not speak"
_ONLY_SPEAKS = re.compile(r"(?<=\.) Only [A-Z][\w'-]*(?: [A-Z][\w'-]*){0,3} speaks\.(?= )")
#: a prop's place "-- at Matron Liu's right hand" when the hands sentence says "Matron Liu holds the <prop> in the
#: right hand"
_HELD_PLACE = re.compile(r" -- at ([A-Z][^;,.\n]{0,40}?)'s (left|right) hand(?=[;.])")
_HANDS = re.compile(r"At the first frame ([^\n]+?); nobody holds anything else")


def _summary_voices(text: str) -> str:
    def repl(m: re.Match[str]) -> str:
        audios = re.findall(r"<Audio (\d+)>", m.group(2))
        defined = all(re.search(rf"^<Audio {n}> is the voice-timbre reference for <Subject \d+>", text, re.M)
                      for n in audios)
        return m.group(1) + "." if defined else m.group(0)
    return _SUMMARY_VOICES.sub(repl, text)


def _plate_shots(text: str) -> str:
    found = _ONE_ROOM.findall(text)
    if len(found) != 1:
        return text
    picture = found[0][1]
    return _PLATE_SHOTS.sub(lambda m: m.group(1) + m.group(3) if m.group(1) == picture else m.group(0), text)


def _speaks_line_to(text: str) -> str:
    out = text
    for shot in _SHOT_LINE.finditer(text):
        line = shot.group(0)
        if "says, <d>" not in line:
            continue
        new = _SPEAKS_LINE_TO.sub("", line)
        if new != line:
            out = out.replace(line, new, 1)
    return out


def _only_speaks(text: str) -> str:
    out = text
    for shot in _SHOT_LINE.finditer(text):
        line = shot.group(0)
        if " only listens: " not in line or " does not speak" not in line:
            continue
        new = _ONLY_SPEAKS.sub("", line)
        if new != line:
            out = out.replace(line, new, 1)
    return out


def _held_place(text: str) -> str:
    hands = _HANDS.search(text)
    props_at = text.find("Props: ")
    if not hands or props_at < 0:
        return text
    held: dict[tuple[str, str], list[str]] = {}
    for part in hands.group(1).split("; "):
        m = re.match(r"^(.+?) holds (.+)$", part)
        if not m:
            continue
        for noun, side in re.findall(r"the (.+?) in the (left|right) hand", m.group(2)):
            held.setdefault((m.group(1), side), []).append(noun.lower())
    if not held:
        return text
    if props_at > hands.start():
        return text
    end = hands.start()  # the props list runs up to the hands sentence
    block = text[props_at:end]
    out, prev = [], 0
    for m in _HELD_PLACE.finditer(block):
        segment = block[prev:m.start()].lower()
        nouns = held.get((m.group(1), m.group(2)), [])
        if nouns and any(n in segment for n in nouns):
            out.append(block[prev:m.start()])
        else:
            out.append(block[prev:m.end()])
        prev = m.end()
    out.append(block[prev:])
    new_block = "".join(out)
    return text if new_block == block else text[:props_at] + new_block + text[end:]


#: ONE_BODY_PER_SHOT_V1: the scene chunk's one-body sentence (h3_scene_chunk.ONE_BODY_SENTENCE) and its short form,
#: used only once every restatement is spent so the rule never pushes a base prompt into the addition reserve
_ONE_BODY = ("Each person is in the frame at most once, never twinned; a prop, garment or injury shown earlier in the "
             "scene stays as it was.")
_ONE_BODY_SHORT = "No twins; earlier props and injuries persist."


def _one_body(text: str) -> str:
    return text.replace(_ONE_BODY, _ONE_BODY_SHORT, 1)


#: (name, trim) lowest value first
TRIMS: tuple[tuple[str, Callable[[str], str]], ...] = (
    ("AUDIO_RETENTION_COMPACT", _audio_retention),
    ("FIRST_FRAME_RETENTION_COMPACT", _first_frame_retention),
    ("SHOT_SAME_ROOM_REPEAT", _shot_same_room),
    ("PERFORMED_VOICES_COMPACT", _performed_voices),
    ("PROP_HOLDER_WHERE_REPEAT", _prop_holder_where),
    ("SHOT1_START_STATE_REPEAT", _shot1_start_repeat),
    ("SPEAKER_EYELINE_REPEAT", _speaker_eyeline_repeat),
    # ADDITION_RESERVE_V1 (2026-12-15)
    ("SUMMARY_VOICES_REPEAT", _summary_voices),
    ("PLATE_SHOTS_REPEAT", _plate_shots),
    ("SPEAKS_LINE_TO_REPEAT", _speaks_line_to),
    ("HELD_PROP_PLACE_REPEAT", _held_place),
    ("ONLY_SPEAKER_REPEAT", _only_speaks),
    ("ONE_BODY_COMPACT", _one_body),  # ONE_BODY_PER_SHOT_V1, after every restatement
)

#: only the final render (``last_resort=True``) uses these: room checks for additions keep the TRIMS budget, so a
#: correction is never squeezed in on them
LAST_RESORT_TRIMS: tuple[tuple[str, Callable[[str], str]], ...] = (
    ("SUBJECT_RETENTION_NAME_REPEAT", _subject_retention_name),
    ("VOICE_SAME_TIMBRE_TAIL", _voice_same_tail),
)

_TOKENS = re.compile(r"<(?:Audio|Picture|Subject) \d+>|\[Shot \d+\]|<d>.*?</d>", re.S)


def protected_tokens(text: str) -> set[str]:
    """The binding tokens and dialogue spans a trim must never remove."""
    return set(_TOKENS.findall(text))


def fit_to_budget(text: str) -> tuple[str, list[str]]:
    """ADDITION_RESERVE_V1: a unit's base prompt (no redo / burn-retry / final-fix addition yet) trimmed with
    :data:`TRIMS` -- boilerplate first, then restatements -- to :func:`first_take_budget`, so every later addition
    has its room without evicting another.  Never the last-resort trims (they stay the final render's safety net) and
    never story, dialogue, delivery or identity: a base whose restatements are spent stays above the budget as is.
    Already within it: byte-identical."""
    return fit_to_limit(text, first_take_budget())


def fit_to_limit(text: str, limit: int = PROVIDER_RUNE_LIMIT, *, last_resort: bool = False) -> tuple[str, list[str]]:
    """(text, applied trim names).  Unchanged when it already fits; otherwise the trims in :data:`TRIMS` order until
    it fits (it may still be over when every trim is spent -- the caller's rune gate then reports it)."""
    if len(text) <= limit:
        return text, []
    keep = protected_tokens(text)
    applied: list[str] = []
    for name, trim in TRIMS + (LAST_RESORT_TRIMS if last_resort else ()):
        trimmed = trim(text)
        if trimmed == text or not keep <= protected_tokens(trimmed):
            continue
        text = trimmed
        applied.append(name)
        if len(text) <= limit:
            break
    return text, applied
