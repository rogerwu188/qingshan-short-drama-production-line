#!/usr/bin/env python3
"""S7 shot guard: no sub-minimum fragments, no cut in the middle of a motion (焚骨宴 E03 on device ...0301, 2026-12-05).

The owner saw a shot at ~25 s that lasted half a second: the bowl was cut away before it was set on the table (the
final review also called the cut 「剪辑碎片」).  The measured edit had cut VU-003 at its last word + 0.4 s, 0.43 s into the
planned 「伤手端碗」 insert, while the bowl was still moving.  #445 made the measured edit yield to the performance cut
there; this module is the general rule behind it, whatever produced the trim (measured edit, performance cut, J-cut,
head / tail trims, editorial keep):

1. minimum shot -- inside each unit clip the visible shots are delimited by the clip's scene cuts (ffmpeg ``scdet``)
   and the clip's in/out points.  A trimmed in- or out-point that leaves a shot shorter than
   ``s7_edit_invariants.min_shot_seconds()`` (1.2 s, ``NALU_S7_MIN_SHOT_SECONDS``) is fixed: the fragment is
   EXTENDED to the minimum with the clip's own frames, or DROPPED (the cut moves to the scene cut) when it carries no
   dialogue and no planned beat (a SCENE_CHUNK planned shot, the performance cut's KEEP_HEAD_ACTION_BEAT /
   KEEP_TAIL_ACTION_SHOT).  A planned or spoken fragment is only ever extended.
2. no cut mid-motion -- the frame-difference energy of the last ``MOTION_WINDOW_SECONDS`` before a trimmed out-point is
   compared with the clip's own median.  A high reading moves the cut later, to the first frame where the energy has
   settled (within the shot's frames, ``NALU_S7_MOTION_SETTLE_MAX_SECONDS`` and the runtime budget); when it does not
   settle in time the cut moves back to just before the motion started.
3. dialogue is never touched -- an extension never takes in a word the ASR heard (so no unscripted speech enters the
   cut and the caption timing stays exact), a cut that moves earlier lands only where
   ``s7_edit_invariants.cut_violation`` allows, and J-cut in-points are left alone.

Picture and sound of a unit move together (one source time).  Natural clip ends (H3's own last frame) are not trims
and are not moved; re-cut units (derived clips) and the speaker side of an L-cut are skipped.  Net added runtime is
capped by ``NALU_S7_SHOT_GUARD_MAX_ADD_SECONDS`` (6 s).  ``NALU_S7_SHOT_GUARD=off`` disables it.  Never a gate: the
report records what was fixed and what was left (metrics ``fragments_fixed`` / ``cuts_moved``).

Evidence (:func:`build_evidence`, one ffmpeg decode per clip: scdet + a 64x112 grey downscale) is written by S7 before
the AgentCut build; the build calls :func:`apply` on its finished clip list.
"""
from __future__ import annotations

import hashlib
import os
import re
import subprocess
from pathlib import Path
from typing import Any, Iterable

try:
    import s7_edit_invariants as _inv
except ImportError:  # pragma: no cover - imported as tools.<module>
    from tools import s7_edit_invariants as _inv

SCHEMA = "nalu.s7_shot_guard.v1"
EVIDENCE_SCHEMA = "nalu.s7_shot_guard_evidence.v1"
ENABLE_ENV = "NALU_S7_SHOT_GUARD"
SCDET_THRESHOLD = 10.0            # same scale as h3_internal_cut_trim (E24: cuts 13-22, in-shot motion < 8)
CUT_GUARD_SECONDS = 0.02          # a cut placed before a scene cut ends this far before the new shot's first frame
PLANNED_CUT_TOLERANCE = 0.8       # h3_scene_chunk.protect_planned_cuts: H3 cuts 0-0.5 s early
TRIM_EPS = 0.05                   # an in/out point within this of the clip edge is the clip edge (not a trim)
MOTION_WINDOW_SECONDS = 0.5       # the motion read before a cut
SETTLE_WINDOW_SECONDS = 0.25      # "settled" = this much trailing picture is calm
MOTION_HIGH_ABS = 3.0             # grey levels (0-255) per frame pair on the 64x112 downscale
MOTION_HIGH_RATIO = 2.5           # ... and this many times the clip's median
SETTLE_ABS = 2.0
SETTLE_RATIO = 1.5
SETTLE_MAX_SECONDS = 2.0
SETTLE_MAX_ENV = "NALU_S7_MOTION_SETTLE_MAX_SECONDS"
MAX_ADD_SECONDS = 6.0
MAX_ADD_ENV = "NALU_S7_SHOT_GUARD_MAX_ADD_SECONDS"
SCALE_W, SCALE_H = 64, 112
EPS = 1e-6

