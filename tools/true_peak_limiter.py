#!/usr/bin/env python3
"""Programme loudness with a transparent true-peak limiter (S7 final mix; pure numpy / scipy, free).

Why (2026-12-15, 13 episodes of one series + two language tests measured): the last S7 step reached -14 LUFS with one
static gain that was cut back until the single highest peak fitted under -1.5 dBTP.  One 50 ms hit therefore turned a
whole episode down: E13 left at -20.6 LUFS (gain -6.0 dB for 4 blocks of 100 ms out of 1111), E02 -19.6, E05 -18.1,
the cartoon E01 -17.3.  Here the gain goes to the target and only the peaks that stick out are caught:

* ``limit``: 4x oversampled peak detection, look-ahead (the gain is already down when the peak arrives, so nothing
  clips), raised-cosine attack, ``RELEASE_S`` release.  Outside a caught peak the signal is untouched (bit-exact);
* ``normalise``: the gain that puts the integrated loudness on target through the limiter, as long as the limiter only
  does peak work.  When it would have to squash the programme (more than ``MAX_WORK_SHARE`` of the time over
  ``WORK_DB``, or more than ``MAX_LOUDNESS_LOST_LU`` of loudness taken away) the gain is backed off to the highest
  clean one and the result says ``limited_by_clean_headroom``.  Never raises for a hard mix, never blocks.
"""
from __future__ import annotations

import math
from typing import Any

import numpy as np

BLOCK = 12                     # samples per detector block (0.25 ms at 48 kHz)
LOOKAHEAD_S = 0.005
RELEASE_S = 0.060
OVERSAMPLE = 4
WORK_DB = 3.0                  # gain reduction that counts as real limiter work
MAX_WORK_SHARE = 0.02          # share of the programme time that may sit over WORK_DB
MAX_LOUDNESS_LOST_LU = 1.0     # loudness the limiter may take away
TARGET_TOLERANCE_LU = 0.1


def db_to_lin(db: float) -> float:
    return 10.0 ** (db / 20.0)


