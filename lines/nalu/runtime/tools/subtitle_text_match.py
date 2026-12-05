#!/usr/bin/env python3
"""Fuzzy match between a subtitle cue and text read off the picture (OCR) -- stdlib only, language-agnostic.

JA-01 E07 on device 1485 (2026-11-22): at 0:13 (E07-VU-004) H3 burned the line 「言わないでくださいまし！」 into the
picture; the S6 burn retries stayed UNRESOLVED, S7 moved OUR caption of the same line just above the burned one
(--avoid-bands) and the viewer read the same line twice.  When the burned text IS the cue's line, the line is already
on screen: S7 suppresses our cue for that window (free) instead of stacking a second copy.  The same match finds two
stacked near-identical caption rows in the final cut (av_evidence_pack, post-S7 measurement).

Normalisation: NFKC, lower case, every character that is not a letter / digit / CJK / kana / hangul dropped (spaces,
punctuation, brackets, speaker labels' colons ...).  Similarity: max(SequenceMatcher ratio, partial coverage of the
shorter string when it holds >= MIN_PARTIAL_UNITS characters and >= half of the longer one) -- an OCR read that
caught most of the line, or a cue that is one sequential piece of a split line, still matches.

2026-11-23: the fuzzy match is NOT used to suppress a cue any more (it accepted wrong burned lines); S7 decides with
:func:`strict_burned_line_check` (bottom of this module).  The fuzzy match remains a FLAG source (post-S7 stacked rows,
the S6 whole-frame pass), where a false positive only costs a look.
"""
from __future__ import annotations

import difflib
import unicodedata
from typing import Any, Iterable

#: a burned read whose similarity to the cue reaches this is the same line (owner order 2026-11-22: ~0.6)
DUPLICATE_THRESHOLD = 0.6
MIN_UNITS = 2
MIN_PARTIAL_UNITS = 4


def normalise(text: Any) -> str:
    raw = unicodedata.normalize("NFKC", str(text or "")).lower()
    # a leading speaker label ("林岚：" / "Lin:") is not part of what the picture shows
    for sep in ("：", ":"):
        at = raw.find(sep)
        if 0 <= at < 24 and at < len(raw) - 1:
            raw = raw[at + 1:]
            break
    return "".join(ch for ch in _t2s(raw) if ch.isalnum())


def _lang_profile():
    try:
        import lang_profile as _lang  # noqa: PLC0415 - runtime tools dir is on sys.path
    except ImportError:  # pragma: no cover - engine tools/ on sys.path instead
        from tools import lang_profile as _lang  # noqa: PLC0415
    return _lang


def _t2s(text: str) -> str:
    """Traditional -> Simplified (an OCR / ASR read in Traditional is the same line; 0899 E20 2026-11-30)."""
    try:
        import lang_profile as _lang  # noqa: PLC0415 - runtime tools dir is on sys.path
    except ImportError:  # pragma: no cover - engine tools/ on sys.path instead
        from tools import lang_profile as _lang  # noqa: PLC0415
    return _lang.t2s(text)


def similarity(a: Any, b: Any) -> float:
    """0..1 similarity of two texts after :func:`normalise`; 0 when either has fewer than MIN_UNITS characters."""
    x, y = normalise(a), normalise(b)
    if len(x) < MIN_UNITS or len(y) < MIN_UNITS:
        return 0.0
    if x == y:
        return 1.0
    matcher = difflib.SequenceMatcher(None, x, y, autojunk=False)
    ratio = matcher.ratio()
    short, long_ = (x, y) if len(x) <= len(y) else (y, x)
    partial = 0.0
    if len(short) >= MIN_PARTIAL_UNITS and len(short) * 2 >= len(long_):
        matched = sum(block.size for block in matcher.get_matching_blocks())
        partial = matched / float(len(short))
    return round(max(ratio, partial), 3)


def best_match(cue: Any, reads: Iterable[Any]) -> tuple[float, str]:
    """(best similarity, the read) of a cue against several OCR reads -- each read alone and all of them joined
    (a line the OCR split into two boxes)."""
    rows = [str(r) for r in reads or [] if normalise(r)]
    best, which = 0.0, ""
    for read in rows + (["".join(rows)] if len(rows) > 1 else []):
        score = similarity(cue, read)
        if score > best:
            best, which = score, read
    return best, which


def is_duplicate(cue: Any, reads: Iterable[Any], threshold: float = DUPLICATE_THRESHOLD) -> bool:
    return best_match(cue, reads)[0] >= threshold


