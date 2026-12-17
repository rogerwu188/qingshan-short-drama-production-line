#!/usr/bin/env python3
"""Maintainer tool: give one finished line a new voice without filming again.  See docs/REVOICE_A_LINE.md.

Run by hand on a Mac or PC with the memory for it (8 GB free).  No stage of the line calls it, and it buys nothing.
  speak   makes several takes of the line in the character's own locked voice (Chatterbox, local) and ranks them
  place   puts the chosen take into the finished film: music kept, old line out, room tone under the new one
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "lines/nalu/runtime/tools")]
SR = 48000


def at(seconds: float) -> int:
    return int(round(seconds * SR))


def decode(path: str | Path, channels: int = 2) -> np.ndarray:
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-vn", "-ac", str(channels), "-ar", str(SR), "-f",
                          "f32le", "-"], check=True, capture_output=True).stdout
    return np.frombuffer(raw, np.float32).astype(np.float64).reshape(-1, channels)


def write_wav(path: Path, audio: np.ndarray) -> None:
    with wave.open(str(path), "wb") as out:
        out.setnchannels(audio.shape[1]), out.setsampwidth(2), out.setframerate(SR)
        out.writeframes((np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes())


def rms(x: np.ndarray) -> float:
    return float(np.sqrt((x ** 2).mean()) + 1e-12)


# -------------------------------------------------------------------------------------------------------- speak
def speak(args: argparse.Namespace) -> int:
    import torch
    import torchaudio
    from chatterbox.tts import ChatterboxTTS

    import voice_identity as vid
    device = "mps" if torch.backends.mps.is_available() else "cuda" if torch.cuda.is_available() else "cpu"
    load = torch.load
    torch.load = lambda *a, **k: load(*a, **{**k, "map_location": "cpu"})   # the weights were saved on cuda
    model = ChatterboxTTS.from_pretrained(device)
    args.out.mkdir(parents=True, exist_ok=True)
    path = vid.model_path(args.out)
    embed = vid.Embedder(path) if vid.fetch_model(path) else None
    own = embed(vid.read_audio(args.reference)) if embed else None
    rows = []
    for i in range(args.takes):
        torch.manual_seed(100 + i)
        sound = model.generate(args.text, audio_prompt_path=str(args.reference), temperature=0.7,
                               exaggeration=(0.4, 0.5, 0.35)[i % 3], cfg_weight=(0.5, 0.7, 0.3)[i % 3])
        take = args.out / f"take_{i:02d}.wav"
        torchaudio.save(str(take), sound.cpu(), model.sr)
        rows.append({"take": str(take), "seconds": round(sound.shape[-1] / model.sr, 2),
                     "own_voice": round(float(embed(vid.read_audio(take)) @ own), 2) if embed else None})
    rows.sort(key=lambda r: -(r["own_voice"] or 0))
    print(json.dumps(rows, indent=1))
    return 0


# -------------------------------------------------------------------------------------------------------- place
def align_music(film: np.ndarray, stem: np.ndarray, start: float, end: float, reach: float = 0.05) -> tuple[int, float]:
    """(lag in samples, gain) of the music stem inside the film, measured where only music plays."""
    x = film[at(start):at(end)].mean(axis=1)
    best = (-2.0, 0)
    for lag in range(-at(reach), at(reach) + 1, 4):
        a = at(start) + lag
        y = stem[a:a + len(x)].mean(axis=1) if a >= 0 else np.zeros(0)
        if len(y) == len(x):
            best = max(best, (float(x @ y) / (np.sqrt(float(x @ x) * float(y @ y)) + 1e-12), lag))
    if best[0] < 0.9:
        raise SystemExit(f"The stem does not match the film at {start}-{end} s (correlation {best[0]:.2f}). "
                         "Give --music-only a stretch without speech or effects, or leave --stem out.")
    y = stem[at(start) + best[1]:at(start) + best[1] + len(x)].mean(axis=1)
    return best[1], float(x @ y) / float(y @ y)


def room_tone(sample: np.ndarray, length: int, rng: np.random.Generator) -> np.ndarray:
    """New sound with the sample's spectrum and level: no loop, no pasted words."""
    size, hop = 2048, 1024
    window = np.hanning(size)[:, None]
    if len(sample) < 2 * size:
        raise SystemExit("--tone must be at least 0.1 s of quiet room.")
    spectrum = np.median([np.abs(np.fft.rfft(sample[k:k + size] * window, axis=0))
                          for k in range(0, len(sample) - size, hop)], axis=0)
    out = np.zeros((length + 2 * size, sample.shape[1]))
    for k in range(0, length + size, hop):
        out[k:k + size] += np.fft.irfft(spectrum * np.exp(1j * rng.uniform(0, 2 * np.pi, spectrum.shape)), axis=0) * window
    out = out[size // 2:size // 2 + length]
    return out * rms(sample) / rms(out)


def small_room(voice: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    """A short, dull reflection, so a dry take sits in the same room as its neighbours."""
    t = np.arange(at(0.16)) / SR
    tail = rng.normal(size=len(t)) * np.exp(-t / 0.035)
    tail[:at(0.004)] = 0
    tail = np.convolve(tail, np.hanning(9) / np.hanning(9).sum(), "same")
    tail /= np.sqrt((tail ** 2).sum())
    size = len(voice) + len(tail)
    return voice + 0.13 * np.fft.irfft(np.fft.rfft(voice, size) * np.fft.rfft(tail, size), size)[:len(voice)]


def turn_down(voice: np.ndarray, ceiling: float) -> np.ndarray:
    """Loud moments turned down as a whole (smooth gain over about 15 ms), so the voice keeps its colour."""
    size = at(0.005)
    blocks = np.abs(np.pad(voice, (0, -len(voice) % size))).reshape(-1, size).max(axis=1)
    peak = np.max([np.roll(np.pad(blocks, 2), k)[2:-2] for k in (-2, -1, 0, 1, 2)], axis=0)
    gain = np.convolve(np.pad(np.minimum(1.0, ceiling / np.maximum(peak, 1e-9)), 1, "edge"), np.ones(3) / 3, "valid")
    return voice * np.interp(np.arange(len(voice)), (np.arange(len(gain)) + 0.5) * size, gain)


def place_line(film: np.ndarray, stem: np.ndarray | None, take: np.ndarray, *, start: float, window: tuple[float, float],
               tone: tuple[float, float], old_line: tuple[float, float], music_only: tuple[float, float] | None,
               trim_db: float = 0.0, seed: int = 3) -> np.ndarray:
    """The film's sound with the old line replaced.  Outside ``window`` nothing changes."""
    music = np.zeros_like(film)
    if stem is not None:
        lag, gain = align_music(film, stem, *(music_only or (0.0, 0.0)))
        src = np.arange(len(film)) + lag
        ok = (src >= 0) & (src < len(stem))
        music[ok] = stem[src[ok]] * gain
    rest = film - music
    rng = np.random.default_rng(seed)
    a, b = at(window[0]), min(at(window[1]), len(film))
    voice = np.zeros(b - a)
    first = at(start) - a
    fade = np.linspace(0, 1, at(0.02))
    take = take[:max(0, len(voice) - first)].copy()
    if first < 0 or len(take) < 2 * len(fade):
        raise SystemExit("--at must lie inside --window.")
    take[:len(fade)] *= fade
    take[-len(fade):] *= fade[::-1]
    voice[first:first + len(take)] = take
    voice = small_room(voice, rng)
    same = slice(max(0, at(old_line[0]) - a), at(old_line[1]) - a)
    want = rms(rest[at(old_line[0]):at(old_line[1])].mean(axis=1)) * 10 ** (trim_db / 20)
    for _ in range(4):   # a fresh take has sharper peaks than a mixed line: turn them down, then match again
        voice *= want / rms(voice[same])
        voice = turn_down(voice, 0.62)
    new = room_tone(rest[at(tone[0]):at(tone[1])], b - a, rng) + voice[:, None]
    edge = np.ones(b - a)
    ramp = np.linspace(0, 1, at(0.06))
    edge[:len(ramp)], edge[-len(ramp):] = ramp, ramp[::-1]
    out = film.copy()
    mixed = music[a:b] + rest[a:b] * (1 - edge)[:, None] + new * edge[:, None]
    loud = np.abs(mixed) > 0.7
    mixed[loud] = np.sign(mixed[loud]) * (0.7 + 0.18 * np.tanh((np.abs(mixed[loud]) - 0.7) / 0.18))
    out[a:b] = mixed
    return out


def place(args: argparse.Namespace) -> int:
    film = decode(args.film)
    take = decode(args.take, 1)[:, 0]
    out = place_line(film, decode(args.stem) if args.stem else None, take[at(args.take_from):at(args.take_to) or None],
                     start=args.at, window=tuple(args.window), tone=tuple(args.tone), old_line=tuple(args.old_line),
                     music_only=tuple(args.music_only) if args.music_only else None, trim_db=args.trim_db)
    with tempfile.TemporaryDirectory(prefix="revoice_") as tmp:
        sound = Path(tmp) / "sound.wav"
        write_wav(sound, out)
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(args.film), "-i", str(sound), "-map", "0:v", "-map", "1:a",
                        "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(args.out)], check=True)
    print(json.dumps({"out": str(args.out), "changed_seconds": args.window}))
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("speak")
    s.add_argument("--reference", type=Path, required=True, help="the character's own locked voice recording")
    s.add_argument("--text", required=True)
    s.add_argument("--takes", type=int, default=9)
    s.add_argument("--out", type=Path, required=True)
    s.set_defaults(run=speak)
    p = sub.add_parser("place")
    for name in ("film", "take", "out"):
        p.add_argument(f"--{name}", type=Path, required=True)
    p.add_argument("--stem", type=Path, help="the music as mixed into this film (assembly/*_bgm_stem_timeline.wav)")
    p.add_argument("--music-only", type=float, nargs=2, metavar=("FROM", "TO"), help="film seconds with music, no speech")
    p.add_argument("--at", type=float, required=True, help="film second where the take starts")
    p.add_argument("--take-from", type=float, default=0.0)
    p.add_argument("--take-to", type=float, default=0.0)
    p.add_argument("--window", type=float, nargs=2, required=True, help="film seconds to rebuild (old line plus a little)")
    p.add_argument("--old-line", type=float, nargs=2, required=True, help="film seconds of the old line, for its loudness")
    p.add_argument("--tone", type=float, nargs=2, required=True, help="quiet film seconds in the same room")
    p.add_argument("--trim-db", type=float, default=0.0)
    p.set_defaults(run=place)
    args = ap.parse_args(argv)
    if args.cmd == "place" and bool(args.stem) != bool(args.music_only):
        ap.error("--stem and --music-only go together")
    return args.run(args)


if __name__ == "__main__":
    raise SystemExit(main())
