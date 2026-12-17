#!/usr/bin/env python3
"""SCENE_CHUNK S6 checks (tools/h3_scene_chunk.py; owner 2026-11-30, lab E20 v3 / v4).

* :func:`tail_check` -- a chunk k > 1 opens on chunk k-1's real last frame (texture-normalised by the S6 tail
  extraction, #344).  Before it is used: the per-frame physics pass (``storyboard_review`` IMPOSSIBLE_FRAME: hands
  traced to a shoulder, every prop on a surface or in a grip) and a ledger check against the planned START state of
  the chunk's first shot.  An impossible frame is rejected (the chunk opens on its own ledger keyframe instead);
  small ledger differences are not -- they come back as ``notes_en`` facts about the real frame, which the prompt then
  describes (lab v4: the mirror lay face up, the beads were on her knee).  ~0.3 credit; a check that cannot run
  never rejects.
* :func:`line_qa` -- per LINE of a landed chunk: faster-whisper words split by the planned line windows -> precision /
  recall of each line against its own text (zh T->S), median F0 of each line's span against the speakers' voice
  anchors (wrong voice = the line came out of the other speaker), cut count against the planned shot times
  (advisory: ffmpeg scdet misses cuts between similar framings), the speaker lens-gaze advisory
  (``clip_lens_gaze``, InsightFace).  Free; local.  ``redo`` asks for the one chunk redo the S6 budget allows.
Never blocks; every failure to measure is ``NOT_MEASURED``.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Callable

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))
_ENGINE = Path(os.environ.get("QINGSHAN_ENGINE_ROOT") or _HERE.parents[3])
if str(_ENGINE) not in sys.path:
    sys.path.insert(0, str(_ENGINE))

LEDGER_PROMPT = (
    "This frame is the first frame of the next shot of a film scene.  Compare it with the planned START state below "
    "and list every difference you can SEE (a prop in another place or hand, a prop face up instead of face down, a "
    "door open instead of closed, a person standing instead of seated, someone missing or extra).  Ignore camera "
    "angle, framing and lighting.  Phrase each difference as a plain fact of what the frame actually shows, e.g. "
    "\"the bronze mirror lies face up on the table\".  Answer ONLY JSON {\"ok\": true|false, \"actual\": [\"...\"]}.\n"
    "Planned START state: ")


def _hc():
    from tools import h3_scene_chunk as hc  # noqa: PLC0415
    return hc


def _vlm_call(environ: dict[str, str] | None = None) -> Callable[[list[dict[str, Any]]], dict[str, Any]] | None:
    try:
        import gemini_video_review as _gvr  # noqa: PLC0415
        import storyboard_review as _sbr  # noqa: PLC0415
    except Exception:  # noqa: BLE001
        return None
    env = dict(os.environ if environ is None else environ)
    key, _src = _gvr.resolve_key(env)
    if not key:
        return None
    base = env.get("HOPSAPI_BASE_URL") or _gvr.DEFAULT_BASE_URL
    return lambda parts: _sbr.call_vlm(parts, model=_sbr.DEFAULT_MODEL, res="DEFAULT", key=key, base_url=base)


def tail_check(image: Path, state_en: list[str], *, environ: dict[str, str] | None = None,
               call: Callable[[list[dict[str, Any]]], dict[str, Any]] | None = None) -> dict[str, Any]:
    """{verdict ACCEPT|REJECT, status, physics, ledger_ok, notes_en, credits}."""
    try:
        import storyboard_review as _sbr  # noqa: PLC0415
    except Exception as exc:  # noqa: BLE001
        return {"verdict": "ACCEPT", "status": "NOT_MEASURED", "reason": f"{type(exc).__name__}"}
    call = call or _vlm_call(environ)
    if call is None:
        return {"verdict": "ACCEPT", "status": "NOT_MEASURED", "reason": "NO_VLM_KEY"}
    found, credits = _sbr.physics_findings([{"shot_id": "TAIL", "keyframe": str(image)}], call, environ)
    out: dict[str, Any] = {"verdict": "ACCEPT", "status": "MEASURED", "physics": found.get("TAIL"), "notes_en": [],
                           "ledger_ok": None}
    if found.get("TAIL"):
        out.update(verdict="REJECT", reason="IMPOSSIBLE_FRAME")
    elif state_en:
        try:
            answer = call([{"text": LEDGER_PROMPT + "; ".join(state_en)}, _sbr.image_part(_sbr.jpeg_bytes(Path(image)))])
            credits += float(answer.get("credits") or 0.0)
            verdict = _sbr.parse_json(answer.get("text") or "") if answer.get("status") == "OK" else {}
            facts = [" ".join(str(x).split())[:160] for x in verdict.get("actual") or [] if str(x).strip()]
            hc = _hc()
            out["ledger_ok"] = verdict.get("ok")
            out["notes_en"] = [f for f in facts if not hc._CJK.search(f)][:6] if verdict.get("ok") is False else []
        except Exception as exc:  # noqa: BLE001
            out["ledger_error"] = f"{type(exc).__name__}: {str(exc)[:120]}"
    out["credits"] = round(credits, 3)
    return out


# --------------------------------------------------------------------------------------------- line QA
def anchor_contradicts_gender(row: dict[str, Any]) -> bool:
    """The cast row's reference F0 says the other gender than the row's own gender (焚骨宴 E09 CHAR-CHENQI: male,
    reference F0 253.6 Hz).  Such an anchor cannot judge whose voice a line is: H3 voices the man as a man and the
    line lands "nearest" another male speaker -- a paid re-roll reproduces it every time (VU-007, 18 cr).
    A reference in the range men and women share says nothing either (Everyday finds E02, 2026-12-17: Len, male,
    reference 203 Hz, speaks at 102-167 Hz in every clip; his sister's lines at 216 Hz were "in Len's voice" in two
    clips, 33 cr of retakes for lines that were right)."""
    try:
        import voice_gender as _vg  # noqa: PLC0415 -- same directory
        declared = _vg.norm_gender(row.get("gender") or row.get("voice_gender"))
        heard = _vg.f0_gender(row.get("reference_f0_hz"))
    except Exception:  # noqa: BLE001
        return False
    return bool(declared and declared != heard) if row.get("reference_f0_hz") else False


def voice_anchors(voice_cast: dict[str, Any]) -> dict[str, float]:
    """{character_id: reference F0} from the voice cast table (keys are character ids).  An anchor whose F0 contradicts
    the row's gender is left out (:func:`anchor_contradicts_gender`): its lines are NOT_MEASURED, never a re-roll."""
    out = {}
    for cid, row in ((voice_cast or {}).get("characters") or {}).items():
        if isinstance(row, dict) and row.get("reference_f0_hz") and not anchor_contradicts_gender(row):
            try:
                out[str(cid)] = float(row["reference_f0_hz"])
            except (TypeError, ValueError):
                continue
    return out


