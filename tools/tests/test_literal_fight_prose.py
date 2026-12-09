"""LITERAL_FIGHT_PROSE_V1 (owner 2026-12-09, Mac line L02 30 s benchmark of ch36): the novel's literary fight prose
(「化作了肉眼难辨的残影」「神仙斗法」「惺惺相惜」「剑气之锋」) is turned into concrete choreography by the writer; the S1
compile flags a literary / summary action line or a fight beat with no concrete contact as a free advisory."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
for _p in (_ROOT / "lines" / "nalu" / "runtime" / "tools", _ROOT / "tools", _ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import action_beats as ab  # noqa: E402
import adaptation_planner as planner  # noqa: E402
import opus_screenplay_writer as writer  # noqa: E402


def shot(sid: str, text: str, *, beat: bool = True, line: str = "") -> dict:
    return {"shot_id": sid, "prompt_spec": {"dialogue": line, "beat_role": "ATTACK" if beat else "",
                                            "action": {"primary_action": text,
                                                       **({"action_beat": {"index": 1, "of": 1}} if beat else {})}}}


#: the ch36 source sentences (30秒对标片段_原文.md) and a concrete rewrite of each
SOURCE = ("铿锵之声不绝于耳，双方交战的身姿，已然化作了肉眼难辨的残影。",
          "剑气之锋，直直挑穿了回结，而脑后用于束发的绑带，竟也被一应挑下！",
          "随着几缕青丝被剑气斩了下来，墨发如瀑，顺势而落，像是月色被散落四方。")
CONCRETE = ("苏长今踢起地上一把刀飞向陆惊野面门。",
            "陆惊野抬臂接住刀柄，反手格开她刺来的剑，剑刃擦出一串火星。",
            "陆惊野剑尖一挑，挑断苏长今脑后的面具绳结，束发带一起断开。")


class Advisory(unittest.TestCase):
    def test_the_source_prose_is_flagged(self):
        rows = ab.abstract_fight_lines([shot(f"E06-S01-{i:02d}", t) for i, t in enumerate(SOURCE, 1)])
        self.assertEqual([r["why"].split(":")[0] for r in rows], ["FIGURATIVE"] * 3)
        self.assertEqual(rows[0]["why"], "FIGURATIVE:铿锵之声不绝")

    def test_concrete_beats_pass(self):
        self.assertEqual(ab.abstract_fight_lines([shot(f"E06-S01-{i:02d}", t) for i, t in enumerate(CONCRETE, 1)]),
                         [])

    def test_a_fight_beat_without_move_or_contact_is_flagged_only_on_a_fight_brief(self):
        vague = [shot("E06-S01-04", "两人在院中对峙，气势逼人。")]
        self.assertEqual(ab.abstract_fight_lines(vague), [{"shot_id": "E06-S01-04", "why": "NO_CONTACT"}])
        self.assertEqual(ab.abstract_fight_lines(vague, heavy=False), [])
        # a dialogue line or a non-beat action line is not a fight beat
        self.assertEqual(ab.abstract_fight_lines([shot("E06-S01-05", "她看着他。", beat=False)]), [])

    def test_note_rides_along_with_the_revision(self):
        note = ab.abstract_note([shot("E06-S01-03", SOURCE[0])], True)
        self.assertTrue(note["warning"].startswith("FIGHT_PROSE_ABSTRACT:S01-03(FIGURATIVE:"))
        lines = writer.action_share_feedback({"action_share": {"abstract": note}})
        self.assertEqual(len(lines), 1)
        self.assertIn("LITERAL_FIGHT_PROSE_V1", lines[0])
        self.assertEqual(ab.abstract_note([shot("E06-S01-03", CONCRETE[0])], True), {})


class Rules(unittest.TestCase):
    def test_writer_and_planner_carry_the_rule(self):
        self.assertIn("原著的文学化打斗要改写成看得见的招式", writer.OPUS_ADDENDUM)
        self.assertIn("原著的文学化打斗要改写成看得见的招式", writer.addendum())
        self.assertIn("打斗不照抄原著的文学描写", planner.PLANNER_SYSTEM)
        guide = (_ROOT / "docs" / "knowledge" / "H3_SCRIPT_ADAPTATION_GUIDE.md").read_text(encoding="utf-8")
        self.assertIn("LITERAL_FIGHT_PROSE_V1", guide)


if __name__ == "__main__":
    unittest.main()
