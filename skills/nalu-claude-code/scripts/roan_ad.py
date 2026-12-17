#!/usr/bin/env python3
"""ROAN ad segments (SD-AD-3, owner-approved 2026-12-03): two 5 s full-frame ad segments spliced into a finished
ROAN episode at delivery, after subtitles are burned (the ad carries no captions).

* ``mid`` -- inserted once at ``payload.ad.mid_at`` (default 0.6) of the story, snapped to the nearest shot cut
  (a unit join of the release timeline or a detected scene change) that is not inside a spoken line
  (``<EP>_BURNIN_SUBTITLES.json`` rows).  Top right: 「5s · 剧情马上继续」 / "5s · Back to the story".
* ``end`` -- story -> the 3 s 「剧名 + 未完待续」 card -> the 5 s ad.  The job's LAST episode redraws that card's
  tagline as 「全剧完」 / "THE END" and the ad says 「全剧完，来直播间找我」 / "The end — find me live".

Placements come from ``payload.ad.placements``; an episode gets ads only when ``payload.ad.segments_by_episode``
has an entry for it ({room_code, room_id, sku: null | {name, image: {url, sha256, ext}}, sku_by_placement?}).
SD-AD-5: ``sku_by_placement = {mid: sku|null, end: sku|null}`` gives each ad its own product (same sku shape); null
= that ad shows no product card; a placement it does not list falls back to ``sku`` (``sku`` alone = both ads, the
SD-AD-3 behaviour; ROAN defines it as the end product).  The card follows
ROAN's approved template (ARVIA evidence/sd/SD-AD-3/ad-template.html, 540x960 design units): the host's own photo
(the cast member with ``is_host``; never anyone else) over the top 3/4, 「● 直播中」 + 「本剧主角 <host_name>」, one
big line in the lead's voice, the purple roan.life / room-number bar, the product card (only with a sku), the small
「打开 roan.life，输入房间号 <room_code>」 line (mid ad; the end ad: SD-END-CTA-1 below).  No "click".  A landscape (16:9) job gets the same blocks
side by side.  The photo zooms in slowly (sub-pixel, 1.00 -> 1.035); everything else is still.

Audio: no voice; the episode's BGM (``<EP>_bgm_stem_timeline.wav``, nearest window with music) ducked under the ad,
else the end card's own audio, else silence.  The episode is re-encoded once with its own codec settings (H.264
yuv420p, its fps / size, AAC at its sample rate).

Fonts: Noto Sans SC 900 / 700 / 400 and Space Grotesk 700, bundled in ``assets/fonts/ad`` (+ the poster Noto Sans SC
Bold) and sha256-pinned; every string is glyph-checked (text_glyphs.choose): a missing glyph switches font, a string
nothing can draw is dropped -- never tofu.

Never raises into delivery: any failure returns status FAILED (the cut is delivered without ads, ad_seconds 0).

SD-END-CTA-1 (Stone-approved 2026-12-07): the END ad's lower block is the call to action -- the button
「进直播间 领 $3 购物额度」 / "Watch live, claim $3" (never 了解更多 / Learn more), the room number + ``roan.life/<room>``
panel and a QR code (qr_code.py, pure Python, error correction M, 4-module quiet zone, >= 22 % of the frame width)
of ``https://roan.life/<room>?src=drama&quote_id=<payload.quote_id>&ep=<NN>&placement=end`` (percent-encoded; no
quote_id -> that parameter is left out).  It sits below the headline / subtitle slot (portrait) or right of the host
column (landscape), so the host's face stays clear, in the static card and the voice-over ad alike.  The rendered
card is decoded back (OpenCV) into the record's ``cta``.  The voice-over take key leaves the CTA out, so the new
card never re-buys an H3 take.

SD-AD-4 (owner-approved 2026-12-04, ``ad.ad_version`` >= 2 and the placement has a ``lines[kind]``): the ad is the
host speaking the line to camera, one MiniMax-H3 OmniVideo call per ad through HopsAPI (image ref = the is_host
photo; audio ref = the ROAN host's own clip (VOICE-CONSENT-1, roan_voice.py), else the host character's drama
voice reference, else none with a gender-matched voice asked in the prompt; the line in the prompt, native lip
sync; 6-8 s chosen from the line length; 480p unless the order's video says 768p).  The speech is measured
(faster-whisper word times, energy VAD fallback): speech ending after 8 s is never cut -- that ad falls back to
the static SD-AD-3 card with warning ``ad_line_too_long``.  An H3 failure / 424 / timeout, burned text (RapidOCR)
or an obviously wrong take (ASR recall < 0.5, no speech) gets one retry at most, then the static card with a
warning.  The card overlay (广告 / timer, live badge + host name, roan.life + room bar, product card, foot) is
composited around the video (the photo box of the SD-AD-3 layout shows the video, so the face stays visible);
the line is subtitled word for word in the headline slot, timed to the measured speech; the episode BGM is ducked
under the voice.  Every task's cost goes to ``<runtime>/series/ROAN_JOB_LEDGER.jsonl`` and the record
(``voice_ads``, ``ad_credits``); ``ad_seconds`` is the real spliced length.
"""
from __future__ import annotations

import array
import hashlib
import json
import math
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable

HERE = Path(__file__).resolve().parent
ENGINE = HERE.parents[2]
TOOLS = ENGINE / "lines" / "nalu" / "runtime" / "tools"
for _d in (str(TOOLS), str(HERE)):
    if _d not in sys.path:
        sys.path.insert(0, _d)

SCHEMA = "nalu.roan_ad.v1"
AD_SECONDS = 5.0
RECORD = "{ep}_ROAN_AD.json"
ATTEMPTS = 2
DEFAULT_MID_AT = 0.6
BGM_DUCK = 0.35          # about -9 dB under the ad
ZOOM_TO = 1.035          # the photo's slow push-in over the 5 s
SPEECH_PAD = 0.15        # a cut this close to a line's start / end counts as inside it
MAX_SKU_BYTES = 16 * 1024 * 1024

PRIMARY = (124, 58, 237)        # #7C3AED
DARK = (15, 10, 34)             # #0F0A22
ACCENT = (196, 181, 253)        # #C4B5FD
LIVE = (239, 59, 90)            # #EF3B5A
PAGE = (11, 9, 18)              # #0b0912 (template page)

# SD-END-CTA-1 (Stone-approved 2026-12-07, ROAN's copy): the end ad's call to action + a QR code of the room link
CTA_ZH = "进直播间 领 $3 购物额度"
CTA_EN = "Watch live, claim $3"
CTA_VERSION = 1
CTA_HOST = "https://roan.life/"
QUOTE_RE = re.compile(r"[A-Za-z0-9_.:-]{4,80}")

FONT_DIR = ENGINE / "assets" / "fonts" / "ad"
#: weight -> (file, sha256 pin)
FONTS = {
    "black": (FONT_DIR / "NotoSansSC-Black-GB2312.ttf",
              "dcf89fd2d41ee9b5661576a6b0ebae8855eac20e3939643ca003efb431dfed8b"),
    "bold": (ENGINE / "assets" / "fonts" / "poster" / "NotoSansSC-Bold-GB2312.ttf",
             "ddeeda62a5a513dec0b4883dbdef0142d186e16897206353c1d76a7ad98dfc16"),
    "regular": (FONT_DIR / "NotoSansSC-Regular-GB2312.ttf",
                "33e03998907e9edaf97bb1ddb0a9d79101f0edc16dcdcbec2fee107b7954af7f"),
    "grotesk": (FONT_DIR / "SpaceGrotesk-Bold.ttf",
                "1a0823e15b2bcd5943734e39fe4b83e66784e95bed91701b9eb4ff331055edb4"),
}
_PINNED: dict[str, bool] = {}


# ------------------------------------------------------------------------------------------------ copy
def copy_for(language: str, kind: str, episode: int, last: bool, title: str, host_name: str, room_code: str,
             sku_name: str, seconds: float | None = None) -> dict[str, str]:
    """Every string of one card (zh copy for zh, the approved English copy for every other language)."""
    zh = str(language or "zh").lower().startswith("zh")
    if zh:
        out = {"tag": "广告", "timer": "5s · 剧情马上继续" if kind == "mid" else "5s",
               "live": "● 直播中", "who": f"本剧主角 {host_name}".strip(),
               "url_label": "浏览器输入", "room_label": "房间号",
               "sku_sub": "本集绑定商品 · 直播间同款在售",
               "foot": f"打开 roan.life，输入房间号 {room_code}"}
        if kind == "mid":
            out.update(hl1="剧里的我，", hl2="现在就在直播间")
        elif last:
            out.update(hl1="全剧完，", hl2="来直播间找我")
        else:
            out.update(hl1=f"第 {episode + 1} 集之前，", hl2="来直播间找我")
        if kind == "end":
            out["episode"] = f"《{title}》第 {episode} 集 · {'全剧完' if last else '未完待续'}" if title else \
                f"第 {episode} 集 · {'全剧完' if last else '未完待续'}"
            out.update(cta=CTA_ZH, scan="扫码进直播间")
    else:
        out = {"tag": "Ad", "timer": "5s · Back to the story" if kind == "mid" else "5s",
               "live": "● LIVE", "who": f"Starring {host_name}".strip() if host_name else "Starring in this drama",
               "url_label": "Type", "room_label": "Room",
               "sku_sub": "Featured in this episode · Live in the room",
               "foot": f"Open roan.life, enter room {room_code}"}
        if kind == "mid":
            out.update(hl1="The me you just watched", hl2="is live now")
        elif last:
            out.update(hl1="The end —", hl2="find me live")
        else:
            out.update(hl1=f"Before episode {episode + 1},", hl2="find me live")
        if kind == "end":
            tail = "The end" if last else "To be continued"
            out["episode"] = f"{title} · Episode {episode} · {tail}" if title else f"Episode {episode} · {tail}"
            out.update(cta=CTA_EN, scan="Scan to watch live")
    out.update(url="roan.life", room=room_code, sku=sku_name or "")
    if kind == "end":  # SD-END-CTA-1: the room's own address under the room number
        out["link"] = f"roan.life/{room_code}"
    if seconds:  # SD-AD-4: the timer shows the voice-over ad's real length
        out["timer"] = re.sub(r"^5s", f"{int(round(seconds))}s", out["timer"])
    return out


# ------------------------------------------------------------------------------------------------ fonts
def _sha(path: Path) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def pinned(weight: str) -> str | None:
    """The bundled font file of a weight when it exists and matches its sha256 pin."""
    path, pin = FONTS[weight]
    key = str(path)
    if key not in _PINNED:
        try:
            _PINNED[key] = path.is_file() and _sha(path) == pin
        except OSError:
            _PINNED[key] = False
    return key if _PINNED[key] else None


def pick(text: str, weight: str, language: str, warnings: list[str], what: str) -> tuple[str | None, str | None]:
    """(text to draw or None, font file): the pinned weight when it covers every glyph, else text_glyphs' chain."""
    import text_glyphs  # noqa: PLC0415
    preferred = pinned(weight)
    if preferred is None:
        warnings.append(f"AD_FONT_PIN_MISMATCH:{weight}")
        preferred = pinned("bold")
    got = text_glyphs.choose(text, language, preferred, what=f"ad_{what}")
    warnings.extend(got["warnings"])
    return got["text"], got["font"]