_SCD_RE = re.compile(r"lavfi\.scd\.score:\s*([0-9.]+),\s*lavfi\.scd\.time:\s*([0-9.]+)")


def enabled(environ: dict[str, str] | None = None) -> bool:
    raw = str((os.environ if environ is None else environ).get(ENABLE_ENV) or "").strip().lower()
    return raw not in ("0", "off", "false", "no")


def settle_max_seconds(environ: dict[str, str] | None = None) -> float:
    return _inv._env_float(SETTLE_MAX_ENV, SETTLE_MAX_SECONDS, 0.0, 4.0, environ)


def max_add_seconds(environ: dict[str, str] | None = None) -> float:
    return _inv._env_float(MAX_ADD_ENV, MAX_ADD_SECONDS, 0.0, 30.0, environ)


# ------------------------------------------------------------------------------------------------ evidence
def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _probe(path: Path, ffprobe: str) -> tuple[float, float]:
    run = subprocess.run([ffprobe, "-v", "error", "-select_streams", "v:0", "-show_entries",
                          "stream=r_frame_rate:format=duration", "-of", "default=nw=1", str(path)],
                         capture_output=True, text=True, check=False)
    vals = dict(line.split("=", 1) for line in (run.stdout or "").splitlines() if "=" in line)
    num, _, den = str(vals.get("r_frame_rate") or "24/1").partition("/")
    fps = float(num) / float(den or 1) if float(den or 1) else 24.0
    return float(vals.get("duration") or 0.0), fps or 24.0


def measure_clip(path: Any, *, ffmpeg: str = "ffmpeg", ffprobe: str = "ffprobe", threads: int | None = None
                 ) -> dict[str, Any]:
    """Scene cuts (source seconds, first frame of each new shot) and the per-frame-pair motion energy (mean absolute
    grey difference of a 64x112 downscale; value i belongs to frame i+1) of one clip -- one decode."""
    path = Path(path)
    seconds, fps = _probe(path, ffprobe)
    run = subprocess.run([ffmpeg, "-hide_banner", "-nostats", *(["-threads", str(threads)] if threads else []),
                          "-i", str(path), "-an", "-vf",
                          f"scdet=threshold={SCDET_THRESHOLD:g},scale={SCALE_W}:{SCALE_H}:flags=area,format=gray",
                          "-f", "rawvideo", "-pix_fmt", "gray", "-"], capture_output=True, check=False)
    if run.returncode != 0:
        raise RuntimeError(run.stderr.decode("utf-8", "replace")[-300:])
    log = run.stderr.decode("utf-8", "replace")
    cuts = sorted({round(float(t), 4) for _s, t in _SCD_RE.findall(log) if float(t) > 0.05})
    size = SCALE_W * SCALE_H
    data = run.stdout
    count = len(data) // size
    motion: list[float] = []
    try:
        import numpy as _np  # the engine venv ships numpy
        frames = _np.frombuffer(data[:count * size], dtype=_np.uint8).reshape(count, size).astype(_np.int16)
        motion = [round(float(v), 3) for v in _np.abs(frames[1:] - frames[:-1]).mean(axis=1)] if count > 1 else []
    except ImportError:  # pragma: no cover
        motion = [round(sum(abs(data[i * size + j] - data[(i - 1) * size + j]) for j in range(size)) / size, 3)
                  for i in range(1, count)]
    return {"seconds": round(seconds or count / fps, 4), "fps": round(fps, 4), "scene_cuts": cuts, "motion": motion}


def _words(segments: Any) -> list[dict[str, Any]]:
    return [{"start": round(w["start"], 3), "end": round(w["end"], 3), "line_end": bool(w["line_end"])}
            for w in _inv.speech_words(segments)]