def block_peaks(x: np.ndarray, *, block: int = BLOCK, oversample: int = OVERSAMPLE, chunk: int = 1 << 18) -> np.ndarray:
    """Oversampled (true) peak per block over all channels; chunked so a long episode stays small in memory."""
    from scipy.signal import resample_poly
    x = x[:, None] if x.ndim == 1 else x
    n, pad = len(x), 64
    out = np.zeros(-(-n // block), dtype=np.float64)
    step = max(block, chunk // block * block)
    for s in range(0, n, step):
        e = min(n, s + step)
        a, b = max(0, s - pad), min(n, e + pad)
        up = np.abs(resample_poly(x[a:b].astype(np.float32), oversample, 1, axis=0)).max(axis=1)
        up = up[(s - a) * oversample:(e - a) * oversample]
        peak = np.maximum(up.reshape(-1, oversample).max(axis=1), np.abs(x[s:e]).max(axis=1))
        short = -len(peak) % block
        if short:
            peak = np.concatenate([peak, np.zeros(short)])
        out[s // block:s // block + len(peak) // block] = peak.reshape(-1, block).max(axis=1)
    return out


def true_peak_dbtp(x: np.ndarray) -> float:
    peaks = block_peaks(x)
    return 20.0 * math.log10(max(float(peaks.max()) if len(peaks) else 0.0, 1e-9))


def gain_blocks(peaks: np.ndarray, ceiling_db: float | np.ndarray, *, sr: int, block: int = BLOCK,
                lookahead_s: float = LOOKAHEAD_S, release_s: float = RELEASE_S) -> np.ndarray:
    """Linear gain per block (<= 1).  ``ceiling_db`` may be one value or one per block."""
    from scipy.ndimage import minimum_filter1d
    ceiling = np.power(10.0, np.asarray(ceiling_db, dtype=np.float64) / 20.0)
    need = np.minimum(1.0, ceiling / np.maximum(peaks, 1e-9))
    if not len(need) or float(need.min()) >= 1.0:
        return np.ones(len(need))
    look = max(1, int(round(lookahead_s * sr / block)))
    held = minimum_filter1d(need, size=2 * look + 3, mode="nearest")   # +1 each side: the per-sample interpolation
    back = 1.0 - math.exp(-block / (release_s * sr))
    out, cur = held.tolist(), 1.0
    for i, h in enumerate(out):
        cur = min(h, cur + (1.0 - cur) * back)
        out[i] = cur
    curve = np.asarray(out)
    curve[curve > 1.0 - 1e-4] = 1.0                                    # the release ends: bit-exact again
    window = np.hanning(2 * look + 3)[1:-1]
    padded = np.concatenate([np.full(look, curve[0]), curve, np.full(look, curve[-1])])
    return np.minimum(1.0, np.convolve(padded, window / window.sum(), mode="valid"))


def apply_gain(x: np.ndarray, gain: np.ndarray, *, block: int = BLOCK) -> np.ndarray:
    if not len(gain) or float(gain.min()) >= 1.0:
        return x.astype(np.float32)
    centres = (np.arange(len(gain)) + 0.5) * block - 0.5
    curve = np.interp(np.arange(len(x)), centres, gain).astype(np.float32)
    return (x * (curve[:, None] if x.ndim == 2 else curve)).astype(np.float32)


def work(gain: np.ndarray, *, sr: int, block: int = BLOCK) -> dict[str, Any]:
    """What the limiter did, in words a mixer reads off the gain-reduction meter."""
    if not len(gain):
        return {"max_reduction_db": 0.0, "share_over_1db": 0.0, "share_over_3db": 0.0, "seconds_over_3db": 0.0}
    db = -20.0 * np.log10(np.maximum(gain, 1e-6))
    return {"max_reduction_db": round(float(db.max()), 2), "share_over_1db": round(float(np.mean(db > 1.0)), 5),
            "share_over_3db": round(float(np.mean(db > WORK_DB)), 5),
            "seconds_over_3db": round(float(np.sum(db > WORK_DB)) * block / sr, 3)}


def limit(x: np.ndarray, sr: int, ceiling_db: float | np.ndarray, *, peaks: np.ndarray | None = None
          ) -> tuple[np.ndarray, dict[str, Any]]:
    """(x with every true peak under ``ceiling_db``, what the limiter did)."""
    gain = gain_blocks(block_peaks(x) if peaks is None else peaks, ceiling_db, sr=sr)
    return apply_gain(x, gain), work(gain, sr=sr)


def _loudness(x: np.ndarray, sr: int) -> float:
    try:
        from tools import line_loudness as lines
    except ImportError:  # pragma: no cover - run from tools/
        import line_loudness as lines  # type: ignore
    return lines.gated_loudness(lines.k_weight(x, sr), sr)


def normalise(x: np.ndarray, sr: int, target_lufs: float, ceiling_db: float | np.ndarray, *,
              max_gain_db: float = 24.0) -> tuple[np.ndarray, dict[str, Any]]:
    """(x on ``target_lufs`` with its true peaks under the ceiling, record); see the module text."""
    before = _loudness(x, sr)
    if not math.isfinite(before):
        return x.astype(np.float32), {"status": "SILENT", "gain_db": 0.0}
    peaks = block_peaks(x)

    def render(gain_db: float) -> tuple[np.ndarray, dict[str, Any], float]:
        lin = db_to_lin(gain_db)
        y, did = limit((x * lin).astype(np.float32), sr, ceiling_db, peaks=peaks * lin)
        return y, did, _loudness(y, sr)

    def clean(gain_db: float, did: dict[str, Any], after: float) -> bool:
        return did["share_over_3db"] <= MAX_WORK_SHARE and before + gain_db - after <= MAX_LOUDNESS_LOST_LU

    gain = min(max_gain_db, target_lufs - before)
    y, did, after = render(gain)
    for _ in range(4):
        if abs(after - target_lufs) <= TARGET_TOLERANCE_LU or not clean(gain, did, after) or gain >= max_gain_db:
            break
        gain = min(max_gain_db, gain + target_lufs - after)
        y, did, after = render(gain)
    backed_off = False
    if not clean(gain, did, after):
        backed_off = True
        # no limiter at all is always clean: that is the floor of the search
        low = min(gain, float(np.min(np.asarray(ceiling_db))) - 20.0 * math.log10(max(float(peaks.max()), 1e-9)))
        high, best = gain, None
        for _ in range(7):
            mid = (low + high) / 2.0
            trial = render(mid)
            if clean(mid, trial[1], trial[2]):
                low, best = mid, trial
            else:
                high = mid
        gain, (y, did, after) = low, best if best is not None else render(low)
    return y, {"status": "BEST_CLEAN_LEVEL" if backed_off else "ON_TARGET", "gain_db": round(gain, 3),
               "limited_by_clean_headroom": backed_off, "lufs_before": round(before, 2), "lufs_after": round(after, 2),
               "loudness_lost_lu": round(before + gain - after, 2), **did}