def voice_mapping_check(task: dict[str, Any], lines: list[dict[str, Any]], voice_cast: dict[str, Any] | None = None,
                        findings: list[str] | None = None) -> dict[str, Any]:
    """Free check of a chunk's speaker -> voice reference mapping, run BEFORE a LINE_WRONG_VOICE finding may spend a
    paid H3 redo (焚骨宴 E06 2026-12-07: four re-rolls, 51 cr, of chunks whose "wrong voice" no re-roll could change).

    ``task`` is the unit's video task (``speaker_voice_contract`` + ``reference_audio_urls``).  A defect is: a chunk
    speaker with no voice binding / reference, two speakers on the same reference, a binding whose reference is not
    sent or sits in another ``<Audio N>`` slot, a binding whose reference differs from the cast table's, or a finding
    that names a voice not attached to this chunk.  A re-roll of the same request reproduces every one of these, so
    a defect never buys a redo: the mapping is fixed and the unit re-rendered, or the take is kept and recorded.
    {status OK|MAPPING_DEFECT|NOT_MEASURED, defects[]}."""
    contract = (task or {}).get("speaker_voice_contract") or {}
    bindings = [b for b in contract.get("bindings") or [] if isinstance(b, dict)]
    if not bindings:
        return {"status": "NOT_MEASURED", "defects": [], "reason": "NO_SPEAKER_VOICE_CONTRACT"}
    sent = [str(u) for u in (task or {}).get("reference_audio_urls") or []]
    cast = ((voice_cast or {}).get("characters") or {})
    by_cid = {str(b.get("character_id")): b for b in bindings}
    defects: list[str] = []
    speakers = []
    for row in lines or []:
        cid = str(row.get("speaker_id") or "")
        if cid and cid not in speakers:
            speakers.append(cid)
    for cid in speakers:
        b = by_cid.get(cid)
        if not b or not (b.get("voice_reference_url") or b.get("voice_reference")):
            defects.append(f"SPEAKER_WITHOUT_VOICE_REFERENCE:{cid}")
    seen: dict[str, str] = {}
    for b in bindings:
        cid = str(b.get("character_id"))
        key = str(b.get("voice_reference_sha256") or b.get("voice_reference_url") or "")
        if key and key in seen and seen[key] != cid:
            defects.append(f"SHARED_VOICE_REFERENCE:{seen[key]}+{cid}")
        seen.setdefault(key, cid)
        url = str(b.get("voice_reference_url") or "")
        if sent and url:
            if url not in sent:
                defects.append(f"VOICE_REFERENCE_NOT_SENT:{cid}")
            else:
                slot = "".join(ch for ch in str(b.get("audio_slot") or "") if ch.isdigit())
                if slot and int(slot) != sent.index(url) + 1:
                    defects.append(f"AUDIO_SLOT_MISMATCH:{cid}:slot{slot}!=audio{sent.index(url) + 1}")
        if isinstance(cast.get(cid), dict) and anchor_contradicts_gender(cast[cid]):
            defects.append(f"REFERENCE_F0_CONTRADICTS_GENDER:{cid}")
        want = str((cast.get(cid) or {}).get("reference_sha256") or "")
        have = str(b.get("voice_reference_sha256") or "")
        if want and have and want != have:
            defects.append(f"VOICE_REFERENCE_NOT_CAST:{cid}")
    for finding in findings or []:
        parts = str(finding).split(":")
        if parts[0] == "LINE_WRONG_VOICE" and len(parts) >= 3 and parts[2] not in by_cid:
            defects.append(f"WRONG_VOICE_OWNER_NOT_IN_CHUNK:{parts[1]}:{parts[2]}")
    return {"status": "MAPPING_DEFECT" if defects else "OK", "defects": defects}


