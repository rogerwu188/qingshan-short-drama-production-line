#!/usr/bin/env python3
"""EPISODE_90S_V1 -- the episode length every NALU line is written, cut and checked for (owner 2026-12-11).

Owner decision 2026-12-11: 「每一集时长调整为1分半，可以让opus写手适当加快剧情节奏」 -- the default episode is 90 s
(was 110 s, line owner 2026-10-27).  Everything that sizes an episode derives from the episode's target:

* the writer's hard size (``opus_screenplay_writer.density_targets``: nominal seconds, shots, dialogue lines, silent
  shots, scene count -- calibrated at 110 s and scaled linearly);
* the S1 runtime-estimate floor (0.95 x target) and the over-long / too-short checks (1.3 x / 0.85 x target);
* the S7 runtime floors (0.9 x target) and the final-review short-cut check;
* the adaptation planner's episode slicing (payoff beats inside 0..target, fewer source events per episode).

Precedence of an episode's target (:func:`next_episode_target`, used when the engine opens the next episode):

1. a ROAN order (``series/ROAN_JOB.json``): the order's own per-episode duration, always (billed per second);
2. an explicit series override ``qingshan.json`` ``project.target_seconds`` (10..600 s);
3. an explicit, non-default duration the previous dispatch / brief carried (a 60 s or 45 s order stays);
4. :data:`DEFAULT_TARGET_SECONDS` (90 s) -- also when the previous episode only carried the old 110 s default.

An episode already in production keeps the target its brief declares (the brief is the episode's own record; S1, S7
and the final review read it as before), so nothing in flight changes length.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

#: owner 2026-12-11: an episode is ~1 min 30 s
DEFAULT_TARGET_SECONDS = 90.0
#: the previous default (line owner 2026-10-27); a dispatch that only copied it forward is not an explicit order
LEGACY_DEFAULT_TARGET_SECONDS = 110.0
#: the calibration base of the size caps below (owner 2026-12-02 at 110 s: 0899 E24 came out 33 shots / 137.5 s)
CALIBRATION_SECONDS = 110.0
MIN_TARGET_SECONDS = 10.0
MAX_TARGET_SECONDS = 600.0
ROAN_JOB_FILE = "ROAN_JOB.json"


def valid_target(value: Any) -> float | None:
    """``value`` as a usable target in seconds, else None."""
    try:
        target = float(value)
    except (TypeError, ValueError):
        return None
    return target if MIN_TARGET_SECONDS <= target <= MAX_TARGET_SECONDS else None


def _read_json(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def series_target(runtime: Path | str | None) -> float | None:
    """The explicit series override ``qingshan.json`` ``project.target_seconds`` (or top-level ``target_seconds``)."""
    if not runtime:
        return None
    cfg = _read_json(Path(runtime) / "qingshan.json")
    project = cfg.get("project") if isinstance(cfg.get("project"), dict) else {}
    return valid_target(project.get("target_seconds")) or valid_target(cfg.get("target_seconds"))


def roan_order(runtime: Path | str | None) -> bool:
    """A ROAN customer order runs this series (its per-episode duration is the order's, never the default)."""
    return bool(runtime) and (Path(runtime) / "series" / ROAN_JOB_FILE).exists()


def default_target(runtime: Path | str | None = None) -> float:
    """The target of an episode that declares none: the series override, else :data:`DEFAULT_TARGET_SECONDS`."""
    return series_target(runtime) or DEFAULT_TARGET_SECONDS


def next_episode_target(runtime: Path | str | None, previous: Any = None) -> tuple[float, str]:
    """(target seconds, reason) for a NEW episode whose previous dispatch / brief declared ``previous``."""
    prev = valid_target(previous)
    if roan_order(runtime) and prev is not None:
        return prev, "ROAN_ORDER"
    override = series_target(runtime)
    if override is not None:
        return override, "SERIES_OVERRIDE"
    if prev is not None and abs(prev - LEGACY_DEFAULT_TARGET_SECONDS) > 1e-9:
        return prev, "EXPLICIT_ORDER"
    return DEFAULT_TARGET_SECONDS, "DEFAULT_90S"


def scale(target: Any) -> float:
    """``target`` / the 110 s calibration (1.0 on an unusable target at the default)."""
    t = valid_target(target) or DEFAULT_TARGET_SECONDS
    return t / CALIBRATION_SECONDS


def scenes_range(target: Any) -> tuple[int, int]:
    """Scenes per episode: 4-5 at 110 s, 3-4 at 90 s, 2-3 at 60 s (one scene per ~22.5 s, the low end one less)."""
    t = valid_target(target) or DEFAULT_TARGET_SECONDS
    hi = max(2, int(t / 22.5 + 0.5))
    return max(1, hi - 1), hi


def fast_pacing(target: Any) -> bool:
    """A short episode (<= 100 s, the 90 s default) is written at the faster pace the owner asked for."""
    t = valid_target(target) or DEFAULT_TARGET_SECONDS
    return t <= 100.0