# ------------------------------------------------------------------------------------------------ drawing
class Canvas:
    """A design-unit canvas (540x960 portrait / 960x540 landscape) scaled onto the output frame."""

    def __init__(self, width: int, height: int, landscape: bool, language: str):
        from PIL import Image  # noqa: PLC0415
        self.W, self.H, self.landscape, self.language = width, height, landscape, language
        dw, dh = (960, 540) if landscape else (540, 960)
        self.s = min(width / dw, height / dh)
        self.ox = (width - dw * self.s) / 2
        self.oy = (height - dh * self.s) / 2
        self.layer = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        self.warnings: list[str] = []
        self.drawn: list[dict[str, Any]] = []

    def X(self, v: float) -> int:
        return int(round(self.ox + v * self.s))

    def Y(self, v: float) -> int:
        return int(round(self.oy + v * self.s))

    def P(self, v: float) -> int:
        return max(1, int(round(v * self.s)))

    def font(self, file: str | None, size: float):
        from PIL import ImageFont  # noqa: PLC0415
        px = max(6, int(round(size * self.s)))
        return ImageFont.truetype(file, px) if file else ImageFont.load_default(px)

    def comp(self, img) -> None:
        from PIL import Image  # noqa: PLC0415
        self.layer = Image.alpha_composite(self.layer, img)

    def blank(self):
        from PIL import Image  # noqa: PLC0415
        return Image.new("RGBA", (self.W, self.H), (0, 0, 0, 0))

    def rrect(self, box: tuple[int, int, int, int], radius: int, fill, outline=None, width: int = 1) -> None:
        from PIL import ImageDraw  # noqa: PLC0415
        im = self.blank()
        ImageDraw.Draw(im).rounded_rectangle(box, radius=radius, fill=fill, outline=outline, width=width)
        self.comp(im)

    def text_width(self, text: str, font, tracking: float = 0.0) -> float:
        from PIL import Image, ImageDraw  # noqa: PLC0415
        d = ImageDraw.Draw(Image.new("L", (1, 1)))
        return d.textlength(text, font=font) + tracking * self.s * max(0, len(text) - 1)

    def prepare(self, text: str, weight: str, size: float, max_w: float | None, what: str, min_ratio: float = 0.6,
                ellipsis: bool = True, tracking: float = 0.0) -> tuple[str, Any, float] | None:
        """Glyph-check, then shrink (down to ``min_ratio``) / ellipsize to fit ``max_w`` design units."""
        if not text:
            return None
        drawn, file = pick(text, weight, self.language, self.warnings, what)
        if drawn is None:
            self.drawn.append({"what": what, "text": text, "drawn": None})
            return None
        size_try = size
        font = self.font(file, size_try)
        if max_w:
            limit = max_w * self.s
            while self.text_width(drawn, font, tracking) > limit and size_try > size * min_ratio:
                size_try -= 1
                font = self.font(file, size_try)
            if ellipsis and self.text_width(drawn, font, tracking) > limit:
                while len(drawn) > 1 and self.text_width(drawn + "…", font, tracking) > limit:
                    drawn = drawn[:-1]
                drawn = drawn.rstrip() + "…"
                self.warnings.append(f"AD_TEXT_ELLIPSIZED:{what}")
        self.drawn.append({"what": what, "text": text, "drawn": drawn, "font": Path(file).name if file else None,
                           "size": round(size_try, 1)})
        return drawn, font, size_try

    def baseline(self, top: float, line_h: float, font) -> int:
        """CSS line box -> Pillow baseline: the glyph box centred in the line height."""
        asc, desc = font.getmetrics()
        return int(round(self.oy + top * self.s + (line_h * self.s - (asc + desc)) / 2 + asc))

    def put(self, prep, x: int, base: int, fill, anchor: str = "ls", shadow: tuple[float, float, int] | None = None,
            tracking: float = 0.0) -> None:
        from PIL import ImageDraw, ImageFilter  # noqa: PLC0415
        if prep is None:
            return
        text, font, _size = prep
        if shadow:
            dy, blur, alpha = shadow
            sh = self.blank()
            self._draw(ImageDraw.Draw(sh), text, font, x, base + self.P(dy), (0, 0, 0, alpha), anchor, tracking)
            self.comp(sh.filter(ImageFilter.GaussianBlur(max(1, blur * self.s / 2))))
        im = self.blank()
        self._draw(ImageDraw.Draw(im), text, font, x, base, fill, anchor, tracking)
        self.comp(im)

    def _draw(self, d, text, font, x, base, fill, anchor, tracking) -> None:
        if not tracking:
            d.text((x, base), text, font=font, fill=fill, anchor=anchor)
            return
        total = self.text_width(text, font, tracking)
        cx = x - total if anchor.startswith("r") else x - total / 2 if anchor.startswith("m") else x
        for ch in text:
            d.text((cx, base), ch, font=font, fill=fill, anchor="l" + anchor[1:])
            cx += d.textlength(ch, font=font) + tracking * self.s

    def pill(self, text: str, weight: str, size: float, x: float, y: float, pad: tuple[float, float], radius: float,
             fill, align: str, what: str, max_w: float, outline=None) -> None:
        prep = self.prepare(text, weight, size, max_w - 2 * pad[1], what)
        if prep is None:
            return
        line_h = prep[2] * 1.5
        w = self.text_width(prep[0], prep[1]) / self.s + 2 * pad[1]
        h = line_h + 2 * pad[0]
        left = x - w if align == "right" else x - w / 2 if align == "center" else x
        self.rrect((self.X(left), self.Y(y), self.X(left + w), self.Y(y + h)),
                   self.P(radius if radius < 100 else h / 2), fill, outline=outline, width=1)
        self.put(prep, self.X(left + pad[1]), self.baseline(y + pad[0], line_h, prep[1]), (255, 255, 255, 255))


def _cover(img, w: int, h: int, focus_y: float):
    """CSS background-size: cover; background-position: center <focus_y>."""
    from PIL import Image  # noqa: PLC0415
    scale = max(w / img.width, h / img.height)
    rw, rh = max(w, int(round(img.width * scale))), max(h, int(round(img.height * scale)))
    big = img.resize((rw, rh), Image.LANCZOS)
    left = (rw - w) // 2
    top = int(round((rh - h) * focus_y))
    return big.crop((left, top, left + w, top + h))


def _gradient(width: int, height: int, stops: list[tuple[float, tuple[int, int, int, float]]], vertical: bool = True):
    """A linear RGBA gradient (CSS stops: fraction, (r, g, b, alpha 0..1))."""
    from PIL import Image  # noqa: PLC0415
    n = height if vertical else width
    line = Image.new("RGBA", (1, n) if vertical else (n, 1))
    px = line.load()
    for i in range(n):
        f = i / max(1, n - 1)
        lo = max((s for s in stops if s[0] <= f), key=lambda s: s[0], default=stops[0])
        hi = min((s for s in stops if s[0] >= f), key=lambda s: s[0], default=stops[-1])
        t = 0.0 if hi[0] == lo[0] else (f - lo[0]) / (hi[0] - lo[0])
        c = [lo[1][k] + (hi[1][k] - lo[1][k]) * t for k in range(4)]
        val = (int(c[0]), int(c[1]), int(c[2]), int(round(c[3] * 255)))
        px[(0, i) if vertical else (i, 0)] = val
    return line.resize((width, height))


def _open_image(path: Path):
    from PIL import Image, ImageOps  # noqa: PLC0415
    img = Image.open(path)
    img = ImageOps.exif_transpose(img)
    return img.convert("RGBA")


def render_card(texts: dict[str, str], photo: Path, sku_image: Path | None, width: int, height: int, *, kind: str,
                language: str, progress: float, qr_url: str | None = None) -> dict[str, Any]:
    """The card as two layers: ``base`` (page + the host photo box, RGB), ``box`` (the photo rectangle on the frame)
    and ``overlay`` (shade + every text / panel, RGBA); ``still`` is them composited.  Never draws tofu."""
    from PIL import Image  # noqa: PLC0415
    landscape = width > height
    cv = Canvas(width, height, landscape, language)
    base = Image.new("RGB", (width, height), PAGE)
    src = _open_image(photo)
    focus = 0.18 if kind == "mid" else 0.14
    if landscape:
        box = (0, 0, cv.X(400), height)
    else:
        box = (0, 0, width, cv.Y(720))
    base.paste(_cover(src, box[2] - box[0], box[3] - box[1], focus).convert("RGB"), box[:2])
    # shade
    if landscape:
        cv.comp(_gradient(width, height, [(0.0, (11, 9, 18, .35)), (0.18, (11, 9, 18, 0.0)), (1.0, (11, 9, 18, 0.0))]))
        x0, x1 = cv.X(300) / width, cv.X(430) / width
        cv.comp(_gradient(width, height, [(0.0, (18, 10, 40, 0.0)), (x0, (18, 10, 40, 0.0)), (x1, (*DARK, 1.0)),
                                          (1.0, (*DARK, 1.0))], vertical=False))
    else:
        def fy(v: float) -> float:
            return min(1.0, max(0.0, cv.Y(v) / height))
        cv.comp(_gradient(width, height, [(0.0, (11, 9, 18, .35)), (fy(960 * .18), (11, 9, 18, 0.0)),
                                          (fy(960 * .44), (11, 9, 18, 0.0)), (fy(960 * .66), (18, 10, 40, .85)),
                                          (fy(960 * .76), (*DARK, 1.0)), (1.0, (*DARK, 1.0))]))
    # geometry (design units)
    if landscape:
        col_l, col_r = 440.0, 930.0
        end = kind == "end"
        g = {"tag": (26, 26), "timer_x": col_r, "ep_y": 56, "live_y": 120 if end else 96,
             "hl_y": 152 if end else 130, "hl_size": 34, "code_y": 242 if end else 226,
             "code_big": 50, "prod_y": 364 if end else 356, "foot_y": 540 - 18 - 27, "left": col_l,
             "right": col_r}
    else:
        g = {"tag": (26, 26), "timer_x": 514, "ep_y": 80, "live_y": 418, "hl_y": 462, "hl_size": 40,
             "code_y": 600, "code_big": 58, "prod_y": 760, "foot_y": 960 - 40 - 27, "left": 30, "right": 510}
    left, right = g["left"], g["right"]
    span = right - left
    pill_fill, pill_line = (0, 0, 0, 115), (255, 255, 255, 64)
    # top row: 广告 (left) and the timer (right)
    cv.pill(texts["tag"], "regular", 18, g["tag"][0], g["tag"][1], (5, 13), 999, pill_fill, "left", "tag", 120,
            outline=pill_line)
    cv.pill(texts["timer"], "regular", 18, g["timer_x"], g["tag"][1], (5, 13), 999, pill_fill, "right", "timer",
            300, outline=pill_line)
    if kind == "end" and texts.get("episode"):
        cx = (left + right) / 2 if landscape else 270
        cv.pill(texts["episode"], "bold", 22, cx, g["ep_y"], (8, 18), 10, (0, 0, 0, 128), "center", "episode",
                span if landscape else 500)
    # live badge + host
    live = cv.prepare(texts["live"], "bold", 18, 200, "live")
    lx = left
    if live:
        lh = 18 * 1.5
        w = cv.text_width(live[0], live[1]) / cv.s + 24
        cv.rrect((cv.X(lx), cv.Y(g["live_y"]), cv.X(lx + w), cv.Y(g["live_y"] + lh + 8)), cv.P(6), (*LIVE, 255))
        cv.put(live, cv.X(lx + 12), cv.baseline(g["live_y"] + 4, lh, live[1]), (255, 255, 255, 255))
        lx += w + 10
    who = cv.prepare(texts["who"], "regular", 18, right - lx, "who")
    if who:
        cv.put(who, cv.X(lx), cv.baseline(g["live_y"] + 4, 18 * 1.5, who[1]), (233, 228, 255, 255),
               shadow=(1, 6, 153))
    # headline: two lines in the lead's voice, the second in the light accent
    size = g["hl_size"]
    l1 = cv.prepare(texts["hl1"], "black", size, span, "headline_1", min_ratio=0.62)
    l2 = cv.prepare(texts["hl2"], "black", size, span, "headline_2", min_ratio=0.62)
    common = min([p[2] for p in (l1, l2) if p] or [size])
    l1 = cv.prepare(texts["hl1"], "black", common, span, "headline_1", min_ratio=1.0) if l1 else None
    l2 = cv.prepare(texts["hl2"], "black", common, span, "headline_2", min_ratio=1.0) if l2 else None
    line_h = common * 1.2
    if l1:
        cv.put(l1, cv.X(left), cv.baseline(g["hl_y"], line_h, l1[1]), (255, 255, 255, 255), shadow=(2, 14, 140))
    if l2:
        cv.put(l2, cv.X(left), cv.baseline(g["hl_y"] + line_h, line_h, l2[1]), (*ACCENT, 255), shadow=(2, 14, 140))
    qr_info: dict[str, Any] | None = None
    if kind == "end" and texts.get("cta"):  # SD-END-CTA-1: QR + room + link + the $3 button
        qr_info = end_cta_block(cv, texts, sku_image, qr_url, landscape)
    else:
        # the purple roan.life / room bar
        big = g["code_big"]
        code_h = 18 + 17 * 1.5 + 2 + big + 18
        y0 = g["code_y"]
        bar = Image.new("RGBA", (cv.X(right) - cv.X(left), cv.Y(y0 + code_h) - cv.Y(y0)))
        grad = _gradient(bar.width, bar.height, [(0.0, (*PRIMARY, .35)), (1.0, (*PRIMARY, .12))], vertical=False)
        from PIL import ImageDraw  # noqa: PLC0415
        mask = Image.new("L", bar.size, 0)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, bar.width - 1, bar.height - 1), radius=cv.P(20), fill=255)
        bar.paste(grad, (0, 0), mask)
        full = cv.blank()
        full.paste(bar, (cv.X(left), cv.Y(y0)), bar)
        cv.comp(full)
        cv.rrect((cv.X(left), cv.Y(y0), cv.X(right), cv.Y(y0 + code_h)), cv.P(20), None, outline=(*ACCENT, 115), width=1)
        half = (span - 44) / 2
        ul = cv.prepare(texts["url_label"], "regular", 17, half, "url_label")
        rl = cv.prepare(texts["room_label"], "regular", 17, half, "room_label")
        url = cv.prepare(texts["url"], "grotesk", big, span * 0.62, "url", min_ratio=0.7, tracking=-1)
        room_w = span - 44 - (cv.text_width(url[0], url[1], -1) / cv.s if url else 0) - 16
        room = cv.prepare(texts["room"], "grotesk", big, room_w, "room", min_ratio=0.45, tracking=2)
        small_top = y0 + 18
        big_top = small_top + 17 * 1.5 + 2
        if ul:
            cv.put(ul, cv.X(left + 22), cv.baseline(small_top, 17 * 1.5, ul[1]), (214, 204, 255, 255))
        if rl:
            cv.put(rl, cv.X(right - 22), cv.baseline(small_top, 17 * 1.5, rl[1]), (214, 204, 255, 255), anchor="rs")
        if url:
            cv.put(url, cv.X(left + 22), cv.baseline(big_top, big, url[1]), (255, 255, 255, 255), tracking=-1)
        if room:
            cv.put(room, cv.X(right - 22), cv.baseline(big_top + (big - room[2]), room[2], room[1]),
                   (255, 255, 255, 255), anchor="rs", tracking=2)
        # the product card (only with a sku)
        if texts.get("sku"):
            product_card(cv, texts, sku_image, left, right, g["prod_y"], 108)
        # the small line at the bottom
        foot = cv.prepare(texts["foot"], "regular", 18, span if landscape else 500, "foot")
        if foot:
            cx = cv.X((left + right) / 2 if landscape else 270)
            cv.put(foot, cx, cv.baseline(g["foot_y"], 27, foot[1]), (169, 159, 208, 255), anchor="ms")
    # the progress bar: story so far (dim) + this ad (bright)
    bh = max(2, cv.P(7))
    from PIL import ImageDraw as _D  # noqa: PLC0415
    bl = cv.blank()
    d = _D.Draw(bl)
    d.rectangle((0, height - bh, width, height), fill=(44, 36, 72, 255))
    p = min(max(progress, 0.0), 0.96)
    d.rectangle((0, height - bh, int(width * p), height), fill=(109, 91, 176, 255))
    d.rectangle((int(width * p), height - bh, int(width * (p + 0.04)), height), fill=(167, 139, 250, 255))
    cv.comp(bl)
    still = Image.alpha_composite(base.convert("RGBA"), cv.layer).convert("RGB")
    return {"base": base, "box": box, "overlay": cv.layer, "still": still, "warnings": cv.warnings,
            "lines": cv.drawn, "qr": qr_info}