def stacked_duplicate(rows: list[tuple[float, str]], *, min_gap: float = 0.02,
                      threshold: float = DUPLICATE_THRESHOLD) -> dict[str, Any] | None:
    """Two caption-band text rows of ONE frame, ``[(y_centre fraction, text), ...]``, that say the same line:
    {texts, ys, similarity} of the most similar pair at least ``min_gap`` apart vertically, else None.  Our own
    two-row caption holds two DIFFERENT halves of a line, so it never matches itself."""
    best = None
    ordered = sorted((float(y), str(t)) for y, t in rows if normalise(t))
    for i, (ya, ta) in enumerate(ordered):
        for yb, tb in ordered[i + 1:]:
            if yb - ya < min_gap:
                continue
            score = similarity(ta, tb)
            if score >= threshold and (best is None or score > best["similarity"]):
                best = {"texts": [ta, tb], "ys": [round(ya, 3), round(yb, 3)], "similarity": score}
    return best


# ============================================================================ strict "is the burned line correct?"
# Owner fallback 2026-11-23 (prototype ~/Desktop/烧字后期方案对比/scripts/strict_burn_check.py): the >= 0.6 fuzzy match
# above accepted T3's 「…教习嬷媽…」 (0.962), a line missing a character (1.0), 「…看上你妈」 (0.889) and a
# traditional-character copy (0.75) as "the cue's line" -- S7 then suppressed our correct caption and the viewer read a
# WRONG line.  Suppressing our cue is only allowed when the picture provably shows exactly the cue's line, stably.
# Everything else keeps our cue (moved clear of the burned band) and the unit goes to the final fix round.

ACCEPT_CORRECT = "ACCEPT_CORRECT"
#: owner 2026-11-30 (0899 E20 VU-014, rule A): the burned text is a correct, verbatim contiguous PART of the unit's own
#: line (>= 4 CJK characters or >= 2 English words, after the loose comparison normalisation below) -- our full cue is
#: KEPT (never suppressed), the release is not held, the final-fix record lists it as an accepted cosmetic defect
ACCEPT_PARTIAL = "ACCEPT_PARTIAL"
ACCEPT_VERDICTS = (ACCEPT_CORRECT, ACCEPT_PARTIAL)
REJECT_WRONG = "REJECT_WRONG"
REJECT_UNSTABLE = "REJECT_UNSTABLE"
NO_BURN = "NO_BURN"
STRICT_SCHEMA = "nalu.strict_burned_line_check.v1"

#: the thresholds of the strict rule (owner 2026-11-23)
STRICT_RULE = {
    "min_stable_cover": 0.90,      # >= 90 % of text-bearing frames read one of the accepted segments
    "min_mean_conf": 0.90,         # mean OCR confidence of the accepted frames
    "min_box_conf": 0.80,          # no box of an accepted frame below this
    "max_size_jitter": 0.06,       # glyph height (p95 - p5) / median, per segment
    "max_position_jitter": 0.01,   # box centre (p95 - p5), fraction of the frame height, per segment
    "min_stable_seconds": 0.25,    # a segment holds >= this long (and >= 2 samples)
    "min_glyph_width_frac": 0.05,  # a box lower than 5 % of the frame width is set dressing, not a caption
    "texture_score": 0.70,         # a 1-2 character box below this score is texture, not text
}

#: Japanese punctuation the recogniser reads as a look-alike glyph (lab 2026-11-23: 「素敵ですわ、セイン様」 read as
#: 「素敵ですわーセイン様」 by japan_PP-OCRv4_rec_mobile).  A look-alike is accepted ONLY at a position where the cue
#: itself has punctuation, at most once per position -- a real character can never be swapped through it.
PUNCT_LOOKALIKES = {
    "ja": {"、": "ー一丶ヽ", "，": "ー一丶ヽ", "。": "o0〇口", "…": "ー一", "‥": "ー一", "・": "ー一",
           "～": "ー一", "〜": "ー一", "―": "ー一", "—": "ー一"},
}


# ------------------------------------------------------------- rule A: a verbatim PART of the unit's own line
#: the smallest burned piece rule A accepts (owner 2026-11-30): 4 CJK / kana / hangul characters, or 2 English words
PARTIAL_MIN_CHARS = 4
PARTIAL_MIN_WORDS = 2


def loose_tokens(text: Any) -> list[str]:
    """Comparison tokens of a line or an OCR read (owner 2026-11-30, rule A): NFKC, English contractions expanded,
    Traditional -> Simplified, case-folded; Latin / digit runs are one token each (a word), every other letter (CJK,
    kana, hangul) one token per character; punctuation and whitespace dropped.  Comparison only."""
    lang = _lang_profile()
    raw = unicodedata.normalize("NFKC", str(text or ""))
    raw = _t2s(lang.expand_en_contractions(raw)).casefold()
    out: list[str] = []
    word = ""
    for ch in raw:
        if ch.isascii() and ch.isalnum():
            word += ch
            continue
        if word:
            out.append(word)
            word = ""
        if ch.isalnum():
            out.append(ch)
    if word:
        out.append(word)
    return out


