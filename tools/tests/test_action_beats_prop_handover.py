"""ACTION_BEATS_V1 + PROP_HANDOVER_V1 (Mac test line L02 E01, owner review 2026-12-08: 「动作戏时长太少，道具连贯错误很多」).

Real L02 data: the S02 / S03 excerpt of the E01 screenplay (``fixtures/screenplay_action_l02``) and the trimmed E01
CAST_PROPS rows.  Before the fix:

* the core duel (S02 line 83: 掷弓、抽剑、踢刀、扇剑相撞、攥腕、甩开) compiled to ONE 2.5 s silent shot;
* ``物=佩剑@苏然.左手`` teleported 洛鸣's sword into 苏然's hand while he still held it, ``物=佩剑@陆惊野.右手`` then
  moved it to 陆惊野 (who drew his own); the bow he threw down stayed in his hand; the prompt called the sword "the
  narrow"; 匕首 and 痒痒粉 shared 苏然's right hand.
"""
from __future__ import annotations

import sys
import os
import unittest
from unittest import mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for p in (ROOT / "lines" / "nalu" / "runtime" / "tools", ROOT / "tools", ROOT):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import action_beats as ab  # noqa: E402
import continuity_plan as cp  # noqa: E402
import screenplay_compile as spc  # noqa: E402
from tools import h3_scene_chunk as hc  # noqa: E402

FIXTURE = Path(__file__).parent / "fixtures" / "screenplay_action_l02" / "E01_S02_S03_SCREENPLAY.md"
DUEL = ("陆惊野把弓往地上一掷，抽剑欺身；苏长今脚尖一挑，地上两把府兵的刀飞起来，一把被他剑梢挑开，一把落在她手里。"
        "扇子与剑在墙根撞出火星，两条人影快成一片，他一把攥住她持扇的手腕，被她就势一甩挣开，月光下只剩兵刃擦出的白亮与碎火。")

# the L02 E01 cast / props rows the excerpt needs (E01_CAST_PROPS.yaml, trimmed; English twins added)
CAST_PROPS = {
    "episode": "E01", "dialogue_language": "zh",
    "cast": [{"id": "CHAR-SUCHANGJIN", "name": "苏长今", "english_name": "Su Changjin", "gender": "女"},
             {"id": "CHAR-LUJINGYE", "name": "陆惊野", "english_name": "Lu Jingye", "gender": "男"},
             {"id": "CHAR-SURAN", "name": "苏然", "english_name": "Su Ran", "gender": "女"},
             {"id": "CHAR-LUOMING", "name": "洛鸣", "english_name": "Luo Ming", "gender": "男"},
             {"id": "CHAR-BEIMING-ASSASSIN", "name": "北冥刺客", "short_names": ["伤者"],
              "english_name": "Beiming Assassin", "gender": "男"}],
    "props": [
        {"id": "PROP-YUGUSHAN", "name": "玉骨扇", "aliases": ["扇子", "扇骨", "扇"], "owner": "CHAR-SUCHANGJIN",
         "hand": "右手", "description": "合拢的白玉骨折扇", "description_en": "a closed white jade folding fan"},
        {"id": "PROP-GUIMIAN", "name": "鬼面", "aliases": ["面具", "系结", "回结"], "owner": "CHAR-SUCHANGJIN",
         "hand": "脸", "description": "银黑色獠牙鬼面", "description_en": "a silver-black fanged demon mask"},
        {"id": "PROP-BISHOU", "name": "匕首", "owner": "CHAR-SURAN", "hand": "左手", "description": "鲨皮鞘短匕",
         "description_en": "a short sharkskin-sheathed dagger"},
        {"id": "PROP-YANGYANGFEN", "name": "痒痒粉", "aliases": ["纸包", "药粉"], "owner": "CHAR-SURAN",
         "hand": "右手", "description": "拇指大的纸包", "description_en": "a thumb-sized paper packet of white powder"},
        {"id": "PROP-CHANGONG", "name": "长弓", "owner": "CHAR-LUJINGYE", "hand": "左手", "description": "黑漆长弓",
         "description_en": "a black-lacquered longbow"},
        {"id": "PROP-HANBINGJIAN", "name": "寒冰箭", "aliases": ["箭", "箭矢"], "owner": "CHAR-LUJINGYE",
         "hand": "右手", "description": "箭头凝着薄冰的箭", "description_en": "an arrow with a film of ice on its head"},
        {"id": "PROP-PEIJIAN-LUOMING", "name": "佩剑", "aliases": ["剑"], "owner": "CHAR-LUOMING", "hand": "右手",
         "description": "窄身直剑", "description_en": "A narrow, straight sword with a dark black scabbard"},
        {"id": "PROP-SHIZI", "name": "石子", "owner": "NONE", "hand": "无", "description": "拇指大的青石子",
         "description_en": "a thumb-sized blue stone"}],
    "locations": [{"id": "LOC-YIGUAN-WEST-WALL", "name": "驿馆西墙突围口", "description": "驿馆西侧院子的墙根",
                   "description_en": "the foot of the relay station's west wall"},
                  {"id": "LOC-YIGUAN-STEPS", "name": "驿馆正院石阶下", "description": "正院石阶下",
                   "description_en": "below the main courtyard steps"}],
}
BRIEF = {"style": "古装武打（鬼面獠牙对决战神、剑挑面具），写实武侠电影质感，竖屏 9:16", "target_seconds": 110}
LU, SU, SURAN, LUO = "CHAR-LUJINGYE", "CHAR-SUCHANGJIN", "CHAR-SURAN", "CHAR-LUOMING"


