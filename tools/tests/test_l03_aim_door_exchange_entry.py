"""Mac line L03 E02 (2026-12-08) prompt review findings on the movement-exchange engine.

- VU-006: a gun only picked up and aimed during a line got "the muzzle flashes on each shot ... the person hit".
- VU-007 keyframe: 「会议室的门关着，门板朝里开着」 (the writer's 门= clause kept its 关着, the rammed-open state was glued
  on), and the writer's mid-action cut-in 「动作进行中：她刚站直」 against the start state 「蹲在桌尾」.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for _p in (ROOT / "lines" / "nalu" / "runtime" / "tools", ROOT / "tools", ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import action_kinds as ak  # noqa: E402
import build_keyframe_manifest as bkm  # noqa: E402
import continuity_plan as cp  # noqa: E402
import prompt_batch_qa as qa  # noqa: E402


class AimedGunTest(unittest.TestCase):
    def test_aim_only_gets_the_aim_sentence_and_no_injury(self):
        zh = "Gunnar 用左手从桌上把枪捞回手里，枪口从桌面转向桌子另一头"
        self.assertFalse(ak.fired(zh))
        out = ak.shot_sentences(ak.classify(zh), hit=ak.has_hit(zh), level="full", fires=ak.fired(zh))
        self.assertEqual(out, [ak.FIREARM_AIM_EN])

    def test_a_fired_gun_keeps_the_shot_sentence(self):
        zh = "Graziana 从桌沿后站起来连开两枪，Gunnar 胸口中弹"
        self.assertTrue(ak.fired(zh))
        out = ak.shot_sentences(ak.classify(zh), hit=True, level="full", fires=True)
        self.assertIn(ak.VOCAB_EN["firearm"], out)
        self.assertIn(ak.injury_sentence("full"), out)

    def test_trigger_words(self):
        self.assertTrue(ak.fired("枪口压低、对准、扣下去"))
        self.assertTrue(ak.fired("she pulls the trigger"))


class DoorClauseStateTest(unittest.TestCase):
    def test_state_word_inside_a_clause_leaves_the_description(self):
        self.assertEqual(cp.split_set({"门": "会议室的门关着，门板朝里"}),
                         ({"门": "会议室的门，门板朝里"}, {"门": "closed"}))
        self.assertEqual(cp.split_set({"门": "院门在院子北头，两扇敞着"}),
                         ({"门": "院门在院子北头，两扇"}, {"门": "open"}))

    def test_dot_form_and_no_door_unchanged(self):
        self.assertEqual(cp.split_set({"门": "石阶顶上的木门·关"}), ({"门": "石阶顶上的木门"}, {"门": "closed"}))
        self.assertEqual(cp.split_set({"门": "木门"}), ({"门": "木门"}, {"门": "closed"}))
        # a door held ajar inside the description (L03 E03): half open, never "closed" glued onto the open description
        self.assertEqual(cp.split_set({"门": "服务门被砖头顶着，开着一条缝，门缝外透进夜里的冷光"}),
                         ({"门": "服务门被砖头顶着，门缝外透进夜里的冷光"}, {"门": "half open"}))
        self.assertEqual(cp.split_set({"门": "后门留了道缝"}), ({"门": ""}, {"门": "half open"}))
        self.assertEqual(cp.split_set({"门": "侧门虚掩，门外有风"}), ({"门": "侧门，门外有风"}, {"门": "half open"}))
        self.assertEqual(cp.split_set({"门": "-（露天荒原）"}), ({}, {}))


class ExchangeEntryTest(unittest.TestCase):
    def test_builder_and_qa_agree_on_the_exchange_entry(self):
        self.assertEqual(bkm.EXCHANGE_ENTRY_ZH, qa.EXCHANGE_ENTRY_ZH)
        self.assertFalse(bkm.entry_is_in_progress(bkm.EXCHANGE_ENTRY_ZH))


class ExchangeEntryOneValueTest(unittest.TestCase):
    """The S5 submitter checks prompt_contract.source_action against the prompt: the builder's entry_state must be
    one value everywhere (Mac line L03 E02 S5: "E02-S01-01-KEYFRAME-V1 prompt omits exact source action")."""

    def test_helper_swaps_only_a_mid_action_exchange_entry(self):
        from unittest import mock
        shot = {"entry_state": "动作进行中：他的肩膀压在门板上往里顶"}
        with mock.patch.object(bkm, "keyframe_moment_before_line", lambda *_a: bkm.MOMENT_BEFORE_ZH):
            self.assertEqual(bkm.keyframe_entry_state(None, shot, {}), bkm.EXCHANGE_ENTRY_ZH)
            self.assertEqual(bkm.keyframe_entry_state(None, {"entry_state": "开场：两人对站"}, {}), "开场：两人对站")
        with mock.patch.object(bkm, "keyframe_moment_before_line", lambda *_a: ""):
            self.assertEqual(bkm.keyframe_entry_state(None, shot, {}), shot["entry_state"])

    def test_both_build_sites_use_the_helper(self):
        src = Path(bkm.__file__).read_text(encoding="utf-8")
        self.assertEqual(src.count("entry_state = keyframe_entry_state(inputs, shot, spec)"), 2)
        self.assertNotIn('entry_state = str(shot.get("entry_state") or "").strip()\n    if not entry_state', src)


if __name__ == "__main__":
    unittest.main()
