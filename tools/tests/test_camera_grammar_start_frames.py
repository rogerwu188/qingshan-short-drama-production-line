"""CAMERA_GRAMMAR_V1 start frames (line owner 2026-10-24, lab Holmes E03 VU-001/002/007).

1. keyframe framing vs required fixed elements (scale-aware prompt line + Q1 question);
2. speaking units: off-lens eyeline toward the listener's side (renderer clause + keyframe line, 2026-10-26);
3. a speaking unit only takes the previous tail as start frame when the objective speaker check accepts it;
4. a controlled redo after an objective speaker-framing / face-count FAIL switches to an own keyframe.
Unstamped contracts are unchanged.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
TOOLS = ROOT / "lines" / "nalu" / "runtime" / "tools"
for _p in (TOOLS, ROOT / "tools", ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import build_keyframe_manifest as bkm  # noqa: E402
import camera_grammar_policy as cg  # noqa: E402
import nalu_pipeline as npl  # noqa: E402
import video_q2_builder as q2  # noqa: E402
import vlm_review_protocol as vrp  # noqa: E402
from tools import h3_provider_prompt_renderer as h3  # noqa: E402

STAMPED = {"episode": "E03", "camera_grammar_policy": "CAMERA_GRAMMAR_V1"}
LEGACY = {"episode": "E03", "camera_grammar_policy": "LEGACY_FORCED_MOTION"}
IDS = "FIXED-1；FIXED-2；FIXED-3；FIXED-4；FIXED-5"
W = 768.0


class FixedElementRuleTests(unittest.TestCase):
    def test_scoped_map_context_preserves_authored_visible_and_offscreen_requirements(self):
        plan = {"shot_scale": "WIDE", "start_framing":
                "双人全身固定画框，近处地面须可见；高处巨石在画外。"}
        scope = cg.mapped_fixed_element_scope(plan)
        rule = cg.fixed_element_rule("WIDE", scope=scope, camera_plan=plan)
        self.assertEqual(rule["mode"], "AUTHOR_FRAME_SCOPE")
        self.assertEqual(rule["authored_start_framing"], plan["start_framing"])
        self.assertEqual(rule["mapped_element_scope"]["source"], "GLOBAL_SPACE_MAP_ZONE_MEMBERSHIP")
        line = bkm.fixed_elements_prompt_line(rule, "FIXED-GROUND；FIXED-ROCK")
        self.assertIn("FIXED-GROUND；FIXED-ROCK", line)  # topology is not deleted
        self.assertIn("不是本镜必见清单", line)
        self.assertIn("明确要求可见的元素须可见", line)
        self.assertIn("明确画外的元素不入画", line)
        self.assertNotIn("必须全部出现", line)
        actual = bkm.keyframe_framing_rule(SimpleNamespace(contract=STAMPED, episode="E03"),
            {"shot_size": "WIDE"}, {"camera_plan": plan}, {"fixed_element_scope": scope})
        self.assertEqual(actual, rule)
        # A legacy task stays legacy even when its writer happens to have a camera plan.
        self.assertEqual(bkm.keyframe_framing_rule(SimpleNamespace(contract=STAMPED, episode="E03"),
            {"shot_size": "WIDE"}, {"camera_plan": plan})["mode"], "ALL_MAPPED")

    def test_scope_requires_the_exact_authored_camera_source(self):
        plan = {"start_framing": "高处巨石在画外"}
        scope = cg.mapped_fixed_element_scope(plan)
        self.assertIsNone(cg.mapped_fixed_element_scope({}))
        for bad_scope, bad_plan in ((scope, {}),
                (scope, {"start_framing": "高处巨石须可见"}),
                ({**scope, "source": "MODEL_GUESSED_VISIBLE"}, plan)):
            with self.subTest(scope=bad_scope, plan=bad_plan), self.assertRaisesRegex(
                    ValueError, "FIXED_ELEMENT_SCOPE_SOURCE_MISMATCH"):
                cg.fixed_element_rule("WIDE", scope=bad_scope, camera_plan=bad_plan)

    def test_real_subspace_builder_marks_context_without_removing_topology(self):
        from tools.tests.test_spatial_dialogue_contract import AuthoredMapBlockingTests
        import build_nalu_preproduction as pre
        contract, gsm, _mapping = AuthoredMapBlockingTests().fixture()
        gsm["space_maps"][0]["rooms"][0]["fixed_elements"] = [
            {"element_id": "FIXED-GROUND", "zone_id": "ZONE-1", "position": [2, 5]},
            {"element_id": "FIXED-ROCK", "zone_id": "ZONE-1", "position": [8, 8]}]
        contract["camera_grammar_policy"] = "CAMERA_GRAMMAR_V1"
        for shot in contract["shots"]:
            shot["prompt_spec"]["camera_plan"] = {"start_framing": "平地双人全身；远处高台在画外。"}
        tasks, _ = pre.build_subspace_tasks(contract, pre.SpaceIndex(gsm), "E99")
        for shot, task in zip(contract["shots"], tasks):
            sub = task["subspace_layout"]
            self.assertTrue(sub["visible_fixed_element_ids"])
            self.assertEqual(sub["fixed_element_scope"], cg.mapped_fixed_element_scope(
                shot["prompt_spec"]["camera_plan"]))
        contract["camera_grammar_policy"] = "LEGACY_FORCED_MOTION"
        legacy, _ = pre.build_subspace_tasks(contract, pre.SpaceIndex(gsm), "E99")
        for current, old in zip(tasks, legacy):
            self.assertEqual(current["subspace_layout"]["visible_fixed_element_ids"],
                             old["subspace_layout"]["visible_fixed_element_ids"])
            self.assertNotIn("fixed_element_scope", old["subspace_layout"])

    def test_q1_reads_same_manifest_scope_and_keeps_unmarked_legacy_rules(self):
        import nalu_qa_common as nqa
        plan = {"start_framing": "平地全身；高处巨石在画外。"}
        scope = cg.mapped_fixed_element_scope(plan)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            exp = object.__new__(nqa.Expectations)
            exp.episode, exp.contract = "E03", STAMPED
            exp.p = SimpleNamespace(anchor_plan=root / "anchors.json", preprod=root,
                                    keyframe=lambda sid: root / f"{sid}.png")
            exp.shots = {"S1": {"shot_size": "WIDE", "prompt_spec": {"camera_plan": plan}}}
            exp.units = {"U1": {"editorial_shot_ids": ["S1"]}}
            exp.character_name_to_id = lambda: {}
            exp.seq19_expectations = lambda *_: {}
            manifest = root / "E03_KEYFRAME_IMAGE_MANIFEST_V1.json"
            for marked in (True, False):
                sub = {"fixed_element_scope": scope} if marked else {}
                manifest.write_text(json.dumps({"tasks": [{"shot_id": "S1", "subspace_layout": sub}]}))
                rule = exp.keyframe_items()[0]["expectations"]["fixed_element_rule"]
                expected = cg.fixed_element_rule("WIDE", scope=scope if marked else None, camera_plan=plan)
                self.assertEqual(rule, expected)
            self.assertIn("AUTHOR_FRAME_SCOPE", vrp.SCALE_AWARE_SPACE_ANCHORS_QUESTION)
            self.assertIn("explicitly required elements must show", vrp.SCALE_AWARE_SPACE_ANCHORS_QUESTION)
            self.assertIn("explicitly offscreen elements must stay offscreen", vrp.SCALE_AWARE_SPACE_ANCHORS_QUESTION)

    def test_modes_by_scale(self):
        for scale in ("CLOSE_UP", "EXTREME_CLOSE_UP", "MEDIUM_CLOSE_UP", "medium close-up"):
            self.assertEqual(cg.fixed_element_rule(scale)["mode"], "NONE_REQUIRED", scale)
        self.assertEqual(cg.fixed_element_rule("MEDIUM")["mode"], "AT_MOST_TWO")
        self.assertEqual(cg.fixed_element_rule("MEDIUM")["max_required"], 2)
        for scale in ("WIDE", "MEDIUM_WIDE", "FULL", "", None):
            self.assertEqual(cg.fixed_element_rule(scale)["mode"], "ALL_MAPPED", scale)
        self.assertIn("mid-chest up", cg.fixed_element_rule("MEDIUM_CLOSE_UP")["picture_range_zh"])

    def test_prompt_line_is_legacy_when_unstamped(self):
        self.assertEqual(bkm.fixed_elements_prompt_line(None, IDS),
                         f"可见固定元素（必须全部出现且相对位置与拓扑图一致）：{IDS}")
        wide = bkm.fixed_elements_prompt_line(cg.fixed_element_rule("WIDE"), IDS)
        self.assertEqual(wide, bkm.fixed_elements_prompt_line(None, IDS))
        close = bkm.fixed_elements_prompt_line(cg.fixed_element_rule("MEDIUM_CLOSE_UP"), IDS)
        self.assertIn("不要求出现", close)
        self.assertNotIn("必须全部出现", close)
        self.assertIn("最多出现其中 2 件", bkm.fixed_elements_prompt_line(cg.fixed_element_rule("MEDIUM"), IDS))

    def test_framing_rule_only_for_stamped_contracts(self):
        shot = {"shot_size": "MEDIUM_CLOSE_UP"}
        stamped = SimpleNamespace(contract=STAMPED, episode="E03")
        legacy = SimpleNamespace(contract=LEGACY, episode="E03")
        self.assertEqual(bkm.keyframe_framing_rule(stamped, shot, {})["mode"], "NONE_REQUIRED")
        self.assertIsNone(bkm.keyframe_framing_rule(legacy, shot, {}))

    def test_q1_question_is_scale_aware_only_for_rule_carrying_items(self):
        legacy_q = vrp.QUESTIONNAIRES["keyframe"]["space_anchors_match"]["question"]
        self.assertIn("mapped fixed elements in their", legacy_q)
        self.assertIn("require NO mapped fixed element", vrp.SCALE_AWARE_SPACE_ANCHORS_QUESTION)

        class Exp:
            def __init__(self, _ep, rule):
                self.shots, self.library, self.rule = {}, {}, rule
                self.contract = {}
            def character_ids(self): return []
            def character_name_to_id(self): return {}
            def forbidden_terms(self): return []
            def identity_subjects(self): return []
            def keyframe_items(self):
                exp = {"shot_size": "MEDIUM_CLOSE_UP"}
                if self.rule:
                    exp["fixed_element_rule"] = cg.fixed_element_rule("MEDIUM_CLOSE_UP")
                return [{"item_id": "S1", "unit_id": "U1", "media_path": "/nonexistent.png", "expectations": exp}]

        with tempfile.TemporaryDirectory() as d:
            for rule, expected in ((True, vrp.SCALE_AWARE_SPACE_ANCHORS_QUESTION), (False, legacy_q)):
                with mock.patch.object(vrp, "Expectations", lambda ep, r=rule: Exp(ep, r)), \
                        mock.patch.object(vrp, "QaPaths", lambda ep: SimpleNamespace()):
                    req = vrp.build_request("keyframe", "E03", out=Path(d) / f"{rule}.json")
                self.assertEqual(req["questionnaire"]["space_anchors_match"]["question"], expected)
            self.assertEqual(vrp.QUESTIONNAIRES["keyframe"]["space_anchors_match"]["question"], legacy_q)


class SpeakerGazeClauseTests(unittest.TestCase):
    """Off-lens eyeline toward the listener's side (line owner 2026-10-26, lab Holmes E05)."""

    @staticmethod
    def unit(speaker="CHAR-HELEN", listener="CHAR-HOLMES", listener_name="Holmes", **role_extra):
        role = {"dialogue_speaker_id": speaker, "dialogue_listener_id": listener,
                "dialogue_listener": listener_name, **role_extra}
        return {"character_entities": [{"character_id": "CHAR-HELEN", "canonical_name": "Helen"},
                                       {"character_id": "CHAR-HOLMES", "canonical_name": "Holmes"}],
                "ordered_prompt_specs": [{"role_semantic_disambiguation": role}]}

    def test_shot_and_reverse_look_to_opposite_sides(self):
        helen = h3.speaker_gaze_clause(self.unit(), {"character_id": "CHAR-HELEN", "provider_entity_label": "Helen",
                                                     "visible_speaker": True})
        holmes = h3.speaker_gaze_clause(self.unit("CHAR-HOLMES", "CHAR-HELEN", "Helen"),
                                        {"character_id": "CHAR-HOLMES", "provider_entity_label": "Holmes",
                                         "visible_speaker": True})
        self.assertEqual(helen, "Helen looks just off the lens to the right, at Holmes, never into the camera; "
                                "the camera does not follow the gaze.")
        self.assertEqual(holmes, "Holmes looks just off the lens to the left, at Helen, never into the camera; "
                                 "the camera does not follow the gaze.")

    def test_declared_side_wins_and_unknown_listener_is_generic(self):
        binding = {"character_id": "CHAR-HELEN", "provider_entity_label": "Helen", "visible_speaker": True}
        declared = h3.speaker_gaze_clause(self.unit(dialogue_listener_screen_side="SCREEN_LEFT"), binding)
        self.assertIn("to the left, at Holmes", declared)
        anonymous = h3.speaker_gaze_clause(self.unit(listener="", listener_name="霍"), binding)
        self.assertIn(", at the other person, never into the camera", anonymous)
        self.assertEqual(h3.speaker_gaze_clause(self.unit(), {**binding, "visible_speaker": False}), "")

    def test_policy_side_rules(self):
        self.assertEqual(cg.speaker_gaze_side("B", "A")["side"], "left")
        self.assertEqual(cg.speaker_gaze_side("A", "B")["side"], "right")
        self.assertEqual(cg.speaker_gaze_side("A", "B", declared="left")["method"], "DECLARED_LISTENER_SIDE")
        self.assertEqual(cg.speaker_gaze_side("B", None, cast_ids=["A", "B"])["side"], "left")
        self.assertIn("镜头右侧", cg.keyframe_eyeline_line("海伦", "right", "Holmes"))
        self.assertIn("not looking into the lens", cg.keyframe_eyeline_line("Helen", "left"))

    def test_keyframe_eyeline_only_for_stamped_visible_speaker(self):
        rule = cg.fixed_element_rule("MEDIUM_CLOSE_UP")
        role = {"dialogue_speaker_id": "CHAR-HELEN", "dialogue_speaker": "Helen",
                "dialogue_listener_id": "CHAR-HOLMES", "dialogue_listener": "Holmes"}
        spec = {"dialogue": "Helen：It goes to the housekeeper's room."}
        line = bkm.keyframe_eyeline(rule, role, spec, ["CHAR-HELEN"], {})
        self.assertIn("镜头右侧", line)
        self.assertIn("eyes just off-camera to the right, not looking into the lens", line)
        self.assertEqual(bkm.keyframe_eyeline(None, role, spec, ["CHAR-HELEN"], {}), "")  # unstamped
        self.assertEqual(bkm.keyframe_eyeline(rule, role, {"dialogue": ""}, ["CHAR-HELEN"], {}), "")
        self.assertEqual(bkm.keyframe_eyeline(rule, role, spec, ["CHAR-HOLMES"], {}), "")  # speaker offscreen

    def test_v2_renders_clause_only_for_stamped_units(self):
        sys.path.insert(0, str(ROOT / "tools" / "tests"))
        import test_h3_director_prompt_v2 as v2t
        text, _ = v2t.render()
        self.assertIn("looks just off the lens to the", text)
        self.assertIn("never into the camera; the camera does not follow the gaze.", text)
        legacy, _ = v2t.render(style=False, director=False)
        self.assertNotIn("does not follow", legacy)


