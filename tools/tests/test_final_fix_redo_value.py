#!/usr/bin/env python3
"""焚骨宴 E11 on device ...0301 (2026-12-13): the S7 final-fix round spent 52.09 cr on 5 paid redos and 4 of them
still had the same defect at the second review (E10: VU-002's oily face survived its redo too).

FINAL_FIX_REDO_VALUE_V1 -- a paid redo is bought only where a re-roll can be expected to fix the defect:
* a measured missing line (0/5 fixed on E03-E11) is recorded, never bought; a clearly bad 油腻 (SKIN_SHEEN, 1/21)
  keeps its one video redo (owner rule B) -- only a sentence already in the prompt skips it;
* a correction the unit's own S6 redo already made (E11 VU-011: invented_person / role_reversed / beat_missing, then a
  PLAN_MISMATCH redo with the generic plan sentence) is recorded;
* a unit redone anyway carries its low-yield sentences for free.

HOMOPHONE_LINE_MATCH_V1 -- E11 VU-007's 「……按府规。」 was spoken and written by the ASR as 「案服归」: no missing line.
The findings below are the real first-review rows of E10 / E11 (final_fix_round.json on .11).
"""
from __future__ import annotations

import copy
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
NALU_TOOLS = ROOT / "lines/nalu/runtime/tools"
for _path in (str(ROOT), str(NALU_TOOLS), str(ROOT / "tools")):
    if _path not in sys.path:
        sys.path.insert(0, _path)

import final_fix_round as ffr  # noqa: E402
from tools import source_video_dialogue_gate as gate  # noqa: E402

PAID, RECORD = ffr.PAID, ffr.RECORD

E11 = [
    {"unit_id": "E11-VU-009", "kind": "SKIN_SHEEN", "class": PAID, "severity": "P1", "source": "QA_CHECKLIST_REVIEWER",
     "text": "原分辨率红衣额头、鼻梁和颧部有白亮斑，55–58秒也见，无湿汗理由。", "owner_redo": "OILY_FACE", "trigger": True},
    {"unit_id": "E11-VU-004", "kind": "PLAN_MISMATCH", "class": PAID, "severity": "P0", "source": "GEMINI_CONFIRMED",
     "text": "VU-004未拍出拖人出门及抓地留痕的关键动作节拍。"},
    {"unit_id": "E11-VU-008", "kind": "PLAN_MISMATCH", "class": PAID, "severity": "P0", "source": "GEMINI_CONFIRMED",
     "text": "VU-008关键剧情节拍缺失，对牌未上案且未拍出暗中收回销账纸。"},
    {"unit_id": "E11-VU-011", "kind": "PLAN_MISMATCH", "class": PAID, "severity": "P0", "source": "GEMINI_CONFIRMED",
     "text": "VU-011未拍出推入关门与门内杖声，结尾青袖手位置与计划不符。"},
    {"unit_id": "E11-VU-007", "kind": "EXTRA_SPEECH", "class": PAID, "severity": "P1",
     "source": "S7_ASR_SPEECH_PRECISION", "trigger": True,
     "text": "S7 measured (final-cut ASR vs the planned line): missing sentence ……按府规。"},
    {"unit_id": "E11-VU-009", "kind": "PACING", "class": RECORD, "severity": "P1", "source": "GEMINI_CONFIRMED",
     "text": "全片平均镜长4.9秒"},
]
#: the units' S6 redo revisions (h3_redo_revision.findings in the E11 video transaction manifest)
E11_PRIOR = {"E11-VU-009": ["invented_person", "role_reversed"],
             "E11-VU-011": ["invented_person", "role_reversed", "beat_missing", "anachronism"],
             "E11-VU-007": ["LINE_MISSING", "LINE_EXTRA_SPEECH"]}

