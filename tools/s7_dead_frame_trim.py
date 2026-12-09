#!/usr/bin/env python3
"""S7 dead-frame trim: cut each H3 unit's static head and frozen tail (owner 2026-12-09, Mac action clips).

The owner watched the night action clips (L02 sword fight, L03 gun fight, E02): H3 opens most units on a still start
frame (the previous unit's last frame, or a keyframe) that only starts to move a few tenths of a second in, and ends
them on a freeze after the first contact ("H3 只演第一下接触，然后定住").  Played whole, every cut sits between two
dead stretches: rest -> cut -> rest.  An editor cuts on the action instead.

Rule (free, local; motion measured on the unit clip, no provider call):

1. motion curve -- per frame pair the mean absolute grey-level difference of a 64x112 downscale, after removing the
   dominant whole-frame translation (phase correlation), so a handheld drift reads lower than a body moving; the
   lower of the raw and the compensated reading is kept (:func:`motion_curve`), then smoothed over
   ``SMOOTH_SECONDS``.
2. active = smoothed motion >= ``max(ACTIVE_ABS, min(ACTIVE_REL x unit peak, ACTIVE_CAP))``.  The head is dead up to
   the first active frame, the tail is dead after the last active frame.
3. cut on the action -- the new in-point is ``HEAD_LEAD_SECONDS`` before the motion onset (the incoming shot opens
   already moving); the new out-point is ``TAIL_HOLD_SECONDS`` after the last active frame (the impact reads, then the
   cut -- the S7 shot guard's own "settled" window, so it does not move the cut again).
4. safe limits -- a trim smaller than ``MIN_TRIM_SECONDS`` is not made; at most ``MAX_HEAD_SECONDS`` /
   ``MAX_TAIL_SECONDS`` per side; the unit keeps at least ``s7_edit_invariants.min_shot_seconds()`` (and
   ``MIN_UNIT_SECONDS``); a cut never enters speech (in-point <= first speech - ``SPEECH_HEAD_GUARD``, out-point >=
   last speech + ``SPEECH_TAIL_GUARD``); a SCENE_CHUNK tail never goes before its last planned internal cut + the
   minimum shot; an authored head action beat (KEEP_HEAD_ACTION_BEAT) keeps its head and an authored tail action shot
   (KEEP_TAIL_ACTION_SHOT) its tail; the episode's last unit keeps its tail (the cliffhanger hold); re-cut / V.O. units
   are not touched; trims are scaled down so the unit total never goes below ``runtime_floor_seconds``; the median
   kept unit length stays >= ``s7_edit_invariants.median_floor_seconds()``.

The decided in/out points are written into the performance-cut rows (reasons ``TRIM_DEAD_HEAD`` / ``TRIM_DEAD_TAIL``),
so performance_cut.merge carries them into the head/tail trim reports the AgentCut build follows, exactly like every
other S7 trim.  ``NALU_S7_DEAD_TRIM=off`` (or contract ``"s7_dead_trim": "OFF"``) disables it.  Never a gate.
"""
from __future__ import annotations

import math
import os
import subprocess
from pathlib import Path
from typing import Any, Iterable

try:
    import s7_edit_invariants as _inv
except ImportError:  # pragma: no cover - imported as tools.<module>
    from tools import s7_edit_invariants as _inv

SCHEMA = "nalu.s7_dead_frame_trim.v1"
ENABLE_ENV = "NALU_S7_DEAD_TRIM"
FLOOR_ENV = "NALU_S7_DEAD_TRIM_RUNTIME_FLOOR_RATIO"
TRIM_DEAD_HEAD = "TRIM_DEAD_HEAD"
TRIM_DEAD_TAIL = "TRIM_DEAD_TAIL"
MOTION_TAIL_CUT = "MOTION_TAIL_CUT"   # the S6 cut-on-action point (real_final_frames/<unit>.motion_tail.json)

