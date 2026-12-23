"""Fleet channel on the device: whitelisted commands only, never breaks the tick (nalu-fleet, 2026-11-09)."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "skills" / "nalu-claude-code" / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import fleet_sync  # noqa: E402


class FleetSyncTest(unittest.TestCase):
    def cp(self, runtime: Path, resumed: list):
        return SimpleNamespace(roots=lambda: (runtime, runtime), current_episode=lambda: "E04",
                               resume=lambda ep, msg: resumed.append((ep, msg)) or {"status": "STARTED"})

    def test_whitelisted_commands(self):
        with tempfile.TemporaryDirectory() as d:
            rt, resumed = Path(d), []
            cp = self.cp(rt, resumed)
            ok, res, _ = fleet_sync.run_command(cp, {"type": "resume", "payload": {"message": "继续"}})
            self.assertTrue(ok)
            self.assertIn("继续", resumed[0][1])
            fleet_sync.run_command(cp, {"type": "pause"})
            self.assertTrue((rt / "series" / "PAUSED").exists())
            fleet_sync.run_command(cp, {"type": "unpause"})
            self.assertFalse((rt / "series" / "PAUSED").exists())
            self.assertFalse(fleet_sync.run_command(cp, {"type": "shell", "payload": {"cmd": "rm -rf /"}})[0])

    def test_update_is_scripted_and_resumes_a_blocked_episode_when_the_engine_moved(self):
        # …1324 E04: the agent-run FLEET_UPDATE set up the stale pin; the script reads the pin after self_update
        new_pin, calls, resumed, sha = "b" * 40, [], [], ["a" * 40]

        def fake_run(argv, timeout):
            calls.append(Path(argv[1]).name)
            if Path(argv[1]).name == "setup_host.sh":
                self.assertTrue((Path(argv[1]).parent / "configure_codex.py").is_file())  # siblings copied too
                self.assertEqual(argv[-1], new_pin)
                sha[0] = new_pin
            return 0, "NALU_SETUP: {}"
        saved = fleet_sync._run, fleet_sync._engine_sha, fleet_sync.disk_pin
        fleet_sync._run, fleet_sync._engine_sha, fleet_sync.disk_pin = fake_run, lambda e: sha[0], lambda *a: new_pin
        try:
            with tempfile.TemporaryDirectory() as d:
                cp = self.cp(Path(d), resumed)
                cp.status = lambda ep: {"status": "IDLE", "codex": {"nalu_status": {"state": "BLOCKED"}}}
                ok, res, extra = fleet_sync.run_command(cp, {"type": "update"})
        finally:
            fleet_sync._run, fleet_sync._engine_sha, fleet_sync.disk_pin = saved
        self.assertTrue(ok)
        self.assertEqual(extra, {})
        self.assertEqual(calls, ["self_update.sh", "setup_host.sh"])  # self_update first, then the new pin
        self.assertEqual(res["after"], new_pin[:12])
        self.assertIn(new_pin[:7], resumed[0][1])

    def _update_blocked(self, paused: bool):
        new_pin, resumed, sha = "b" * 40, [], ["a" * 40]

        def fake_run(argv, timeout):
            if Path(argv[1]).name == "setup_host.sh":
                sha[0] = new_pin
            return 0, "NALU_SETUP: {}"
        saved = fleet_sync._run, fleet_sync._engine_sha, fleet_sync.disk_pin
        fleet_sync._run, fleet_sync._engine_sha, fleet_sync.disk_pin = fake_run, lambda e: sha[0], lambda *a: new_pin
        try:
            with tempfile.TemporaryDirectory() as d:
                cp = self.cp(Path(d), resumed)
                cp.status = lambda ep: {"status": "IDLE", "codex": {"nalu_status": {"state": "BLOCKED"}}}
                if paused:
                    fleet_sync.run_command(cp, {"type": "pause"})
                ok, res, _ = fleet_sync.run_command(cp, {"type": "update", "payload": {"pin": new_pin}})
                still_paused = (Path(d) / "series" / "PAUSED").exists()
        finally:
            fleet_sync._run, fleet_sync._engine_sha, fleet_sync.disk_pin = saved
        return ok, res, resumed, still_paused

    def test_update_never_restarts_a_paused_line(self):
        # UPDATE_RESPECTS_PAUSE_V1 (10.1.101.2, 2026-12-15): re-engine only; the pause stays and Codex is not started
        ok, res, resumed, still_paused = self._update_blocked(paused=True)
        self.assertTrue(ok)
        self.assertEqual(resumed, [])
        self.assertTrue(still_paused)
        self.assertEqual(res["resumed"], "PAUSED_SKIPPED")
        self.assertEqual(res["resume_check"]["decision"], "PAUSED_SKIPPED")
        self.assertEqual(res["after"], ("b" * 40)[:12])

    def test_update_still_resumes_an_unpaused_blocked_line(self):
        ok, res, resumed, still_paused = self._update_blocked(paused=False)
        self.assertTrue(ok)
        self.assertEqual(len(resumed), 1)
        self.assertFalse(still_paused)
        self.assertEqual(res["resumed"], "STARTED")
        self.assertNotIn("decision", res["resume_check"])

    def test_setup_diagnostics_surface_the_failed_step(self):
        import json
        with tempfile.TemporaryDirectory() as d:
            log = Path(d) / "setup.log"
            log.write_text("start\nconfigure_codex: {\"status\": \"FAILED\", \"error\": \"x\"}\nend\n")
            out = "noise\nNALU_SETUP: " + json.dumps({"status": "BLOCKED", "failed_step": "codex_config",
                                                      "log": str(log), "steps": {"codex_config": "FAILED"}})
            diag = fleet_sync._setup_diagnostics(out)
        self.assertEqual((diag["setup_status"], diag["setup_failed_step"]), ("BLOCKED", "codex_config"))
        self.assertIn("configure_codex", diag["setup_log_tail"][0])

    def test_diagnose_and_agent_task_are_scripted(self):
        import json
        # the real list carries every job's prompt: far longer than the 2000-character tail _run keeps, and the
        # CLI may print a notice first (…1324 2026-11-15: "not JSON", so the heartbeat was never kicked)
        import heartbeat_kick  # noqa: PLC0415
        saved_request = heartbeat_kick.request
        heartbeat_kick.request = lambda key, reason="", **kw: {"status": "SCHEDULED", "key": key}
        self.addCleanup(setattr, heartbeat_kick, "request", saved_request)
        saved = fleet_sync._run_full
        fleet_sync._run_full = lambda argv, timeout, extra_env=None: (0, "config notice\n" + json.dumps({"jobs": [
            {"id": "hb1", "name": "NALU 生产心跳", "enabled": True,
             "payload": {"model": "storyclaw/claude-haiku-5-5", "message": "提示词" * 3000},
             "state": {"lastStatus": "ok"}}]}) if argv[:2] == ["openclaw", "cron"] and "list" in argv else "ok")
        try:
            with tempfile.TemporaryDirectory() as d:
                cp = self.cp(Path(d), [])
                ok, res, _ = fleet_sync.run_command(cp, {"type": "diagnose"})
                self.assertTrue(ok)
                self.assertEqual(res["cron_jobs"][0]["model"], "storyclaw/claude-haiku-5-5")
                self.assertIn("giggle_voice_catalog", res)
                ok, res, _ = fleet_sync.run_command(cp, {"type": "agent_task", "payload": {"message": "重写 Giggle key"}})
                self.assertTrue(ok)
                self.assertEqual(res["heartbeat_kick"]["job"], "NALU 生产心跳")
                self.assertEqual(res["heartbeat_kick"]["status"], "SCHEDULED")  # after the tick lock is released
                task = json.loads((Path(d) / "series" / "FLEET_AGENT_TASK.json").read_text(encoding="utf-8"))
                self.assertIn("重写 Giggle key", task["message"])
                self.assertFalse(fleet_sync.run_command(cp, {"type": "agent_task", "payload": {}})[0])
                self.assertLessEqual(len(fleet_sync._run(["openclaw", "cron", "list", "--json"], 30)[1]), 2000)
        finally:
            fleet_sync._run_full = saved

    def test_fleet_pin_is_remembered_for_the_next_episode(self):
        import os
        with tempfile.TemporaryDirectory() as d:
            saved_home, saved = os.environ.get("HOME"), (fleet_sync._run, fleet_sync._engine_sha)
            os.environ["HOME"] = d
            fleet_sync._run, fleet_sync._engine_sha = (lambda argv, timeout, extra_env=None: (0, "")), (lambda e: "a" * 40)
            try:
                ws = Path(d) / ".openclaw" / "w"
                ws.mkdir(parents=True)
                (ws / "AGENTS.md").write_text('nalu bash "$S/setup_host.sh" --pin ' + "c" * 40 + "\n")
                cp = self.cp(Path(d), [])
                cp.status = lambda ep: {"status": "RUNNING", "codex": {}}
                fleet_sync.run_command(cp, {"type": "update", "payload": {"pin": "e" * 40}})
                self.assertEqual(fleet_sync.disk_pin(), "e" * 40)  # newer than the stale AGENTS.md pin
            finally:
                os.environ["HOME"] = saved_home
                fleet_sync._run, fleet_sync._engine_sha = saved

    def test_fleet_pin_beats_a_freshly_installed_older_agents_md(self):
        """…1437 KO E01->E02 2026-11-24: the boundary self_update installed an AGENTS.md (pin 2787448) after the fleet
        had sent 8e84065; the newer file time must not win over the newer commit."""
        import os
        import subprocess
        import time
        with tempfile.TemporaryDirectory() as d:
            eng = Path(d) / "engine"
            eng.mkdir()
            git = lambda *a: subprocess.run(["git", "-C", str(eng), *a], capture_output=True, text=True, check=True).stdout.strip()
            git("init", "-q")
            for n in ("old", "new"):
                (eng / "f").write_text(n)
                git("add", "f")
                git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", n)
            new, old = git("rev-parse", "HEAD"), git("rev-parse", "HEAD~1")
            saved_home = os.environ.get("HOME")
            os.environ["HOME"] = d
            try:
                ws = Path(d) / ".openclaw" / "w"
                ws.mkdir(parents=True)
                (Path(d) / ".nalu_fleet_pin").write_text(new + "\n")
                time.sleep(0.02)
                (ws / "AGENTS.md").write_text('nalu bash "$S/setup_host.sh" --pin ' + old + "\n")  # newer mtime
                self.assertEqual(fleet_sync.disk_pin(eng), new)
                # a TalentHub version strictly newer than the fleet pin still wins
                (Path(d) / ".nalu_fleet_pin").write_text(old + "\n")
                (ws / "AGENTS.md").write_text('nalu bash "$S/setup_host.sh" --pin ' + new + "\n")
                self.assertEqual(fleet_sync.disk_pin(eng), new)
                # unknown ancestry (commit not in the clone, no remote): the fleet pin wins
                (Path(d) / ".nalu_fleet_pin").write_text(new + "\n")
                (ws / "AGENTS.md").write_text('nalu bash "$S/setup_host.sh" --pin ' + "c" * 40 + "\n")
                self.assertEqual(fleet_sync.disk_pin(eng), new)
            finally:
                os.environ["HOME"] = saved_home

    def test_disk_pin_reads_the_installed_agents_md(self):
        import os
        with tempfile.TemporaryDirectory() as d:
            ws = Path(d) / ".openclaw" / "workspace-x"
            ws.mkdir(parents=True)
            (ws / "AGENTS.md").write_text('NALU line\nbash "$S/setup_host.sh" --pin ' + "c" * 40 + "\n")
            saved = os.environ.get("HOME")
            os.environ["HOME"] = d
            try:
                self.assertEqual(fleet_sync.disk_pin(), "c" * 40)
            finally:
                os.environ["HOME"] = saved

    def test_disabled_or_failing_channel_never_raises(self):
        import os
        os.environ["NALU_FLEET_URL"] = "off"
        try:
            self.assertEqual(fleet_sync.sync(object(), {}), {})
        finally:
            os.environ.pop("NALU_FLEET_URL")
        os.environ["NALU_FLEET_URL"] = "http://127.0.0.1:9"  # nothing listens
        try:
            out = fleet_sync.sync(SimpleNamespace(roots=lambda: (Path("/nonexistent"), Path("/nonexistent"))), {})
            self.assertTrue(str(out.get("fleet", "")).startswith(("ERROR", "NOT_REGISTERED", "NO_DEVICE_SN")))
        finally:
            os.environ.pop("NALU_FLEET_URL")


if __name__ == "__main__":
    unittest.main()


class S6ProgressTest(unittest.TestCase):
    """status.s6 for the ROAN progress field (2026-12-23): display only, None until the episode has a unit plan."""

    def setUp(self):
        import os
        self._work = os.environ.pop("NALU_WORK_ROOT", None)

    def tearDown(self):
        import os
        if self._work is not None:
            os.environ["NALU_WORK_ROOT"] = self._work

    @staticmethod
    def _write(path: Path, data) -> None:
        import json
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data), encoding="utf-8")

    def test_none_without_a_plan(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertIsNone(fleet_sync.s6_progress(Path(d), "E01"))
            self.assertIsNone(fleet_sync.s6_progress(Path(d), ""))
            work = Path(d) / "workflow" / "nalu" / "E01" / "preproduction"
            self._write(work / "E01_VIDEO_UNIT_GROUPING_PLAN_V1.json", {"units": []})
            self.assertIsNone(fleet_sync.s6_progress(Path(d), "E01"))
            (work / "E01_VIDEO_UNIT_GROUPING_PLAN_V1.json").write_text("{not json", encoding="utf-8")
            self.assertIsNone(fleet_sync.s6_progress(Path(d), "E01"))

    def test_counts_with_a_retake_in_flight(self):
        with tempfile.TemporaryDirectory() as d:
            eng = Path(d)
            work = eng / "workflow" / "nalu" / "E01"
            units = [f"E01-VU-00{i}" for i in range(1, 5)]
            self._write(work / "preproduction" / "E01_VIDEO_UNIT_GROUPING_PLAN_V1.json",
                        {"units": [{"unit_id": u} for u in units]})
            self.assertEqual(fleet_sync.s6_progress(eng, "E01"),
                             {"planned": 4, "done": 0, "in_flight": 0, "retakes": 0})
            for u in units[:2]:  # VU-001, VU-002 on disk; VU-003 rendering; VU-001's retake parked, not counted
                (work / "video").mkdir(parents=True, exist_ok=True)
                (work / "video" / f"{u}.mp4").write_bytes(b"x")
            (work / "video" / "_superseded_r1_burn_retry1").mkdir()
            (work / "video" / "_superseded_r1_burn_retry1" / "E01-VU-004.mp4").write_bytes(b"x")
            self._write(work / "preproduction" / "reports" / "E01_S6_WAVE_STATE.json", {"waves": [
                {"wave": 1, "units": units[:2], "completed_at": "t"},
                {"wave": 2, "units": ["E01-VU-003", "E01-VU-004"], "completed_at": "t", "release_reason": "NEVER_POSTED"},
                {"wave": 3, "units": ["E01-VU-002", "E01-VU-003", "E01-VU-004"]},  # VU-002 already back on disk
            ]})
            store = eng / "workflow" / "tasks" / "giggle_video_submit_transactions" / "E01"
            self._write(store / "E01-VU-001__a.json", {"task_id": "t1"})
            self._write(store / "E01-VU-002__a.json", {"task_id": "t2"})
            self._write(store / "_stale_20261223T000000Z" / "E01-VU-002__b.json", {"task_id": "t2b"})  # retake 1
            self._write(store / "E01-VU-004__a.json", {"task_id": "t4"})
            self._write(store / "E01-VU-004__b.json", {"task_id": "t4b"})  # retake 2
            self._write(store / "E01-VU-003__a.json", {"state": "VERIFIED_ZERO_RETRYABLE"})  # never got a task
            self._write(store / "E09-VU-001__a.json", {"task_id": "other"})  # not in the plan
            (store / "E01-VU-001__a.json.lock").write_text("", encoding="utf-8")
            self.assertEqual(fleet_sync.s6_progress(eng, "E01"),
                             {"planned": 4, "done": 2, "in_flight": 2, "retakes": 2})
