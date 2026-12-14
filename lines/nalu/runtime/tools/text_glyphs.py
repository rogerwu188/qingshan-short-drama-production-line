"""Glyph coverage for every string the engine draws into a picture (SD-BUG-1, 2026-12-03).

ROAN job_21be8248 (language=en) drew its Chinese series title 守夜人老高 with the Latin end-card font: six tofu boxes
on the end card and on the opening title.  Every text renderer (end card, opening title, burned-in subtitles, tail-ad
card) now asks this module which font to use for each string:

* ``font_chain(language, preferred)`` -- the preferred / language font first, then every host CJK face that exists
  (Noto Sans CJK collection / region OTFs -- setup_host.sh installs fonts-noto-cjk or downloads NotoSansCJKsc into
  ~/.local/share/fonts and refuses to finish without one; they carry Latin, Han, kana and Hangul), the macOS faces,
  the bundled Noto Sans SC (GB2312) poster face, and finally whatever ``fc-list :charset=`` finds for the missing
  characters.
* ``choose(text, language, preferred)`` -- the first font of the chain that has a real glyph for every character.
  When none does, missing symbols / emoji (not letters or digits) are stripped; when letters are still missing the
  string is DROPPED (``text`` None) -- never tofu.  Every switch / strip / drop is returned as a warning; nothing here
  blocks or raises.

The coverage test is Pillow's: a character is covered when its rendered mask differs from the font's .notdef mask
(the same test tools/series_poster.py uses for poster titles).
"""
from __future__ import annotations

import os
import subprocess
import unicodedata
from pathlib import Path
from typing import Any, Iterable

ENGINE = Path(__file__).resolve().parents[4]
BUNDLED_CJK = ENGINE / "assets" / "fonts" / "poster" / "NotoSansSC-Bold-GB2312.ttf"

LANGUAGE_ENV = {"zh": ("QINGSHAN_CJK_FONT", "NALU_CJK_FONT"), "en": ("QINGSHAN_LATIN_FONT", "NALU_LATIN_FONT"),
                "ja": ("QINGSHAN_JA_FONT", "NALU_JA_FONT"), "ko": ("QINGSHAN_KO_FONT", "NALU_KO_FONT"),
                "es": ("QINGSHAN_LATIN_FONT", "NALU_LATIN_FONT")}
#: full-coverage faces (Latin + Han + kana + Hangul) first, then CJK faces with narrower coverage
HOST_CJK = (
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/google-noto-cjk/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJKsc-Regular.otf",
    "~/.local/share/fonts/NotoSansCJKsc-Regular.otf",
    "/usr/share/fonts/opentype/noto/NotoSansCJKjp-Regular.otf",
    "/usr/share/fonts/opentype/noto/NotoSansCJKkr-Regular.otf",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    "/usr/share/fonts/truetype/nanum/NanumGothic.ttf",
    "/Library/Fonts/Arial Unicode.ttf",
    "/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
    "/System/Library/Fonts/ヒラギノ角ゴシック W6.ttc",
    "/System/Library/Fonts/Hiragino Sans GB.ttc",
    "/System/Library/Fonts/PingFang.ttc",
    "/System/Library/Fonts/STHeiti Medium.ttc",
    "/System/Library/Fonts/AppleSDGothicNeo.ttc",
)
_LANGUAGE_FIRST = {
    "ja": ("/usr/share/fonts/opentype/noto/NotoSansCJKjp-Regular.otf",
           "/usr/share/fonts/noto-cjk/NotoSansCJKjp-Regular.otf"),
    "ko": ("/usr/share/fonts/opentype/noto/NotoSansCJKkr-Regular.otf",
           "/usr/share/fonts/noto-cjk/NotoSansCJKkr-Regular.otf"),
}

_MASKS: dict[str, Any] = {}
_COVER: dict[tuple[str, str], bool] = {}


def lang_code(language: str | None) -> str:
    code = str(language or "zh").strip().lower().replace("_", "-").split("-")[0]
    return code if code in LANGUAGE_ENV else "zh"


def _existing(paths: Iterable[str | os.PathLike[str] | None]) -> list[str]:
    out: list[str] = []
    for p in paths:
        if not p:
            continue
        path = Path(str(p)).expanduser()
        try:
            if path.is_file() and str(path) not in out:
                out.append(str(path))
        except OSError:
            continue
    return out


def font_chain(language: str | None = None, preferred: str | os.PathLike[str] | None = None) -> list[str]:
    """Existing font files in fallback order (``fc-list`` matches are added per string by :func:`choose`)."""
    code = lang_code(language)
    env = [os.environ.get(name, "") for name in LANGUAGE_ENV[code]]
    env_cjk = [os.environ.get(name, "") for name in LANGUAGE_ENV["zh"]]
    return _existing([preferred, *env, *_LANGUAGE_FIRST.get(code, ()), *env_cjk, *HOST_CJK, BUNDLED_CJK])


def _skip(ch: str) -> bool:
    """Characters that need no glyph: whitespace, controls, zero-width / format marks, combining marks."""
    return ch.isspace() or unicodedata.category(ch) in ("Cc", "Cf", "Mn", "Me", "Zs", "Zl", "Zp")


