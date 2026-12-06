"""焚骨宴 E05 cost review (2026-12-06, box .11): correct H3 burns were sent to paid S6 retries by OCR noise --
a one-off tiny low-confidence whole-frame read (VU-002 「限心」), Latin texture reads in a Chinese episode (VU-010
「Ta」「ra」) and a lone off-centre set-dressing glyph in the band (VU-011 「康」/「唐」 at x 0.89).  None of them is a
caption; the burns themselves were phrase-by-phrase and correct, so they are accepted without a retry."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
for _p in (ROOT / "lines" / "nalu" / "runtime" / "tools", ROOT / "tools", ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import h3_burn_retry as br  # noqa: E402
import nalu_pipeline as np_  # noqa: E402
import subtitle_text_match as stm  # noqa: E402
import tail_frame_text_clean as ttc  # noqa: E402

FPS = 12.0
L1 = "柳姨娘来了，人已经进了二门，你自个儿掂量！"
L2 = "她带的人，都进院子了吗？"
PHRASES = [(6.6, 7.7, "柳姨娘来了"), (7.85, 8.9, "人已经进了二门"), (9.05, 10.1, "你自个儿掂量"),
           (10.6, 11.6, "她带的人"), (11.75, 12.8, "都进院子了吗")]


def frames(extra=None, seconds=13.0):
    out = []
    for i in range(int(seconds * FPS)):
        t = round(i / FPS, 3)
        boxes = [{"text": x, "score": 0.99, "box": [200, 868, 570, 920]} for a, b, x in PHRASES if a <= t < b]
        for a, b, box in extra or []:
            if a <= t < b:
                boxes.append(box)
        out.append({"t": t, "w": 768, "h": 1344, "boxes": boxes})
    return out


class E05NoiseTest(unittest.TestCase):
    def test_vu011_lone_offcentre_glyph_is_set_dressing_not_a_wrong_burn(self):
        tang = {"text": "唐", "score": 0.9, "box": [644, 835, 735, 918]}   # x centre 0.89, in the band
        v = stm.unit_burn_verdict(frames([(1.5, 2.3, tang)]), [L1, L2], "zh", FPS)
        self.assertEqual(v["verdict"], stm.UNIT_BURN_OK, v)
        # the same glyph centred (a one-character caption) still counts as text
        centred = {"text": "唐", "score": 0.9, "box": [340, 835, 430, 918]}
        v = stm.unit_burn_verdict(frames([(1.5, 2.3, centred)]), [L1, L2], "zh", FPS)
        self.assertEqual(v["verdict"], stm.UNIT_BURN_WRONG, v)

    def test_a_caption_split_in_two_offcentre_boxes_is_kept(self):
        left = {"text": "柳姨", "score": 0.99, "box": [40, 868, 150, 920]}
        right = {"text": "娘来", "score": 0.99, "box": [610, 868, 720, 920]}
        boxes = stm._frame_boxes({"t": 0, "w": 768, "h": 1344, "boxes": [left, right]})
        self.assertEqual([b["norm"] for b in boxes], ["柳姨", "娘来"])

    def test_vu010_latin_low_score_reads_are_texture_in_a_chinese_episode(self):
        self.assertIsNone(ttc.suspect_kind("Ta", 0.51, lang="zh"))
        self.assertIsNone(ttc.suspect_kind("ra", 0.59, lang="ja"))
        self.assertEqual(ttc.suspect_kind("Ta", 0.51, lang="en"), "LOW_SCORE")
        self.assertEqual(ttc.suspect_kind("不姒伴", 0.52, lang="zh"), "GARBLED")    # E24 garbled burn still caught

    def test_vu002_tiny_low_score_read_is_texture(self):
        import numpy as np
        image = np.zeros((1344, 768, 3), dtype="uint8")
        tiny = [([[230, 640], [260, 640], [260, 653], [230, 653]], "限心", 0.51)]          # 13 px glyph
        self.assertEqual(ttc.find_suspect_text_boxes(image, lambda _i: tiny), [])
        big = [([[230, 640], [330, 640], [330, 690], [230, 690]], "限心", 0.51)]            # 50 px: still flagged
        self.assertEqual([b["kind"] for b in ttc.find_suspect_text_boxes(image, lambda _i: big)], ["LOW_SCORE"])

    def test_an_isolated_whole_frame_low_score_hit_does_not_unconfine_a_correct_burn(self):
        band = [{"t": 1.375 + 0.25 * k, "text": "把头缩回被子里", "score": 0.99, "y_centre": 0.717} for k in range(6)]
        noise = {"t": 0.625, "text": "限心", "score": 0.51, "y_centre": 0.484, "pass": "WHOLE_FRAME",
                 "kind": "LOW_SCORE"}
        kept = np_.s6_burn_hits_without_noise([noise, *band], br.SAMPLE_FPS)
        self.assertEqual(kept, band)
        # two whole-frame reads in neighbouring samples are not a one-off: kept (the old path decides)
        pair = [noise, {**noise, "t": 0.875}]
        self.assertEqual(len(np_.s6_burn_hits_without_noise([*pair, *band], br.SAMPLE_FPS)), 8)
        # a garbled placard is never filtered
        placard = {**noise, "kind": "GARBLED"}
        self.assertIn(placard, np_.s6_burn_hits_without_noise([placard, *band], br.SAMPLE_FPS))

    def test_tolerance_accepts_vu002_shape_without_a_retry(self):
        band = [{"t": 1.375 + 0.25 * k, "text": "把头缩回被子里", "score": 0.99, "y_centre": 0.717} for k in range(6)]
        det = {"status": "BURNED", "hits": [{"t": 0.625, "text": "限心", "score": 0.51, "y_centre": 0.484,
                                              "pass": "WHOLE_FRAME", "kind": "LOW_SCORE"}, *band]}
        said = []
        ctx = SimpleNamespace(say=said.append)
        ocr = {"frames": frames(), "sample_fps": FPS, "model": "m"}
        with mock.patch.object(np_, "s6_unit_lines", return_value=[L1, L2]), \
                mock.patch.object(np_, "ctx_language", return_value="zh"), \
                mock.patch.object(br, "ocr_band_frames", return_value=ocr):
            row = np_.s6_burn_within_tolerance(ctx, "E05-VU-002", Path("x.mp4"), det)
        self.assertIsNotNone(row, said)
        self.assertEqual(row["verdict"], stm.UNIT_BURN_OK)


if __name__ == "__main__":
    unittest.main()
