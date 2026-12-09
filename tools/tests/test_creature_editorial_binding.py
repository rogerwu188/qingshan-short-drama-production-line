"""CREATURE_BINDING_V1 / listener fallback (Mac line L01 E02 S5 prompt-batch review, 2026-12-09).

* The writer calls 禁地守门魔物 「魔物」: the editorial builder bound a prop to a shot only by its full name, so the
  creature was in no shot's props and the action's initiator / target were dropped -- the exchange camera made a
  disciple the origin of the monster's roar (VU-008) and laid 凌瑶's array "to Jun Lichen" (VU-009).
* 「凌瑶（背对三个徒弟，回头…）：不想死就滚！」: 「背对」 was read as 「对…」 and, with no addressee, the fallback took
  the first present person -- 白桃帝姬, who had fled (「姿=白桃帝姬=已在画面左外」) -- as the listener.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for p in (ROOT / "lines" / "nalu" / "runtime" / "tools", ROOT / "tools", ROOT, Path(__file__).resolve().parent):
    sys.path.insert(0, str(p))

import continuity_plan as cp  # noqa: E402
import screenplay_compile as spc  # noqa: E402
import h3_scene_chunk as hc  # noqa: E402
from test_creature_group_cast_binding import _compile, BT, JUN, LY, BEAST  # noqa: E402


class ListenerFallback(unittest.TestCase):
    def test_back_to_is_not_an_addressee(self):
        cast = spc.Cast([{"id": LY, "name": "凌瑶"}, {"id": JUN, "name": "君离尘"}])
        self.assertEqual(spc._addressee("背对三个徒弟，回头", cast), "")

    def test_off_frame_posture_is_an_exit(self):
        self.assertEqual(cp.presence_of("已在画面左外"), "exit")
        self.assertEqual(cp.presence_of("在画外"), "exit")

    def test_the_last_line_is_heard_by_the_reacting_disciple_not_the_fled_princess(self):
        shots = _compile()
        last = next(s for s in shots.values() if "不想死就滚" in str(s["prompt_spec"].get("dialogue") or "")
                    or "不想死就滚" in s["prompt_spec"]["action"].get("primary_action", ""))
        role = last["prompt_spec"].get("role_semantic_disambiguation") or {}
        self.assertEqual(role.get("dialogue_listener_id"), JUN)
        self.assertNotIn(BT, [r["character_id"] for r in last["prompt_spec"].get("cast") or []])


class CreatureCoveragePair(unittest.TestCase):
    def test_the_creature_is_the_origin_of_its_own_roar(self):
        shot = {"shot_id": "S1", "prompt_spec": {
            "cast": [{"character_id": JUN}, {"character_id": "CHAR-MOHANYUAN"}],
            "props": [{"prop_id": BEAST, "kind": "CREATURE"}],
            "action": {"subject_id": "", "initiator_entity_id": BEAST, "target_entity_id": JUN,
                       "primary_action": "魔物张开巨口咆哮，环形声波扫过整片广场"}}}
        self.assertEqual(hc.exchange_pair([shot]), [BEAST, JUN])

    def test_the_array_lands_on_the_creature(self):
        shot = {"shot_id": "S2", "prompt_spec": {
            "cast": [{"character_id": LY}, {"character_id": JUN}],
            "props": [{"prop_id": BEAST, "kind": "CREATURE"}],
            "action": {"subject_id": LY, "initiator_entity_id": LY, "target_entity_id": BEAST,
                       "primary_action": "凌瑶右掌按进黑石地面，红色阵纹线朝魔物四周疾射出去"}}}
        self.assertEqual(hc.exchange_pair([shot]), [LY, BEAST])


if __name__ == "__main__":
    unittest.main()
