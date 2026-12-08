"""CAPTION_LIKE_BURN_V1 (owner 2026-12-08): only H3's caption is a burn -- props, ledgers, paper and signs are not.

焚骨宴 E07 on .11: the S6 detector called the ledger / paper text on the table a burn on VU-001/002/003/005/007
(「洗泉商灾」「统泉商文」 0.51-0.61, 「欢家尚火」 0.71 once, 「月失」 0.78 once) and spent five retries, 43.4 cr; no take
of those units ever carried a caption (frames of E07_final_9x16.mp4).  Measured on the real cut: every H3 caption
(E07 VU-006 / VU-011, 0899 E24 「衙门里的事」…) is a LIGHT row (white glyphs, dark outline), every ledger / paper read is
DARK ink.  A burn is now a centred, horizontal, caption-sized LIGHT row: confident (>= 0.7) in 2 consecutive samples,
or a garbled / shaky read (E24 「不姒伴」 0.52) in 3.  Offline."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
for _p in (ROOT / "lines" / "nalu" / "runtime" / "tools", ROOT / "tools", ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import h3_burn_retry as br  # noqa: E402
import final_fix_round as ffr  # noqa: E402

W, H = 768, 1344
ROW = (276, 1007, 434, 1066)        # E07 VU-003's ledger heading box (centred, caption-sized)
CAP = (152, 939, 619, 982)          # E07 VU-011's H3 caption box


def picture(kind: str, box=ROW):
    """A frame whose ``box`` holds LIGHT glyphs on a dark scene (H3 caption) or DARK ink on light paper."""
    img = np.full((H, W, 3), 40 if kind == "light" else 200, dtype=np.uint8)
    x0, y0, x1, y1 = box
    ink = 245 if kind == "light" else 25
    for x in range(x0 + 4, x1 - 4, 14):          # glyph strokes: a minority of the box's pixels
        img[y0 + 6:y1 - 6, x:x + 4] = ink
    return img


def frames(kinds, box=ROW):
    def reader(_video, fps):
        for i, k in enumerate(kinds):
            yield round((i + 0.5) / fps, 3), picture(k, box) if k else np.full((H, W, 3), 40, dtype=np.uint8)
    return reader


def band_ocr(reads, box=ROW):
    """reads: per frame (text, score) or None; the box is returned relative to the band crop like RapidOCR."""
    seq = iter(reads)
    y_off = round(H * 0.55)

    def ocr(_crop):
        r = next(seq)
        if not r:
            return []
        x0, y0, x1, y1 = box
        return [([[x0, y0 - y_off], [x1, y0 - y_off], [x1, y1 - y_off], [x0, y1 - y_off]], r[0], r[1])]
    return ocr


class PolarityTest(unittest.TestCase):
    def test_light_caption_and_dark_ink(self):
        self.assertEqual(br.text_polarity(picture("light", CAP), CAP), "LIGHT")
        self.assertEqual(br.text_polarity(picture("dark"), ROW), "DARK")
        self.assertIsNone(br.text_polarity(np.zeros((H, W, 3), dtype=np.uint8), ROW))   # flat: cannot tell


class StrengthTest(unittest.TestCase):
    def box(self, box, score, **kw):
        x0, y0, x1, y1 = box
        return {"text": "统泉商文", "score": score, "x0": x0, "y0": y0, "x1": x1, "y1": y1, **kw}

    def test_e07_ledger_heading_is_not_a_caption(self):
        self.assertIsNone(br.caption_strength(self.box(ROW, 0.78), picture("dark")))   # 「月失」 0.78, dark ink
        self.assertIsNone(br.caption_strength(self.box(ROW, 0.61), picture("dark")))

    def test_off_centre_vertical_tiny_are_props(self):
        img = picture("light")
        self.assertIsNone(br.caption_strength(self.box((192, 1081, 311, 1198), 0.9), img))  # 「农次口礼」 square, off-centre
        self.assertIsNone(br.caption_strength(self.box((346, 954, 398, 1034), 0.9), img))  # vertical column
        self.assertIsNone(br.caption_strength(self.box(ROW, 0.95, vertical=True), img))

    def test_captions(self):
        self.assertEqual(br.caption_strength(self.box(CAP, 0.98), picture("light", CAP)), br.CAPTION_STRONG)
        self.assertEqual(br.caption_strength(self.box(CAP, 0.52), picture("light", CAP)), br.CAPTION_WEAK)  # garbled
        off = self.box((40, 900, 300, 940), 0.93, kind="LINE_MATCH")       # says the line: wherever it sits
        self.assertEqual(br.caption_strength(off, picture("dark")), br.CAPTION_STRONG)


class DetectTest(unittest.TestCase):
    def test_e07_ledger_run_is_clean_with_a_prop_note(self):
        n = 8
        res = br.detect(Path("c.mp4"), frames=frames(["dark"] * n),
                        ocr=band_ocr([("洗泉商灾", 0.61), ("统泉商文", 0.60), ("月失", 0.78), ("统泉商文", 0.58)] * 2))
        self.assertEqual((res["status"], res["burned_frames"], res["hits"]), ("CLEAN", 0, []))
        self.assertTrue(res["prop_text"] and res["prop_text"][0]["polarity"] == "DARK")

    def test_real_caption_is_a_burn(self):
        res = br.detect(Path("c.mp4"), frames=frames(["light"] * 3, CAP),
                        ocr=band_ocr([("媽抱着盒子进了正院", 0.98)] * 3, CAP))
        self.assertEqual((res["status"], res["strong_run"]), ("BURNED", 3))
        self.assertEqual(res["hits"][0]["caption"], br.CAPTION_STRONG)

    def test_garbled_caption_needs_three_samples(self):
        res = br.detect(Path("c.mp4"), frames=frames(["light"] * 3, CAP), ocr=band_ocr([("不姒伴", 0.62)] * 3, CAP))
        self.assertEqual(res["status"], "BURNED")
        res = br.detect(Path("c.mp4"), frames=frames(["light", "light", None], CAP),
                        ocr=band_ocr([("不姒伴", 0.62), ("不姒伴", 0.62), None], CAP))
        self.assertEqual(res["status"], "CLEAN")

    def test_one_confident_flash_is_not_a_burn(self):
        res = br.detect(Path("c.mp4"), frames=frames([None, "light", None, None], CAP),
                        ocr=band_ocr([None, ("欢家尚火", 0.71), None, None], CAP))
        self.assertEqual(res["status"], "CLEAN")


class ReleaseClassTest(unittest.TestCase):
    def test_tagged_hits(self):
        self.assertEqual(ffr.hits_text_class([{"text": "媽抱着盒子", "score": 0.98, "y_centre": 0.71,
                                               "caption": "STRONG"}]), ffr.CAPTION_TEXT)

    def test_e07_vu003_recorded_hits_are_no_longer_a_caption(self):
        # the kept take's recorded hits (before the tag existed): shaky band reads + centred whole-frame LOW_SCORE
        hits = [{"t": 0.375, "text": "洗泉商灾", "score": 0.6051, "glyph_px_at_720": 55.3, "y_centre": 0.771},
                {"t": 0.625, "text": "洗泉商灾", "score": 0.5368, "glyph_px_at_720": 57.2, "y_centre": 0.772,
                 "x_centre": 0.46, "pass": "WHOLE_FRAME", "kind": "LOW_SCORE"},
                {"t": 1.375, "text": "统泉商文", "score": 0.6047, "glyph_px_at_720": 54.4, "y_centre": 0.772}]
        self.assertNotEqual(ffr.hits_text_class(hits), ffr.CAPTION_TEXT)
        # a confident band read stays a caption (E06 VU-001 「好个狐媚子」 1.0)
        self.assertEqual(ffr.hits_text_class([{"text": "好个狐媚子", "score": 1.0, "y_centre": 0.74}]),
                         ffr.CAPTION_TEXT)


if __name__ == "__main__":
    unittest.main()
