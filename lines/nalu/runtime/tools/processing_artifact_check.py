#!/usr/bin/env python3
"""Processing artefacts on the finished cut: a smeared ("油腻") unit and drifting on-screen text (owner 2026-12-04).

焚骨宴 E01 on device ...0301 (cluster 2): the 「你们自己掂量」 shot (VU-005, 33-34 s) looked waxy and over-smoothed and
the line's caption moved on screen.  Cause: the S7 lock-off pass (clip_lockoff_stabilize) warped every frame by a
4.7-6.6 % zoom with changing translation and resampled it through a lossy intermediate -- fine detail fell to ~0.72
of the raw H3 clip -- and the caption H3 had burned into the picture moved with the warp (12 px sideways, 9 px down
in one second).  Owner rule: a visibly 「油腻」 shot or visibly drifting subtitles is REDONE in the final-fix round
(that unit's one redo, or a re-render without the offending processing); it is never released as is under the
default terms.  Two cheap measurements feed that rule:

* :func:`measure_detail` -- per unit of the cut, fine detail of the final picture vs the raw H3 clip it came from
  (Laplacian variance on the same source frames, our subtitle band left out, the raw frame resized to the final
  raster).  The whole render chain moves every unit's ratio the same way, so each unit is compared with the median of
  the units whose picture was NOT re-rendered per clip; a derived unit (lock-off / smooth / wobble stabilisation,
  push-in compensation) more than ``OILY_REL_MIN`` below that is OILY.
* :func:`drift_runs` -- OCR reads of the caption band (av_evidence_pack's 4 fps scan): consecutive reads of the same
  line form a run; a run whose box centre moves more than ``DRIFT_MIN_FRAC`` of the frame width (our subtitles are
  burned on the assembled episode and stay pixel-static: OCR jitter is 1-3 px) is SUBTITLE_DRIFT.

:func:`rows` joins both into the must-check list's ``processing_artifacts`` (unit, window, kind, derived);
final_fix_round.processing_artifact_findings turns them into findings: a derived unit -> PROCESSING_ARTIFACT (free
re-render of that unit without per-clip motion processing), drift on a unit nobody processed -> BURNED_TEXT (the
model's caption itself moves: paid redo).  Both are triggers of the round.  Pure functions except the frame reads.
"""
from __future__ import annotations

import difflib
import re
import statistics
from pathlib import Path
from typing import Any, Iterable

import contract_shapes as _shapes

SCHEMA = "nalu.processing_artifacts.v1"
#: derived unit detail ratio / median ratio of the untouched units below this = OILY (E01: VU-005 0.78, VU-002 0.84
#: through the old mp4v chain; untouched units 0.93-1.06 of their median)
OILY_REL_MIN = 0.85
DETAIL_SAMPLES = 8
EDGE_PAD_S = 0.2
#: our subtitle band (build_burnin_subtitles SUBTITLE_H3_BAND_V1 rows 0.71-0.87) left out of the detail measure
DETAIL_SKIP_BAND = (0.64, 0.90)
#: picture sources that were re-rendered per clip by motion processing (path markers of the AgentCut picture clip)
DERIVED_MARKERS = ("/_stabilized/", "/push_in_compensation/")
#: picture-only overlays the AgentCut builder applies last (clip metadata key -> {picture_source, ...})
OVERLAY_KEYS = ("burned_text_removal", "face_deshine")
#: drift: how far BOTH edges of a line's box move within one run, fraction of the frame width (E01 VU-005: 13 px of
#: 720 = 0.018; our static captions and an untouched H3 caption: <= 5 px -- OCR jitter, and a trailing comma read in
#: one frame and not the next moves one edge only)
DRIFT_MIN_FRAC = 0.010
DRIFT_MIN_READS = 3
DRIFT_GAP_S = 0.6
DRIFT_SAME_TEXT = 0.6
DRIFT_WIDTH_TOL = 0.15
DRIFT_BAND_Y = (0.55, 0.95)