def _piece_size(tokens: list[str]) -> tuple[int, int]:
    """(CJK-like characters, Latin words) of a token run."""
    words = sum(1 for t in tokens if t.isascii())
    return len(tokens) - words, words


def partial_line_piece(read: Any, lines: Iterable[Any]) -> dict[str, Any] | None:
    """Rule A (owner 2026-11-30): {line, piece, whole, chars, words} when ``read`` -- after :func:`loose_tokens`, its
    separators dropped -- spells a CONTIGUOUS run of one of ``lines``' tokens that holds >= PARTIAL_MIN_CHARS CJK
    characters or >= PARTIAL_MIN_WORDS English words (``whole``: the run is the entire line); None otherwise (a
    wrong / garbled / extra character, a piece too short, or no line).  An OCR read without spaces still matches a
    run of English words.  Pure."""
    target = "".join(loose_tokens(read))
    if not target:
        return None
    best = None
    for line in lines or []:
        toks = loose_tokens(line)
        for i in range(len(toks)):
            acc = ""
            for j in range(i, len(toks)):
                acc += toks[j]
                if len(acc) > len(target) or not target.startswith(acc):
                    break
                if acc == target:
                    chars, words = _piece_size(toks[i:j + 1])
                    if chars >= PARTIAL_MIN_CHARS or words >= PARTIAL_MIN_WORDS:
                        row = {"line": str(line), "piece": "".join(toks[i:j + 1]), "whole": i == 0 and j == len(toks) - 1,
                               "chars": chars, "words": words}
                        if best is None or (row["whole"], chars + words) > (best["whole"], best["chars"] + best["words"]):
                            best = row
                    break
    return best


def partial_burn_verdict(segments: Iterable[Any], lines: Iterable[Any]) -> dict[str, Any] | None:
    """Rule A on the stable burned segments of a strict check (or a stored ``burned_line_checks`` row): every segment
    is a verbatim part of one of the unit's ``lines`` -> {verdict: ACCEPT_PARTIAL, pieces}; None when any segment is
    not (or there is none).  Pure."""
    segs = [s for s in segments or [] if "".join(loose_tokens(s))]
    lines = [x for x in lines or [] if loose_tokens(x)]
    if not segs or not lines:
        return None
    pieces = []
    for seg in segs:
        hit = partial_line_piece(seg, lines)
        if hit is None:
            return None
        pieces.append({"segment": str(seg), **hit})
    return {"verdict": ACCEPT_PARTIAL, "pieces": pieces}


def upgrade_partial_row(row: dict[str, Any] | None, lines: Iterable[Any]) -> str:
    """The verdict of a stored strict-check row under rule A: a REJECT_* row whose recorded ``segments`` are all
    verbatim parts of the unit's ``lines`` reads ACCEPT_PARTIAL (rows written before 2026-11-30, and the release
    re-evaluation of a held episode); every other row keeps its verdict.  Pure."""
    row = row if isinstance(row, dict) else {}
    verdict = str(row.get("verdict") or "")
    if verdict.upper().startswith("REJECT") and row.get("segments"):
        if partial_burn_verdict(row.get("segments"), lines) is not None:
            return ACCEPT_PARTIAL
    return verdict


# ------------------------------------------------------------- fragments: the line burned phrase by phrase
#: owner 2026-12-03 (0899 E24, SCENE_CHUNK): H3 burned 「写，写。将来出了事，别说我知情。」 progressively, in sync with the
#: speech -- 「写」, 「写」, 「将来出了事」, 「别说我知情」 -- each piece verbatim.  The unit-wide partition needs every stable
#: segment of the WHOLE unit to spell the unit's lines (one 1-character piece, or one garbled line elsewhere in the
#: chunk, rejected every line), and rule A needs every segment >= 4 characters.  So our subtitle was drawn under the
#: correct burned line (two subtitles on screen).  Rule F: the stable segments burned during the cue line's own spoken
#: window (+- FRAGMENT_WINDOW_PAD s) that are verbatim pieces of THIS line, in the line's order, count together; a
#: segment there that is a piece of no line of the unit (wrong / garbled text, 「销」 for 「捎」) rejects as before.
FRAGMENT_WINDOW_PAD = 0.6


def _token_span(tokens: list[str], target: str, start: int = 0) -> tuple[int, int] | None:
    """(i, j) of the first contiguous run tokens[i..j] (i >= start) whose concatenation is ``target``; None if none."""
    for i in range(max(0, start), len(tokens)):
        acc = ""
        for j in range(i, len(tokens)):
            acc += tokens[j]
            if len(acc) > len(target) or not target.startswith(acc):
                break
            if acc == target:
                return i, j
    return None