def missing_chars(font_file: str, text: str) -> list[str]:
    """The characters of ``text`` the font has no real glyph for (every char when the font cannot be read)."""
    chars = [ch for ch in dict.fromkeys(text or "") if not _skip(ch)]
    if not chars:
        return []
    try:
        from PIL import ImageFont  # noqa: PLC0415
        if font_file not in _MASKS:
            font = ImageFont.truetype(font_file, 48)
            notdef = font.getmask(chr(0x10FFFD))
            _MASKS[font_file] = (font, (bytes(notdef), notdef.size))
        font, blank = _MASKS[font_file]
    except Exception:  # noqa: BLE001 -- an unreadable font covers nothing
        return chars
    out = []
    for ch in chars:
        key = (font_file, ch)
        if key not in _COVER:
            try:
                mask = font.getmask(ch)
                _COVER[key] = (bytes(mask), mask.size) != blank and mask.getbbox() is not None
            except Exception:  # noqa: BLE001
                _COVER[key] = False
        if not _COVER[key]:
            out.append(ch)
    return out


def covers(font_file: str, text: str) -> bool:
    return not missing_chars(font_file, text)


def _fc_list(chars: Iterable[str]) -> list[str]:
    """Fonts fontconfig says carry every char (Linux hosts; [] when fc-list is absent)."""
    charset = " ".join(f"{ord(ch):x}" for ch in chars)
    if not charset:
        return []
    try:
        run = subprocess.run(["fc-list", f":charset={charset}", "file"], capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return []
    files = sorted({line.split(":")[0].strip() for line in run.stdout.splitlines() if line.strip()})
    return [f for f in files if f.lower().endswith((".ttf", ".otf", ".ttc"))][:8]


def _symbolic(ch: str) -> bool:
    """Missing characters that may be stripped instead of dropping the string (emoji, dingbats, symbols)."""
    return unicodedata.category(ch)[0] not in ("L", "N")


def choose(text: str, language: str | None = None, preferred: str | os.PathLike[str] | None = None,
           *, chain: list[str] | None = None, what: str = "text") -> dict[str, Any]:
    """{"text": str|None, "font": path|None, "warnings": [...], "switched": bool, "missing": [...]}.

    ``text`` is what to draw (None = drop the string); ``font`` the file to draw it with.  Never raises."""
    text = str(text or "")
    fonts = list(chain) if chain is not None else font_chain(language, preferred)
    first = str(Path(str(preferred)).expanduser()) if preferred else (fonts[0] if fonts else None)
    result: dict[str, Any] = {"text": text, "font": first, "warnings": [], "switched": False, "missing": []}
    if not text.strip():
        return result
    for font in fonts:
        if covers(font, text):
            if first and font != first:
                result["switched"] = True
                result["warnings"].append(f"GLYPH_FALLBACK_FONT:{what}:{Path(first).name}->{Path(font).name}:"
                                          f"{''.join(missing_chars(first, text))[:20]}")
            result["font"] = font
            return result
    base = fonts[0] if fonts else None
    missing = missing_chars(base, text) if base else [ch for ch in text if not _skip(ch)]
    for font in _fc_list(missing):
        if covers(font, text):
            result.update(font=font, switched=True)
            result["warnings"].append(f"GLYPH_FALLBACK_FONT:{what}:fc-list:{Path(font).name}")
            return result
    # nothing covers every character: strip missing symbols, else drop the string
    best = min(fonts, key=lambda f: len(missing_chars(f, text))) if fonts else None
    lacking = set(missing_chars(best, text)) if best else set(missing)
    result["missing"] = sorted(lacking)
    if best and all(_symbolic(ch) for ch in lacking):
        stripped = " ".join("".join(ch for ch in text if ch not in lacking).split())
        if stripped and covers(best, stripped):
            result.update(text=stripped, font=best, switched=best != first)
            result["warnings"].append(f"GLYPH_MISSING_STRIPPED:{what}:{''.join(sorted(lacking))[:20]}")
            return result
    result.update(text=None, font=best)
    result["warnings"].append(f"GLYPH_MISSING_STRING_DROPPED:{what}:{''.join(sorted(lacking))[:20]}")
    return result


def choose_common(texts: list[str], language: str | None = None, preferred: str | os.PathLike[str] | None = None,
                  *, what: str = "text") -> dict[str, Any]:
    """One font for several strings when one covers them all (a title block keeps one face); otherwise per string.
    {"font": path|None (the shared font), "items": [choose(...) per text], "warnings": [...]}."""
    fonts = font_chain(language, preferred)
    joined = "".join(t for t in texts if t)
    shared = next((f for f in fonts if covers(f, joined)), None)
    if shared:
        items = [choose(t, language, shared, chain=[shared], what=f"{what}[{i}]") for i, t in enumerate(texts)]
        warnings = []
        if fonts and shared != fonts[0]:
            warnings.append(f"GLYPH_FALLBACK_FONT:{what}:{Path(fonts[0]).name}->{Path(shared).name}:"
                            f"{''.join(missing_chars(fonts[0], joined))[:20]}")
        return {"font": shared, "items": items, "warnings": warnings}
    items = [choose(t, language, preferred, chain=fonts, what=f"{what}[{i}]") for i, t in enumerate(texts)]
    return {"font": None, "items": items, "warnings": [w for it in items for w in it["warnings"]]}
