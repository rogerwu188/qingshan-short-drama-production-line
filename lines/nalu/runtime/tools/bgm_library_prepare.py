#!/usr/bin/env python3
"""Prepare a background-music library once, on a workstation (maintainer tool; the boxes never run this).

``analyse`` reads the delivered WAVs + ``library.json``, never writes to them, and produces:

* ``<out>/audio/<id>.opus`` -- leading / trailing silence trimmed, wide dynamics evened gently, -23 LUFS, Opus;
* ``<out>/ANALYSIS.json``   -- per track: duration, loop seam (checked on the rendered join), phrase entries, the
  natural ending, loudness, energy, tempo / key estimates, gain-ride depth and the sha256 of the encoded file.

``manifest`` merges the analysis with the labels, the listening notes and the credits into the repository manifest
(``configs/BGM_LIBRARY_V1.json``: no audio, no links) and the installed ``CREDITS.json`` (with source links).

    bgm_library_prepare.py analyse  --source <delivered dir> --out <dir>
    bgm_library_prepare.py manifest --source <delivered dir> --out <dir> --listen <listen.json> --manifest <file>
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import subprocess
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bgm_library as _lib

SR = _lib.SR
HOP = 960                       # 20 ms
TARGET_LUFS = -23.0
PEAK_LIMIT_DB = -2.0
EVEN_ABOVE_LRA = 9.0            # swells that jump out between two lines are ridden, steady tracks are left alone
EVEN_RATIO, EVEN_MAX_DB = 0.6, 9.0
MIN_LOOP_S = 16.0
OPUS_BITRATE = "160k"


def sha256_file(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


# ------------------------------------------------------------------------------------------------ measuring
def loudness(x: np.ndarray) -> tuple[float, float, float]:
    """(integrated LUFS, loudness range LU, true peak dBTP) by ffmpeg's EBU R128 meter."""
    run = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-f", "f32le", "-ar", str(SR), "-ac", "2", "-i", "-",
                          "-af", "ebur128=peak=true", "-f", "null", "-"], input=x.astype("<f4").tobytes(),
                         capture_output=True, check=False)
    text = run.stderr.decode("utf-8", "replace")
    tail = text[text.rfind("Summary:"):]

    def grab(pattern: str) -> float:
        m = re.search(pattern, tail)
        return float(m.group(1)) if m else float("nan")
    return grab(r"I:\s+(-?[\d.]+) LUFS"), grab(r"LRA:\s+(-?[\d.]+) LU"), grab(r"Peak:\s+(-?[\d.inf]+) dBFS")


def rms_db(mono: np.ndarray, win_s: float, hop: int = HOP) -> np.ndarray:
    """Centred RMS in dB on the feature grid."""
    n = len(mono) // hop + 1
    power = np.concatenate([[0.0], np.cumsum(mono.astype(np.float64) ** 2)])
    centre = np.arange(n) * hop
    half = int(win_s * SR / 2)
    lo, hi = np.clip(centre - half, 0, len(mono)), np.clip(centre + half, 0, len(mono))
    return 10 * np.log10((power[hi] - power[lo]) / np.maximum(hi - lo, 1) + 1e-12)


def trim_silence(x: np.ndarray) -> np.ndarray:
    """Cut the silence before the first and after the last sound; the decaying tail stays."""
    level = rms_db(x.mean(axis=1), 0.05)
    heard = np.flatnonzero(level > max(level.max() - 50.0, -62.0))
    if not len(heard):
        return x
    first, last = max(0, heard[0] * HOP - int(0.02 * SR)), min(len(x), heard[-1] * HOP + int(0.15 * SR))
    y = x[first:last].copy()
    ramp = int(0.01 * SR)
    y[:ramp] *= np.linspace(0, 1, ramp)[:, None]
    y[-ramp:] *= np.linspace(1, 0, ramp)[:, None]
    return y


