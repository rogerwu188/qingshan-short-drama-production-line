"""CONTINUITY_V1 (0899 E20 S03-S04, 2026-11-30): blocking state, cut-on-action, key moment, master, bridge."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for p in (ROOT / "lines" / "nalu" / "runtime" / "tools", ROOT / "tools", ROOT):
    sys.path.insert(0, str(p))

import continuity_plan as cp  # noqa: E402
import director_pass as dp  # noqa: E402
import screenplay_compile as spc  # noqa: E402

CAST_PROPS = {
    "episode": "E99", "dialogue_language": "zh",
    "cast": [{"id": "CHAR-A", "name": "阿拾", "english_name": "Ashi", "gender": "女"},
             {"id": "CHAR-L", "name": "老叟", "english_name": "Old Man", "gender": "男"},
             {"id": "CHAR-C", "name": "陈七", "english_name": "Chenqi", "gender": "男"}],
    "props": [{"id": "PROP-M", "name": "铜镜", "aliases": ["镜子"], "owner": "CHAR-L", "hand": "右手",
               "description": "铜手镜", "description_en": "round bronze hand mirror"},
              {"id": "PROP-B", "name": "佛珠", "owner": "CHAR-A", "hand": "右手", "description": "佛珠",
               "description_en": "dark prayer beads"},
              {"id": "PROP-S", "name": "户籍卷", "aliases": ["户籍"], "owner": "CHAR-L", "hand": "右手",
               "description": "纸卷", "description_en": "rolled paper scroll"}],
    "locations": [{"id": "LOC-R", "name": "暗室", "ambience": "雨声"}],
}

SCRIPT = """
## S01 暗室 · 夜 · 油灯
@card goal[阿拾]=看新脸 | obstacle=老叟催验收 | turn=她认定旧脸已死 | type=揭示
@站位 阿拾=坐在案左矮凳上 | 老叟=站在案右 | 物=佛珠@阿拾.右手;铜镜@案上 | 门=后方石阶
老叟（对阿拾）：自己看看。
@接 入=老叟拿起铜镜 | 出=老叟把铜镜递向阿拾 | 物=铜镜@老叟.右手
[阿拾 反应：手停住]
阿拾（对老叟）：我自己看。
@接 应=回他自己看看 | 入=阿拾接过铜镜 | 出=阿拾把镜面翻向自己 | 物=铜镜@阿拾.左手
@关键 看见=铜镜里是她自己的新脸 | 谁=阿拾 | 反应=呼吸停了一拍
阿拾（轻）：死透了。 #转折
@接 应=镜里的脸 | 入=阿拾盯着镜子 | 出=阿拾把铜镜扣向案面 | 物=铜镜@案上

