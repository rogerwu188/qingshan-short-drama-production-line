#!/usr/bin/env python3
"""S7 fallback music bed: one continuous, scene-matched music bed when the episode has no paid music cue.

Owner 2026-12-09 (Mac action clips L01/L02/L03 shipped with NO music: the music provider failed twice and the default
cue was dropped -- BGM_PROVIDER_TWICE_FAILED_V1 -- or the episode was switched to NONE to close the budget): every
clip gets one music bed under the whole cut, matched to the scene (an action / tension bed under a fight), never in
one shot and gone in the next, ducked under the lines.  Free: no provider call.

Source, in order (:func:`choose`):
1. the series music bank -- music this line already paid for and QA-passed (``<engine>/workflow/nalu/*/assembly/
   <EP>_BGM_SELECTION.json`` selected files and the series cue cache ``<runtime>/sources/<scope>/bgm``), scored
   against the episode mood by its generation prompt (:func:`prompt_mood_score`).  A bank track that does not match an
   ACTION episode is kept as the harmonic bed and a procedural percussion layer is added on top.
2. a procedural underscore synthesised here (:func:`synthesize`): deterministic (seeded), owned by the studio, no
   licence question -- ACTION: a driving low ostinato + low tom / boom percussion over a minor drone (i-VI-VII-i);
   TENSION: drone + heartbeat pulse; DRAMA: slow minor pad.

Mood (:func:`classify_mood`) from the production brief (style / synopsis / episode title) and the contract's shot
text: ACTION when fight words dominate, TENSION on threat words, else DRAMA.

An explicit creative silence stays silent: ``audio_contract.bgm`` = ``NONE_CREATIVE_SILENCE`` (or a dict with
``"creative_silence": true``).  A plain NONE / NONE_WHOLE_EPISODE / NO_BGM -- what a budget close or a provider
failure writes -- gets the bed (owner: the default is music).  ``NALU_S7_FALLBACK_MUSIC=off`` disables it.
"""
from __future__ import annotations

import json
import math
import os
import re
from pathlib import Path
from typing import Any, Iterable

SCHEMA = "nalu.s7_music_bed_plan.v1"
ENABLE_ENV = "NALU_S7_FALLBACK_MUSIC"
SR = 48000
AUDIO_EXT = (".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg")

ACTION_WORDS = (
    "fight", "brawl", "punch", "kick", "shoot", "shot", "gun", "muzzle", "recoil", "sword", "blade", "slash", "stab",
    "knife", "tackle", "chokehold", "strike", "duel", "clash", "parry", "battle", "combat", "ambush", "attack", "chase",
    "explosion", "dodge", "lunge", "throw", "slam", "smash", "crash", "gunfight", "action",
    "打", "斗", "战", "剑", "刀", "枪", "拳", "踢", "砍", "刺", "劈", "挡", "格", "射", "追", "杀", "撞", "摔", "掌", "斩")
TENSION_WORDS = (
    "threat", "danger", "tension", "suspense", "menace", "standoff", "hunt", "fear", "trap", "betray", "secret",
    "危", "险", "惧", "逼", "威胁", "对峙", "埋伏", "阴谋", "紧张")
#: words in a music prompt that make it an action / tension cue
PROMPT_ACTION = ("action", "fight", "battle", "driving", "percussion", "drum", "taiko", "pounding", "chase", "epic",
                 "aggressive", "propulsive", "ostinato", "combat", "war", "战", "鼓", "激烈", "打斗")
PROMPT_TENSION = ("tension", "suspense", "dark", "ominous", "thriller", "menacing", "building", "pulse", "低沉",
                  "紧张", "悬疑", "压迫")
PROMPT_CALM = ("gentle", "soft", "romantic", "warm", "tender", "calm", "peaceful", "lullaby", "restrained",
               "温柔", "舒缓", "抒情")
ACTION_SHARE = 0.3


def enabled(environ: dict[str, str] | None = None) -> bool:
    raw = str((os.environ if environ is None else environ).get(ENABLE_ENV) or "").strip().lower()
    return raw not in ("0", "off", "false", "no")


