"""焚骨宴 E01 S5 CODE_BLOCKER (2026-12-04, box …0301): two systemic keyframe-prompt defects.

1. The fixed hard constraint forbade 「动作进行中的瞬间」 while CONTINUITY_V1 binds an action-match entry
   (「动作进行中：绣鞋已经在春杏后腰上碾着」) -- the prompt contradicted its own entry_state.
2. A listener's @演 听= reaction became the shot completion and was seeded as the SPEAKER's entity state,
   with the name doubled: 「CHAR-LIUMAMA=阿拾阿拾背对着门被她带得偏了半步，肩没塌。」
"""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "lines/nalu/runtime/tools"))
sys.path.insert(0, str(ROOT / "tools/tests"))

import build_keyframe_manifest as bkm  # noqa: E402
import screenplay_compile as spc  # noqa: E402

NAMES = {"CHAR-LIUMAMA": "刘嬷嬷", "CHAR-ASHI": "阿拾", "CHAR-SHENYAN": "沈砚"}
ROLE = {
    "primary_actor": "刘嬷嬷", "primary_actor_id": "CHAR-LIUMAMA", "primary_actor_kind": "CHARACTER",
    "dialogue_speaker": "刘嬷嬷", "dialogue_speaker_id": "CHAR-LIUMAMA",
    "dialogue_listener": "阿拾", "dialogue_listener_id": "CHAR-ASHI",
    "entity_states": {"CHAR-LIUMAMA": "阿拾阿拾背对着门被她带得偏了半步，肩没塌。",
                      "CHAR-ASHI": "阿拾在架子床旁",
                      "CHAR-SHENYAN": "保持已声明站位与出入画状态，闭口，不执行主动作，不接管其他实体动作"},
}
ENTRY = "动作进行中：门缝正被压窄"


class InProgressEntryConstraint(unittest.TestCase):
    def test_in_progress_entry_is_drawn_not_forbidden(self):
        line = bkm.hard_no_completion_line("动作进行中：绣鞋已经在春杏后腰上碾着")
        self.assertNotIn("动作进行中的瞬间，或", line)
        self.assertIn("只画 entry_state 所写的这一个动作进行中的瞬间", line)
        self.assertIn("不得画出本镜动作的结果态", line)
        self.assertIn("之后才成立的状态", line)
        self.assertIsNone(bkm.has_forbidden_word(line))

    def test_carried_action_entry_counts_as_in_progress(self):
        self.assertTrue(bkm.entry_is_in_progress("承上一拍动作：她的手还压在门上"))

    def test_static_entry_keeps_the_original_constraint(self):
        line = bkm.hard_no_completion_line("卧房里，刘嬷嬷、阿拾已在场")
        self.assertEqual(line, "不得画出本镜动作的结果态、动作进行中的瞬间，或任何在 entry_state 之后才成立的状态。")


