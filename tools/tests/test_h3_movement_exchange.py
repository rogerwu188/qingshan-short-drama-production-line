"""MOVEMENT_EXCHANGE_V1 on the real Mac line L02 E02 duel (H3 prompt A/B, 2026-12-08).

The A/B (``NALU短剧工作文件/评审与测试/Mac多线测试_成片/H3动作提示词AB/结论.md``): the same model, references and spend,
only the prompt and start frame changed -- a short, motion-first, single-exchange prompt on a "moment before the move"
keyframe rendered 3/3 beats against 1/3, prop / mask errors ~0.5/3 against 3/3, motion share 40-60 % against 30-35 %.

Fixtures (``fixtures/h3_movement_l02_e02``) are the real L02 E02 files, pruned: the editorial manifest the S2 chunk
planner reads, the production unit E02-VU-002 (its english contract and reference layout), its 7 330-character
production prompt, the A/B B1 prompt, and the series library's scene row locked on the topology diagram.
"""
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
for _p in (_ROOT / "lines" / "nalu" / "runtime" / "tools", _ROOT / "tools", _ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from tools import h3_scene_chunk as hc  # noqa: E402
from tools import build_video_unit_anchor_plan as anchors  # noqa: E402
from tools import hopsapi_image_client as images  # noqa: E402
import character_reference_sheet as sheets  # noqa: E402
import continuity_plan as cont  # noqa: E402
import scene_location_lock as sll  # noqa: E402
import scene_location_still as sls  # noqa: E402

_LONG_TAKE_SAVED: list = []


def setUpModule():  # noqa: N802 -- LONG_TAKE_FIGHT_V1 merges continuing exchanges; these pin the 4 s mode (its switch)
    _LONG_TAKE_SAVED.append(os.environ.get(hc.LONG_TAKE_ENV))
    os.environ[hc.LONG_TAKE_ENV] = "off"


def tearDownModule():  # noqa: N802
    saved = _LONG_TAKE_SAVED.pop() if _LONG_TAKE_SAVED else None
    if saved is None:
        os.environ.pop(hc.LONG_TAKE_ENV, None)
    else:
        os.environ[hc.LONG_TAKE_ENV] = saved

FIX = Path(__file__).resolve().parent / "fixtures" / "h3_movement_l02_e02"
SU, LU = "CHAR-SUCHANGJIN", "CHAR-LUJINGYE"


def editorial_shots() -> list[dict]:
    shots = copy.deepcopy(json.loads((FIX / "E02_EDITORIAL.json").read_text(encoding="utf-8"))["shots"])
    for shot in shots:  # S2 apply_scene_chunk_durations
        shot["duration_seconds"] = hc.natural_shot_seconds(shot)
    return shots


def rows() -> list[dict]:
    return hc.plan_chunks(editorial_shots())


def short(ids):
    return [s.rsplit("-", 1)[-1] for s in ids]


def exchange_unit(row: dict, *, location: bool = True, masked_sheet: bool = False) -> tuple[dict, dict]:
    """The production unit E02-VU-002 re-cut to one exchange row (references: start, the two faces, the plate)."""
    base = json.loads((FIX / "E02_VU002_UNIT.json").read_text(encoding="utf-8"))["unit"]
    unit = copy.deepcopy(base)
    by_id = {s["shot_id"]: s for s in editorial_shots()}
    unit["scene_chunk"] = row
    unit["duration_seconds"] = row["request_seconds"]
    unit["ordered_prompt_specs"] = [copy.deepcopy(by_id[s]["prompt_spec"]) for s in row["shot_ids"]]
    refs = unit["reference_images"][:3]
    if masked_sheet:
        refs[1] = {**refs[1], "path": f"E02_{SU}__MULTIVIEW_REFERENCE_SHEET__MASK_WORN_tsk_x.png"}
    if location:
        refs.append({"path": "scene_location_stills/LOC-YIGUAN-WEST-WALL.png", "role": hc.LOCATION_ROLE})
    unit["reference_images"] = refs
    english = copy.deepcopy(unit["h3_provider_english_contract"])
    english["beats"] = []
    return unit, english


class Planning(unittest.TestCase):
    def test_every_exchange_is_its_own_four_second_call_and_dialogue_is_unchanged(self):
        got = rows()
        self.assertEqual([short(r["shot_ids"]) for r in got],
                         [["01"], ["02", "03"], ["04"], ["05", "06"], ["07"], ["08", "09"], ["10"], ["11"],
                          ["12"], ["13"], ["14"], ["15"]])
        exchanges = [r for r in got if r.get(hc.EXCHANGE_FIELD)]
        self.assertEqual(len(exchanges), 10)  # 2026-12-09: <= 2 engine-split beats (one contact) per exchange
        self.assertEqual({r["request_seconds"] for r in exchanges}, {hc.EXCHANGE_SECONDS})
        for r in exchanges:
            self.assertLessEqual(r["content_seconds"], hc.EXCHANGE_SECONDS)
            self.assertEqual(hc.planned_cut_times(r), [])  # one continuous shot
        # the strike / block beats of one written line share the 4 s; the bind is an exchange of its own
        strike = next(r for r in got if short(r["shot_ids"]) == ["08", "09"])
        self.assertAlmostEqual(sum(strike["seconds"]), 4.0)
        self.assertGreaterEqual(min(strike["seconds"]), hc.EXCHANGE_MIN_BEAT_SECONDS)
        # the dialogue lines are planned exactly as before (no exchange fields, their own lines)
        lines = [r for r in got if not r.get(hc.EXCHANGE_FIELD)]
        self.assertEqual([len(r["lines"]) for r in lines], [2, 1])
        self.assertTrue(all("exchange_start" not in r for r in lines))

    def test_start_frame_rule(self):
        got = {tuple(short(r["shot_ids"])): r for r in rows()}
        # the scene opens on its own keyframe; the first exchange after the dialogue gets the "moment before" frame
        self.assertEqual(got[("01",)]["exchange_start"], "OWN_KEYFRAME")
        self.assertEqual(got[("04",)]["exchange_start"], "MOMENT_BEFORE_KEYFRAME")
        self.assertTrue(got[("04",)]["own_keyframe"])
        self.assertFalse(got[("04",)]["opens_on_previous_tail"])
        # an exchange after an exchange opens on its real tail (no new image)
        for key in [("05", "06"), ("07",), ("08", "09"), ("10",), ("11",), ("12",), ("13",), ("14",)]:
            self.assertEqual(got[key]["exchange_start"], "PREVIOUS_EXCHANGE_TAIL", key)
            self.assertTrue(got[key]["opens_on_previous_tail"])
        self.assertEqual(sum(hc.opens_on_own_keyframe(r) for r in got.values()), 2)
        # the anchor plan and the S6 wave agree: VU for 04 is a new event on its own keyframe
        units = [{"unit_id": f"E02-VU-{i:03d}", "h3_unit_model": "SCENE_CHUNK", "scene_chunk": r,
                  "editorial_shot_ids": r["shot_ids"]} for i, r in enumerate(rows(), 1)]
        own = anchors.scene_chunk_boundary({"status": "PASS", "failures": []}, units[1], units[2],
                                           units[2]["scene_chunk"])
        tail = anchors.scene_chunk_boundary({"status": "PASS", "failures": []}, units[2], units[3],
                                            units[3]["scene_chunk"])
        self.assertEqual((own["boundary_class"], tail["boundary_class"]), ("NEW_EVENT_ANCHOR", "HARD_CONTINUATION"))
        self.assertEqual(cont.ledger_own_start_units(units, {"shots": []}), {"E02-VU-001", "E02-VU-003"})

    def test_prop_state_follows_the_writer(self):
        got = {tuple(short(r["shot_ids"])): r for r in rows()}
        fan = "PROP-YUGUSHAN"
        self.assertEqual(got[("04",)]["prop_states"][fan], "closed")  # 合扇横在剑脊上
        self.assertEqual(got[("08", "09")]["prop_states"][fan], "open")  # 展开扇面架住剑刃
        self.assertEqual(got[("11",)]["prop_states"][fan], "open")  # carried
        self.assertEqual(got[("14",)]["prop_states"][fan], "closed")  # 收扇翻上西墙豁口

    def test_switch_off_restores_the_chunks(self):
        with mock.patch.dict(os.environ, {hc.EXCHANGE_ENV: "off"}):
            legacy = rows()
        self.assertTrue(all(not r.get(hc.EXCHANGE_FIELD) for r in legacy))
        self.assertTrue(all(r["request_seconds"] >= 10 for r in legacy[:-1]))

    def test_a_four_beat_line_is_two_exchanges(self):
        self.assertEqual(hc._exchange_sizes(4), [2, 2])
        self.assertEqual([hc.exchange_beat_seconds({"of": 4, "index": i, "source": "engine_split"})
                          for i in range(1, 5)], [2.0, 2.0, 2.0, 2.0])
        self.assertIsNone(hc.exchange_beat_seconds({"of": 1, "index": 1, "source": "writer"}))


class Prompt(unittest.TestCase):
    def render(self, key, **kw):
        row = next(r for r in rows() if short(r["shot_ids"]) == key)
        unit, english = exchange_unit(row, **kw)
        return hc.render_unit(unit, {"unit_id": "E02-VU-X"}, english, [])

    def test_short_motion_first_fixed_order(self):
        production = (FIX / "E02-VU-002_PRODUCTION_PROMPT.txt").read_text(encoding="utf-8")
        self.assertGreater(len(production), 5000)
        self.assertIn("retention_analysis", production)
        self.assertRegex(production, r"(?i)torch")  # the header prop that opened every A clip on torches
        for row in [r for r in rows() if r.get(hc.EXCHANGE_FIELD)]:
            text, receipt = self.render(short(row["shot_ids"]))
            # ACTION_COVERAGE_V1: the cap grows by the coverage camera words only
            self.assertLessEqual(len(text), hc.EXCHANGE_PROMPT_MAX + hc.COVERAGE_CAMERA_MAX_EXTRA
                                 + hc.RESULT_SENTENCE_MAX + 1, row["shot_ids"])  # + the written result (WRITTEN_RESULT_V1)
            self.assertEqual(receipt["scene_chunk_coverage"]["status"], "PASS")
            parts = text.split("\n")
            self.assertTrue(parts[1].startswith(("One continuous 4-second shot starting on <Picture 1>.",
                                                 "One continuous 4-second shot starting on <Picture 1> as its very "
                                                 "first frame")))
            self.assertIn("Medium-wide two-shot, ", parts[1])  # ACTION_COVERAGE_V1: both fighters in one frame
            self.assertTrue(parts[-2].startswith("Setting: "))
            self.assertTrue(parts[-1].startswith("Sound: ") and parts[-1].endswith("no slow motion."))
            self.assertIn("impact sound effects synced to each contact", parts[-1])
            self.assertIn("no music", parts[-1])
            chars = parts[2:-2]
            self.assertEqual(len(chars), 2)  # one line per character
            for forbidden in ("retention_analysis", "subject_definitions", "[Shot 2]", "never on the lens",
                              "This is a fight beat", "nothing appears"):
                self.assertNotIn(forbidden, text)
            # a torch only where the writer's own move uses one (14: her toes push off a fallen torch)
            self.assertNotRegex("\n".join(parts[1:]), r"(?i)\btorch")
            self.assertNotRegex(text, r"(?i)\bthen\b")
            self.assertNotRegex(text, r"[㐀-鿿]")
            self.assertIn("walls and light as in the empty set of <Picture 4>; <Picture 1> only places the people", parts[-2])
            # ROOM_FROM_STILL_V1 (L02 E04): the previous tail never defines the room once a room picture exists
            self.assertNotIn("same place and light as <Picture 1>", parts[-2])

    def test_the_strike_exchange_reads_like_the_ab_b1_prompt(self):
        text, receipt = self.render(["08", "09"])
        first = text.split("\n")[0]
        self.assertTrue(first.startswith("Lu Jingye chops downward from the step; Su Changjin opens the fan"))
        # 2026-12-09 one contact per exchange: the bind (sparks rolling down the fan ribs) is the next exchange
        self.assertIn("sparks", self.render(["10"])[0].split("\n")[0])
        su = next(line for line in text.split("\n") if line.startswith("Su Changjin (face from <Picture 2>"))
        self.assertIn("ghost mask worn over the face the whole time", su)
        self.assertIn("no second mask", su)  # the default sheet still carries the mask at the waist
        self.assertIn("folding fan, fully open, in the right hand", su)
        lu = next(line for line in text.split("\n") if line.startswith("Lu Jingye (face from <Picture 3>"))
        self.assertIn("narrow straight sword in the right hand", lu)
        self.assertEqual(receipt["movement_exchange"]["masked"], [SU])
        b1 = (FIX / "AB_B1_strike.txt").read_text(encoding="utf-8")
        self.assertLess(abs(len(text) - len(b1)), 300 + hc.COVERAGE_CAMERA_MAX_EXTRA)  # + the coverage camera words

    def test_parry_keeps_the_fan_closed_and_the_sword_at_the_waist_before_the_draw(self):
        text, _ = self.render(["04"])
        self.assertIn("folding fan, closed, in the right hand", text)
        self.assertIn("narrow straight sword at the waist", text)

    def test_masked_sheet_drops_the_second_mask_words(self):
        text, receipt = self.render(["08", "09"], masked_sheet=True)
        self.assertNotIn("no second mask", text)
        self.assertEqual(receipt["movement_exchange"]["mask_variant"], [SU])


class References(unittest.TestCase):
    def test_topology_diagram_is_never_the_location_reference(self):
        row = json.loads((FIX / "SCENE_ROW_WEST_WALL.json").read_text(encoding="utf-8"))["row"]
        artifact = row["artifacts"][0]
        self.assertEqual(artifact["role"], "PLACE_TOP_DOWN_COMPLETE_SPACE_MAP")
        self.assertTrue(sll.is_topology_diagram(artifact))
        self.assertTrue(sll.is_topology_diagram("/x/space_map_assets/places/GSM-NALU-YIGUAN-WEST-WALL_V1.png"))
        self.assertTrue(sll.is_topology_diagram("E02_EPISODE_GLOBAL_SPACE_MAP_V1.png"))
        self.assertFalse(sll.is_topology_diagram("/x/scene_location_stills/LOC-YIGUAN-WEST-WALL.png"))
        self.assertFalse(sll.is_topology_diagram("/x/keyframes/E02-S01-01-keyframe-v1.png"))
        with tempfile.TemporaryDirectory() as tmp:
            # the series library row exists on disk with the diagram as its only artifact: no plate -> S5 still
            gsm = Path(tmp) / "space_map_assets" / "places" / "GSM-NALU-YIGUAN-WEST-WALL_V1.png"
            gsm.parent.mkdir(parents=True)
            gsm.write_bytes(b"png")
            live = copy.deepcopy(row)
            live["artifacts"][0]["path"] = str(gsm)
            library = {"assets": {"scenes": {"LOC-YIGUAN-WEST-WALL": live}}}
            self.assertFalse(sls._locked_plate(library, "LOC-YIGUAN-WEST-WALL"))
            # every unit (dialogue ones too) asks the same resolver: the diagram is refused, the scene keyframe
            # of a shot with the same cast is used instead
            shots = editorial_shots()
            kf = Path(tmp) / "keyframes"
            kf.mkdir()
            (kf / "E02-S01-01-keyframe-v1.png").write_bytes(b"png")
            for unit_shots in (["E02-S01-02", "E02-S01-03"], ["E02-S01-04"]):
                ref = sll.location_reference_for_unit({"reference_image_paths": []}, unit_shots, {"shots": shots},
                                                      scene_plate=lambda loc: gsm, keyframe_dir=kf)
                self.assertEqual(ref["source"], "SCENE_KEYFRAME", unit_shots)
                self.assertFalse(sll.is_topology_diagram(ref["path"]))

    def test_masked_fighter_needs_a_mask_worn_sheet_once_per_series(self):
        masked = hc.masked_movement_characters(editorial_shots())
        self.assertEqual(set(masked), {SU})
        self.assertEqual(masked[SU]["prop_id"], "PROP-GUIMIAN")
        words = hc.mask_state_description(masked[SU])
        self.assertIn("只有这一个面具", words)
        contract = {"shots": editorial_shots()}
        self.assertEqual(set(sheets.implied_mask_variants(contract)), {SU})
        with mock.patch.dict(os.environ, {hc.EXCHANGE_ENV: "off"}):
            self.assertEqual(sheets.implied_mask_variants(contract), {})


class Cost(unittest.TestCase):
    """E02-size piece: the plan is about neutral against what E02 really spent on media (70.34)."""

    def setUp(self):  # the comparison was made with gpt-image-2, which billed its references
        ctx = images.serving(images.ASPECT_MODEL)
        ctx.__enter__()
        self.addCleanup(ctx.__exit__, None, None, None)

    def test_image_price_follows_the_reference_count(self):
        self.assertAlmostEqual(images.estimated_task_credits(environ={}, references=9), 8.5)  # settled 8.5 / 8.66
        self.assertAlmostEqual(images.estimated_task_credits(environ={}, references=3), 3.4)  # A/B 2.54 / 5.06
        self.assertEqual(images.estimated_batch_credits(1, environ={}), 2)

    def test_e02_media_estimate(self):
        h3_rate = 1.085  # HopsAPI 480p reference-image rate (credits / s)
        got = rows()
        h3 = sum(r["request_seconds"] for r in got) * h3_rate
        keyframes = sum(hc.opens_on_own_keyframe(r) for r in got) * images.estimated_task_credits(
            environ={}, references=9)
        still = images.estimated_task_credits(environ={}, references=1)  # one people-free plate for the wall
        new = round(h3 + keyframes + still, 1)
        old_actual = 53.18 + 17.16  # E02 ledger: H3 + keyframes (incl. one redo of each)
        old_plan = 36 * h3_rate + images.estimated_task_credits(environ={}, references=9)
        # 2026-12-09: the bind of 08-10 is an exchange of its own (+4 s; one contact per 4 s unit)
        self.assertEqual(sum(r["request_seconds"] for r in got), 49)
        self.assertLess(abs(new - 71.9), 1.0)
        self.assertLess(new - old_actual, 2)  # owner 2026-12-09: a little cost for readability (one contact / unit)
        self.assertLess(new - old_plan, 26)


if __name__ == "__main__":
    unittest.main()


class L03FaceCapAndMoves(unittest.TestCase):
    """Mac line L03 E02 (2026-12-08): VU-001 grouped six people into one call (7 pictures; the batch QA said PASS),
    and a stale position was restated after a move (Crusher "outside the door" after he came in, Alessandro
    "seated behind her chair" after he slid down the wall).  Real E02 screenplay + CAST_PROPS."""

    @classmethod
    def setUpClass(cls):
        import screenplay_compile as spc  # noqa: PLC0415
        fix = Path(__file__).resolve().parent / "fixtures" / "h3_movement_l03_e02"
        cast = spc.read_light_yaml((fix / "E02_CAST_PROPS.yaml").read_text(encoding="utf-8"))
        out = spc.compile_screenplay(spc.parse((fix / "E02_SCREENPLAY.md").read_text(encoding="utf-8")), cast, {}, {},
                                     episode="E02", translations=None, brief={}, en_fallback=True)
        cls.shots = out["contract"]["shots"]
        for shot in cls.shots:
            shot["duration_seconds"] = hc.natural_shot_seconds(shot)

    def where(self, shot_id, cid):
        shot = next(s for s in self.shots if s["shot_id"] == shot_id)
        return ((shot["prompt_spec"].get("continuity") or {}).get("people") or {}).get(cid, {}).get("where", "")

    def test_position_follows_the_move(self):
        self.assertIn("门外", self.where("E02-S01-01", "CHAR-CRUSHER"))  # before he breaks in
        for sid in ("E02-S01-05", "E02-S01-08"):
            self.assertNotIn("门外", self.where(sid, "CHAR-CRUSHER"), sid)
        self.assertNotIn("门外", self.where("E02-S01-09", "CHAR-CRUSHER"))
        # S01-09 is Gunnar's line "You die in this room, princess." -- its 听= note has Graziana react, so she is the
        # listener; Crusher (the old "first present person" fallback) is no longer framed (Mac line L01 E02 fix)
        nine = next(s for s in self.shots if s["shot_id"] == "E02-S01-09")
        self.assertEqual((nine["prompt_spec"].get("role_semantic_disambiguation") or {}).get("dialogue_listener_id"),
                         "CHAR-GRAZIANA")
        if self.where("E02-S01-09", "CHAR-CRUSHER"):
            self.assertIn("长桌", self.where("E02-S01-09", "CHAR-CRUSHER"))
        self.assertIn("椅背后", self.where("E02-S01-07", "CHAR-ALESSANDRO"))  # the slide happens in this shot
        for sid in ("E02-S01-11", "E02-S01-12"):
            self.assertNotIn("椅背后", self.where(sid, "CHAR-ALESSANDRO"), sid)
            self.assertIn("墙", self.where(sid, "CHAR-ALESSANDRO"), sid)

    def test_six_people_in_one_shot_get_three_faces(self):
        first = next(s for s in self.shots if s["shot_id"] == "E02-S01-01")
        self.assertEqual(len(hc.shot_people(first)), 6)
        faces = hc.chunk_face_people([first])
        self.assertEqual(len(faces), hc.MAX_PEOPLE_PER_CHUNK)
        self.assertEqual(faces[0], "CHAR-CRUSHER")  # the action's subject first
        row = hc.plan_chunks(copy.deepcopy(self.shots))[0]
        unit = {"unit_id": "E02-VU-001", "h3_unit_model": "SCENE_CHUNK", "scene_chunk": row,
                "duration_seconds": row["request_seconds"], "dialogue_language": "en",
                "ordered_prompt_specs": [copy.deepcopy(first["prompt_spec"])],
                "reference_images": [{"path": "kf.png", "role": "ADMITTED_NEW_EVENT_ENTRY_STATE"}]
                + [{"path": f"{c}.png", "role": "CHARACTER_IDENTITY_REFERENCE", "entity_id": c} for c in faces]
                + [{"path": "still.png", "role": hc.LOCATION_ROLE}]}
        text, receipt = hc.render_unit(unit, {"unit_id": "E02-VU-001"}, {"beats": []}, [])
        self.assertLessEqual(receipt["pictures"], hc.MAX_PICTURES)
        self.assertEqual(len(re.findall(r"\(face from <Picture \d+>\)", text)), 3)
        self.assertIn("stay in the background", text)
        self.assertLessEqual(max(int(n) for n in re.findall(r"<Picture (\d+)>", text)), hc.MAX_PICTURES)


class WrittenResult(unittest.TestCase):
    """WRITTEN_RESULT_V1 (Mac lines L02 E04 VU-005/006/009/011, L03 E03 VU-009, 2026-12-09): the writer's 出= of an
    exchange is the state the 4 s lands on; H3 used to play the first contact and fall back to <Picture 1>'s pose."""

    def render(self, key, mutate=None):
        row = next(r for r in rows() if short(r["shot_ids"]) == key)
        unit, english = exchange_unit(row)
        if mutate:
            mutate(unit)
        return hc.render_unit(unit, {"unit_id": "E02-VU-X"}, english, [])[0]

    def test_the_last_beats_exit_ends_the_motion_line(self):
        first = self.render(["13"]).split("\n")[0]
        self.assertIn(". By the last frame: Su Changjin is retreating to the base of the wall", first)
        # the LAST beat's exit, an article lower-cased after the colon; a beat without English guesses nothing
        specs = [{"continuity": {"exit_en": "The fan lies on the step."}},
                 {"continuity": {"exit_en": "His back hits the pillar and dust falls."}}]
        self.assertEqual(hc.written_result(specs), "his back hits the pillar and dust falls")
        self.assertEqual(hc.result_sentence(hc.written_result(specs[:1])), "By the last frame: the fan lies on the step.")
        self.assertEqual(hc.written_result([{"continuity": {"exit": "他后背撞在红木柱上"}}]), "")

    def test_no_written_exit_no_sentence(self):
        self.assertNotIn("By the last frame", self.render(["08", "09"]))  # the bind exchange has no 出=

        def held(unit):
            unit["ordered_prompt_specs"][-1].setdefault("continuity", {})["exit_en"] = "Su Changjin freezes"
        self.assertNotIn("By the last frame", self.render(["13"], held))

    def test_the_result_goes_before_any_motion_word(self):
        def tight(unit):
            spec = unit["ordered_prompt_specs"][-1]
            spec["action"]["performance"] = {"business_en": "Su Changjin " + ", ".join(
                f"steps through guard number {i} and turns her fan edge" for i in range(40))}
        text = self.render(["13"], tight)
        self.assertNotIn("By the last frame", text)  # dropped before the motion is clipped
        self.assertIn("guard number 0", text)

    def test_wrapping_thread_is_not_a_throw(self):
        kinds = cont_kinds("苏长今扇柄一旋，银丝从扇骨里甩出，一圈圈锁住陆惊野的剑身。")
        self.assertNotIn("thrown", kinds)
        self.assertIn("thrown", cont_kinds("她甩出飞刀，钉进门框。"))


def cont_kinds(text: str) -> list:
    import action_kinds  # noqa: PLC0415
    return action_kinds.classify(text, fight=True)
