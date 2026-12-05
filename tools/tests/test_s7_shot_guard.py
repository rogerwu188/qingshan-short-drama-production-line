"""S7 shot guard (焚骨宴 E03 on device ...0301, 2026-12-05): a 0.5 s fragment at ~25 s, the bowl cut away mid-motion."""
import hashlib
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from tools import s7_shot_guard as sg
from tools.build_agentcut_from_admitted_storyboard_sources import build

FPS = 24.0


def motion(seconds, busy=(), base=1.2, high=10.0):
    """Per frame pair energy: ``base`` everywhere, ``high`` inside each (a, b) of ``busy``."""
    out = []
    for i in range(int(seconds * FPS) - 1):
        t = (i + 1) / FPS
        out.append(high if any(a <= t < b for a, b in busy) else base)
    return out


def ev(seconds, cuts=(), busy=(), words=(), planned=(), keep_tail=False, keep_head=False, source="/x.mp4", sha="s"):
    return {"source": source, "sha256": sha, "seconds": seconds, "fps": FPS, "scene_cuts": list(cuts),
            "motion": motion(seconds, busy), "planned_cuts": list(planned), "keep_tail_action": keep_tail,
            "keep_head_action": keep_head,
            "words": [{"start": a, "end": b, "line_end": True} for a, b in words]}


def kinds(row):
    return [x["kind"] for x in row["actions"]], [x["kind"] for x in row["left"]]


# E03 VU-003 as measured on the device clip: SCENE_CHUNK, planned shots at 5/7/12 s (H3 cut at 5.21/7.13/12.38), the
# line ends at 12.08, the bowl is lowered 12.4-13.8 s and lands; the measured edit cut it at 12.8 s.
E03_VU003 = ev(15.083, cuts=(5.208, 7.125, 12.375), busy=((12.40, 13.85),), words=((0.4, 1.8), (10.26, 12.08)),
               planned=(5.0, 7.0, 12.0))


class TailFragmentTests(unittest.TestCase):
    def test_e03_bowl_fragment_is_extended_and_the_cut_waits_for_the_bowl(self):
        row = sg.plan_clip(E03_VU003, 0.3, 12.8, min_shot=1.2, budget=6.0)
        self.assertEqual(kinds(row)[0], ["TAIL_FRAGMENT_EXTENDED", "CUT_MOVED_TO_SETTLE"])
        a, b = row["after"]
        self.assertEqual(a, 0.3)
        self.assertGreaterEqual(b, 13.85)          # the motion has settled
        self.assertLessEqual(b, 15.083)
        self.assertGreaterEqual(b - 12.375, 1.2)   # no sub-minimum shot

    def test_whole_take_kept_by_the_performance_cut_is_untouched(self):
        row = sg.plan_clip(E03_VU003, 0.55, 15.083, min_shot=1.2, budget=6.0)
        self.assertEqual(kinds(row), ([], []))
        self.assertEqual(row["after"], [0.55, 15.083])

    def test_unplanned_silent_fragment_is_dropped(self):
        e = ev(10.0, cuts=(7.0,))
        row = sg.plan_clip(e, 0.0, 7.4, min_shot=1.2, budget=6.0)
        self.assertEqual(kinds(row)[0], ["TAIL_FRAGMENT_DROPPED"])
        self.assertAlmostEqual(row["after"][1], 7.0 - sg.CUT_GUARD_SECONDS)

    def test_planned_fragment_is_never_dropped(self):
        e = ev(10.0, cuts=(7.0,), planned=(7.2,))
        row = sg.plan_clip(e, 0.0, 7.4, min_shot=1.2, budget=6.0)
        self.assertEqual(kinds(row)[0], ["TAIL_FRAGMENT_EXTENDED"])
        self.assertAlmostEqual(row["after"][1], 8.2)

    def test_kept_tail_action_counts_as_planned(self):
        e = ev(10.0, cuts=(7.0,), keep_tail=True)
        self.assertEqual(kinds(sg.plan_clip(e, 0.0, 7.4, min_shot=1.2, budget=6.0))[0], ["TAIL_FRAGMENT_EXTENDED"])

    def test_extension_never_takes_in_speech(self):
        # unscripted speech right after the cut: a spoken fragment cannot be dropped, the extension would hear words
        e = ev(10.0, cuts=(7.0,), words=((7.05, 7.3), (7.6, 8.4)))
        row = sg.plan_clip(e, 0.0, 7.4, min_shot=1.2, budget=6.0)
        self.assertEqual(kinds(row), ([], ["TAIL_FRAGMENT_LEFT"]))
        self.assertEqual(row["left"][0]["reason"], "SPEECH_AFTER_CUT")
        self.assertEqual(row["after"], [0.0, 7.4])

    def test_natural_clip_end_is_not_a_trim(self):
        e = ev(7.5, cuts=(7.0,), busy=((6.5, 7.5),))
        self.assertEqual(kinds(sg.plan_clip(e, 0.0, 7.5, min_shot=1.2, budget=6.0)), ([], []))

    def test_runtime_budget_caps_the_extension(self):
        e = ev(10.0, cuts=(7.0,), planned=(7.0,))
        row = sg.plan_clip(e, 0.0, 7.4, min_shot=1.2, budget=0.2)
        self.assertEqual(kinds(row), ([], ["TAIL_FRAGMENT_LEFT"]))
        self.assertEqual(row["left"][0]["reason"], "RUNTIME_BUDGET")