def build_evidence(episode: str, clips: dict[str, Any], unit_asr: dict[str, Any], perf: dict[str, Any] | None = None,
                   *, planned_cuts: dict[str, list[float]] | None = None, ffmpeg: str = "ffmpeg",
                   ffprobe: str = "ffprobe", threads: int | None = None) -> dict[str, Any]:
    """unit -> {source, sha256, seconds, fps, scene_cuts, motion, words (untrimmed ASR, source seconds),
    planned_cuts, keep_head_action, keep_tail_action}.  A clip that cannot be measured is left out (recorded)."""
    rows = {str(r.get("unit_id")): r for r in (perf or {}).get("units") or []}
    units: dict[str, Any] = {}
    errors: dict[str, str] = {}
    for uid, clip in sorted(clips.items()):
        try:
            m = measure_clip(clip, ffmpeg=ffmpeg, ffprobe=ffprobe, threads=threads)
        except Exception as exc:  # noqa: BLE001 -- the unit keeps its cut
            errors[uid] = f"{type(exc).__name__}:{str(exc)[:120]}"
            continue
        reasons = set((rows.get(uid) or {}).get("reasons") or [])
        units[uid] = {"source": str(Path(clip).resolve()), "sha256": _sha256(Path(clip)), **m,
                      "words": _words((unit_asr or {}).get(uid)),
                      "planned_cuts": [float(t) for t in (planned_cuts or {}).get(uid) or []],
                      "keep_head_action": "KEEP_HEAD_ACTION_BEAT" in reasons,
                      "keep_tail_action": "KEEP_TAIL_ACTION_SHOT" in reasons,
                      "kind": (rows.get(uid) or {}).get("kind")}
    return {"schema": EVIDENCE_SCHEMA, "episode": episode, "scdet_threshold": SCDET_THRESHOLD,
            "units": units, "errors": errors}


