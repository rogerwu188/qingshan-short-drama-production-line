"""Planned beats that never reached the screen (cluster-2 焚骨宴 E01/E02 final review, 2026-12-05).

Gemini's top findings on both episodes: 「计划的动作节拍没有发生」, 「道具不连贯」, 「对白时静止长镜头不切」.  Traced
causes, each fixed by a general rule:

* the SCENE_CHUNK prompt restated the scene card's opening position for a person whose own shot moves them
  ("Madam Shen is at the center in front of the couch" + "the mistress enters from outside the door"), and held
  their posture for the whole clip -- H3 kept the stated position and skipped the move;
* the planned action sat after the positions and gazes, inside the line's window; it now leads the shot;
* a dialogue shot whose S2 English beat is only "X speaks to Y." lost the writer's visible business;
* a prop whose holder is not in the chunk was listed ("the sewing basket -- in Qiuyan's arms" with no Qiuyan):
  H3 put it in the nearest woman's hands; a prop an on-screen person carries unnamed was not listed (basin -> bowl);
* a listener reaction naming someone not in the chunk was rendered as the on-screen listener's reaction;
* no scene had a push-in (no hardest-line mark, no TURN line) and an S1 re-run after a paid stage dropped the
  director pass altogether;
* Q2 had no question for "the written action did not happen": now ``planned_actions_happen`` -> one redo, capped
  per episode.
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

_ROOT = Path(__file__).resolve().parents[2]
for _p in (_ROOT / "lines" / "nalu" / "runtime" / "tools", _ROOT / "tools", _ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from tools import h3_scene_chunk as hc  # noqa: E402
from tools import h3_provider_english_contract as ec  # noqa: E402
import director_pass as dp  # noqa: E402
import q2_auto_redo as redo  # noqa: E402
import vlm_review_protocol as vrp  # noqa: E402
import video_q2_builder as vqb  # noqa: E402

NAMES = {"CHAR-ASHI": "阿拾", "CHAR-LIU": "刘嬷嬷", "CHAR-QIU": "秋雁", "CHAR-ZHU": "主母"}


def spec(primary="", *, speaker="", visible="", end="", exit_="", people=None):
    perf = {"authored": {"visible": visible, "end": end}} if (visible or end) else {}
    return {"action": {"primary_action": primary, "subject_id": speaker, "performance": perf},
            "role_semantic_disambiguation": {"dialogue_speaker_id": speaker} if speaker else {},
            "continuity": {"exit": exit_, "people": {cid: {"where": w} for cid, w in (people or {}).items()}}}


class MoverTest(unittest.TestCase):
    def test_entrance_walk_and_place_change_are_moves(self):
        self.assertEqual(hc.shot_movers(spec("主母从门外走进来，在小几边站定，抬手拂了一下阿拾肩上的灰。", speaker="CHAR-ZHU"),
                                        NAMES), ["CHAR-ZHU"])
        self.assertEqual(hc.shot_movers(spec("刘嬷嬷对阿拾说出「我来守着吧。」", speaker="CHAR-ASHI",
                                             visible="从人缝里穿过去，盆端得平", end="人在榻前三步站定"), NAMES),
                         ["CHAR-ASHI"])
        # 立在窗边 is a move from 榻边; 立在门内正中 is where the card already has her
        self.assertEqual(hc.shot_movers(spec("人都散了。阿拾立在窗边，摊开手心。", people={"CHAR-ASHI": "榻边最靠里"}),
                                        NAMES), ["CHAR-ASHI"])
        self.assertEqual(hc.shot_movers(spec("刘嬷嬷对沈砚说出「谁敢担干系？」", speaker="CHAR-LIU",
                                             end="没人应，她还站在原地", exit_="手还攥着，人立在门内正中",
                                             people={"CHAR-LIU": "门内正中"}), NAMES), [])

    def test_an_object_stopping_or_a_turn_is_not_a_move(self):
        self.assertEqual(hc.shot_movers(spec("阿拾把铜盆往刘嬷嬷手里递过去，刘嬷嬷的手缩到身后，盆就停在半空。",
                                             speaker="CHAR-ASHI", visible="身子往她那边转"), NAMES), [])

    def test_speaks_only_and_filler(self):
        self.assertTrue(hc._speaks_only("Ashi speaks to Matron Liu."))
        self.assertFalse(hc._speaks_only("Ashi speaks to Shen Yan while her hand rests on her jacket."))
        self.assertTrue(hc._ZH_FILLER.search("刘嬷嬷对阿拾说出「三个时辰了」"))
        self.assertFalse(hc._ZH_FILLER.search("阿拾把铜盆往刘嬷嬷手里递过去"))

    def test_a_listener_reaction_naming_someone_off_screen(self):
        self.assertTrue(hc._names_absent("阿拾：秋雁把针线篓往怀里又抱紧一层", NAMES, ["CHAR-ASHI", "CHAR-LIU"]))
        self.assertFalse(hc._names_absent("阿拾：刘嬷嬷长长吐出一口气", NAMES, ["CHAR-ASHI", "CHAR-LIU"]))


class PostureWordTest(unittest.TestCase):
    def test_kao_as_a_place_is_not_a_lean(self):
        import continuity_plan as cont
        self.assertEqual(cont.posture_of("众人身后靠门"), "")
        self.assertEqual(cont.posture_of("榻边最靠里"), "")
        self.assertEqual(cont.posture_of("靠着廊柱"), "leaning")
        self.assertEqual(cont.posture_of("榻上靠着引枕"), "leaning")


class ChunkPropsTest(unittest.TestCase):
    SPECS = [{"continuity": {
        "people": {"CHAR-ASHI": {"where_en": "Just inside the doorway."}},
        "props": [{"prop_id": "P-PETAL", "what_en": "Three dried petals.", "start": {"holder": "CHAR-ASHI",
                                                                                     "hand": "right"}},
                  {"prop_id": "P-BASKET", "what_en": "A small sewing basket.", "start": {"holder": "CHAR-QIU"}},
                  {"prop_id": "P-SPOON", "what_en": "A spoon.", "start": {"place": "秋雁.怀中",
                                                                          "place_en": "In Qiuyan's arms"}}],
        "held": [{"prop_id": "P-BASIN", "what_en": "A dented brass basin.", "start": {"holder": "CHAR-ASHI",
                                                                                      "hand": "left"}}]}}]

    def test_off_screen_holders_props_are_dropped_and_held_props_listed(self):
        label = {"CHAR-ASHI": "Ashi", "CHAR-QIU": "Qiuyan"}.get
        text, starts = hc.chunk_props(self.SPECS, label, on_screen=["CHAR-ASHI"], zh_names=NAMES)
        self.assertIn("dried petals -- at Ashi's right hand, just inside the doorway", text)
        self.assertIn("dented brass basin -- at Ashi's left hand", text)
        self.assertNotIn("basket", text)
        self.assertNotIn("spoon", text)
        self.assertEqual(set(starts), {"P-PETAL", "P-BASIN"})

    def test_a_mover_places_props_by_the_hand_only(self):
        text, _ = hc.chunk_props(self.SPECS, {"CHAR-ASHI": "Ashi"}.get, on_screen=["CHAR-ASHI"], zh_names=NAMES,
                                 movers=["CHAR-ASHI"])
        self.assertIn("at Ashi's right hand;", text)
        self.assertNotIn("doorway", text)

    def test_legacy_call_is_unchanged(self):
        text, _ = hc.chunk_props(self.SPECS, {"CHAR-ASHI": "Ashi", "CHAR-QIU": "Qiuyan"}.get)
        self.assertIn("basket -- at Qiuyan's hand", text)
        self.assertNotIn("basin", text)


class RedoFindingTest(unittest.TestCase):
    def test_beat_missing_is_a_capped_same_start_frame_redo(self):
        self.assertEqual(vrp.VLM_OBJECTIVE_FAILURES, redo.VLM_QUESTION_FAILURES)
        self.assertIn("planned_actions_happen", vrp.QUESTIONNAIRES["video_q2"])
        self.assertIn("planned_actions_happen", vqb.GATE_QUESTIONS[vqb.ACTION_GATE])
        self.assertFalse(redo.needs_own_keyframe(["beat_missing"]))
        self.assertIn("beat_missing", ec.REDO_FINDING_SENTENCES)
        self.assertTrue(hc._redo_sentences({"h3_redo_findings": ["beat_missing"]}))
        rows = {u: {"beat_missing": {"status": "FAIL"}} for u in ("VU-1", "VU-2")}
        rows["VU-3"] = {"wrong_face": {"status": "FAIL"}, "beat_missing": {"status": "FAIL"}}
        cost = {"VU-1": 9, "VU-2": 8, "VU-3": 11}.get
        out = redo.plan(rows, {}, headroom=1000, unit_cost=cost, unit_order=["VU-1", "VU-2", "VU-3"])
        self.assertEqual([r["unit_id"] for r in out["selected"]], ["VU-3", "VU-1"])  # VU-3 is a cast redo anyway
        self.assertEqual([(r["unit_id"], r["reason"]) for r in out["skipped"]], [("VU-2", "BEAT_REDO_EPISODE_CAP")])
        # a beat redo already spent earlier in the episode counts against the cap
        spent = {"VU-9": {"failures": ["beat_missing"], "cost": 9}}
        out = redo.plan({"VU-1": rows["VU-1"]}, spent, headroom=1000, unit_cost=cost, unit_order=["VU-1"])
        self.assertEqual(out["selected"], [])


def _push_contract():
    def shot(sid, line="", role="LINE"):
        return {"shot_id": sid, "scene_id": "E05-S01", "target_seconds": 4.0,
                "prompt_spec": {"dialogue": line, "beat_role": role,
                                "cast": [{"character_id": "CHAR-A", "face_visibility": "FRONT_FACE_VISIBLE"}],
                                "camera_plan": {"shot_scale": "MEDIUM_CLOSE_UP", "motion_family": "LOCKED",
                                                "motion_direction": "NONE"},
                                "role_semantic_disambiguation": {"dialogue_speaker_id": "CHAR-A" if line else ""},
                                "action": {"subject_id": "CHAR-A"}}}
    return {"episode": "E05", "craft_profile": "BILI_V1",
            "character_entities": [{"character_id": "CHAR-A", "canonical_name": "阿甲"}],
            "shots": [shot("E05-S01-01", "阿甲：走。"), shot("E05-S01-02", "阿甲：这屋里的账，我记你头上。"),
                      shot("E05-S01-03", "阿甲：好。")]}


class DirectorPushTest(unittest.TestCase):
    def test_a_scene_without_marks_still_gets_its_one_push(self):
        out, report = dp.direct(_push_contract(), force=True)
        pushes = [a for a in report["applied"] if a.startswith("PUSH_IN:")]
        self.assertEqual(pushes, ["PUSH_IN:E05-S01-02"])  # the longest line
        self.assertNotIn("PUSH_IN_UNMARKED:E05-S01", report["advisories"])

    def test_s1_redirects_a_recompiled_contract_before_s5_only(self):
        import nalu_pipeline as npl
        for directed, s5, expect in ((False, "", "PASS"), (True, "", "SKIPPED_PAID_STAGE_RAN"),
                                     (False, "PASS", "SKIPPED_PAID_STAGE_RAN")):
            with tempfile.TemporaryDirectory() as d:
                d = Path(d)
                c = _push_contract()
                if directed:
                    c["director_pass"] = {"status": "PASS"}
                path = d / "E05_GENERATION_CONTRACT_v1.json"
                path.write_text(json.dumps(c, ensure_ascii=False), encoding="utf-8")
                path.with_name(path.stem + ".pre_director.json").write_text("{}", encoding="utf-8")
                state = d / "state.json"
                state.write_text(json.dumps({"stages": {"S4": {"status": "PASS"}, "S5": {"status": s5}}}))
                (d / "logs").mkdir()
                ctx = SimpleNamespace(episode="E05", run_id="r1", craft_profile="BILI_V1")
                p = SimpleNamespace(contract=path, logs=d / "logs", state=state)
                with mock.patch.object(npl, "s1_pacing_in_flight", lambda _p: True):
                    row, _ = npl.s1_director_pass(ctx, p)
                self.assertEqual(row["status"], expect, (directed, s5))


if __name__ == "__main__":
    unittest.main()


class DeclaredPostureChangeIsNoHold(unittest.TestCase):
    """Mac line L03 E01 VU-003 (2026-12-08): 姿=Diego=站→跪地 with no start posture for him rendered "Diego stays
    kneeling" for the whole chunk while a knee strike drops him to his knees."""

    def test_changer_gets_no_hold(self):
        specs = [{"continuity": {"people": {"D": {"where": "贴在她右肩后半步"}, "G": {"where": "站在桌边"}},
                                 "posture_changes": {"D": {"from": "standing", "to": "kneeling"}},
                                 "state": {"start": {"people": {"D": {"posture": ""}, "G": {"posture": "standing"}}},
                                           "end": {"people": {"D": {"posture": "kneeling"},
                                                              "G": {"posture": "standing"}}}}}}]
        holds = hc.posture_holds(specs, ["D", "G"], set(), {"D": "Diego", "G": "Graziana"})
        self.assertEqual(holds, ["Graziana stays standing"])


class AuthoredBusinessBesideRealAction(unittest.TestCase):
    """Mac line L03 E01 S03-18..21 (2026-12-08): a real lead action (raises the gun) made the chunk drop the writer's
    @演 做 / 收 (the trigger pull, the knife cut, the closing eyes)."""

    def test_rows_added_once(self):
        perf = {"authored_en": {"visible": "He lowers the gun barrel, aims, and pulls the trigger.",
                                "end": "His eyes close, and his hand drops."}}
        rows = hc.authored_business_rows(perf, "Loki moves his gun from the table to Alessandro.", "Loki")
        self.assertEqual(rows, ["While Loki speaks, he lowers the gun barrel, aims, and pulls the trigger.",
                                "By the end of Loki's line, his eyes close, and his hand drops."])
        # the filler branch already used them as the act: nothing repeated
        act = "Loki: He lowers the gun barrel, aims, and pulls the trigger; His eyes close, and his hand drops"
        self.assertEqual(hc.authored_business_rows(perf, act, "Loki"), [])
        self.assertEqual(hc.authored_business_rows(perf, "x", ""), [])