def compile_(script: str, brief: dict | None = None) -> dict:
    return spc.compile_screenplay(spc.parse(script), CAST_PROPS, {}, {}, episode="E01", translations=None,
                                  brief=brief if brief is not None else BRIEF, en_fallback=True)


def beat_shots(out: dict) -> list[dict]:
    return [s for s in out["contract"]["shots"] if (s["prompt_spec"].get("action") or {}).get("action_beat")]


class FightBeats(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.out = compile_(FIXTURE.read_text(encoding="utf-8"))
        cls.shots = {s["shot_id"]: s for s in cls.out["contract"]["shots"]}

    def test_split_rule(self) -> None:
        beats = ab.split_beats(DUEL, ["陆惊野", "苏长今"])
        self.assertEqual(len(beats), 4)
        self.assertTrue(beats[0].startswith("陆惊野把弓"))
        self.assertTrue(beats[3].startswith("他一把攥住"))
        self.assertEqual([ab.beat_seconds(b) for b in beats], [2.0, 3.0, 2.0, 2.5])
        # one move, or a paragraph that is no fight, stays one shot
        self.assertEqual(len(ab.split_beats("苏长今把扇子收回胸前，抬起左手在脑后按了一下那根系结。", ["苏长今"])), 1)

    def test_duel_is_four_beat_shots_with_their_own_time(self) -> None:
        duel = [s for s in beat_shots(self.out) if s["prompt_spec"]["action"]["action_beat"].get("line_no") == 48]
        self.assertEqual([s["prompt_spec"]["action"]["action_beat"]["index"] for s in duel], [1, 2, 3, 4])
        seconds = [hc.natural_shot_seconds(s, "zh") for s in duel]
        # MOVEMENT_EXCHANGE_V1 (H3 A/B 2026-12-08): the four beats are two exchanges of 4 s each (8 s of fighting,
        # was one 2.5 s shot); without the exchange mode each beat keeps its own ACTION_BEATS_V1 time
        self.assertEqual(seconds, [2.0, 2.0, 2.0, 2.0])
        with mock.patch.dict(os.environ, {hc.EXCHANGE_ENV: "off"}):
            self.assertEqual([hc.natural_shot_seconds(s, "zh") for s in duel], [2.0, 3.0, 2.0, 2.5])
        # 他 / 她 are resolved, so every beat frames both fighters
        self.assertIn("陆惊野一把攥住苏长今持扇的手腕", duel[3]["prompt_spec"]["action"]["primary_action"])
        for shot in duel[1:]:
            cast = [r["character_id"] for r in shot["prompt_spec"]["cast"]]
            self.assertIn(LU, cast, shot["shot_id"])
            self.assertIn(SU, cast, shot["shot_id"])

    def test_engine_split_is_cost_bounded(self) -> None:
        split = self.out["report"]["action_share"]["beat_split"]
        extra = sum(sum(row["seconds"]) - ab.SINGLE_SILENT_SECONDS for row in split["split"])
        self.assertLessEqual(extra, split["extra_seconds_max"])
        self.assertEqual(split["extra_seconds_max"], ab.split_budget(BRIEF))  # fight brief, 110 s: 18 s
        self.assertLessEqual(extra, ab.EXTRA_SECONDS_ACTION_MAX)

    def test_beats_are_never_merged_back(self) -> None:
        a = {"kind": "silent", "actions": [{"text": "陆惊野抽剑直刺。"}], "tags": ["攻击"], "reactions": [],
             "props": [], "line_no": 1, "action_beat": {"index": 1, "of": 2}}
        b = {"kind": "silent", "actions": [{"text": "苏长今合扇格开。"}], "tags": ["攻击"], "reactions": [],
             "props": [], "line_no": 2, "action_beat": {"index": 2, "of": 2}}
        shots = [a, b]
        spc.apply_silent_policy(shots, "S02")
        self.assertEqual(len(shots), 2)

    def test_low_action_share_is_a_free_advisory(self) -> None:
        share = self.out["report"]["action_share"]
        self.assertTrue(share["heavy"])
        self.assertTrue(share["warning"].startswith("ACTION_SHARE_LOW:"))
        self.assertIn(share["warning"], self.out["report"]["warnings"])
        self.assertFalse(any("ACTION" in c for c in self.out["report"]["craft_feedback"]))  # never a round
        calm = compile_(FIXTURE.read_text(encoding="utf-8"), brief={"style": "都市情感", "target_seconds": 110})
        self.assertEqual(calm["report"]["action_share"]["warning"], "")

    def test_unsplit_fight_lines_are_named_for_the_writer(self) -> None:
        """Mac line L02 E02 2026-12-08: eight compound fight lines, the 9.5 s budget split two; the other lines
        (3 and 5 moves) played in one 2.5 s shot each -- the next revision now names them (free, never a round)."""
        line = "（无声）陆惊野翻腕抽剑横扫苏长今腰间，苏长今扇柄往下一压，随即后仰下腰；陆惊野挺剑再刺，苏长今翻上石阶。 #攻击\n"
        script = FIXTURE.read_text(encoding="utf-8").rstrip("\n") + "\n" + line * 4
        out = compile_(script, brief={**BRIEF, "target_seconds": 30})  # a short fight brief: the 9.5 s budget
        share = out["report"]["action_share"]
        self.assertTrue(share["beat_split"]["skipped_budget"])
        self.assertTrue(share["unsplit"]["warning"].startswith("ACTION_BEATS_UNSPLIT:"))
        self.assertIn(share["unsplit"]["warning"], out["report"]["warnings"])
        self.assertFalse(any("ACTION" in c for c in out["report"]["craft_feedback"]))  # never a round
        import opus_screenplay_writer as w  # noqa: PLC0415
        notes = w.action_share_feedback(out["report"])
        self.assertTrue(any("ACTION_BEATS_UNSPLIT" in n and "每行一拍" in n for n in notes))
        calm = compile_(script, brief={"style": "都市情感", "target_seconds": 110})
        self.assertNotIn("unsplit", calm["report"]["action_share"])

    def test_split_budget_scales_on_a_fight_brief(self) -> None:
        """Mac line L02 E02 2026-12-08: the 9.5 s budget is sized for a dialogue episode with one fight."""
        self.assertEqual(ab.split_budget({"style": "都市情感", "target_seconds": 110}), ab.EXTRA_SECONDS_MAX)
        self.assertEqual(ab.split_budget({"style": "古装武打", "target_seconds": 45}), 13.5)
        self.assertEqual(ab.split_budget({"style": "古装武打", "target_seconds": 110}), ab.EXTRA_SECONDS_ACTION_MAX)
        self.assertEqual(ab.split_budget({"style": "古装武打", "target_seconds": 20}), ab.EXTRA_SECONDS_MAX)
        self.assertEqual(ab.split_budget(None), ab.EXTRA_SECONDS_MAX)
        self.assertEqual(ab.split_budget({"style": "古装武打", "target_seconds": "x"}), ab.EXTRA_SECONDS_MAX)

    def test_fight_brief_dialogue_density_is_advisory(self) -> None:
        """Mac line L02 E02 2026-12-08: a duel piece (>= 70 % fight, <= 3 lines) failed 35 % speech coverage."""
        out = compile_(FIXTURE.read_text(encoding="utf-8"))
        self.assertEqual(out["contract"]["pacing"]["dialogue_density"], {"verdict": "WARN"})
        calm = compile_(FIXTURE.read_text(encoding="utf-8"), brief={"style": "都市情感", "target_seconds": 110})
        self.assertNotIn("dialogue_density", calm["contract"]["pacing"])

    def test_opening_hook_is_the_first_line_after_a_quiet_silent_shot(self) -> None:
        """Mac line L02 E02 2026-12-08: a silent landing (POSTURE) then 「摘了面具」 at 4 s was declared a shock."""
        def shot(sid, sec, dims, line=""):
            return {"shot_id": sid, "target_seconds": sec, "state_delta_dimensions": dims,
                    "prompt_spec": {"dialogue": line}}
        quiet = [shot("A", 4.0, ["POSTURE"]), shot("B", 4.0, ["POSTURE"], "陆惊野：摘了面具。")]
        self.assertEqual(spc.opening_hook(quiet), (4.0, "B", "dialogue"))
        self.assertEqual(spc.opening_hook([shot("A", 3.0, ["CONTACT"])] + quiet[1:]), (0, "A", "shock"))
        late = [shot("A", 6.0, ["POSTURE"]), shot("B", 4.0, [], "谁？")]
        self.assertEqual(spc.opening_hook(late), (0, "A", "shock"))
        self.assertEqual(spc.opening_hook([shot("A", 4.0, [], "你是谁？")]), (0, "A", "question"))
        self.assertEqual(spc.opening_hook([]), (0, "", "shock"))

    def test_pronoun_fight_lines_frame_both_fighters(self) -> None:
        """Mac line L02 E02 2026-12-08: 「她扇柄往下一压…」 / 「她一脚蹬在他胸口…」 / 「两人同时出手」 were cast with one
        fighter -- H3 drew a duel with one person in it."""
        cast = spc.Cast(CAST_PROPS["cast"])
        sh = {"kind": "silent", "actions": [{"text": "她一脚蹬在他胸口，两人分开，他剑尖追进柱子半寸。", "subject": LU}]}
        spc.frame_fighters(sh, [SU, LU], cast)
        act = sh["actions"][-1]
        self.assertTrue(act["text"].startswith("苏长今一脚蹬在陆惊野胸口"))
        self.assertEqual(act["subject"], SU)
        self.assertEqual(act["participants"], [SU, LU])
        self.assertEqual(sh["interaction"], [SU, LU])
        both = {"kind": "silent", "actions": [{"text": "两人同时出手，各自退开三步。", "subject": ""}]}
        spc.frame_fighters(both, [SU, LU], cast)
        self.assertEqual(set(both["interaction"]), {SU, LU})
        crowd = {"kind": "silent", "actions": [{"text": "她转身离开。", "subject": ""}]}
        spc.frame_fighters(crowd, [SU, SURAN, LU], cast)  # two women: ambiguous, left as written
        self.assertEqual(crowd["actions"][-1]["text"], "她转身离开。")
        self.assertNotIn("interaction", crowd)

    def test_cli_compile_reads_the_runtime_brief(self) -> None:
        """Mac line L02 E02 2026-12-08: the CLI compiled a fight episode without its brief."""
        import json, os, tempfile  # noqa: E401,PLC0415
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "briefs").mkdir()
            (Path(tmp) / "briefs" / "E02_PRODUCTION_BRIEF.json").write_text(json.dumps(BRIEF), encoding="utf-8")
            old = os.environ.get("NALU_RUNTIME_ROOT")
            os.environ["NALU_RUNTIME_ROOT"] = tmp
            try:
                self.assertEqual(spc.default_brief("E02"), BRIEF)
                self.assertIsNone(spc.default_brief("E03"))
            finally:
                if old is None:
                    os.environ.pop("NALU_RUNTIME_ROOT", None)
                else:
                    os.environ["NALU_RUNTIME_ROOT"] = old
            self.assertEqual(spc.default_brief("E09", Path(tmp) / "briefs" / "E02_PRODUCTION_BRIEF.json"), BRIEF)

    def test_split_beat_keeps_no_dangling_clause_mark(self) -> None:
        out = compile_(FIXTURE.read_text(encoding="utf-8"))
        texts = [s["prompt_spec"]["action"].get("primary_action") or "" for s in out["contract"]["shots"]
                 if (s["prompt_spec"].get("action") or {}).get("action_beat", {}).get("source") == "engine_split"]
        self.assertTrue(texts)
        self.assertFalse([t for t in texts if t.endswith(("；。", "，。"))])

    def test_a_short_fight_episode_is_told_to_add_fight_beats_not_talk(self) -> None:
        self.assertIs(spc.runtime_short_fix(BRIEF), spc.RUNTIME_SHORT_FIX_ACTION)
        self.assertIn("do not add dialogue", spc.runtime_short_fix(BRIEF))
        self.assertIs(spc.runtime_short_fix({"style": "都市情感"}), spc.RUNTIME_SHORT_FIX)
        self.assertIs(spc.runtime_short_fix(None), spc.RUNTIME_SHORT_FIX)

    def test_fight_beat_prompt_states_the_motion(self) -> None:
        self.assertTrue(hc._fight_beat({"action_beat": {"index": 1}}))
        self.assertTrue(hc._fight_beat({"primary_action": "陆惊野抽剑直刺苏长今咽喉"}))
        self.assertFalse(hc._fight_beat({"primary_action": "苏长今把扇子收回胸前"}))
        self.assertIn("contact lands", hc.FIGHT_MOTION_SENTENCE)


