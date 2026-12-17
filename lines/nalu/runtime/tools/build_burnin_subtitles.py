#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""build_burnin_subtitles.py — burn the SCRIPT's dialogue lines into the rendered picture.

The engine's portable renderer rejects subtitleTracks (they belong to the full AgentCut
engine), so captions are burned after the picture render with ffmpeg's ASS filter.
Text = the generation contract's dialogue lines verbatim (never the ASR transcript);
timing = the unit clip's timeline start + the faster-whisper speech window of that line
inside the unit (segments matched to lines in order by CJK similarity; when fewer
segments than lines, the speech span is split by character count).  Style follows the
engine's add_agentcut_subtitle_track DEFAULT_STYLE (42 px, white, 3 px black outline,
centred, wrap at 15 chars) with a resolved CJK font file; 9:16 captions put their first row on
MiniMax-H3's own burned-caption line (CAPTION_LAYOUTS first_row_y, owner 2026-12-04), 16:9 sits
on the bottom margin.

--language en (English dialogue): similarity on lowercase letters+digits, word-count timing
weights, word-boundary wrap at ~42 chars and at most 2 lines, style "EN" at 36 px (shrunk per
caption to fit the frame width) with nalu_media_tools.resolve_latin_font (QINGSHAN_LATIN_FONT /
NALU_LATIN_FONT, common system paths, else the CJK font, which also carries Latin glyphs).

--language ja (2026-11-18): similarity on kana (folded to hiragana) + kanji, character timing weights,
character wrap like zh (15 per row); --language ko: similarity on Hangul syllables, syllable weights,
wrap at word spaces (~18 characters, at most 2 rows, shrunk per caption to fit).  Both use
nalu_media_tools.resolve_language_font (Noto Sans CJK JP / KR, Hiragino, Apple SD Gothic Neo, else the CJK font).

--split-long-captions (CAMERA_GRAMMAR_V1 episodes; lab E02 VU-001): a line whose wrapped rows do not
fit the frame at the normal font size (more than 2 rows, or a row wider than the frame) becomes
several sequential cues of at most 2 rows each, preferring clause punctuation as the break; the
line's speech window is divided between them by the ASR segment boundaries inside it (linear by
speech characters within each segment) — proportional to characters when the line has one
segment.  Captions are never shrunk below the normal size unless one word alone is too wide.
Without the flag every caption is built exactly as before.

--voice-over-placement (S7 V.O. narration): dialogue units spoken by a VOICE_ONLY_NO_PLATE narrator
are captioned at the placement's start/end (the mixed-in S4 wav), never ASR-assigned; every other
caption is built exactly as before.

--avoid-bands (2026-11-21, JA-01 E04 VU-004): <EP>_S6_RESIDUAL_BURN_BANDS.json {units: {uid: {y0, y1, texts?}}} -- units
whose kept S6 take still carries H3-burned text in our subtitle band (S6 retries UNRESOLVED).  A caption of such a unit
that would overlap the burned line is drawn just ABOVE it (never above mid-frame; else below it), so the two never
stack; the report row records ``moved_clear_of_burned_text``.  When the burned line IS the cue's line (JA-01 E07
VU-004 2026-11-22: moved above it, the viewer still read the same line twice) the cue is suppressed instead
(``suppressed_duplicate_cues``) -- from 2026-11-23 only on the STRICT verdict ACCEPT_CORRECT of
subtitle_text_match.strict_burned_line_check over the kept take's per-frame band OCR (units[uid].ocr), never on a
fuzzy match; every decision is in ``burned_line_checks``.  Every other caption is unchanged.

  build --episode EP --project <agentcut project> --asr <per-unit asr json> --contract <generation contract>
        --grouping <grouping plan> --source <picture_native.mp4> --out-ass <.ass> --out-video <subbed.mp4>
        [--language zh|en|ja|ko|es] [--voice-over-placement <EP>_voice_over_placement.json]
