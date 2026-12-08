"""PRESENCE_V1 (Mac test line L01 E01 S02, 2026-12-08): a character's presence / form changes mid-scene.

商余烬 collapses and becomes a small black dragon (`姿=商余烬=倒地（原形）`); 凌瑶 lifts the dragon and tucks it into her
sleeve.  The compiler kept the human 商余烬 in the next three shots' cast, backfilled him as 凌瑶's over-the-shoulder
listener and kept his scene-start `where=背对凌瑶，往荒原外走`; the keyframe drew the man and the dragon.  From the
shot after the change a gone character (exit / transformed) is out of the cast, the room presence, the listener
backfill and the interaction target; an inert one (dead / carried) is never a listener; a line to a creature, an
object or oneself gets no human listener.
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

FIXTURE = Path(__file__).parent / "fixtures" / "screenplay_presence_l01" / "E01_S02_SCREENPLAY.md"

# the L01 cast / props rows the S02 excerpt needs (E01_CAST_PROPS.yaml, trimmed)
CAST_PROPS = {
    "episode": "E01", "dialogue_language": "zh",
    "cast": [{"id": "CHAR-LINGYAO", "name": "凌瑶", "english_name": "Ling Yao", "gender": "女"},
             {"id": "CHAR-SHANGYUJIN", "name": "商余烬", "english_name": "Shang Yujin", "gender": "男"}],
    "props": [{"id": "PROP-DUANYU", "name": "断裂旧玉", "owner": "CHAR-SHANGYUJIN", "hand": "腰带",
               "description": "半枚断裂的旧玉", "description_en": "half of a broken old jade"},
              {"id": "PROP-BLACK-JIAOLONG", "name": "小黑蛟龙",
               "aliases": ["小蛟龙", "蛟龙", "黑蛟龙", "黑色的小蛟龙", "黑色小蛟龙"],
               "owner": "CHAR-SHANGYUJIN", "hand": "地面", "kind": "CREATURE",
               "description": "商余烬的黑色蛟龙原形，负伤昏迷",
               "description_en": "Shang Yujin in his small black dragon form, wounded and unconscious"}],
    "locations": [{"id": "LOC-MOJIE-WASTELAND", "name": "魔界乱石荒原", "description": "碎石荒原",
                   "description_en": "a stony wasteland"}],
}
LY, SY, DRAGON = "CHAR-LINGYAO", "CHAR-SHANGYUJIN", "PROP-BLACK-JIAOLONG"


def compile_(script: str, cast_props: dict | None = None) -> dict:
    return spc.compile_screenplay(spc.parse(script), cast_props or CAST_PROPS, {}, {}, episode="E01",
                                  translations=None, en_fallback=True)


def shots_of(out: dict) -> dict[str, dict]:
    return {s["shot_id"]: s for s in out["contract"]["shots"]}


def cast_ids(shot: dict) -> list[str]:
    return [r["character_id"] for r in shot["prompt_spec"].get("cast") or []]


def listener(shot: dict) -> str:
    return (shot["prompt_spec"].get("role_semantic_disambiguation") or {}).get("dialogue_listener_id") or ""


class L01DragonTransformation(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.out = compile_(FIXTURE.read_text(encoding="utf-8"))
        cls.shots = shots_of(cls.out)

    def test_change_shot_still_shows_him(self) -> None:
        self.assertIn(SY, cast_ids(self.shots["E01-S02-03"]))  # the collapse itself is on screen

    def test_human_form_gone_after_the_change(self) -> None:
        for sid in ("E01-S02-04", "E01-S02-05", "E01-S02-06"):
            shot = self.shots[sid]
            self.assertEqual(cast_ids(shot), [LY], sid)
            cont = shot["prompt_spec"]["continuity"]
            self.assertNotIn(SY, cont["people"], sid)
            self.assertNotIn(SY, cont["present"], sid)  # SCENE_CHUNK room presence: no face reference for him
            self.assertNotIn("往荒原外走", str(cont), sid)

    def test_no_backfilled_listener_for_lines_to_the_dragon(self) -> None:
        for sid in ("E01-S02-05", "E01-S02-06"):
            self.assertEqual(listener(self.shots[sid]), "", sid)
            faces = [r["face_visibility"] for r in self.shots[sid]["prompt_spec"]["cast"]]
            self.assertNotIn("BACK_AND_SHOULDERS_ONLY", faces, sid)

    def test_dragon_is_a_creature_prop_nobody_human_holds(self) -> None:
        for sid in ("E01-S02-04", "E01-S02-05"):
            refs = {p["prop_id"]: p for p in self.shots[sid]["prompt_spec"]["props"]}
            self.assertIn(DRAGON, refs, sid)
            self.assertNotEqual(refs[DRAGON].get("owner_id"), SY, sid)
        action = self.shots["E01-S02-04"]["prompt_spec"]["action"]
        self.assertNotEqual(action.get("target_entity_id"), SY)  # grabbing the dragon is not touching the man

    def test_creature_lies_where_it_fell_and_nobody_gone_holds_anything(self) -> None:
        # E01_CODE_BLOCKER_20261208_PRESENCE_PROP_HOLDER: the keyframe said 「小黑蛟龙在商余烬手里」
        for sid in ("E01-S02-03", "E01-S02-04", "E01-S02-05", "E01-S02-06"):
            state = self.shots[sid]["prompt_spec"]["continuity"]["state"]
            for when in ("start", "end"):
                for pid, row in state[when]["props"].items():
                    self.assertNotEqual(row.get("holder"), SY, (sid, when, pid))
            self.assertFalse([t for t in state["start_zh"] if "商余烬手" in t], sid)
            self.assertFalse([e for e in state["start"]["empty_places"] if e.startswith("商余烬") or e == "地面"]
                             if sid != "E01-S02-03" else [], sid)
        self.assertEqual(self.shots["E01-S02-04"]["prompt_spec"]["continuity"]["state"]["start"]["props"][DRAGON],
                         {"place": "地面"})

    def test_change_shot_starts_from_its_own_entry(self) -> None:
        # E01_CODE_BLOCKER (S02-03): the entry is 玄衣还在往下塌, the start state said 往荒原外走 + dragon on the ground
        cont = self.shots["E01-S02-03"]["prompt_spec"]["continuity"]
        start = cont["state"]["start"]
        self.assertEqual(start["people"][SY]["where"], "")
        self.assertNotIn(DRAGON, start["props"])  # the dragon appears during the shot
        self.assertEqual(cont["state"]["end"]["props"][DRAGON], {"place": "地面"})
        self.assertNotIn(SY, cont["state"]["end"]["people"])  # at the end he is the dragon, not a walking man
        self.assertEqual(cont["present"][SY]["where"], "")
        self.assertFalse([t for t in cont["state"]["start_zh"] if "往荒原外走" in t or "蛟龙" in t])

    def test_creature_is_named_without_the_person(self) -> None:
        start_en = self.shots["E01-S02-04"]["prompt_spec"]["continuity"]["state"]["start_en"]
        self.assertTrue([t for t in start_en if t.startswith("the small black dragon is")], start_en)
        self.assertFalse([t for t in start_en if "Shang Yujin" in t])
        rows = {p["prop_id"]: p for p in self.shots["E01-S02-04"]["prompt_spec"]["continuity"]["props"]}
        self.assertTrue(rows[DRAGON]["what_en"].startswith("small black dragon, wounded"))

    def test_open_air_has_no_door(self) -> None:  # @站位 门=-（露天荒原）
        self.assertEqual(cp.split_set({"门": "-（露天荒原）", "窗": "无"}), ({}, {}))
        self.assertEqual(cp.split_set({"门": "石阶顶上的木门·关"}), ({"门": "石阶顶上的木门"}, {"门": "closed"}))

    def test_pose_replaces_the_stale_pose_clause(self) -> None:
        # 原地站着，抱臂 + 姿=凌瑶=弯腰 (S02-04) -> 原地站着，弯腰 from S02-05
        self.assertEqual(self.shots["E01-S02-05"]["prompt_spec"]["continuity"]["people"][LY]["where"], "原地站着，弯腰")

    def test_report_and_directing_note(self) -> None:
        rows = self.out["report"]["presence_changes"]
        self.assertEqual([(r["shot_id"], r["character_id"], r["state"]) for r in rows],
                         [("E01-S02-04", SY, "transformed")])
        self.assertIn("在场变化：商余烬 自 E01-S02-04 起不再以人形在场", self.out["directing_md"])

    def test_monologue_lines_are_no_exchange(self) -> None:
        self.assertFalse([w for w in self.out["report"]["warnings"] if w.startswith("EXCHANGE_NO_LISTENER")])

    def test_before_the_change_the_exchange_is_unchanged(self) -> None:
        self.assertEqual(listener(self.shots["E01-S02-01"]), LY)
        self.assertEqual(listener(self.shots["E01-S02-02"]), SY)


SCENE = """
## S01 魔界乱石荒原 · 暮 · 青灰
@站位 凌瑶=坐在石上 | 商余烬=站在她对面 | 物=断裂旧玉@商余烬.腰带
商余烬（对凌瑶）：我走了。
@接 入=商余烬转身 | 出=商余烬走出画面 | 姿=商余烬={state}
凌瑶（冷）：走得倒快。
@接 入=凌瑶看着空地 | 出=凌瑶收回目光
"""


class PresenceStates(unittest.TestCase):
    def test_presence_of(self) -> None:
        for value, state in (("倒地（原形）", "transformed"), ("不再是人形", "transformed"), ("化为黑雾", "transformed"),
                             ("恢复人形", "present"), ("离场", "exit"), ("出画", "exit"), ("断气", "dead"),
                             ("被凌瑶抱走", "carried"), ("回来", "present"), ("站", ""), ("弯腰站立", ""),
                             ("单膝跪", "")):
            self.assertEqual(cp.presence_of(value), state, value)

    def test_exit_drops_backfill(self) -> None:
        out = compile_(SCENE.format(state="离场"))
        shot = shots_of(out)["E01-S01-02"]
        self.assertEqual(cast_ids(shot), [LY])
        self.assertEqual(listener(shot), "")

    def test_without_presence_change_backfill_is_kept(self) -> None:
        out = compile_(SCENE.format(state="站"))
        shot = shots_of(out)["E01-S01-02"]
        self.assertEqual(listener(shot), SY)
        self.assertIn(SY, cast_ids(shot))

    def test_dead_is_never_a_listener(self) -> None:
        out = compile_(SCENE.format(state="断气"))
        shot = shots_of(out)["E01-S01-02"]
        self.assertEqual(listener(shot), "")
        self.assertNotIn(SY, cast_ids(shot))

    def test_on_screen_line_brings_an_exited_character_back(self) -> None:
        script = SCENE.format(state="离场") + "商余烬（对凌瑶）：我又回来了。\n@接 入=商余烬走回来 | 出=商余烬站定\n"
        shot = shots_of(compile_(script))["E01-S01-03"]
        self.assertIn(SY, cast_ids(shot))

    def test_talking_to_oneself_gets_no_listener(self) -> None:
        script = SCENE.format(state="站").replace("凌瑶（冷）", "凌瑶（自言自语）")
        shot = shots_of(compile_(script))["E01-S01-02"]
        self.assertEqual(listener(shot), "")

    def test_listener_note_without_parentheses_keeps_backfill(self) -> None:
        # a normal 听= note that only names a prop (满桌人把刀推开) is a reaction, not "nobody listens"
        script = SCENE.format(state="站").replace(
            "凌瑶（冷）：走得倒快。", "凌瑶（冷）：走得倒快。\n@演 要=赶人 | 听=他腰间的断裂旧玉晃了一下")
        shot = shots_of(compile_(script))["E01-S01-02"]
        self.assertEqual(listener(shot), SY)


class WhereHandoff(unittest.TestCase):
    SCRIPT = """
