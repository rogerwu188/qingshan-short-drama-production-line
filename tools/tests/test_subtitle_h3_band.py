"""SUBTITLE_H3_BAND_V1 (owner 2026-12-04): 9:16 captions sit on MiniMax-H3's own burned-caption line.

H3 burns the spoken line centred at y ~0.71 of a portrait frame; our captions sat bottom-anchored at 0.80 / 0.84, so
the caption jumped between a shot with H3's line and the next shot with ours.  The first row of our caption is now
centred on ``first_row_y``; more rows go below it; the 170 px platform-UI floor still holds; 16:9 is unchanged.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
NALU_TOOLS = ROOT / "lines/nalu/runtime/tools"
if str(NALU_TOOLS) not in sys.path:
    sys.path.insert(0, str(NALU_TOOLS))

import build_burnin_subtitles as bbs  # noqa: E402

PORTRAIT = bbs.CAPTION_LAYOUTS["9:16"]
LANDSCAPE = bbs.CAPTION_LAYOUTS["16:9"]


def plate(rows: int, layout=PORTRAIT) -> int:
    return layout["line_h"] * rows + 24


class PortraitCaptionPlace(unittest.TestCase):
    def test_first_row_is_centred_on_the_h3_line(self):
        centre = 22.0
        for rows in (1, 2):
            y = bbs.caption_default_y(PORTRAIT, plate(rows), centre)
            first_row_centre = y + bbs.PLATE_TOP_PAD + centre
            self.assertAlmostEqual(first_row_centre / 1280, PORTRAIT["first_row_y"], delta=1 / 1280)

    def test_second_row_goes_below_not_up_the_face(self):
        one = bbs.caption_default_y(PORTRAIT, plate(1), 22.0)
        two = bbs.caption_default_y(PORTRAIT, plate(2), 22.0)
        self.assertEqual(one, two)
        self.assertLessEqual(two + plate(2), 1280 - PORTRAIT["margin_bottom"])   # above the platform-UI floor

    def test_band_is_inside_the_vertical_safe_zone(self):
        y = bbs.caption_default_y(PORTRAIT, plate(2), 22.0)
        self.assertGreaterEqual(y / 1280, 0.60)
        self.assertLessEqual((y + plate(2) - 8) / 1280, 0.80)        # clear of the bottom 20 %

    def test_many_rows_are_pushed_up_to_stay_above_the_floor(self):
        y = bbs.caption_default_y(PORTRAIT, plate(6), 22.0)
        self.assertEqual(y + plate(6), 1280 - PORTRAIT["margin_bottom"])

    def test_font_dependent_glyph_centre(self):
        # a font whose glyphs sit lower under the draw origin gets a higher plate, same glyph line
        a = bbs.caption_default_y(PORTRAIT, plate(1), 22.0)
        b = bbs.caption_default_y(PORTRAIT, plate(1), 32.0)
        self.assertEqual(a - b, 10)

    def test_ass_style_records_top_alignment(self):
        self.assertEqual(bbs.ass_alignment_margin(PORTRAIT, 42),
                         f"8,72,72,{round(PORTRAIT['first_row_y'] * 1280 - 21)}")


class LandscapeUnchanged(unittest.TestCase):
    def test_bottom_anchor_kept(self):
        self.assertIsNone(LANDSCAPE.get("first_row_y"))
        self.assertEqual(bbs.caption_default_y(LANDSCAPE, plate(2, LANDSCAPE), 20.0),
                         720 - 56 - plate(2, LANDSCAPE))
        self.assertEqual(bbs.ass_alignment_margin(LANDSCAPE, 40), "2,100,100,56")


class ResidualBurnedLine(unittest.TestCase):
    def test_portrait_moves_below_a_burned_line_on_its_band(self):
        clips = [{"start": 10.0, "duration": 3.5, "metadata": {"source_id": "VU-4"}}]
        rects = bbs.avoid_rects({"VU-4": {"y0": 0.69, "y1": 0.74}}, clips, 720, 1280)
        default_y = bbs.caption_default_y(PORTRAIT, 78, 22.0)
        y = bbs.caption_y_above(default_y, 78, 11.0, 12.5, rects, 1280, below_floor=PORTRAIT["margin_bottom"])
        self.assertGreaterEqual(y, rects[0][2][1] + rects[0][2][3])       # below the burned line
        self.assertLessEqual(y + 78, 1280 - PORTRAIT["margin_bottom"])    # above the platform-UI floor

    def test_no_room_below_falls_back_to_above(self):
        clips = [{"start": 0.0, "duration": 3.0, "metadata": {"source_id": "VU-1"}}]
        rects = bbs.avoid_rects({"VU-1": {"y0": 0.70, "y1": 0.83}}, clips, 720, 1280)
        y = bbs.caption_y_above(bbs.caption_default_y(PORTRAIT, 132, 22.0), 132, 0.5, 2.0, rects, 1280,
                                below_floor=PORTRAIT["margin_bottom"])
        self.assertLessEqual(y + 132, rects[0][2][1])


if __name__ == "__main__":
    unittest.main()
