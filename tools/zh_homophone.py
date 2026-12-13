"""HOMOPHONE_LINE_MATCH_V1: Chinese line matching that hears like a listener, not like a spell-checker.

焚骨宴 E11 (2026-12-13, device ...0301): 阿拾's line 「……按府规。我这条命，也归府规管了。」 was spoken in full and the
ASR wrote 「案服归 我这条命 也归服归馆了」 -- every planned character heard as a same-sounding one (按/案, 府/服, 规/归,
管/馆).  An exact-character recall called the line missing twice: the S6 scene-chunk line QA (LINE_MISSING ->
a paid S6 redo, 14.11 cr) and the S7 final-cut speech measure (missing sentence -> a paid final-fix redo, 14.11 cr).
Both redos were bought for a line H3 had already delivered.  The same mishearing is in E10 VU-003 (残签 -> 蚕蚕) and
E09 VU-004 (先别落杖 -> 別鬧帳).

A planned character and a heard character match when they are the same character or sound alike (tone-less
pinyin, any reading, fuzzy zh/z ch/c sh/s n/l and -ng/-n -- the pairs Mandarin speakers and Whisper confuse).
Without pypinyin (it ships with the engine venv) only identical characters match, so the old strict count stays.
Pure, stdlib apart from the optional pypinyin.
"""
from __future__ import annotations

from functools import lru_cache

#: ASR fuzzy pinyin: initials / finals Mandarin speakers and Whisper confuse (zh/z, ch/c, sh/s, l/n, -ng/-n)
FUZZY_INITIALS = (("zh", "z"), ("ch", "c"), ("sh", "s"), ("l", "n"))
FUZZY_FINALS = (("ang", "an"), ("eng", "en"), ("ing", "in"))


def fuzzy_pinyin(syllable: str) -> str:
    for long, short in FUZZY_INITIALS:
        if syllable.startswith(long):
            syllable = short + syllable[len(long):]
            break
    for long, short in FUZZY_FINALS:
        if syllable.endswith(long):
            return syllable[: -len(long)] + short
    return syllable


@lru_cache(maxsize=8192)
def readings(char: str) -> frozenset[str]:
    """The fuzzy tone-less readings of one character (empty without pypinyin or for a non-Han character)."""
    try:
        from pypinyin import Style, pinyin  # noqa: PLC0415
    except ModuleNotFoundError:  # pragma: no cover - pypinyin ships with the engine venv
        return frozenset()
    rows = pinyin(char, style=Style.NORMAL, heteronym=True, errors="ignore")
    return frozenset(fuzzy_pinyin(r) for r in rows[0]) if rows else frozenset()


def same_sound(planned: str, heard: str) -> bool:
    """Whether two characters are the same or sound alike (an ASR mishearing, never another word)."""
    if planned == heard:
        return True
    return bool(readings(planned) & readings(heard))


def sound_lcs(a: str, b: str) -> int:
    """Longest common subsequence of two character strings where same-sounding characters match."""
    if not a or not b:
        return 0
    prev = [0] * (len(b) + 1)
    for ch in a:
        cur = [0]
        for j, other in enumerate(b, 1):
            cur.append(prev[j - 1] + 1 if same_sound(ch, other) else max(prev[j], cur[-1]))
        prev = cur
    return prev[-1]


def aligned_matches(planned: str, heard: str) -> list[bool]:
    """For each planned character: is it matched (same or same-sounding) in ONE global alignment of the planned text
    against the heard text.  One alignment, so a heard word is never counted for two planned sentences (E10 VU-005:
    「准予转库」 is planned twice; the one heard copy belongs to the later sentence only)."""
    n, m = len(planned), len(heard)
    if not n or not m:
        return [False] * n
    table = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(n - 1, -1, -1):
        row, nxt = table[i], table[i + 1]
        for j in range(m - 1, -1, -1):
            row[j] = nxt[j + 1] + 1 if same_sound(planned[i], heard[j]) else max(nxt[j], row[j + 1])
    out = [False] * n
    i = j = 0
    while i < n and j < m:
        if same_sound(planned[i], heard[j]) and table[i][j] == table[i + 1][j + 1] + 1:
            out[i] = True
            i, j = i + 1, j + 1
        elif table[i + 1][j] >= table[i][j + 1]:
            i += 1
        else:
            j += 1
    return out


def sentence_recalls(sentences: list[str], heard: str) -> list[float]:
    """Recall of each planned sentence (Han characters only, in order) inside one global same-sound alignment of all
    of them against the heard text."""
    spans, text = [], ""
    for s in sentences:
        han = "".join(ch for ch in s if "一" <= ch <= "鿿")
        spans.append((len(text), len(text) + len(han)))
        text += han
    heard_han = "".join(ch for ch in str(heard or "") if "一" <= ch <= "鿿")
    hits = aligned_matches(text, heard_han)
    return [(sum(hits[a:b]) / (b - a)) if b > a else 1.0 for a, b in spans]