## S02 暗室 · 一个时辰后 · 油灯
@card goal[阿拾]=拿户籍 | obstacle=陈七追问 | turn=她起身离开 | type=交易
@站位 阿拾=坐在案左矮凳上 | 老叟=站在案右 | 物=户籍卷@木架上
陈七从石阶走下来，停在案尾。
陈七（对阿拾）：还认得吗？
@接 入=陈七走下石阶 | 出=陈七停在案尾
阿拾（对陈七）：认得。
@接 应=回他还认得吗 | 入=阿拾拿起户籍卷 | 出=阿拾站起来 | 姿=阿拾=站
"""


def compile_(script: str = SCRIPT, en: dict | None = None) -> dict:
    return spc.compile_screenplay(spc.parse(script), CAST_PROPS, {}, {}, episode="E99", translations=en,
                                  en_fallback=True)


def cont(shot: dict) -> dict:
    return shot["prompt_spec"].get("continuity") or {}


class ParseTests(unittest.TestCase):
    def test_blocking_props_and_set(self):
        b = cp.parse_blocking("阿拾=坐在案左 | 物=铜镜@阿拾.左手;户籍卷@木架上 | 门=后方石阶")
        self.assertEqual(b["people"], {"阿拾": "坐在案左"})
        self.assertEqual(b["props"][0], {"name": "铜镜", "holder": "阿拾", "hand": "left", "place": ""})
        self.assertEqual(b["props"][1]["place"], "木架上")
        self.assertEqual(b["set"], {"门": "后方石阶"})
        self.assertEqual(cp.posture_of("坐在案左"), "seated")

    def test_held_pose_exit(self):
        self.assertTrue(cp.HELD_POSE.search("阿拾停住"))
        self.assertFalse(cp.HELD_POSE.search("阿拾正把铜镜扣向木案"))


class CompileTests(unittest.TestCase):
    def setUp(self):
        self.out = compile_()
        self.shots = self.out["contract"]["shots"]
        self.by = {s["shot_id"]: s for s in self.shots}

    def test_key_moment_insert_and_reaction(self):
        ids = [s["shot_id"] for s in self.shots if s["scene_id"] == "E99-S01"]
        self.assertEqual(len(ids), 4)  # line, line (look), POV insert, line with the lead-in reaction
        insert = self.by["E99-S01-03"]
        self.assertEqual(cont(insert)["key_moment"]["role"], "POV_INSERT")
        self.assertEqual(insert["prompt_spec"]["camera_plan"]["shot_scale"], "CLOSE_UP")
        self.assertNotIn("dialogue", insert)
        react = self.by["E99-S01-04"]
        self.assertEqual(cont(react)["key_moment"]["role"], "REACTION")
        self.assertIn("呼吸停了一拍", react["prompt_spec"]["action"]["lead_in_reaction"])
        self.assertIn("KEY_MOMENT_INSERT_ADDED:S01", self.out["report"]["warnings"])

    def test_cut_on_action_and_prop_hands(self):
        s2 = self.by["E99-S01-02"]
        self.assertTrue(s2["entry_state"].startswith("动作进行中：阿拾接过铜镜"))
        self.assertTrue(s2["completion_state"].startswith("收在动作中："))
        mirror = next(p for p in cont(s2)["props"] if p["prop_id"] == "PROP-M")
        self.assertEqual(mirror["start"], {"holder": "CHAR-L", "hand": "right"})  # handed over at S01-01's end
        self.assertEqual(mirror["end"], {"holder": "CHAR-A", "hand": "left"})
        ref = next(p for p in s2["prompt_spec"]["props"] if p["prop_id"] == "PROP-M")
        self.assertEqual(ref["owner_id"], "CHAR-L")
        # the insert carries the look's exit (matched action)
        self.assertEqual(cont(self.by["E99-S01-03"])["entry_carried_from"], "E99-S01-02")

    def test_posture_state_and_change(self):
        first = cont(self.by["E99-S01-01"])
        self.assertEqual(first["people"]["CHAR-A"]["posture"], "seated")
        self.assertEqual(first["people"]["CHAR-L"]["posture"], "standing")
        last = cont(self.by["E99-S02-02"])
        self.assertEqual(last["posture_changes"]["CHAR-A"], {"from": "seated", "to": "standing"})

    def test_entrance_bridge_and_craft(self):
        self.assertEqual(cont(self.by["E99-S02-01"]).get("entrance"), ["CHAR-C"])
        self.assertEqual(self.by["E99-S02-01"]["prompt_spec"]["camera_plan"]["shot_scale"], "MEDIUM_WIDE")
        warnings = self.out["report"]["warnings"]
        self.assertIn("SCENE_BRIDGE_MISSING:S02", warnings)
        self.assertFalse([w for w in warnings if w.startswith("ENTRANCE_UNSHOWN")])
        craft = [c for c in self.out["report"]["craft_feedback"] if ":CONTINUITY:" in c]
        self.assertEqual(len(craft), 1)
        self.assertIn("SCENE_BRIDGE_MISSING", craft[0])
        self.assertIn("CONTINUITY", self.out["report"]["craft_feedback_fix"])

    def test_master_marked(self):
        self.assertTrue(cont(self.by["E99-S01-01"])["master"])
        self.assertEqual(cont(self.by["E99-S01-01"])["set"], {"门": "后方石阶"})

    def test_legacy_script_has_no_block(self):
        legacy = "\n".join(line for line in SCRIPT.splitlines() if not line.startswith(("@站位", "@接", "@关键")))
        out = compile_(legacy)
        self.assertFalse(any(cont(s) for s in out["contract"]["shots"]))
        self.assertIn("CONTINUITY_UNAUTHORED:S01", out["report"]["warnings"])

    def test_prop_named_in_line_is_staged(self):
        script = SCRIPT.replace("阿拾（对陈七）：认得。", "阿拾（对陈七）：户籍我拿了。")
        out = compile_(script)
        last = next(s for s in out["contract"]["shots"] if s["shot_id"] == "E99-S02-02")
        self.assertIn("PROP-S", [p["prop_id"] for p in cont(last)["props"]])


class DirectorTests(unittest.TestCase):
    def test_master_framing_and_key_coverage(self):
        out = compile_()
        directed, report = dp.direct(out["contract"], force=True)
        self.assertEqual(report["status"], "PASS")
        first = directed["shots"][0]
        self.assertEqual(first["prompt_spec"]["camera_plan"]["shot_scale"], dp.MASTER_SCALE)
        faces = {r["character_id"]: r["face_visibility"] for r in first["prompt_spec"]["cast"]}
        self.assertEqual(faces["CHAR-A"], dp.MASTER_LISTENER_FACE)
        self.assertTrue(first["prompt_spec"]["space"]["establishing"])
        self.assertFalse([a for a in report["advisories"] if a.startswith("KEY_MOMENT_UNCOVERED")])
        insert = next(s for s in directed["shots"] if s["shot_id"] == "E99-S01-03")
        self.assertEqual(insert["prompt_spec"]["camera_plan"]["shot_scale"], "CLOSE_UP")


class RenderTests(unittest.TestCase):
    def test_sentences(self):
        from tools import h3_official_ref_prompt as off
        labels = {"CHAR-A": "Ashi", "CHAR-L": "Old Man"}
        block = {"schema": cp.SCHEMA,
                 "people": {"CHAR-A": {"posture": "seated", "where_en": "seated on the low stool"},
                            "CHAR-L": {"posture": "standing", "where_en": "standing at the right"}},
                 "posture_changes": {"CHAR-A": {"from": "seated", "to": "standing"}},
                 "props": [{"prop_id": "PROP-M", "what_en": "a round bronze hand mirror",
                            "start": {"holder": "CHAR-A", "hand": "left"}}],
                 "entry_en": "Ashi is lowering the mirror", "exit_en": "Ashi says the line and stands up",
                 "entry_carried_from": "X"}
        out = off.continuity_sentences({"spec": {"continuity": block}}, labels, [])
        self.assertIn("Ashi's left hand holds the round bronze hand mirror", out["props"])
        self.assertIn("Ashi is seated on the low stool", out["positions"])
        self.assertIn("Ashi goes from seated to standing", out["posture"])
        self.assertIn("Old Man stays standing", out["posture"])
        self.assertIn("Continuing straight from the previous shot", out["entry"])
        self.assertTrue(out["entry"].endswith("Ashi is lowering the mirror."))  # the name keeps its capital
        self.assertNotIn("says", out.get("exit", ""))  # a clause naming speech never reaches H3 (#373)

    def test_pov_insert_identity(self):
        from tools import h3_official_ref_prompt as off
        block = {"schema": cp.SCHEMA, "key_moment": {"role": "POV_INSERT", "seer": "CHAR-A",
                                                     "seen_en": "the bronze mirror shows Ashi's own new face"},
                 "entry_en": "Ashi is raising the mirror"}
        refs = [{"index": 2, "entity_id": "CHAR-A", "identity": True}]
        out = off.continuity_sentences({"spec": {"continuity": block}}, {"CHAR-A": "Ashi"}, refs)
        self.assertIn("This shot is what Ashi sees", out["key"])
        self.assertIn("as in <Picture 2>", out["key"])
        self.assertNotIn("entry", out)
        self.assertNotIn("positions", out)
        self.assertIn("no cut to another angle", out["posture"])


if __name__ == "__main__":
    unittest.main()


# --------------------------------------------------------------------------- STATE_LEDGER (owner review 2026-11-30)
LEDGER_SCRIPT = """
## S01 暗室 · 夜 · 油灯
@card goal[阿拾]=拿户籍 | obstacle=陈七追问 | turn=她起身 | type=交易
@站位 阿拾=坐在案左矮凳上 | 老叟=站在案右 | 物=户籍卷@木架上 | 门=石阶顶上的木门·关
老叟（对阿拾）：拿去。
@接 入=老叟伸手去够木架上的户籍卷 | 出=老叟把户籍卷推到阿拾面前，门被推开 | 物=户籍卷@案上 | 景=门:开
陈七从石阶走下来。
陈七（对阿拾）：还认得吗？
@接 入=陈七从敞开的门走下石阶 | 出=陈七停在案尾
阿拾（对陈七）：认得。
@接 应=回他 | 入=阿拾拿起户籍卷 | 出=阿拾站起来 | 看=阿拾:户籍卷
"""


def ledger_out():
    return compile_(LEDGER_SCRIPT)["contract"]["shots"]


class LedgerTests(unittest.TestCase):
    def test_door_and_empty_shelf(self):
        s1, s2, s3 = ledger_out()
        st1, st2 = cont(s1)["state"], cont(s2)["state"]
        self.assertEqual(st1["start"]["set"], {"门": "closed"})
        self.assertEqual(st1["end"]["set"], {"门": "open"})
        self.assertEqual(st2["start"]["set"], {"门": "open"})  # the next shot starts from the open door
        self.assertEqual(st1["start"]["props"]["PROP-S"], {"place": "木架上"})
        self.assertEqual(st1["start"]["empty_places"], [])
        self.assertEqual(st2["start"]["empty_places"], ["木架上"])  # the scroll is on the table now
        self.assertIn("木架上空着，什么都没有", st2["start_zh"])
        self.assertTrue(any("stays open for the whole clip" in h for h in st2["holds_en"]))  # never shut again
        self.assertEqual(st1["holds_en"], [])
        self.assertTrue(any("门" in x and "开着" in x for x in st2["start_zh"]))

    def test_gaze_targets_never_the_lens(self):
        s1, s2, s3 = ledger_out()
        p1 = cont(s1)["state"]["start"]["people"]
        self.assertEqual(p1["CHAR-L"]["gaze"], {"kind": "person", "id": "CHAR-A"})
        self.assertEqual(p1["CHAR-A"]["gaze"], {"kind": "person", "id": "CHAR-L"})
        p3 = cont(s3)["state"]["start"]["people"]
        self.assertEqual(p3["CHAR-A"]["gaze"], {"kind": "prop", "id": "PROP-S"})  # 看= override
        self.assertEqual(p3["CHAR-C"]["gaze"], {"kind": "person", "id": "CHAR-A"})
        self.assertFalse(any(row.get("gaze", {}).get("kind") == "lens" for s in (s1, s2, s3)
                             for row in cont(s)["state"]["start"]["people"].values()))

    def test_prop_handled_in_entry_starts_in_hand(self):
        script = LEDGER_SCRIPT.replace("@接 应=回他 | 入=阿拾拿起户籍卷 | 出=阿拾站起来 | 看=阿拾:户籍卷",
                                       "@接 应=回他 | 入=阿拾正把户籍卷塞进衣襟 | 出=阿拾站起来 | 物=户籍卷@阿拾.左手")
        last = compile_(script)["contract"]["shots"][-1]
        start = cont(last)["state"]["start"]["props"]["PROP-S"]
        self.assertEqual(start, {"holder": "CHAR-A", "hand": "left"})  # never also "on the table"

    def test_entrant_starts_in_doorway(self):
        _s1, s2, _s3 = ledger_out()
        self.assertIn("石阶顶上的木门", cont(s2)["state"]["start"]["people"]["CHAR-C"]["where"])

    def test_plate_is_empty(self):
        plate = cont(ledger_out()[0])["plate_en"]
        self.assertIn("no people and none of the movable props", plate)
        self.assertIn("closed", plate)

    def test_start_frame_source(self):
        directed, report = dp.direct(compile_()["contract"], force=True)
        src = {s["shot_id"]: cont(s).get("start_frame_source") for s in directed["shots"]}
        self.assertEqual(src["E99-S01-01"], "LEDGER_KEYFRAME")
        self.assertEqual(src["E99-S01-03"], "LEDGER_KEYFRAME")  # the POV insert: its own frame
        units = [{"unit_id": f"U{i}", "editorial_shot_ids": [s["shot_id"]]} for i, s in enumerate(directed["shots"])]
        own = cp.ledger_own_start_units(units, directed)
        self.assertIn("U0", own)
        tails = {s["shot_id"]: cont(s).get("start_frame_tail_of") for s in directed["shots"]
                 if cont(s).get("start_frame_source") == "PREVIOUS_TAIL"}
        for sid, of in tails.items():  # a continuation only ever starts from the same setup, past a POV insert
            self.assertNotEqual(of, "E99-S01-03")
            self.assertTrue(set(cp.ledger_tail_sources(units, directed).values()) <= {u["unit_id"] for u in units})

    def test_h3_states_start_and_end(self):
        from tools import h3_official_ref_prompt as off
        s1 = ledger_out()[0]
        labels = {"CHAR-A": "Ashi", "CHAR-L": "Old Man", "CHAR-C": "Chenqi"}
        block = dict(cont(s1))
        block["state"] = {**block["state"],
                          "start_en": ["Old Man is standing, eyes on Ashi, not looking at the camera",
                                       "nothing at all is on the shelf (it is empty)", "the door is closed"],
                          "end_changes_en": ["the door is open by the end"],
                          "holds_en": ["the window stays closed for the whole clip"]}
        out = off.continuity_sentences({"spec": {"continuity": block}}, labels, [])
        self.assertTrue(out["start_state"].startswith("At the first frame: Old Man is standing"))
        self.assertIn("nobody looks into the camera", out["gaze"])
        self.assertIn("the door is open by the end", out["end_state"])
        self.assertIn("Throughout the clip: the window stays closed", out["end_state"])
        self.assertNotIn("positions", out)


class StoryboardLedgerTests(unittest.TestCase):
    def test_lens_gaze_merge_and_state_repair_without_reference(self):
        import storyboard_review as sbr
        board = {"shots": [{"shot_id": "A", "scene_id": "S1", "place": "room", "keyframe": "/x/a.png",
                            "keyframe_sha256": "0", "start_state": ["Ashi looks at Old Man"]},
                           {"shot_id": "B", "scene_id": "S1", "place": "room", "keyframe": "/x/b.png",
                            "keyframe_sha256": "0", "start_state": ["x"], "lens_gaze_planned": True}]}
        fake = {"/x/a.png": [{"yaw": 3.0, "pitch": 2.0, "width_ratio": 0.2}],
                "/x/b.png": [{"yaw": 1.0, "pitch": 1.0, "width_ratio": 0.2}]}
        found = sbr.lens_gaze_findings(board, {}, yaws=lambda p: fake[str(p)])
        self.assertEqual(sorted(found), ["A"])  # B is scripted to look at the lens
        self.assertEqual(sbr.lens_gaze_findings(board, {sbr.YAW_CHECK_ENV: "off"}, yaws=lambda p: fake[str(p)]), {})
        review = {"scenes": {}, "shots": {"A": {"shot_id": "A", "ok": True, "classes": [], "severity": "P3",
                                                "seen": "", "fix": ""},
                                          "B": {"shot_id": "B", "ok": True, "classes": [], "severity": "P3",
                                                "seen": "", "fix": ""}}, "continuity": []}
        sbr.merge_gaze(review, found)
        self.assertEqual(review["shots"]["A"]["classes"], ["GAZE_AT_LENS"])
        self.assertFalse(review["shots"]["A"]["ok"])
        planned = sbr.plan_repairs(review, board, max_images=4)
        self.assertEqual([r["shot_id"] for r in planned], ["A"])  # no passing reference needed for a state fix
        prompt = sbr.repair_prompt(planned[0], planned[0]["fix"])
        self.assertIn("Ashi looks at Old Man", prompt)
        self.assertIn("Nobody looks into the camera", prompt)

    def test_label_carries_start_state(self):
        import storyboard_review as sbr
        row = {"shot_id": "A", "scene": "S1", "place": "room", "cast": ["阿拾"], "action": "-",
               "start_state": ["the shelf is empty"]}
        self.assertIn("planned START state: the shelf is empty", sbr.shot_label(row))


class YawExemptionTests(unittest.TestCase):
    def test_pov_and_ots_target_are_not_lens_gaze(self):
        import storyboard_review as sbr
        from pathlib import Path as _P
        import tempfile
        shots = []
        for sid, cast, people, key in (
                ("POV", [{"character_id": "A", "face_visibility": "FRONT_FACE_VISIBLE"}],
                 {"A": {"gaze": {"kind": "prop", "id": "M"}}}, {"role": "POV_INSERT"}),
                ("OTS", [{"character_id": "C", "face_visibility": "FRONT_FACE_VISIBLE"},
                         {"character_id": "A", "face_visibility": "BACK_AND_SHOULDERS_ONLY"}],
                 {"C": {"gaze": {"kind": "person", "id": "A"}}, "A": {"gaze": {"kind": "person", "id": "C"}}}, {}),
                ("TWO", [{"character_id": "C", "face_visibility": "FRONT_FACE_VISIBLE"},
                         {"character_id": "A", "face_visibility": "THREE_QUARTER_BUST"}],
                 {"C": {"gaze": {"kind": "person", "id": "A"}}, "A": {"gaze": {"kind": "person", "id": "C"}}}, {})):
            shots.append({"shot_id": sid, "scene_id": "S1", "prompt_spec": {"cast": cast, "continuity": {
                "key_moment": key, "state": {"start": {"people": people}, "start_en": ["x"]}}}})
        with tempfile.TemporaryDirectory() as tmp:
            for sh in shots:
                (_P(tmp) / f"{sh['shot_id']}-keyframe-v1.png").write_bytes(b"x")
            board = sbr.collect({"shots": shots}, {"shots": shots}, _P(tmp))
        frontal = [{"yaw": 1.0, "pitch": 0.0, "width_ratio": 0.3}]
        found = sbr.lens_gaze_findings(board, {}, yaws=lambda p: frontal)
        self.assertEqual(sorted(found), ["TWO"])


class DirectorAddedCastEntryStateTests(unittest.TestCase):
    """0899 E25 S5 (2026-12-03): a listener the director adds to the visible cast gets an entry state too."""

    def test_added_listener_has_entry_state_and_builds(self):
        import build_keyframe_manifest as bkm
        out = compile_()
        shot = out["contract"]["shots"][4]
        spec = shot["prompt_spec"]
        spec["cast"] = [c for c in spec["cast"] if c["character_id"] != "CHAR-A"]
        role = spec["role_semantic_disambiguation"]
        for key in ("entity_presence", "entity_states"):
            role[key].pop("CHAR-A", None)
        directed, _ = dp.direct(out["contract"], force=True)
        shot = directed["shots"][4]
        cast = [c["character_id"] for c in shot["prompt_spec"]["cast"]]
        self.assertIn("CHAR-A", cast)
        role = shot["prompt_spec"]["role_semantic_disambiguation"]
        self.assertEqual(role["entity_states"]["CHAR-A"], dp.ADDED_CAST_ENTRY_STATE)
        norm = bkm.normalize_keyframe_role_semantics(role, shot_id=shot["shot_id"], entry_state="陈七停在案尾",
                                                     visible_contract_ids=cast)
        self.assertEqual(norm["entity_states"]["CHAR-A"], dp.ADDED_CAST_ENTRY_STATE)

    def test_master_added_person_has_entry_state(self):
        role = {"entity_presence": {"CHAR-A": "VISIBLE_AND_IDENTITY_LOCKED"}, "entity_states": {"CHAR-A": "x"},
                "entity_entry_states": {"CHAR-A": "x"}}
        dp._mark_added_visible(role, "CHAR-L")
        self.assertEqual(role["entity_presence"]["CHAR-L"], "VISIBLE_AND_IDENTITY_LOCKED")
        self.assertEqual(role["entity_states"]["CHAR-L"], dp.ADDED_CAST_ENTRY_STATE)
        self.assertEqual(role["entity_entry_states"]["CHAR-L"], dp.ADDED_CAST_ENTRY_STATE)
        self.assertEqual(role["entity_states"]["CHAR-A"], "x")


DUEL = """
## S01 暗室外墙 · 夜 · 月光
@card goal[阿拾]=翻墙走 | obstacle=陈七拦路 | turn=她翻上墙头 | type=打斗
@站位 阿拾=画面左侧，墙根前五步 | 陈七=画面右侧，石阶下三步，右手空着 | 物=户籍卷@阿拾.右手
（无声）陈七跃起，一掌从上往下劈向阿拾头顶。 #攻击
@接 入=他人已离地 | 出=掌落到她头顶上方半尺 | 姿=陈七=跃步下劈
（无声）阿拾丢下户籍卷，翻身跃上墙头，伏在墙头上。 #攻击
[陈七 反应：右脚踩住石阶上的户籍卷，抬头盯住墙上的她]
@接 入=她左脚蹬上墙根 | 出=人已伏在墙头 | 物=户籍卷@石阶上 | 姿=阿拾=伏在墙头上
阿拾（伏在墙头，对陈七）：改日再来。
@接 入=她把脸侧过来 | 出=她右脚探向墙外
"""


class ReactionPoseTests(unittest.TestCase):
    """REACTION_POSE_V1 (Mac line L02 E04 S01-12/13, 2026-12-09): a listener reaction that moves the body is that
    person's carried pose; a look or a feeling is not."""

    def where(self, script: str, shot_id: str, cid: str = "CHAR-C") -> str:
        shots = {s["shot_id"]: s for s in compile_(script)["contract"]["shots"]}
        return cont(shots[shot_id])["people"][cid]["where"]

    def test_body_clauses_only(self):
        self.assertEqual(cp.reaction_pose("剑尖垂下压住石阶上的玉骨扇，抬头盯住豁口上的她"), "剑尖垂下压住石阶上的玉骨扇")
        self.assertEqual(cp.reaction_pose("剑被磕偏，右腕一麻，眼睛追住她的扇骨"), "")
        self.assertEqual(cp.reaction_pose("把扇子在手心里转了半圈"), "")  # a fidget is no new pose
        self.assertEqual(cp.reaction_pose("踉跄后退两步，单膝跪下"), "踉跄后退两步，单膝跪下")
        # an object / body part moving off something is not the person's pose (Mac line L02 E01)
        for text in ("箭尖终于离开墙根，转到她身上", "剑尖移开她的咽喉", "脚尖抬离石阶"):
            self.assertEqual(cp.reaction_pose(text), "", text)

    def test_prone_is_a_posture(self):
        self.assertEqual(cp.posture_of("伏在豁口上"), "lying")
        self.assertEqual(cp.posture_of("趴在墙头"), "lying")
        self.assertEqual(cp.posture_of("胸口起伏"), "")
        self.assertEqual(cp.posture_of("埋伏在门后"), "")

    def test_reaction_replaces_the_stale_action_pose_next_shot(self):
        self.assertEqual(self.where(DUEL, "E99-S01-02"), "画面右侧，跃步下劈")
        # before the fix the line shot still had him 「跃步下劈」 from the earlier strike
        self.assertEqual(self.where(DUEL, "E99-S01-03"), "画面右侧，右脚踩住石阶上的户籍卷")

    def test_a_look_keeps_the_pose(self):
        script = DUEL.replace("右脚踩住石阶上的户籍卷，抬头盯住墙上的她", "抬头盯住墙上的她，右腕一麻")
        self.assertEqual(self.where(script, "E99-S01-03"), "画面右侧，跃步下劈")

    def test_the_writers_own_pose_wins(self):
        script = DUEL.replace("姿=阿拾=伏在墙头上", "姿=阿拾=伏在墙头上;陈七=站在石阶下")
        self.assertEqual(self.where(script, "E99-S01-03"), "画面右侧，站在石阶下")
