"""Landscape 16:9 P2: captions, opening title and end card are laid out for 1280x720; portrait is unchanged.

Owner 2026-12-02 (「做横屏支持，当然默认还是竖屏」).  Portrait keeps its layout (caption plate, 15-character rows;
its vertical place follows H3's caption line since 2026-12-04, SUBTITLE_H3_BAND_V1); a 16:9 cut gets a 1280x720 PlayRes, 20-character rows, a 40 px CJK glyph and a
56 px bottom margin; the end card renders at 1280x720 (or is derived from the portrait brand card).
"""
from __future__ import annotations

import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
NALU_TOOLS = ROOT / "lines/nalu/runtime/tools"
SCRIPTS = ROOT / "skills/nalu-claude-code/scripts"
for path in (ROOT, NALU_TOOLS, SCRIPTS, ROOT / "tools"):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

FFMPEG = shutil.which("ffmpeg")


def load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def probe(path: Path) -> tuple[int, int]:
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height",
                          "-of", "csv=p=0:s=x", str(path)], capture_output=True, text=True, check=True).stdout
    width, height = out.strip().split("x")[:2]
    return int(width), int(height)


class CaptionLayoutTests(unittest.TestCase):
    def setUp(self):
        self.bbs = load("build_burnin_subtitles_ls", NALU_TOOLS / "build_burnin_subtitles.py")

    def test_portrait_layout_is_the_historical_one(self):
        layout = self.bbs.caption_layout(None)
        self.assertEqual((layout["W"], layout["H"], layout["margin_bottom"], layout["line_h"]), (720, 1280, 170, 54))
        self.assertEqual(layout["max_width"], self.bbs.CAPTION_MAX_WIDTH)
        self.assertEqual(layout["wrap"], {"zh": 15, "ja": 15, "ko": 18, "en": 42})
        self.assertIs(self.bbs.caption_layout("9:16"), layout)

    def test_landscape_layout(self):
        layout = self.bbs.caption_layout("16x9")
        self.assertEqual((layout["W"], layout["H"]), (1280, 720))
        self.assertEqual(layout["wrap"]["zh"], 20)
        line = "我今日便要让你们知道，这焚骨宴究竟是谁的局"
        rows = self.bbs.wrap(line, layout["wrap"]["zh"]).split("\\N")
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(len(row) <= 21 for row in rows))

    @unittest.skipUnless(FFMPEG, "ffmpeg required")
    def test_end_to_end_landscape_and_portrait_burn(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            contract = {"character_entities": [{"character_id": "C1", "canonical_name": "沈青"}],
                        "audio_contract": {"dialogue_units": [
                            {"shot_id": "S1", "speaker_id": "C1", "text": "这焚骨宴究竟是谁设下的局，我今日便要查个明白"}]}}
            grouping = {"units": [{"unit_id": "VU-1", "editorial_shot_ids": ["S1"]}]}
            project = {"timeline": {"videoTracks": [{"clips": [
                {"start": 0.0, "duration": 3.0, "in": 0.0, "metadata": {"source_id": "VU-1"}}]}]}}
            asr = {"VU-1": [{"start": 0.2, "end": 2.6, "text": "这焚骨宴究竟是谁设下的局我今日便要查个明白"}]}
            for name, doc in (("contract", contract), ("grouping", grouping), ("project", project), ("asr", asr)):
                (tmp / f"{name}.json").write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
            results = {}
            for aspect, size in (("16:9", "1280x720"), ("9:16", "720x1280")):
                src = tmp / f"src_{aspect.replace(':', 'x')}.mp4"
                subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", f"color=c=gray:s={size}:d=3:r=24",
                                "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-t", "3", "-c:v", "libx264",
                                "-pix_fmt", "yuv420p", "-c:a", "aac", str(src)], check=True)
                tag = aspect.replace(":", "x")
                argv = [sys.executable, str(NALU_TOOLS / "build_burnin_subtitles.py"), "--episode", "LSTEST",
                        "--project", str(tmp / "project.json"), "--asr", str(tmp / "asr.json"),
                        "--contract", str(tmp / "contract.json"), "--grouping", str(tmp / "grouping.json"),
                        "--source", str(src), "--out-ass", str(tmp / tag / "s.ass"),
                        "--out-video", str(tmp / tag / "v.mp4"), "--out-report", str(tmp / tag / "r.json"),
                        "--aspect-ratio", aspect]
                run = subprocess.run(argv, capture_output=True, text=True)
                self.assertEqual(run.returncode, 0, run.stderr[-800:])
                results[aspect] = ((tmp / tag / "s.ass").read_text(encoding="utf-8"),
                                   json.loads((tmp / tag / "r.json").read_text(encoding="utf-8")))
                self.assertEqual(probe(tmp / tag / "v.mp4"), tuple(int(v) for v in size.split("x")))
            ass, report = results["16:9"]
            self.assertIn("PlayResX: 1280\nPlayResY: 720", ass)
            self.assertIn(",100,100,56,1\n", ass)
            row = report["rows"][0]
            self.assertGreater(row["y0"], 0.70)  # low in the frame, above the 56 px margin
            self.assertLess(row["y1"], 0.95)
            ass, report = results["9:16"]
            self.assertIn("PlayResX: 720\nPlayResY: 1280", ass)
            self.assertIn(",ZH,", ass.replace("Style: ZH", ",ZH,"))
            # SUBTITLE_H3_BAND_V1 (owner 2026-12-04): first row on H3's caption line, the second row below it
            self.assertIn(",8,72,72,", ass)
            row = report["rows"][0]
            self.assertGreater(row["y0"], 0.64)
            self.assertLess(row["y0"], 0.71)
            self.assertLess(row["y1"], 1 - 170 / 1280)


