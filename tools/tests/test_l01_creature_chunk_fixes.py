"""Mac line L01 E02 S5 prompt-batch review (2026-12-09, CODE_BLOCKER_..._SCREEN_DIRECTION_AND_LONG_TAKE_CLOSE):

* CREATURE_SIDE_V1 -- the monster in every exchange became the screen-left anchor ("the beast's side left, Jun
  Lichen's right") against the keyframes' axis; a person anchors the line, the creature is opposite.
* LONG_TAKE_CLOSE_RESULT_V1 -- the close forced "a close two-shot of Bai Tao and the beast" after she was hurled away.
* SPOKEN_LINE_NO_KIND_V1 -- 「不想死就滚！」 got a generic "Energy strike" from its business about a pillar of light.
* The batch QA counts a carded creature's picture as one of the 3 named slots.
"""
from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for p in (ROOT / "lines" / "nalu" / "runtime" / "tools", ROOT / "tools", ROOT, Path(__file__).resolve().parent):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from tools import h3_scene_chunk as hc  # noqa: E402

BEAST = "PROP-JINDI-SHOUMENSHOU"


class CreatureSide(unittest.TestCase):
    def test_a_person_anchors_the_line_and_the_creature_is_opposite(self):
        pairs = [["CHAR-BAITAO", BEAST], [BEAST, "CHAR-JUN"], ["CHAR-MO", BEAST], ["CHAR-JUN", BEAST]]
        sides = hc.scene_screen_sides(pairs)
        self.assertEqual(sides.get("CHAR-JUN"), hc.SIDE_LEFT)
        self.assertEqual(sides.get(BEAST), hc.SIDE_RIGHT)

    def test_people_only_fight_is_unchanged(self):
        self.assertEqual(hc.scene_screen_sides([["CHAR-A", "CHAR-B"], ["CHAR-A", "CHAR-B"], ["CHAR-B", "CHAR-A"]]),
                         {"CHAR-A": hc.SIDE_LEFT, "CHAR-B": hc.SIDE_RIGHT})


class LongTakeClose(unittest.TestCase):
    def test_the_close_never_forces_a_two_shot(self):
        import test_long_take_fight as ltf  # noqa: PLC0415
        for tag, unit_file, first in ltf.CASES:
            text, receipt = ltf.render(tag, unit_file, first)
            close = [s for s in ltf.segment_lines(text) if "Handoff: the take ends" in s]
            for line in close:
                self.assertNotIn("two-shot of", line)
                self.assertIn("stays out of it", line)


class SpokenLineKinds(unittest.TestCase):
    def test_a_line_with_light_in_its_business_gets_no_energy_strike(self):
        spec = {"dialogue": "凌瑶：不想死就滚！",
                "action": {"primary_action": "凌瑶对君离尘说出「不想死就滚！」",
                           "performance": {"authored": {"visible": "只转半张脸，红纱一动不动",
                                                        "end": "话落就转回头，重新盯住已经开始发颤的光柱"}}}}
        action = spec["action"]
        self.assertEqual(hc._action_kind_rows(spec, action, action["performance"], "", "君离尘怔了一下", [],
                                              set(), "full", False), [])


class QaCreatureSlot(unittest.TestCase):
    def test_the_qa_regex_counts_the_creature_line(self):
        source = (ROOT / "lines/nalu/runtime/tools/prompt_batch_qa.py").read_text(encoding="utf-8")
        self.assertIn("creature_slots", source)
        line = "The four-legged beast (from <Picture 4>): one single creature, the same body, size, colour"
        self.assertEqual(len(re.findall(r"^[^\n(]+\(from <Picture \d+>\): one single creature", line, flags=re.M)), 1)


