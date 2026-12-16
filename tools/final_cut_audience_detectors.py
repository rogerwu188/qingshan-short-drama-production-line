#!/usr/bin/env python3
"""FINAL-CUT-AUDIENCE-DETECTORS: objective audience-facing checks on a rendered episode.

Detectors (report §三 D, PLAN §D):
  hook_present        first ASR speech <= --hook-seconds OR a shot-cut spike (frame difference
                      minus its local motion baseline) >= --cut-threshold inside that window
  dialogue_coverage   ASR speech seconds / duration >= --min-coverage
  silence_gap_max     largest leading/inter-line gap <= --max-silent-run (action windows use
                      --max-silent-run-action)
  voice_distinctness  per-line F0 vs voice cast band + per-scene speaker collision (needs
                      --voice-cast and a speaker map; else UNVERIFIED)
  emotion_dynamics    delivery, not loudness (Roger 2026-10-30 seq=57 item 3): a plead|fear|threat line is
                      "delivered" when, against the same speaker's calm lines in this cut, it is >= +2 dB RMS, or
                      its F0 interquartile range is >= 1.25x, or its speech rate is >= 1.2x / <= 0.8x, or its
                      spectral centroid is >= 1.15x; PASS iff every speaker with >= 2 measurable emotive lines
                      (>= 0.8 s) has >= 70 % delivered.  The old +6 dB RMS rule stays as evidence
                      (legacy_rms_delta_db); it is unsatisfiable next to the (-18, -12) LUFS window rule.
  lexicon_violation   forbidden terms / non-canonical name spellings in ASR text, .ass subtitles
                      and RapidOCR of frames sampled every 2.5 s (needs --lexicon; else UNVERIFIED)
  mascot_in_story     OpenCV template match of --brand-dir first frames against story-segment
                      frames sampled every 1 s (needs --brand-dir and --story-segments; else UNVERIFIED)
  subtitle_asr_agreement  per-segment ASR read-back of the final mix vs the burned subtitle cues; a cue
                      matches when the ASR text inside [cue_start-1.5 s, cue_end+1.5 s] reaches character
                      similarity >= 0.8 after punctuation/whitespace normalisation; PASS iff >= 95 % of cues
                      match (Roger 2026-10-30, E12 screening: 8 garbled windows in the mix)
  loudness            ebur128 integrated within --release-lufs +-1, true peak <= --release-tp,
                      per-line window LUFS inside (-18, -12) and adjacent-line delta <= 6 LU
  state_machine / count_consistency / creature_locomotion  NOT_IMPLEMENTED (human review questions)

Every detector reports {status, measured, threshold, evidence}; a detector that lacked its
inputs is UNVERIFIED with a reason, never PASS.  Overall: FAIL if any FAIL, else UNVERIFIED if
any UNVERIFIED/NOT_IMPLEMENTED, else PASS.  ASR text is dropped from the output unless
--keep-asr-text is passed (evidence files may be committed).

The decision functions are pure so tests and the E04 regression fixture can drive them without
media; media access (ffmpeg, faster-whisper, cv2, RapidOCR) is imported lazily.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import unicodedata
from pathlib import Path
from typing import Any, Sequence

import sys as _sys
from pathlib import Path as _P
_sys.path.insert(0, str(_P(__file__).resolve().parents[1]))  # direct invocation: repo root on sys.path
from tools import dialogue_voice_metrics as dvm
from tools import voice_cast_gate as vcg

SCHEMA = "qingshan.final_cut_audience_detectors.v1"
GATE_ID = "FINAL-CUT-AUDIENCE-DETECTORS"

DETECTOR_ORDER = (
    "hook_present", "dialogue_coverage", "silence_gap_max", "voice_distinctness", "emotion_dynamics",
    "lexicon_violation", "mascot_in_story", "loudness", "subtitle_asr_agreement",
    "state_machine", "count_consistency", "creature_locomotion",
)
HUMAN_REVIEW_DETECTORS = ("state_machine", "count_consistency", "creature_locomotion")

DEFAULTS: dict[str, Any] = {
    "hook_seconds": 5.0,
    "cut_threshold": 25.0,          # 0-255 mean-abs grey difference spike
    "max_silent_run": 15.0,
    "max_silent_run_action": 25.0,
    "min_coverage": 0.35,
    "release_lufs": -14.0,
    "release_lufs_tolerance": 1.0,
    "release_tp": -1.0,
    "window_lufs_range": (-18.0, -12.0),
    # device 1101 E24 (2026-11-23): lines ~6 dB apart passed at 6.0.  The target is 3.0 LU between adjacent line
    # windows (S7 matches every line to -16 +- 1.5, tools/s7_audio_smoothing); a jump over the target is recorded
    # (``adjacent_deltas_over_target``), only one over adjacent_delta_block_lu fails (no new stop on the line)
    "adjacent_delta_max_lu": 3.0,
    "adjacent_delta_block_lu": 6.0,
    "mascot_score_threshold": 0.85,
    "ocr_every_seconds": 2.5,
    "mascot_every_seconds": 1.0,
    "ocr_min_confidence": 0.5,
    "speaker_map_tolerance_s": 0.6,
    "subtitle_match_similarity": 0.8,     # character-level similarity (difflib ratio) per cue
    "subtitle_match_window_s": 1.0,       # ASR words counted for a cue within [start-w, end+w] (word timestamps)
    "subtitle_agreement_min": 0.95,       # share of cues that must match
    "readback_asr_model": "small",            # large-v3 whole-file read-back took 2 h on an 8 GB machine (F2, 2026-10-30)
    "outside_cue_speech_max_s": 1.0,         # total seconds of speech heard OUTSIDE every subtitle cue window (babble)
}

STATUS_RANK = {"PASS": 0, "NOT_IMPLEMENTED": 1, "UNVERIFIED": 1, "FAIL": 2}


def detector(status: str, *, measured: Any = None, threshold: Any = None, evidence: Any = None,
             reason: str | None = None, failures: Sequence[str] | None = None) -> dict[str, Any]:
    row: dict[str, Any] = {"status": status, "measured": measured, "threshold": threshold,
                           "evidence": evidence if evidence is not None else {}}
    if reason:
        row["reason"] = reason
    if failures:
        row["failures"] = list(failures)
    return row


# --------------------------------------------------------------------------- pure decisions

def decide_hook(first_speech_s: float | None, max_cut_spike: float | None, *, hook_seconds: float,
                cut_threshold: float, max_frame_diff: float | None = None) -> dict[str, Any]:
    threshold = {"hook_seconds": hook_seconds, "cut_spike_threshold_0_255": cut_threshold}
    measured = {"first_speech_s": first_speech_s, "max_cut_spike": max_cut_spike, "max_frame_diff": max_frame_diff}
    if first_speech_s is None and max_cut_spike is None:
        return detector("UNVERIFIED", measured=measured, threshold=threshold, reason="no ASR and no frame analysis")
    fired: list[str] = []
    if first_speech_s is not None and first_speech_s <= hook_seconds:
        fired.append("dialogue")
    if max_cut_spike is not None and max_cut_spike >= cut_threshold:
        fired.append("shock_cut")
    evidence = {"fired": fired,
                "note": "dialogue = first ASR window starts inside the hook window; shock_cut = frame-difference "
                        "spike above local motion baseline (a hard cut), raw max frame difference reported for context"}
    if fired:
        return detector("PASS", measured=measured, threshold=threshold, evidence=evidence)
    return detector("FAIL", measured=measured, threshold=threshold, evidence=evidence,
                    failures=["HOOK_MISSING"])


def speech_seconds(segments: Sequence[dict[str, Any]]) -> float:
    total = 0.0
    for seg in segments:
        total += max(0.0, float(seg.get("end", 0.0)) - float(seg.get("start", 0.0)))
    return round(total, 3)


def decide_coverage(segments: Sequence[dict[str, Any]], duration_s: float | None, *, min_coverage: float) -> dict[str, Any]:
    if not duration_s or duration_s <= 0:
        return detector("UNVERIFIED", threshold={"min_coverage": min_coverage}, reason="duration unknown")
    speech = speech_seconds(segments)
    coverage = round(speech / float(duration_s), 4)
    measured = {"speech_seconds": speech, "duration_s": duration_s, "coverage": coverage, "lines": len(segments)}
    if coverage >= min_coverage:
        return detector("PASS", measured=measured, threshold={"min_coverage": min_coverage})
    return detector("FAIL", measured=measured, threshold={"min_coverage": min_coverage},
                    failures=[f"DIALOGUE_STARVATION:coverage={coverage}"])


def speech_gaps(segments: Sequence[dict[str, Any]], duration_s: float | None) -> list[dict[str, Any]]:
    """Leading, inter-line and trailing gaps between ASR windows."""
    rows = sorted(({"start": float(s["start"]), "end": float(s["end"])} for s in segments), key=lambda r: r["start"])
    gaps: list[dict[str, Any]] = []
    if not rows:
        if duration_s:
            gaps.append({"kind": "leading", "start": 0.0, "end": float(duration_s), "gap_s": round(float(duration_s), 3)})
        return gaps
    if rows[0]["start"] > 0:
        gaps.append({"kind": "leading", "start": 0.0, "end": rows[0]["start"], "gap_s": round(rows[0]["start"], 3)})
    for prev, nxt in zip(rows, rows[1:]):
        gap = nxt["start"] - prev["end"]
        if gap > 0:
            gaps.append({"kind": "between", "start": prev["end"], "end": nxt["start"], "gap_s": round(gap, 3)})
    if duration_s and float(duration_s) > rows[-1]["end"]:
        gaps.append({"kind": "trailing", "start": rows[-1]["end"], "end": float(duration_s),
                     "gap_s": round(float(duration_s) - rows[-1]["end"], 3)})
    return gaps


def _inside_windows(start: float, end: float, windows: Sequence[Sequence[float]] | None) -> bool:
    if not windows:
        return False
    mid = (start + end) / 2.0
    return any(float(w[0]) <= mid <= float(w[1]) for w in windows)


def decide_silence_gaps(segments: Sequence[dict[str, Any]], duration_s: float | None, *, max_run: float,
                        max_run_action: float, action_windows: Sequence[Sequence[float]] | None = None) -> dict[str, Any]:
    threshold = {"max_silent_run_s": max_run, "max_silent_run_action_s": max_run_action,
                 "action_windows": [list(map(float, w)) for w in (action_windows or [])]}
    if not segments and not duration_s:
        return detector("UNVERIFIED", threshold=threshold, reason="no ASR windows and no duration")
    gaps = speech_gaps(segments, duration_s)
    judged = [g for g in gaps if g["kind"] != "trailing"]   # the end card / outro is not a dialogue starvation
    failures: list[str] = []
    for gap in judged:
        limit = max_run_action if _inside_windows(gap["start"], gap["end"], action_windows) else max_run
        gap["limit_s"] = limit
        if gap["gap_s"] > limit:
            failures.append(f"SILENT_RUN:{gap['start']:.1f}-{gap['end']:.1f}:{gap['gap_s']:.1f}s>{limit:g}s")
    largest = max((g["gap_s"] for g in judged), default=0.0)
    largest_gap = max(judged, key=lambda g: g["gap_s"]) if judged else None
    measured = {"largest_gap_s": largest, "largest_gap": largest_gap,
                "gaps_over_limit": len(failures), "trailing_gap_s": next((g["gap_s"] for g in gaps if g["kind"] == "trailing"), 0.0)}
    evidence = {"gaps": sorted(judged, key=lambda g: -g["gap_s"])[:10]}
    if failures:
        return detector("FAIL", measured=measured, threshold=threshold, evidence=evidence, failures=failures)
    return detector("PASS", measured=measured, threshold=threshold, evidence=evidence)


def decide_voice_distinctness(cast: dict[str, Any] | None, segments: Sequence[dict[str, Any]]) -> dict[str, Any]:
    if not cast:
        return detector("UNVERIFIED", reason="no --voice-cast supplied")
    if not any(seg.get("speaker") for seg in segments):
        return detector("UNVERIFIED", reason="no speaker attribution (supply --speaker-map)")
    result = vcg.postcheck(cast, segments)
    measured = result.get("measurements") or {}
    row = detector(result["status"], measured={k: v for k, v in measured.items() if k != "lines"},
                   threshold={"band": "voice_cast f0_band_hz per speaker", "collision_ratio": vcg.COLLISION_RATIO},
                   evidence={"lines": measured.get("lines", []), "unverified": result.get("unverified", [])},
                   failures=result.get("failures"))
    if result["status"] == "UNVERIFIED":
        row["reason"] = ";".join(result.get("unverified", [])) or "voice cast gate could not decide"
    return row


# ---- emotion delivery (Roger 2026-10-30 seq=57 item 3: rule delegated to the operator) -------------------------
EMOTIVE_EMOTIONS = frozenset({"threat", "plead", "fear"})
EMOTION_MIN_LINE_S = 0.8            # shorter windows give < 3 voiced frames of F0 and a meaningless rate
EMOTION_MIN_EMOTIVE_LINES = 2       # one line is an anecdote; a speaker is judged from two or more
EMOTION_RMS_DELTA_DB = 2.0          # 2 dB: clearly audible step (JND ~1 dB) that still fits inside the 6 LU
                                    # per-line window band, unlike the old +6 dB which cannot
EMOTION_F0_IQR_RATIO = 1.25         # aroused speech widens pitch movement by 20-30 % (Scherer-style arousal
                                    # findings); 25 % is above the 10-15 % run-to-run jitter of the estimator
EMOTION_RATE_FAST_RATIO = 1.2       # tempo JND is 10-15 %; 20 % faster (pressing) or 20 % slower
EMOTION_RATE_SLOW_RATIO = 0.8       # (menacing, clipped) is a change a listener registers as intent
EMOTION_CENTROID_RATIO = 1.15       # pressed/tense phonation lifts spectral energy; 15 % (~1.2 dB tilt) is
                                    # above the per-line centroid scatter of one speaker reading calmly
EMOTION_DELIVERED_SHARE_MIN = 0.70  # 7 of 10 emotive lines must read as emotive; allows a few flat deliveries
                                    # without letting a flat scene pass
_CJK_OR_WORD = re.compile(r"[\u3400-\u9fff]|[A-Za-z0-9]+(?:['\u2019][A-Za-z0-9]+)*")  # a contraction is one word


def speech_rate_cps(text: str | None, duration_s: float | None) -> float | None:
    """Characters (CJK ideographs; a latin word counts as one) per second of the window."""
    if not text or not duration_s or float(duration_s) <= 0:
        return None
    n = len(_CJK_OR_WORD.findall(str(text)))
    return round(n / float(duration_s), 3) if n else None


def _median(values: list[float]) -> float | None:
    vals = [float(v) for v in values if v is not None]
    if not vals:
        return None
    vals.sort()
    mid = len(vals) // 2
    return round(vals[mid] if len(vals) % 2 else (vals[mid - 1] + vals[mid]) / 2.0, 3)


def decide_emotion_dynamics(segments: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """Emotive lines must be *delivered* differently from the speaker's calm lines in the same cut.

    Why not loudness alone: the previous rule (plead|fear|threat >= +6 dB RMS over calm) collided with the
    release rule that every line window sits in (-18, -12) LUFS with <= 6 LU between neighbours; F4 (2026-10-30)
    showed no mix can satisfy both.  Delivery is multi-cue: a threat can be louder, or pitch-mobile, or pressed
    (faster) / clipped (slower), or brighter.  Per speaker the calm median of each cue is the baseline; an
    emotive line is DELIVERED when any one cue clears its ratio (constants above, each with its reason).
    Judgement: speakers with >= EMOTION_MIN_EMOTIVE_LINES measurable emotive lines (>= EMOTION_MIN_LINE_S and a
    calm baseline for at least one cue) must have >= EMOTION_DELIVERED_SHARE_MIN delivered; shorter lines are
    reported as unmeasurable and excluded from the denominator.  PASS iff every judged speaker passes;
    UNVERIFIED when nobody can be judged.  The legacy +6 dB delta is reported per line as evidence."""
    if not any(seg.get("emotion") for seg in segments):
        return detector("UNVERIFIED", reason="no emotion annotation (supply --speaker-map / windows with emotion)")
    threshold = {"rms_delta_db_min": EMOTION_RMS_DELTA_DB, "f0_iqr_ratio_min": EMOTION_F0_IQR_RATIO,
                 "rate_fast_ratio_min": EMOTION_RATE_FAST_RATIO, "rate_slow_ratio_max": EMOTION_RATE_SLOW_RATIO,
                 "centroid_ratio_min": EMOTION_CENTROID_RATIO, "delivered_share_min": EMOTION_DELIVERED_SHARE_MIN,
                 "min_line_s": EMOTION_MIN_LINE_S, "min_emotive_lines": EMOTION_MIN_EMOTIVE_LINES,
                 "emotive": sorted(EMOTIVE_EMOTIONS), "legacy_rms_delta_db": vcg.EMOTION_DELTA_DB}
    by_speaker: dict[str, list[dict[str, Any]]] = {}
    for seg in segments:
        if seg.get("speaker") and seg.get("emotion"):
            by_speaker.setdefault(str(seg["speaker"]), []).append(seg)
    speakers: dict[str, Any] = {}
    lines: list[dict[str, Any]] = []
    failures: list[str] = []
    unmeasurable: list[dict[str, Any]] = []
    judged = 0
    for speaker, rows in sorted(by_speaker.items()):
        def dur(r: dict[str, Any]) -> float:
            d = r.get("duration_s")
            return float(d) if d is not None else float(r.get("end", 0)) - float(r.get("start", 0))
        calm_all = [r for r in rows if str(r["emotion"]).lower() == "calm"]
        calm = [r for r in calm_all if dur(r) >= EMOTION_MIN_LINE_S]      # pitch/rate/brightness need length
        base = {"rms_dbfs": _median([r.get("rms_dbfs") for r in calm_all]),  # level is valid on any length
                "f0_iqr_hz": _median([r.get("f0_iqr_hz") for r in calm]),
                "rate_cps": _median([r.get("speech_rate_cps") if r.get("speech_rate_cps") is not None
                                     else speech_rate_cps(r.get("text"), dur(r)) for r in calm]),
                "centroid_hz": _median([r.get("spectral_centroid_hz") for r in calm])}
        emotive = [r for r in rows if str(r["emotion"]).lower() in EMOTIVE_EMOTIONS]
        measurable: list[dict[str, Any]] = []
        for r in emotive:
            if dur(r) < EMOTION_MIN_LINE_S:
                unmeasurable.append({"speaker": speaker, "start": r.get("start"), "duration_s": round(dur(r), 3),
                                     "reason": "SHORTER_THAN_MIN_LINE"})
                continue
            measurable.append(r)
        delivered = 0
        for r in measurable:
            rate = r.get("speech_rate_cps") if r.get("speech_rate_cps") is not None else speech_rate_cps(r.get("text"), dur(r))
            cues: dict[str, Any] = {}
            if r.get("rms_dbfs") is not None and base["rms_dbfs"] is not None:
                cues["rms_delta_db"] = round(float(r["rms_dbfs"]) - base["rms_dbfs"], 2)
            if r.get("f0_iqr_hz") is not None and base["f0_iqr_hz"]:
                cues["f0_iqr_ratio"] = round(float(r["f0_iqr_hz"]) / base["f0_iqr_hz"], 3)
            if rate is not None and base["rate_cps"]:
                cues["rate_ratio"] = round(float(rate) / base["rate_cps"], 3)
            if r.get("spectral_centroid_hz") is not None and base["centroid_hz"]:
                cues["centroid_ratio"] = round(float(r["spectral_centroid_hz"]) / base["centroid_hz"], 3)
            carried = [name for name, ok in (
                ("rms", cues.get("rms_delta_db") is not None and cues["rms_delta_db"] >= EMOTION_RMS_DELTA_DB),
                ("f0_iqr", cues.get("f0_iqr_ratio") is not None and cues["f0_iqr_ratio"] >= EMOTION_F0_IQR_RATIO),
                ("rate", cues.get("rate_ratio") is not None and (cues["rate_ratio"] >= EMOTION_RATE_FAST_RATIO
                                                                 or cues["rate_ratio"] <= EMOTION_RATE_SLOW_RATIO)),
                ("centroid", cues.get("centroid_ratio") is not None and cues["centroid_ratio"] >= EMOTION_CENTROID_RATIO),
            ) if ok]
            if not cues:
                unmeasurable.append({"speaker": speaker, "start": r.get("start"), "reason": "NO_CALM_BASELINE_OR_NO_CUES"})
                continue
            ok = bool(carried)
            delivered += 1 if ok else 0
            lines.append({"speaker": speaker, "start": r.get("start"), "emotion": str(r["emotion"]).lower(),
                          "duration_s": round(dur(r), 3), "delivered": ok, "carried_by": carried, **cues,
                          "legacy_rms_delta_db": cues.get("rms_delta_db")})
            if not ok:
                failures.append(f"FLAT_LINE:{speaker}:{round(float(r.get('start') or 0), 1)}")
        counted = [l for l in lines if l["speaker"] == speaker]
        row = {"calm_lines": len(calm_all), "calm_lines_measurable": len(calm), "calm_baseline": base, "emotive_lines": len(emotive),
               "measurable": len(counted), "delivered": delivered,
               "delivered_share": round(delivered / len(counted), 3) if counted else None}
        if len(counted) >= EMOTION_MIN_EMOTIVE_LINES:
            judged += 1
            row["judged"] = True
            row["pass"] = row["delivered_share"] >= EMOTION_DELIVERED_SHARE_MIN
            if not row["pass"]:
                failures.insert(0, f"FLAT_DELIVERY:{speaker}:{row['delivered_share']}")
        else:
            row["judged"] = False
        speakers[speaker] = row
    measured = {"speakers": speakers, "judged_speakers": judged,
                "emotive_lines_measurable": len(lines), "emotive_lines_delivered": sum(1 for l in lines if l["delivered"]),
                "unmeasurable_lines": len(unmeasurable),
                "calm_baseline_dbfs": {sp: row["calm_baseline"]["rms_dbfs"] for sp, row in speakers.items()}}
    evidence = {"lines": lines, "unmeasurable": unmeasurable,
                "legacy_rule": "plead|fear|threat >= +6 dB RMS over calm (reported per line as legacy_rms_delta_db)"}
    if judged == 0:
        return detector("UNVERIFIED", measured=measured, threshold=threshold, evidence=evidence,
                        reason="no speaker with >= 2 measurable emotive lines and a calm baseline")
    speaker_fails = [f for f in failures if f.startswith("FLAT_DELIVERY:")]
    if speaker_fails:
        return detector("FAIL", measured=measured, threshold=threshold, evidence=evidence, failures=failures)
    return detector("PASS", measured=measured, threshold=threshold, evidence=evidence)


_KEEP = {"Lo", "Ll", "Lu", "Nd", "Nl", "No"}


def normalise_text(text: str) -> str:
    """Pinyin-free normalisation: NFKC, lower case, keep only letters/digits (drops spaces & punctuation)."""
    folded = unicodedata.normalize("NFKC", str(text or "")).lower()
    return "".join(ch for ch in folded if unicodedata.category(ch) in _KEEP)


def decide_lexicon(lexicon: dict[str, Any] | None, *, asr_texts: Sequence[dict[str, Any]] | None,
                   subtitle_texts: Sequence[str] | None, ocr_texts: Sequence[dict[str, Any]] | None) -> dict[str, Any]:
    """``asr_texts``/``ocr_texts`` rows: {time, text}. Only the matched term (never the text) is written to evidence."""
    if not lexicon:
        return detector("UNVERIFIED", reason="no --lexicon supplied")
    forbidden = [str(t) for t in (lexicon.get("forbidden_terms") or []) if str(t).strip()]
    variants: dict[str, str] = {}
    for canonical, alts in (lexicon.get("canonical_names") or {}).items():
        for alt in alts or []:
            if str(alt) and str(alt) != str(canonical):
                variants[str(alt)] = str(canonical)
    if asr_texts is None and subtitle_texts is None and ocr_texts is None:
        return detector("UNVERIFIED", threshold={"forbidden_terms": len(forbidden), "name_variants": len(variants)},
                        reason="no ASR text, subtitles or OCR available")
    hits: list[dict[str, Any]] = []
    visible_terms: set[str] = set()
    for source, rows in (("subtitle", [{"text": t} for t in (subtitle_texts or [])]), ("ocr", list(ocr_texts or []))):
        for row in rows:
            norm = normalise_text(row.get("text", ""))
            for term in forbidden:
                if normalise_text(term) and normalise_text(term) in norm:
                    hits.append({"source": source, "kind": "forbidden_term", "term": term, "time": row.get("time")})
                    visible_terms.add(term)
            for alt, canonical in variants.items():
                if normalise_text(alt) in norm:
                    hits.append({"source": source, "kind": "name_variant", "term": alt, "canonical": canonical,
                                 "time": row.get("time")})
    for row in asr_texts or []:
        norm = normalise_text(row.get("text", ""))
        for term in forbidden:
            key = normalise_text(term)
            if key and key in norm:
                hits.append({"source": "asr", "kind": "forbidden_term", "term": term, "time": row.get("start", row.get("time")),
                             "asr_only": term not in visible_terms})
    failures: list[str] = []
    for hit in hits:
        if hit["kind"] == "forbidden_term":
            code = f"LEXICON_FORBIDDEN:{hit['term']}:{hit['source']}"
        else:
            code = f"NAME_VARIANT:{hit['term']}:{hit['source']}"
        if code not in failures:
            failures.append(code)
    measured = {"hits": len(hits), "asr_windows": len(asr_texts or []), "subtitle_lines": len(subtitle_texts or []),
                "ocr_frames": len(ocr_texts or [])}
    threshold = {"forbidden_terms": len(forbidden), "name_variants": len(variants),
                 "note": "ASR compared after pinyin-free normalisation (exact substring); name variants judged on visible text only"}
    if failures:
        return detector("FAIL", measured=measured, threshold=threshold, evidence={"hits": hits}, failures=failures)
    return detector("PASS", measured=measured, threshold=threshold, evidence={"hits": hits})


def decide_mascot(scores: Sequence[dict[str, Any]] | None, *, threshold: float, brand_available: bool,
                  story_available: bool) -> dict[str, Any]:
    if not brand_available:
        return detector("UNVERIFIED", threshold={"score": threshold}, reason="no --brand-dir supplied")
    if not story_available:
        return detector("UNVERIFIED", threshold={"score": threshold}, reason="no --story-segments supplied")
    if scores is None:
        return detector("UNVERIFIED", threshold={"score": threshold}, reason="no frames sampled")
    hits = [s for s in scores if float(s.get("score", 0.0)) >= threshold]
    best = max((float(s.get("score", 0.0)) for s in scores), default=0.0)
    measured = {"frames": len(scores), "best_score": round(best, 4), "hits": len(hits)}
    if hits:
        return detector("FAIL", measured=measured, threshold={"score": threshold}, evidence={"hits": hits[:20]},
                        failures=[f"MASCOT_IN_STORY:{h['template']}:{float(h['time']):.1f}" for h in hits[:20]])
    return detector("PASS", measured=measured, threshold={"score": threshold}, evidence={"top": sorted(scores, key=lambda s: -float(s.get("score", 0.0)))[:5]})


_SUBTITLE_NORMALISE = re.compile(r"[\s\u3000,.;:!?，。！？；：、…「」『』“”\"'()（）\[\]【】<>《》—\-~·"
                                 r"\u2000-\u206f\u3001-\u303f\ufe10-\ufe1f\ufe30-\ufe6b\uff00-\uff0f\uff1a-\uff20\uff3b-\uff40\uff5b-\uff65]+")


_T2S = None


def _to_simplified(text: str) -> str:
    """Traditional -> simplified (whisper emits 繁體 on some windows); identity when OpenCC is absent."""
    global _T2S
    if _T2S is None:
        try:
            from opencc import OpenCC  # optional
            _T2S = OpenCC("t2s")
        except Exception:  # noqa: BLE001
            _T2S = False
    if _T2S:
        return _T2S.convert(text)
    try:  # vendored character table when OpenCC is absent (0899 E20 2026-11-30)
        from tools import lang_profile as _lang  # noqa: PLC0415
    except ImportError:  # pragma: no cover - flat tools/ on sys.path
        import lang_profile as _lang  # type: ignore  # noqa: PLC0415
    return _lang.t2s(text)


def normalise_subtitle_text(text: str, language: str = "zh") -> str:
    """Punctuation/whitespace-free, lower-cased, simplified-script text for character-level comparison.

    Japanese / Korean (2026-11-18): never traditional -> simplified (it would rewrite Japanese kanji);
    Japanese katakana is folded to hiragana so a script choice of the ASR is not a mismatch.  Spanish
    (2026-12-14): accents / tildes folded (ASR and writer disagree on "esta" / "está"), ¿ ¡ dropped."""
    if language in ("en", "es"):
        value = unicodedata.normalize("NFKD", str(text or ""))
        value = "".join(ch for ch in value if not unicodedata.combining(ch))
        return re.sub(r"[\W_]+", "", value).lower()
    if language in ("ja", "ko"):
        value = _SUBTITLE_NORMALISE.sub("", str(text or "")).lower()
        if language == "ja":
            value = "".join(chr(ord(ch) - 0x60) if "\u30a1" <= ch <= "\u30f6" else ch for ch in value)
        return value
    return _to_simplified(_SUBTITLE_NORMALISE.sub("", str(text or ""))).lower()


def _pinyin(text: str) -> list[str]:
    """Toneless pinyin syllables (ASR confusions are homophones: 微甜/威田, 赤霞城/赤峡城); [] without pypinyin."""
    try:
        from pypinyin import lazy_pinyin  # optional
    except Exception:  # noqa: BLE001
        return []
    return [str(x) for x in lazy_pinyin(text)]


def _ass_time(value: str) -> float:
    h, m, s = value.strip().split(":")
    return int(h) * 3600 + int(m) * 60 + float(s)


def parse_ass_cues(path: Path) -> list[dict[str, Any]]:
    """[{start, end, text}] for every Dialogue line of an .ass file (tags removed, \\N -> space)."""
    cues: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if not line.startswith("Dialogue:"):
            continue
        parts = line.split(",", 9)
        if len(parts) < 10:
            continue
        text = _ASS_TAG.sub("", parts[9]).replace("\\N", " ").replace("\\n", " ").strip()
        if not text:
            continue
        try:
            cues.append({"start": _ass_time(parts[1]), "end": _ass_time(parts[2]), "text": text})
        except ValueError:
            continue
    return cues


def _readback_words(segments: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """Flatten ASR segments into timed tokens; a segment without word timestamps becomes one token."""
    words: list[dict[str, Any]] = []
    for seg in segments:
        rows = seg.get("words") or []
        if rows:
            for w in rows:
                text = str(w.get("w") if "w" in w else w.get("word") or "")
                start = w.get("s", w.get("start"))
                end = w.get("e", w.get("end"))
                if text and start is not None and end is not None:
                    words.append({"text": text, "start": float(start), "end": float(end)})
        elif seg.get("text") and seg.get("start") is not None and seg.get("end") is not None:
            words.append({"text": str(seg["text"]), "start": float(seg["start"]), "end": float(seg["end"])})
    return sorted(words, key=lambda w: w["start"])


# whisper boilerplate / platform credits it emits on music, noise or silence (same list the nalu
# post-generation QA runner strips); never counted as speech heard
ASR_HALLUCINATION_PATTERNS = ("字幕", "by索", "索兰娅", "独播", "YoYo", "Television", "Amara", "点赞", "订阅", "转发",
                              "打赏", "明镜", "优优", "字幕组", "subtitles by")
_SPEECHLIKE = re.compile(r"[\u3400-\u9fff\u3040-\u30ff\uac00-\ud7a3A-Za-z]")


READBACK_PROMPT_ZH = "以下是普通话对白，简体中文。"
READBACK_NO_SPEECH_PROB_MAX = 0.6      # whisper's own no-speech estimate for the window
READBACK_AVG_LOGPROB_MIN = -1.0        # below this the segment is noise/music decoded as words


def is_asr_hallucination(text: str) -> bool:
    low = str(text or "").lower()
    if normalise_subtitle_text(low) and normalise_subtitle_text(low) in normalise_subtitle_text(READBACK_PROMPT_ZH):
        return True                     # the decoder prompt echoed back
    return any(p.lower() in low for p in ASR_HALLUCINATION_PATTERNS)


def readback_segment_is_speech(seg: dict[str, Any]) -> bool:
    """Segment-level filter: drop whisper boilerplate, prompt echoes and low-confidence music/noise decodes.
    Applied per SEGMENT (a boilerplate sentence is only recognisable whole, never token by token)."""
    text = str(seg.get("text") or "")
    if not text.strip() or is_asr_hallucination(text):
        return False
    try:
        no_speech = float(seg.get("no_speech_prob") or 0.0)
        logprob = float(seg.get("avg_logprob") if seg.get("avg_logprob") is not None else 0.0)
    except (TypeError, ValueError):
        return True
    # whisper's own rule: a segment is silence/noise only when BOTH say so.  Under an ambient bed the
    # no-speech estimate alone sits at 0.6–0.7 on perfectly clear, confidently decoded lines (E12: whole
    # 25 s stretches of dialogue were dropped with no_speech 0.68 / logprob -0.22).
    if no_speech > READBACK_NO_SPEECH_PROB_MAX and logprob < READBACK_AVG_LOGPROB_MIN:
        return False
    if no_speech > 0.95:
        return False
    return True


def _seq_similarity(expected: Sequence[Any], heard: Sequence[Any]) -> float:
    """max(whole ratio, longest-common-block coverage, partial ratio).

    The partial ratio is the best difflib ratio of the cue against any heard sub-sequence of the cue's own
    length (rapidfuzz's partial_ratio idea): a read-back window legitimately holds the neighbouring lines'
    words too, and a dropped particle (被/是) must not zero a whole line the way one long block does."""
    import difflib
    matcher = difflib.SequenceMatcher(None, expected, heard)
    ratio = matcher.ratio()
    block = matcher.find_longest_match(0, len(expected), 0, len(heard))
    coverage = block.size / len(expected)
    best_partial = 0.0
    n = len(expected)
    if n and len(heard) > n:
        for start in range(0, len(heard) - n + 1):
            window = heard[start:start + n]
            r = difflib.SequenceMatcher(None, expected, window).ratio()
            if r > best_partial:
                best_partial = r
                if best_partial >= 0.999:
                    break
    else:
        best_partial = ratio
    return max(ratio, coverage, best_partial)


def cue_similarity(expected: str, heard: str, language: str = "zh") -> float:
    """Similarity of a subtitle cue to what was heard around it, 0..1.

    Characters and toneless pinyin are both compared and the better one counts: whisper's confusions on
    this material are homophones (微甜→威田, 赤霞城→赤峡城), which a listener hears as the right line, while
    gibberish or English (Roger's complaint) matches on neither.  Each comparison is max(difflib ratio,
    longest-common-substring coverage of the cue): the coverage term keeps a cue that is one of two lines
    inside the same read-back window from scoring low for a reason that is not a speech defect."""
    if not expected:
        return 1.0
    if not heard:
        return 0.0
    score = _seq_similarity(expected, heard)
    if language in ("en", "ja", "ko", "es"):  # pinyin homophones are a Chinese rescue only
        return round(score, 3)
    pe, ph = _pinyin(expected), _pinyin(heard)
    if pe and ph:
        score = max(score, _seq_similarity(pe, ph))
    return round(score, 3)


def decide_subtitle_agreement(cues: Sequence[dict[str, Any]] | None, readback: Sequence[dict[str, Any]] | None, *,
                              similarity: float, window_s: float, min_agreement: float,
                              outside_max_s: float = 1.0, language: str = "zh") -> dict[str, Any]:
    """Sentence-by-sentence agreement between the burned subtitles and an ASR read-back of the final mix.

    Metric A (what the subtitle promises is heard): for each cue, the read-back tokens whose midpoint lies in
    [start-window, end+window] are concatenated; the cue matches when cue_similarity(norm(cue), norm(heard))
    >= ``similarity`` (0.8).  Agreement = matched / cues; needs >= ``min_agreement`` (0.95).
    Metric B (what is heard that no subtitle promises — H3 babble on silent beats, F2 2026-10-30): speech-like
    read-back tokens whose midpoint lies outside every cue window, summed in seconds; needs <= ``outside_max_s``.
    Whisper boilerplate (ASR_HALLUCINATION_PATTERNS) is dropped from both metrics.  An empty read-back window
    is a non-match (the line was not heard), never excluded from the count.  PASS iff A and B both hold."""
    threshold = {"similarity_min": similarity, "window_s": window_s, "agreement_min": min_agreement,
                 "outside_cue_speech_max_s": outside_max_s,
                 "metric": "A: max(difflib ratio, longest-common-substring coverage) on punctuation/whitespace-free text, "
                           "tokens within ±window of the cue; B: seconds of speech-like tokens outside every cue window"}
    if not cues:
        return detector("UNVERIFIED", threshold=threshold, reason="no subtitle cues")
    if readback is None:
        return detector("UNVERIFIED", threshold=threshold, reason="no ASR read-back of the final mix")
    kept_segments = [seg for seg in readback if readback_segment_is_speech(seg)]
    words = [w for w in _readback_words(kept_segments) if not is_asr_hallucination(w["text"])]
    dropped_segments = len(readback) - len(kept_segments)
    rows: list[dict[str, Any]] = []
    matched = 0
    covered = [False] * len(words)
    for cue in cues:
        lo, hi = float(cue["start"]) - window_s, float(cue["end"]) + window_s
        picked = [i for i, w in enumerate(words) if lo <= (w["start"] + w["end"]) / 2 <= hi]
        for i in picked:
            covered[i] = True
        heard = "".join(words[i]["text"] for i in picked)
        expected = normalise_subtitle_text(cue["text"], language)
        got = normalise_subtitle_text(heard, language)
        ratio = cue_similarity(expected, got, language)
        ok = ratio >= similarity
        matched += 1 if ok else 0
        rows.append({"start": round(float(cue["start"]), 2), "end": round(float(cue["end"]), 2), "similarity": ratio,
                     "match": ok, "subtitle": cue["text"], "heard": heard})
    outside = [w for w, c in zip(words, covered) if not c and _SPEECHLIKE.search(w["text"])]
    outside_s = round(sum(max(0.0, w["end"] - w["start"]) for w in outside), 2)
    # group the outside tokens into runs (<= 0.6 s apart) so the evidence names the babble windows
    runs: list[dict[str, Any]] = []
    for w in outside:
        if runs and w["start"] - runs[-1]["end"] <= 0.6:
            runs[-1]["end"] = max(runs[-1]["end"], w["end"])
            runs[-1]["text"] += w["text"]
        else:
            runs.append({"start": round(w["start"], 2), "end": w["end"], "text": w["text"]})
    for r in runs:
        r["end"] = round(r["end"], 2)
        r["seconds"] = round(r["end"] - r["start"], 2)
    agreement = round(matched / len(cues), 4)
    failing = [r for r in rows if not r["match"]]
    measured = {"cues": len(cues), "matched": matched, "agreement": agreement, "readback_tokens": len(words),
                "readback_segments_dropped_as_noise": dropped_segments,
                "speech_outside_cues_seconds": outside_s, "speech_outside_cues_runs": len(runs)}
    failures = [f"SUBTITLE_ASR_MISMATCH:{r['start']}:{r['similarity']}" for r in failing]
    evidence = {"failing_lines": failing, "lines": rows, "speech_outside_cues": runs[:50]}
    if agreement < min_agreement:
        failures = [f"SUBTITLE_ASR_AGREEMENT:{agreement}"] + failures
    if outside_s > outside_max_s:
        failures = failures + [f"SPEECH_OUTSIDE_SUBTITLES:{outside_s}s"] + \
            [f"SPEECH_OUTSIDE_SUBTITLES_RUN:{r['start']}-{r['end']}" for r in runs[:20]]
    if agreement >= min_agreement and outside_s <= outside_max_s:
        return detector("PASS", measured=measured, threshold=threshold, evidence=evidence)
    return detector("FAIL", measured=measured, threshold=threshold, evidence=evidence, failures=failures)


READBACK_SR = 16000


def _ffmpeg_bin() -> str:
    import shutil
    return os.environ.get("FFMPEG_BIN") or shutil.which("ffmpeg") or "ffmpeg"


def _decode_mono16k(media: Path) -> Any:
    """Whole mix as float32 mono 16 kHz (one ffmpeg decode; slices are handed to whisper per segment)."""
    import subprocess
    import numpy as np
    raw = subprocess.run([_ffmpeg_bin(), "-v", "error", "-i", str(media), "-vn", "-ac", "1", "-ar", str(READBACK_SR),
                          "-f", "f32le", "-"], check=True, capture_output=True).stdout
    return np.frombuffer(raw, dtype=np.float32)


def _segment_rows(segments: Any, offset: float) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for seg in segments:
        rows.append({"start": round(float(seg.start) + offset, 3), "end": round(float(seg.end) + offset, 3),
                     "text": str(seg.text or "").strip(),
                     "avg_logprob": round(float(getattr(seg, "avg_logprob", 0.0) or 0.0), 3),
                     "no_speech_prob": round(float(getattr(seg, "no_speech_prob", 0.0) or 0.0), 3),
                     "words": [{"w": str(w.word), "s": round(float(w.start) + offset, 3), "e": round(float(w.end) + offset, 3),
                                "p": round(float(w.probability), 3)} for w in (seg.words or [])]})
    return rows


def readback_transcribe(media: Path, *, model: str, language: str = "zh",
                        windows: Sequence[Sequence[float]] | None = None,
                        on_window_done: Any = None) -> list[dict[str, Any]]:
    """faster-whisper read-back of the final mix with word timestamps (no VAD: silence is measured, not skipped).

    With ``windows`` (release-timeline segments) the mix is decoded once and transcribed window by window with
    absolute timestamps; ``on_window_done(index, rows_so_far)`` lets the caller persist progress after every
    window (F2 2026-10-30: a whole-file large-v3 pass ran 2 h on an 8 GB machine and left no cache when
    killed).  Without windows the whole file is transcribed in one call."""
    from faster_whisper import WhisperModel  # lazy: optional dependency

    engine = WhisperModel(model, device="cpu", compute_type="int8")
    # bias the decoder to simplified-script Mandarin dialogue (whisper otherwise drifts into 繁體 per window);
    # silero VAD keeps the decoder off music/ambience (the bed) where it invents boilerplate, speech-like babble
    # still passes the VAD and is measured; no carry-over between windows (hallucination chains)
    prompt = READBACK_PROMPT_ZH if language == "zh" else None
    opts = dict(language=language, word_timestamps=True, vad_filter=True,
                vad_parameters={"min_silence_duration_ms": 300, "speech_pad_ms": 200}, beam_size=5,
                initial_prompt=prompt, condition_on_previous_text=False)
    if not windows:
        segments, _info = engine.transcribe(str(media), **opts)
        return _segment_rows(segments, 0.0)
    audio = _decode_mono16k(media)
    rows: list[dict[str, Any]] = []
    for index, (start, end) in enumerate(windows):
        lo, hi = max(0, int(float(start) * READBACK_SR)), min(len(audio), int(float(end) * READBACK_SR))
        if hi - lo < READBACK_SR // 10:
            continue
        segments, _info = engine.transcribe(audio[lo:hi], **opts)
        rows.extend(_segment_rows(segments, float(start)))
        if on_window_done is not None:
            on_window_done(index, rows)
    return rows


READBACK_CHUNK_MIN_S = 25.0


def group_readback_windows(windows: Sequence[Sequence[float]] | None, min_s: float = READBACK_CHUNK_MIN_S) -> list[list[float]]:
    """Merge consecutive release segments into chunks of >= ``min_s`` seconds.

    Whisper decodes a 4–7 s unit window badly (no context: it echoed the previous unit's tail and dropped the
    second line of E12 VU-036), while the same 12 s read as one piece came out in order and complete.  Chunks
    of ~25–35 s keep context, stay small enough for the incremental cache, and never split a unit."""
    if not windows:
        return []
    rows = sorted([float(a), float(b)] for a, b in windows if float(b) > float(a))
    chunks: list[list[float]] = []
    for a, b in rows:
        if chunks and (chunks[-1][1] - chunks[-1][0]) < min_s and a <= chunks[-1][1] + 0.5:
            chunks[-1][1] = max(chunks[-1][1], b)
        else:
            chunks.append([a, b])
    return chunks


def load_or_run_readback(media: Path, cache: Path | None, *, model: str,
                         windows: Sequence[Sequence[float]] | None = None,
                         language: str = "zh") -> tuple[list[dict[str, Any]], str]:
    """Reuse a cached read-back bound to this media's sha256; otherwise transcribe (per chunk of release
    segments when given) and write the cache incrementally, so a killed run resumes from the last finished chunk."""
    windows = group_readback_windows(windows) if windows else None
    sha = dvm.media_sha256(media)
    payload: Any = None
    if cache and cache.is_file():
        try:
            payload = json.loads(cache.read_text(encoding="utf-8"))
        except ValueError:
            payload = None
        if language == "en" and isinstance(payload, dict) and payload.get("language") != "en":
            payload = None  # read back as Chinese before 2026-12-16
        if isinstance(payload, dict) and payload.get("media_sha256") == sha and isinstance(payload.get("segments"), list) \
                and not payload.get("partial"):
            return payload["segments"], f"readback_cache:{cache.name}"
        if isinstance(payload, list):   # a bare segment list is accepted only when the caller vouches for it
            return payload, f"readback_json:{cache.name}"
    resume_from = 0
    rows_prefix: list[dict[str, Any]] = []
    if (isinstance(payload, dict) and payload.get("partial") and payload.get("media_sha256") == sha
            and payload.get("model") == model and windows and payload.get("windows_done") is not None
            and payload.get("window_count") == len(windows)):
        resume_from = int(payload["windows_done"])
        rows_prefix = list(payload.get("segments") or [])

    def _persist(done_index: int, rows: list[dict[str, Any]], partial: bool) -> None:
        if not cache:
            return
        cache.parent.mkdir(parents=True, exist_ok=True)
        tmp = cache.with_name(cache.name + ".tmp")
        tmp.write_text(json.dumps({"schema": "qingshan.final_cut_readback_asr.v1", "media": media.name, "media_sha256": sha,
                                   **({"language": language} if language != "zh" else {}),
                                   "model": model, "partial": partial, "windows_done": done_index + 1 if partial else None,
                                   "window_count": len(windows) if windows else None,
                                   "segments": rows_prefix + rows}, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        tmp.replace(cache)

    todo = list(windows)[resume_from:] if windows else None
    segments = readback_transcribe(media, model=model, windows=todo,
                                   **({"language": language} if language != "zh" else {}),
                                   on_window_done=(lambda i, rows: _persist(resume_from + i, rows, True)) if todo else None)
    _persist(len(windows) - 1 if windows else 0, segments, False)
    segments = rows_prefix + segments
    return segments, f"faster_whisper:{model}" + (f":resumed_from_window_{resume_from}" if resume_from else "")


def decide_loudness(integrated_lufs: float | None, true_peak_dbtp: float | None, window_lufs: Sequence[dict[str, Any]], *,
                    release_lufs: float, tolerance: float, release_tp: float, window_range: Sequence[float],
                    adjacent_delta_max: float, adjacent_delta_block: float | None = None) -> dict[str, Any]:
    block = adjacent_delta_max if adjacent_delta_block is None else max(adjacent_delta_max, adjacent_delta_block)
    threshold = {"integrated_lufs": [release_lufs - tolerance, release_lufs + tolerance], "true_peak_dbtp_max": release_tp,
                 "window_lufs_range": list(window_range), "adjacent_delta_max_lu": adjacent_delta_max,
                 "adjacent_delta_block_lu": block}
    if integrated_lufs is None and true_peak_dbtp is None:
        return detector("UNVERIFIED", threshold=threshold, reason="no ebur128 measurement")
    failures: list[str] = []
    if integrated_lufs is None:
        failures.append("LOUDNESS_INTEGRATED_UNMEASURED")
    elif not (release_lufs - tolerance <= integrated_lufs <= release_lufs + tolerance):
        failures.append(f"LOUDNESS_INTEGRATED_OUT_OF_BAND:{integrated_lufs}")
    if true_peak_dbtp is None:
        failures.append("TRUE_PEAK_UNMEASURED")
    elif true_peak_dbtp > release_tp:
        failures.append(f"TRUE_PEAK_OVER:{true_peak_dbtp}")
    lo, hi = float(window_range[0]), float(window_range[1])
    measured_windows = [w for w in window_lufs if w.get("lufs_window") is not None]
    out_of_range = [w for w in measured_windows if not (lo <= float(w["lufs_window"]) <= hi)]
    for w in out_of_range:
        failures.append(f"WINDOW_LUFS_OUT_OF_RANGE:{float(w['start']):.1f}:{w['lufs_window']}")
    deltas: list[dict[str, Any]] = []
    for prev, nxt in zip(measured_windows, measured_windows[1:]):
        delta = round(abs(float(nxt["lufs_window"]) - float(prev["lufs_window"])), 2)
        deltas.append({"from": prev["start"], "to": nxt["start"], "delta_lu": delta})
        if delta > block:
            failures.append(f"ADJACENT_LINE_DELTA:{float(prev['start']):.1f}->{float(nxt['start']):.1f}:{delta}LU")
    values = [float(w["lufs_window"]) for w in measured_windows]
    measured = {"integrated_lufs": integrated_lufs, "true_peak_dbtp": true_peak_dbtp,
                "windows_measured": len(measured_windows), "windows_out_of_range": len(out_of_range),
                "window_lufs_min": min(values) if values else None, "window_lufs_max": max(values) if values else None,
                "max_adjacent_delta_lu": max((d["delta_lu"] for d in deltas), default=0.0)}
    evidence = {"windows_out_of_range": [{"start": w["start"], "end": w["end"], "lufs_window": w["lufs_window"]} for w in out_of_range][:20],
                "adjacent_deltas_over": [d for d in deltas if d["delta_lu"] > block][:20],
                "adjacent_deltas_over_target": [d for d in deltas if d["delta_lu"] > adjacent_delta_max][:20]}
    if not measured_windows:
        evidence["note"] = "no per-line LUFS windows measured; only programme loudness judged"
    if failures:
        return detector("FAIL", measured=measured, threshold=threshold, evidence=evidence, failures=failures)
    return detector("PASS", measured=measured, threshold=threshold, evidence=evidence)


def overall_status(detectors: dict[str, dict[str, Any]]) -> tuple[str, list[str]]:
    unverified = [name for name, row in detectors.items() if row.get("status") in ("UNVERIFIED", "NOT_IMPLEMENTED")]
    if any(row.get("status") == "FAIL" for row in detectors.values()):
        return "FAIL", unverified
    if unverified:
        return "UNVERIFIED", unverified
    return "PASS", unverified


def apply_speaker_map(segments: Sequence[dict[str, Any]], speaker_map: Sequence[dict[str, Any]] | None,
                      *, tolerance_s: float = DEFAULTS["speaker_map_tolerance_s"]) -> list[dict[str, Any]]:
    """Attach speaker/emotion/scene to ASR windows. Map rows carry ``index`` or ``time`` (seconds)."""
    rows = [dict(seg) for seg in segments]
    unmatched: list[dict[str, Any]] = []
    for entry in speaker_map or []:
        target = None
        if entry.get("index") is not None:
            idx = int(entry["index"])
            target = rows[idx] if 0 <= idx < len(rows) else None
        elif entry.get("time") is not None:
            t = float(entry["time"])
            containing = [r for r in rows if float(r["start"]) - tolerance_s <= t <= float(r["end"]) + tolerance_s]
            if containing:
                target = min(containing, key=lambda r: abs(float(r["start"]) - t))
        if target is None:
            unmatched.append(entry)
            continue
        for key in ("speaker", "emotion", "scene"):
            if entry.get(key):
                target[key] = entry[key]
    if unmatched:
        rows_unmatched = [{"time": e.get("time"), "index": e.get("index"), "speaker": e.get("speaker")} for e in unmatched]
        for row in rows:
            row.setdefault("_speaker_map_unmatched", rows_unmatched)
    return rows


def evaluate_from_measurements(m: dict[str, Any], options: dict[str, Any] | None = None) -> dict[str, Any]:
    """Build the full report from already-measured inputs (no media access).

    ``m`` keys: duration_s, segments (ASR windows with f0_median_hz / rms_dbfs / lufs_window and optional
    speaker / emotion / scene / text), max_cut_spike, max_frame_diff, integrated_lufs, true_peak_dbtp,
    voice_cast, lexicon, subtitle_texts, ocr_texts, mascot_scores, brand_available, story_available,
    action_windows.
    """
    opts = dict(DEFAULTS)
    opts.update(options or {})
    segments = list(m.get("segments") or [])
    duration = m.get("duration_s")
    first_speech = min((float(s["start"]) for s in segments), default=None)
    detectors: dict[str, dict[str, Any]] = {
        "hook_present": decide_hook(first_speech, m.get("max_cut_spike"), hook_seconds=opts["hook_seconds"],
                                    cut_threshold=opts["cut_threshold"], max_frame_diff=m.get("max_frame_diff")),
        "dialogue_coverage": decide_coverage(segments, duration, min_coverage=opts["min_coverage"]),
        "silence_gap_max": decide_silence_gaps(segments, duration, max_run=opts["max_silent_run"],
                                               max_run_action=opts["max_silent_run_action"],
                                               action_windows=m.get("action_windows")),
        "voice_distinctness": decide_voice_distinctness(m.get("voice_cast"), segments),
        "emotion_dynamics": decide_emotion_dynamics(segments),
        "lexicon_violation": decide_lexicon(m.get("lexicon"), asr_texts=[s for s in segments if "text" in s] if m.get("lexicon") else None,
                                            subtitle_texts=m.get("subtitle_texts"), ocr_texts=m.get("ocr_texts")),
        "mascot_in_story": decide_mascot(m.get("mascot_scores"), threshold=opts["mascot_score_threshold"],
                                         brand_available=bool(m.get("brand_available")),
                                         story_available=bool(m.get("story_available"))),
        "subtitle_asr_agreement": decide_subtitle_agreement(
            m.get("subtitle_cues"), m.get("readback_segments"),
            similarity=opts["subtitle_match_similarity"], window_s=opts["subtitle_match_window_s"],
            min_agreement=opts["subtitle_agreement_min"], outside_max_s=opts["outside_cue_speech_max_s"],
            **({"language": m["language"]} if m.get("language") in ("en", "ja", "ko", "es") else {})),
        "loudness": decide_loudness(m.get("integrated_lufs"), m.get("true_peak_dbtp"), segments,
                                    release_lufs=opts["release_lufs"], tolerance=opts["release_lufs_tolerance"],
                                    release_tp=opts["release_tp"], window_range=opts["window_lufs_range"],
                                    adjacent_delta_max=opts["adjacent_delta_max_lu"],
                                    adjacent_delta_block=opts.get("adjacent_delta_block_lu")),
    }
    for name in HUMAN_REVIEW_DETECTORS:
        detectors[name] = detector("NOT_IMPLEMENTED", reason="human review question")
    if "lexicon_violation" in detectors and m.get("lexicon") and not any("text" in s for s in segments) \
            and m.get("subtitle_texts") is None and m.get("ocr_texts") is None:
        detectors["lexicon_violation"] = detector("UNVERIFIED", reason="lexicon given but no ASR text, subtitles or OCR available")
    status, unverified = overall_status(detectors)
    failures = [f for row in detectors.values() for f in row.get("failures", [])]
    return {
        "schema": SCHEMA,
        "gate_id": GATE_ID,
        "status": status,
        "failures": failures,
        "unverified": unverified,
        "thresholds": {k: (list(v) if isinstance(v, tuple) else v) for k, v in opts.items()},
        "detectors": {name: detectors[name] for name in DETECTOR_ORDER},
    }


# --------------------------------------------------------------------------- media measurement

def first_window_cut_spike(media: Path, seconds: float, *, size: tuple[int, int] = (90, 160),
                           neighbourhood: int = 6) -> dict[str, float | None]:
    """Max raw mean-abs grey frame difference and max cut spike (difference minus the median of the
    +-``neighbourhood`` surrounding differences) within the first ``seconds`` of ``media``."""
    import cv2
    import numpy as np

    cap = cv2.VideoCapture(str(media))
    prev = None
    diffs: list[float] = []
    try:
        while True:
            ok, frame = cap.read()
            if not ok:
                break
            pos = cap.get(cv2.CAP_PROP_POS_MSEC) / 1000.0
            if pos > seconds:
                break
            grey = cv2.cvtColor(cv2.resize(frame, size), cv2.COLOR_BGR2GRAY).astype(np.float32)
            if prev is not None:
                diffs.append(float(np.abs(grey - prev).mean()))
            prev = grey
    finally:
        cap.release()
    if not diffs:
        return {"max_frame_diff": None, "max_cut_spike": None, "frames": 0}
    raw = np.array(diffs)
    spikes = []
    for i in range(raw.size):
        lo, hi = max(0, i - neighbourhood), min(raw.size, i + neighbourhood + 1)
        nb = np.concatenate([raw[lo:i], raw[i + 1:hi]])
        spikes.append(float(raw[i] - np.median(nb)) if nb.size else 0.0)
    return {"max_frame_diff": round(float(raw.max()), 3), "max_cut_spike": round(max(spikes), 3), "frames": int(raw.size)}


def sample_frames(media: Path, times: Sequence[float]):
    """Yield (time, BGR frame) for the requested timestamps."""
    import cv2

    cap = cv2.VideoCapture(str(media))
    try:
        for t in times:
            cap.set(cv2.CAP_PROP_POS_MSEC, float(t) * 1000.0)
            ok, frame = cap.read()
            if ok:
                yield float(t), frame
    finally:
        cap.release()


def _sample_times(windows: Sequence[Sequence[float]], every: float) -> list[float]:
    times: list[float] = []
    for start, end in windows:
        t = float(start)
        while t < float(end):
            times.append(round(t, 3))
            t += every
    return times


def ocr_frames(media: Path, duration_s: float, *, every: float, min_confidence: float) -> list[dict[str, Any]]:
    from rapidocr_onnxruntime import RapidOCR

    engine = RapidOCR()
    rows: list[dict[str, Any]] = []
    for t, frame in sample_frames(media, _sample_times([(0.0, duration_s)], every)):
        result, _elapsed = engine(frame)
        texts = [str(text).strip() for _box, text, conf in (result or []) if float(conf) >= min_confidence and str(text).strip()]
        if texts:
            rows.append({"time": t, "text": " ".join(texts)})
    return rows


UNIFORM_TEMPLATE_STD_MIN = 12.0


def load_brand_templates(brand_dir: Path, *, width: int = 240):
    """First frame of every image/video in ``brand_dir`` as a grey template scaled to ``width``."""
    import cv2

    templates = []
    for path in sorted(brand_dir.iterdir()):
        if path.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp"):
            frame = cv2.imread(str(path))
        elif path.suffix.lower() in (".mp4", ".mov", ".m4v"):
            # the MIDDLE frame: brand cards fade in from black, and a black first frame would
            # match every dark story frame (E04 backtest: 200 false hits at score 1.0)
            cap = cv2.VideoCapture(str(path))
            total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
            if total > 2:
                cap.set(cv2.CAP_PROP_POS_FRAMES, total // 2)
            ok, frame = cap.read()
            cap.release()
            if not ok:
                continue
        else:
            continue
        if frame is None:
            continue
        h, w = frame.shape[:2]
        scale = width / float(w)
        grey = cv2.cvtColor(cv2.resize(frame, (width, max(1, int(round(h * scale))))), cv2.COLOR_BGR2GRAY)
        if float(grey.std()) < UNIFORM_TEMPLATE_STD_MIN:
            # a near-uniform template (black/white card) matches anything; it is not evidence
            continue
        templates.append((path.name, grey))
    return templates


def mascot_scores(media: Path, brand_dir: Path, story_windows: Sequence[Sequence[float]], *, every: float,
                  width: int = 240) -> list[dict[str, Any]]:
    import cv2

    templates = load_brand_templates(brand_dir, width=width)
    rows: list[dict[str, Any]] = []
    if not templates:
        return rows
    for t, frame in sample_frames(media, _sample_times(story_windows, every)):
        h, w = frame.shape[:2]
        grey = cv2.cvtColor(cv2.resize(frame, (width, max(1, int(round(h * width / float(w)))))), cv2.COLOR_BGR2GRAY)
        for name, template in templates:
            tpl = template
            if tpl.shape[0] > grey.shape[0] or tpl.shape[1] > grey.shape[1]:
                scale = min(grey.shape[0] / tpl.shape[0], grey.shape[1] / tpl.shape[1])
                tpl = cv2.resize(tpl, (max(1, int(tpl.shape[1] * scale)), max(1, int(tpl.shape[0] * scale))))
            score = float(cv2.matchTemplate(grey, tpl, cv2.TM_CCOEFF_NORMED).max())
            rows.append({"time": t, "template": name, "score": round(score, 4)})
    return rows


_ASS_TAG = re.compile(r"\{[^}]*\}")


def parse_ass_texts(path: Path) -> list[str]:
    texts: list[str] = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if not line.startswith("Dialogue:"):
            continue
        parts = line.split(",", 9)
        if len(parts) < 10:
            continue
        text = _ASS_TAG.sub("", parts[9]).replace("\\N", " ").replace("\\n", " ").strip()
        if text:
            texts.append(text)
    return texts


def load_story_windows(path: Path) -> tuple[list[list[float]], list[list[float]]]:
    """(story_windows, action_windows) from a release_timeline.json (rows with ``type`` are authoritative;
    untyped unit rows count as story, clipped to ``content_runtime_seconds``) or a plain [[s, e], ...] list."""
    payload = json.loads(path.read_text(encoding="utf-8"))
    story: list[list[float]] = []
    action: list[list[float]] = []
    if isinstance(payload, list):
        for row in payload:
            if isinstance(row, (list, tuple)) and len(row) == 2:
                story.append([float(row[0]), float(row[1])])
        return story, action
    limit = payload.get("content_runtime_seconds")
    for row in payload.get("segments") or []:
        start = row.get("output_start", row.get("start"))
        end = row.get("output_end", row.get("end"))
        if start is None or end is None:
            continue
        start, end = float(start), float(end)
        if limit is not None:
            end = min(end, float(limit))
        if end <= start:
            continue
        kind = str(row.get("type") or "story")
        if kind == "story":
            story.append([start, end])
        if kind == "action" or str(row.get("beat_type") or "") == "action":
            story.append([start, end])
            action.append([start, end])
    return story, action


def _load_json(path: Path | None) -> Any:
    return json.loads(path.read_text(encoding="utf-8")) if path else None


def _segments_from_json(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, dict):
        payload = payload.get("segments") or []
    return [dict(seg) for seg in payload if isinstance(seg, dict)]


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Objective audience-facing detectors on a final cut.")
    parser.add_argument("--media", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--asr-json", type=Path, help="precomputed ASR windows [{start,end,text?}] (skips faster-whisper)")
    parser.add_argument("--asr-model", default="small")
    parser.add_argument("--lexicon", type=Path)
    parser.add_argument("--subtitles", type=Path, help=".ass subtitle file")
    parser.add_argument("--voice-cast", type=Path)
    parser.add_argument("--speaker-map", type=Path, help="{lines:[{time|index, speaker, emotion?, scene?}]}")
    parser.add_argument("--brand-dir", type=Path)
    parser.add_argument("--story-segments", type=Path, help="release_timeline.json or [[start,end],...]")
    parser.add_argument("--action-windows", type=Path, help="[[start,end],...] windows judged with --max-silent-run-action")
    parser.add_argument("--hook-seconds", type=float, default=DEFAULTS["hook_seconds"])
    parser.add_argument("--cut-threshold", type=float, default=DEFAULTS["cut_threshold"])
    parser.add_argument("--max-silent-run", type=float, default=DEFAULTS["max_silent_run"])
    parser.add_argument("--max-silent-run-action", type=float, default=DEFAULTS["max_silent_run_action"])
    parser.add_argument("--min-coverage", type=float, default=DEFAULTS["min_coverage"])
    parser.add_argument("--release-lufs", type=float, default=DEFAULTS["release_lufs"])
    parser.add_argument("--release-tp", type=float, default=DEFAULTS["release_tp"])
    parser.add_argument("--mascot-score", type=float, default=DEFAULTS["mascot_score_threshold"])
    parser.add_argument("--no-window-lufs", action="store_true", help="skip per-line ebur128 windows")
    parser.add_argument("--keep-asr-text", action="store_true", help="write ASR text into --out (off by default)")
    parser.add_argument("--readback-asr-json", type=Path,
                        help="cache for the whole-mix ASR read-back (subtitle_asr_agreement); reused when its media_sha256 "
                             "matches --media, written after a fresh transcription")
    parser.add_argument("--readback-model", default=DEFAULTS["readback_asr_model"])
    parser.add_argument("--language", choices=("zh", "en", "ja", "ko", "es"), default="zh",
                        help="dialogue language of the subtitle read-back (en since 2026-12-16: English lines were read "
                             "back as Chinese, 'You wrote?' -> '你写的吗?'; ja / ko since 2026-11-18, es since "
                             "2026-12-14; default zh as before)")
    parser.add_argument("--no-readback", action="store_true",
                        help="skip the read-back transcription (subtitle_asr_agreement reports UNVERIFIED)")
    args = parser.parse_args(argv)

    media = args.media
    duration = dvm.probe_duration(media)
    if args.asr_json:
        segments = _segments_from_json(_load_json(args.asr_json))
        asr_source = f"asr_json:{args.asr_json.name}"
    else:
        segments = dvm.transcribe_segments(media, model=args.asr_model)
        asr_source = f"faster_whisper:{args.asr_model}"
    texts = [seg.get("text") for seg in segments]
    measured = dvm.measure_media(media, segments, with_lufs=not args.no_window_lufs)
    for row, text in zip(measured, texts):
        if text is not None:
            row["text"] = text
            row["speech_rate_cps"] = speech_rate_cps(text, row.get("duration_s"))

    speaker_payload = _load_json(args.speaker_map)
    speaker_map = (speaker_payload.get("lines") if isinstance(speaker_payload, dict) else speaker_payload) or []
    measured = apply_speaker_map(measured, speaker_map)

    cut = first_window_cut_spike(media, args.hook_seconds)
    lexicon = _load_json(args.lexicon)
    subtitle_texts = parse_ass_texts(args.subtitles) if args.subtitles else None
    subtitle_cues = parse_ass_cues(args.subtitles) if args.subtitles else None
    readback_segments: list[dict[str, Any]] | None = None
    readback_source = None
    if subtitle_cues and not args.no_readback:
        readback_windows = None
        if args.story_segments and args.story_segments.is_file():
            _story, _action = load_story_windows(args.story_segments)
            readback_windows = sorted(_story + _action) or None
        readback_segments, readback_source = load_or_run_readback(media, args.readback_asr_json, model=args.readback_model,
                                                                  windows=readback_windows, language=args.language)
    ocr_texts = ocr_frames(media, duration or 0.0, every=DEFAULTS["ocr_every_seconds"],
                           min_confidence=DEFAULTS["ocr_min_confidence"]) if (lexicon and duration) else None
    story_windows, action_windows = load_story_windows(args.story_segments) if args.story_segments else ([], [])
    if args.action_windows:
        action_windows = [[float(a), float(b)] for a, b in _load_json(args.action_windows)]
    scores = None
    if args.brand_dir and story_windows:
        scores = mascot_scores(media, args.brand_dir, story_windows, every=DEFAULTS["mascot_every_seconds"])
    loud = dvm.measure_program_loudness(media)

    report = evaluate_from_measurements({
        "duration_s": duration,
        "segments": measured,
        "max_cut_spike": cut["max_cut_spike"],
        "max_frame_diff": cut["max_frame_diff"],
        "integrated_lufs": loud["integrated_lufs"],
        "true_peak_dbtp": loud["true_peak_dbtp"],
        "voice_cast": _load_json(args.voice_cast),
        "lexicon": lexicon,
        "subtitle_texts": subtitle_texts,
        "subtitle_cues": subtitle_cues,
        "readback_segments": readback_segments,
        **({"language": args.language} if args.language != "zh" else {}),
        "ocr_texts": ocr_texts,
        "mascot_scores": scores,
        "brand_available": bool(args.brand_dir),
        "story_available": bool(story_windows),
        "action_windows": action_windows,
    }, {
        "hook_seconds": args.hook_seconds, "cut_threshold": args.cut_threshold,
        "max_silent_run": args.max_silent_run, "max_silent_run_action": args.max_silent_run_action,
        "min_coverage": args.min_coverage, "release_lufs": args.release_lufs, "release_tp": args.release_tp,
        "mascot_score_threshold": args.mascot_score,
    })
    evidence_segments = measured if args.keep_asr_text else dvm.strip_text(measured)
    for row in evidence_segments:
        row.pop("_speaker_map_unmatched", None)
    report["inputs"] = {
        "media": media.name, "media_sha256": dvm.media_sha256(media), "duration_s": duration, "asr_source": asr_source,
        "asr_text_kept": bool(args.keep_asr_text), "speaker_map_lines": len(speaker_map),
        "speaker_map_unmatched": next((r.get("_speaker_map_unmatched") for r in measured if r.get("_speaker_map_unmatched")), []),
        "subtitles": args.subtitles.name if args.subtitles else None, "lexicon": args.lexicon.name if args.lexicon else None,
        "brand_dir": str(args.brand_dir.name) if args.brand_dir else None, "story_windows": len(story_windows),
        "loudness_range_lu": loud.get("loudness_range_lu"),
        "readback_asr_source": readback_source, "subtitle_cues": len(subtitle_cues or []),
    }
    # Keep the media binding at the report root as well as in the detailed
    # inputs block.  Downstream review preparation consumes the root binding
    # to reject stale detector evidence before an independent review starts.
    report["media_sha256"] = report["inputs"]["media_sha256"]
    report["segments"] = evidence_segments
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"status": report["status"], "failures": report["failures"], "unverified": report["unverified"],
                      "out": str(args.out)}, ensure_ascii=False))
    return 0 if report["status"] == "PASS" else 1


if __name__ == "__main__":
    import os
    import sys

    try:  # low-memory boxes (nalu_lowmem): one heavy QA process at a time; never blocks a tool from running
        import sys as _s
        _s.path.append(str(Path(__file__).resolve().parents[1] / "lines/nalu/runtime/tools"))
        import nalu_lowmem as _lowmem
        _lowmem.hold_for_process("final_cut_audience_detectors")
    except Exception:  # noqa: BLE001
        pass
    _rc = main()
    # faster-whisper (ctranslate2/av) and OpenCV ship duplicate libavdevice builds; when both are loaded
    # in one process the interpreter can abort during teardown (recursive_mutex lock failed, exit 134)
    # after the report is already written.  Flush and exit hard so the gate's exit code survives.
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(_rc)