# ------------------------------------------------------------------------------------------------ oily
def _source_id(clip: dict[str, Any]) -> str:
    meta = clip.get("metadata") if isinstance(clip.get("metadata"), dict) else {}
    uid = str(meta.get("source_id") or "")
    if uid:
        return uid
    cid = str(clip.get("id") or "")
    return cid[:-len("-VIDEO")] if cid.endswith("-VIDEO") else cid


def picture_clips(project: dict[str, Any]) -> list[dict[str, Any]]:
    """[{unit_id, source, start, in, duration, derived}] of the AgentCut picture track."""
    out = []
    for track in ((project or {}).get("timeline") or {}).get("videoTracks") or []:
        for clip in track.get("clips") or []:
            uid = _source_id(clip)
            if not uid:
                continue
            src = str(clip.get("source") or "")
            meta = clip.get("metadata") if isinstance(clip.get("metadata"), dict) else {}
            # a picture-only overlay applied after the motion processing (local text removal, face de-shine) keeps
            # the clip derived when the picture it started from was (its ``picture_source``)
            chain = [src] + [str((meta.get(k) or {}).get("picture_source") or "") for k in OVERLAY_KEYS
                             if isinstance(meta.get(k), dict)]
            out.append({"unit_id": uid, "source": src, "start": float(clip.get("start") or 0.0),
                        "in": float(clip.get("in") or 0.0), "duration": float(clip.get("duration") or 0.0),
                        "derived": any(m in c.replace("\\", "/") for c in chain for m in DERIVED_MARKERS)})
    return out


def _detail(frame: Any) -> float:
    import cv2  # noqa: PLC0415
    import numpy as np  # noqa: PLC0415
    grey = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY) if frame.ndim == 3 else frame
    h = grey.shape[0]
    keep = np.ones(h, dtype=bool)
    keep[int(DETAIL_SKIP_BAND[0] * h):int(DETAIL_SKIP_BAND[1] * h)] = False
    return float(cv2.Laplacian(grey.astype(np.float32), cv2.CV_32F)[keep].var())


def _grab(cap: Any, t: float, fps: float) -> Any:
    import cv2  # noqa: PLC0415
    cap.set(cv2.CAP_PROP_POS_FRAMES, max(0, int(round(t * fps))))
    ok, frame = cap.read()
    return frame if ok else None


def unit_detail_ratio(final_cap: Any, final_fps: float, raw: Path, clip: dict[str, Any],
                      samples: int = DETAIL_SAMPLES) -> float | None:
    """Median over sampled frames of final detail / raw detail for one picture clip (None when not measurable)."""
    import cv2  # noqa: PLC0415
    cap = cv2.VideoCapture(str(raw))
    try:
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 24.0)
        a, d = clip["start"], clip["duration"]
        if d <= 2 * EDGE_PAD_S:
            return None
        ratios = []
        for k in range(samples):
            t = a + EDGE_PAD_S + (d - 2 * EDGE_PAD_S) * k / max(1, samples - 1)
            fin = _grab(final_cap, t, final_fps)
            src = _grab(cap, clip["in"] + (t - a), fps)
            if fin is None or src is None:
                continue
            if src.shape[:2] != fin.shape[:2]:
                src = cv2.resize(src, (fin.shape[1], fin.shape[0]), interpolation=cv2.INTER_AREA)
            base = _detail(src)
            if base > 1e-6:
                ratios.append(_detail(fin) / base)
        return round(float(statistics.median(ratios)), 3) if ratios else None
    finally:
        cap.release()