class WrongOwnerEntityState(unittest.TestCase):
    def norm(self, role=ROLE, names=NAMES):
        return bkm.normalize_keyframe_role_semantics(
            role, shot_id="E01-S04-01", entry_state=ENTRY,
            visible_contract_ids=["CHAR-LIUMAMA", "CHAR-ASHI", "CHAR-SHENYAN"],
            completion_state="收在动作中：门缝合死，灯影落在榻前两步",
            primary_action="刘嬷嬷对阿拾说出「这灯灭一次，我扒你一层皮。」", entity_names=names)

    def test_state_naming_another_character_is_dropped(self):
        states = self.norm()["entity_states"]
        self.assertNotIn("阿拾", states["CHAR-LIUMAMA"])
        self.assertEqual(states["CHAR-LIUMAMA"], ENTRY)  # the primary actor carries the bound entry
        self.assertEqual(states["CHAR-ASHI"], "阿拾在架子床旁")
        self.assertNotIn("阿拾阿拾", bkm.role_semantic_prompt_block(self.norm()))

    def test_wrong_owner_non_actor_gets_standby(self):
        role = {**ROLE, "entity_states": {**ROLE["entity_states"], "CHAR-SHENYAN": "阿拾低头"}}
        self.assertEqual(self.norm(role)["entity_states"]["CHAR-SHENYAN"], bkm.WRONG_OWNER_STANDBY)

    def test_doubled_name_is_collapsed_for_the_owner(self):
        role = {**ROLE, "entity_states": {**ROLE["entity_states"], "CHAR-ASHI": "阿拾阿拾背对着门，肩没塌。"}}
        self.assertEqual(self.norm(role)["entity_states"]["CHAR-ASHI"], "阿拾背对着门，肩没塌。")

    def test_without_names_behaviour_is_unchanged(self):
        states = self.norm(names=None)["entity_states"]
        self.assertEqual(states["CHAR-LIUMAMA"], ROLE["entity_states"]["CHAR-LIUMAMA"])

    def test_a_listener_whose_state_was_the_completion_gets_standby_not_the_entry(self):
        # Mac line L01 E02 S01-15 (2026-12-09): the listener's 听= reaction was the completion; the leak repair gave
        # him the shot's entry 「承上一拍动作：魔物前腿已经跪进裂开的地面…」 -- the beast's state on a person
        done = "君离尘怔了一下，眼睛盯着那双眼没挪开"
        role = {"primary_actor": "凌瑶", "primary_actor_id": "CHAR-LINGYAO", "primary_actor_kind": "CHARACTER",
                "dialogue_speaker": "凌瑶", "dialogue_speaker_id": "CHAR-LINGYAO",
                "dialogue_listener": "君离尘", "dialogue_listener_id": "CHAR-JUNLILCHEN",
                "entity_states": {"CHAR-LINGYAO": "凌瑶在地面暗金封印纹路旁", "CHAR-JUNLILCHEN": done}}
        entry = "承上一拍动作：魔物前腿已经跪进裂开的地面，六道光柱压在它背上一起颤"
        states = bkm.normalize_keyframe_role_semantics(
            role, shot_id="E02-S01-15", entry_state=entry, visible_contract_ids=["CHAR-LINGYAO", "CHAR-JUNLILCHEN"],
            completion_state=done, primary_action="凌瑶对君离尘说出「不想死就滚！」",
            entity_names={"CHAR-LINGYAO": "凌瑶", "CHAR-JUNLILCHEN": "君离尘"})["entity_states"]
        self.assertEqual(states["CHAR-JUNLILCHEN"], bkm.WRONG_OWNER_STANDBY)
        self.assertEqual(states["CHAR-LINGYAO"], "凌瑶在地面暗金封印纹路旁")

    def test_names_come_from_the_shot_cast(self):
        spec = {"cast": [{"character": "刘嬷嬷", "character_id": "CHAR-LIUMAMA"}],
                "role_semantic_disambiguation": ROLE}
        names = bkm.keyframe_entity_names(spec, {"characters": [{"character_id": "CHAR-SHENYAN", "name": "沈砚"}]})
        self.assertEqual(names, NAMES)


class CompilerCompletionOwner(unittest.TestCase):
    def test_listener_reaction_belongs_to_the_listener(self):
        from test_e28_writer_performance import compile_lab, _read
        # drop 凌瑶's own action so the line's only authored state is the 听= note about 东阳
        md = _read("LAB_SCREENPLAY.md").replace("凌瑶右手把药碗往自己这边拉近，碗底贴着桌面。\n", "")
        shot = next(s for s in compile_lab(md)["contract"]["shots"] if s["shot_id"] == "LAB-S01-05")
        role = shot["prompt_spec"]["role_semantic_disambiguation"]
        self.assertEqual(role["dialogue_speaker_id"], "CHAR-LINGYAO")
        states = role["entity_states"]
        self.assertNotIn("东阳", states["CHAR-LINGYAO"])
        self.assertTrue(states["CHAR-DONGYANG"].startswith("东阳的手指停在桌沿上"))
        self.assertNotIn("东阳东阳", shot["completion_state"])

    def test_owner_helpers(self):
        cast = spc.Cast([{"id": "CHAR-ASHI", "name": "阿拾"}, {"id": "CHAR-LIUMAMA", "name": "刘嬷嬷"}])
        self.assertEqual(spc._owner_led(cast, "CHAR-ASHI", "阿拾背对着门"), "阿拾背对着门")
        self.assertEqual(spc._owner_led(cast, "CHAR-ASHI", "背对着门"), "阿拾背对着门")
        self.assertEqual(spc._state_owner(cast, "收在动作中：阿拾背对着门", "CHAR-LIUMAMA"), "CHAR-ASHI")
        self.assertEqual(spc._state_owner(cast, "她松开手", "CHAR-LIUMAMA"), "CHAR-LIUMAMA")
        # a 听= note filed under one listener but written about someone else keeps its real owner
        cast = spc.Cast([{"id": "CHAR-ZHAOLIU", "name": "赵六"}, {"id": "CHAR-LIUMAMA", "name": "刘嬷嬷"}])
        text = spc._owner_led(cast, "CHAR-ZHAOLIU", "刘嬷嬷低头看了她一眼")
        self.assertEqual(text, "刘嬷嬷低头看了她一眼")
        self.assertEqual(spc._state_owner(cast, text, "CHAR-ZHAOLIU"), "CHAR-LIUMAMA")


if __name__ == "__main__":
    unittest.main()
