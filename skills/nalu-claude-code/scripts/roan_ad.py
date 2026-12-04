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
「打开 roan.life，输入房间号 <room_code>」 line.  No buttons, no "click".  A landscape (16:9) job gets the same blocks
side by side.  The photo zooms in slowly (sub-pixel, 1.00 -> 1.035); everything else is still.

Audio: no voice; the episode's BGM (``<EP>_bgm_stem_timeline.wav``, nearest window with music) ducked under the ad,
else the end card's own audio, else silence.  The episode is re-encoded once with its own codec settings (H.264
yuv420p, its fps / size, AAC at its sample rate).

Fonts: Noto Sans SC 900 / 700 / 400 and Space Grotesk 700, bundled in ``assets/fonts/ad`` (+ the poster Noto Sans SC
Bold) and sha256-pinned; every string is glyph-checked (text_glyphs.choose): a missing glyph switches font, a string
nothing can draw is dropped -- never tofu.

Never raises into delivery: any failure returns status FAILED (the cut is delivered without ads, ad_seconds 0).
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
from typing import Any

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
             sku_name: str) -> dict[str, str]:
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
    out.update(url="roan.life", room=room_code, sku=sku_name or "")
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
                language: str, progress: float) -> dict[str, Any]:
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
        py = g["prod_y"]
        cv.rrect((cv.X(left), cv.Y(py), cv.X(right), cv.Y(py + 108)), cv.P(16), (255, 255, 255, 255))
        ix = left + 12
        text_x = ix
        if sku_image is not None:
            cv.rrect((cv.X(ix), cv.Y(py + 12), cv.X(ix + 84), cv.Y(py + 96)), cv.P(10), (246, 242, 248, 255))
            try:
                im = _open_image(sku_image)
                side = cv.P(84 * 0.9)
                im.thumbnail((side, side), Image.LANCZOS)
                layer = cv.blank()
                layer.paste(im, (cv.X(ix + 42) - im.width // 2, cv.Y(py + 54) - im.height // 2), im)
                cv.comp(layer)
            except Exception as exc:  # noqa: BLE001 -- the card keeps its name line
                cv.warnings.append(f"AD_SKU_IMAGE_UNREADABLE:{type(exc).__name__}")
            text_x = ix + 84 + 16
        tw = right - 12 - text_x
        pt = cv.prepare(texts["sku"], "bold", 24, tw, "sku_name", min_ratio=0.75)
        pp = cv.prepare(texts["sku_sub"], "regular", 17, tw, "sku_sub", min_ratio=0.8)
        block = 24 * 1.5 + 4 + 17 * 1.5
        top = py + (108 - block) / 2
        if pt:
            cv.put(pt, cv.X(text_x), cv.baseline(top, 24 * 1.5, pt[1]), (27, 21, 48, 255))
        if pp:
            cv.put(pp, cv.X(text_x), cv.baseline(top + 24 * 1.5 + 4, 17 * 1.5, pp[1]), (107, 98, 144, 255))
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
            "lines": cv.drawn}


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


def _spec(job: dict[str, Any], ep: str, seg: dict[str, Any]) -> tuple[str, int, bool, str, str]:
    import roan_job  # noqa: PLC0415
    n = roan_job.ep_number(ep)
    last = n >= int(job.get("episodes") or 0)
    title = str(job.get("display_title") or job.get("title") or "")
    language = str(job.get("language") or "zh")
    return spec_hash(seg, {"title": title, "last": last, "language": language, "n": n}), n, last, title, language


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


def render(cp: Any, job: dict[str, Any], ep: str, cut: Path, *, opener: Any = None) -> dict[str, Any]:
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
        for kind in [k for k in ("mid", "end") if k in seg["placements"]]:
            sku = placement_sku(seg, kind)  # SD-AD-5: each ad its own product
            sku_path = sku_image(runtime, job, sku, rec["warnings"], opener) if sku else None
            sku_name = re.sub(r"[\x00-\x1f]+", " ", str((sku or {}).get("name") or "")).strip()[:60]
            texts = copy_for(language, kind, n, last, title, seg["host_name"], seg["room_code"], sku_name)
            progress = (mid_plan / story_end) if kind == "mid" else 0.96
            card = render_card(texts, photo, sku_path, media["width"], media["height"], kind=kind,
                               language=language, progress=progress)
            card["still"].save(work / f"{ep}_ad_{kind}.png")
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
            encode_segment(card, seg_file, media, audio)
            rec[kind] = {**(rec.get(kind) or {}), "segment": str(seg_file), "still": str(work / f"{ep}_ad_{kind}.png"),
                         "sku": sku_name or None,
                         "audio": {k: (str(v) if isinstance(v, Path) else v) for k, v in audio.items()}}
            if kind == "end":
                end_plan = seg_file
        rec["copy"] = texts_by_kind
        if last and "end" in seg["placements"] and story_end < media["duration"]:
            card_png = last_card(cp, job, ep, work, media, rec)
        out = work / f"{ep}_final_9x16_roan_ad.mp4"
        splice(cut, out, media, mid=(mid_plan, work / f"{ep}_ad_mid.mp4") if mid_plan is not None else None,
               end=end_plan, card_png=card_png, card_start=story_end)
        got = probe(out)
        ad_seconds = AD_SECONDS * len(seg["placements"])
        if abs(got["duration"] - (media["duration"] + ad_seconds)) > 0.35:
            raise RuntimeError(f"AD_DURATION_MISMATCH:{media['duration']:.2f}+{ad_seconds:.0f}->{got['duration']:.2f}")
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
        lang = "en" if not language.lower().startswith(("zh", "ja", "ko")) else language.lower()[:2]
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
        tagline = {"zh": "全剧完", "ja": "完", "ko": "완결"}.get(lang, "THE END")
        png = work / f"{ep}_endcard_last.png"
        report: dict[str, Any] = {}
        make_endcard.render_png(title, subtitle, lang, make_endcard.resolve_font(lang), png,
                                aspect="16:9" if media["width"] > media["height"] else "9:16", report=report,
                                tagline=tagline)
        rec["last_card"] = {"png": str(png), "tagline": tagline, "lines": report.get("lines")}
        rec["warnings"] += report.get("warnings") or []
        return png
    except (Exception, SystemExit) as exc:  # noqa: BLE001
        rec["warnings"].append(f"AD_LAST_CARD_NOT_REDRAWN:{type(exc).__name__}:{str(exc)[:120]}")
        return None