def solo(fv="FRONT_VISIBLE", line="Helen：My name is Helen Stoner.", shot="S1"):
    return {"editorial_shot_ids": [shot],
            "cast": [{"shot_id": shot, "character": "Helen", "character_id": "CHAR-HELEN",
                      "screen_slot": "SLOT_1", "face_visibility": fv}],
            "expected_dialogue": [{"shot_id": shot, "spoken_text": line}] if line else []}


def frame(*boxes):
    return {"width": W, "faces": [{"bbox": [x1, 400.0, x2, 560.0]} for x1, x2 in boxes]}


class StartFrameVerdictTests(unittest.TestCase):
    def test_centred_speaker_accepted(self):
        v = q2.start_frame_speaker_verdict(solo(), frame((300.0, 470.0)))
        self.assertEqual((v["status"], v["verdict"], v["reasons"]), ("MEASURED", "ACCEPT", []))

    def test_missing_edge_cut_or_extra_face_rejected(self):
        cases = {"NO_FACE_DETECTED": frame(),
                 "FACE_CUT_AT_EDGE": frame((-60.0, 100.0)),
                 "START_FRAME_FACE_TOUCHES_EDGE": frame((-4.8, 213.5)),     # E03 VU-005 tail
                 "START_FRAME_FACE_CENTRE_AT_EDGE": frame((26.7, 211.1))}   # E03 VU-002 tail
        for reason, f in cases.items():
            v = q2.start_frame_speaker_verdict(solo(), f)
            self.assertEqual(v["verdict"], "REJECT", reason)
            self.assertIn(reason, v["reasons"])
        v = q2.start_frame_speaker_verdict(solo(), {"width": W, "faces": [
            {"bbox": [300.0, 400.0, 470.0, 560.0], "similarity": {"CHAR-HELEN": 0.8}},
            {"bbox": [500.0, 400.0, 600.0, 560.0], "similarity": {"CHAR-HELEN": 0.05}}]})
        self.assertIn("FACE_COUNT_EXCEEDS_DECLARED:2>1", v["reasons"])

    def test_non_speaking_units_keep_the_tail(self):
        for exp in (solo(line=None), solo(fv="OFFSCREEN_VOICE_ONLY"), solo(fv="BACK_TO_CAMERA")):
            v = q2.start_frame_speaker_verdict(exp, frame())
            self.assertEqual((v["status"], v["verdict"]), ("NOT_APPLICABLE", "ACCEPT"))

    def test_scoped_to_first_shot(self):
        exp = {"editorial_shot_ids": ["S1", "S2"],
               "cast": solo(shot="S1", line=None)["cast"] + solo(shot="S2")["cast"],
               "expected_dialogue": solo(shot="S2")["expected_dialogue"]}
        scoped = q2.first_shot_expectations(exp)
        self.assertEqual(q2.start_frame_speaker_verdict(scoped, frame())["status"], "NOT_APPLICABLE")
        with mock.patch.object(q2, "detect_unit_faces") as detect:
            row = q2.check_start_frame("E03", "U2", Path("/nonexistent.png"), expectations=exp)
        detect.assert_not_called()
        self.assertEqual(row["verdict"], "ACCEPT")