"""
from __future__ import annotations
import sys as _sys, pathlib as _pathlib
_sys.path.insert(0, str(_pathlib.Path(__file__).resolve().parents[0]))
import nalu_media_tools as _media
import lang_profile as _lang
import subtitle_tokens as _tokens

import argparse, difflib, json, math, os, re, subprocess, sys
from pathlib import Path

# Prefer clearing a cut only when the measured speech leaves room for it.
TAIL_GUARD = 0.25

EN_WRAP_CHARS = 42
EN_FONT_SIZE = 36
CAPTION_MAX_WIDTH = 720 - 40
FIRST_ROW_Y_9X16 = 0.71

#: caption layout per frame aspect.  9:16 is the historical layout (720x1280, 42 px CJK, 170 px bottom margin above the
#: platform UI, 15 CJK / 42 Latin per row).  16:9 (owner 2026-12-02 landscape support; 1280x720): a wider row (20 CJK /
#: 60 Latin / 24 Hangul), a slightly smaller glyph (40 px CJK = 5.6 % of the 720 px height) and a low 56 px margin --
#: landscape players put no UI over the bottom of the picture the way vertical feeds do; captions stay centred
#: inside a 1080 px column so a 2-row line never runs edge to edge.
#: 9:16 vertical position (owner 2026-12-04, SUBTITLE_H3_BAND_V1): MiniMax-H3 burns the spoken line centred at y ~0.71
#: of the frame (OCR of 26 real cuts + raw takes, 2026-12-04), our captions sat at 0.80 / 0.84 (bottom-anchored, 170 px
#: margin), so the caption jumped between a shot with H3's line and the next shot with ours.  Our FIRST row is now
#: centred on H3's typical line (``first_row_y``, fraction of the height, glyph centre); a second row goes BELOW it
#: (never higher up the face than H3's own line) and the block is pushed up only if it would cross the 170 px
#: platform-UI floor (``margin_bottom``).  16:9 keeps the bottom anchor.
CAPTION_LAYOUTS = {
    "9:16": {"W": 720, "H": 1280, "margin_bottom": 170, "line_h": 54, "max_width": 720 - 40, "side_margin": 72,
             "first_row_y": FIRST_ROW_Y_9X16,
             "font": {"zh": 42, "ja": 42, "ko": 40, "en": EN_FONT_SIZE},
             "wrap": {"zh": 15, "ja": 15, "ko": 18, "en": EN_WRAP_CHARS}},
    "16:9": {"W": 1280, "H": 720, "margin_bottom": 56, "line_h": 52, "max_width": 1080, "side_margin": 100,
             "font": {"zh": 40, "ja": 40, "ko": 38, "en": 34},
             "wrap": {"zh": 20, "ja": 20, "ko": 24, "en": 60}},
}


def caption_layout(aspect: str | None) -> dict:
    return CAPTION_LAYOUTS["16:9" if str(aspect or "").strip().lower().replace("x", ":") == "16:9" else "9:16"]


def scaled_layout(layout: dict, width: int | None, height: int | None) -> dict:
    """``layout`` for a picture of ``width`` x ``height`` (2026-12-05: a 768p H3 episode is delivered at 768x1344 /
    1344x768 instead of 720x1280 / 1280x720).  Vertical sizes (glyphs, row height, bottom margin) scale with the
    height, horizontal ones (row width, side margin) with the width, so every caption sits at the same fraction of
    the frame (``first_row_y`` 0.71 stays 0.71) and the glyph box keeps its share of the height (the A/V evidence
    pack's caption band / glyph-height rules are fractions).  Row character counts are unchanged.  The layout itself
    when the size matches or is unknown.  Pure."""
    if not width or not height or (int(width), int(height)) == (int(layout["W"]), int(layout["H"])):
        return layout
    kv, kh = float(height) / layout["H"], float(width) / layout["W"]
    out = dict(layout, W=int(width), H=int(height), scale=kv,
               margin_bottom=int(round(layout["margin_bottom"] * kv)), line_h=int(round(layout["line_h"] * kv)),
               max_width=int(round(layout["max_width"] * kh)), side_margin=int(round(layout["side_margin"] * kh)))
    out["font"] = {k: int(round(v * kv)) for k, v in layout["font"].items()}
    return out


def probe_frame(path: Path) -> tuple[int, int] | None:
    """(width, height) of the picture the captions are burned on; None when unreadable (the layout's own raster)."""
    try:
        run = subprocess.run([_media.require_ffprobe(), "-v", "error", "-select_streams", "v:0", "-show_entries",
                              "stream=width,height", "-of", "csv=p=0:s=x", str(path)],
                             capture_output=True, text=True, timeout=60, check=False)
        width, height = (int(v) for v in run.stdout.strip().splitlines()[0].split("x")[:2])
        return (width, height) if width > 0 and height > 0 else None
    except Exception:  # noqa: BLE001
        return None


#: transparent caption plate: rows start this far below the plate top (the plate is ``line_h * rows + 24`` tall)
PLATE_TOP_PAD = 8


def caption_default_y(layout: dict, plate_h: int, glyph_centre: float) -> int:
    """Plate top of one caption at its normal place.  ``glyph_centre``: px from a row's draw origin to the centre of
    the font's glyph box (font-dependent: STHeiti vs Noto CJK differ by ~10 px), so the first row's glyphs are centred
    on ``first_row_y`` whatever font the device resolved.  Without ``first_row_y`` (16:9) the plate sits on the bottom
    margin as before.  Pure."""
    H, floor = int(layout["H"]), int(layout["H"]) - int(layout["margin_bottom"])
    if layout.get("first_row_y") is None:
        return floor - plate_h
    y = int(round(float(layout["first_row_y"]) * H - PLATE_TOP_PAD - glyph_centre))
    return max(0, min(y, floor - plate_h))


def ass_alignment_margin(layout: dict, font_size: int) -> str:
    """``Alignment, MarginL, MarginR, MarginV`` of the ASS style (the record of where captions go; the burn itself
    draws PNG plates): top-centre (8) with the first row's top for a ``first_row_y`` layout, else bottom-centre (2) on
    the bottom margin."""
    side = layout["side_margin"]
    if layout.get("first_row_y") is None:
        return f"2,{side},{side},{layout['margin_bottom']}"
    return f"8,{side},{side},{int(round(float(layout['first_row_y']) * layout['H'] - font_size / 2))}"


def glyph_centre_px(font, sample: str) -> float:
    """Centre of ``sample``'s glyph box below the draw origin (PIL ``la`` anchor), px."""
    box = font.getbbox(sample)
    return (box[1] + box[3]) / 2.0

def cjk(text: str) -> str:
    return "".join(ch for ch in text if "一" <= ch <= "鿿")

def latin(text: str) -> str:
    """English comparison form: lowercase letters and digits only."""
    return "".join(ch for ch in text.lower() if ("a" <= ch <= "z") or ch.isdigit())

def speech(text: str, language: str = "zh") -> str:
    # ja / ko / es: the lang_profile comparison form (es: lower-case, accents folded, ¿ ¡ dropped)
    if language in ("ja", "ko", "es"):
        return _lang.normalise(text, language)
    # en: a contraction compares as its expansion (the line's "don't" vs an ASR "do not")
    # zh: Traditional folded to Simplified (an ASR read in Traditional is the same line; 0899 E20 2026-11-30)
    return latin(_lang.expand_en_contractions(text)) if language == "en" else cjk(_lang.t2s(text))

def weight(text: str, language: str = "zh") -> int:
    """Timing weight of one line: CJK characters (zh) or words (en)."""
    if language == "en":
        return len(re.findall(r"[A-Za-z0-9]+(?:['\u2019][A-Za-z0-9]+)*", text))
    if language in ("ja", "ko", "es"):  # es: Spanish words, accented letters inside the word
        return _lang.speech_units(text, language)
    return len(cjk(text))

def sim(a: str, b: str, language: str = "zh") -> float:
    a, b = speech(a, language), speech(b, language)
    return difflib.SequenceMatcher(None, a, b).ratio() if a and b else 0.0

def ass_time(t: float) -> str:
    t = max(0.0, t); h = int(t // 3600); m = int(t % 3600 // 60); s = t % 60
    return f"{h}:{m:02d}:{s:05.2f}"

#: Line-breaking rules (kinsoku; owner 2026-11-19: 「我和我姐姐差点被你的同伴对付了」 / 「！」 left the exclamation mark
#: alone on the second row).  No row may START with closing punctuation, no row may END with an opening bracket,
#: and no row is a single character.  The zh / ja wrap and the cue splitter both follow these rules.
NO_LINE_START = set("，。！？、；：」』）】》〉〕］｝’”…—～・ー,.!?;:)]}%·ぁぃぅぇぉっゃゅょゎァィゥェォッャュョヮヵヶ々〻゛゜ヽヾゝゞ")
NO_LINE_END = set("「『（【《〈〔［｛‘“([{")
CLAUSE_PUNCT = set("，。！？；：、,.!?;:")


def _break_ok(text: str, i: int) -> bool:
    """A row break before ``text[i]`` keeps the kinsoku rules (``text`` without spaces counted) and never falls inside
    a protected token (subtitle_tokens: roan.life, www.x.com, 3.5, 第2.5集's 2.5, e.g., Mr.; 2026-12-05)."""
    return (0 < i < len(text) and text[i] not in NO_LINE_START and text[i - 1] not in NO_LINE_END
            and text[i - 1:i + 1] not in ("……", "——") and not _tokens.inside_protected(text, i))


def _visible_len(row: str) -> int:
    return len(row.replace(" ", ""))


#: Japanese phrase (bunsetsu) boundaries (deep review 1485 E09, 2026-11-23: 「一人で結末を変えら／れると思い上がった。」
#: split the verb 変えられる across the rows; 「…オルソー家／の生路に…」 hung the particle の on row 2).  A native
#: subtitle breaks AFTER a particle or punctuation, before the next content word -- never inside a kanji / katakana
#: compound, never between a kanji stem and its okurigana / particle.
JA_PARTICLES = set("はがをにでとへもやの")
JA_PARTICLE_PAIRS = ("から", "まで", "より", "けど", "ので", "のに", "だけ", "しか", "って", "ても", "でも", "には",
                     "では", "とは", "へは", "にも", "とも", "ながら")
_HIRAGANA = re.compile(r"[\u3041-\u309f]")
_KATAKANA = re.compile(r"[\u30a0-\u30ff]")
_KANJI = re.compile(r"[\u3400-\u9fff\u3005]")


def _ja_kind(ch: str) -> str:
    return ("H" if _HIRAGANA.match(ch) else "K" if _KATAKANA.match(ch) else "J" if _KANJI.match(ch)
            else "P" if ch in CLAUSE_PUNCT or ch in NO_LINE_START or ch in NO_LINE_END else "O")


def ja_break_cost(text: str, i: int) -> float:
    """Extra cost of a Japanese row / cue break before ``text[i]``: negative after a particle that is followed by a
    new content word (kanji / katakana / quote), positive inside a word (kanji-kanji, katakana-katakana) or between a
    stem and its okurigana / particle (kanji or katakana -> hiragana) or inside a hiragana run."""
    if not 0 < i < len(text):
        return 0.0
    a, b = text[i - 1], text[i]
    ka, kb = _ja_kind(a), _ja_kind(b)
    if ka == "P" or kb == "P":
        return 0.0                                   # punctuation: the clause bonus / kinsoku rules decide
    after_particle = a in JA_PARTICLES or text[max(0, i - 2):i] in JA_PARTICLE_PAIRS or \
        text[max(0, i - 3):i] in JA_PARTICLE_PAIRS
    if after_particle and kb in ("J", "K", "O"):
        return -2.5                                  # 一人で｜結末を｜変えられると｜思い上がった
    if after_particle and kb == "H":
        return 0.5                                   # e.g. は｜いつも: plausible, not preferred
    if ka in ("J", "K") and kb == "H":
        return 4.0                                   # 変え｜られる / 家｜の: stem and its okurigana / particle
    if ka == kb and ka in ("J", "K"):
        return 3.0                                   # inside a compound: 結｜末, オル｜ソー
    if ka == "H" and kb == "H":
        return 2.0                                   # inside an inflection: 変えら｜れる
    return 0.0


def wrap(text: str, width: int = 15, language: str = "zh") -> str:
    """zh / ja character wrap: the fewest rows of at most ``width`` characters (a closing punctuation mark may
    hang one past it), rows as even as possible, a break after clause punctuation preferred, never breaking
    against the kinsoku rules, never a one-character row.  ``language`` ja also prefers phrase boundaries
    (:func:`ja_break_cost`)."""
    text = text.strip()
    if len(text) <= width:
        return text
    rows = -(-len(text) // width)
    target = len(text) / rows
    best, best_cost = None, float("inf")
    for i in range(2, len(text) - 1):
        head = text[:i]
        limit = width + (1 if head[-1] in NO_LINE_START else 0)
        if len(head) > limit or not _break_ok(text, i):
            continue
        cost = abs(i - target) - (3.5 if head[-1] in CLAUSE_PUNCT else 0.0)
        if language == "ja":
            cost += ja_break_cost(text, i)
        # the rest must still fit the remaining rows
        if len(text) - i > width * (rows - 1) + 1:
            cost += 50
        if cost < best_cost:
            best, best_cost = i, cost
    if best is None:  # nothing satisfies the rules (very short text): the old hard cut, rules relaxed
        best = min(width, len(text) - 2) if len(text) > 3 else len(text)
        if best >= len(text):
            return text
        if _tokens.inside_protected(text, best):  # never inside roan.life / 3.5: the row runs to the token's end
            start, end = next((a, b) for a, b in _tokens.protected_spans(text) if a < best < b)
            best = end if end < len(text) - 1 else start  # a token closing the text moves to the next row whole
            if best <= 0:
                return text
    return text[:best] + "\\N" + wrap(text[best:], width, language)


def wrap_ja(text: str, width: int = 15) -> str:
    """Japanese: the zh character wrap at phrase boundaries (:func:`ja_break_cost`)."""
    return wrap(text, width, "ja")

def wrap_en(text: str, width: int = EN_WRAP_CHARS) -> str:
    """Word-boundary wrap, at most 2 lines: a line over ``width`` is split at the word
    boundary that best balances the two halves (never inside a word).  A split that would leave a row of one
    character, start a row with closing punctuation or end one with an opening bracket is used only when
    nothing else exists (ko: 「…했어 !」)."""
    text = " ".join(text.split())
    words = text.split(" ")
    if len(text) <= width or len(words) < 2:
        return text

    def bad(i: int) -> int:
        a, b = " ".join(words[:i]), " ".join(words[i:])
        return int(_visible_len(a) <= 1 or _visible_len(b) <= 1 or b[:1] in NO_LINE_START or a[-1:] in NO_LINE_END
                   or _tokens.is_abbreviation(words[i - 1]))  # never "Mr." / "e.g." at a row end (2026-12-05)

    best = min(range(1, len(words)),
               key=lambda i: (bad(i), max(len(" ".join(words[:i])), len(" ".join(words[i:]))),
                              -int(words[i - 1][-1:] in ",.;:!?")))
    return " ".join(words[:best]) + "\\N" + " ".join(words[best:])

KO_WRAP_CHARS = 18


def wrap_ko(text: str, width: int = KO_WRAP_CHARS) -> str:
    """Korean: word-space wrap like English (never inside a word), at most 2 rows."""
    return wrap_en(text, width)


CUE_BREAK_PUNCT = ",.;:!?—，。！？；：、"


def split_cues(text: str, fits, language: str = "zh") -> list[str]:
    """Split one dialogue line into sequential caption cues that each ``fits`` (normal size, <= 2 rows).

    Tokens are words (en) or characters (zh).  The cue count is the smallest that fits; among the
    splits with that count the one with the most even cue lengths wins, a break right after clause
    punctuation being preferred.  A line that already fits is returned unchanged as a single cue.
    """
    english = language in ("en", "ko", "es")  # space-separated tokens (Korean / Spanish wrap at word spaces too)
    text = " ".join(text.split()) if english else text.strip()
    if not text or fits(text):
        return [text] if text else []
    # zh / ja: characters, a protected token (roan.life, 3.5, e.g., Mr.) being one unit that is never split
    tokens = text.split(" ") if english else _tokens.char_tokens(text)
    joiner = " " if english else ""
    T = len(tokens)
    offsets = [0]
    for tok in tokens:
        offsets.append(offsets[-1] + len(tok) + (1 if english else 0))
    cache: dict[tuple[int, int], bool] = {}

    def ok(i: int, j: int) -> bool:
        if (i, j) not in cache:
            cache[(i, j)] = j == i + 1 or fits(joiner.join(tokens[i:j]))
        return cache[(i, j)]

    # fewest cues: BFS layers over token boundaries
    reach, n = {0}, 0
    while T not in reach:
        reach = {j for i in reach for j in range(i + 1, T + 1) if ok(i, j)} - {0}
        n += 1
    target = len(text) / n

    def cost(i: int, j: int) -> float:
        chunk = joiner.join(tokens[i:j])
        c = ((len(chunk) - target) / target) ** 2
        # kinsoku (owner 2026-11-19): a cue never starts with closing punctuation, never ends with an opening
        # bracket and is never one character -- heavily priced, not forbidden, so a split always exists
        if (i > 0 and chunk[:1] in NO_LINE_START) or (j < T and chunk[-1:] in NO_LINE_END) or _visible_len(chunk) <= 1:
            c += 100.0
        if j < T and english and _tokens.is_abbreviation(tokens[j - 1]):
            c += 100.0                              # "Mr." / "e.g." never ends a cue (2026-12-05)
            return c + 0.5
        if language == "ja" and j < T:
            c += 0.25 * ja_break_cost(text, offsets[j])  # a cue boundary is a phrase boundary too
        return c if j == T or tokens[j - 1][-1:] in CUE_BREAK_PUNCT else c + 0.5

    # best[k][j]: cheapest split of tokens[:j] into k cues
    INF = float("inf")
    best = [{0: (0.0, None)}] + [dict() for _ in range(n)]
    for k in range(1, n + 1):
        for i, (c0, _) in best[k - 1].items():
            for j in range(i + 1, T + 1):
                # ``fits`` is not monotone (a one-row chunk of wide glyphs can overflow while the same
                # chunk plus a word wraps to two rows that fit), so a miss must not end the scan: the
                # BFS above counted cues over every reachable boundary.
                if not ok(i, j):
                    continue
                c = c0 + cost(i, j)
                if c < best[k].get(j, (INF, None))[0]:
                    best[k][j] = (c, i)
    cuts, j = [], T
    for k in range(n, 0, -1):
        i = best[k][j][1]
        cuts.append((i, j))
        j = i
    return [joiner.join(tokens[i:j]) for i, j in reversed(cuts)]


def cue_boundaries(cues: list[str], start: float, end: float, segs: list[dict],
                   language: str = "zh") -> list[float]:
    """Source-time boundaries [start, b1, ..., end] of ``cues`` inside the line window [start, end].

    The ASR segments lying in the window are knots (cumulative speech characters -> segment end /
    next segment start), so a cue boundary follows the measured speech; inside a segment, and when
    the window holds a single segment, time is linear in speech characters.
    """
    weights = [max(1, len(speech(c, language))) for c in cues]
    total = float(sum(weights))
    inside = [s for s in segs if speech(s.get("text") or "", language)
              and float(s["start"]) >= start - 0.05 and float(s["end"]) <= end + 0.05]
    knots = [(0.0, start)]
    if len(inside) >= 2:
        seg_total = float(sum(len(speech(s["text"], language)) for s in inside)) or 1.0
        acc = 0.0
        for a, b in zip(inside, inside[1:]):
            acc += len(speech(a["text"], language))
            t = (max(start, min(end, float(a["end"]))) + max(start, min(end, float(b["start"])))) / 2
            knots.append((acc / seg_total, max(knots[-1][1], t)))
    knots.append((1.0, max(knots[-1][1], end)))

    def at(frac: float) -> float:
        for (f0, t0), (f1, t1) in zip(knots, knots[1:]):
            if frac <= f1:
                return t0 if f1 <= f0 else t0 + (t1 - t0) * (frac - f0) / (f1 - f0)
        return end

    out, acc = [start], 0.0
    for w in weights[:-1]:
        acc += w
        out.append(at(acc / total))
    out.append(end)
    return out


#: CAPTION_WORD_TIMES_V1 (ROAN "Everyday finds" E03 VU-008, 2026-12-17): whisper heard "I was upstairs at ten. Who answered
#: the door? I did." as one segment, the span was shared out by text length, and "I did." stood on screen 0.8 s before it
#: was said -- the pause the scene is built on
WORD_PAUSE_S = 0.6
#: whisper hangs a silence onto the next word ("I" 2.84-4.92 s after "kitchen", E03 VU-006): no word is said for a second
STRETCHED_WORD_S, SPOKEN_WORD_S = 1.0, 0.4


def split_by_words(segs: list[dict]) -> list[dict]:
    """The segments cut at sentence ends and at pauses, from their word times; one without word times stays whole."""
    out: list[dict] = []
    for seg in segs:
        words = [w for w in seg.get("words") or [] if w.get("start") is not None and w.get("end") is not None]
        if len(words) < 2:
            out.append(seg)
            continue
        words = [words[0]] + [{**w, "start": round(float(w["end"]) - SPOKEN_WORD_S, 3)}
                              if float(w["end"]) - float(w["start"]) >= STRETCHED_WORD_S else w for w in words[1:]]
        group = [words[0]]
        for prev, word in zip(words, words[1:]):
            if (float(word["start"]) - float(prev["end"]) >= WORD_PAUSE_S
                    or re.search(r"[.?!。？！…][\"'”’)]*$", str(prev["word"]).strip())):
                out.append({"start": float(group[0]["start"]), "end": float(group[-1]["end"]),
                            "text": "".join(str(w["word"]) for w in group).strip(), "words": group})
                group = []
            group.append(word)
        out.append({"start": float(group[0]["start"]), "end": float(group[-1]["end"]),
                    "text": "".join(str(w["word"]) for w in group).strip(), "words": group})
    return out


def assign(lines: list[dict], segs: list[dict], clip_dur: float,
           language: str = "zh") -> list[tuple[dict, float, float]]:
    """Return (line, local_start, local_end) per line."""
    segs = [s for s in segs if speech(s["text"], language)]
    joiner = " " if _lang.is_word_language(language) else _lang.profile(language).joiner
    if not lines:
        return []
    if not segs:
        span = clip_dur / len(lines)
        return [(ln, i * span, (i + 1) * span) for i, ln in enumerate(lines)]
    if len(segs) < len(lines):
        segs = [s for s in split_by_words(segs) if speech(s["text"], language)]
    n, m = len(lines), len(segs)
    if m >= n:
        # split segments into n consecutive groups maximising similarity (DP over boundaries)
        best = None
        import itertools
        for cuts in itertools.combinations(range(1, m), n - 1):
            bounds = [0, *cuts, m]
            score = 0.0
            for i in range(n):
                group = segs[bounds[i]:bounds[i + 1]]
                score += sim(lines[i]["text"], joiner.join(g["text"] for g in group), language)
            if best is None or score > best[0]:
                best = (score, bounds)
        bounds = best[1]
        out = []
        for i in range(n):
            group = segs[bounds[i]:bounds[i + 1]]
            out.append((lines[i], group[0]["start"], group[-1]["end"]))
        return out
    # fewer segments than lines: split the whole speech span by character (zh) / word (en) count
    start, end = segs[0]["start"], segs[-1]["end"]
    total = sum(weight(ln["text"], language) or 1 for ln in lines)
    out, t = [], start
    for ln in lines:
        d = (end - start) * ((weight(ln["text"], language) or 1) / total)
        out.append((ln, t, t + d)); t += d
    return out

def caption_window(clip: dict, source_start: float, source_end: float,
                   pad: float = 0.08, bridge_seconds: float = 0.0) -> tuple[float, float] | None:
    """Map source seconds to timeline seconds; never clip measured speech for styling.

    Match the portable renderer: constant 1x only. Unsupported retiming must
    be implemented in both consumers before it can be accepted here.
    ``bridge_seconds`` (CAMERA_GRAMMAR_V1 L-cut, clip metadata ``sound_bridge_out``): the clip's
    audio plays on that long over the next picture, so its captions may too.
    """
    start, duration, source_in = (float(clip.get(k, default)) for k, default in
                                  (("start", 0), ("duration", 0), ("in", 0)))
    values = (start, duration, source_in, source_start, source_end, pad)
    if not all(math.isfinite(v) and v >= 0 for v in values) or duration <= 0:
        raise ValueError("invalid caption/source time")
    if source_end <= source_start:
        raise ValueError("invalid speech interval")
    for key in ("speed", "playbackRate"):
        if key in clip and float(clip[key]) != 1:
            raise ValueError("subtitle timing requires supported 1x portable timeline")
    local_start, local_end = source_start - source_in, source_end - source_in
    if bridge_seconds > 0:
        duration += float(bridge_seconds)
    if local_end <= 0 or local_start >= duration:
        return None
    # Do not resurrect speech removed by a source trim using padding.
    s = max(0.0, local_start - pad)
    spoken_end = min(duration, local_end)
    tail_limit = max(spoken_end, duration - TAIL_GUARD)
    e = min(duration, tail_limit, max(local_end + pad, s + 0.8))
    return (start + s, start + e) if e > s else None


def voice_over_captions(contract: dict, placement: dict | None) -> dict[int, dict]:
    """dialogue_units index -> placement row for V.O. narration (speaker is VOICE_ONLY_NO_PLATE).

    Without a placement file nothing is treated as V.O., so every other caption is built exactly
    as before.  Rows are matched on shot id + normalized text, in authored order.
    """
    if not placement:
        return {}
    voice_only = {str(e.get("character_id")) for e in contract.get("character_entities") or []
                  if str((e.get("identity_source") or {}).get("mode") or "") == "VOICE_ONLY_NO_PLATE"}
    norm = lambda text: "".join(ch for ch in str(text).lower() if ch.isalnum())  # noqa: E731
    remaining = list(placement.get("rows") or [])
    out: dict[int, dict] = {}
    for index, d in enumerate((contract.get("audio_contract") or {}).get("dialogue_units") or []):
        if str(d.get("speaker_id") or "") not in voice_only:
            continue
        hit = next((row for row in remaining if str(row.get("shot_id")) == str(d.get("shot_id"))
                    and norm(row.get("text") or "") == norm(d.get("text") or "")), None)
        if hit is not None:
            remaining.remove(hit)
            out[index] = hit
    return out


def contract_lines_by_unit(contract: dict, shot2unit: dict[str, str], id2name: dict[str, str],
                           voice_over: dict[int, dict]) -> tuple[dict[str, list[dict]], list[dict]]:
    """(unit_id -> its contract lines in order, lines whose shot belongs to no video unit).

    A line on a shot that no unit of the grouping plan carries has no clip and no audio in the cut, so there is
    nothing to time a caption from: it is reported (``unmapped_dialogue_lines``), never burned in, and the rest of
    the episode is still captioned.  V.O. narration (``voice_over``) is timed from the S7 placement, not here.
    """
    lines_by_unit: dict[str, list[dict]] = {}
    unmapped: list[dict] = []
    for index, d in enumerate((contract.get("audio_contract") or {}).get("dialogue_units") or []):
        if index in voice_over:
            continue  # V.O. narration: not in the unit's native audio, timed from the S7 placement
        shot_id = str(d.get("shot_id") or "")
        speaker = id2name.get(str(d.get("speaker_id") or ""), str(d.get("speaker_id") or ""))
        unit_id = shot2unit.get(shot_id)
        if unit_id is None:
            unmapped.append({"shot_id": shot_id, "speaker": speaker, "text": d.get("text"),
                             "reason": "DIALOGUE_SHOT_IN_NO_VIDEO_UNIT"})
            continue
        lines_by_unit.setdefault(unit_id, []).append({"shot_id": d["shot_id"], "speaker": speaker, "text": d["text"]})
    return lines_by_unit, unmapped


def blur_boxes_px(covered: list[tuple[float, float, list[dict]]], width: int, height: int
                  ) -> list[tuple[float, float, tuple[int, int, int, int]]]:
    """(start, end, (x, y, w, h)) in even pixels for every BLUR box of the scan (H3_BURNED_TEXT_COVER_V1 tight
    cover, owner 2026-11-19); SKIP boxes (over the area cap / on a face) are never drawn."""
    out = []
    for start, end, boxes in covered:
        for box in boxes:
            if str(box.get("action") or "") != "BLUR":
                continue
            x0 = max(0, int(box["x0"] * width) // 2 * 2); y0 = max(0, int(box["y0"] * height) // 2 * 2)
            x1 = min(width // 2 * 2, math.ceil(box["x1"] * width / 2) * 2)
            y1 = min(height // 2 * 2, math.ceil(box["y1"] * height / 2) * 2)
            if x1 - x0 >= 4 and y1 - y0 >= 4:
                out.append((float(start), float(end), (x0, y0, x1 - x0, y1 - y0)))
    return out


def blur_sigma(box_h: int, cover_cfg: dict) -> float:
    """Gaussian sigma for one text box: proportional to its height (glyph strokes vanish), clamped."""
    k = float(cover_cfg.get("blur_sigma_per_height", 0.35))
    return round(min(float(cover_cfg.get("blur_sigma_max", 14)), max(float(cover_cfg.get("blur_sigma_min", 4)), k * box_h)), 2)


def caption_y(default_y: int, cap_h: int, cap_x: tuple[int, int], start: float, end: float,
              blurs: list[tuple[float, float, tuple[int, int, int, int]]], height: int, gap: int = 8,
              bottom_margin: int = 24, top_limit: float = 0.5) -> int:
    """Where to draw one caption so it never sits on a blurred box on screen with it (owner 2026-11-19).

    The caption keeps its normal place unless a blur box active during [start, end] overlaps it; then it goes
    just below the boxes when there is room above the bottom margin, else just above them (not above
    ``top_limit`` of the frame); when neither fits it stays where it was."""
    hit = [r for s0, e0, r in blurs if s0 < end and e0 > start
           and not (r[0] + r[2] <= cap_x[0] or r[0] >= cap_x[1])
           and not (r[1] + r[3] <= default_y or r[1] >= default_y + cap_h)]
    if not hit:
        return default_y
    active = [r for s0, e0, r in blurs if s0 < end and e0 > start and not (r[0] + r[2] <= cap_x[0] or r[0] >= cap_x[1])]
    top = min(r[1] for r in hit)
    bottom = max(r[1] + r[3] for r in hit)
    below = bottom + gap
    if below + cap_h <= height - bottom_margin and not any(
            not (r[1] + r[3] <= below or r[1] >= below + cap_h) for r in active):
        return below
    above = top - gap - cap_h
    if above >= int(top_limit * height) and not any(
            not (r[1] + r[3] <= above or r[1] >= above + cap_h) for r in active):
        return above
    return default_y


def avoid_rects(bands: dict, clips: list[dict], width: int, height: int
                ) -> list[tuple[float, float, tuple[int, int, int, int]]]:
    """(start, end, (x, y, w, h)) on the timeline for each unit's residual burned-text band (fractions of the frame),
    over the unit's whole on-screen window; the band spans the centred caption width."""
    out = []
    for clip in clips:
        uid = str((clip.get("metadata") or {}).get("source_id") or "")
        band = (bands or {}).get(uid)
        if not isinstance(band, dict):
            continue
        y0 = max(0, int(float(band["y0"]) * height)); y1 = min(height, math.ceil(float(band["y1"]) * height))
        if y1 - y0 >= 2:
            start = float(clip["start"])
            out.append((start, start + float(clip["duration"]), (20, y0, width - 40, y1 - y0)))
    return out


def burned_band_texts(path: Path | None) -> dict[str, list[str]]:
    """{unit id: OCR texts of the burned line} from ``<EP>_S6_RESIDUAL_BURN_BANDS.json`` (units[uid].texts)."""
    if not path or not Path(path).is_file():
        return {}
    try:
        units = (json.loads(Path(path).read_text(encoding="utf-8")) or {}).get("units") or {}
    except (OSError, ValueError):
        return {}
    return {str(uid): [str(t) for t in (row.get("texts") or []) if str(t).strip()]
            for uid, row in units.items() if isinstance(row, dict) and row.get("texts")}


def burned_band_ocr(path: Path | None, exclude: set[str] | None = None) -> dict[str, dict]:
    """{unit id: per-frame band OCR of the kept take} from ``<EP>_S6_RESIDUAL_BURN_BANDS.json`` (units[uid].ocr:
    {source, model, lang, frames | error}); a unit listed without it maps to {} (the strict check then rejects).
    ``exclude``: units left out entirely (cleaned by the local text removal: the kept take's OCR no longer describes
    the picture, so no strict verdict is taken from it and our cue stays)."""
    if not path or not Path(path).is_file():
        return {}
    try:
        units = (json.loads(Path(path).read_text(encoding="utf-8")) or {}).get("units") or {}
    except (OSError, ValueError):
        return {}
    return {str(uid): dict(row.get("ocr") or {}) for uid, row in units.items()
            if isinstance(row, dict) and str(uid) not in (exclude or set())}


def text_removed_units(path: Path | None) -> set[str]:
    """Units whose picture S7 cleaned locally (``<EP>_TEXT_REMOVAL.json`` rows with status APPLIED,
    tools/burned_text_removal.py, owner 2026-11-23): their burned line is gone from the picture we caption, so our
    cue is never suppressed for them and no strict verdict of the original take applies."""
    if not path or not Path(path).is_file():
        return set()
    try:
        units = (json.loads(Path(path).read_text(encoding="utf-8")) or {}).get("units") or {}
    except (OSError, ValueError):
        return set()
    return {str(uid) for uid, row in units.items() if isinstance(row, dict) and row.get("status") == "APPLIED"}


#: SCENE_CHUNK (owner 2026-12-01, option A, 0899 E22): when H3 burned ANY of a chunk's dialogue as captions with the
#: correct text (strict check ACCEPT_CORRECT or ACCEPT_PARTIAL), none of our subtitles is drawn for that chunk
CHUNK_CAPTIONS_OFF = "SCENE_CHUNK_DIALOGUE_BURNED_IN_PICTURE"
CHUNK_ACCEPTING = ("ACCEPT_CORRECT", "ACCEPT_PARTIAL")
#: LINE_UNIT (owner 2026-12-02): the same for a per-line unit whose burned dialogue is correct (whole or part).  Its
#: dropped cues share the verdict SCENE_CHUNK_CAPTIONS_OFF and the report key ``scene_chunk_captions_off`` (the
#: final-fix round / release / reviewers read those for "the model's captions are this unit's subtitles")
LINE_CAPTIONS_OFF = "LINE_UNIT_DIALOGUE_BURNED_IN_PICTURE"
#: owner 2026-12-05 ("never show both"): a unit / chunk whose burned text is beyond tolerance gets none of our cues
#: either; the unit stays a BURNED_TEXT finding (final-fix burn redo, then the release hold)
BURN_CAPTIONS_OFF = "BURN_CAPTIONS_OFF"
BURN_BEYOND_TOLERANCE = "H3_BURN_BEYOND_TOLERANCE"


#: owner review 2026-12-05 (焚骨宴 E03 「褥子」 -> 「补子」): the reason of a line whose rare character was burned wrong
RARE_CHAR_MISBURN = "RARE_CHAR_MISBURN"


def _rare_set(text: object, language: str) -> set[str]:
    """The line's flagged low-frequency characters (rare_chars.py); empty for a non-Chinese line.  Never raises."""
    if not str(language or "zh").lower().startswith("zh"):
        return set()
    try:
        import rare_chars as _rc  # noqa: PLC0415 -- same directory
        return _rc.line_rare_set(text)
    except Exception:  # noqa: BLE001
        return set()


def scene_chunk_units(grouping: dict | None) -> set[str]:
    """Units of a SCENE_CHUNK grouping plan (tools/h3_scene_chunk.py); empty for a LINE_UNIT episode."""
    return {str(u.get("unit_id")) for u in (grouping or {}).get("units") or []
            if isinstance(u, dict) and u.get("h3_unit_model") == "SCENE_CHUNK"}


#: CAPTION_PER_CUE_V1 (owner 2026-12-08, 焚骨宴 E07: 8 of 25 spoken lines had no caption at all).  The 12-05 rule
#: dropped every cue of a unit with ANY text in the band -- ledger / placard text on the table read as "burned" (score
#: 0.6, off-centre, one frame) and switched off our captions of lines H3 never captioned.  Now our cue is dropped only
#: where an H3 caption is actually VISIBLE during that cue: caption-like boxes (centred horizontal row, confident
#: read, caption-sized glyphs) in at least CAPTION_VISIBLE_MIN_COVER of the band-OCR frames of the cue's own span.
#: The unit's burn verdicts (final-fix burn redo, release hold) are unchanged.  Invariant: every spoken line has
#: exactly one visible caption -- H3's or ours.
CAPTION_PER_CUE = "CAPTION_PER_CUE_V1"
CAPTION_MIN_SCORE = 0.7
CAPTION_MAX_CENTRE_OFFSET = 0.12
CAPTION_MIN_GLYPH_AT_720 = 24.0
CAPTION_MAX_GLYPH_AT_720 = 120.0
CAPTION_BAND = (0.55, 0.95)
CAPTION_VISIBLE_MIN_COVER = 0.3
CAPTION_VISIBLE_MIN_FRAMES = 2
#: the S7 final-frame check: samples per second of a suppressed cue's span on the assembled picture, at most
#: FINAL_CHECK_MAX_SAMPLES per cue (free: local RapidOCR on a band crop)
FINAL_CHECK_FPS = 4.0
FINAL_CHECK_MAX_SAMPLES = 12
CAPTION_RESTORED = "NO_VISIBLE_H3_CAPTION_IN_FINAL_FRAMES"
_CAPTION_CHAR = re.compile(r"[A-Za-z぀-ヿ㐀-䶿一-鿿가-힯]")


def caption_like_box(box: dict, width: float, height: float) -> bool:
    """One OCR box (``{text, score, box: [x0, y0, x1, y1]}`` in full-frame pixels) that reads as a caption row: a
    confident read of >= 2 letters / characters, horizontal, centred, caption-sized and inside the caption band.
    Table / ledger / placard text (small, skewed, off-centre or a shaky read) is not.  The prototype rows
    ``{t, s, xc, yc}`` (fractions, no box) are judged on score, length, centring and band only.  Pure, never raises."""
    try:
        if not isinstance(box.get("box"), (list, tuple)) and box.get("xc") is not None:
            return float(box.get("score", box.get("s", 0.0)) or 0.0) >= CAPTION_MIN_SCORE and \
                len(_CAPTION_CHAR.findall(str(box.get("text", box.get("t", "")) or ""))) >= 2 and \
                abs(float(box["xc"]) - 0.5) <= CAPTION_MAX_CENTRE_OFFSET and \
                CAPTION_BAND[0] <= float(box.get("yc") or 0.0) <= CAPTION_BAND[1]
        x0, y0, x1, y1 = (float(v) for v in box.get("box") or [])
        w, h = float(width), float(height)
        bw, bh = x1 - x0, y1 - y0
        if w <= 0 or h <= 0 or bw <= 0 or bh <= 0:
            return False
        if float(box.get("score") or 0.0) < CAPTION_MIN_SCORE:
            return False
        if len(_CAPTION_CHAR.findall(str(box.get("text") or ""))) < 2 or bw < 1.5 * bh:
            return False
        if abs((x0 + x1) / 2.0 / w - 0.5) > CAPTION_MAX_CENTRE_OFFSET:
            return False
        glyph = bh * (720.0 / w if h >= w else 1280.0 / h)
        if not CAPTION_MIN_GLYPH_AT_720 <= glyph <= CAPTION_MAX_GLYPH_AT_720:
            return False
        return CAPTION_BAND[0] <= (y0 + y1) / 2.0 / h <= CAPTION_BAND[1]
    except (TypeError, ValueError):
        return False


def caption_cover(frames: list | None, window: tuple[float, float] | None) -> dict:
    """{frames, caption_frames, cover, texts} of the band-OCR ``frames`` (rows {t, w, h, boxes}) inside ``window``
    (seconds on the frames' clock; None = every frame): the share of sampled frames showing a caption-like row."""
    rows = [f for f in frames or [] if isinstance(f, dict)]
    if window is not None:
        lo, hi = window
        rows = [f for f in rows if lo <= float(f.get("t") or 0.0) <= hi]
    hits, texts = 0, []
    for f in rows:
        caps = [b for b in f.get("boxes") or [] if isinstance(b, dict)
                and caption_like_box(b, f.get("w") or 0, f.get("h") or 0)]
        if caps:
            hits += 1
            for b in caps:
                if b.get("text") not in texts and len(texts) < 6:
                    texts.append(b.get("text"))
    return {"frames": len(rows), "caption_frames": hits, "cover": round(hits / len(rows), 3) if rows else 0.0,
            "texts": texts}


def caption_visible(cov: dict) -> bool:
    return cov.get("caption_frames", 0) >= CAPTION_VISIBLE_MIN_FRAMES and \
        float(cov.get("cover") or 0.0) >= CAPTION_VISIBLE_MIN_COVER


def cue_clip_window(row: dict) -> tuple[float, float] | None:
    """The cue's own span on the kept take's clock (the band OCR's clock): its timeline start / end mapped through
    the clip's start and in-point; the line's spoken window when the row has no clip start; None without either."""
    try:
        if row.get("clip_start") is not None and row.get("start") is not None and row.get("end") is not None:
            off = float(row.get("source_in") or 0.0) - float(row["clip_start"])
            return float(row["start"]) + off, float(row["end"]) + off
        if row.get("source_start") is not None and row.get("source_end") is not None:
            return float(row["source_start"]), float(row["source_end"])
    except (TypeError, ValueError):
        pass
    return None


def sample_band_frames(video: Path, times: list[float], language: str = "zh", ocr=None) -> list[dict] | None:
    """Band-OCR rows {t, w, h, boxes} of the assembled ``video`` at ``times`` (timeline seconds): the crop
    CAPTION_BAND of each frame read with the dialogue language's recogniser (``ocr`` injectable).  None when the
    frames or the recogniser are unavailable -- never raises."""
    try:
        import cv2  # noqa: PLC0415
        if ocr is None:
            sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "tools"))
            import ocr_lang_models as _olm  # noqa: PLC0415
            engine, _model = _olm.engine(language)

            def ocr(img):
                return engine(img)[0] or []
        cap = cv2.VideoCapture(str(video))
        if not cap.isOpened():
            return None
        out = []
        try:
            for t in times:
                cap.set(cv2.CAP_PROP_POS_MSEC, max(0.0, float(t)) * 1000.0)
                ok, image = cap.read()
                if not ok or image is None:
                    continue
                h, w = image.shape[:2]
                y_off = int(round(h * CAPTION_BAND[0]))
                boxes = []
                for box, text, score in ocr(image[y_off:int(round(h * CAPTION_BAND[1]))]) or []:
                    xs = [float(p[0]) for p in box]
                    ys = [float(p[1]) + y_off for p in box]
                    boxes.append({"text": str(text), "score": round(float(score), 4),
                                  "box": [min(xs), min(ys), max(xs), max(ys)]})
                out.append({"t": round(float(t), 3), "w": int(w), "h": int(h), "boxes": boxes})
        finally:
            cap.release()
        return out
    except Exception:  # noqa: BLE001 -- no verdict: the first decision stands
        return None


def cue_sample_times(start: float, end: float) -> list[float]:
    lo, hi = float(start) + 0.08, float(end) - 0.08
    if hi <= lo:
        return [round((float(start) + float(end)) / 2.0, 3)]
    n = max(3, min(FINAL_CHECK_MAX_SAMPLES, int(math.ceil((hi - lo) * FINAL_CHECK_FPS))))
    return [round(lo + (hi - lo) * k / (n - 1), 3) for k in range(n)]


def restore_uncaptioned_cues(events: list, report: list, gone: list[dict], source: Path | None,
                             language: str = "zh", sampler=None) -> tuple[list, list, list[dict], list[dict]]:
    """S7 final-frame check (CAPTION_PER_CUE_V1, free, never a gate): every cue dropped as "H3 burned it" is checked
    on the assembled picture it will be drawn on -- band OCR at ~4 fps across the cue's span.  When no caption-like
    row is visible there, the viewer would see no caption at all: our cue is drawn after all (``caption_restored``).
    ``gone`` rows carry their dropped event in ``_event`` / ``_row``.  Returns (events, report, still gone, checks).
    No frames / no recogniser: nothing changes.  Never raises."""
    sampler = sampler or (lambda times: sample_band_frames(source, times, language) if source else None)
    still, checks = [], []
    for g in gone:
        ev, row = g.get("_event"), g.get("_row")
        if ev is None or row is None:
            still.append(g)
            continue
        try:
            frames = sampler(cue_sample_times(ev[0], ev[1]))
        except Exception:  # noqa: BLE001
            frames = None
        if not frames:
            still.append(g)
            continue
        cov = caption_cover(frames, None)
        check = {"unit_id": g.get("unit_id"), "shot_id": g.get("shot_id"), "text": g.get("text"),
                 "start": g.get("start"), "end": g.get("end"), **{k: cov[k] for k in ("frames", "caption_frames",
                                                                                      "cover", "texts")}}
        if caption_visible(cov):
            check["result"] = "H3_CAPTION_VISIBLE"
            still.append({**g, "final_frame_cover": cov["cover"]})
        else:
            check["result"] = CAPTION_RESTORED
            events.append(ev)
            report.append({**row, "caption_restored": CAPTION_RESTORED, "final_frame_cover": cov["cover"],
                           "suppressed_verdict": g.get("verdict")})
        checks.append(check)
    return events, report, still, checks


def suppress_already_burned(events: list, report: list, burned: dict[str, dict], language: str = "zh",
                            chunk_units: set[str] | None = None) -> tuple[list, list, list[dict], list[dict]]:
    """(events, report rows, suppressed rows, checks): a line of a unit whose kept take still shows burned text in our
    band is checked with the STRICT rule (subtitle_text_match.strict_burned_line_check, owner 2026-11-23: the >= 0.6
    fuzzy match of PR #299 suppressed our correct caption under a WRONG burned line -- 「嬷媽」, a missing character,
    「…看上你妈」, traditional characters).  ACCEPT_CORRECT drops the line's cues (every sequential piece);
    ACCEPT_PARTIAL (owner 2026-11-30: the burned text is a verbatim PART of the unit's line) does not hold the release
    and, since owner 2026-12-02 (correct burned subtitles -> none of ours), drops the line's cues too unless a line of
    the same unit was rejected (a SCENE_CHUNK unit: any accepted line drops every cue of the chunk);
    REJECT_WRONG / REJECT_UNSTABLE / NO_BURN keep them (--avoid-bands moves them clear of the burned band) and the
    unit stays a BURNED_TEXT P1 of the final fix round.  ``events`` and ``report`` are index-aligned.  Pure.

    Owner 2026-12-05 (焚骨宴 E03, supersedes the per-line rules above): our subtitle and H3's burned caption are never
    on screen together -- ANY burned text in a unit / chunk (or an unreadable band OCR of a unit S6 measured burned)
    drops every cue of that unit; within tolerance it is SCENE_CHUNK_CAPTIONS_OFF (accepted), beyond it
    BURN_CAPTIONS_OFF (the unit's verdicts keep their REJECT: final-fix burn redo, then the release hold).  A unit
    whose band OCR reads no text at all keeps its cues at the normal place.

    Owner 2026-12-08 (焚骨宴 E07, CAPTION_PER_CUE_V1, supersedes the unit-wide drop): within such a unit a cue is
    dropped only when H3's caption is VISIBLE during the cue's own span (caption_cover >= CAPTION_VISIBLE_MIN_COVER of
    the band-OCR frames, caption-like rows only: ledger / placard text is not a caption); every other cue is drawn.
    Without per-frame OCR or a cue window the unit-wide rule above applies (the S7 final-frame check,
    restore_uncaptioned_cues, then restores any dropped cue with no caption on the assembled picture).  Dropped rows
    carry ``_event`` / ``_row`` for that check (stripped from the report)."""
    if not burned:
        return events, report, [], []
    import subtitle_text_match as _stm
    # the unit's lines in order (a split line's cues share one line), with the spoken window in clip seconds
    lines: dict[str, list[dict]] = {}
    for row in report:
        uid = str(row.get("unit_id") or "")
        if uid not in burned:
            continue
        text = row.get("line_text") or row.get("text")
        key = (row.get("shot_id"), text)
        have = lines.setdefault(uid, [])
        if not any((x["shot_id"], x["text"]) == key for x in have):
            have.append({"shot_id": row.get("shot_id"), "text": text, "row": row})
    checks: dict[tuple, dict] = {}
    for uid, rows in lines.items():
        ocr = burned.get(uid) or {}
        rows.sort(key=lambda x: float(x["row"].get("source_start") if x["row"].get("source_start") is not None
                                      else x["row"].get("start") or 0.0))
        texts = [x["text"] for x in rows]
        for x in rows:
            row = x["row"]
            window = None
            if row.get("source_start") is not None and row.get("source_end") is not None:
                window = (float(row["source_start"]), float(row["source_end"]))
            frames = ocr.get("frames") if not ocr.get("error") else None
            verdict = _stm.strict_burned_line_check(frames, x["text"], language, spoken_window=window,
                                                    unit_lines=texts, sample_fps=ocr.get("sample_fps"))
            if row.get("unit_recut") and verdict["verdict"] == _stm.ACCEPT_CORRECT:
                # a re-cut unit's ASR is the derived clip's: its clock is not the kept take's -- never suppress
                verdict = {**verdict, "verdict": _stm.REJECT_UNSTABLE, "reasons": ["UNIT_RECUT_TIMEBASE"]}
            if ocr.get("error"):
                verdict["reasons"] = [*verdict.get("reasons", []), f"OCR_UNAVAILABLE {ocr['error']}"]
            rare = _rare_set(x["text"], language)
            # #446 recorded a rare-character look-alike (「褥」 -> 「补」) as REJECT_WRONG and KEPT our cue on top of the
            # burn.  Owner 2026-12-05 (焚骨宴 E03): never both captions on screen; a one-character look-alike / rare-
            # character substitution within BURN_TOLERANCE is an accepted burn (the strict check above counts a rare
            # character of the line as look-alike evidence).  The swap is only annotated here.
            misburn = _stm.rare_only_misburn(x["text"], verdict.get("distinct_reads") or verdict.get("segments")
                                             or [], rare) if rare else None
            if misburn:
                verdict = {**verdict, "reasons": [*verdict.get("reasons", []), f"{RARE_CHAR_MISBURN} " + ",".join(
                    f"{a}->{b}" for a, b in misburn["swaps"])]}
            checks[(uid, x["shot_id"], x["text"])] = {
                "unit_id": uid, "shot_id": x["shot_id"], "line": x["text"], **{k: verdict.get(k) for k in (
                    "verdict", "reasons", "segments", "burn_window", "spoken_window", "stable_cover", "mean_conf",
                    "min_conf", "jitter", "text_frames", "strict_verdict", "partial_of", "fragments", "tolerated",
                    "crossfade_frames", "warped",
                    "fragment_cover", "fragments_window")
                    if verdict.get(k) is not None},
                "ocr_source": ocr.get("source"), "ocr_model": ocr.get("model"),
                **({"rare_chars": sorted(rare)} if rare else {}),
                **({"rare_char_misburn": misburn} if misburn else {}),
                "suppressed": verdict["verdict"] == _stm.ACCEPT_CORRECT}
    # owner 2026-12-05 (焚骨宴 E03, "never show both"): H3's burned caption and our subtitle sit at the same place
    # (first_row_y 0.71) and are never on screen together.  A unit / chunk whose kept take carries ANY burned text in
    # our band (or whose band OCR could not be read: S6 measured a burn there) gets none of our cues.  Within
    # tolerance (every line accepted or not burned, at least one accepted: subtitle_text_match BURN_TOLERANCE) the
    # model's captions ARE the subtitles (SCENE_CHUNK_CAPTIONS_OFF, as option A of 2026-12-01 / 12-02); beyond it
    # our cues are dropped too (BURN_CAPTIONS_OFF) and the unit stays a BURNED_TEXT finding: the final-fix burn redo,
    # then the release hold.  Our subtitle is drawn only where H3 burned nothing.
    by_unit: dict[str, list[dict]] = {}
    for (uid, _sid, _text), c in checks.items():
        by_unit.setdefault(uid, []).append(c)
    burned_units, accepted_units = set(), set()
    for uid, rows_ in by_unit.items():
        verdicts = [str(c.get("verdict") or "") for c in rows_]
        unreadable = bool((burned.get(uid) or {}).get("error")) or not (burned.get(uid) or {}).get("frames")
        if unreadable or any(v != _stm.NO_BURN for v in verdicts):
            burned_units.add(uid)
            if any(v in _stm.ACCEPT_VERDICTS for v in verdicts) and \
                    all(v in _stm.ACCEPT_VERDICTS or v == _stm.NO_BURN for v in verdicts):
                accepted_units.add(uid)
    for (uid, _sid, _text), c in checks.items():
        if uid in accepted_units:
            c["scene_chunk_captions_off"] = True
        elif uid in burned_units:
            c["captions_off_beyond_tolerance"] = True
        c["suppressed"] = uid in burned_units
    keep_e, keep_r, gone = [], [], []
    for ev, row in zip(events, report):
        uid = str(row.get("unit_id") or "")
        if uid in burned_units and row.get("presence") != "VOICE_OVER":
            check = checks.get((uid, row.get("shot_id"), row.get("line_text") or row.get("text"))) or {}
            ok = uid in accepted_units
            # CAPTION_PER_CUE_V1 (owner 2026-12-08): drop our cue only where H3's caption is visible during THIS cue
            ocr = burned.get(uid) or {}
            window = cue_clip_window(row)
            cov = None
            if ocr.get("frames") and not ocr.get("error") and window is not None:
                cov = caption_cover(ocr["frames"], window)
                # no sampled frame in the cue's span is no evidence: the unit rule drops it and the S7 final-frame
                # check decides on the assembled picture
                if cov["frames"] >= CAPTION_VISIBLE_MIN_FRAMES and not caption_visible(cov):
                    keep_e.append(ev)
                    keep_r.append({**row, "caption_rule": CAPTION_PER_CUE, "h3_caption_cover": cov["cover"],
                                   "unit_burn": "ACCEPTED" if ok else BURN_BEYOND_TOLERANCE})
                    if check:
                        check.setdefault("cues_kept", 0)
                        check["cues_kept"] += 1
                    continue
            gone.append({"unit_id": row.get("unit_id"), "shot_id": row.get("shot_id"), "text": row.get("text"),
                         "_event": ev, "_row": row,
                         **({"caption_rule": CAPTION_PER_CUE, "h3_caption_cover": cov["cover"],
                             "h3_caption_texts": cov["texts"]} if cov is not None else {}),
                         "start": row.get("start"), "end": row.get("end"),
                         "verdict": "SCENE_CHUNK_CAPTIONS_OFF" if ok else BURN_CAPTIONS_OFF,
                         "line_verdict": check.get("verdict"), "burned_segments": check.get("segments"),
                         "reason": (CHUNK_CAPTIONS_OFF if uid in (chunk_units or set()) else LINE_CAPTIONS_OFF)
                         if ok else BURN_BEYOND_TOLERANCE,
                         **({"unit_model": "LINE_UNIT"} if uid not in (chunk_units or set()) else {})})
            continue
        keep_e.append(ev)
        keep_r.append(row)
    dropped = {(str(g.get("unit_id") or ""), g.get("shot_id")) for g in gone}
    for (uid, sid, _text), c in checks.items():
        c["suppressed"] = (uid, sid) in dropped
    return keep_e, keep_r, gone, list(checks.values())


def caption_y_above(default_y: int, cap_h: int, start: float, end: float,
                    rects: list[tuple[float, float, tuple[int, int, int, int]]], height: int, gap: int = 8,
                    bottom_margin: int = 24, top_limit: float = 0.5, below_floor: int | None = None) -> int:
    """Where to draw one caption so it never stacks on a residual burned line (JA-01 E04 VU-004 2026-11-21): unchanged
    when no band on screen with it overlaps; else just ABOVE the band (not above ``top_limit``), else just below it
    (inside the bottom margin), else unchanged.  ``below_floor`` (px from the bottom; 9:16 captions on H3's band,
    SUBTITLE_H3_BAND_V1): try just BELOW the band first while the caption stays above that platform-UI floor -- the
    burned line now sits where our caption does, and above it is the speaker's chin."""
    hit = [r for s0, e0, r in rects if s0 < end and e0 > start
           and not (r[1] + r[3] <= default_y or r[1] >= default_y + cap_h)]
    if not hit:
        return default_y
    top = min(r[1] for r in hit)
    bottom = max(r[1] + r[3] for r in hit)
    if below_floor is not None and bottom + gap + cap_h <= height - below_floor:
        return bottom + gap
    above = top - gap - cap_h
    if above >= int(top_limit * height):
        return above
    below = bottom + gap
    if below + cap_h <= height - bottom_margin:
        return below
    return default_y


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--episode", required=True); ap.add_argument("--project", required=True, type=Path)
    ap.add_argument("--asr", required=True, type=Path); ap.add_argument("--contract", required=True, type=Path)
    ap.add_argument("--grouping", required=True, type=Path); ap.add_argument("--source", required=True, type=Path)
    ap.add_argument("--out-ass", required=True, type=Path); ap.add_argument("--out-video", required=True, type=Path)
    ap.add_argument("--out-report", type=Path); ap.add_argument("--pad", type=float, default=0.08)
    ap.add_argument("--language", choices=_lang.LANGUAGES, default="zh")
    ap.add_argument("--aspect-ratio", choices=("9:16", "16:9"), default=None,
                    help="frame aspect of the cut (default: the episode's recorded aspect, 9:16 when none)")
    ap.add_argument("--voice-over-placement", type=Path,
                    help="<EP>_voice_over_placement.json: V.O. narration lines are timed from it, never ASR-assigned")
    ap.add_argument("--split-long-captions", action="store_true",
                    help="CAMERA_GRAMMAR_V1: a line too long for 2 normal-size rows becomes sequential cues")
    ap.add_argument("--cover-band", action="store_true",
                    help="H3_BURNED_TEXT_COVER_V1: blur the burned text boxes of --cover-intervals; captions move clear of them")
    ap.add_argument("--cover-intervals", type=Path,
                    help="burned_text_cover.py scan output: per burned-text run, the tight boxes to blur")
    ap.add_argument("--avoid-bands", type=Path,
                    help="<EP>_S6_RESIDUAL_BURN_BANDS.json: captions of these units move clear of the residual "
                         "H3-burned line (above it) instead of stacking on it")
    ap.add_argument("--text-removal", type=Path,
                    help="<EP>_TEXT_REMOVAL.json: units cleaned by the local burned-text removal keep their captions "
                         "(never suppressed, no avoid band, the original take's strict verdict is ignored)")
    ap.add_argument("--unit-recut", type=Path,
                    help="<EP>_UNIT_RECUT.json (Roger 2026-10-30 E12 item 3): per re-cut unit, contract lines whose audio "
                         "the re-cut dropped are not burned in, truncated lines take the override text; the unit's ASR "
                         "must be the derived clip's (the pipeline transcribes it, in=0)")
    a = ap.parse_args()
    # Spanish (2026-12-14) is captioned exactly like English: Latin font (it carries á é í ó ú ü ñ ¿ ¡), word wrap,
    # the EN size and style
    english = _lang.is_latin_language(a.language)
    korean = a.language == "ko"
    if a.aspect_ratio is None:  # the episode's own aspect (lock), portrait when none is recorded
        sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "tools"))
        import frame_aspect as _fa
        a.aspect_ratio = _fa.episode_aspect_ratio(a.episode)
    layout = caption_layout(a.aspect_ratio)
    lang_key = "en" if english else "ko" if korean else "ja" if a.language == "ja" else "zh"
    style, font_size = (("EN", EN_FONT_SIZE) if english else ("KO", 40) if korean
                        else ("JA", 42) if a.language == "ja" else ("ZH", 42))
    wrap_text = wrap_en if english else wrap_ko if korean else wrap_ja if a.language == "ja" else wrap
    if layout is not CAPTION_LAYOUTS["9:16"]:  # landscape: wider rows, its own glyph size (portrait untouched)
        font_size = layout["font"][lang_key]
        _row = layout["wrap"][lang_key]
        _base = wrap_text
        wrap_text = (lambda text, _b=_base, _w=_row: _b(text, _w))
    # the picture's own raster (2026-12-05): a 768x1344 / 1344x768 cut scales the layout proportionally; a 720x1280 /
    # 1280x720 cut (480p and SD2 episodes) keeps it exactly
    _frame = probe_frame(a.source)
    layout = scaled_layout(layout, *(_frame or (None, None)))
    caption_scale = float(layout.get("scale") or 1.0)
    if caption_scale != 1.0:
        font_size = int(round(font_size * caption_scale))
    max_width = layout["max_width"]
    font_file, font_source = (_media.resolve_latin_font() if english
                              else _media.resolve_language_font(a.language) if a.language in ("ja", "ko")
                              else _media.resolve_cjk_font())
    font_name = Path(font_file).stem
    project = json.loads(a.project.read_text(encoding="utf-8"))
    asr = json.loads(a.asr.read_text(encoding="utf-8"))
    contract = json.loads(a.contract.read_text(encoding="utf-8"))
    grouping = json.loads(a.grouping.read_text(encoding="utf-8"))
    id2name = {e["character_id"]: e["canonical_name"] for e in contract["character_entities"]}
    shot2unit = {s: u["unit_id"] for u in grouping["units"] for s in u["editorial_shot_ids"]}
    voice_over = voice_over_captions(contract, json.loads(a.voice_over_placement.read_text(encoding="utf-8"))
                                     if a.voice_over_placement else None)
    lines_by_unit, unmapped_lines = contract_lines_by_unit(contract, shot2unit, id2name, voice_over)
    recut_subs: dict[str, dict] = {}
    if a.unit_recut and a.unit_recut.is_file():
        for ruid, row in ((json.loads(a.unit_recut.read_text(encoding="utf-8")) or {}).get("units") or {}).items():
            if row.get("status") == "APPLIED":
                recut_subs[str(ruid)] = dict(row.get("subtitles") or {})
    recut_dropped: list[dict] = []
    clips = []
    for track in (project.get("timeline") or {}).get("videoTracks") or []:
        clips.extend(track.get("clips") or [])
    events, report = [], []
    fits = None
    if a.split_long_captions:
        from PIL import Image as _Image, ImageDraw as _ImageDraw, ImageFont as _ImageFont
        _measure = _ImageDraw.Draw(_Image.new("RGBA", (8, 8)))
        _font = _ImageFont.truetype(font_file, font_size)

        def fits(chunk: str) -> bool:
            rows = wrap_text(chunk).split("\\N")
            return len(rows) <= 2 and all(_measure.textlength(r, font=_font) <= max_width for r in rows)
    for clip in sorted(clips, key=lambda c: float(c["start"])):
        uid = str((clip.get("metadata") or {}).get("source_id") or "")
        lines = lines_by_unit.get(uid) or []
        if uid in recut_subs and (clip.get("metadata") or {}).get("unit_recut"):
            drop = set(recut_subs[uid].get("drop") or [])
            override = dict(recut_subs[uid].get("override") or {})
            kept = []
            for ln in lines:
                if ln["shot_id"] in drop:
                    recut_dropped.append({"unit_id": uid, "shot_id": ln["shot_id"], "text": ln["text"],
                                          "reason": "UNIT_RECUT_DROPPED_AUDIO"})
                    continue
                kept.append(dict(ln, text=str(override.get(ln["shot_id"], ln["text"])),
                                 **({"line_text_contract": ln["text"]} if ln["shot_id"] in override else {})))
            lines = kept
        if not lines:
            continue
        cstart, cdur = float(clip["start"]), float(clip["duration"])
        segs = asr.get(uid) or []
        valid_segs = [seg for seg in segs if speech(seg["text"], a.language)]
        if 0 < len(valid_segs) < len(lines):  # two lines heard as one stretch: their word times tell them apart
            segs = valid_segs = [seg for seg in split_by_words(valid_segs) if speech(seg["text"], a.language)]
        timing_basis = ("ASR_SEGMENT_MATCH" if len(valid_segs) >= len(lines) else
                        "TEXT_WEIGHTED_ESTIMATE" if valid_segs else "CLIP_SPAN_ESTIMATE")
        source_in = float(clip.get("in", 0))
        for ln, ls, le in assign(lines, segs, cdur, a.language):
            if not valid_segs:
                ls, le = ls + source_in, le + source_in
            bridge = float(((clip.get("metadata") or {}).get("sound_bridge_out") or {}).get("seconds") or 0.0)
            window = caption_window(clip, ls, le, a.pad, bridge_seconds=bridge)
            if window is None:
                continue
            s, e = window
            cues = split_cues(ln["text"], fits, a.language) if fits is not None else [ln["text"]]
            if len(cues) <= 1:
                events.append((s, e, ln))
                report.append({"unit_id": uid, "shot_id": ln["shot_id"], "speaker": ln["speaker"], "text": ln["text"],
                               "start": round(s, 3), "end": round(e, 3),
                               "source_start": ls, "source_end": le, "source_in": source_in, "clip_start": cstart,
                               "timing_basis": timing_basis, "timing_verification": "NOT_VERIFIED",
                               **({"unit_recut": True, "line_text_contract": ln.get("line_text_contract")}
                                  if uid in recut_subs else {})})
                continue
            # long line: sequential cues inside the line's caption window, split at the speech boundaries
            bounds = cue_boundaries(cues, ls, le, valid_segs, a.language)
            times = [s] + [min(e, max(s, cstart + b - source_in)) for b in bounds[1:-1]] + [e]
            for k, cue in enumerate(cues):
                cs, ce = times[k], times[k + 1]
                if ce <= cs:
                    continue
                events.append((cs, ce, dict(ln, text=cue)))
                report.append({"unit_id": uid, "shot_id": ln["shot_id"], "speaker": ln["speaker"], "text": cue,
                               "line_text": ln["text"], "cue": k + 1, "cues": len(cues),
                               "start": round(cs, 3), "end": round(ce, 3),
                               "source_start": ls, "source_end": le, "source_in": source_in, "clip_start": cstart,
                               "timing_basis": timing_basis, "cue_timing": "ASR_SEGMENT_KNOTS_CHAR_WEIGHTED",
                               "timing_verification": "NOT_VERIFIED"})
    for index, placed in sorted(voice_over.items()):
        d = contract["audio_contract"]["dialogue_units"][index]
        ln = {"shot_id": d["shot_id"], "speaker": id2name[d["speaker_id"]], "text": d["text"]}
        s, e = float(placed["start"]), float(placed["end"]) + a.pad
        events.append((s, e, ln))
        report.append({"unit_id": shot2unit.get(d["shot_id"]), "shot_id": d["shot_id"], "speaker": ln["speaker"],
                       "text": d["text"], "start": round(s, 3), "end": round(e, 3),
                       "timing_basis": "VOICE_OVER_PLACEMENT", "presence": "VOICE_OVER",
                       "timing_verification": "PLACED_FROM_S4_WAV_DURATION"})
    # JA-01 E07 VU-004 (2026-11-22): the unit's kept S6 take still shows H3's burned copy of the line in our band.
    # Owner 2026-11-23: our cue is suppressed ONLY when the strict check proves the burned text is exactly the cue's
    # line, stably, at the time it is spoken (ACCEPT_CORRECT); every other verdict keeps the cue, moved clear by
    # --avoid-bands, and the unit stays a BURNED_TEXT P1 of the final fix round.
    cleaned = text_removed_units(a.text_removal)  # their burned line is gone from the picture: never suppressed
    events, report, suppressed, line_checks = suppress_already_burned(events, report, burned_band_ocr(a.avoid_bands,
                                                                                                      exclude=cleaned),
                                                                     a.language,
                                                                     chunk_units=scene_chunk_units(grouping))
    # CAPTION_PER_CUE_V1 (owner 2026-12-08): the free final-frame check -- a cue dropped for an H3 caption that the
    # assembled picture does not show is drawn after all (every spoken line has exactly one visible caption)
    final_frame_checks: list[dict] = []
    if suppressed and os.environ.get("NALU_S7_CAPTION_FINAL_CHECK", "1").strip().lower() not in ("0", "off", "false"):
        events, report, suppressed, final_frame_checks = restore_uncaptioned_cues(events, report, suppressed,
                                                                                 a.source, a.language)
    suppressed = [{k: v for k, v in g.items() if not k.startswith("_")} for g in suppressed]
    restored_keys = {(str(r.get("unit_id")), r.get("shot_id")) for r in report if r.get("caption_restored")}
    for c in line_checks:
        if (str(c.get("unit_id")), c.get("shot_id")) in restored_keys:
            c["suppressed"] = False
            c["caption_restored"] = CAPTION_RESTORED
    # no overlaps: clamp each caption's end to the next start
    events.sort(key=lambda x: x[0])
    report.sort(key=lambda row: row["start"])
    for i in range(len(events) - 1):
        if events[i][1] > events[i + 1][0]:
            events[i] = (events[i][0], events[i + 1][0], events[i][2])
            report[i]["end"] = round(events[i][1], 3)
    # glyph coverage (SD-BUG-1, 2026-12-03): a caption the subtitle font cannot draw switches to the first covering
    # font of the chain; one nothing covers loses its missing symbols, else is dropped -- never tofu, never a block
    import text_glyphs as _glyphs
    glyph_warnings: list[str] = []
    caption_fonts: dict[int, str] = {}
    kept_events, kept_report = [], []
    parallel = len(report) == len(events)
    for i, (s_t, e_t, ln) in enumerate(events):
        pick = _glyphs.choose(ln["text"], a.language, font_file, what=f"caption_{i + 1}")
        glyph_warnings += pick["warnings"]
        if pick["text"] is None:
            continue
        if pick["text"] != ln["text"]:
            ln = dict(ln, text=pick["text"])
        if pick["font"] and pick["font"] != font_file:
            caption_fonts[len(kept_events)] = pick["font"]
        kept_events.append((s_t, e_t, ln))
        if parallel:
            kept_report.append(report[i])
    if len(kept_events) != len(events) or caption_fonts:
        events = kept_events
        if parallel:
            report = kept_report
    header = (f"[Script Info]\nScriptType: v4.00+\nPlayResX: {layout['W']}\nPlayResY: {layout['H']}\nWrapStyle: 2\nScaledBorderAndShadow: yes\n\n"
              "[V4+ Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
              f"Style: {style},{font_name},{font_size},&H00FFFFFF,&H00FFFFFF,&H00000000,&H80000000,0,0,0,0,100,100,0,0,1,3,0,"
              f"{ass_alignment_margin(layout, font_size)},1\n\n"
              "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n")
    body = "".join(f"Dialogue: 0,{ass_time(s)},{ass_time(e)},{style},{ln['speaker']},0,0,0,,{wrap_text(ln['text'])}\n" for s, e, ln in events)
    a.out_ass.parent.mkdir(parents=True, exist_ok=True); a.out_ass.write_text(header + body, encoding="utf-8")
    a.out_video.parent.mkdir(parents=True, exist_ok=True)
    # this ffmpeg build has no libass/drawtext: render each caption to a transparent PNG (PIL,
    # resolved CJK font, white with 3 px black outline) and overlay it time-gated.
    from PIL import Image, ImageDraw, ImageFont
    font = ImageFont.truetype(font_file, font_size)
    # glyph centre of a full-height reference glyph, so every caption of the episode sits on the same row line
    row_centre = glyph_centre_px(font, "Hx" if english else "한" if korean else "中")
    png_dir = a.out_ass.parent / "subtitle_png"; png_dir.mkdir(parents=True, exist_ok=True)
    inputs, chain = [], []
    W, H, MARGIN_BOTTOM, LINE_H = layout["W"], layout["H"], layout["margin_bottom"], layout["line_h"]
    cover = None
    blurs: list[tuple[float, float, tuple[int, int, int, int]]] = []
    gap_px = 8
    if a.cover_band:
        sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "tools"))
        import burned_text_cover as _btc
        _pol = _btc.policy()
        cover_cfg = _btc._cover_cfg(_pol)
        gap_px = int(cover_cfg.get("caption_gap_px", 8))
        covered = _btc.load_covered(a.cover_intervals) if a.cover_intervals else []
        # Owner 2026-11-19 (published 《摄政王她又来找茬了》 episode): the band-wide cover blurred the bottom ~30 % of
        # the frame with our caption drawn on it.  Only the box of the burned text the scan read is blurred, only
        # during its run (burned_text_cover.interval_boxes); a box over the area cap or on a face is never drawn.
        blurs = blur_boxes_px(covered, W, H)
        cover = {"intervals": [[s0, e0] for s0, e0, _ in covered], "style": "TIGHT_GAUSSIAN_BLUR",
                 "boxes": [{"start": s0, "end": e0, "x": r[0], "y": r[1], "w": r[2], "h": r[3]} for s0, e0, r in blurs],
                 "flagged_for_review": [{"start": s0, "end": e0, **bx} for s0, e0, bs in covered for bx in bs
                                        if bx.get("action") == "SKIP"]}
        for j, (b_s, b_e, (bx, by, bw, bh)) in enumerate(blurs):
            src = "[0:v]" if j == 0 else f"[b{j}]"
            chain.append(f"{src}split=2[base{j}][cut{j}];[cut{j}]crop={bw}:{bh}:{bx}:{by},"
                         f"gblur=sigma={blur_sigma(bh, cover_cfg)}:steps=2[blur{j}];[base{j}][blur{j}]overlay=x={bx}:y={by}:"
                         f"enable='between(t,{b_s:.3f},{b_e:.3f})'[b{j + 1}]")
    # owner 2026-12-05: our caption never moves above / below a burned band any more -- a unit with H3 text in the
    # band has no cue of ours (suppress_already_burned), every other caption keeps first_row_y
    avoid: list[tuple[float, float, tuple[int, int, int, int]]] = []
    first_src = f"[b{len(chain)}]" if chain else "[0:v]"
    for i, (s_t, e_t, ln) in enumerate(events):
        rows = wrap_text(ln["text"]).split("\\N")
        # transparent caption plate, white glyphs, black outline — the burned-text bar (where it is shown at all)
        # sits behind the caption, never inside it
        img = Image.new("RGBA", (W, LINE_H * len(rows) + 24), (0, 0, 0, 0)); d = ImageDraw.Draw(img)
        top = 8
        cap_file = caption_fonts.get(i, font_file)
        cap_font = font if cap_file == font_file else ImageFont.truetype(cap_file, font_size)
        if english or korean:
            # Latin / word-wrapped Hangul rows run wider than 15-char CJK rows: shrink this caption to fit the frame
            widest = max(d.textlength(row, font=cap_font) for row in rows)
            if widest > max_width:
                cap_font = ImageFont.truetype(cap_file, max(int(round(22 * caption_scale)),
                                                            int(font_size * max_width / widest)))
        for r, row in enumerate(rows):
            tw = d.textlength(row, font=cap_font)
            d.text(((W - tw) / 2, top + r * LINE_H), row, font=cap_font, fill=(255, 255, 255, 255),
                   stroke_width=3, stroke_fill=(0, 0, 0, 255))
        png = png_dir / f"cap_{i + 1:03d}.png"; img.save(png)
        inputs += ["-i", str(png)]
        # the caption keeps its normal place; it moves clear of a blurred burned-text box on screen with it and
        # never sits on one (owner 2026-11-19); the report row records where it was drawn for the cover verify
        widest_px = int(max(d.textlength(row, font=cap_font) for row in rows)) if rows else 0
        y = caption_y(caption_default_y(layout, img.height, row_centre), img.height, ((W - widest_px) // 2, (W + widest_px) // 2),
                      s_t, e_t, blurs, H, gap=gap_px)
        if avoid:
            moved = caption_y_above(y, img.height, s_t, e_t, avoid, H, gap=gap_px,
                                    below_floor=MARGIN_BOTTOM if layout.get("first_row_y") is not None else None)
            if moved != y and i < len(report):
                report[i]["moved_clear_of_burned_text"] = {"from_y": y, "to_y": moved}
            y = moved
        if i < len(report):
            report[i]["y0"], report[i]["y1"] = round((y + 8) / H, 4), round((y + img.height - 8) / H, 4)
        src = first_src if i == 0 else f"[v{i}]"
        chain.append(f"{src}[{len(inputs) // 2}:v]overlay=x=0:y={y}:enable='between(t,{s_t:.3f},{e_t:.3f})'[v{i + 1}]")
    last = f"[v{len(events)}]" if events else first_src
    cmd = [_media.require_ffmpeg(), "-hide_banner", "-loglevel", "error", "-y", "-i", str(a.source), *inputs,
           "-filter_complex", ";".join(chain) if chain else "null", "-map", last, "-map", "0:a",
           "-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p", "-c:a", "copy",
           "-movflags", "+faststart", str(a.out_video)]
    proc = run_to_temp_then_replace(cmd, Path(a.out_video))
    out = {"schema": "nalu.burnin_subtitles.v1", "episode": a.episode, "captions": len(events), "ass": str(a.out_ass),
           "video": str(a.out_video), "ffmpeg_exit": proc.returncode, "stderr": proc.stderr[-800:], "rows": report,
           "text_source": "generation contract dialogue_units (verbatim)", "timing_source": str(a.asr),
           "unit_recut": str(a.unit_recut) if a.unit_recut else None, "unit_recut_dropped_lines": recut_dropped,
           "unmapped_dialogue_lines": unmapped_lines,
           **({"glyph_warnings": glyph_warnings} if glyph_warnings else {}),
           **({"suppressed_duplicate_cues": suppressed} if suppressed else {}),
           **({"caption_final_frame_checks": final_frame_checks, "caption_rule": CAPTION_PER_CUE}
              if final_frame_checks else {}),
           **({"burned_line_checks": line_checks} if line_checks else {}),
           **({"scene_chunk_captions_off": sorted({str(r.get("unit_id")) for r in suppressed
                                                   if r.get("reason") in (CHUNK_CAPTIONS_OFF, LINE_CAPTIONS_OFF)})}
              if any(r.get("reason") in (CHUNK_CAPTIONS_OFF, LINE_CAPTIONS_OFF) for r in suppressed) else {}),
           **({"burned_units_captions_off": sorted({str(r.get("unit_id")) for r in suppressed})} if suppressed else {}),
           **({"text_removed_units": sorted(cleaned)} if cleaned else {}),
           **({"avoid_bands": str(a.avoid_bands), "avoid_rects": [{"start": s0, "end": e0, "y": r[1], "h": r[3]}
                                                                 for s0, e0, r in avoid]} if avoid else {}),
           "font": font_name, "font_file": font_file, "font_source": font_source,
           **({"cover_intervals": cover["intervals"], "cover_style": cover["style"], "cover_boxes": cover["boxes"],
               "cover_flagged_for_review": cover["flagged_for_review"],
               "policy_id": "H3_BURNED_TEXT_COVER_V1"} if cover else {})}
    if english or a.language in ("ja", "ko"):
        out["language"] = a.language
    if a.out_report:
        a.out_report.write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: out[k] for k in ("captions", "ffmpeg_exit", "video")}
                     | ({"unmapped_dialogue_lines": len(unmapped_lines)} if unmapped_lines else {}), ensure_ascii=False))
    return 0 if proc.returncode == 0 else 2

