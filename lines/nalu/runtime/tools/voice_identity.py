#!/usr/bin/env python3
"""Whose voice is each spoken line in?  A free, local, REPORT-ONLY check of a filmed clip (owner 2026-12-17).

ROAN "Everyday finds" E03: three paid takes with two or more women in one clip each gave a British woman's line the
American neighbour's voice.  The references were sent right and in the right order; the median-pitch line check passed
all three, because the pitches were close.  This compares a small speaker embedding of each line with every candidate's
OWN locked voice reference, with pitch as one signal among several.

It runs when two or more people of the same sex speak in the clip.  On its own it never buys a retake, never adds a
finding, never blocks: the result is ``voice_identity`` in the clip's line report, and the final reviewer reads it as
a hint to listen to.  No model, no onnxruntime, too little memory, any error -> NOT_MEASURED.

Pitch alone buys nothing either (owner 2026-12-17): a line the pitch checks call wrong is compared here too, in any
clip (``force``), and only a line BOTH call wrong may spend the clip's one redo (:func:`second_opinion`).

The embedding is 3D-Speaker CAM++ (zh+en, Apache-2.0, 28 MB ONNX), downloaded once with a pinned sha256.  The
filterbank is numpy only: the boxes have no torch.
"""
from __future__ import annotations

import difflib
import hashlib
import json
import math
import os
import re
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from typing import Any, Callable

import numpy as np

SCHEMA = "nalu.voice_identity.v1"
SR = 16000
MODEL_NAME = "3dspeaker_speech_campplus_sv_zh_en_16k-common_advanced.onnx"
MODEL_URL = "https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-recongition-models/" + MODEL_NAME
MODEL_SHA256 = "53cab20ba8f2eb2f6e2d89ecc18e88ef3222169b61b4419cbc13666744a4574b"
MODEL_BYTES = 28281165
MIN_FREE_MB = 700.0    # the check itself peaks near 200 MB


# ------------------------------------------------------------------------------------------------- filterbank
def _mel(hz: Any) -> Any:
    return 1127.0 * np.log(1.0 + np.asarray(hz, dtype=np.float64) / 700.0)


