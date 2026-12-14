#!/usr/bin/env python3
"""OILY_BAR_V1 (owner rule B, 2026-12-11; 焚骨宴 E08/E09 on cluster-2 device ...0301).

E09 spent ~74 credits on five final-fix 油腻 redos: three only because the S6 OVER_SHARPENED measurement flagged a
unit the Q2 reviewer had passed (油腻 confirmed on another unit lifted them), and after the redo sentence Q2 still
graded 油光 P2 on three of the five.  Option B: prevent 油腻 in the prompts first, re-render only the clearly bad.

* Q2 at S6: a skin_finish_natural FAIL whose skin defects are all P2 / P3 is mild -- no paid S6 redo, not deferred
  to the final fix, the default terms (P0 / P1, or no skin defect listed, keeps the redo);
* final fix: an owner redo only with two signals on the unit, one a picture judgement (final_fix_round tests).
The prompt half of option B (a stronger skin-texture sentence in the H3 prompt) was A/B tested on E08-VU-006/007 and
E09-VU-006 (same inputs, 32.56 credits) and showed no clear reduction, so it was not shipped.
"""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for _p in (ROOT / "lines" / "nalu" / "runtime" / "tools", ROOT / "tools", ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import nalu_pipeline as npl  # noqa: E402
import q2_auto_redo as redo  # noqa: E402

# The paid 「油腻」 rules these tests pin (owner rules 2026-12-04 / B 2026-12-11) live on behind the revert switch:
# since the owner's approval 2026-12-14 the free S7 face de-shine handles 「油腻」 (test_face_deshine.py covers that).
_OILY_REVERT_PREV = None


def setUpModule():  # noqa: N802 - unittest / pytest module hook
    global _OILY_REVERT_PREV
    _OILY_REVERT_PREV = os.environ.get("NALU_OILY_PAID_REDO")
    os.environ["NALU_OILY_PAID_REDO"] = "1"


def tearDownModule():  # noqa: N802
    if _OILY_REVERT_PREV is None:
        os.environ.pop("NALU_OILY_PAID_REDO", None)
    else:
        os.environ["NALU_OILY_PAID_REDO"] = _OILY_REVERT_PREV

SHA = "ab" * 32


def _item(uid, severity, code="OILY_SKIN_FINISH", desc="刘嬷嬷颧侧和太阳穴有亮白反光，皮肤油亮", extra=()):
    answers = {"skin_finish_natural": "FAIL", "no_p0_or_p1_defect": "PASS", "cast_exactly_as_declared": "PASS"}
    defects = [{"code": code, "severity": severity, "description": desc, "question_ids": None}, *extra]
    return {"item_id": uid, "answers": answers, "defects": defects, "observation": "obs",
            "request_item": {"unit_id": uid, "media": [{"role": "UNIT_VIDEO", "sha256": SHA}]}}


class Q2MildOilyTests(unittest.TestCase):
    def test_severity_decides_mild(self):
        self.assertTrue(redo.q2_oily_mild(_item("E09-VU-004", "P2")))
        self.assertFalse(redo.q2_oily_mild(_item("E09-VU-006", "P1", "SKIN_FINISH_UNNATURAL")))
        # a P2 lighting defect is not a skin defect: with no skin defect listed the FAIL stays clearly bad
        light = _item("E09-VU-010", "P2", "LIGHTING_TIME_MISMATCH", "门外天空明亮")
        self.assertFalse(redo.q2_oily_mild(light))
        # any P1 skin defect among P2 ones is clearly bad
        mixed = _item("E09-VU-009", "P2", extra=[{"code": "SKIN_WAXY_SPECULAR", "severity": "P1",
                                                  "description": "大块硬白反光"}])
        self.assertFalse(redo.q2_oily_mild(mixed))
        passed = {**_item("E09-VU-003", "P2"), "answers": {"skin_finish_natural": "PASS"}}
        self.assertFalse(redo.q2_oily_mild(passed))

    def test_mild_is_no_paid_s6_redo(self):
        rows = {"E09-VU-004": {"media_sha256": SHA}, "E09-VU-006": {"media_sha256": SHA}}
        review = {"items": [_item("E09-VU-004", "P2"), _item("E09-VU-006", "P1", "SKIN_FINISH_UNNATURAL")]}
        out = redo.with_vlm_failures(rows, review)
        self.assertNotIn("skin_sheen", out["E09-VU-004"])
        self.assertEqual(out["E09-VU-004"]["skin_sheen_mild"]["status"], "MILD_ACCEPTED")
        self.assertEqual(redo.objective_failures(out["E09-VU-004"]), [])
        self.assertEqual(redo.objective_failures(out["E09-VU-006"]), ["skin_sheen"])

    def test_mild_is_not_deferred_to_the_final_fix(self):
        review = {"items": [_item("E09-VU-004", "P2"), _item("E09-VU-006", "P1", "SKIN_FINISH_UNNATURAL")]}
        plan = npl.plan_s6_owner_deferral(review, {}, {"E09-VU-004": SHA, "E09-VU-006": SHA},
                                          redo_spent={"E09-VU-004", "E09-VU-006"})
        self.assertNotIn("E09-VU-004", plan["units"])
        self.assertEqual([i["class"] for i in plan["units"]["E09-VU-006"]["items"]], [npl.DEFER_OILY])


if __name__ == "__main__":
    unittest.main()