SCALE_W, SCALE_H = 64, 112
SMOOTH_SECONDS = 0.25
ACTIVE_ABS = 3.0            # grey levels per frame pair (64x112): below this nothing on screen is really moving
ACTIVE_REL = 0.3            # ... of the unit's own smoothed peak (a violent take has a higher noise floor)
ACTIVE_CAP = 5.0            # ... but the relative threshold never asks for more than this
HEAD_LEAD_SECONDS = 0.12    # the new in-point sits this far before the motion onset (cut on the action)
TAIL_HOLD_SECONDS = 0.3     # the new out-point sits this far after the last active frame (the impact reads)
MIN_TRIM_SECONDS = 0.1
MAX_HEAD_SECONDS = 1.2
MAX_TAIL_SECONDS = 1.5
MIN_UNIT_SECONDS = 1.5
SPEECH_HEAD_GUARD = 0.15
SPEECH_TAIL_GUARD = 0.4
RUNTIME_FLOOR_RATIO = 0.8   # of the brief's target_seconds; dead frames go before runtime (owner: effect first)
MIN_FRAMES = 12
EPS = 1e-6


def enabled(contract: dict[str, Any] | None = None, environ: dict[str, str] | None = None) -> bool:
    env = os.environ if environ is None else environ
    if str(env.get(ENABLE_ENV) or "").strip().lower() in ("off", "0", "false", "no"):
        return False
    flag = (contract or {}).get("s7_dead_trim")
    return not (flag is False or str(flag or "").strip().upper() in ("OFF", "FALSE", "0", "NO"))


def runtime_floor_ratio(environ: dict[str, str] | None = None) -> float:
    return _inv._env_float(FLOOR_ENV, RUNTIME_FLOOR_RATIO, 0.0, 1.5, environ)


# ------------------------------------------------------------------------------------------------ measurement
def motion_curve(path: Path, *, ffmpeg: str = "ffmpeg") -> dict[str, Any] | None:
    """{"fps", "values"}: per frame pair i -> i+1 the camera-compensated mean |grey diff| (0-255); None when the clip
    cannot be decoded.  Needs numpy (the engine venv ships it)."""
    import numpy as np  # noqa: PLC0415
    path = Path(path)
    if not path.is_file():
        return None
    probe = subprocess.run([ffmpeg, "-v", "error", "-i", str(path), "-an", "-vf",
                            f"scale={SCALE_W}:{SCALE_H}:flags=area,format=gray", "-f", "rawvideo", "-pix_fmt", "gray",
                            "-"], capture_output=True, check=False)
    size = SCALE_W * SCALE_H
    if probe.returncode != 0 or len(probe.stdout) < 2 * size:
        return None
    count = len(probe.stdout) // size
    frames = np.frombuffer(probe.stdout[:count * size], dtype=np.uint8).reshape(count, SCALE_H, SCALE_W)
    values = compensated_diffs(frames.astype(np.float32))
    fps = _probe_fps(path, ffmpeg=ffmpeg) or 24.0
    return {"fps": fps, "values": [round(float(v), 4) for v in values]}


def compensated_diffs(frames: Any) -> list[float]:
    """Mean |b - a| per consecutive frame pair, the lower of the raw and the translation-compensated reading."""
    import numpy as np  # noqa: PLC0415
    out = []
    h, w = frames.shape[1], frames.shape[2]
    margin = 4
    for a, b in zip(frames[:-1], frames[1:]):
        raw = float(np.abs(b - a).mean())
        fa, fb = np.fft.fft2(a - a.mean()), np.fft.fft2(b - b.mean())
        cross = fb * np.conj(fa)
        cross /= np.abs(cross) + 1e-9
        corr = np.fft.ifft2(cross).real
        dy, dx = np.unravel_index(int(np.argmax(corr)), corr.shape)
        dy = int(dy - h) if dy > h // 2 else int(dy)
        dx = int(dx - w) if dx > w // 2 else int(dx)
        if dy == 0 and dx == 0:
            out.append(raw)
            continue
        shifted = np.roll(np.roll(b, -dy, axis=0), -dx, axis=1)
        ys = slice(margin + abs(dy), h - margin - abs(dy))
        xs = slice(margin + abs(dx), w - margin - abs(dx))
        if ys.stop - ys.start < 8 or xs.stop - xs.start < 8:
            out.append(raw)
            continue
        out.append(min(raw, float(np.abs(shifted[ys, xs] - a[ys, xs]).mean())))
    return out


