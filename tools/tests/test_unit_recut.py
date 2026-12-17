"""unit_recut.py pure functions (Roger 2026-10-30 E12 item 3: free editorial re-cuts of generated units)."""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "lines/nalu/runtime/tools"))

import unit_recut as ur  # noqa: E402


def seg(vu, vi, vo, au=None, ai=None, ao=None, label=""):
    return {"video": [vu, vi, vo], "audio": [au or vu, vi if ai is None else ai, vo if ao is None else ao], "label": label}


class SegmentValidationTests(unittest.TestCase):
    def test_equal_length_picture_and_sound_is_valid(self):
        self.assertEqual(ur.validate_segments("U", [seg("U", 0.0, 1.4), seg("V", 1.0, 1.52, "U", 4.65, 5.17)]), [])

    def test_length_mismatch_and_bad_order_are_reported(self):
        problems = ur.validate_segments("U", [seg("U", 0.0, 1.0, "U", 0.0, 1.5), seg("U", 2.0, 1.0)])
        self.assertEqual(len(problems), 2)
        self.assertIn("differ in length", problems[0])
        self.assertIn("in < out", problems[1])

    def test_empty_plan_is_invalid(self):
        self.assertEqual(ur.validate_segments("U", []), ["U: no segments"])


class InternalCutTests(unittest.TestCase):
    def test_cut_positions_are_where_the_picture_source_jumps(self):
        segs = [seg("U", 0.0, 1.4), seg("U", 1.4, 2.0), seg("V", 1.0, 1.5), seg("U", 3.0, 4.0)]
        # U 0–1.4 then U 1.4–2.0 is continuous (no cut); V at 2.0; back to U (non-contiguous) at 2.5
        self.assertEqual(ur.internal_cuts(segs), [2.0, 2.5])

    def test_digest_is_order_sensitive(self):
        a = [seg("U", 0.0, 1.0), seg("V", 0.0, 1.0)]
        b = [seg("V", 0.0, 1.0), seg("U", 0.0, 1.0)]
        self.assertNotEqual(ur.plan_digest(a), ur.plan_digest(b))
        self.assertEqual(ur.plan_digest(a), ur.plan_digest(json.loads(json.dumps(a))))


class ReframeTests(unittest.TestCase):
    def test_reframe_must_be_fractions_inside_the_frame(self):
        good = dict(seg("U", 2.375, 5.167), reframe=[0.0, 0.14, 0.56, 0.56])
        self.assertEqual(ur.validate_segments("U", [good]), [])
        for bad in ([0.5, 0.0, 0.6, 0.5], [0.0, 0.0, 0.0, 0.5], [0.1, 0.1, 0.5], "left"):
            problems = ur.validate_segments("U", [dict(seg("U", 0.0, 1.0), reframe=bad)])
            self.assertEqual(len(problems), 1, bad)
            self.assertIn("reframe", problems[0])

    def test_a_punch_in_on_contiguous_frames_is_a_cut(self):
        segs = [seg("U", 0.0, 2.375), dict(seg("U", 2.375, 5.167), reframe=[0.0, 0.14, 0.56, 0.56])]
        self.assertEqual(ur.internal_cuts(segs), [2.375])


class AppliedSourcesTests(unittest.TestCase):
    def test_only_applied_rows_with_matching_output_sha_are_usable(self):
        with tempfile.TemporaryDirectory() as tmp:
            good = Path(tmp) / "A.mp4"
            good.write_bytes(b"derived-a")
            sha = hashlib.sha256(b"derived-a").hexdigest()
            report = {"units": {
                "A": {"status": "APPLIED", "output": str(good), "output_sha256": sha},
                "B": {"status": "APPLIED", "output": str(Path(tmp) / "B.mp4"), "output_sha256": "00"},
                "C": {"status": "INVALID", "output": str(good), "output_sha256": sha},
                "D": {"status": "APPLIED", "output": str(good), "output_sha256": "ff"},
            }}
            self.assertEqual(sorted(ur.applied_sources(report)), ["A"])