def fragment_line_verdict(segments: list[dict[str, Any]], cue_text: Any, lines: Iterable[Any],
                          spoken_window: Any, text_rows: list[dict[str, Any]], sample_fps: float,
                          pad: float = FRAGMENT_WINDOW_PAD) -> dict[str, Any] | None:
    """Rule F (owner 2026-12-03): {partial_of, fragment_cover, fragments_window, stable_cover, ...} when the stable
    segments (``[{read, frames: [{t, boxes}]}]``) burned inside the cue's spoken window are all verbatim pieces of
    the cue line or of another line of the unit, at least one is the cue line's, the cue line's pieces come in the
    line's order (the same piece drawn again is counted once; a piece out of order rejects), together cover >=
    PARTIAL_MIN_CHARS CJK characters / PARTIAL_MIN_WORDS words (or the whole line when it is shorter), read steadily (>= min_stable_cover of the text
    frames in the window) and confidently (mean >= min_mean_conf, no box < min_box_conf).  None otherwise.  Pure."""
    rule = STRICT_RULE
    try:
        a, b = (float(v) for v in spoken_window)  # type: ignore[union-attr]
    except (TypeError, ValueError):
        return None
    if b <= a:
        return None
    lo, hi = a - pad, b + pad
    step = 1.0 / sample_fps if sample_fps else 0.0
    cue_toks = loose_tokens(cue_text)
    if not cue_toks:
        return None
    others = [loose_tokens(x) for x in lines or [] if loose_tokens(x) and loose_tokens(x) != cue_toks]
    mine: list[tuple[dict[str, Any], tuple[int, int]]] = []
    neighbour: list[dict[str, Any]] = []
    cursor = 0
    for u in segments or []:
        ts = [float(r["t"]) for r in u.get("frames") or []]
        if not ts or not (min(ts) < hi and max(ts) + step > lo):
            continue
        piece = "".join(loose_tokens(u.get("read")))
        if not piece:
            continue
        span = _token_span(cue_toks, piece, cursor)
        if span is None and any(m[0]["read"] == u.get("read") for m in mine):
            continue  # the same piece drawn again (karaoke re-draw): already counted
        if span is not None:
            mine.append((u, span))
            cursor = max(cursor, span[1] + 1)
            continue
        if any(_token_span(o, piece) is not None for o in others):
            neighbour.append(u)  # a neighbouring line's piece whose window overlaps ours
            continue
        return None  # wrong / garbled / foreign text during this line: rule F never accepts
    if not mine:
        return None
    covered = sorted({k for _, (i, j) in mine for k in range(i, j + 1)})
    chars, words = _piece_size([cue_toks[k] for k in covered])
    whole = len(covered) == len(cue_toks)
    need_chars, need_words = _piece_size(cue_toks)
    if not whole and chars < min(PARTIAL_MIN_CHARS, need_chars or PARTIAL_MIN_CHARS) and \
            words < min(PARTIAL_MIN_WORDS, need_words or PARTIAL_MIN_WORDS):
        return None
    reads = {u["read"] for u, _ in mine} | {u["read"] for u in neighbour}
    window_rows = [r for r in text_rows or [] if lo <= float(r["t"]) <= hi]
    ok_rows = [r for r in window_rows if r.get("read") in reads]
    cover = len(ok_rows) / float(len(window_rows)) if window_rows else 0.0
    scores = [float(bx["score"]) for u, _ in mine for r in u["frames"] for bx in r.get("boxes") or []]
    mean = sum(scores) / len(scores) if scores else 0.0
    if cover < rule["min_stable_cover"] or mean < rule["min_mean_conf"] or \
            (scores and min(scores) < rule["min_box_conf"]):
        return None
    return {"partial_of": [{"segment": str(u["read"]), "line": str(cue_text), "piece": "".join(cue_toks[i:j + 1]),
                            "whole": whole, **dict(zip(("chars", "words"), _piece_size(cue_toks[i:j + 1])))}
                           for u, (i, j) in mine],
            "fragments": [str(u["read"]) for u, _ in mine], "fragment_cover": round(len(covered) / len(cue_toks), 3),
            "fragments_window": [round(lo, 3), round(hi, 3)], "stable_cover": round(cover, 3),
            "reasons": [f"FRAGMENTS_OF_LINE {'|'.join(str(u['read']) for u, _ in mine)}"]}