## S01 暗室 · 夜 · 油灯
@站位 凌瑶=坐在案左矮凳上 | 商余烬=单膝跪在门边 | 物=断裂旧玉@商余烬.腰带
凌瑶（对商余烬）：起来。
@接 入=凌瑶抬手 | 出=凌瑶起身走到门边 | 姿=凌瑶=起身走到门边;商余烬=单膝跪
商余烬（对凌瑶）：不起。
@接 入=商余烬低头 | 出=商余烬按住腰带
"""

    def test_contradicted_where_is_replaced_and_bare_posture_keeps_position(self) -> None:
        people = shots_of(compile_(self.SCRIPT))["E01-S01-02"]["prompt_spec"]["continuity"]["people"]
        self.assertEqual(people[LY]["where"], "起身走到门边")
        self.assertEqual(people[LY]["posture"], "standing")
        self.assertEqual(people[SY]["where"], "单膝跪在门边")


if __name__ == "__main__":
    unittest.main()


class InteractionStaysWithItsSpeaker(unittest.TestCase):
    """Mac line L01 E01 S03 (2026-12-08): 瘦面魔修 tugs the sleeve right after his own line; the interaction moved
    onto the other man's next line and became that speaker's business."""

    SCRIPT = """
## S01 魔界乱石荒原 · 夜 · 油灯
@站位 凌瑶=坐着 | 商余烬=坐在她对面
凌瑶（对商余烬）：东西在谁手上？
凌瑶把商余烬的左袖朝桌沿拽了一下。
@接 入=凌瑶伸手 | 出=凌瑶拽住袖子
商余烬（对凌瑶）：有命再问。
@接 入=商余烬抽手 | 出=商余烬坐直
"""

    def test_action_stays_on_the_actor_s_own_line(self):
        shots = shots_of(compile_(self.SCRIPT))
        self.assertIn("拽", shots["E01-S01-01"]["prompt_spec"]["action"]["primary_action"])
        self.assertEqual(shots["E01-S01-01"]["prompt_spec"]["action"]["subject_id"], LY)
        self.assertNotIn("拽", shots["E01-S01-02"]["prompt_spec"]["action"]["primary_action"])

    def test_translation_request_carries_the_names(self):
        out = spc.compile_screenplay(spc.parse(self.SCRIPT), CAST_PROPS, {}, {}, episode="E01", translations=None,
                                     en_fallback=False)
        self.assertEqual(out["en_request"]["names"], {"凌瑶": "Ling Yao", "商余烬": "Shang Yujin"})


class ListenerNoteNamesItsReactor(unittest.TestCase):
    """Mac line L03 E01-S03-01 (2026-12-08): 「@演 听=Alonzo 的手指在桌沿上收紧」 was bound to the addressee and Alonzo was
    not in frame (H3_ACTION_NAMES_PERSON_NOT_IN_FRAME)."""

    CP = {**CAST_PROPS, "cast": CAST_PROPS["cast"] + [{"id": "CHAR-C", "name": "陈七", "english_name": "Chen Qi",
                                                       "gender": "男"}]}
    SCRIPT = """