def _mel_bank(n_fft: int, bins: int = 80, low: float = 20.0, high: float = SR / 2) -> np.ndarray:
    edges = np.linspace(_mel(low), _mel(high), bins + 2)
    freqs = _mel(np.arange(n_fft // 2) * SR / n_fft)
    up = (freqs[None] - edges[:-2, None]) / (edges[1:-1] - edges[:-2])[:, None]
    down = (edges[2:, None] - freqs[None]) / (edges[2:] - edges[1:-1])[:, None]
    return np.maximum(0.0, np.minimum(up, down))


def fbank(samples: np.ndarray) -> np.ndarray:
    """Kaldi-style 80-bin log mel filterbank (25 ms / 10 ms, povey window, pre-emphasis 0.97), mean-normalised."""
    x = np.asarray(samples, dtype=np.float64)
    size, hop, n_fft = 400, 160, 512
    if len(x) < size:
        return np.zeros((0, 80), dtype=np.float32)
    frames = np.lib.stride_tricks.sliding_window_view(x, size)[::hop].copy()
    frames -= frames.mean(axis=1, keepdims=True)
    frames = np.concatenate([frames[:, :1] * 0.03, frames[:, 1:] - 0.97 * frames[:, :-1]], axis=1)
    window = (0.5 - 0.5 * np.cos(2 * np.pi * np.arange(size) / (size - 1))) ** 0.85
    power = np.abs(np.fft.rfft(frames * window, n_fft, axis=1))[:, : n_fft // 2] ** 2
    feats = np.log(np.maximum(power @ _mel_bank(n_fft).T, np.finfo(np.float32).eps))
    return (feats - feats.mean(axis=0)).astype(np.float32)


# ----------------------------------------------------------------------------------------------- model and audio
def model_path(runtime: Path | str | None = None) -> Path:
    if os.environ.get("NALU_VOICE_ID_MODEL"):
        return Path(os.environ["NALU_VOICE_ID_MODEL"])
    if runtime is None:
        import nalu_paths  # noqa: PLC0415
        runtime = nalu_paths.RUNTIME_ROOT
    return Path(runtime) / "runtime" / "assets" / "voice_identity" / MODEL_NAME


def fetch_model(path: Path) -> bool:
    """The pinned model on disk, downloaded once.  A failed try is not repeated for six hours; tests never download."""
    if path.is_file() and path.stat().st_size == MODEL_BYTES:
        return True
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return False
    failed = path.with_suffix(".failed")
    if failed.is_file() and time.time() - failed.stat().st_mtime < 6 * 3600:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        request = urllib.request.Request(MODEL_URL, headers={"User-Agent": "nalu-voice-identity/1"})
        with urllib.request.urlopen(request, timeout=60) as reply:  # noqa: S310 -- fixed https address, pinned sha
            body = reply.read(MODEL_BYTES + 1)
        if hashlib.sha256(body).hexdigest() != MODEL_SHA256:
            raise ValueError("MODEL_SHA")
        part = path.with_suffix(f".{os.getpid()}.part")
        part.write_bytes(body)
        os.replace(part, path)
        failed.unlink(missing_ok=True)
        return True
    except Exception as exc:  # noqa: BLE001
        failed.write_text(type(exc).__name__, encoding="utf-8")
        return False


def free_memory_mb() -> float | None:
    """MemAvailable on Linux, None elsewhere."""
    try:
        row = next(x for x in Path("/proc/meminfo").read_text().splitlines() if x.startswith("MemAvailable"))
        return float(row.split()[1]) / 1024
    except (OSError, StopIteration, ValueError):
        return None


def read_audio(path: Path | str) -> np.ndarray:
    raw = subprocess.run([os.environ.get("NALU_FFMPEG") or "ffmpeg", "-v", "error", "-i", str(path), "-vn", "-ac", "1",
                          "-ar", str(SR), "-f", "s16le", "-"], check=True, capture_output=True, timeout=120).stdout
    return np.frombuffer(raw, np.int16).astype(np.float32) / 32768.0


class Embedder:
    def __init__(self, path: Path) -> None:
        import onnxruntime as ort  # noqa: PLC0415
        options = ort.SessionOptions()
        options.intra_op_num_threads = options.inter_op_num_threads = 1
        options.log_severity_level = 3
        self.session = ort.InferenceSession(str(path), options, providers=["CPUExecutionProvider"])
        self.name = self.session.get_inputs()[0].name

    def __call__(self, samples: np.ndarray) -> np.ndarray:
        out = np.asarray(self.session.run(None, {self.name: fbank(samples)[None]})[0][0], dtype=np.float64)
        return out / (np.linalg.norm(out) or 1.0)


def median_pitch(samples: np.ndarray) -> float | None:
    try:
        root = str(Path(__file__).resolve().parents[4])
        if root not in sys.path:
            sys.path.append(root)
        from tools import dialogue_voice_metrics as dm  # noqa: PLC0415
        return dm.estimate_f0_median(samples.tolist(), SR)
    except Exception:  # noqa: BLE001 -- pitch only supports the verdict
        return None


# ------------------------------------------------------------------------------------------------------- judging
#: set 2026-12-17 on 216 filmed lines: 焚骨宴 E06 / E13 / E14, three Mac test series, ROAN E01-E03, the Spanish and the
#: cartoon test.  57 of them share their clip with another voice of the same sex: the 11 lines known to be wrong there
#: (E03, 焚骨宴 E06) are all named, three more are named whose pitch is 6 to 13 semitones off their own voice, and none
#: of the lines known to be right is.  In clips with one voice, or one of each sex, where no blend is possible, 3 of
#: 159 lines would be named (the check does not run there).  Pitch alone blamed 22 of 101 right lines, so it only
#: supports, never decides.
MIN_SECONDS = 0.8
OTHER_MARGIN = 0.10
OTHER_FLOOR = 0.35
NOT_OWN_SECONDS = 2.0
NOT_OWN = 0.20
NOT_OWN_WITH_PITCH = 0.35
PITCH_FAR_ST = 6.0


def semitones(a: float | None, b: float | None) -> float | None:
    return round(12 * math.log2(a / b), 1) if a and b else None


def verdict(seconds: float, own: float, other: float, pitch_off: float | None) -> str:
    """OTHER_VOICE (closer to somebody else in the clip), NOT_OWN_VOICE (like nobody there), OWN_VOICE, TOO_SHORT."""
    if seconds < MIN_SECONDS:
        return "TOO_SHORT"
    if other - own >= OTHER_MARGIN and other >= OTHER_FLOOR:
        return "OTHER_VOICE"
    if seconds >= NOT_OWN_SECONDS and (own < NOT_OWN or (own < NOT_OWN_WITH_PITCH and abs(pitch_off or 0) >= PITCH_FAR_ST)):
        return "NOT_OWN_VOICE"
    return "OWN_VOICE"


def _norm(text: Any) -> str:
    return re.sub(r"[\W_]+", "", str(text or "").lower())


def line_windows(words: list[dict[str, Any]], texts: list[str]) -> list[tuple[float, float, float] | None]:
    """(start, end, share of the line recognised) per line, by aligning the recognised words with the script: a
    split at the planned times would put a neighbour's first word into this line's sound."""
    heard, word_of = "", []
    for i, word in enumerate(words):
        chars = _norm(word.get("text") or word.get("word"))    # scene_chunk_qa's rows say "text"
        heard += chars
        word_of += [i] * len(chars)
    script, line_of = "", []
    for j, text in enumerate(texts):
        chars = _norm(text)
        script += chars
        line_of += [j] * len(chars)
    hits: dict[int, list[int]] = {}
    for a, b, size in difflib.SequenceMatcher(None, script, heard, autojunk=False).get_matching_blocks():
        for k in range(size):
            hits.setdefault(line_of[a + k], []).append(word_of[b + k])
    out: list[tuple[float, float, float] | None] = []
    for j, text in enumerate(texts):
        got = hits.get(j)
        out.append((float(words[min(got)]["start"]), float(words[max(got)]["end"]),
                    round(len(got) / max(1, len(_norm(text))), 2)) if got else None)
    return out


def speakers(task: dict[str, Any]) -> list[dict[str, Any]]:
    """The clip's voices: character id, name, sex, the local reference file."""
    import voice_gender as vg  # noqa: PLC0415
    contract = task.get("machine_contract") if isinstance(task.get("machine_contract"), dict) else {}
    entities = {str(e.get("character_id")): e for e in task.get("character_entities") or contract.get("character_entities") or []
                if isinstance(e, dict)}
    voices = (task.get("speaker_voice_contract") or contract.get("speaker_voice_contract") or {}).get("bindings") or []
    return [{"cid": str(b.get("character_id") or ""), "name": str(b.get("speaker") or b.get("character_id") or ""),
             "sex": vg.norm_gender((entities.get(str(b.get("character_id"))) or {}).get("gender")) or "",
             "path": str(b.get("voice_reference") or ""), "sha256": str(b.get("voice_reference_sha256") or "")}
            for b in voices if isinstance(b, dict) and b.get("character_id")]


def same_sex_voices(voices: list[dict[str, Any]]) -> bool:
    sexes = [v["sex"] for v in voices if v["sex"]]
    return any(sexes.count(s) > 1 for s in set(sexes))


def judge(samples: np.ndarray, lines: list[dict[str, Any]], voices: list[dict[str, Any]], embed: Callable[[Any], Any],
          *, pitch: Callable[[Any], float | None] = median_pitch) -> list[dict[str, Any]]:
    """One row per line; ``voices`` carry ``samples`` of their locked reference.  Scores are cosines (-1 to 1)."""
    known = {v["cid"]: (v, embed(v["samples"]), pitch(v["samples"])) for v in voices}
    out = []
    for line in lines:
        cid, window = str(line.get("speaker_id") or ""), line.get("heard_window")
        row = {"shot_id": line.get("shot_id"), "speaker_id": cid, "text": str(line.get("expected") or ""),
               "speaker": known[cid][0]["name"] if cid in known else cid}
        out.append(row)
        if cid not in known or not window or window[2] < 0.7:
            row["verdict"] = "NOT_MEASURED"
            continue
        part = samples[int(max(0.0, window[0] - 0.05) * SR):int((window[1] + 0.1) * SR)]
        seconds = len(part) / SR
        if seconds < MIN_SECONDS:
            row.update(verdict="TOO_SHORT", seconds=round(seconds, 2))
            continue
        voice, hz = embed(part), pitch(part)
        own = float(voice @ known[cid][1])
        rivals = sorted(((float(voice @ e), v["name"], k, p) for k, (v, e, p) in known.items() if k != cid), reverse=True)
        other, name, rival, rival_hz = rivals[0] if rivals else (-1.0, "", "", None)
        off = semitones(hz, known[cid][2])
        row.update(verdict=verdict(seconds, own, other, off), start=round(window[0], 2), seconds=round(seconds, 2),
                   own=round(own, 2), other=round(other, 2), nearest=name, nearest_id=rival,
                   pitch_hz=round(hz, 1) if hz else None, pitch_from_own_st=off,
                   pitch_from_nearest_st=semitones(hz, rival_hz))
    return out


def measure(request: dict[str, Any]) -> dict[str, Any]:
    """The child process: loads the model, judges, exits (its memory goes back to the box)."""
    voices = [v for v in request["voices"] if v["path"] and Path(v["path"]).is_file()
              and (not v["sha256"] or hashlib.sha256(Path(v["path"]).read_bytes()).hexdigest() == v["sha256"])]
    own = {v["cid"] for v in voices}
    if not (any(str(x.get("speaker_id") or "") in own for x in request["lines"]) if request.get("force")
            else same_sex_voices(voices)):
        return {"status": "NOT_MEASURED", "reason": "VOICE_REFERENCE_NOT_LOCAL"}
    for voice in voices:
        voice["samples"] = read_audio(voice["path"])
    rows = judge(read_audio(request["clip"]), request["lines"], voices, Embedder(Path(request["model"])))
    return {"schema": SCHEMA, "status": "MEASURED", "report_only": True, "lines": rows,
            "voices": [v["name"] for v in voices]}


def check_clip(clip: Path, task: dict[str, Any], lines: list[dict[str, Any]], *, runtime: Path | str | None = None,
               force: bool = False) -> dict[str, Any]:
    """The clip's report.  ``lines``: scene_chunk_qa line rows with ``heard_window``.  ``force``: also in a clip
    without two voices of one sex (a pitch complaint is being checked).  Never raises."""
    try:
        voices = speakers(task)
        if not lines or not (force or same_sex_voices(voices)):
            return {"status": "NOT_APPLICABLE"}
        if str(os.environ.get("NALU_VOICE_IDENTITY") or "").lower() in ("off", "0", "false"):
            return {"status": "NOT_MEASURED", "reason": "SWITCHED_OFF"}
        free = free_memory_mb()
        if free is not None and free < MIN_FREE_MB:
            return {"status": "NOT_MEASURED", "reason": f"LOW_MEMORY:{free:.0f}MB"}
        model = model_path(runtime)
        if not fetch_model(model):
            return {"status": "NOT_MEASURED", "reason": "NO_MODEL"}
        done = subprocess.run([sys.executable, str(Path(__file__).resolve())], capture_output=True, text=True, timeout=180,
                              input=json.dumps({"clip": str(clip), "model": str(model), "voices": voices, "lines": lines,
                                                "force": force}))
        return json.loads(done.stdout) if done.returncode == 0 else {
            "status": "NOT_MEASURED", "reason": (done.stderr.strip().splitlines() or [f"EXIT_{done.returncode}"])[-1][:160]}
    except Exception as exc:  # noqa: BLE001
        return {"status": "NOT_MEASURED", "reason": type(exc).__name__}


WRONG = ("OTHER_VOICE", "NOT_OWN_VOICE")


def second_opinion(clip: Path, task: dict[str, Any], lines: list[dict[str, Any]], *,
                   known: dict[str, Any] | None = None, runtime: Path | str | None = None) -> list[dict[str, Any]]:
    """One {confirmed, reason} per line that a pitch check called wrong.  ``known``: the clip's report when it was
    already measured (rows matched by shot id); the rest is measured now.  Not measurable: not confirmed, so the
    finding is recorded and nothing is bought."""
    rows = {str(r.get("shot_id")): r for r in (known or {}).get("lines") or []
            if r.get("shot_id") and r.get("verdict") != "NOT_MEASURED"}
    left = [x for x in lines if str(x.get("shot_id")) not in rows]
    fresh = check_clip(clip, task, left, runtime=runtime, force=True) if left else {}
    made = iter(fresh.get("lines") or [])
    out = []
    for line in lines:
        row = rows.get(str(line.get("shot_id"))) or next(made, None) or {}
        said = str(row.get("verdict") or f"NOT_MEASURED:{fresh.get('reason') or fresh.get('status') or 'NO_ROW'}")
        out.append({"confirmed": said in WRONG, "reason": said,
                    **{k: row[k] for k in ("own", "other", "nearest", "nearest_id") if row.get(k) not in (None, "")}})
    return out


def reviewer_notes(report: dict[str, Any]) -> dict[str, Any]:
    """What the final reviewer gets: only lines that did not sound like their own speaker; {} when there are none."""
    rows = []
    for uid, unit in sorted((report.get("units") or {}).items()):
        for line in unit.get("lines") or []:
            if line.get("verdict") in WRONG:
                rows.append({"unit_id": uid, "speaker": line["speaker"], "line": line["text"],
                             "sounds_like": line["nearest"] if line["verdict"] == "OTHER_VOICE" else "nobody in the clip",
                             "own_voice_score": line["own"], "nearest_other_score": line["other"],
                             "pitch_from_own_voice_semitones": line.get("pitch_from_own_st")})
    if not rows:
        return {}
    return {"note": "Local measurement, a hint only: these lines sounded unlike their own speaker's locked voice. Listen "
                    "to each one. Report it as a problem only when you hear the wrong voice or accent yourself.",
            "lines": rows}


if __name__ == "__main__":
    print(json.dumps(measure(json.load(sys.stdin)), ensure_ascii=False))
