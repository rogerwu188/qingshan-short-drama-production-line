#!/usr/bin/env python3
"""Resolve ffmpeg/ffprobe for the NALU runtime without assuming macOS.

An explicit override is authoritative: when it is configured but invalid, the
resolver blocks instead of silently selecting a different executable.  This is
important for QA receipts because the measured binary must be the one selected
by the deployment.  PATH is used next.  The old Homebrew paths are compatibility
fallbacks only when those files actually exist and are executable.
"""

from __future__ import annotations

import os
import shutil
from collections.abc import Mapping
from pathlib import Path
from typing import Callable


class MediaToolBlocked(RuntimeError):
    """The requested media executable cannot be resolved safely."""


ENV_NAMES = {
    "ffmpeg": ("QINGSHAN_FFMPEG", "NALU_FFMPEG", "NALU_FFMPEG_BIN"),
    "ffprobe": ("QINGSHAN_FFPROBE", "NALU_FFPROBE", "NALU_FFPROBE_BIN"),
}

LEGACY_PATHS = {
    "ffmpeg": (Path("/opt/homebrew/bin/ffmpeg"),),
    "ffprobe": (Path("/opt/homebrew/bin/ffprobe"),),
}

CJK_FONT_ENV_NAMES = ("QINGSHAN_CJK_FONT", "NALU_CJK_FONT")
CJK_FONT_PATHS = (
    # Debian/Ubuntu fonts-noto-cjk layouts.
    Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
    Path("/usr/share/fonts/opentype/noto/NotoSansCJKsc-Regular.otf"),
    Path("/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc"),
    # Common Linux fallback with real CJK glyph coverage.
    Path("/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc"),
    # Existing macOS production hosts.
    Path("/System/Library/Fonts/STHeiti Medium.ttc"),
    Path("/System/Library/Fonts/PingFang.ttc"),
)

#: Latin subtitle fonts for English / Spanish dialogue (each covers Latin-1: á é í ó ú ü ñ ¿ ¡ -- Arial / Helvetica
#: checked with fontTools 2026-12-14); the CJK fonts above also carry Latin glyphs and are the fallback.
LATIN_FONT_ENV_NAMES = ("QINGSHAN_LATIN_FONT", "NALU_LATIN_FONT")
LATIN_FONT_PATHS = (
    Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
    Path("/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf"),
    Path("/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf"),
    Path("/System/Library/Fonts/Supplemental/Arial.ttf"),
    Path("/System/Library/Fonts/Helvetica.ttc"),
)


#: Japanese / Korean text (2026-11-18): prefer a face drawn for the language (Noto Sans CJK JP / KR, Hiragino,
#: Apple SD Gothic Neo); the Noto Sans CJK collection carries kana and Hangul too and is the Linux fallback,
#: then the generic CJK resolver.  Never a Chinese-only face first: PingFang / STHeiti lack Hangul.
LANGUAGE_FONT_ENV_NAMES = {"ja": ("QINGSHAN_JA_FONT", "NALU_JA_FONT"), "ko": ("QINGSHAN_KO_FONT", "NALU_KO_FONT")}
_NOTO_CJK_COLLECTIONS = (
    Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
    Path("/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc"),
    Path("/usr/share/fonts/google-noto-cjk/NotoSansCJK-Regular.ttc"),
    Path("/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc"),
)
LANGUAGE_FONT_PATHS = {
    "ja": (
        Path("/usr/share/fonts/opentype/noto/NotoSansCJKjp-Regular.otf"),
        Path("/usr/share/fonts/noto-cjk/NotoSansCJKjp-Regular.otf"),
        *_NOTO_CJK_COLLECTIONS,
        Path("/System/Library/Fonts/ヒラギノ角ゴシック W6.ttc"),
        Path("/System/Library/Fonts/ヒラギノ角ゴシック W3.ttc"),
        Path("/System/Library/Fonts/Hiragino Sans GB.ttc"),
    ),
    "ko": (
        Path("/usr/share/fonts/opentype/noto/NotoSansCJKkr-Regular.otf"),
        Path("/usr/share/fonts/noto-cjk/NotoSansCJKkr-Regular.otf"),
        *_NOTO_CJK_COLLECTIONS,
        Path("/usr/share/fonts/truetype/nanum/NanumGothic.ttf"),
        Path("/System/Library/Fonts/AppleSDGothicNeo.ttc"),
        Path("/Library/Fonts/Arial Unicode.ttf"),
    ),
}


def _executable(path: str | os.PathLike[str]) -> Path | None:
    candidate = Path(path).expanduser()
    if candidate.is_file() and os.access(candidate, os.X_OK):
        return candidate.resolve()
    return None


def _regular_file(path: str | os.PathLike[str]) -> Path | None:
    candidate = Path(path).expanduser()
    return candidate.resolve() if candidate.is_file() else None


def _configured_executable(
    value: str,
    *,
    which: Callable[[str], str | None],
) -> Path | None:
    # A bare command name is useful in container manifests.  A value containing
    # a path separator is a declared path and must exist exactly as configured.
    if os.sep not in value and (os.altsep is None or os.altsep not in value):
        located = which(value)
        return _executable(located) if located else None
    return _executable(value)


