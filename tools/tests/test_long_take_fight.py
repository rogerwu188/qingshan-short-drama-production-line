"""LONG_TAKE_FIGHT_V1 on real Mac line data (L02 E04 blade, L03 E03 firearm / thrown / hand, L01 E02 creature + spell).

Lab A/B 2026-12-09 (``NALU短剧工作文件/评审与测试/Mac多线测试_成片/H3长镜头时间码AB/结论.md``): one 15 s H3 take with
contiguous ``[Xs-Ys]`` segments (B15) held one room, played 4/4 scripted beats and kept both fighters side-on in frame;
the 4 s exchange chain froze every 4 s, hard cuts / lens changes inside a clip rebuilt the room, 18 mm wides shrank the
fighters.  Identical inputs gave byte-identical clips, so a reroll changes the input.

Fixtures (``fixtures/long_take_fight``): the fight scene's shots of each line's real editorial manifest and the real
planning unit (references, english contract) of the run's first exchange, re-cut here onto the long row.
"""
from __future__ import annotations

import copy
import hashlib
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
from tools import s7_dead_frame_trim as dead  # noqa: E402
from tools import video_prompt_compiler as vpc  # noqa: E402
import prompt_batch_qa as qa  # noqa: E402

FIX = Path(__file__).resolve().parent / "fixtures" / "long_take_fight"


def shots_of(tag: str) -> list[dict]:
    shots = copy.deepcopy(json.loads((FIX / f"{tag}_EDITORIAL.json").read_text(encoding="utf-8"))["shots"])
    for shot in shots:  # S2 apply_scene_chunk_durations
        shot["duration_seconds"] = hc.natural_shot_seconds(shot)
    return shots


def rows(tag: str) -> list[dict]:
    with mock.patch.dict(os.environ, {hc.LONG_TAKE_ENV: "on", hc.EXCHANGE_ENV: "on"}):
        return hc.plan_chunks(shots_of(tag))


def short(ids: list[str]) -> list[str]:
    return [s.rsplit("-", 1)[-1] for s in ids]


def plan_view(tag: str) -> list[tuple[list[str], int, bool]]:
    return [(short(r["shot_ids"]), r["request_seconds"], bool(r.get(hc.LONG_TAKE_FIELD))) for r in rows(tag)]


def long_unit(tag: str, unit_file: str, first_shot: str, **extra) -> tuple[dict, dict, dict]:
    """The real planning unit re-cut onto the long row that starts at ``first_shot``."""
    row = next(r for r in rows(tag) if r["shot_ids"][0].endswith(first_shot))
    by_id = {s["shot_id"]: s for s in shots_of(tag)}
    unit = copy.deepcopy(json.loads((FIX / unit_file).read_text(encoding="utf-8")))
    unit["scene_chunk"] = row
    unit["duration_seconds"] = row["request_seconds"]
    unit["ordered_prompt_specs"] = [copy.deepcopy(by_id[s]["prompt_spec"]) for s in row["shot_ids"]]
    unit.update(extra)
    english = copy.deepcopy(unit["h3_provider_english_contract"])
    english["beats"] = []
    return unit, english, row


def render(tag: str, unit_file: str, first_shot: str, **extra) -> tuple[str, dict]:
    unit, english, _ = long_unit(tag, unit_file, first_shot, **extra)
    return hc.render_unit(unit, {"unit_id": unit["unit_id"]}, english, [])


def segment_lines(text: str) -> list[str]:
    return [line for line in text.split("\n") if hc.LONG_TAKE_SEGMENT.match(line)]


CASES = (("L02_E04", "L02_E04_UNIT.json", "04"), ("L03_E03", "L03_E03_UNIT.json", "01"),
         ("L01_E02", "L01_E02_UNIT.json", "01"), ("L01_E02", "L01_E02_UNIT_SPELL.json", "13"),
         ("L02_E06", "L02_E06_UNIT.json", "03"), ("L02_E06", "L02_E06_UNIT.json", "06"),
         ("L02_E06", "L02_E06_UNIT.json", "10"))