E10 = [
    {"unit_id": "E10-VU-001", "kind": "SKIN_SHEEN", "class": PAID, "severity": "P1", "source": "QA_CHECKLIST_REVIEWER",
     "text": "男子额头、鼻梁、颧骨有显著白亮油光", "owner_redo": "OILY_FACE", "trigger": True},
    {"unit_id": "E10-VU-001", "kind": "BURNED_TEXT", "class": PAID, "severity": "P2", "source": "REVIEW_PROBLEM",
     "text": "片名宽景先于冲突"},
    {"unit_id": "E10-VU-002", "kind": "SKIN_SHEEN", "class": PAID, "severity": "P1", "source": "QA_CHECKLIST_REVIEWER",
     "text": "同一男子反光持续", "owner_redo": "OILY_FACE", "trigger": True},
    {"unit_id": "E10-VU-002", "kind": "BURNED_TEXT", "class": PAID, "severity": "P2", "source": "S6_UNRESOLVED",
     "text": "S6: the kept take still carries model-burned text"},
    {"unit_id": "E10-VU-005", "kind": "EXTRA_SPEECH", "class": PAID, "severity": "P1",
     "source": "S7_ASR_SPEECH_PRECISION", "trigger": True,
     "text": "S7 measured (final-cut ASR vs the planned line): missing sentence 那就再添一句：准予转库。"},
]

ENV = {}  # the measured defaults


class RedoValueE11Tests(unittest.TestCase):
    def setUp(self):
        self.mapped = copy.deepcopy(E11)
        self.skipped = ffr.redo_value(self.mapped, prior=E11_PRIOR, env=ENV)
        self.by = {(s["unit_id"], s["kind"]): s["reason"] for s in self.skipped}

    def test_clearly_bad_oily_face_keeps_its_video_redo(self):
        self.assertNotIn(("E11-VU-009", "SKIN_SHEEN"), self.by)
        self.assertNotIn("SKIN_SHEEN", ffr.low_yield_kinds({}))
        # even after an S6 redo for other things, and with skin codes in the S6 revision (owner rule B)
        mapped = copy.deepcopy(E11[:1])
        self.assertEqual(ffr.redo_value(mapped, prior={"E11-VU-009": ["skin_sheen"]}, env=ENV), [])
        # but never a re-roll whose sentence is already in the prompt
        mapped = copy.deepcopy(E11[:1])
        skipped = ffr.redo_value(mapped, prompts={"E11-VU-009": "x\n" + ffr.SENTENCES["SKIN_SHEEN"]}, env=ENV)
        self.assertEqual(skipped[0]["reason"], ffr.NO_PROMPT_DELTA)

    def test_repeat_of_the_s6_plan_correction_is_recorded(self):
        self.assertEqual(self.by[("E11-VU-011", "PLAN_MISMATCH")], ffr.REPEAT_CORRECTION)

    def test_first_plan_corrections_are_still_bought(self):
        self.assertNotIn(("E11-VU-004", "PLAN_MISMATCH"), self.by)
        self.assertNotIn(("E11-VU-008", "PLAN_MISMATCH"), self.by)
        paid = ffr.plan_paid(self.mapped, budget=45, headroom=1307, unit_cost=lambda uid: 10, owner_budget=60)
        self.assertEqual(sorted(r["unit_id"] for r in paid["selected"]), ["E11-VU-004", "E11-VU-008", "E11-VU-009"])

    def test_missing_line_is_low_yield_and_a_repeat(self):
        self.assertIn(self.by[("E11-VU-007", "EXTRA_SPEECH")], (ffr.LOW_YIELD, ffr.REPEAT_CORRECTION))

    def test_record_only_rows_untouched(self):
        pacing = next(f for f in self.mapped if f["kind"] == "PACING")
        self.assertNotIn("redo_skipped", pacing)

    def test_operator_can_buy_every_kind_again(self):
        mapped = copy.deepcopy(E11)
        skipped = ffr.redo_value(mapped, env={ffr.LOW_YIELD_ENV: "none"})
        self.assertEqual(skipped, [])
        self.assertTrue(all(f["class"] == PAID for f in mapped if f["kind"] != "PACING"))


