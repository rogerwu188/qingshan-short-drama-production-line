"""Keyframe Q1 screen slot (Mac line L03 E03, 2026-12-09).

The S5 Q1 contract made Crusher SCREEN_LEFT because the blocking read 「Crusher 的左手把服务门往怀里拉」 (his left
hand), while the writer's @站位 put him 画面右 and the prompt and the image had him right: Q1 failed a correct frame.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
for _p in (_ROOT / "lines" / "nalu" / "runtime" / "tools", _ROOT / "tools", _ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import build_nalu_preproduction as bnp  # noqa: E402


class KeyframeScreenSlot(unittest.TestCase):
    def test_a_left_hand_is_not_screen_left(self) -> None:
        shot = {"axis": "服务门在最里端", "blocking": "Crusher 的左手把服务门往怀里拉，砖头在门边蹭了一声。"}
        self.assertEqual(bnp.screen_slot("Crusher", shot, 0), "SLOT_1")
        self.assertEqual(bnp.screen_slot("Crusher", {"blocking": "Crusher 在左，Graziana 在右"}, 0), "SCREEN_LEFT")

    def test_the_writers_side_wins(self) -> None:
        shot = {"blocking": "Crusher 的左手把服务门往怀里拉"}
        spec = {"continuity": {"people": {"CHAR-CRUSHER": {"where": "画面右，站在走廊最里端背对服务门"},
                                          "CHAR-GRAZIANA": {"where": "画面左，站在走廊近端"}}}}
        self.assertEqual(bnp.screen_slot("Crusher", shot, 0, "CHAR-CRUSHER", spec), "SCREEN_RIGHT")
        self.assertEqual(bnp.screen_slot("Graziana Nero", shot, 1, "CHAR-GRAZIANA", spec), "SCREEN_LEFT")
        self.assertEqual(bnp.screen_slot("Graziana Nero", shot, 1, "CHAR-OTHER", spec), "SLOT_2")


if __name__ == "__main__":
    unittest.main()
