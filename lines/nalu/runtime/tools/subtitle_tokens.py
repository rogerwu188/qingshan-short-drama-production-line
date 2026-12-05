#!/usr/bin/env python3
"""Verbatim-safe subtitle tokens (2026-12-05, ROAN canary: the ad line "Find me live at roan.life, room 1092." was
burned as "roan. life" -- the cue splitter broke after every '.', then re-joined the pieces with a space).

Every subtitle builder (drama captions: build_burnin_subtitles.py; ROAN ad captions: roan_ad.py) cuts a line only
between these tokens and reproduces the line's own characters, so a caption is the line text exactly apart from
row / cue breaks at allowed points:

* a PROTECTED token is never split and never gets a space inserted: URLs and domains (``roan.life``, ``www.x.com``,
  ``https://a.b/c``), e-mail addresses, decimal and grouped numbers (``3.5``, ``1,000``, ``2.5`` inside
  ``第2.5集``), version-like tokens (``v1.2.3``), dotted abbreviations (``e.g.``, ``U.S.``) and title abbreviations
  with their dot (``Mr.``, ``Dr.``);
* a Latin sentence mark (``. , ! ? ; :``) is a break point only when whitespace (or the end of the text) follows it
  and the word before it is not an abbreviation (``Mr. Smith`` is never broken after ``Mr.``); CJK clause
  punctuation (``，。！？；``) is a break point wherever it stands.

Pure; no third-party imports.
"""
from __future__ import annotations

import re

#: dotted / title abbreviations whose final '.' never ends a sentence (lower-cased, with the dot)
ABBREVIATIONS = frozenset({
    "mr.", "mrs.", "ms.", "dr.", "prof.", "st.", "sr.", "jr.", "mt.", "vs.", "no.", "vol.", "fig.", "approx.",
    "e.g.", "i.e.", "a.m.", "p.m.", "u.s.", "u.k.", "cf.", "ca.",
})

_ALNUM = r"[A-Za-z0-9À-ɏ]"
#: a Latin / digit run whose inner connectors (. : / @ _ - ' ’ % & + = ? # ~ ,) sit between two alphanumerics, plus a
#: trailing '.' when the run is a dotted abbreviation (e.g. / U.S.) or a title abbreviation (Mr.)
_RUN = re.compile(rf"(?:https?://)?{_ALNUM}(?:{_ALNUM}|[.:/@_\-'’%&+=?#~,](?={_ALNUM}))*")
_DIGIT_COMMA = re.compile(r"(?<=\d),(?=\d{3}\b)")
CJK_BREAK = set("，。！？；…")
LATIN_BREAK = set(",.!?;:")


def _run_end(text: str, match: re.Match) -> int:
    """End of a run, extended over a trailing '.' that belongs to an abbreviation (``e.g.``, ``Mr.``)."""
    end = match.end()
    if end < len(text) and text[end] == "." and (text[match.start():end + 1].lower() in ABBREVIATIONS
                                                 or re.fullmatch(r"(?:[A-Za-z]\.)+[A-Za-z]", match.group())):
        return end + 1
    return end


def protected_spans(text: str) -> list[tuple[int, int]]:
    """(start, end) of every protected token of two or more characters in ``text``.  A comma inside a run is kept
    only between digits (``1,000``); ``a,b`` stays two words."""
    spans: list[tuple[int, int]] = []
    for m in _RUN.finditer(text):
        start, end = m.start(), _run_end(text, m)
        piece = text[start:end]
        if "," in piece:  # split the run at every comma that is not a digit-group separator
            cut = start
            for i, ch in enumerate(piece):
                pos = start + i
                if ch == "," and not _DIGIT_COMMA.match(text, pos):
                    if pos - cut >= 2:
                        spans.append((cut, pos))
                    cut = pos + 1
            if end - cut >= 2:
                spans.append((cut, end))
            continue
        if end - start >= 2:
            spans.append((start, end))
    return spans


def inside_protected(text: str, i: int, spans: list[tuple[int, int]] | None = None) -> bool:
    """True when a break before ``text[i]`` would fall inside a protected token."""
    for start, end in spans if spans is not None else protected_spans(text):
        if start < i < end:
            return True
    return False


def is_abbreviation(word: str) -> bool:
    """``Mr.`` / ``e.g.`` / ``U.S.`` (case-insensitive, surrounding quotes / brackets ignored)."""
    core = str(word or "").strip().strip("\"'“”‘’([{").lower()
    return core in ABBREVIATIONS or bool(re.fullmatch(r"(?:[a-z]\.){2,}", core))


def char_tokens(text: str) -> list[str]:
    """Characters, with every protected token as one unit (zh / ja captions break between these only).
    ``"".join(char_tokens(t)) == t``."""
    out: list[str] = []
    pos = 0
    for start, end in protected_spans(text):
        out.extend(text[pos:start])
        out.append(text[start:end])
        pos = end
    out.extend(text[pos:])
    return out


def clause_break_points(text: str) -> list[int]:
    """Offsets right after a clause mark where a cue may end: CJK clause punctuation anywhere; a Latin mark only when
    whitespace or the end follows it, it is not inside a protected token and the word it ends is no abbreviation."""
    spans = protected_spans(text)
    points: list[int] = []
    for i, ch in enumerate(text):
        end = i + 1
        if ch in CJK_BREAK:
            points.append(end)
            continue
        if ch not in LATIN_BREAK:
            continue
        if end < len(text) and not text[end].isspace():
            continue
        if inside_protected(text, end, spans):
            continue
        if ch == "." and is_abbreviation(text[:end].split()[-1] if text[:end].split() else ""):
            continue
        points.append(end)
    return points