class Planning(unittest.TestCase):
    def test_l02_duel_continuing_exchanges_become_three_long_takes(self):
        self.assertEqual(plan_view("L02_E04"), [
            (["01"], 4, False), (["02", "03"], 4, False),
            (["04", "05", "06"], 10, True), (["07", "08", "09"], 10, True), (["10", "11", "12"], 12, True),
            (["13"], 4, False)])
        longs = [r for r in rows("L02_E04") if r.get(hc.LONG_TAKE_FIELD)]
        # the first long take opens on its own "moment before" keyframe, the next ones on the previous S6 motion tail
        self.assertEqual([r["exchange_start"] for r in longs],
                         ["MOMENT_BEFORE_KEYFRAME", "PREVIOUS_EXCHANGE_TAIL", "PREVIOUS_EXCHANGE_TAIL"])
        cov = [(r.get(hc.COVERAGE_FIELD) or {}).get(hc.CUT_ON_ACTION_FIELD) for r in longs]
        self.assertEqual([bool(c) for c in cov], [False, True, True])  # S6 writes the motion tail for the successor
        # only the run's last unit gets the 2 s close
        self.assertEqual([r[hc.LONG_TAKE_FIELD]["close"] for r in longs], [False, False, True])

    def test_l03_and_l01_runs(self):
        self.assertEqual([v for v in plan_view("L03_E03") if v[2]],
                         [(["01", "02", "03", "04"], 9, True), (["06", "07", "08", "09"], 13, True),
                          (["10", "11", "12", "13"], 12, True)])
        view = plan_view("L01_E02")
        # 01-04 continue one fight (Bai Tao vs the beast); 05-08 change cast (START_FRAME_CAST_V1) and stay 4 s;
        # 12 shows four people (more than one call names) and stays alone; 13-14 (Ling Yao's formation) merge
        # CREATURE_FACE_SLOT_V1: the three disciples + the beast fit one call (3 faces + the card), so 08-11 merge too
        self.assertEqual([v for v in view if v[2]], [(["01", "02", "03", "04"], 12, True),
                                                     (["08", "09", "10", "11"], 9, True), (["13", "14"], 9, True)])
        self.assertIn((["05"], 4, False), view)
        self.assertIn((["12"], 6, False), view)

    def test_segments_cover_the_request_and_the_shots_sum_to_it(self):
        for tag in ("L02_E04", "L03_E03", "L01_E02"):
            for row in [r for r in rows(tag) if r.get(hc.LONG_TAKE_FIELD)]:
                segs = row[hc.LONG_TAKE_FIELD]["segments"]
                self.assertEqual(segs[0]["kind"], hc.SEGMENT_OPEN)
                self.assertEqual(segs[0]["t1"] - segs[0]["t0"], hc.LONG_TAKE_OPEN_SECONDS)
                self.assertEqual([s["t0"] for s in segs[1:]], [s["t1"] for s in segs[:-1]])  # contiguous
                self.assertEqual(segs[-1]["t1"], row["request_seconds"])
                self.assertLessEqual(row["request_seconds"], hc.PROVIDER_MAX_SECONDS)
                beats = [s for s in segs if s["kind"] == hc.SEGMENT_BEAT]
                self.assertTrue(2 <= len(beats) <= hc.LONG_TAKE_MAX_BEATS)
                self.assertTrue(all(s["t1"] - s["t0"] == hc.LONG_TAKE_BEAT_SECONDS for s in beats))
                self.assertAlmostEqual(sum(row["seconds"]), row["request_seconds"], places=3)
                self.assertEqual(row["content_seconds"], row["request_seconds"])
                self.assertEqual(hc.planned_cut_times(row), [])  # one continuous shot, no internal cut
                self.assertTrue(row[hc.EXCHANGE_FIELD])

    def test_sizes(self):
        self.assertEqual([hc.long_take_sizes(n) for n in (1, 2, 4, 5, 6, 7, 9)],
                         [[1], [2], [4], [3, 2], [3, 3], [4, 3], [3, 3, 3]])
        self.assertEqual(hc.long_take_seconds(4, close=True), 15)
        self.assertEqual(hc.long_take_seconds(4, close=False), 13)
        self.assertEqual(hc.long_take_seconds(3, close=True), 12)

    def test_switch_off_keeps_the_four_second_exchanges(self):
        with mock.patch.dict(os.environ, {hc.LONG_TAKE_ENV: "off"}):
            legacy = hc.plan_chunks(shots_of("L02_E04"))
        self.assertFalse(any(r.get(hc.LONG_TAKE_FIELD) for r in legacy))
        self.assertEqual({r["request_seconds"] for r in legacy if r.get(hc.EXCHANGE_FIELD)}, {hc.EXCHANGE_SECONDS})