def creative_silence(contract: dict[str, Any] | None) -> bool:
    """True only for a deliberate, authored no-music choice (not a budget close / provider-failure NONE)."""
    bgm = ((contract or {}).get("audio_contract") or {}).get("bgm") if isinstance(contract, dict) else None
    if isinstance(bgm, dict):
        return bool(bgm.get("creative_silence")) or str(bgm.get("mode") or "").upper() == "NONE_CREATIVE_SILENCE"
    return str(bgm or "").strip().upper() == "NONE_CREATIVE_SILENCE"


# ------------------------------------------------------------------------------------------------ mood
def _texts(value: Any) -> Iterable[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for v in value.values():
            yield from _texts(v)
    elif isinstance(value, list):
        for v in value:
            yield from _texts(v)


def _hits(text: str, words: Iterable[str]) -> int:
    low = text.lower()
    n = 0
    for w in words:
        if re.match(r"[a-z]", w):
            n += len(re.findall(r"\b" + re.escape(w) + r"\w*", low))
        else:
            n += low.count(w)
    return n


def classify_mood(contract: dict[str, Any] | None, brief: dict[str, Any] | None) -> dict[str, Any]:
    """{"mood": ACTION|TENSION|DRAMA, "action_shot_share", "brief_action_hits", "tension_hits"}."""
    shots = [s for s in (contract or {}).get("shots") or [] if isinstance(s, dict)]
    action_shots = 0
    tension = 0
    for shot in shots:
        text = " ".join(t for t in _texts({k: v for k, v in shot.items() if k not in ("shot_id", "scene_id")}))
        if _hits(text, ACTION_WORDS) >= 1:
            action_shots += 1
        tension += _hits(text, TENSION_WORDS)
    brief_text = " ".join(str((brief or {}).get(k) or "") for k in ("style", "synopsis", "episode_title", "genre"))
    brief_action = _hits(brief_text, ACTION_WORDS)
    tension += _hits(brief_text, TENSION_WORDS)
    share = action_shots / len(shots) if shots else 0.0
    if share >= ACTION_SHARE or brief_action >= 3:
        mood = "ACTION"
    elif tension >= 2 or share > 0 or brief_action:
        mood = "TENSION"
    else:
        mood = "DRAMA"
    return {"mood": mood, "action_shot_share": round(share, 3), "brief_action_hits": brief_action,
            "tension_hits": tension}


def prompt_action_hits(prompt: str) -> int:
    return _hits(re.sub(r"\b(no|without|never|not)\b[^,;.:]*", " ", str(prompt or "").lower()), PROMPT_ACTION)


def prompt_mood_score(prompt: str, mood: str) -> int:
    """How well a bank track's generation prompt fits the mood (higher is better; may be negative)."""
    # a negated mention ("no drum hits", "without percussion") is not the instrument
    text = re.sub(r"\b(no|without|never|not)\b[^,;.:]*", " ", str(prompt or "").lower())
    action, tension, calm = _hits(text, PROMPT_ACTION), _hits(text, PROMPT_TENSION), _hits(text, PROMPT_CALM)
    if mood == "ACTION":
        return 3 * action + tension - calm
    if mood == "TENSION":
        return 2 * tension + action - calm
    return calm + tension - action


# ------------------------------------------------------------------------------------------------ bank
def collect_bank(engine_workflow: Path | None, series_dir: Path | None, episode: str) -> list[dict[str, Any]]:
    """Music this line already paid for and QA-passed: [{path, prompt, source_key, origin}] (existing files only)."""
    prompts: dict[str, str] = {}
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    root = Path(engine_workflow) if engine_workflow else None
    if root is not None and root.is_dir():
        for plan in sorted(root.glob("E*/preproduction/bgm/*_BGM_SOURCE_PLAN.json")):
            for gen in (_read(plan) or {}).get("generations") or []:
                if isinstance(gen, dict) and gen.get("source_key"):
                    prompts[str(gen["source_key"])] = str(gen.get("prompt") or "")
        for sel in sorted(root.glob("E*/assembly/E*_BGM_SELECTION.json")):
            payload = _read(sel) or {}
            for key, src in (payload.get("sources") or {}).items():
                if not isinstance(src, dict) or str(src.get("status") or "") != "PASS":
                    continue
                path = Path(str(src.get("selected") or ""))
                if path.suffix.lower() in AUDIO_EXT and path.is_file() and str(path) not in seen:
                    seen.add(str(path))
                    rows.append({"path": str(path), "source_key": str(key), "prompt": prompts.get(str(key), ""),
                                 "origin": f"BGM_SELECTION:{sel.parent.parent.name}"})
    if series_dir is not None and Path(series_dir).is_dir():
        for key_dir in sorted(p for p in Path(series_dir).iterdir() if p.is_dir()):
            for path in sorted(key_dir.iterdir()):
                if path.suffix.lower() in AUDIO_EXT and path.is_file() and str(path) not in seen:
                    seen.add(str(path))
                    rows.append({"path": str(path), "source_key": key_dir.name, "prompt": prompts.get(key_dir.name, ""),
                                 "origin": "SERIES_CUE_CACHE"})
                    break   # one candidate per cached cue
    return rows


def _read(path: Path) -> Any:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def choose(bank: list[dict[str, Any]], mood: str) -> dict[str, Any]:
    """{"source": bank row | None, "score", "layers": [...procedural layers...], "basis"}."""
    if bank:
        scored = sorted(((prompt_mood_score(r.get("prompt") or "", mood), i, r) for i, r in enumerate(bank)),
                        key=lambda t: (-t[0], t[1]))
        score, _, best = scored[0]
        # an ACTION episode over a bank track that is not itself driving: a procedural percussion layer on top
        layers = ["percussion"] if mood == "ACTION" and prompt_action_hits(best.get("prompt") or "") < 2 else []
        return {"source": best, "score": score, "layers": layers,
                "basis": "SERIES_MUSIC_BANK" + ("+PROCEDURAL_PERCUSSION" if layers else "")}
    layers = {"ACTION": ["drone", "ostinato", "percussion"], "TENSION": ["drone", "pulse"]}.get(mood, ["pad"])
    return {"source": None, "score": None, "layers": layers, "basis": "PROCEDURAL_UNDERSCORE"}


def build_plan(*, episode: str, contract: dict[str, Any] | None, brief: dict[str, Any] | None,
               engine_workflow: Path | None, series_dir: Path | None) -> dict[str, Any]:
    mood = classify_mood(contract, brief)
    bank = collect_bank(engine_workflow, series_dir, episode)
    chosen = choose(bank, mood["mood"])
    return {"schema": SCHEMA, "episode": episode, **mood, "bank_size": len(bank), "bank": bank, **chosen,
            "provider_posts": 0}


# ------------------------------------------------------------------------------------------------ synthesis
TEMPO = {"ACTION": 128.0, "TENSION": 88.0, "DRAMA": 70.0}
ROOT_HZ = 55.0                      # A1
PROGRESSION = (0, -4, -2, 0)        # i - VI - VII - i in semitones from the root (A, F, G, A)


def _saw(freq: float, t: Any, harmonics: int = 10) -> Any:
    import numpy as np  # noqa: PLC0415
    out = np.zeros_like(t)
    for k in range(1, harmonics + 1):
        if freq * k > 6000:
            break
        out += np.sin(2 * math.pi * freq * k * t) / k
    return out


def _lowpass(x: Any, hz: float) -> Any:
    from scipy.signal import butter, sosfilt  # noqa: PLC0415
    return sosfilt(butter(2, hz, btype="lowpass", fs=SR, output="sos"), x)


def synthesize(layers: list[str], mood: str, seconds: float, seed: int = 12) -> Any:
    """Stereo float32 (n, 2) procedural underscore, RMS-normalised to 0 dBFS-RMS-relative 1.0 (scaled by the mixer)."""
    import numpy as np  # noqa: PLC0415
    n = max(1, int(round(seconds * SR)))
    t = np.arange(n) / SR
    rng = np.random.default_rng(seed)
    bpm = TEMPO.get(mood, 80.0)
    beat = 60.0 / bpm
    bar = 4 * beat
    chord_len = 2 * bar
    mono = np.zeros(n)
    chord_idx = (t // chord_len).astype(int) % len(PROGRESSION)
    semis = np.array(PROGRESSION)[chord_idx]
    root = ROOT_HZ * (2.0 ** (semis / 12.0))
    if "drone" in layers or "pad" in layers:
        phase_root = 2 * math.pi * np.cumsum(root) / SR
        drone = np.zeros(n)
        for mult, gain in ((1.0, 1.0), (1.5, 0.6), (2.0, 0.5), (3.0, 0.25)):   # root, fifth, octave, 12th
            for det in (-0.004, 0.004):
                ph = phase_root * mult * (1 + det)
                drone += gain * sum(np.sin(k * ph) / k for k in range(1, 6))
        swell = 0.75 + 0.25 * np.sin(2 * math.pi * t / (chord_len * 2))
        drone = _lowpass(drone * swell, 700.0 if "drone" in layers else 1200.0)
        mono += drone / (np.sqrt(np.mean(drone ** 2)) + 1e-9) * (0.5 if "pad" not in layers else 1.0)
    if "ostinato" in layers:
        step = beat / 4.0                                   # 16ths
        idx = (t // step).astype(int)
        local = t - idx * step
        env = np.exp(-local / (step * 0.45))
        accent = np.where(idx % 4 == 0, 1.0, 0.65)
        octave = np.where((idx // 8) % 2 == 1, 2.0, 1.0)
        ph = 2 * math.pi * np.cumsum(root * 2 * octave) / SR
        osti = sum(np.sin(k * ph) / k for k in range(1, 8)) * env * accent
        osti = _lowpass(osti, 1500.0)
        mono += osti / (np.sqrt(np.mean(osti ** 2)) + 1e-9) * 0.55
    if "percussion" in layers or "pulse" in layers:
        perc = np.zeros(n)
        hits: list[tuple[float, float, float]] = []      # (time, gain, low)
        bars = int(seconds / bar) + 2
        for b in range(bars):
            t0 = b * bar
            if "percussion" in layers:
                pattern = ((0.0, 1.0), (1.5, 0.6), (2.0, 0.85), (3.0, 0.7), (3.5, 0.5))
                for pos, g in pattern:
                    hits.append((t0 + pos * beat, g, 1.0))
                if b % 4 == 3:
                    hits.append((t0 + 3.75 * beat, 0.6, 1.0))
                if b % 4 == 0:
                    hits.append((t0, 1.4, 0.7))          # the downbeat boom every 4 bars
            else:                                         # heartbeat pulse
                hits.append((t0, 1.0, 1.0))
                hits.append((t0 + 0.28, 0.7, 1.0))
                hits.append((t0 + 2 * beat, 0.9, 1.0))
                hits.append((t0 + 2 * beat + 0.28, 0.6, 1.0))
        dur = int(0.45 * SR)
        tt = np.arange(dur) / SR
        for when, g, low in hits:
            s = int(when * SR)
            if s >= n:
                continue
            f = (70.0 * low) * np.exp(-tt * 6.0) + 38.0 * low
            body = np.sin(2 * math.pi * np.cumsum(f) / SR) * np.exp(-tt * 7.0)
            click = rng.standard_normal(dur) * np.exp(-tt * 90.0) * 0.25
            seg = (body + click) * g
            e = min(n, s + dur)
            perc[s:e] += seg[: e - s]
        perc = _lowpass(perc, 2500.0)
        mono += perc / (np.sqrt(np.mean(perc ** 2)) + 1e-9) * (0.8 if "percussion" in layers else 0.6)
    if not np.any(mono):
        return np.zeros((n, 2), dtype=np.float32)
    # gentle stereo: the right channel lags 7 ms
    lag = int(0.007 * SR)
    right = np.concatenate([mono[:lag] * 0.0, mono[:-lag]]) if lag < n else mono
    out = np.stack([mono, 0.85 * right + 0.15 * mono], axis=1)
    out /= np.sqrt(np.mean(out ** 2)) + 1e-9
    return out.astype(np.float32)


# ------------------------------------------------------------------------------------------------ mix helpers
def window_duck_gain_db(windows: list[dict[str, Any]], n: int, *, duck_db: float = -10.0, merge_gap_s: float = 0.8,
                        attack_s: float = 0.25, release_s: float = 0.6) -> Any:
    """Per-sample gain (dB) that ducks the bed under the dialogue windows only (an impact never pumps the music):
    windows closer than ``merge_gap_s`` merge, raised-cosine ramps reach the full duck at the window start and leave
    it over ``release_s``."""
    import numpy as np  # noqa: PLC0415
    spans = sorted((float(w["start"]), float(w["end"])) for w in windows or []
                   if float(w.get("end", 0)) > float(w.get("start", 0)))
    merged: list[list[float]] = []
    for a, b in spans:
        if merged and a - merged[-1][1] < merge_gap_s:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    env = np.zeros(n)
    t = np.arange(n) / SR
    for a, b in merged:
        x = np.minimum(np.clip((t - (a - attack_s)) / attack_s, 0, 1), np.clip(((b + release_s) - t) / release_s, 0, 1))
        env = np.maximum(env, 0.5 - 0.5 * np.cos(np.pi * x))
    return env * float(duck_db), merged


def trim_silent_edges(x: Any, *, below_db: float = 30.0, frame_s: float = 0.05) -> Any:
    """Drop a source's quiet intro / outro (frames ``below_db`` under its median level) so a loop never plays a gap."""
    import numpy as np  # noqa: PLC0415
    hop = max(1, int(frame_s * SR))
    n = len(x) // hop
    if n < 4:
        return x
    mono = x[: n * hop].mean(axis=1) if x.ndim > 1 else x[: n * hop]
    db = 20 * np.log10(np.sqrt((mono.reshape(n, hop) ** 2).mean(axis=1)) + 1e-9)
    live = np.where(db >= np.median(db) - below_db)[0]
    if not len(live):
        return x
    return x[live[0] * hop:(live[-1] + 1) * hop]


def level_ride(x: Any, *, window_s: float = 0.8, max_boost_db: float = 12.0, max_cut_db: float = 6.0) -> Any:
    """Slow gain ride toward the bed's own median level (a restrained source's near-silent passages come up, a swell
    comes down a little), so the bed is continuous at a steady level.  Smoothed over ``window_s``; no pumping."""
    import numpy as np  # noqa: PLC0415
    hop = max(1, int(0.05 * SR))
    n = len(x) // hop
    if n < 4:
        return x
    mono = x[: n * hop].mean(axis=1)
    rms = np.sqrt((mono.reshape(n, hop) ** 2).mean(axis=1)) + 1e-9
    k = max(1, int(window_s / 0.05))
    rms = np.convolve(rms, np.ones(k) / k, mode="same")
    gain_db = np.clip(20 * np.log10(np.median(rms) / rms), -max_cut_db, max_boost_db)
    gain_db = np.convolve(gain_db, np.ones(k) / k, mode="same")
    per = np.repeat(10 ** (gain_db / 20.0), hop)
    per = np.concatenate([per, np.full(len(x) - len(per), per[-1])])
    return (x * per[:, None]).astype(np.float32)


def loop_bed(x: Any, n: int, xfade_s: float = 3.0) -> Any:
    """Loop a stereo source to n samples with equal-power crossfades (one continuous bed)."""
    import numpy as np  # noqa: PLC0415
    if len(x) >= n:
        return x[:n].astype(np.float32)
    xf = min(int(xfade_s * SR), len(x) // 3)
    out = np.zeros((n, x.shape[1]), dtype=np.float32)
    pos = 0
    first = True
    while pos < n:
        if first:
            take = min(len(x), n)
            out[:take] = x[:take]
            pos = take
            first = False
            continue
        start = pos - xf
        m = min(xf, n - start)
        ramp = np.linspace(0.0, 1.0, m, endpoint=False)
        out[start:start + m] = out[start:start + m] * np.cos(ramp * math.pi / 2)[:, None] \
            + x[:m] * np.sin(ramp * math.pi / 2)[:, None]
        rest = min(len(x) - m, n - (start + m))
        if rest <= 0:
            break
        out[start + m:start + m + rest] = x[m:m + rest]
        pos = start + m + rest
    return out