class PipelineFixture:
    def __init__(self, tmp: Path, contract: dict, derived: bool = True):
        self.tmp = tmp
        preprod = tmp / "preproduction"
        for sub in ("keyframes", "real_final_frames", "reports", "prompts/keyframes"):
            (preprod / sub).mkdir(parents=True, exist_ok=True)
        (tmp / "video").mkdir()
        (tmp / "contract.json").write_text(json.dumps(contract))
        (preprod / "E03_VIDEO_UNIT_GROUPING_PLAN_V1.json").write_text(json.dumps({"units": [
            {"unit_id": "E03-VU-001", "editorial_shot_ids": ["E03-S01-01"]},
            {"unit_id": "E03-VU-002", "editorial_shot_ids": ["E03-S01-02"]}]}))
        self.tail = preprod / "real_final_frames" / "E03-VU-001.png"
        self.tail.write_bytes(b"tail of VU-001")
        self.kf2 = preprod / "keyframes" / "E03-S01-02-keyframe-v1.png"
        self.ctx = SimpleNamespace(
            episode="E03", dry=False, run_id="RUN1", say=lambda *_a, **_k: None,
            p=SimpleNamespace(preprod=preprod, preprod_reports=preprod / "reports", contract=tmp / "contract.json",
                              video_media=tmp / "video", keyframes=preprod / "keyframes",
                              q2_dir=preprod / "reports" / "qa" / "q2"))
        info = {"E03-VU-002": {"previous_unit_id": "E03-VU-001", "first_shot_id": "E03-S01-02",
                               "keyframe_path": self.kf2}} if derived else {}
        self.patches = [mock.patch.object(npl, "continuity_derived_units", lambda _ctx: dict(info)),
                        mock.patch.object(npl, "ENGINE", tmp / "engine")]

    def __enter__(self):
        for p in self.patches:
            p.start()
        return self

    def __exit__(self, *exc):
        for p in reversed(self.patches):
            p.stop()

    def decisions(self):
        return npl.start_frame_source_decisions(self.ctx)


