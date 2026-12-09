"""焚骨宴 E01 (device ...0301, owner 2026-12-04): a 「油腻」 lock-off shot, a drifting burned caption, a lost strike and an
invented blood basin.

* clip_lockoff_stabilize: zoom cap, detail guard, lossless pipe, never warps a clip with burned text;
* processing_artifact_check: OILY (cut vs raw clip) and SUBTITLE_DRIFT (OCR box drift) measurements;
* final_fix_round: both are redo TRIGGERS (free re-render without processing / paid redo), never record-only;
* nalu_pipeline: motion-processing skips (burned units, final-fix units) and the round's per-unit setting;
* performance_cut / dialogue_jcut: a decisive action before the first line keeps the head;
* h3_scene_chunk: a blow brings in no basin.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
TOOLS = REPO / "lines" / "nalu" / "runtime" / "tools"
for _p in (TOOLS, REPO / "tools", REPO):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import numpy as np  # noqa: E402

import dialogue_jcut as jc  # noqa: E402
import final_fix_round as ffr  # noqa: E402
import nalu_qa_defect_checklist as qadc  # noqa: E402
import performance_cut as pc  # noqa: E402
import processing_artifact_check as pac  # noqa: E402

W, H, FPS = 240, 426, 24


def _write_clip(path: Path, frames) -> Path:
    import cv2
    raw = path.with_suffix(".avi")
    vw = cv2.VideoWriter(str(raw), cv2.VideoWriter_fourcc(*"MJPG"), FPS, (frames[0].shape[1], frames[0].shape[0]))
    for f in frames:
        vw.write(f)
    vw.release()
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(raw), "-f", "lavfi", "-i", "anullsrc=r=48000:cl=mono",
                    "-shortest", "-c:v", "libx264", "-crf", "12", "-pix_fmt", "yuv420p", "-c:a", "aac", str(path)],
                   check=True)
    raw.unlink()
    return path


def _texture(n=24, seed=1):
    rng = np.random.default_rng(seed)
    base = (rng.random((H, W, 3)) * 255).astype(np.uint8)
    return [np.roll(base, k % 3, axis=1).copy() for k in range(n)]


# ============================================================================================ stabiliser
@unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg required")
class StabiliserResampleTest(unittest.TestCase):
    def test_burned_text_unit_is_never_warped(self):
        import clip_lockoff_stabilize as cls
        with tempfile.TemporaryDirectory() as tmp:
            src = _write_clip(Path(tmp) / "VU-005.mp4", _texture())
            prov = cls.stabilize_clip(src, Path(tmp) / "out", out_size=(W, H), face_guard=False,
                                      skip_reason="BURNED_TEXT_IN_PICTURE")
            self.assertEqual(prov["mode"], "NONE")
            self.assertEqual(prov["reasons"], ["BURNED_TEXT_IN_PICTURE"])
            self.assertEqual(cls.sha256_file(src), prov["output_sha256"])  # source bytes, untouched
            self.assertEqual(cls.applied_sources({"results": [prov]}), {})

    def test_zoom_and_detail_measures(self):
        import clip_lockoff_stabilize as cls
        ident = [np.array([[1.0, 0, 0], [0, 1.0, 0]])]
        self.assertEqual(cls.max_zoom(ident, (0, 0, 768, 1344), 768, 1344, (768, 1344)), 1.0)
        # E01 VU-005: a 6 % crop of the frame rescaled back = 1.065 > the 1.04 cap
        self.assertGreater(cls.max_zoom(ident, (28, 42, 749, 1303), 768, 1344, (768, 1344)), cls.MAX_ZOOM)
        zoom_in = [np.array([[1.05, 0, -19.2], [0, 1.05, -33.6]])]
        self.assertGreater(cls.max_zoom(zoom_in, (0, 0, 768, 1344), 768, 1344, (768, 1344)), cls.MAX_ZOOM)
        with tempfile.TemporaryDirectory() as tmp:
            src = _write_clip(Path(tmp) / "a.mp4", _texture())
            import cv2
            blurred = [cv2.GaussianBlur(f, (0, 0), 1.6) for f in _texture()]
            dst = _write_clip(Path(tmp) / "b.mp4", blurred)
            self.assertLess(cls.detail_ratio(src, dst)["ratio"], cls.DETAIL_MIN_RATIO)
            self.assertGreater(cls.detail_ratio(src, src)["ratio"], 0.99)

    def test_render_is_a_lossless_pipe_not_mp4v(self):
        import clip_lockoff_stabilize as cls
        text = Path(cls.__file__).read_text(encoding="utf-8")
        self.assertNotIn('VideoWriter_fourcc(*"mp4v")', text)
        with tempfile.TemporaryDirectory() as tmp:
            src = _write_clip(Path(tmp) / "a.mp4", _texture())
            dst = Path(tmp) / "out.mp4"
            ident = [np.array([[1.0, 0, 0], [0, 1.0, 0]])]
            cls.render_warped(src, dst, ident, (0, 0, W, H), (W, H), (W, H), FPS, 16)
            self.assertGreater(cls.detail_ratio(src, dst)["ratio"], 0.9)


# ============================================================================================ detection
class ProcessingArtifactMeasureTest(unittest.TestCase):
    def test_drift_flags_a_moving_caption_not_a_static_one_or_a_comma(self):
        moving = [(33.75 + 0.25 * k, "你们自己掂量", (194 - 3 * k) / 720, (876 + 2 * k) / 1280, (549 - 3 * k) / 720,
                   (939 + 3 * k) / 1280) for k in range(5)]
        static = [(28.25 + 0.25 * k, "从今往后，一个人犯错" + ("，" if k % 2 else ""), 131 / 720, 996 / 1280,
                   (555 + (30 if k % 2 else 0)) / 720, 1042 / 1280) for k in range(16)]
        runs = pac.drift_runs(moving + static, width=720, height=1280)
        self.assertEqual([r["text"] for r in runs], ["你们自己掂量"])
        self.assertGreaterEqual(runs[0]["drift_px"], 0.01 * 720)

    def test_oily_is_relative_to_the_untouched_units(self):
        units = [{"unit_id": f"U{i}", "derived": False, "ratio": r} for i, r in enumerate([1.2, 1.27, 1.3, 1.18])]
        units += [{"unit_id": "U5", "derived": True, "ratio": 0.99}, {"unit_id": "U6", "derived": True, "ratio": 1.2},
                  {"unit_id": "U7", "derived": False, "ratio": 0.8}]
        out = pac.classify_detail(units)
        self.assertEqual(out["flagged"], ["U5"])   # an untouched unit is never OILY (H3's own look is SKIN_SHEEN)

    def test_rows_map_drift_to_unit_and_processing(self):
        detail = {"units": [{"unit_id": "E01-VU-005", "oily": True, "window": [32.9, 38.1], "relative": 0.78}],
                  "derived_units": ["E01-VU-005"],
                  "segments": [{"unit_id": "E01-VU-004", "output_start": 24.0, "output_end": 32.9},
                               {"unit_id": "E01-VU-005", "output_start": 32.9, "output_end": 38.1}]}
        rows = pac.rows(detail, [{"start": 33.75, "end": 35.0, "text": "你们自己掂量", "drift_px": 13.0},
                                 {"start": 25.0, "end": 27.0, "text": "x", "drift_px": 9.0}])
        self.assertEqual([(r["kind"], r.get("unit_id"), r["derived"]) for r in rows],
                         [("OILY", "E01-VU-005", True), ("SUBTITLE_DRIFT", "E01-VU-005", True),
                          ("SUBTITLE_DRIFT", "E01-VU-004", False)])

    def test_picture_clips_mark_processed_sources(self):
        project = {"timeline": {"videoTracks": [{"clips": [
            {"id": "E01-E01-VU-005-VIDEO", "source": "/w/E01/video/_stabilized/E01-VU-005.mp4", "start": 1.0,
             "in": 0.0, "duration": 2.0, "metadata": {"source_id": "E01-VU-005"}},
            {"id": "E01-E01-VU-006-VIDEO", "source": "/w/E01/assembly/unit_audio_levelling/E01-VU-006.mov",
             "start": 3.0, "in": 0.0, "duration": 2.0, "metadata": {"source_id": "E01-VU-006"}}]}]}}
        self.assertEqual([(c["unit_id"], c["derived"]) for c in pac.picture_clips(project)],
                         [("E01-VU-005", True), ("E01-VU-006", False)])

    def test_checklist_carries_the_rows_and_the_item(self):
        self.assertIn("QA-PROCESSING-ARTIFACT", qadc.ITEMS)
        measurements = {"processing_detail": {"units": [{"unit_id": "U5", "oily": True, "window": [1, 2],
                                                          "relative": 0.7}], "derived_units": ["U5"],
                                               "segments": [{"unit_id": "U5", "output_start": 1, "output_end": 2}]},
                        "av_evidence_pack": {"subtitle_drift_runs": [{"start": 1.2, "end": 1.8, "text": "a",
                                                                      "drift_px": 12}]}}
        record = qadc.build_record({"items": {}}, measurements, episode="E01")
        self.assertEqual(len(record["processing_artifacts"]), 2)
        self.assertEqual(record["items"]["QA-PROCESSING-ARTIFACT"]["status"], "MEASURED_FLAG_UNREVIEWED")


# ============================================================================================ redo rule
class RedoRuleTest(unittest.TestCase):
    ROWS = [{"kind": "OILY", "unit_id": "E01-VU-005", "window": [32.9, 38.1], "derived": True, "relative": 0.78},
            {"kind": "SUBTITLE_DRIFT", "unit_id": "E01-VU-005", "window": [33.75, 35.0], "derived": True,
             "text": "你们自己掂量", "drift_px": 13.0},
            {"kind": "SUBTITLE_DRIFT", "unit_id": "E01-VU-009", "window": [70.0, 72.0], "derived": False,
             "text": "x", "drift_px": 9.0}]

    def _mapped(self, checklist):
        segs = [{"unit_id": "E01-VU-005", "output_start": 32.894, "output_end": 38.061},
                {"unit_id": "E01-VU-009", "output_start": 67.8, "output_end": 81.5}]
        return ffr.dedupe(ffr.map_findings(ffr.collect_findings({}, checklist), segs))

    def test_measured_findings_trigger_the_round_on_a_passing_review(self):
        mapped = self._mapped({"processing_artifacts": self.ROWS})
        kinds = sorted((f["kind"], f["class"], f["unit_id"]) for f in mapped)
        self.assertIn(("PROCESSING_ARTIFACT", ffr.FREE, "E01-VU-005"), kinds)
        self.assertIn(("BURNED_TEXT", ffr.PAID, "E01-VU-009"), kinds)
        self.assertTrue(ffr.triggered(False, mapped))
        self.assertTrue(ffr.needs_round(False, mapped))
        self.assertEqual(ffr.processing_units(mapped), ["E01-VU-005"])
        self.assertEqual(ffr.free_settings(["PROCESSING_ARTIFACT"], {})["env"],
                         {"NALU_S7_NO_MOTION_PROCESSING_UNITS": "ALL"})

    def test_reviewer_wording_is_routed_by_processing(self):
        mapped = [{"kind": ffr.classify("QA-PROCESSING-ARTIFACT", "字幕在漂"), "class": ffr.FREE,
                   "unit_id": "U1", "text": "字幕在漂", "source": "QA_CHECKLIST_REVIEWER"},
                  {"kind": ffr.classify(None, "她脸上油腻"), "class": ffr.PAID, "unit_id": "U2",
                   "text": "她脸上油腻", "source": "QA_CHECKLIST_REVIEWER"}]
        self.assertEqual(mapped[0]["kind"], "PROCESSING_ARTIFACT")
        self.assertEqual(mapped[1]["kind"], "SKIN_SHEEN")
        routed = ffr.route_processing(mapped, derived_units=["U2"])
        self.assertEqual([(f["kind"], f["unit_id"]) for f in routed],
                         # MEASURED_BURN_ONLY_V1: reviewer wording alone is a note; the measured SUBTITLE_DRIFT
                         # (processing_kind) is the burn (MeasuredBurnOnly)
                         [("TEXT_NOTE", "U1"), ("SKIN_SHEEN", "U2"), ("PROCESSING_ARTIFACT", "U2")])
        self.assertEqual(ffr.classify(None, "subtitle drifts while shown"), "PROCESSING_ARTIFACT")


# ============================================================================================ pipeline skips
class MotionProcessingSkipTest(unittest.TestCase):
    def test_burned_and_final_fix_units_are_skipped(self):
        import nalu_pipeline as P
        with tempfile.TemporaryDirectory() as tmp:
            ctx = SimpleNamespace(p=SimpleNamespace(video_media=Path(tmp)))
            with mock.patch.object(P, "s7_burned_picture_units", return_value={"E01-VU-005"}), \
                    mock.patch.dict(os.environ, {P.NO_MOTION_PROCESSING_ENV: "E01-VU-002"}):
                self.assertEqual(P.s7_motion_processing_skips(ctx, ["E01-VU-002", "E01-VU-005", "E01-VU-007"]),
                                 {"E01-VU-002": "FINAL_FIX_PROCESSING_ARTIFACT",
                                  "E01-VU-005": "BURNED_TEXT_IN_PICTURE"})
            with mock.patch.object(P, "s7_burned_picture_units", return_value=set()), \
                    mock.patch.dict(os.environ, {P.NO_MOTION_PROCESSING_ENV: "ALL"}):
                self.assertEqual(set(P.s7_motion_processing_skips(ctx, ["A", "B"])), {"A", "B"})


# ============================================================================================ action beat
class HeadActionBeatTest(unittest.TestCase):
    """Structural (owner 2026-12-04): an authored pre-line action that is not the speaker's own business, or a marked
    interaction -- never a strike / blood word list."""
    STRIKE = {"shot_id": "S01-07", "prompt_spec": {
        "dialogue": "秋雁：眼都收回来，谁看了谁沾晦气。",
        "role_semantic_disambiguation": {"dialogue_speaker": "秋雁"},
        "action": {"primary_action": "木杖落下，一声闷响。血溅到洗衣盆边沿。一圈下人齐齐把头低下去。",
                   "field_sources": {"primary_action": "screenplay"}}}}

    def test_structural_detection(self):
        self.assertTrue(pc.head_action_beat(self.STRIKE))
        letter = {"prompt_spec": {"role_semantic_disambiguation": {"dialogue_speaker": "阿拾"},
                                  "action": {"primary_action": "沈砚把信递到阿拾手里。",
                                             "interaction": {"actor_id": "C-S", "target_id": "C-A",
                                                             "own_shot": False}}}}
        self.assertTrue(pc.head_action_beat(letter))
        own = {"prompt_spec": {"role_semantic_disambiguation": {"dialogue_speaker": "阿拾"},
                               "action": {"primary_action": "阿拾低头看着手背。",
                                          "field_sources": {"primary_action": "screenplay"}}}}
        self.assertFalse(pc.head_action_beat(own))
        self.assertFalse(pc.head_action_beat({"prompt_spec": {"action": {"primary_action": "刘嬷嬷对秋雁说出「打」"}}}))
        fallback = {"prompt_spec": {"action": {"primary_action": "水珠砸在青砖上",
                                               "field_sources": {"primary_action": "fallback"}}}}
        self.assertFalse(pc.head_action_beat(fallback))

    def test_head_kept_and_jcut_skipped(self):
        heard = [{"tok": ch, "start": 1.04 + 0.2 * i, "end": 1.24 + 0.2 * i} for i, ch in enumerate("眼都收回来")]
        row: dict = {"unit_id": "U4"}
        pc._speaking_row(row, list("眼都收回来"), True, True, heard, 10.0, True, keep_head=True)
        self.assertEqual(row["after_in"], 0.0)
        self.assertIn("KEEP_HEAD_ACTION_BEAT", row["reasons"])
        row2: dict = {"unit_id": "U4"}
        pc._speaking_row(row2, list("眼都收回来"), True, True, heard, 10.0, True)
        self.assertIn("TRIM_HEAD_TO_LINE", row2["reasons"])
        perf = {"units": [
            {"unit_id": "U3", "kind": "SPEAKING", "status": "MATCHED", "after_in": 0.0, "after_out": 9.4,
             "line_start_seconds": 1.0, "line_end_seconds": 9.12, "tail_guard": {"speech_end": 9.14}},
            {"unit_id": "U4", "kind": "SPEAKING", "status": "MATCHED", "after_in": 0.0, "after_out": 10.1,
             "line_start_seconds": 1.04, "line_end_seconds": 9.9, "head_action_beat": "木杖落下"}]}
        with mock.patch.object(jc, "unit_speakers", return_value={"U3": {"first": "A", "last": "A"},
                                                                  "U4": {"first": "B", "last": "B"}}):
            report = jc.plan(perf, {}, {}, environ={})
        self.assertEqual(report["rows"][0]["status"], "SKIPPED:HEAD_ACTION_BEAT")


# ============================================================================================ objects
class NoNewObjectsTest(unittest.TestCase):
    def test_general_rule_and_props_sentence(self):
        import h3_scene_chunk as hsc
        self.assertFalse(hasattr(hsc, "BLOW_HOLD"))
        self.assertNotRegex(hsc.NO_NEW_OBJECTS, r"[一-鿿]|basin|bowl|blood")
        specs = [{"continuity": {"people": {"C-A": {"where_en": "Behind the basin under the corridor."}},
                                 "props": [{"prop_id": "P1", "what_en": "a coarse earthen basin, chipped",
                                            "start": {"holder": "C-A", "hand": "right"}},
                                           {"prop_id": "P2", "what_en": "a sealed letter",
                                            "start": {"place": "案上", "place_en": "On the desk."}}]}}]
        text, starts = hsc.chunk_props(specs, {"C-A": "Ashi"}.get)
        self.assertIn("the coarse earthen basin, chipped -- at Ashi's right hand, behind the basin under the corridor",
                      text)
        self.assertIn("the sealed letter -- on the desk", text)
        self.assertEqual(starts["P1"], {"holder": "C-A", "hand": "right"})


if __name__ == "__main__":
    unittest.main()


class NegatedTextMention(unittest.TestCase):
    """Mac line L02 E01 VU-004 (2026-12-08): a waxy-face finding saying 「全片字幕未见显示期间漂移」 (no subtitle drift)
    was rerouted to BURNED_TEXT and held the release."""

    def test_negated_mentions_do_not_count(self):
        import final_fix_round as ffr
        self.assertFalse(ffr.names_text_positively("面部蜡质感明显；全片字幕未见显示期间漂移"))
        self.assertFalse(ffr.names_text_positively("waxy skin; no subtitle drift seen"))
        self.assertTrue(ffr.names_text_positively("字幕在显示期间漂移"))
        self.assertTrue(ffr.names_text_positively("the caption drifts left during the line"))
        self.assertTrue(ffr.names_text_positively("不稳定的字幕漂移"))

    def test_route(self):
        import final_fix_round as ffr
        out = ffr.route_processing([{"kind": "PROCESSING_ARTIFACT", "unit_id": "E01-VU-004",
                                     "text": "蜡质脸，全片字幕未见显示期间漂移"}], [])
        self.assertEqual(out[0]["kind"], "SKIN_SHEEN")


class MeasuredBurnOnly(unittest.TestCase):
    """Mac lines L02 / L03 E01 (2026-12-08): reviewer text about subtitles / a prop title held both releases as
    BURN_UNRESOLVED; our own static caption read as a 9 px drift."""

    def test_reviewer_text_without_measurement_is_a_note(self):
        import final_fix_round as ffr
        for text in ("字幕基线基本稳定，不认作我方字幕框漂移", "the document title text wobbles with the push-in"):
            out = ffr.route_processing([{"kind": "PROCESSING_ARTIFACT", "unit_id": "E01-VU-006", "text": text}], [])
            self.assertEqual((out[0]["kind"], out[0]["trigger"]), ("TEXT_NOTE", False))
        out = ffr.route_processing([{"kind": "PROCESSING_ARTIFACT", "unit_id": "E01-VU-006",
                                     "processing_kind": "SUBTITLE_DRIFT", "text": "caption drift 13 px"}], [])
        self.assertEqual((out[0]["kind"], out[0]["trigger"]), ("BURNED_TEXT", True))

    def test_a_widening_box_is_not_a_drift(self):
        import processing_artifact_check as pac
        # the OCR box widens / narrows around a static centre: both edges move, the centre does not
        reads = [(i * 0.25, "We cannot stay here", 0.30 - d, 0.70, 0.70 + d, 0.74)
                 for i, d in enumerate([0.0, 0.007, 0.0, 0.007, 0.0, 0.007])]
        self.assertEqual(pac.drift_runs(reads), [])
        moved = [(i * 0.25, "We cannot stay here", 0.30 + i * 0.006, 0.70, 0.70 + i * 0.006, 0.74) for i in range(6)]
        self.assertTrue(pac.drift_runs(moved))


class NegatedDeformedText(unittest.TestCase):
    """Mac line L01 E01 (2026-12-08): the engine's own opening title, which the reviewer said is NOT garbled text,
    became a paid owner burn redo and held the release."""

    def test_negated_garble_is_not_an_owner_redo(self):
        import final_fix_round as ffr
        f = {"kind": "BURNED_TEXT", "source": "QA_CHECKLIST_REVIEWER", "unit_id": "E01-VU-001",
             "text": "0 秒处是片头标题叠字，非OCR所说乱码；不等于画面乱码"}
        self.assertIsNone(ffr.owner_redo_reason(f, sheen_confirmed=False))
        g = {**f, "text": "VU-005 的台词字幕出现乱码和笔画扭曲"}
        self.assertEqual(ffr.owner_redo_reason(g, sheen_confirmed=False), "DEFORMED_TEXT")
