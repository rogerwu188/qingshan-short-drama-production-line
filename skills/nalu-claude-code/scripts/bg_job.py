#!/usr/bin/env python3
"""A long engine command run detached, with the producer's Codex turn ended instead of polled (CODEX_IDLE_WAIT_V1).

焚骨宴 E10 (2026-12-12, cost study §4.2): 166 of the Codex thread's 628 requests (22.65 cr, 20 % of Codex) were empty
polls -- ``write_stdin`` with no input or a ``wait`` on a cell -- while a foreground command ran for minutes (the Opus
revise round, ``llm_translate.py``).  Codex's shell tool yields after ~10 s and every poll re-sends the whole context.
Now a command that runs longer than about a minute is started here and the producer ends its turn:

  bg_job.py start --episode E10 [--timeout-s 10800] -- <command> [args ...]
      starts ONE detached runner for the command (the producer's cwd and environment) and returns at once with
      ``"status": "STARTED"`` and ``NEXT: END_TURN_WAIT_FOR_TICK (BACKGROUND_JOB)``; the producer then reports
      WAITING_REMOTE and ends the turn.  A job already running for the episode is not started twice (ALREADY_RUNNING).
  bg_job.py status --episode E10

The runner writes the exit code (124 after ``--timeout-s``) and starts one follow-up system tick when the command ends.
The tick (codex_production.background_job_step) stays quiet while the runner lives and resumes the producer with the
exit code and the output tail as soon as the command ended -- or with BACKGROUND_JOB_RUNNER_GONE when the runner died
without an exit code, or BACKGROUND_JOB_OVERDUE (runner killed) past its timeout: a line never stalls on a job.
A ``paid_stage.sh`` job is left to the paid-run follow-up once it ends (its record decides, free, as before).
"""
from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import codex_production as cp  # noqa: E402

DIRNAME = "bg_jobs"
DEFAULT_TIMEOUT_S = 3 * 3600
MAX_TIMEOUT_S = 8 * 3600
OVERDUE_GRACE_S = 10 * 60      # the tick kills a runner this long past its own timeout (it should have ended itself)
TAIL_LINES = 30
NEXT_LINE = "NEXT: END_TURN_WAIT_FOR_TICK (BACKGROUND_JOB)"


def state_dir(episode: str) -> Path:
    d = cp.run_dir(episode) / DIRNAME
    d.mkdir(parents=True, exist_ok=True)
    return d


def state_path(episode: str) -> Path:
    return state_dir(episode) / "state.json"


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _alive(pid: Any) -> bool:
    return cp.alive(pid if isinstance(pid, int) else None)


def is_paid_stage(argv: list[str]) -> bool:
    return any(Path(str(a)).name == "paid_stage.sh" for a in argv[:3])


def start(episode: str, argv: list[str], timeout_s: int = DEFAULT_TIMEOUT_S) -> dict[str, Any]:
    episode = episode.upper()
    if not argv:
        return {"status": "REFUSED", "reason": "NO_COMMAND"}
    st = cp.read_json(state_path(episode))
    if st.get("status") == "RUNNING" and _alive(st.get("pid")):
        return {"status": "ALREADY_RUNNING", "pid": st.get("pid"), "command": st.get("command"),
                "output": st.get("output"), "next": NEXT_LINE}
    if st:   # keep a short history of earlier jobs
        with open(state_dir(episode) / "history.jsonl", "a", encoding="utf-8") as fh:
            fh.write(json.dumps(st, ensure_ascii=False) + "\n")
    jid = f"{episode}-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}"
    out = state_dir(episode) / f"{jid}.out"
    state = {"schema": "nalu.bg_job.v1", "id": jid, "episode": episode, "status": "RUNNING",
             "command": [str(a) for a in argv], "cwd": os.getcwd(), "output": str(out),
             "timeout_s": max(60, min(int(timeout_s), MAX_TIMEOUT_S)), "started_at": _now(),
             "started_epoch": time.time(), "paid_stage": is_paid_stage(argv),
             "producer_log": cp.read_json(cp.run_dir(episode) / "session.json").get("log")}
    cp.write_json(state_path(episode), state)
    proc = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "_run", "--episode", episode, "--id", jid],
                            cwd=state["cwd"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, start_new_session=True)
    state["pid"] = proc.pid
    cp.write_json(state_path(episode), state)
    return {"status": "STARTED", "id": jid, "pid": proc.pid, "output": str(out), "timeout_s": state["timeout_s"],
            "next": NEXT_LINE + " -- report NALU_STATUS WAITING_REMOTE now and end the turn; the system tick "
                                "resumes you with the exit code and the output tail when the command ends"}


def _kill_group(pid: int) -> None:
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(pid, sig)
        except OSError:
            return
        time.sleep(3)


