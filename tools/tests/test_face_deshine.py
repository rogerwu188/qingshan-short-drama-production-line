#!/usr/bin/env python3
"""Free face de-shine in S7 and the end of paid 「油腻」 redos (owner 2026-12-14, 焚骨宴 E12, 「按照你推荐的做吧」).

E12 A/B (评审与测试/油腻脸AB/视频去油光_E12): paid 油腻 redos fixed 1 of 21 units over E03-E11 and a lighting prompt
changed nothing (11.94 cr); the local de-shine at medium cut the face hot-spot share 52-84 % with 96-98 % texture
kept and lamps / windows untouched.  The engine now de-shines every admitted live-action unit in S7 (InsightFace
face tracks, never Haar; bright-practical guard; temporal smoothing; audio copied) and every 「油腻」 finding -- S6
Q2 or final review, mild or severe -- is recorded instead of bought; a unit redone for another reason carries the
matte sentence for free.  ``NALU_OILY_PAID_REDO=1`` reverts the redo rule, ``NALU_FACE_DESHINE=0`` the filter.

The frame fixture is a real E12 VU-005 frame (768x1344, man in the corridor next to a lit oil lamp).  The detector is
stubbed with that frame's InsightFace box (det_10g, 2026-12-14) so the test runs without the model; a detector test
runs only where InsightFace's buffalo_l is installed.  No network, no provider, no credits.
"""
from __future__ import annotations

import hashlib
import inspect
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
for _p in (ROOT / "lines" / "nalu" / "runtime" / "tools", ROOT / "tools", ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

try:
    import cv2
    import numpy as np
except Exception:  # pragma: no cover - the engine venv always has OpenCV
    cv2 = None

import face_deshine as fd  # noqa: E402
import final_fix_round as ffr  # noqa: E402
import processing_artifact_check as pac  # noqa: E402
import q2_auto_redo as redo  # noqa: E402

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "face_deshine" / "E12-VU-005_t4.jpg"
FACE_BOX = (188, 255, 225, 309)   # det_10g on the fixture (x, y, w, h)
HAVE_FFMPEG = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))
SHA = "ab" * 32


def _frame():
    return cv2.imread(str(FIXTURE))


def _region(image, boxes):
    tracks = fd.FaceTracks()
    region, sel = tracks.region(list(boxes), fd.skin_mask(image))
    return region, sel


