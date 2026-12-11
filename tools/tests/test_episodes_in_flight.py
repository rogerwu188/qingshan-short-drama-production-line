from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "skills" / "nalu-claude-code" / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import claude_production as cp  # noqa: E402

DEAD_PID = 2 ** 22 + 12345


def _session(runtime: Path, episode: str, state: str | None, pid: int | None = DEAD_PID) -> None:
    d = runtime / "claude_code" / episode
    d.mkdir(parents=True)
    log = d / "run.jsonl"
    if state is not None:
        text = "NALU_STATUS: " + json.dumps({"state": state})
        log.write_text(json.dumps({"type": "result", "result": text}) + "\n", encoding="utf-8")
    (d / "session.json").write_text(json.dumps({"episode": episode, "pid": pid, "log": str(log)}), encoding="utf-8")


class EpisodesInFlightTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.runtime = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_parse_log_reads_the_fixture_status(self):
        _session(self.runtime, "E01", "WAITING_REMOTE")
        info = cp.parse_log(self.runtime / "claude_code" / "E01" / "run.jsonl")
        self.assertEqual((info.get("nalu_status") or {}).get("state"), "WAITING_REMOTE")

    def test_older_episode_with_stale_waiting_status_never_defers(self):
        # 焚骨宴 …0301 2026-12-11: E06 log ended WAITING_REMOTE, E09 finished the series -> update deferred forever
        _session(self.runtime, "E06", "WAITING_REMOTE")
        _session(self.runtime, "E09", "FINAL_CUT_READY")
        self.assertEqual(cp.episodes_in_flight(self.runtime), [])

    def test_newest_episode_with_working_status_still_defers(self):
        _session(self.runtime, "E06", "FINAL_CUT_READY")
        _session(self.runtime, "E09", "WAITING_REMOTE")
        self.assertEqual(cp.episodes_in_flight(self.runtime), ["E09:WAITING_REMOTE"])

    def test_newest_is_numeric_not_lexical(self):
        _session(self.runtime, "E09", "WAITING_REMOTE")
        _session(self.runtime, "E100", "FINAL_CUT_READY")
        self.assertEqual(cp.episodes_in_flight(self.runtime), [])

    def test_idle_states_and_no_status_do_not_defer(self):
        _session(self.runtime, "E01", "BLOCKED")
        _session(self.runtime, "E02", None)
        self.assertEqual(cp.episodes_in_flight(self.runtime), [])

    def test_a_live_executor_defers_even_on_an_older_episode(self):
        proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        try:
            _session(self.runtime, "E03", "FINAL_CUT_READY", pid=proc.pid)
            _session(self.runtime, "E04", "FINAL_CUT_READY")
            self.assertEqual(cp.episodes_in_flight(self.runtime), ["E03:RUNNING"])
        finally:
            proc.kill()
            proc.wait()

    def test_no_sessions(self):
        self.assertEqual(cp.episodes_in_flight(self.runtime), [])


if __name__ == "__main__":
    unittest.main()
