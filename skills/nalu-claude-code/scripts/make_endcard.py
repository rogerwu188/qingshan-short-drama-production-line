#!/usr/bin/env python3
"""Make the 3 s 9:16 studio end card S7 requires: $NALU_RUNTIME_ROOT/brand/NALU_MOTION_endcard_3s_9x16.mp4.
(--aspect-ratio 16:9: the 1280x720 card of a landscape series, brand/NALU_MOTION_endcard_3s_16x9.mp4.)

usage: make_endcard.py --runtime-root $NALU_RUNTIME_ROOT --title <剧名> --subtitle "第一集 · <集名>"
                       [--language zh|en|ja|ko|es] [--font <ttf/ttc>]
--language zh (default): draws 未完待续; font = first existing of --font, $QINGSHAN_CJK_FONT, Noto CJK (Linux),
  Hiragino (macOS); a CJK font is required.
--language en: draws TO BE CONTINUED; font = first existing of --font, $QINGSHAN_LATIN_FONT, DejaVu Sans,
  Liberation Sans, Noto Sans, Arial/Helvetica (macOS), else Pillow's built-in default font. Never needs CJK.
--language es: draws CONTINUARÁ with the --language en font chain (every Latin candidate carries á é í ó ú ü ñ ¿ ¡).
--language ja: draws つづく; --language ko: draws 다음 화에 계속; font = first existing of --font,
  $QINGSHAN_JA_FONT / $QINGSHAN_KO_FONT, Noto Sans CJK JP / KR, the Noto Sans CJK collection (Linux; it carries
  kana and Hangul), Hiragino / Apple SD Gothic Neo (macOS), then the zh CJK chain.
Every line is auto-fitted (font shrunk, subtitle/title wrapped to 2 lines if needed) to <= 88% of the frame width.
Glyph coverage (SD-BUG-1, 2026-12-03: an en card drew the Chinese title 守夜人老高 as six tofu boxes): every line is
checked against its font (lines/nalu/runtime/tools/text_glyphs.py); a line the font cannot draw switches to the first
covering font of the chain (Noto Sans CJK ...); a line nothing covers is dropped, never drawn as tofu.  The choices and
warnings go to ``<card>.json`` next to the PNG (``render_png(..., report=dict)``).
"""
import re
import argparse
import os
import subprocess
from pathlib import Path

import json
import sys

from PIL import Image, ImageDraw, ImageFont

_TOOLS = Path(__file__).resolve().parents[3] / "lines" / "nalu" / "runtime" / "tools"
if str(_TOOLS) not in sys.path:
    sys.path.insert(0, str(_TOOLS))
import text_glyphs  # noqa: E402

CANDIDATES = [
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/google-noto-cjk/NotoSansCJK-Regular.ttc",
    "/System/Library/Fonts/Hiragino Sans GB.ttc",
]
LATIN_CANDIDATES = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/TTF/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    "/usr/share/fonts/liberation-sans/LiberationSans-Regular.ttf",
    "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
    "/usr/share/fonts/noto/NotoSans-Regular.ttf",
    "/System/Library/Fonts/Supplemental/Arial.ttf",
    "/System/Library/Fonts/Helvetica.ttc",
    "/Library/Fonts/Arial.ttf",
]
TAGLINE = {"zh": "未完待续", "en": "TO BE CONTINUED", "ja": "つづく", "ko": "다음 화에 계속",
           "es": "CONTINUARÁ"}  # = lang_profile endcard
#: language faces first, then the Noto Sans CJK collection (it carries kana and Hangul) before the zh chain
LANGUAGE_CANDIDATES = {
    "ja": ["/usr/share/fonts/opentype/noto/NotoSansCJKjp-Regular.otf",
           "/usr/share/fonts/noto-cjk/NotoSansCJKjp-Regular.otf",
           *CANDIDATES[:3],
           "/System/Library/Fonts/ヒラギノ角ゴシック W6.ttc",
           "/System/Library/Fonts/ヒラギノ角ゴシック W3.ttc"],
    "ko": ["/usr/share/fonts/opentype/noto/NotoSansCJKkr-Regular.otf",
           "/usr/share/fonts/noto-cjk/NotoSansCJKkr-Regular.otf",
           *CANDIDATES[:3],
           "/usr/share/fonts/truetype/nanum/NanumGothic.ttf",
           "/System/Library/Fonts/AppleSDGothicNeo.ttc",
           "/Library/Fonts/Arial Unicode.ttf"],
}
W, H = 720, 1280
MAX_TEXT_WIDTH = int(W * 0.88)


