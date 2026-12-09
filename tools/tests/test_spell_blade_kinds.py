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
        # SPELL_TEMPLATE_FOLLOWS_TEXT_V1 (Mac line L01 E02): only the written stage, never the later ones
        self.assertIn("only this stage", ak.VOCAB_EN["array"])
        self.assertNotIn("clamps the target", ak.VOCAB_EN["array"])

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
        self.assertIn("no further", hc.kind_consequence("array", HEXAGRAM))
        self.assertNotIn("clamps", hc.kind_consequence("array", HEXAGRAM))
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


class KeyMomentInAction(unittest.TestCase):
    """KEY_IN_ACTION_V1: a @关键 under a silent fight beat is folded into the beat (L01 E02 S01-01: the sword
    snapping on the beast's scales got a 3 s POV insert + a 4 s reaction close-up in the first 10 s of the clip)."""

    def test_fold(self) -> None:
        import continuity_plan as cp  # noqa: PLC0415
        beat = {"kind": "silent", "line_no": 14, "tags": [], "key": {"who": "白桃帝姬", "seen": "半截断刃直插在黑石缝里",
                                                                      "reaction": "握剑柄的手抖了一下"},
                "actions": [{"kind": "action", "text": "白桃帝姬凌空扑下，剑尖压进魔物右前腿的鳞甲缝，剑身当场断成两截。"}]}
        nxt = {"kind": "silent", "line_no": 16, "tags": [],
               "actions": [{"kind": "action", "text": "魔物旋身甩尾，尾端的骨锤砸在白桃帝姬胸口。"}]}
        warnings: list[str] = []
        out = cp.ensure_key_moment([beat, nxt], {"num": "S01"}, lambda name: "CHAR-BAITAO", warnings)
        self.assertEqual(len(out), 2)  # no insert, no reaction close-up
        self.assertIn("半截断刃直插在黑石缝里", out[0]["actions"][-1]["text"])
        self.assertEqual(out[0]["key_moment"]["role"], "IN_ACTION")
        self.assertEqual(warnings, ["KEY_MOMENT_FOLDED_INTO_ACTION:S01"])

    def test_look_keeps_insert(self) -> None:
        import continuity_plan as cp  # noqa: PLC0415
        look = {"kind": "dialogue", "speaker": "阿拾", "line_no": 3, "tags": [],
                "key": {"who": "阿拾", "seen": "铜镜里是她自己的新脸", "reaction": "呼吸停了一拍"},
                "actions": []}
        warnings: list[str] = []
        out = cp.ensure_key_moment([look], {"num": "S01"}, lambda name: "CHAR-A", warnings)
        self.assertIn("KEY_MOMENT_INSERT_ADDED:S01", warnings)
        self.assertGreaterEqual(len(out), 2)


class L01E02Contract(unittest.TestCase):
    """Real L01 E02 compiled actions (engine 5ca0c2d contract, 2026-12-09)."""

    def test_kinds(self) -> None:
        c = lambda t: ak.classify(t, fight=True)  # noqa: E731
        self.assertEqual(c("白桃帝姬双手握着白桃佩剑从广场左侧凌空扑下，剑尖压进魔物右前腿的鳞甲缝——剑身当场断成两截"),
                         ["blade"])
        self.assertEqual(c("墨寒渊从左侧断碑旁甩出长鞭，缠着蓝光的鞭梢横抽在魔物左前腿上"), ["blade"])  # a lash, not a throw
        self.assertEqual(c("她甩出飞刀"), ["thrown"])
        self.assertEqual(c("云锦恒右手折扇展开横挥——三道青色风刃横着飞过半空，打在魔物头顶的黑角上"), ["energy"])
        self.assertEqual(c("君离尘把长剑剑尖点进黑石地面——蓝色古纹从剑尖分三路贴着地爬出去，三处同时亮成蓝色光圈")[0],
                         "array")  # the spell leads the blade it comes from
        self.assertEqual(c("六条红线在魔物脚下首尾相接，合成一个六芒星；整片阵纹同时亮起"), ["array"])
        self.assertTrue(ab.is_combat("六芒星六个角各冲起一道红色光柱，魔物四条腿被钉在地上"))


class FenceRepair(unittest.TestCase):
    """FENCE_REPAIR_V1 (Mac line L03 E03): the Opus OUTLINE's ```yaml fence came back unclosed and the compiler
    silently ignored the whole outline (no plot events, ENDING_NOT_OPEN)."""

    OUTLINE = "# E03 大纲\n\n```yaml\nplot_events:\n  - id: PE1\n    what: corridor ambush\nending: open\n"

    def test_parsers_read_an_unclosed_block(self) -> None:
        import craft_ledger as cl  # noqa: PLC0415
        import screenplay_compile as sc  # noqa: PLC0415
        self.assertEqual(sc.yaml_blocks_in_markdown(self.OUTLINE)["ending"], "open")
        self.assertEqual(cl.extract_yaml_blocks(self.OUTLINE)["plot_events"][0]["id"], "PE1")
        two = "```yaml\na: 1\n```\ntext\n```yaml\nb: 2\n```\n"
        self.assertEqual(cl.extract_yaml_blocks(two), {"a": 1, "b": 2})
        self.assertEqual(sc.yaml_blocks_in_markdown(two), {"a": 1})

    def test_writer_closes_the_fence(self) -> None:
        import opus_screenplay_writer as w  # noqa: PLC0415
        fixed, repaired = w.close_open_fences(self.OUTLINE)
        self.assertTrue(repaired)
        self.assertTrue(fixed.endswith("ending: open\n```\n"))
        self.assertEqual(w.close_open_fences(fixed), (fixed, False))