class RedoValueE10Tests(unittest.TestCase):
    def test_missing_line_recorded_burn_and_oily_units_kept(self):
        mapped = copy.deepcopy(E10)
        skipped = ffr.redo_value(mapped, env=ENV)
        self.assertEqual({(s["unit_id"], s["kind"], s["reason"]) for s in skipped},
                         {("E10-VU-005", "EXTRA_SPEECH", ffr.LOW_YIELD)})
        paid = ffr.plan_paid(mapped, budget=45, headroom=1306, unit_cost=lambda uid: 16, owner_budget=60)
        self.assertEqual(sorted(r["unit_id"] for r in paid["selected"]), ["E10-VU-001", "E10-VU-002"])

    def test_low_yield_sentence_rides_along(self):
        skipped = [{"unit_id": "E10-VU-003", "kind": "EXTRA_SPEECH", "reason": ffr.LOW_YIELD}]
        self.assertEqual(ffr.ride_along_kinds(skipped, "E10-VU-003", ["PLAN_MISMATCH"]), ["EXTRA_SPEECH"])
        self.assertEqual(ffr.ride_along_kinds(skipped, "E10-VU-001", ["PLAN_MISMATCH"]), [])

    def test_no_prompt_delta_skips_the_unit(self):
        mapped = [{"unit_id": "E10-VU-006", "kind": "CAMERA_WOBBLE", "class": PAID, "text": "镜头晃"}]
        prompt = "summary...\n" + ffr.SENTENCES["CAMERA_WOBBLE"] + "\n"
        skipped = ffr.redo_value(mapped, prompts={"E10-VU-006": prompt}, env=ENV)
        self.assertEqual(skipped[0]["reason"], ffr.NO_PROMPT_DELTA)
        self.assertEqual(mapped[0]["class"], RECORD)
        # a burned-text redo varies its sentence between takes: never "no delta"
        burn = [{"unit_id": "E10-VU-002", "kind": "BURNED_TEXT", "class": PAID, "text": "烧字"}]
        self.assertEqual(ffr.redo_value(burn, prompts={"E10-VU-002": ffr.SENTENCES["BURNED_TEXT"]}, env=ENV), [])


class HomophoneLineMatchTests(unittest.TestCase):
    """The real final-cut ASR rows (QA defect checklist ``extra_speech``) of the missing-line redos E09-E11."""

    def test_spoken_lines_written_in_same_sounding_characters_are_not_missing(self):
        rows = [
            ("纸脏。嬷嬷收进袖里，别脏了我的案。手松开。凭据归主母，这是规矩。……按府规。我这条命，也归府规管了。",
             "脏 嬷嬷收进袖里 别脏了我的案 手松开 凭据归主母 这是规矩 案服归 我这条命 也归服归馆了"),       # E11 VU-007
            ("换你明天还在这院里当差。一句话。残签在这儿。缺的那张票，我认。缺的那张票，落在谁头上？你说。",
             "你明天还在这院里当差 一句话 蚕蚕在这缺的那张票我认 缺的那张票落在谁头上 你说"),               # E10 VU-003
            ("先别落杖。人来了——让她站着看。三匹云锦，正月进的，压在库房东角。你今日接账，先认这三匹。",
             "別鬧帳 人來了 讓他站著看 三匹雲緊 正月近的 壓在庫房東角 你今日接帳 先任這三匹"),             # E09 VU-004
        ]
        for planned, heard in rows:
            verdict = gate.speech_precision(planned, heard, "zh")
            self.assertEqual(verdict["missing_sentences"], [], planned[:12])

    def test_a_line_really_lost_stays_missing(self):
        rows = [
            ("那就再添一句：准予转库。四个字就够。准予转库。写完你按手印，这纸才算数。",
             "转库 四个字就够 准于转库 写完你按手印 这只才算数", "那就再添一句：准予转库。"),                    # E10 VU-005
            ("我不看。那半行字，你也别再往下念。按府规——库房失锦，先打二十。",
             "看,那办行字你也别再往下念 按符规,库房失紧,先打20", "我不看。"),                             # E09 VU-002
        ]
        for planned, heard, lost in rows:
            self.assertEqual(gate.speech_precision(planned, heard, "zh")["missing_sentences"], [lost])

    def test_scene_chunk_line_qa_hears_the_homophones(self):
        from tools import h3_scene_chunk as hc
        pr = hc.line_precision_recall("……按府规。我这条命，也归府规管了。", "案服归 我这条命 也归服归馆了")
        self.assertGreaterEqual(pr["recall"], hc.LINE_RECALL_MIN)
        self.assertGreaterEqual(pr["precision"], hc.LINE_PRECISION_MIN)
        other = hc.line_precision_recall("……按府规。我这条命，也归府规管了。", "今天天气很好我们去吃饭吧")
        self.assertLess(other["recall"], hc.LINE_RECALL_MIN)


if __name__ == "__main__":
    unittest.main()
