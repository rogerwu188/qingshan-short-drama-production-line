"""FIRST_FRAME_STATED_V1 (device 0430 E01, 2026-12-16): a CAMERA_GRAMMAR_V1 unit's @Image1 is the video's first frame."""
from __future__ import annotations

import unittest

from tools.h3_provider_prompt_renderer import render_h3_prompt
from tools.tests.test_h3_director_prompt_v2 import fixture


class FirstFrameStated(unittest.TestCase):
    def test_only_stamped_units_state_the_first_frame(self):
        stamped, _ = render_h3_prompt(*fixture(style=False, director=True))
        self.assertIn("@Image1: the actual first frame of the video at 0.00 seconds", stamped)
        self.assertNotIn("opening composition", stamped)
        unstamped, _ = render_h3_prompt(*fixture(style=False, director=False))
        self.assertIn("@Image1: opening composition", unstamped)


if __name__ == "__main__":
    unittest.main()
