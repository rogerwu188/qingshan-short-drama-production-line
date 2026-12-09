"""Mac line L03 E02 (2026-12-08) S6 finalization: the seq=7 C4 identity-plate pass re-added the headshots of the
FACE_CAP_V1 background people (8 pictures, six named faces; the exchange prompt lost its gun throw)."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for _p in (ROOT / "lines" / "nalu" / "runtime" / "tools", ROOT / "tools", ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import build_nalu_preproduction as b  # noqa: E402


def _spec(cast: list[str], subject: str = "", target: str = "") -> dict:
    return {"cast": [{"character_id": c, "character": c} for c in cast],
            "action": {"subject_id": subject, "target_entity_id": target}}


class ChunkBackgroundTest(unittest.TestCase):
    def test_six_people_keep_the_actor_target_and_one_more(self):
        people = ["CHAR-CRUSHER", "CHAR-GUNNAR", "CHAR-GRAZIANA", "CHAR-ALESSANDRO", "CHAR-RAUL", "CHAR-DIEGO"]
        unit = {"scene_chunk": {"movement_exchange": True}}
        specs = [_spec(people, subject="CHAR-CRUSHER", target="CHAR-GUNNAR")]
        out = b.chunk_background_people(unit, ["E02-S01-01"], specs, sorted(people))
        self.assertEqual(len(out), 3)
        self.assertNotIn("CHAR-CRUSHER", out)
        self.assertNotIn("CHAR-GUNNAR", out)

    def test_three_people_or_a_line_unit_have_no_background(self):
        specs = [_spec(["CHAR-A", "CHAR-B", "CHAR-C"])]
        self.assertEqual(b.chunk_background_people({"scene_chunk": {}}, ["S1"], specs, ["CHAR-A", "CHAR-B", "CHAR-C"]), [])
        six = [_spec(["A", "B", "C", "D", "E", "F"])]
        self.assertEqual(b.chunk_background_people({}, ["S1"], six, ["A", "B", "C", "D", "E", "F"]), [])

    def test_finalization_uses_it(self):
        src = Path(b.__file__).read_text(encoding="utf-8")
        self.assertIn("background_ids = chunk_background_people(cu, shot_ids, specs, plate_order)", src)


class LocationWordingTest(unittest.TestCase):
    """L03 E02 VU-001: a same-scene keyframe (people in it) reused as the location reference was "the empty set"."""

    def test_only_a_people_free_reference_is_the_empty_set(self):
        from tools import h3_scene_chunk as hc
        self.assertFalse(hc.location_reference_is_empty(
            {"path": "/p/keyframes/E02-S01-10-keyframe-v1.png", "role": hc.LOCATION_ROLE}))
        self.assertTrue(hc.location_reference_is_empty(
            {"path": "/p/E03_LOC-YIGUAN-WEST-WALL_LOCATION_STILL.png", "role": hc.LOCATION_ROLE}))
        self.assertTrue(hc.location_reference_is_empty({"path": "/p/anything.png", "role": hc.PLATE_ROLE}))
        src = Path(hc.__file__).read_text(encoding="utf-8")
        self.assertIn("without its people", src)


class MotionKeptTest(unittest.TestCase):
    def test_shortening_order_drops_location_words_and_background_before_motion(self):
        from tools import h3_scene_chunk as hc
        src = Path(hc.__file__).read_text(encoding="utf-8")
        tighter = src.index("tight=True, tighter=True)")
        clip = src.index("the motion keeps its first clauses")
        self.assertLess(tighter, clip)


class RedoKeepsMotionTest(unittest.TestCase):
    """L02 E03 Q2 redo: the correction notes made the exchange prompt over-long and the motion was cut."""

    def test_redo_notes_are_fitted_before_any_motion_cut(self):
        from tools import h3_scene_chunk as hc
        src = Path(hc.__file__).read_text(encoding="utf-8")
        fit = src.index("the redo notes are kept in order while they fit")
        clip = src.index("the motion keeps its first clauses")
        self.assertLess(fit, clip)
        self.assertIn("clipped = _clip_clause(motion, max(80, room))", src)


if __name__ == "__main__":
    unittest.main()
