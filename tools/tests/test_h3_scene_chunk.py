"""SCENE_CHUNK unit model (owner 2026-11-30, lab E20 v3/v4): whole-scene H3 chunks of 10-15 s.

The synthetic end-to-end test compiles the 0899 《焚骨宴》 E20 S03-S04 screenplay (CONTINUITY_V1 rewrite, fixture
``fixtures/scene_chunk_e20``) through screenplay_compile -> director_pass -> the S2 grouping -> the unit plan and renders
every chunk with the production H3 renderer: it must give the lab's three v4 calls (A 13 s / B 12 s / C 10 s)."""
from __future__ import annotations

import copy
import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_ROOT = Path(__file__).resolve().parents[2]
for _p in (_ROOT / "lines" / "nalu" / "runtime" / "tools", _ROOT / "tools", _ROOT / "tools" / "lab", _ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from tools import h3_scene_chunk as hc  # noqa: E402
from tools import build_video_unit_grouping_spec as grouping  # noqa: E402
from tools import compile_video_unit_plan as cvp  # noqa: E402
from tools import h3_crossmodal_speaker_gate as crossmodal  # noqa: E402
from tools import build_video_unit_anchor_plan as anchors  # noqa: E402
from tools.video_unit_grouping_gate import evaluate as grouping_gate  # noqa: E402
import continuity_plan as cont  # noqa: E402
import snippet_lab as sl  # noqa: E402

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "scene_chunk_e20"
#: the lab v4 calls (说明.md v4): shots and seconds
V4 = [(["S03-01", "S03-02", "S03-03", "S03-04"], 13.0), (["S03-05", "S04-01", "S04-02"], 12.0),
      (["S04-03", "S04-04"], 10.0)]

_COMPILED: dict = {}


def compiled() -> dict:
    if not _COMPILED:
        eng = sl.load_engine(_ROOT)
        _COMPILED.update(sl.compile_lab(FIXTURE, eng), eng=eng)
    return _COMPILED


def editorial_manifest(contract: dict) -> dict:
    shots = []
    for shot in contract["shots"]:
        shot = copy.deepcopy(shot)
        shot["duration_seconds"] = hc.natural_shot_seconds(shot)
        shots.append(shot)
    return {"episode": "LAB", "model": "MiniMax-H3", "h3_unit_model": "SCENE_CHUNK",
            "camera_grammar_policy": "CAMERA_GRAMMAR_V1", "dialogue_language": "zh", "shots": shots}


def _shot(sid, *, scene="S01", loc="LOC-A", line="", speaker="", cast=("CHAR-A", "CHAR-B"), bridge="", insert=False):
    spec = {"space": {"location": loc}, "dialogue": line, "cast": [{"character_id": c} for c in cast],
            "role_semantic_disambiguation": {"dialogue_speaker_id": speaker} if speaker else {},
            "continuity": {**({"bridge_en": bridge} if bridge else {}),
                           **({"key_moment": {"role": "POV_INSERT"}} if insert else {})}}
    return {"shot_id": f"E09-{scene}-{sid}", "scene_id": f"E09-{scene}", "prompt_spec": spec}


class SwitchTest(unittest.TestCase):
    def test_default_follows_the_craft_profile(self):
        self.assertEqual(hc.resolve_unit_model(craft_profile="BILI_V1", environ={}), hc.SCENE_CHUNK)
        self.assertEqual(hc.resolve_unit_model(craft_profile="LEGACY", environ={}), hc.LINE_UNIT)

    def test_env_contract_brief_config_order(self):
        cfg = {"project": {"h3_unit_model": "LINE_UNIT"}}
        self.assertEqual(hc.resolve_unit_model(craft_profile="BILI_V1", config=cfg, environ={}), hc.LINE_UNIT)
        self.assertEqual(hc.resolve_unit_model({"h3_unit_model": "scene-chunk"}, config=cfg, environ={}),
                         hc.SCENE_CHUNK)
        self.assertEqual(hc.resolve_unit_model({"h3_unit_model": "SCENE_CHUNK"},
                                               environ={hc.ENV: "LINE_UNIT"}), hc.LINE_UNIT)
        self.assertEqual(hc.resolve_unit_model({"h3_unit_model": "bogus"}, craft_profile="LEGACY", environ={}),
                         hc.LINE_UNIT)

    def test_runtime_config_rollback(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "qingshan.json").write_text(json.dumps({"project": {"h3_unit_model": "LINE_UNIT"}}))
            with mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop(hc.ENV, None)
                self.assertEqual(hc.resolve_runtime("E22", craft_profile="BILI_V1", runtime_root=tmp), hc.LINE_UNIT)
            Path(tmp, "qingshan.json").write_text("{}")
            os.environ.pop(hc.ENV, None)
            self.assertEqual(hc.resolve_runtime("E22", craft_profile="BILI_V1", runtime_root=tmp), hc.SCENE_CHUNK)

    def test_s2_pin_grandfathers_compiled_episodes(self):
        import build_nalu_preproduction as bnp
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(bnp, "_bili_v1", return_value=True), \
                mock.patch.dict(bnp.MODEL_CONTRACT, {"model": "MiniMax-H3"}), \
                mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop(hc.ENV, None)
            out = Path(tmp)
            (out / "E21_VIDEO_UNIT_GROUPING_PLAN_V1.json").write_text("{}")
            row = bnp.resolve_h3_unit_model({}, "E21", out, "E21_")
            self.assertEqual(row["h3_unit_model"], "LINE_UNIT")  # in flight on the old engine: stays per-line
            (out / "E21_VIDEO_UNIT_GROUPING_PLAN_V1.json").unlink()
            self.assertEqual(bnp.resolve_h3_unit_model({}, "E21", out, "E21_")["source"], "pin")  # pinned now
            (out / bnp.H3_UNIT_MODEL_PIN).unlink()
            with mock.patch.object(hc, "resolve_runtime", return_value="SCENE_CHUNK"):
                self.assertEqual(bnp.resolve_h3_unit_model({}, "E22", out, "E22_")["h3_unit_model"], "SCENE_CHUNK")
            self.assertEqual(json.loads((out / bnp.H3_UNIT_MODEL_PIN).read_text())["h3_unit_model"], "SCENE_CHUNK")


class ChunkPlanTest(unittest.TestCase):
    def test_natural_seconds(self):
        self.assertEqual(hc.natural_shot_seconds(_shot("01", insert=True)), hc.POV_INSERT_SECONDS)
        self.assertEqual(hc.natural_shot_seconds(_shot("01")), hc.SILENT_SHOT_SECONDS)
        line = _shot("01", line="阿拾：认不认得，我自己看。", speaker="CHAR-A")
        base = hc.natural_shot_seconds(line)
        line["prompt_spec"]["action"] = {"lead_in_reaction": "呼吸一停"}
        self.assertEqual(hc.natural_shot_seconds(line), base + 1.5)

    def test_chains_follow_location_and_bridges(self):
        shots = [_shot("01"), _shot("02"), _shot("01", scene="S02", bridge="an hour later"),
                 _shot("01", scene="S03"), _shot("01", scene="S04", loc="LOC-B", bridge="x")]
        self.assertEqual([[s["shot_id"] for s in c] for c in hc.chains(shots)],
                         [["E09-S01-01", "E09-S01-02", "E09-S02-01"], ["E09-S03-01"], ["E09-S04-01"]])

    def test_chunks_stay_inside_the_h3_window_and_cast_cap(self):
        shots = [_shot(f"{i:02d}", line=f"A：{'台词' * 4}", speaker="CHAR-A") for i in range(1, 12)]
        rows = hc.plan_chunks(shots)
        self.assertTrue(all(r["content_seconds"] <= hc.CHUNK_MAX_SECONDS for r in rows))
        self.assertEqual(sum(len(r["shot_ids"]) for r in rows), 11)
        self.assertTrue(all(hc.CHUNK_MIN_SECONDS - 3 <= r["content_seconds"] for r in rows))
        crowd = [_shot("01", cast=("A", "B")), _shot("02", cast=("C", "D"))]
        self.assertEqual(len(hc.plan_chunks(crowd)), 2)  # 4 people never share one call

    def test_planned_lines_and_cut_times(self):
        shots = [_shot("01", line="A：你好。", speaker="CHAR-A"), _shot("02", insert=True),
                 _shot("03", line="B：我知道了。", speaker="CHAR-B")]
        row = hc.plan_chunks(shots)[0]
        self.assertEqual(row["starts"][0], 0.0)
        self.assertEqual(hc.planned_cut_times(row), row["starts"][1:])
        self.assertEqual([l["text"] for l in row["lines"]], ["你好。", "我知道了。"])
        self.assertEqual(hc.stamp(3.5), "00:03.500")
        self.assertEqual(hc.request_seconds(13.2), 14)
        self.assertEqual(hc.request_seconds(2.0), 4)

    def test_pictures_cap(self):
        pick = hc.select_pictures("start.png", [("A", "a.png"), ("B", "b.png")],
                                  [("SIDE", "s.png"), ("MASTER", "m.png"), ("CLOSE", "c.png")])
        self.assertEqual(len(pick["pictures"]), 5)
        self.assertEqual(pick["plates"], ["MASTER", "SIDE"])
        three = hc.select_pictures("start.png", [("A", 1), ("B", 2), ("C", 3)], [("SIDE", "s"), ("MASTER", "m")])
        self.assertEqual((three["plates"], three["over_cap"]), (["MASTER"], False))  # an angle plate goes first
        crowd = hc.select_pictures("start.png", [("A", 1), ("B", 2), ("C", 3), ("D", 4)], [("MASTER", "m")])
        self.assertEqual((crowd["plates"], crowd["over_cap"]), ([], False))  # a face before the master plate


class RoomPresenceTest(unittest.TestCase):
    """Every person the ledger has in the room during a chunk is in that chunk (coordinator 2026-11-30, gap 1)."""

    def _shots(self):
        shots = copy.deepcopy(compiled()["contract"]["shots"])
        names = {e["character_id"]: e["canonical_name"] for e in compiled()["contract"]["character_entities"]}
        return shots, hc.inject_room_presence(shots, names)

    def test_ledger_records_who_is_in_the_room(self):
        shots = {s["shot_id"]: s for s in compiled()["contract"]["shots"]}
        present = shots["LAB-S04-03"]["prompt_spec"]["continuity"]["present"]
        self.assertEqual(sorted(present), ["CHAR-ASHI", "CHAR-CHENQI", "CHAR-LEATHER"])
        self.assertIn("right side", present["CHAR-LEATHER"]["where_en"])

    def test_present_people_join_the_chunk_named_and_with_a_face(self):
        shots, added = self._shots()
        self.assertIn({"shot_id": "LAB-S04-03", "character_id": "CHAR-LEATHER"}, added)
        self.assertNotIn("LAB-S03-03", {r["shot_id"] for r in added})  # the POV insert shows nobody
        rows = hc.plan_chunks(shots)
        self.assertEqual([r["shot_ids"] for r in rows][-1], ["LAB-S04-03", "LAB-S04-04"])
        eng = compiled()["eng"]
        cfg = sl.arm_config(FIXTURE, FIXTURE / "none")
        unit, plan, inputs = sl.lab_chunk_unit(compiled()["contract"] | {"shots": shots}, rows[-1], cfg,
                                               eng["english_schema"])
        text, _ = eng["renderer"].render_h3_prompt(unit, plan)
        self.assertRegex(text, r"<Subject 3> is The Earless Leatherworker, whose face, hair and build come from "
                               r"<Picture 4>")
        self.assertIn("The Earless Leatherworker is still in the room, standing at the right side", text)
        self.assertIn("faces/CHAR-LEATHER.png", inputs["images"])
        # three faces: the master plate stays, the side-wall angle plate goes (<= 5 pictures)
        self.assertEqual(len(inputs["images"]), 5)
        self.assertIn("plates/P1.png", inputs["images"])
        self.assertNotIn("plates/P3.png", inputs["images"])
        self.assertNotIn("of Chenqi, Ashi and The Earless", text)  # framing keeps the shot's own cast

    def test_four_people_in_the_room_split_the_chunk(self):
        shots = [_shot(f"{i:02d}", line="A：好。", speaker="CHAR-A", cast=("CHAR-A", "CHAR-B")) for i in range(1, 4)]
        for shot in shots:
            shot["prompt_spec"]["continuity"]["present"] = {c: {} for c in ("CHAR-A", "CHAR-B", "CHAR-C", "CHAR-D")}
        hc.inject_room_presence(shots)
        rows = hc.plan_chunks(shots)
        self.assertEqual(len(rows), 3)  # 4 present people never share one call


class EndToEndE20Test(unittest.TestCase):
    """新版v2剧本片段_SCREENPLAY.md -> the same three chunks as the lab v4 calls."""

    def test_compile_gives_the_v4_chunks(self):
        out = compiled()
        manifest = editorial_manifest(out["contract"])
        production, spec = grouping.build(manifest, "sha")
        self.assertEqual(spec["grouping_policy"], "SCENE_CHUNK")
        with mock.patch.object(cvp, "validate_transition_sequence", lambda units: None):  # S2 authors transitions
            plan = cvp.compile_grouping_spec(production, spec)
        self.assertEqual(plan["h3_unit_model"], "SCENE_CHUNK")
        self.assertEqual(grouping_gate(plan)["status"], "PASS")
        got = [([s.replace("LAB-", "") for s in u["editorial_shot_ids"]], u["duration_seconds"]) for u in plan["units"]]
        self.assertEqual([g[0] for g in got], [v[0] for v in V4])
        for (_, seconds), (_, lab) in zip(got, V4):
            self.assertLessEqual(abs(seconds - lab), 1.0)
        # chunk 2 crosses the S03 -> S04 time cut in the same room; the unit keeps its first scene id
        self.assertEqual(plan["units"][1]["scene_id"], "LAB-S03")
        self.assertIn("LAB-S04-01", plan["units"][1]["scene_chunk"]["time_cuts"])
        # start frames: chunk 1 on its own ledger keyframe, chunks 2-3 on the previous chunk's real tail
        self.assertEqual(cont.ledger_own_start_units(plan["units"], out["contract"]), {"LAB-VU-001"})
        self.assertEqual(cont.ledger_tail_sources(plan["units"], out["contract"]), {})
        boundary = anchors.scene_chunk_boundary({"status": "PASS", "failures": []}, plan["units"][0],
                                                plan["units"][1], plan["units"][1]["scene_chunk"])
        self.assertEqual(boundary["boundary_class"], "HARD_CONTINUATION")
        first = anchors.scene_chunk_boundary({"status": "PASS", "failures": ["UNMOTIVATED_VIDEO_UNIT_CAMERA_CHANGE:x"]},
                                             None, plan["units"][0], plan["units"][0]["scene_chunk"])
        self.assertEqual((first["boundary_class"], first["status"]), ("NEW_EVENT_ANCHOR", "PASS"))
        rejected = anchors.scene_chunk_boundary({"status": "PASS", "failures": []}, plan["units"][0],
                                                {**plan["units"][1], "start_frame_source": "OWN_KEYFRAME_TAIL_REJECTED"},
                                                plan["units"][1]["scene_chunk"])
        self.assertEqual(rejected["boundary_class"], "NEW_EVENT_ANCHOR")
        # 0899 E23: the anchor plan marks chunks so the anchor-count gate treats their single start frame as structural
        anchor_plan = anchors.build(plan, manifest, Path(tempfile.gettempdir()) / "no_keyframes_here")
        self.assertEqual({u.get("h3_unit_model") for u in anchor_plan["units"]}, {"SCENE_CHUNK"})
        from tools.video_unit_anchor_count_gate import evaluate as anchor_gate  # noqa: PLC0415
        self.assertEqual(anchor_gate(anchor_plan)["status"], "PASS")

    def test_production_renderer_writes_the_official_multi_shot_prompt(self):
        out = compiled()
        eng = out["eng"]
        cfg = sl.arm_config(FIXTURE, FIXTURE / "none")
        rows = hc.plan_chunks(out["contract"]["shots"])
        texts = []
        for row in rows:
            unit, plan, inputs = sl.lab_chunk_unit(out["contract"], row, cfg, eng["english_schema"])
            text, receipt = eng["renderer"].render_h3_prompt(unit, plan)
            texts.append(text)
            self.assertEqual(receipt["status"], "PASS")
            self.assertEqual(receipt["h3_unit_model"], "SCENE_CHUNK")
            self.assertEqual(receipt["provider_semantic_coverage_receipt"]["status"], "PASS")
            self.assertLessEqual(len(inputs["images"]), hc.MAX_PICTURES)
            self.assertEqual(len(inputs["audios"]), len(inputs["speakers"]))
            for marker in ("subject_definitions:\n<Subject ", "\n\nsummary:\n[", "\n\nretention_analysis:\n",
                           "\n\ndetailed_description:\n", "\n\noverall_soundscape:\n", "\n\nnon_diegetic_music:\n"):
                self.assertIn(marker, text)
            for line in row["lines"]:
                self.assertEqual(text.count(f"<d>[Chinese] {line['text']}</d>"), 1)
            for at in row["starts"][1:]:
                self.assertIn(f"At {hc.stamp(at)}", text)
            self.assertEqual(len(re.findall(r"^\[Shot \d+\]", text, re.M)), len(row["shot_ids"]))
            self.assertNotRegex(re.sub(r"<d>.*?</d>", "", text), r"[㐀-鿿]")
            self.assertIn("the same room as <Picture", text)
            self.assertIn("never on the lens", text)
            self.assertNotIn("says the line to", text)
            self.assertIn("(S1)", text)
            self.assertIn("(S2)", text)
            self.assertIn("<Audio 2> is the voice-timbre reference", text)
        # chunk 2: the time cut keeps the light; the door opens once at its end and stays open
        self.assertIn("cuts forward in time", texts[1])
        self.assertIn("exactly the same as before the cut", texts[1])
        self.assertRegex(texts[1], r"closed until Shot 3, then open to the end")
        # the point-of-view insert shows the seer's own face
        self.assertIn("Inside it is the face of <Subject 2>", texts[0])

    def test_voice_named_the_same_way_in_every_chunk_and_delivery_is_its_own_sentence(self):
        # 0899 E24 (owner 2026-12-03): one character sounded like two men in two chunks; "speaking His voice drops
        # in volume, in the voice ..." was broken English and "No vocal quality is specified" reached H3
        out = compiled()
        eng = out["eng"]
        cfg = sl.arm_config(FIXTURE, FIXTURE / "none")
        defs: dict[str, set] = {}
        for row in hc.plan_chunks(out["contract"]["shots"]):
            unit, plan, _ = sl.lab_chunk_unit(out["contract"], row, cfg, eng["english_schema"])
            text, _ = eng["renderer"].render_h3_prompt(unit, plan)
            for m in re.finditer(r"<Audio \d+> is the voice-timbre reference for <Subject \d+> \(S\d\)(.*)", text):
                self.assertIn("uses this one voice", m.group(1))
            for cid in {str(line.get("speaker_id")) for line in row["lines"] if line.get("speaker_id")}:
                defs.setdefault(cid, set()).add(hc.voice_words(unit, cid))
                self.assertIn(hc.voice_words(unit, cid) + "; every line", text)
            self.assertNotIn("speaking ", text)
            self.assertRegex(text, r"says, <d>\[Chinese\]")
            self.assertIn("the reference recording's own words are not spoken", text)
            self.assertIn(hc.PERFORMED_VOICES, text.split("overall_soundscape:")[1])
        self.assertTrue(defs and all(len(v) == 1 and "" not in v for v in defs.values()), defs)

    def test_voice_words_and_delivery_sentence(self):
        unit = {"character_entities": [{"character_id": "L", "gender": "男", "apparent_age_range": "45–55"},
                                       {"character_id": "A", "gender": "女", "apparent_age_range": "18–22"},
                                       {"character_id": "K", "gender": "男", "apparent_age_range": "8-10"}]}
        self.assertEqual(hc.voice_words(unit, "L"), "a 45-to-55-year-old man's voice")
        self.assertEqual(hc.voice_words(unit, "A"), "an 18-to-22-year-old woman's voice")
        self.assertEqual(hc.voice_words(unit, "K"), "an 8-to-10-year-old boy's voice")
        self.assertEqual(hc.voice_words(unit, "X"), "")
        self.assertEqual(hc.delivery_sentence({"delivery_en": "His voice drops in volume.", "emotion": "冷",
                                               "emotion_basis": "default", "authored_en": {"want": "x"}}),
                         "Delivery: His voice drops in volume.")
        self.assertEqual(hc.delivery_sentence({"delivery_en": "No vocal quality is specified.", "emotion": "冷",
                                               "emotion_basis": "default"}), "")
        self.assertEqual(hc.delivery_sentence({"delivery_en": "clear and natural, the voice unchanged",
                                               "emotion": "疑", "emotion_basis": "punctuation"}),
                         "Delivery: Suspicious, the pitch and volume rising and falling with the meaning.")
        self.assertEqual(hc.delivery_sentence(None), "")

    def test_start_frame_notes_describe_the_real_tail(self):
        out = compiled()
        eng = out["eng"]
        cfg = sl.arm_config(FIXTURE, FIXTURE / "none")
        row = dict(hc.plan_chunks(out["contract"]["shots"])[1],
                   start_frame_notes_en=["the mirror lies face up", "Ashi is looking down at her hands"])
        unit, plan, _ = sl.lab_chunk_unit(out["contract"], row, cfg, eng["english_schema"])
        text, _ = eng["renderer"].render_h3_prompt(unit, plan)
        self.assertIn("<Picture 1> is the first frame of [Shot 1]: the last frame of the previous part of this scene, "
                      "exactly as it is; the mirror lies face up.", text)
        self.assertNotIn("looking down at her hands", text)  # people come from the frame, never from the checker


class GateTest(unittest.TestCase):
    def _unit(self, model=""):
        specs = [{"dialogue": "阿拾：一。"}, {"dialogue": "老叟：二。"}]
        return {"unit_id": "U1", "model": "MiniMax-H3", "ordered_prompt_specs": specs,
                **({"h3_unit_model": model} if model else {}),
                "speaker_voice_contract": {"bindings": [
                    {"speaker": "阿拾", "character_id": "CHAR-A", "audio_slot": "@Audio1"},
                    {"speaker": "老叟", "character_id": "CHAR-B", "audio_slot": "@Audio2"}]},
                "provider_entity_token_map": {"阿拾": "SUBJECT_1", "老叟": "SUBJECT_2"},
                "provider_scope_projection": {"reference_identity_bindings": [
                    {"entity_id": "CHAR-A", "reference_index": 2}, {"entity_id": "CHAR-B", "reference_index": 3}]}}

    def test_multi_speaker_only_in_a_chunk(self):
        self.assertIn("H3_SPEAKER_CHANGE_REQUIRES_ATOMIC_VIDEO_UNIT",
                      ";".join(crossmodal.evaluate(self._unit())["failures"]))
        verdict = crossmodal.evaluate(self._unit("SCENE_CHUNK"))
        self.assertEqual(verdict["status"], "PASS", verdict["failures"])
        self.assertEqual([b["audio_slot"] for b in verdict["bindings"]], ["@Audio1", "@Audio2"])


class LineQaTest(unittest.TestCase):
    LINES = [{"shot_id": "A", "speaker_id": "CHAR-A", "text": "药敷妥了。", "start": 0.0, "end": 3.0},
             {"shot_id": "B", "speaker_id": "CHAR-B", "text": "认不认得，我自己看。", "start": 3.0, "end": 6.0}]

    def test_traditional_asr_is_folded_and_split_by_timing(self):
        words = [{"word": "藥", "start": 0.4, "end": 0.6}, {"word": "敷妥了", "start": 0.6, "end": 1.4},
                 {"word": "認不認得", "start": 3.4, "end": 4.2}, {"word": "我自己看", "start": 4.3, "end": 5.0}]
        report = hc.chunk_line_qa(self.LINES, words, f0_by_line=[130.0, 225.0],
                                  anchors={"CHAR-A": 133.0, "CHAR-B": 229.0})
        self.assertEqual(report["status"], "PASS", report)
        self.assertEqual([r["recall"] for r in report["lines"]], [1.0, 1.0])

    def test_wrong_voice_missing_line_and_extra_speech_ask_for_the_chunk_redo(self):
        words = [{"word": "药敷妥了", "start": 0.4, "end": 1.4}]
        report = hc.chunk_line_qa(self.LINES, words, f0_by_line=[230.0, None],
                                  anchors={"CHAR-A": 133.0, "CHAR-B": 229.0})
        self.assertTrue(report["redo"])
        self.assertIn("LINE_MISSING:B", report["findings"])
        self.assertIn("LINE_WRONG_VOICE:A:CHAR-B", report["findings"])
        extra = hc.chunk_line_qa(self.LINES[:1], [{"word": "药敷妥了还有很多别的废话呢", "start": 0.4, "end": 2.0}])
        self.assertIn("LINE_EXTRA_SPEECH:A", extra["findings"])

    def test_e06_same_gender_pitch_drift_is_advisory_never_a_redo(self):
        # 焚骨宴 E06 VU-007: Ashi (ref 257 Hz) performed low and husky at 227 Hz; Matron Liu (236 Hz) is not in the
        # chunk.  The whole-cast nearest anchor called it Matron Liu's voice and bought a paid re-roll.
        lines = [{"shot_id": "S02-01", "speaker_id": "CHAR-SHENYAN", "text": "疼不疼", "start": 0.0, "end": 3.5},
                 {"shot_id": "S02-02", "speaker_id": "CHAR-ASHI", "text": "没打", "start": 3.5, "end": 7.5}]
        words = [{"word": "疼不疼", "start": 0.5, "end": 2.0}, {"word": "没打", "start": 4.0, "end": 5.0}]
        cast = {"CHAR-ASHI": 256.74, "CHAR-LIUMAMA": 236.08, "CHAR-SHENYAN": 124.63, "CHAR-HOUYE": 146.56}
        report = hc.chunk_line_qa(lines, words, f0_by_line=[115.1, 227.3], anchors=cast)
        self.assertEqual(report["findings"], [], report)
        self.assertFalse(report["redo"])
        # two same-gender speakers in one chunk (VU-003 Ashi + Matron Liu): F0 cannot separate them -> advisory
        lines3 = [dict(lines[1], shot_id="S01-07", speaker_id="CHAR-LIUMAMA", start=0.0, end=3.5),
                  dict(lines[1], shot_id="S01-08")]
        report = hc.chunk_line_qa(lines3, [{"word": "没打", "start": 0.5, "end": 1.0},
                                           {"word": "没打", "start": 4.0, "end": 5.0}],
                                  f0_by_line=[233.7, 223.5], anchors=cast)
        self.assertFalse(report["redo"], report)
        self.assertIn("VOICE_F0_AMBIGUOUS:S01-08:CHAR-LIUMAMA", report["advisory"])
        self.assertEqual(report["lines"][1]["voice_verdict"], "AMBIGUOUS")

    def test_soft_delivery_toward_a_male_anchor_is_not_a_wrong_voice(self):
        # VU-010-like: the matron (268 Hz ref) at 185 Hz is nearer the marquis (147 Hz), but not clearly
        self.assertEqual(hc.voice_owner_verdict(185.0, "CHAR-ZHUMU", {"CHAR-ZHUMU": 268.0, "CHAR-HOUYE": 146.6}),
                         ("CHAR-HOUYE", "AMBIGUOUS"))
        # a woman's line at 304 Hz where the marquis should speak is a real wrong voice
        self.assertEqual(hc.voice_owner_verdict(304.6, "CHAR-HOUYE", {"CHAR-HOUYE": 146.6, "CHAR-LIU": 317.8}),
                         ("CHAR-LIU", "WRONG"))
        self.assertEqual(hc.voice_owner_verdict(None, "CHAR-HOUYE", {"CHAR-HOUYE": 146.6})[1], "NOT_MEASURED")

    def test_cut_count_is_advisory(self):
        report = hc.chunk_line_qa(self.LINES[:1], [{"word": "药敷妥了", "start": 0.2, "end": 1.0}],
                                  measured_cuts=[2.9, 5.1], planned_cuts=[3.0])
        self.assertFalse(report["redo"])
        self.assertEqual(report["advisory"], ["UNPLANNED_CUT:5.10"])

    def test_s7_keeps_planned_cuts(self):
        self.assertEqual(hc.protect_planned_cuts([3.2, 6.0, 9.4], [3.5, 6.0, 11.5]), [9.4])
        blocks = {"U1": {"chain_id": "S03"}, "U2": {"chain_id": "S03"}, "U3": {"chain_id": "S05"}}
        self.assertEqual([hc.boundary_kind(["U1", "U2", "U3"], blocks, i) for i in range(3)],
                         ["CHUNK_CHAIN", "CHAIN_END", "CHAIN_END"])


class VoiceMappingCheckTest(unittest.TestCase):
    URLS = ["https://x/liumama.wav", "https://x/ashi.wav"]
    LINES = [{"shot_id": "S01-07", "speaker_id": "CHAR-LIUMAMA"}, {"shot_id": "S01-08", "speaker_id": "CHAR-ASHI"}]

    def _task(self, **over):
        bindings = [{"character_id": "CHAR-LIUMAMA", "voice_reference_url": self.URLS[0],
                     "voice_reference_sha256": "aa", "audio_slot": "@音频1"},
                    {"character_id": "CHAR-ASHI", "voice_reference_url": self.URLS[1],
                     "voice_reference_sha256": "bb", "audio_slot": "@音频2"}]
        task = {"speaker_voice_contract": {"bindings": bindings}, "reference_audio_urls": list(self.URLS)}
        task.update(over)
        return task

    def test_correct_mapping_passes(self):
        import scene_chunk_qa as scq
        cast = {"characters": {"CHAR-LIUMAMA": {"reference_sha256": "aa"}, "CHAR-ASHI": {"reference_sha256": "bb"}}}
        out = scq.voice_mapping_check(self._task(), self.LINES, cast, ["LINE_WRONG_VOICE:S01-08:CHAR-LIUMAMA"])
        self.assertEqual(out, {"status": "OK", "defects": []})

    def test_mapping_defects_are_named(self):
        import scene_chunk_qa as scq
        task = self._task(reference_audio_urls=list(reversed(self.URLS)))
        task["speaker_voice_contract"]["bindings"][1]["voice_reference_sha256"] = "aa"
        cast = {"characters": {"CHAR-ASHI": {"reference_sha256": "bb"}}}
        out = scq.voice_mapping_check(task, self.LINES + [{"shot_id": "S01-09", "speaker_id": "CHAR-LIU"}], cast,
                                      ["LINE_WRONG_VOICE:S02-02:CHAR-WANCUI"])
        self.assertEqual(out["status"], "MAPPING_DEFECT")
        for d in ("SPEAKER_WITHOUT_VOICE_REFERENCE:CHAR-LIU", "SHARED_VOICE_REFERENCE:CHAR-LIUMAMA+CHAR-ASHI",
                  "AUDIO_SLOT_MISMATCH:CHAR-LIUMAMA:slot1!=audio2", "VOICE_REFERENCE_NOT_CAST:CHAR-ASHI",
                  "WRONG_VOICE_OWNER_NOT_IN_CHUNK:S02-02:CHAR-WANCUI"):
            self.assertIn(d, out["defects"])
        self.assertEqual(scq.voice_mapping_check({}, self.LINES)["status"], "NOT_MEASURED")


class TailCheckTest(unittest.TestCase):
    def test_impossible_frame_rejects_and_ledger_differences_become_notes(self):
        import scene_chunk_qa as scq
        with tempfile.TemporaryDirectory() as tmp:
            img = Path(tmp) / "t.png"
            try:
                from PIL import Image  # noqa: PLC0415
            except ImportError:  # pragma: no cover
                self.skipTest("PIL")
            Image.new("RGB", (90, 160), (90, 70, 40)).save(img)
            impossible = '{"impossible": true, "problem": "arm from behind the back", "fix": "x"}'
            calls = iter([{"status": "OK", "text": impossible, "credits": 0.1}])
            out = scq.tail_check(img, ["Ashi is seated"], call=lambda parts: next(calls))
            self.assertEqual((out["verdict"], out["reason"]), ("REJECT", "IMPOSSIBLE_FRAME"))
            answers = iter([{"status": "OK", "text": '{"impossible": false}', "credits": 0.1},
                            {"status": "OK", "text": '{"ok": false, "actual": ["the mirror lies face up"]}',
                             "credits": 0.1}])
            out = scq.tail_check(img, ["the mirror lies face down"], call=lambda parts: next(answers))
            self.assertEqual(out["verdict"], "ACCEPT")
            self.assertEqual(out["notes_en"], ["the mirror lies face up"])
            self.assertEqual(scq.tail_check(img, [], call=None, environ={})["verdict"], "ACCEPT")


class AnglePlateTest(unittest.TestCase):
    def test_angle_plates_are_checked_and_inconsistent_ones_rejected(self):
        import scene_location_still as sls
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            d = sls.stills_dir(root, "E22")
            d.mkdir(parents=True)
            master = d / "master.png"
            master.write_bytes(b"master")
            registry = {"locations": {"LOC-A": {"status": sls.READY, "path": str(master),
                                                "sha256": sls.sha256_file(master)}}}
            sls.atomic_json(sls.registry_path(root, "E22"), registry)
            rows = sls.angles_plan("E22", root, environ={})
            self.assertEqual([r["angle"] for r in rows], list(sls.DEFAULT_ANGLES))

            def fake_generate(row, reg, **kw):
                Path(kw["out_path"]).write_bytes(kw["task_key"].encode())
                return {"status": sls.READY, "task_id": "t", "cost_credits": 0.3}

            verdicts = {"SIDE": {"status": "PASS"}, "CLOSE": {"status": "FAIL", "problems": "new arch"}}
            with mock.patch.object(sls, "generate_one", fake_generate):
                out = sls.generate_angles(rows, registry, client=None, engine_root=root, out_dir=d, episode="E22",
                                          save=lambda: sls.atomic_json(sls.registry_path(root, "E22"), registry),
                                          check=lambda m, p: verdicts["SIDE" if "side" in p.name.lower() else "CLOSE"])
            self.assertEqual({r["angle"]: r["status"] for r in out}, {"SIDE": sls.READY, "CLOSE": "REJECTED"})
            self.assertEqual(list(sls.angle_plates("LOC-A", episode="E22", runtime_root=root)), ["SIDE"])
            self.assertEqual(sls.angles_plan("E22", root, environ={}), [])


class RuntimeEstimateTest(unittest.TestCase):
    def test_chunk_estimate_is_the_natural_shot_time(self):
        import screenplay_compile as spc
        shots = compiled()["contract"]["shots"]
        est = spc.cut_runtime_estimate(shots, unit_model="SCENE_CHUNK", target=110)
        self.assertAlmostEqual(est["estimated_cut_seconds"], round(sum(hc.natural_shot_seconds(s) for s in shots), 1))
        legacy = spc.cut_runtime_estimate(shots, target=110)
        self.assertGreater(est["estimated_cut_seconds"], 0)
        self.assertGreater(legacy["estimated_cut_seconds"], 0)


if __name__ == "__main__":
    unittest.main()


class EngineAddedCastRowTest(unittest.TestCase):
    """0899 E22 S1 (2026-12-01): the director's master row (and the SCENE_CHUNK room-presence row) lacked life_state
    -> continuity_state_contract_gate LIFE_STATE_UNDECLARED.  Engine-added rows are built from the character's own
    authored row; the S1 gate set gives the same verdict with and without them."""

    VARIANT = Path(__file__).resolve().parent / "fixtures" / "scene_chunk_e20_master"  # S04 opens on 阿拾 alone

    def _gates(self, contract: dict) -> dict:
        import subprocess
        from tools.character_entity_contract import validate_character_entity_contract
        from tools.continuity_state_contract_gate import evaluate
        out = {"continuity": evaluate(contract), "entity": validate_character_entity_contract(contract)}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "c.json"
            path.write_text(json.dumps(contract, ensure_ascii=False), encoding="utf-8")
            for name, tool in (("static", "static_design_gate.py"), ("selfcheck", "nalu_writer_selfcheck_seq29.py")):
                extra = ["--episode", "LAB"] if name == "static" else []
                proc = subprocess.run([sys.executable, str(_ROOT / "lines/nalu/runtime/tools" / tool), "--contract",
                                       str(path), *extra, "--out", str(Path(tmp) / f"{name}.json")],
                                      capture_output=True, text=True)
                report = json.loads((Path(tmp) / f"{name}.json").read_text()) if (Path(tmp) / f"{name}.json").is_file() \
                    else {}
                out[name] = {"rc": proc.returncode, "failures": sorted(map(str, report.get("failures") or []))}
        return out

    def test_master_and_room_presence_rows_pass_the_s1_gates(self):
        eng = compiled()["eng"]
        contract = sl.compile_lab(self.VARIANT, eng)["contract"]
        added = [(s["shot_id"], r) for s in contract["shots"] for r in s["prompt_spec"]["cast"] if r.get("director_added")]
        self.assertTrue(added, "the variant must trigger the director's master row")
        for _sid, row in added:
            self.assertEqual(row["life_state"], "alive")
            self.assertTrue(row.get("wardrobe_garments"))
            self.assertTrue(row.get("first_frame_visible"))
        with_room = copy.deepcopy(contract)
        rows = hc.inject_room_presence(with_room["shots"], None, with_room.get("character_entities"))
        self.assertTrue(rows)
        for shot in with_room["shots"]:
            for row in shot["prompt_spec"]["cast"]:
                self.assertTrue(row.get("life_state"), (shot["shot_id"], row))
                self.assertTrue(row.get("character"), (shot["shot_id"], row))
        base, room = self._gates(contract), self._gates(with_room)
        self.assertEqual(base["continuity"]["status"], "PASS", base["continuity"]["failures"])
        self.assertEqual(room["continuity"]["status"], "PASS", room["continuity"]["failures"])
        self.assertEqual(sorted(base["entity"].get("failures") or []), sorted(room["entity"].get("failures") or []))
        self.assertEqual(base["static"], room["static"])
        self.assertEqual(base["selfcheck"], room["selfcheck"])

    def test_row_falls_back_to_the_entity(self):
        shots = [_shot("01", cast=("CHAR-A",))]
        row = hc.cast_row_for(shots, "CHAR-Z", shots[0], entities=[
            {"character_id": "CHAR-Z", "canonical_name": "Z", "life_state_default": "dead",
             "wardrobe_garments": {"outer_layer": "robe"}}], face_visibility="SOFT_PROFILE")
        self.assertEqual((row["life_state"], row["character"], row["face_visibility"]), ("dead", "Z", "SOFT_PROFILE"))
        self.assertEqual(row["wardrobe_garments"], {"outer_layer": "robe"})
        self.assertEqual(hc.cast_row_for(shots, "CHAR-Q", shots[0])["life_state"], "alive")


class RenderedSpaceAndReactionTest(unittest.TestCase):
    """0899 E25 S5 (2026-12-03): the renderer wrote a raw Python dict for a per-listener reaction map and called any
    shot with three faces "everyone at the table", whatever the blocking was."""

    def _render_first_chunk(self, contract: dict) -> str:
        eng = compiled()["eng"]
        cfg = sl.arm_config(FIXTURE, FIXTURE / "none")
        row = hc.plan_chunks(contract["shots"])[0]
        unit, plan, _ = sl.lab_chunk_unit(contract, row, cfg, eng["english_schema"])
        text, receipt = eng["renderer"].render_h3_prompt(unit, plan)
        self.assertEqual(receipt["status"], "PASS")
        return text

    def test_reaction_map_is_written_per_listener_in_the_shot(self):
        contract = copy.deepcopy(compiled()["contract"])
        shot = next(s for s in contract["shots"] if s["shot_id"] == "LAB-S03-01")
        shot["prompt_spec"].setdefault("action", {})["listener_reaction_en"] = {
            "CHAR-ASHI": "her right hand stops turning the prayer beads", "CHAR-NOT-HERE": "he nods twice"}
        text = self._render_first_chunk(contract)
        self.assertNotIn("{'", text)
        self.assertNotIn("CHAR-", text)
        self.assertIn("her right hand stops turning the prayer beads", text)
        self.assertNotIn("he nods twice", text)

    def test_speaking_two_shot_names_the_one_speaker_and_the_closed_lips(self):
        # owner 2026-12-04 (0899 E24 「正反打太单调」): the director's vertical speaking two-shot; lab clip b
        contract = copy.deepcopy(compiled()["contract"])
        shot = next(s for s in contract["shots"] if s["shot_id"] == "LAB-S03-02")
        for row in shot["prompt_spec"]["cast"]:
            if row["character_id"] == "CHAR-LEATHER":
                row["face_visibility"] = hc.TWO_SHOT_LISTENER
        text = self._render_first_chunk(contract)
        part = next(p for p in text.split("[Shot ") if "认不认得，我自己看" in p)
        speaker, listener = "Ashi", "The Earless Leatherworker"
        self.assertIn(f"two-shot of {speaker} and {listener}, stacked in depth: {speaker} in the middle ground, "
                      f"three-quarter toward the camera, face and mouth clearly visible; {listener} nearer the camera, "
                      f"seen in profile, facing {speaker}", part)
        self.assertNotIn("back and shoulder", part)
        self.assertIn(f"Only {speaker} speaks.", part)
        self.assertIn(f"{listener} only listens: {listener}'s lips stay closed for the whole shot", part)
        self.assertLess(part.index(f"Only {speaker} speaks."), part.index("<d>"))
        # an over-the-shoulder listener keeps the old words
        plain = self._render_first_chunk(copy.deepcopy(compiled()["contract"]))
        self.assertNotIn("two-shot of", plain)
        self.assertNotIn("only listens", plain)

    def test_lone_back_listener_is_seen_from_behind_never_over_its_own_shoulder(self):
        # 焚骨宴 E09 S01-05 (2026-12-10): the only person in frame is an OTS listener to an offscreen voice
        contract = copy.deepcopy(compiled()["contract"])
        shot = next(s for s in contract["shots"] if s["shot_id"] == "LAB-S03-01")
        keep = shot["prompt_spec"]["cast"][0]
        shot["prompt_spec"]["cast"] = [dict(keep, face_visibility="OTS_LISTENER")]
        text = self._render_first_chunk(contract)
        part = next(p for p in text.split("[Shot ") if "seen from behind" in p)
        self.assertNotIn("back and shoulder soft in the near foreground", part)

    def test_offscreen_subject_is_a_voice_never_drawn_in_all_shots(self):
        cp = hc.ChunkPrompt(duration=8, look="look", setting="court", time_light="day", language="zh")
        cp.subjects = [{"cid": "CHAR-A", "label": "Shen Che", "picture": 2}, {"cid": "CHAR-B", "label": "Matron Liu", "picture": 3}]
        cp.shots = [{"start": 0.0, "framing": "medium shot of Shen Che", "plate": None, "people": ["CHAR-A"],
                     "push": False, "pov": False, "body": []}]
        lines = [ln for ln in cp.render().splitlines() if ln.startswith("<Subject ") and "(appears" in ln or
                 ln.startswith("<Subject ") and "(never on screen" in ln]
        self.assertTrue(any("Matron Liu is heard, never drawn" in ln for ln in lines), lines)
        self.assertFalse(any("Matron Liu's face, hair and clothing" in ln for ln in lines), lines)

    def test_reaction_map_helper(self):
        labels = {"CHAR-A": "Alpha", "CHAR-B": "Beta"}
        got = hc._listener_reactions({"CHAR-B": "Beta looks away", "Alpha": "grips the cup", "CHAR-Z": "leaves"},
                                     ["CHAR-A", "CHAR-B"], labels)
        self.assertEqual(got, ["Alpha: grips the cup", "Beta looks away"])
        self.assertEqual(hc._listener_reactions("Beta looks away", ["CHAR-A"], labels), ["Beta looks away"])
        self.assertEqual(hc._listener_reactions(None, ["CHAR-A"], labels), [])

    def test_three_faces_are_named_not_seated_at_a_table(self):
        contract = copy.deepcopy(compiled()["contract"])
        shot = next(s for s in contract["shots"] if s["shot_id"] == "LAB-S03-01")
        donor = next(r for s in contract["shots"] for r in s["prompt_spec"]["cast"] if r["character_id"] == "CHAR-CHENQI")
        shot["prompt_spec"]["cast"].append(dict(copy.deepcopy(donor), face_visibility="FRONT_FACE_VISIBLE"))
        text = self._render_first_chunk(contract)
        self.assertNotIn("everyone at the table", text)
        self.assertRegex(text, r"of [^.\n]+, [^.\n]+ and [^.\n]+")


class ContinuationFirstShotTest(unittest.TestCase):
    """焚骨宴 E05 VU-010 (2026-12-06): a continuation chunk opens on the previous chunk's tail frame, and its first
    shot -- an author's POV_INSERT of the token on the desk edge -- rendered as "keeps its camera position and
    framing" with only "Nobody speaks": the insert never reached H3.  A chunk's first shot always carries its own
    content, whether or not it chains from a tail frame."""

    def _cp(self):
        return hc.ChunkPrompt(duration=12, look="look", setting="room", time_light="day", language="zh")

    def test_tail_start_pov_insert_goes_in_to_the_insert(self):
        sh = {"start": 0.0, "framing": "close point-of-view insert of half of an ebony token on the desk edge, the "
              "marquis's right fingertips pressing on it", "plate": 4, "people": [], "push": False, "pov": True,
              "tail_start": True, "time_cut": None, "body": ["Nobody speaks; only the room is heard"]}
        text = self._cp()._shot(1, sh)
        self.assertTrue(text.startswith("[Shot 1] The shot begins exactly on <Picture 1>"))
        self.assertIn("ebony token on the desk edge", text)
        self.assertIn("fingertips pressing on it", text)
        self.assertIn("moves straight in to a close point-of-view insert", text)
        self.assertNotIn("keeps its camera position and framing", text)

    def test_tail_start_ordinary_shot_is_still_named(self):
        sh = {"start": 0.0, "framing": "medium shot of Ashi", "plate": 1, "people": ["CHAR-A"], "push": False,
              "pov": False, "tail_start": True, "time_cut": None, "body": ["Ashi sets the jar down"]}
        text = self._cp()._shot(1, sh)
        self.assertIn("from its camera position, a static medium shot of Ashi, the same room as <Picture 1>.", text)
        self.assertIn("Ashi sets the jar down.", text)

    def test_tail_start_push_and_fresh_chunk_unchanged(self):
        push = {"start": 0.0, "framing": "close-up of Ashi", "plate": None, "push": True, "pov": False,
                "tail_start": True, "time_cut": None, "body": []}
        self.assertIn("pushes in slowly and steadily toward a close-up of Ashi", self._cp()._shot(1, push))
        fresh = dict(push, push=False, tail_start=False)
        self.assertEqual(self._cp()._shot(1, fresh),
                         "[Shot 1] The shot begins exactly on <Picture 1>, a static close-up of Ashi.")

    def test_rendered_continuation_chunks_name_their_first_shot(self):
        out = compiled()
        eng = out["eng"]
        cfg = sl.arm_config(FIXTURE, FIXTURE / "none")
        rows = hc.plan_chunks(out["contract"]["shots"])
        tails = [r for r in rows if r["opens_on_previous_tail"]]
        self.assertTrue(tails)
        for row in tails:
            unit, plan, _ = sl.lab_chunk_unit(out["contract"], row, cfg, eng["english_schema"])
            text, _ = eng["renderer"].render_h3_prompt(unit, plan)
            first = re.search(r"^\[Shot 1\][^\n]*", text, re.M).group(0)
            self.assertNotIn("keeps its camera position and framing", first)
            self.assertRegex(first, r"(?:a static|toward a|in to a) \S")


def test_glass_is_not_a_mirror_unless_a_face_is_seen_in_it():
    # POV_GLASS_IS_NOT_A_MIRROR_V1 (ROAN order E01-VU-008, 2026-12-23)
    assert not hc.reflects_a_face("The light on the doorframe turns green, and the mixing console behind the glass "
                                  "lights up.")
    assert hc.reflects_a_face("the bronze mirror shows Ashi's own new face")
    assert hc.reflects_a_face("her face in the dark window glass")
    assert hc.reflects_a_face("the still water reflects the sky")