# ------------------------------------------------------------- rare characters: a substitution there is a wrong burn
#: owner review 2026-12-05 (焚骨宴 E03): H3 draws a low-frequency character as a look-alike (「褥子」 -> 「补子」 / 「礼子」,
#: 0899 E24 「赊」 -> 「险」).  A burned segment that spells a run of the cue line EXCEPT at the line's flagged rare
#: characters (rare_chars.line_rare_set) is a wrong burn of that line: S7 keeps our subtitle for it, also inside a
#: SCENE_CHUNK whose other lines burned correctly.  Only substitutions at rare positions -- any other difference is
#: left to the strict check exactly as before.
RARE_MISBURN_MIN_MATCH = 2


def rare_only_misburn(cue_text: Any, segments: Iterable[Any], rare: Iterable[str]) -> dict[str, Any] | None:
    """{segment, expected, swaps: [[ours, burned], ...]} of the first stable burned segment that equals a contiguous
    run of the cue line except at >= 1 position holding one of the line's ``rare`` characters (same length,
    >= RARE_MISBURN_MIN_MATCH other characters identical); None when there is none.  Strict normalisation (no
    simplified / traditional folding).  Pure."""
    rare_set = {strict_normalise(c) for c in rare or [] if strict_normalise(c)}
    cue = strict_normalise(cue_text)
    if not rare_set or not cue:
        return None
    for seg in segments or []:
        read = strict_normalise(seg)
        n = len(read)
        if n < RARE_MISBURN_MIN_MATCH + 1 or n > len(cue):
            continue
        for j in range(len(cue) - n + 1):
            window = cue[j:j + n]
            diff = [k for k in range(n) if read[k] != window[k]]
            if diff and n - len(diff) >= RARE_MISBURN_MIN_MATCH and all(window[k] in rare_set for k in diff):
                return {"segment": str(seg), "expected": window, "swaps": [[window[k], read[k]] for k in diff]}
    return None


def strict_normalise(text: Any) -> str:
    """NFKC, lower case, letters / digits / CJK / kana / hangul only -- NO simplified / traditional folding and NO
    speaker-label stripping (a burned speaker label is not the line)."""
    raw = unicodedata.normalize("NFKC", str(text or "")).lower()
    return "".join(ch for ch in raw if ch.isalnum())


def _cue_chars(text: Any, lang: str) -> tuple[str, dict[int, str]]:
    """(normalised cue, {position: look-alike glyphs allowed before that character}) for ``lang``."""
    table = PUNCT_LOOKALIKES.get(str(lang or "").lower()[:2]) or {}
    chars, gaps = [], {}
    for ch in str(text or ""):
        kept = strict_normalise(ch)
        if kept:
            chars.append(kept)
            continue
        allowed = table.get(ch) or table.get(unicodedata.normalize("NFKC", ch))
        if allowed:
            pos = len("".join(chars))
            gaps[pos] = gaps.get(pos, "") + allowed
    return "".join(chars), gaps


def _spells(read: str, cue: str, gaps: dict[int, str]) -> bool:
    """``read`` is exactly ``cue``, allowing one punctuation look-alike at each punctuation position of the cue."""
    i = j = 0
    used: set[int] = set()
    while i < len(read):
        if j < len(cue) and read[i] == cue[j]:
            i += 1
            j += 1
        elif j in gaps and j not in used and read[i] in gaps[j]:
            used.add(j)
            i += 1
        else:
            return False
    return j == len(cue)


def _canonical(read: str, lines: list[tuple[str, dict[int, str]]]) -> str:
    """A frame read that spells a contiguous piece of one of the unit's lines (punctuation look-alikes allowed at
    the line's punctuation) is replaced by that exact piece, so 「素敵ですわーセイン様」 and 「素敵ですわセイン様」 --
    two reads of the same picture -- are one stable segment.  Any other read is returned unchanged."""
    best = ""
    for cue, gaps in lines:
        for j in range(len(cue)):
            i, k, used = 0, j, set()
            while i < len(read):
                if k < len(cue) and read[i] == cue[k]:
                    i += 1
                    k += 1
                elif k in gaps and k not in used and k > j and read[i] in gaps[k]:
                    used.add(k)
                    i += 1
                else:
                    break
            if i == len(read) and k > j and len(cue[j:k]) > len(best):
                best = cue[j:k]
    return best or read


def _percentile(values: list[float], q: float) -> float:
    """Linear-interpolated percentile (numpy's default), stdlib only."""
    xs = sorted(values)
    if not xs:
        return 0.0
    k = (len(xs) - 1) * q / 100.0
    lo, hi = int(k), min(int(k) + 1, len(xs) - 1)
    return xs[lo] + (xs[hi] - xs[lo]) * (k - lo)


