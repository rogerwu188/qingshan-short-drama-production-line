"""Codex producer-thread context slimming (owner 2026-12-07, context study option c + additions):

1. fresh-thread threshold 150K; 2. no AGENTS.md auto-load; 3. hand-off threads after S2 PASS leave the writing
sections out; 4. tool outputs capped in history (+ cap.sh); 5. a fresh thread after an engine / contract change;
6. the work note rides along in the hand-off; 7. D0: the heartbeat hands pure review stops to the reviewer sub-thread
(and the final review to its reviewer) without waking Codex; per-wake-up context accounting in llm_spend.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "skills" / "nalu-claude-code" / "scripts"
TOOLS = ROOT / "lines" / "nalu" / "runtime" / "tools"
for _p in (SCRIPTS, TOOLS, ROOT / "tools", ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import llm_spend  # noqa: E402

FAKE_CODEX = r"""#!/bin/sh
[ "$1" = "--version" ] && { echo "codex-cli 0.0-test"; exit 0; }
out=""; prev=""
for a in "$@"; do [ "$prev" = "-o" ] && out="$a"; prev="$a"; done
printf '%s\n' "$@" > "$FAKE_ARGV_FILE"
cat >/dev/null 2>&1 || true
echo '{"type":"thread.started","thread_id":"th-1"}'
echo '{"type":"turn.completed","usage":{"input_tokens":10,"output_tokens":5}}'
[ -n "$out" ] && printf '%s' "${FAKE_REPLY:-OK}" > "$out"
exit 0
"""

CONTRACT = ("# 合同\n## 0.1 省 token\n- 规则\n## 1. 绝对规则\n- 不写假 PASS\n"
            "## 2.0 编剧：叙事正典\n写作细则甲 WRITING_ONLY_MARKER\n## 2. 四层剧本\n写作细则乙\n"
            "## 3. 付费\n- 付费规则 PAID_MARKER\n## 4. S3→S7\n审核通用做法\n## 5. 质量\n- 默认接受\n")


class ContextSlimTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.home, self.runtime, self.engine = root / "home", root / "runtime", root / "engine"
        bindir = root / "bin"
        for d in (self.home, self.runtime / "credentials", self.engine / "skills/nalu-claude-code", bindir):
            d.mkdir(parents=True)
        self.contract = self.engine / "skills/nalu-claude-code/CLAUDE_CODE_PRODUCTION.md"
        self.contract.write_text(CONTRACT, encoding="utf-8")
        (bindir / "codex").write_text(FAKE_CODEX)
        (bindir / "codex").chmod(0o755)
        self.argv_file = root / "argv.txt"
        self.saved = dict(os.environ)
        os.environ.update(HOME=str(self.home), NALU_RUNTIME_ROOT=str(self.runtime), NALU_ENGINE_ROOT=str(self.engine),
                          PATH=f"{bindir}:{os.environ['PATH']}", FAKE_ARGV_FILE=str(self.argv_file),
                          CODEX_HOME=str(self.home / ".codex"), NALU_LLM_SPEND="off")
        os.environ.pop("NALU_CODEX_FRESH_THREAD_TOKENS", None)
        os.environ.pop("NALU_CODEX_TOOL_OUTPUT_TOKENS", None)
        (self.runtime / "credentials/llm_provider.json").write_text(json.dumps(
            {"base_url": "https://relay.example/v1", "api_key": "sk-test-1234", "model": "gpt-6.1-sol"}))
        import codex_production
        self.cp = codex_production

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.saved)
        self.tmp.cleanup()

    def _patch(self, obj, name, fn):
        saved = getattr(obj, name)
        setattr(obj, name, fn)
        self.addCleanup(setattr, obj, name, saved)

    @staticmethod
    def reap(pid):
        deadline = time.time() + 20
        while time.time() < deadline:
            try:
                done, _ = os.waitpid(pid, os.WNOHANG)
            except ChildProcessError:
                return
            if done:
                return
            time.sleep(0.05)

    def run_episode(self, reply, ep="E08", brief=""):
        os.environ["FAKE_REPLY"] = reply
        out = self.cp.start(ep, brief)
        self.assertEqual(out["status"], "STARTED", out)
        self.reap(out["pid"])
        return out

    def set_stages(self, ep, stages):
        path = self.runtime / "runtime/pipeline_state" / f"{ep}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"stages": stages}, ensure_ascii=False))

    def rollout(self, thread_id, rows):
        d = self.home / ".codex/sessions/2026/12/07"
        d.mkdir(parents=True, exist_ok=True)
        total = 0
        lines = []
        for ts, inp, cached, out in rows:
            total += inp
            info = {"total_token_usage": {"input_tokens": total},
                    "last_token_usage": {"input_tokens": inp, "cached_input_tokens": cached, "output_tokens": out}}
            lines.append({"timestamp": ts, "type": "event_msg", "payload": {"type": "token_count", "info": info}})
            lines.append({"timestamp": ts, "type": "event_msg", "payload": {"type": "token_count", "info": info}})
        (d / f"rollout-2026-12-07T00-00-00-{thread_id}.jsonl").write_text(
            "\n".join(json.dumps(r) for r in lines) + "\n")

    def git_engine(self):
        def git(*a):
            subprocess.run(["git", "-C", str(self.engine), *a], check=True, capture_output=True)
        git("init", "-q")
        git("-c", "user.email=t@t", "-c", "user.name=t", "add", "-A")
        git("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "one")
        return git

    # ---------------------------------------------------------------- 1, 2, 4: threshold, AGENTS.md, output cap
    def test_threshold_default_is_150k(self):
        self.assertEqual(self.cp.fresh_thread_threshold(), 150_000)

    def test_producer_thread_skips_agents_md_and_caps_tool_outputs(self):
        self.run_episode('x\nNALU_STATUS: {"episode":"E08","state":"WAITING_REMOTE"}')
        argv = self.argv_file.read_text().split("\n")
        self.assertIn("project_doc_max_bytes=0", argv)
        self.assertIn("tool_output_token_limit=3000", argv)
        prompt = sorted(self.cp.run_dir("E08").glob("run_*.prompt.md"))[-1].read_text(encoding="utf-8")
        self.assertIn("3000 token", prompt)
        self.assertIn("cap.sh", prompt)
        self.assertIn("IDENTITY_REFERENCE_POSE_AND_ACCEPTANCE", prompt)   # the AGENTS.md rule moved into the adapter
        os.environ["NALU_CODEX_TOOL_OUTPUT_TOKENS"] = "0"
        self.assertEqual(self.cp.context_config_args(), ["-c", "project_doc_max_bytes=0", "-c",
                                                         "background_terminal_max_timeout=1800000"])

    def test_cap_sh_keeps_long_output_on_disk(self):
        env = {**os.environ, "TMPDIR": self.tmp.name}
        out = subprocess.run(["bash", str(SCRIPTS / "cap.sh"), "seq", "1", "5000"], capture_output=True, text=True,
                             env=env)
        self.assertEqual(out.returncode, 0)
        self.assertIn("完整输出：", out.stdout)
        self.assertLess(len(out.stdout), 3000)
        saved = Path(out.stdout.split("完整输出：", 1)[1].split(" ", 1)[0])
        self.assertEqual(saved.read_text().count("\n"), 5000)
        short = subprocess.run(["bash", str(SCRIPTS / "cap.sh"), "echo", "hi"], capture_output=True, text=True, env=env)
        self.assertEqual(short.stdout, "hi\n")
        self.assertEqual(subprocess.run(["bash", str(SCRIPTS / "cap.sh"), "false"], env=env).returncode, 1)

    # ---------------------------------------------------------------- 3: slim hand-off after S2
    def test_slim_contract_drops_only_the_writing_sections(self):
        slim = self.cp.slim_contract_text(CONTRACT)
        self.assertNotIn("WRITING_ONLY_MARKER", slim)
        self.assertNotIn("写作细则乙", slim)
        for keep in ("## 1. 绝对规则", "PAID_MARKER", "## 4. S3→S7", "## 5. 质量", str(self.contract)):
            self.assertIn(keep, slim)
        self.assertEqual(self.cp.slim_contract_text("no sections"), "no sections")

    def test_handoff_thread_is_slim_only_after_s2_pass(self):
        self.run_episode('x\nNALU_STATUS: {"episode":"E09","state":"WAITING_REMOTE"}', "E09")
        self.rollout("th-1", [("2026-12-07T00:00:00Z", 160_000, 150_000, 100)])
        self.set_stages("E09", {"S1": {"status": "PASS"}, "S2": {"status": "BLOCKED"}})
        out = self.cp.resume("E09", "继续")
        self.reap(out["pid"])
        prompt = Path(out["log"]).with_suffix(".prompt.md").read_text(encoding="utf-8")
        self.assertIn("WRITING_ONLY_MARKER", prompt)
        self.assertFalse(out["fresh_thread"]["slim_prompt"])
        self.set_stages("E09", {"S1": {"status": "PASS"}, "S2": {"status": "PASS"}, "S6": {"status": "BLOCKED"}})
        out = self.cp.resume("E09", "继续")
        self.reap(out["pid"])
        prompt = Path(out["log"]).with_suffix(".prompt.md").read_text(encoding="utf-8")
        self.assertNotIn("WRITING_ONLY_MARKER", prompt)
        self.assertIn("PAID_MARKER", prompt)
        self.assertTrue(out["fresh_thread"]["slim_prompt"])
        session = self.cp.read_json(self.cp.run_dir("E09") / "session.json")
        self.assertEqual(session["fresh_threads"][-1]["reason"], "CONTEXT_THRESHOLD")
        self.assertTrue(session["fresh_threads"][-1]["slim_prompt"])

    # ---------------------------------------------------------------- 5: engine / contract change
    def test_engine_or_contract_change_opens_a_fresh_thread(self):
        git = self.git_engine()
        self.run_episode('x\nNALU_STATUS: {"episode":"E10","state":"WAITING_REMOTE"}', "E10")
        self.rollout("th-1", [("2026-12-07T00:00:00Z", 90_000, 80_000, 100)])
        out = self.cp.resume("E10", "继续")                                # nothing changed, small: in place
        self.reap(out["pid"])
        self.assertEqual(out["resumed_from"], "th-1")
        (self.engine / "new.txt").write_text("x")
        git("-c", "user.email=t@t", "-c", "user.name=t", "add", "-A")
        git("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "two")   # the pin moved
        out = self.cp.resume("E10", "继续")
        self.reap(out["pid"])
        self.assertIsNone(out["resumed_from"])
        self.assertEqual(out["fresh_thread"]["reason"], "ENGINE_CHANGED")
        prompt = Path(out["log"]).with_suffix(".prompt.md").read_text(encoding="utf-8")
        self.assertIn("引擎已更新", prompt)
        out = self.cp.resume("E10", "继续")                                # the new thread is current again
        self.reap(out["pid"])
        self.assertEqual(out["resumed_from"], "th-1")
        session = self.cp.read_json(self.cp.run_dir("E10") / "session.json")
        session["thread_contract_sha"] = "0" * 64                           # the contract changed under the thread
        self.cp.write_json(self.cp.run_dir("E10") / "session.json", session)
        out = self.cp.resume("E10", "继续")
        self.reap(out["pid"])
        self.assertEqual(out["fresh_thread"]["reason"], "CONTRACT_CHANGED")

    def test_thread_started_before_the_fingerprint_counts_as_changed(self):
        self.git_engine()
        session = {"thread_engine_sha": None}
        self.assertEqual(self.cp.thread_change_decision(session)["reason"], "ENGINE_CHANGED")

    # ---------------------------------------------------------------- 6: work note
    def test_work_note_rides_in_the_handoff_and_is_trimmed(self):
        self.run_episode('x\nNALU_STATUS: {"episode":"E11","state":"WAITING_REMOTE"}', "E11")
        prompt = sorted(self.cp.run_dir("E11").glob("run_*.prompt.md"))[-1].read_text(encoding="utf-8")
        self.assertIn(str(self.cp.work_note_path("E11")), prompt)
        old = "".join(f"- 2026-12-07T0{i % 10}:00Z S6：旧条目 {i} " + "x" * 200 + "\n" for i in range(60))
        self.cp.work_note_path("E11").write_text(old + "- 2026-12-07T19:00Z S6：已查 q2_auto_redo.py:183，VU-010 油腻\n",
                                                 encoding="utf-8")
        self.rollout("th-1", [("2026-12-07T00:00:00Z", 200_000, 190_000, 100)])
        out = self.cp.resume("E11", "继续")
        self.reap(out["pid"])
        prompt = Path(out["log"]).with_suffix(".prompt.md").read_text(encoding="utf-8")
        self.assertIn("q2_auto_redo.py:183", prompt)
        self.assertNotIn("旧条目 0 ", prompt)
        self.assertLessEqual(len(self.cp.work_note_path("E11").read_bytes()), self.cp.WORK_NOTE_KEEP_MAX)

    # ---------------------------------------------------------------- accounting
    def test_wakeup_rows_and_llm_spend_context_profile(self):
        self.rollout("th-9", [("2020-01-01T00:00:00Z", 999_999, 0, 1),       # before this turn: not counted
                              ("2099-01-01T00:00:00Z", 100_000, 92_000, 300),
                              ("2099-01-01T00:00:05Z", 120_000, 110_000, 200)])
        row = self.cp.record_wakeup("E12", "run_x.jsonl", "th-9", time.time())
        self.assertEqual((row["requests"], row["context_avg"], row["context_max"]), (2, 110_000, 120_000))
        self.assertEqual(row["tokens"], {"input_tokens": 220_000, "cached_input_tokens": 202_000, "output_tokens": 500})
        self.assertAlmostEqual(row["credits"], llm_spend.codex_credits(row["tokens"]))
        self.cp.log_heartbeat_handled("E12", "REVIEW_HANDOFF", requests=2)
        self.cp.log_heartbeat_handled("E12", "REVIEW_HANDOFF", requests=1)
        ctx = llm_spend.codex_context("E12", self.runtime)
        self.assertEqual((ctx["wakeups"], ctx["requests"], ctx["context_avg"], ctx["heartbeat_handled"]),
                         (1, 2, 110_000, 2))
        self.assertEqual(ctx["heartbeat_handled_by_kind"], {"REVIEW_HANDOFF": 2})
        self.assertIn("codex_context", llm_spend.episode_llm_spend("E12", self.runtime, use_rollouts=False))

    # ---------------------------------------------------------------- 7: D0 review hand-off by the heartbeat
    def _review_stop(self, ep="E13", kind="post_gen_plot", blockers=None, extra_steps=(), media_missing=0):
        import paid_run_status as prs  # noqa: PLC0415
        self.run_episode(f'交\nNALU_STATUS: {{"episode":"{ep}","state":"WAITING_REMOTE","stage":"S6"}}', ep)
        req = self.runtime / "runtime/reviews" / ep / f"{ep}-{kind}-20261207T063239Z_request.json"
        req.parent.mkdir(parents=True, exist_ok=True)
        req.write_text(json.dumps({"kind": kind, "items": [1]}))
        import hashlib  # noqa: PLC0415
        sha = hashlib.sha256(req.read_bytes()).hexdigest()
        payload = {"status": "REVIEW_REQUIRED", "request": str(req), "request_sha256": sha, "kind": kind,
                   "episode": ep, "items": 10, "media_missing": media_missing}
        steps = [{"name": "S6.qa_review_request", "stdout_tail": json.dumps(payload) + "\n"}, *extra_steps]
        self.set_stages(ep, {"S6": {"status": "REVIEW_REQUIRED", "steps": steps,
                                    "blockers": blockers or [f"S6.qa:REVIEW_REQUIRED:{kind}"]}})
        prs.record(self.runtime, ep, "S6", "S8", 4, "/x.log", time.time() - 2)
        return req

    def _hooks(self):
        import review_subthread as rs  # noqa: PLC0415
        started, resumed = [], []
        self._patch(self.cp, "resume", lambda ep, msg: resumed.append(msg) or {"status": "STARTED"})
        self._patch(rs, "start", lambda ep, reqs, rerun: started.append((ep, [str(r) for r in reqs], rerun))
                    or {"status": "STARTED", "pid": 4242})
        return started, resumed

    def test_pure_review_stop_is_handed_to_the_sub_thread_without_codex(self):
        req = self._review_stop()
        started, resumed = self._hooks()
        t = self.cp.tick(system=True)
        self.assertEqual(t["reason"], "REMOTE_WAIT_REVIEW_HANDOFF", t)
        self.assertEqual(started, [("E13", [str(req)], ["S6", "S8"])])
        self.assertEqual(resumed, [])
        handled = (self.cp.run_dir("E13") / "heartbeat_handled.jsonl").read_text()
        self.assertIn("REVIEW_HANDOFF", handled)
        # the same requests come back in this producer turn (no sub-thread state recorded by the stub): Codex looks
        self.cp.tick(system=True)
        self.assertEqual(len(started), 1)
        self.assertEqual(len(resumed), 1)

    def test_review_stops_that_need_the_producer_still_wake_it(self):
        self._review_stop(ep="E14", blockers=["S6.qa:REVIEW_REQUIRED:post_gen_plot",
                                              "S6.prompt_finalization:REVIEW_REQUIRED:1_units"])
        started, resumed = self._hooks()
        self.cp.tick(system=True)
        self.assertEqual((len(started), len(resumed)), (0, 1))
        self._review_stop(ep="E15", media_missing=2)
        self.cp.tick(system=True)
        self.assertEqual((len(started), len(resumed)), (0, 2))
        req = self._review_stop(ep="E16")                                   # already answered: not a hand-off
        import hashlib  # noqa: PLC0415
        req.with_name(req.name.replace("_request.json", "_submitted.json")).write_text(
            json.dumps({"request_sha256": hashlib.sha256(req.read_bytes()).hexdigest()}))
        self.cp.tick(system=True)
        self.assertEqual((len(started), len(resumed)), (0, 3))

    def test_final_review_stop_launches_the_reviewer_then_resumes_codex(self):
        import paid_run_status as prs  # noqa: PLC0415
        self.run_episode('等\nNALU_STATUS: {"episode":"E17","state":"WAITING_REMOTE","stage":"S7"}', "E17")
        self.set_stages("E17", {"S6": {"status": "PASS"}, "S7": {"status": "REVIEW_REQUIRED", "blockers": ["FINAL_AUDIENCE_REVIEW_REQUIRED"]}})
        prs.record(self.runtime, "E17", "S6", "S8", 4, "/x.log", time.time() - 2)
        _, resumed = self._hooks()
        steps = iter([{"status": "STARTED", "attempt": 1}, {"status": "RUNNING"}, {"status": "RESUME_PRODUCER"}])
        self._patch(self.cp, "final_review_step", lambda ep: next(steps))
        self.assertEqual(self.cp.tick(system=True)["reason"], "REMOTE_WAIT_FINAL_REVIEW_STARTED")
        self.assertEqual(self.cp.tick(system=True)["reason"], "REMOTE_WAIT_FINAL_REVIEW_RUNNING")
        self.assertEqual(resumed, [])
        self.cp.tick(system=True)
        self.assertEqual(resumed, [self.cp.FINAL_REVIEW_RESUME_MESSAGE])


if __name__ == "__main__":
    unittest.main()
