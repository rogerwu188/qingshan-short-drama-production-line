"""焚骨宴 E07 on .11 (2026-12-08, owner: "many shots have neither an H3 burn-in nor our own subtitle").

The 2026-12-05 "never both" rule dropped every cue of a unit whose band OCR read ANY text.  On E07 the ledger paper on
the table (「农次口礼」「最义明」「宋商」, score ~0.6, off-centre, a frame or two) made VU-002/003/005/007 "burned", so 8 of
25 spoken lines (S01-02/03/04/08/09/13/14/15) had no caption at all; only VU-006 and VU-011 really carried H3's
caption.  CAPTION_PER_CUE_V1: a cue is dropped only where a caption-like row is visible during that cue, and the free
S7 final-frame check draws ours for any dropped cue whose assembled frames show no caption.  The fixture is the real
S7_REOCR band OCR of the kept takes.  Offline."""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for _p in (ROOT / "lines" / "nalu" / "runtime" / "tools", ROOT / "tools", ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import build_burnin_subtitles as bbs  # noqa: E402

FIX = json.loads((Path(__file__).resolve().parent / "fixtures" / "e07_caption_per_cue.json").read_text(encoding="utf-8"))
BURNED = {uid: row["ocr"] for uid, row in FIX["units"].items()}


def cues():
    rows = [{k: v for k, v in c.items() if k != "visible_h3_caption"} for c in FIX["cues"]]
    events = [(r["start"], r["end"], {"text": r["text"], "speaker": ""}) for r in rows]
    return events, rows


def frame(t, *boxes, w=768, h=1344):
    return {"t": t, "w": w, "h": h, "boxes": [{"text": x, "score": s, "box": b} for x, s, b in boxes]}


class CaptionLikeBoxTest(unittest.TestCase):
    def test_real_h3_caption_rows_are_captions(self):
        self.assertTrue(bbs.caption_like_box({"text": "媽抱着盒子进了正院", "score": 0.98,
                                              "box": [152, 939, 619, 982]}, 768, 1344))

    def test_ledger_and_placard_text_is_not(self):
        for text, score, box in (("农次口礼", 0.6119, [192, 1081, 311, 1198]),   # off-centre ledger, shaky read
                                 ("获味业卖", 0.6252, [346, 954, 398, 1034]),    # vertical column on the paper
                                 ("-长", 0.6201, [628, 976, 652, 993]),          # tiny, edge of frame
                                 ("杭宋商灾", 0.68, [330, 1030, 450, 1066])):    # centred but a shaky one-frame read
            self.assertFalse(bbs.caption_like_box({"text": text, "score": score, "box": box}, 768, 1344), text)


class E07PerCueTest(unittest.TestCase):
    def test_only_cues_with_a_visible_h3_caption_are_dropped(self):
        events, rows = cues()
        _e, kept, gone, checks = bbs.suppress_already_burned(events, rows, BURNED, "zh", chunk_units=set())
        truth = {c["shot_id"]: c["visible_h3_caption"] for c in FIX["cues"]}
        self.assertEqual({g["shot_id"] for g in gone}, {s for s, v in truth.items() if v})
        self.assertEqual({r["shot_id"] for r in kept}, {s for s, v in truth.items() if not v})
        self.assertEqual(len(kept), 8)
        for r in kept:
            self.assertEqual(r["caption_rule"], bbs.CAPTION_PER_CUE)
            self.assertEqual(r["h3_caption_cover"], 0.0)
        # the unit burn verdicts that drive the final-fix redo / release hold are unchanged
        by_shot = {c["shot_id"]: c for c in checks}
        self.assertEqual(by_shot["E07-S01-08"]["verdict"], "REJECT_WRONG")
        self.assertFalse(by_shot["E07-S01-08"]["suppressed"])
        self.assertTrue(by_shot["E07-S03-04"]["suppressed"])

    def test_a_cue_is_judged_on_its_own_span(self):
        # one caption visible only while the first line is spoken: the second line of the unit keeps our cue
        cap = ("这差事总得有个认处", 0.97, [160, 940, 600, 990])
        ocr = {"VU-1": {"source": "S7_REOCR", "sample_fps": 12.0,
                        "frames": [frame(t / 12, cap) if t < 36 else frame(t / 12) for t in range(96)]}}
        rows = [{"unit_id": "VU-1", "shot_id": "A", "text": "这差事，总得有个认处。", "start": 10.0, "end": 12.8,
                 "clip_start": 10.0, "source_in": 0.0},
                {"unit_id": "VU-1", "shot_id": "B", "text": "添上？她也配有名字。", "start": 13.2, "end": 17.5,
                 "clip_start": 10.0, "source_in": 0.0}]
        events = [(r["start"], r["end"], {"text": r["text"]}) for r in rows]
        _e, kept, gone, _c = bbs.suppress_already_burned(events, rows, ocr, "zh", chunk_units=set())
        self.assertEqual([g["shot_id"] for g in gone], ["A"])
        self.assertEqual([r["shot_id"] for r in kept], ["B"])


class FinalFrameCheckTest(unittest.TestCase):
    def _gone(self, shot):
        events, rows = cues()
        row = next(r for r in rows if r["shot_id"] == shot)
        ev = next(e for e in events if e[2]["text"] == row["text"])
        return {"unit_id": row["unit_id"], "shot_id": shot, "text": row["text"], "start": row["start"],
                "end": row["end"], "verdict": bbs.BURN_CAPTIONS_OFF, "_event": ev, "_row": row}

    def test_a_dropped_cue_without_a_visible_caption_is_restored(self):
        gone = [self._gone("E07-S01-08"), self._gone("E07-S03-05")]
        captions = {"E07-S03-05": ("这句咽回去", 0.99, [250, 940, 520, 985])}

        def sampler(times):  # the assembled picture: only S03-05 shows H3's caption
            g = next(x for x in gone if x["start"] <= times[0] <= x["end"])
            cap = captions.get(g["shot_id"])
            return [frame(t, cap) if cap else frame(t, ("农次口礼", 0.61, [192, 1081, 311, 1198])) for t in times]
        events, report, still, checks = bbs.restore_uncaptioned_cues([], [], gone, None, "zh", sampler=sampler)
        self.assertEqual([r["shot_id"] for r in report], ["E07-S01-08"])
        self.assertEqual(report[0]["caption_restored"], bbs.CAPTION_RESTORED)
        self.assertEqual(len(events), 1)
        self.assertEqual([g["shot_id"] for g in still], ["E07-S03-05"])
        self.assertEqual({c["shot_id"]: c["result"] for c in checks},
                         {"E07-S01-08": bbs.CAPTION_RESTORED, "E07-S03-05": "H3_CAPTION_VISIBLE"})

    def test_no_frames_leaves_the_decision_alone(self):
        gone = [self._gone("E07-S01-08")]
        events, report, still, checks = bbs.restore_uncaptioned_cues([], [], gone, None, "zh",
                                                                     sampler=lambda times: None)
        self.assertEqual((events, report, checks), ([], [], []))
        self.assertEqual(len(still), 1)

    def test_sample_times_cover_the_cue(self):
        ts = bbs.cue_sample_times(29.69, 33.71)
        self.assertGreaterEqual(len(ts), 3)
        self.assertLessEqual(len(ts), bbs.FINAL_CHECK_MAX_SAMPLES)
        self.assertTrue(29.69 < ts[0] and ts[-1] < 33.71)


if __name__ == "__main__":
    unittest.main()
