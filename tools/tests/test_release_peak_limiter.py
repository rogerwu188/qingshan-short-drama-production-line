"""RELEASE_PEAK_LIMITER_V1 (2026-12-15): a few stray peaks never turn a whole episode down.  Synthetic audio only."""
from __future__ import annotations

import math
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "lines/nalu/runtime/tools"), str(ROOT)]
import final_cut_audio_bed as bed  # noqa: E402
import foley_sfx_layer as foley  # noqa: E402
from tools import line_loudness as ll  # noqa: E402
from tools import true_peak_limiter as tpl  # noqa: E402

SR = 48000


def programme(seconds: float = 20.0, lufs: float = -14.4, seed: int = 3) -> np.ndarray:
    """Speech-like stereo: band-limited noise in syllables, peaks well under full scale."""
    rng = np.random.default_rng(seed)
    n = int(seconds * SR)
    t = np.arange(n) / SR
    tone = sum(np.sin(2 * math.pi * f * t + p) / k for k, (f, p) in enumerate(((180, 0), (410, 1), (900, 2)), 1))
    x = (tone + 0.2 * rng.standard_normal(n)) * (0.55 + 0.45 * np.sin(2 * math.pi * 3.5 * t))
    x = np.stack([x, x], axis=1).astype(np.float32)
    return bed.scale_to_lufs(x, lufs)[0]


def with_hits(x: np.ndarray, at=(5.0, 12.0), level: float = 1.8, ms: int = 12) -> np.ndarray:
    y = x.copy()
    for s in at:
        a, m = int(s * SR), int(ms / 1000 * SR)
        y[a:a + m] += (level * np.hanning(m) * np.sin(np.arange(m) * 0.12))[:, None].astype(np.float32)
    return y


def test_stray_hits_are_caught_and_the_programme_reaches_the_target():
    x = with_hits(programme())
    assert tpl.true_peak_dbtp(x) > 3.0                                  # the old static gain would lose 5+ dB here
    y, rec = tpl.normalise(x, SR, -14.0, -2.0)
    assert rec["status"] == "ON_TARGET" and not rec["limited_by_clean_headroom"]
    assert abs(rec["lufs_after"] + 14.0) <= 0.15
    assert tpl.true_peak_dbtp(y) <= -1.9
    assert rec["seconds_over_3db"] < 0.2


def test_outside_the_hits_only_the_gain_changes():
    x = with_hits(programme())
    y, rec = tpl.normalise(x, SR, -14.0, -2.0)
    gain = 10 ** (rec["gain_db"] / 20)
    for a, b in ((0.5, 4.9), (5.6, 11.9), (12.6, 19.5)):                # no pumping: back to unity within 0.6 s
        i, j = int(a * SR), int(b * SR)
        assert np.max(np.abs(y[i:j] - x[i:j] * gain)) < 1e-3


def test_nothing_over_the_ceiling_is_bit_exact():
    x = programme(5.0, -24.0)
    y, did = tpl.limit(x, SR, -2.0)
    assert np.array_equal(x, y) and did["max_reduction_db"] == 0.0


def test_intersample_peak_is_seen():
    t = np.arange(SR) / SR
    x = np.sin(2 * math.pi * (SR / 4) * t + math.pi / 4)                # samples at 0.707, true peak 1.0
    assert np.abs(x).max() < 0.72
    assert tpl.true_peak_dbtp(x) == pytest.approx(0.0, abs=0.2)


def test_dense_peaks_take_the_best_clean_level_instead_of_being_crushed():
    rng = np.random.default_rng(1)
    x = np.zeros((10 * SR, 2), dtype=np.float32)
    for a in range(0, 10 * SR - 2400, 4800):                             # a hit every 100 ms, nothing in between
        x[a:a + 240] = (0.9 * rng.standard_normal(240) * np.hanning(240))[:, None]
    y, rec = tpl.normalise(x, SR, -8.0, -2.0)
    assert rec["status"] == "BEST_CLEAN_LEVEL" and rec["limited_by_clean_headroom"]
    assert rec["share_over_3db"] <= tpl.MAX_WORK_SHARE and rec["loudness_lost_lu"] <= tpl.MAX_LOUDNESS_LOST_LU
    assert tpl.true_peak_dbtp(y) <= -1.9 and rec["lufs_after"] < -8.0


def test_silence_is_left_alone():
    y, rec = tpl.normalise(np.zeros((SR, 2), dtype=np.float32), SR, -14.0, -2.0)
    assert rec["status"] == "SILENT" and not y.any()