def classify_detail(units: list[dict[str, Any]], rel_min: float = OILY_REL_MIN) -> dict[str, Any]:
    """Rows {unit_id, derived, ratio} -> each with ``relative`` (ratio / median of the untouched units) and the OILY
    flag on derived units below ``rel_min``.  Pure."""
    plain = [float(u["ratio"]) for u in units if u.get("ratio") is not None and not u.get("derived")]
    if not plain:
        return {"status": "NO_UNTOUCHED_BASELINE", "units": units, "flagged": []}
    base = statistics.median(plain)
    flagged = []
    for u in units:
        if u.get("ratio") is None or base <= 0:
            continue
        u["relative"] = round(float(u["ratio"]) / base, 3)
        if u.get("derived") and u["relative"] < rel_min:
            u["oily"] = True
            flagged.append(u["unit_id"])
    return {"status": "MEASURED", "baseline_ratio": round(base, 3), "rel_min": rel_min, "units": units,
            "flagged": flagged}


def measure_detail(final_video: Path, project: dict[str, Any], video_dir: Path) -> dict[str, Any]:
    """Per-unit detail of the cut vs the raw H3 clip (``video_dir/<unit>.mp4``), classified (:func:`classify_detail`).
    Measures every unit with a raw clip on disk (derived or not -- the untouched ones are the baseline)."""
    import cv2  # noqa: PLC0415
    clips = picture_clips(project)
    if not clips or not Path(final_video).is_file():
        return {"status": "NOT_MEASURED"}
    cap = cv2.VideoCapture(str(final_video))
    try:
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 24.0)
        units = []
        for clip in clips:
            raw = Path(video_dir) / f"{clip['unit_id']}.mp4"
            if not raw.is_file():
                continue
            units.append({"unit_id": clip["unit_id"], "derived": clip["derived"],
                          "window": [round(clip["start"], 3), round(clip["start"] + clip["duration"], 3)],
                          "ratio": unit_detail_ratio(cap, fps, raw, clip)})
    finally:
        cap.release()
    out = classify_detail(units)
    out["schema"] = SCHEMA
    out["derived_units"] = sorted({c["unit_id"] for c in clips if c["derived"]})
    out["segments"] = [{"unit_id": c["unit_id"], "output_start": round(c["start"], 3),
                        "output_end": round(c["start"] + c["duration"], 3)} for c in clips]
    return out


# ------------------------------------------------------------------------------------------------ drift
def _same(a: str, b: str) -> bool:
    return difflib.SequenceMatcher(None, a, b).ratio() >= DRIFT_SAME_TEXT


#: PROP_TEXT_NOT_CAPTION_DRIFT_V1 (El hombre de España E01 VU-003 42-43 s, 2026-12-15: the handwriting 「Ri315」 on a
#: held hotel note drifted 22 px with the hand and was held as SUBTITLE_DRIFT -> BURN_UNRESOLVED): a drift run is a
#: prop's writing, not a caption, when its text is the written text of a ledger prop (and no piece of our lines) or
#: its centre lies outside our subtitle band (owner 2026-11-30: prop text releases).  Flagged ``prop_text``.
PROP_TEXT_LEDGER = "LEDGER_PROP_TEXT"
PROP_TEXT_OUTSIDE_BAND = "OUTSIDE_SUBTITLE_BAND"
_SEGMENT = re.compile(r"[a-z]+|\d+|[\u4e00-\u9fff]+")


#: a prop description that says the prop carries writing (a note's handwriting, a printed letterhead, names, words)
PROP_WRITING_WORDS = re.compile(
    r"手写|写着|写有|写下|写上|落笔|字迹|笔迹|印刷|印着|印有|抬头|签名|署名|名字|姓名|号码|房号|字样|文字|题字|刻字|"
    r"\b(?:written|writes?|writing|handwrit\w*|printed|print|letterhead|lettering|inscri\w*|signature|signed|"
    r"words?|names?|numbers?|reads?|says)\b", re.I)


