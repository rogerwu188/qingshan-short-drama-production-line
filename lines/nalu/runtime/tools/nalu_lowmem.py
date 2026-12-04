#!/usr/bin/env python3
"""Low-memory mode for small shared boxes (cluster 2, 2026-12-04).

Cluster-2 boxes run the line inside ``nalu.slice`` with MemoryMax=2800M / MemorySwapMax=512M (the owner's terms).
S7 did not fit: the stabiliser / camera-metrics pools (3 workers, 2.0-2.6G), the assembly ffmpeg (1.6G, 268
threads) and ``final_audience_review.py prepare`` (RapidOCR + InsightFace on full frames, 2.55-2.7G) were OOM-killed
10 times on the ROAN canary.  Low-memory mode keeps every S7 step under ~2.4G with Codex resident:

  * camera / stabilise workers default to 1 (``NALU_CAMERA_WORKERS`` overrides, the "at least 4" floor is gone);
  * ffmpeg encoders / decoders get ``-threads 2`` (``NALU_FFMPEG_THREADS`` overrides);
  * the A/V evidence pack scans at <= 720p and runs OCR and faces each in its own short-lived process;
  * :func:`heavy_qa_lock` -- one >= 0.7G QA process at a time across the pipeline AND the Codex review subthread
    (a flock: waiters wait, nothing fails; the kernel releases it when the holder dies).

ON when ``NALU_LOWMEM`` is truthy, or -- unless ``NALU_LOWMEM`` is explicitly falsy -- when this process's cgroup
(v2, or any ancestor) has memory.max below 4 GiB.  Big office boxes (no cgroup limit) are unchanged.
"""
from __future__ import annotations

import contextlib
import os
import sys
import time
from pathlib import Path
from typing import Iterator

LOWMEM_CGROUP_LIMIT = 4 * 1024 ** 3
_TRUE = ("1", "true", "yes", "on")
_FALSE = ("0", "false", "no", "off")
_cache: dict[str, object] = {}


def cgroup_memory_max(proc_cgroup: Path = Path("/proc/self/cgroup"),
                      root: Path = Path("/sys/fs/cgroup")) -> int | None:
    """Smallest memory.max (bytes) on this process's cgroup-v2 path and its ancestors; None when unlimited/unknown."""
    try:
        rel = None
        for line in proc_cgroup.read_text().splitlines():
            if line.startswith("0::"):
                rel = line[3:].strip()
                break
        if rel is None:
            return None
    except OSError:
        return None
    best: int | None = None
    parts = [p for p in rel.strip("/").split("/") if p]
    for depth in range(len(parts), -1, -1):
        try:
            raw = (root.joinpath(*parts[:depth]) / "memory.max").read_text().strip()
        except OSError:
            continue
        if raw and raw != "max":
            try:
                value = int(raw)
            except ValueError:
                continue
            best = value if best is None else min(best, value)
    return best


def enabled() -> bool:
    raw = str(os.environ.get("NALU_LOWMEM") or "").strip().lower()
    if raw in _TRUE:
        return True
    if raw in _FALSE:
        return False
    if "auto" not in _cache:
        limit = cgroup_memory_max()
        _cache["auto"] = limit is not None and limit < LOWMEM_CGROUP_LIMIT
    return bool(_cache["auto"])


def _env_int(name: str) -> int | None:
    try:
        value = int(str(os.environ.get(name) or "").strip())
    except ValueError:
        return None
    return value if value > 0 else None


def camera_workers(default: int) -> int:
    """Workers for camera_motion_metrics / clip_lockoff_stabilize: NALU_CAMERA_WORKERS, else 1 in low-memory
    mode, else ``default`` (the big-box formula)."""
    forced = _env_int("NALU_CAMERA_WORKERS")
    if forced:
        return max(1, min(8, forced))
    return 1 if enabled() else max(1, int(default))


def cap_workers(requested: int) -> int:
    """A tool-side cap (Codex may pass --workers N by hand): low-memory mode never exceeds camera_workers(1)."""
    requested = max(1, int(requested or 1))
    return min(requested, camera_workers(1)) if enabled() or _env_int("NALU_CAMERA_WORKERS") else requested


def ffmpeg_threads() -> int | None:
    """``-threads`` for heavy ffmpeg encodes / multi-input concats: NALU_FFMPEG_THREADS, else 2 in low-memory
    mode, else None (ffmpeg's own default)."""
    forced = _env_int("NALU_FFMPEG_THREADS")
    if forced:
        return forced
    return 2 if enabled() else None


def scan_max_short_edge() -> int | None:
    """Short edge cap (px, i.e. "720p") of the frames the evidence pack scans: NALU_SCAN_MAX_SHORT_EDGE, else 720
    in low-memory mode (our finals are 720x1280, so this only bites on bigger inputs)."""
    forced = _env_int("NALU_SCAN_MAX_SHORT_EDGE")
    if forced:
        return forced
    return 720 if enabled() else None


def release_memory() -> None:
    """Low-memory mode: collect garbage and hand glibc's freed heap back to the kernel (a long-lived process -- the
    pipeline after its in-process whisper -- otherwise keeps the model's pages resident).  No-op elsewhere."""
    if not enabled():
        return
    import gc  # noqa: PLC0415
    gc.collect()
    if sys.platform.startswith("linux"):
        try:
            import ctypes  # noqa: PLC0415
            ctypes.CDLL("libc.so.6").malloc_trim(0)
        except Exception:  # noqa: BLE001
            pass