class HeadFragmentTests(unittest.TestCase):
    def test_unplanned_head_fragment_is_dropped(self):
        e = ev(10.0, cuts=(2.0,), words=((3.0, 5.0),))
        row = sg.plan_clip(e, 1.5, 9.0, min_shot=1.2, budget=6.0)
        self.assertEqual(kinds(row)[0], ["HEAD_FRAGMENT_DROPPED"])
        self.assertEqual(row["after"][0], 2.0)

    def test_planned_head_fragment_is_extended_earlier(self):
        e = ev(10.0, cuts=(2.0,), planned=(2.0,))
        row = sg.plan_clip(e, 1.5, 9.0, min_shot=1.2, budget=6.0)
        self.assertEqual(kinds(row)[0], ["HEAD_FRAGMENT_EXTENDED"])
        self.assertAlmostEqual(row["after"][0], 0.8)

    def test_jcut_in_point_is_left_alone(self):
        e = ev(10.0, cuts=(2.0,))
        row = sg.plan_clip(e, 1.5, 9.0, min_shot=1.2, budget=6.0, jcut=True)
        self.assertEqual(kinds(row), ([], ["HEAD_FRAGMENT_LEFT"]))
        self.assertEqual(row["after"][0], 1.5)

    def test_head_extension_never_takes_in_trimmed_speech(self):
        e = ev(10.0, cuts=(2.0,), planned=(2.0,), words=((0.9, 1.3),))
        row = sg.plan_clip(e, 1.5, 9.0, min_shot=1.2, budget=6.0)
        self.assertEqual(kinds(row), ([], ["HEAD_FRAGMENT_LEFT"]))


