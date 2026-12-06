"""Owner 2026-11-30 rule, applied 2026-12-06 (焚骨宴 E05 VU-004: a garbled vertical shop sign at the top of the frame
got a paid S6 retry and held the release): only caption-like text in our subtitle band is a burn.  Text outside it
-- signs, plaques, set dressing, props, even garbled -- is never a paid retry, an owner redo or a release hold."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for _p in (ROOT / "lines" / "nalu" / "runtime" / "tools", ROOT / "tools", ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import final_fix_round as ffr  # noqa: E402
import gemini_review_passes as grp  # noqa: E402
import h3_burn_retry as br  # noqa: E402

# E05 VU-004 kept take (box .11 wave state): vertical garbled sign at y 0.05-0.12
VU004 = [{"t": 5.375, "text": "南荞青木韵", "score": 0.539, "y_centre": 0.122, "x_centre": 0.454,
          "pass": "WHOLE_FRAME", "kind": "GARBLED", "vertical": True},
         {"t": 7.625, "text": "南养", "score": 0.55, "y_centre": 0.056, "pass": "WHOLE_FRAME", "kind": "LOW_SCORE"}]


class OutsideBandTest(unittest.TestCase):
    def test_band_helper(self):
        self.assertTrue(br.in_subtitle_band(0.7))
        self.assertFalse(br.in_subtitle_band(0.12))
        self.assertFalse(br.in_subtitle_band(None))

    def test_outside_band_hits_are_prop_text_whatever_the_reviewer_says(self):
        self.assertEqual(ffr.hits_text_class(VU004), ffr.OUTSIDE_BAND_TEXT)
        self.assertTrue(ffr.prop_text_decision(ffr.OUTSIDE_BAND_TEXT, [ffr.CAPTION_TEXT]))
        band = [{"t": 1.0, "text": "把这本账送来", "score": 0.99, "y_centre": 0.668}]
        self.assertEqual(ffr.hits_text_class(band + VU004), ffr.CAPTION_TEXT)

    def test_suspects_outside_the_band_are_flagged(self):
        rows = grp.ocr_text_suspects({"burned_text_runs": [{"window": [5.0, 8.0], "text": "南荞青木韵", "garbled": True,
                                                            "y": 0.1},
                                                           {"window": [1.0, 2.0], "text": "把这本账", "y": 0.7}]}, 0)
        self.assertTrue(rows[0].get("outside_subtitle_band"))
        self.assertNotIn("outside_subtitle_band", rows[1])

    def test_no_owner_redo_and_no_hold_for_a_sign(self):
        sign = {"kind": "BURNED_TEXT", "unit_id": "E05-VU-004", "source": "GEMINI_CONFIRMED", "class": ffr.PAID,
                "text": "招牌上的字乱码、变形", "severity": "P1", "trigger": True}
        out = ffr.mark_owner_redo([sign, {**sign, "unit_id": "E05-VU-009", "text": "字幕乱码 变形"}])
        self.assertEqual((out[0]["class"], out[0].get("owner_redo"), out[0]["trigger"]), (ffr.RECORD, None, False))
        self.assertEqual(out[1].get("owner_redo"), "DEFORMED_TEXT")            # a caption still is one
        measured = {"kind": "BURNED_TEXT", "unit_id": "E05-VU-004", "outside_subtitle_band": True,
                    "beyond_tolerance": True, "text": "S6"}
        self.assertEqual(ffr.mark_owner_redo([measured])[0]["class"], ffr.RECORD)

    def test_s6_unresolved_outside_band_is_flagged(self):
        rows = ffr.s6_unresolved_findings([{"unit_id": "E05-VU-004", "burned_text": True, "retries": 1}])
        self.assertTrue(rows[0].get("outside_subtitle_band"))
        self.assertNotIn("trigger", rows[0])
        rows = ffr.s6_unresolved_findings([{"unit_id": "E05-VU-009", "burned_text": True,
                                            "residual_in_subtitle_band": True, "retries": 1}])
        self.assertNotIn("outside_subtitle_band", rows[0])

    def test_a_confirmed_sign_suspect_does_not_hold_the_release(self):
        sus = {"kind": "burned_text", "window": [5.0, 8.0], "where": "画面", "text": "南荞青木韵",
               "outside_subtitle_band": True, "y": 0.1}
        obj = ffr.objective_defects({}, suspect_checks=[{"suspect": sus, "decision": "CONFIRMED"}])
        burns = obj["unresolved_burns"]
        self.assertEqual(len(burns), 1)
        self.assertFalse(burns[0]["blocking"])
        self.assertEqual(burns[0]["accepted"], ffr.OUTSIDE_BAND_TEXT)
        caption = {**sus, "outside_subtitle_band": False, "y": 0.7}
        obj = ffr.objective_defects({}, suspect_checks=[{"suspect": caption, "decision": "CONFIRMED"}])
        self.assertTrue(obj["unresolved_burns"][0]["blocking"])


if __name__ == "__main__":
    unittest.main()