def test_line_boost_stops_at_the_lines_own_peaks():
    # E13 65.5 s: a short window over near-silence whose end touches the next loud word
    x = programme(12.0, -13.0)
    x[int(6.0 * SR):int(6.28 * SR)] *= 0.05
    rows = [{"start": 1.0, "end": 3.0}, {"start": 3.5, "end": 5.5}, {"start": 6.0, "end": 6.28}, {"start": 8.0, "end": 10.0}]
    y, rep = ll.level_lines(x, SR, rows)
    line = next(r for r in rep["lines"] if r["start"] == 6.0)
    assert line["gain_held_by_peak_room"] and line["gain_db"] < 8.0
    assert np.abs(y).max() <= 10 ** (ll.PEAK_ROOM_DBFS / 20) * 1.1


def test_a_really_quiet_line_is_still_raised():
    x = programme(12.0, -14.0)
    x[int(6.0 * SR):int(8.0 * SR)] *= 10 ** (-5 / 20)
    _, rep = ll.level_lines(x, SR, [{"start": 1.0, "end": 3.0}, {"start": 3.5, "end": 5.5}, {"start": 6.0, "end": 8.0}])
    assert rep["lines"][2]["gain_db"] == pytest.approx(5.0, abs=0.3)


def test_hot_line_comes_down_sooner_than_a_quiet_one_goes_up():
    rows = [{"start": i, "end": i + .5, "lufs": v} for i, v in enumerate((-13.0, -13.0, -12.2, -13.8, -13.0))]
    gains = [r["gain_db"] for r in ll.plan_gains(rows)["lines"]]
    assert gains == [0.0, 0.0, -0.8, 0.0, 0.0]


def test_a_knock_inside_an_ambience_clip_is_held():
    rng = np.random.default_rng(5)
    rain = (0.01 * rng.standard_normal((SR * 8, 2))).astype(np.float32)
    rain[4 * SR:4 * SR + 400] += 0.9
    picker = foley.ClipPicker([{"clip_id": "r", "event": "amb_rain", "path": "r"}], 1)
    out, _, beds = foley.render_layer(np.zeros((SR * 20, 2), dtype=np.float32), [], [{"event": "amb_rain", "start": 0.0, "end": 20.0}],
                                      picker, [], decoder=lambda _p: rain)
    assert beds and beds[0]["peak_hold"]["max_reduction_db"] > 6.0
    assert np.abs(out).max() <= 10 ** (foley.BED_PEAK_CEIL_DBFS / 20) * 1.02
    quiet = np.sqrt(np.mean(out[int(2 * SR):int(3 * SR)] ** 2))
    assert quiet > 0.001                                                  # the rain itself keeps its level


def test_overshoot_is_lowered_only_around_the_spot():
    ceiling = np.full(40000, -2.0)
    peaks = np.full(40000, 0.5)
    peaks[20000] = 10 ** (2.1 / 20)                                        # E08: the encode came back at +2.1 dBTP
    new, hits = bed.overshoot_ceiling(ceiling, peaks)
    assert hits == 1 and new[20000] == pytest.approx(-2.0 - 3.7, abs=0.01)
    assert new[19000] == -2.0 and new[21000] == -2.0


def test_limiter_failure_falls_back_to_the_static_gain(monkeypatch, tmp_path):
    monkeypatch.setattr(bed, "program_level_render", lambda *a: (_ for _ in ()).throw(RuntimeError("x")))
    monkeypatch.setattr(bed, "write_wav_f32", lambda *a: None)
    monkeypatch.setattr(bed, "static_program_gain_render", lambda *a: {"mode": "STATIC_PROGRAM_GAIN"})
    rec = bed.final_level(np.zeros((10, 2)), Path("v"), Path("o"), tmp_path)
    assert rec["mode"] == "STATIC_PROGRAM_GAIN" and "RuntimeError" in rec["limiter_error"]


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg not installed")
def test_delivered_file_is_on_target_and_under_the_platform_peak(tmp_path):
    video = tmp_path / "in.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=black:s=64x64:r=10:d=20", "-pix_fmt", "yuv420p",
                    str(video)], check=True)
    rec = bed.final_level(with_hits(programme()), video, tmp_path / "out.mp4", tmp_path)
    assert rec["mode"] == "RELEASE_PEAK_LIMITER_V1", rec
    got = bed.dvm.measure_program_loudness(tmp_path / "out.mp4")
    assert abs(got["integrated_lufs"] + 14.0) <= 0.4 and got["true_peak_dbtp"] <= -1.0
