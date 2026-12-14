#!/usr/bin/env python3
"""焚骨宴 E03 on device ...0301 (2026-12-05): the owner's 「油腻」 rule reaches faces H3 rendered plastic itself,
deformed burned text is a wrong burn, every final-fix redo take is measured for burned text, and the measured edit no
longer trims away a planned silent action shot.

* second review: P1 「面部有明显的塑料感反光和过度锐化」 on seven units; the first round had redone three units for
  PLAN_MISMATCH and skipped the sheen unit VU-008 for BUDGET_CAP (45) with an episode headroom of 1125;
* P1 「字幕发生形变并出现乱码」: the PLAN_MISMATCH / SKIN_SHEEN redos of VU-003 and VU-005 came back with H3's own
  captions burned in; the round only measured BURNED_TEXT redos, so S7 drew our subtitles over the model's;
* P1 「缺少计划中角色B去摸柜子发现空的动作」: the H3 take had the beat (Q2 planned_actions_happen PASS), the measured
  edit cut VU-005 at its last word + 0.4 s (7.06 of 10.1 s) although the performance cut kept the silent last shot.
"""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
NALU_TOOLS = ROOT / "lines/nalu/runtime/tools"
for _path in (str(ROOT), str(NALU_TOOLS), str(ROOT / "tools")):
    if _path not in sys.path:
        sys.path.insert(0, _path)

import final_fix_round as ffr  # noqa: E402
from tools import measured_edit_constraints as mec  # noqa: E402
from tools import performance_cut as pc  # noqa: E402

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

SEGMENTS = [{"unit_id": f"E03-VU-00{i}", "output_start": float(a), "output_end": float(b)}
            for i, (a, b) in enumerate([(0, 7.2), (7.2, 12.9), (12.9, 25.4), (25.4, 37.7), (37.7, 44.7),
                                        (44.7, 55.0), (55.0, 62.1), (62.1, 74.8)], start=1)]


def _mapped(findings):
    return ffr.mark_owner_redo(ffr.route_processing(ffr.dedupe(ffr.map_findings(findings, SEGMENTS)), []))


class ClassifyPlasticFacesTests(unittest.TestCase):
    def test_plastic_waxy_oversharpened_wording_is_skin_sheen_on_any_path(self):
        for item, text in (("QA-SKIN-SHEEN-DRIFT", "老妇人面部有明显的塑料感反光和过度锐化"),
                           (None, "男子廊下近景额头鼻梁亮斑与脸颊反差较强，接近抹亮油的观感；没有湿润情境。"),
                           (None, "男子脸部呈现不自然的塑料质感"),
                           (None, "老妇拾笛处脸部蜡亮。"),
                           (None, "the old woman's face looks plastic and over-sharpened"),
                           ("OTHER", "waxy skin on the man in the corridor")):
            self.assertEqual(ffr.classify(item, text), "SKIN_SHEEN", text)

    def test_unrelated_wording_is_not_sheen(self):
        self.assertNotEqual(ffr.classify(None, "红伤手和药碗的证据插镜只有0.500秒"), "SKIN_SHEEN")
        self.assertEqual(ffr.classify("QA-BURNED-TEXT", "字幕发生形变并出现乱码"), "BURNED_TEXT")

    def test_redo_sentence_asks_for_real_skin_and_grain(self):
        text = ffr.SENTENCES["SKIN_SHEEN"]
        for words in ("pores", "no beauty smoothing", "film grain", "over-sharpened", "plastic"):
            self.assertIn(words, text)
        self.assertFalse(any(ch.isdigit() for ch in text))
        self.assertIn(text, ffr.redo_sentence(["SKIN_SHEEN"]))


