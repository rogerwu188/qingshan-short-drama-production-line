"""Landscape 16:9 P1: review prompts + delivery metadata follow the episode aspect (owner 2026-12-02).

A portrait episode's prompts, scales and records are byte-identical to before; a 16:9 episode gets the transposed
scale, landscape wording and an ``aspect_ratio`` field in its publish records.
"""
from __future__ import annotations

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
for p in (ROOT, NALU_TOOLS, SCRIPTS, ROOT / "tools"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import gemini_review_passes as gp  # noqa: E402
import gemini_video_review as gvr  # noqa: E402
import storyboard_review as sbr  # noqa: E402

PORTRAIT_LETTERBOX = "画幅：竖屏 9:16 成片里混入横版镜头（上下黑边）或左右黑边。"


class ReviewPromptAspectTests(unittest.TestCase):
    def test_portrait_pass_prompt_unchanged(self):
        prompt = gp.build_pass_prompt("A", duration=100.0, context={})
        self.assertIn("你是竖屏 9:16 短剧平台的终审审片员（PICTURE_AI_ARTEFACTS）", prompt)
        self.assertIn("LETTERBOX：" + PORTRAIT_LETTERBOX, prompt)
        self.assertEqual(prompt, gp.build_pass_prompt("A", duration=100.0, context={"aspect_ratio": "9:16"}))
        self.assertEqual(gp.pass_scale("A"), (720, 1280))
        self.assertEqual(gp.pass_scale("C"), (432, 768))

    def test_landscape_pass_prompt_and_scale(self):
        prompt = gp.build_pass_prompt("A", duration=100.0, context={"aspect_ratio": "16:9"})
        self.assertIn("你是横屏 16:9 短剧平台的终审审片员", prompt)
        self.assertIn("LETTERBOX：画幅：横屏 16:9 成片里混入竖版镜头（左右黑边）或上下黑边。", prompt)
        self.assertNotIn("竖屏 9:16", prompt)
        self.assertEqual(gp.pass_scale("A", "16:9"), (1280, 720))
        self.assertEqual(gp.pass_scale("D", "16x9"), (768, 432))

    def test_prepare_media_uses_transposed_scale(self):
        seen = []

        def tc(video, out, *, scale, audio, start=None, length=None):
            seen.append(scale)
            Path(out).write_bytes(b"x")
        with tempfile.TemporaryDirectory() as d:
            gp.prepare_media(Path("v.mp4"), "A", Path(d), duration=60.0, transcoder=tc)
            gp.prepare_media(Path("v.mp4"), "B", Path(d), duration=60.0, transcoder=tc, aspect="16:9")
        self.assertEqual(seen, [(720, 1280), (1280, 720)])

    def test_single_pass_prompt(self):
        portrait, _ = gvr.build_prompt(duration=90.0, pack_summary={}, measurements={})
        self.assertIn("你是竖屏 9:16 短剧平台的终审审片员。", portrait)
        self.assertIn("LETTERBOX：" + PORTRAIT_LETTERBOX, portrait)
        self.assertEqual(portrait, gvr.build_prompt(duration=90.0, pack_summary={}, measurements={},
                                                    aspect="9:16")[0])
        landscape, _ = gvr.build_prompt(duration=90.0, pack_summary={}, measurements={}, aspect="16:9")
        self.assertIn("你是横屏 16:9 短剧平台的终审审片员。", landscape)
        self.assertNotIn("竖屏 9:16", landscape)

    def test_storyboard_prompt(self):
        board = {"scenes": {}, "text_leads": []}
        self.assertIn("storyboard supervisor of a vertical 9:16 short drama", sbr.review_prompt(board))
        self.assertIn("storyboard supervisor of a horizontal 16:9 short drama", sbr.review_prompt(board, "16:9"))

    def test_episode_context_records_aspect_only_for_landscape(self):
        with mock.patch.object(gp, "episode_aspect", return_value="9:16"):
            self.assertNotIn("aspect_ratio", gp.episode_context("E01", work_root=Path("/nonexistent")))
        with mock.patch.object(gp, "episode_aspect", return_value="16:9"):
            self.assertEqual(gp.episode_context("E01", work_root=Path("/nonexistent"))["aspect_ratio"], "16:9")


class DeliveryAspectTests(unittest.TestCase):
    def test_publish_aspect_fields(self):
        import publish_x2creel as px
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            with mock.patch.object(px, "runtime", return_value=root):
                self.assertEqual(px.aspect_fields("E01"), {})  # no lock: portrait, no new key
                lock = root / "preproduction" / "E01" / "video_model.json"
                lock.parent.mkdir(parents=True)
                lock.write_text(json.dumps({"episode": "E01", "video_model": "MiniMax-H3", "resolution": "480p"}))
                self.assertEqual(px.aspect_fields("E01"), {})  # portrait lock
                lock.write_text(json.dumps({"episode": "E01", "aspect_ratio": "16:9"}))
                self.assertEqual(px.aspect_fields("E01"), {"aspect_ratio": "16:9"})
                # the delivery file name is a path contract and never changes
                video, _ = px.default_video("E01")
                self.assertEqual(video.name, "E01_final_9x16.mp4")


class EvidenceBundleAspectTests(unittest.TestCase):
    def test_delivery_aspect_default(self):
        import final_qa_evidence_bundle as fqe
        self.assertEqual(fqe._delivery_aspect("E_NO_SUCH_EPISODE_ZZ"), "9:16")


if __name__ == "__main__":
    unittest.main()
