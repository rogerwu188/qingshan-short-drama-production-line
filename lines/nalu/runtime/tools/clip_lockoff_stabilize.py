#!/usr/bin/env python3
"""clip_lockoff_stabilize.py — turn an already-generated unit clip into a locked-off shot, or smooth it.

Roger 2026-10-30 (E12 成片审看, item 2): dialogue units default to static / locked-off camera; clips that
are already paid for get a stabilisation pass instead of a reroll (no identical-prompt reroll, K130).

Two modes, chosen per clip from the measured camera path (camera_motion_metrics.frame_transforms):

  LOCK_OFF   cancel the cumulative global similarity motion (translation + rotation + scale) relative to the
             first frame, warp every frame back onto the first frame's framing, crop to the region that stays
             valid in every frame, rescale to the output size.  Chosen when the crop needed is <= --max-crop
             (default 20 % per axis).  The result is what a tripod would have recorded: the scene content
             (actors, cloth, petals) still moves, the frame does not.
  SMOOTH     when lock-off would crop more than --max-crop (a long dolly), keep the slow intended move and
             remove only jitter / direction reversals: the camera path is low-pass filtered (moving average
             over --smooth-seconds, default 1.0 s) and each frame is warped by (smoothed - measured), with
             the same common-valid-region crop.  This is the vidstab idea done on the measured similarity
             path; ffmpeg's libvidstab is not in the default build (see --engine ffmpeg-vidstab for the
             brew ffmpeg-full binary when present).
  NONE       the clip is already locked-off; copied through untouched.

Background-only tracking (2026-11-21, KO E05 on device ...0080, "the person AND the background move together"):
the camera path used to be fitted to features over the WHOLE frame, so on a medium / close shot the tracker locked
onto the actor; LOCK_OFF then pinned the swaying actor and moved the whole set with him.  Synthetic proof: a still
textured set with an actor swaying 18 px -> the old pass output a set moving 40 px peak to peak; on the huayuan E04
clips 8 of 11 "stabilised" copies measured a set coupled to the actor (Pearson 0.65-0.94) whose raw take was still.
Now the path is measured on the set only (people masked: camera_motion_metrics.background_mask), a clip whose set is
still (tools/h3_camera_wobble excursion < 0.8 % of the width) or cannot be measured passes through untouched
(SET_ALREADY_STILL / BACKGROUND_NOT_MEASURABLE), and an output whose set moves more than the source's is discarded
(REGRESSION_GUARD ..._set_...).  ``--whole-frame`` restores the old tracking.

Audio is copied bit-exact (``-c:a copy``); the video stream is re-encoded with libx264 at --crf (default 16)
and the source fps.  Nothing is written over the source clip; outputs go to --out-dir/<name>.mp4 plus a
provenance JSON per clip recording mode, measured path extent, crop %, source and output sha256, and the
before/after camera metrics so the S7 integration can bind them.

Face guard: when --face-guard is on (default), faces are detected (InsightFace buffalo_l if importable,
else OpenCV Haar) on sampled source frames; if the lock-off crop would cut into any detected face box the
clip falls back to SMOOTH and the provenance says FACE_GUARD_FALLBACK.

Resample quality (2026-12-04, 焚骨宴 E01 VU-005 on device ...0301: the owner saw the 「你们自己掂量」 shot turn
「油腻」 -- waxy, over-smoothed -- and the line's H3-burned caption drift on screen).  The LOCK_OFF render warped every
frame by 4.7-6.6 % zoom plus 15-45 px of changing translation, wrote it through an OpenCV ``mp4v`` intermediate
(MPEG-4 part 2, ~10 % detail loss on its own) and upscaled the 6 % crop back with a second Lanczos pass: fine
detail (Laplacian variance) fell to 0.72 x the source, and the caption H3 had baked into the frame moved 12 px
sideways and 9 px down inside one second.  Now:

  * frames go to x264 as lossless raw video over a pipe (no mp4v generation in between);
  * the effective magnification of a render (crop rescale x the correction's own scale, any frame) is capped at
    ``MAX_ZOOM`` (1.04): a lock-off / smooth that needs more passes the clip through untouched (ZOOM_CAP_...);
  * after the render the output's fine detail is compared with the source's (Laplacian variance on the same frames,
    the source resized to the output raster): below ``DETAIL_MIN_RATIO`` (0.85) the render is discarded like any
    other regression (REGRESSION_GUARD_DETAIL_...), and the measured ratio is in the provenance (``detail``);
  * ``--skip-unit`` (the S7 caller passes the units whose kept take carries model-burned text) never warps a clip
    with text baked into the picture: warping moves the text (BURNED_TEXT_IN_PICTURE).  Our own subtitles are burned
    on the assembled episode after every per-clip pass, so they are pixel-static.

Usage
  clip_lockoff_stabilize.py --clip <in.mp4> [--clip ...] --out-dir <dir> [--max-crop 0.20]
                            [--smooth-seconds 1.0] [--out-size 720x1280] [--force-mode LOCK_OFF|SMOOTH]
  clip_lockoff_stabilize.py --clips-dir <dir> --timeline <release_timeline.json> --out-dir <dir>
  Exit 0 when every clip produced an output; 1 on any failure.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import camera_motion_metrics as cmm  # noqa: E402

SCHEMA = "nalu.clip_lockoff_stabilize.v1"
FFMPEG = os.environ.get("NALU_FFMPEG", "ffmpeg")
#: largest effective magnification a render may apply to any frame (crop rescale x correction scale); beyond it the
#: resample is visible ("油腻", 焚骨宴 E01 VU-005: 1.047-1.066) and the clip passes through untouched
MAX_ZOOM = 1.04
#: output fine detail / source fine detail (Laplacian variance, same frames, same raster) below this = discarded
DETAIL_MIN_RATIO = 0.85
DETAIL_SAMPLES = 8


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# --------------------------------------------------------------------------- camera path
def cumulative_path(deltas: list[dict[str, Any]]) -> list[tuple[float, float, float, float]]:
    """(x, y, logscale, theta) of frame i relative to frame 0 (native pixels); frame 0 = (0,0,0,0)."""
    x = y = z = th = 0.0
    path = [(0.0, 0.0, 0.0, 0.0)]
    for d in deltas:
        x += float(d["dx"]); y += float(d["dy"]); z += float(d["dlogscale"]); th += float(d["dtheta"])
        path.append((x, y, z, th))
    return path


def smooth_path(path: list[tuple[float, float, float, float]], window: int) -> list[tuple[float, float, float, float]]:
    if window <= 1:
        return list(path)
    arr = np.array(path, dtype=np.float64)
    out = np.empty_like(arr)
    half = window // 2
    for i in range(len(arr)):
        lo, hi = max(0, i - half), min(len(arr), i + half + 1)
        out[i] = arr[lo:hi].mean(axis=0)
    return [tuple(map(float, row)) for row in out]


def similarity_matrix(dx: float, dy: float, logscale: float, theta: float, cx: float, cy: float) -> np.ndarray:
    """2x3 matrix mapping the first-frame coordinate system to the current frame (about the frame centre)."""
    s = math.exp(logscale)
    c, sn = math.cos(theta), math.sin(theta)
    a, b = s * c, s * sn
    # p' = R*(p - C) + C + t
    m = np.array([[a, -b, cx - a * cx + b * cy + dx],
                  [b, a, cy - b * cx - a * cy + dy]], dtype=np.float64)
    return m


def invert_affine(m: np.ndarray) -> np.ndarray:
    full = np.vstack([m, [0.0, 0.0, 1.0]])
    return np.linalg.inv(full)[:2]


def valid_region(correction: list[np.ndarray], width: int, height: int) -> tuple[int, int, int, int]:
    """Largest axis-aligned rectangle (x0, y0, x1, y1) that stays inside every warped frame.

    Each correction maps source → stabilised; the stabilised frame is valid where the inverse lands inside
    the source.  Conservative estimate from the four warped source corners: the intersection over frames of
    the inscribed rectangle of the warped quadrilateral."""
    x0, y0, x1, y1 = 0.0, 0.0, float(width), float(height)
    corners = np.array([[0, 0], [width, 0], [width, height], [0, height]], dtype=np.float64)
    for m in correction:
        pts = (m[:, :2] @ corners.T).T + m[:, 2]
        # inscribed rectangle of a (nearly rectangular) quad: take the inner-most of each edge's two endpoints
        left = max(pts[0, 0], pts[3, 0]); right = min(pts[1, 0], pts[2, 0])
        top = max(pts[0, 1], pts[1, 1]); bottom = min(pts[2, 1], pts[3, 1])
        x0, y0, x1, y1 = max(x0, left), max(y0, top), min(x1, right), min(y1, bottom)
    x0, y0 = int(math.ceil(x0)), int(math.ceil(y0))
    x1, y1 = int(math.floor(x1)), int(math.floor(y1))
    return x0, y0, max(x1, x0 + 1), max(y1, y0 + 1)


def fit_aspect(region: tuple[int, int, int, int], width: int, height: int, aspect_w: int, aspect_h: int) -> tuple[int, int, int, int]:
    """Shrink the valid region to the output aspect ratio, centred, so the rescale does not distort."""
    x0, y0, x1, y1 = region
    rw, rh = x1 - x0, y1 - y0
    target = aspect_w / aspect_h
    if rw / rh > target:  # too wide
        nw = int(math.floor(rh * target)); dx = (rw - nw) // 2
        x0, x1 = x0 + dx, x0 + dx + nw
    else:
        nh = int(math.floor(rw / target)); dy = (rh - nh) // 2
        y0, y1 = y0 + dy, y0 + dy + nh
    return x0, y0, x1, y1


# --------------------------------------------------------------------------- faces
_FACE_APP = None


def detect_faces(frame_bgr: np.ndarray) -> list[tuple[int, int, int, int]]:
    global _FACE_APP
    try:
        if _FACE_APP is None:
            from insightface.app import FaceAnalysis  # type: ignore
            app = FaceAnalysis(name="buffalo_l", providers=["CPUExecutionProvider"])
            app.prepare(ctx_id=-1, det_size=(640, 640))
            _FACE_APP = app
        faces = _FACE_APP.get(frame_bgr)
        return [tuple(int(v) for v in f.bbox) for f in faces if float(getattr(f, "det_score", 1.0)) >= 0.5]
    except Exception:  # noqa: BLE001 — fall back to Haar
        if _FACE_APP is None:
            _FACE_APP = False
    cascade = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
    grey = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY)
    boxes = cascade.detectMultiScale(grey, scaleFactor=1.1, minNeighbors=5, minSize=(40, 40))
    return [(int(x), int(y), int(x + w), int(y + h)) for (x, y, w, h) in boxes]


def face_boxes_sampled(path: Path, frame_count: int, *, samples: int = 6) -> list[dict[str, Any]]:
    cap = cv2.VideoCapture(str(path))
    idxs = sorted({int(round(i * (frame_count - 1) / max(1, samples - 1))) for i in range(samples)})
    out = []
    for idx in idxs:
        cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
        ok, frame = cap.read()
        if not ok:
            continue
        for box in detect_faces(frame):
            out.append({"frame": idx, "box": list(box)})
    cap.release()
    return out


def crop_cuts_face(region: tuple[int, int, int, int], faces: list[dict[str, Any]], corrections: list[np.ndarray]) -> bool:
    x0, y0, x1, y1 = region
    for f in faces:
        m = corrections[min(f["frame"], len(corrections) - 1)]
        bx0, by0, bx1, by1 = f["box"]
        pts = np.array([[bx0, by0], [bx1, by0], [bx1, by1], [bx0, by1]], dtype=np.float64)
        warped = (m[:, :2] @ pts.T).T + m[:, 2]
        wx0, wy0 = warped[:, 0].min(), warped[:, 1].min()
        wx1, wy1 = warped[:, 0].max(), warped[:, 1].max()
        if wx0 < x0 or wy0 < y0 or wx1 > x1 or wy1 > y1:
            return True
    return False


# --------------------------------------------------------------------------- resample quality
def max_zoom(corrections: list[np.ndarray], region: tuple[int, int, int, int], width: int, height: int,
             out_size: tuple[int, int]) -> float:
    """Largest effective magnification over the frames: the crop's rescale to ``out_size`` (relative to a plain
    full-frame rescale) times the correction's own scale (a zoom-in correction keeps the corners outside the frame,
    so it needs no crop but still magnifies)."""
    x0, y0, x1, y1 = region
    crop_scale = max(width / max(1, x1 - x0), height / max(1, y1 - y0))
    scale = max([math.hypot(float(m[0, 0]), float(m[1, 0])) for m in corrections] or [1.0])
    return round(crop_scale * max(1.0, scale), 4)


def _laplacian_var(frame: np.ndarray) -> float:
    grey = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY) if frame.ndim == 3 else frame
    return float(cv2.Laplacian(grey, cv2.CV_64F).var())


def detail_ratio(src: Path, dst: Path, samples: int = DETAIL_SAMPLES) -> dict[str, Any]:
    """Fine detail kept by a render: median over sampled frames of Laplacian variance (output) / (source resized
    to the output raster, INTER_AREA).  1.0 = as sharp as the source; a warp + rescale chain that smears the
    picture ("油腻") measures well below."""
    ca, cb = cv2.VideoCapture(str(src)), cv2.VideoCapture(str(dst))
    try:
        n = int(min(ca.get(cv2.CAP_PROP_FRAME_COUNT) or 0, cb.get(cv2.CAP_PROP_FRAME_COUNT) or 0))
        if n <= 0:
            return {"status": "NOT_MEASURED"}
        idxs = sorted({int(round(i * (n - 1) / max(1, samples - 1))) for i in range(samples)})
        ratios = []
        for idx in idxs:
            ca.set(cv2.CAP_PROP_POS_FRAMES, idx)
            cb.set(cv2.CAP_PROP_POS_FRAMES, idx)
            ok_a, fa = ca.read()
            ok_b, fb = cb.read()
            if not (ok_a and ok_b):
                continue
            if fa.shape[:2] != fb.shape[:2]:
                fa = cv2.resize(fa, (fb.shape[1], fb.shape[0]), interpolation=cv2.INTER_AREA)
            base = _laplacian_var(fa)
            if base > 1e-6:
                ratios.append(_laplacian_var(fb) / base)
    finally:
        ca.release()
        cb.release()
    if not ratios:
        return {"status": "NOT_MEASURED"}
    return {"status": "MEASURED", "ratio": round(float(np.median(ratios)), 3), "samples": len(ratios),
            "min_ratio": DETAIL_MIN_RATIO}


# --------------------------------------------------------------------------- stabilise one clip
def _wobble_detector():
    try:
        engine_tools = Path(__file__).resolve().parents[4] / "tools"
        if str(engine_tools) not in sys.path:
            sys.path.insert(0, str(engine_tools))
        import h3_camera_wobble as _wob  # noqa: PLC0415
        return _wob
    except Exception:  # noqa: BLE001
        return None


def background_excursion(path: Path) -> dict[str, Any]:
    """The SET's own motion in a clip (tools/h3_camera_wobble.detect, people masked out): status + excursion %."""
    wob = _wobble_detector()
    if wob is None:
        return {"status": "FAIL_OPEN", "error": "h3_camera_wobble unavailable"}
    return wob.summary(wob.detect(path))