class Prompt(unittest.TestCase):
    def test_every_kind_renders_a_clean_long_take(self):
        for tag, unit_file, first in CASES:
            text, receipt = render(tag, unit_file, first)
            seconds = receipt[hc.LONG_TAKE_FIELD]["seconds"]
            lines = text.split("\n")
            with self.subTest(tag=tag, first=first):
                self.assertEqual(hc.long_take_text_failures(text, seconds), [])
                self.assertEqual(lines[0], f"The first frame begins a {seconds}-second continuous performance, with no "
                                           "preliminary recap, title card or neutral waiting pose. Use <Picture 1> ONCE "
                                           "at 00:00.000 ONLY.")
                self.assertTrue(lines[1].startswith(f"One continuous {seconds}-second take starting on <Picture 1>"))
                self.assertIn("medium-wide side-on framing", lines[1])
                self.assertIn("never small in frame", lines[1])
                # the batch QA and the paid boundary recognise it as an exchange prompt (Setting / Sound / Picture 1)
                self.assertTrue(vpc.is_exchange_text(text))
                self.assertTrue(qa.is_movement_exchange({}, text) and qa.is_long_take({}, text))
                for marker in vpc.EXCHANGE_SECTION_MARKERS:
                    self.assertIn(marker, text)
                faces = re.findall(r"\(face from <Picture \d+>[;)]", text)
                self.assertEqual(len(re.findall(r"WEAPON LOCK: ", text)), len(faces))
                self.assertRegex(text, r"\nSTRICT [A-Z]+-WEAPON RULE: ")
                segs = segment_lines(text)
                self.assertEqual(len(segs), len(receipt[hc.LONG_TAKE_FIELD]["segments"]))
                self.assertTrue(all("Handoff: " in s and "camera" in s for s in segs))
                self.assertNotRegex(text, r"(?i)\b(?:hard cut|second camera|cut to|18 ?mm|extreme wide)")
                self.assertNotRegex(text, r"[㐀-鿿]")
                self.assertTrue(lines[-2].startswith("Realistic motion blur, no slow or floating movement"))
                self.assertTrue(lines[-1].startswith("Sound: "))
                self.assertTrue(all(qa_ok for _, qa_ok, _ in qa.long_take_checks(text, seconds)))

    def test_blade_lock_and_the_sleeve_cut_push_in(self):
        text, receipt = render("L02_E04", "L02_E04_UNIT.json", "04")
        self.assertIn("STRICT TWO-WEAPON RULE: only ONE white jade-bone folding fan (Su Changjin's) and ONE narrow "
                      "straight sword (Lu Jingye's) exist in the whole take", text)
        self.assertIn("WEAPON LOCK: strictly ONE white jade-bone folding fan in the right hand; left hand empty.", text)
        self.assertIn("WEAPON LOCK: ONE narrow straight sword at the waist, the same one once drawn.", text)
        sleeve = segment_lines(text)[-1]  # 06: the sweep that cuts her left sleeve open
        self.assertTrue(sleeve.startswith("[7s-10s] Lu Jingye turns his wrist and sweeps"))
        self.assertIn("then the same camera pushes in on the torn sleeve without stopping", sleeve)
        self.assertTrue(receipt[hc.LONG_TAKE_FIELD]["segments"][-1]["push_in"])
        self.assertIn("Su Changjin stays on the left of frame, Lu Jingye on the right.", text)

    def test_firearm_thrown_lock_counts_every_carried_weapon(self):
        text, _ = render("L03_E03", "L03_E03_UNIT.json", "01")
        self.assertIn("WEAPON LOCK: strictly ONE black semiautomatic pistol in the right hand; left hand empty.", text)
        self.assertIn("TWO slender throwing knives at the belt", text)  # thrown in segment 1: already counted
        self.assertIn("STRICT FOUR-WEAPON RULE", text)
        self.assertIn("The camera follows the thrown object from Graziana Nero's hand to Crusher", text)

    def test_creature_arc_and_spell_source_path_impact(self):
        text, _ = render("L01_E02", "L01_E02_UNIT.json", "01")
        self.assertIn("wide enough for the creature's whole body", text.split("\n")[1])
        tail = next(s for s in segment_lines(text) if s.startswith("[7s-10s]"))
        self.assertIn("follows the creature's whole arc from the four-legged beast to Bai Tao", tail)
        # the screen side of someone outside this take (Ling Yao) is never written
        self.assertNotIn("Ling Yao", text)
        spell, receipt = render("L01_E02", "L01_E02_UNIT_SPELL.json", "13")
        # SPELL_WRITTEN_PATH_V1 (Mac line L01 E02 VU-007): a written formation stage plays its own words, the camera
        # follows the written path -- no generic source -> path sentence re-drawing the lines in the pillar stage
        beats = [s for s in segment_lines(spell) if "the light along the path written above" in s]
        self.assertEqual(len(beats), 2)
        self.assertNotIn("Source and path play", spell)
        self.assertNotRegex(spell, r"trapped target|clamps the target|close into the formation")
        self.assertTrue(all(s.get("spell") for s in receipt[hc.LONG_TAKE_FIELD]["segments"] if s["kind"] == "BEAT"))
        self.assertIn("STRICT NO-WEAPON RULE: nobody holds a weapon in the whole take; the spell's light is energy", spell)

    def test_writer_edit_words_never_reach_the_take(self):
        unit, english, _ = long_unit("L02_E04", "L02_E04_UNIT.json", "04")
        action = unit["ordered_prompt_specs"][1]["action"]
        action.setdefault("performance", {})["business_en"] = "Hard cut to Su Changjin as she blocks the thrust"
        text, _ = hc.render_unit(unit, {"unit_id": unit["unit_id"]}, english, [])
        self.assertEqual(hc.long_take_text_failures(text, unit["duration_seconds"]), [])