def resolve_media_tool(
    name: str,
    *,
    environ: Mapping[str, str] | None = None,
    which: Callable[[str], str | None] | None = None,
    legacy_paths: tuple[Path, ...] | None = None,
) -> tuple[str, str]:
    """Return ``(absolute executable, provenance)`` or raise an explicit BLOCKED.

    Resolution order is deployment override, PATH, then an existing legacy
    Homebrew executable.  The first non-empty override wins; an invalid value is
    a configuration error and is never hidden by PATH.
    """
    if name not in ENV_NAMES:
        raise ValueError(f"unsupported media tool: {name}")
    environment = os.environ if environ is None else environ
    command_lookup = shutil.which if which is None else which

    for env_name in ENV_NAMES[name]:
        raw = str(environment.get(env_name) or "").strip()
        if not raw:
            continue
        candidate = _configured_executable(raw, which=command_lookup)
        if candidate is None:
            raise MediaToolBlocked(
                f"BLOCKED_MEDIA_TOOL:{name}:{env_name}={raw!r} is not an executable file or command"
            )
        return str(candidate), env_name

    located = command_lookup(name)
    candidate = _executable(located) if located else None
    if candidate is not None:
        return str(candidate), "PATH"

    for legacy in LEGACY_PATHS[name] if legacy_paths is None else legacy_paths:
        candidate = _executable(legacy)
        if candidate is not None:
            return str(candidate), "LEGACY_EXISTING_PATH"

    expected = "/".join(ENV_NAMES[name][:3])
    raise MediaToolBlocked(
        f"BLOCKED_MEDIA_TOOL:{name}: executable unavailable; set {expected} or install {name} on PATH"
    )


def require_ffmpeg() -> str:
    return resolve_media_tool("ffmpeg")[0]


def require_ffprobe() -> str:
    return resolve_media_tool("ffprobe")[0]


def resolve_cjk_font(
    *,
    environ: Mapping[str, str] | None = None,
    candidates: tuple[Path, ...] | None = None,
) -> tuple[str, str]:
    """Return a real CJK font file for subtitle rasterisation or block.

    Falling back to Pillow's default bitmap font would render Chinese as empty
    boxes while still producing a video.  Treat that as a capability failure,
    not a successful subtitle burn-in.
    """
    environment = os.environ if environ is None else environ
    for env_name in CJK_FONT_ENV_NAMES:
        raw = str(environment.get(env_name) or "").strip()
        if not raw:
            continue
        font = _regular_file(raw)
        if font is None:
            raise MediaToolBlocked(
                f"BLOCKED_CJK_FONT:{env_name}={raw!r} is not a readable font file"
            )
        return str(font), env_name

    for path in CJK_FONT_PATHS if candidates is None else candidates:
        font = _regular_file(path)
        if font is not None:
            return str(font), "COMMON_EXISTING_PATH"

    raise MediaToolBlocked(
        "BLOCKED_CJK_FONT:no CJK font found; set QINGSHAN_CJK_FONT/NALU_CJK_FONT "
        "or install fonts-noto-cjk"
    )


def resolve_latin_font(
    *,
    environ: Mapping[str, str] | None = None,
    candidates: tuple[Path, ...] | None = None,
) -> tuple[str, str]:
    """Return a Latin font file for English subtitles, else the CJK resolver's font."""
    environment = os.environ if environ is None else environ
    for env_name in LATIN_FONT_ENV_NAMES:
        raw = str(environment.get(env_name) or "").strip()
        if not raw:
            continue
        font = _regular_file(raw)
        if font is None:
            raise MediaToolBlocked(
                f"BLOCKED_LATIN_FONT:{env_name}={raw!r} is not a readable font file"
            )
        return str(font), env_name
    for path in LATIN_FONT_PATHS if candidates is None else candidates:
        font = _regular_file(path)
        if font is not None:
            return str(font), "COMMON_EXISTING_PATH"
    font_file, source = resolve_cjk_font(environ=environ)
    return font_file, f"CJK_FALLBACK:{source}"


def resolve_language_font(
    language: str,
    *,
    environ: Mapping[str, str] | None = None,
    candidates: tuple[Path, ...] | None = None,
) -> tuple[str, str]:
    """The subtitle / title font for a dialogue language: en / es -> resolve_latin_font, zh -> resolve_cjk_font
    (both unchanged); ja / ko -> $QINGSHAN_JA_FONT / $QINGSHAN_KO_FONT, a language face, the Noto Sans CJK
    collection, else the generic CJK font (which also carries kana and Hangul on Linux hosts)."""
    code = str(language or "zh").strip().lower().replace("_", "-").split("-")[0]
    if code in ("en", "es"):  # es: every Latin candidate carries á é í ó ú ü ñ ¿ ¡ (Latin-1)
        return resolve_latin_font(environ=environ)
    if code not in LANGUAGE_FONT_PATHS:
        return resolve_cjk_font(environ=environ)
    environment = os.environ if environ is None else environ
    for env_name in LANGUAGE_FONT_ENV_NAMES[code]:
        raw = str(environment.get(env_name) or "").strip()
        if not raw:
            continue
        font = _regular_file(raw)
        if font is None:
            raise MediaToolBlocked(f"BLOCKED_{code.upper()}_FONT:{env_name}={raw!r} is not a readable font file")
        return str(font), env_name
    for path in LANGUAGE_FONT_PATHS[code] if candidates is None else candidates:
        font = _regular_file(path)
        if font is not None:
            return str(font), f"COMMON_EXISTING_PATH:{code}"
    font_file, source = resolve_cjk_font(environ=environ)
    return font_file, f"CJK_FALLBACK:{source}"
