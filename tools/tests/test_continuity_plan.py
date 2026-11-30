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