def _set_still(row: dict[str, Any] | None) -> bool:
    """The set's own motion stays under the wobble excursion floor (a measured CLEAN take)."""
    wob = _wobble_detector()
    if not row or wob is None or row.get("status") not in ("CLEAN", "WOBBLE"):
        return False
    return float(row.get("excursion_pct") or 0.0) < wob.EXCURSION_MIN_PCT


def stabilize_clip(src: Path, out_dir: Path, *, max_crop: float = 0.20, smooth_seconds: float = 1.0,
                   out_size: tuple[int, int] = (720, 1280), crf: int = 16, force_mode: str | None = None,
                   face_guard: bool = True, work_width: int = 384, background_only: bool = True,
                   wobble_repair: bool = False, skip_reason: str | None = None) -> dict[str, Any]:
    """Background-only by default (2026-11-21, KO E05 on device ...0080: the whole-frame tracker locked onto the
    swaying actor, and LOCK_OFF pinned the actor and moved the whole set with him).  The camera path is measured on
    the SET (people masked out, camera_motion_metrics.background_mask); a clip whose set is already still -- or
    shows too little set to measure -- passes through untouched; after the render, a clip whose set moves MORE than
    in the source (h3_camera_wobble excursion) is discarded like any other regression.  ``wobble_repair`` (an S6
    wobble the retry did not clear): the median-speed LOCKED_OFF shortcut is skipped -- a back-and-forth wobble has a
    near-zero median speed -- and the S7 caller caps the crop at 5 %."""
    out_dir.mkdir(parents=True, exist_ok=True)
    dst = out_dir / src.name
    prov_path = out_dir / f"{src.stem}.stabilize.json"
    params = {"max_crop": max_crop, "smooth_seconds": smooth_seconds, "out_size": list(out_size), "crf": crf,
              "face_guard": face_guard, "background_only": background_only, "wobble_repair": wobble_repair,
              "max_zoom": MAX_ZOOM, "detail_min_ratio": DETAIL_MIN_RATIO, "skip_reason": skip_reason,
              "render": "rawvideo_pipe_x264"}
    if prov_path.is_file() and dst.is_file():
        # idempotent re-entry (S7 re-run after a repair): same source bytes, same parameters, output intact -> reuse
        try:
            prior = json.loads(prov_path.read_text(encoding="utf-8"))
        except ValueError:
            prior = {}
        if (prior.get("source_sha256") == sha256_file(src) and prior.get("params") == params
                and prior.get("output_sha256") == sha256_file(dst)):
            return dict(prior, reused=True)
    if skip_reason and force_mode is None:
        # model-burned text baked into the picture (S7 caller): a warp would move it on screen -- never touched
        return _passthrough_only(src, dst, prov_path, params, out_size, crf, [skip_reason])
    mask, mask_note = (cmm.background_mask(src, work_width=work_width) if background_only
                       else (None, {"status": "WHOLE_FRAME_REQUESTED"}))
    tf = cmm.frame_transforms(src, work_width=work_width, feature_mask=mask)
    before = cmm.summarise(src, tf)
    fps, width, height, frames = tf["fps"], tf["width"], tf["height"], tf["frames"]
    path = cumulative_path(tf["deltas"])
    cx, cy = width / 2.0, height / 2.0

    def corrections_for(target: list[tuple[float, float, float, float]]) -> list[np.ndarray]:
        rows = []
        for measured, wanted in zip(path, target):
            m_meas = similarity_matrix(*measured, cx, cy)       # frame0 → frame i
            m_want = similarity_matrix(*wanted, cx, cy)          # frame0 → wanted framing of frame i
            # source pixel p_i = m_meas(p0); stabilised pixel q = m_want(p0) → q = m_want(inv(m_meas)(p_i))
            inv = invert_affine(m_meas)
            full = np.vstack([m_want, [0, 0, 1]]) @ np.vstack([inv, [0, 0, 1]])
            rows.append(full[:2])
        return rows

    # ---- LOCK_OFF candidate: every frame back to frame 0
    lock_target = [(0.0, 0.0, 0.0, 0.0)] * len(path)
    lock_corr = corrections_for(lock_target)
    lock_region = valid_region(lock_corr, width, height)
    crop_x = 1.0 - (lock_region[2] - lock_region[0]) / width
    crop_y = 1.0 - (lock_region[3] - lock_region[1]) / height
    faces = face_boxes_sampled(src, frames) if face_guard else []
    reasons: list[str] = []
    mode = force_mode
    if mode is None:
        if background_only and mask is None:
            # the set cannot be told apart from the people: never let the actor's motion steer the frame
            mode = "NONE"; reasons.append(f"BACKGROUND_NOT_MEASURABLE_{mask_note.get('status')}")
        elif before.get("locked_off") and not wobble_repair:
            mode = "NONE"; reasons.append("ALREADY_LOCKED_OFF")
        elif background_only and _set_still(set_source := background_excursion(src)):
            # the people move, the set does not: nothing for a stabiliser to cancel
            mode = "NONE"; reasons.append(f"SET_ALREADY_STILL_{set_source.get('excursion_pct')}PCT")
        elif max(crop_x, crop_y) <= max_crop:
            mode = "LOCK_OFF"
            if faces and crop_cuts_face(fit_aspect(lock_region, width, height, *out_size), faces, lock_corr):
                mode = "SMOOTH"; reasons.append("FACE_GUARD_FALLBACK")
        else:
            mode = "SMOOTH"; reasons.append(f"LOCK_OFF_CROP_{max(crop_x, crop_y):.3f}_OVER_{max_crop}")
    if mode == "SMOOTH":
        window = max(3, int(round(smooth_seconds * fps)) | 1)
        target = smooth_path(path, window)
        corr = corrections_for(target)
        region = valid_region(corr, width, height)
    elif mode == "LOCK_OFF":
        corr, region = lock_corr, lock_region
    else:
        corr, region = [], (0, 0, width, height)
    region = fit_aspect(region, width, height, *out_size)
    crop = {"x_pct": round(100 * (1 - (region[2] - region[0]) / width), 2),
            "y_pct": round(100 * (1 - (region[3] - region[1]) / height), 2),
            "region": list(region)}
    # E12 batch (2026-10-30): SMOOTH on a large generated dolly/arc/track (path extent ~ a frame width, parallax,
    # actors dominating the tracked features) needed 22-94 % crops and often ADDED reversals.  The crop cap
    # applies to SMOOTH too; a smooth that must crop more than --max-crop is not a repair, so the clip passes
    # through untouched (NONE) and the provenance says why.  A regression guard after the render does the same.
    if mode == "SMOOTH" and max(crop["x_pct"], crop["y_pct"]) > 100 * max_crop and force_mode is None:
        reasons.append(f"SMOOTH_CROP_{max(crop['x_pct'], crop['y_pct']):.1f}PCT_OVER_{100 * max_crop:g}")
        mode = "NONE"
        corr, region = [], fit_aspect((0, 0, width, height), width, height, *out_size)
        crop = {"x_pct": 0.0, "y_pct": 0.0, "region": list(region)}

    zoom = max_zoom(corr, region, width, height, out_size) if mode in ("LOCK_OFF", "SMOOTH") else 1.0
    if mode in ("LOCK_OFF", "SMOOTH") and zoom > MAX_ZOOM and force_mode is None:
        # 焚骨宴 E01 VU-005 (2026-12-04): a 4.7-6.6 % per-frame magnification read as a waxy, smeared shot
        reasons.append(f"ZOOM_CAP_{zoom:.3f}_OVER_{MAX_ZOOM:g}")
        mode = "NONE"
        corr, region = [], fit_aspect((0, 0, width, height), width, height, *out_size)
        crop = {"x_pct": 0.0, "y_pct": 0.0, "region": list(region)}

    def passthrough() -> None:
        """NONE: the source bytes when the raster already matches (no generation loss), else a rescale; audio copied."""
        if (width, height) == out_size:
            shutil.copyfile(src, dst)
            return
        cmd = [FFMPEG, "-y", "-loglevel", "error", "-i", str(src), "-vf", f"scale={out_size[0]}:{out_size[1]}:flags=lanczos",
               "-c:v", "libx264", "-preset", "slow", "-crf", str(crf), "-pix_fmt", "yuv420p", "-c:a", "copy",
               "-movflags", "+faststart", str(dst)]
        subprocess.run(cmd, check=True)

    if mode == "NONE":
        passthrough()
    else:
        render_warped(src, dst, corr, region, (width, height), out_size, fps, crf)
    after_mask = cmm.background_mask(dst, work_width=work_width)[0] if background_only else None
    after_tf = cmm.frame_transforms(dst, work_width=work_width, feature_mask=after_mask)
    after = cmm.summarise(dst, after_tf)
    set_before = set_after = None
    if mode != "NONE" and background_only:
        set_before, set_after = background_excursion(src), background_excursion(dst)
    set_worse = bool(set_before and set_after and set_after.get("excursion_pct") is not None
                     and float(set_after["excursion_pct"]) > max(0.5, 1.2 * float(set_before.get("excursion_pct") or 0)))
    detail = detail_ratio(src, dst) if mode != "NONE" else {"status": "PASSTHROUGH", "ratio": 1.0}
    smeared = detail.get("ratio") is not None and float(detail["ratio"]) < DETAIL_MIN_RATIO
    if mode != "NONE" and force_mode is None and (
            float(after.get("reversals_per_s") or 0) > float(before.get("reversals_per_s") or 0)
            or (after.get("unstable") and not before.get("unstable")) or set_worse or smeared):
        # regression guard: a "repair" that measures worse than the source is discarded, source passes through
        reasons.append(f"REGRESSION_GUARD_rev_{before.get('reversals_per_s')}_to_{after.get('reversals_per_s')}"
                       + (f"_set_{set_before.get('excursion_pct')}_to_{set_after.get('excursion_pct')}pct"
                          if set_worse else "")
                       + (f"_DETAIL_{detail['ratio']}_UNDER_{DETAIL_MIN_RATIO:g}" if smeared else ""))
        mode = "NONE"
        passthrough()
        after = cmm.summarise(dst, cmm.frame_transforms(dst, work_width=work_width, feature_mask=after_mask))
        crop = {"x_pct": 0.0, "y_pct": 0.0, "region": [0, 0, width, height]}
    prov = {
        "schema": SCHEMA, "recorded_at": now(), "source": str(src), "source_sha256": sha256_file(src),
        "output": str(dst), "output_sha256": sha256_file(dst), "mode": mode, "reasons": reasons,
        "params": params, "feature_region": tf.get("feature_region"), "background_mask": mask_note,
        **({"set_motion": {"before": set_before, "after": set_after}} if set_before is not None else {}),
        "lock_off_crop_needed": {"x_pct": round(100 * crop_x, 2), "y_pct": round(100 * crop_y, 2)},
        "crop_applied": crop, "faces_sampled": len(faces), "max_zoom": zoom, "detail": detail,
        "audio": "copied bit-exact (-c:a copy)",
        "before": {k: before.get(k) for k in ("translation_px_per_s_median", "zoom_pct_per_s", "reversals_per_s", "camera_class", "locked_off", "unstable")},
        "after": {k: after.get(k) for k in ("translation_px_per_s_median", "zoom_pct_per_s", "reversals_per_s", "camera_class", "locked_off", "unstable")},
    }
    prov_path.write_text(json.dumps(prov, ensure_ascii=False, indent=2), encoding="utf-8")
    return prov