def resolve_font(language, explicit=""):
    if language in ("en", "es"):
        pool = [explicit, os.environ.get("QINGSHAN_LATIN_FONT", ""), os.environ.get("NALU_LATIN_FONT", ""),
                *LATIN_CANDIDATES]
        return next((f for f in pool if f and Path(f).is_file()), None)  # None = Pillow default font
    if language in LANGUAGE_CANDIDATES:
        env = "QINGSHAN_JA_FONT" if language == "ja" else "QINGSHAN_KO_FONT"
        pool = [explicit, os.environ.get(env, ""), *LANGUAGE_CANDIDATES[language], *CANDIDATES]
        font = next((f for f in pool if f and Path(f).is_file()), None)
        if font:
            return font
    pool = [explicit, os.environ.get("QINGSHAN_CJK_FONT", ""), *CANDIDATES]
    font = next((f for f in pool if f and Path(f).is_file()), None)
    if not font:
        raise SystemExit("no CJK font found; install fonts-noto-cjk or pass --font")
    return font


def load_font(font, size):
    if font:
        return ImageFont.truetype(font, size)
    return ImageFont.load_default(size=size)


def _split_two(text, language):
    """Split one line into two balanced halves (prefer ' · ', then spaces for en, else characters)."""
    for sep in (" · ", "·", "｜", " | "):
        if sep in text:
            head, tail = text.split(sep, 1)
            return [head.strip(), tail.strip()]
    words = text.split(" ")
    if len(words) > 1:
        best = min(range(1, len(words)), key=lambda i: abs(len(" ".join(words[:i])) - len(" ".join(words[i:]))))
        return [" ".join(words[:best]), " ".join(words[best:])]
    mid = (len(text) + 1) // 2
    return [text[:mid], text[mid:]]


def fit_lines(draw, text, font, size, min_size, language, max_width=MAX_TEXT_WIDTH):
    """Return (font_obj, size, lines) whose every line fits max_width."""
    def widest(lines, f):
        return max(draw.textlength(line, font=f) for line in lines)

    for size_try in range(size, min_size - 1, -2):
        f = load_font(font, size_try)
        if widest([text], f) <= max_width:
            return f, size_try, [text]
    lines = _split_two(text, language)
    for size_try in range(size, 7, -2):
        f = load_font(font, size_try)
        if widest(lines, f) <= max_width:
            return f, size_try, lines
    f = load_font(font, 8)
    return f, 8, lines


#: 16:9 card (landscape support, owner 2026-12-02): 1280x720, the same three blocks at the same relative heights
#: (title 0.41 / episode line 0.52 / tagline 0.58 of the height), glyphs a little smaller for the 720 px height
LANDSCAPE_W, LANDSCAPE_H = 1280, 720
LANDSCAPE_BLOCKS = ((84, 44, 268), (36, 26, 350), (36, 26, 398))
BACKGROUND = (14, 12, 10)
#: ACTION_LINE: a customer's own card line ("Watch live") is what the viewer should do, not a quiet "to be continued":
#: larger, cream white, with air above it -- the card ROAN accepted for "Everyday finds" E01 (2026-12-16).  Per block
#: (size, smallest size, y) in 720x1280; a landscape card keeps its rows and takes only the colour.
ACTION_BLOCKS = ((96, 48, 482), (40, 28, 620), (56, 34, 761))
ACTION_COLOUR = (245, 238, 220)


def is_landscape(aspect):
    return str(aspect or "").strip().lower().replace("x", ":") == "16:9"


