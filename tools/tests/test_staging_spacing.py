"""STAGING_SPACING_V1 (Mac line L01 E01 S01-01 / S03-02, 2026-12-08): two people in one shot were placed 16 m apart
on a 48 m zone (an even spread), while the hunt leader's blade touched the other man's throat; the keyframe prompt
states map units in metres."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "lines" / "nalu" / "runtime" / "tools"))
sys.path.insert(0, str(ROOT))

import build_nalu_preproduction as bnp  # noqa: E402

WIDE = [[216.0, 0.0], [264.0, 0.0], [264.0, 13.34], [216.0, 13.34]]  # 48 m x 13.3 m (L01 wasteland zone)
SMALL = [[0.0, 0.0], [3.0, 0.0], [3.0, 1.0], [0.0, 1.0]]


class StagingSpacing(unittest.TestCase):
    def test_uncapped_is_the_old_even_spread(self):
        self.assertEqual(bnp.slot_point(WIDE, 0, 2), [232.0, 6.67])
        self.assertEqual(bnp.slot_point(WIDE, 1, 2), [248.0, 6.67])

    def test_people_stand_at_staging_distance(self):
        a = bnp.slot_point(WIDE, 0, 2, max_step=bnp.PERSON_SPACING_M)
        b = bnp.slot_point(WIDE, 1, 2, max_step=bnp.PERSON_SPACING_M)
        self.assertAlmostEqual(b[0] - a[0], 1.2, places=2)
        self.assertAlmostEqual((a[0] + b[0]) / 2, 240.0, places=2)
        three = [bnp.slot_point(WIDE, i, 3, max_step=1.2)[0] for i in range(3)]
        self.assertEqual(three, [238.8, 240.0, 241.2])

    def test_small_zone_unchanged(self):
        self.assertEqual(bnp.slot_point(SMALL, 0, 2, max_step=1.2), bnp.slot_point(SMALL, 0, 2))

    def test_spacing_only_for_metre_maps(self):
        index = bnp.SpaceIndex({"space_maps": [
            {"global_space_map_id": "P1", "coordinate_system": {"unit": "meter"}, "rooms": [{"room_id": "R1"}]},
            {"global_space_map_id": "P2", "coordinate_system": {"unit": "pixel"}, "rooms": [{"room_id": "R2"}]}]})
        self.assertEqual(bnp.person_spacing(index, "R1"), bnp.PERSON_SPACING_M)
        self.assertIsNone(bnp.person_spacing(index, "R2"))


class SpeakerPossessiveBusiness(unittest.TestCase):
    """Mac line L01 E01 VU-005 (2026-12-08): "While speaking, Ling Yao ling Yao's left hand clamps ..."."""

    def test_possessive_keeps_the_subject(self):
        sys.path.insert(0, str(ROOT / "tools"))
        import performance_variety as pv
        self.assertEqual(pv.business_sentence("Ling Yao", "Ling Yao's left hand clamps his wrist", ["Shang Yujin"]),
                         "While speaking, Ling Yao's left hand clamps his wrist.")
        self.assertEqual(pv.business_sentence("Ling Yao", "taps the table"), "While speaking, Ling Yao taps the table.")