def ledger_prop_texts(contract: Any) -> list[str]:
    """PROP_TEXT_NOT_CAPTION_DRIFT_V1: the descriptions of the contract's ledger props that carry writing (reference
    cards and the shots' own prop rows): the text a drifting read is compared with.  [] when none.  Pure."""
    contract = _shapes.normalise(contract)
    rows: list[dict[str, Any]] = []
    props = contract.get("props")
    if isinstance(props, dict):
        rows += [c for c in props.get("reference_cards") or [] if isinstance(c, dict)]
    elif isinstance(props, list):
        rows += [c for c in props if isinstance(c, dict)]
    for shot in contract.get("shots") or []:
        spec = shot.get("prompt_spec") if isinstance(shot, dict) and isinstance(shot.get("prompt_spec"), dict) else {}
        cont = spec.get("continuity") if isinstance(spec.get("continuity"), dict) else {}
        rows += [r for r in (spec.get("props") or []) + (cont.get("props") or []) if isinstance(r, dict)]
    out: list[str] = []
    for row in rows:
        text = " ".join(str(row.get(k) or "") for k in ("description", "description_en", "what_en", "note",
                                                         "written_text", "text"))
        if text.strip() and PROP_WRITING_WORDS.search(text) and text not in out:
            out.append(text)
    return out


def _flat(text: Any) -> str:
    return re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "", str(text or "").lower())


def _segments(text: Any) -> list[str]:
    return _SEGMENT.findall(str(text or "").lower())


def _inside(text: Any, haystack: str) -> bool:
    """Every letter / digit / CJK segment of ``text`` (>= 3 characters in all) is found in ``haystack`` (flattened)."""
    segs = [s for s in _segments(text) if len(s) >= 2 or s.isdigit()]
    return bool(segs) and sum(len(s) for s in segs) >= 3 and all(s in haystack for s in segs)


def prop_text_reason(text: Any, yc: float | None, *, prop_texts: Iterable[Any] = (), line_text: str = "",
                     caption_band: tuple[float, float] | None = None) -> str:
    """PROP_TEXT_NOT_CAPTION_DRIFT_V1: LEDGER_PROP_TEXT / OUTSIDE_SUBTITLE_BAND when a drifting read is a prop's
    writing, else ''.  A read that is a piece of our own lines is always a caption.  Pure."""
    lines = _flat(line_text)
    if lines and _inside(text, lines):
        return ""
    for prop in prop_texts or ():
        if _inside(text, _flat(prop)):
            return PROP_TEXT_LEDGER
    if caption_band and yc is not None and not (caption_band[0] <= yc <= caption_band[1]):
        return PROP_TEXT_OUTSIDE_BAND
    return ""


