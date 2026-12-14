#!/usr/bin/env python3
"""Free face de-shine post-filter for kept H3 takes (S7, CPU only, zero credits).

Owner 2026-12-14 (焚骨宴 E12, 「按照你推荐的做吧」): oily faces are fixed by this local pass instead of paid redos.
The A/B on E12 (评审与测试/油腻脸AB/视频去油光_E12): paid redos fixed 1 of 21 oily units over E03-E11 and a lighting
prompt changed nothing, while this filter cut the face hot-spot share by 52-84 % at medium strength with 96-98 % of
the fine texture kept, lamps / windows / walls untouched and no flicker.

Per frame (the tail-frame pass ``tail_frame_normalize.suppress_skin_highlights`` made temporal and guarded):

* faces: InsightFace's detector (``burned_text_removal.make_face_detector``, buffalo_l/det_10g, already on every
  device) and never Haar (it boxed oil lamps, lit windows and hands in the E12 night scenes); no detector -> the clip
  is left alone;
* bright-practical guard: a face box holding a practical light (>1 % of its pixels at L >= ``LIGHT_SOURCE_L``) or
  too little skin is dropped, and pixels that bright are never corrected anywhere (lamp flames, lit paper);
* region: an ellipse inscribed in each tracked face box (a box corner next to the jaw / temples holds background) x
  the YCrCb skin mask; face tracks survive ``HOLD`` frames without a detection and the ellipse mask is EMA-smoothed
  (``MASK_EMA``) so the correction fades in / out instead of popping; a hard cut resets the tracks;
* correction: L split into a low-pass (sigma ``DETAIL_SIGMA``) and a detail layer; on the low-pass a robust local skin
  base (Gaussian sigma = face width / ``BASE_DIV``, the hot spots clipped out of the base 1-3 times); the excess over
  base + threshold goes through a soft knee ``slope*e + (1-slope)*knee*tanh(e/knee)`` (pores pass, the highlight tail
  is rolled off); the detail layer is added back untouched; the chroma of compressed pixels is pulled toward the
  surrounding skin.

Strengths (``NALU_FACE_DESHINE_STRENGTH``): light / **medium** (default, the owner's choice) / strong.  Picture
re-encoded once (x264 crf 14), audio stream copied, same frame count and rate.  Guards -> ``NOT_APPLIED`` (the input
clip is used): disabled (``NALU_FACE_DESHINE=0``), no detector, no face, nothing to correct, any error, or an output
whose frame count / duration / audio differs.  Never raises from :func:`deshine_clip`.

CLI::

    python tools/face_deshine.py --job UID SRC DST [--job ...] --summary S.json [--workers 2] [--strength medium]
    python tools/face_deshine.py --measure CLIP [--measure ...]   # face sheen of clips, no output
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any, Callable

_TOOLS = Path(__file__).resolve().parent
if str(_TOOLS) not in sys.path:
    sys.path.insert(0, str(_TOOLS))

SCHEMA = "qingshan.face_deshine.v1"
REPORT_SCHEMA = "nalu.face_deshine_report.v1"
ALGO_VERSION = "deshine-v1"
ENV_FLAG = "NALU_FACE_DESHINE"
ENV_STRENGTH = "NALU_FACE_DESHINE_STRENGTH"
ENV_WORKERS = "NALU_FACE_DESHINE_WORKERS"
DEFAULT_ENABLED = "1"
DEFAULT_STRENGTH = "medium"
APPLIED = "APPLIED"
NOT_APPLIED = "NOT_APPLIED"

STRENGTHS: dict[str, dict[str, float]] = {
    "light": {"threshold": 6.0, "slope": 0.55, "knee": 6.0, "chroma": 0.30, "robust": 1},
    "medium": {"threshold": 4.0, "slope": 0.35, "knee": 4.0, "chroma": 0.50, "robust": 2},
    "strong": {"threshold": 2.5, "slope": 0.20, "knee": 3.0, "chroma": 0.65, "robust": 3},
}
BASE_DIV = 7.0             # local skin base sigma = face width / BASE_DIV (tail_frame_normalize.HL_BASE_DIV)
DETAIL_SIGMA = 1.2
DET_MIN_SCORE = 0.6
MIN_AGE, HOLD, MASK_EMA = 2, 12, 0.35
CUT_JUMP = 18.0            # mean |d grey| of a 64x112 thumbnail above this = a hard cut: tracks reset
MIN_BOX_SKIN = 0.15        # share of skin-mask pixels a face box must have
LIGHT_SOURCE_L = 92.0      # L this bright = lamp flame / lit paper / window: never corrected, a box holding it dropped
LIGHT_SOURCE_BOX_MAX = 0.01
MIN_FACE_PX = 12
MIN_CORRECTION_L = 1.0     # no frame corrected by at least this much L anywhere = NO_SHEEN (no re-encode)
HOT_OVER_MEDIAN = 20.0     # measurement: face-skin pixels this far above the face median are hot spots
MEASURE_EVERY = 3
CRF = "14"


def _env(env: dict[str, str] | None) -> dict[str, str]:
    return dict(os.environ) if env is None else env


def enabled(env: dict[str, str] | None = None) -> bool:
    """``NALU_FACE_DESHINE`` (default on since the owner's approval 2026-12-14); 0 / false / off disables."""
    return str(_env(env).get(ENV_FLAG, DEFAULT_ENABLED)).strip().lower() not in ("0", "false", "no", "off")


def strength(env: dict[str, str] | None = None) -> str:
    raw = str(_env(env).get(ENV_STRENGTH) or DEFAULT_STRENGTH).strip().lower()
    return raw if raw in STRENGTHS else DEFAULT_STRENGTH


def workers(env: dict[str, str] | None = None, cpu: int | None = None) -> int:
    """Parallel clips: ``NALU_FACE_DESHINE_WORKERS``, else half the cores (2 on the 4-core boxes), 1..4."""
    try:
        raw = int(str(_env(env).get(ENV_WORKERS) or "0"))
    except ValueError:
        raw = 0
    if raw > 0:
        return max(1, min(8, raw))
    return max(1, min(4, (cpu or os.cpu_count() or 2) // 2))


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


# --------------------------------------------------------------------------------------------- faces
_DETECTOR: Any = None


def face_detector() -> Callable[[Any], list[tuple[int, int, int, int]]] | None:
    """(x, y, w, h) boxes from InsightFace's detector (never Haar); None when it is unavailable.  Cached."""
    global _DETECTOR
    if _DETECTOR is None:
        try:
            import burned_text_removal as _btr  # noqa: PLC0415
            det = _btr.make_face_detector(1, allow_haar=False, min_score=DET_MIN_SCORE)
        except Exception:  # noqa: BLE001
            det = None
        if det is None:
            _DETECTOR = False
        else:
            def boxes(frame: Any) -> list[tuple[int, int, int, int]]:
                out = []
                for x0, y0, x1, y1 in det(frame):
                    x, y = max(0, int(round(x0))), max(0, int(round(y0)))
                    w, h = int(round(x1)) - x, int(round(y1)) - y
                    if w > MIN_FACE_PX and h > MIN_FACE_PX:
                        out.append((x, y, w, h))
                return out
            _DETECTOR = boxes
    return _DETECTOR or None


def skin_mask(image: Any) -> Any:
    """Soft 0..1 skin mask (tail_frame_normalize.skin_mask: YCrCb box, closed over specular holes)."""
    import cv2  # noqa: PLC0415
    import numpy as np  # noqa: PLC0415
    ycc = cv2.cvtColor(image, cv2.COLOR_BGR2YCrCb)
    raw = cv2.inRange(ycc, np.array([40, 135, 85], np.uint8), np.array([255, 175, 135], np.uint8))
    k = max(3, (min(image.shape[:2]) // 60) | 1)
    closed = cv2.morphologyEx(raw, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k)))
    return closed.astype(np.float32) / 255.0


def lab_of(image: Any) -> Any:
    """float32 Lab, L 0..100."""
    import cv2  # noqa: PLC0415
    import numpy as np  # noqa: PLC0415
    return cv2.cvtColor(image.astype(np.float32) / 255.0, cv2.COLOR_BGR2Lab)


def guard_boxes(boxes: list[tuple[int, int, int, int]], image: Any, *, skin: Any = None,
                L: Any = None) -> list[tuple[int, int, int, int]]:
    """Bright-practical guard: keep a face box only when it holds skin (>= ``MIN_BOX_SKIN``) and no practical light
    (<= ``LIGHT_SOURCE_BOX_MAX`` of its pixels at L >= ``LIGHT_SOURCE_L``).  Pure."""
    skin = skin_mask(image) if skin is None else skin
    keep = []
    for x, y, bw, bh in boxes:
        sk = skin[y:y + bh, x:x + bw]
        lb = (lab_of(image[y:y + bh, x:x + bw])[..., 0] if L is None else L[y:y + bh, x:x + bw])
        if sk.size == 0:
            continue
        if float(sk.mean()) >= MIN_BOX_SKIN and float((lb >= LIGHT_SOURCE_L).mean()) <= LIGHT_SOURCE_BOX_MAX:
            keep.append((x, y, bw, bh))
    return keep


def light_guard(L: Any) -> Any:
    """0..1 weight that is 0 on and around practical lights (L >= LIGHT_SOURCE_L), 1 elsewhere."""
    import cv2  # noqa: PLC0415
    import numpy as np  # noqa: PLC0415
    near = cv2.GaussianBlur((L >= LIGHT_SOURCE_L).astype(np.float32), (0, 0), 3.0)
    return (1.0 - np.clip(near * 4.0, 0.0, 1.0)).astype(np.float32)


def ellipse_mask(shape: tuple[int, ...], boxes: list[tuple[float, float, float, float]]) -> Any:
    import cv2  # noqa: PLC0415
    import numpy as np  # noqa: PLC0415
    raw = np.zeros(shape[:2], np.float32)
    for x, y, bw, bh in boxes:
        cx, cy = int(x + bw / 2), int(y + bh * 0.47)
        cv2.ellipse(raw, (cx, cy), (max(1, int(bw * 0.55)), max(1, int(bh * 0.58))), 0, 0, 360, 1.0, -1)
    return raw


def _iou(a: tuple[float, ...], b: tuple[float, ...]) -> float:
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    ix = max(0.0, min(ax + aw, bx + bw) - max(ax, bx))
    iy = max(0.0, min(ay + ah, by + bh) - max(ay, by))
    inter = ix * iy
    return inter / float(aw * ah + bw * bh - inter + 1e-6)


class FaceTracks:
    """Face tracks with a hold and an EMA-smoothed ellipse mask (the correction fades, never pops)."""

    def __init__(self) -> None:
        self.tracks: list[dict[str, Any]] = []
        self.mask: Any = None

    def reset(self) -> None:
        self.tracks, self.mask = [], None

    def update(self, boxes: list[tuple[int, int, int, int]]) -> list[tuple[float, float, float, float]]:
        import math  # noqa: PLC0415
        used: set[int] = set()
        for t in self.tracks:
            best, bi = 0.0, None
            tx, ty, tw, th = t["box"]
            for i, b in enumerate(boxes):
                if i in used:
                    continue
                near = (math.hypot(tx + tw / 2 - (b[0] + b[2] / 2), ty + th / 2 - (b[1] + b[3] / 2))
                        < 0.5 * max(tw, b[2]) and 0.6 < b[2] / max(tw, 1e-6) < 1.6)
                v = max(_iou(t["box"], b), 0.25 if near else 0.0)
                if v > best:
                    best, bi = v, i
            if bi is not None and best > 0.2:
                used.add(bi)
                t["box"] = tuple(0.5 * p + 0.5 * float(q) for p, q in zip(t["box"], boxes[bi]))
                t["age"] += 1
                t["miss"] = 0
            else:
                t["miss"] += 1
        self.tracks = [t for t in self.tracks if t["miss"] <= HOLD]
        for i, b in enumerate(boxes):
            if i not in used:
                self.tracks.append({"box": tuple(float(v) for v in b), "age": 1, "miss": 0})
        return [t["box"] for t in self.tracks if t["age"] >= MIN_AGE]

    def region(self, active: list[tuple[float, float, float, float]], skin: Any) -> tuple[Any, Any]:
        """(smoothed 0..1 correction region, unsmoothed bool selection for measurement)."""
        raw = ellipse_mask(skin.shape, active)
        self.mask = raw if self.mask is None else self.mask + (raw - self.mask) * MASK_EMA
        region = self.mask * skin
        if not active and float(self.mask.max()) < 0.02:
            self.mask = None  # fully faded: the next face starts fresh
        return region, (raw * skin) > 0.5

    def idle(self) -> bool:
        """No track and no fading mask: a frame without detections needs no work at all."""
        return not self.tracks and self.mask is None


def deshine_frame(image: Any, region: Any, widths: list[float], params: dict[str, float],
                  L_guard: Any = None, lab: Any = None) -> tuple[Any, float]:
    """(corrected BGR frame, largest L correction).  Pure; ``region`` 0..1, ``widths`` the face widths; ``lab`` the
    frame's :func:`lab_of` when the caller has it (not modified)."""
    import cv2  # noqa: PLC0415
    import numpy as np  # noqa: PLC0415
    if region is None or float(region.max()) < 0.05:
        return image, 0.0
    sigma = max(2.0, float(np.median(widths)) / BASE_DIV) if widths else 2.0
    # work on the faces' bounding box padded by every filter's reach (3 sigma of the widest blur): outside it the
    # correction is exactly zero, inside it the result equals the full-frame computation
    ys, xs = np.nonzero(region > 0.01)
    pad = int(np.ceil(3.0 * sigma)) + 16
    h, w = region.shape[:2]
    y0, y1 = max(0, int(ys.min()) - pad), min(h, int(ys.max()) + pad + 1)
    x0, x1 = max(0, int(xs.min()) - pad), min(w, int(xs.max()) + pad + 1)
    crop = (slice(y0, y1), slice(x0, x1))
    sub, corr = _deshine_crop(image[crop], region[crop], sigma, params,
                              None if L_guard is None else L_guard[crop], None if lab is None else lab[crop])
    out = image.copy()
    out[crop] = sub
    return out, corr


def _deshine_crop(image: Any, region: Any, sigma: float, params: dict[str, float], L_guard: Any,
                  lab: Any) -> tuple[Any, float]:
    import cv2  # noqa: PLC0415
    import numpy as np  # noqa: PLC0415
    lab = lab_of(image) if lab is None else lab.copy()
    L = lab[..., 0]
    low = cv2.GaussianBlur(L, (0, 0), DETAIL_SIGMA)
    detail = L - low
    hard = (region > 0.05).astype(np.float32)
    wsum = cv2.GaussianBlur(hard, (0, 0), sigma) + 1e-4
    base = [cv2.GaussianBlur(ch * hard, (0, 0), sigma) / wsum for ch in (low, lab[..., 1], lab[..., 2])]
    thr, slope, knee = float(params["threshold"]), float(params["slope"]), float(params["knee"])
    for _ in range(int(params.get("robust", 0))):
        clipped = np.minimum(low, base[0] + thr)  # the hot spots no longer lift the base they are measured against
        base[0] = cv2.GaussianBlur(clipped * hard, (0, 0), sigma) / wsum
    e = np.maximum(low - base[0] - thr, 0.0)
    e_out = slope * e + (1.0 - slope) * knee * np.tanh(e / knee)
    soft = cv2.GaussianBlur(region.astype(np.float32), (0, 0), 2.0)
    soft = soft * (light_guard(L) if L_guard is None else L_guard)
    delta = (e - e_out) * soft
    lab[..., 0] = np.clip(low - delta + detail, 0.0, 100.0)
    pull = np.clip(e / (e + thr), 0.0, 1.0) * float(params["chroma"]) * soft
    for ch in (1, 2):
        lab[..., ch] = lab[..., ch] + (base[ch] - lab[..., ch]) * pull
    out = np.clip(cv2.cvtColor(lab, cv2.COLOR_Lab2BGR) * 255.0, 0, 255).round().astype(np.uint8)
    return out, float(delta.max())


def face_stats(image: Any, sel: Any) -> dict[str, float] | None:
    """Sheen of the face skin ``sel``: p99 - median L, hot-spot share, fine-detail energy."""
    import cv2  # noqa: PLC0415
    import numpy as np  # noqa: PLC0415
    ys, xs = np.nonzero(sel)
    if ys.size < 200:
        return None
    y0, y1 = max(0, int(ys.min()) - 4), int(ys.max()) + 5
    x0, x1 = max(0, int(xs.min()) - 4), int(xs.max()) + 5
    image, sel = image[y0:y1, x0:x1], sel[y0:y1, x0:x1]
    L = lab_of(image)[..., 0][sel]
    if L.size < 200:
        return None
    med = float(np.median(L))
    g = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY).astype(np.float32)
    fine = np.abs(g - cv2.GaussianBlur(g, (0, 0), 1.0))[sel]
    return {"p99_minus_median": float(np.percentile(L, 99) - med), "hot_share": float((L > med + HOT_OVER_MEDIAN).mean()),
            "fine": float(fine.mean())}


# --------------------------------------------------------------------------------------------- video
def probe(video: Path) -> dict[str, Any]:
    out = subprocess.run(["ffprobe", "-v", "error", "-count_packets", "-show_entries",
                          "stream=codec_type,width,height,r_frame_rate,avg_frame_rate,nb_read_packets",
                          "-show_entries", "format=duration", "-of", "json", str(video)],
                         capture_output=True, text=True, timeout=120, check=True).stdout
    data = json.loads(out)
    vs = next((s for s in data.get("streams") or [] if s.get("codec_type") == "video"), {})
    rate = vs.get("r_frame_rate") if vs.get("r_frame_rate") not in (None, "0/0") else vs.get("avg_frame_rate")
    return {"width": int(vs.get("width") or 0), "height": int(vs.get("height") or 0), "rate": rate,
            "frames": int(vs["nb_read_packets"]) if str(vs.get("nb_read_packets") or "").isdigit() else None,
            "duration": float((data.get("format") or {}).get("duration") or 0) or None,
            "audio_streams": sum(1 for s in data.get("streams") or [] if s.get("codec_type") == "audio")}


def _cut(prev: Any, frame: Any) -> tuple[bool, Any]:
    import cv2  # noqa: PLC0415
    import numpy as np  # noqa: PLC0415
    small = cv2.resize(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY), (64, 112)).astype(np.float32)
    return prev is not None and float(np.abs(small - prev).mean()) > CUT_JUMP, small


def _mean(rows: list[dict[str, float]], key: str) -> float | None:
    vals = [r[key] for r in rows if r]
    return round(sum(vals) / len(vals), 4) if vals else None


def deshine_clip(src: Path, dst: Path, *, level: str = DEFAULT_STRENGTH,
                 detector: Callable[[Any], list[tuple[int, int, int, int]]] | None = None,
                 threads: int = 1) -> dict[str, Any]:
    """De-shine ``src`` into ``dst`` (picture re-encoded, audio copied).  Returns the result row; never raises.  On
    anything but APPLIED ``dst`` does not exist afterwards."""
    started = time.perf_counter()
    cpu0 = os.times()
    src, dst = Path(src), Path(dst)
    row: dict[str, Any] = {"schema": SCHEMA, "algo_version": ALGO_VERSION, "strength": level,
                           "source": str(src), "output": None}

    def done(status: str, **extra: Any) -> dict[str, Any]:
        t = os.times()
        row.update(status=status, seconds=round(time.perf_counter() - started, 2),
                   cpu_seconds=round((t.children_user + t.children_system + t.user + t.system)
                                     - (cpu0.children_user + cpu0.children_system + cpu0.user + cpu0.system), 2),
                   **extra)
        if status != APPLIED:
            row["output"] = None
            for path in (dst, tmp):
                try:
                    path.unlink(missing_ok=True)
                except Exception:  # noqa: BLE001
                    pass
        return row

    tmp = dst.with_name(dst.stem + ".partial.mp4")
    dec = enc = None
    try:
        import cv2  # noqa: PLC0415
        import numpy as np  # noqa: PLC0415
        try:
            cv2.setNumThreads(max(1, int(threads)))
        except Exception:  # noqa: BLE001
            pass
        params = STRENGTHS.get(level) or STRENGTHS[DEFAULT_STRENGTH]
        detect = detector or face_detector()
        if detect is None:
            return done(NOT_APPLIED, reason="NO_DNN_FACE_DETECTOR")
        info = probe(src)
        w, h, rate = info["width"], info["height"], info["rate"]
        if not (w and h and rate):
            return done(NOT_APPLIED, reason="UNPROBEABLE")
        row["source_sha256"] = sha256_file(src)
        dst.parent.mkdir(parents=True, exist_ok=True)
        dec = subprocess.Popen(["ffmpeg", "-v", "error", "-nostdin", "-i", str(src), "-map", "0:v:0", "-f", "rawvideo",
                                "-pix_fmt", "bgr24", "-"], stdout=subprocess.PIPE)
        enc = subprocess.Popen(["ffmpeg", "-v", "error", "-nostdin", "-y", "-f", "rawvideo", "-pix_fmt", "bgr24",
                                "-s", f"{w}x{h}", "-r", str(rate), "-i", "-", "-i", str(src), "-map", "0:v:0",
                                "-map", "1:a?", "-c:v", "libx264", "-crf", CRF, "-preset", "medium",
                                "-pix_fmt", "yuv420p", "-threads", str(max(1, int(threads))), "-c:a", "copy",
                                "-movflags", "+faststart", str(tmp)], stdin=subprocess.PIPE)
        tracks = FaceTracks()
        prev = None
        n = face_frames = 0
        max_corr = 0.0
        before: list[dict[str, float]] = []
        after: list[dict[str, float]] = []
        size = w * h * 3
        while True:
            buf = dec.stdout.read(size) if dec.stdout else b""
            if len(buf) < size:
                break
            frame = np.frombuffer(buf, np.uint8).reshape(h, w, 3)
            cut, prev = _cut(prev, frame)
            if cut:
                tracks.reset()
            found = detect(frame)
            if not found and tracks.idle():
                enc.stdin.write(frame.tobytes())  # no face, nothing fading: the frame as decoded
                n += 1
                continue
            skin = skin_mask(frame)
            active = tracks.update(guard_boxes(found, frame, skin=skin))
            region, sel = tracks.region(active, skin)
            out, corr = deshine_frame(frame, region, [b[2] for b in active], params)
            if float(region.max()) > 0.05:
                face_frames += 1
            max_corr = max(max_corr, corr)
            if n % MEASURE_EVERY == 0 and int(sel.sum()) > 400:
                before.append(face_stats(frame, sel))
                after.append(face_stats(out, sel))
            enc.stdin.write(out.tobytes())
            n += 1
        dec.wait(timeout=60)
        enc.stdin.close()
        enc.wait(timeout=600)
        if dec.returncode != 0 or enc.returncode != 0 or not n:
            return done(NOT_APPLIED, reason="FFMPEG_FAILED", decoder_exit=dec.returncode, encoder_exit=enc.returncode)
        row.update(frames=n, face_frames=face_frames, max_correction_L=round(max_corr, 2))
        if not face_frames:
            return done(NOT_APPLIED, reason="NO_FACE")
        if max_corr < MIN_CORRECTION_L:
            return done(NOT_APPLIED, reason="NO_SHEEN")
        got = probe(tmp)
        if got.get("frames") != n or got.get("audio_streams") != info.get("audio_streams") \
                or (info.get("duration") and got.get("duration")
                    and abs(float(got["duration"]) - float(info["duration"])) > 0.1):
            return done(NOT_APPLIED, reason="OUTPUT_MISMATCH", output_probe=got, source_probe=info)
        os.replace(tmp, dst)
        fo, fa = _mean(before, "fine"), _mean(after, "fine")
        row.update(output=str(dst), output_sha256=sha256_file(dst),
                   metrics={"sampled_frames": len([r for r in before if r]),
                            "before": {"p99_minus_median": _mean(before, "p99_minus_median"),
                                       "hot_share": _mean(before, "hot_share")},
                            "after": {"p99_minus_median": _mean(after, "p99_minus_median"),
                                      "hot_share": _mean(after, "hot_share")},
                            "texture_kept": round(fa / fo, 3) if fo and fa else None})
        return done(APPLIED)
    except Exception as exc:  # noqa: BLE001 - fail-open: the input clip is used
        for proc in (dec, enc):
            try:
                if proc is not None and proc.poll() is None:
                    proc.kill()
            except Exception:  # noqa: BLE001
                pass
        return done(NOT_APPLIED, reason="ERROR", error=f"{type(exc).__name__}: {exc}"[:300])


def measure_clip(src: Path, *, detector: Callable[[Any], list[tuple[int, int, int, int]]] | None = None
                 ) -> dict[str, Any]:
    """Face sheen of a clip on the same tracked region the filter would use (validation; no output)."""
    import numpy as np  # noqa: PLC0415
    detect = detector or face_detector()
    if detect is None:
        return {"clip": str(src), "status": "NO_DNN_FACE_DETECTOR"}
    info = probe(src)
    w, h = info["width"], info["height"]
    dec = subprocess.Popen(["ffmpeg", "-v", "error", "-nostdin", "-i", str(src), "-map", "0:v:0", "-f", "rawvideo",
                            "-pix_fmt", "bgr24", "-"], stdout=subprocess.PIPE)
    tracks, prev, rows, n = FaceTracks(), None, [], 0
    while True:
        buf = dec.stdout.read(w * h * 3) if dec.stdout else b""
        if len(buf) < w * h * 3:
            break
        frame = np.frombuffer(buf, np.uint8).reshape(h, w, 3)
        cut, prev = _cut(prev, frame)
        if cut:
            tracks.reset()
        skin = skin_mask(frame)
        active = tracks.update(guard_boxes(detect(frame), frame, skin=skin))
        _region, sel = tracks.region(active, skin)
        if n % MEASURE_EVERY == 0 and int(sel.sum()) > 400:
            rows.append(face_stats(frame, sel))
        n += 1
    dec.wait()
    return {"clip": str(src), "frames": n, "sampled": len([r for r in rows if r]),
            "p99_minus_median": _mean(rows, "p99_minus_median"), "hot_share": _mean(rows, "hot_share")}


def applied_sources(report: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    """unit -> APPLIED row ({source, source_sha256, output, output_sha256}) for the AgentCut builder; the builder
    still checks both shas on disk before it uses a de-shined clip."""
    out = {}
    for uid, row in ((report or {}).get("units") or {}).items():
        if isinstance(row, dict) and row.get("status") == APPLIED and row.get("output") and row.get("source") \
                and row.get("source_sha256") and row.get("output_sha256"):
            out[str(uid)] = row
    return out


def cached_row(report: dict[str, Any] | None, uid: str, source_sha: str, level: str) -> dict[str, Any] | None:
    """A previous result for the same input bytes, algorithm and strength whose output (if any) is still on disk with
    its sha -- an S7 re-run spends no CPU on it."""
    row = ((report or {}).get("units") or {}).get(uid)
    if not isinstance(row, dict) or row.get("source_sha256") != source_sha or row.get("algo_version") != ALGO_VERSION \
            or row.get("strength") != level:
        return None
    if row.get("status") == APPLIED:
        out = Path(str(row.get("output") or ""))
        if not out.is_file() or sha256_file(out) != row.get("output_sha256"):
            return None
    elif row.get("reason") not in ("NO_FACE", "NO_SHEEN"):
        return None  # an error / missing detector is retried
    return row


def _job(args: tuple[str, str, str, str, int]) -> tuple[str, dict[str, Any]]:
    uid, src, dst, level, threads = args
    row = deshine_clip(Path(src), Path(dst), level=level, threads=threads)
    try:
        side = Path(dst).with_suffix(".deshine.json")
        side.write_text(json.dumps({**row, "unit_id": uid}, ensure_ascii=False, indent=1), encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass
    return uid, row


def run_jobs(jobs: list[tuple[str, str, str]], *, level: str, n_workers: int) -> dict[str, dict[str, Any]]:
    args = [(uid, src, dst, level, 1) for uid, src, dst in jobs]
    if n_workers <= 1 or len(args) <= 1:
        return dict(_job(a) for a in args)
    with ProcessPoolExecutor(max_workers=n_workers) as pool:
        return dict(pool.map(_job, args))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--job", nargs=3, action="append", metavar=("UNIT", "SRC", "DST"), default=[])
    ap.add_argument("--summary", type=Path)
    ap.add_argument("--strength", default=None)
    ap.add_argument("--workers", type=int, default=0)
    ap.add_argument("--measure", action="append", type=Path, default=[])
    a = ap.parse_args(argv)
    if a.measure:
        for clip in a.measure:
            print(json.dumps(measure_clip(clip), ensure_ascii=False), flush=True)
        return 0
    level = a.strength if a.strength in STRENGTHS else strength()
    t0 = time.perf_counter()
    rows = run_jobs([tuple(j) for j in a.job], level=level, n_workers=a.workers or workers())
    summary = {"schema": REPORT_SCHEMA, "algo_version": ALGO_VERSION, "strength": level, "units": rows,
               "wall_seconds": round(time.perf_counter() - t0, 2)}
    if a.summary:
        a.summary.parent.mkdir(parents=True, exist_ok=True)
        a.summary.write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    for uid, row in rows.items():
        print(f"FACE_DESHINE unit={uid} {row.get('status')} reason={row.get('reason')} seconds={row.get('seconds')} "
              f"hot_share={((row.get('metrics') or {}).get('before') or {}).get('hot_share')}->"
              f"{((row.get('metrics') or {}).get('after') or {}).get('hot_share')}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