class TailStartFrameTests(unittest.TestCase):
    def test_rejected_tail_is_not_copied_and_recorded(self):
        with tempfile.TemporaryDirectory() as d, PipelineFixture(Path(d), STAMPED) as fx:
            reject = {"verdict": "REJECT", "status": "MEASURED", "reasons": ["NO_FACE_DETECTED"], "faces": 0}
            with mock.patch.object(npl, "check_tail_start_frame", return_value=reject) as check:
                rows = npl.materialise_derived_keyframes(fx.ctx)
                self.assertEqual(rows[0]["status"], "OWN_KEYFRAME_REQUIRED")
                self.assertFalse(fx.kf2.exists())
                row = fx.decisions()["E03-VU-002"]
                self.assertEqual(row["start_frame_source"], "OWN_KEYFRAME_TAIL_REJECTED")
                self.assertEqual(row["measurement"]["reasons"], ["NO_FACE_DETECTED"])
                # the same tail is not re-measured; the own keyframe is what the unit needs now
                npl.materialise_derived_keyframes(fx.ctx)
                self.assertEqual(check.call_count, 1)
            self.assertEqual(npl.own_keyframes_needed(fx.ctx), ["E03-VU-002"])
            self.assertIn("E03-S01-02-KEYFRAME-V1.txt", npl.s5_keyframes_missing(fx.ctx))
            # the keyframe builder now compiles the opener instead of deferring it to the tail
            self.assertEqual(bkm.own_start_frame_units(SimpleNamespace(dir=fx.ctx.p.preprod, episode="E03")),
                             {"E03-VU-002"})

    def test_accepted_tail_is_copied_with_its_measurement(self):
        with tempfile.TemporaryDirectory() as d, PipelineFixture(Path(d), STAMPED) as fx:
            ok = {"verdict": "ACCEPT", "status": "MEASURED", "reasons": [], "faces": 1}
            with mock.patch.object(npl, "check_tail_start_frame", return_value=ok):
                rows = npl.materialise_derived_keyframes(fx.ctx)
            self.assertEqual(rows[0]["status"], "MATERIALISED")
            self.assertEqual(fx.kf2.read_bytes(), fx.tail.read_bytes())
            side = json.loads(fx.kf2.with_suffix(".derived.json").read_text())
            self.assertEqual(side["start_frame_source"], "TAIL_FRAME")
            self.assertEqual(fx.decisions()["E03-VU-002"]["start_frame_source"], "TAIL_FRAME")
            self.assertEqual(npl.own_keyframes_needed(fx.ctx), [])

    def test_unstamped_copies_the_tail_unchanged(self):
        with tempfile.TemporaryDirectory() as d, PipelineFixture(Path(d), LEGACY) as fx:
            with mock.patch.object(npl, "check_tail_start_frame") as check:
                rows = npl.materialise_derived_keyframes(fx.ctx)
            check.assert_not_called()
            self.assertEqual(rows[0]["status"], "MATERIALISED")
            side = json.loads(fx.kf2.with_suffix(".derived.json").read_text())
            self.assertNotIn("start_frame_source", side)
            self.assertEqual(fx.decisions(), {})
            self.assertFalse((fx.ctx.p.preprod_reports / "E03_S6_WAVE_STATE.json").exists())