class PropHandovers(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.out = compile_(FIXTURE.read_text(encoding="utf-8"))
        cls.shots = cls.out["contract"]["shots"]
        cls.warnings = cls.out["report"]["warnings"]

    def _cont(self, text: str) -> dict:
        shot = next(s for s in self.shots if text in str(s["prompt_spec"]["action"].get("primary_action")))
        return shot["prompt_spec"]["continuity"]

    def test_suran_raises_her_own_dagger_not_luo_mings_sword(self) -> None:
        cont = self._cont("苏然抬剑")
        end = cont["state"]["end"]["props"]
        self.assertEqual(end["PROP-BISHOU"]["holder"], SURAN)
        self.assertEqual(end["PROP-PEIJIAN-LUOMING"]["holder"], LUO)  # he keeps his sword
        self.assertIn("PROP_OWN_INFERRED", " ".join(self.warnings))
        self.assertTrue(any("never Luo Ming's narrow, straight sword" in h for h in cont["state"]["handovers_en"]))

    def test_no_two_props_in_one_hand(self) -> None:
        for shot in self.shots:
            props = ((shot["prompt_spec"].get("continuity") or {}).get("state") or {}).get("end", {}).get("props", {})
            hands = [(st.get("holder"), st.get("hand")) for st in props.values()
                     if st.get("holder") and st.get("hand") in ("left", "right")]
            self.assertEqual(len(hands), len(set(hands)), shot["shot_id"])

    def test_bow_thrown_down_and_own_sword_drawn(self) -> None:
        cont = self._cont("陆惊野把弓往地上一掷")
        end = cont["state"]["end"]["props"]
        self.assertEqual(end["PROP-CHANGONG"].get("place"), "地上")
        drawn = [pid for pid, st in end.items() if st.get("holder") == LU and pid.startswith(LU)]
        self.assertEqual(len(drawn), 1)
        self.assertEqual(end["PROP-PEIJIAN-LUOMING"]["holder"], LUO)
        kinds = {h["kind"] for h in cont["handovers"]}
        self.assertEqual(kinds, {"dropped", "drawn"})
        # the drawn sword is described in the prompts but never becomes a (paid) reference card
        cards = {c["entity_id"] for c in self.out["contract"]["props"]["reference_cards"]}
        self.assertFalse(any(pid in cards for pid in drawn))

    def test_drawn_sword_carries_into_the_next_scene(self) -> None:
        s03 = next(s for s in self.shots if s["shot_id"].startswith("E01-S03"))
        start = s03["prompt_spec"]["continuity"]["state"]["start"]["props"]
        held = [pid for pid, st in start.items() if st.get("holder") == LU]
        self.assertTrue(held and held[0].startswith(LU))  # 「剑在右手」: his sword, not empty hands
        self.assertNotIn("PROP-CHANGONG", held)            # the bow stayed on the ground

    def test_prop_names_are_nouns(self) -> None:
        self.assertEqual(hc.short_prop_name("A narrow, straight sword with a dark black scabbard"),
                         "narrow, straight sword with a dark black scabbard")
        joined = " ".join(" ".join(((s["prompt_spec"].get("continuity") or {}).get("state") or {})
                                   .get("end_changes_en") or []) for s in self.shots)
        self.assertNotIn("the narrow ends", joined)
        self.assertNotIn("the narrow is", joined)

    def test_unexplained_handover_is_shown_and_sent_to_the_writer(self) -> None:
        script = ("## S01 院子 · 夜\n@站位 甲=院中 | 乙=院中 | 物=铜镜@甲.右手\n甲（对乙）：你看。\n"
                  "@接 物=铜镜@乙.左手\n")
        cast_props = {"cast": [{"id": "A", "name": "甲", "gender": "男"}, {"id": "B", "name": "乙", "gender": "女"}],
                      "props": [{"id": "P", "name": "铜镜", "owner": "A", "hand": "右手",
                                 "description_en": "a bronze hand mirror"}],
                      "locations": [{"id": "L", "name": "院子"}]}
        out = spc.compile_screenplay(spc.parse(script), cast_props, {}, {}, episode="E01", translations=None,
                                     en_fallback=True)
        cont = out["contract"]["shots"][0]["prompt_spec"]["continuity"]
        self.assertEqual(cont["handovers"][0]["kind"], "inferred")
        self.assertIn("PROP_HANDOVER_UNEXPLAINED", out["report"]["continuity"]["codes"])
        explicit = spc.compile_screenplay(spc.parse(script.replace("甲（对乙）：你看。", "甲把铜镜递给乙。\n甲（对乙）：你看。")),
                                          cast_props, {}, {}, episode="E01", translations=None, en_fallback=True)
        self.assertNotIn("PROP_HANDOVER_UNEXPLAINED", explicit["report"]["continuity"]["codes"])


class ChunkPromptHands(unittest.TestCase):
    def test_hands_sentence(self) -> None:
        starts = {"P1": {"holder": "A", "hand": "right"}, "P2": {"holder": "B", "hand": "left"},
                  "P3": {"holder": "B", "hand": "right"}}
        text = hc.hands_sentence(starts, ["A", "B", "C"], {"A": "Luo Ming", "B": "Su Ran", "C": "Su Changjin"}.get,
                                 {"P1": "narrow, straight sword with a scabbard", "P2": "dagger",
                                  "P3": "paper packet containing white powder"})
        self.assertIn("Luo Ming holds the narrow, straight sword in the right hand, the left hand empty", text)
        self.assertIn("Su Ran holds the dagger in the left hand and the paper packet in the right hand", text)
        self.assertIn("Su Changjin's hands are empty", text)

    def test_wardrobe_never_holds_a_prop(self) -> None:
        self.assertEqual(hc.wardrobe_without_held("black martial robe, narrow waist sash, black boots; "
                                                  "a black-lacquered longbow in his left hand"),
                         "black martial robe, narrow waist sash, black boots")
        self.assertEqual(hc.wardrobe_without_held("pitch-black night clothes; a demon mask on her face"),
                         "pitch-black night clothes; a demon mask on her face")


if __name__ == "__main__":
    unittest.main()