def render_warped(src: Path, dst: Path, corr: list[np.ndarray], region: tuple[int, int, int, int],
                  size: tuple[int, int], out_size: tuple[int, int], fps: float, crf: int) -> None:
    """Warp + crop + rescale every frame and hand it to x264 as raw BGR over a pipe (no lossy intermediate; the
    old OpenCV ``mp4v`` file cost ~10 % of the fine detail before x264 saw a frame); audio copied bit-exact."""
    width, height = size
    x0, y0, x1, y1 = region
    cmd = [FFMPEG, "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "bgr24",
           "-s", f"{out_size[0]}x{out_size[1]}", "-r", f"{fps:g}", "-i", "-", "-i", str(src),
           "-map", "0:v:0", "-map", "1:a:0?", "-c:v", "libx264", "-preset", "slow", "-crf", str(crf),
           "-pix_fmt", "yuv420p", "-r", f"{fps:g}", "-c:a", "copy", "-movflags", "+faststart",
           str(dst)]   # no -shortest: it dropped the last AAC packet (E12: 229→228)
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    cap = cv2.VideoCapture(str(src))
    try:
        idx = 0
        while True:
            ok, frame = cap.read()
            if not ok:
                break
            m = corr[min(idx, len(corr) - 1)]
            warped = cv2.warpAffine(frame, m, (width, height), flags=cv2.INTER_LANCZOS4,
                                    borderMode=cv2.BORDER_REFLECT101)
            out = cv2.resize(warped[y0:y1, x0:x1], out_size, interpolation=cv2.INTER_LANCZOS4)
            proc.stdin.write(np.ascontiguousarray(out).tobytes())
            idx += 1
    finally:
        cap.release()
        proc.stdin.close()
        code = proc.wait()
    if code != 0:
        raise subprocess.CalledProcessError(code, cmd)