class Reroll(unittest.TestCase):
    def test_a_reroll_changes_timing_and_camera_words_never_the_total(self):
        base, _ = render("L02_E04", "L02_E04_UNIT.json", "04")
        for take in (1, 2, 3):
            text, receipt = render("L02_E04", "L02_E04_UNIT.json", "04", **{hc.LONG_TAKE_TAKE_FIELD: take})
            with self.subTest(take=take):
                self.assertNotEqual(text, base)
                self.assertEqual(hc.long_take_text_failures(text, 10), [])
                spans = [(s["t0"], s["t1"]) for s in receipt[hc.LONG_TAKE_FIELD]["segments"]]
                self.assertNotEqual(spans, [(0, 1), (1, 4), (4, 7), (7, 10)])
                self.assertEqual(receipt[hc.LONG_TAKE_FIELD]["take"], take)
        again, _ = render("L02_E04", "L02_E04_UNIT.json", "04", **{hc.LONG_TAKE_TAKE_FIELD: 0})
        self.assertEqual(again, base)  # a crash re-entry (no new park) renders the same request

    def test_take_index_counts_distinct_parked_clips(self):
        import build_nalu_preproduction as bnp
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp) / "E06"
            (work / "preproduction").mkdir(parents=True)
            for park, data in (("_superseded_r1", b"take-1"), ("_rejected_r2", b"take-2"), ("_parked_r3", b"take-2"),
                               ("_alt_takes", b"take-3")):
                (work / "video" / park).mkdir(parents=True)
                (work / "video" / park / "E06-VU-003.mp4").write_bytes(data)
            (work / "video" / "E06-VU-003.mp4").write_bytes(b"live")
            got = bnp.long_take_take_indices(work / "preproduction", ["E06-VU-003", "E06-VU-004"])
        self.assertEqual(got, {"E06-VU-003": 2})  # two different parked takes; the alt / live clips do not count

    def test_the_paid_boundary_renders_the_same_take(self):
        from tools import submit_giggle_video_manifest_v2 as sub
        task = {"task_key": "E06-VU-003", "h3_take_index": 2, "machine_contract": {}, "reference_images": [],
                "reference_roles": []}
        with mock.patch.object(sub, "grouped_sequence_unit", return_value={}):
            self.assertEqual(sub.provider_prompt_unit(task)["h3_take_index"], 2)