class RedoSwitchTests(unittest.TestCase):
    def _failed_q2(self, fx, uid, kind="speaker_framing"):
        d = fx.ctx.p.q2_dir / uid; d.mkdir(parents=True, exist_ok=True)
        (d / "prepare.json").write_text(json.dumps({kind: {"status": "FAIL", "failure": "X"},
                                                    "media_sha256": "abc"}))

    def test_redo_parks_the_failed_start_frame_and_switches_to_own(self):
        with tempfile.TemporaryDirectory() as d, PipelineFixture(Path(d), STAMPED) as fx:
            kf1 = fx.ctx.p.keyframes / "E03-S01-01-keyframe-v1.png"; kf1.write_bytes(b"wide room")
            (fx.ctx.p.preprod / "prompts/keyframes/E03-S01-01-KEYFRAME-V1.txt").write_text("prompt")
            fx.kf2.write_bytes(b"tail copy"); fx.kf2.with_suffix(".derived.json").write_text("{}")
            old = time.time() - 60
            for path in (kf1, fx.kf2):
                os.utime(path, (old, old))
            self._failed_q2(fx, "E03-VU-001")
            self._failed_q2(fx, "E03-VU-002", "face_count")
            rows = npl.redo_switch_start_frames(fx.ctx)
            self.assertEqual({r["unit_id"]: r["reason"] for r in rows},
                             {"E03-VU-001": "Q2_REDO_SPEAKER_FRAMING", "E03-VU-002": "Q2_REDO_FACE_COUNT"})
            self.assertFalse(kf1.exists()); self.assertFalse(fx.kf2.exists())
            self.assertEqual(fx.decisions()["E03-VU-002"]["start_frame_source"], "OWN_KEYFRAME_TAIL_REJECTED")
            # the tail is not copied back even though it was never measured as bad
            with mock.patch.object(npl, "check_tail_start_frame") as check:
                self.assertEqual(npl.materialise_derived_keyframes(fx.ctx)[0]["status"], "OWN_KEYFRAME_REQUIRED")
            check.assert_not_called()
            self.assertEqual(npl.own_keyframes_needed(fx.ctx), ["E03-VU-001", "E03-VU-002"])
            # once regenerated (newer than the failed measurement) nothing is parked again
            kf1.write_bytes(b"new mcu"); fx.kf2.write_bytes(b"new own")
            self.assertEqual(npl.redo_switch_start_frames(fx.ctx), [])

    def test_no_switch_while_clip_on_disk_or_unstamped(self):
        for contract, clip in ((STAMPED, True), (LEGACY, False)):
            with tempfile.TemporaryDirectory() as d, PipelineFixture(Path(d), contract) as fx:
                kf1 = fx.ctx.p.keyframes / "E03-S01-01-keyframe-v1.png"; kf1.write_bytes(b"x")
                old = time.time() - 60
                os.utime(kf1, (old, old))
                self._failed_q2(fx, "E03-VU-001")
                if clip:
                    (fx.ctx.p.video_media / "E03-VU-001.mp4").write_bytes(b"mp4")
                self.assertEqual(npl.redo_switch_start_frames(fx.ctx), [])
                self.assertTrue(kf1.exists())