class OpeningTitleTests(unittest.TestCase):
    def test_portrait_unchanged_and_landscape_band(self):
        import nalu_opening_title as title
        portrait = title.choose_title_band(1280, 160, [])
        self.assertEqual(portrait["band"], "UPPER_THIRD")
        landscape = title.choose_title_band(720, 170, [[500, 120, 780, 420]], landscape=True)
        self.assertLessEqual(landscape["top"] + 170, 0.74 * 720 + 1)

    def test_landscape_png_uses_short_edge_scale(self):
        import nalu_opening_title as title
        try:
            font, _ = title.resolve_font("zh")
        except Exception as exc:  # noqa: BLE001
            self.skipTest(f"no CJK font: {exc}")
        with tempfile.TemporaryDirectory() as d:
            land = title.render_overlay_png("焚骨宴", "第二十五集 · 夜审", font, 1280, 720, Path(d) / "l.png")
            port = title.render_overlay_png("焚骨宴", "第二十五集 · 夜审", font, 720, 1280, Path(d) / "p.png")
            self.assertEqual(land["title_font_px"], port["title_font_px"])


@unittest.skipUnless(FFMPEG, "ffmpeg required")
class EndCardTests(unittest.TestCase):
    def test_landscape_card_and_portrait_derivative(self):
        import make_endcard as card
        try:
            font = card.resolve_font("zh")
        except SystemExit:
            self.skipTest("no CJK font")
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            land = card.make("焚骨宴", "第二十五集 · 夜审", "zh", font, tmp / "l.png", tmp / "l.mp4", ffmpeg=FFMPEG,
                             aspect="16:9")
            self.assertEqual(probe(land), (1280, 720))
            port = card.make("焚骨宴", "第二十五集 · 夜审", "zh", font, tmp / "p.png", tmp / "p.mp4", ffmpeg=FFMPEG)
            self.assertEqual(probe(port), (720, 1280))
            derived = card.landscape_from_portrait(port, tmp / "d.mp4", ffmpeg=FFMPEG)
            self.assertEqual(probe(derived), (1280, 720))

    def test_cli_landscape_writes_the_16x9_brand_card(self):
        import make_endcard as card
        try:
            card.resolve_font("zh")
        except SystemExit:
            self.skipTest("no CJK font")
        with tempfile.TemporaryDirectory() as d:
            run = subprocess.run([sys.executable, str(SCRIPTS / "make_endcard.py"), "--runtime-root", d,
                                  "--title", "焚骨宴", "--aspect-ratio", "16:9"], capture_output=True, text=True)
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertEqual(probe(Path(d) / "brand/NALU_MOTION_endcard_3s_16x9.mp4"), (1280, 720))
            self.assertFalse((Path(d) / "brand/NALU_MOTION_endcard_3s_9x16.mp4").exists())


if __name__ == "__main__":
    unittest.main()


