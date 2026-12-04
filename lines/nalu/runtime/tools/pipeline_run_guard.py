#!/usr/bin/env python3
"""pipeline_run_guard.py -- a ``nalu_pipeline.py run`` survives the producer's turn, and two runs of the same
episode stages never overlap.

Cluster 2 …0301 焚骨宴 E01 (2026-12-04): Codex started ``nalu_pipeline.py run --episode E01 --from S7 --until S8``
straight from its exec tool (not through paid_stage.sh, which already self-detaches), polled it for 16 minutes,
then ended its turn with WAITING_REMOTE.  ``codex exec`` exits at turn end and kills the process group of every
command still running -- the pipeline, build_burnin_subtitles.py and its ffmpeg died together at 16:13:11Z (memprof:
codex, pipeline and ffmpeg gone in the same 5 s sample, slice oom_kill 0), leaving a moov-less
``E01_picture_native_subbed.mp4`` and S7 NOT_RUN.  Low-memory mode (#421/#424) made S7 long enough (~16 min to the
subtitle burn) that the producer gave up waiting inside one turn.

So ``run`` now does what paid_stage.sh does (device …1485, 2026-11-19):

* ``detach_and_relay`` -- the run re-launches itself in its own session (``start_new_session``), output to a file;
  the caller relays that file to its own stdout, waits and returns the run's exit code.  If the caller is killed
  (turn end, exec timeout, resume) the run carries on.
* ``register`` -- every live run records ``{pid, from, until}`` under ``runtime/pipeline_runs/<EP>/active/``; a second
  run whose stage range overlaps a live one is refused (exit 4) with ``NEXT: END_TURN_WAIT_FOR_TICK`` instead of
  starting a parallel S7.  paid_run_status.py reports live runs as in flight, so the system tick stays quiet until
  the run ends and then resumes the producer.

``NALU_PIPELINE_NO_DETACH=1`` (or ``NALU_PAID_STAGE_DETACHED=1`` -- paid_stage.sh already detached) runs in-process as
before.  No gate, no new BLOCK: a refused overlap is a wait, never a stop.
"""
from __future__ import annotations

import atexit
import fcntl
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

STAGES = ("S1", "S2", "S3", "S4", "S5", "S6", "S7", "S8")
NEXT_WAIT = "NEXT: END_TURN_WAIT_FOR_TICK"
EXIT_IN_FLIGHT = 4
DETACHED_ENV = "NALU_PIPELINE_DETACHED"
NO_DETACH_ENV = "NALU_PIPELINE_NO_DETACH"
RELAY_POLL_S = 0.5


def runtime_root(explicit: str | Path | None = None) -> Path:
    root = explicit or os.environ.get("NALU_RUNTIME_ROOT") or os.environ.get("RUNTIME_ROOT") or "~/nalu_runtime"
    return Path(root).expanduser()


def runs_root(runtime: Path, episode: str) -> Path:
    return runtime / "runtime" / "pipeline_runs" / episode


def _stage_index(stage: str | None, default: int) -> int:
    try:
        return STAGES.index(str(stage).upper()) if stage else default
    except ValueError:
        return default


def stage_span(from_stage: str | None, until_stage: str | None) -> tuple[int, int]:
    return _stage_index(from_stage, 0), _stage_index(until_stage, len(STAGES) - 1)


def proc_start_ticks(pid: int) -> str | None:
    """Field 22 of /proc/<pid>/stat (start time since boot): with the pid it names one process, not a reused pid."""
    try:
        return Path(f"/proc/{pid}/stat").read_text().split(") ", 1)[1].split()[19]
    except (OSError, IndexError):
        return None


def _alive(pid: int, start_ticks: str | None = None) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    except OSError:
        return False
    try:  # an exited, not yet reaped process is not a live run; a reused pid is not ours
        if Path(f"/proc/{pid}/stat").read_text().split(") ", 1)[1].startswith("Z"):
            return False
    except (OSError, IndexError):
        return True
    return not start_ticks or proc_start_ticks(pid) in (None, start_ticks)


def live_runs(runtime: Path, episode: str) -> list[dict[str, Any]]:
    """The live ``nalu_pipeline.py run`` processes of ``episode`` (stale records are dropped)."""
    active = runs_root(runtime, episode) / "active"
    out: list[dict[str, Any]] = []
    try:
        files = sorted(active.glob("*.json"))
    except OSError:
        return out
    for f in files:
        try:
            rec = json.loads(f.read_text(encoding="utf-8"))
            pid = int(rec.get("pid"))
        except (OSError, ValueError, TypeError):
            continue
        if not _alive(pid, rec.get("proc_start")):
            try:
                f.unlink()
            except OSError:
                pass
            continue
        rec["age_s"] = int(max(0.0, time.time() - float(rec.get("started_at") or time.time())))
        out.append(rec)
    return out


