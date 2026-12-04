"""Cluster 2 …0301 焚骨宴 E01 (2026-12-04): S7 was killed mid subtitle burn when the producer's turn ended.

* ``nalu_pipeline.py run`` detaches into its own session (pipeline_run_guard): killing the caller's process group
  (what ``codex exec`` does at turn end) leaves the run going;
* a live run is registered; an overlapping second run is refused with NEXT: END_TURN_WAIT_FOR_TICK; the tick sees
  it as IN_FLIGHT (paid_run_status);
* the subtitle burn writes a temp file and renames it (no moov-less partial under the final name);
* the picture render is reused when inputs, argv and renderer are byte-identical.
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
RT_TOOLS = ROOT / "lines" / "nalu" / "runtime" / "tools"
sys.path.insert(0, str(RT_TOOLS))
sys.path.insert(0, str(ROOT / "tools"))

import pipeline_run_guard as guard  # noqa: E402
import paid_run_status as prs  # noqa: E402


def _wait_for(pred, timeout=20.0):
    end = time.time() + timeout
    while time.time() < end:
        if pred():
            return True
        time.sleep(0.1)
    return False


# ------------------------------------------------------------------------------------------- registry / overlap
def test_stage_span_and_overlap():
    assert guard.stage_span("S7", "S8") == (6, 7)
    assert guard.stage_span(None, None) == (0, 7)
    runs = [{"pid": 1, "from": "S7", "until": "S8"}]
    assert guard.overlapping(runs, guard.stage_span("S8", "S8")) is runs[0]
    assert guard.overlapping(runs, guard.stage_span("S2", "S2")) is None
    assert guard.overlapping([{"pid": 1, "from": None, "until": None}], guard.stage_span("S5", "S5"))


def test_register_refuses_overlap_and_tick_sees_in_flight(tmp_path):
    ep = "E01"
    # another live process holds S7..S8 (a sleeping child stands in for the detached run)
    other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        active = guard.runs_root(tmp_path, ep) / "active"
        active.mkdir(parents=True)
        (active / f"{other.pid}.json").write_text(json.dumps(
            {"pid": other.pid, "proc_start": guard.proc_start_ticks(other.pid), "from": "S7", "until": "S8",
             "started_at": time.time() - 600}), encoding="utf-8")
        clash = guard.register(tmp_path, ep, "S7", "S8")
        assert clash is not None and clash["pid"] == other.pid
        lines = guard.refusal_lines(ep, clash)
        assert lines[-1].startswith(guard.NEXT_WAIT)
        assert not (active / f"{os.getpid()}.json").exists()
        # a free stage that does not overlap may still run
        assert guard.register(tmp_path, ep, "S2", "S2") is None
        assert (active / f"{os.getpid()}.json").exists()
        # the tick stays quiet while the run lives; status says so
        dec = prs.tick_decision(tmp_path, ep, since=None, reruns_done=0)
        assert dec["action"] == "IN_FLIGHT"
        assert any("pipeline run: ACTIVE" in ln for ln in prs.status_lines(tmp_path, ep))
        assert prs.status_lines(tmp_path, ep)[-1].startswith(prs.NEXT_WAIT)
    finally:
        other.kill()
        other.wait()
    (guard.runs_root(tmp_path, ep) / "active" / f"{os.getpid()}.json").unlink()
    # dead run: dropped, the tick falls back to its normal decision
    assert guard.live_runs(tmp_path, ep) == []
    assert prs.tick_decision(tmp_path, ep, since=None, reruns_done=0)["action"] == "NO_RECORD"


def test_should_detach_env():
    assert guard.should_detach(["run", "--episode", "E01"], {}) == (os.name == "posix")
    assert not guard.should_detach(["status", "--episode", "E01"], {})
    for k in (guard.DETACHED_ENV, guard.NO_DETACH_ENV, "NALU_PAID_STAGE_DETACHED"):
        assert not guard.should_detach(["run", "--episode", "E01"], {k: "1"})


# --------------------------------------------------------------------------- the run outlives the killed caller
@pytest.mark.skipif(os.name != "posix", reason="process groups")
def test_detached_run_survives_killing_the_callers_process_group(tmp_path):
    marker = tmp_path / "finished.txt"
    script = tmp_path / "fake_pipeline.py"
    script.write_text(textwrap.dedent(f"""
        import os, sys, time
        print("started", os.environ.get("{guard.DETACHED_ENV}"), flush=True)
        time.sleep(2.0)
        open({str(marker)!r}, "w").write("done")
        print("finished", flush=True)
        sys.exit(3)
    """), encoding="utf-8")
    caller = tmp_path / "caller.py"
    caller.write_text(textwrap.dedent(f"""
        import sys
        sys.path.insert(0, {str(RT_TOOLS)!r})
        import pipeline_run_guard as g
        from pathlib import Path
        sys.exit(g.detach_and_relay({str(script)!r}, ["run", "--episode", "E01"], "E01", runtime=Path({str(tmp_path)!r})))
    """), encoding="utf-8")
    # 1. normal: output relayed, exit code returned
    done = subprocess.run([sys.executable, str(caller)], capture_output=True, text=True, timeout=30)
    assert done.returncode == 3
    assert "started 1" in done.stdout and "finished" in done.stdout
    marker.unlink()
    for old in (guard.runs_root(tmp_path, "E01") / "_detached").glob("*.out"):
        old.unlink()
    # 2. the caller (and its whole process group, as codex exec does at turn end) is killed mid-run
    proc = subprocess.Popen([sys.executable, str(caller)], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            start_new_session=True)
    assert _wait_for(lambda: list((guard.runs_root(tmp_path, "E01") / "_detached").glob("*.out"))
                     and any("started" in p.read_text() for p in (guard.runs_root(tmp_path, "E01") / "_detached").glob("*.out")))
    os.killpg(proc.pid, signal.SIGKILL)
    proc.wait()
    assert _wait_for(marker.is_file), "the detached run died with its caller"


# ------------------------------------------------------------------------------------------ atomic subtitle burn
def _fake_encoder(tmp_path: Path, body: str) -> list[str]:
    enc = tmp_path / "enc.py"
    enc.write_text("import sys\nout = sys.argv[-1]\n" + textwrap.dedent(body), encoding="utf-8")
    return [sys.executable, str(enc)]


def test_subtitle_burn_replaces_only_on_success(tmp_path):
    import build_burnin_subtitles as bbs
    out = tmp_path / "E01_picture_native_subbed.mp4"
    out.write_bytes(b"OLD-GOOD")
    # a killed / failed encode: partial bytes written, non-zero exit -> the final name is untouched, no temp left
    proc = bbs.run_to_temp_then_replace(
        _fake_encoder(tmp_path, "open(out, 'wb').write(b'PARTIAL')\nsys.exit(255)") + [str(out)], out)
    assert proc.returncode == 255 and out.read_bytes() == b"OLD-GOOD"
    assert not list(tmp_path.glob(".E01_picture_native_subbed.partial-*"))
    # a temp left by a killed earlier burn is swept; success replaces atomically
    (tmp_path / ".E01_picture_native_subbed.partial-99999.mp4").write_bytes(b"STALE")
    proc = bbs.run_to_temp_then_replace(
        _fake_encoder(tmp_path, "open(out, 'wb').write(b'NEW')") + [str(out)], out)
    assert proc.returncode == 0 and out.read_bytes() == b"NEW"
    assert not list(tmp_path.glob(".E01_picture_native_subbed.partial-*"))
    # exit 0 with an empty file is not a result: the older picture does not stand in for it
    bbs.run_to_temp_then_replace(_fake_encoder(tmp_path, "open(out, 'wb').write(b'')") + [str(out)], out)
    assert not out.exists()


# ------------------------------------------------------------------------------------------ picture render reuse
def test_picture_render_reused_only_for_identical_inputs(tmp_path, monkeypatch, capsys):
    import render_portable_timeline as rpt
    monkeypatch.delenv("NALU_RENDER_REUSE", raising=False)
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"clip-v1")
    count = tmp_path / "count"
    enc = _fake_encoder(tmp_path, f"""
        import pathlib
        c = pathlib.Path({str(count)!r}); c.write_text(str(int(c.read_text() or 0) + 1) if c.exists() else "1")
        open(out, 'wb').write(b'PICTURE')
    """)
    out = tmp_path / "E01_picture_native.mp4"
    cmd = [*enc, "-i", str(clip), "-c:v", "libx264", str(out)]
    assert rpt.execute_render(cmd) == 0 and count.read_text() == "1"
    assert rpt.receipt_path(out).is_file()
    capsys.readouterr()
    assert rpt.execute_render(cmd) == 0 and count.read_text() == "1"
    assert "REUSED" in capsys.readouterr().out
    clip.write_bytes(b"clip-v2")   # a changed input re-renders
    assert rpt.execute_render(cmd) == 0 and count.read_text() == "2"
    out.write_bytes(b"TAMPERED")   # an output that is not the recorded encode re-renders
    assert rpt.execute_render(cmd) == 0 and count.read_text() == "3"
    monkeypatch.setenv("NALU_RENDER_REUSE", "0")
    assert rpt.execute_render(cmd) == 0 and count.read_text() == "4"