class StageS6OwnKeyframeTests(unittest.TestCase):
    def test_s6_generates_own_keyframe_through_s5_and_surfaces_its_review(self):
        with tempfile.TemporaryDirectory() as d, PipelineFixture(Path(d), STAMPED) as fx:
            r5 = npl.StageResult(npl.REVIEW_REQUIRED); r5.blockers = ["S5.q1:REVIEW_REQUIRED"]
            with mock.patch.object(npl, "previs_gate", lambda *_a: {}), \
                    mock.patch.object(npl, "release_unposted_waves", lambda *_a: []), \
                    mock.patch.object(npl, "unit_dependency_order",
                                      lambda _c: [("E03-VU-001", None, False), ("E03-VU-002", "E03-VU-001", True)]), \
                    mock.patch.object(npl, "redo_switch_start_frames", lambda _c: []), \
                    mock.patch.object(npl, "materialise_derived_keyframes", lambda _c: []), \
                    mock.patch.object(npl, "own_keyframes_needed", lambda _c: ["E03-VU-002"]), \
                    mock.patch.object(npl, "stage_s5", return_value=r5) as s5:
                res = npl.stage_s6(fx.ctx)
            s5.assert_called_once()
            self.assertEqual(res.status, npl.REVIEW_REQUIRED)
            self.assertEqual(res.blockers, ["S6.own_keyframe:S5.q1:REVIEW_REQUIRED"])
            self.assertEqual(res.details["own_keyframe_units"], ["E03-VU-002"])


