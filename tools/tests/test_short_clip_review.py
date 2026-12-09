"""SHORT_CLIP_REVIEW_V1 (Mac night run 2026-12-09: the Gemini final review cost ~35 cr on a ~40 s action clip)."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "lines" / "nalu" / "runtime" / "tools"))

import gemini_video_review as g  # noqa: E402


class ShortClip(unittest.TestCase):
    def test_forty_second_clip(self) -> None:
        cap, passes = g.short_clip_review(40.0, 80.0, None, {})
        self.assertEqual(cap, 16.0)
        self.assertEqual(passes, ("A", "B", "C", "D"))

    def test_floor_and_long_episode_unchanged(self) -> None:
        self.assertEqual(g.short_clip_review(20.0, 80.0, None, {})[0], 12.0)
        self.assertEqual(g.short_clip_review(120.0, 80.0, None, {}), (80.0, None))

    def test_explicit_settings_win(self) -> None:
        self.assertEqual(g.short_clip_review(40.0, 30.0, None, {"NALU_GEMINI_REVIEW_BUDGET": "30"})[0], 30.0)
        self.assertEqual(g.short_clip_review(40.0, 30.0, None, {}, explicit_cap=30.0)[0], 30.0)
        self.assertEqual(g.short_clip_review(40.0, 80.0, ("A", "E"), {})[1], ("A", "E"))


if __name__ == "__main__":
    unittest.main()