class MotionTests(unittest.TestCase):
    def test_cut_mid_motion_moves_to_where_it_settles(self):
        e = ev(10.0, busy=((5.6, 6.6),))
        row = sg.plan_clip(e, 0.0, 6.0, min_shot=1.2, budget=6.0)
        self.assertEqual(kinds(row)[0], ["CUT_MOVED_TO_SETTLE"])
        self.assertGreaterEqual(row["after"][1], 6.6)
        self.assertLessEqual(row["after"][1], 6.6 + sg.SETTLE_WINDOW_SECONDS + 0.05)

    def test_motion_that_does_not_settle_in_reach_is_cut_before_it_starts(self):
        e = ev(10.0, busy=((5.6, 10.0),))
        row = sg.plan_clip(e, 0.0, 6.0, min_shot=1.2, budget=6.0)
        self.assertEqual(kinds(row)[0], ["CUT_MOVED_BEFORE_MOTION"])
        self.assertLessEqual(row["after"][1], 5.6 + 1e-6)
        self.assertGreater(row["after"][1], 5.0)

    def test_settle_never_crosses_into_the_next_shot(self):
        e = ev(10.0, cuts=(6.3,), busy=((5.6, 7.5),))
        row = sg.plan_clip(e, 0.0, 6.0, min_shot=1.2, budget=6.0)
        self.assertEqual(kinds(row)[0], ["CUT_MOVED_BEFORE_MOTION"])

    def test_a_cut_after_the_line_never_moves_into_its_tail(self):
        # the line ends at 5.8: cutting before the motion would clip its tail -- the cut stays and is recorded
        e = ev(10.0, busy=((5.6, 10.0),), words=((4.0, 5.8),))
        row = sg.plan_clip(e, 0.0, 6.25, min_shot=1.2, budget=6.0)
        self.assertEqual(kinds(row), ([], ["MID_MOTION_LEFT"]))
        self.assertEqual(row["after"][1], 6.25)

    def test_extension_stops_at_speech(self):
        e = ev(10.0, busy=((5.6, 7.0),), words=((6.3, 7.5),))
        row = sg.plan_clip(e, 0.0, 6.0, min_shot=1.2, budget=6.0)
        self.assertNotIn("CUT_MOVED_TO_SETTLE", kinds(row)[0])
        self.assertLessEqual(row["after"][1], 6.3)

    def test_a_steadily_moving_camera_is_not_a_motion_spike(self):
        e = ev(10.0)
        e["motion"] = [6.0] * len(e["motion"])  # a constant pan: high in absolute terms, the clip's own median
        self.assertEqual(kinds(sg.plan_clip(e, 0.0, 6.0, min_shot=1.2, budget=6.0)), ([], []))

    def test_scene_cut_spike_is_not_motion(self):
        e = ev(10.0, cuts=(4.0,))
        e["motion"][int(4.0 * FPS) - 1] = 60.0
        self.assertEqual(kinds(sg.plan_clip(e, 0.0, 4.3 + 1.2, min_shot=1.2, budget=6.0)), ([], []))


class ShortClipTests(unittest.TestCase):
    def test_a_whole_unit_shorter_than_the_minimum_runs_on(self):
        e = ev(6.0)
        row = sg.plan_clip(e, 2.0, 2.8, min_shot=1.2, budget=6.0)
        self.assertEqual(kinds(row)[0], ["SHORT_CLIP_EXTENDED"])
        a, b = row["after"]
        self.assertAlmostEqual(b - a, 1.2)