## S01 魔界乱石荒原 · 夜 · 油灯
@站位 凌瑶=坐着 | 商余烬=坐在她对面 | 陈七=站在门边
陈七（对凌瑶）：我来了。
@接 入=陈七进门 | 出=陈七站定
凌瑶（对商余烬）：东西在谁手上？
@演 要=逼问 | 听=陈七的手指在桌沿上收紧了一寸 | 声=低
@接 入=凌瑶抬眼 | 出=凌瑶盯着他
"""

    def test_reaction_goes_to_the_named_character_who_joins_the_frame(self):
        shot = shots_of(compile_(self.SCRIPT, self.CP))["E01-S01-02"]
        action = shot["prompt_spec"]["action"]
        self.assertEqual(action.get("listener_reaction_by"), ["CHAR-C"])
        self.assertIn("CHAR-C", cast_ids(shot))


class BackTurnedListener(unittest.TestCase):
    """Mac line L01 E01-VU-021 (2026-12-08): 凌瑶 sits with her back to the hall, eavesdropping; the ledger and the
    prompt told her to hold the speaker's gaze."""

    def test_gaze_targets_skip_the_back_turned(self):
        ctx = cp.Ctx(resolve=lambda x: "", name=lambda x: x, en_name=lambda x: x, translate=lambda *a: "",
                     prop_rows={})
        gaze = cp.gaze_targets(["A", "B", "C"], speaker="A", listener="B", key_moment={}, override="", ctx=ctx,
                               wheres={"C": "坐在靠柱的角落，面朝窗外，背对大厅"})
        self.assertEqual(gaze["B"], {"kind": "person", "id": "A"})
        self.assertNotIn("C", gaze)

    def test_renderer_back_turned_line(self):
        import h3_director_prompt_v2 as v2
        spec = {"continuity": {"people": {"C": {"where": "坐在靠柱的角落，背对大厅"}, "B": {"where": "坐在桌旁"}}}}
        self.assertTrue(v2._back_turned(spec, "C"))
        self.assertFalse(v2._back_turned(spec, "B"))


