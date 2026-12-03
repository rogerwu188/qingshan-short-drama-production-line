"""Landscape 16:9 P1 (video QA + S7 render): portrait episodes keep their exact checks / rasters, a landscape episode
(qingshan.json generation.aspect_ratio 16:9, fixed per series) is measured against 1280x720 and H3 1344x768."""
from __future__ import annotations

import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
NALU_TOOLS = ROOT / "lines/nalu/runtime/tools"
for entry in (str(ROOT), str(ROOT / "tools"), str(NALU_TOOLS)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

import post_generation_qa_runner as qa  # noqa: E402
import av_evidence_pack as avp  # noqa: E402


class H3RasterTests(unittest.TestCase):
    def test_portrait_rasters_unchanged(self):
        self.assertTrue(qa.h3_native_raster(768, 1344, "768p"))
        self.assertTrue(qa.h3_native_raster(480, 848, "480p"))
        self.assertFalse(qa.h3_native_raster(1344, 768, "768p"))
        self.assertEqual(qa.h3_delivered_above_episode(768, 1344, "480p"), "768p")
        self.assertIs(qa.target_for(None), qa.TARGET)
        self.assertIs(qa.target_for("9:16"), qa.TARGET)

    def test_landscape_rasters(self):
        self.assertTrue(qa.h3_native_raster(1344, 768, "768p", "16:9"))
        self.assertTrue(qa.h3_native_raster(848, 480, "480p", "16:9"))
        self.assertFalse(qa.h3_native_raster(768, 1344, "768p", "16:9"))
        # probe 2026-12-02: the 480p label returns 1344x768 in landscape -> accepted as delivered above
        self.assertEqual(qa.h3_delivered_above_episode(1344, 768, "480p", "16:9"), "768p")
        self.assertEqual((qa.target_for("16:9")["width"], qa.target_for("16:9")["height"]), (1280, 720))

    def _technical(self, width, height, aspect=None):
        import shutil
        import subprocess
        import tempfile
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            self.skipTest("ffmpeg not available")
        with tempfile.TemporaryDirectory() as d:
            media = Path(d) / "VU-1.mp4"
            subprocess.run([ffmpeg, "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                            f"testsrc=size={width}x{height}:rate=24:duration=4.2", "-f", "lavfi", "-i",
                            "sine=frequency=440:sample_rate=48000:duration=4.2", "-c:v", "libx264", "-pix_fmt",
                            "yuv420p", "-c:a", "aac", "-shortest", str(media)], check=True)
            kwargs = {"aspect": aspect} if aspect else {}
            result = qa.technical_checks("VU-1", media, 4.0, Path(d), h3_resolution="480p", **kwargs)
        return result["checks"]

    def test_technical_checks_landscape_vs_portrait(self):
        checks = self._technical(1344, 768, "16:9")
        self.assertEqual(checks["resolution"]["status"], "PASS")
        self.assertEqual(checks["aspect_ratio"]["status"], "PASS")
        self.assertEqual(checks["aspect_ratio"]["expected"], "16:9")
        self.assertEqual(checks["duration"]["status"], "PASS")  # H3 overrun accepted for the native raster
        portrait = self._technical(1344, 768)
        self.assertEqual(portrait["resolution"]["status"], "FAIL")
        self.assertEqual(portrait["aspect_ratio"]["expected"], "9:16")
        self.assertEqual(self._technical(768, 1344)["resolution"]["status"], "PASS")
        self.assertEqual(self._technical(1280, 720, "16:9")["resolution"]["status"], "PASS")


class ClipLetterboxTests(unittest.TestCase):
    def _run(self, width, height, aspect=None):
        info = {"width": width, "height": height, "duration": 2.0}
        with mock.patch.object(avp, "probe", return_value=info), \
                mock.patch.object(avp, "iter_frames", return_value=iter([])):
            return avp.clip_letterbox(Path("/x.mp4"), **({"aspect": aspect} if aspect else {}))

    def test_portrait_episode_unchanged(self):
        self.assertEqual(self._run(768, 1344)["status"], "PASS")
        self.assertEqual(self._run(1344, 768)["failure"], "LETTERBOX:DECODED_ASPECT_NOT_9_16")

    def test_landscape_episode(self):
        self.assertEqual(self._run(1344, 768, "16:9")["status"], "PASS")
        self.assertEqual(self._run(768, 1344, "16:9")["failure"], "LETTERBOX:DECODED_ASPECT_NOT_16_9")

    def test_q2_hook_passes_episode_aspect(self):
        import video_q2_builder as vq
        with mock.patch.object(vq, "episode_frame_aspect", return_value="16:9"), \
                mock.patch.object(avp, "clip_letterbox", return_value={"status": "PASS"}) as call:
            vq.clip_letterbox_check(Path("/x.mp4"), "E01")
        self.assertEqual(call.call_args.kwargs, {"aspect": "16:9"})
        with mock.patch.object(vq, "episode_frame_aspect", return_value=None), \
                mock.patch.object(avp, "clip_letterbox", return_value={"status": "PASS"}) as call:
            vq.clip_letterbox_check(Path("/x.mp4"), "E01")
        self.assertEqual(call.call_args.kwargs, {})  # portrait: the historical call


class EpisodeAspectResolutionTests(unittest.TestCase):
    def test_runner_reads_the_episode_lock(self):
        import tempfile
        import importlib
        keys = ("NALU_RUNTIME_ROOT", "NALU_WORK_ROOT", "NALU_IGNORE_DEPLOYMENT_PIN")
        saved = {k: os.environ.get(k) for k in keys}
        with tempfile.TemporaryDirectory() as d:
            runtime = Path(d) / "runtime"
            (runtime / "preproduction" / "E01").mkdir(parents=True)
            (Path(d) / "work").mkdir()
            (runtime / "qingshan.json").write_text(json.dumps({"generation": {"video_model": "MiniMax-H3"}}))
            os.environ.update(NALU_RUNTIME_ROOT=str(runtime), NALU_WORK_ROOT=str(Path(d) / "work"),
                              NALU_IGNORE_DEPLOYMENT_PIN="1")
            try:
                import nalu_paths
                import nalu_video_model
                importlib.reload(nalu_paths)
                importlib.reload(nalu_video_model)
                self.assertIsNone(qa.episode_frame_aspect("E01"))
                (runtime / "preproduction" / "E01" / "video_model.json").write_text(json.dumps(
                    {"episode": "E01", "video_model": "MiniMax-H3", "resolution": "480p", "aspect_ratio": "16:9"}))
                self.assertEqual(qa.episode_frame_aspect("E01"), "16:9")
                from tools import frame_aspect
                self.assertEqual(frame_aspect.episode_aspect_ratio("E01"), "16:9")
            finally:
                for k, v in saved.items():
                    if v is None:
                        os.environ.pop(k, None)
                    else:
                        os.environ[k] = v
                importlib.reload(nalu_paths)
                importlib.reload(nalu_video_model)


class AgentcutAndPrevisSizeTests(unittest.TestCase):
    def test_agentcut_output_size_follows_aspect(self):
        from tools import build_agentcut_from_admitted_storyboard_sources as bac
        from tools import frame_aspect
        self.assertEqual(frame_aspect.frame_size(None), (720, 1280))
        source = Path(bac.__file__).read_text(encoding="utf-8")
        self.assertIn('"width": _output_size[0]', source)
        self.assertIn("aspect_ratio=None", source)

    def test_previs_default_size_follows_episode(self):
        from tools import episode_previs, frame_aspect
        captured = {}

        def fake_size(aspect):
            captured["aspect"] = aspect
            raise RuntimeError("stop")
        with mock.patch.object(frame_aspect, "episode_aspect_ratio", return_value="16:9"), \
                mock.patch.object(frame_aspect, "frame_size", side_effect=fake_size):
            with self.assertRaises(RuntimeError):
                episode_previs.render_previs({"episode": "E01", "timeline": []}, Path("/tmp/x.mp4"),
                                             renderer=Path("/x"))
        self.assertEqual(captured["aspect"], "16:9")


if __name__ == "__main__":
    unittest.main()
