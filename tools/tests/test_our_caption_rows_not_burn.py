"""OUR_CAPTION_ROWS_V1 + CARRY_BEST_MATCH_V1 (焚骨宴 E08, cluster-2 box .11, 2026-12-10).

* The second review called our own cue wrapped onto two rows (0.711H / 0.752H, VU-007 72-81 s) a model burn
  「压在我方字幕下方」 and a ledger close-up's writing (VU-009, y 0.44) a burn too: RELEASE_HELD:BURN_UNRESOLVED although
  the local OCR -- which classifies every read against our cue text and timing -- read nothing but our caption rows
  in VU-007 and only out-of-band prop text in VU-009.
* The av_evidence_pack summary read ``y`` while the runs store ``y_frac``: no suspect was ever marked outside the band.
* The focused second review carried the first review's suspect decisions by the FIRST suspect within 1 s, so adjacent
  suspects took their neighbour's reason (S17 「把匣子放下」 got the title card's).
Real numbers from the E08 records.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
for _p in (_ROOT / "lines" / "nalu" / "runtime" / "tools", _ROOT / "tools", _ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import av_evidence_pack as avp  # noqa: E402
import final_fix_round as F  # noqa: E402
import gemini_review_passes as grp  # noqa: E402

SHA = "cd30d76e" + "0" * 56
PACK = {
    "media_sha256": SHA, "frames_scanned": 511, "subtitle_wrap": {"ass": {"captions": 21, "flagged": []}},
    "stacked_subtitles": {"runs": []},
    "burned_text": {"runs": [
        {"start": 3.5, "end": 6.25, "y_frac": 0.745, "texts": ["把匣子放下"]},
        {"start": 42.5, "end": 44.25, "y_frac": 0.463, "texts": ["?美知康集贝光"], "garbled": True},
        {"start": 67.25, "end": 67.5, "y_frac": 0.904, "texts": ["?未乘间"], "garbled": True},
        {"start": 92.25, "end": 94.0, "y_frac": 0.439, "texts": ["?米有技十张1139"], "garbled": True},
    ]},
}
SEGMENTS = [
    {"unit_id": "E08-VU-006", "output_start": 64.38, "output_end": 71.98},
    {"unit_id": "E08-VU-007", "output_start": 71.98, "output_end": 81.75},
    {"unit_id": "E08-VU-009", "output_start": 87.46, "output_end": 99.33},
]
VU007 = {"source": "QA_CHECKLIST_REVIEWER", "item": "QA-BURNED-TEXT", "kind": "BURNED_TEXT", "class": "PAID_S6_REDO",
         "unit_id": "E08-VU-007", "window": [74.0, 74.0], "sources": ["QA_CHECKLIST_REVIEWER"],
         "text": "画面底部居中出现两行白色字幕，压在我方字幕下方。"}
VU009 = {"source": "QA_CHECKLIST_REVIEWER", "item": "QA-BURNED-TEXT", "kind": "BURNED_TEXT", "class": "PAID_S6_REDO",
         "unit_id": "E08-VU-009", "window": [92.0, 92.0], "sources": ["QA_CHECKLIST_REVIEWER"],
         "text": "证物关键插入镜纸字/牌字不稳定。"}


class OurCaptionRowsAreNotABurn(unittest.TestCase):
    def setUp(self):
        self.measure = F.caption_band_measure(PACK, SHA)
        self.assertIsNotNone(self.measure)

    def test_measure_refuses_another_cut_or_no_ass(self):
        self.assertIsNone(F.caption_band_measure(PACK, "f" * 64))
        self.assertIsNone(F.caption_band_measure({**PACK, "subtitle_wrap": {"ass": {"captions": 0}}}, SHA))

    def test_wrapped_cue_is_our_caption_and_prop_close_up_is_outside_band(self):
        self.assertEqual(F.opinion_burn_class(VU007, self.measure, SEGMENTS), F.OUR_CAPTION_ONLY)
        self.assertEqual(F.opinion_burn_class(VU009, self.measure, SEGMENTS), F.OUTSIDE_BAND_TEXT)

    def test_in_band_foreign_run_or_stacked_line_keeps_the_finding(self):
        vu006 = {**VU007, "unit_id": "E08-VU-006", "window": [67.0, 67.0]}
        self.assertEqual(F.opinion_burn_class(vu006, self.measure, SEGMENTS), "")  # 0.904H run inside the band
        stacked = F.caption_band_measure({**PACK, "stacked_subtitles": {"runs": [{"start": 75.0, "end": 76.0}]}}, SHA)
        self.assertEqual(F.opinion_burn_class(VU007, stacked, SEGMENTS), "")

    def test_measured_sources_are_never_overruled(self):
        s6 = {**VU007, "source": "S6_UNRESOLVED", "sources": ["S6_UNRESOLVED"]}
        self.assertEqual(F.opinion_burn_class(s6, self.measure, SEGMENTS), "")
        mixed = {**VU007, "sources": ["QA_CHECKLIST_REVIEWER", F.STACKED_SOURCE]}
        self.assertEqual(F.opinion_burn_class(mixed, self.measure, SEGMENTS), "")

    def test_mark_owner_redo_records_it(self):
        out = F.mark_owner_redo([dict(VU007), dict(VU009)], caption_measure=self.measure, segments=SEGMENTS)
        self.assertEqual([f["class"] for f in out], [F.RECORD, F.RECORD])
        self.assertFalse(any(f.get("trigger") or f.get("owner_redo") for f in out))

    def test_e08_release_is_not_held(self):
        record = {"status": "DONE", "findings": [dict(VU009)], "second_review": {"findings": [dict(VU007)]},
                  "unresolved": [{"kind": "BURNED_TEXT", "class": "PAID_S6_REDO", "unit_id": "E08-VU-009",
                                  "window": [92.0, 92.0], "source": "QA_CHECKLIST_REVIEWER", "state": "PERSISTS"},
                                 {"kind": "BURNED_TEXT", "class": "PAID_S6_REDO", "unit_id": "E08-VU-007",
                                  "window": [74.0, 74.0], "source": "QA_CHECKLIST_REVIEWER", "state": "NEW"}]}
        held = F.objective_defects(record, runtime_s=124.85, target_s=110, segments=SEGMENTS)
        self.assertIn("BURN_UNRESOLVED", held["blocking_classes"])  # without the measurement: the old hold
        od = F.objective_defects(record, runtime_s=124.85, target_s=110, segments=SEGMENTS,
                                 caption_measure=self.measure)
        self.assertEqual(od["blocking_classes"], [])
        self.assertEqual({b["unit_id"]: b.get("accepted") for b in od["unresolved_burns"]},
                         {"E08-VU-009": F.OUTSIDE_BAND_TEXT, "E08-VU-007": F.OUR_CAPTION_ONLY})


class PackSummaryCarriesTheRunCentre(unittest.TestCase):
    def test_y_frac_reaches_the_suspect(self):
        summ = avp.summary({"burned_text": PACK["burned_text"]})
        self.assertEqual(summ["burned_text_runs"][3]["y"], 0.439)
        sus = grp.ocr_text_suspects(summ, 0)
        self.assertTrue(sus[3].get("outside_subtitle_band"))
        self.assertFalse(sus[0].get("outside_subtitle_band"))


class CarryTheMatchingSuspect(unittest.TestCase):
    def test_adjacent_suspects_keep_their_own_reason(self):
        first = {"suspect_checks": [
            {"id": "S17", "decision": "DISMISSED", "reason": "片头剧名卡",
             "suspect": {"kind": "burned_text", "window": [0.0, 2.5], "text": "林骨室"}},
            {"id": "S18", "decision": "DISMISSED", "reason": "画面自带正确台词字幕",
             "suspect": {"kind": "burned_text", "window": [3.5, 6.25], "text": "把匣子放下"}}]}
        now = [{"id": "S16", "decision": "NOT_ANSWERED",
                "suspect": {"kind": "burned_text", "window": [0.0, 2.5], "text": "林骨室"}},
               {"id": "S17", "decision": "NOT_ANSWERED",
                "suspect": {"kind": "burned_text", "window": [3.5, 6.25], "text": "把匣子放下"}}]
        out = grp.carry_suspect_checks(now, first, None)
        self.assertEqual([c["reason"] for c in out], ["片头剧名卡", "画面自带正确台词字幕"])


if __name__ == "__main__":
    unittest.main()