def product_card(cv: "Canvas", texts: dict[str, str], sku_image: Path | None, left: float, right: float, py: float,
                 ph: float) -> None:
    """The white product card (image + name + the small line), ``ph`` design units tall at ``py``."""
    from PIL import Image  # noqa: PLC0415
    cv.rrect((cv.X(left), cv.Y(py), cv.X(right), cv.Y(py + ph)), cv.P(16), (255, 255, 255, 255))
    ix = left + 12
    text_x = ix
    side_u = ph - 24
    if sku_image is not None:
        cv.rrect((cv.X(ix), cv.Y(py + 12), cv.X(ix + side_u), cv.Y(py + 12 + side_u)), cv.P(10), (246, 242, 248, 255))
        try:
            im = _open_image(sku_image)
            side = cv.P(side_u * 0.9)
            im.thumbnail((side, side), Image.LANCZOS)
            layer = cv.blank()
            layer.paste(im, (cv.X(ix + side_u / 2) - im.width // 2, cv.Y(py + ph / 2) - im.height // 2), im)
            cv.comp(layer)
        except Exception as exc:  # noqa: BLE001 -- the card keeps its name line
            cv.warnings.append(f"AD_SKU_IMAGE_UNREADABLE:{type(exc).__name__}")
        text_x = ix + side_u + 16
    tw = right - 12 - text_x
    pt = cv.prepare(texts["sku"], "bold", 24, tw, "sku_name", min_ratio=0.75)
    pp = cv.prepare(texts["sku_sub"], "regular", 17, tw, "sku_sub", min_ratio=0.8)
    block = 24 * 1.5 + 4 + 17 * 1.5
    top = py + (ph - block) / 2
    if pt:
        cv.put(pt, cv.X(text_x), cv.baseline(top, 24 * 1.5, pt[1]), (27, 21, 48, 255))
    if pp:
        cv.put(pp, cv.X(text_x), cv.baseline(top + 24 * 1.5 + 4, 17 * 1.5, pp[1]), (107, 98, 144, 255))


def cta_url(room_code: str, quote_id: str | None, episode: int) -> str:
    """SD-END-CTA-1 landing link: ``https://roan.life/<room>?src=drama&quote_id=<q>&ep=<NN>&placement=end``
    (keys as AD-STATS-1); no quote_id -> the parameter is left out.  Every value is percent-encoded."""
    from urllib.parse import quote, urlencode  # noqa: PLC0415
    params = [("src", "drama")]
    q = str(quote_id or "").strip()
    if q:
        params.append(("quote_id", q))
    params += [("ep", f"{int(episode):02d}"), ("placement", "end")]
    return CTA_HOST + quote(str(room_code), safe="") + "?" + urlencode(params, quote_via=quote, safe="")


#: QR tile side in design units: >= 22 % of the frame width with the quiet zone (phone filming another screen)
QR_UNITS = {"portrait": 168, "landscape": 216}


def end_cta_block(cv: "Canvas", texts: dict[str, str], sku_image: Path | None, qr_url: str | None,
                  landscape: bool) -> dict[str, Any] | None:
    """SD-END-CTA-1, the end ad's lower block (below the headline / subtitle slot, so the host's face stays clear):
    the QR tile (error correction M, 4-module quiet zone, whole-pixel modules), the room number + roan.life/<room>
    panel beside it, the 「进直播间 领 $3 购物额度」 / "Watch live, claim $3" button, the product card when there is
    a sku.  No qr_url -> the panel takes the full width and there is no code.  Returns the QR's frame box."""
    from PIL import Image, ImageDraw  # noqa: PLC0415
    import qr_code  # noqa: PLC0415 -- same directory, pure Python
    if landscape:
        left, right, top = 440.0, 930.0, 244.0
        qside = QR_UNITS["landscape"]
        btn_y, btn_h, btn_size = 470.0, 56.0, 26
        prod = (top + 144, qside - 144) if texts.get("sku") else None   # under the room panel, beside the code
    else:
        left, right, top = 30.0, 510.0, 584.0
        qside = QR_UNITS["portrait"]
        btn_y, btn_h, btn_size = top + qside + 16, 64.0, 28
        prod = (btn_y + btn_h + 12, 96.0) if texts.get("sku") else None
    info: dict[str, Any] | None = None
    col_l = left
    if qr_url:
        x0, y0 = cv.X(right - qside), cv.Y(top)
        side = cv.X(right) - x0
        try:
            code = qr_code.image(qr_url, side, "M", quiet=4)
            mods = len(qr_code.matrix(qr_url, "M"))
            tile = cv.blank()
            mask = Image.new("L", (side, side), 0)
            ImageDraw.Draw(mask).rounded_rectangle((0, 0, side - 1, side - 1), radius=cv.P(10), fill=255)
            tile.paste(Image.merge("RGBA", (code, code, code, Image.new("L", code.size, 255))), (x0, y0), mask)
            cv.comp(tile)
            info = {"url": qr_url, "box": [x0, y0, x0 + side, y0 + side], "modules": mods,
                    "module_px": side // (mods + 8), "width_ratio": round(side / cv.W, 3), "ecl": "M"}
            right_info = right - qside - 16
        except Exception as exc:  # noqa: BLE001 -- the card keeps room + link
            cv.warnings.append(f"AD_QR_FAILED:{type(exc).__name__}:{str(exc)[:60]}")
            right_info = right
    else:
        right_info = right
    # the room panel: 房间号 / Room, the big number, roan.life/<room>, the scan hint
    panel_h = (prod[0] - 10 - top) if (landscape and prod) else qside
    bar = Image.new("RGBA", (cv.X(right_info) - cv.X(col_l), cv.Y(top + panel_h) - cv.Y(top)))
    grad = _gradient(bar.width, bar.height, [(0.0, (*PRIMARY, .40)), (1.0, (*PRIMARY, .14))], vertical=False)
    pm = Image.new("L", bar.size, 0)
    ImageDraw.Draw(pm).rounded_rectangle((0, 0, bar.width - 1, bar.height - 1), radius=cv.P(18), fill=255)
    bar.paste(grad, (0, 0), pm)
    full = cv.blank()
    full.paste(bar, (cv.X(col_l), cv.Y(top)), bar)
    cv.comp(full)
    cv.rrect((cv.X(col_l), cv.Y(top), cv.X(right_info), cv.Y(top + panel_h)), cv.P(18), None,
             outline=(*ACCENT, 115), width=1)
    inner = right_info - col_l - 36
    big = 50 if landscape else 58
    y = top + (12 if landscape else 18)
    rl = cv.prepare(texts["room_label"], "regular", 17, inner, "room_label")
    if rl:
        cv.put(rl, cv.X(col_l + 18), cv.baseline(y, 17 * 1.5, rl[1]), (214, 204, 255, 255))
    y += 17 * 1.5 + 2
    room = cv.prepare(texts["room"], "grotesk", big, inner, "room", min_ratio=0.45, tracking=2)
    if room:
        cv.put(room, cv.X(col_l + 18), cv.baseline(y + (big - room[2]), room[2], room[1]), (255, 255, 255, 255),
               tracking=2)
    y += big + 6
    link = cv.prepare(texts.get("link") or "", "grotesk", 24, inner, "link", min_ratio=0.6)
    if link:
        cv.put(link, cv.X(col_l + 18), cv.baseline(y, 30, link[1]), (*ACCENT, 255))
    y += 30 + 4
    if qr_url and info and not (landscape and prod) and y + 24 <= top + panel_h:
        hint = cv.prepare(texts.get("scan") or "", "regular", 16, inner, "scan")
        if hint:
            cv.put(hint, cv.X(col_l + 18), cv.baseline(y, 24, hint[1]), (190, 180, 230, 255))
    if prod:
        product_card(cv, texts, sku_image, col_l if landscape else left, right_info if landscape else right,
                     prod[0], prod[1])
    # the button: one line, bold, white on the live red
    cta = cv.prepare(texts["cta"], "black", btn_size, right - left - 48, "cta", min_ratio=0.7)
    cv.rrect((cv.X(left), cv.Y(btn_y), cv.X(right), cv.Y(btn_y + btn_h)), cv.P(btn_h / 2), (*LIVE, 255))
    if cta:
        cv.put(cta, cv.X((left + right) / 2), cv.baseline(btn_y, btn_h, cta[1]), (255, 255, 255, 255), anchor="ms")
    return info


def frames(card: dict[str, Any], count: int):
    """``count`` RGB frames: the photo box pushed in 1.00 -> ZOOM_TO (eased, sub-pixel), the overlay on top."""
    from PIL import Image  # noqa: PLC0415
    base, overlay, box = card["base"], card["overlay"], card["box"]
    region = base.crop(box)
    cx, cy = region.width / 2, region.height * 0.35
    for i in range(count):
        t = i / max(1, count - 1)
        ease = t * t * (3 - 2 * t)
        z = 1.0 + (ZOOM_TO - 1.0) * ease
        a = 1 / z
        moved = region.transform(region.size, Image.AFFINE, (a, 0, cx - cx * a, 0, a, cy - cy * a),
                                 resample=Image.BICUBIC)
        frame = base.copy()
        frame.paste(moved, box[:2])
        yield Image.alpha_composite(frame.convert("RGBA"), overlay).convert("RGB").tobytes()


# ------------------------------------------------------------------------------------------------ media
def _ffmpeg() -> tuple[str, str]:
    import nalu_media_tools as media  # noqa: PLC0415
    return media.require_ffmpeg(), media.require_ffprobe()


def probe(path: Path) -> dict[str, Any]:
    _ff, ffprobe = _ffmpeg()
    out = subprocess.run([ffprobe, "-v", "error", "-show_entries",
                          "stream=codec_type,codec_name,width,height,r_frame_rate,sample_rate,channels,duration"
                          ":format=duration", "-of", "json", str(path)], capture_output=True, text=True,
                         timeout=60).stdout
    data = json.loads(out or "{}")
    v = next((s for s in data.get("streams") or [] if s.get("codec_type") == "video"), {})
    a = next((s for s in data.get("streams") or [] if s.get("codec_type") == "audio"), {})
    num, _, den = str(v.get("r_frame_rate") or "24/1").partition("/")
    fps = float(num) / float(den or 1) if float(den or 1) else 24.0
    return {"width": int(v.get("width") or 0), "height": int(v.get("height") or 0), "fps": fps or 24.0,
            "fps_text": str(v.get("r_frame_rate") or "24/1"), "duration": float((data.get("format") or {})
                                                                                 .get("duration") or 0),
            "audio": bool(a), "sample_rate": int(a.get("sample_rate") or 48000), "channels": int(a.get("channels") or 2)}


def scene_cuts(cut: Path, start: float, end: float, threshold: float = 0.3) -> list[float]:
    """Scene changes (shot cuts) between start and end seconds of the cut."""
    ffmpeg, _ = _ffmpeg()
    run = subprocess.run([ffmpeg, "-hide_banner", "-nostats", "-ss", f"{max(0.0, start):.3f}", "-t",
                          f"{max(0.1, end - start):.3f}", "-i", str(cut), "-an", "-vf",
                          f"scale=160:-2,select='gt(scene,{threshold})',showinfo", "-f", "null", "-"],
                         capture_output=True, text=True, timeout=600)
    out = []
    for m in re.finditer(r"pts_time:([0-9.]+)", run.stderr):
        out.append(round(max(0.0, start) + float(m.group(1)), 3))
    return out


def _windows(data: Any) -> list[tuple[float, float]]:
    """Every {start, end} pair found in a subtitle / ASR report."""
    out: list[tuple[float, float]] = []
    if isinstance(data, dict):
        if isinstance(data.get("start"), (int, float)) and isinstance(data.get("end"), (int, float)):
            out.append((float(data["start"]), float(data["end"])))
        for key in ("rows", "captions", "windows", "segments", "cues", "items", "lines"):
            val = data.get(key)
            if isinstance(val, (list, dict)):
                out += _windows(val)
    elif isinstance(data, list):
        for item in data:
            out += _windows(item)
    return out


def speech_windows(assembly: Path, ep: str) -> tuple[list[tuple[float, float]], str]:
    for name in (f"{ep}_BURNIN_SUBTITLES.json", f"{ep}_FINAL_CUT_ASR_WINDOWS_final.json",
                 f"{ep}_FINAL_CUT_ASR_WINDOWS.json"):
        try:
            data = json.loads((assembly / name).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        rows = sorted({(round(a, 3), round(b, 3)) for a, b in _windows(data) if b > a})
        if rows:
            return rows, name
    return [], ""


def unit_cuts(assembly: Path, ep: str) -> list[float]:
    try:
        tl = json.loads((assembly / f"{ep}_release_timeline.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return sorted({round(float(s.get("output_start") or 0), 3) for s in tl.get("segments") or []
                   if isinstance(s, dict) and float(s.get("output_start") or 0) > 0})


def merge_cuts(units: list[float], scenes: list[float], near: float = 0.25) -> list[float]:
    """Unit joins and detected scene changes; a join with a scene change next to it takes the scene change's time
    (the frame where the picture really changes -- a unit's first frame can sit a frame off its timeline start)."""
    out = set(scenes)
    for u in units:
        if not any(abs(u - c) <= near for c in scenes):
            out.add(u)
    return sorted(out)


def choose_mid(target: float, story_end: float, cuts: list[float], speech: list[tuple[float, float]],
               fps: float) -> tuple[float, str]:
    """The insertion second: the shot cut nearest ``target`` outside every spoken line; else the middle of the
    nearest pause between lines; else just after the nearest line end; else ``target`` (no cut and no speech
    information).  Snapped to a frame."""
    lo, hi = max(3.0, story_end * 0.3), story_end - 3.0

    def clear(t: float) -> bool:
        return all(not (a - SPEECH_PAD < t < b + SPEECH_PAD) for a, b in speech)

    def snap(t: float) -> float:
        return round(round(t * fps) / fps, 4)

    ok = sorted((c for c in cuts if lo <= c <= hi and clear(c)), key=lambda c: abs(c - target))
    if ok:
        return snap(ok[0]), "SHOT_CUT"
    gaps = []
    merged = sorted(speech)
    for (a0, b0), (a1, _b1) in zip(merged, merged[1:]):
        if a1 - b0 >= 2 * SPEECH_PAD + 0.2:
            gaps.append((b0 + a1) / 2)
    gaps = sorted((g for g in gaps if lo <= g <= hi), key=lambda g: abs(g - target))
    if gaps:
        return snap(gaps[0]), "PAUSE_BETWEEN_LINES"
    ends = sorted((b for a, b in merged if lo <= b <= hi and all(not (a2 < b < b2) for a2, b2 in merged)),
                  key=lambda b: abs(b - target))
    if ends:  # back-to-back lines: right after the nearest line ends (never inside one)
        return round(math.ceil((ends[0] + 0.02) * fps) / fps, 4), "LINE_END"
    return snap(min(max(target, lo), hi)), "TARGET"


def _pcm(path: Path, start: float | None = None, seconds: float | None = None, rate: int = 8000) -> array.array:
    ffmpeg, _ = _ffmpeg()
    argv = [ffmpeg, "-v", "error"]
    if start is not None:
        argv += ["-ss", f"{start:.3f}"]
    argv += ["-i", str(path)]
    if seconds is not None:
        argv += ["-t", f"{seconds:.3f}"]
    argv += ["-vn", "-ac", "1", "-ar", str(rate), "-f", "f32le", "-"]
    raw = subprocess.run(argv, capture_output=True, timeout=300).stdout
    buf = array.array("f")
    buf.frombytes(raw[: len(raw) // 4 * 4])
    return buf


def _rms(buf: array.array) -> float:
    if not buf:
        return 0.0
    return (sum(x * x for x in buf) / len(buf)) ** 0.5


def bgm_window(stem: Path, near: float, total: float) -> float | None:
    """Start of the 5 s window of the BGM stem with music nearest ``near`` (None when the stem is silent)."""
    rate = 4000
    buf = _pcm(stem, rate=rate)
    if not buf:
        return None
    step = rate // 2
    chunks = [_rms(buf[i:i + step]) for i in range(0, len(buf), step)]
    loud = max(chunks or [0.0])
    if loud < 1e-3:
        return None
    need = int(AD_SECONDS * 2)
    best = None
    for i in range(0, max(1, len(chunks) - need + 1)):
        win = chunks[i:i + need]
        if len(win) < need or sum(1 for c in win if c >= 0.25 * loud) < need * 0.8:
            continue
        start = i * 0.5
        if best is None or abs(start - near) < abs(best - near):
            best = start
    if best is None:
        i = max(range(len(chunks)), key=lambda k: chunks[k])
        best = max(0.0, min(i * 0.5, max(0.0, len(buf) / rate - AD_SECONDS)))
    return best


def encode_segment(card: dict[str, Any], out: Path, media: dict[str, Any], audio: dict[str, Any]) -> None:
    """The 5 s ad segment in the episode's own settings; audio = ducked BGM / card audio / silence."""
    ffmpeg, _ = _ffmpeg()
    count = int(round(AD_SECONDS * media["fps"]))
    w, h = media["width"], media["height"]
    argv = [ffmpeg, "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}",
            "-r", media["fps_text"], "-i", "-"]
    layout = "stereo" if media["channels"] >= 2 else "mono"
    sr = media["sample_rate"]
    fade = f"afade=t=in:st=0:d=0.3,afade=t=out:st={AD_SECONDS - 0.45:.2f}:d=0.45"
    if audio.get("source") == "bgm_stem":
        argv += ["-ss", f"{audio['start']:.3f}", "-t", f"{AD_SECONDS:.3f}", "-i", str(audio["path"])]
        af = f"[1:a]aresample={sr},aformat=channel_layouts={layout},volume={BGM_DUCK},apad,atrim=0:{AD_SECONDS},{fade}[a]"
    elif audio.get("source") == "card_audio":
        argv += ["-ss", f"{audio['start']:.3f}", "-t", f"{audio['seconds']:.3f}", "-i", str(audio["path"])]
        af = (f"[1:a]aresample={sr},aformat=channel_layouts={layout},volume={audio.get('gain', 1.0)},"
              f"aloop=loop=-1:size={int(audio['seconds'] * sr)},atrim=0:{AD_SECONDS},{fade}[a]")
    else:
        argv += ["-f", "lavfi", "-t", f"{AD_SECONDS:.3f}", "-i", f"anullsrc=r={sr}:cl={layout}"]
        af = f"[1:a]atrim=0:{AD_SECONDS}[a]"
    argv += ["-filter_complex", f"[0:v]format=yuv420p,setsar=1[v];{af}", "-map", "[v]", "-map", "[a]",
             "-t", f"{AD_SECONDS:.3f}", "-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p",
             "-r", media["fps_text"], "-c:a", "aac", "-b:a", "192k", "-ar", str(sr), "-ac", str(media["channels"]),
             "-movflags", "+faststart", str(out)]
    proc = subprocess.Popen(argv, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        for buf in frames(card, count):
            proc.stdin.write(buf)
        proc.stdin.close()
        err = proc.stderr.read().decode("utf-8", "replace")
        rc = proc.wait(timeout=600)
    except BaseException:
        proc.kill()
        raise
    if rc != 0 or not out.is_file():
        raise RuntimeError(f"AD_SEGMENT_ENCODE_FAILED:{err[-300:]}")


def splice(cut: Path, out: Path, media: dict[str, Any], *, mid: tuple[float, Path] | None, end: Path | None,
           card_png: Path | None, card_start: float) -> None:
    """story[0:t] + mid ad + story[t:] (+ the redrawn last-episode card over the card) + end ad, re-encoded once."""
    ffmpeg, _ = _ffmpeg()
    sr, layout = media["sample_rate"], ("stereo" if media["channels"] >= 2 else "mono")
    inputs = ["-i", str(cut)]
    graph: list[str] = []
    vsrc = "0:v"
    if card_png is not None:
        inputs += ["-loop", "1", "-i", str(card_png)]
        graph.append(f"[1:v]scale={media['width']}:{media['height']},format=rgba[cardimg];"
                     f"[0:v][cardimg]overlay=0:0:shortest=1:enable='gte(t,{card_start - 0.005:.3f})'[vc]")
        vsrc = "vc"
    norm_v = f"fps={media['fps_text']},scale={media['width']}:{media['height']},setsar=1,format=yuv420p"
    norm_a = f"aresample={sr},aformat=sample_fmts=fltp:channel_layouts={layout}"
    parts: list[str] = []
    if mid is not None:
        t, mid_file = mid
        idx = sum(1 for a in inputs if a == "-i")
        inputs += ["-i", str(mid_file)]
        graph.append(f"[{vsrc}]split=2[vs0][vs1];[vs0]trim=0:{t:.4f},setpts=PTS-STARTPTS,{norm_v}[v0];"
                     f"[vs1]trim=start={t:.4f},setpts=PTS-STARTPTS,{norm_v}[v1];"
                     f"[0:a]asplit=2[as0][as1];[as0]atrim=0:{t:.4f},asetpts=PTS-STARTPTS,{norm_a},"
                     f"afade=t=out:st={max(0.0, t - 0.04):.4f}:d=0.04[a0];"
                     f"[as1]atrim=start={t:.4f},asetpts=PTS-STARTPTS,{norm_a},afade=t=in:st=0:d=0.04[a1];"
                     f"[{idx}:v]{norm_v}[vm];[{idx}:a]{norm_a}[am]")
        parts += ["[v0][a0]", "[vm][am]", "[v1][a1]"]
    else:
        graph.append(f"[{vsrc}]{norm_v}[v0];[0:a]{norm_a}[a0]")
        parts.append("[v0][a0]")
    if end is not None:
        idx = sum(1 for a in inputs if a == "-i")
        inputs += ["-i", str(end)]
        graph.append(f"[{idx}:v]{norm_v}[ve];[{idx}:a]{norm_a}[ae]")
        parts.append("[ve][ae]")
    graph.append(f"{''.join(parts)}concat=n={len(parts)}:v=1:a=1[v][a]")
    run = subprocess.run([ffmpeg, "-v", "error", "-y", *inputs, "-filter_complex", ";".join(graph),
                          "-map", "[v]", "-map", "[a]", "-c:v", "libx264", "-preset", "medium", "-crf", "18",
                          "-pix_fmt", "yuv420p", "-r", media["fps_text"], "-c:a", "aac", "-b:a", "192k",
                          "-ar", str(sr), "-ac", str(media["channels"]), "-movflags", "+faststart", str(out)],
                         capture_output=True, text=True, timeout=3600)
    if run.returncode != 0 or not out.is_file():
        raise RuntimeError(f"AD_SPLICE_FAILED:{run.stderr[-300:]}")


# ------------------------------------------------------------------------------------------------ SD-AD-4 voice-over
VOICE_MIN_SECONDS, VOICE_MAX_SECONDS = 6, 8
MAX_SPEECH_SECONDS = 8.0
VOICE_BGM_DUCK = 0.14        # about -17 dB under the voice
VOICE_ATTEMPTS = 2           # one retry at most
POLL_SECONDS = 15
POLL_LIMIT_SECONDS = 25 * 60
POLL_ERRORS = 10             # failed status reads in a row before the poll gives up
MIN_RECALL = 0.5
LEDGER = "ROAN_JOB_LEDGER.jsonl"
_PUNCT = "，。！？、；：,.!?;:…—~～\"'“”‘’《》（）()"
_BREAK = re.compile(r"(?<=[，。！？；,.!?;])")
_CJK = re.compile(r"[㐀-鿿豈-﫿぀-ヿ가-힯]")


def ad_line(seg: dict[str, Any], kind: str) -> str | None:
    """SD-AD-4: the voice-over line of this placement (ad_version >= 2), else None (the static card)."""
    if int(seg.get("ad_version") or 0) < 2:
        return None
    line = (seg.get("lines") or {}).get(kind)
    return line if isinstance(line, str) and line.strip() else None


def speech_estimate(line: str, language: str) -> float:
    """Seconds a host needs for the line at a lively live-room pace (zh 4.2 chars/s, en 2.7 words/s + pauses)."""
    pauses = sum(1 for ch in line if ch in "，。！？；,.!?;")
    if str(language or "zh").lower().startswith("zh"):
        units = len(_CJK.findall(line)) + len(re.findall(r"\d", line)) + 1.5 * len(re.findall(r"[A-Za-z]+", line))
        return units / 4.2 + 0.25 * pauses
    return len(re.findall(r"[\w']+", line)) / 2.7 + 0.2 * pauses


def h3_duration(line: str, language: str) -> int:
    """6-8 s from the line length (the prototype's 20-char line spoke in 4.98 s of a 6 s take)."""
    return int(min(VOICE_MAX_SECONDS, max(VOICE_MIN_SECONDS, round(speech_estimate(line, language) + 0.8))))


def voice_prompt(line: str, language: str, seconds: int, gender: str | None, audio_ref: bool) -> str:
    zh = str(language or "zh").lower().startswith("zh")
    who = {"female": "woman", "male": "man"}.get(gender or "", "person")
    pron = {"female": "her", "male": "his"}.get(gender or "", "their")
    voice = (f"using the voice timbre referenced from <Audio 1>, a {who}'s voice" if audio_ref
             else f"in a natural, warm {who}'s voice")
    tail = (" <Audio 1> is the voice-timbre reference only; the reference recording's own words are not spoken."
            if audio_ref else "")
    return (
        f"[keyframe completion + reference generation{' + audio reference' if audio_ref else ''}] A {seconds}-second "
        f"live-action medium close-up in one continuous take. The video starts on <Picture 1>; the {who} in "
        f"<Picture 1> (S1) keeps exactly {pron} face, hair, makeup and outfit, in a clean, softly lit live-stream "
        f"studio. S1 looks straight into the camera like a live-stream host inviting viewers, warm and lively, a "
        f"small hand gesture, and says one line: <Subject 1> (S1), {voice}, says: "
        f"<d>[{'Chinese' if zh else 'English'}] {line}</d> The lips move in sync with every syllable; S1 finishes the "
        f"whole line, then smiles and holds still to the end.{tail} No music. No on-screen text, no subtitles, no "
        f"captions, no logos, no watermark. The camera is locked off.")


def _hv(engine: Path, runtime: Path):
    """hopsapi_video_client with the line's key in the environment (never printed)."""
    for d in (str(engine / "tools"), str(engine)):  # the client imports ``tools.h3_limits``
        if d not in sys.path:
            sys.path.append(d)
    if not os.environ.get("HOPSAPI_API_KEY"):
        import fleet_sync  # noqa: PLC0415
        key = fleet_sync.hopsapi_key(engine, runtime)
        if key:
            os.environ["HOPSAPI_API_KEY"] = key
    import hopsapi_video_client as hv  # noqa: PLC0415
    return hv


def _png_bytes(photo: Path) -> bytes:
    import io  # noqa: PLC0415
    from PIL import Image  # noqa: PLC0415
    img = _open_image(photo).convert("RGB")
    if max(img.size) > 2048:
        img.thumbnail((2048, 2048), Image.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def voice_reference(runtime: Path, job: dict[str, Any]) -> tuple[Path | None, str]:
    """(audio ref, source): the host's own clip, else the host character's drama voice reference, else None."""
    try:
        import roan_voice  # noqa: PLC0415
        clip = roan_voice.clip(runtime, job)
        if clip is not None:
            return clip, "ROAN_HOST_SAMPLE"
        cid = roan_voice.host_character(runtime, job)
        if cid:
            keys = roan_voice._keys(cid)
            reg = json.loads((Path(runtime) / "runtime" / "voice_registry.json").read_text(encoding="utf-8"))
            for row in reg.get("major_roles") or []:
                if not isinstance(row, dict) or row.get("status") != "LOCKED_PRODUCTION_READY":
                    continue
                if {str(row.get("character_id") or "").lower(), str(row.get("entity_id") or "").lower()} & keys:
                    lp = Path(str(row.get("local_reference") or ""))
                    if lp.is_file():
                        return lp, "HOST_CHARACTER_DRAMA_VOICE"
    except Exception:  # noqa: BLE001
        pass
    return None, "PROMPT_GENDER_ONLY"


def ledger(runtime: Path, row: dict[str, Any]) -> None:
    """The ROAN job ledger (append-only): every voice-over H3 task and its settled cost."""
    try:
        path = Path(runtime) / "series" / LEDGER
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    except OSError:
        pass


def h3_submit(hv: Any, *, prompt: str, image: bytes, audio: Path | None, seconds: int, resolution: str,
              aspect: str, tag: str, seed: int | None = None, sent: dict[str, Any] | None = None) -> str:
    """Upload the refs, ONE create POST; returns the task id (raises on failure).  ``sent`` receives the request
    input that really went out (create_task drops a seed the provider refuses)."""
    up_i = hv.upload_bytes(image, file_name=f"{tag}_host.png", upload_path="roan_ad", mime="image/png")
    audio_urls = []
    if audio is not None:
        data = Path(audio).read_bytes()
        mime = hv.sniff_mime(data, str(audio))
        audio_urls.append(hv.upload_bytes(data, file_name=f"{tag}_voice.{hv.EXT_BY_MIME.get(mime, 'wav')}",
                                          upload_path="roan_ad", mime=mime)["url"])
    req = hv.build_omni_request(prompt=prompt, image_urls=[up_i["url"]], audio_urls=audio_urls, duration=seconds,
                                resolution=resolution, aspect_ratio=aspect)
    if seed is not None:
        req["input"]["seed"] = seed
    old = os.environ.get("QINGSHAN_DURABLE_SUBMITTER_CONTEXT")
    os.environ["QINGSHAN_DURABLE_SUBMITTER_CONTEXT"] = "1"  # this file is the ad's durable record (txn below)
    try:
        return str(hv.create_task(req)["task_id"])
    finally:
        if sent is not None:
            sent.update(input=req["input"])
        if old is None:
            os.environ.pop("QINGSHAN_DURABLE_SUBMITTER_CONTEXT", None)
        else:
            os.environ["QINGSHAN_DURABLE_SUBMITTER_CONTEXT"] = old


def take_seed(engine: Path, runtime: Path, attempts: list[dict[str, Any]]) -> tuple[Any, dict[str, Any] | None]:
    """(tools/h3_seed module, this attempt's record) -- H3_SEED_V1; (None, None) when off or unavailable.  An attempt
    that rendered nothing is sent again with its seed, after a provider failure without it (the last try must not
    hang on the seed); a rejected take gets a new one."""
    try:
        for d in (Path(__file__).resolve().parents[3] / "tools", Path(engine) / "tools"):
            if str(d) not in sys.path:
                sys.path.append(str(d))
        import h3_seed  # noqa: PLC0415
        try:
            config = json.loads((Path(runtime) / "qingshan.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            config = {}
        if h3_seed.mode((config or {}).get("generation")) == h3_seed.OFF:
            return None, None
        last = attempts[-1] if attempts else {}
        if last.get("status") in ("FAILED", "SUBMIT_FAILED") and h3_seed.held(last.get("h3_seed")) is not None:
            return h3_seed, h3_seed.again(last["h3_seed"], failures=2 if last["status"] == "FAILED" else 0)
        return h3_seed, h3_seed.fresh({h3_seed.held(a.get("h3_seed")) for a in attempts})
    except Exception:  # noqa: BLE001 -- the seed never costs an ad
        return None, None


def h3_poll(hv: Any, task_id: str, *, limit: float = POLL_LIMIT_SECONDS, sleep: Callable = None) -> dict[str, Any]:
    import time  # noqa: PLC0415
    sleep = sleep or time.sleep
    t0 = time.time()
    errors = 0
    while True:
        try:
            st = hv.query_task(task_id)
            errors = 0
        except Exception:  # noqa: BLE001 -- the clip is paid for: a short network fault is waited out
            errors += 1
            if errors >= POLL_ERRORS:
                raise
            st = {}
        if st.get("remote_status") in ("completed", "failed", "cancelled"):
            return st
        if time.time() - t0 > limit:
            return {**st, "remote_status": "timeout"}
        sleep(POLL_SECONDS)


def _download(hv: Any, url: str, clip: Path, sleep: Callable | None) -> None:
    import time  # noqa: PLC0415
    for left in (2, 1, 0):
        try:
            hv.download_video(url, clip)
            return
        except Exception:  # noqa: BLE001
            if not left:
                raise
            (sleep or time.sleep)(POLL_SECONDS)


def measure_speech(clip: Path, line: str, language: str) -> dict[str, Any]:
    """{start, end, words[{w,s,e}], transcript, recall, method}: faster-whisper word times, energy VAD fallback."""
    lang = "en" if not str(language or "zh").lower().startswith("zh") else "zh"
    try:
        import source_video_dialogue_gate as svdg  # noqa: PLC0415
        from faster_whisper import WhisperModel  # type: ignore  # noqa: PLC0415
        from portable_runtime import language_whisper_model_name  # noqa: PLC0415
        model = WhisperModel(language_whisper_model_name(lang), device="cpu", compute_type="int8")
        segs, _ = model.transcribe(str(clip), language=lang, vad_filter=True, beam_size=5, word_timestamps=True,
                                   initial_prompt=svdg.transcription_prompt(line, lang))
        words = [{"w": w.word, "s": round(float(w.start), 3), "e": round(float(w.end), 3)}
                 for seg in segs for w in (seg.words or [])]
        transcript = (" " if lang == "en" else "").join(w["w"].strip() for w in words)
        if words:
            return {"start": words[0]["s"], "end": words[-1]["e"], "words": words, "transcript": transcript,
                    "recall": round(svdg.recall(line, transcript, lang), 3), "method": "ASR"}
    except Exception:  # noqa: BLE001 -- the VAD below still measures the length
        pass
    import roan_voice  # noqa: PLC0415
    rate = 16000
    buf = roan_voice._pcm(clip, rate)
    db, _peak = roan_voice.frame_levels(buf, rate)
    flags, _floor = roan_voice.speech_flags(db)
    idx = [i for i, f in enumerate(flags) if f]
    if not idx:
        return {"start": 0.0, "end": 0.0, "words": [], "transcript": "", "recall": None, "method": "VAD"}
    return {"start": round(idx[0] * 0.02, 3), "end": round((idx[-1] + 1) * 0.02, 3), "words": [], "transcript": "",
            "recall": None, "method": "VAD"}


def burned_text(clip: Path, seconds: float) -> list[str]:
    """RapidOCR on five frames: readable text the prompt forbade (the S6 detector's engine)."""
    try:
        import numpy as np  # noqa: PLC0415
        import burned_text_removal as btr  # noqa: PLC0415
        ocr = btr.make_ocr(2)
        ffmpeg, _ = _ffmpeg()
        meta = probe(clip)
        w, h = meta["width"], meta["height"]
        hits: list[str] = []
        for f in (0.1, 0.3, 0.5, 0.7, 0.9):
            raw = subprocess.run([ffmpeg, "-v", "error", "-ss", f"{seconds * f:.3f}", "-i", str(clip), "-frames:v",
                                  "1", "-f", "rawvideo", "-pix_fmt", "bgr24", "-"], capture_output=True,
                                 timeout=60).stdout
            if len(raw) < w * h * 3:
                continue
            img = np.frombuffer(raw[: w * h * 3], dtype=np.uint8).reshape(h, w, 3)
            for box, text, score in ocr(img) or []:
                ys = [float(pt[1]) for pt in box]
                chars = len(re.findall(r"[A-Za-z぀-ヿ㐀-鿿가-힯]", str(text or "")))
                if float(score) >= 0.7 and chars >= 2 and (max(ys) - min(ys)) >= 0.02 * h:
                    hits.append(f"{f:.1f}:{str(text)[:20]}")
        return hits
    except Exception:  # noqa: BLE001 -- no OCR on this host: not a reason to throw the take away
        return []


def check_take(clip: Path, line: str, language: str, seconds: int) -> dict[str, Any]:
    """{ok, retry, reason, speech, media}: too long (no retry), burned text / wrong output (retry)."""
    meta = probe(clip)
    if not meta["width"] or not meta["audio"] or meta["duration"] < seconds - 0.8:
        return {"ok": False, "retry": True, "reason": "AD_VOICE_BAD_MEDIA", "media": meta}
    sp = measure_speech(clip, line, language)
    out = {"speech": sp, "media": {k: meta[k] for k in ("width", "height", "duration")}}
    if sp["end"] - sp["start"] < 1.0:
        return {**out, "ok": False, "retry": True, "reason": "AD_VOICE_NO_SPEECH"}
    if sp.get("recall") is not None and sp["recall"] < MIN_RECALL:
        return {**out, "ok": False, "retry": True, "reason": f"AD_VOICE_WRONG_LINE:recall={sp['recall']}"}
    if sp["end"] > MAX_SPEECH_SECONDS:
        return {**out, "ok": False, "retry": False, "reason": "ad_line_too_long"}
    hits = burned_text(clip, meta["duration"])
    if hits:
        return {**out, "ok": False, "retry": True, "reason": "AD_VOICE_BURNED_TEXT", "ocr": hits[:4]}
    return {**out, "ok": True}


def voice_ads(cp: Any, job: dict[str, Any], ep: str, seg: dict[str, Any], work: Path, key: str,
              rec: dict[str, Any], *, hv: Any = None, sleep: Callable | None = None) -> dict[str, dict[str, Any]]:
    """Generate (or resume) every voice-over take of this episode; {kind: {clip, speech, seconds} | {fallback}}.
    Each placement's state is ``<work>/<EP>_ad_<kind>_h3.json`` (attempts with task ids: a bound task is polled,
    never re-posted).  Never raises."""
    import roan_job  # noqa: PLC0415
    engine, runtime = cp.roots()
    language = str(job.get("language") or "zh")
    kinds = [k for k in ("mid", "end") if k in seg["placements"] and ad_line(seg, k)]
    out: dict[str, dict[str, Any]] = {}
    if not kinds:
        return out
    photo = host_photo(job)
    audio, audio_src = voice_reference(runtime, job)
    gender = (job.get("voice") or {}).get("gender")
    video = job.get("video") or {}
    resolution = video.get("resolution") if video.get("resolution") in ("480p", "768p") else "480p"
    aspect = "16:9" if video.get("orientation") == "landscape" else "9:16"
    states: dict[str, dict[str, Any]] = {}
    try:
        hv = hv or _hv(engine, runtime)
        image = _png_bytes(photo)
    except Exception as exc:  # noqa: BLE001
        return {k: {"fallback": f"AD_VOICE_SETUP_FAILED:{type(exc).__name__}:{str(exc)[:80]}"} for k in kinds}

    def save(kind: str) -> None:
        roan_job.write_json(work / f"{ep}_ad_{kind}_h3.json", states[kind])

    def submit(kind: str) -> None:
        st = states[kind]
        n = len(st["attempts"]) + 1
        seeds, seed = take_seed(engine, runtime, st["attempts"])
        att = {"n": n, "status": "INTENT", "at": roan_job.now_iso(), **({"h3_seed": seed} if seed else {})}
        st["attempts"].append(att)
        save(kind)
        went: dict[str, Any] = {}
        try:
            att["task_id"] = h3_submit(hv, prompt=st["prompt"], image=image, audio=audio, seconds=st["seconds"],
                                       resolution=resolution, aspect=aspect, tag=f"{job.get('job_id')}_{ep}_{kind}",
                                       seed=(seed or {}).get("seed"), sent=went)
            att["status"] = "SUBMITTED"
        except (Exception, SystemExit) as exc:  # noqa: BLE001
            # a lost answer may have bought the clip: never POSTed again (the ad falls back instead)
            lost = type(exc).__name__ == "HopsapiResponseLost"
            att.update(status="RESPONSE_LOST" if lost else "SUBMIT_FAILED",
                       error=f"{type(exc).__name__}:{str(exc)[:160]}")
        if seed and went.get("input") is not None:
            att["h3_seed"] = seeds.sent(seed, went)
        save(kind)

    for kind in kinds:
        line = ad_line(seg, kind)
        seconds = h3_duration(line, language)
        st = roan_job.read_json(work / f"{ep}_ad_{kind}_h3.json")
        if st.get("spec") != key or st.get("line") != line:
            st = {"schema": "nalu.roan_ad_voice.v1", "spec": key, "episode": ep, "kind": kind, "line": line,
                  "seconds": seconds, "resolution": resolution, "aspect": aspect, "audio_ref": audio_src,
                  "prompt": voice_prompt(line, language, seconds, gender, audio is not None), "attempts": []}
        states[kind] = st
        last = st["attempts"][-1] if st["attempts"] else None
        if last and last["status"] == "UNRESOLVED":
            last["status"] = "SUBMITTED"  # bought, outcome unknown last time: ask for it again, never POST
        if last is None or (last["status"] in ("FAILED", "SUBMIT_FAILED", "REJECTED")
                            and len(st["attempts"]) < VOICE_ATTEMPTS):
            submit(kind)
        if st["attempts"][-1]["status"] == "SUBMIT_FAILED" and len(st["attempts"]) < VOICE_ATTEMPTS:
            submit(kind)  # the one retry
    while True:
        pending = False
        for kind in kinds:
            st = states[kind]
            att = st["attempts"][-1]
            if att["status"] != "SUBMITTED":
                continue
            try:
                res = h3_poll(hv, att["task_id"], sleep=sleep)
            except Exception as exc:  # noqa: BLE001
                res = {"remote_status": "unknown", "error": f"QUERY:{str(exc)[:120]}"}
            att["cost"] = res.get("cost")
            if res.get("remote_status") == "completed" and res.get("urls"):
                clip = work / f"{ep}_ad_{kind}_h3_{att['n']}.mp4"
                try:
                    _download(hv, res["urls"][0], clip, sleep)
                except Exception as exc:  # noqa: BLE001 -- paid for and still there: fetch it next time
                    att.update(status="UNRESOLVED", error=f"AD_VOICE_DOWNLOAD_FAILED:{str(exc)[:80]}")
                    save(kind)
                    continue
                try:
                    chk = check_take(clip, st["line"], language, st["seconds"])
                except Exception as exc:  # noqa: BLE001
                    chk = {"ok": False, "retry": True, "reason": f"AD_VOICE_CHECK_FAILED:{str(exc)[:80]}"}
                att.update(clip=str(clip), check={k: v for k, v in chk.items() if k != "speech"},
                           speech=chk.get("speech"), status="ACCEPTED" if chk["ok"] else
                           ("REJECTED" if chk.get("retry") else "TOO_LONG"))
            elif res.get("remote_status") not in ("failed", "cancelled"):
                # no answer, still rendering at the limit, or done without a link: the clip may be paid for, so no second one is bought
                att.update(status="UNRESOLVED", error=str(res.get("error") or res.get("remote_status"))[:200])
                save(kind)
                continue
            else:
                att.update(status="FAILED", error=str(res.get("error") or res.get("remote_status"))[:200],
                           provider_code=res.get("provider_code"))
            ledger(runtime, {"job_id": job.get("job_id"), "episode": ep, "item": f"ad_{kind}_voice_h3",
                             "task_id": att.get("task_id"), "credits": att.get("cost"), "status": att["status"],
                             "seconds": st["seconds"], "resolution": resolution, "at": roan_job.now_iso()})
            if att["status"] in ("FAILED", "REJECTED") and len(st["attempts"]) < VOICE_ATTEMPTS:
                submit(kind)
                pending = True
            save(kind)
        if not pending:
            break
    for kind in kinds:
        st = states[kind]
        att = st["attempts"][-1]
        credits = round(sum(float(a.get("cost") or 0) for a in st["attempts"]), 2)
        info = {"attempts": len(st["attempts"]), "credits": credits, "audio_ref": st["audio_ref"],
                "seconds_requested": st["seconds"], "line": st["line"]}
        if att["status"] == "ACCEPTED":
            out[kind] = {**info, "clip": Path(att["clip"]), "speech": att.get("speech") or {}}
        elif att["status"] == "TOO_LONG":
            out[kind] = {**info, "fallback": "ad_line_too_long",
                         "speech_end": (att.get("speech") or {}).get("end")}
        else:
            out[kind] = {**info, "fallback": f"AD_VOICE_FAILED:{att.get('check', {}).get('reason') or att.get('error') or att['status']}"[:200]}
    return out


def _cue_units(text: str, zh: bool) -> list[tuple[int, int]]:
    """(start, end) of the countable units of ``text``: zh -- characters, a protected token (roan.life, 1092, 3.5)
    being one unit; else whitespace-separated words.  Spaces are never units."""
    import subtitle_tokens as _tok  # noqa: PLC0415 (engine runtime tools, on sys.path)
    if not zh:
        return [(m.start(), m.end()) for m in re.finditer(r"\S+", text)]
    out, pos = [], 0
    for tok in _tok.char_tokens(text):
        if not tok.isspace():
            out.append((pos, pos + len(tok)))
        pos += len(tok)
    return out


def subtitle_chunks(line: str, language: str) -> list[str]:
    """The line cut into cue texts of <= 14 CJK units / 7 words, verbatim (2026-12-05, ROAN canary: "roan.life" was
    burned as "roan. life").  Cuts only at clause marks (subtitle_tokens.clause_break_points: a Latin mark only before
    whitespace, never inside roan.life / www.x.com / 3.5 / e.g. / Mr.), then between units; every cue is a slice of
    the line, so the cues joined with the line's own spacing are the line."""
    import subtitle_tokens as _tok  # noqa: PLC0415
    zh = str(language or "zh").lower().startswith("zh")
    limit = 14 if zh else 7
    text = str(line or "")
    cuts = [0] + _tok.clause_break_points(text) + [len(text)]
    spans: list[tuple[int, int]] = []
    for a, b in zip(cuts, cuts[1:]):
        units = [(a + s, a + e) for s, e in _cue_units(text[a:b], zh)
                 if any(ch.isalnum() for ch in text[a + s:a + e])]
        if not units:
            if spans:  # punctuation-only remainder rides with the previous piece
                spans[-1] = (spans[-1][0], b)
            continue
        for k in range(0, len(units), limit):
            group = units[k:k + limit]
            spans.append((group[0][0], group[-1][1] if k + limit < len(units) else b))
    spans = [(s, e) for s, e in spans if text[s:e].strip()]
    merged: list[tuple[int, int]] = []
    for s, e in spans:  # short fragments ride with their neighbour
        if merged and len(re.sub(r"[\W_]", "", text[merged[-1][0]:e])) <= (limit if zh else limit * 6):
            merged[-1] = (merged[-1][0], e)
        else:
            merged.append((s, e))
    return [text[s:e].strip() for s, e in merged]


def subtitle_cues(line: str, language: str, speech: dict[str, Any], total: float) -> list[dict[str, Any]]:
    """The line word for word (:func:`subtitle_chunks`), each cue timed to the measured speech: ASR words give the
    char-weight -> time map, else linear over [start, end]."""
    merged = subtitle_chunks(line, language)

    def weight(t: str) -> int:
        return len(re.sub(r"[\W_]", "", t)) or 1

    total_w = sum(weight(c) for c in merged)
    s0, s1 = float(speech.get("start") or 0.0), float(speech.get("end") or 0.0)
    if s1 <= s0:
        s0, s1 = 0.3, max(0.8, total - 0.8)
    words = [w for w in speech.get("words") or [] if w.get("e", 0) > w.get("s", 0)]
    wsum = sum(weight(str(w["w"])) for w in words)

    def at(frac: float) -> float:
        if not words or not wsum:
            return s0 + (s1 - s0) * frac
        target, acc = frac * wsum, 0.0
        for w in words:
            wt = weight(str(w["w"]))
            if acc + wt >= target:
                return w["s"] + (w["e"] - w["s"]) * ((target - acc) / wt)
            acc += wt
        return words[-1]["e"]

    cues, acc = [], 0
    for i, c in enumerate(merged):
        a = at(acc / total_w)
        acc += weight(c)
        b = at(acc / total_w) if i < len(merged) - 1 else min(total, s1 + 0.35)
        cues.append({"text": c, "start": round(max(0.0, a - 0.05), 3), "end": round(max(a + 0.4, b), 3)})
    for x, y in zip(cues, cues[1:]):  # never overlapping
        x["end"] = min(x["end"], y["start"])
    return cues


def subtitle_layer(text: str, width: int, height: int, language: str, warnings: list[str]):
    """One cue as a full-frame RGBA layer: up to two lines in the card's headline slot (bold, white, shadowed)."""
    landscape = width > height
    cv = Canvas(width, height, landscape, language)
    left, right, top = (440.0, 930.0, 140.0) if landscape else (30.0, 510.0, 448.0)
    span = right - left
    zh = str(language or "zh").lower().startswith("zh")
    size = 34 if landscape else 40
    lines = [text]
    first = cv.prepare(text, "black", size, None, "subtitle")
    if first and cv.text_width(first[0], first[1]) > span * cv.s:
        # two rows split between units (never inside roan.life / 1092 / 3.5), each row a verbatim slice (2026-12-05)
        units = _cue_units(text, zh)
        if len(units) >= 2:
            cut = units[(len(units) + 1) // 2][0]
            lines = [text[:cut].rstrip(), text[cut:].lstrip()]
    preps = [cv.prepare(t, "black", size, span, "subtitle", min_ratio=0.7, ellipsis=False) for t in lines]
    preps = [p for p in preps if p]
    if not preps:
        warnings.append("AD_SUBTITLE_UNDRAWABLE")
        return None
    common = min(p[2] for p in preps)
    preps = [cv.prepare(t, "black", common, span, "subtitle", min_ratio=1.0, ellipsis=False) for t in lines]
    lh = common * 1.25
    y = top + (2 - len(preps)) * lh / 2
    for p in preps:
        if p:
            cv.put(p, cv.X(left), cv.baseline(y, lh, p[1]), (255, 255, 255, 255), shadow=(2, 10, 200))
            y += lh
    warnings.extend(cv.warnings)
    return cv.layer


def encode_voice_segment(card: dict[str, Any], clip: Path, cues: list[dict[str, Any]], out: Path,
                         media: dict[str, Any], audio: dict[str, Any], seconds: float, language: str,
                         warnings: list[str]) -> None:
    """The voice-over ad in the episode's settings: the H3 take in the card's photo box (cover-cropped, face kept),
    the card overlay and the timed subtitles over it; the take's voice with the episode BGM ducked under it."""
    ffmpeg, _ = _ffmpeg()
    w, h = media["width"], media["height"]
    x0, y0, x1, y1 = card["box"]
    bw, bh = (x1 - x0) // 2 * 2, (y1 - y0) // 2 * 2
    pngs = []
    ov = out.with_name(out.stem + "_overlay.png")
    card["overlay"].save(ov)
    pngs.append(ov)
    shown = []
    for i, c in enumerate(cues):
        layer = subtitle_layer(c["text"], w, h, language, warnings)
        if layer is None:
            continue
        pth = out.with_name(f"{out.stem}_sub{i}.png")
        layer.save(pth)
        pngs.append(pth)
        shown.append(c)
    inputs = ["-i", str(clip)]
    for pth in pngs:
        inputs += ["-loop", "1", "-t", f"{seconds:.3f}", "-i", str(pth)]
    fps = media["fps_text"]
    g = [f"color=c=0x0b0912:s={w}x{h}:r={fps}:d={seconds:.3f}[bg]",
         f"[0:v]fps={fps},scale={bw}:{bh}:force_original_aspect_ratio=increase,"
         f"crop={bw}:{bh}:(iw-{bw})/2:(ih-{bh})*0.2,setsar=1[vid]",
         f"[bg][vid]overlay={x0}:{y0}:shortest=1[b0]", "[b0][1:v]overlay=0:0[b1]"]
    last = "b1"
    for i, c in enumerate(shown):
        g.append(f"[{last}][{i + 2}:v]overlay=0:0:enable='between(t,{c['start']:.3f},{c['end']:.3f})'[s{i}]")
        last = f"s{i}"
    g.append(f"[{last}]format=yuv420p,setsar=1[v]")
    sr = media["sample_rate"]
    layout = "stereo" if media["channels"] >= 2 else "mono"
    fade = f"afade=t=in:st=0:d=0.05,afade=t=out:st={max(0.0, seconds - 0.35):.2f}:d=0.35"
    voice = f"[0:a]aresample={sr},aformat=sample_fmts=fltp:channel_layouts={layout},apad,atrim=0:{seconds:.3f}[vo]"
    n = 1 + len(pngs)
    if audio.get("source") == "bgm_stem":
        inputs += ["-ss", f"{audio['start']:.3f}", "-t", f"{seconds:.3f}", "-i", str(audio["path"])]
        g += [voice, f"[{n}:a]aresample={sr},aformat=sample_fmts=fltp:channel_layouts={layout},"
                     f"volume={VOICE_BGM_DUCK},apad,atrim=0:{seconds:.3f}[bm]",
              f"[vo][bm]amix=inputs=2:duration=first:normalize=0,{fade}[a]"]
    else:
        g += [voice.replace("[vo]", f",{fade}[a]")]
    run = subprocess.run([ffmpeg, "-v", "error", "-y", *inputs, "-filter_complex", ";".join(g), "-map", "[v]",
                          "-map", "[a]", "-t", f"{seconds:.3f}", "-c:v", "libx264", "-preset", "medium", "-crf",
                          "18", "-pix_fmt", "yuv420p", "-r", fps, "-c:a", "aac", "-b:a", "192k", "-ar", str(sr),
                          "-ac", str(media["channels"]), "-movflags", "+faststart", str(out)],
                         capture_output=True, text=True, timeout=1200)
    if run.returncode != 0 or not out.is_file():
        raise RuntimeError(f"AD_VOICE_SEGMENT_ENCODE_FAILED:{run.stderr[-300:]}")


# ------------------------------------------------------------------------------------------------ job glue
def ad_segment(job: dict[str, Any], ep: str) -> dict[str, Any] | None:
    """This episode's ROAN ad entry ({placements, mid_at, host_name, room_code, sku}) or None (no ads)."""
    if os.environ.get("NALU_ROAN_AD", "1") == "0":
        return None
    ad = job.get("ad")
    if not isinstance(ad, dict):
        return None
    placements = [p for p in (ad.get("placements") or []) if p in ("mid", "end")]
    seg = (ad.get("segments_by_episode") or {}).get(ep) if isinstance(ad.get("segments_by_episode"), dict) else None
    if not placements or not isinstance(seg, dict) or not re.fullmatch(r"[A-Za-z0-9_-]{1,20}",
                                                                       str(seg.get("room_code") or "")):
        return None
    try:
        mid_at = float(ad.get("mid_at", DEFAULT_MID_AT))
    except (TypeError, ValueError):
        mid_at = DEFAULT_MID_AT
    host = re.sub(r"[\x00-\x1f]+", " ", str(ad.get("host_name") or "")).strip()[:40]
    out = {"placements": sorted(set(placements)), "mid_at": min(max(mid_at, 0.1), 0.9), "host_name": host,
           "room_code": str(seg["room_code"]), "sku": seg.get("sku") if isinstance(seg.get("sku"), dict) else None}
    try:
        version = int(ad.get("ad_version") or 0)
    except (TypeError, ValueError):
        version = 0
    if version >= 2 and isinstance(seg.get("lines"), dict):  # SD-AD-4 (only when sent: older orders keep their hash)
        lines = {k: re.sub(r"[\x00-\x1f]+", " ", seg["lines"][k]).strip()[:400]
                 for k in ("mid", "end") if isinstance(seg["lines"].get(k), str) and seg["lines"][k].strip()}
        out.update(ad_version=version, lines=lines)
    sbp = seg.get("sku_by_placement")
    if isinstance(sbp, dict):  # SD-AD-5 (only when sent: an SD-AD-3 order keeps its spec hash)
        out["sku_by_placement"] = {k: (sbp[k] if isinstance(sbp[k], dict) else None) if k in sbp else out["sku"]
                                   for k in ("mid", "end")}
    return out


def placement_sku(seg: dict[str, Any], kind: str) -> dict[str, Any] | None:
    """SD-AD-5: the product of this ad (``mid`` / ``end``): ``sku_by_placement[kind]`` when the order sends it
    (null = no product card), else the episode's ``sku``."""
    sbp = seg.get("sku_by_placement")
    if isinstance(sbp, dict) and kind in sbp:
        return sbp[kind] if isinstance(sbp[kind], dict) else None
    return seg.get("sku") if isinstance(seg.get("sku"), dict) else None


def host_photo(job: dict[str, Any]) -> Path | None:
    """The is_host cast member's own photo (order 1); never anyone else."""
    hosts = [c for c in job.get("cast_files") or [] if isinstance(c, dict) and c.get("is_host")]
    hosts.sort(key=lambda c: int(c.get("order") or 99))
    for c in hosts:
        p = Path(str(c.get("file") or ""))
        if p.is_file():
            return p
    return None


def sku_image(runtime: Path, job: dict[str, Any], sku: dict[str, Any] | None, warnings: list[str],
              opener: Any = None) -> Path | None:
    """The sku image (downloaded once, sha256-checked) or None (the card then shows the name only)."""
    img = (sku or {}).get("image")
    if not isinstance(img, dict):
        return None
    sha = str(img.get("sha256") or "").lower()
    ext = re.sub(r"[^a-z0-9]", "", str(img.get("ext") or "jpg").lower())[:5] or "jpg"
    if not re.fullmatch(r"[0-9a-f]{64}", sha):
        warnings.append("AD_SKU_IMAGE_BAD_SHA")
        return None
    import roan_job  # noqa: PLC0415
    folder = Path(runtime) / "sources" / roan_job.slug(job.get("title") or "") / "ad"
    dst = folder / f"sku_{sha[:16]}.{ext}"
    if dst.is_file() and _sha(dst) == sha:
        return dst
    try:
        data = roan_job.fetch(roan_job._https(img.get("url")), MAX_SKU_BYTES, opener)
    except Exception as exc:  # noqa: BLE001
        warnings.append(f"AD_SKU_IMAGE_DOWNLOAD_FAILED:{str(exc)[:80]}")
        return None
    if hashlib.sha256(data).hexdigest() != sha:
        warnings.append("AD_SKU_IMAGE_SHA256_MISMATCH")
        return None
    folder.mkdir(parents=True, exist_ok=True)
    dst.write_bytes(data)
    return dst


def spec_hash(seg: dict[str, Any], extra: dict[str, Any]) -> str:
    raw = json.dumps({"seg": seg, **extra, "schema": SCHEMA}, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


def quote_id(job: dict[str, Any]) -> str | None:
    """The order's quote_id (payload.quote_id, SD-END-CTA-1) when well-formed, else None (the link omits it)."""
    q = str(job.get("quote_id") or "").strip()
    return q if QUOTE_RE.fullmatch(q) else None


def _spec(job: dict[str, Any], ep: str, seg: dict[str, Any]) -> tuple[str, int, bool, str, str]:
    import roan_job  # noqa: PLC0415
    n = roan_job.ep_number(ep)
    last = n >= int(job.get("episodes") or 0)
    title = str(job.get("display_title") or job.get("title") or "")
    language = str(job.get("language") or "zh")
    extra = {"title": title, "last": last, "language": language, "n": n}
    if "end" in seg.get("placements", []):  # SD-END-CTA-1: a new card for the end ad (the H3 takes are kept)
        extra["cta"] = {"v": CTA_VERSION, "url": cta_url(seg["room_code"], quote_id(job), n)}
    return spec_hash(seg, extra), n, last, title, language


def voice_key(job: dict[str, Any], ep: str, seg: dict[str, Any]) -> str:
    """The SD-AD-4 take key: the ad spec without the end card's CTA, so a card change never re-buys a take."""
    import roan_job  # noqa: PLC0415
    n = roan_job.ep_number(ep)
    return spec_hash(seg, {"title": str(job.get("display_title") or job.get("title") or ""),
                           "last": n >= int(job.get("episodes") or 0), "language": str(job.get("language") or "zh"),
                           "n": n})


def qr_check(still: Any, box: list[int] | None) -> str | None:
    """The text OpenCV decodes from the QR on a rendered frame (the classic detector, then the ArUco-based one; None:
    nothing decoded / no OpenCV on this host)."""
    try:
        import cv2  # noqa: PLC0415
        import numpy as np  # noqa: PLC0415
        img = np.array(still.convert("RGB"))[:, :, ::-1]
        if box:
            m = max(8, (box[2] - box[0]) // 8)
            img = img[max(0, box[1] - m):box[3] + m, max(0, box[0] - m):box[2] + m]
        img = np.ascontiguousarray(img)
        for make in (cv2.QRCodeDetector, getattr(cv2, "QRCodeDetectorAruco", None)):
            text = make().detectAndDecode(img)[0] if make else ""
            if text:
                return text
        return None
    except Exception:  # noqa: BLE001
        return None


def _reuse(prev: dict[str, Any], source_sha: str, key: str) -> dict[str, Any] | None:
    """The previous record when it is for this cut and this ad spec and final (APPLIED with its file intact, or
    FAILED ATTEMPTS times); None = render."""
    if prev.get("source_sha256") != source_sha or prev.get("spec") != key:
        return None
    out = Path(str(prev.get("out") or ""))
    if prev.get("status") == "APPLIED" and out.is_file() and out.stat().st_size == prev.get("out_bytes") \
            and int(out.stat().st_mtime) == prev.get("out_mtime"):
        return {**prev, "cached": True}
    if prev.get("status") == "FAILED" and int(prev.get("attempts") or 1) >= ATTEMPTS:
        return {**prev, "cached": True}
    return None


def cached(cp: Any, job: dict[str, Any], ep: str, cut: Path) -> dict[str, Any] | None:
    """The final record of this cut's ads without rendering (no Pillow needed); None = render (or no ad)."""
    import roan_job  # noqa: PLC0415
    try:
        seg = ad_segment(job, ep)
        if seg is None:
            return None
        engine, _runtime = cp.roots()
        prev = roan_job.read_json(roan_job._assembly(engine, ep) / f"{ep}_roan_ad" / RECORD.format(ep=ep))
        return _reuse(prev, _sha(cut), _spec(job, ep, seg)[0]) if prev else None
    except Exception:  # noqa: BLE001
        return None


def render(cp: Any, job: dict[str, Any], ep: str, cut: Path, *, opener: Any = None, h3: Any = None,
           sleep: Callable | None = None) -> dict[str, Any]:
    """Render and splice this episode's ads; the record (also ``<assembly>/<EP>_roan_ad/<EP>_ROAN_AD.json``).

    status APPLIED (``out``, ``ad_seconds``, ``drama_seconds``), CACHED (the same as last time), SKIPPED (no ad for
    this episode) or FAILED (``error``; deliver the cut without ads).  Never raises."""
    import roan_job  # noqa: PLC0415
    engine, runtime = cp.roots()
    asm = roan_job._assembly(engine, ep)
    work = asm / f"{ep}_roan_ad"
    rec_path = work / RECORD.format(ep=ep)
    rec: dict[str, Any] = {"schema": SCHEMA, "episode": ep, "job_id": job.get("job_id"), "cut": str(cut),
                           "warnings": []}
    seg = ad_segment(job, ep)
    if seg is None:
        return {**rec, "status": "SKIPPED", "reason": "NO_AD_FOR_EPISODE"}
    try:
        source_sha = _sha(cut)
        key, n, last, title, language = _spec(job, ep, seg)
        prev = roan_job.read_json(rec_path)
        done = _reuse(prev, source_sha, key)
        if done is not None:
            return done
        attempts = int(prev.get("attempts") or 0) + 1 if prev.get("status") == "FAILED" and \
            prev.get("source_sha256") == source_sha and prev.get("spec") == key else 1
        rec.update(source_sha256=source_sha, spec=key, attempts=attempts, placements=seg["placements"],
                   last_episode=last, room_code=seg["room_code"], host_name=seg["host_name"])
        work.mkdir(parents=True, exist_ok=True)
        photo = host_photo(job)
        if photo is None:
            raise RuntimeError("AD_NO_HOST_PHOTO")
        media = probe(cut)
        if not media["width"] or not media["height"] or media["duration"] < 10:
            raise RuntimeError("AD_CUT_UNREADABLE")
        ffmpeg, _ = _ffmpeg()
        card_start = media["duration"]
        if roan_job._looks_like_card(ffmpeg, cut, max(0.0, media["duration"] - 1.5), media["width"], media["height"]):
            card_start = roan_job._card_start(ffmpeg, cut, roan_job._probe(cut, stream=True)[2], media["fps"])
        else:
            rec["warnings"].append("AD_END_CARD_NOT_FOUND")
        story_end = card_start
        rec.update(drama_seconds=round(media["duration"], 3), story_end=round(story_end, 3))
        stem = asm / f"{ep}_bgm_stem_timeline.wav"
        mid_plan = end_plan = None
        card_png = None
        if "mid" in seg["placements"]:
            speech, speech_src = speech_windows(asm, ep)
            if not speech:
                rec["warnings"].append("AD_MID_NO_SPEECH_WINDOWS")
            target = seg["mid_at"] * story_end
            cuts = merge_cuts(unit_cuts(asm, ep), scene_cuts(cut, max(0.0, target - 20), min(story_end, target + 20)))
            at, how = choose_mid(target, story_end, cuts, speech, media["fps"])
            rec["mid"] = {"target": round(target, 3), "at": at, "snap": how, "speech_source": speech_src,
                          "cuts_considered": len(cuts)}
            mid_plan = at
        texts_by_kind = {}
        voiced: dict[str, dict[str, Any]] = {}
        if any(ad_line(seg, k) for k in seg["placements"]):  # SD-AD-4: the host speaks the line (H3)
            try:
                voiced = voice_ads(cp, job, ep, seg, work, voice_key(job, ep, seg), rec, hv=h3, sleep=sleep)
            except Exception as exc:  # noqa: BLE001 -- static cards instead
                voiced = {k: {"fallback": f"AD_VOICE_FAILED:{type(exc).__name__}:{str(exc)[:80]}"}
                          for k in seg["placements"] if ad_line(seg, k)}
            rec["ad_credits"] = round(sum(float(v.get("credits") or 0) for v in voiced.values()), 2)
        seg_seconds: dict[str, float] = {}
        for kind in [k for k in ("mid", "end") if k in seg["placements"]]:
            sku = placement_sku(seg, kind)  # SD-AD-5: each ad its own product
            sku_path = sku_image(runtime, job, sku, rec["warnings"], opener) if sku else None
            sku_name = re.sub(r"[\x00-\x1f]+", " ", str((sku or {}).get("name") or "")).strip()[:60]
            v = voiced.get(kind) or {}
            seconds = None
            if v.get("clip"):
                took = probe(v["clip"])["duration"]
                seconds = round(round(min(took, v["seconds_requested"] + 0.7) * media["fps"]) / media["fps"], 4)
            elif v.get("fallback"):
                rec["warnings"].append("ad_line_too_long" if v["fallback"] == "ad_line_too_long"
                                       else f"AD_VOICE_FALLBACK:{kind}:{v['fallback']}"[:160])
            texts = copy_for(language, kind, n, last, title, seg["host_name"], seg["room_code"], sku_name,
                             seconds=seconds)
            if seconds:  # the subtitles take the headline slot
                texts.update(hl1="", hl2="")
            progress = (mid_plan / story_end) if kind == "mid" else 0.96
            qr_url = cta_url(seg["room_code"], quote_id(job), n) if kind == "end" else None
            card = render_card(texts, photo, sku_path, media["width"], media["height"], kind=kind,
                               language=language, progress=progress, qr_url=qr_url)
            card["still"].save(work / f"{ep}_ad_{kind}.png")
            if kind == "end":  # SD-END-CTA-1: the code must read back as the link
                qr = card.get("qr") or {}
                decoded = qr_check(card["still"], qr.get("box")) if qr else None
                rec["cta"] = {"text": texts.get("cta"), "link": texts.get("link"), "url": qr_url,
                              "quote_id": quote_id(job), "qr": qr or None, "decoded": decoded}
                if not qr:
                    rec["warnings"].append("AD_CTA_NO_QR")
                elif decoded is not None and decoded != qr_url:
                    rec["warnings"].append("AD_CTA_QR_MISMATCH")
            rec["warnings"] += card["warnings"]
            texts_by_kind[kind] = {"texts": texts, "lines": card["lines"]}
            near = mid_plan if kind == "mid" else story_end
            audio: dict[str, Any] = {"source": "silence"}
            if stem.is_file():
                start = bgm_window(stem, near, media["duration"])
                if start is not None:
                    audio = {"source": "bgm_stem", "path": stem, "start": start}
            if audio["source"] == "silence" and story_end < media["duration"] - 1.0 and media["audio"]:
                level = _rms(_pcm(cut, story_end + 0.1, media["duration"] - story_end - 0.2))
                if level > 0.003:
                    audio = {"source": "card_audio", "path": cut, "start": story_end + 0.1,
                             "seconds": max(1.0, media["duration"] - story_end - 0.2), "gain": 0.8}
            if audio["source"] == "silence":
                rec["warnings"].append(f"AD_{kind.upper()}_NO_BGM:silence")
            seg_file = work / f"{ep}_ad_{kind}.mp4"
            voice_info: dict[str, Any] | None = None
            if seconds:
                cues = subtitle_cues(v["line"], language, v.get("speech") or {}, seconds)
                encode_voice_segment(card, v["clip"], cues, seg_file, media, audio, seconds, language,
                                     rec["warnings"])
                voice_info = {"status": "VOICE_OVER", "line": v["line"], "seconds": seconds, "take": str(v["clip"]),
                              "speech": {k: (v.get("speech") or {}).get(k) for k in ("start", "end", "recall",
                                                                                     "method", "transcript")},
                              "cues": cues, "credits": v.get("credits"), "attempts": v.get("attempts"),
                              "audio_ref": v.get("audio_ref")}
            else:
                encode_segment(card, seg_file, media, audio)
                if v:
                    voice_info = {"status": "STATIC_FALLBACK", "reason": v.get("fallback"),
                                  "credits": v.get("credits"), "attempts": v.get("attempts"),
                                  "speech_end": v.get("speech_end")}
            seg_seconds[kind] = probe(seg_file)["duration"] if seconds else AD_SECONDS
            rec[kind] = {**(rec.get(kind) or {}), "segment": str(seg_file), "still": str(work / f"{ep}_ad_{kind}.png"),
                         "sku": sku_name or None, "seconds": round(seg_seconds[kind], 3),
                         "audio": {k: (str(v) if isinstance(v, Path) else v) for k, v in audio.items()}}
            if voice_info:
                rec[kind]["voice"] = voice_info
            if kind == "end":
                end_plan = seg_file
        rec["copy"] = texts_by_kind
        if last and "end" in seg["placements"] and story_end < media["duration"]:
            card_png = last_card(cp, job, ep, work, media, rec)
        out = work / f"{ep}_final_9x16_roan_ad.mp4"
        splice(cut, out, media, mid=(mid_plan, work / f"{ep}_ad_mid.mp4") if mid_plan is not None else None,
               end=end_plan, card_png=card_png, card_start=story_end)
        got = probe(out)
        ad_seconds = round(sum(seg_seconds.values()), 3)
        if abs(got["duration"] - (media["duration"] + ad_seconds)) > 0.35:
            raise RuntimeError(f"AD_DURATION_MISMATCH:{media['duration']:.2f}+{ad_seconds:.2f}->{got['duration']:.2f}")
        rec.update(status="APPLIED", out=str(out), out_sha256=_sha(out), out_bytes=out.stat().st_size,
                   out_mtime=int(out.stat().st_mtime), seconds=round(got["duration"], 3),
                   ad_seconds=ad_seconds, at=roan_job.now_iso())
        return rec
    except (Exception, SystemExit) as exc:  # noqa: BLE001 -- the episode is delivered without ads
        rec.update(status="FAILED", error=f"{type(exc).__name__}:{str(exc)[:300]}", at=roan_job.now_iso())
        return rec
    finally:
        try:
            if rec.get("status") in ("APPLIED", "FAILED") and not rec.get("cached"):
                work.mkdir(parents=True, exist_ok=True)
                roan_job.write_json(rec_path, rec)
        except OSError:
            pass


def last_card(cp: Any, job: dict[str, Any], ep: str, work: Path, media: dict[str, Any],
              rec: dict[str, Any]) -> Path | None:
    """The last episode's 3 s card redrawn with 全剧完 / THE END (title + episode line kept); None keeps the card."""
    try:
        import make_endcard  # noqa: PLC0415
        import roan_job  # noqa: PLC0415
        engine, runtime = cp.roots()
        asm = roan_job._assembly(engine, ep)
        language = str(job.get("language") or "zh")
        lang = "en" if not language.lower().startswith(("zh", "ja", "ko", "es")) else language.lower()[:2]
        title = str(job.get("display_title") or job.get("title") or "")
        subtitle = ""
        for name in (f"{ep}_endcard_3s_9x16.json", f"{ep}_endcard_3s_16x9.json"):
            side = roan_job.read_json(asm / name)
            if side.get("subtitle"):
                subtitle = str(side["subtitle"])
                break
        if not subtitle:
            import nalu_opening_title as opening  # noqa: PLC0415
            _s, subtitle = opening.title_lines(opening.load_brief(Path(runtime), ep), ep, lang)
        tagline = {"zh": "全剧完", "ja": "完", "ko": "완결", "es": "FIN"}.get(lang, "THE END")
        png = work / f"{ep}_endcard_last.png"
        report: dict[str, Any] = {}
        make_endcard.render_png(title, subtitle, lang, make_endcard.resolve_font(lang), png,
                                aspect="16:9" if media["width"] > media["height"] else "9:16", report=report,
                                tagline=tagline, size=(media["width"], media["height"]))
        rec["last_card"] = {"png": str(png), "tagline": tagline, "lines": report.get("lines")}
        rec["warnings"] += report.get("warnings") or []
        return png
    except (Exception, SystemExit) as exc:  # noqa: BLE001
        rec["warnings"].append(f"AD_LAST_CARD_NOT_REDRAWN:{type(exc).__name__}:{str(exc)[:120]}")
        return None