class ApplyTests(unittest.TestCase):
    @staticmethod
    def clips(rows):
        video, audio = [], []
        t = 0.0
        for uid, a, d, extra in rows:
            meta = {"source_id": uid, **extra}
            video.append({"start": t, "in": a, "duration": d, "metadata": dict(meta)})
            audio.append({"start": t, "in": a, "duration": d, "metadata": dict(meta)})
            t += d
        return video, audio

    def test_picture_and_sound_move_together_and_starts_repack(self):
        video, audio = self.clips([("U1", 0.3, 12.5, {}), ("U2", 0.0, 4.0, {})])
        report = sg.apply(video, audio, {"units": {"U1": E03_VU003, "U2": ev(4.0)}}, environ={})
        self.assertEqual(video[0]["in"], audio[0]["in"])
        self.assertEqual(video[0]["duration"], audio[0]["duration"])
        self.assertGreater(video[0]["duration"], 12.5)
        self.assertEqual(video[1]["start"], audio[1]["start"])
        self.assertAlmostEqual(video[1]["start"], video[0]["duration"])
        self.assertEqual(report["metrics"]["fragments_fixed"], 1)
        self.assertEqual(report["metrics"]["cuts_moved"], 1)
        self.assertEqual(video[0]["metadata"]["shot_guard"]["actions"],
                         ["TAIL_FRAGMENT_EXTENDED", "CUT_MOVED_TO_SETTLE"])

    def test_unbound_recut_and_lcut_units_keep_their_cut(self):
        video, audio = self.clips([("U1", 0.3, 12.5, {}), ("U2", 0.3, 12.5, {"unit_recut": {"x": 1}}),
                                   ("U3", 0.3, 12.5, {})])
        report = sg.apply(video, audio, {"units": {"U1": E03_VU003, "U2": E03_VU003, "U3": E03_VU003}},
                          bound_units={"U2", "U3"}, skip_out_units={"U3"}, environ={})
        self.assertEqual([c["duration"] for c in video], [12.5, 12.5, 12.5])
        self.assertEqual(report["metrics"]["fragments_fixed"], 0)

    def test_env_tunes_minimum_and_budget(self):
        video, audio = self.clips([("U1", 0.0, 7.4, {})])
        e = ev(10.0, cuts=(7.0,), planned=(7.0,))
        sg.apply(video, audio, {"units": {"U1": e}}, environ={"NALU_S7_MIN_SHOT_SECONDS": "2.0"})
        self.assertAlmostEqual(video[0]["duration"], 9.0)
        video, audio = self.clips([("U1", 0.0, 7.4, {})])
        report = sg.apply(video, audio, {"units": {"U1": e}}, environ={"NALU_S7_SHOT_GUARD_MAX_ADD_SECONDS": "0"})
        self.assertAlmostEqual(video[0]["duration"], 7.4)
        self.assertEqual(report["metrics"]["fragments_left"], 1)

    def test_disable_switch(self):
        self.assertFalse(sg.enabled({"NALU_S7_SHOT_GUARD": "off"}))
        self.assertTrue(sg.enabled({}))