def _words(asr: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for seg in asr or []:
        if seg.get("words"):
            out += [{"text": w.get("word") or w.get("text") or "", "start": w["start"], "end": w["end"]}
                    for w in seg["words"]]
        else:
            out.append({"text": seg.get("text") or "", "start": seg.get("start"), "end": seg.get("end")})
    return out


def _line_f0(clip: Path, lines: list[dict[str, Any]], heard_windows: list[tuple[float, float] | None]) -> list[float | None]:
    try:
        import numpy as np  # noqa: PLC0415
        from tools.dialogue_voice_metrics import estimate_f0_median  # noqa: PLC0415
        with tempfile.TemporaryDirectory() as tmp:
            wav = Path(tmp) / "a.wav"
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(clip), "-ac", "1", "-ar", "16000", "-f", "s16le",
                            str(wav)], check=True)
            audio = np.frombuffer(wav.read_bytes(), dtype=np.int16).astype(np.float32) / 32768.0
        out = []
        for row, win in zip(lines, heard_windows):
            a, b = win or (float(row["start"]), float(row["end"]))
            seg = audio[int(max(0.0, a) * 16000):int(max(a, b) * 16000)]
            out.append(estimate_f0_median(seg.tolist(), 16000) if len(seg) > 1600 else None)
        return out
    except Exception:  # noqa: BLE001
        return [None for _ in lines]


def _heard_windows(words: list[dict[str, Any]], lines: list[dict[str, Any]]) -> list[tuple[float, float] | None]:
    buckets: list[list[dict[str, Any]]] = [[] for _ in lines]
    for w in words:
        try:
            mid = (float(w["start"]) + float(w["end"])) / 2
        except (TypeError, ValueError, KeyError):
            continue
        best = min(range(len(lines)), key=lambda i: 0.0 if float(lines[i]["start"]) <= mid <= float(lines[i]["end"])
                   else min(abs(mid - float(lines[i]["start"])), abs(mid - float(lines[i]["end"])))) if lines else None
        if best is not None:
            buckets[best].append(w)
    return [(float(b[0]["start"]), float(b[-1]["end"])) if b else None for b in buckets]