@unittest.skipIf(cv2 is None, "OpenCV not installed")
class FrameFilterTests(unittest.TestCase):
    def setUp(self):
        self.img = _frame()
        self.L = fd.lab_of(self.img)[..., 0]

    def test_face_highlights_drop_texture_stays_lamp_and_background_untouched(self):
        region, sel = _region(self.img, [FACE_BOX])
        out, corr = fd.deshine_frame(self.img, region, [FACE_BOX[2]], fd.STRENGTHS["medium"])
        self.assertEqual(out.shape, self.img.shape)
        self.assertGreater(corr, fd.MIN_CORRECTION_L)
        before, after = fd.face_stats(self.img, sel), fd.face_stats(out, sel)
        self.assertLess(after["hot_share"], before["hot_share"] * 0.6, (before, after))
        self.assertLess(after["p99_minus_median"], before["p99_minus_median"])
        self.assertGreater(after["fine"] / before["fine"], 0.9, "pores / fine texture kept")
        lamp = self.L >= fd.LIGHT_SOURCE_L
        self.assertGreater(int(lamp.sum()), 100, "the fixture holds the lit oil lamp")
        diff = np.abs(out.astype(int) - self.img.astype(int)).max(axis=2)
        self.assertLessEqual(int(diff[lamp].max()), 1, "a practical light is never corrected")
        x, y, w, h = FACE_BOX
        outside = np.ones(self.L.shape, bool)
        outside[max(0, y - h // 2):y + h + h // 2, max(0, x - w // 2):x + w + w // 2] = False
        self.assertLessEqual(int(diff[outside].max()), 1, "nothing off the face moves")

    def test_strengths_are_ordered_and_medium_is_the_default(self):
        region, sel = _region(self.img, [FACE_BOX])
        hot = {k: fd.face_stats(fd.deshine_frame(self.img, region, [FACE_BOX[2]], p)[0], sel)["hot_share"]
               for k, p in fd.STRENGTHS.items()}
        self.assertGreater(hot["light"], hot["medium"])
        self.assertGreater(hot["medium"], hot["strong"])
        self.assertEqual(fd.strength({}), "medium")
        self.assertEqual(fd.strength({fd.ENV_STRENGTH: "strong"}), "strong")
        self.assertEqual(fd.strength({fd.ENV_STRENGTH: "bogus"}), "medium")
        self.assertTrue(fd.enabled({}))
        self.assertFalse(fd.enabled({fd.ENV_FLAG: "0"}))
        self.assertEqual(fd.workers({}, cpu=4), 2)
        self.assertEqual(fd.workers({fd.ENV_WORKERS: "1"}, cpu=4), 1)

    def test_guard_drops_a_box_on_the_lamp_and_keeps_the_face(self):
        ys, xs = np.nonzero(self.L >= fd.LIGHT_SOURCE_L)
        cy, cx = int(np.median(ys)), int(np.median(xs))
        lamp_box = (max(0, cx - 40), max(0, cy - 40), 80, 80)
        self.assertEqual(fd.guard_boxes([FACE_BOX, lamp_box], self.img), [FACE_BOX])
        dark = (0, 0, 60, 60)  # a box with no skin (wall / night sky)
        self.assertEqual(fd.guard_boxes([dark], self.img), [])

    def test_no_face_no_change(self):
        region, _sel = _region(self.img, [])
        out, corr = fd.deshine_frame(self.img, region, [], fd.STRENGTHS["medium"])
        self.assertIs(out, self.img)
        self.assertEqual(corr, 0.0)

    def test_mask_holds_through_a_missed_detection_and_fades(self):
        tracks, skin = fd.FaceTracks(), fd.skin_mask(self.img)
        peaks = []
        for k in range(10):
            active = tracks.update([FACE_BOX] if k not in (4, 5) else [])  # two frames without a detection
            region, _ = tracks.region(active, skin)
            peaks.append(float(region.max()))
        self.assertEqual(peaks[0], 0.0, "a track acts after MIN_AGE frames")
        self.assertGreater(min(peaks[3:]), 0.5, "no pop when the detector misses a frame")
        tracks.reset()
        self.assertEqual(tracks.update([]), [])

    @unittest.skipUnless(fd.face_detector() is not None, "InsightFace buffalo_l not installed")
    def test_insightface_finds_the_face_not_the_lamp(self):
        boxes = fd.guard_boxes(fd.face_detector()(self.img), self.img)
        self.assertEqual(len(boxes), 1)
        bx, by, bw, bh = boxes[0]
        self.assertLess(abs(bx - FACE_BOX[0]) + abs(by - FACE_BOX[1]), 30)

    def test_detector_is_never_haar(self):
        import burned_text_removal as btr
        with mock.patch.object(btr, "_insightface_det_path", return_value=None):
            self.assertIsNone(btr.make_face_detector(1, allow_haar=False))
        src = inspect.getsource(fd.face_detector)
        self.assertIn("allow_haar=False", src)


@unittest.skipIf(cv2 is None or not HAVE_FFMPEG, "OpenCV / ffmpeg not installed")
class ClipTests(unittest.TestCase):
    """A short clip built from the real frame (small drift, a 440 Hz tone): frames, rate and audio bytes kept."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="deshine_test_"))
        img = cv2.resize(_frame(), (384, 672), interpolation=cv2.INTER_AREA)
        cls.box = tuple(int(v / 2) for v in FACE_BOX)
        frames = cls.tmp / "f"
        frames.mkdir()
        for k in range(12):
            cv2.imwrite(str(frames / f"{k:03d}.png"), np.roll(img, k % 3, axis=1))
        cls.src = cls.tmp / "src.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-framerate", "24", "-i", str(frames / "%03d.png"),
                        "-f", "lavfi", "-i", "sine=frequency=440:duration=0.5", "-c:v", "libx264", "-pix_fmt",
                        "yuv420p", "-c:a", "aac", "-shortest", str(cls.src)], check=True)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    @staticmethod
    def _audio_md5(path):
        return subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-map", "0:a", "-c", "copy", "-f", "md5", "-"],
                              capture_output=True, text=True, check=True).stdout.strip()

    def test_applied_same_frames_audio_copied(self):
        dst = self.tmp / "out" / "VU-1.mp4"
        row = fd.deshine_clip(self.src, dst, detector=lambda f: [self.box])
        self.assertEqual(row["status"], fd.APPLIED, row)
        self.assertTrue(dst.is_file())
        a, b = fd.probe(self.src), fd.probe(dst)
        self.assertEqual((b["frames"], b["width"], b["height"]), (a["frames"], a["width"], a["height"]))
        self.assertEqual(self._audio_md5(dst), self._audio_md5(self.src), "audio stream copied unchanged")
        self.assertEqual(row["source_sha256"], hashlib.sha256(self.src.read_bytes()).hexdigest())
        self.assertEqual(row["output_sha256"], hashlib.sha256(dst.read_bytes()).hexdigest())
        self.assertLess(row["metrics"]["after"]["hot_share"], row["metrics"]["before"]["hot_share"])
        report = {"units": {"VU-1": row}}
        self.assertEqual(list(fd.applied_sources(report)), ["VU-1"])
        self.assertIsNotNone(fd.cached_row(report, "VU-1", row["source_sha256"], "medium"))
        self.assertIsNone(fd.cached_row(report, "VU-1", row["source_sha256"], "strong"))
        self.assertIsNone(fd.cached_row(report, "VU-1", "0" * 64, "medium"))

    def test_no_face_and_errors_keep_the_original(self):
        dst = self.tmp / "out" / "VU-2.mp4"
        row = fd.deshine_clip(self.src, dst, detector=lambda f: [])
        self.assertEqual((row["status"], row["reason"]), (fd.NOT_APPLIED, "NO_FACE"))
        self.assertFalse(dst.exists())

        def boom(frame):
            raise RuntimeError("detector died")
        row = fd.deshine_clip(self.src, dst, detector=boom)
        self.assertEqual((row["status"], row["reason"]), (fd.NOT_APPLIED, "ERROR"))
        self.assertFalse(dst.exists())
        self.assertFalse(any(self.tmp.glob("out/*.partial.mp4")))
        with mock.patch.object(fd, "face_detector", return_value=None):
            row = fd.deshine_clip(self.src, dst)
        self.assertEqual(row["reason"], "NO_DNN_FACE_DETECTOR")
        self.assertEqual(fd.applied_sources({"units": {"VU-2": row}}), {})


class PipelineWiringTests(unittest.TestCase):
    def test_s7_runs_deshine_after_text_removal_and_hands_it_to_the_builder(self):
        import nalu_pipeline as npl
        body = inspect.getsource(npl)
        i_tr = body.index("text_removal = s7_burned_text_removal(ctx, res")
        i_ds = body.index("deshine = s7_face_deshine(ctx, res")
        i_guard = body.index("shot_guard = s7_shot_guard_evidence(ctx, res)")
        self.assertLess(i_tr, i_ds)
        self.assertLess(i_ds, i_guard)
        self.assertIn('build_argv += ["--face-deshine", deshine]', body)
        step = inspect.getsource(npl.s7_face_deshine)
        for words in ('"_deshined"', "DISABLED", "RENDER_STYLE_ANIME", "cached_row"):
            self.assertIn(words, step)

    def test_builder_applies_it_last_and_only_on_exact_source(self):
        src = (ROOT / "tools" / "build_agentcut_from_admitted_storyboard_sources.py").read_text(encoding="utf-8")
        self.assertIn("--face-deshine", src)
        self.assertIn('deshine_row.get("source_sha256") == sha256(Path(final_picture))', src)
        self.assertIn('"source": deshine_meta["deshined_source"] if deshine_meta else final_picture', src)

    def test_overlay_keeps_a_stabilised_unit_derived(self):
        project = {"timeline": {"videoTracks": [{"clips": [
            {"id": "E12-VU-001-VIDEO", "source": "/w/E12/video/_deshined/E12-VU-001.mp4",
             "metadata": {"source_id": "E12-VU-001",
                          "face_deshine": {"picture_source": "/w/E12/video/_stabilized/E12-VU-001.mp4"}}},
            {"id": "E12-VU-002-VIDEO", "source": "/w/E12/video/_deshined/E12-VU-002.mp4",
             "metadata": {"source_id": "E12-VU-002", "face_deshine": {"picture_source": "/w/E12/video/E12-VU-002.mp4"}}},
        ]}]}}
        derived = {c["unit_id"]: c["derived"] for c in pac.picture_clips(project)}
        self.assertEqual(derived, {"E12-VU-001": True, "E12-VU-002": False})


def _q2_item(uid, severity="P1", extra_fail=(), extra_defects=()):
    answers = {"skin_finish_natural": "FAIL", "no_p0_or_p1_defect": "FAIL", "cast_exactly_as_declared": "PASS",
               "planned_actions_happen": "PASS"}
    answers.update({q: "FAIL" for q in extra_fail})
    defects = [{"code": "SKIN_FINISH_OILY", "severity": severity, "description": "额头鼻梁两颊油亮",
                "question_ids": ["skin_finish_natural"]}, *extra_defects]
    return {"item_id": uid, "answers": answers, "defects": defects, "observation": "额头油亮",
            "request_item": {"unit_id": uid, "media": [{"role": "UNIT_VIDEO", "sha256": SHA}]}}


class OilyRedoRetiredTests(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.dict(os.environ, {}, clear=False)
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop("NALU_OILY_PAID_REDO", None)

    def test_s6_q2_oily_p1_is_recorded_not_redone(self):
        rows = redo.with_vlm_failures({"VU-5": {"media_sha256": SHA}}, {"items": [_q2_item("VU-5", "P1")]})
        self.assertNotIn("skin_sheen", rows["VU-5"])
        self.assertEqual(rows["VU-5"]["skin_sheen_mild"]["status"], "DESHINE_HANDLED")
        self.assertEqual(rows["VU-5"]["skin_sheen_mild"]["rule"], redo.OILY_DESHINE_RULE)
        plan = redo.plan(rows, {}, headroom=500, unit_cost=lambda u: 12)
        self.assertEqual(plan["selected"], [])

    def test_unit_redone_for_another_reason_carries_the_matte_sentence(self):
        item = _q2_item("VU-7", "P1", extra_fail=("planned_actions_happen",))
        rows = redo.with_vlm_failures({"VU-7": {"media_sha256": SHA}}, {"items": [item]})
        plan = redo.plan(rows, {}, headroom=500, unit_cost=lambda u: 12, beat_credit_cap=None)
        (row,) = plan["selected"]
        self.assertEqual((row["failures"], row["ride_along"]), (["beat_missing"], ["skin_sheen"]))
        self.assertFalse(redo.needs_own_keyframe(row["failures"]), "the ride-along never buys a keyframe")
        state = {redo.STATE_KEY: {"VU-7": row}}
        self.assertEqual(redo.redo_findings(state, "VU-7"), ["beat_missing", "skin_sheen"])

    def test_s6_deferral_admits_the_clip_as_deshine_handled(self):
        import nalu_pipeline as npl
        plan = npl.plan_s6_owner_deferral({"items": [_q2_item("VU-5")]}, {}, {"VU-5": SHA})
        row = plan["units"]["VU-5"]
        self.assertEqual([i["class"] for i in row["items"]], [npl.DEFER_DESHINE])
        self.assertEqual(row["other_failures_default_terms"], [])
        # another P1 defect is not hidden behind the 油腻 item
        other = _q2_item("VU-6", extra_defects=[{"code": "HAND_ARTIFACT", "severity": "P1", "description": "六指"}])
        row = npl.plan_s6_owner_deferral({"items": [other]}, {}, {"VU-6": SHA})["units"]["VU-6"]
        self.assertEqual(row["other_failures_default_terms"], ["no_p0_or_p1_defect"])

    def test_final_fix_sheen_is_recorded_even_when_clearly_bad(self):
        segments = [{"unit_id": "E12-VU-005", "output_start": 0.0, "output_end": 11.0},
                    {"unit_id": "E12-VU-006", "output_start": 11.0, "output_end": 20.0}]
        findings = [{"source": "QA_CHECKLIST_REVIEWER", "item": "QA-SKIN-SHEEN-DRIFT", "text": "男子额头鼻梁大块油亮反光",
                     "window": [5.0, 5.0]},
                    {"source": "GEMINI_CONFIRMED", "item": "QA-SKIN-SHEEN-DRIFT", "severity": "P1",
                     "text": "男子脸部油亮反光", "window": [5.0, 5.0]}]
        mapped = ffr.mark_owner_redo(ffr.route_processing(ffr.dedupe(ffr.map_findings(findings, segments)), []))
        (f,) = mapped
        self.assertEqual((f["kind"], f["class"], f["owner_redo"], f["trigger"], f["severity"]),
                         ("SKIN_SHEEN", ffr.RECORD, None, False, "P3"))
        self.assertTrue(f["oily_deshine_handled"])
        self.assertFalse(ffr.triggered(False, mapped), "a 油腻 face alone never starts a paid round")
        self.assertEqual(ffr.plan_paid(mapped, budget=45, headroom=500, unit_cost=lambda u: 12)["selected"], [])

    def test_final_fix_ride_along_on_a_unit_redone_for_a_burn(self):
        segments = [{"unit_id": "E12-VU-005", "output_start": 0.0, "output_end": 11.0}]
        findings = [{"source": "GEMINI_CONFIRMED", "item": "QA-SKIN-SHEEN-DRIFT", "severity": "P1",
                     "text": "男子脸部油亮反光", "window": [5.0, 5.0]},
                    {"source": "GEMINI_CONFIRMED", "item": "QA-PLAN-MISMATCH", "severity": "P1",
                     "text": "the planned hand-over of the tally card never happens", "window": [6.0, 6.0]}]
        mapped = ffr.mark_owner_redo(ffr.route_processing(ffr.dedupe(ffr.map_findings(findings, segments)), []))
        skipped = ffr.redo_value(mapped, env={})
        self.assertIn(ffr.DESHINE_HANDLED, {r["reason"] for r in skipped})
        self.assertEqual(ffr.ride_along_kinds(skipped, "E12-VU-005", ["PLAN_MISMATCH"]), ["SKIN_SHEEN"])

    def test_revert_switch_restores_the_paid_rule(self):
        os.environ["NALU_OILY_PAID_REDO"] = "1"
        self.assertFalse(redo.oily_by_deshine())
        self.assertFalse(ffr.oily_by_deshine())
        rows = redo.with_vlm_failures({"VU-5": {"media_sha256": SHA}}, {"items": [_q2_item("VU-5", "P1")]})
        self.assertEqual(rows["VU-5"]["skin_sheen"]["status"], "FAIL")
        os.environ.pop("NALU_OILY_PAID_REDO")
        self.assertTrue(redo.oily_by_deshine())
        self.assertTrue(ffr.oily_by_deshine())


@unittest.skipIf(cv2 is None, "OpenCV not installed")
class TailHighlightTests(unittest.TestCase):
    def test_tail_pass_uses_the_guarded_dnn_detector_and_spares_the_lamp(self):
        import tail_frame_normalize as tfn
        img = _frame()
        with mock.patch.object(fd, "face_detector", return_value=None):
            self.assertEqual(tfn._dnn_face_boxes(img), [], "no DNN detector: no boxes (never Haar)")
        with mock.patch.object(tfn, "_dnn_face_boxes", return_value=[FACE_BOX]):
            out, info = tfn.suppress_skin_highlights(img)
        self.assertTrue(info["applied"])
        lamp = tfn._lab(img)[..., 0] >= tfn.HL_LIGHT_SOURCE_L
        diff = np.abs(out.astype(int) - img.astype(int)).max(axis=2)
        self.assertLessEqual(int(diff[lamp].max()), 1)
        ys, xs = np.nonzero(lamp)
        lamp_box = (int(np.median(xs)) - 40, int(np.median(ys)) - 40, 80, 80)
        with mock.patch.object(fd, "face_detector", return_value=lambda f: [lamp_box, FACE_BOX]):
            self.assertEqual(tfn._dnn_face_boxes(img), [FACE_BOX], "a box on the lamp is dropped")


if __name__ == "__main__":
    unittest.main()