def close_gaps(x: np.ndarray) -> np.ndarray:
    """A dead stretch in the middle of a track (over 1.5 s) becomes a half-second breath."""
    quiet = rms_db(x.mean(axis=1), 0.05) < -58.0
    edges = np.flatnonzero(np.diff(np.concatenate([[0], quiet.astype(int), [0]])))
    for a, b in list(zip(edges[::2], edges[1::2]))[::-1]:
        if a > 0 and b < len(quiet) and (b - a) * HOP > 1.5 * SR:
            x = np.concatenate([x[:a * HOP + SR // 4], x[b * HOP - SR // 4:]])
    return x


def even_dynamics(x: np.ndarray) -> tuple[np.ndarray, float]:
    """Sixty per cent of each swell (1.5 s level against the median) is taken back, at most ``EVEN_MAX_DB``; the intro
    and the closing decay are never lifted.  Returns (audio, deepest gain move in dB)."""
    mono = x.mean(axis=1)
    level = rms_db(mono, 1.5)
    body = level[level > level.max() - 30]
    gain = np.clip(-EVEN_RATIO * (level - np.median(body)), -EVEN_MAX_DB, EVEN_MAX_DB)
    quiet = level < level.max() - 30
    gain[quiet] = np.minimum(gain[quiet], 0)
    edge = int(4.0 * SR / HOP)
    ramp = np.linspace(1, 0, min(edge, len(gain)))
    gain[-len(ramp):] = np.where(gain[-len(ramp):] > 0, gain[-len(ramp):] * ramp, gain[-len(ramp):])
    k = np.hanning(int(1.2 * SR / HOP) | 1)
    gain = np.convolve(np.pad(gain, len(k) // 2, mode="edge"), k / k.sum(), mode="valid")
    full = np.interp(np.arange(len(x)), np.arange(len(gain)) * HOP, gain)
    return (x * 10 ** (full / 20)[:, None]).astype(np.float32), round(float(np.abs(gain).max()), 1)


# ------------------------------------------------------------------------------------------------ features
def features(mono: np.ndarray) -> dict[str, np.ndarray]:
    """Per 20 ms frame: 12 chroma + 20 log bands (each unit-scaled), onset strength, 0.4 s level."""
    size = 4096
    pad = np.pad(mono, (size // 2, size))
    n = len(mono) // HOP + 1
    win = np.hanning(size)
    freqs = np.fft.rfftfreq(size, 1 / SR)
    use = (freqs > 55) & (freqs < 5000)
    pitch = (np.round(12 * np.log2(freqs[use] / 440.0)) % 12).astype(int)
    chroma_map = np.zeros((use.sum(), 12)); chroma_map[np.arange(use.sum()), pitch] = 1
    edges = np.geomspace(60, 12000, 22)
    bands = np.stack([((freqs >= a) & (freqs < b)) for a, b in zip(edges[:-2], edges[2:])], axis=1).astype(float)
    chroma, mel = np.zeros((n, 12)), np.zeros((n, bands.shape[1]))
    for s in range(0, n, 512):
        idx = np.arange(s, min(n, s + 512))
        frames = np.stack([pad[i * HOP:i * HOP + size] for i in idx]) * win
        mag = np.abs(np.fft.rfft(frames, axis=1))
        chroma[idx] = mag[:, use] ** 2 @ chroma_map
        mel[idx] = np.log10(mag ** 2 @ bands + 1e-6)
    onset = np.concatenate([[0], np.maximum(np.diff(mel, axis=0), 0).sum(axis=1)])
    return {"chroma": chroma / (np.linalg.norm(chroma, axis=1, keepdims=True) + 1e-9), "mel": mel, "onset": onset,
            "level": rms_db(mono, 0.4)}


def tempo_and_key(f: dict[str, np.ndarray]) -> tuple[int | None, str]:
    o = f["onset"] - f["onset"].mean()
    ac = np.correlate(o, o, "full")[len(o) - 1:]
    lags = np.arange(int(60 / 150 / 0.02), int(60 / 50 / 0.02))
    best = lags[np.argmax(ac[lags])] if len(ac) > lags[-1] else None
    bpm = round(60 / (best * 0.02)) if best is not None and ac[best] > 0.25 * ac[0] else None
    major = np.array([6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88])
    minor = np.array([6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17])
    mean = np.roll(f["chroma"].mean(axis=0), -3)        # index 0 = A -> index 0 = C
    names = ["C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B"]
    score = {(names[k], m): np.corrcoef(np.roll(p, k), mean)[0, 1]
             for k in range(12) for m, p in (("major", major), ("minor", minor))}
    tonic, mode = max(score, key=score.get)
    return bpm, f"{tonic} {mode}"


# ------------------------------------------------------------------------------------------------ loop seam
def seam_report(x: np.ndarray, loop_start: float, loop_end: float, xfade: float) -> dict[str, float]:
    """Judge the rendered join against the track's own behaviour: level step across it, the strongest spectral
    jump in it and the largest sample step, each relative to what the track does anyway (<= 1 is unremarkable)."""
    joined, at = _lib.join(x, loop_start, loop_end, xfade)
    around = slice(max(0, at - int(4 * SR)), min(len(joined), at + int(4 * SR)))
    piece = joined[around].mean(axis=1); centre = at - around.start
    track = x.mean(axis=1)
    fp, ft = features(piece), features(track)
    c, w = centre // HOP, int((xfade / 2 + 0.15) * SR / HOP)
    zone = slice(max(1, c - w), c + w + 1)

    def step(level: np.ndarray) -> np.ndarray:
        d = int(0.5 * SR / HOP)
        return np.abs(level[2 * d:] - level[:-2 * d])
    steps = step(ft["level"][: max(1, int(len(ft["level"]) * 0.9))])
    d = int(0.5 * SR / HOP)
    here = abs(fp["level"][min(len(fp["level"]) - 1, c + d)] - fp["level"][max(0, c - d)])
    diff_p, diff_t = np.abs(np.diff(piece)), np.abs(np.diff(track))
    z = slice(max(0, centre - int(w * HOP)), centre + int(w * HOP))
    dip = float(np.median(fp["level"]) - fp["level"][zone].min())
    return {"level_step_db": round(float(here), 2),
            "level_step_ratio": round(float(here / max(np.percentile(steps, 90), 1.5)), 2),
            "spectral_jump_ratio": round(float(fp["onset"][zone].max() / max(np.percentile(ft["onset"], 99), 1e-6)), 2),
            "sample_step_ratio": round(float(diff_p[z].max() / max(diff_t.max(), 1e-9)), 2),
            "dip_db": round(dip, 1), "track_dip_db": round(float(np.median(ft["level"]) - np.percentile(ft["level"], 5)), 1)}


def seam_ok(r: dict[str, float]) -> bool:
    return (r["level_step_db"] <= 4.0 or r["level_step_ratio"] <= 1.0) and r["spectral_jump_ratio"] <= 1.15 \
        and r["sample_step_ratio"] <= 1.05 and r["dip_db"] <= max(5.0, min(9.0, r["track_dip_db"]))


def find_loop(x: np.ndarray, f: dict[str, np.ndarray], body_end: float) -> dict[str, Any] | None:
    """The best (loop_start, loop_end, crossfade): the two places whose surroundings sound most alike, aligned on
    the beat, then checked on the rendered join.  None when no candidate passes the check."""
    q = 5                                                # 100 ms search grid
    vec = np.concatenate([f["chroma"] * 1.5, (f["mel"] - f["mel"].mean(0)) / (f["mel"].std() + 1e-9) * 0.35,
                          (f["onset"] / (f["onset"].std() + 1e-9))[:, None] * 0.25, f["level"][:, None] / 8.0], axis=1)
    v = vec[:(len(vec) // q) * q].reshape(-1, q, vec.shape[1]).mean(axis=1)
    n, ctx = len(v), 12                                  # +-1.2 s of context
    dist = np.sqrt(np.maximum((v ** 2).sum(1)[:, None] + (v ** 2).sum(1)[None] - 2 * v @ v.T, 0))
    cum = np.zeros((n, n))
    for k in range(-ctx, ctx + 1):
        shifted = np.full((n, n), np.nan)
        a, b = max(0, -k), min(n, n - k)
        shifted[a:b, a:b] = dist[a + k:b + k, a + k:b + k]
        cum += shifted
    cum /= 2 * ctx + 1
    end_max = min(n - ctx - 1, int(body_end * 10))
    min_len = int(max(MIN_LOOP_S, 0.35 * n / 10) * 10)
    rows = []
    for s in range(ctx + 5, end_max - min_len):
        for e in range(s + min_len, end_max + 1):
            if not math.isnan(cum[s, e]):
                rows.append((cum[s, e] - 0.25 * (e - s) / n, s, e))
    rows.sort()
    tried: list[tuple[int, int]] = []
    best = None
    for _, s, e in rows:
        if any(abs(s - a) < 10 and abs(e - b) < 10 for a, b in tried):
            continue
        tried.append((s, e))
        if len(tried) > 14:
            break
        # align: slide the end +-80 ms so the onsets around both points coincide
        so = f["onset"][s * q - 60:s * q + 61]
        slides = [(-float(np.dot(so, f["onset"][e * q + d - 60:e * q + d + 61])), abs(d), d) for d in range(-4, 5)
                  if e * q + d + 61 <= len(f["onset"]) and len(so) == 121]
        d = min(slides)[2] if slides else 0
        loop_start, loop_end = s * q * HOP / SR, (e * q + d) * HOP / SR
        for xfade in (1.0, 0.4, 2.0):
            if loop_start < xfade or loop_end + xfade > len(x) / SR:
                continue
            report = seam_report(x, loop_start, loop_end, xfade)
            score = max(report["level_step_db"] / 4, report["spectral_jump_ratio"], report["sample_step_ratio"])
            if best is None or (seam_ok(report), -score) > (best["ok"], -best["score"]):
                best = {"loop_start_s": round(loop_start, 3), "loop_end_s": round(loop_end, 3), "xfade_s": xfade,
                        "seam": report, "ok": seam_ok(report), "score": score}
        if best and best["ok"] and best["score"] < 0.75:
            break
    return best


def ending(f: dict[str, np.ndarray]) -> dict[str, Any]:
    """The last attack, the decay after it, and whether the track closes by itself (the level has fallen at least
    18 dB below its body when the file ends)."""
    level = f["level"]
    body = float(np.median(level))
    end_level = float(level[-int(0.3 / 0.02):].mean())
    strong = np.flatnonzero((f["onset"] > np.percentile(f["onset"], 90)) & (level > body - 18))
    last = strong[-1] * 0.02 if len(strong) else 0.0
    return {"natural": body - end_level >= 18.0, "last_attack_s": round(float(last), 2),
            "tail_s": round(len(level) * 0.02 - float(last), 2)}


def entries(f: dict[str, np.ndarray], total: float) -> list[float]:
    """Places the music can come in: 0 and up to two later phrase starts (an attack after the quietest breath in
    its neighbourhood), at least 15 s apart, with 25 s left to play."""
    out = [0.0]
    onset, level = f["onset"], f["level"]
    strong = np.flatnonzero(onset > np.percentile(onset, 92))
    cand = [(level[max(0, i - 25):max(1, i - 3)].min() - level[i:i + 25].max(), i * 0.02) for i in strong
            if 15 <= i * 0.02 <= total - 25]
    for _, t in sorted(cand):
        if all(abs(t - o) >= 15 for o in out):
            out.append(round(max(0.0, t - 0.06), 2))
        if len(out) == 3:
            break
    return sorted(out)


def analyse_track(job: tuple[dict[str, Any], str, str]) -> dict[str, Any]:
    row, source, out = job
    src = Path(source) / row["file"]
    x = _lib.decode(src)
    x = close_gaps(trim_silence(x))
    _, lra, _ = loudness(x)
    ridden = 0.0
    if lra > EVEN_ABOVE_LRA:
        x, ridden = even_dynamics(x)
    lufs, lra_after, peak = loudness(x)
    gain = min(TARGET_LUFS - lufs, PEAK_LIMIT_DB - peak)
    x = (x * 10 ** (gain / 20)).astype(np.float32)
    f = features(x.mean(axis=1))
    total = len(x) / SR
    end = ending(f)
    body_end = min(end["last_attack_s"], total - 1.5) if end["natural"] else total - 2.5
    loop = find_loop(x, f, body_end)
    bpm, key = tempo_and_key(f)
    dest = Path(out) / "audio" / f"{row['id']}.opus"
    dest.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "f32le", "-ar", str(SR), "-ac", "2", "-i", "-", "-c:a",
                    "libopus", "-b:a", OPUS_BITRATE, "-application", "audio", "-map_metadata", "-1", "-fflags",
                    "+bitexact", str(dest)], input=x.astype("<f4").tobytes(), check=True)
    attacks = float((f["onset"] > np.percentile(f["onset"], 50) * 4).mean())
    return {"id": row["id"], "file": f"audio/{dest.name}", "sha256": sha256_file(dest), "bytes": dest.stat().st_size,
            "source_sha256": sha256_file(src), "duration_s": round(total, 3), "loudness_lufs": round(lufs + gain, 1),
            "loudness_range_lu": round(lra_after, 1), "loudness_range_before_lu": round(lra, 1),
            "evened_db": ridden, "true_peak_dbtp": round(peak + gain, 1), "bpm": bpm, "key": key,
            "attack_rate": round(attacks, 4),
            "loop": loop if loop and loop["ok"] else None, "loop_rejected": loop if loop and not loop["ok"] else None,
            "entries_s": entries(f, total), "ending": end}


def cmd_analyse(a: argparse.Namespace) -> int:
    rows = json.loads((a.source / "library.json").read_text(encoding="utf-8"))
    rows = [r for r in rows if not a.only or r["id"] in a.only]
    with ProcessPoolExecutor(a.jobs) as pool:
        done = list(pool.map(analyse_track, [(r, str(a.source), str(a.out)) for r in rows]))
    path = a.out / "ANALYSIS.json"
    old = {r["id"]: r for r in json.loads(path.read_text(encoding="utf-8"))} if path.is_file() and a.only else {}
    old.update({r["id"]: r for r in done})
    path.write_text(json.dumps(list(old.values()), ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({"tracks": len(done), "loopable": sum(bool(r["loop"]) for r in done),
                      "natural_endings": sum(r["ending"]["natural"] for r in done),
                      "evened": sum(r["evened_db"] > 0 for r in done),
                      "mib": round(sum(r["bytes"] for r in done) / 2 ** 20, 1)}))
    return 0


# ------------------------------------------------------------------------------------------------ manifest
CHINESE = re.compile("二胡|胡琴|琵琶|筝|古琴|箫|笛|阮|三弦|鼓")
STYLE_OF = {"ancient_cn": {"ancient chinese", "chinese fantasy"}, "fantasy_xianxia": {"ancient chinese", "chinese fantasy"}}


def parse_license(text: str) -> dict[str, Any]:
    """Author, licence name and its duties from the collector's free text (links are dropped)."""
    flat = re.sub(r"https?://\S+", "", text or "").strip()
    out: dict[str, Any] = {"content_id": "Content ID" in flat}
    cc = re.search(r"CC BY(?:-SA)? \d\.\d", flat)
    if flat.startswith(("原创合成", "本地原创")):
        out.update(license="original studio work", author="NALU Studio")
    elif cc:
        out.update(license=cc.group(0), attribution_required=True)
    elif "CC0" in flat:
        out["license"] = "CC0 1.0"
    elif "Pixabay" in flat:
        out["license"] = "Pixabay Content License"
    elif "SheetSound" in flat or "免费商用免署名" in flat:
        out.update(license="SheetSound free licence", author="SheetSound")
    elif "NiftyShelf" in flat:
        out.update(license="NiftyShelf free licence", attribution_required=True)
    elif "Otomusu" in flat:
        out.update(license="Otomusu licence", attribution_required=True)
    elif "StockTune" in flat:
        out.update(license="public domain (StockTune)")
    if "author" not in out:
        head = re.split(r"[|;；]", flat)
        by = re.search(r"\bby ([^|;；]+)", head[0] if " by " in head[0] else flat)
        if by:
            out["author"] = by.group(1).strip()
        elif "performed and recorded by" in flat:
            out["author"] = re.search(r"recorded by ([^|]+)", flat).group(1).strip()
        elif "BudgetPixel AI" in flat:
            out["author"] = "BudgetPixel AI"
        elif len(head) > 2 and "Licen" not in head[1] and head[1].strip():
            out["author"] = head[1].strip()
    if out.get("author") == "Kevin MacLeod":
        out["author"] = "Kevin MacLeod (incompetech.com)"
    return out


def heard_moods(label: str, heard: dict[str, Any] | None) -> tuple[dict[str, float], str | None]:
    """(mood -> cost, the label it replaced).  A confident listener who hears neither choice as the delivered label
    replaces it, unless the two are near-synonyms (mystery / scheming); an unsure one only adds alternatives.  The
    second mood of a comic track is a caper, not the real thing, and costs more."""
    if not heard:
        return {label: 0.0}, None
    first, second = (list(heard["mood"]) + [None])[:2]
    sure = {"high": 2, "medium": 1, "low": 0}[str(heard.get("confidence") or "low").lower()]
    moods = {first: (0.5, 0.15, 0.0)[sure], **({second: (0.9, 0.6, 0.4)[sure]} if second else {})}
    if first == "comic_bounce" and second:
        moods[second] += 0.5
    if label in moods:
        moods[label] = min(moods[label], 0.3 if first == "comic_bounce" else 0.2)
        return moods, None
    if sure == 2 and label not in _lib.NEIGHBOURS.get(first, []) and first not in _lib.NEIGHBOURS.get(label, []):
        return moods, label
    moods[label] = (0.2, 0.4, 0.4)[sure]
    return moods, None


def cmd_manifest(a: argparse.Namespace) -> int:
    delivered = {r["id"]: r for r in json.loads((a.source / "library.json").read_text(encoding="utf-8"))}
    analysis = json.loads((a.out / "ANALYSIS.json").read_text(encoding="utf-8"))
    heard = {r["id"]: r for r in json.loads(a.listen.read_text(encoding="utf-8"))}
    decided = json.loads(a.decisions.read_text(encoding="utf-8")) if a.decisions else {}
    rates = sorted(r["attack_rate"] for r in analysis)
    tracks, links = [], {}
    for row in sorted(analysis, key=lambda r: r["id"]):
        src, ear, fixed = delivered[row["id"]], heard.get(row["id"]), decided.get(row["id"], {})
        moods, replaced = heard_moods(src["mood"], ear)
        family, rank, style = src["family"], 0.3, str((ear or {}).get("style") or "")
        if ear:
            quality = int(ear["quality"]["rating"] if isinstance(ear["quality"], dict) else ear["quality"])
            rank = {5: 0.0, 4: 0.1, 3: 0.3, 2: 0.9, 1: 1.5}[quality] \
                + {"good": 0.0, "usable": 0.15, "distracting": 0.45}[str(ear["under_dialogue"]).split()[0].strip(".,;:，").lower()]
            wanted = STYLE_OF.get(family)
            if wanted and style.lower() not in wanted:
                if style.lower() == "modern city" and not CHINESE.search(" ".join(map(str, ear["instruments"]))):
                    family = "modern_urban"        # a piano piece is no period score (owner 2026-12-04)
                else:
                    rank += 0.4
            elif not wanted and style.lower() in ("ancient chinese", "chinese fantasy"):
                rank += 0.4
        # what still swells after evening jumps out between two lines (blind A/B 2026-12-15)
        rank += 0.08 * max(0.0, row["loudness_range_lu"] - 7.0)
        family = fixed.get("family", family)
        moods = fixed.get("moods", moods)
        third = len(rates) // 3
        credit = {**parse_license(src["license"]), **fixed.get("credit", {})}
        track = {"id": row["id"], "family": family, "moods": dict(sorted(moods.items(), key=lambda kv: kv[1])),
                 "rank": round(rank, 2), "delivered_as": f"{src['family']}/{src['mood']}",
                 **({"relabelled": True} if replaced or family != src["family"] else {}),
                 **({"dropped": fixed["dropped"]} if fixed.get("dropped") else {}),
                 "heard": {k: ear[k] for k in ("confidence", "style", "instruments", "vocals", "under_dialogue", "quality",
                                               "note")} if ear else None,
                 "energy": ("low" if row["attack_rate"] < rates[third] else
                            "high" if row["attack_rate"] > rates[2 * third] else "mid"),
                 "title": src.get("title") or fixed.get("title"), **credit,
                 **{k: row[k] for k in ("file", "sha256", "bytes", "source_sha256", "duration_s", "loudness_lufs",
                                        "loudness_range_lu", "true_peak_dbtp", "bpm", "key", "entries_s", "ending")},
                 **({"evened_db": row["evened_db"]} if row["evened_db"] else {}),
                 "loop": {k: row["loop"][k] for k in ("loop_start_s", "loop_end_s", "xfade_s", "seam")}}
        if "http" in json.dumps(track):
            raise SystemExit(f"LINK_IN_MANIFEST:{row['id']}")
        tracks.append(track)
        found = re.findall(r"https?://[^\s|；;]+", src["license"])
        if found:
            links[row["id"]] = found[0]
    head = {"schema": "nalu.bgm_library.v1", "library_id": a.library_id, "sample_rate_hz": SR, "codec": f"opus {OPUS_BITRATE}",
            "loudness_target_lufs": TARGET_LUFS, "total_bytes": sum(t["bytes"] for t in tracks)}
    body = ",\n".join("  " + json.dumps(t, ensure_ascii=False) for t in tracks)
    a.manifest.write_text(json.dumps(head, ensure_ascii=False, indent=1)[:-2] + ',\n "tracks": [\n' + body + "\n ]\n}\n",
                          encoding="utf-8")
    json.loads(a.manifest.read_text(encoding="utf-8"))
    (a.out / "CREDITS.json").write_text(json.dumps(links, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({"tracks": len(tracks), "dropped": sum("dropped" in t for t in tracks),
                      "relabelled": sum(bool(t.get("relabelled")) for t in tracks), "no_author": [
                          t["id"] for t in tracks if t.get("attribution_required") and not t.get("author")],
                      "no_license": [t["id"] for t in tracks if not t.get("license")]}, ensure_ascii=False))
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    an = sub.add_parser("analyse")
    an.add_argument("--source", type=Path, required=True); an.add_argument("--out", type=Path, required=True)
    an.add_argument("--only", nargs="*"); an.add_argument("--jobs", type=int, default=8)
    an.set_defaults(fn=cmd_analyse)
    mf = sub.add_parser("manifest")
    mf.add_argument("--source", type=Path, required=True); mf.add_argument("--out", type=Path, required=True)
    mf.add_argument("--listen", type=Path, required=True, help="listening notes, one object per track with its id")
    mf.add_argument("--decisions", type=Path, help='{"<id>": {"dropped": reason, "moods": {...}, "family": ...}}')
    mf.add_argument("--library-id", default="NALU_BGM_V1")
    mf.add_argument("--manifest", type=Path, default=_lib.MANIFEST_PATH)
    mf.set_defaults(fn=cmd_manifest)
    a = ap.parse_args(argv)
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