def _probe_fps(path: Path, *, ffmpeg: str = "ffmpeg") -> float | None:
    ffprobe = str(Path(ffmpeg).with_name("ffprobe")) if os.sep in str(ffmpeg) else "ffprobe"
    run = subprocess.run([ffprobe, "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=r_frame_rate",
                          "-of", "csv=p=0", str(path)], capture_output=True, text=True, check=False)
    try:
        num, _, den = run.stdout.strip().partition("/")
        value = float(num) / float(den or 1)
        return value if value > 0 else None
    except (ValueError, ZeroDivisionError):
        return None


# ------------------------------------------------------------------------------------------------ cut on action (S6)
MOTION_TAIL_SUFFIX = ".motion_tail.json"


def read_motion_tails(real_final_frames: Path | None, unit_ids: Iterable[str]) -> dict[str, dict[str, Any]]:
    """S6 cut-on-action records ``real_final_frames/<unit>.motion_tail.json`` {cut_at_seconds, frozen_seconds,
    successor_unit_id}: the unit's successor continues its motion from the frame at ``cut_at_seconds`` (taken before
    the freeze).  unit -> {cut_at_seconds, successor_unit_id, frozen_seconds}; a missing / garbled file is skipped."""
    import json  # noqa: PLC0415
    out: dict[str, dict[str, Any]] = {}
    if real_final_frames is None:
        return out
    for uid in unit_ids:
        path = Path(real_final_frames) / f"{uid}{MOTION_TAIL_SUFFIX}"
        try:
            data = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None
            cut = float(data["cut_at_seconds"]) if isinstance(data, dict) else None
        except (OSError, ValueError, TypeError, KeyError):
            continue
        if cut is None or not math.isfinite(cut) or cut <= 0:
            continue
        frozen = data.get("frozen_seconds")
        out[str(uid)] = {"cut_at_seconds": round(cut, 3),
                         "successor_unit_id": str(data.get("successor_unit_id") or "") or None,
                         "frozen_seconds": float(frozen) if isinstance(frozen, (int, float)) else None}
    return out


def plan_motion_tail(window: tuple[float, float], original: float, cut_at: float, *,
                     speech: Iterable[tuple[float, float]] = (), min_unit: float | None = None) -> dict[str, Any]:
    """Out-point = the S6 cut-on-action point (the successor's start frame), never into speech, never below the
    minimum unit length, never past the clip.  Pure."""
    a, b = float(window[0]), float(window[1])
    floor_len = max(float(min_unit if min_unit is not None else 0.0), MIN_UNIT_SECONDS, _inv.min_shot_seconds())
    out = min(float(cut_at), float(original))
    spans = sorted((float(s), float(e)) for s, e in speech or [] if float(e) > float(s))
    guarded = []
    if spans and out < spans[-1][1] + SPEECH_TAIL_GUARD:
        out = min(float(original), spans[-1][1] + SPEECH_TAIL_GUARD)
        guarded.append("SPEECH")
    if out - a < floor_len:
        out = min(float(original), a + floor_len)
        guarded.append("MIN_UNIT")
    return {"status": "MOTION_TAIL", "before": [round(a, 3), round(b, 3)], "after": [round(a, 3), round(out, 3)],
            "cut_at_seconds": round(float(cut_at), 3), "exact": not guarded, "guards": guarded,
            "head": 0.0, "tail": round(b - out, 3)}


# ------------------------------------------------------------------------------------------------ pure planning
def smooth(values: list[float], k: int) -> list[float]:
    if k <= 1 or len(values) <= 2:
        return list(values)
    half = k // 2
    return [sum(values[max(0, i - half):i + half + 1]) / len(values[max(0, i - half):i + half + 1])
            for i in range(len(values))]


