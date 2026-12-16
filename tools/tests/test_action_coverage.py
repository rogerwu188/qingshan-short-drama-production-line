"""ACTION_COVERAGE_V1 on the real Mac line L03 E02 gunfight (owner 2026-12-09) and the L02 E02 sword duel.

Owner on ``L03_动作片段.mp4``: real action now, but the camera is stiff and a viewer cannot follow who does what to whom.
Frames: every exchange a tight single, thrower and target never in one frame, no shot of where everyone stands; the
room changed every unit (club -> grey office -> bar -> EXIT room: no people-free location still had been made, five
units carried no room picture at all); Gunnar's face on Crusher / on Raul's body when a unit opened on a previous tail
showing other people.

Fixtures (``fixtures/h3_movement_l03_e02``) are the real L03 E02 files, pruned: the editorial manifest the S2 chunk
planner reads and the production units E02-VU-005 (exchange) and E02-VU-006 (dialogue chunk).
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

_ROOT = Path(__file__).resolve().parents[2]
for _p in (_ROOT / "lines" / "nalu" / "runtime" / "tools", _ROOT / "tools", _ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from tools import h3_scene_chunk as hc  # noqa: E402
import scene_location_lock as sll  # noqa: E402
import scene_location_still as sls  # noqa: E402
import build_keyframe_manifest as bkm  # noqa: E402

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

FIX = Path(__file__).resolve().parent / "fixtures" / "h3_movement_l03_e02"
FIX_L02 = Path(__file__).resolve().parent / "fixtures" / "h3_movement_l02_e02"
GRAZ, GUN, CRU, RAUL, ALE, DIEGO, SANTOS = ("CHAR-GRAZIANA", "CHAR-GUNNAR", "CHAR-CRUSHER", "CHAR-RAUL",
                                            "CHAR-ALESSANDRO", "CHAR-DIEGO", "CHAR-SANTOS")


def editorial() -> dict:
    return json.loads((FIX / "E02_EDITORIAL.json").read_text(encoding="utf-8"))


def shots(path: Path = FIX / "E02_EDITORIAL.json", language: str = "en") -> list[dict]:
    out = copy.deepcopy(json.loads(path.read_text(encoding="utf-8"))["shots"])
    for shot in out:
        shot["duration_seconds"] = hc.natural_shot_seconds(shot, language)
    return out


def rows() -> list[dict]:
    with mock.patch.dict(os.environ, {hc.EXCHANGE_ENV: "1"}):
        return hc.plan_chunks(shots(), language="en")


def units() -> dict:
    return json.loads((FIX / "E02_UNITS_VU005_VU006.json").read_text(encoding="utf-8"))


def row_for(shot_ids: list[str]) -> dict:
    return next(r for r in rows() if r["shot_ids"] == shot_ids)


class CoveragePlan(unittest.TestCase):
    def test_every_exchange_gets_a_pair_the_ladder_and_one_screen_direction(self):
        got = [r for r in rows() if r.get(hc.EXCHANGE_FIELD)]
        cov = [r[hc.COVERAGE_FIELD] for r in got]
        self.assertEqual([c["ladder"] for c in cov],
                         ["ESTABLISH", "EXCHANGE", "REESTABLISH", "REESTABLISH", "EXCHANGE", "REESTABLISH",
                          "RESOLUTION"])
        # who does what to whom: the receiver is the person the action text names, not a listener in the room
        # (2026-12-09: the 5-beat line 03-07 is three exchanges of <= 2 beats: 03-04, 05-06, 07)
        self.assertEqual([c["pair"] for c in cov],
                         [[CRU, GUN], [GRAZ, GUN], [SANTOS, DIEGO], [ALE, GRAZ], [ALE, GRAZ], [RAUL, CRU],
                          [GRAZ, GUN]])
        # one 180-degree line for the whole fight, Graziana's side left (she initiates), Gunnar's right
        self.assertTrue(all(c["sides"] == {GRAZ: "left", GUN: "right"} for c in cov))
        # START_FRAME_CAST_V1: a unit whose previous tail shows other people than the ones it needs gets its own
        # keyframe (VU-003: Gunnar's face on Crusher); the same pair continues on the real tail (no hand-off)
        self.assertEqual([r.get("own_keyframe_reason") for r in got],
                         [None, hc.TAIL_CAST_CHANGE, hc.TAIL_CAST_CHANGE, hc.TAIL_CAST_CHANGE, None,
                          hc.TAIL_CAST_CHANGE, "AFTER_NON_EXCHANGE"])
        self.assertTrue(got[4]["opens_on_previous_tail"])
        self.assertEqual(cov[4]["handoff"], [])
        self.assertTrue(all(c["handoff"] == [] for c in cov))

    def test_tail_with_other_people_or_a_crowd_gets_its_own_keyframe(self):
        def shot(sid, cast, actor="", text=""):
            return {"shot_id": sid, "scene_id": "S1", "prompt_spec": {
                "cast": [{"character_id": c, "character": c[5:]} for c in cast],
                "action": {"subject_id": actor or cast[0], "primary_action": text}}}
        crowd = shot("S1-01", ["CHAR-A", "CHAR-B", "CHAR-C", "CHAR-D", "CHAR-E"])
        pair = shot("S1-02", ["CHAR-A", "CHAR-B"], text="A strikes B")
        other = shot("S1-03", ["CHAR-C", "CHAR-D"], text="C strikes D")
        same = shot("S1-04", ["CHAR-A", "CHAR-B"], text="B strikes A")
        self.assertEqual(hc.tail_start_refusal([crowd], False, [pair], True), hc.TAIL_CROWDED)
        self.assertEqual(hc.tail_start_refusal([pair], True, [other], True), hc.TAIL_CAST_CHANGE)
        self.assertEqual(hc.tail_start_refusal([pair], True, [same], True), "")
        # the tail's people are all in the next unit (one joins): no swap, it opens on the tail
        joins = shot("S1-05", ["CHAR-A", "CHAR-B", "CHAR-C"], actor="CHAR-C", text="C strikes A")
        self.assertEqual(hc.tail_start_refusal([pair], True, [joins], True), "")

    def test_dialogue_chunk_of_the_fight_knows_who_its_start_frame_shows(self):
        row = row_for(["E02-S01-09"])
        # VU-006: Raul + Crusher in the tail, Gunnar's line -> its own keyframe (Raul became "Gunnar")
        self.assertFalse(row["opens_on_previous_tail"])
        self.assertEqual(row["own_keyframe_reason"], hc.TAIL_CAST_CHANGE)
        self.assertNotIn("tail_people", row)
        self.assertNotIn(hc.COVERAGE_FIELD, row)

    def test_sword_duel_gets_the_same_grammar(self):
        with mock.patch.dict(os.environ, {hc.EXCHANGE_ENV: "1"}):
            got = hc.plan_chunks(shots(FIX_L02 / "E02_EDITORIAL.json", "zh"))
        cov = [r[hc.COVERAGE_FIELD] for r in got if r.get(hc.EXCHANGE_FIELD)]
        self.assertGreaterEqual(len(cov), 3)
        self.assertEqual(cov[0]["ladder"], "ESTABLISH")
        self.assertEqual(cov[-1]["ladder"], "RESOLUTION")
        self.assertEqual(len({json.dumps(c["sides"], sort_keys=True) for c in cov}), 1)
        self.assertEqual(sorted(cov[0]["sides"].values()), ["left", "right"])
        self.assertTrue(all(len(c["pair"]) == 2 for c in cov))

    def test_reestablish_after_twelve_seconds_and_breath_after_three_fast_exchanges(self):
        fake = []
        for i in range(1, 7):
            fake.append({"chain_id": "S1", "shot_ids": [f"E01-S01-{i:02d}"], "content_seconds": 4.0,
                         hc.EXCHANGE_FIELD: True, "opens_on_previous_tail": i > 1})
        people = [{"shot_id": f"E01-S01-{i:02d}", "scene_id": "S1", "prompt_spec": {
            "cast": [{"character_id": "CHAR-A"}, {"character_id": "CHAR-B"}],
            "action": {"subject_id": "CHAR-A", "primary_action": "A 一刀劈向 B"}}} for i in range(1, 7)]
        hc.plan_action_coverage(fake, people)
        ladders = [r[hc.COVERAGE_FIELD]["ladder"] for r in fake]
        self.assertEqual(ladders, ["ESTABLISH", "EXCHANGE", "EXCHANGE", "REESTABLISH", "EXCHANGE", "RESOLUTION"])
        self.assertEqual([r[hc.COVERAGE_FIELD]["breath_after"] for r in fake],
                         [False, False, True, False, False, False])


class CoverageCamera(unittest.TestCase):
    def test_motivated_move_follows_the_kind_and_connects_both_parties(self):
        move = hc.coverage_move
        self.assertIn("pans with the thrown object from Ann's hand to Bo", move("thrown", "Ann", "Bo", fires=False,
                                                                             armed=False))
        self.assertIn("whip-pan from Ann along the line of fire to Bo", move("firearm", "Ann", "Bo", fires=True,
                                                                             armed=True))
        self.assertIn("blade's path from Ann to Bo", move("blade", "Ann", "Bo", fires=False, armed=True))
        self.assertIn("rides the strike from where it starts at Ann across the gap to Bo", move("energy", "Ann", "Bo",
                                                                                   fires=False, armed=False))
        # an unarmed actor in a gun / blade exchange (the shot comes from off screen; a kick in a sword fight)
        self.assertIn("follows the move from Ann into Bo", move("firearm", "Ann", "Bo", fires=True, armed=False))
        self.assertIn("follows the move from Ann into Bo", move("blade", "Ann", "Bo", fires=False, armed=False))

    def test_resolution_ends_wide_on_the_winner_only_after_a_hit(self):
        cov = {"ladder": "RESOLUTION", "pair": ["A", "B"], "sides": {"A": "left", "B": "right"}}
        hit = hc.coverage_camera(cov, lambda c: c, seconds=4, kind="hand", fires=False, armed=False, hit=True)
        self.assertIn("a wide of A over B", hit)
        self.assertIn("a quick push-in on the impact", hit)
        escape = hc.coverage_camera(cov, lambda c: c, seconds=4, kind="hand", fires=False, armed=False, hit=False)
        self.assertNotIn("over B", escape)
        self.assertIn("eases back to a wide", escape)
        self.assertTrue(hit.startswith("One continuous 4-second shot starting on <Picture 1>."))


class ExchangePrompt(unittest.TestCase):
    def unit(self, with_coverage: bool = True) -> tuple[dict, dict]:
        unit = copy.deepcopy(units()["E02-VU-005"])
        row = copy.deepcopy(row_for(["E02-S01-08"]))
        # a row planned before START_FRAME_CAST_V1 (opens on the tail that shows Alessandro and Graziana)
        row.update(opens_on_previous_tail=True)
        row.pop("own_keyframe", None)
        row[hc.COVERAGE_FIELD]["handoff"] = [ALE, GRAZ]
        if not with_coverage:
            row = {k: v for k, v in row.items() if k != hc.COVERAGE_FIELD}
        unit["scene_chunk"] = row
        unit["reference_images"] = unit["reference_images"] + [{"path": "E02-S01-01-keyframe-v1.png",
                                                                "role": hc.LOCATION_ROLE}]
        return unit, unit["h3_provider_english_contract"]

    def test_vu005_two_shot_handoff_direction_and_distinct_people(self):
        unit, english = self.unit()
        with mock.patch.dict(os.environ, {hc.EXCHANGE_ENV: "1"}):
            text, extra = hc.render_exchange(unit, {"unit_id": "E02-VU-005"}, english)
        self.assertIn("Medium-wide two-shot, Raul and Crusher both in frame", text)
        self.assertIn("<Picture 1> is the previous moment, showing Alessandro Bruciere and Graziana Nero, who keep "
                      "their own faces", text)
        self.assertIn("Screen direction for the whole fight: Graziana Nero's side left of frame, Gunnar's side right.",
                      text)
        self.assertIn("quick wide of where everyone now stands", text)
        self.assertIn("Crusher (face from <Picture 3>; broad jaw, bald head)", text)
        # the whole written motion stays: the coverage words grow the cap by their own length only
        self.assertIn("Crusher goes limp on the tabletop and stops moving", text)
        self.assertEqual(extra["movement_exchange"]["coverage"]["pair"], [RAUL, CRU])
        # + the written result sentence (WRITTEN_RESULT_V1, the cap grows by exactly that)
        self.assertLessEqual(len(text), hc.EXCHANGE_PROMPT_MAX + hc.COVERAGE_CAMERA_MAX_EXTRA
                             + hc.RESULT_SENTENCE_MAX + 1)
        self.assertIn("the walls, furniture and light of <Picture 4> without its people", text)

    def test_a_row_planned_before_the_coverage_pass_keeps_the_old_camera(self):
        unit, english = self.unit(with_coverage=False)
        with mock.patch.dict(os.environ, {hc.EXCHANGE_ENV: "1"}):
            text, _ = hc.render_exchange(unit, {"unit_id": "E02-VU-005"}, english)
        self.assertIn("handheld camera at medium close-up that follows their weight", text)
        self.assertNotIn("two-shot", text)
        # + the written result sentence (WRITTEN_RESULT_V1, the cap grows by exactly that)
        self.assertLessEqual(len(text), hc.EXCHANGE_PROMPT_MAX + hc.RESULT_SENTENCE_MAX + 1)


class DialogueChunkIdentity(unittest.TestCase):
    def test_vu006_start_note_names_the_people_its_tail_really_shows(self):
        unit = copy.deepcopy(units()["E02-VU-006"])
        row = copy.deepcopy(row_for(["E02-S01-09"]))
        row.update(opens_on_previous_tail=True, tail_people=[RAUL, CRU])  # planned before START_FRAME_CAST_V1
        row.pop("own_keyframe", None)
        unit["scene_chunk"] = row
        unit["reference_images"] = unit["reference_images"] + [{"path": "E02-S01-01-keyframe-v1.png",
                                                                "role": hc.LOCATION_ROLE}]
        rows_x = [{"character_id": GUN, "audio_slot": "Audio1"}]
        text, _ = hc.render_unit(unit, {"unit_id": "E02-VU-006"}, unit["h3_provider_english_contract"], rows_x)
        self.assertIn("<Picture 1> is the first frame of [Shot 1]: the previous moment's last frame, which shows Raul, "
                      "who keep their own faces", text)
        # a room picture with people in it is never called "the empty location plate"
        self.assertNotIn("empty location plate", text)
        self.assertIn("the people in it only show where everyone stands", text)


class LocationLock(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.kf = Path(self.tmp.name) / "keyframes"
        self.kf.mkdir()
        for sid, derived in (("E02-S01-01", False), ("E02-S01-02", True), ("E02-S01-10", False),
                             ("E02-S01-11", True)):
            (self.kf / f"{sid}-keyframe-v1.png").write_bytes(sid.encode())
            if derived:
                (self.kf / f"{sid}-keyframe-v1.derived.json").write_text("{}", encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def ref(self, unit_shots: list[str], start: str, room_first: bool = True):
        unit = {"reference_image_paths": [start]}
        return sll.location_reference_for_unit(unit, unit_shots, editorial(), keyframe_dir=self.kf,
                                               room_first=room_first)

    def test_every_fight_unit_takes_the_scenes_first_generated_keyframe_as_its_room(self):
        tail = str(Path(self.tmp.name) / "real_final_frames" / "E02-VU-001.png")
        got = self.ref(["E02-S01-02"], tail)
        self.assertEqual((got["source"], got["source_shot_id"]), (sll.SCENE_FIRST_KEYFRAME, "E02-S01-01"))
        # never a later keyframe that drifted (S01-10 had invented an EXIT room), nor a previous unit's tail
        got = self.ref(["E02-S01-06", "E02-S01-07"], tail)
        self.assertEqual(got["source_shot_id"], "E02-S01-01")
        self.assertEqual(got["people_shown"], sorted([CRU, GUN, GRAZ, ALE, RAUL, DIEGO]))

    def test_the_unit_that_opens_on_that_frame_needs_no_second_copy(self):
        self.assertIsNone(self.ref(["E02-S01-01"], str(self.kf / "E02-S01-01-keyframe-v1.png")))

    def test_outside_a_fight_the_cast_subset_rule_stays(self):
        # S01-02 (Graziana + Gunnar) is a derived tail: a generated subset keyframe goes first; S01-10 qualifies
        got = self.ref(["E02-S01-02"], "tail.png", room_first=False)
        self.assertEqual((got["source"], got["source_shot_id"]), ("SCENE_KEYFRAME", "E02-S01-10"))


class SeriesStill(unittest.TestCase):
    def test_a_location_still_is_made_once_per_series(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            still = sls.stills_dir(root, "E01") / "E01_LOC-CLUB-CONFERENCE_LOCATION_STILL.png"
            still.parent.mkdir(parents=True)
            still.write_bytes(b"room")
            sls.atomic_json(sls.registry_path(root, "E01"), {"locations": {"LOC-CLUB-CONFERENCE": {
                "status": sls.READY, "path": str(still), "sha256": hashlib.sha256(b"room").hexdigest()}}})
            (root / "preproduction" / "E02").mkdir(parents=True)
            self.assertEqual(sls.registered_still("LOC-CLUB-CONFERENCE", episode="E02", runtime_root=root), still)
            kf = root / "kf"
            kf.mkdir()
            (kf / "E02-S01-01-keyframe-v1.png").write_bytes(b"x")
            self.assertEqual(sls.plan(editorial(), kf, episode="E02", runtime_root=root), [])
            self.assertIsNone(sls.registered_still("LOC-OTHER", episode="E02", runtime_root=root))


class KeyframeRoom(unittest.TestCase):
    def inputs(self, folder: Path):
        ed = editorial()
        return types.SimpleNamespace(dir=folder, episode="E02", seedance=ed)

    def test_a_new_keyframe_is_drawn_on_the_scenes_first_keyframe_instead_of_the_topology_diagram(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "keyframes").mkdir()
            (folder / "keyframes" / "E02-S01-01-keyframe-v1.png").write_bytes(b"first")
            shot = next(s for s in editorial()["shots"] if s["shot_id"] == "E02-S01-10")
            with mock.patch.object(bkm._np, "RUNTIME_ROOT", str(folder / "runtime")):
                got = bkm.room_reference_binding(self.inputs(folder), shot, "LOC-CLUB-CONFERENCE")
            self.assertEqual((got["role"], got["kind"], got["source_shot_id"]),
                             ("scene", bkm.ROOM_KEYFRAME_KIND, "E02-S01-01"))
            self.assertEqual(got["sha256"], hashlib.sha256(b"first").hexdigest())
            # a keyframe already on disk keeps the binding (and prompt bytes) it was made with
            (folder / "keyframes" / "E02-S01-10-keyframe-v1.png").write_bytes(b"made")
            with mock.patch.object(bkm._np, "RUNTIME_ROOT", str(folder / "runtime")):
                self.assertIsNone(bkm.room_reference_binding(self.inputs(folder), shot, "LOC-CLUB-CONFERENCE"))

    def test_a_rebuild_keeps_the_room_picture_an_existing_keyframe_was_made_with(self):
        # ROAN order E01 (0430, 2026-12-16): S5 rebuilt the manifest before Q1 was admitted and every prompt lost it
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "keyframes").mkdir()
            (folder / "keyframes" / "E02-S01-10-keyframe-v1.png").write_bytes(b"made")
            still = folder / "still.png"
            still.write_bytes(b"room")
            row = {"role": "scene", "entity_id": "LOC-CLUB-CONFERENCE", "kind": bkm.ROOM_STILL_KIND,
                   "path": str(still), "sha256": hashlib.sha256(b"room").hexdigest()}
            (folder / "E02_KEYFRAME_IMAGE_MANIFEST_V1.json").write_text(json.dumps({"tasks": [
                {"shot_id": "E02-S01-10", "reference_bindings": [{"role": "character"}, row]}]}))
            shot = next(s for s in editorial()["shots"] if s["shot_id"] == "E02-S01-10")
            with mock.patch.object(bkm._np, "RUNTIME_ROOT", str(folder / "runtime")):
                self.assertEqual(bkm.room_reference_binding(self.inputs(folder), shot, "LOC-CLUB-CONFERENCE"), row)
                still.write_bytes(b"another room")
                self.assertIsNone(bkm.room_reference_binding(self.inputs(folder), shot, "LOC-CLUB-CONFERENCE"))

    def test_topology_diagram_is_recognised(self):
        self.assertTrue(bkm._topology_artifact("space_map_assets/places/GSM-NALU-CLUB-CONFERENCE_V1.png"))
        self.assertFalse(bkm._topology_artifact("keyframes/E02-S01-01-keyframe-v1.png"))


class PipelineStill(unittest.TestCase):
    def test_s6_makes_a_missing_still_under_its_own_stage(self):
        import nalu_pipeline as np_  # noqa: PLC0415
        seen = {}

        def fake(ctx, res, sid="S5"):
            seen["sid"] = sid
            return {"status": "PASS", "locations": ["LOC-A"]}

        with mock.patch.object(np_, "s5_scene_location_stills", side_effect=fake):
            out = np_.s6_ensure_scene_location_stills(types.SimpleNamespace())
        self.assertEqual((seen["sid"], out["status"]), ("S6", "PASS"))


if __name__ == "__main__":
    unittest.main()