class OwnerRedoMarkingTests(unittest.TestCase):
    def test_reviewer_sheen_is_an_owner_redo_and_a_trigger(self):
        # OILY_BAR_V1 (owner rule B 2026-12-11): clearly bad = two signals on the unit, one a picture judgement
        mapped = _mapped([{"source": "QA_CHECKLIST_REVIEWER", "item": "QA-SKIN-SHEEN-DRIFT",
                           "text": "原生图中老妇额、鼻、双颊大块油亮反光", "window": [21.0, 21.0]},
                          {"source": "GEMINI_CONFIRMED", "item": "QA-SKIN-SHEEN-DRIFT", "severity": "P1",
                           "text": "老妇脸部油亮反光", "window": [21.0, 21.0]}])
        self.assertEqual(len(mapped), 1)
        f = mapped[0]
        self.assertEqual((f["kind"], f["unit_id"], f["owner_redo"], f["severity"]),
                         ("SKIN_SHEEN", "E03-VU-003", "OILY_FACE", "P1"))
        self.assertTrue(ffr.triggered(False, mapped), "a PASS verdict with a 「油腻」 face still runs the round")

    def test_one_reviewer_alone_is_mild_and_accepted_under_default_terms(self):
        mapped = _mapped([{"source": "QA_CHECKLIST_REVIEWER", "item": "QA-SKIN-SHEEN-DRIFT",
                           "text": "原生图中老妇额、鼻、双颊大块油亮反光", "window": [21.0, 21.0]}])
        f = mapped[0]
        self.assertEqual((f["kind"], f["owner_redo"], f["class"], f["trigger"]),
                         ("SKIN_SHEEN", None, ffr.RECORD, False))
        self.assertTrue(f["oily_mild_accepted"])
        self.assertFalse(ffr.triggered(False, mapped))

    def test_measured_flags_are_findings_of_their_units_and_owner_redos_only_when_confirmed(self):
        checklist = {"items": {"QA-SKIN-SHEEN-DRIFT": {"status": "PASS", "measured_flags": [
            {"source": "S6_SKIN_SHEEN", "unit_id": "E03-VU-003", "detail": "E03-VU-003: OVER_SHARPENED"},
            {"source": "S6_SKIN_SHEEN", "unit_id": "E03-VU-004", "detail": "E03-VU-004: OVER_SHARPENED"},
            {"source": "S6_SKIN_SHEEN", "unit_id": "E03-VU-008", "detail": "E03-VU-008: SPECULAR_SHEEN"}]}}}
        alone = _mapped(ffr.collect_findings({}, checklist))
        sheen = [f for f in alone if f["kind"] == "SKIN_SHEEN"]
        # adjacent units' whole-unit windows touch: each stays its own finding
        self.assertEqual(sorted(f["unit_id"] for f in sheen), ["E03-VU-003", "E03-VU-004", "E03-VU-008"])
        # OILY_BAR_V1 (owner rule B 2026-12-11): the measurement alone is a mild 油腻 -- recorded, default terms
        self.assertTrue(all(f["severity"] == "P3" and not f.get("owner_redo") and f.get("oily_mild_accepted")
                            and f["class"] == ffr.RECORD for f in sheen))
        self.assertFalse(ffr.triggered(False, alone), "a measurement alone does not start a paid round")
        checklist["items"]["QA-SKIN-SHEEN-DRIFT"].update(status="DEFECT", reviewer_findings=[
            {"note": "原生720x1280图中老妇额、鼻、双颊大块油亮反光", "at_seconds": 21.0}])
        both = _mapped(ffr.collect_findings({}, checklist))
        sheen = {f["unit_id"]: f for f in both if f["kind"] == "SKIN_SHEEN"}
        self.assertEqual(sorted(sheen), ["E03-VU-003", "E03-VU-004", "E03-VU-008"])
        self.assertEqual(sheen["E03-VU-003"]["owner_redo"], "OILY_FACE")
        self.assertIn(ffr.SHEEN_SOURCE, sheen["E03-VU-003"]["sources"], "the measurement merged into the review")
        # OILY_BAR_V1: a 油腻 confirmed on ANOTHER unit no longer lifts a measured-only unit (焚骨宴 E09 VU-003/004/010)
        self.assertIsNone(sheen["E03-VU-004"]["owner_redo"])
        self.assertTrue(sheen["E03-VU-004"]["oily_mild_accepted"])
        self.assertEqual((sheen["E03-VU-004"]["class"], sheen["E03-VU-004"]["severity"]), (ffr.RECORD, "P3"))

    def test_deformed_burned_text_is_an_owner_redo_plain_burn_is_not(self):
        mapped = _mapped([
            {"source": "GEMINI_CONFIRMED", "item": "QA-BURNED-TEXT", "severity": "P1", "window": [17.8, 19.7],
             "text": "字幕发生形变并出现乱码 | 画面底部的字幕“奴婢知错”形变并闪烁出乱码“奴嫂知错昔”"},
            {"source": "QA_CHECKLIST_REVIEWER", "item": "QA-BURNED-TEXT", "window": [3.0, 3.0],
             "text": "画面里有模型烧进去的一行字"}])
        by_unit = {f["unit_id"]: f for f in mapped}
        self.assertEqual(by_unit["E03-VU-003"]["owner_redo"], "DEFORMED_TEXT")
        self.assertNotIn("owner_redo", by_unit["E03-VU-001"])


