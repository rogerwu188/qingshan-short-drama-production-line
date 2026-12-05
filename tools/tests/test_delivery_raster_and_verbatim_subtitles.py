"""ROAN canary job_72a97bf3ce913b947a1b (2026-12-05): two delivery defects.

1. The order said ``payload.video.resolution=768p`` (768x1344), the delivered E01 was 720x1280: S7 always rendered the
   720p raster.  A 768p H3 episode is now delivered at H3's native 768x1344 (1344x768 landscape); 480p / SD2 keep
   720x1280 / 1280x720 exactly.  Captions, title and end card scale with the raster; cards / ads of another raster
   are fitted at the splice.
2. The end-ad line "The end. Find me live at roan.life, room 1092." was burned as "roan. life": the ad cue splitter
   broke after every '.' and re-joined with a space.  Subtitles are now the line text exactly, cut only at allowed
   points; URLs, domains, e-mails, decimals, versions and abbreviations are never split.
"""
from __future__ import annotations

import importlib.util
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
NALU_TOOLS = ROOT / "lines/nalu/runtime/tools"
SCRIPTS = ROOT / "skills/nalu-claude-code/scripts"
for path in (ROOT, NALU_TOOLS, SCRIPTS, ROOT / "tools"):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

import frame_aspect as fa  # noqa: E402
import subtitle_tokens as tok  # noqa: E402


def load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


try:
    import PIL  # noqa: F401
    HAVE_PIL = True
except ImportError:  # pragma: no cover
    HAVE_PIL = False


class DeliveryRasterTest(unittest.TestCase):
    def test_768p_keeps_h3_native_raster(self):
        self.assertEqual(fa.delivery_size("9:16", "768p"), (768, 1344))
        self.assertEqual(fa.delivery_size("16:9", "768p"), (1344, 768))
        self.assertEqual(fa.delivery_size_str("9:16", "768P"), "768x1344")

    def test_480p_sd2_and_unknown_keep_720p_raster(self):
        for res in ("480p", "720p", None, ""):
            self.assertEqual(fa.delivery_size("9:16", res), (720, 1280))
            self.assertEqual(fa.delivery_size("16:9", res), (1280, 720))

    def test_escape_hatch_forces_720p(self):
        with mock.patch.dict(os.environ, {fa.DELIVERY_RASTER_ENV: "720p"}):
            self.assertEqual(fa.delivery_size("9:16", "768p"), (720, 1280))

    def _root(self, lock: dict | None) -> Path:
        root = Path(tempfile.mkdtemp())
        if lock is not None:
            (root / "preproduction/E01").mkdir(parents=True)
            (root / "preproduction/E01/video_model.json").write_text(json.dumps(lock), encoding="utf-8")
        return root

    def test_episode_delivery_size_reads_the_lock(self):
        root = self._root({"episode": "E01", "video_model": "MiniMax-H3", "resolution": "768p"})
        self.assertEqual(fa.episode_video_resolution("E01", runtime_root=root), "768p")
        self.assertEqual(fa.episode_delivery_size("E01", runtime_root=root), (768, 1344))
        root = self._root({"episode": "E01", "video_model": "MiniMax-H3", "resolution": "768p",
                           "aspect_ratio": "16:9"})
        self.assertEqual(fa.episode_delivery_size("E01", runtime_root=root), (1344, 768))
        root = self._root({"episode": "E01", "video_model": "MiniMax-H3", "resolution": "480p"})
        self.assertEqual(fa.episode_delivery_size("E01", runtime_root=root), (720, 1280))
        self.assertEqual(fa.episode_delivery_size("E01", runtime_root=self._root(None)), (720, 1280))

    def test_fit_filter(self):
        self.assertEqual(fa.fit_filter((768, 1344), (768, 1344)), "")
        cover = fa.fit_filter((720, 1280), (768, 1344))
        self.assertIn("force_original_aspect_ratio=increase", cover)
        self.assertIn("crop=768:1344", cover)
        self.assertTrue(cover.endswith(","))
        self.assertIn("pad=768:1344", fa.fit_filter((1280, 720), (768, 1344)))
        ins = load("ad_tail_insert_under_test", ROOT / "tools/ad_tail_insert.py")
        self.assertEqual(ins.fit_to((720, 1280), (720, 1280)), "")
        self.assertEqual(ins.fit_to(None, (768, 1344)), "")
        self.assertIn("crop=768:1344", ins.fit_to((720, 1280), (768, 1344)))


class CaptionLayoutScaleTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.burn = load("build_burnin_subtitles_raster", NALU_TOOLS / "build_burnin_subtitles.py")

    def test_720p_layouts_unchanged(self):
        for aspect, size in (("9:16", (720, 1280)), ("16:9", (1280, 720))):
            layout = self.burn.caption_layout(aspect)
            self.assertIs(self.burn.scaled_layout(layout, *size), layout)
            self.assertIs(self.burn.scaled_layout(layout, None, None), layout)

    def test_768p_portrait_keeps_fractions(self):
        base = self.burn.caption_layout("9:16")
        big = self.burn.scaled_layout(base, 768, 1344)
        self.assertEqual((big["W"], big["H"]), (768, 1344))
        self.assertEqual(big["first_row_y"], base["first_row_y"])
        self.assertAlmostEqual(big["line_h"] / big["H"], base["line_h"] / base["H"], delta=0.001)
        self.assertAlmostEqual(big["margin_bottom"] / big["H"], base["margin_bottom"] / base["H"], delta=0.001)
        self.assertAlmostEqual(big["max_width"] / big["W"], base["max_width"] / base["W"], delta=0.002)
        self.assertEqual(big["wrap"], base["wrap"])
        # the plate's top sits at the same fraction of the frame height
        y0 = self.burn.caption_default_y(base, base["line_h"] + 24, 20.0) / base["H"]
        y1 = self.burn.caption_default_y(big, big["line_h"] + 24, 20.0 * big["scale"]) / big["H"]
        self.assertAlmostEqual(y0, y1, delta=0.002)

    def test_768p_landscape(self):
        big = self.burn.scaled_layout(self.burn.caption_layout("16:9"), 1344, 768)
        self.assertEqual((big["W"], big["H"]), (1344, 768))
        self.assertEqual(big["font"]["zh"], round(40 * 768 / 720))


@unittest.skipUnless(HAVE_PIL, "Pillow required")
class EndCardSizeTest(unittest.TestCase):
    def test_card_drawn_at_the_delivery_raster(self):
        from PIL import Image
        card = load("make_endcard_raster", SCRIPTS / "make_endcard.py")
        font = card.resolve_font("en")
        tmp = Path(tempfile.mkdtemp())
        card.render_png("The Last Ferry", "Episode 1", "en", font, tmp / "a.png")
        card.render_png("The Last Ferry", "Episode 1", "en", font, tmp / "b.png", size=(720, 1280))
        card.render_png("The Last Ferry", "Episode 1", "en", font, tmp / "c.png", size=(768, 1344))
        card.render_png("The Last Ferry", "Episode 1", "en", font, tmp / "d.png", aspect="16:9", size=(1344, 768))
        self.assertEqual(Image.open(tmp / "a.png").size, (720, 1280))
        self.assertEqual((tmp / "a.png").read_bytes(), (tmp / "b.png").read_bytes())  # 720p untouched
        self.assertEqual(Image.open(tmp / "c.png").size, (768, 1344))
        self.assertEqual(Image.open(tmp / "d.png").size, (1344, 768))


class VerbatimTokenTest(unittest.TestCase):
    CASES = ("roan.life", "www.x.com", "3.5", "e.g.", "2.5", "Mr.", "a.b@c.io", "v1.2.3", "1,000")

    def test_protected_spans(self):
        text = "Open roan.life or www.x.com, e.g. at 3.5 pm. Mr. Smith mails a.b@c.io about v1.2.3 and 1,000 fans."
        spans = [text[a:b] for a, b in tok.protected_spans(text)]
        for case in self.CASES[:4] + self.CASES[5:]:
            self.assertIn(case, spans)
        zh = "第2.5集，我们见。"
        self.assertEqual([zh[a:b] for a, b in tok.protected_spans(zh)], ["2.5"])
        self.assertEqual("".join(tok.char_tokens("打开 roan.life，第2.5集")), "打开 roan.life，第2.5集")

    def test_break_points_skip_inner_dots_and_abbreviations(self):
        text = "The end. Find me live at roan.life, room 1092."
        self.assertEqual([text[:i] for i in tok.clause_break_points(text)],
                         ["The end.", "The end. Find me live at roan.life,", text])
        self.assertEqual(tok.clause_break_points("Mr. Smith, e.g. me."), [len("Mr. Smith,"), len("Mr. Smith, e.g. me.")])


class DramaCaptionVerbatimTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.burn = load("build_burnin_subtitles_verbatim", NALU_TOOLS / "build_burnin_subtitles.py")

    def test_zh_wrap_never_splits_a_protected_token(self):
        for text in ("我们第2.5集再见面吧好不好朋友们", "请打开www.x.com输入房间号一零九二谢谢",
                     "温度是3.5度请注意保暖不要感冒了啊"):
            for width in range(4, 12):
                rows = self.burn.wrap(text, width).split("\\N")
                self.assertEqual("".join(rows), text)
                for case in ("2.5", "www.x.com", "3.5"):
                    if case in text:
                        self.assertTrue(any(case in row for row in rows), (text, width, rows))

    def test_split_cues_keep_tokens_whole(self):
        def fits(chunk: str) -> bool:
            return len(chunk) <= 12

        text = "我们第2.5集再见，记得打开roan.life找我直播间。"
        cues = self.burn.split_cues(text, fits, "zh")
        self.assertEqual("".join(cues), text)
        self.assertTrue(any("2.5" in c for c in cues) and any("roan.life" in c for c in cues), cues)

        def fits_en(chunk: str) -> bool:
            return len(chunk) <= 22

        line = "Ask Mr. Smith, e.g. at roan.life, about the 3.5 plan."
        cues = self.burn.split_cues(line, fits_en, "en")
        self.assertEqual(" ".join(cues), line)
        self.assertFalse(any(c.endswith("Mr.") for c in cues[:-1]), cues)
        for case in ("roan.life,", "3.5", "e.g."):
            self.assertTrue(any(case in c for c in cues), (case, cues))

    def test_en_wrap_never_ends_a_row_on_an_abbreviation(self):
        row = self.burn.wrap_en("Tell Mr. Smithson the answer now", 14)
        self.assertNotIn("Mr.\\N", row)
        self.assertEqual(row.replace("\\N", " "), "Tell Mr. Smithson the answer now")


class RoanAdCueVerbatimTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ad = load("roan_ad_verbatim", SCRIPTS / "roan_ad.py")

    def test_canary_end_line_is_exact(self):
        line = "The end. Find me live at roan.life, room 1092."
        cues = self.ad.subtitle_cues(line, "en", {"start": 0.14, "end": 5.96}, 6.58)
        self.assertEqual([c["text"] for c in cues], [line])

    def test_cues_are_slices_of_the_line(self):
        for line, lang in (("Want to know what happens next? Open roan.life, enter room 1092, and find me live.", "en"),
                           ("Visit www.x.com, e.g. on day 3.5 of the trip. Mr. Smith waits for you at the gate.", "en"),
                           ("全剧完，来直播间找我。打开 roan.life，输入房间号 1092，第2.5集见。", "zh")):
            chunks = self.ad.subtitle_chunks(line, lang)
            self.assertTrue(chunks)
            pos = 0
            for c in chunks:  # each cue appears verbatim, in order
                at = line.find(c, pos)
                self.assertGreaterEqual(at, 0, (c, line))
                self.assertEqual(line[pos:at].strip(), "")
                pos = at + len(c)
            self.assertEqual(line[pos:].strip(), "")
            for case in ("roan.life", "www.x.com", "3.5", "e.g.", "2.5", "1092"):
                if case in line:
                    self.assertTrue(any(case in c for c in chunks), (case, chunks))
            self.assertFalse(any(c.endswith("Mr.") for c in chunks), chunks)


if __name__ == "__main__":
    unittest.main()