def render_png(title, subtitle, language, font, png, aspect="9:16", report=None, tagline=None, size=None,
               action=False):
    """``report`` (a dict, optional) receives {"lines": [...], "warnings": [...]}: the font and text of every line.
    ``tagline`` replaces the language's 未完待续 line (a ROAN job's last episode draws 全剧完 / THE END, SD-AD-3).
    ``size`` (w, h): draw the card at that raster instead of 720x1280 / 1280x720 (a 768p episode's 768x1344 /
    1344x768 delivery raster, 2026-12-05): glyph sizes and row heights scale with the height, rows stay centred, so
    every block sits at the same fraction of the frame."""
    landscape = is_landscape(aspect)
    report = {} if report is None else report
    report.update(lines=[], warnings=[])
    base_w, base_h = (LANDSCAPE_W, LANDSCAPE_H) if landscape else (W, H)
    width, height = (int(size[0]), int(size[1])) if size else (base_w, base_h)
    k = height / float(base_h)
    im = Image.new("RGB", (width, height), BACKGROUND)
    d = ImageDraw.Draw(im)
    blocks = ((title, 96, 48, 520, (232, 196, 120)), (subtitle, 40, 28, 660, (200, 190, 170)),
              (tagline or TAGLINE[language], 40, 28, 740, (150, 140, 120)))
    if landscape:
        blocks = tuple((text, *geometry, col) for (text, _s, _m, _y, col), geometry in zip(blocks, LANDSCAPE_BLOCKS))
    elif action and tagline:
        blocks = tuple((text, *geometry, col) for (text, _s, _m, _y, col), geometry in zip(blocks, ACTION_BLOCKS))
    if action and tagline:
        blocks = (*blocks[:2], (*blocks[2][:4], ACTION_COLOUR))
    if k != 1.0:
        blocks = tuple((text, int(round(sz * k)), int(round(mn * k)), int(round(yy * k)), col)
                       for text, sz, mn, yy, col in blocks)
    shift = 0
    for (text, size, min_size, y, col), what in zip(blocks, ("title", "subtitle", "tagline")):
        if not text:
            continue
        pick = text_glyphs.choose(text, language, font, what=f"endcard_{what}")
        report["warnings"] += pick["warnings"]
        report["lines"].append({"what": what, "text": text, "drawn": pick["text"], "font": pick["font"]})
        if pick["text"] is None:  # nothing can draw it: drop the line, never tofu
            continue
        text, line_font = pick["text"], (pick["font"] if pick["font"] else font)
        f, size_used, lines = (fit_lines(d, text, line_font, size, min_size, language)
                               if not landscape and width == W else
                               fit_lines(d, text, line_font, size, min_size, language, max_width=int(width * 0.88)))
        y += shift
        line_h = int(size_used * 1.25)
        for i, line in enumerate(lines):
            d.text(((width - d.textlength(line, font=f)) / 2, y + i * line_h), line, font=f, fill=col)
        shift += (len(lines) - 1) * line_h
    im.save(png)
    return png


_CJK = re.compile(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af\uf900-\ufaff]")


def latin_subtitle(subtitle, language):
    """LATIN_TITLE_NO_CJK_V1 (El hombre de España E01, 2026-12-15): on an en / es card a CJK episode title after the
    episode label is dropped ("EPISODIO 01 · 砸错的车" -> "EPISODIO 01"); any other language is unchanged."""
    text = str(subtitle or "")
    if str(language or "").split("-")[0].lower() not in ("en", "es") or not _CJK.search(text):
        return text
    parts = [p.strip() for p in re.split(r"\s*[·｜|]\s*", text) if p.strip() and not _CJK.search(p)]
    return " · ".join(parts)


#: CTA_WITHOUT_HOST_V1 (ROAN job_da7519b5, 2026-12-23; the Everyday finds rule of 2026-12-16): a customer's card line
#: written for a host name and a room link the order did not give -- "Watch the lead live ·" -- is drawn as
#: "Watch live": "the lead" stands for the host's name, and a separator with nothing after it for the missing link.
_CTA_HOST_PLACEHOLDER = re.compile(r"\bthe\s+(?:lead|host|streamer)\s+(?=live\b)", re.I)
_DANGLING_SEPARATOR = re.compile(r"[\s·•|/:\-\u2013\u2014]+$")


def brief_line(brief):
    """The card's last line an episode's production brief asks for (``end_card_line``: a customer's script names its
    own card, ROAN "Everyday finds" 2026-12-16); None = the language's 未完待续.  The host placeholder is replaced by
    the brief's ``host_name`` when there is one, else dropped; a dangling separator is dropped (CTA_WITHOUT_HOST_V1)."""
    line = " ".join(str((brief or {}).get("end_card_line") or "").split())
    host = " ".join(str((brief or {}).get("host_name") or "").split())
    line = _CTA_HOST_PLACEHOLDER.sub(lambda _m: f"{host} " if host else "", line)
    return _DANGLING_SEPARATOR.sub("", line).strip() or None


#: how long the card stands; a brief may ask for longer (``end_card_seconds``), never for less than a reader needs
CARD_SECONDS, CARD_SECONDS_MAX = 3.0, 8.0


