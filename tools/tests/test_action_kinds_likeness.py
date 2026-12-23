"""ACTION_KINDS_V1 + LIKENESS_GUARD_V1 (Mac test line L03 E01, owner review 2026-12-08: 「动作戏完全没有动作的感觉」, and
the gang member "Loki" came out resembling the actor of the Marvel role).

Real data: the L03 E01 screenplay lines (``E01_SCREENPLAY.md`` S03: Loki's shot, the thrown knife, Santos pinning
Diego, Graziana's knife on the paper, Alessandro's dying grip) and an L01 energy beat (S01: 气浪贴着地面炸开).
Before: no kind words at all -- 2 of 16 H3 prompts mentioned an injury, no fall was described, and Loki's identity
prompt carried the bare name.
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for p in (ROOT / "lines" / "nalu" / "runtime" / "tools", ROOT / "tools", ROOT):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import action_kinds as ak  # noqa: E402
import likeness_guard as lg  # noqa: E402
from tools import h3_scene_chunk as hc  # noqa: E402

# L03 E01 S03 (action line + 做 + 听 of each shot), verbatim
LOKI = ("Loki 把枪口从桌面挪到 Alessandro 身上，抬平。", "枪口压低、对准、扣下去", "Alessandro 往后撞在墙上，手按住肋下")
GRAZ_SHOT = ("Graziana 起身时从小腿枪套里抽出枪，枪口对着 Loki 的胸口。", "手臂伸直，扣下去，然后才看他的脸",
             "Loki 往后倒在墙边，手从枪上松开")
KNIFE_THROW = ("Cousin 推开椅子起身往门口走；Graziana 的右手从桌面拔出飞刀，手腕一抖，刀在冷白灯下翻了一圈。",
               "手腕一抖，刀出去，手臂没收回来", "刀插进表亲的喉咙，他折在两张椅子之间")
PIN = "Santos 的手扣住 Diego 的胳膊，一把把 Diego 按回椅子上。"
KNIFE_PAPER = "Graziana 把股权文件摊平在桌上，右手从腰后抽出飞刀，一刀穿纸钉进桌面。"
DYING_GRIP = "Alessandro 的手在血里找到她的手腕，手指扣住。"
GUN_IDLE = "Gunnar 低头看手机，枪还举在手里，看完把手机砸在地上。"
GUN_TOSS = "Crusher 用肩膀推开门，拎着帆布袋进来，把一把枪抛给画外的 Gunnar、一把抛给 Loki，两人沿墙散开。"
# L01 E01 S01 (energy)
QI_WAVE = "凌瑶的红衣落在商余烬身前，脚一落地，气浪贴着地面炸开，把碎石与尘土径直掀向画外"


class ClassifyTest(unittest.TestCase):
    def test_l03_beats_get_their_kind(self) -> None:
        self.assertEqual(ak.classify(*LOKI), ["firearm", "fall"])
        self.assertEqual(ak.classify(*GRAZ_SHOT), ["firearm", "fall"])
        self.assertEqual(ak.classify(*KNIFE_THROW), ["thrown", "fall"])  # a thrown knife is not blade work
        self.assertEqual(ak.classify(PIN), ["hand"])
        self.assertEqual(ak.classify(KNIFE_PAPER), ["blade"])
        self.assertTrue(ak.has_hit(*LOKI) and ak.has_hit(*KNIFE_THROW))
        self.assertFalse(ak.has_hit(KNIFE_PAPER))  # the knife goes into the table, not a body

    def test_l01_energy_beat(self) -> None:
        self.assertEqual(ak.classify(QI_WAVE), ["shockwave"])  # SPELL_BLADE_KINDS_V1: a ground burst radiates

    def test_no_kind_without_the_move(self) -> None:
        self.assertEqual(ak.classify(GUN_IDLE), [])  # a gun held while reading a phone is no gun action
        self.assertEqual(ak.classify(GUN_TOSS), [])  # tossing guns to allies is a hand-over
        self.assertEqual(ak.classify(DYING_GRIP), [])  # a dying man's grip is no grapple ...
        self.assertEqual(ak.classify(DYING_GRIP, fight=True), ["hand"])  # ... inside a fight beat it is
        self.assertEqual(ak.classify("her hand drops back to her side and her gaze falls on him"), [])

    def test_english_only_text(self) -> None:
        self.assertEqual(ak.classify("He draws his pistol and fires twice; the guard staggers back into the wall."),
                         ["firearm", "fall"])
        self.assertEqual(ak.classify("She hurls the dagger across the hall."), ["thrown"])


class IntensityTest(unittest.TestCase):
    def test_series_json_dict_and_default(self) -> None:
        l03 = {"content_intensity": {"violence": "full — blood, wounds and kills shown on screen"}}
        self.assertEqual(ak.intensity(l03, environ={}), "full")
        self.assertEqual(ak.intensity({"project": {"content_intensity": "full"}}, environ={}), "full")
        self.assertEqual(ak.intensity({}, environ={}), "platform")
        self.assertEqual(ak.intensity(l03, environ={ak.ENV: "platform"}), "platform")

    def test_runtime_config(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "qingshan.json").write_text(json.dumps({"project": {"content_intensity": "full"}}))
            self.assertEqual(ak.intensity(environ={}, runtime_root=tmp), "full")

    def test_injury_follows_intensity(self) -> None:
        full = ak.shot_sentences(["firearm", "fall"], hit=True, level="full")
        plat = ak.shot_sentences(["firearm", "fall"], hit=True, level="platform")
        self.assertIn(ak.INJURY_EN["full"], full)
        self.assertIn(ak.INJURY_EN["platform"], plat)
        self.assertIn("muzzle flashes", full[0])
        self.assertIn("never a stiff", full[1])

    def test_each_kind_once_per_chunk(self) -> None:
        said: set[str] = set()
        first = ak.shot_sentences(["firearm", "fall"], hit=True, level="full", said=said)
        second = ak.shot_sentences(["firearm", "fall"], hit=True, level="full", said=said)
        self.assertEqual(len(first), 3)
        self.assertEqual(second, [])

    def test_refused_beat_is_softened(self) -> None:
        soft = ak.shot_sentences(["firearm", "fall"], hit=True, level="full", soft=True)
        self.assertIn(ak.SOFT_EN, soft)
        self.assertNotIn(ak.INJURY_EN["full"], soft)
        self.assertFalse(any("The fall" in s for s in soft))

    def test_keyframe_pose_is_a_wind_up(self) -> None:
        line = ak.keyframe_line(["firearm", "fall"], in_progress=False, hit=True, level="full")
        self.assertIn("持枪手臂", line)
        self.assertNotIn("笔直僵硬", line)  # a fall is the shot's result, not its first frame
        for word in ("持续", "保持", "连续"):  # build_keyframe_manifest.FORBIDDEN_EXTEND_WORDS
            self.assertNotIn(word, line)
        self.assertIn(ak.SOFT_ZH, ak.keyframe_line(["thrown"], in_progress=True, hit=True, level="full", soft=True))

    def test_refusal_log_round_trip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ak.record_refusals(tmp, shots=["E01-S03-18"], source="HOPSAPI_IMAGE_TASK_REJECTED")
            data = ak.record_refusals(tmp, shots=["E01-S03-18"])
            self.assertEqual(data["shots"]["E01-S03-18"]["count"], 2)
            self.assertIn("E01-S03-18", ak.load_refusals(tmp)["shots"])
        self.assertEqual(ak.load_refusals("/nonexistent"), {"shots": {}, "units": {}})

    def test_aftermath_result_shot(self) -> None:
        self.assertTrue(ak.is_aftermath("黑桌上反着亚历山德罗的血，她的刀立在冈纳大腿上，她的唇是红的"))
        self.assertFalse(ak.is_aftermath("迭戈跪在地毯上，她鞋跟下是压扁的耳环，她那杯酒还是满的"))


class ChunkTest(unittest.TestCase):
    def _spec(self, primary: str, listener: str = "", dialogue: str = "", beat: bool = False) -> dict:
        action = {"primary_action": primary, "listener_reaction": listener}
        if beat:
            action["action_beat"] = {"index": 1, "of": 1, "seconds": 2.5, "source": "writer"}
        return {"dialogue": dialogue, "action": action}

    def test_shot_rows_from_the_writers_words(self) -> None:
        said: set[str] = set()
        spec = self._spec(LOKI[0] + LOKI[1], LOKI[2], dialogue="Loki：The boyfriend bleeds like the rest of them.")
        rows = hc._action_kind_rows(spec, spec["action"], {}, "Loki raises the gun", LOKI[2], [], said, "full", False)
        self.assertEqual(len(rows), 3)
        self.assertIn("recoil", rows[0])
        dying = self._spec(DYING_GRIP, dialogue="Alessandro：Ti amo, cuore mio.")
        self.assertEqual(hc._action_kind_rows(dying, dying["action"], {}, "", "", [], set(), "full", False), [])

    def test_likeness_subject_clause(self) -> None:
        self.assertEqual(hc._likeness_risk("Loki"), lg.video_note())
        self.assertEqual(hc._likeness_risk("Graziana Nero"), "")
        cp = hc.ChunkPrompt(duration=6, look="", setting="a room", time_light="night", language="en")
        cp.subjects = [{"cid": "CHAR-LOKI", "label": "Loki", "picture": 2, "wardrobe": "a black leather jacket",
                        "original": lg.video_note()},
                       {"cid": "CHAR-G", "label": "Graziana Nero", "picture": 3, "wardrobe": ""}]
        text = cp.render()
        self.assertIn("<Subject 1> is Loki, an original character who looks like no real actor or public figure, "
                      "whose face", text)
        self.assertIn("<Subject 2> is Graziana Nero, whose face", text)


class LikenessTest(unittest.TestCase):
    def test_l03_cast(self) -> None:
        self.assertEqual([r["note"] for r in lg.check("Loki")], ["Marvel's Loki"])
        for name in ("Graziana Nero", "Gunnar", "Diego Herrera", "Crusher", "Alessandro Bruciere", "Javier Santos",
                     "Alonzo Gianni", "Luca Bianco", "Raul", "Rider", "凌瑶", "商余烬", "Thorsten"):
            self.assertEqual(lg.check(name), [], name)

    def test_celebrity_and_lookalike_description(self) -> None:
        self.assertEqual(lg.check("Jack", description="长得像彭于晏的年轻人")[0]["kind"], "CELEBRITY")
        self.assertEqual(lg.check("Mia", description="she looks like a movie star")[0]["kind"], "DESCRIPTION")
        self.assertEqual(lg.check("Mia", description="a young woman with a bob"), [])

    def test_guard_block_anchors_own_traits(self) -> None:
        block = lg.guard_block("Loki", "CHAR-LOKI", lg.check("Loki"), "瘦长脸、颧骨高、眼窝深、浅色胡茬、长发扎在脑后")
        self.assertIn("原创人物", block)
        self.assertIn("不得像任何真实演员", block)
        self.assertIn("瘦长脸", block)
        self.assertIn(lg.signature("CHAR-LOKI"), block)
        self.assertEqual(lg.guard_block("Gunnar", "CHAR-GUNNAR", [], "宽方脸"), "")

    def test_advisory_lists_locked_faces_only_as_advice(self) -> None:
        adv = lg.advisory([{"subject_id": "CHAR-LOKI", "name": "Loki"}, {"subject_id": "CHAR-G", "name": "Gunnar"}],
                          locked=["CHAR-LOKI"])
        self.assertEqual(adv["locked_at_risk"], ["Loki"])
        self.assertIn("owner decides", adv["advice"])


class ReferenceSheetOptOutTest(unittest.TestCase):
    """Mac line L03 E02 (2026-12-08): a reuse-only episode (owner: no new character images) still planned multi-view
    sheets for two locked faces; CAST_PROPS / the brief switch them off through the existing contract field."""

    def _compile(self, cast_extra: dict, brief: dict) -> dict:
        import character_reference_sheet as crs  # noqa: PLC0415
        from tools.tests import test_action_beats_prop_handover as l02  # noqa: PLC0415
        import screenplay_compile as spc  # noqa: PLC0415
        out = spc.compile_screenplay(spc.parse(l02.FIXTURE.read_text(encoding="utf-8")),
                                     {**l02.CAST_PROPS, **cast_extra}, {}, {}, episode="E01", translations=None,
                                     brief={**l02.BRIEF, **brief}, en_fallback=True)
        return {"contract": out["contract"], "active": crs.active(out["contract"], episode="E99")}

    def test_cast_props_and_brief_switch_sheets_off(self) -> None:
        self.assertEqual(self._compile({"character_reference_sheet": "NONE"}, {})["contract"]
                         ["character_reference_sheet"], "NONE")
        self.assertFalse(self._compile({"character_reference_sheet": "none"}, {})["active"])
        self.assertFalse(self._compile({}, {"character_reference_sheet": "OFF"})["active"])
        self.assertNotIn("character_reference_sheet", self._compile({}, {})["contract"])
        self.assertNotIn("character_reference_sheet",
                         self._compile({"character_reference_sheet": "maybe"}, {})["contract"])


class ChunkHoldsFollowActionTest(unittest.TestCase):
    """Mac line L03 E02 S5 (2026-12-08): "the door stays closed" while Crusher shoulders it open, and "Diego stays
    seated" while he springs up and rushes the door -- whole-chunk holds contradicting the authored beats."""

    def test_forced_door_is_an_opening(self) -> None:
        import continuity_plan as cpl  # noqa: PLC0415
        for text in ("Crusher 用左肩撞开会议室的门，门板拍到墙上又弹回来", "他一脚踹开房门", "门被撞开了", "他推开门"):
            self.assertTrue(cpl.DOOR_OPEN.search(text), text)
        self.assertFalse(cpl.DOOR_OPEN.search("他站在门口不动"))

    def test_rise_and_rush_is_a_move(self) -> None:
        spec = {"action": {"primary_action": "Diego 从椅子上弹起来往门口冲。", "subject_id": "CHAR-DIEGO"}}
        self.assertEqual(hc.shot_movers(spec, {"CHAR-DIEGO": "Diego"}), ["CHAR-DIEGO"])
        holds = hc.posture_holds(
            [{"continuity": {"state": {"start": {"people": {"CHAR-DIEGO": {"posture": "seated"}}}}}, **spec}],
            ["CHAR-DIEGO"], ["CHAR-DIEGO"], {"CHAR-DIEGO": "Diego Herrera"})
        self.assertEqual(holds, [])


