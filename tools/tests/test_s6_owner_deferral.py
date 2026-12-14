#!/usr/bin/env python3
"""焚骨宴 E06 on device ...0301 (2026-12-07): S6 stopped for good on owner-class items it could not fix.

* VU-010: the S6 Q2 review found an 「油腻」 face (skin_finish_natural FAIL, SKIN_FINISH_OILY P1); the unit's one S6
  redo had already gone to a voice / line-QA retry, so the VLM auto redo said ALREADY_REDONE_ONCE, the owner rule
  forbids a default acceptance, and S6 -> S7 (where the 60-credit owner reserve lives) never happened;
* VU-001 / 004 / 005: correct burns (#447 BURN_WITHIN_TOLERANCE) were recorded ``UNRESOLVED`` with
  ``burned_text_unresolved`` -- the agent read them as open owner items; VU-002's kept take was the detector-CLEAN
  first take, still recorded ``UNRESOLVED``; VU-009 a real burn left after its retry.

Now: S6 records the owner items (``<q2>/<EP>_S6_OWNER_DEFERRAL.json``) and admits those exact clips; the S7 final-fix
round plans the deferred 「油腻」 redo first, from the owner reserve (unfunded -> OWNER_REDO_UNFUNDED); correct burns are
ACCEPTED, a clean kept take is RESOLVED.
"""
from __future__ import annotations

