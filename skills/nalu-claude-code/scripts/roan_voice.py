#!/usr/bin/env python3
"""VOICE-CONSENT-1 option A (owner-approved 2026-12-04): the ROAN host's own voice as an H3 voice reference.

The order (fleet ``roan_job_start``) may carry a top-level ``voice``:

* ``{"mode": "host", "gender"?, "consent_id", "sample": {url, sha256, ext}}`` -- the host uploaded a sample and
  consented.  At job start the sample is downloaded once (sha256-checked) into ``<runtime>/series/roan_voice/``
  (dir 0700, files 0600), trimmed to its first 60 s, and the cleanest 3-10 s speech window (energy VAD, lowest
  noise floor, no clipping) is cut into ``host_ref.wav`` (48 kHz mono s16).  That clip is the H3 voice reference of
  the host's character in the drama (S4 uses it instead of a synthetic reference for that one character; every
  other character keeps its cast voice) and of the SD-AD-4 voice-over ads.  No voice model is trained.
* ``{"mode": "synthetic", "gender"}`` -- a standard voice of that gender for the host's character (the S4 casting
  gender check gets the host character's gender) and for the ads.
* no ``voice`` -- the engine's behaviour is unchanged.

Consent scope: ``consent_id`` is recorded in the job record (``ROAN_JOB.json`` ``voice``); the clip is used only by
this job.  The signed sample URL is never written anywhere (not to the job record, logs, STATUS.md or the fleet
report); the sample bytes never leave the device except as the H3 reference uploads to HopsAPI file storage, which
expire within 24 h (recorded with the cleanup).  When the job ends (roan_job_stop, every episode received, or a new
job replacing it) :func:`cleanup` deletes the sample and every derived clip on the device and logs the deletion.
"""
from __future__ import annotations

import array
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

HERE = Path(__file__).resolve().parent
ENGINE = HERE.parents[2]
TOOLS = ENGINE / "lines" / "nalu" / "runtime" / "tools"
for _d in (str(HERE), str(TOOLS), str(ENGINE / "tools")):
    if _d not in sys.path:
        sys.path.append(_d)  # appended: never shadows the importer's own modules

SCHEMA = "nalu.roan_voice.v1"
DIR = Path("series") / "roan_voice"
STATE = "VOICE_STATE.json"
REF_MAP = "REF_MAP.json"
CLIP = "host_ref.wav"
MAX_SAMPLE_BYTES = 25 * 1024 * 1024
SAMPLE_EXT = {"mp3": "mp3", "wav": "wav", "m4a": "m4a", "aac": "aac", "ogg": "ogg", "webm": "webm", "mp4": "m4a"}
GENDERS = ("male", "female")
TRIM_SECONDS = 60.0
CLIP_MIN, CLIP_MAX = 3.0, 10.0
HOST_VOICE_SOURCE = "ROAN_HOST_SAMPLE"
SHA_RE = re.compile(r"[0-9a-f]{64}")
RETENTION_NOTE = "HopsAPI-side reference uploads expire within 24 h of upload (provider file storage)"


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def vdir(runtime: Path) -> Path:
    return Path(runtime) / DIR