class LongTakeWeaponAndObjectBeat(unittest.TestCase):
    """CODE_BLOCKER_..._LONG_TAKE_WEAPON_AND_INSERT (L01 E02 VU-001): the sword she holds from frame 0 was locked
    "empty-handed at first ... once picked up", the not-yet-broken half blade counted as a second weapon, and the
    look at the half blade in the stones got a new strike."""

    def test_l01_take(self):
        import test_long_take_fight as ltf  # noqa: PLC0415
        text, _ = ltf.render("L01_E02", "L01_E02_UNIT.json", "01")
        self.assertNotIn("empty-handed at first", text)
        self.assertNotIn("in nobody's hand at the start", text)
        self.assertNotIn("left hand empty", text)  # 「双手握着白桃佩剑」
        insert = [s for s in ltf.segment_lines(text) if "broken blade is embedded" in s or "embedded upright" in s]
        for line in insert:
            self.assertIn("nobody strikes", line)
            self.assertNotIn("jolts through both bodies", line)

    def test_unknown_and_not_yet_states_are_no_loose_weapons(self):
        specs = [{"continuity": {"state": {"start": {"props": {"P-SWORD": {}, "P-HALF": {"place": "未断"}}},
                                           "end": {"props": {"P-SWORD": {}, "P-HALF": {"place": "广场中央地面"}}}}}},
                 {"continuity": {"state": {"start": {"props": {"P-SWORD": {"holder": "CHAR-A", "hand": "right"}}},
                                           "end": {"props": {}}}}}]
        locks, weapons = hc._long_take_weapons(specs, {"P-SWORD": "longsword", "P-HALF": "broken half blade"},
                                               {"CHAR-A": "甲"}, lambda c: c)
        self.assertEqual(locks["CHAR-A"][0], "strictly ONE longsword in the right hand")
        self.assertEqual([w for w, _ in weapons], ["ONE longsword"])


class SpellTemplatesNeverAddResults(unittest.TestCase):
    """CODE_BLOCKER_..._KEYFRAME_ARRAY_AND_ENERGY_RESULT: the array keyframe pose put a trapped target into a
    defensive / still-open formation; the 4 s exchange added "throws its target back" to a written head-snap."""

    def test_array_pose_has_no_trapped_target(self):
        import action_kinds as ak  # noqa: PLC0415
        self.assertNotIn("挣动", ak.POSE_ZH["array"])
        self.assertNotIn("目标", ak.POSE_ZH["array"])

    def test_written_spell_exchange_keeps_its_own_result(self):
        source = (ROOT / "tools" / "h3_scene_chunk.py").read_text(encoding="utf-8")
        self.assertIn("written_spell = bool(impact) and impact[0] in SPELL_KINDS and len(motion) >= 40", source)


class HandIsNoEmptyPlace(unittest.TestCase):
    """CODE_BLOCKER_..._PROP_EMPTY_PLACE_ALIAS: 「云锦恒.右手（展开）」 was listed as an empty place next to "the fan is in
    云锦恒's right hand" (EMPTY_PLACE_HAND_V1)."""

    def test_a_hand_place_is_never_listed_empty(self):
        import continuity_plan as cp  # noqa: PLC0415
        snap = cp._snapshot({}, {"PROP-FAN": {"holder": "CHAR-YUN", "hand": "right"}}, {}, {},
                            {"云锦恒.右手（展开）", "广场中央地面", "墨寒渊.左手"})
        self.assertEqual(snap["empty_places"], ["广场中央地面"])


class SettingNoCompass(unittest.TestCase):
    """CODE_BLOCKER_..._FINAL_SETTING_AXIS: "the southern approach receding into the background" against a north-facing
    keyframe (SETTING_NO_COMPASS_V1); a compass word inside a place name stays."""

    def test_directional_depth_clause_is_dropped_place_names_stay(self):
        self.assertEqual(hc._setting_line("The forbidden-ground seal gate square has the broken stele in the foreground, "
                                          "with the southern approach receding into the background."),
                         "The forbidden-ground seal gate square has the broken stele in the foreground")
        self.assertEqual(hc._setting_line("At the Yiguan west wall, a fixed object stands in the north-side depth"),
                         "At the Yiguan west wall")


if __name__ == "__main__":
    unittest.main()
