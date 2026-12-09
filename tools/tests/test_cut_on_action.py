"""CUT_ON_ACTION_V1 (owner 2026-12-09, "two cameras on the same fight") on the real L02 E02 sword duel fixture.

A continuing exchange (same people, opens on the previous exchange's real tail) is the same fight seen by a second
camera: its start frame is the previous unit's motion a moment before H3 froze into the bind (never the frozen last
frame or a posed stance), and its prompt cuts at once to another angle on the same side of the line, the motion
carrying straight on.  The written motion line is untouched.
"""
from __future__ import annotations

import copy
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

_ROOT = Path(__file__).resolve().parents[2]
for _p in (_ROOT / "lines" / "nalu" / "runtime" / "tools", _ROOT / "tools", _ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from tools import h3_scene_chunk as hc  # noqa: E402
from tools.tests import test_h3_movement_exchange as mx  # noqa: E402  (the L02 E02 fixture helpers)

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


def rows() -> list[dict]:
    return mx.rows()


class Planning(unittest.TestCase):
    def test_continuing_exchanges_cut_on_action_on_rotating_angles(self):
        got = rows()
        cuts = {tuple(mx.short(r["shot_ids"])): (r.get(hc.COVERAGE_FIELD) or {}).get(hc.CUT_ON_ACTION_FIELD)
                for r in got if r.get(hc.EXCHANGE_FIELD)}
        # the scene's first exchange and the one after the dialogue open on their own keyframes: no cut on action
        self.assertIsNone(cuts[("01",)])
        self.assertIsNone(cuts[("04",)])
        following = [k for k, v in cuts.items() if v]
        self.assertEqual(following[0], ("05", "06"))
        self.assertTrue(all(cuts[k]["policy"] == hc.CUT_ON_ACTION_POLICY for k in following))
        angles = [cuts[k]["angle"] for k in following]
        self.assertEqual(angles[:3], list(hc.CUT_ANGLES))  # a different second camera each time
        self.assertEqual(cuts[("05", "06")]["previous_shot_id"][-2:], "04")
        # only a unit opening on the previous exchange's real tail
        for r in got:
            if (r.get(hc.COVERAGE_FIELD) or {}).get(hc.CUT_ON_ACTION_FIELD):
                self.assertTrue(r["opens_on_previous_tail"])


class Prompt(unittest.TestCase):
    def test_cut_sentence_leads_the_camera_and_the_motion_is_untouched(self):
        row = next(r for r in rows() if mx.short(r["shot_ids"]) == ["05", "06"])
        unit, english = mx.exchange_unit(row)
        with mock.patch.dict(os.environ, {hc.EXCHANGE_ENV: "1"}):
            text, _ = hc.render_unit(unit, {"unit_id": "E02-VU-X"}, english, [])
        plain_row = copy.deepcopy(row)
        plain_row[hc.COVERAGE_FIELD].pop(hc.CUT_ON_ACTION_FIELD)
        plain_unit, plain_english = mx.exchange_unit(plain_row)
        with mock.patch.dict(os.environ, {hc.EXCHANGE_ENV: "1"}):
            plain, _ = hc.render_unit(plain_unit, {"unit_id": "E02-VU-X"}, plain_english, [])
        lines = text.split("\n")
        self.assertEqual(lines[0], plain.split("\n")[0])  # the written motion first, byte for byte
        # NO_CUT_OPENING_V1 (real-H3 A/B, Mac line L02 E04 2026-12-09): a "cuts to a second camera" sentence made H3
        # play a montage (room still -> grey sheet backdrop -> frozen Picture 1); the shot now opens ON <Picture 1>
        self.assertTrue(lines[1].startswith("One continuous 4-second shot starting on <Picture 1> as its very first "
                                            "frame: the motion already under way in <Picture 1> carries straight on"))
        self.assertIn("no cut and no other shot", lines[1])
        self.assertNotRegex(text, r"(?i)\bcuts? to\b|second camera")
        self.assertIn("Screen direction for the whole fight", lines[1])  # the 180-degree line stays
        self.assertNotRegex(text, r"(?i)\bthen\b")
        self.assertLessEqual(len(text), hc.EXCHANGE_PROMPT_MAX + hc.COVERAGE_CAMERA_MAX_EXTRA)

    def test_cut_prompt_passes_the_batch_validators_as_an_exchange(self):
        # Mac line L03 E03 2026-12-09: the prompt-batch QA and the video compiler only knew the "One continuous" opening
        # and a bare "(face from <Picture N>)", so 9 of 11 cut-on-action / appearance-qualified units failed S5 QA
        import prompt_batch_qa as pbq  # noqa: PLC0415
        from tools import video_prompt_compiler as vpc  # noqa: PLC0415
        row = next(r for r in rows() if mx.short(r["shot_ids"]) == ["05", "06"])
        unit, english = mx.exchange_unit(row)
        with mock.patch.dict(os.environ, {hc.EXCHANGE_ENV: "1"}):
            text, _ = hc.render_unit(unit, {"unit_id": "E02-VU-X"}, english, [])
        self.assertTrue(pbq.is_movement_exchange({}, text))
        self.assertTrue(vpc.is_exchange_text(text))
        self.assertTrue(all(h in text for h in pbq.EXCHANGE_REQUIRED))
        seconds = int(round(float(unit.get("duration_seconds") or 4)))
        self.assertIn(f"One continuous {seconds}-second shot", text)
        import re  # noqa: PLC0415
        self.assertTrue(re.search(r"\(face from <Picture \d+>[;)]", "Crusher (face from <Picture 2>; broad jaw, bald head) in"))


class MotionTail(unittest.TestCase):
    def setUp(self):
        import nalu_pipeline as npl  # noqa: PLC0415
        self.npl = npl

    @staticmethod
    def frames(moving: int, frozen: int, size: int = 64) -> list[bytes]:
        out = [bytes((i * 37 + j * 11) % 256 for j in range(size)) for i in range(moving)]
        out += [out[-1]] * frozen
        return out

    def test_frame_before_the_freeze(self):
        fps = self.npl.MOTION_TAIL_FPS
        point = self.npl.motion_freeze_point(self.frames(30, 25))  # 1.2 s of motion, then a 1 s held bind
        self.assertIsNotNone(point)
        self.assertEqual(point["index"], 29 - self.npl.MOTION_TAIL_LEAD_FRAMES)
        self.assertAlmostEqual(point["frozen_seconds"], 25 / fps, places=2)
        self.assertGreater(point["back_seconds"], point["frozen_seconds"])

    def test_no_freeze_or_no_motion_keeps_the_last_frame(self):
        self.assertIsNone(self.npl.motion_freeze_point(self.frames(60, 2)))   # moves to the end
        self.assertIsNone(self.npl.motion_freeze_point(self.frames(1, 60)))   # never moves
        self.assertIsNone(self.npl.motion_freeze_point([]))

    def test_only_for_a_cut_on_action_successor(self):
        with mock.patch.object(self.npl, "cut_on_action_successor", return_value=None):
            self.assertEqual(self.npl.cut_on_action_motion_tail(object(), "E01-VU-001", Path("/nope.mp4")), {})


if __name__ == "__main__":
    unittest.main()