class CoActionGaze(unittest.TestCase):
    """COACTION_GAZE_V1 (Mac line L01 E01-VU-032, 2026-12-08): 「君离尘、墨寒渊、云锦恒并列掠过紫色天空」 -- three people
    flying side by side; the ledger turned each to look at another and the H3 prompt added "stays silent, watching"."""

    CP = {**CAST_PROPS, "cast": CAST_PROPS["cast"] + [{"id": "CHAR-C", "name": "陈七", "english_name": "Chen Qi",
                                                       "gender": "男"}]}
    SCRIPT = """
## S01 魔界乱石荒原 · 暮 · 紫天
@站位 凌瑶=紫天左方，飞行 | 商余烬=紫天中间，飞行 | 陈七=紫天右方，飞行
（无声）凌瑶、商余烬、陈七并列掠过紫色天空，衣摆被风向后扯直，三人直扑远处的黑云。
@接 入=三人的衣摆正在迎风后扬 | 出=三人的背影飞入黑云
"""
    PUSH = """
## S01 魔界乱石荒原 · 夜 · 油灯
@站位 凌瑶=站在商余烬身旁 | 商余烬=坐在石上
（无声）凌瑶压住商余烬的左肩，把他按回石上。
@接 入=凌瑶走到他身旁 | 出=商余烬坐回石上
"""

    def test_joint_doers_get_no_mutual_gaze(self):
        shot = next(iter(shots_of(compile_(self.SCRIPT, self.CP)).values()))
        action = shot["prompt_spec"]["action"]
        self.assertEqual(action.get("co_actor_ids"), [LY, SY, "CHAR-C"])
        people = shot["prompt_spec"]["continuity"]["state"]["start"]["people"]
        self.assertFalse([cid for cid, row in people.items() if row.get("gaze")])
        self.assertFalse([s for s in shot["prompt_spec"]["continuity"]["state"]["start_en"] if "eyes on" in s])

    def test_single_doer_keeps_the_default(self):
        shot = next(iter(shots_of(compile_(self.PUSH)).values()))
        self.assertNotIn("co_actor_ids", shot["prompt_spec"]["action"])
        people = shot["prompt_spec"]["continuity"]["state"]["start"]["people"]
        self.assertEqual((people[SY].get("gaze") or {}).get("id"), LY)

    def test_co_actors_parser(self):
        names = {"A": ("君离尘", "Jun Lichen"), "B": ("墨寒渊", "Mo Hanyuan"), "C": ("云锦恒", "Yun Jinheng")}
        rev = {n: c for c, pair in names.items() for n in pair}
        ctx = cp.Ctx(resolve=lambda x: rev.get(x, ""), name=lambda c: names[c][0], en_name=lambda c: names[c][1],
                     translate=lambda *a: "", prop_rows={})
        vis = ["A", "B", "C"]
        self.assertEqual(cp.co_actors("（无声）君离尘、墨寒渊、云锦恒并列掠过紫色天空。", vis, ctx), ["A", "B", "C"])
        self.assertEqual(cp.co_actors("君离尘和墨寒渊一起推开石门，云锦恒看着。", vis, ctx), ["A", "B"])
        self.assertEqual(cp.co_actors("Jun Lichen, Mo Hanyuan and Yun Jinheng streak across the sky.", vis, ctx),
                         ["A", "B", "C"])
        self.assertEqual(cp.co_actors("君离尘按住墨寒渊的肩。", vis, ctx), [])
        self.assertEqual(cp.co_actors("紫天里，君离尘和墨寒渊飞过。", vis, ctx), [])

    def test_renderer_skips_watching_for_co_actors(self):
        import h3_director_prompt_v2 as v2
        src = Path(v2.__file__).read_text(encoding="utf-8")
        self.assertIn('elif cid in co_actors:', src)

    def test_official_gaze_sentence_without_targets(self):
        out = shots_of(compile_(self.SCRIPT, self.CP))
        shot = next(iter(out.values()))
        import h3_official_ref_prompt as off
        src = Path(off.__file__).read_text(encoding="utf-8")
        self.assertIn("COACTION_GAZE_V1", src)
        people = shot["prompt_spec"]["continuity"]["state"]["start"]["people"]
        self.assertTrue(people and not any(r.get("gaze") for r in people.values()))