class OwnerReservePlanTests(unittest.TestCase):
    COST = {"E03-VU-001": 9, "E03-VU-003": 18, "E03-VU-005": 12, "E03-VU-008": 16, "E03-VU-004": 18}

    def plan(self, mapped, **kw):
        return ffr.plan_paid(mapped, budget=kw.pop("budget", 45), headroom=kw.pop("headroom", 1125),
                             unit_cost=lambda u: self.COST[u], unit_order=[s["unit_id"] for s in SEGMENTS], **kw)

    def e03_first_review(self):
        return _mapped([
            {"source": "GEMINI_CONFIRMED", "item": "QA-PLAN-MISMATCH", "severity": "P0", "window": [0.0, 7.2],
             "text": "计划角色A按住角色B右腕摔茶盏烫伤B"},
            {"source": "GEMINI_CONFIRMED", "item": "QA-PLAN-MISMATCH", "severity": "P0", "window": [37.7, 44.7],
             "text": "计划角色B去柜子摸空，成片完全没有这个动作"},
            {"source": "QA_CHECKLIST_REVIEWER", "item": "QA-SKIN-SHEEN-DRIFT", "window": [21.0, 21.0],
             "text": "老妇额、鼻、双颊大块油亮反光"},
            {"source": "GEMINI_CONFIRMED", "item": "QA-SKIN-SHEEN-DRIFT", "severity": "P1", "window": [21.0, 21.0],
             "text": "老妇脸部油亮"},
            {"source": "QA_CHECKLIST_REVIEWER", "item": "QA-SKIN-SHEEN-DRIFT", "window": [70.0, 70.0],
             "text": "男子额鼻较亮，局部有抹油般高光"},
            {"source": "GEMINI_CONFIRMED", "item": "QA-SKIN-SHEEN-DRIFT", "severity": "P1", "window": [70.0, 70.0],
             "text": "男子脸部油亮"}])

    def test_e03_sheen_unit_is_no_longer_skipped_for_the_round_budget(self):
        mapped = self.e03_first_review()
        # device record: P0 PLAN_MISMATCH VU-003 / VU-001 / VU-005 took 39 of 45, VU-008 skipped BUDGET_CAP
        for owner_budget in (0, 60):
            plan = self.plan(mapped, owner_budget=owner_budget)
            order = [r["unit_id"] for r in plan["selected"]]
            self.assertEqual(set(order[:2]), {"E03-VU-003", "E03-VU-008"}, "owner redos are planned first")
        new = self.plan(mapped, owner_budget=60)
        self.assertEqual(new["owner_planned_credits"], 34)
        self.assertEqual(new["planned_credits"], 34 + 9 + 12)
        self.assertLessEqual(new["planned_credits"], 45 + 60)

    def test_ordinary_redos_never_spend_the_owner_reserve(self):
        mapped = _mapped([
            {"source": "GEMINI_CONFIRMED", "item": "QA-PLAN-MISMATCH", "severity": "P0", "window": [0.0, 7.2],
             "text": "动作与计划不符"},
            {"source": "GEMINI_CONFIRMED", "item": "QA-PLAN-MISMATCH", "severity": "P0", "window": [37.7, 44.7],
             "text": "缺少计划动作"}])
        plan = self.plan(mapped, budget=10, owner_budget=60)
        self.assertEqual([r["unit_id"] for r in plan["selected"]], ["E03-VU-001"])
        self.assertEqual([(r["unit_id"], r["reason"]) for r in plan["skipped"]], [("E03-VU-005", "BUDGET_CAP")])

    def test_owner_overflow_uses_the_round_budget_then_is_unfunded_and_reported(self):
        mapped = self.e03_first_review()
        plan = self.plan(mapped, budget=20, owner_budget=20)  # 34 owner > 20 reserve: overflow 14 of the 20
        self.assertEqual({r["unit_id"] for r in plan["selected"]} & {"E03-VU-003", "E03-VU-008"},
                         {"E03-VU-003", "E03-VU-008"})
        self.assertIn(("E03-VU-005", "BUDGET_CAP"), [(r["unit_id"], r["reason"]) for r in plan["skipped"]])
        plan = self.plan(mapped, budget=0, owner_budget=20)
        unfunded = [r["unit_id"] for r in plan["skipped"] if r["reason"] == ffr.OWNER_REDO_UNFUNDED]
        self.assertEqual(len(unfunded), 1)  # 18 + 16 > 20: one owner unit fits, the other is recorded
        record = {"status": "DONE", "paid": plan}
        self.assertEqual(ffr.summary(record)["owner_redo_unfunded"], unfunded)
        self.assertIn(f"OWNER REDO UNFUNDED {unfunded[0]}", ffr.status_note(record))

    def test_headroom_still_bounds_everything(self):
        plan = self.plan(self.e03_first_review(), owner_budget=60, headroom=20)
        self.assertLessEqual(plan["planned_credits"], 20)
        self.assertEqual(plan["allowance"], 20)

    def test_owner_budget_env_and_round_budget_left(self):
        self.assertEqual(ffr.owner_redo_budget({}), ffr.DEFAULT_OWNER_BUDGET)
        self.assertEqual(ffr.owner_redo_budget({ffr.OWNER_BUDGET_ENV: "0"}), 0)
        self.assertEqual(ffr.owner_redo_budget({ffr.OWNER_BUDGET_ENV: "x"}), ffr.DEFAULT_OWNER_BUDGET)
        record = {"paid": {"planned_credits": 90, "owner_budget": 60}}
        self.assertEqual(ffr.round_budget_left(record, {}), ffr.budget_credits() + 60 - 90)