def run_to_temp_then_replace(cmd: list[str], out_video: Path) -> subprocess.CompletedProcess:
    """ffmpeg encodes ``cmd`` (last arg = ``out_video``) into a sibling temp file that replaces ``out_video`` only on
    exit 0 with a non-empty result.  Cluster 2 …0301 E01 (2026-12-04): the burn was killed mid-encode and left a
    moov-less ``*_subbed.mp4`` under the final name; now a killed or failed burn never writes the final name (a temp
    left by a killed burn is swept by the next one) and a rerun starts cleanly from the rendered picture."""
    out_video.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_video.with_name(f".{out_video.stem}.partial-{os.getpid()}{out_video.suffix}")
    for stale in out_video.parent.glob(f".{out_video.stem}.partial-*{out_video.suffix}"):
        try:   # a temp left by a killed earlier burn (its process is gone: same name only with its pid)
            stale.unlink()
        except OSError:
            pass
    try:
        proc = subprocess.run([*cmd[:-1], str(tmp)], capture_output=True, text=True)
        if proc.returncode == 0 and tmp.is_file() and tmp.stat().st_size > 0:
            os.replace(tmp, out_video)
        elif proc.returncode == 0:   # "success" without a picture: never let an older file stand in for it
            out_video.unlink(missing_ok=True)
        return proc
    finally:
        tmp.unlink(missing_ok=True)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except _media.MediaToolBlocked as exc:
        print(str(exc), file=sys.stderr)
        sys.exit(3)