class PostureAtShotStart(unittest.TestCase):
    """POSTURE_START_V1 (Mac line L03 E01 S03-19/20, 2026-12-08): 「姿=Graziana=站→蹲」 was read standing -> standing,
    「姿=Gunnar=靠墙坐地」 with no sit-down in the shot was a change DURING it (the prompt said standing at the head of
    the table and sitting on the floor at once), and 「站在桌尾，手机在左手」 kept the phone in her hand all scene."""

    SCRIPT = """
## S01 魔界乱石荒原 · 夜 · 油灯
@站位 凌瑶=站在桌尾，断玉在左手 | 商余烬=站在桌首 | 物=断裂旧玉@凌瑶.左手
凌瑶（对商余烬）：你输了。
@接 入=凌瑶看着他 | 出=凌瑶走向他 | 物=断裂旧玉@地上 | 姿=凌瑶=站→蹲
凌瑶（对商余烬）：认吧。
@接 入=她的刀已经贴着他的腿 | 出=刀还停在那里 | 姿=商余烬=靠墙坐地;凌瑶=蹲
商余烬（对凌瑶）：我起来。
@接 入=他撑着墙 | 出=他站起来 | 姿=商余烬=坐→站
"""

    def test_transition_and_held_state(self):
        shots = shots_of(compile_(self.SCRIPT))
        first, second, third = (shots[k]["prompt_spec"]["continuity"] for k in sorted(shots))
        self.assertEqual(first["people"][LY]["where"], "站在桌尾")
        self.assertEqual(first["posture_changes"][LY], {"from": "standing", "to": "crouching"})
        self.assertEqual((second["people"][SY]["where"], second["people"][SY]["posture"]), ("靠墙坐地", "seated"))
        self.assertEqual((second["people"][LY]["where"], second["people"][LY]["posture"]), ("蹲在桌尾", "crouching"))
        self.assertNotIn(SY, second.get("posture_changes") or {})
        self.assertNotIn(LY, second.get("posture_changes") or {})
        self.assertEqual(third["posture_changes"][SY], {"from": "seated", "to": "standing"})

    def test_helpers(self):
        self.assertEqual(cp.where_without_held("站在桌尾，手机在左手"), "站在桌尾")
        self.assertEqual(cp.where_without_held("站在矮桌边，左手拿杯"), "站在矮桌边")
        self.assertEqual(cp.where_without_held("坐在迭戈对面，两手压桌沿"), "坐在迭戈对面，两手压桌沿")
        self.assertEqual(cp.where_without_held("手机在左手"), "手机在左手")
        self.assertEqual(cp.where_in_posture("站在桌尾", "crouching", "蹲"), "蹲在桌尾")
        self.assertEqual(cp.where_in_posture("冈纳右肩后", "crouching", "蹲"), "蹲")