def _passthrough_only(src: Path, dst: Path, prov_path: Path, params: dict[str, Any], out_size: tuple[int, int],
                      crf: int, reasons: list[str]) -> dict[str, Any]:
    """NONE without measuring the camera (a clip that must not be warped): source bytes, or a plain rescale."""
    cap = cv2.VideoCapture(str(src))
    width, height = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
    cap.release()
    if (width, height) == tuple(out_size):
        shutil.copyfile(src, dst)
    else:
        subprocess.run([FFMPEG, "-y", "-loglevel", "error", "-i", str(src), "-vf",
                        f"scale={out_size[0]}:{out_size[1]}:flags=lanczos", "-c:v", "libx264", "-preset", "slow",
                        "-crf", str(crf), "-pix_fmt", "yuv420p", "-c:a", "copy", "-movflags", "+faststart",
                        str(dst)], check=True)
    empty = {k: None for k in ("translation_px_per_s_median", "zoom_pct_per_s", "reversals_per_s", "camera_class",
                               "locked_off", "unstable")}
    prov = {"schema": SCHEMA, "recorded_at": now(), "source": str(src), "source_sha256": sha256_file(src),
            "output": str(dst), "output_sha256": sha256_file(dst), "mode": "NONE", "reasons": list(reasons),
            "params": params, "crop_applied": {"x_pct": 0.0, "y_pct": 0.0, "region": [0, 0, width, height]},
            "max_zoom": 1.0, "detail": {"status": "PASSTHROUGH", "ratio": 1.0},
            "audio": "copied bit-exact (-c:a copy)", "before": dict(empty), "after": dict(empty)}
    prov_path.write_text(json.dumps(prov, ensure_ascii=False, indent=2), encoding="utf-8")
    return prov


