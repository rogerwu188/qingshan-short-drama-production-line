"""SCENE_CHUNK option A (owner 2026-12-01, 0899 E22): when H3 burned ANY of a chunk's dialogue as captions with the
correct text (strict check ACCEPT_CORRECT or ACCEPT_PARTIAL), our subtitles are off for that whole chunk; wrong /
garbled burns keep the existing rules; LINE_UNIT units (owner 2026-12-02) drop the cue of a line whose correct
part is burned.  Accepted cosmetic, never a release hold,
never a P1 / missing-subtitle finding."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for _p in (ROOT / "lines" / "nalu" / "runtime" / "tools", ROOT / "tools", ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import build_burnin_subtitles as bbs  # noqa: E402
import final_fix_round as ffr  # noqa: E402
import gemini_review_passes as grp  # noqa: E402
import ocr_lang_models as olm  # noqa: E402
import subtitle_text_match as stm  # noqa: E402
from tools.tests.test_strict_burned_line_check import ZH, clip  # noqa: E402

PART = "你觉得我会看上你"   # a verbatim part of ZH


def rows(burned_line):
    events = [(10.0, 13.0, {"text": ZH}), (13.0, 15.0, {"text": "滚出去！"}), (20.0, 22.0, {"text": ZH})]
    report = [{"unit_id": "U4", "shot_id": "S1", "text": ZH, "start": 10.0, "end": 13.0,
               "source_start": 0.9, "source_end": 3.6},
              {"unit_id": "U4", "shot_id": "S2", "text": "滚出去！", "start": 13.0, "end": 15.0,
               "source_start": 3.8, "source_end": 5.0},
              {"unit_id": "U5", "shot_id": "S3", "text": ZH, "start": 20.0, "end": 22.0,
               "source_start": 0.5, "source_end": 2.0}]
    ocr = {"source": "S6_KEPT_TAKE", "model": olm.DEFAULT_MODEL_ID, "sample_fps": 4.0,
           "frames": clip([burned_line] * 10)}
    return events, report, {"U4": ocr}


class ChunkCaptionsOffTest(unittest.TestCase):
    def test_partial_or_whole_correct_burn_drops_every_cue_of_the_chunk(self):
        for burned, verdict in ((PART, stm.ACCEPT_PARTIAL), (ZH, stm.ACCEPT_CORRECT)):
            events, report, ocr = rows(burned)
            ev, rep, gone, checks = bbs.suppress_already_burned(events, report, ocr, "zh", chunk_units={"U4", "U5"})
            self.assertEqual([r["shot_id"] for r in rep], ["S3"], burned)  # U5 burned nothing: ours stay
            self.assertEqual({g["shot_id"] for g in gone}, {"S1", "S2"})
            self.assertTrue(all(g["reason"] == bbs.CHUNK_CAPTIONS_OFF for g in gone))
            self.assertEqual({c["shot_id"]: c["verdict"] for c in checks}["S1"], verdict)
            self.assertTrue(all(c.get("scene_chunk_captions_off") for c in checks if c["unit_id"] == "U4"))

    def test_wrong_burn_drops_ours_too_and_line_units_drop_the_burned_unit(self):
        # owner 2026-12-05 ("never show both"): a wrong burn no longer keeps our cue on top of it -- the chunk's cues
        # are off (BURN_CAPTIONS_OFF) and the verdict stays REJECT_WRONG (burn redo, then the hold)
        events, report, ocr = rows("你觉得我会看上你妈")
        _e, rep, gone, checks = bbs.suppress_already_burned(events, report, ocr, "zh", chunk_units={"U4"})
        self.assertEqual(([r["shot_id"] for r in rep], {g["reason"] for g in gone}),
                         (["S3"], {bbs.BURN_BEYOND_TOLERANCE}))
        self.assertEqual(checks[0]["verdict"], stm.REJECT_WRONG)
        # LINE_UNIT: the burned unit loses all its cues; the other unit keeps its own
        events, report, ocr = rows(PART)
        _e, rep, gone, _c = bbs.suppress_already_burned(events, report, ocr, "zh")  # LINE_UNIT: no chunk units
        self.assertEqual([r["shot_id"] for r in rep], ["S3"])
        self.assertEqual([(g["shot_id"], g["reason"]) for g in gone],
                         [("S1", bbs.LINE_CAPTIONS_OFF), ("S2", bbs.LINE_CAPTIONS_OFF)])

    def test_chunk_units_from_the_grouping_plan(self):
        plan = {"units": [{"unit_id": "A", "h3_unit_model": "SCENE_CHUNK"}, {"unit_id": "B"}]}
        self.assertEqual(bbs.scene_chunk_units(plan), {"A"})
        self.assertEqual(bbs.scene_chunk_units({}), set())


class ReleaseAndReviewTest(unittest.TestCase):
    def test_s6_row_is_p2_not_a_trigger(self):
        row = {"unit_id": "U4", "burned_text": True, "residual_in_subtitle_band": True,
               "strict_burn_verdicts": ["ACCEPT_PARTIAL", "NO_BURN"], "scene_chunk_captions_off": True}
        finding = ffr.s6_unresolved_findings([row])[0]
        self.assertEqual(finding["severity"], "P2")
        self.assertNotIn("trigger", finding)
        self.assertTrue(finding.get("scene_chunk_captions_off"))
        wrong = ffr.s6_unresolved_findings([{**row, "strict_burn_verdicts": ["ACCEPT_PARTIAL", "REJECT_WRONG"]}])[0]
        self.assertEqual(wrong["severity"], "P1")  # garbled / wrong text keeps the existing rule

    def test_objective_defects_accept_it_as_cosmetic_and_never_hold(self):
        record = {"status": "DONE", "unresolved": [{"kind": "BURNED_TEXT", "unit_id": "U4", "window": [10.0, 15.0],
                                                    "strict_burn_verdicts": ["ACCEPT_PARTIAL", "NO_BURN"]}]}
        obj = ffr.objective_defects(record, captions_off=["U4"])
        burn = obj["unresolved_burns"][0]
        self.assertEqual((burn["blocking"], burn["accepted"]), (False, ffr.CHUNK_CAPTIONS_OFF))
        self.assertEqual(obj["accepted_cosmetic"][0]["accepted"], ffr.CHUNK_CAPTIONS_OFF)
        self.assertIn("our subtitles are off", obj["accepted_cosmetic"][0]["note"])
        self.assertFalse(ffr.release_policy(obj, env={"NALU_RELEASE_BLOCK_OBJECTIVE_DEFECTS": "on"})["blocks"])
        plain = ffr.objective_defects(record)  # not a chunk: the partial rule as before (also accepted)
        self.assertEqual(plain["unresolved_burns"][0]["accepted"], ffr.BURN_ACCEPTED_PARTIAL)

    def test_reviewer_is_told_not_to_flag_missing_subtitles(self):
        ctx = {"model_captioned_windows": [{"unit": "VU-004", "start": 10.0, "end": 15.0}]}
        prompt = grp.build_pass_prompt("A", duration=60.0, context=ctx)
        self.assertIn("我方字幕按规定不加：10.0-15.0", prompt)
        self.assertIn("不要报缺字幕", prompt)
        self.assertNotIn("我方字幕按规定不加", grp.build_pass_prompt("A", duration=60.0, context={}))


if __name__ == "__main__":
    unittest.main()