class SplitBeatAntecedentTest(unittest.TestCase):
    """Mac line L03 E02 S5 (2026-12-08): the split beat 「他整个人被带得撞上墙」 (Alessandro, just shot) was bound to the
    paragraph's first name, Diego."""

    def test_lead_pronoun_is_the_previous_actor(self) -> None:
        import screenplay_compile as spc  # noqa: PLC0415
        cast = spc.Cast([{"id": "CHAR-A", "name": "Alessandro", "gender": "男"},
                           {"id": "CHAR-D", "name": "Diego", "gender": "男"},
                           {"id": "CHAR-G", "name": "Graziana", "gender": "女"}])
        self.assertEqual(spc.lead_pronoun_antecedent("他整个人被带得撞上墙。", "CHAR-A", cast), "Alessandro整个人被带得撞上墙。")
        self.assertEqual(spc.lead_pronoun_antecedent("她一手撑住桌沿。", "CHAR-A", cast), "她一手撑住桌沿。")
        self.assertEqual(spc.lead_pronoun_antecedent("他们冲进来。", "CHAR-A", cast), "他们冲进来。")
        self.assertEqual(spc.lead_pronoun_antecedent("他整个人倒下。", "", cast), "他整个人倒下。")
        cast2 = spc.Cast([{"id": "CHAR-S", "name": "Santos", "gender": "男"}, {"id": "CHAR-D", "name": "Diego", "gender": "男"},
                          {"id": "CHAR-C", "name": "Crusher", "gender": "男"}, {"id": "CHAR-R", "name": "Raul", "gender": "男"}])
        self.assertEqual(spc.lead_pronoun_antecedent("Santos 起身扣住他的左臂把他抡回来摔进椅子", "CHAR-D", cast2),
                         "Santos 起身扣住Diego的左臂把Diego抡回来摔进椅子")
        self.assertEqual(spc.lead_pronoun_antecedent("Raul 扣住 Crusher 的后颈把他往前推", "CHAR-D", cast2),
                         "Raul 扣住 Crusher 的后颈把他往前推")  # 他 is Crusher, named in the beat
        self.assertEqual(spc.lead_pronoun_antecedent("Santos 看着他", "CHAR-D", cast2), "Santos 看着他")  # no contact verb


if __name__ == "__main__":
    unittest.main()


class NoncombatHandBusinessTest(unittest.TestCase):
    """NONCOMBAT_HAND_BUSINESS_V1 (ROAN order E01, 2026-12-23): a bell slapped and keys pressed back into a hand are
    business, not close combat; the same verbs on a body, next to a grip or inside a fight beat still are."""

    BELL = "布拉姆从尼拉身侧越过去，伸手把她压在纸单上的手背拨到一边，一掌拍上服务铃，铃响了一声。"
    KEYS = "领班把钥匙串按回艾尔摊开的手掌，艾尔五指合上，把钥匙串攥进手里。"

    def test_object_business_is_no_kind(self) -> None:
        self.assertEqual(ak.classify(self.BELL), [])
        self.assertEqual(ak.classify(self.KEYS), [])
        self.assertEqual(ak.classify("开场林照一掌拍桌质问"), [])

    def test_a_body_a_grip_or_a_fight_keeps_hand(self) -> None:
        self.assertEqual(ak.classify("她一掌拍在他胸口，他退了两步"), ["hand"])
        self.assertEqual(ak.classify(PIN), ["hand"])
        self.assertEqual(ak.classify(self.BELL, fight=True), ["hand"])