class LandscapeThresholdTests(unittest.TestCase):
    def test_glyph_scale(self):
        from tools import tail_frame_text_clean as tf
        self.assertEqual(tf.glyph_scale(720, 1280), 1.0)
        self.assertAlmostEqual(tf.glyph_scale(768, 1344), 720 / 768)  # portrait: by width, as before
        self.assertAlmostEqual(tf.glyph_scale(1280, 720), 1280 / 720)  # landscape: share of the height x 1280

    def test_caption_classification_landscape(self):
        import av_evidence_pack as av
        self.assertIsNone(av.caption_geometry(720, 1280))
        geo = av.caption_geometry(1280, 720)
        ours = (0.30, 0.82, 0.70, 0.89)  # a 40 px row of ours in the 1280x720 band (h 0.07)
        self.assertEqual(av.classify_box(5.0, "这焚骨宴究竟是谁的局", 0.95, ours, 60.0, geometry=geo), "OURS")
        self.assertEqual(av.classify_box(5.0, "这焚骨宴究竟是谁的局", 0.95, ours, 60.0), "BURNED")  # portrait rules
        burned_high = (0.30, 0.40, 0.70, 0.47)
        self.assertEqual(av.classify_box(5.0, "某某字样", 0.95, burned_high, 60.0, geometry=geo), "BURNED")

    def test_subtitle_match_floor_uses_short_edge(self):
        import subtitle_text_match as stm
        frame = {"w": 1280, "h": 720, "boxes": [{"text": "这焚骨宴究竟是谁的局", "score": 0.97,
                                                  "box": [400, 600, 880, 642]}]}
        self.assertEqual(len(stm._frame_boxes(frame)), 1)  # 42 px >= 5 % of the 720 px short edge
        portrait = {"w": 720, "h": 1280, "boxes": [{"text": "这焚骨宴究竟是谁的局", "score": 0.97,
                                                    "box": [200, 1000, 520, 1030]}]}
        self.assertEqual(len(stm._frame_boxes(portrait)), 0)  # 30 px < 36 px: unchanged portrait floor


class PipelineLandscapePackagingTests(unittest.TestCase):
    def test_ad_slot_contract_twin(self):
        base = json.loads((ROOT / "configs/AD_SLOT_CONTRACT_V1.json").read_text())
        twin = json.loads((ROOT / "configs/AD_SLOT_CONTRACT_V1_16x9.json").read_text())
        self.assertEqual((twin["format"]["width"], twin["format"]["height"]), (1280, 720))
        for key in base:
            if key not in ("format", "authority"):
                self.assertEqual(base[key], twin[key], key)
        self.assertEqual({k: v for k, v in base["format"].items() if k not in ("width", "height")},
                         {k: v for k, v in twin["format"].items() if k not in ("width", "height")})

    @unittest.skipUnless(FFMPEG, "ffmpeg required")
    def test_landscape_brand_card_is_derived_once(self):
        import types
        from unittest import mock
        import nalu_pipeline as pl
        import make_endcard as card
        try:
            font = card.resolve_font("zh")
        except SystemExit:
            self.skipTest("no CJK font")
        with tempfile.TemporaryDirectory() as d:
            brand = Path(d) / "brand"
            brand.mkdir()
            card.make("焚骨宴", "", "zh", font, brand / "endcard_9x16.png", brand / "NALU_MOTION_endcard_3s_9x16.mp4",
                      ffmpeg=FFMPEG)
            res = types.SimpleNamespace(details={})
            with mock.patch.object(pl._np, "RUNTIME_ROOT", Path(d)):
                out = pl.s7_landscape_brand_endcard(types.SimpleNamespace(episode="E01"), res)
            self.assertEqual(out, brand / "NALU_MOTION_endcard_3s_16x9.mp4")
            self.assertEqual(probe(out), (1280, 720))
            self.assertEqual(res.details["landscape_brand_endcard"]["status"], "DERIVED_FROM_PORTRAIT")

    def test_ad_slot_contract_by_aspect(self):
        import types
        from unittest import mock
        import nalu_pipeline as pl
        ctx = types.SimpleNamespace(episode="E01")
        with mock.patch.object(pl, "ctx_aspect", return_value="9:16"):
            self.assertEqual(pl.ad_slot_contract(ctx), pl.AD_SLOT_CONTRACT)
        with mock.patch.object(pl, "ctx_aspect", return_value="16:9"):
            self.assertEqual(pl.ad_slot_contract(ctx).name, "AD_SLOT_CONTRACT_V1_16x9.json")