def overlapping(runs: list[dict[str, Any]], span: tuple[int, int]) -> dict[str, Any] | None:
    lo, hi = span
    for rec in runs:
        r_lo, r_hi = stage_span(rec.get("from"), rec.get("until"))
        if r_lo <= hi and lo <= r_hi:
            return rec
    return None


def describe(rec: dict[str, Any]) -> str:
    return (f"pipeline run pid {rec.get('pid')} {rec.get('from') or 'S1'}..{rec.get('until') or 'S8'} "
            f"for {int(rec.get('age_s') or 0) // 60} min, log {rec.get('out') or '-'}")


def register(runtime: Path, episode: str, from_stage: str | None, until_stage: str | None,
             *, out: str | None = None) -> dict[str, Any] | None:
    """Record this process as a live run.  Returns the overlapping live run instead (nothing recorded) if any."""
    base = runs_root(runtime, episode)
    active = base / "active"
    active.mkdir(parents=True, exist_ok=True)
    with open(base / ".registry.lock", "w") as lock:  # check + record atomically
        fcntl.flock(lock, fcntl.LOCK_EX)
        others = [r for r in live_runs(runtime, episode) if int(r.get("pid") or 0) != os.getpid()]
        clash = overlapping(others, stage_span(from_stage, until_stage))
        if clash is not None:
            return clash
        mine = active / f"{os.getpid()}.json"
        rec = {"schema": "nalu.pipeline_run.v1", "episode": episode, "pid": os.getpid(),
               "proc_start": proc_start_ticks(os.getpid()), "from": from_stage,
               "until": until_stage, "started_at": time.time(),
               "started_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
               "out": out or os.environ.get("NALU_PIPELINE_DETACHED_OUT")}
        tmp = mine.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(rec, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, mine)

    def _release() -> None:
        try:
            mine.unlink()
        except OSError:
            pass
    atexit.register(_release)
    return None


def refusal_lines(episode: str, clash: dict[str, Any]) -> list[str]:
    return [f"nalu_pipeline: {episode} already has a live {describe(clash)}; not starting an overlapping run",
            f"{NEXT_WAIT} (pipeline run pid {clash.get('pid')} in flight; check with paid_stage.sh --status "
            f"{episode}, do not poll -- report WAITING_REMOTE now, the system tick follows it)"]


def should_detach(argv: list[str], env: dict[str, str] | None = None) -> bool:
    env = os.environ if env is None else env
    if not argv or argv[0] != "run":
        return False
    if any(str(env.get(k) or "") == "1" for k in (DETACHED_ENV, NO_DETACH_ENV, "NALU_PAID_STAGE_DETACHED")):
        return False
    return os.name == "posix"


def detach_and_relay(script: str, argv: list[str], episode: str, *, runtime: Path | None = None,
                     python: str | None = None) -> int:
    """Re-launch ``script argv`` in its own session with output to a file, relay that file to stdout until the
    child exits, return its exit code.  The child outlives this process."""
    runtime = runtime or runtime_root()
    out_dir = runs_root(runtime, episode) / "_detached"
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}_{os.getpid()}.out"
    env = {**os.environ, DETACHED_ENV: "1", "NALU_PIPELINE_DETACHED_OUT": str(out), "PYTHONUNBUFFERED": "1"}
    with open(out, "wb") as fh:
        proc = subprocess.Popen([python or sys.executable, script, *argv], stdin=subprocess.DEVNULL, stdout=fh,
                                stderr=subprocess.STDOUT, env=env, start_new_session=True)
    sys.stdout.write(f"nalu_pipeline: detached run pid {proc.pid} (own session; survives this caller), "
                     f"output {out}\n")
    sys.stdout.flush()
    pos = 0

    def _drain() -> None:
        nonlocal pos
        try:
            with open(out, "rb") as fh:
                fh.seek(pos)
                chunk = fh.read()
        except OSError:
            return
        if chunk:
            pos += len(chunk)
            sys.stdout.buffer.write(chunk) if hasattr(sys.stdout, "buffer") else sys.stdout.write(
                chunk.decode("utf-8", "replace"))
            sys.stdout.flush()

    while True:
        rc = proc.poll()
        _drain()
        if rc is not None:
            _drain()
            return rc
        time.sleep(RELAY_POLL_S)
