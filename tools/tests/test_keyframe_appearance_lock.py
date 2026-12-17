"""Keyframe 【外貌锁】: contract appearance_anchor_en reaches the image prompt (E12 2026-10-31)."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "lines/nalu/runtime/tools"))

import build_keyframe_manifest as bkm  # noqa: E402

CONTRACT = {"character_entities": [
    {"character_id": "CHAR-A", "canonical_name": "甲", "appearance_anchor_en": "man in his forties, short beard."},
    {"character_id": "CHAR-B", "canonical_name": "乙"},
]}


class AppearanceLockTests(unittest.TestCase):
    def test_active_for_every_episode(self):
        for shot in ("E13-S01-01", "E12-S04-02", "E01-S01-01"):
            self.assertTrue(bkm.appearance_lock_active(shot[:3], shot))

    def test_without_an_anchor_the_sex_the_age_and_the_looks_are_stated(self):
        """SAYS_WHO_V1: "the lead" in a woman's clothes came back as a bearded man ("Everyday finds" E03)."""
        contract = {"character_entities": [
            {"character_id": "CHAR-LEAD", "canonical_name": "the lead", "gender": "female", "apparent_age_range": "47",
             "appearance_ch1": "long oval face, dark brown hair with a silver streak"},
            {"character_id": "CHAR-B", "canonical_name": "乙", "gender": "男"}]}
        self.assertEqual(bkm.appearance_lock_lines(contract, ["CHAR-LEAD", "CHAR-B"]), [
            "- the lead（CHAR-LEAD）：47岁女性 (a 47-year-old woman)；long oval face, dark brown hair with a silver streak",
            "- 乙（CHAR-B）：男性 (a man)"])

    def test_lines_follow_cast_order_and_skip_characters_without_an_anchor(self):
        self.assertEqual(bkm.appearance_lock_lines(CONTRACT, ["CHAR-B", "CHAR-A"]),
                         ["- 甲（CHAR-A）：man in his forties, short beard"])
        self.assertEqual(bkm.appearance_lock_lines(CONTRACT, []), [])


if __name__ == "__main__":
    unittest.main()
