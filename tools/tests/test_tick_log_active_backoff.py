"""焚骨宴 E07 on .11 (2026-12-07 22:14-22:16 and 00:00-00:01 UTC): Codex ended its turn WAITING_REMOTE because
``paid_stage.sh --status`` said END_TURN_WAIT_FOR_TICK (a pipeline log written < 120 s ago), and the tick -- with no
paid-run record since the turn began -- resumed it with "继续" at once.  Five wake-ups 20 s apart, twice, none doing
work.  The tick now backs off for the same window the status uses.  Offline."""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for _p in (ROOT / "lines" / "nalu" / "runtime" / "tools", ROOT / "tools", ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import paid_run_status as prs  # noqa: E402


def _log(tmp_path: Path, ep: str, age_s: float) -> Path:
    d = tmp_path / "runtime" / "pipeline_logs" / ep
    d.mkdir(parents=True, exist_ok=True)
    p = d / "run_20261207T221400Z_1_abc.log"
    p.write_text("[2026-12-07T22:14:00Z] S6 REVIEW_REQUIRED\n", encoding="utf-8")
    t = time.time() - age_s
    os.utime(p, (t, t))
    return p


def test_fresh_pipeline_log_backs_off_like_status(tmp_path):
    _log(tmp_path, "E07", 20)
    assert prs.status_lines(tmp_path, "E07")[-1].startswith(prs.NEXT_WAIT)
    dec = prs.tick_decision(tmp_path, "E07", since=time.time() - 60, reruns_done=0)
    assert dec["action"] == "BACKOFF" and dec["reason"] == "PIPELINE_LOG_ACTIVE"
    assert 0 < dec["due_in_s"] <= prs.LOG_ACTIVE_S


def test_stale_log_wakes_codex_as_before(tmp_path):
    _log(tmp_path, "E07", prs.LOG_ACTIVE_S + 30)
    assert prs.tick_decision(tmp_path, "E07", since=time.time() - 600, reruns_done=0)["action"] == "NO_RECORD"
    assert prs.tick_decision(tmp_path, "E08", since=None, reruns_done=0)["action"] == "NO_RECORD"
