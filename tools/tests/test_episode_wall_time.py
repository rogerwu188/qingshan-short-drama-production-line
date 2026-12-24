"""Episode wall time (line owner 2026-11-28 「每集时长比以前翻倍了都不止」, …1101 E27-E30 / …1205 E17).

1. follow-up tick: a Codex turn / tick-launched paid re-run / engine reviewer starts ONE system tick when it exits
   (instead of waiting for the next 3-min cron); exit codes are kept, it is the same locked tick (a concurrent
   tick exits TICK_ALREADY_RUNNING, so a follow-up can never act twice next to the cron), and only hosts that run
   the cron get it;
2. S6: the start_frame review of a tail-sourced unit is pre-issued with its keyframe Q1 request (same bytes), and
   leaves the result untouched when nothing needs asking.
"""
from __future__ import annotations

import fcntl
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "skills" / "nalu-claude-code" / "scripts"
TOOLS = ROOT / "lines" / "nalu" / "runtime" / "tools"
for _p in (SCRIPTS, TOOLS, ROOT / "tools", ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import codex_production as cp  # noqa: E402
import nalu_pipeline as npl  # noqa: E402


class FollowUpTickTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.engine, self.runtime = root / "engine", root / "runtime"
        (self.runtime / "runtime").mkdir(parents=True)
        self.engine.mkdir()
        self.env = mock.patch.dict(os.environ, {"NALU_ENGINE_ROOT": str(self.engine),
                                                "NALU_RUNTIME_ROOT": str(self.runtime)})
        self.env.start()
        os.environ.pop(cp.FOLLOW_UP_TICK_ENV, None)

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def cron_installed(self):
        (self.runtime / "runtime" / "system_tick.log").write_text("", encoding="utf-8")

    def test_off_without_the_system_cron_and_when_switched_off(self):
        argv = ["/bin/true"]
        self.assertFalse(cp.follow_up_tick_enabled())          # no system_tick.log: lab / test host
        self.assertEqual(cp.with_follow_up_tick(argv), argv)
        self.assertFalse(cp.spawn_follow_up_tick())
        self.cron_installed()
        self.assertTrue(cp.follow_up_tick_enabled())
        with mock.patch.dict(os.environ, {cp.FOLLOW_UP_TICK_ENV: "0"}):
            self.assertEqual(cp.with_follow_up_tick(argv), argv)

    def test_snippet_is_the_cron_tick_detached_without_provider_keys(self):
        self.cron_installed()
        snip = cp.follow_up_tick_snippet()
        self.assertIn("tick --system", snip)
        self.assertIn(f"sleep {cp.FOLLOW_UP_TICK_DELAY_S}", snip)
        self.assertTrue(snip.rstrip().endswith("&"))
        for name in (cp.KEY_ENV, *cp.SECRET_ENV_NAMES):
            self.assertIn(f"-u {name}", snip)
        self.assertIn(str(self.runtime / "runtime" / "system_tick.log"), snip)

    def test_wrapper_keeps_the_exit_code_and_runs_the_follow_up_after_the_command(self):
        self.cron_installed()
        marker = Path(self.tmp.name) / "followed"
        order = Path(self.tmp.name) / "order"
        with mock.patch.object(cp, "follow_up_tick_snippet",
                               return_value=f"( sleep 0.2; echo tick >> {order}; touch {marker} ) &"):
            argv = cp.with_follow_up_tick(["/bin/sh", "-c", f"echo cmd >> {order}; exit 7"])
        self.assertEqual(subprocess.call(argv), 7)
        for _ in range(50):
            if marker.exists():
                break
            time.sleep(0.1)
        self.assertTrue(marker.exists())
        self.assertEqual(order.read_text().split(), ["cmd", "tick"])

    def test_paid_rerun_and_reviewers_are_wrapped(self):
        self.cron_installed()
        script = self.engine / "lines" / "nalu" / "runtime" / "tools" / "paid_stage.sh"
        script.parent.mkdir(parents=True)
        script.write_text("#!/bin/bash\nexit 0\n")
        seen = []

        class P:
            pid = 4242

        with mock.patch.object(cp.subprocess, "Popen", side_effect=lambda argv, **kw: seen.append(argv) or P()):
            out = cp.launch_paid_rerun("E30", "S6", "S6")
        self.assertEqual(out["status"], "STARTED")
        self.assertEqual(seen[0][:2], ["/bin/sh", "-c"])
        self.assertIn("tick --system", seen[0][2])
        self.assertEqual(seen[0][4:], ["/bin/bash", str(script), "E30", "S6", "S6"])

    def test_runner_spawns_one_follow_up_after_the_turn(self):
        log = Path(self.tmp.name) / "run.jsonl"
        last = Path(self.tmp.name) / "run.last.txt"
        log.write_text('{"type":"thread.started","thread_id":"th-9"}\n', encoding="utf-8")
        calls = []
        with mock.patch.object(cp, "codex_env", return_value=dict(os.environ)), \
                mock.patch.object(cp.subprocess, "call", return_value=0), \
                mock.patch.object(cp, "spawn_follow_up_tick", side_effect=lambda: calls.append(1) or True):
            self.assertEqual(cp.runner("E30", str(log), str(last), json.dumps(["/bin/true"])), 0)
        self.assertEqual(calls, [1])

    def test_a_follow_up_tick_next_to_a_running_tick_does_nothing(self):
        """Concurrency: the follow-up is the cron's own command under the same flock -- never a second actor."""
        lock_dir = self.runtime / "claude_code"
        lock_dir.mkdir(parents=True)
        with open(lock_dir / ".tick.lock", "w") as held:
            fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
            r = subprocess.run([sys.executable, str(SCRIPTS / "codex_production.py"), "tick", "--system"],
                               capture_output=True, text=True, timeout=60,
                               env={**os.environ, "NALU_ENGINE_ROOT": str(self.engine),
                                    "NALU_RUNTIME_ROOT": str(self.runtime), "HOME": self.tmp.name})
        self.assertIn("TICK_ALREADY_RUNNING", r.stdout)


class PreissueStartFrameTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.kf = Path(self.tmp.name) / "E30-S02-01-keyframe-v1.png"
        self.kf.write_bytes(b"frame-bytes")
        self.ctx = SimpleNamespace(episode="E30", say=lambda *_a, **_k: None)
        self.units = {"E30-VU-008": {"previous_unit_id": "E30-VU-007", "first_shot_id": "E30-S02-01",
                                     "keyframe_path": self.kf}}
        os.environ.pop(npl.PREISSUE_START_FRAME_ENV, None)

    def tearDown(self):
        self.tmp.cleanup()

    def res(self):
        r = npl.StageResult(npl.REVIEW_REQUIRED)
        r.blockers.append("S6.q1_derived:REVIEW_REQUIRED:1_frames")
        return r

    def patched(self, *, state=None, missing=("E30-VU-008",), request=None):
        requested = []

        def fake_request(ctx, res, kind, *, sub_stage, note="", items=None, skip_when_empty=False):
            requested.append((kind, sub_stage, list(items or [])))
            res.steps.append({"name": f"{sub_stage}_review_request"})
            res.blockers.append(f"{sub_stage}:REVIEW_REQUIRED:{kind}")
            return request if request is not None else {"review_request": "/r/E30_start_frame_request.json",
                                                         "items": len(items or []), "status": "REVIEW_REQUIRED"}
        return requested, [
            mock.patch.object(npl, "tail_sourced_units", return_value=self.units),
            mock.patch.object(npl, "start_frame_receipt_state", return_value=state or npl.SFE_MISSING),
            mock.patch.object(npl, "merge_review_answers", return_value=(None, [], list(missing))),
            mock.patch.object(npl, "request_review", side_effect=fake_request),
        ]

    def run_with(self, patches, res, units=("E30-VU-008",)):
        for p in patches:
            p.start()
        try:
            return npl.preissue_derived_start_frame_review(self.ctx, res, list(units))
        finally:
            for p in patches:
                p.stop()

    def test_start_frame_request_rides_with_the_q1_request(self):
        requested, patches = self.patched()
        res = self.res()
        out = self.run_with(patches, res)
        self.assertIsNotNone(out)
        self.assertEqual(requested, [("start_frame", "S6.sfe_derived", ["E30-VU-008"])])
        self.assertEqual(res.status, npl.REVIEW_REQUIRED)
        self.assertIn("S6.q1_derived:REVIEW_REQUIRED:1_frames", res.blockers)
        self.assertIn("S6.sfe_derived:REVIEW_REQUIRED:start_frame", res.blockers)
        self.assertEqual(res.details["start_frame_review_preissued"]["review_request"],
                         "/r/E30_start_frame_request.json")

    def test_nothing_asked_when_answered_current_off_or_unknown(self):
        for kwargs, units, env in (({"missing": ()}, ("E30-VU-008",), None),
                                   ({"state": npl.SFE_CURRENT}, ("E30-VU-008",), None),
                                   ({}, ("E30-VU-099",), None),
                                   ({}, ("E30-VU-008",), "0")):
            requested, patches = self.patched(**kwargs)
            res = self.res()
            before = (res.status, list(res.blockers), dict(res.details))
            with mock.patch.dict(os.environ, {npl.PREISSUE_START_FRAME_ENV: env} if env else {}):
                self.assertIsNone(self.run_with(patches, res, units))
            self.assertEqual(requested, [])
            self.assertEqual((res.status, res.blockers, res.details), before)

    def test_a_request_that_could_not_be_written_leaves_the_result_as_it_was(self):
        requested, patches = self.patched(request={"review_request": None, "items": 0})
        res = self.res()
        blockers = list(res.blockers)
        self.assertIsNone(self.run_with(patches, res))
        self.assertEqual(res.blockers, blockers)
        self.assertNotIn("start_frame_review_preissued", res.details)

    def test_an_error_never_reaches_the_stage(self):
        res = self.res()
        with mock.patch.object(npl, "tail_sourced_units", side_effect=RuntimeError("boom")):
            self.assertIsNone(npl.preissue_derived_start_frame_review(self.ctx, res, ["E30-VU-008"]))
        self.assertEqual(res.blockers, ["S6.q1_derived:REVIEW_REQUIRED:1_frames"])

    def test_wired_into_both_q1_request_branches(self):
        src = (TOOLS / "nalu_pipeline.py").read_text(encoding="utf-8")
        self.assertEqual(src.count("preissue_derived_start_frame_review(") - 1, 3)  # 2 derived + own (def excluded)


class S7CollectsCameraAndDetectorStopsTests(unittest.TestCase):
    def test_camera_fail_is_deferred_to_the_detector_stop(self):
        src = (TOOLS / "nalu_pipeline.py").read_text(encoding="utf-8")
        cam = src.index("deferred_s7_blockers.append(\"FINAL_CUT_CAMERA_MOTION_FAIL:")
        det = src.index("tools/final_cut_audience_detectors.py\",", cam)
        self.assertLess(cam, det)
        self.assertNotIn("return res", src[cam:src.index("\n", cam + 200)])
        self.assertIn("stop = deferred_s7_blockers + [", src)
        self.assertIn("res.blockers = deferred_s7_blockers + stop[-1:]", src)
        self.assertIn("if deferred_s7_blockers:\n        res.steps.extend(steps)\n        res.blockers = "
                      "deferred_s7_blockers\n        return res", src)


if __name__ == "__main__":
    unittest.main()