class SpellCamera(unittest.TestCase):
    """ACTION_COVERAGE_V1 for spells and beasts: origin and impact (and a creature six times human size) only fit a
    wide two-shot; each spell kind is followed along its own path."""

    def cam(self, kind: str) -> str:
        cov = {"pair": ["CHAR-A", "CHAR-B"], "ladder": hc.LADDER_EXCHANGE, "sides": {}}
        names = {"CHAR-A": "Ling Yao", "CHAR-B": "the beast"}
        return hc.coverage_camera(cov, lambda c: names.get(c, c), seconds=4, kind=kind, fires=False, armed=True,
                                  hit=True)

    def test_wide_for_spells_and_beasts(self) -> None:
        for kind in ("energy", "shockwave", "array", "beast"):
            self.assertIn("Wide two-shot, Ling Yao and the beast both in frame", self.cam(kind))
        self.assertIn("Medium-wide two-shot", self.cam("blade"))
        self.assertIn("Medium-wide two-shot", self.cam("firearm"))

    def test_move_follows_the_spell_path(self) -> None:
        self.assertIn("glowing lines", self.cam("array"))
        self.assertIn("blast ring sweeps outward", self.cam("shockwave"))
        self.assertIn("creature's full arc", self.cam("beast"))
        self.assertIn("blade's path", self.cam("blade"))


class L02BladeContact(unittest.TestCase):
    """Real L02 E02 / E03 duel shots (fan vs sword) that had no kind or the wrong one before."""

    def test_kinds(self) -> None:
        c = lambda t: ak.classify(t, fight=True)  # noqa: E731
        self.assertEqual(c("右手合拢的玉骨扇抵上陆惊野按在剑柄上的右腕；陆惊野腕骨一沉顶住扇骨"), ["blade"])
        self.assertEqual(c("陆惊野自阶上劈下。"), ["blade"])
        self.assertEqual(c("苏长今展开扇面架住剑刃。"), ["blade"])
        self.assertEqual(c("苏长今一脚蹬在陆惊野胸口，两人分开，苏长今后背撞上墙根红木柱"), ["hand", "fall"])
        self.assertEqual(c("苏长今扇柄一旋，银丝从扇骨里甩出缠住剑身往外扯"), ["blade"])  # a wrapping lash, not a throw
        self.assertEqual(c("她甩出飞刀"), ["thrown"])


class WornPropAndVerbs(unittest.TestCase):
    """Mac line L02 E04 (2026-12-09): a worn mask no shot names failed S1 (empty acquired shot id); 敲在 / 缠住 /
    绞得脱手 / 跃上 were not fight moves."""

    def test_unnamed_prop_is_acquired_in_its_owners_first_shot(self) -> None:
        import copy  # noqa: PLC0415
        from tools.tests import test_continuity_plan as tcp  # noqa: PLC0415
        import screenplay_compile as spc  # noqa: PLC0415
        cast_props = copy.deepcopy(tcp.CAST_PROPS)
        cast_props["props"].append({"id": "PROP-MASK", "name": "鬼面", "owner": "CHAR-C", "hand": "陈七.脸",
                                    "description": "银黑鬼面", "description_en": "a silver-black ghost mask"})
        out = spc.compile_screenplay(spc.parse(tcp.SCRIPT), cast_props, {}, {}, episode="E99", en_fallback=True)
        rows = [c for c in out["contract"]["props"]["reference_cards"] if c.get("entity_id") == "PROP-MASK"]
        acquired = [r["acquired"]["shot_id"] for r in rows]
        self.assertTrue(acquired and all(acquired), acquired)
        self.assertTrue(acquired[0].startswith("E99-S02"))  # 陈七 first appears in S02

    def test_combat_verbs(self) -> None:
        for text in ("扇骨敲在他腕上", "银丝缠住剑身", "剑被绞得脱手", "她跃上墙头"):
            self.assertTrue(ab.is_combat(text), text)


class ObjectKnockIsNoShockwave(unittest.TestCase):
    """Mac line L02 E04 VU-010: 「玉骨扇被震飞出苏长今的右手」 (a disarm) was classified shockwave + fall, and the prompt
    added "a ring of wind ... throwing them away" -- a shockwave needs a spell / roar / blast / beast source."""

    def test_kinds(self) -> None:
        c = lambda t: ak.classify(t, fight=True)  # noqa: E731
        self.assertEqual(c("陆惊野沉腕一绞，银丝崩断，玉骨扇被震飞出苏长今的右手，落在两人身后的石阶上。"), ["blade"])
        self.assertEqual(c(ROAR), ["shockwave", "fall"])
        self.assertEqual(c("他被震飞"), ["fall"])
        self.assertNotIn("shockwave", c("她一掌拍出，他被震退三步"))
        self.assertIn("shockwave", c("魔物一声咆哮，三人被震飞"))