def _stabilize_one(clip: str, out_dir: str, kw: dict[str, Any]) -> dict[str, Any]:
    """ProcessPool entry (module-level so it pickles)."""
    return stabilize_clip(Path(clip), Path(out_dir), **kw)


def applied_sources(summary: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """unit -> provenance row whose mode changed the picture (LOCK_OFF / SMOOTH) and whose output still exists
    with the recorded sha — the shape the AgentCut builder's derived-clip hooks consume (--stabilized-clips)."""
    out: dict[str, dict[str, Any]] = {}
    for row in summary.get("results") or []:
        if row.get("mode") in (None, "NONE"):
            continue
        target = Path(str(row.get("output") or ""))
        if target.is_file() and sha256_file(target) == row.get("output_sha256"):
            out[Path(str(row.get("source"))).stem] = row
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--clip", type=Path, action="append")
    ap.add_argument("--clips-dir", type=Path)
    ap.add_argument("--timeline", type=Path)
    ap.add_argument("--only", action="append", help="unit id(s) to process when using --clips-dir")
    ap.add_argument("--out-dir", type=Path, required=True)
    ap.add_argument("--max-crop", type=float, default=0.20)
    ap.add_argument("--smooth-seconds", type=float, default=1.0)
    ap.add_argument("--out-size", default="720x1280")
    ap.add_argument("--crf", type=int, default=16)
    ap.add_argument("--force-mode", choices=["LOCK_OFF", "SMOOTH", "NONE"])
    ap.add_argument("--no-face-guard", action="store_true")
    ap.add_argument("--wobble", action="store_true",
                    help="repair an S6 camera wobble: skip the locked-off shortcut (pass a small --max-crop)")
    ap.add_argument("--whole-frame", action="store_true",
                    help="track the whole frame (pre-2026-11-21; the tracker can lock onto the actor)")
    ap.add_argument("--skip-unit", action="append", default=[],
                    help="UNIT[:REASON] never warped (model-burned text in the picture); passed through untouched")
    ap.add_argument("--summary", type=Path, help="write a batch summary JSON here")
    ap.add_argument("--workers", type=int, default=1, help="stabilise clips in N processes (independent clips)")
    args = ap.parse_args(argv)
    w, h = (int(v) for v in args.out_size.lower().split("x"))
    clips: list[Path] = list(args.clip or [])
    if args.clips_dir:
        if args.timeline:
            tl = json.loads(args.timeline.read_text(encoding="utf-8"))
            ids = [str(s.get("unit_id")) for s in tl.get("segments") or []]
        else:
            ids = [p.stem for p in sorted(args.clips_dir.glob("*.mp4"))]
        if args.only:
            ids = [i for i in ids if i in set(args.only)]
        clips += [args.clips_dir / f"{i}.mp4" for i in ids]
    if not clips:
        ap.error("no clips")
    skips = {}
    for item in args.skip_unit or []:
        uid, _, why = str(item).partition(":")
        skips[uid] = why or "BURNED_TEXT_IN_PICTURE"
    results, failures = [], []
    kw = dict(max_crop=args.max_crop, smooth_seconds=args.smooth_seconds, out_size=(w, h), crf=args.crf,
              force_mode=args.force_mode, face_guard=not args.no_face_guard,
              background_only=not args.whole_frame, wobble_repair=args.wobble)

    def _report(clip: Path, prov: dict[str, Any] | None, exc: BaseException | None) -> None:
        if prov is not None:
            results.append(prov)
            print(f"{clip.stem}: {prov['mode']} crop={prov['crop_applied']['x_pct']}/{prov['crop_applied']['y_pct']}% "
                  f"{prov['before']['camera_class']} -> {prov['after']['camera_class']} rev/s {prov['before']['reversals_per_s']} -> {prov['after']['reversals_per_s']}", flush=True)
        else:
            failures.append({"clip": str(clip), "error": f"{type(exc).__name__}:{exc}"})
            print(f"{clip.stem}: FAILED {type(exc).__name__}: {exc}", flush=True)

    try:  # low-memory boxes (nalu_lowmem): a hand-run --workers N is capped too (each worker is 0.7-1.1 GB)
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import nalu_lowmem as _lowmem  # noqa: PLC0415
        args.workers = _lowmem.cap_workers(args.workers)
    except ImportError:
        pass
    if args.workers > 1 and len(clips) > 1:
        from concurrent.futures import ProcessPoolExecutor
        with ProcessPoolExecutor(max_workers=args.workers) as pool:
            futures = [(clip, pool.submit(_stabilize_one, str(clip), str(args.out_dir),
                                          {**kw, "skip_reason": skips.get(clip.stem)})) for clip in clips]
            for clip, fut in futures:
                try:
                    _report(clip, fut.result(), None)
                except Exception as exc:  # noqa: BLE001
                    _report(clip, None, exc)
    else:
        for clip in clips:
            try:
                _report(clip, stabilize_clip(clip, args.out_dir, **kw, skip_reason=skips.get(clip.stem)), None)
            except Exception as exc:  # noqa: BLE001
                _report(clip, None, exc)
    summary = {"schema": SCHEMA + ".batch", "recorded_at": now(), "out_dir": str(args.out_dir),
               "processed": len(results), "failed": failures,
               "modes": {m: sum(1 for r in results if r["mode"] == m) for m in ("LOCK_OFF", "SMOOTH", "NONE")},
               "locked_off_before": sum(1 for r in results if r["before"].get("locked_off")),
               "locked_off_after": sum(1 for r in results if r["after"].get("locked_off")),
               "unstable_before": sum(1 for r in results if r["before"].get("unstable")),
               "unstable_after": sum(1 for r in results if r["after"].get("unstable")),
               "results": results}
    if args.summary:
        args.summary.parent.mkdir(parents=True, exist_ok=True)
        args.summary.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "results"}, ensure_ascii=False))
    return 1 if failures else 0


if __name__ == "__main__":
    import nalu_lowmem as _lowmem  # noqa: E402 -- low-memory boxes: one heavy QA process at a time
    with _lowmem.heavy_qa_lock("clip_lockoff_stabilize"):
        sys.exit(main())