def brief_seconds(brief):
    """Seconds the card stands: the brief's ``end_card_seconds`` (a customer's script names its card's length, ROAN
    "Everyday finds": 5 s), between 3 and 8; anything else is 3."""
    try:
        return min(CARD_SECONDS_MAX, max(CARD_SECONDS, float((brief or {}).get("end_card_seconds") or CARD_SECONDS)))
    except (TypeError, ValueError):
        return CARD_SECONDS


def make(title, subtitle, language, font, png, out, ffmpeg="ffmpeg", aspect="9:16", report=None, size=None,
         tagline=None, action=False, seconds=CARD_SECONDS):
    """Render the card PNG and its 3 s mp4 (silent stereo track); returns out.  ``aspect`` 16:9 -> 1280x720.
    ``tagline`` replaces the language's 未完待续 line (:func:`brief_line`); ``action`` draws it as a call (ACTION_LINE).
    ``size`` (w, h) draws it at another raster (:func:`render_png`).
    The glyph report (fonts per line, warnings) is written to ``<png>.json`` and into ``report`` when given."""
    report = {} if report is None else report
    subtitle = latin_subtitle(subtitle, language)
    sized = {"size": tuple(size)} if size else {}
    if tagline:
        sized["tagline"] = tagline
        if action:
            sized["action"] = True
    png = render_png(title, subtitle, language, font, png, report=report, **sized) if not is_landscape(aspect) else \
        render_png(title, subtitle, language, font, png, aspect="16:9", report=report, **sized)
    report.update(title=title, subtitle=subtitle, language=language)
    Path(png).with_suffix(".json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                                              encoding="utf-8")
    subprocess.run([ffmpeg, "-v", "error", "-y", "-loop", "1", "-i", str(png), "-f", "lavfi", "-i",
                    "anullsrc=r=48000:cl=stereo", "-t", f"{float(seconds):g}", "-r", "24", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", "-shortest", str(out)], check=True)
    return out


def landscape_from_portrait(portrait, out, ffmpeg="ffmpeg"):
    """A 1280x720 card from an existing 9:16 card (owner 2026-12-02: a landscape series on a device that only has the
    portrait brand card).  The portrait card is scaled to the 720 px height and centred on its own flat background
    colour, so the plain card reads as one picture; audio is copied.  Returns out."""
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    colour = "0x%02x%02x%02x" % BACKGROUND
    subprocess.run([ffmpeg, "-v", "error", "-y", "-i", str(portrait),
                    "-vf", f"scale=-2:{LANDSCAPE_H},pad={LANDSCAPE_W}:{LANDSCAPE_H}:(ow-iw)/2:0:color={colour},"
                           "setsar=1,format=yuv420p",
                    "-r", "24", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-ar", "48000",
                    "-ac", "2", str(out)], check=True)
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--runtime-root", required=True)
    ap.add_argument("--title", required=True)
    ap.add_argument("--subtitle", default="")
    ap.add_argument("--language", choices=["zh", "en", "ja", "ko", "es"], default="zh")
    ap.add_argument("--font", default="")
    ap.add_argument("--out", default="", help="per-episode card mp4 (PNG next to it); default = the global brand card")
    ap.add_argument("--aspect-ratio", choices=["9:16", "16:9"], default="9:16",
                    help="16:9 -> a 1280x720 card; the global one is brand/NALU_MOTION_endcard_3s_16x9.mp4")
    a = ap.parse_args(argv)
    font = resolve_font(a.language, a.font)
    if a.out:
        out = Path(a.out).expanduser()
        out.parent.mkdir(parents=True, exist_ok=True)
        png = out.with_suffix(".png")
    else:
        brand = Path(a.runtime_root).expanduser() / "brand"
        brand.mkdir(parents=True, exist_ok=True)
        png, out = brand / "endcard_9x16.png", brand / "NALU_MOTION_endcard_3s_9x16.mp4"
        if is_landscape(a.aspect_ratio):
            png, out = brand / "endcard_16x9.png", brand / "NALU_MOTION_endcard_3s_16x9.mp4"
    print(make(a.title, a.subtitle, a.language, font, png, out) if not is_landscape(a.aspect_ratio)
          else make(a.title, a.subtitle, a.language, font, png, out, aspect="16:9"))


if __name__ == "__main__":
    main()
