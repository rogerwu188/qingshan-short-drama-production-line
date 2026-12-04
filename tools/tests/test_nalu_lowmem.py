"""Low-memory mode for cluster-2 boxes (nalu.slice MemoryMax=2800M, 2026-12-04): detection, camera workers,
ffmpeg threads, the heavy-QA lock and the A/V evidence pack's isolated passes.  Offline, no models."""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
TOOLS = ROOT / "lines/nalu/runtime/tools"
for entry in (str(TOOLS), str(ROOT / "tools"), str(ROOT)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

import av_evidence_pack as avp  # noqa: E402
import nalu_lowmem as lm  # noqa: E402
import render_portable_timeline as rpt  # noqa: E402

CLEAN_ENV = {k: v for k, v in os.environ.items() if not k.startswith(("NALU_LOWMEM", "NALU_CAMERA_WORKERS",
                                                                       "NALU_FFMPEG_THREADS", "NALU_SCAN_",
                                                                       "NALU_HEAVY_QA_LOCK"))}


def env(**extra: str) -> mock._patch_dict:
    lm._cache.clear()
    return mock.patch.dict(os.environ, {**CLEAN_ENV, **extra}, clear=True)


class DetectionTest(unittest.TestCase):
    def _cgroup(self, root: Path, limits: dict[str, str]) -> Path:
        proc = root / "cgroup"
        proc.write_text("0::/nalu.slice/run-r1.scope\n")
        for rel, value in limits.items():
            d = root / "fs" / rel
            d.mkdir(parents=True, exist_ok=True)
            (d / "memory.max").write_text(value + "\n")
        return proc

    def test_smallest_limit_on_the_path_wins(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            proc = self._cgroup(root, {"nalu.slice": str(2800 * 1024 ** 2), "nalu.slice/run-r1.scope": "max"})
            self.assertEqual(lm.cgroup_memory_max(proc, root / "fs"), 2800 * 1024 ** 2)

    def test_unlimited_or_cgroup_v1_is_none(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            proc = self._cgroup(root, {"nalu.slice": "max"})
            self.assertIsNone(lm.cgroup_memory_max(proc, root / "fs"))
            (root / "v1").write_text("4:memory:/user.slice\n")
            self.assertIsNone(lm.cgroup_memory_max(root / "v1", root / "fs"))
            self.assertIsNone(lm.cgroup_memory_max(root / "missing", root / "fs"))

    def test_env_overrides_and_auto(self):
        with env(NALU_LOWMEM="1"):
            self.assertTrue(lm.enabled())
        with env(NALU_LOWMEM="0"), mock.patch.object(lm, "cgroup_memory_max", return_value=1 << 30):
            self.assertFalse(lm.enabled())
        with env(), mock.patch.object(lm, "cgroup_memory_max", return_value=2800 * 1024 ** 2):
            self.assertTrue(lm.enabled())
        with env(), mock.patch.object(lm, "cgroup_memory_max", return_value=8 * 1024 ** 3):
            self.assertFalse(lm.enabled())
        with env(), mock.patch.object(lm, "cgroup_memory_max", return_value=None):
            self.assertFalse(lm.enabled())


class KnobsTest(unittest.TestCase):
    def test_camera_workers(self):
        with env(NALU_LOWMEM="0"):
            self.assertEqual(lm.camera_workers(4), 4)       # big box: the old formula's value
            self.assertEqual(lm.cap_workers(3), 3)
        with env(NALU_LOWMEM="1"):
            self.assertEqual(lm.camera_workers(4), 1)       # the "at least 4" floor is gone
            self.assertEqual(lm.cap_workers(3), 1)          # a hand-run --workers 3 too
        with env(NALU_LOWMEM="1", NALU_CAMERA_WORKERS="2"):
            self.assertEqual(lm.camera_workers(4), 2)
            self.assertEqual(lm.cap_workers(3), 2)
        with env(NALU_LOWMEM="0", NALU_CAMERA_WORKERS="1"):
            self.assertEqual(lm.camera_workers(4), 1)

    def test_pipeline_camera_workers(self):
        import nalu_pipeline as pipe  # noqa: PLC0415
        ctx = mock.Mock(max_parallel=1)
        with env(NALU_LOWMEM="0"), mock.patch("os.cpu_count", return_value=4):
            self.assertEqual(pipe._camera_workers(ctx), 3)
        with env(NALU_LOWMEM="1"), mock.patch("os.cpu_count", return_value=4):
            self.assertEqual(pipe._camera_workers(ctx), 1)

    def test_ffmpeg_threads_and_scan_size(self):
        with env(NALU_LOWMEM="0"):
            self.assertIsNone(lm.ffmpeg_threads())
            self.assertIsNone(lm.scan_max_short_edge())
        with env(NALU_LOWMEM="1"):
            self.assertEqual(lm.ffmpeg_threads(), 2)
            self.assertEqual(lm.scan_max_short_edge(), 720)
        self.assertEqual(avp.scan_size(720, 1280, 720), (720, 1280))     # our finals are not scaled
        self.assertEqual(avp.scan_size(480, 848, 720), (480, 848))
        self.assertEqual(avp.scan_size(1080, 1920, 720), (720, 1280))
        self.assertEqual(avp.scan_size(1920, 1080, 720), (1280, 720))
        self.assertEqual(avp.scan_size(1080, 1920, None), (1080, 1920))


class RenderThreadsTest(unittest.TestCase):
    def test_cap_threads(self):
        cmd = ["ffmpeg", "-y", "-i", "a.mp4", "-i", "b.wav", "-filter_complex", "x", "-c:v", "libx264", "out.mp4"]
        self.assertEqual(rpt.cap_threads(cmd, None), cmd)
        capped = rpt.cap_threads(cmd, 2)
        self.assertEqual(capped, ["ffmpeg", "-filter_complex_threads", "2", "-y", "-threads", "2", "-i", "a.mp4",
                                  "-threads", "2", "-i", "b.wav", "-filter_complex", "x", "-c:v", "libx264",
                                  "-threads", "2", "out.mp4"])

    def test_lowmem_switch(self):
        with env(NALU_LOWMEM="1"):
            self.assertEqual(rpt.lowmem_ffmpeg_threads(), 2)
        with env(NALU_LOWMEM="0"):
            self.assertIsNone(rpt.lowmem_ffmpeg_threads())


class RenderSplitInputsTest(unittest.TestCase):
    """Per-clip audio (crossfade / J-cut) on a low-memory box: each clip is a video-only and an audio-only input, so
    the parallel audio mix never makes ffmpeg queue every clip's decoded picture (E01 cluster 2: 2.8 GB, OOM)."""

    def _project(self, root: Path, *, real: bool = False) -> Path:
        import json  # noqa: PLC0415
        media = []
        for i in range(2):
            path = root / f"u{i}.mp4"
            if real:
                subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=s=96x160:r=24:d=2",
                                "-f", "lavfi", "-i", f"sine=frequency={440 + 220 * i}:d=2", "-shortest",
                                "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(path)], check=True)
            else:
                path.write_bytes(b"x")
            media.append(path)
        clips_v = [{"source": str(media[0]), "start": 0.0, "in": 0.0, "duration": 1.5},
                   {"source": str(media[1]), "start": 1.5, "in": 0.0, "duration": 1.5}]
        project = {"metadata": {"audio_cut_crossfade": {"seconds": 0.08, "curve": "qsin"}},
                   "output": {"path": str(root / "out.mp4")},
                   "timeline": {"videoTracks": [{"clips": clips_v}],
                                "audioTracks": [{"clips": [{**c, "volume": 0.78} for c in clips_v]}]}}
        path = root / "p.json"
        path.write_text(json.dumps(project), encoding="utf-8")
        return path

    def test_split_only_in_lowmem(self):
        with tempfile.TemporaryDirectory() as td, mock.patch.object(rpt, "_audio_seconds", return_value=2.0):
            with env(NALU_LOWMEM="0"):
                big = rpt.build_ffmpeg_command(self._project(Path(td)))
            with env(NALU_LOWMEM="1"):
                small = rpt.build_ffmpeg_command(self._project(Path(td)))
        self.assertNotIn("-an", big)
        self.assertEqual(big.count("-i"), 2)
        self.assertEqual(small.count("-i"), 4)
        flags = [small[k - 3] for k, a in enumerate(small) if a == "-i"]   # -an/-vn, -threads, 2, -i
        self.assertEqual(flags, ["-an", "-vn", "-an", "-vn"])
        graph = small[small.index("-filter_complex") + 1]
        self.assertIn("[0:v:0]", graph)
        self.assertIn("[1:a:0]", graph)
        self.assertIn("[2:v:0]", graph)
        self.assertIn("[3:a:0]", graph)
        self.assertNotIn("[0:a:0]", graph)

    def test_split_render_runs(self):
        if not shutil_which("ffmpeg"):
            self.skipTest("no ffmpeg")
        with tempfile.TemporaryDirectory() as td:
            project = self._project(Path(td), real=True)
            out = Path(td) / "render.mp4"
            with env(NALU_LOWMEM="1"):
                command = rpt.build_ffmpeg_command(project, out)
                self.assertEqual(rpt.execute_render(command), 0)
            probe = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type:format=duration",
                                    "-of", "csv=p=0", str(out)], capture_output=True, text=True).stdout
            self.assertIn("video", probe)
            self.assertIn("audio", probe)


def shutil_which(name: str) -> str | None:
    import shutil  # noqa: PLC0415
    return shutil.which(name)


HOLDER = textwrap.dedent("""
    import os, sys, time
    sys.path.insert(0, sys.argv[1])
    import nalu_lowmem as lm
    with lm.heavy_qa_lock("holder") as held:
        print("HELD" if held else "NOT", flush=True)
        if len(sys.argv) > 3:   # run a nested heavy tool while holding
            import subprocess
            r = subprocess.run([sys.executable, "-c", sys.argv[3], sys.argv[1]], capture_output=True, text=True,
                               timeout=30)
            print("CHILD", r.stdout.strip(), flush=True)
        time.sleep(float(sys.argv[2]))
""")
NESTED = textwrap.dedent("""
    import sys
    sys.path.insert(0, sys.argv[1])
    import nalu_lowmem as lm
    with lm.heavy_qa_lock("child") as held:
        print("child-held" if held else "child-passthrough")
""")


class HeavyQaLockTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.lock = str(Path(self.tmp.name) / "heavy.lock")

    def tearDown(self):
        self.tmp.cleanup()

    def _env(self, **extra: str) -> dict[str, str]:
        return {**CLEAN_ENV, "NALU_LOWMEM": "1", "NALU_HEAVY_QA_LOCK": self.lock, **extra}

    def test_noop_on_big_boxes_and_light_subcommands(self):
        with env(NALU_LOWMEM="0", NALU_HEAVY_QA_LOCK=self.lock):
            with lm.heavy_qa_lock("x") as held:
                self.assertFalse(held)
        with env(NALU_LOWMEM="1", NALU_HEAVY_QA_LOCK=self.lock):
            with lm.heavy_qa_lock("x", when=lm.subcommand_in(("prepare",), ["status", "--episode", "E01"])) as h:
                self.assertFalse(h)
            self.assertTrue(lm.subcommand_in(("prepare",), ["prepare", "--episode", "E01"]))
            self.assertFalse(lm.subcommand_in(("prepare",), ["--episode", "E01"]))

    def test_a_second_process_waits_then_runs(self):
        holder = subprocess.Popen([sys.executable, "-c", HOLDER, str(TOOLS), "1.5"], env=self._env(),
                                  stdout=subprocess.PIPE, text=True)
        self.assertEqual(holder.stdout.readline().strip(), "HELD")
        started = time.monotonic()
        with env(NALU_LOWMEM="1", NALU_HEAVY_QA_LOCK=self.lock):
            with lm.heavy_qa_lock("waiter", poll_s=0.05) as held:
                waited = time.monotonic() - started
                self.assertTrue(held)
        holder.wait(timeout=10)
        self.assertGreater(waited, 0.8)

    def test_a_dead_holder_releases_the_lock(self):
        holder = subprocess.Popen([sys.executable, "-c", HOLDER, str(TOOLS), "60"], env=self._env(),
                                  stdout=subprocess.PIPE, text=True)
        self.assertEqual(holder.stdout.readline().strip(), "HELD")
        holder.kill()
        holder.wait(timeout=10)
        with env(NALU_LOWMEM="1", NALU_HEAVY_QA_LOCK=self.lock):
            with lm.heavy_qa_lock("after", poll_s=0.05) as held:
                self.assertTrue(held)

    def test_a_child_of_the_holder_runs_through(self):
        out = subprocess.run([sys.executable, "-c", HOLDER, str(TOOLS), "0", NESTED], env=self._env(),
                             capture_output=True, text=True, timeout=60).stdout
        self.assertIn("HELD", out)
        self.assertIn("CHILD child-passthrough", out)

    def test_max_wait_runs_anyway(self):
        holder = subprocess.Popen([sys.executable, "-c", HOLDER, str(TOOLS), "30"], env=self._env(),
                                  stdout=subprocess.PIPE, text=True)
        try:
            self.assertEqual(holder.stdout.readline().strip(), "HELD")
            with env(NALU_LOWMEM="1", NALU_HEAVY_QA_LOCK=self.lock, NALU_HEAVY_QA_LOCK_MAX_WAIT_S="0.3"):
                with lm.heavy_qa_lock("impatient", poll_s=0.05) as held:
                    self.assertFalse(held)
        finally:
            holder.kill()
            holder.wait(timeout=10)


W, H = 72, 128


def _frames(n: int = 24) -> list[tuple[float, np.ndarray]]:
    rng = np.random.default_rng(1)
    out = []
    for i in range(n):
        img = rng.integers(80, 160, size=(H, W, 3)).astype(np.uint8)
        if 8 <= i < 16:
            img[:44] = 0
            img[H - 44:] = 0
        out.append((i / 4.0, img))
    return out


def _ocr(img):
    return [([[10, 85], [60, 85], [60, 93], [10, 93]], "快来啊姑娘们", 0.95),
            ([[5, 20], [65, 20], [65, 30], [5, 30]], "天下第一楼", 0.97)]


class EvidencePackLowmemTest(unittest.TestCase):
    """The two-pass (OCR pass, then a face-only pass) low-memory scan finds exactly what the one-pass scan finds."""

    def _build(self, lowmem: str, face_fn) -> dict:  # noqa: ANN001
        audio = 0.01 * np.random.default_rng(3).standard_normal(avp.SR * 6).astype(np.float32)
        with env(NALU_LOWMEM=lowmem), tempfile.TemporaryDirectory() as tmp:
            pack = avp.build(Path(tmp) / "x.mp4", shots=[{"end_seconds": 2.0}, {"end_seconds": 4.0},
                                                          {"end_seconds": 20.0}],
                             asr=[{"start": 0.5, "end": 1.9, "text": "快来啊姑娘们"}], ocr_fn=_ocr, face_fn=face_fn,
                             audio=audio, frames=_frames(), info={"width": W, "height": H, "duration": 20.0},
                             episode="E05", out_dir=Path(tmp))
            pack.pop("video", None)
            (pack.get("lookalike_cast") or {}).pop("lineup_sheet", None)
            return pack

    def test_same_findings_with_and_without_lowmem(self):
        rng = np.random.default_rng(7)
        a, b = rng.standard_normal(512), rng.standard_normal(512)
        calls: list[int] = []

        def faces(img):
            calls.append(1)
            return [{"bbox": [5, 5, 50, 60], "emb": list(a + 0.01 * rng.standard_normal(512))},
                    {"bbox": [10, 60, 60, 120], "emb": list(b)}]

        with mock.patch.object(avp, "_insightface_detector", return_value=faces) as loader:
            full = self._build("0", None)
            n_full = len(calls)
            calls.clear()
            low = self._build("1", None)                     # the face pass loads its own detector
        self.assertEqual(loader.call_count, 2)
        self.assertTrue(loader.call_args.kwargs.get("lean"))
        self.assertEqual(len(calls), n_full)                 # the same 2 fps grid
        for key in ("burned_text", "stacked_subtitles", "letterbox", "subtitle_wrap", "frames_scanned"):
            self.assertEqual(full[key], low[key], key)
        self.assertEqual(full["lookalike_cast"]["faces"], low["lookalike_cast"]["faces"])
        self.assertEqual(len(full["lookalike_cast"]["clusters"]), len(low["lookalike_cast"]["clusters"]))
        self.assertNotIn("errors", low)

    def test_isolated_pass_failure_is_advisory(self):
        spec = {"mode": "ocr"}
        with mock.patch("concurrent.futures.ProcessPoolExecutor", side_effect=OSError("no fork")):
            acc = avp._run_pass(spec, isolated=True)
        self.assertIn("ISOLATED_PASS_FAILED", acc.errors["burned_text"])
        self.assertEqual(acc.frame_count, 0)


if __name__ == "__main__":
    unittest.main()
