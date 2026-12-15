"""Landscape 16:9, P1 image chain (owner 2026-12-02): keyframes, location stills / angle plates and the burn-clean
start frame follow the episode aspect; identity cards, props and wardrobe stay 9:16 references.  A portrait episode's
prompts, rows and requests are byte-identical to before."""
from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
NALU_TOOLS = ROOT / "lines/nalu/runtime/tools"
for entry in (str(ROOT), str(NALU_TOOLS), str(ROOT / "tools")):
    if entry not in sys.path:
        sys.path.insert(0, entry)

import render_style as rs  # noqa: E402

VCC = {"profile_id": "P", "story_world": "w", "production_design": "d", "lighting_language": "l",
       "image_texture": "t", "palette_system": {"base": "b", "accent": "a", "skin": "s"},
       "forbidden_influences": ["x"]}


class AspectWordsTests(unittest.TestCase):
    def test_words(self):
        self.assertEqual(rs.aspect_frame_zh("9:16"), "画幅：9:16 竖构图。")
        self.assertEqual(rs.aspect_frame_zh("16x9"), "画幅：16:9 横构图。")
        header = "竖屏 9:16 实拍质感单帧电影画面，"
        self.assertIs(rs.aspect_header(header, "9:16"), header)
        self.assertEqual(rs.aspect_header(header, "16:9"), "横屏 16:9 实拍质感单帧电影画面，")
        self.assertTrue(rs.aspect_header(rs.KEYFRAME_HEADER_STYLE_ZH, "16:9").startswith("横屏 16:9 日式电视动画"))
        self.assertIn("Horizontal 16:9", rs.aspect_header("people.  Vertical 9:16 photo", "landscape"))
        self.assertEqual(rs.frame_aspect(None), "9:16")

    def test_episode_aspect_reads_lock(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.dict("os.environ", {"NALU_RUNTIME_ROOT": d}):
            self.assertEqual(rs.episode_aspect("E01"), "9:16")
            lock = Path(d) / "preproduction" / "E01" / "video_model.json"
            lock.parent.mkdir(parents=True)
            lock.write_text(json.dumps({"episode": "E01", "aspect_ratio": "16:9"}))
            self.assertEqual(rs.episode_aspect("E01"), "16:9")


class PromptBlockTests(unittest.TestCase):
    def test_asset_requirements_style_block(self):
        import build_episode_asset_requirements as bear
        portrait = bear.style_block(VCC)
        self.assertIn("画幅：9:16 竖构图。画面内不得出现任何文字、字幕、水印、logo。", portrait)
        self.assertEqual(portrait, bear.style_block(VCC, None, "9:16"))
        landscape = bear.style_block(VCC, None, "16:9")
        self.assertEqual(landscape, portrait.replace("画幅：9:16 竖构图。", "画幅：16:9 横构图。"))

    def test_keyframe_visual_culture_block(self):
        import build_keyframe_manifest as bkm
        portrait = bkm.visual_culture_block(VCC)
        self.assertIn("画幅：9:16 竖构图。", portrait)
        self.assertEqual(bkm.visual_culture_block(VCC, aspect="16:9"),
                         portrait.replace("画幅：9:16 竖构图。", "画幅：16:9 横构图。"))


class _FakeClient:
    MODEL = "gpt-image-2"
    LOGICAL_MODEL = "gpt-image-2"

    def __init__(self):
        self.calls = []

    def prepare_request(self, **kwargs):
        self.calls.append(("prepare", kwargs["aspect_ratio"]))
        size = "2048x1152" if kwargs["aspect_ratio"] == "16:9" else "1152x2048"
        return {"resolution": size, "payload": {"task": "t", "input": {}}, "quality": "low", "uploads": [],
                "reference_notes": [], "dropped_references": []}

    def intent_fields(self, prepared):
        return {"provider_resolution": prepared["resolution"]}

    def create_image_task(self, payload):
        return {"task_id": "T1"}

    def query_task(self, task_id):
        return {"remote_status": "completed", "urls": ["https://x/i.png"]}

    def record_settlement(self, *a, **k):
        pass

    def download_image(self, url, out):
        Path(out).write_bytes(b"png")
        return {"ok": True}

    def normalise_portrait_9_16(self, path, **_kw):
        self.calls.append(("portrait", str(path)))

    def normalise_to_aspect(self, path, aspect, **_kw):
        self.calls.append(("aspect", aspect))

    class hops:  # noqa: N801
        class HopsapiNotCharged(Exception):
            pass


class SceneStillTests(unittest.TestCase):
    def _run(self, aspect):
        import scene_location_still as sls
        client = _FakeClient()
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            src = root / "kf.png"
            src.write_bytes(b"k")
            row = {"location_id": "LOC-A", "scene_ids": ["S01"], "source_shot_id": "S01-01",
                   "source_keyframe": str(src), "source_keyframe_sha256": "0" * 64}
            result = sls.generate_one(row, {}, client=client, engine_root=root, out_dir=root, episode="E01",
                                      wait_seconds=0, sleep=lambda s: None, clock=lambda: 0.0, aspect_ratio=aspect)
        return result, client.calls

    def test_portrait_still_unchanged_calls(self):
        result, calls = self._run(None)
        self.assertEqual(result["status"], "READY")
        self.assertEqual(calls[0], ("prepare", "9:16"))
        self.assertEqual(calls[1][0], "portrait")

    def test_landscape_still(self):
        result, calls = self._run("16:9")
        self.assertEqual(calls[0], ("prepare", "16:9"))
        self.assertEqual(calls[1], ("aspect", "16:9"))

    def test_angle_prompt_words(self):
        import scene_location_still as sls
        self.assertIn("Vertical 9:16", sls.ANGLE_COMMON)
        self.assertIn("Horizontal 16:9", rs.aspect_header(sls.ANGLE_COMMON, "16:9"))


class HarvestTests(unittest.TestCase):
    def test_row_aspect(self):
        from tools import harvest_giggle_image_batch as h
        self.assertTrue(h.wants_true_9_16({"task_key": "K"}))
        self.assertFalse(h.wants_true_16_9({"task_key": "K"}))
        self.assertTrue(h.wants_true_16_9({"task_key": "K", "aspect_ratio": "16:9"}))
        self.assertFalse(h.wants_true_9_16({"task_key": "K", "aspect_ratio": "16:9"}))
        self.assertTrue(h.wants_true_16_9({"task_key": "K", "provider_resolution": "2048x1152"}))
        self.assertFalse(h.wants_true_16_9({"task_key": "MULTIVIEW_REFERENCE_SHEET", "aspect_ratio": "16:9"}))

    def test_submit_row_carries_landscape_aspect_only(self):
        from tools import submit_giggle_image_manifest as sub
        base = {"task_key": "K", "status": "submitted"}
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(sub, "_submit_one_locked", lambda *a, **k: dict(base)):
            self.assertEqual(sub.submit_one({"task_key": "K"}, Path(d), Path(d)), base)
            self.assertEqual(sub.submit_one({"task_key": "K", "aspect_ratio": "9:16"}, Path(d), Path(d)), base)
            self.assertEqual(sub.submit_one({"task_key": "K", "aspect_ratio": "16:9"}, Path(d), Path(d)),
                             {**base, "aspect_ratio": "16:9"})


class AdforgeTests(unittest.TestCase):
    def test_project_aspect(self):
        from tools import adforge_adapter as ad
        brief = {"idea": "i", "cta": "c"}
        self.assertEqual(ad._build_project_json(brief, sku="S", shot_duration_seconds=3.0)["aspect_ratio"], "9:16")
        self.assertEqual(ad._build_project_json(brief, sku="S", shot_duration_seconds=3.0,
                                                aspect_ratio="16:9")["aspect_ratio"], "16:9")


if __name__ == "__main__":
    unittest.main()