def active_span(values: list[float], fps: float) -> dict[str, Any]:
    """First / last active frame-pair times (seconds from the clip start) of a motion curve, or a reason."""
    vals = [float(v) for v in values or [] if isinstance(v, (int, float)) and math.isfinite(float(v))]
    if len(vals) < MIN_FRAMES or fps <= 0:
        return {"status": "TOO_FEW_FRAMES"}
    sm = smooth(vals, max(1, int(round(SMOOTH_SECONDS * fps))))
    peak = max(sm)
    threshold = max(ACTIVE_ABS, min(ACTIVE_REL * peak, ACTIVE_CAP))
    active = [i for i, v in enumerate(sm) if v >= threshold]
    detail = {"peak": round(peak, 3), "threshold": round(threshold, 3)}
    if not active:
        return {"status": "NO_MOTION", **detail}
    # frame pair i spans frames i -> i+1: motion starts at frame i (time i / fps), ends at frame i+1
    return {"status": "OK", "onset": round(active[0] / fps, 3), "last": round((active[-1] + 1) / fps, 3), **detail}


def plan_unit(values: list[float], fps: float, window: tuple[float, float], *,
              speech: Iterable[tuple[float, float]] = (), keep_head: bool = False, keep_tail: bool = False,
              tail_floor: float = 0.0, min_unit: float | None = None) -> dict[str, Any]:
    """New (in, out) for one unit inside its current kept ``window`` (source seconds).  Pure."""
    a, b = float(window[0]), float(window[1])
    span = active_span(values, fps)
    out: dict[str, Any] = {"before": [round(a, 3), round(b, 3)], **span}
    if span["status"] != "OK":
        return {**out, "after": [round(a, 3), round(b, 3)], "head": 0.0, "tail": 0.0}
    floor_len = max(float(min_unit if min_unit is not None else 0.0), MIN_UNIT_SECONDS, _inv.min_shot_seconds())
    spans = sorted((float(s), float(e)) for s, e in speech or [] if float(e) > float(s))
    new_a, new_b = a, b
    if not keep_head:
        cand = max(a, float(span["onset"]) - HEAD_LEAD_SECONDS)
        cand = min(cand, a + MAX_HEAD_SECONDS)
        if spans:
            cand = min(cand, spans[0][0] - SPEECH_HEAD_GUARD)
        if cand - a >= MIN_TRIM_SECONDS:
            new_a = cand
    if not keep_tail:
        cand = min(b, float(span["last"]) + TAIL_HOLD_SECONDS)
        cand = max(cand, b - MAX_TAIL_SECONDS, float(tail_floor))
        if spans:
            cand = max(cand, spans[-1][1] + SPEECH_TAIL_GUARD)
        if b - cand >= MIN_TRIM_SECONDS:
            new_b = cand
    # minimum length: give back the tail first (the cut on the action matters more at the head), then the head
    if new_b - new_a < floor_len:
        new_b = min(b, max(new_b, new_a + floor_len))
    if new_b - new_a < floor_len:
        new_a = max(a, min(new_a, new_b - floor_len))
    head = new_a - a if new_a - a >= MIN_TRIM_SECONDS else 0.0
    tail = b - new_b if b - new_b >= MIN_TRIM_SECONDS else 0.0
    new_a, new_b = a + head, b - tail
    return {**out, "after": [round(new_a, 3), round(new_b, 3)], "head": round(head, 3), "tail": round(tail, 3)}


def _speech_spans(segments: list[dict[str, Any]] | None) -> list[tuple[float, float]]:
    spans = []
    for seg in segments or []:
        words = [w for w in seg.get("words") or [] if w.get("start") is not None and w.get("end") is not None]
        if words:
            spans.append((float(words[0]["start"]), float(words[-1]["end"])))
        elif seg.get("end") is not None:
            spans.append((float(seg.get("start") or 0.0), float(seg["end"])))
    return spans


