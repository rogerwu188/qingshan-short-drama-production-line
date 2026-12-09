"""RESTORED_TAKE_V1 (Mac line L02 E03, 2026-12-08): an abandoned Q2 redo's original takes were restored, but their
tails and their successors' derived start frames stayed parked -> ARE_START_FRAME_MEDIA_NOT_BOUND."""

from __future__ import annotations

import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
for _p in (ROOT / "lines" / "nalu" / "runtime" / "tools", ROOT / "tools", ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import nalu_pipeline as npl  # noqa: E402


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


class RestoredTakeTest(unittest.TestCase):
    def test_parked_tail_and_derived_start_frame_come_back(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            pre, video = d / "pre", d / "video"
            tails, kf = pre / "real_final_frames", pre / "keyframes"
            for x in (tails, kf, video):
                x.mkdir(parents=True)
            (video / "E03-VU-009.mp4").write_bytes(b"original take 9")
            (video / "E03-VU-010.mp4").write_bytes(b"original take 10")
            park_t = tails / "_superseded_run1"; park_t.mkdir()
            (park_t / "E03-VU-009.png").write_bytes(b"tail of 9")
            (park_t / "E03-VU-009.source.sha256").write_text(_sha(video / "E03-VU-009.mp4"))
            park_k = kf / "_superseded_run1_stale_tail"; park_k.mkdir()
            (park_k / "E03-S01-14-keyframe-v1.png").write_bytes(b"tail of 9")
            (park_k / "E03-S01-14-keyframe-v1.derived.json").write_text(
                json.dumps({"source_sha256": hashlib.sha256(b"tail of 9").hexdigest()}))
            dst = kf / "E03-S01-14-keyframe-v1.png"
            ctx = SimpleNamespace(dry=False, run_id="run2", p=SimpleNamespace(preprod=pre, video_media=video))
            units = {"E03-VU-010": {"keyframe_path": dst, "previous_unit_id": "E03-VU-009"}}
            with mock.patch.object(npl, "tail_sourced_units", lambda _c: units), \
                    mock.patch.object(npl, "ENGINE", d):
                out = npl.park_stale_real_final_frames(ctx, ["E03-VU-009", "E03-VU-010"])
            self.assertTrue((tails / "E03-VU-009.png").is_file())
            self.assertTrue(dst.is_file())
            self.assertIn("DERIVED_START_FRAME_RESTORED_WITH_TAKE", [r["status"] for r in out])

    def test_a_frame_from_another_tail_stays_parked(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            pre, video = d / "pre", d / "video"
            tails, kf = pre / "real_final_frames", pre / "keyframes"
            for x in (tails, kf, video):
                x.mkdir(parents=True)
            (video / "E03-VU-010.mp4").write_bytes(b"take 10")
            (video / "E03-VU-009.mp4").write_bytes(b"take 9")
            (tails / "E03-VU-009.png").write_bytes(b"new tail")
            (tails / "E03-VU-009.source.sha256").write_text(_sha(video / "E03-VU-009.mp4"))
            park_k = kf / "_superseded_x_stale_tail"; park_k.mkdir()
            (park_k / "E03-S01-14-keyframe-v1.png").write_bytes(b"old tail")
            (park_k / "E03-S01-14-keyframe-v1.derived.json").write_text(json.dumps({"source_sha256": "0" * 64}))
            dst = kf / "E03-S01-14-keyframe-v1.png"
            ctx = SimpleNamespace(dry=False, run_id="r", p=SimpleNamespace(preprod=pre, video_media=video))
            units = {"E03-VU-010": {"keyframe_path": dst, "previous_unit_id": "E03-VU-009"}}
            with mock.patch.object(npl, "tail_sourced_units", lambda _c: units), mock.patch.object(npl, "ENGINE", d):
                npl.park_stale_real_final_frames(ctx, ["E03-VU-009", "E03-VU-010"])
            self.assertFalse(dst.is_file())


if __name__ == "__main__":
    unittest.main()