def drift_runs(reads: Iterable[tuple[float, str, float, float, float, float]], *, width: int = 720,
               height: int = 1280, min_frac: float = DRIFT_MIN_FRAC, prop_texts: Iterable[Any] = (),
               line_text: str = "", caption_band: tuple[float, float] | None = None) -> list[dict[str, Any]]:
    """OCR reads (t, text, x0, y0, x1, y1; geometry as frame fractions) in the caption band -> runs of the same line
    whose box centre moves more than ``min_frac`` of the frame width: [{start, end, text, reads, drift_px, dx_px,
    dy_px}].  A read whose box width is off the run's median by more than DRIFT_WIDTH_TOL (a partial read) is left
    out of the spread.  A run that is a prop's writing (:func:`prop_text_reason` with ``prop_texts`` -- the ledger
    props' written text --, ``line_text`` -- our lines -- and ``caption_band`` -- our caption rows' centre-y range)
    carries ``prop_text`` (PROP_TEXT_NOT_CAPTION_DRIFT_V1).  Pure."""
    prop_texts = [str(p) for p in prop_texts or () if str(p or "").strip()]
    runs: list[dict[str, Any]] = []
    for t, text, x0, y0, x1, y1 in sorted(reads, key=lambda r: r[0]):
        yc = (y0 + y1) / 2
        if not text or not (DRIFT_BAND_Y[0] <= yc <= DRIFT_BAND_Y[1]):
            continue
        row = (t, (x0 + x1) / 2, yc, x0, y0, x1, y1)
        run = next((r for r in reversed(runs) if t - r["last"] <= DRIFT_GAP_S and _same(r["text"], text)), None)
        if run is None:
            runs.append({"text": text, "last": t, "rows": [row]})
        else:
            run["rows"].append(row)
            run["last"] = t
    out = []
    for run in runs:
        rows_ = run["rows"]
        if len(rows_) < DRIFT_MIN_READS:
            continue
        mw = statistics.median(r[5] - r[3] for r in rows_)
        rows_ = [r for r in rows_ if mw > 0 and abs((r[5] - r[3]) - mw) / mw <= DRIFT_WIDTH_TOL]
        if len(rows_) < DRIFT_MIN_READS:
            continue
        # a move is both edges moving: min over the two edges of each axis (a punctuation mark read in one frame and
        # not the next moves one edge only)
        # ... and its centre moving too: an OCR box that only widens / narrows around a static caption moves both
        # edges in opposite directions with the centre still (Mac line L03 E01 cue 10: our own static caption read
        # as a 9 px drift and held the release)
        dx_px = min(_spread([r[3] for r in rows_]), _spread([r[5] for r in rows_]), _spread([r[1] for r in rows_])) * width
        dy_px = min(_spread([r[4] for r in rows_]), _spread([r[6] for r in rows_]), _spread([r[2] for r in rows_])) * height
        spread = max(dx_px, dy_px)
        if spread < min_frac * width:
            continue
        prop = prop_text_reason(run["text"], statistics.median(r[2] for r in rows_), prop_texts=prop_texts,
                                line_text=line_text, caption_band=caption_band)
        out.append({"start": round(rows_[0][0], 2), "end": round(rows_[-1][0] + 0.25, 2), "text": run["text"][:24],
                    "reads": len(rows_), "drift_px": round(spread, 1), "dx_px": round(dx_px, 1),
                    "dy_px": round(dy_px, 1), **({"prop_text": prop} if prop else {})})
    return out


def _spread(values: list[float]) -> float:
    """max - min, without the most extreme read at each end once there are 6 reads or more (OCR outliers)."""
    v = sorted(values)
    if len(v) >= 6:
        v = v[1:-1]
    return v[-1] - v[0] if v else 0.0


# ------------------------------------------------------------------------------------------------ join
def _unit_at(segments: list[dict[str, Any]], window: list[float]) -> str | None:
    a, b = float(window[0]), float(window[1])
    best, overlap = None, 0.0
    for seg in segments or []:
        o = min(b, float(seg["output_end"])) - max(a, float(seg["output_start"]))
        if o > overlap:
            best, overlap = str(seg["unit_id"]), o
    return best


def rows(detail: dict[str, Any] | None, drift: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """The must-check list's ``processing_artifacts``: OILY units of :func:`measure_detail` and SUBTITLE_DRIFT runs
    (mapped to their unit with the detail measurement's segments), each with ``derived``.  Pure."""
    detail = detail if isinstance(detail, dict) else {}
    derived = set(detail.get("derived_units") or [])
    out = []
    for u in detail.get("units") or []:
        if u.get("oily"):
            out.append({"kind": "OILY", "unit_id": u["unit_id"], "window": u.get("window"), "derived": True,
                        "ratio": u.get("ratio"), "relative": u.get("relative"),
                        "baseline_ratio": detail.get("baseline_ratio")})
    for run in drift or []:
        window = [run.get("start"), run.get("end")]
        if window[0] is None or window[1] is None:
            continue
        uid = _unit_at(detail.get("segments") or [], window)
        out.append({"kind": "SUBTITLE_DRIFT", "window": window, "text": run.get("text"),
                    "drift_px": run.get("drift_px"), **({"unit_id": uid} if uid else {}),
                    **({"prop_text": run["prop_text"]} if run.get("prop_text") else {}),  # PROP_TEXT_NOT_CAPTION_DRIFT_V1
                    "derived": bool(uid and uid in derived) if detail.get("segments") else None})
    return out
