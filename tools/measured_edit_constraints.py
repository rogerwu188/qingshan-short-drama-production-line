"""Consume hash-bound observed dialogue timings without silently clipping speech."""
import hashlib
import json
import math
import subprocess
from pathlib import Path


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def load_constraints(path):
    if path is None:
        return {}
    payload = json.loads(Path(path).read_text())
    rows = payload.get("units", [])
    result = {}
    for row in rows:
        unit = row["unit_id"]
        if unit in result:
            raise ValueError("DUPLICATE_MEASURED_EDIT_UNIT: " + unit)
        result[unit] = row
    return result


def resolve_source_interval(row, source, planned_duration):
    """Return an explicit native A/V interval, plus an auditable timeline delta."""
    source = Path(source).resolve()
    if source != Path(row["media_path"]).resolve() or digest(source) != row["media_sha256"]:
        raise ValueError("MEASURED_EDIT_MEDIA_MISMATCH")
    evidence_path = Path(row["source_asr_ref"])
    if digest(evidence_path) != row["source_asr_sha256"]:
        raise ValueError("MEASURED_EDIT_ASR_SHA_MISMATCH")
    evidence = json.loads(evidence_path.read_text())
    if evidence.get("media_sha256") != row["media_sha256"]:
        raise ValueError("MEASURED_EDIT_ASR_MEDIA_MISMATCH")
    if evidence.get("unit_id") != row["unit_id"] or evidence.get("result", {}).get("status") != "PASS":
        raise ValueError("MEASURED_EDIT_ASR_NOT_VERIFIED")
    segments = evidence["result"].get("segments", [])
    if not segments:
        raise ValueError("MEASURED_EDIT_NO_OBSERVED_DIALOGUE")
    start = float(row["recommended_source_in_seconds"])
    end = float(row["recommended_source_out_seconds"])
    probe = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                            "-of", "json", str(source)], capture_output=True, text=True, check=True)
    duration = float(json.loads(probe.stdout)["format"]["duration"])
    if not all(math.isfinite(x) for x in (start, end, duration)) or not 0 <= start < end <= duration + 0.001:
        raise ValueError("MEASURED_EDIT_SOURCE_RANGE_INVALID")
    for segment in segments:
        a, b = float(segment["start"]), float(segment["end"])
        if not all(math.isfinite(x) for x in (a, b)) or not 0 <= a < b <= duration + 0.001:
            raise ValueError("MEASURED_EDIT_ASR_RANGE_INVALID")
        if a < start or b > end:
            raise ValueError("MEASURED_EDIT_WOULD_TRUNCATE_DIALOGUE")
    return start, end - start, {
        "source_asr_ref": str(evidence_path), "source_asr_sha256": row["source_asr_sha256"],
        "media_sha256": row["media_sha256"], "planned_duration": planned_duration,
        "source_in_seconds": start, "source_out_seconds": end,
        "timeline_delta_seconds": round(end - start - planned_duration, 6),
        "interval_validated": True, "applied_to_project": False, "render_verified": False,
    }


def kept_planned_action(row):
    """The performance cut kept authored action around a matched line on purpose: the pre-line action beat
    (KEEP_HEAD_ACTION_BEAT) or the planned silent last shot (KEEP_TAIL_ACTION_SHOT; an older report: no tail guard,
    the take kept to its end past the line)."""
    reasons = set(row.get("reasons") or [])
    if reasons & {"KEEP_HEAD_ACTION_BEAT", "KEEP_TAIL_ACTION_SHOT"}:
        return True
    try:
        out, orig = float(row.get("after_out")), float(row.get("original_seconds"))
        line_end = float(row.get("line_end_seconds"))
    except (TypeError, ValueError):
        return False
    return (not row.get("tail_guard") and not row.get("removed_tail_text") and out >= orig - 0.05
            and orig - line_end >= 1.0)


def yield_to_performance_cut(payload, performance_cut):
    """Drop the constraint rows of units the performance cut decides: no on-screen scripted line, or a word-timed line.

    A measured edit trims a unit to the speech the S6 dialogue QA heard in it.  That is only right
    when the speech is the unit's scripted on-screen line.  In a unit with no on-screen line (the
    performance cut's kind SILENT: ambience, or a unit that only carries V.O. narration) whatever
    was heard is unscripted speech or the video model voicing the narration, which the performance
    cut removes -- and when the unit carries V.O. it keeps the unit long enough for that narration
    (VO_HOLD).  The measured interval used to win in the AgentCut build: E13-VU-013 held 0-4.796 s
    for a 4.296 s narration, the measured in-point 3.74 s turned that into a 1.056 s clip, and S7
    stopped on VOICE_OVER_OVERLAPS_DIALOGUE with no way out.  Such a unit follows the performance
    cut alone; the dropped rows stay in the payload under ``yielded_to_performance_cut``.

    A SPEAKING unit whose scripted line the performance cut matched word by word (status MATCHED with a tail guard)
    follows the performance cut too (owner 2026-11-21, device 1101 E21: lines cut off before they finish).  The
    measured interval ends 0.12 s after the S6 QA segment end -- Whisper's segment end runs early on the final
    syllable -- and the AgentCut build only lets a tail trim SHORTEN the measured interval, so the guarded cut of the
    performance cut (word end + 0.4 s at a line end, the syllable's measured decay) never reached the picture.

    A SPEAKING unit whose performance cut deliberately KEPT planned action around its line follows it too (焚骨宴 E03
    on device ...0301, 2026-12-05): an authored action before the line (``KEEP_HEAD_ACTION_BEAT``) or a planned last
    shot with no line -- silent action after it (``KEEP_TAIL_ACTION_SHOT``; a report written before that reason
    existed: MATCHED with no tail guard and no tail trimmed).  The measured edit cut VU-005 at its last word + 0.4 s
    (7.06 of 10.1 s) and VU-003 at 12.8 of 15.1 s, so the planned 「走到柜前摸了个空」 and the burned-hand insert
    never reached the cut although the H3 takes had them (Q2 planned_actions_happen PASS) -- the final review then
    called both units PLAN_MISMATCH and the round paid two redos for beats our own trim had removed.

    Returns (payload, dropped unit ids).  ``performance_cut`` is the <EP>_PERFORMANCE_CUT.json report.
    """
    reasons: dict[str, str] = {}
    for row in (performance_cut or {}).get("units") or []:
        uid = str(row.get("unit_id"))
        if row.get("kind") == "SILENT":
            reasons[uid] = "NO_ON_SCREEN_SCRIPTED_LINE"
        elif row.get("kind") == "SPEAKING" and row.get("status") == "MATCHED" and row.get("tail_guard"):
            reasons[uid] = "PERFORMANCE_CUT_WORD_TIMED_TAIL_GUARD"
        elif row.get("kind") == "SPEAKING" and row.get("status") == "MATCHED" and kept_planned_action(row):
            reasons[uid] = "PERFORMANCE_CUT_KEPT_PLANNED_ACTION"
    rows = list((payload or {}).get("units") or [])
    dropped = [row for row in rows if str(row.get("unit_id")) in reasons]
    if not dropped:
        return payload, []
    out = dict(payload)
    out["units"] = [row for row in rows if str(row.get("unit_id")) not in reasons]
    out["yielded_to_performance_cut"] = list(payload.get("yielded_to_performance_cut") or []) + [
        dict(row, reason=reasons[str(row.get("unit_id"))]) for row in dropped]
    return out, [str(row["unit_id"]) for row in dropped]
