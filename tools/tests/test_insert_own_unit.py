"""INSERT_OWN_UNIT_V1 (焚骨宴 E10 on cluster-2 .11, 2026-12-11).

E10-S02-06 is a POV insert of the account slip (cast=[], CLOSE_UP, 2 s) and E10-S02-07 is Ashi's reaction (2 s).  The
CAMERA_GRAMMAR_V1 partition put both into E10-VU-014, because two padded 2 s units cost more than one merged 4 s unit.
The unit's take starts on the insert's keyframe, which has nobody in it.  The prompt then asked for "Picture 1 showing
Ashi facing the camera", exactly one person and no cuts, which contradicts the keyframe.  The insert's own keyframe
prompt also said 头肩 / 人物占满画面 for a frame with nobody in it.

Shots below carry the real E10 values (ids, durations, scales, transition modes, key moments, cast).  Offline, free.
"""
from __future__ import annotations

import sys
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for _p in (str(ROOT), str(ROOT / "tools")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from tools import build_video_unit_grouping_spec as gs  # noqa: E402
from tools import camera_grammar_policy as cgp  # noqa: E402

GRAMMAR = {"camera_grammar": "CAMERA_GRAMMAR_V1"}


def _shot(sid, seconds, scale, cast, key=None, dialogue="", lip=""):
    spec = {"camera_plan": {**GRAMMAR, "shot_scale": scale}, "dialogue": dialogue,
            "cast": [{"character_id": c, "face_visibility": v} for c, v in cast],
            "role_semantic_disambiguation": {"lip_owner_id": lip} if lip else {}}
    if key:
        spec["continuity"] = {"key_moment": key}
    return {"shot_id": sid, "scene_id": "E10-S02", "duration_seconds": seconds, "shot_size": scale,
            "incoming_transition_mode": "CONTINUOUS_ACTION", "prompt_spec": spec}


def e10_s02_05_to_08():
    return [
        _shot("E10-S02-05", 4.0, "MEDIUM", [("CHAR-ASHI", "FRONT_FACE_VISIBLE"), ("CHAR-HOUYE", "THREE_QUARTER_BUST")],
              {"role": "LOOK", "seer": "CHAR-ASHI"}, dialogue="阿拾：就这个记号。", lip="CHAR-ASHI"),
        _shot("E10-S02-06", 2.0, "CLOSE_UP", [], {"role": "POV_INSERT", "seer": "CHAR-ASHI", "prop": "对牌"}),
        _shot("E10-S02-07", 2.0, "MEDIUM", [("CHAR-ASHI", "FRONT_FACE_VISIBLE")], {"role": "REACTION",
                                                                                   "seer": "CHAR-ASHI"}),
        _shot("E10-S02-08", 4.0, "MEDIUM", [("CHAR-HOUYE", "FRONT_FACE_VISIBLE"),
                                            ("CHAR-ASHI", "BACK_AND_SHOULDERS_ONLY")],
              dialogue="沈彻：押痕留着。", lip="CHAR-HOUYE"),
    ]


class InsertOwnUnit(unittest.TestCase):
    def test_e10_insert_and_reaction_are_separate_units(self):
        groups = gs.partition_scene(e10_s02_05_to_08(), model="MiniMax-H3", cut_grammar=True)
        ids = [[s["shot_id"] for s in g] for g in groups]
        self.assertIn(["E10-S02-06"], ids)
        self.assertIn(["E10-S02-07"], ids)
        for g in groups:
            self.assertFalse(gs.insert_with_people(g), [s["shot_id"] for s in g])

    def test_insert_detection(self):
        shots = e10_s02_05_to_08()
        self.assertTrue(gs.insert_shot(shots[1]))
        self.assertFalse(gs.insert_shot(shots[2]))
        # an empty close-up without a key moment is an insert too; an empty wide (a room a person enters) is not
        self.assertTrue(gs.insert_shot(_shot("X", 2.0, "EXTREME_CLOSE_UP", [])))
        self.assertFalse(gs.insert_shot(_shot("Y", 2.0, "WIDE", [])))

    def test_two_inserts_may_share_a_unit(self):
        a = _shot("A", 2.0, "CLOSE_UP", [], {"role": "POV_INSERT"})
        b = _shot("B", 2.0, "CLOSE_UP", [], {"role": "POV_INSERT"})
        self.assertFalse(gs.insert_with_people([a, b]))


class ObjectFraming(unittest.TestCase):
    def test_empty_close_up_frames_the_object(self):
        rule = cgp.fixed_element_rule("CLOSE_UP", people=False)
        self.assertNotIn("头肩", rule["picture_range_zh"])
        self.assertNotIn("人物占满", rule["picture_range_zh"])
        self.assertIn("画面内无人物", rule["picture_range_zh"])
        self.assertNotIn("head and shoulders", rule["picture_range_en"])
        self.assertNotIn("the person", rule["rule_en"])

    def test_people_default_unchanged(self):
        self.assertEqual(cgp.fixed_element_rule("CLOSE_UP")["picture_range_zh"], cgp.PICTURE_RANGE["CLOSE_UP"][0])

    def test_keyframe_lines(self):
        sys.path.insert(0, str(ROOT / "lines" / "nalu" / "runtime" / "tools"))
        import build_keyframe_manifest as bkm  # noqa: PLC0415

        class _Inputs:
            contract = {"camera_grammar_policy": "CAMERA_GRAMMAR_V1"}
            episode = "E10"

        shot = {"shot_size": "CLOSE_UP"}
        with unittest.mock.patch.object(cgp, "active", return_value=True):
            empty = bkm.keyframe_framing_rule(_Inputs(), shot, {"cast": []})
            person = bkm.keyframe_framing_rule(_Inputs(), shot, {"cast": [{"character_id": "CHAR-ASHI"}]})
        self.assertNotIn("头肩", empty["picture_range_zh"])
        self.assertIn("头肩", person["picture_range_zh"])
        self.assertIn("物件占满画面", bkm.fixed_elements_prompt_line(empty, "FIXED-1"))
        self.assertIn("人物占满画面", bkm.fixed_elements_prompt_line(person, "FIXED-1"))


if __name__ == "__main__":
    import unittest.mock  # noqa: F401
    unittest.main()


class InsertNoCarriedBody(unittest.TestCase):
    """INSERT_NO_CARRIED_BODY_V1 (焚骨宴 E10-S02-06): the object insert's first frame was 「承上一拍动作：一根指头按在断口
    痕旁边，没有移开」 while its prompt said no person, no hands.  A frame with nobody in it starts on the thing seen."""

    def test_empty_insert_starts_on_the_thing_seen(self):
        sys.path[:0] = [str(ROOT / "tools" / "tests"), str(ROOT / "lines" / "nalu" / "runtime" / "tools")]
        import test_continuity_plan as tcp  # noqa: PLC0415
        script = tcp.SCRIPT.replace("@关键 看见=铜镜里是她自己的新脸 | 谁=阿拾 | 反应=呼吸停了一拍",
                                    "@关键 看见=户籍卷角上压出半圈断口痕 | 谁=阿拾 | 反应=手指在痕上收紧了一下")
        shots = {s["shot_id"]: s for s in tcp.compile_(script)["contract"]["shots"]}
        insert = shots["E99-S01-03"]
        self.assertEqual(insert["prompt_spec"]["cast"], [])
        self.assertEqual((insert["prompt_spec"].get("continuity") or {}).get("key_moment", {}).get("role"),
                         "POV_INSERT")
        self.assertNotIn("承上一拍", insert["entry_state"])
        self.assertNotIn("阿拾", insert["entry_state"])
        self.assertIn("断口痕", insert["entry_state"])
        self.assertNotIn("entry_carried_from", insert["prompt_spec"]["continuity"])

    def test_seer_in_frame_insert_still_carries(self):
        sys.path[:0] = [str(ROOT / "tools" / "tests"), str(ROOT / "lines" / "nalu" / "runtime" / "tools")]
        import test_continuity_plan as tcp  # noqa: PLC0415
        shots = {s["shot_id"]: s for s in tcp.compile_()["contract"]["shots"]}
        self.assertEqual(shots["E99-S01-03"]["prompt_spec"]["continuity"]["entry_carried_from"], "E99-S01-02")


class PartialBodyInsert(unittest.TestCase):
    """PARTIAL_BODY_INSERT_V1: an insert whose seen text names a finger / hand but no person is that person's hands
    only (face out of frame), never an empty frame whose prompt says no hands; it keeps its own unit."""

    def _compile(self, seen):
        sys.path[:0] = [str(ROOT / "tools" / "tests"), str(ROOT / "lines" / "nalu" / "runtime" / "tools")]
        import test_continuity_plan as tcp  # noqa: PLC0415
        script = tcp.SCRIPT.replace("@关键 看见=铜镜里是她自己的新脸 | 谁=阿拾 | 反应=呼吸停了一拍",
                                    f"@关键 看见={seen} | 谁=阿拾 | 反应=手指在痕上收紧了一下")
        return {s["shot_id"]: s for s in tcp.compile_(script)["contract"]["shots"]}

    def test_fingertip_insert_is_hands_only(self):
        insert = self._compile("一根指头按在户籍卷的断口痕旁边")["E99-S01-03"]
        self.assertEqual([(r["character_id"], r["face_visibility"]) for r in insert["prompt_spec"]["cast"]],
                         [("CHAR-A", "HANDS_ONLY_FACE_OUT_OF_FRAME")])
        self.assertTrue(gs.insert_shot(insert))

    def test_pure_object_insert_stays_empty(self):
        self.assertEqual(self._compile("户籍卷角上压出半圈断口痕")["E99-S01-03"]["prompt_spec"]["cast"], [])

    def test_hands_only_insert_never_shares_a_take_with_a_face(self):
        hands = _shot("H", 2.0, "CLOSE_UP", [("CHAR-ASHI", "HANDS_ONLY_FACE_OUT_OF_FRAME")], {"role": "POV_INSERT"})
        face = _shot("F", 2.0, "MEDIUM", [("CHAR-ASHI", "FRONT_FACE_VISIBLE")], {"role": "REACTION"})
        self.assertTrue(gs.insert_with_people([hands, face]))
        groups = gs.partition_scene([hands, face], model="MiniMax-H3", cut_grammar=True)
        self.assertEqual([[s["shot_id"] for s in g] for g in groups], [["H"], ["F"]])


class InFlightEmptyFrameEntry(unittest.TestCase):
    """S2 applies INSERT_NO_CARRIED_BODY_V1 to a contract compiled before the compiler fix (an in-flight episode never
    recompiles after its paid stages): the real E10-S02-06 values."""

    def setUp(self):
        sys.path.insert(0, str(ROOT / "lines" / "nalu" / "runtime" / "tools"))
        import build_nalu_preproduction as bnp  # noqa: PLC0415
        self.bnp = bnp
        self.spec = {"cast": [], "continuity": {"key_moment": {
            "role": "POV_INSERT", "seer": "CHAR-ASHI", "prop": "对牌",
            "seen": "凭记纸角压出半圈乌木的断口痕，痕上还带着一道火烧的印"}}}

    def test_e10_s02_06(self):
        entry = self.bnp.empty_frame_entry(self.spec, "承上一拍动作：一根指头按在断口痕旁边，没有移开",
                                           "凭记纸角压出半圈乌木的断口痕，痕上还带着一道火烧的印。")
        self.assertEqual(entry, "凭记纸角压出半圈乌木的断口痕，痕上还带着一道火烧的印")

    def test_people_in_frame_keep_the_carry(self):
        spec = {**self.spec, "cast": [{"character_id": "CHAR-ASHI", "face_visibility": "HANDS_ONLY_FACE_OUT_OF_FRAME"}]}
        carried = "承上一拍动作：一根指头按在断口痕旁边，没有移开"
        self.assertEqual(self.bnp.empty_frame_entry(spec, carried, "x"), carried)

    def test_authored_entry_kept(self):
        self.assertEqual(self.bnp.empty_frame_entry(self.spec, "动作进行中：纸角被风掀起", "x"), "动作进行中：纸角被风掀起")


class QaChecksTheS2Entry(unittest.TestCase):
    def test_kf_entry_is_the_s2_entry(self):
        sys.path.insert(0, str(ROOT / "lines" / "nalu" / "runtime" / "tools"))
        import prompt_batch_qa as pbq  # noqa: PLC0415
        shot = {"entry_state": "承上一拍动作：一根指头按在断口痕旁边，没有移开",
                "completion_state": "凭记纸角压出半圈乌木的断口痕，痕上还带着一道火烧的印。",
                "prompt_spec": {"cast": [], "continuity": {"key_moment": {
                    "role": "POV_INSERT", "seen": "凭记纸角压出半圈乌木的断口痕，痕上还带着一道火烧的印"}}}}
        self.assertEqual(pbq._empty_frame_entry(shot), "凭记纸角压出半圈乌木的断口痕，痕上还带着一道火烧的印")
        shot["prompt_spec"]["cast"] = [{"character_id": "CHAR-ASHI", "face_visibility": "FRONT_FACE_VISIBLE"}]
        self.assertEqual(pbq._empty_frame_entry(shot), shot["entry_state"])