def _frame_boxes(frame: dict[str, Any]) -> list[dict[str, float | str]]:
    """The caption-like boxes of one OCR frame -> [{text, score, h, yc, xc}] in reading order.

    Frame shape (h3_burn_retry.band_frame_row): {t, w, h, boxes: [{text, score, box: [x0, y0, x1, y1] px}]}; the
    prototype rows {t, boxes: [{t, s, h, yc, xc}]} are read too."""
    width, height = float(frame.get("w") or 0), float(frame.get("h") or 0)
    out = []
    for b in frame.get("boxes") or []:
        text = str(b.get("text", b.get("t", "")) or "")
        score = float(b.get("score", b.get("s", 0.0)) or 0.0)
        box = b.get("box")
        if isinstance(box, (list, tuple)) and len(box) == 4 and height > 0:
            x0, y0, x1, y1 = (float(v) for v in box)
            gh, yc, xc = y1 - y0, (y0 + y1) / 2.0 / height, (x0 + x1) / 2.0 / (width or height)
        else:
            gh, yc, xc = float(b.get("h") or 0.0), float(b.get("yc") or 0.0), float(b.get("xc") or 0.0)
        norm = strict_normalise(text)
        if not norm:
            continue
        # the floor is a share of the frame's SHORT edge: the width of a portrait frame (as before), the height of a
        # 16:9 one (a 5 %-of-1280 floor would drop every 40 px landscape caption, 2026-12-02)
        if width and gh < STRICT_RULE["min_glyph_width_frac"] * (width if not height or height >= width else height):
            continue
        if score < STRICT_RULE["texture_score"] and len(norm) <= 2:
            continue
        out.append({"text": text, "norm": norm, "score": score, "h": gh, "yc": yc, "xc": xc})
    out.sort(key=lambda x: (round(float(x["yc"]), 2), float(x["xc"])))
    return out


def _partition(segments: list[str], lines: list[tuple[str, dict[int, str]]]) -> list[int] | None:
    """Assign the stable segments, in order, to the unit's lines, in order: each line takes a run of consecutive
    segments that together spell it exactly (lines may be absent).  Returns the line index of every segment, or None
    when the segments cannot be read as the unit's lines (wrong / extra / missing characters)."""
    memo: dict[tuple[int, int], list[int] | None] = {}

    def go(i: int, k: int) -> list[int] | None:
        if i == len(segments):
            return []
        if k == len(lines) or (i, k) in memo:
            return memo.get((i, k))
        found = None
        cue, gaps = lines[k]
        acc = ""
        for end in range(i, len(segments)):
            acc += segments[end]
            if _spells(acc, cue, gaps):
                rest = go(end + 1, k + 1)
                if rest is not None:
                    found = [k] * (end - i + 1) + rest
                    break
        if found is None:
            found = go(i, k + 1)  # this line is not burned
        memo[(i, k)] = found
        return found

    return go(0, 0)