class Qa(unittest.TestCase):
    def test_gaps_overlaps_short_end_and_cut_words_fail(self):
        good = "The first frame begins a 7-second\n[0s-1s] a.\n[1s-4s] b.\n[4s-7s] c."
        self.assertEqual(hc.long_take_text_failures(good, 7), [])
        self.assertIn("LONG_TAKE_SEGMENT_GAP:4->5", hc.long_take_text_failures(good.replace("[4s-7s]", "[5s-7s]"), 7))
        self.assertIn("LONG_TAKE_SEGMENT_OVERLAP:3<4", hc.long_take_text_failures(good.replace("[4s-7s]", "[3s-7s]"), 7))
        self.assertIn("LONG_TAKE_SEGMENTS_END:7!=8", hc.long_take_text_failures(good, 8))
        bad = good.replace("c.", "hard cut to an 18mm wide from a second camera.")
        cut = [f for f in hc.long_take_text_failures(bad, 7) if f.startswith("LONG_TAKE_CUT_WORD")]
        self.assertEqual(len(cut), 3)
        # the move "cuts open the sleeve" is no edit
        self.assertEqual(hc.long_take_text_failures(good.replace("c.", "the edge cuts open her sleeve."), 7), [])
        checks = dict((k, ok) for k, ok, _ in qa.long_take_checks(bad, 7))
        self.assertEqual(checks, {"vp_long_take_segments_cover_duration": True, "vp_long_take_no_cut_words": False})


class S7(unittest.TestCase):
    def test_a_long_take_keeps_its_head_and_trims_only_the_end_freeze(self):
        fps = 24.0
        values = [0.5] * 12 + [12.0] * int(9 * fps) + [0.4] * int(2.5 * fps)  # still head, motion, frozen tail
        seconds = len(values) / fps
        row = {"unit_id": "E06-VU-003", "original_seconds": seconds, "after_in": 0.0, "after_out": seconds,
               "kind": "SILENT", "reasons": []}
        other = {"unit_id": "E06-VU-009", "original_seconds": 4.0, "after_in": 0.0, "after_out": 4.0, "kind": "SILENT"}
        block = {"starts": [0.0, 4.0, 7.0], hc.LONG_TAKE_FIELD: {"segments": [{"kind": "OPEN", "t0": 0, "t1": 1}]}}
        report = {"units": [row, other]}
        grouping = {"units": [{"unit_id": "E06-VU-003", "scene_chunk": block}, {"unit_id": "E06-VU-009"}]}
        dead.apply(report, grouping, {"E06-VU-003": {"fps": fps, "values": values}})
        self.assertEqual(row["after_in"], 0.0)
        self.assertLess(row["after_out"], seconds - 1.0)
        self.assertIn(dead.TRIM_DEAD_TAIL, row["reasons"])
        self.assertNotIn(dead.TRIM_DEAD_HEAD, row["reasons"])