class ActionEndsCarriedPose(unittest.TestCase):
    """Mac line L01 E01 VU-019 (2026-12-08): 凌瑶's line ended 「手垂在身侧」, a silent shot then had her pick up the dragon,
    and her next line still opened on 「接上一句的状态：手垂在身侧」 (the prompt said she lets her hand hang while the
    first frame had the dragon in her right hand)."""

    SCRIPT = """
## S01 魔界乱石荒原 · 夜 · 油灯
@站位 凌瑶=站在石边 | 商余烬=坐在石上
@arc 凌瑶=冷眼看戏→出手
凌瑶（对商余烬）：你走吧。
@演 要=打发他 | 压=好奇 | 漏=指尖一动 | 裂=声音一沉 | 做=手垂下 | 收=手垂在身侧，等一个转身 | 听=商余烬不动 | 声=冷
（无声）凌瑶弯腰拾起断裂旧玉，握在右手。
@接 入=她弯下腰 | 出=断玉在她右手 | 物=断裂旧玉@凌瑶.右手
凌瑶（对商余烬）：这是你的？
@演 要=逼问 | 压=好奇 | 漏=握紧 | 裂=声音一紧 | 做=举起断玉 | 收=断玉举在他眼前 | 听=商余烬抬眼 | 声=低
"""

    def test_no_stale_carry_after_an_action(self):
        shots = shots_of(compile_(self.SCRIPT))
        last = shots[sorted(shots)[-1]]["prompt_spec"]["action"]["performance"]["timeline"]
        self.assertNotIn("手垂在身侧", last["beats"][0]["zh"])
        self.assertEqual(last["curve"], "after_action")

    def test_visible_rows_keep_the_name_capitalised(self):
        from bili_carry import visible_performance_rows
        action = {"performance": {"authored_en": {"leak": "Ling Yao lifts it", "visible": "She shrugs"}}}
        rows = dict(visible_performance_rows(action, "Ling Yao"))
        self.assertEqual(rows["leak"], "Ling Yao lifts it")
        self.assertEqual(rows["visible"], "she shrugs")


