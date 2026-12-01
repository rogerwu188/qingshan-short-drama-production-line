"""clip_lens_gaze: runs of lens-facing speech frames (owner review of the E20 v2 demo, 2026-11-30)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "lines/nalu/runtime/tools"))
import clip_lens_gaze as g  # noqa: E402


def test_runs_flag_half_a_second_of_the_same_speaker():
    step = 1 / 8
    samples = [{"t": i * step, "speaker": "ashi", "speaker_seen": True, "lens": 2 <= i <= 5} for i in range(10)]
    out = g._runs(samples, step)
    assert out["flagged"] == [{"speaker": "ashi", "start": 0.25, "end": 0.625, "seconds": 0.5}]
    short = [{"t": i * step, "speaker": "ashi", "speaker_seen": True, "lens": i in (2, 3)} for i in range(10)]
    assert g._runs(short, step)["flagged"] == []


def test_facing_lens_needs_a_frontal_big_enough_face():
    assert g.facing_lens({"yaw": 5, "pitch": 3, "width": 0.1})
    assert not g.facing_lens({"yaw": 30, "pitch": 3, "width": 0.1})
    assert not g.facing_lens({"yaw": 5, "pitch": 3, "width": 0.03})