def run(episode: str, jid: str) -> int:
    st = cp.read_json(state_path(episode))
    if st.get("id") != jid:
        return 2
    rc: int | str
    with open(st["output"], "a", encoding="utf-8") as fh:
        fh.write(f"--- {_now()} bg_job {jid}: {' '.join(st['command'])}\n")
        fh.flush()
        try:
            child = subprocess.Popen(st["command"], cwd=st.get("cwd") or None, stdin=subprocess.DEVNULL, stdout=fh,
                                     stderr=subprocess.STDOUT, start_new_session=True)
        except OSError as exc:
            fh.write(f"bg_job: cannot start: {type(exc).__name__}: {exc}\n")
            rc = "START_FAILED"
        else:
            cur = cp.read_json(state_path(episode))
            if cur.get("id") == jid:
                cur["child_pid"] = child.pid
                cp.write_json(state_path(episode), cur)
            try:
                rc = child.wait(timeout=float(st.get("timeout_s") or DEFAULT_TIMEOUT_S))
            except subprocess.TimeoutExpired:
                _kill_group(child.pid)
                child.wait()
                rc = 124
                fh.write(f"bg_job: killed after {st.get('timeout_s')} s (timeout)\n")
        fh.write(f"--- {_now()} bg_job {jid} exit={rc}\n")
    st = cp.read_json(state_path(episode))
    if st.get("id") == jid:
        st.update(status="DONE", exit_code=rc, finished_at=_now())
        cp.write_json(state_path(episode), st)
    cp.spawn_follow_up_tick()
    return 0


def tail(path: str, n: int = TAIL_LINES) -> list[str]:
    try:
        lines = Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    return [ln[:300] for ln in lines if ln.strip() and not ln.startswith("--- ")][-n:]


def summary_message(st: dict[str, Any]) -> str:
    cmd = " ".join(st.get("command") or [])
    rc = st.get("exit_code")
    head = {"RUNNER_GONE": "后台命令的运行进程意外消失、没有写下退出码（BACKGROUND_JOB_RUNNER_GONE）",
            "OVERDUE": "后台命令超过时限仍未结束，心跳已把它停掉（BACKGROUND_JOB_OVERDUE）",
            124: "后台命令超时被停掉（退出码 124）"}.get(rc, f"后台命令已结束，退出码 {rc}")
    lines = [f"系统心跳在你结束上一轮后等到了你交给 bg_job.py 的命令（没有经过你）：{head}。",
             f"命令：`{cmd[:600]}`", f"完整输出：{st.get('output')}（只用 `tail -n 40` 或 `rg` 取需要的行）。"]
    out = tail(str(st.get("output") or ""))
    if out:
        lines.append("输出末尾：\n" + "\n".join(out))
    lines.append("按这条命令自己的退出码约定继续（例如退出码 11 = 仍在跑：原样再交给 bg_job.py 跑一次，它会接上同一个后台进程、"
                 "不重复付费）；进程消失/超时就原样再起一次，同样的失败第二次出现再按合同处理。")
    return "\n".join(lines)


def background_job_step(ep: str, session: dict[str, Any]) -> dict[str, Any] | None:
    """The tick's WAITING_REMOTE step for a bg_job.py command: RUNNING (stay quiet), RESUME (``message`` for the
    producer), or None (no unconsumed job of this producer turn, or a finished paid_stage.sh job: the paid-run
    follow-up decides from its record)."""
    path = state_path(ep)
    st = cp.read_json(path)
    if not st or st.get("consumed") or st.get("producer_log") != session.get("log"):
        return None
    if st.get("status") == "RUNNING":
        runner = st.get("pid") if isinstance(st.get("pid"), int) else None
        child = st.get("child_pid") if isinstance(st.get("child_pid"), int) else None
        live = [p for p in (runner, child) if _alive(p)]
        if live:   # the runner, or (runner lost) the command itself, is still working
            limit = float(st.get("timeout_s") or DEFAULT_TIMEOUT_S) + OVERDUE_GRACE_S
            if time.time() - float(st.get("started_epoch") or time.time()) < limit:
                return {"action": "RUNNING", "pid": live[0], "id": st.get("id")}
            for p in live:
                _kill_group(p)
            st.update(status="DONE", exit_code="OVERDUE", finished_at=_now())
        else:
            st = cp.read_json(path)   # the runner may have written DONE between the two reads
            if st.get("status") == "RUNNING":
                st.update(status="DONE", exit_code="RUNNER_GONE", finished_at=_now())
    st["consumed"] = _now()
    cp.write_json(path, st)
    if st.get("paid_stage") and isinstance(st.get("exit_code"), int):
        return None
    return {"action": "RESUME", "id": st.get("id"), "exit_code": st.get("exit_code"), "message": summary_message(st)}


def main(argv: list[str] | None = None) -> int:
    raw = list(sys.argv[1:] if argv is None else argv)
    cmd: list[str] = []
    if "--" in raw:
        i = raw.index("--")
        raw, cmd = raw[:i], raw[i + 1:]
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("start", help="bg_job.py start --episode EP [--timeout-s N] -- <command ...>")
    s.add_argument("--episode", required=True)
    s.add_argument("--timeout-s", type=int, default=DEFAULT_TIMEOUT_S)
    r = sub.add_parser("_run")
    r.add_argument("--episode", required=True)
    r.add_argument("--id", required=True)
    t = sub.add_parser("status")
    t.add_argument("--episode", required=True)
    a = ap.parse_args(raw)
    if a.cmd == "start":
        out = start(a.episode, cmd, a.timeout_s)
        print(json.dumps(out, ensure_ascii=False))
        if out["status"] in ("STARTED", "ALREADY_RUNNING"):
            print(NEXT_LINE)
            return 0
        return 2
    if a.cmd == "_run":
        return run(a.episode.upper(), a.id)
    st = cp.read_json(state_path(a.episode.upper()))
    print(json.dumps({k: st.get(k) for k in ("id", "status", "pid", "command", "exit_code", "started_at",
                                             "finished_at", "output")}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