def apply(report: dict[str, Any], grouping: dict[str, Any], motion: dict[str, dict[str, Any] | None],
          unit_asr: dict[str, Any] | None = None, *, runtime_floor_seconds: float | None = None,
          is_enabled: bool = True, motion_tails: dict[str, dict[str, Any]] | None = None) -> dict[str, Any]:
    """Trim dead heads / tails of the performance-cut ``report`` rows in place; returns the summary (also kept under
    ``report["dead_frame_trim"]``).  ``motion``: unit -> {"fps", "values"} (:func:`motion_curve`)."""
    summary: dict[str, Any] = {"schema": SCHEMA, "enabled": bool(is_enabled), "rule": {
        "smooth_seconds": SMOOTH_SECONDS, "active": f"max({ACTIVE_ABS}, min({ACTIVE_REL} x peak, {ACTIVE_CAP}))",
        "head_lead_seconds": HEAD_LEAD_SECONDS, "tail_hold_seconds": TAIL_HOLD_SECONDS,
        "max_head_seconds": MAX_HEAD_SECONDS, "max_tail_seconds": MAX_TAIL_SECONDS, "min_trim_seconds": MIN_TRIM_SECONDS,
        "runtime_floor_seconds": runtime_floor_seconds}, "units": []}
    report["dead_frame_trim"] = summary
    if not is_enabled:
        summary["status"] = "DISABLED"
        return summary
    units = grouping.get("units") or []
    last_unit = str(units[-1].get("unit_id")) if units else None
    blocks = {str(u.get("unit_id")): u.get("scene_chunk") for u in units if isinstance(u.get("scene_chunk"), dict)}
    rows = [r for r in report.get("units") or [] if r.get("original_seconds")]
    plans: list[tuple[dict[str, Any], dict[str, Any]]] = []
    tails = dict(motion_tails or {})
    successors = {str(t.get("successor_unit_id")) for t in tails.values() if t.get("successor_unit_id")}
    fixed = []   # S6 cut-on-action out-points: exact, not scaled by the runtime floor
    for row in rows:
        uid = str(row.get("unit_id"))
        if uid in tails and not row.get("vo_seconds"):
            a = float(row.get("after_in") or 0.0)
            b = float(row.get("after_out") if row.get("after_out") is not None else row["original_seconds"])
            decided = plan_motion_tail((a, b), float(row["original_seconds"]), tails[uid]["cut_at_seconds"],
                                       speech=[] if row.get("kind") == "SILENT"
                                       else _speech_spans((unit_asr or {}).get(uid)))
            decided["successor_unit_id"] = tails[uid].get("successor_unit_id")
            if abs(decided["after"][1] - b) > 1e-3:
                fixed.append((row, decided))
            summary["units"].append({"unit_id": uid, **decided})
            continue
        curve = (motion or {}).get(uid)
        if row.get("vo_seconds") or not curve or not curve.get("values"):
            continue
        a = float(row.get("after_in") or 0.0)
        b = float(row.get("after_out") if row.get("after_out") is not None else row["original_seconds"])
        reasons = row.get("reasons") or []
        block = blocks.get(uid) or {}
        # LONG_TAKE_FIGHT_V1 (h3_scene_chunk): a long fight take is one continuous shot that opens already moving --
        # S7 trims only its end freeze (its head is the opening segment, its planned shots are no cuts)
        long_take = isinstance(block.get("long_take"), dict) and bool(block["long_take"].get("segments"))
        starts = [float(s) for s in block.get("starts") or [] if isinstance(s, (int, float))]
        tail_floor = (starts[-1] + _inv.min_shot_seconds()) if len(starts) > 1 and not long_take else 0.0
        if row.get("line_end_seconds") is not None and row.get("kind") == "SPEAKING":
            tail_floor = max(tail_floor, float(row["line_end_seconds"]))
        decided = plan_unit(curve["values"], float(curve.get("fps") or 24.0), (a, b),
                            speech=[] if row.get("kind") == "SILENT" else _speech_spans((unit_asr or {}).get(uid)),
                            # a cut-on-action successor opens inside the predecessor's motion: its head is content
                            keep_head="KEEP_HEAD_ACTION_BEAT" in reasons or bool(row.get("head_action_beat"))
                            or uid in successors or long_take,
                            keep_tail="KEEP_TAIL_ACTION_SHOT" in reasons or uid == last_unit,
                            tail_floor=tail_floor)
        if decided["head"] or decided["tail"]:
            plans.append((row, decided))
        summary["units"].append({"unit_id": uid, **decided})
    total = sum(float(r.get("after_out") or 0) - float(r.get("after_in") or 0) for r in rows)
    planned = sum(d["head"] + d["tail"] for _, d in plans)
    scale = 1.0
    if runtime_floor_seconds is not None and planned > 0:
        scale = min(1.0, max(0.0, total - float(runtime_floor_seconds)) / planned)
    summary.update(before_total_seconds=round(total, 3), planned_removal_seconds=round(planned, 3),
                   scale=round(scale, 4))
    applied = []
    for row, decided in fixed:
        before = (float(row.get("after_in") or 0.0), float(row["after_out"]))
        row["after_out"] = decided["after"][1]
        row["reasons"] = list(row.get("reasons") or []) + [MOTION_TAIL_CUT]
        row["dead_frame_trim"] = {"head": 0.0, "tail": round(before[1] - row["after_out"], 3), "before": list(before),
                                  "motion_tail": True}
        if row.get("line_end_seconds") is not None:
            row["line_end_seconds"] = min(float(row["line_end_seconds"]), row["after_out"])
    if (not plans or scale <= 0) and not fixed:
        summary["status"] = "NOTHING_TO_TRIM" if not plans else "RUNTIME_FLOOR"
        return summary
    if scale <= 0:
        plans = []
    for row, decided in plans:
        head, tail = decided["head"] * scale, decided["tail"] * scale
        head = head if head >= MIN_TRIM_SECONDS else 0.0
        tail = tail if tail >= MIN_TRIM_SECONDS else 0.0
        if not head and not tail:
            continue
        before = (float(row.get("after_in") or 0.0), float(row["after_out"]))
        row["after_in"] = round(before[0] + head, 3)
        row["after_out"] = round(before[1] - tail, 3)
        row["reasons"] = list(row.get("reasons") or []) + ([TRIM_DEAD_HEAD] if head else []) + (
            [TRIM_DEAD_TAIL] if tail else [])
        row["dead_frame_trim"] = {"head": round(head, 3), "tail": round(tail, 3), "before": list(before)}
        if tail and row.get("line_end_seconds") is not None:
            row["line_end_seconds"] = min(float(row["line_end_seconds"]), row["after_out"])
        applied.append(row)
    # S7 edit invariant 3: the median kept unit length stays >= the pacing floor (shortest trimmed unit first)
    floor_s = _inv.median_floor_seconds()
    reverted = []
    while applied and floor_s > 0:
        kept = [float(r["after_out"]) - float(r["after_in"]) for r in rows]
        med = _inv.median(kept)
        short = [r for r in applied if float(r["after_out"]) - float(r["after_in"]) < floor_s - EPS]
        if med is None or med >= floor_s - EPS or not short:
            break
        row = min(short, key=lambda r: float(r["after_out"]) - float(r["after_in"]))
        info = row.pop("dead_frame_trim")
        row["after_in"], row["after_out"] = info["before"]
        row["reasons"] = [x for x in row["reasons"] if x not in (TRIM_DEAD_HEAD, TRIM_DEAD_TAIL)]
        applied.remove(row)
        reverted.append(str(row.get("unit_id")))
    for row in rows:
        orig = float(row["original_seconds"])
        row["kept_seconds"] = round(float(row["after_out"]) - float(row["after_in"]), 3)
        row["changed"] = bool(row.get("reasons")) and (float(row["after_in"]) > EPS
                                                       or float(row["after_out"]) < orig - EPS)
    after_total = round(sum(float(r["after_out"]) - float(r["after_in"]) for r in rows), 3)
    report["after_total_seconds"] = after_total
    if report.get("before_total_seconds") is not None:
        report["removed_seconds"] = round(float(report["before_total_seconds"]) - after_total, 3)
    report["changed_units"] = sum(1 for r in report.get("units") or [] if r.get("changed"))
    summary.update(status="APPLIED" if applied or fixed else "NOTHING_TO_TRIM", after_total_seconds=after_total,
                   motion_tail_cuts=[{"unit_id": str(r.get("unit_id")), "out": r["after_out"],
                                      "exact": d["exact"], "successor": d.get("successor_unit_id")} for r, d in fixed],
                   removed_seconds=round(total - after_total, 3),
                   trimmed=[{"unit_id": str(r.get("unit_id")), **{k: r["dead_frame_trim"][k] for k in ("head", "tail")}}
                            for r in applied],
                   **({"reverted_median_floor": reverted} if reverted else {}))
    return summary