class CompoundPostureAndAirborne(unittest.TestCase):
    """Mac line L01 E01 (2026-12-08): 「姿=商余烬=半跪转半立」 was read as standing (立 came first in the word list) and
    flying people got the keyframe hard constraint 「人物脚底落地」."""

    def test_first_posture_word_wins_and_zhuan_is_a_transition(self):
        self.assertEqual(cp.posture_of("半跪转半立"), "kneeling")
        self.assertEqual(cp.transition_parts("半跪转半立"), ("半跪", "半立"))
        self.assertEqual(cp.transition_parts("坐→站"), ("坐", "站"))
        self.assertIsNone(cp.transition_parts("转身走到门边"))
        self.assertIsNone(cp.transition_parts("站着转向门口"))

    def test_airborne_frames_drop_feet_on_ground(self):
        import build_keyframe_manifest as bkm
        line = "真实透视、人物脚底落地、可信人体解剖与真实材质；单帧静止画面，无运动模糊特效。"
        spec = {"continuity": {"people": {"A": {"where": "紫天左方，飞行"}}}}
        self.assertNotIn("脚底落地", bkm.grounding_line(line, bkm.airborne_text({}, spec, "三人衣摆迎风后扬")))
        ground = {"continuity": {"people": {"A": {"where": "站在桌尾"}}}}
        self.assertEqual(bkm.grounding_line(line, bkm.airborne_text({}, ground, "她放下碗")), line)

    def test_sound_scope_regex(self):
        import h3_director_prompt_v2 as v2
        m = v2._SOUND_SCOPE.match("Storyboard E01-S01-05 only: close contact sounds")
        self.assertEqual(m.group(1), "E01-S01-05")
        self.assertIsNone(v2._SOUND_SCOPE.match("Wind across the wasteland"))
