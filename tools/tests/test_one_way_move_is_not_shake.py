"""ROAN E01 VU-002 (device 0430, 2026-12-16): a door swinging across the frame was bought again as camera shake."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import h3_camera_wobble as wob  # noqa: E402

MOVE = {"excursion_pct": 7.242, "jitter_pct": 0.43, "reversals_per_s": 0.0, "coupling": 0.28}


class OneWayMove(unittest.TestCase):
    def test_one_direction_is_clean(self):
        self.assertEqual(wob.classify(MOVE)["status"], "CLEAN")

    def test_back_and_forth_or_coupled_is_still_shake(self):
        self.assertIn("JITTER", wob.classify({**MOVE, "reversals_per_s": 0.4})["reasons"])
        self.assertEqual(wob.classify({**MOVE, "coupling": 0.6})["reasons"], ["COUPLED_TO_SUBJECT"])


if __name__ == "__main__":
    unittest.main()
