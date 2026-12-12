"""Interaction framing + props in the SCENE_CHUNK prompt (owner 2026-12-04, 焚骨宴 E01 follow-ups).

Rule (b): an action of one character on another (hit, push, grab, pour, throw, hand over, embrace ...) plays in a shot
that frames actor and target -- the adjacent line's shot when it already does, else a short action shot of its own.
Decided by the line's structure (who acts on whom / with what), not by a strike vocabulary.
Rule (a): every staged prop reaches the chunk prompt with its description and position (CONTINUITY_V1 passes through
the editorial manifest); an object no prop / set piece names is reported (advisory); the prompt states that no other
object appears.
"""
from __future__ import annotations

import copy
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for _p in (ROOT / "lines" / "nalu" / "runtime" / "tools", ROOT / "tools", ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import director_pass as dp  # noqa: E402
import screenplay_compile as spc  # noqa: E402

CAST_PROPS = {
    "episode": "E01", "dialogue_language": "zh",
    "cast": [{"id": "C-LIU", "name": "刘嬷嬷"}, {"id": "C-CX", "name": "春杏"}, {"id": "C-ZL", "name": "赵六"},
             {"id": "C-QY", "name": "秋雁"}, {"id": "C-AS", "name": "阿拾"}, {"id": "C-SY", "name": "沈砚"}],
    "props": [{"id": "P-STAFF", "name": "木杖", "owner": "C-ZL", "hand": "双手", "description": "齐眉高的硬木杖"},
              {"id": "P-PEN", "name": "洗衣盆", "owner": "C-AS", "hand": "右手", "description": "半人高的粗陶盆"},
              {"id": "P-LETTER", "name": "信", "owner": "C-SY", "hand": "右手", "description": "一封火漆封口的信"}],
    "locations": [{"id": "LOC-YARD", "name": "清雅院前院", "description": "青砖铺地的前院，廊下摆着洗衣盆",
                   "time": "日", "light": "斜阳", "weather": "晴", "ambience": "风声"}],
}
HEAD = ["# E01", "", "## S01 清雅院前院 · 日 · 斜阳",
        "@站位 刘嬷嬷=院心偏北 | 春杏=跪在青砖地上 | 赵六=春杏右侧半步，双手握杖 | 阿拾=廊下洗衣盆后 | 秋雁=第二根廊柱后 | "
        "物=木杖@赵六.双手;洗衣盆@阿拾.右手"]
# 焚骨宴 E01 S01 as written: the staff's impact names neither the striker nor the victim
STRIKE = HEAD + [
    "刘嬷嬷（抬手，对赵六，淡）：打。今儿谁开口说情，就跟她一块儿躺着。",
    "木杖落下，一声闷响。血溅到洗衣盆边沿。一圈下人齐齐把头低下去。",
    "@接 应=回应那一个打字 | 入=杖还在半空往下砸 | 出=杖头压在青砖上 | 物=木杖@赵六.双手",
    "[阿拾 反应：指头在盆沿上一根根扣紧]",
    "秋雁（低着头，对身旁丫鬟，几不可闻）：眼都收回来，谁看了谁沾晦气。",
    ""]


def compile_md(lines: list[str]) -> dict:
    return spc.compile_screenplay(spc.parse("\n".join(lines)), copy.deepcopy(CAST_PROPS), {}, {}, episode="E01",
                                  en_fallback=True, brief={"target_seconds": 10.0})


def shot_rows(out: dict) -> list[tuple[str, list[str], str]]:
    return [(s["shot_id"], [r["character_id"] for r in s["prompt_spec"]["cast"]], s["prompt_spec"].get("dialogue") or "")
            for s in out["contract"]["shots"]]


class ParticipantsTest(unittest.TestCase):
    def setUp(self):
        self.cast = spc.Cast(CAST_PROPS["cast"])
        self.scene = spc.parse("\n".join(HEAD + [""]))["scenes"][0]
        self.owners = {"木杖": "C-ZL", "洗衣盆": "C-AS", "信": "C-SY"}

    def who(self, text: str) -> list[str]:
        return spc.interaction_participants(text, self.scene, self.cast, self.owners)

    def test_structure_decides(self):
        self.assertEqual(self.who("沈砚把信递给阿拾。"), ["C-SY", "C-AS"])          # handover, both named
        # the letter's holder is the target when he is in the scene; a CAST_PROPS owner who is not (never staged,
        # never named in it) is never pulled in through his prop (PROP_ALIAS_TOKEN_V1, 焚骨宴 E10-S03-04)
        self.assertEqual(self.who("阿拾伸手接过信。"), [])
        staged = spc.parse("\n".join([HEAD[0], HEAD[1], HEAD[2], HEAD[3] + " | 沈砚=廊下", ""]))["scenes"][0]
        self.assertEqual(spc.interaction_participants("阿拾伸手接过信。", staged, self.cast, self.owners),
                         ["C-AS", "C-SY"])
        self.assertEqual(self.who("刘嬷嬷抬手一巴掌扇在春杏脸上。"), ["C-LIU", "C-CX"])  # slap, both named
        self.assertEqual(self.who("春杏被刘嬷嬷推倒在地。"), ["C-LIU", "C-CX"])        # 被: the patient is the target
        self.assertEqual(self.who("木杖落下，一声闷响。"), ["C-ZL", "C-CX"])         # held object across space
        self.assertEqual(self.who("秋雁抱紧针线篓，阿拾扣紧洗衣盆沿。"), [])          # two separate actions
        self.assertEqual(self.who("赵六握着木杖站着。"), [])                         # nobody acted on
        self.assertEqual(self.who("刘嬷嬷转身走向院门。"), [])


class FramingTest(unittest.TestCase):
    def test_unframed_impact_gets_its_own_short_shot(self):
        out = compile_md(STRIKE)
        rows = shot_rows(out)
        self.assertEqual(len(rows), 3)
        sid, cast, dialogue = rows[1]
        self.assertEqual(dialogue, "")
        self.assertEqual(cast[:2], ["C-ZL", "C-CX"])
        shot = out["contract"]["shots"][1]
        self.assertEqual(shot["target_seconds"], spc.INTERACTION_SHOT_SECONDS)
        self.assertEqual(shot["prompt_spec"]["action"]["interaction"],
                         {"actor_id": "C-ZL", "target_id": "C-CX", "own_shot": True})
        self.assertEqual(shot["entry_state"], "动作进行中：杖还在半空往下砸")   # its own @接 flow, not the line's
        # the reaction under it still leads into the next line
        self.assertIn("C-AS", rows[2][1])
        self.assertEqual(out["report"]["interactions"][0]["shot_id"], sid)

    def test_framed_handover_reuses_the_line(self):
        out = compile_md(HEAD + ["沈砚（对阿拾）：拿着。", "沈砚把信递给阿拾。", "阿拾（对沈砚）：这是什么？", ""])
        rows = shot_rows(out)
        self.assertEqual(len(rows), 2)  # no extra shot: the next line already frames both
        self.assertTrue(any("信" in (s["prompt_spec"]["action"]["primary_action"] or "")
                            for s in out["contract"]["shots"]))

    def test_slap_into_a_third_persons_line_is_still_framed(self):
        out = compile_md(HEAD + ["刘嬷嬷一巴掌扇在春杏脸上。", "秋雁（对身旁丫鬟）：别看。", ""])
        shot = out["contract"]["shots"][0]
        cast = [r["character_id"] for r in shot["prompt_spec"]["cast"]]
        self.assertTrue({"C-LIU", "C-CX"} <= set(cast))

    def test_director_keeps_the_action_shot_medium(self):
        out = compile_md(STRIKE)
        shot = out["contract"]["shots"][1]
        self.assertEqual(dp._grammar_options(shot), [])

    def test_unregistered_object_is_reported(self):
        out = compile_md(HEAD + ["赵六把血水泼进白瓷盆里。", "刘嬷嬷（对赵六）：倒了。", ""])
        objects = [r["object"] for r in out["report"]["objects_unregistered"]]
        self.assertIn("白瓷盆", objects)
        known = compile_md(STRIKE)
        self.assertEqual(known["report"]["objects_unregistered"], [])


class EditorialContinuityTest(unittest.TestCase):
    def test_build_editorial_passes_continuity(self):
        src = (ROOT / "lines" / "nalu" / "runtime" / "tools" / "build_nalu_preproduction.py").read_text("utf-8")
        self.assertIn('**({"continuity": {k: copy.deepcopy(v) for k, v in spec["continuity"].items() if k != "present"}}',
                      src)

    def test_room_presence_stays_inert_on_editorial_specs(self):
        import h3_scene_chunk as hsc
        shots = [{"shot_id": "E01-S01-01", "prompt_spec": {
            "cast": [{"character_id": "C-A", "character": "阿拾"}],
            "continuity": {"people": {"C-A": {"where_en": "by the basin"}}}}}]
        self.assertEqual(hsc.inject_room_presence(shots), [])


if __name__ == "__main__":
    unittest.main()