# ---------------------------------------------------------------------------------------------- planning
class _Clip:
    """One unit's measured picture: cuts, motion and words in source seconds."""

    def __init__(self, ev: dict[str, Any]):
        self.seconds = float(ev.get("seconds") or 0.0)
        self.fps = float(ev.get("fps") or 24.0) or 24.0
        self.cuts = sorted(float(c) for c in ev.get("scene_cuts") or [])
        self.motion = [float(v) for v in ev.get("motion") or []]
        self.words = [dict(w) for w in ev.get("words") or []]
        self.planned = [float(t) for t in ev.get("planned_cuts") or []]
        self.keep_head = bool(ev.get("keep_head_action"))
        self.keep_tail = bool(ev.get("keep_tail_action"))
        # frame pairs across a scene cut are the cut itself, not motion
        spikes = {int(round(c * self.fps)) - 1 for c in self.cuts}
        self._calm = [v for i, v in enumerate(self.motion) if not ({i - 1, i, i + 1} & spikes)]
        self._spikes = spikes
        base = sorted(self._calm)
        self.median = base[len(base) // 2] if base else 0.0

    # -- shots
    def cut_before(self, t: float) -> float | None:
        prev = [c for c in self.cuts if c < t - EPS]
        return prev[-1] if prev else None

    def cut_after(self, t: float) -> float | None:
        nxt = [c for c in self.cuts if c > t + EPS]
        return nxt[0] if nxt else None

    def is_planned(self, cut: float) -> bool:
        return any(abs(cut - p) <= PLANNED_CUT_TOLERANCE for p in self.planned)

    # -- words
    def words_in(self, a: float, b: float) -> bool:
        """Any heard word (with its spoken extent) overlapping [a, b]."""
        return any(w["start"] < b - EPS and w["end"] > a + EPS for w in self.words)

    def safe_cut(self, t: float) -> bool:
        return _inv.cut_violation(t, self.words) is None

    # -- motion
    def energy(self, a: float, b: float) -> float | None:
        """Mean motion of the frame pairs whose second frame lies in (a, b], scene-cut pairs left out."""
        lo, hi = int(a * self.fps + 1e-6), int(b * self.fps + 1e-6)
        vals = [self.motion[i - 1] for i in range(max(lo + 1, 1), min(hi, len(self.motion)) + 1)
                if (i - 1) not in self._spikes and i not in self._spikes]
        return sum(vals) / len(vals) if vals else None

    def high(self) -> float:
        return max(MOTION_HIGH_ABS, MOTION_HIGH_RATIO * self.median)

    def settled(self) -> float:
        return max(SETTLE_ABS, SETTLE_RATIO * self.median)

    def frame(self) -> float:
        return 1.0 / self.fps


def _fix_tail_fragment(c: _Clip, a: float, b: float, min_shot: float, budget: float
                       ) -> tuple[float, dict[str, Any] | None, dict[str, Any] | None]:
    """(new out, action, left) for a trimmed out-point that leaves a sub-minimum last shot."""
    if b >= c.seconds - TRIM_EPS:
        return b, None, None
    start = c.cut_before(b)
    if start is None or start <= a + EPS or b - start >= min_shot - EPS:
        return b, None, None
    frag = round(b - start, 3)
    planned = c.is_planned(start) or c.keep_tail
    spoken = c.words_in(start, b)
    nxt = c.cut_after(b)
    shot_end = (nxt - CUT_GUARD_SECONDS) if nxt is not None else c.seconds
    target = start + min_shot
    can_extend = (shot_end >= target - EPS and not c.words_in(b, target) and target - b <= budget + EPS)
    drop_to = start - CUT_GUARD_SECONDS
    prev = c.cut_before(start)
    can_drop = (not planned and not spoken and c.safe_cut(drop_to)
                and drop_to - max(a, prev if prev is not None else a) >= min_shot - EPS)
    base = {"shot_start": round(start, 3), "fragment_seconds": frag, "planned": planned, "spoken": spoken}
    if not (planned or spoken) and can_drop:
        return drop_to, {"kind": "TAIL_FRAGMENT_DROPPED", "from": round(b, 3), "to": round(drop_to, 3), **base}, None
    if can_extend:
        return target, {"kind": "TAIL_FRAGMENT_EXTENDED", "from": round(b, 3), "to": round(target, 3), **base}, None
    why = ("SHOT_SHORTER_THAN_MINIMUM" if shot_end < target - EPS else
           "SPEECH_AFTER_CUT" if c.words_in(b, target) else "RUNTIME_BUDGET")
    return b, None, {"kind": "TAIL_FRAGMENT_LEFT", "reason": why, **base}


def _fix_head_fragment(c: _Clip, a: float, b: float, min_shot: float, budget: float, jcut: bool
                       ) -> tuple[float, dict[str, Any] | None, dict[str, Any] | None]:
    """(new in, action, left) for a trimmed in-point that leaves a sub-minimum first shot."""
    if a <= TRIM_EPS:
        return a, None, None
    end = c.cut_after(a)
    if end is None or end >= b - EPS or end - a >= min_shot - EPS:
        return a, None, None
    frag = round(end - a, 3)
    prev = c.cut_before(a)
    planned = c.keep_head or (prev is not None and c.is_planned(prev)) or (prev is None and bool(c.planned))
    spoken = c.words_in(a, end)
    base = {"shot_end": round(end, 3), "fragment_seconds": frag, "planned": planned, "spoken": spoken}
    if jcut:  # the J-cut owns this in-point (its audio pre-roll is measured from it)
        return a, None, {"kind": "HEAD_FRAGMENT_LEFT", "reason": "JCUT_IN_POINT", **base}
    target = end - min_shot
    floor = prev if prev is not None else 0.0
    can_extend = target >= floor - EPS and not c.words_in(target, a) and a - target <= budget + EPS
    nxt = c.cut_after(end)
    can_drop = (not planned and not spoken and c.safe_cut(end)
                and (nxt if nxt is not None and nxt < b else b) - end >= min_shot - EPS)
    if not (planned or spoken) and can_drop:
        return end, {"kind": "HEAD_FRAGMENT_DROPPED", "from": round(a, 3), "to": round(end, 3), **base}, None
    if can_extend:
        return max(0.0, target), {"kind": "HEAD_FRAGMENT_EXTENDED", "from": round(a, 3),
                                  "to": round(max(0.0, target), 3), **base}, None
    why = ("SHOT_SHORTER_THAN_MINIMUM" if target < floor - EPS else
           "SPEECH_BEFORE_CUT" if c.words_in(target, a) else "RUNTIME_BUDGET")
    return a, None, {"kind": "HEAD_FRAGMENT_LEFT", "reason": why, **base}


def _settle_out(c: _Clip, a: float, b: float, min_shot: float, budget: float, max_move: float
                ) -> tuple[float, dict[str, Any] | None, dict[str, Any] | None]:
    """(new out, action, left) for a trimmed out-point placed while a significant motion is in progress."""
    if b >= c.seconds - TRIM_EPS:
        return b, None, None
    read = c.energy(b - MOTION_WINDOW_SECONDS, b)
    if read is None or read < c.high() - EPS:
        return b, None, None
    base = {"motion": round(read, 2), "high": round(c.high(), 2), "settled_below": round(c.settled(), 2)}
    step = c.frame()
    nxt = c.cut_after(b)
    limit = min((nxt - CUT_GUARD_SECONDS) if nxt is not None else c.seconds, b + max_move, b + budget)
    t = b + step
    while t <= limit + EPS:
        if c.words_in(b, t):
            break
        e = c.energy(t - SETTLE_WINDOW_SECONDS, t)
        if e is not None and e <= c.settled() + EPS:
            return t, {"kind": "CUT_MOVED_TO_SETTLE", "from": round(b, 3), "to": round(t, 3), **base}, None
        t += step
    # no settle in time: cut before the motion starts (the latest calm moment before the cut)
    start = c.cut_before(b)
    shot_start = max(a, start) if start is not None else a
    t = b - step
    while t >= max(shot_start + min_shot, b - max_move) - EPS:
        e = c.energy(t - SETTLE_WINDOW_SECONDS, t)
        if e is not None and e <= c.settled() + EPS:
            if c.safe_cut(t) and not c.words_in(t, b):
                return t, {"kind": "CUT_MOVED_BEFORE_MOTION", "from": round(b, 3), "to": round(t, 3), **base}, None
            break
        t -= step
    return b, None, {"kind": "MID_MOTION_LEFT", "reason": "NO_CALM_FRAME_IN_REACH", "at": round(b, 3), **base}


def _short_clip(c: _Clip, a: float, b: float, min_shot: float, budget: float
                ) -> tuple[float, float, dict[str, Any] | None]:
    """A unit clip with no internal cut that is shorter than the minimum: run its out (then its in) on over silent
    frames of the same shot."""
    if b - a >= min_shot - EPS or any(a + EPS < x < b - EPS for x in c.cuts):
        return a, b, None
    need = min_shot - (b - a)
    nxt = c.cut_after(b)
    tail_room = ((nxt - CUT_GUARD_SECONDS) if nxt is not None else c.seconds) - b
    add_b = min(need, max(0.0, tail_room), budget)
    while add_b > EPS and c.words_in(b, b + add_b):
        add_b = round(add_b - c.frame(), 6)
    add_b = max(0.0, add_b)
    prev = c.cut_before(a)
    head_room = a - (prev if prev is not None else 0.0)
    add_a = min(need - add_b, max(0.0, head_room), budget - add_b)
    while add_a > EPS and c.words_in(a - add_a, a):
        add_a = round(add_a - c.frame(), 6)
    add_a = max(0.0, add_a)
    if add_a + add_b < need - EPS:
        return a, b, None
    return a - add_a, b + add_b, {"kind": "SHORT_CLIP_EXTENDED", "from": [round(a, 3), round(b, 3)],
                                  "to": [round(a - add_a, 3), round(b + add_b, 3)]}


def plan_clip(ev: dict[str, Any], a: float, b: float, *, min_shot: float, budget: float, jcut: bool = False,
              skip_out: bool = False, max_move: float | None = None) -> dict[str, Any]:
    """The guarded (in, out) of one unit clip, with the actions taken and what was left."""
    c = _Clip(ev)
    max_move = settle_max_seconds() if max_move is None else float(max_move)
    actions: list[dict[str, Any]] = []
    left: list[dict[str, Any]] = []
    a0, b0 = a, b
    spent = 0.0

    def room() -> float:
        return max(0.0, budget - spent)

    if not skip_out:
        b, act, lf = _fix_tail_fragment(c, a, b, min_shot, room())
        if act:
            actions.append(act)
            spent += max(0.0, b - b0)
        if lf:
            left.append(lf)
    a1 = a
    a, act, lf = _fix_head_fragment(c, a, b, min_shot, room(), jcut)
    if act:
        actions.append(act)
        spent += max(0.0, a1 - a)
    if lf:
        left.append(lf)
    if not jcut:
        na, nb, act = _short_clip(c, a, b, min_shot, room())
        if act:
            actions.append(act)
            spent += (a - na) + (nb - b)
            a, b = na, nb
    if not skip_out:
        b1 = b
        b, act, lf = _settle_out(c, a, b, min_shot, room(), max_move)
        if act:
            actions.append(act)
            spent += max(0.0, b - b1)
        if lf:
            left.append(lf)
    return {"before": [round(a0, 3), round(b0, 3)], "after": [round(a, 6), round(b, 6)],
            "actions": actions, "left": left, "clip_median_motion": round(c.median, 3)}


def apply(video_clips: list[dict[str, Any]], audio_clips: list[dict[str, Any]], evidence: dict[str, Any], *,
          bound_units: Iterable[str] | None = None, skip_out_units: Iterable[str] = (),
          min_shot: float | None = None, environ: dict[str, str] | None = None) -> dict[str, Any]:
    """Guard every unit clip of the finished clip list (in place: in / duration of the video and audio clip, starts
    re-packed) and return the report.  ``bound_units``: units whose evidence was checked against the clip's original
    source (path + sha) -- others keep their cut.  ``skip_out_units``: out-points owned by a later step (L-cut)."""
    min_shot = _inv.min_shot_seconds(environ) if min_shot is None else float(min_shot)
    budget = max_add_seconds(environ)
    max_move = settle_max_seconds(environ)
    units_ev = (evidence or {}).get("units") or {}
    bound = set(units_ev) if bound_units is None else set(bound_units)
    skip_out = set(skip_out_units)
    rows: list[dict[str, Any]] = []
    added = removed = 0.0
    for video, audio in zip(video_clips, audio_clips):
        meta = video.get("metadata") or {}
        uid = str(meta.get("source_id"))
        ev = units_ev.get(uid)
        if ev is None or uid not in bound or meta.get("unit_recut"):
            continue
        a = float(video.get("in") or 0.0)
        b = a + float(video["duration"])
        row = plan_clip(ev, a, b, min_shot=min_shot, budget=max(0.0, budget - added), max_move=max_move,
                        jcut=bool(meta.get("dialogue_jcut")), skip_out=uid in skip_out)
        row["unit_id"] = uid
        na, nb = row["after"]
        if row["actions"]:
            delta = (nb - na) - (b - a)
            added += max(0.0, delta)
            removed += max(0.0, -delta)
            for clip in (video, audio):
                clip["in"] = round(na, 6)
                clip["duration"] = round(nb - na, 6)
                clip.setdefault("metadata", {})["shot_guard"] = {
                    "before": row["before"], "after": [round(na, 3), round(nb, 3)],
                    "actions": [x["kind"] for x in row["actions"]]}
        if row["actions"] or row["left"]:
            rows.append(row)
    cursor = 0.0
    for video, audio in zip(video_clips, audio_clips):
        video["start"] = audio["start"] = round(cursor, 6)
        cursor += float(video["duration"])
    kinds = [x["kind"] for r in rows for x in r["actions"]]
    metrics = {
        "fragments_fixed": sum(1 for k in kinds if "FRAGMENT" in k or k == "SHORT_CLIP_EXTENDED"),
        "cuts_moved": sum(1 for k in kinds if k.startswith("CUT_MOVED")),
        "fragments_left": sum(1 for r in rows for x in r["left"] if "FRAGMENT" in x["kind"]),
        "mid_motion_cuts_left": sum(1 for r in rows for x in r["left"] if x["kind"] == "MID_MOTION_LEFT"),
        "added_seconds": round(added, 3), "removed_seconds": round(removed, 3),
    }
    return {"schema": SCHEMA, "status": "PASS", "min_shot_seconds": min_shot,
            "rule": {"motion_window_seconds": MOTION_WINDOW_SECONDS, "settle_window_seconds": SETTLE_WINDOW_SECONDS,
                     "motion_high": f"max({MOTION_HIGH_ABS}, {MOTION_HIGH_RATIO} x clip median)",
                     "settled": f"max({SETTLE_ABS}, {SETTLE_RATIO} x clip median)",
                     "settle_max_seconds": max_move, "max_add_seconds": budget},
            "metrics": metrics, "units": rows, "runtime_seconds": round(cursor, 6)}
