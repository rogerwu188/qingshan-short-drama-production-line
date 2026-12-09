"""CREATURE_ROLE_V1 / group + pronoun binding (Mac test line L01 E02, 2026-12-09, the 禁地魔物战 spell clip).

The compiled contract framed the wrong people: shots whose subject is the gate monster or a group
(「魔物…三人被逼得连退」「三人被掀飞」「六条红线…合成六芒星」) inherited the scene's first @站位 row, 白桃帝姬 --
who had already fled -- while the three disciples and 凌瑶 were missing; 「凌瑶右掌按进黑石地面，红色阵纹线从她掌下」
compiled to 「从白桃帝姬掌下」; and every shot targeted its own actor (the monster was never a counterpart).
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for p in (ROOT / "lines" / "nalu" / "runtime" / "tools", ROOT / "tools", ROOT):
    sys.path.insert(0, str(p))

import continuity_plan as cp  # noqa: E402
import screenplay_compile as spc  # noqa: E402

FIXTURE = Path(__file__).parent / "fixtures" / "screenplay_creature_l01" / "E02_S01_SCREENPLAY.md"
LY, BT, JUN, MO, YUN = ("CHAR-LINGYAO", "CHAR-BAITAODIJI", "CHAR-JUNLILCHEN", "CHAR-MOHANYUAN",
                        "CHAR-YUNJINHENG")
BEAST = "PROP-JINDI-SHOUMENSHOU"


def _person(cid: str, name: str, gender: str) -> dict:
    return {"id": cid, "name": name, "english_name": name, "gender": gender}


CAST_PROPS = {
    "episode": "E02", "dialogue_language": "zh",
    "cast": [_person(LY, "凌瑶", "女"), _person(BT, "白桃帝姬", "女"), _person(JUN, "君离尘", "男"),
             _person(MO, "墨寒渊", "男"), _person(YUN, "云锦恒", "男")],
    "props": [{"id": "PROP-BAITAO-SWORD", "name": "白桃佩剑", "owner": BT, "hand": "右手",
               "description": "天界长剑", "description_en": "a celestial longsword"},
              {"id": BEAST, "name": "禁地守门魔物", "aliases": ["魔物", "守门魔物", "巨兽"], "owner": "",
               "hand": "门楼前", "kind": "CREATURE", "description": "三层楼高的四足巨兽",
               "description_en": "a three-storey quadruped beast",
               "creature_card": {"locomotion": "quadruped", "eye_color": "amber"}}],
    "locations": [{"id": "LOC-JINDI-GATE", "name": "禁地封印门前", "description": "黑石广场",
                   "description_en": "a black-stone plaza"}],
}


def _compile() -> dict:
    out = spc.compile_screenplay(spc.parse(FIXTURE.read_text(encoding="utf-8")), CAST_PROPS, {}, {},
                                 episode="E02", translations=None, en_fallback=True)
    return {s["shot_id"]: s for s in out["contract"]["shots"]}


def _cast(shot: dict) -> list[str]:
    return [r["character_id"] for r in shot["prompt_spec"].get("cast") or []]


def _by_text(shots: dict, needle: str) -> dict:
    return next(s for s in shots.values() if needle in s["prompt_spec"]["action"].get("primary_action", ""))


class PronounAntecedent(unittest.TestCase):
    def test_nearest_named_before_in_sentence(self) -> None:
        cast = spc.Cast(CAST_PROPS["cast"])
        text = "一道红衣落下；凌瑶右掌按进黑石地面，红色阵纹线从她掌下疾射出去。"
        self.assertIn("从凌瑶掌下", spc.resolve_pronouns(text, [BT, JUN, MO, YUN], cast))

    def test_no_antecedent_keeps_scene_rule(self) -> None:
        cast = spc.Cast(CAST_PROPS["cast"])
        # no woman named before 她 in its sentence: the scene's one woman (old behaviour)
        self.assertEqual(spc.resolve_pronouns("君离尘一剑刺向她。", [JUN, BT], cast), "君离尘一剑刺向白桃帝姬。")

    def test_never_reaches_across_a_sentence(self) -> None:
        cast = spc.Cast(CAST_PROPS["cast"])
        self.assertEqual(spc.resolve_pronouns_by_antecedent("凌瑶站定。她抬手。", cast), "凌瑶站定。她抬手。")


class GroupMembers(unittest.TestCase):
    def test_count_takes_most_recent(self) -> None:
        recency = {BT: 3, JUN: 6, MO: 7, YUN: 8}
        self.assertEqual(spc.group_members("三人被掀飞", [BT, JUN, MO, YUN], recency), [JUN, MO, YUN])

    def test_no_group_noun(self) -> None:
        self.assertEqual(spc.group_members("三个蓝色光圈亮起", [JUN, MO], {}), [])

    def test_crowd_is_everyone(self) -> None:
        self.assertEqual(spc.group_members("众人后退", [JUN, MO], {}), [JUN, MO])


class ActionExit(unittest.TestCase):
    def test_fled_character_leaves(self) -> None:
        shots = [{"kind": "silent", "actions": [{"subject": BT, "text": "白桃帝姬抱着右肩往广场左侧外跑"}]},
                 {"kind": "silent", "actions": [{"subject": JUN, "text": "君离尘把剑尖点进地面"}]}]
        timeline = cp.presence_timeline(shots, lambda label: "", None,
                                        lambda a: bool(spc.EXIT_ACTION.search(a["text"])))
        self.assertNotIn(BT, cp.gone_ids(timeline[0]))
        self.assertIn(BT, cp.gone_ids(timeline[1]))

    def test_own_later_move_returns(self) -> None:
        shots = [{"kind": "silent", "actions": [{"subject": BT, "text": "白桃帝姬独自逃走"}]},
                 {"kind": "silent", "actions": [{"subject": JUN, "text": "君离尘站定"}]},
                 {"kind": "silent", "actions": [{"subject": BT, "text": "白桃帝姬回身拔剑"}]}]
        timeline = cp.presence_timeline(shots, lambda label: "", None,
                                        lambda a: bool(spc.EXIT_ACTION.search(a["text"])))
        self.assertIn(BT, cp.gone_ids(timeline[1]))
        self.assertNotIn(BT, cp.gone_ids(timeline[2]))  # her own move frames her again

    def test_without_callback_unchanged(self) -> None:
        shots = [{"kind": "silent", "actions": [{"subject": BT, "text": "白桃帝姬独自逃走"}]},
                 {"kind": "silent", "actions": [{"subject": JUN, "text": "君离尘站定"}]}]
        self.assertEqual(cp.presence_timeline(shots, lambda label: ""), [{}, {}])


class L01SpellClipBinding(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.shots = _compile()

    def test_group_shots_frame_the_three_disciples_not_the_fled_princess(self) -> None:
        for needle in ("尾风卷起一道龙卷风", "环形声波"):
            shot = _by_text(self.shots, needle)
            self.assertEqual(sorted(_cast(shot)), sorted([JUN, MO, YUN]), needle)

    def test_creature_is_the_actor_of_its_own_move(self) -> None:
        shot = _by_text(self.shots, "环形声波")
        role = shot["prompt_spec"]["role_semantic_disambiguation"]
        action = shot["prompt_spec"]["action"]
        self.assertEqual(role["primary_actor_kind"], "PROP")
        self.assertEqual(role["primary_actor_entity_id"], BEAST)
        self.assertEqual(action["initiator_entity_id"], BEAST)
        self.assertIn(action["target_entity_id"], {JUN, MO, YUN})
        self.assertEqual(action["interaction_mode"], "CONTACT")
        tail = _by_text(self.shots, "尾端的骨锤横扫")
        self.assertEqual(tail["prompt_spec"]["action"]["initiator_entity_id"], BEAST)
        self.assertEqual(tail["prompt_spec"]["action"]["target_entity_id"], BT)

    def test_creature_is_the_target_of_a_move_on_it(self) -> None:
        for needle in ("剑尖压进魔物右前腿", "鞭梢横抽在魔物左前腿", "红色阵纹线从", "六芒星六个角"):
            action = _by_text(self.shots, needle)["prompt_spec"]["action"]
            self.assertEqual(action["target_entity_id"], BEAST, needle)
            self.assertNotEqual(action["initiator_entity_id"], BEAST, needle)

    def test_pronoun_in_the_array_shot_is_lingyao(self) -> None:
        shot = _by_text(self.shots, "红色阵纹线从")
        self.assertIn("从凌瑶掌下", shot["prompt_spec"]["action"]["primary_action"])
        self.assertNotIn(BT, _cast(shot))

    def test_array_follow_up_keeps_the_caster(self) -> None:
        for needle in ("合成一个六芒星", "六芒星六个角"):
            self.assertEqual(_cast(_by_text(self.shots, needle)), [LY], needle)


if __name__ == "__main__":
    unittest.main()


class CreatureCounterpartCoverage(unittest.TestCase):
    """A blow that lands on a registered creature (or the person a creature hits) in frame needs no reaction shot,
    and a person touching a creature is a touch of the scene."""

    def test_reaction_coverage_counts_creature_contact(self) -> None:
        import director_pass as dp  # noqa: PLC0415
        shots = _compile()
        contract = {"shots": list(shots.values())}
        cov = dp.reaction_coverage(contract)
        for needle in ("剑尖压进魔物右前腿", "尾端的骨锤横扫", "鞭梢横抽在魔物左前腿", "环形声波"):
            sid = _by_text(shots, needle)["shot_id"]
            self.assertNotIn(sid, cov["uncovered"], needle)

    def test_touch_with_creature(self) -> None:
        import screenplay_checks as sc  # noqa: PLC0415
        out = spc.compile_screenplay(spc.parse(FIXTURE.read_text(encoding="utf-8")), CAST_PROPS, {}, {},
                                     episode="E02", translations=None, en_fallback=True)
        taste, _advisory, _metrics = sc.detail_checks(out["contract"])
        self.assertFalse([t for t in taste if t.startswith("NO_TOUCH_IN_TWO_PERSON_SCENE")])


class PronounOwnClause(unittest.TestCase):
    def test_names_in_own_clause_are_not_the_antecedent(self) -> None:
        cast = spc.Cast([_person("A", "商余烬", "男"), _person("B", "龙夜澈", "男"), _person("C", "冥帝", "男")])
        text = "商余烬走进殿门，龙夜澈、冥帝一左一右跟在他身后。"
        self.assertEqual(spc.resolve_pronouns_by_antecedent(text, cast), "商余烬走进殿门，龙夜澈、冥帝一左一右跟在商余烬身后。")
