"""FIRST_FRAME_STATED_V1 (device 0430 E01, 2026-12-16): a CAMERA_GRAMMAR_V1 unit's @Image1 is the video's first frame."""
from __future__ import annotations

import unittest

from tools.tests.test_h3_director_prompt import vu011
from tools.h3_provider_prompt_renderer import director_active, render_h3_prompt


class FirstFrameStated(unittest.TestCase):
    def test_stamped_unit_states_the_first_frame(self):
        unit, plan = vu011(stamped=True)
        self.assertTrue(director_active(unit, plan))
        text, _ = render_h3_prompt(unit, plan)
        self.assertIn("@Image1: the actual first frame of the video at 0.00 seconds", text)
        self.assertNotIn("opening composition", text)


if __name__ == "__main__":
    unittest.main()
