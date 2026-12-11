"""BURN_RETRY_UNIT_CAP_V1 + PROP_TEXT_OFF_CAPTION_ROW_V1 (owner 2026-12-05; 焚骨宴 E08 VU-004, 2026-12-11).

Owner rule: a correct H3 burn (each phrase the line's text, within subtitle_text_match.BURN_TOLERANCE, no deformation)
is accepted -- never retried; beyond tolerance a unit gets at most ONE paid burn retry, ever, counted across the S6
retry path and the final-fix burn retries / escalation.

E08 VU-004: H3 burned all three lines verbatim, phrase by phrase, on one centred row (y 0.647); a slip in a hand read
「20123」 at y 0.567, x 0.31.  The tolerance verdict counted the prop as a wrong phrase, an 18 cr retry (sentence 1 +
1.5 % @Image1 jitter) re-rendered the same burn (prop now 「42青整」), and the unit was deferred as WRONG_BURN.
Offline: no provider, no credits.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
for _p in (REPO / "lines" / "nalu" / "runtime" / "tools", REPO / "tools", REPO):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import h3_burn_retry as br  # noqa: E402
import nalu_pipeline as P  # noqa: E402
import subtitle_text_match as stm  # noqa: E402
from tools.tests import test_nalu_final_fix_round_v2 as _ffv2  # noqa: E402
from tools.tests.test_s6_burned_text_retry import CHAIN, _Harness  # noqa: E402

FPS = 4.0
LINES = ["这半张我要留着，别再伸手抢。", "谁准你碰火？把那张放下。", "姨娘，拿你的签条来，当面比！"]
#: (start, end, text) on the caption row: the E08 VU-004 take 1 OCR (device .11, S6 wave state, 4 fps)
CAPTION = [(1.3, 2.5, "这半张我要留着"), (2.8, 3.7, "别再伸手抢"), (7.1, 8.2, "谁准你碰火"), (8.8, 9.7, "把那张放下"),
           (12.1, 12.5, "姨娘"), (12.8, 13.9, "拿你的签条来"), (14.3, 14.7, "当面比")]
CAPTION_BOX = [198, 843, 572, 896]          # y centre 0.647, x centre 0.5
PROP = (4.6, 6.2, {"text": "20123", "score": 0.996, "box": [179, 739, 291, 785]})   # y 0.567, x 0.31


def vu004_frames(extra=None):
    out = []
    for i in range(60):
        t = 0.125 + 0.25 * i
        boxes = [{"text": x, "score": 0.997, "box": CAPTION_BOX} for a, b, x in CAPTION if a <= t < b]
        for a, b, box in extra or []:
            if a <= t < b:
                boxes.append(box)
        out.append({"t": t, "w": 768, "h": 1344, "boxes": boxes})
    return out


class GuardTest(unittest.TestCase):
    def test_one_paid_retry_per_unit_across_paths(self):
        self.assertEqual(br.unit_cap({}), 1)
        self.assertEqual(br.unit_cap({br.UNIT_CAP_ENV: "0"}), 0)
        g = br.burn_retry_guard(None, None, cap=1)
        self.assertEqual((g["allowed"], g["left"]), (True, 1))
        # an S6 retry (any S6 path: burn, sheet, wobble, line QA) spends the unit's one retry
        g = br.burn_retry_guard({"attempts": [{"retry": 1}]}, None, cap=1)
        self.assertEqual((g["allowed"], g["reason"], g["spent"]), (False, br.UNIT_CAP_REASON, 1))
        # ... and so does a final-fix burn retry / escalation
        g = br.burn_retry_guard({}, {"burn_retries": [{"retry": 1, "escalation": True}]}, cap=1)
        self.assertFalse(g["allowed"])
        # a correct burn is never retried, whatever is left
        g = br.burn_retry_guard(None, None, tolerance={"verdict": stm.UNIT_BURN_OK}, cap=5)
        self.assertEqual((g["allowed"], g["reason"]), (False, "BURN_WITHIN_TOLERANCE"))


class PropTextTest(unittest.TestCase):
    def test_vu004_correct_burn_with_a_prop_read_is_within_tolerance(self):
        v = stm.unit_burn_verdict(vu004_frames([PROP]), LINES, "zh", FPS)
        self.assertEqual(v["verdict"], stm.UNIT_BURN_OK, v)
        self.assertEqual(v["prop_text_ignored"], ["20123"])
        # the retry take's garbled prop read too
        garbled = (4.6, 6.2, {"text": "42青整", "score": 0.80, "box": [177, 739, 329, 791]})
        self.assertEqual(stm.unit_burn_verdict(vu004_frames([garbled]), LINES, "zh", FPS)["verdict"],
                         stm.UNIT_BURN_OK)

    def test_wrong_text_on_the_caption_row_or_centred_stays_wrong(self):
        on_row = (4.6, 6.2, {"text": "20123", "score": 0.996, "box": [179, 843, 291, 896]})
        self.assertEqual(stm.unit_burn_verdict(vu004_frames([on_row]), LINES, "zh", FPS)["verdict"],
                         stm.UNIT_BURN_WRONG)
        centred = (4.6, 6.2, {"text": "把那张拿走", "score": 0.99, "box": [250, 739, 518, 785]})
        self.assertEqual(stm.unit_burn_verdict(vu004_frames([centred]), LINES, "zh", FPS)["verdict"],
                         stm.UNIT_BURN_WRONG)
        # a wrong word in a caption phrase is still a wrong burn
        wrong = [{**f, "boxes": [{**b, "text": "谁准你碰水"} if b["text"] == "谁准你碰火" else b for b in f["boxes"]]}
                 for f in vu004_frames()]
        self.assertEqual(stm.unit_burn_verdict(wrong, LINES, "zh", FPS)["verdict"], stm.UNIT_BURN_WRONG)

    def test_no_caption_row_changes_nothing(self):
        frames = [{"t": 0.0, "w": 768, "h": 1344, "boxes": [PROP[2]]}]
        self.assertEqual(stm.drop_off_row_prop_text(frames, LINES), (frames, []))


class S6WaveCapTest(unittest.TestCase):
    def test_env_two_still_spends_one_paid_retry(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {br.ENV_MAX: "2"}):
            os.environ.pop(br.UNIT_CAP_ENV, None)
            with _Harness(Path(tmp), CHAIN, {"A1-take1": 5, "A1-take2": 4, "A1-take3": 1}) as h:
                h.run(passes=8)
                self.assertEqual(h.provider.posts.count("A1"), 2)          # 1 take + 1 retry, never more
                rec = h.state()["s6_burn_retry"]["A1"]
                self.assertEqual(rec["unresolved_reason"], br.UNIT_CAP_REASON)
                self.assertEqual(len(rec["attempts"]), 1)

    def test_correct_burn_gets_no_paid_retry(self):
        with tempfile.TemporaryDirectory() as tmp:
            with _Harness(Path(tmp), CHAIN, {"A1-take1": 5}) as h, \
                    mock.patch.object(P, "s6_burn_within_tolerance",
                                      lambda *_a, **_k: {"verdict": stm.UNIT_BURN_OK}):
                h.run()
                self.assertEqual(h.provider.posts, ["A1", "A2"])
                rec = h.state()["s6_burn_retry"]["A1"]
                self.assertEqual(rec["status"], P.S6_BURN_ACCEPTED)
                self.assertEqual(rec.get("attempts") or [], [])
                self.assertEqual(h.budget_calls, 0)


class FinalFixCapTest(unittest.TestCase):
    """The final-fix burn retries count the unit's S6 retries (the BurnRedoLoopTest harness, default cap)."""
    setUp = _ffv2.BurnRedoLoopTest.setUp
    tearDown = _ffv2.BurnRedoLoopTest.tearDown
    write_round = _ffv2.BurnRedoLoopTest.write_round
    redo = _ffv2.BurnRedoLoopTest.redo
    land = _ffv2.BurnRedoLoopTest.land
    state = _ffv2.BurnRedoLoopTest.state

    def test_s6_retry_spent_means_no_final_fix_retry_or_escalation(self):
        P.write_json(self.p.preprod_reports / "E01_S6_WAVE_STATE.json",
                     {"s6_burn_retry": {"U1": {"attempts": [{"retry": 1}]}}})
        self.burned = {"U1-take1": 6}
        row = self.land("U1", "U1-take1")[0]
        self.assertEqual(row["action"], "KEEP_BEST")
        rec = self.state()["U1"]
        self.assertEqual(rec.get("burn_retries") or [], [])
        self.assertEqual((rec["burn_escalation"]["status"], rec["burn_escalation"]["reason"]),
                         ("SKIPPED", br.UNIT_CAP_REASON))
        self.assertTrue((self.p.video_media / "U1.mp4").is_file())

    def test_one_final_fix_retry_then_nothing(self):
        self.burned = {"U1-take1": 6, "U1-take2": 4}
        self.assertEqual(self.land("U1", "U1-take1")[0]["action"], "RETRY")
        row = self.land("U1", "U1-take2")[0]
        self.assertEqual(row["action"], "KEEP_BEST")
        self.assertEqual(len(self.state()["U1"]["burn_retries"]), 1)


if __name__ == "__main__":
    unittest.main()
