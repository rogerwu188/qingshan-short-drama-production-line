#!/usr/bin/env python3
"""Episode frame aspect: 9:16 portrait (default) or 16:9 landscape (owner 2026-12-02: 「做横屏支持，当然默认还是竖屏」).

One place for the geometry every stage derives from the aspect, so a portrait episode keeps exactly the numbers it
always had and a landscape episode gets their transposed twins:

* :func:`frame_size` -- the delivery raster (720x1280 portrait, 1280x720 landscape);
* :func:`h3_native_raster` -- what MiniMax-H3 returns (768p: 768x1344 / 1344x768; 480p landscape probe 2026-12-02:
  1344x768 -- the 480p label is a billing label, the raster keeps a 768 short edge);
* :func:`image_size` -- the gpt-image-2 ``resolution`` request (no aspect parameter on the provider);
* words for prompts (:func:`orientation_en`, :func:`orientation_zh`).

The aspect itself is fixed per SERIES and recorded per episode by ``lines/nalu/runtime/tools/nalu_video_model.py``
(:func:`episode_aspect_ratio` here is a never-raising reader of that lock for tools that only need geometry).  An
episode without a recorded aspect is portrait.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

PORTRAIT = "9:16"
LANDSCAPE = "16:9"
ASPECTS = (PORTRAIT, LANDSCAPE)
DEFAULT_ASPECT = PORTRAIT

#: delivery raster per aspect (short edge 720)
FRAME_SIZES = {PORTRAIT: (720, 1280), LANDSCAPE: (1280, 720)}
#: MiniMax-H3 native raster per (resolution, aspect).  Portrait 480p was never stated by any source and is checked
#: as "9:16-ish, short edge 480" (post_generation_qa_runner); landscape returned 1344x768 at the 480p label.
H3_NATIVE_RASTERS = {
    ("768p", PORTRAIT): "768x1344",
    ("480p", PORTRAIT): None,
    ("768p", LANDSCAPE): "1344x768",
    ("480p", LANDSCAPE): "1344x768",
}
#: gpt-image-2 request size per aspect (hopsapi_image_client.SIZE_BY_ASPECT carries the same values)
IMAGE_SIZES = {PORTRAIT: "1152x2048", LANDSCAPE: "2048x1152"}


class AspectError(ValueError):
    pass


def normalise(value: Any, *, default: str | None = DEFAULT_ASPECT) -> str:
    """'9:16' / '16:9' (also '9x16', '16x9', 'portrait', 'landscape', 'vertical', 'horizontal').  None -> default."""
    if value is None and default is not None:
        return default
    text = str(value or "").strip().lower().replace("x", ":").replace("：", ":")
    alias = {"portrait": PORTRAIT, "vertical": PORTRAIT, "landscape": LANDSCAPE, "horizontal": LANDSCAPE}
    text = alias.get(text, text)
    if text not in ASPECTS:
        raise AspectError(f"unsupported aspect ratio {value!r}; expected one of {list(ASPECTS)}")
    return text


def is_landscape(aspect: Any) -> bool:
    return normalise(aspect) == LANDSCAPE


def frame_size(aspect: Any = DEFAULT_ASPECT) -> tuple[int, int]:
    return FRAME_SIZES[normalise(aspect)]


def frame_size_str(aspect: Any = DEFAULT_ASPECT, sep: str = "x") -> str:
    width, height = frame_size(aspect)
    return f"{width}{sep}{height}"


def scaled_size(aspect: Any, short_edge: int) -> tuple[int, int]:
    """(w, h) with the given short edge (720 -> 720x1280 / 1280x720; 480 -> 480x854 / 854x480)."""
    long_edge = int(round(short_edge * 16 / 9))
    long_edge += long_edge % 2
    return (short_edge, long_edge) if normalise(aspect) == PORTRAIT else (long_edge, short_edge)


def ratio(aspect: Any = DEFAULT_ASPECT) -> float:
    width, height = frame_size(aspect)
    return width / float(height)


def h3_native_raster(resolution: str, aspect: Any = DEFAULT_ASPECT) -> str | None:
    return H3_NATIVE_RASTERS[(str(resolution).lower(), normalise(aspect))]


def image_size(aspect: Any = DEFAULT_ASPECT) -> str:
    return IMAGE_SIZES[normalise(aspect)]


def orientation_en(aspect: Any = DEFAULT_ASPECT) -> str:
    return "portrait" if normalise(aspect) == PORTRAIT else "landscape"


def framing_en(aspect: Any = DEFAULT_ASPECT) -> str:
    return "vertical" if normalise(aspect) == PORTRAIT else "horizontal"


def orientation_zh(aspect: Any = DEFAULT_ASPECT) -> str:
    return "竖屏" if normalise(aspect) == PORTRAIT else "横屏"


def file_tag(aspect: Any = DEFAULT_ASPECT) -> str:
    """'9x16' / '16x9' for new artefact names (delivery keeps the historical ``_final_9x16`` name as a path contract)."""
    return normalise(aspect).replace(":", "x")


# --------------------------------------------------------------------------- #
# episode lookup for geometry-only callers (never raises; the paid gates use nalu_video_model directly)
# --------------------------------------------------------------------------- #
def _runtime_root() -> Path | None:
    env = os.environ.get("NALU_RUNTIME_ROOT") or os.environ.get("RUNTIME_ROOT")
    if env:
        return Path(env).expanduser()
    try:
        tools_dir = Path(__file__).resolve().parents[1] / "lines" / "nalu" / "runtime" / "tools"
        if str(tools_dir) not in sys.path:
            sys.path.append(str(tools_dir))
        import nalu_paths as _np  # noqa: PLC0415
        return Path(str(_np.RUNTIME_ROOT)).expanduser()
    except Exception:  # noqa: BLE001
        return None


def episode_aspect_ratio(episode: Any, *, runtime_root: Path | str | None = None) -> str:
    """The aspect recorded in ``<runtime>/preproduction/<EP>/video_model.json`` (``aspect_ratio``; a lock without it is
    portrait); for an episode not locked yet, the aspect it will be locked at (nalu_video_model: the series', else
    qingshan.json ``generation.aspect_ratio``, else 9:16).  Never raises -- the S2 claim is the fail-closed gate."""
    if not episode:
        return DEFAULT_ASPECT
    root = Path(runtime_root).expanduser() if runtime_root else _runtime_root()
    if root is None:
        return DEFAULT_ASPECT
    lock = root / "preproduction" / str(episode) / "video_model.json"
    if lock.is_file():
        try:
            data = json.loads(lock.read_text(encoding="utf-8"))
            return normalise(data.get("aspect_ratio")) if isinstance(data, dict) else DEFAULT_ASPECT
        except Exception:  # noqa: BLE001
            return DEFAULT_ASPECT
    if runtime_root is not None:
        return DEFAULT_ASPECT
    # not locked yet (S1 writer / director, asset planning before the first S2 build): the aspect the episode WILL
    # be locked at -- the series' aspect, else qingshan.json generation.aspect_ratio, else 9:16
    try:
        import nalu_video_model as _vm  # noqa: PLC0415 (on sys.path via _runtime_root)
        return normalise(_vm.episode_aspect_ratio(str(episode)))
    except Exception:  # noqa: BLE001 -- a conflicting / unreadable config fails closed at the S2 claim, not here
        return DEFAULT_ASPECT


def unit_aspect(unit: Any) -> str:
    """The aspect of a video unit / task row: its own ``aspect_ratio`` (S2 stamps the episode's on every row), else its
    machine contract's, else its episode's (:func:`episode_aspect_ratio`).  Never raises; portrait by default."""
    if not isinstance(unit, dict):
        return DEFAULT_ASPECT
    for value in (unit.get("aspect_ratio"), (unit.get("machine_contract") or {}).get("aspect_ratio")
                  if isinstance(unit.get("machine_contract"), dict) else None):
        if value:
            try:
                return normalise(value)
            except AspectError:
                return DEFAULT_ASPECT
    return episode_aspect_ratio(unit.get("episode")) if unit.get("episode") else DEFAULT_ASPECT


def framing_phrase(aspect: Any = DEFAULT_ASPECT) -> str:
    """'vertical 9:16' / 'horizontal 16:9' for H3 prompt summaries."""
    return "vertical 9:16" if normalise(aspect) == PORTRAIT else "horizontal 16:9"