class LevelledAudioTests(unittest.TestCase):
    """ROAN E01 (2026-12-16): a re-cut unit kept its raw sound although S7 had levelled it."""

    def make(self, d: Path) -> tuple[Path, Path, Path]:
        src = d / "video"
        src.mkdir()
        clip, copy = src / "U.mp4", d / "U.mov"
        for path, volume, codec in ((clip, "0dB", "aac"), (copy, "-20dB", "pcm_s16le")):
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=gray:s=64x112:r=24:d=2", "-f", "lavfi",
                            "-i", f"sine=440:r=48000:d=2,volume={volume}", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                            "-c:a", codec, str(path)], check=True)
        (d / "plan.json").write_text(json.dumps({"schema": ur.PLAN_SCHEMA, "units": {"U": {"segments": [seg("U", 0.0, 1.5)]}}}))
        (d / "level.json").write_text(json.dumps({"units": {"U": {
            "status": "APPLIED", "source_sha256": ur.sha256_file(clip), "output": str(copy),
            "output_sha256": ur.sha256_file(copy)}}}))
        return src, clip, copy

    @staticmethod
    def volume(path: Path) -> float:
        err = subprocess.run(["ffmpeg", "-hide_banner", "-i", str(path), "-af", "volumedetect", "-f", "null", "-"],
                             capture_output=True, text=True).stderr
        return float(re.search(r"mean_volume: (-?[\d.]+)", err).group(1))

    @unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg")
    def test_a_recut_plays_the_levelled_sound_while_it_belongs_to_the_clip(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            src, clip, copy = self.make(d)
            raw = ur.run(d / "plan.json", src, d / "out", d / "r.json")["units"]["U"]
            loud = self.volume(Path(raw["output"]))
            row = ur.run(d / "plan.json", src, d / "out", d / "r.json", levelling=d / "level.json")["units"]["U"]
            self.assertNotIn("reused", row)  # the sound changed: rendered again
            self.assertAlmostEqual(self.volume(Path(row["output"])), loud - 20, delta=1.5)
            clip.write_bytes(clip.read_bytes() + b"x")  # another take: the old levelled copy is not its sound
            self.assertEqual(ur.levelled_audio(d / "level.json", src), {})


class DryRunTests(unittest.TestCase):
    def test_dry_run_validates_and_records_without_rendering(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "src"
            src.mkdir()
            (src / "E99-VU-001.mp4").write_bytes(b"clip-1")
            (src / "E99-VU-002.mp4").write_bytes(b"clip-2")
            plan = Path(tmp) / "plan.json"
            plan.write_text(json.dumps({"schema": ur.PLAN_SCHEMA, "episode": "E99", "units": {
                "E99-VU-001": {"reason": "drop babble", "segments": [seg("E99-VU-001", 0.0, 1.0),
                                                                     seg("E99-VU-002", 0.5, 1.0, "E99-VU-001", 2.0, 2.5)]},
                "E99-VU-003": {"segments": [seg("E99-VU-003", 0.0, 1.0)]},
            }}), encoding="utf-8")
            report = ur.run(plan, src, Path(tmp) / "out", Path(tmp) / "report.json", dry_run=True)
            self.assertEqual(report["status"], "FAIL")       # VU-003 source missing is a problem
            row = report["units"]["E99-VU-001"]
            self.assertEqual(row["status"], "DRY_RUN")
            self.assertEqual(row["duration"], 1.5)
            self.assertEqual(row["internal_cuts_s"], [1.0])
            self.assertEqual(row["frames_borrowed_from"], ["E99-VU-002"])
            self.assertEqual(set(row["sources_sha256"]), {"E99-VU-001", "E99-VU-002"})
            self.assertEqual(report["units"]["E99-VU-003"]["status"], "SOURCE_MISSING")
            self.assertFalse((Path(tmp) / "out").exists())

    def test_a_segment_may_come_from_another_take_of_the_unit(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp)
            (src / "_alt_takes").mkdir()
            (src / "E99-VU-009.mp4").write_bytes(b"a")
            (src / "_alt_takes" / "E99-VU-009__take2.mp4").write_bytes(b"b")
            (src / "_alt_takes" / "E99-VU-009.mp4").write_bytes(b"c")
            self.assertEqual(ur.clip_path("E99-VU-009", src), src / "E99-VU-009.mp4")  # the unit's own clip first
            self.assertEqual(ur.clip_path("E99-VU-009__take2", src), src / "_alt_takes" / "E99-VU-009__take2.mp4")

    def test_wrong_schema_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            plan = Path(tmp) / "plan.json"
            plan.write_text(json.dumps({"schema": "other", "units": {}}), encoding="utf-8")
            with self.assertRaises(SystemExit):
                ur.run(plan, Path(tmp), Path(tmp) / "out", Path(tmp) / "r.json", dry_run=True)


if __name__ == "__main__":
    unittest.main()