if __name__ == "__main__":
    unittest.main()


class TailRejectedAnchorPlanTests(unittest.TestCase):
    """A tail rejected as start frame is not bound as a reference; normal continuity units keep it."""

    @staticmethod
    def _grouping(flag: bool, tail: Path) -> tuple[dict, dict]:
        sys.path.insert(0, str(ROOT / "tools" / "tests"))
        from test_e51_pipeline_rectification import E51PipelineRectificationTests as E51
        state = E51._persistent_state()
        space = {"global": "MAP-1", "location": "LOC-ROOM"}
        u1 = {"episode": "E54", "unit_id": "E54-VU-001", "scene_id": "E54-S01", "editorial_shot_ids": ["A"],
              "camera_plan": {"shot_scale": "MEDIUM", "camera_side": "AXIS_A"}, "persistent_state_contract": state,
              "ordered_prompt_specs": [{"space": {**space, "subspace": "BED"}, "scene_state": {"time": "当夜亥时"}}],
              "outgoing_transition_contract": {"source_terminal_state": {"space": {**space, "subspace": "BED"}}}}
        u2 = {"episode": "E54", "unit_id": "E54-VU-002", "scene_id": "E54-S02", "editorial_shot_ids": ["B"],
              "camera_plan": {"shot_scale": "CLOSE", "camera_side": "AXIS_A"}, "persistent_state_contract": state,
              "ordered_prompt_specs": [{"space": {**space, "subspace": "DOOR"}, "scene_state": {"time": "当夜亥时"}}],
              "incoming_transition_contract": {"transition_device": "REACTION_CUT",
                                               "plot_motivation": "切到门口人物对陈迹伤势的直接反应",
                                               "target_initial_state": {"space": {**space, "subspace": "DOOR"}}},
              "previous_unit_final_frame": {"path": str(tail), "sha256": "abc"}}
        if flag:
            u2["start_frame_source"] = "OWN_KEYFRAME_TAIL_REJECTED"
        editorial = {"shots": [{"shot_id": "A", "scene_id": "E54-S01", "prompt_spec": {}},
                               {"shot_id": "B", "scene_id": "E54-S02", "prompt_spec": {}}]}
        return {"episode": "E54", "units": [u1, u2]}, editorial

    def test_tail_dropped_only_when_rejected(self):
        from tools import build_video_unit_anchor_plan as bva
        from tools.video_unit_anchor_count_gate import evaluate

        def boundary(prev, unit):
            if prev is None:
                return {"status": "PASS", "boundary_class": "NEW_EVENT_ANCHOR", "previous_unit_id": None}
            return {"status": "PASS", "boundary_class": "MOTIVATED_CUT", "previous_unit_id": prev["unit_id"],
                    "same_continuous_event": True}
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(bva, "classify_boundary", boundary), \
                mock.patch.object(bva, "compile_internal_shot_boundaries", lambda _u: {"status": "PASS"}), \
                mock.patch.object(bva.unit_action_continuity_contract, "evaluate", lambda *_a: {"status": "PASS"}):
            for name in ("A", "B"):
                Path(tmp, f"{name}-keyframe-v1.png").touch()
            tail = Path(tmp) / "E54-VU-001.png"
            normal = bva.build(*self._grouping(False, tail), Path(tmp))
            rejected = bva.build(*self._grouping(True, tail), Path(tmp))
        n, r = normal["units"][1], rejected["units"][1]
        self.assertEqual(n["event_boundary_decision"]["boundary_class"], "MOTIVATED_CUT")
        self.assertIn(str(tail), n["reference_image_paths"])
        self.assertIn("PREVIOUS_REAL_TAIL_STATE_AUTHORITY", n["anchor_count_decision"]["anchor_roles"])
        self.assertNotIn(str(tail), r["reference_image_paths"])
        self.assertEqual(r["anchor_count_decision"]["anchor_roles"], ["CONTINUITY_DERIVED_ENTRY_STATE"])
        self.assertEqual(r["opening_anchor_contract"]["start_frame_source"], "OWN_KEYFRAME_TAIL_REJECTED")
        self.assertIsNone(r["opening_anchor_contract"]["previous_state_reference_path"])
        self.assertEqual(evaluate(normal)["status"], "PASS")
        self.assertEqual(evaluate(rejected)["status"], "PASS")
        # without the matching transport marker the gate still demands the tail
        r["opening_anchor_contract"].pop("previous_state_reference_transport")
        self.assertEqual(evaluate(rejected)["status"], "FAIL")

    def test_opening_chain_gate_allows_rejected_tail_only_when_not_bound(self):
        from tools import opening_anchor_chain_gate as gate
        contract = {"source": "CONTINUITY_DERIVED_KEYFRAME", "previous_unit_id": "U1",
                    "materialized_path": "/kf/B.png", "start_frame_source": "OWN_KEYFRAME_TAIL_REJECTED",
                    "previous_state_reference_transport": "NOT_TRANSPORTED_TAIL_REJECTED",
                    "rejected_tail_path": "/tails/U1.png"}
        self.assertTrue(gate._rejected_tail_own_keyframe({"reference_images": ["/kf/B.png", "/id.png"]},
                                                         contract=contract))
        self.assertFalse(gate._rejected_tail_own_keyframe({"reference_images": ["/kf/B.png", "/tails/U1.png"]},
                                                          contract=contract))
        self.assertFalse(gate._rejected_tail_own_keyframe(
            {"reference_images": ["/kf/B.png"]}, contract={**contract, "start_frame_source": None}))

    def test_preproduction_reads_rejections_only_for_stamped(self):
        import build_nalu_preproduction as bnp
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "reports").mkdir()
            (Path(tmp) / "reports" / "E03_S6_WAVE_STATE.json").write_text(json.dumps({"start_frame_source": {
                "E03-VU-002": {"start_frame_source": "OWN_KEYFRAME_TAIL_REJECTED"},
                "E03-VU-003": {"start_frame_source": "TAIL_FRAME"}}}))
            self.assertEqual(bnp.tail_rejected_start_frame_units(Path(tmp), "E03", STAMPED), {"E03-VU-002"})
            self.assertEqual(bnp.tail_rejected_start_frame_units(Path(tmp), "E03", LEGACY), set())