def lock_path() -> Path:
    raw = os.environ.get("NALU_HEAVY_QA_LOCK")
    if raw:
        return Path(raw).expanduser()
    try:
        here = str(Path(__file__).resolve().parent)
        if here not in sys.path:
            sys.path.insert(0, here)
        import nalu_paths as _np  # noqa: PLC0415
        return Path(_np.RUNTIME_DIR) / ".nalu_heavy_qa.lock"
    except Exception:  # noqa: BLE001
        return Path("/tmp/nalu_heavy_qa.lock")


def _parent_pid(pid: int) -> int | None:
    try:
        for line in Path(f"/proc/{pid}/status").read_text().splitlines():
            if line.startswith("PPid:"):
                return int(line.split()[1])
    except (OSError, ValueError):
        pass
    try:  # macOS / no procfs
        import subprocess  # noqa: PLC0415
        out = subprocess.run(["ps", "-o", "ppid=", "-p", str(pid)], capture_output=True, text=True, timeout=5)
        return int(out.stdout.strip()) if out.stdout.strip() else None
    except Exception:  # noqa: BLE001
        return None


def _is_ancestor(holder: int) -> bool:
    """True when ``holder`` is this process or one of its ancestors (a heavy tool run by the lock holder)."""
    pid: int | None = os.getpid()
    for _ in range(64):
        if pid is None or pid <= 1:
            return False
        if pid == holder:
            return True
        pid = _parent_pid(pid)
    return False


def _holder(handle) -> tuple[int | None, str]:  # noqa: ANN001
    try:
        handle.seek(0)
        text = handle.read().strip()[:200]
    except OSError:
        return None, "?"
    for part in text.split():
        if part.startswith("pid="):
            try:
                return int(part[4:]), text
            except ValueError:
                break
    return None, text


def max_wait_s() -> float:
    """After this long a waiter runs anyway (logged) -- a safety valve against a holder stuck on something that
    itself waits for a heavy tool; 0 = wait forever.  NALU_HEAVY_QA_LOCK_MAX_WAIT_S, default 2 h."""
    try:
        return float(os.environ.get("NALU_HEAVY_QA_LOCK_MAX_WAIT_S") or 7200)
    except ValueError:
        return 7200.0


@contextlib.contextmanager
def heavy_qa_lock(name: str, *, when: bool = True, poll_s: float = 2.0, force: bool = False) -> Iterator[bool]:
    """Hold the box-wide heavy-QA lock while the body runs (low-memory mode only; a no-op elsewhere or when
    ``when`` is False, e.g. a light subcommand).

    Blocking: a waiter waits (logs once a minute) and never fails.  A process whose ancestor holds the lock
    (the pipeline running a heavy tool inside its own locked section) runs straight through.  The lock is a
    flock on a non-inheritable fd: it dies with the holder.  Yields True when this call holds the lock."""
    if not when or not (force or enabled()):
        yield False
        return
    try:
        import fcntl  # noqa: PLC0415
    except ImportError:  # not POSIX
        yield False
        return
    path = lock_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        handle = open(path, "a+")  # noqa: SIM115 -- O_CLOEXEC: children never inherit the lock
    except OSError as exc:
        print(f"[nalu_lowmem] heavy QA lock unavailable ({exc}); running unlocked", file=sys.stderr)
        yield False
        return
    started = time.monotonic()
    logged = -60.0
    limit = max_wait_s()
    held = False
    try:
        while True:
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                held = True
                break
            except BlockingIOError:
                pid, text = _holder(handle)
                if pid is not None and _is_ancestor(pid):
                    break                                   # our parent holds it for us
                waited = time.monotonic() - started
                if limit and waited >= limit:
                    print(f"[nalu_lowmem] {name}: heavy QA lock still held after {int(waited)} s ({text}); "
                          "running anyway", file=sys.stderr, flush=True)
                    break
                if waited - logged >= 60.0:
                    print(f"[nalu_lowmem] {name}: waiting for the heavy QA lock ({int(waited)} s; held by {text})",
                          file=sys.stderr, flush=True)
                    logged = waited
                time.sleep(poll_s)
        if held:
            try:
                handle.seek(0)
                handle.truncate()
                handle.write(f"pid={os.getpid()} tool={name} "
                             f"since={time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}\n")
                handle.flush()
            except OSError:
                pass
        try:
            yield held
        finally:
            if held:
                try:
                    handle.seek(0)
                    handle.truncate()
                except OSError:
                    pass
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    finally:
        handle.close()


def subcommand_in(heavy: tuple[str, ...], argv: list[str] | None = None) -> bool:
    """True when the first positional argument (the subcommand) is one of ``heavy``."""
    for arg in (sys.argv[1:] if argv is None else argv):
        if not arg.startswith("-"):
            return arg in heavy
    return False


_HELD: list[object] = []


def hold_for_process(name: str, *, when: bool = True) -> bool:
    """Take the heavy-QA lock for the rest of this process (tools that end in ``os._exit`` or have no main()):
    the kernel drops it at exit.  Same waiting rules as :func:`heavy_qa_lock`."""
    cm = heavy_qa_lock(name, when=when)
    held = cm.__enter__()
    _HELD.append(cm)
    return held