class BuildIntegrationTests(unittest.TestCase):
    def test_build_applies_the_guard_after_every_trim(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            one, two = root / "E99-VU-001.mp4", root / "E99-VU-002.mp4"
            one.write_bytes(b"one")
            two.write_bytes(b"two")
            receipt = root / "receipt.json"
            receipt.write_text(json.dumps({"tasks": [
                {"source_id": "E99-VU-001", "status": "qa_pass", "output_path": str(one), "duration": 15.083},
                {"source_id": "E99-VU-002", "status": "qa_pass", "output_path": str(two), "duration": 6.0}]}))
            review = root / "review.json"
            review.write_text(json.dumps({"passed_items": [{"path": str(one)}, {"path": str(two)}]}))
            contract = root / "contract.json"
            contract.write_text(json.dumps({"episode": "E99", "audio_contract": {"bgm": "NONE_WHOLE_EPISODE"}}))
            tail = root / "tail.json"
            tail.write_text(json.dumps({"units": [{"unit_id": "E99-VU-001", "trimmed": True, "kept_seconds": 12.8}]}))
            sha = hashlib.sha256(b"one").hexdigest()
            evidence = root / "guard.json"
            evidence.write_text(json.dumps({"units": {
                "E99-VU-001": {**E03_VU003, "source": str(one), "sha256": sha},
                "E99-VU-002": {**ev(6.0), "source": str(two), "sha256": "stale"}}}))
            project = root / "project.json"
            build("E99", [receipt], [review], project, root / "adm.json", root / "out.mp4", 2, contract,
                  dialogue_tail_trim=tail, shot_guard=evidence)
            payload = json.loads(project.read_text())
            v = payload["timeline"]["videoTracks"][0]["clips"]
            a = payload["timeline"]["audioTracks"][0]["clips"]
            self.assertGreaterEqual(v[0]["duration"], 13.85)
            self.assertEqual(v[0]["duration"], a[0]["duration"])
            self.assertAlmostEqual(v[1]["start"], v[0]["duration"])
            self.assertEqual(payload["metadata"]["runtime_seconds"], round(v[0]["duration"] + 6.0, 6))
            guard = payload["metadata"]["shot_guard"]
            self.assertEqual(guard["metrics"]["fragments_fixed"], 1)
            self.assertEqual([r["unit_id"] for r in guard["units"]], ["E99-VU-001"])


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "ffmpeg not installed")
class MeasureClipTests(unittest.TestCase):
    def test_one_decode_gives_cuts_and_motion(self):
        with tempfile.TemporaryDirectory() as td:
            clip = Path(td) / "c.mp4"
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=c=red:s=64x112:r=24:d=2",
                            "-f", "lavfi", "-i", "color=c=blue:s=64x112:r=24:d=1", "-filter_complex",
                            "[0:v][1:v]concat=n=2:v=1[v]", "-map", "[v]", "-pix_fmt", "yuv420p", str(clip)],
                           check=True)
            m = sg.measure_clip(clip)
            self.assertEqual(len(m["scene_cuts"]), 1)
            self.assertAlmostEqual(m["scene_cuts"][0], 2.0, delta=0.05)
            self.assertAlmostEqual(m["fps"], 24.0)
            self.assertEqual(len(m["motion"]), 71)
            self.assertLess(sorted(m["motion"])[len(m["motion"]) // 2], 0.5)


if __name__ == "__main__":
    unittest.main()


class PipelineStepTests(unittest.TestCase):
    """nalu_pipeline.s7_shot_guard_evidence / s7_shot_guard_record."""

    @classmethod
    def setUpClass(cls):
        import sys
        root = Path(__file__).resolve().parents[2]
        for p in (root / "lines" / "nalu" / "runtime" / "tools", root / "tools", root):
            if str(p) not in sys.path:
                sys.path.insert(0, str(p))
        import nalu_pipeline  # noqa: PLC0415
        cls.np = nalu_pipeline

    @staticmethod
    def ctx(root):
        from types import SimpleNamespace
        p = SimpleNamespace(assembly=root, video_media=root / "video", agentcut_project=root / "project.json",
                            grouping_plan=root / "grouping.json")
        said = []
        return SimpleNamespace(p=p, episode="E99", say=said.append, said=said)

    def test_no_word_asr_or_disabled_means_no_evidence(self):
        from types import SimpleNamespace
        from unittest import mock
        with tempfile.TemporaryDirectory() as td:
            res = SimpleNamespace(details={}, receipts=[])
            self.assertIsNone(self.np.s7_shot_guard_evidence(self.ctx(Path(td)), res))
            self.assertEqual(res.details["shot_guard"]["status"], "NOT_APPLICABLE:NO_WORD_ASR")
            with mock.patch.dict("os.environ", {"NALU_S7_SHOT_GUARD": "off"}):
                self.assertIsNone(self.np.s7_shot_guard_evidence(self.ctx(Path(td)), res))
            self.assertEqual(res.details["shot_guard"]["status"], "DISABLED")

    def test_record_writes_the_report_and_the_metric(self):
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ctx = self.ctx(root)
            video, audio = ApplyTests.clips([("U1", 0.3, 12.5, {})])
            report = sg.apply(video, audio, {"units": {"U1": E03_VU003}}, environ={})
            (root / "project.json").write_text(json.dumps({"metadata": {"shot_guard": report}}))
            res = SimpleNamespace(details={}, receipts=[])
            metrics = self.np.s7_shot_guard_record(ctx, res)
            self.assertEqual(metrics["fragments_fixed"], 1)
            self.assertTrue((root / "E99_SHOT_GUARD.json").is_file())
            self.assertEqual(res.details["shot_guard"]["status"], "APPLIED")
            self.assertTrue(any("shot guard" in line for line in ctx.said))
