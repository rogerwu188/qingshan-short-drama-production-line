"""SPELL_BLADE_KINDS_V1 (Mac night run 2026-12-09, owner: 「看看是否能应用到枪战之外的另外两类画面」).

The movement-exchange mode (MOVEMENT_EXCHANGE_V1) and the action kinds (ACTION_KINDS_V1) were tuned on a gunfight
(L03) and a sword duel (L02).  The xianxia line (L01) fights with spells, formations and a giant beast: its
paragraphs never split into beats (no spell verb was a fight move) and every spell got one generic "energy"
sentence.  Real texts: L01 source ch.41 (the gate-beast fight, 原著第41章) and the L01 E01 compiled shots.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
for _p in (_ROOT / "lines" / "nalu" / "runtime" / "tools", _ROOT / "tools", _ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import action_beats as ab  # noqa: E402
import action_kinds as ak  # noqa: E402
from tools import h3_scene_chunk as hc  # noqa: E402

# L01 source 第3章（原著第41章）
TORNADO = "魔物仰天长啸，一个旋转摆尾，周围顿时阵阵狂风，飞沙走石迷人眼。"
ROAR = "魔物一个咆哮，声波的力朝着他们冲击过去。只见三个男人瞬间弹飞，身子重重的砸在了地上。"
DEFENCE = "在他们的脚下都闪着一个蓝色古老花纹的光圈。"
HEXAGRAM = "凌瑶布下了一个六芒星的控制阵法，短时间的将魔物控制在了六芒星之内。"
# L01 E01 compiled shots
QI_LANDING = "凌瑶的红衣落在商余烬身前，脚一落地，气浪贴着地面炸开，把碎石与尘土径直掀向画外"
TRANSFORM = ("商余烬双膝弯曲，身体继续下沉，化成一条黑色的小蛟龙。玄衣塌在碎石上，衣料鼓了一下，塌成一小团；"
             "地上趴着一条黑色的小蛟龙，四只爪摊开，一动不动。")
# L02 sword duel (E02 / E03)
SWORD = "陆惊野自阶上劈下，剑锋砍在扇骨上，火星四溅。"


class SpellKinds(unittest.TestCase):
    def test_each_spell_has_its_own_kind(self) -> None:
        self.assertEqual(ak.classify(TORNADO, fight=True)[:2], ["beast", "shockwave"])
        self.assertEqual(ak.classify(ROAR, fight=True), ["shockwave", "fall"])
        self.assertEqual(ak.classify(DEFENCE, fight=True), ["barrier"])
        self.assertEqual(ak.classify(HEXAGRAM, fight=True)[0], "array")
        self.assertEqual(ak.classify(QI_LANDING), ["shockwave"])
        self.assertIn("transform", ak.classify(TRANSFORM))
        self.assertEqual(ak.classify("Her palm flares and a bolt of blue energy blast hits his chest"), ["energy"])

    def test_spell_kinds_are_impacts_with_vocab_and_pose(self) -> None:
        for kind in ("array", "barrier", "shockwave", "energy", "beast"):
            self.assertIn(kind, ak.IMPACT_KINDS)
        for kind in ak.KINDS:
            self.assertIn(kind, ak.VOCAB_EN)
            self.assertIn(kind, ak.POSE_ZH)
        self.assertIn("origin", ak.VOCAB_EN["energy"])
        self.assertIn("travels a visible path", ak.VOCAB_EN["energy"])
        self.assertIn("clamps the target", ak.VOCAB_EN["array"])

    def test_no_spell_kind_for_still_words(self) -> None:
        self.assertEqual(ak.classify("她抬头看着天上的光"), [])
        self.assertEqual(ak.classify("Gunnar 低头看手机，看完把手机砸在地上。"), [])

    def test_blade_unchanged(self) -> None:
        self.assertEqual(ak.classify(SWORD, fight=True), ["blade"])


class SpellBeats(unittest.TestCase):
    def test_spell_paragraph_splits(self) -> None:
        beats = ab.split_beats(TORNADO + ROAR, ["魔物"])
        self.assertGreaterEqual(len(beats), 2)
        self.assertTrue(all(ab.is_combat(b) for b in beats[:2]))
        self.assertTrue(ab.is_combat(HEXAGRAM))

    def test_transformation_plays_in_stages(self) -> None:
        self.assertGreaterEqual(len(ab.split_beats(TRANSFORM, ["商余烬"])), 2)

    def test_xianxia_brief_is_an_action_brief(self) -> None:
        self.assertTrue(ab.action_heavy({"style": "仙侠斗法：法术、阵法与巨兽之战"}))
        self.assertTrue(ab.action_heavy({"style": "spell combat"}))


class SpellExchangeWords(unittest.TestCase):
    def test_consequence_per_spell_kind(self) -> None:
        self.assertIn("clamps the target in place", hc.kind_consequence("array", HEXAGRAM))
        self.assertIn("lifts everyone it reaches", hc.kind_consequence("shockwave", ROAR))
        self.assertIn("crosses the gap", hc.kind_consequence("energy", ""))
        self.assertIn("thrown clear", hc.kind_consequence("beast", TORNADO))

    def test_sound_follows_the_kind(self) -> None:
        self.assertEqual(hc.exchange_sound(["firearm"]), hc.EXCHANGE_SOUND)
        self.assertIn("roar", hc.exchange_sound(["beast", "shockwave"]))
        self.assertIn("hum", hc.exchange_sound(["array"]))
        self.assertIn("steel", hc.exchange_sound(["blade"]))
        for kinds in (["beast"], ["array"], ["blade"]):
            self.assertIn("no music, no speech", hc.exchange_sound(kinds))


if __name__ == "__main__":
    unittest.main()