def line_qa(clip: Path, block: dict[str, Any], *, language: str = "zh", anchors: dict[str, float] | None = None,
            asr: list[dict[str, Any]] | None = None, transcribe: Callable[[Path], list[dict[str, Any]]] | None = None,
            cut_fn: Callable[[Path], list[float]] | None = None, faces: dict[str, str] | None = None
            ) -> dict[str, Any]:
    """Per-line QA of one landed chunk clip.  ``asr`` (segments with ``words``) or ``transcribe`` (clip -> segments);
    default: faster-whisper with word timings."""
    hc = _hc()
    lines = [dict(r) for r in block.get("lines") or []]
    if not lines:
        return {"status": "NOT_APPLICABLE", "redo": False, "findings": []}
    try:
        if asr is None:
            if transcribe is None:
                from faster_whisper import WhisperModel  # type: ignore  # noqa: PLC0415
                model = WhisperModel("small", device="cpu", compute_type="int8")
                segs, _ = model.transcribe(str(clip), language=language, beam_size=5, vad_filter=True,
                                           word_timestamps=True)
                asr = [{"start": s.start, "end": s.end, "text": s.text,
                        "words": [{"start": w.start, "end": w.end, "word": w.word} for w in (s.words or [])]}
                       for s in segs]
            else:
                asr = transcribe(clip)
    except Exception as exc:  # noqa: BLE001
        return {"status": "NOT_MEASURED", "redo": False, "findings": [], "reason": f"ASR:{type(exc).__name__}"}
    words = _words(asr)
    windows = _heard_windows(words, lines)
    f0 = _line_f0(clip, lines, windows)
    measured_cuts = None
    try:
        if cut_fn is None:
            from tools import h3_internal_cut_trim as _cut  # noqa: PLC0415
            cut_fn = _cut.scene_cuts
        measured_cuts = cut_fn(clip)
    except Exception:  # noqa: BLE001
        measured_cuts = None
    report = hc.chunk_line_qa(lines, words, f0_by_line=f0, anchors=anchors or {}, language=language,
                              measured_cuts=measured_cuts, planned_cuts=hc.planned_cut_times(block))
    try:  # where each line is heard, for the report-only voice check (voice_identity.py)
        import voice_identity  # noqa: PLC0415
        for row, window in zip(report["lines"], voice_identity.line_windows(words, [str(r.get("text") or "") for r in lines])):
            row["heard_window"] = window
    except Exception:  # noqa: BLE001
        pass
    if faces:
        try:
            import clip_lens_gaze as _gaze  # noqa: PLC0415
            speech = [(float(r["start"]), float(r["end"]), str(r.get("speaker_id") or "")) for r in lines]
            gaze = _gaze.check_clip(clip, faces=faces, speech=speech)
            if gaze.get("flagged"):
                report["advisory"].append("SPEAKER_LOOKS_AT_LENS:" + ",".join(
                    f"{r.get('speaker')}@{r.get('start')}" for r in gaze.get("runs") or []))
        except Exception:  # noqa: BLE001 - advisory only
            pass
    report["measured_cuts"] = measured_cuts
    report["planned_cuts"] = hc.planned_cut_times(block)
    return report


def main(argv: list[str] | None = None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("lines")
    a.add_argument("--clip", required=True)
    a.add_argument("--chunk-json", required=True, help="the unit's scene_chunk block (JSON file)")
    a.add_argument("--voice-cast", default="")
    a.add_argument("--language", default="zh")
    a = sub.add_parser("tail")
    a.add_argument("--image", required=True)
    a.add_argument("--state-json", required=True, help="JSON list of START-state facts (English)")
    args = ap.parse_args(argv)
    if args.cmd == "lines":
        block = json.loads(Path(args.chunk_json).read_text(encoding="utf-8"))
        cast = json.loads(Path(args.voice_cast).read_text(encoding="utf-8")) if args.voice_cast else {}
        print(json.dumps(line_qa(Path(args.clip), block, language=args.language, anchors=voice_anchors(cast)),
                         ensure_ascii=False))
    else:
        print(json.dumps(tail_check(Path(args.image), json.loads(Path(args.state_json).read_text(encoding="utf-8"))),
                         ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
