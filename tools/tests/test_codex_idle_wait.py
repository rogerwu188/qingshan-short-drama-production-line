"""CODEX_IDLE_WAIT_V1 (焚骨宴 E10, 2026-12-12): long commands run detached via bg_job.py, the producer ends its turn,
and the tick resumes it when the command ended -- or died, or overran -- instead of 166 empty write_stdin polls."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[2] / "skills/nalu-claude-code/scripts"
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(SCRIPTS.parents[2] / "lines/nalu/runtime/tools"))

FAKE_CODEX = r"""#!/bin/sh
[ "$1" = "--version" ] && { echo "codex-cli 0.0-test"; exit 0; }
out=""; prev=""
for a in "$@"; do [ "$prev" = "-o" ] && out="$a"; prev="$a"; done
cat >/dev/null 2>&1 || true
echo '{"type":"thread.started","thread_id":"th-1"}'
echo '{"type":"turn.completed","usage":{"input_tokens":10,"output_tokens":5}}'
[ -n "$out" ] && printf '%s' "${FAKE_REPLY:-OK}" > "$out"
exit 0
"""


def _wait_for(pred, timeout=20.0):
    end = time.time() + timeout
    while time.time() < end:
        if pred():
            return True
        time.sleep(0.1)
    return False


class IdleWaitTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.home, self.runtime, self.engine = root / "home", root / "runtime", root / "engine"
        bindir = root / "bin"
        for d in (self.home, self.runtime / "credentials", self.engine / "skills/nalu-claude-code", bindir):
            d.mkdir(parents=True)
        (self.engine / "skills/nalu-claude-code/CLAUDE_CODE_PRODUCTION.md").write_text("合同", encoding="utf-8")
        (bindir / "codex").write_text(FAKE_CODEX)
        (bindir / "codex").chmod(0o755)
        self.saved = dict(os.environ)
        os.environ.update(HOME=str(self.home), NALU_RUNTIME_ROOT=str(self.runtime), NALU_ENGINE_ROOT=str(self.engine),
                          PATH=f"{bindir}:{os.environ['PATH']}", NALU_FOLLOW_UP_TICK="0")
        import codex_production
        import bg_job
        self.cp, self.bg = codex_production, bg_job
        self.procs: list[subprocess.Popen] = []

    def tearDown(self):
        for p in self.procs:
            if p.poll() is None:
                p.kill()
                p.wait()
        os.environ.clear()
        os.environ.update(self.saved)
        self.tmp.cleanup()

    # ------------------------------------------------------------------ helpers
    def session(self, ep="E10", log="/logs/turn-1.log"):
        s = {"engine": "codex", "log": log, "started_at": "2026-12-12T00:00:00Z"}
        self.cp.write_json(self.cp.run_dir(ep) / "session.json", s)
        return s

    def state(self, ep="E10"):
        return self.cp.read_json(self.bg.state_path(ep))

    def sleeper(self, seconds=60):
        p = subprocess.Popen([sys.executable, "-c", f"import time; time.sleep({seconds})"], start_new_session=True)
        self.procs.append(p)
        return p

    def put_state(self, ep="E10", **kw):
        st = {"schema": "nalu.bg_job.v1", "id": f"{ep}-x", "episode": ep, "status": "RUNNING",
              "command": ["python3", "tool.py"], "output": str(self.bg.state_dir(ep) / "x.out"), "timeout_s": 600,
              "started_epoch": time.time(), "producer_log": "/logs/turn-1.log", "paid_stage": False, **kw}
        self.cp.write_json(self.bg.state_path(ep), st)
        return st

    # ------------------------------------------------------------------ bg_job itself
    def test_start_runs_detached_records_exit_code_and_output(self):
        s = self.session()
        out = self.bg.start("e10", [sys.executable, "-c", "print('translated 12 rows'); raise SystemExit(3)"])
        self.assertEqual(out["status"], "STARTED")
        self.assertIn("END_TURN_WAIT_FOR_TICK", out["next"])
        self.assertTrue(_wait_for(lambda: self.state().get("status") == "DONE"))
        st = self.state()
        self.assertEqual((st["exit_code"], st["producer_log"]), (3, s["log"]))
        self.assertIn("translated 12 rows", Path(st["output"]).read_text())
        step = self.bg.background_job_step("E10", s)
        self.assertEqual((step["action"], step["exit_code"]), ("RESUME", 3))
        self.assertIn("退出码 3", step["message"])
        self.assertIn("translated 12 rows", step["message"])
        self.assertIsNone(self.bg.background_job_step("E10", s))   # consumed: never resumed twice

    def test_cli_prints_next_line_and_refuses_a_second_job_while_running(self):
        self.session()
        cmd = [sys.executable, str(SCRIPTS / "bg_job.py"), "start", "--episode", "E10", "--",
               sys.executable, "-c", "import time; time.sleep(30)"]
        r = subprocess.run(cmd, capture_output=True, text=True, cwd=str(self.engine))
        self.assertEqual(r.returncode, 0, r.stderr)
        lines = r.stdout.strip().splitlines()
        self.assertEqual(json.loads(lines[0])["status"], "STARTED")
        self.assertEqual(lines[-1], self.bg.NEXT_LINE)
        self.assertTrue(_wait_for(lambda: isinstance(self.state().get("child_pid"), int)))
        again = self.bg.start("E10", [sys.executable, "-c", "pass"])
        self.assertEqual(again["status"], "ALREADY_RUNNING")
        st = self.state()
        for pid in (st["child_pid"], st["pid"]):
            self.bg._kill_group(pid)

    def test_running_job_keeps_the_tick_quiet(self):
        s = self.session()
        p = self.sleeper()
        self.put_state(pid=p.pid)
        self.assertEqual(self.bg.background_job_step("E10", s)["action"], "RUNNING")
        self.assertEqual(self.bg.background_job_step("E10", s)["action"], "RUNNING")   # still not consumed

    def test_runner_lost_but_command_alive_still_waits(self):
        s = self.session()
        p = self.sleeper()
        self.put_state(pid=999999, child_pid=p.pid)
        self.assertEqual(self.bg.background_job_step("E10", s)["action"], "RUNNING")

    def test_runner_gone_without_exit_code_resumes_never_stalls(self):
        s = self.session()
        self.put_state(pid=999999)
        step = self.bg.background_job_step("E10", s)
        self.assertEqual((step["action"], step["exit_code"]), ("RESUME", "RUNNER_GONE"))
        self.assertIn("BACKGROUND_JOB_RUNNER_GONE", step["message"])

    def test_overdue_job_is_killed_and_resumes(self):
        s = self.session()
        p = self.sleeper()
        self.put_state(pid=p.pid, timeout_s=60, started_epoch=time.time() - 60 - self.bg.OVERDUE_GRACE_S - 5)
        step = self.bg.background_job_step("E10", s)
        self.assertEqual((step["action"], step["exit_code"]), ("RESUME", "OVERDUE"))
        self.assertTrue(_wait_for(lambda: p.poll() is not None, 10))

    def test_runner_timeout_kills_the_command_with_124(self):
        self.session()
        st = self.put_state(command=[sys.executable, "-c", "import time; time.sleep(60)"], timeout_s=1)
        self.assertEqual(self.bg.run("E10", st["id"]), 0)
        self.assertEqual((self.state()["status"], self.state()["exit_code"]), ("DONE", 124))

    def test_other_turns_job_and_finished_paid_stage_are_left_alone(self):
        s = self.session(log="/logs/turn-2.log")
        self.put_state(status="DONE", exit_code=0)   # started in turn-1
        self.assertIsNone(self.bg.background_job_step("E10", s))
        s = self.session()
        self.put_state(status="DONE", exit_code=0, paid_stage=True,
                       command=["./lines/nalu/runtime/tools/paid_stage.sh", "E10", "S6", "S6"])
        self.assertIsNone(self.bg.background_job_step("E10", s))   # the paid-run record decides, free
        self.assertTrue(self.state().get("consumed"))
        self.assertTrue(self.bg.is_paid_stage(["./lines/nalu/runtime/tools/paid_stage.sh", "E10", "S6", "S6"]))

    # ------------------------------------------------------------------ the tick and the producer prompt
    def run_waiting_remote(self, ep="E10"):
        p = {"base_url": "https://relay.example/v1", "api_key": "sk-test-1234", "model": "gpt-6.1-sol"}
        (self.runtime / "credentials/llm_provider.json").write_text(json.dumps(p))
        os.environ["FAKE_REPLY"] = f'等后台\nNALU_STATUS: {{"episode":"{ep}","state":"WAITING_REMOTE"}}'
        out = self.cp.start(ep)
        self.assertEqual(out["status"], "STARTED")
        try:
            os.waitpid(out["pid"], 0)
        except ChildProcessError:
            pass
        return self.cp.read_json(self.cp.run_dir(ep) / "session.json")

    def test_tick_waits_on_the_job_then_resumes_with_its_result(self):
        session = self.run_waiting_remote()
        p = self.sleeper()
        self.put_state(pid=p.pid, producer_log=session["log"])
        t = self.cp.tick()
        self.assertEqual(t["reason"], "REMOTE_WAIT_BACKGROUND_JOB")
        self.assertEqual(t["action"], "NONE")
        p.kill()
        p.wait()
        Path(self.state()["output"]).write_text("--- start\nOPUS_REVISE_DONE files=4\n")
        self.put_state(pid=p.pid, producer_log=session["log"], status="DONE", exit_code=0)
        sent = []
        saved = self.cp.resume
        self.cp.resume = lambda ep, msg, **kw: sent.append(msg) or {"status": "STARTED"}
        try:
            t = self.cp.tick()
        finally:
            self.cp.resume = saved
        self.assertIn("resume_after_background_job:0:STARTED", t["did"])
        self.assertEqual(len(sent), 1)
        self.assertIn("OPUS_REVISE_DONE files=4", sent[0])

    def test_producer_is_told_to_hand_off_long_commands_and_wait_once(self):
        adapter = self.cp.codex_adapter()
        self.assertIn("bg_job.py start --episode", adapter)
        self.assertIn("write_stdin", adapter)
        args = self.cp.context_config_args()
        self.assertIn(f"background_terminal_max_timeout={self.cp.BACKGROUND_WAIT_MAX_MS}", args)
        self.assertGreaterEqual(self.cp.BACKGROUND_WAIT_MAX_MS, 30 * 60 * 1000)


if __name__ == "__main__":
    unittest.main()