class MeasuredEditKeepsPlannedActionTests(unittest.TestCase):
    #: E03 VU-005 as the device recorded it (before KEEP_TAIL_ACTION_SHOT existed)
    LEGACY_ROW = {"unit_id": "E03-VU-005", "original_seconds": 10.125, "after_in": 0.0, "after_out": 10.125,
                  "reasons": ["KEEP_HEAD_ACTION_BEAT"], "kind": "SPEAKING", "status": "MATCHED",
                  "line_end_seconds": 6.56, "removed_tail_text": "", "tail_guard": None}

    def payload(self, *uids):
        return {"units": [{"unit_id": u, "recommended_source_in_seconds": 0.0,
                           "recommended_source_out_seconds": 7.06} for u in uids]}

    def test_e03_report_yields_both_trimmed_units(self):
        vu003 = {**self.LEGACY_ROW, "unit_id": "E03-VU-003", "reasons": ["TRIM_HEAD_TO_LINE", "JCUT_IN"],
                 "original_seconds": 15.083, "after_out": 15.083, "line_end_seconds": 12.08}
        vu004 = {"unit_id": "E03-VU-004", "kind": "SPEAKING", "status": "MATCHED", "reasons": [],
                 "original_seconds": 12.25, "after_out": 12.25, "line_end_seconds": 11.84, "tail_guard": None}
        out, dropped = mec.yield_to_performance_cut(self.payload("E03-VU-003", "E03-VU-004", "E03-VU-005"),
                                                    {"units": [vu003, vu004, self.LEGACY_ROW]})
        self.assertEqual(dropped, ["E03-VU-003", "E03-VU-005"])
        self.assertEqual([r["unit_id"] for r in out["units"]], ["E03-VU-004"], "the line fills that take: trim stays")
        self.assertEqual({r["reason"] for r in out["yielded_to_performance_cut"]},
                         {"PERFORMANCE_CUT_KEPT_PLANNED_ACTION"})

    def test_named_reasons_yield(self):
        for reason in ("KEEP_HEAD_ACTION_BEAT", "KEEP_TAIL_ACTION_SHOT"):
            row = {"unit_id": "U", "kind": "SPEAKING", "status": "MATCHED", "reasons": [reason]}
            self.assertTrue(mec.kept_planned_action(row), reason)
        self.assertFalse(mec.kept_planned_action({"reasons": ["TRIM_TAIL_TO_LINE"], "after_out": 5.0,
                                                  "original_seconds": 8.0, "line_end_seconds": 4.5}))

    def test_performance_cut_names_the_silent_last_shot(self):
        contract = {"dialogue_language": "zh", "audio_contract": {"dialogue_units": [
            {"shot_id": "S1", "speaker_id": "CHAR-A", "text": "话不多，心思倒比旁人通透。"}]}}
        grouping = {"units": [{"unit_id": "U1", "editorial_shot_ids": ["S1", "S2"]}]}
        text = "话不多心思倒比旁人通透"
        words = [{"start": 0.5 + 0.3 * i, "end": 0.8 + 0.3 * i, "word": ch} for i, ch in enumerate(text)]
        asr = {"U1": [{"start": 0.5, "end": words[-1]["end"], "text": "话不多，心思倒比旁人通透。", "words": words}]}
        perf = pc.plan(contract, grouping, asr, {"U1": 10.0})
        row = perf["units"][0]
        self.assertEqual(row["kind"], "SPEAKING")
        self.assertIn("KEEP_TAIL_ACTION_SHOT", row["reasons"])
        self.assertAlmostEqual(row["after_out"], 10.0)
        _out, dropped = mec.yield_to_performance_cut(self.payload("U1"), perf)
        self.assertEqual(dropped, ["U1"])
        # a unit whose LAST shot carries the line keeps the ordinary word-timed tail (no new reason)
        grouping = {"units": [{"unit_id": "U1", "editorial_shot_ids": ["S1"]}]}
        row = pc.plan(contract, grouping, asr, {"U1": 10.0})["units"][0]
        self.assertNotIn("KEEP_TAIL_ACTION_SHOT", row["reasons"])


if __name__ == "__main__":
    unittest.main()