def strict_burned_line_check(frames_ocr: Any, cue_text: Any, lang: str = "zh", *,
                             spoken_window: tuple[float, float] | list[float] | None = None,
                             unit_lines: list[Any] | None = None, sample_fps: float | None = None) -> dict[str, Any]:
    """Is the text H3 burned into the picture EXACTLY the cue's line?  Pure, never raises.

    ``frames_ocr``: per sampled frame of the unit's kept take, the OCR boxes of our subtitle band
    (:func:`_frame_boxes` shapes), with ``t`` in the clip's seconds.  ``spoken_window``: (start, end) of the spoken
    line in the same clip seconds (S7 ASR / cue timing).  ``unit_lines``: every line of the unit in order (the cue's
    line among them) -- the burned segments must read as the unit's lines, nothing else.

    ACCEPT_CORRECT only when all of: the stable OCR segments (>= 0.25 s each), in time order, spell the unit's lines
    and the cue's line in full EXACTLY (NFKC, punctuation dropped, no simplified / traditional folding; Japanese
    punctuation look-alikes only at the cue's punctuation); >= 90 % of the text-bearing frames read one of those
    segments; mean OCR confidence >= 0.90 and no box < 0.80; glyph-size jitter <= 6 % and position jitter <= 1 % of
    the frame height per segment; the burned window overlaps the spoken window.  Otherwise REJECT_WRONG (text or
    timing), REJECT_UNSTABLE (reads / confidence / jitter / no usable OCR) or NO_BURN (no caption text for this
    line) -- except ACCEPT_PARTIAL (owner 2026-11-30, rule A): every stable segment is a verbatim contiguous part of
    one of the unit's lines (:func:`partial_line_piece`: T->S, punctuation / case folded, contractions expanded,
    >= 4 CJK chars or >= 2 English words), >= 90 % of the text frames read them, mean conf >= 0.90, no box < 0.80.
    ACCEPT_PARTIAL never suppresses our cue (``strict_verdict`` keeps the strict decision)."""
    rule = STRICT_RULE
    out: dict[str, Any] = {"schema": STRICT_SCHEMA, "lang": lang, "cue": str(cue_text or ""), "reasons": []}
    try:
        cue, gaps = _cue_chars(cue_text, lang)
        out["expected"] = cue
        if not cue:
            return {**out, "verdict": REJECT_UNSTABLE, "reasons": ["EMPTY_CUE"]}
        if not isinstance(frames_ocr, list):
            return {**out, "verdict": REJECT_UNSTABLE, "reasons": ["NO_OCR_FRAME_DETAIL"]}
        lines = [x for x in (unit_lines or []) if strict_normalise(x)] or [cue_text]
        if not any(_cue_chars(x, lang)[0] == cue for x in lines):
            lines = [*lines, cue_text]
        parsed = [_cue_chars(x, lang) for x in lines]
        targets = [k for k, p in enumerate(parsed) if p[0] == cue]
        rows = []
        for f in frames_ocr:
            if not isinstance(f, dict) or f.get("t") is None:
                continue
            boxes = _frame_boxes(f)
            read = "".join(str(b["norm"]) for b in boxes)
            rows.append({"t": float(f["t"]), "boxes": boxes, "raw_read": read,
                         "read": _canonical(read, parsed) if read else read})
        rows.sort(key=lambda r: r["t"])
        if not rows:
            return {**out, "verdict": REJECT_UNSTABLE, "reasons": ["NO_OCR_FRAME_DETAIL"]}
        if sample_fps is None:
            steps = sorted(b["t"] - a["t"] for a, b in zip(rows, rows[1:]) if b["t"] > a["t"])
            sample_fps = 1.0 / steps[len(steps) // 2] if steps else 4.0
        out["sample_fps"] = round(float(sample_fps), 3)
        text_rows = [r for r in rows if r["read"]]
        out["text_frames"] = len(text_rows)
        if not text_rows:
            return {**out, "verdict": NO_BURN}
        # runs of identical reads over the text-bearing frames (an empty sample in between does not break a run)
        runs: list[dict[str, Any]] = []
        for r in text_rows:
            if runs and runs[-1]["read"] == r["read"]:
                runs[-1]["frames"].append(r)
            else:
                runs.append({"read": r["read"], "frames": [r]})
        min_frames = max(2, int(round(rule["min_stable_seconds"] * float(sample_fps))))
        stable = [u for u in runs if len(u["frames"]) >= min_frames]
        out["distinct_reads"] = sorted({r["raw_read"] for r in text_rows})[:12]
        if not stable:
            return {**out, "verdict": REJECT_UNSTABLE, "reasons": ["NO_STABLE_SEGMENT"]}

        def merged(units: list[dict[str, Any]]) -> list[dict[str, Any]]:
            seq: list[dict[str, Any]] = []
            for u in units:  # the same read again after a flicker of another read is one segment
                if seq and seq[-1]["read"] == u["read"]:
                    seq[-1] = {"read": u["read"], "frames": seq[-1]["frames"] + u["frames"]}
                else:
                    seq.append(u)
            return seq

        seq = merged(stable)
        owner = _partition([u["read"] for u in seq], parsed)
        if owner is None:
            # a karaoke build-up (each segment a prefix of the next) counts as its full segment
            grown = merged([u for k, u in enumerate(seq) if not (k + 1 < len(seq)
                                                                and seq[k + 1]["read"].startswith(u["read"]))])
            owner = _partition([u["read"] for u in grown], parsed)
            if owner is not None:
                seq = grown
        out["segments"] = [u["read"] for u in seq]

        def rule_a(strict: dict[str, Any]) -> dict[str, Any]:
            """Rule A (owner 2026-11-30): a REJECT whose stable segments are all verbatim parts of the unit's lines,
            read steadily (>= min_stable_cover of the text frames) and confidently (mean >= min_mean_conf, no box <
            min_box_conf), is ACCEPT_PARTIAL -- our cue stays, the release is not held.  Anything else: as is."""
            hit = partial_burn_verdict(out["segments"], [x for x in lines])
            if hit is None:
                return strict
            reads = set(out["segments"])
            ok_rows = [r for r in text_rows if r["read"] in reads]
            cover = len(ok_rows) / float(len(text_rows))
            scores = [float(b["score"]) for r in ok_rows for b in r["boxes"]]
            mean = sum(scores) / len(scores) if scores else 0.0
            if cover < rule["min_stable_cover"] or mean < rule["min_mean_conf"] or \
                    (scores and min(scores) < rule["min_box_conf"]):
                return {**strict, "partial_rejected": f"cover={cover:.2f} mean_conf={mean:.2f}"}
            return {**strict, "verdict": ACCEPT_PARTIAL, "strict_verdict": strict.get("verdict"),
                    "partial_of": hit["pieces"], "stable_cover": round(cover, 3)}

        def partial(strict: dict[str, Any]) -> dict[str, Any]:
            """Rule A, then (owner 2026-12-03, 0899 E24) the cue line's own burned fragments in its spoken window."""
            got = rule_a(strict)
            if got.get("verdict") in ACCEPT_VERDICTS:
                return got
            frag = fragment_line_verdict(seq, cue_text, lines, spoken_window, text_rows, float(sample_fps))
            if frag is None:
                return got
            return {**got, **frag, "verdict": ACCEPT_PARTIAL, "strict_verdict": strict.get("verdict"),
                    "reasons": [*(got.get("reasons") or []), *frag["reasons"]]}

        if owner is None:
            return partial({**out, "verdict": REJECT_WRONG,
                    "reasons": [f"TEXT_MISMATCH read={'|'.join(out['segments'])!r} expected={cue!r}"
                                + (f" (unit lines {'|'.join(p[0] for p in parsed)!r})" if len(parsed) > 1 else "")]})
        mine = [u for u, k in zip(seq, owner) if k in targets]
        if not mine:
            return {**out, "verdict": NO_BURN, "reasons": ["LINE_NOT_BURNED (other lines of the unit are)"]}
        reasons: list[str] = []
        accepted_reads = {u["read"] for u in seq}
        ok_rows = [r for r in text_rows if r["read"] in accepted_reads]
        cover = len(ok_rows) / float(len(text_rows))
        out["stable_cover"] = round(cover, 3)
        if cover < rule["min_stable_cover"]:
            reasons.append(f"UNSTABLE_READS {cover:.2f} of text frames read an accepted segment")
        frames = [r for u in mine for r in u["frames"]]
        scores = [float(b["score"]) for r in frames for b in r["boxes"]]
        mean = sum(scores) / len(scores) if scores else 0.0
        low = min(scores) if scores else 0.0
        out["mean_conf"], out["min_conf"] = round(mean, 3), round(low, 3)
        if mean < rule["min_mean_conf"]:
            reasons.append(f"LOW_OCR_CONF mean={mean:.2f}")
        if low < rule["min_box_conf"]:
            reasons.append(f"LOW_OCR_CONF_BOX min={low:.2f}")
        jitter = []
        for u in mine:
            hs = [sum(float(b["h"]) for b in r["boxes"]) / len(r["boxes"]) for r in u["frames"]]
            ys = [sum(float(b["yc"]) for b in r["boxes"]) / len(r["boxes"]) for r in u["frames"]]
            med = _percentile(hs, 50)
            hj = (_percentile(hs, 95) - _percentile(hs, 5)) / med if med > 0 else 1.0
            yj = _percentile(ys, 95) - _percentile(ys, 5)
            jitter.append({"segment": u["read"], "size": round(hj, 4), "position": round(yj, 4)})
            if hj > rule["max_size_jitter"]:
                reasons.append(f"SIZE_JITTER {hj:.3f} in {u['read']!r}")
            if yj > rule["max_position_jitter"]:
                reasons.append(f"POSITION_JITTER {yj:.4f} in {u['read']!r}")
        out["jitter"] = jitter
        burn = [min(r["t"] for r in frames), max(r["t"] for r in frames) + 1.0 / float(sample_fps)]
        out["burn_window"] = [round(burn[0], 3), round(burn[1], 3)]
        wrong: list[str] = []
        try:
            a, b = (float(v) for v in spoken_window)  # type: ignore[union-attr]
        except (TypeError, ValueError):
            a = b = None
        if a is None or b is None or b <= a:
            reasons.append("SPOKEN_WINDOW_UNKNOWN")
        else:
            out["spoken_window"] = [round(a, 3), round(b, 3)]
            if not (burn[0] < b and burn[1] > a):
                wrong.append(f"TIME_WINDOW_MISMATCH burned {out['burn_window']} vs spoken {out['spoken_window']}")
        if wrong:
            return partial({**out, "verdict": REJECT_WRONG, "reasons": wrong + reasons})
        if reasons:
            return partial({**out, "verdict": REJECT_UNSTABLE, "reasons": reasons})
        return {**out, "verdict": ACCEPT_CORRECT}
    except Exception as exc:  # noqa: BLE001 - a check that cannot decide never suppresses
        return {**out, "verdict": REJECT_UNSTABLE, "reasons": [f"CHECK_ERROR {type(exc).__name__}: {str(exc)[:160]}"]}