import inspect
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RT_TOOLS = ROOT / "lines" / "nalu" / "runtime" / "tools"
for _p in (RT_TOOLS, ROOT / "tools", ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import final_fix_round as ffr  # noqa: E402
import nalu_pipeline as npl  # noqa: E402
import video_q2_builder as q2  # noqa: E402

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

SHA = {f"E06-VU-0{i:02d}": f"{i:02d}" * 32 for i in range(1, 11)}


def _item(uid, fails=(), defects=(), sha=None):
    answers = {q: "PASS" for q in ("skin_finish_natural", "no_burned_in_text_or_subtitle", "no_p0_or_p1_defect",
                                   "declared_state_handoff_completes", "cast_exactly_as_declared")}
    answers.update({q: "FAIL" for q in fails})
    return {"item_id": uid, "answers": answers, "defects": list(defects), "observation": "obs",
            "request_item": {"unit_id": uid, "media": [{"role": "UNIT_VIDEO", "sha256": sha or SHA[uid]}]}}


OILY = _item("E06-VU-010", ("skin_finish_natural", "no_p0_or_p1_defect"),
             [{"code": "SKIN_FINISH_OILY", "severity": "P1", "description": "额头鼻梁两颊蜡亮斑驳",
               "question_ids": ["skin_finish_natural", "no_p0_or_p1_defect"]}])


def _burn(uid, status, reason, *, attempts=1, flag=True, kept=None, check_status="BURNED"):
    kept = kept or SHA[uid]
    return {"status": status, "unresolved_reason": reason, "kept_take_sha256": kept, "burned_text_unresolved": flag,
            "residual_text_band": {"y0": 0.65, "y1": 0.71, "texts": ["姨娘打完了"]},
            "attempts": [{"retry": n + 1} for n in range(attempts)],
            "checks": {kept: {"status": check_status}}, "takes": [{"sha256": kept, "status": check_status}]}


class BurnRecordNormaliseTests(unittest.TestCase):
    def test_correct_burn_is_accepted_and_keeps_the_band_for_s7(self):
        rec = npl.s6_burn_record_normalised(_burn("E06-VU-001", "UNRESOLVED", npl.BURN_WITHIN_TOLERANCE, attempts=0))
        self.assertEqual(rec["status"], npl.S6_BURN_ACCEPTED)
        self.assertTrue(rec["burn_within_tolerance"])
        # S7 reads flag + band to draw none of our subtitles in that unit (owner 2026-12-05: never both)
        self.assertTrue(rec["burned_text_unresolved"])
        self.assertTrue(rec["residual_text_band"])

    def test_clean_kept_take_after_a_worse_retry_is_resolved(self):
        rec = npl.s6_burn_record_normalised(_burn("E06-VU-002", "UNRESOLVED", "RETRY_MAX_REACHED",
                                                  check_status="CLEAN"))
        self.assertEqual(rec["status"], "RESOLVED")
        self.assertFalse(rec["burned_text_unresolved"])
        self.assertIsNone(rec["residual_text_band"])
        self.assertEqual(rec["resolved_take_sha256"], SHA["E06-VU-002"])

    def test_real_burn_left_and_wobble_stay_unresolved(self):
        burned = _burn("E06-VU-009", "UNRESOLVED", "RETRY_MAX_REACHED")
        self.assertIs(npl.s6_burn_record_normalised(burned), burned)
        wobble = {**_burn("E06-VU-003", "UNRESOLVED", "WOBBLE_RETRY_MAX", check_status="CLEAN", flag=False),
                  "camera_wobble_unresolved": True}
        self.assertEqual(npl.s6_burn_record_normalised(wobble)["status"], "UNRESOLVED")


class PlanDeferralTests(unittest.TestCase):
    def _plan(self, items, burns=None, spent=(), skips=None):
        return npl.plan_s6_owner_deferral({"items": items}, burns or {}, dict(SHA), redo_skips=skips or {},
                                          redo_spent=spent)

    def test_oily_face_with_spent_redo_is_deferred_never_accepted(self):
        plan = self._plan([OILY], spent={"E06-VU-010"}, skips={"E06-VU-010": "ALREADY_REDONE_ONCE"})
        row = plan["units"]["E06-VU-010"]
        self.assertEqual([i["class"] for i in row["items"]], [npl.DEFER_OILY])
        self.assertEqual(row["items"][0]["s6_redo"], "ALREADY_REDONE_ONCE")
        self.assertIn("蜡亮", row["items"][0]["observation"])
        self.assertEqual(row["other_failures_default_terms"], [])  # the P1 is the 油腻 finding itself
        self.assertEqual(row["clip_sha256"], SHA["E06-VU-010"])

    def test_correct_burn_units_proceed_with_their_ordinary_failures(self):
        burns = {"E06-VU-005": npl.s6_burn_record_normalised(
            _burn("E06-VU-005", "UNRESOLVED", npl.BURN_WITHIN_TOLERANCE, attempts=0))}
        item = _item("E06-VU-005", ("no_burned_in_text_or_subtitle", "declared_state_handoff_completes"))
        row = self._plan([item], burns)["units"]["E06-VU-005"]
        self.assertEqual([i["class"] for i in row["items"]], [npl.DEFER_CORRECT_BURN])
        self.assertEqual(row["other_failures_default_terms"], ["declared_state_handoff_completes"])

    def test_wrong_burn_after_its_retry_goes_to_s7_hold_path(self):
        burns = {"E06-VU-009": _burn("E06-VU-009", "UNRESOLVED", "RETRY_MAX_REACHED")}
        row = self._plan([_item("E06-VU-009", ("no_burned_in_text_or_subtitle",))], burns,
                         spent={"E06-VU-009"})["units"]["E06-VU-009"]
        self.assertEqual(row["items"][0]["class"], npl.DEFER_WRONG_BURN)
        self.assertIn("BURN_UNRESOLVED", row["items"][0]["next"])

    def test_burn_record_of_a_superseded_take_or_stale_review_is_ignored(self):
        burns = {"E06-VU-009": _burn("E06-VU-009", "UNRESOLVED", "RETRY_MAX_REACHED", kept="ff" * 32)}
        self.assertEqual(self._plan([], burns)["units"], {})
        stale = _item("E06-VU-010", ("skin_finish_natural",), sha="ee" * 32)
        self.assertEqual(self._plan([stale], spent={"E06-VU-010"})["units"], {})

    def test_redo_first_failure_keeps_the_section5_redo(self):
        item = _item("E06-VU-010", ("skin_finish_natural", "cast_exactly_as_declared"))
        plan = self._plan([item])
        self.assertEqual(plan["units"], {})
        self.assertEqual(plan["held_for_redo"], {"E06-VU-010": ["cast_exactly_as_declared"]})
        self.assertIn("E06-VU-010", self._plan([item], spent={"E06-VU-010"})["units"])

    def test_a_redo_the_planner_will_not_make_does_not_hold_the_unit(self):
        # REDO_CAP_DEFERRAL_V1 (Mac line L03 E04 2026-12-09): 油腻 + wardrobe, skipped REDO_UNIT_SHARE_CAP -> S6 stalled
        item = _item("E06-VU-010", ("skin_finish_natural", "wardrobe_matches_bible"))
        plan = self._plan([item], skips={"E06-VU-010": "REDO_UNIT_SHARE_CAP"})
        self.assertEqual(plan["held_for_redo"], {})
        row = plan["units"]["E06-VU-010"]
        self.assertEqual(row["s6_redo"], "SPENT")
        self.assertEqual(row["other_failures_default_terms"], ["wardrobe_matches_bible"])
        # a skip that is an acceptance, not a cap, changes nothing here
        held = self._plan([item], skips={"E06-VU-010": "LINE_OWNER_ACCEPTED_THIS_CLIP"})
        self.assertIn("E06-VU-010", held["held_for_redo"])

    def test_pr459_oily_owed_record_is_deferred_and_admitted(self):
        owed = {"E06-VU-010": {"unit_id": "E06-VU-010", "clip_sha256": SHA["E06-VU-010"],
                               "reason": "ALREADY_REDONE_ONCE"}}
        plan = npl.plan_s6_owner_deferral({"items": []}, {}, dict(SHA), redo_spent={"E06-VU-010"}, oily_owed=owed)
        row = plan["units"]["E06-VU-010"]
        self.assertEqual([(i["class"], i["s6_redo"]) for i in row["items"]], [(npl.DEFER_OILY, "ALREADY_REDONE_ONCE")])
        stale = {"E06-VU-010": {**owed["E06-VU-010"], "clip_sha256": "ee" * 32}}
        self.assertEqual(npl.plan_s6_owner_deferral({"items": []}, {}, dict(SHA), oily_owed=stale)["units"], {})
        # a review item and the owed record of the same unit give one OILY item
        both = npl.plan_s6_owner_deferral({"items": [OILY]}, {}, dict(SHA), redo_spent={"E06-VU-010"},
                                          oily_owed=owed)["units"]["E06-VU-010"]
        self.assertEqual([i["class"] for i in both["items"]], [npl.DEFER_OILY])

    def test_ordinary_failures_alone_are_not_engine_admitted(self):
        plan = self._plan([_item("E06-VU-003", ("declared_state_handoff_completes",))])
        self.assertEqual(plan["units"], {})

    def test_s6_q2_writes_the_deferral_before_the_admission_build(self):
        src = inspect.getsource(npl.s6_q2)
        self.assertLess(src.index("s6_q2_owner_deferral(ctx, review, vlm_redo)"), src.rindex('"build", "--episode"'))
        self.assertLess(src.index("s6_burn_records_normalise(ctx)"), src.rindex('"build", "--episode"'))


class BuilderOverlayTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.result_path = self.tmp / "admission_result.json"
        self.result = {"status": "FAIL", "downstream_status": "FAIL_NOT_ADMITTED", "failures": [
            "evidence_5:DEFECT-TIER-TOLERANCE:registered_gate_not_pass:FAIL_NOT_ADMITTED:P1"]}
        self.result_path.write_text(json.dumps(self.result))
        self.deferral = {"episode": "E06", "approved_by": "engine_owner_rule_deferral", "units": {
            "E06-VU-010": {"clip_sha256": SHA["E06-VU-010"], "items": [{"class": "OILY_FACE"}], "s6_redo": "SPENT"}}}

    def test_admits_only_the_deferred_take(self):
        rec = q2._engine_owner_deferral("E06", "E06-VU-010", SHA["E06-VU-010"], self.result, self.result_path,
                                        self.deferral)
        self.assertEqual(rec["owner_items"], [{"class": "OILY_FACE"}])
        written = json.loads(self.result_path.read_text())
        self.assertEqual(written["status"], q2.ENGINE_DEFERRAL_STATUS)
        self.assertEqual(written["downstream_status"], q2.TERMINAL_DOWNSTREAM)
        self.assertEqual(written["engine_failures"], self.result["failures"])
        self.assertTrue(Path(written["engine_result_copy"]).is_file())

    def test_other_take_other_unit_or_no_failure_is_not_admitted(self):
        for uid, sha, result in (("E06-VU-010", "ff" * 32, self.result), ("E06-VU-009", SHA["E06-VU-009"], self.result),
                                 ("E06-VU-010", SHA["E06-VU-010"], {"failures": []})):
            self.assertIsNone(q2._engine_owner_deferral("E06", uid, sha, result, self.result_path, self.deferral))
        self.assertIsNone(q2._engine_owner_deferral("E06", "E06-VU-010", SHA["E06-VU-010"], self.result,
                                                    self.result_path, {}))


SEGMENTS = [{"unit_id": f"E06-VU-0{i:02d}", "output_start": float(i - 1) * 10, "output_end": float(i) * 10}
            for i in range(1, 11)]


class FinalFixPicksUpDeferredOilyTests(unittest.TestCase):
    def _mapped(self, checklist):
        found = ffr.collect_findings({}, checklist)
        return ffr.mark_owner_redo(ffr.route_processing(ffr.dedupe(ffr.map_findings(found, SEGMENTS)), []))

    def test_deferred_oily_is_an_owner_redo_trigger_planned_first(self):
        # OILY_BAR_V1 (owner rule B 2026-12-11): clearly bad -- the Q2 judgement plus the unit's measurement
        mapped = self._mapped({"s6_q2_oily_owed": [{"unit_id": "E06-VU-010", "reason": "ALREADY_REDONE_ONCE"}],
                               "items": {"QA-SKIN-SHEEN-DRIFT": {"measured_flags": [
                                   {"source": "S6_SKIN_SHEEN", "unit_id": "E06-VU-010", "detail": "OVER_SHARPENED"}]}},
                               # an ordinary paid redo (S6 wobble left, P2) competes for the same round
                               "s6_wobble_unresolved": [{"unit_id": "E06-VU-002", "camera_wobble": True,
                                                         "retries": 1}]})
        oily = [f for f in mapped if f.get("unit_id") == "E06-VU-010"]
        self.assertEqual(len(oily), 1)
        self.assertEqual((oily[0]["kind"], oily[0]["class"], oily[0]["owner_redo"]), ("SKIN_SHEEN", ffr.PAID,
                                                                                      "OILY_FACE"))
        self.assertTrue(ffr.triggered(False, mapped))  # a first-review PASS still runs the round
        plan = ffr.plan_paid(mapped, budget=45, headroom=500, unit_cost=lambda uid: 12, owner_budget=60,
                             unit_order=[s["unit_id"] for s in SEGMENTS])
        self.assertEqual([r["unit_id"] for r in plan["selected"]], ["E06-VU-010", "E06-VU-002"])
        self.assertEqual(plan["owner_planned_credits"], 12)

    def test_unfunded_deferred_oily_is_recorded_never_accepted(self):
        mapped = self._mapped({"s6_q2_oily_owed": [{"unit_id": "E06-VU-010"}],
                               "items": {"QA-SKIN-SHEEN-DRIFT": {"measured_flags": [
                                   {"source": "S6_SKIN_SHEEN", "unit_id": "E06-VU-010", "detail": "OVER_SHARPENED"}]}},})
        plan = ffr.plan_paid(mapped, budget=45, headroom=5, unit_cost=lambda uid: 12, owner_budget=60)
        self.assertEqual([r["reason"] for r in plan["skipped"]], [ffr.OWNER_REDO_UNFUNDED])


if __name__ == "__main__":
    unittest.main()