class LongTakeUnitSeconds(unittest.TestCase):
    """LONG_TAKE_SECONDS_V1 (Mac line L01 E02, 2026-12-09): a long unit's planned duration is its take's segment
    time, never the natural editorial seconds of its shots (VU-001: 9.5 -> 10 s planned, segments to 12 s, compile
    stopped LONG_TAKE_SEGMENTS_END:12!=10)."""

    def test_every_long_unit_duration_equals_its_request_seconds(self):
        import build_video_unit_grouping_spec as g  # noqa: PLC0415
        checked = 0
        for tag in ("L01_E02", "L02_E04", "L03_E03"):
            path = FIX / f"{tag}_EDITORIAL.json"
            if not path.is_file():
                continue
            manifest = {"episode": "E02", "dialogue_language": "en" if tag.startswith("L03") else "zh", "shots": shots_of(tag)}
            with mock.patch.dict(os.environ, {hc.LONG_TAKE_ENV: "on", hc.EXCHANGE_ENV: "on"}):
                _production, spec = g.build_scene_chunks(manifest, "sha")
            longs = [u for u in spec["groups"] if (u["scene_chunk"] or {}).get(hc.LONG_TAKE_FIELD)]
            for unit in longs:
                row = unit["scene_chunk"]
                self.assertEqual(float(unit["duration_seconds"]), float(row["request_seconds"]), (tag, unit["unit_id"]))
                self.assertEqual(row[hc.LONG_TAKE_FIELD]["segments"][-1]["t1"], row["request_seconds"])
                checked += 1
        self.assertGreater(checked, 0)


if __name__ == "__main__":
    unittest.main()


class LooseWeaponsAndFallingMask(unittest.TestCase):
    """LONG_TAKE_LOOSE_WEAPONS_V1 + MASK_COMES_OFF_V1 on the real L02 E06 plan (Mac line, 2026-12-09): VU-002 kicks
    up two sabers lying on the ground (the opponent catches the first with his left palm, she takes the second);
    VU-005 cuts the mask ties and the mask strikes the bluestone.  The compiled prompt locked her to a saber from the
    first frame, both free hands "empty", two weapons in all, and the mask "worn the whole time"."""

    def test_a_weapon_picked_up_mid_take_and_one_left_loose(self):
        text, _ = render("L02_E06", "L02_E06_UNIT.json", "03")
        self.assertIn("WEAPON LOCK: empty-handed at first, then strictly ONE single saber of the same type as the "
                      "government soldiers’ sabers in the right hand once picked up.", text)
        self.assertIn("WEAPON LOCK: strictly ONE narrow-bladed straight sword in the right hand.", text)
        self.assertNotIn("hand empty", text)
        self.assertIn("STRICT THREE-WEAPON RULE", text)
        self.assertIn("(in nobody's hand at the start)", text)
        self.assertIn("worn over the face the whole time", text)  # her mask stays on in this take

    def test_a_mask_that_falls_in_the_take_is_not_worn_the_whole_time(self):
        text, _ = render("L02_E06", "L02_E06_UNIT.json", "10")
        self.assertIn("ghost mask worn over the face at the start, until it comes off in the action", text)
        self.assertNotIn("the whole time,", text.split("\n")[3] + text.split("\n")[2])
        self.assertIn("the ghost mask slides down and strikes the bluestone", text)

    def test_nothing_loose_keeps_the_empty_hand(self):
        text, _ = render("L02_E04", "L02_E04_UNIT.json", "04")
        self.assertIn("left hand empty", text)


class WieldedStrikeIsNoObjectBeat(unittest.TestCase):
    def test_the_sword_cutting_the_mask_ties_stays_a_strike(self):
        """L02 E06 VU-005: 「剑尖越过刀身往上一挑，挑断面具系结…」 names nobody but the sword strikes (#564 rendered it as
        "a short close look; nobody strikes in this moment")."""
        text, receipt = render("L02_E06", "L02_E06_UNIT.json", "10")
        mask = next(s for s in segment_lines(text) if "cutting the mask ties" in s)
        self.assertNotIn("nobody strikes", mask)
        self.assertNotIn("object", [s.get("move_kind") for s in receipt[hc.LONG_TAKE_FIELD]["segments"]])