def _read(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(path.parent, 0o700)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.chmod(tmp, 0o600)
    tmp.replace(path)


def _sha(path: Path) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# ------------------------------------------------------------------------------------------------ payload
def validate(raw: Any) -> tuple[dict[str, Any] | None, str | None]:
    """payload.voice -> (record without any URL, the sample URL or None).  A malformed voice never fails the order:
    host without a usable sample -> synthetic (when a gender is known) or None."""
    if not isinstance(raw, dict) or raw.get("mode") not in ("host", "synthetic"):
        return None, None
    gender = str(raw.get("gender") or "").strip().lower()
    gender = gender if gender in GENDERS else None
    if raw["mode"] == "host":
        sample = raw.get("sample") if isinstance(raw.get("sample"), dict) else {}
        sha = str(sample.get("sha256") or "").lower()
        ext = SAMPLE_EXT.get(str(sample.get("ext") or "").lower().lstrip("."))
        url = str(sample.get("url") or "")
        consent = re.sub(r"[^\w\-.:]+", "_", str(raw.get("consent_id") or ""))[:80]
        if SHA_RE.fullmatch(sha) and ext and url.startswith("https://") and len(url) <= 4096 and consent:
            return {"mode": "host", "gender": gender, "consent_id": consent,
                    "sample": {"sha256": sha, "ext": ext}}, url
        if not gender:
            return None, None
        return {"mode": "synthetic", "gender": gender, "fallback": "HOST_SAMPLE_UNUSABLE"}, None
    return ({"mode": "synthetic", "gender": gender} if gender else None), None


# ------------------------------------------------------------------------------------------------ audio
def _ffmpeg() -> str:
    import nalu_media_tools as media  # noqa: PLC0415
    return media.require_ffmpeg()


def _pcm(path: Path, rate: int, seconds: float | None = None, start: float = 0.0) -> array.array:
    argv = [_ffmpeg(), "-v", "error", "-ss", f"{start:.3f}", "-i", str(path)]
    if seconds is not None:
        argv += ["-t", f"{seconds:.3f}"]
    argv += ["-vn", "-ac", "1", "-ar", str(rate), "-f", "f32le", "-"]
    raw = subprocess.run(argv, capture_output=True, timeout=300).stdout
    buf = array.array("f")
    buf.frombytes(raw[: len(raw) // 4 * 4])
    return buf


def frame_levels(buf: array.array, rate: int, hop: float = 0.02) -> tuple[list[float], list[float]]:
    """(dBFS per hop, peak per hop)."""
    import math  # noqa: PLC0415
    n = max(1, int(rate * hop))
    db, peak = [], []
    for i in range(0, len(buf) - n + 1, n):
        win = buf[i:i + n]
        rms = (sum(x * x for x in win) / n) ** 0.5
        db.append(20 * math.log10(max(rms, 1e-7)))
        peak.append(max(abs(x) for x in win))
    return db, peak


def speech_flags(db: list[float]) -> tuple[list[bool], float]:
    """Energy VAD: a hop is speech when it is > 10 dB over the noise floor (10th percentile) and > -45 dBFS."""
    if not db:
        return [], -100.0
    floor = sorted(db)[max(0, len(db) // 10 - 1)]
    thr = max(floor + 10.0, -45.0)
    return [d > thr for d in db], floor


def choose_clip(db: list[float], peak: list[float], hop: float = 0.02, lo: float = CLIP_MIN,
                hi: float = CLIP_MAX) -> dict[str, Any] | None:
    """The cleanest speech window of lo..hi seconds: most speech, highest speech-over-noise, no clipping; its edges
    snapped to speech (0.1 s lead, 0.15 s tail).  None when no window holds >= lo seconds of speech."""
    flags, floor = speech_flags(db)
    total = len(db)
    if not total:
        return None
    win = min(int(hi / hop), total)
    if win * hop < lo:
        return None
    best = None
    step = max(1, int(0.25 / hop))
    for s in range(0, max(1, total - win + 1), step):
        seg = flags[s:s + win]
        sp = sum(seg)
        if sp * hop < lo * 0.8:
            continue
        sp_db = sorted(d for d, f in zip(db[s:s + win], seg) if f)
        nz_db = sorted(d for d, f in zip(db[s:s + win], seg) if not f) or [floor]
        snr = sp_db[len(sp_db) // 2] - nz_db[len(nz_db) // 2]
        clipped = sum(1 for p in peak[s:s + win] if p >= 0.985)
        score = sp / win + min(snr, 40.0) / 40.0 - clipped * 0.05
        if best is None or score > best[0]:
            best = (score, s, snr, clipped)
    if best is None:
        return None
    _score, s, snr, clipped = best
    e = s + win
    idx = [i for i in range(s, e) if flags[i]]
    a = max(0, idx[0] - int(0.1 / hop))
    b = min(total, idx[-1] + 1 + int(0.15 / hop))
    if (b - a) * hop < lo:  # pad back out to the minimum
        b = min(total, a + int(lo / hop))
        a = max(0, b - int(lo / hop))
    return {"start": round(a * hop, 3), "seconds": round((b - a) * hop, 3),
            "speech_seconds": round(sum(flags[a:b]) * hop, 3), "snr_db": round(snr, 1), "clipped_hops": clipped,
            "noise_floor_dbfs": round(floor, 1)}


def cut_clip(sample: Path, out: Path, pick: dict[str, Any]) -> None:
    run = subprocess.run([_ffmpeg(), "-v", "error", "-y", "-ss", f"{pick['start']:.3f}", "-t",
                          f"{pick['seconds']:.3f}", "-i", str(sample), "-vn", "-af",
                          "highpass=f=70,loudnorm=I=-18:TP=-2:LRA=11,afade=t=in:d=0.03",
                          "-ac", "1", "-ar", "48000", "-c:a", "pcm_s16le", str(out)],
                         capture_output=True, text=True, timeout=300)
    if run.returncode != 0 or not out.is_file():
        raise RuntimeError(f"VOICE_CLIP_CUT_FAILED:{run.stderr[-200:]}")
    os.chmod(out, 0o600)


# ------------------------------------------------------------------------------------------------ job start
def prepare(runtime: Path, job_id: str, voice: dict[str, Any] | None, url: str | None,
            opener: Callable | None = None) -> dict[str, Any] | None:
    """Download + check + trim + cut the host clip (host mode).  Returns the job-record ``voice`` (no URL); a host
    sample that cannot be used falls back to synthetic (recorded), never fails the job."""
    if not voice:
        return None
    rec = dict(voice)
    if voice.get("mode") != "host" or not url:
        return rec
    d = vdir(runtime)
    d.mkdir(parents=True, exist_ok=True)
    os.chmod(d, 0o700)
    sample = d / f"sample.{voice['sample']['ext']}"
    try:
        import roan_job  # noqa: PLC0415
        data = roan_job.fetch(url, MAX_SAMPLE_BYTES, opener)
        if hashlib.sha256(data).hexdigest() != voice["sample"]["sha256"]:
            raise RuntimeError("VOICE_SAMPLE_SHA256_MISMATCH")
        fd = os.open(sample, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        del data
        rate = 16000
        buf = _pcm(sample, rate, seconds=TRIM_SECONDS)
        if len(buf) < rate * CLIP_MIN:
            raise RuntimeError("VOICE_SAMPLE_TOO_SHORT")
        db, peak = frame_levels(buf, rate)
        pick = choose_clip(db, peak)
        if pick is None:
            raise RuntimeError("VOICE_SAMPLE_NO_CLEAN_SPEECH")
        clip = d / CLIP
        cut_clip(sample, clip, pick)
        rec.update(clip={"file": CLIP, "sha256": _sha(clip), **pick, "trimmed_to_seconds": TRIM_SECONDS},
                   prepared_at=now_iso(), status="READY")
    except Exception as exc:  # noqa: BLE001 -- the order runs with a synthetic voice instead
        for p in d.iterdir():
            p.unlink(missing_ok=True)
        rec.update(mode="synthetic", fallback=f"HOST_SAMPLE_UNUSABLE:{str(exc)[:80]}", status="FALLBACK_SYNTHETIC")
        rec.pop("sample", None)
    rec["consent_scope"] = f"job {job_id} only (drama host character + SD-AD-4 ads); deleted at job end"
    _write(d / STATE, {"schema": SCHEMA, "job_id": job_id, **rec})
    return rec


# ------------------------------------------------------------------------------------------------ lookups
def _active(runtime: Path) -> dict[str, Any]:
    try:
        import roan_job  # noqa: PLC0415
        return roan_job.active(Path(runtime))
    except Exception:  # noqa: BLE001
        return {}


def clip(runtime: Path, job: dict[str, Any] | None = None) -> Path | None:
    """The host clip of the active job when host mode is ready and its bytes are intact."""
    job = job if job is not None else _active(runtime)
    v = (job or {}).get("voice") or {}
    st = _read(vdir(runtime) / STATE)
    if v.get("mode") != "host" or st.get("job_id") != job.get("job_id") or st.get("status") != "READY":
        return None
    p = vdir(runtime) / CLIP
    try:
        return p if p.is_file() and _sha(p) == (st.get("clip") or {}).get("sha256") else None
    except OSError:
        return None


def host_character(runtime: Path, job: dict[str, Any] | None = None) -> str | None:
    """The host's character id: ROAN_CAST_MAP.json row of the is_host member's role (written by the writer)."""
    job = job if job is not None else _active(runtime)
    hosts = [c for c in (job or {}).get("cast_files") or [] if isinstance(c, dict) and c.get("is_host")]
    if not hosts:
        return None
    cmap = _read(Path(runtime) / "runtime" / "character_sources" / "ROAN_CAST_MAP.json")
    row = cmap.get(hosts[0].get("role")) if isinstance(cmap.get(hosts[0].get("role")), dict) else None
    cid = str((row or {}).get("character_id") or "").strip()
    return cid or None


def _keys(cid: str) -> set[str]:
    try:
        import voice_gender as vg  # noqa: PLC0415
        return {k.lower() for k in vg.entity_keys(cid)}
    except Exception:  # noqa: BLE001
        return {cid.lower()}


def is_host_entity(runtime: Path, entity_id: Any, character_id: Any = None, job: dict[str, Any] | None = None) -> bool:
    cid = host_character(runtime, job)
    if not cid:
        return False
    keys = _keys(cid)
    return any(str(x or "").lower() in keys or (str(x or "") and _keys(str(x)) & keys)
               for x in (entity_id, character_id) if x)


def s4_override(runtime: Path, entity_id: Any, character_id: Any = None) -> dict[str, Any] | None:
    """S4: {clip, gender, consent_id} when this speaking entity is the host's character and the host clip is
    ready; None = cast voice as usual."""
    job = _active(runtime)
    if not job:
        return None
    c = clip(runtime, job)
    if c is None or not is_host_entity(runtime, entity_id, character_id, job):
        return None
    v = job.get("voice") or {}
    return {"clip": c, "gender": v.get("gender"), "consent_id": v.get("consent_id"), "job_id": job.get("job_id")}


def gender_hint(runtime: Path) -> tuple[str | None, str | None]:
    """(host character id, the order's host gender) for the S4 casting check (synthetic and host modes)."""
    job = _active(runtime)
    g = ((job or {}).get("voice") or {}).get("gender")
    if g not in GENDERS:
        return None, None
    return host_character(runtime, job), g


def register_ref(runtime: Path, url: str, local: Path) -> None:
    """An uploaded host-derived reference URL -> its local file: submitters read the local bytes instead of
    downloading the (24 h) URL."""
    path = vdir(runtime) / REF_MAP
    data = _read(path)
    data[str(url)] = {"local": str(local), "sha256": _sha(local)}
    _write(path, data)


def local_ref(url: Any, runtime: Path | None = None) -> Path | None:
    """The local file behind a registered host reference URL (sha-checked), else None."""
    root = runtime or (Path(os.environ["NALU_RUNTIME_ROOT"]) if os.environ.get("NALU_RUNTIME_ROOT") else None)
    if root is None:
        return None
    row = _read(vdir(root) / REF_MAP).get(str(url))
    if not isinstance(row, dict):
        return None
    p = Path(str(row.get("local") or ""))
    try:
        return p if p.is_file() and _sha(p) == row.get("sha256") else None
    except OSError:
        return None


# ------------------------------------------------------------------------------------------------ cleanup
def cleanup(runtime: Path, reason: str, job: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """Delete the sample and every derived clip of this device's ROAN host voice; returns the deletion log (None
    when there was nothing).  Also removes registry rows' local wavs made from it (``voice_source``)."""
    runtime = Path(runtime)
    d = vdir(runtime)
    st = _read(d / STATE)
    deleted: list[str] = []
    if d.is_dir():
        for p in sorted(d.rglob("*"), reverse=True):
            if p.is_file() or p.is_symlink():
                if p.name != STATE:
                    deleted.append(p.name)
                p.unlink(missing_ok=True)
        shutil.rmtree(d, ignore_errors=True)
    reg_path = runtime / "runtime" / "voice_registry.json"
    reg = _read(reg_path)
    touched = False
    for key in ("major_roles", "superseded_rows"):
        rows = reg.get(key) if isinstance(reg.get(key), list) else []
        for row in rows:
            if isinstance(row, dict) and row.get("voice_source") == HOST_VOICE_SOURCE:
                lp = Path(str(row.get("local_reference") or ""))
                if lp.is_file():
                    lp.unlink(missing_ok=True)
                    deleted.append(f"registry:{row.get('entity_id')}:{lp.name}")
                row.update(status="DELETED_CONSENT_SCOPE_ENDED", local_reference=None, remote_url=None,
                           deleted_at=now_iso())
                touched = True
    if touched:
        tmp = reg_path.with_name(reg_path.name + ".tmp")
        tmp.write_text(json.dumps(reg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        tmp.replace(reg_path)
    if not deleted and not st:
        return None
    log = {"reason": reason, "at": now_iso(), "deleted_files": len(deleted), "files": deleted[:20],
           "consent_id": st.get("consent_id") or ((job or {}).get("voice") or {}).get("consent_id"),
           "remote": RETENTION_NOTE}
    return log
