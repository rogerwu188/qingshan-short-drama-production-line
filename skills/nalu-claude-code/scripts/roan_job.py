#!/usr/bin/env python3
"""ROAN job mode: one ROAN creative order (brief) produced as a new series on this device (phase 2, 2026-11-30).

The ROAN service (nalu-roan on the fleet box) dispatches an accepted brief to a device as the fleet command
``roan_job_start``; everything here is system code (no model) run by fleet_sync / the system tick:

* ``start_job``   download the customer's script text and cast photos (https, sha256-checked) -> stop the episode in
  flight -> PARK the current series (the whole runtime root and every per-episode engine artefact are MOVED, never
  deleted, to ``~/nalu_archive/series_<UTC>_<title>/`` with manifest.json + restore_hint) -> fresh runtime (the
  same bootstrap setup_host.sh does; credentials copied) -> single mode -> the script as the user-delivered source
  (``sources/<title>/delivered/script.txt``, intake_source_text.py) -> cast photos in ``sources/<title>/cast/`` ->
  ``series/ROAN_JOB.json`` -> E01 dispatch (target_seconds, dialogue_language, faithful-to-the-user-script rules,
  cast role -> character photo mapping, X2C off) -> ``codex_production.py start``.
* ``deliver_tick`` (every tick while a job is active) a finished episode (FINAL_CUT_READY with its deliverable,
  or a RELEASE_HELD episode's newest assembly cut, flagged ``held``) is uploaded to HopsAPI file storage (free,
  the line's key, like review_upload) and listed in ``ROAN_JOB.json`` ``deliveries``; the fleet report carries
  them (``status.roan``) and the ROAN service copies the file to our delivery storage and reports
  episode.delivered.  One upload per tick; an expired, unreceived upload is sent again.  An episode listed in
  ``ROAN_JOB.json`` ``hold_delivery`` (["E02"], written by a maintainer) is never uploaded until it is taken off.
* ``release`` (fleet ``roan_release``) the service releases the next episode (one per UTC day) and lists what it
  received; the tick starts episode N+1 only when N+1 <= released_through and N+1 <= episodes.
* ``stop_job`` (fleet ``roan_job_stop``) the episode in flight is stopped, the job marked STOPPED and the line
  paused (job.failed / cancelled on the service side).
* X2C publishing is OFF while a job is active (codex_production.publish_next returns early).
* ``video`` (owner 2026-12-02 「分辨率按新的走」): the order's ``{"orientation": "portrait", "resolution": "480p" |
  "768p"}`` becomes the job runtime's ``qingshan.json generation.h3_resolution`` (the job runs in a fresh runtime,
  so every job episode is new; the per-episode lock in ``preproduction/<EP>/video_model.json`` still pins an episode
  once its S2 has run, and the planning price / budget ledger read that per-episode resolution).  An order without
  ``video`` keeps the engine's behaviour (project config, default 480p).  ``orientation`` (owner 2026-12-02 landscape
  support) becomes ``generation.aspect_ratio``: ``portrait`` -> ``9:16``, ``landscape`` -> ``16:9`` (fixed per series
  by nalu_video_model; the job runtime is a fresh series).  Any other orientation fails the job start
  (``VIDEO_ORIENTATION_NOT_SUPPORTED``) with a STATUS.md note -- an order is never produced at another aspect.
  The parked series keeps its own qingshan.json untouched, so restoring it restores its production config.

Restore the parked series: stop the job, move ``<archive>/runtime`` back to ``$NALU_RUNTIME_ROOT`` and each
``moved[].dst`` back to its ``src`` (manifest.json).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

SCHEMA = "nalu.roan_job.v1"
JOB_FILE = "ROAN_JOB.json"
JOB_RE = re.compile(r"job_[A-Za-z0-9_\-]{4,64}")
ACCOUNT_RE = re.compile(r"ra_[A-Za-z0-9_\-]{1,64}")
SHA_RE = re.compile(r"[0-9a-f]{64}")
ROLES = ("male_lead", "female_lead", "male_second", "female_second", "supporting")
ROLE_ZH = {"male_lead": "男主", "female_lead": "女主", "male_second": "男二", "female_second": "女二",
           "supporting": "配角"}
PHOTO_EXT = {"jpeg": ".jpg", "jpg": ".jpg", "png": ".png", "webp": ".webp"}
EP_RE = re.compile(r"[A-Z]{1,3}\d{2,4}")
#: ROAN order video spec (nalu-roan payload.video): orientation -> the job runtime's generation.aspect_ratio
VIDEO_ASPECTS = {"portrait": "9:16", "landscape": "16:9"}
VIDEO_ORIENTATIONS = tuple(VIDEO_ASPECTS)
VIDEO_RESOLUTIONS = ("480p", "768p")  # = nalu_video_model.H3_RESOLUTIONS
VIDEO_DEFAULT_RESOLUTION = "768p"  # the service's default when an order's video omits it
MAX_SCRIPT_BYTES = 8 * 1024 * 1024
MAX_PHOTO_BYTES = 16 * 1024 * 1024
MAX_CUT_BYTES = 400 * 1024 * 1024
FETCH_TIMEOUT = 60
UPLOAD_PATH = "nalu-roan"
USER_AGENT = "nalu-roan-device/1"
SINGLE_LINE_WORK = "短剧工作流"
#: runtime entries that are this machine's, not the series': copied into the fresh runtime
KEEP_CREDENTIALS = "credentials"


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def utc_stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def read_json(path: Path) -> Any:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def job_path(runtime: Path) -> Path:
    return Path(runtime) / "series" / JOB_FILE


def load_job(runtime: Path) -> dict[str, Any]:
    data = read_json(job_path(runtime))
    return data if isinstance(data, dict) and data.get("schema") == SCHEMA else {}


def redelivery_open(job: dict[str, Any]) -> dict[str, Any]:
    """REDELIVERY_SCOPE_V1 (ROAN job_da7519b5 E01 v2, 2026-12-25): an episode of a finished job (STOPPED, dispatch
    DONE) remade for the customer -- ``ROAN_JOB.json`` ``redelivery`` {episode, version, status: OPEN, extras} written
    by the maintainer.  While it is OPEN the job counts as in production (X2C off, plain props, the order's title, the
    remade cut delivered as a new version); the upload closes it.  {} when none is open."""
    red = job.get("redelivery") if isinstance(job, dict) else None
    return red if isinstance(red, dict) and red.get("status") == "OPEN" and EP_RE.fullmatch(str(red.get("episode") or "")) \
        else {}


def active(runtime: Path) -> dict[str, Any]:
    """The active job ({} when none): X2C off, release gating and delivery on.  A finished job with an OPEN
    redelivery counts too (REDELIVERY_SCOPE_V1)."""
    job = load_job(runtime)
    return job if job.get("status") == "ACTIVE" or redelivery_open(job) else {}


def ep_number(ep: str) -> int:
    m = re.search(r"(\d+)$", ep or "")
    return int(m.group(1)) if m else 0


def ep_id(n: int) -> str:
    return f"E{int(n):02d}"


def slug(text: str, limit: int = 48) -> str:
    s = re.sub(r"[^\w\-]+", "_", str(text or ""), flags=re.UNICODE).strip("_")
    return (s or "untitled")[:limit]


# ------------------------------------------------------------------------------------------------ payload
class JobError(Exception):
    pass


def _https(url: Any) -> str:
    url = str(url or "")
    if not url.startswith("https://") or len(url) > 2048:
        raise JobError("ASSET_URL_MUST_BE_HTTPS")
    return url


def validate_video(raw: Any) -> dict[str, str] | None:
    """payload.video -> {"orientation", "resolution"}; None when the order carries no video spec.  Raises JobError."""
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise JobError("BAD_VIDEO_SPEC")
    orientation = str(raw.get("orientation") or "portrait").strip().lower()
    if orientation not in VIDEO_ORIENTATIONS:
        raise JobError(f"VIDEO_ORIENTATION_NOT_SUPPORTED:{orientation[:20]}")
    resolution = str(raw.get("resolution") or VIDEO_DEFAULT_RESOLUTION).strip().lower()
    if resolution not in VIDEO_RESOLUTIONS:
        raise JobError(f"VIDEO_RESOLUTION_NOT_SUPPORTED:{resolution[:20]}")
    return {"orientation": orientation, "resolution": resolution}


MAX_EXTRA_PHOTOS = 4
NAME_RE = re.compile(r"[\x00-\x1f`<>{}\[\]\\|]+")


def _short(value: Any, limit: int = 40) -> str:
    return NAME_RE.sub(" ", str(value or "")).strip()[:limit]


def cast_extras(m: dict[str, Any]) -> dict[str, Any]:
    """Optional DRAMA-IP-1 cast fields (2026-12-03): ``name`` (the character's name), ``is_host`` (order 1 = the
    room's host), ``relation`` and ``photos[]`` (more photos of the same person, {url, sha256, ext}).  The old
    single-photo member shape stays valid; a malformed extra photo is dropped, never fails the order."""
    out: dict[str, Any] = {}
    if _short(m.get("name")):
        out["name"] = _short(m.get("name"))
    if m.get("is_host") is True:
        out["is_host"] = True
    if _short(m.get("relation")):
        out["relation"] = _short(m.get("relation"))
    photos = []
    for ph in (m.get("photos") or [])[:MAX_EXTRA_PHOTOS] if isinstance(m.get("photos"), list) else []:
        if not isinstance(ph, dict) or not SHA_RE.fullmatch(str(ph.get("sha256") or "").lower()):
            continue
        ext = PHOTO_EXT.get(str(ph.get("ext") or "jpg").lower().lstrip("."))
        try:
            url = _https(ph.get("url"))
        except JobError:
            continue
        sha = str(ph["sha256"]).lower()
        if ext and sha != str(m.get("sha256") or "").lower() and sha not in {p["sha256"] for p in photos}:
            photos.append({"url": url, "sha256": sha, "ext": ext})
    if photos:
        out["photos"] = photos
    return out


def order_extras(payload: dict[str, Any]) -> dict[str, Any]:
    """Recorded, optional order fields: theme, purpose (e.g. host_ip), quote_id (SD-END-CTA-1), ai_casting_for_rest,
    ad (SD-AD-2/3: the ad segments roan_ad.py splices into each delivered episode that ``ad.segments_by_episode``
    lists)."""
    out: dict[str, Any] = {}
    for key in ("theme", "purpose"):
        if _short(payload.get(key), 80):
            out[key] = _short(payload.get(key), 80)
    quote = str(payload.get("quote_id") or "").strip()
    if re.fullmatch(r"[A-Za-z0-9_.:-]{4,80}", quote):  # SD-END-CTA-1: the end ad's QR link carries it
        out["quote_id"] = quote
    if isinstance(payload.get("ai_casting_for_rest"), bool):
        out["ai_casting_for_rest"] = payload["ai_casting_for_rest"]
    if isinstance(payload.get("ad"), dict):
        try:
            ad = json.loads(json.dumps(payload["ad"]))
            # measured as UTF-8 (an escaped CJK char is 6 bytes): 120 episodes x (2 products + SD-AD-4 lines) fit
            if len(json.dumps(ad, ensure_ascii=False).encode()) <= 400000:
                out["ad"] = ad
        except (TypeError, ValueError):
            pass
    return out


def validate(payload: dict[str, Any]) -> dict[str, Any]:
    """The roan_job_start payload, normalised.  Raises JobError."""
    if not isinstance(payload, dict):
        raise JobError("PAYLOAD_NOT_AN_OBJECT")
    job_id = str(payload.get("job_id") or "")
    if not JOB_RE.fullmatch(job_id):
        raise JobError("BAD_JOB_ID")
    account = str(payload.get("account") or "")
    if not ACCOUNT_RE.fullmatch(account):
        raise JobError("BAD_ACCOUNT")
    lang = str(payload.get("language") or "")
    if lang not in ("zh", "en"):
        raise JobError("LANGUAGE_MUST_BE_zh_OR_en")
    script = payload.get("script")
    has_script = script not in (None, {}, "")
    plan = None
    if payload.get("drama_plan") is not None:  # SELL-DRAMA-2: the seller's step-3 choice (template / products)
        rs = _series_source()
        try:
            plan = rs.validate_drama_plan(payload["drama_plan"], has_script=has_script)
        except rs.PlanError as exc:
            raise JobError(str(exc)) from None
    if has_script or plan is None:  # no script and no drama_plan: nothing to produce from
        if not isinstance(script, dict) or not SHA_RE.fullmatch(str(script.get("sha256") or "").lower()):
            raise JobError("BAD_SCRIPT")
    cast = payload.get("cast") or {}
    mode = str(cast.get("mode") or "") if isinstance(cast, dict) else ""
    if mode not in ("provided", "ai"):
        raise JobError("BAD_CAST_MODE")
    members = []
    if mode == "provided":
        raw = cast.get("members") or []
        if not isinstance(raw, list) or not 1 <= len(raw) <= 5:
            raise JobError("CAST_MEMBERS_1_TO_5")
        for m in raw:
            if not isinstance(m, dict) or m.get("role") not in ROLES or not isinstance(m.get("order"), int) \
                    or not SHA_RE.fullmatch(str(m.get("sha256") or "").lower()):
                raise JobError("BAD_CAST_MEMBER")
            ext = PHOTO_EXT.get(str(m.get("ext") or "jpg").lower().lstrip("."))
            if not ext:
                raise JobError("BAD_CAST_PHOTO_EXT")
            member = {"order": int(m["order"]), "role": m["role"], "url": _https(m.get("url")),
                      "sha256": str(m["sha256"]).lower(), "ext": ext}
            member.update(cast_extras(m))
            members.append(member)
        members.sort(key=lambda m: m["order"])
        for m in members:  # the host is order 1 (DRAMA-IP-1 §4); a host flag elsewhere is ignored
            if m.get("is_host") and m["order"] != 1:
                m.pop("is_host")
    try:
        episodes = int(payload.get("episodes") or (0 if plan is None else 30))  # scriptless default: 30 episodes
        seconds = int(payload.get("seconds_per_episode") or 90)
        released = int(payload.get("released_through") or 1)
    except (TypeError, ValueError):
        raise JobError("BAD_NUMBERS") from None
    if not 1 <= episodes <= 120 or not 30 <= seconds <= 180 or not 1 <= released <= episodes:
        raise JobError("NUMBERS_OUT_OF_RANGE")
    cap = payload.get("budget_cap_credits")
    if cap is not None:
        try:
            cap = int(cap)
        except (TypeError, ValueError):
            raise JobError("BAD_BUDGET_CAP") from None
        if not 50 <= cap <= 5000:
            raise JobError("BUDGET_CAP_OUT_OF_RANGE")
    video = validate_video(payload.get("video"))
    import roan_voice  # noqa: PLC0415 -- same directory
    voice, voice_url = roan_voice.validate(payload.get("voice"))  # VOICE-CONSENT-1 (the URL is never recorded)
    title = re.sub(r"[\x00-\x1f/\\]+", " ", str(payload.get("title") or "")).strip()[:80] or job_id
    extras = order_extras(payload)
    gen: dict[str, Any] = {}
    if plan is not None:
        gen["drama_plan"] = plan
        gen["generated"] = not has_script  # no script: the series is written from the plan (roan_series_source)
        products, warnings = _series_source().products_from_ad(extras.get("ad"), plan["product_ids"], episodes)
        if plan["mode"] == "product" and not has_script and not products:
            raise JobError("DRAMA_PLAN_PRODUCTS_UNRESOLVED:no_sku_name_in_ad.segments_by_episode")
        gen["products"] = products
        if warnings:
            gen["product_warnings"] = warnings[:8]
    return {"job_id": job_id, "brief_id": str(payload.get("brief_id") or "")[:128], "account": account,
            "language": lang, "title": title,
            "script": ({"url": _https(script.get("url")), "sha256": str(script["sha256"]).lower(),
                        "filename": (re.sub(r"[^\w\-.]+", "_", str(script.get("filename") or "script")).strip("._")
                                     or "script")[:80]} if has_script else None),
            "cast_mode": mode, "cast": members, "episodes": episodes, "seconds_per_episode": seconds,
            "released_through": released, "budget_cap_credits": cap,
            "room_link": str(payload.get("room_link") or "")[:500], "video": video,
            **({"voice": voice, "_voice_url": voice_url} if voice else {}),
            **extras, **gen}


def _series_source():
    """lines/nalu/runtime/tools/roan_series_source.py (SELL-DRAMA-2: scriptless orders)."""
    tools = Path(__file__).resolve().parents[3] / "lines" / "nalu" / "runtime" / "tools"
    if str(tools) not in sys.path:
        sys.path.insert(0, str(tools))
    import roan_series_source  # noqa: PLC0415
    return roan_series_source


def fetch(url: str, cap: int, opener: Callable | None = None) -> bytes:
    if opener is not None:
        return opener(url, cap)
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=FETCH_TIMEOUT) as resp:
            data = resp.read(cap + 1)
    except (urllib.error.URLError, OSError) as exc:
        raise JobError(f"DOWNLOAD_FAILED:{type(exc).__name__}") from None
    if len(data) > cap:
        raise JobError("DOWNLOAD_TOO_LARGE")
    return data


def download_assets(job: dict[str, Any], staging: Path, opener: Callable | None = None) -> dict[str, Path]:
    """Every input, sha256-checked, into ``staging`` (re-used when already there and intact)."""
    staging.mkdir(parents=True, exist_ok=True)
    out: dict[str, Path] = {}
    items = ([("script", job["script"]["url"], job["script"]["sha256"], "script.txt", MAX_SCRIPT_BYTES)]
             if job.get("script") else [])  # a scriptless order (drama_plan) downloads only the cast photos
    items += [(f"cast_{m['order']}", m["url"], m["sha256"], f"{m['order']}_{m['role']}{m['ext']}", MAX_PHOTO_BYTES)
              for m in job["cast"]]
    items += [(f"cast_{m['order']}_{k}", ph["url"], ph["sha256"], f"{m['order']}_{m['role']}_{k}{ph['ext']}",
               MAX_PHOTO_BYTES) for m in job["cast"] for k, ph in enumerate(m.get("photos") or [], 2)]
    for key, url, sha, name, cap in items:
        path = staging / name
        if path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest() == sha:
            out[key] = path
            continue
        extra = key.count("_") == 2  # cast_<order>_<k>: an extra photo never fails the order
        try:
            data = fetch(url, cap, opener)
        except JobError:
            if extra:
                continue
            raise
        if hashlib.sha256(data).hexdigest() != sha:
            if extra:
                continue
            raise JobError(f"SHA256_MISMATCH:{key}")
        path.write_bytes(data)
        out[key] = path
    return out


# ------------------------------------------------------------------------------------------------ park
def series_episodes(engine: Path, runtime: Path, work: Path) -> list[str]:
    eps: set[str] = set()
    for base in (runtime / "claude_code", work, runtime / "deliverables", runtime / "preproduction"):
        try:
            eps.update(p.name for p in base.iterdir() if EP_RE.fullmatch(p.name))
        except OSError:
            continue
    scripts = engine / "workflow" / "claude_writer_agent" / "scripts"
    try:
        for p in scripts.iterdir():
            m = re.match(r"^([A-Z]{1,3}\d{2,4})[._-]", p.name)
            if m:
                eps.add(m.group(1))
    except OSError:
        pass
    return sorted(eps, key=lambda e: (ep_number(e), e))


def park_series(engine: Path, runtime: Path, *, reason: str, device_sn: str = "",
                archive_root: Path | None = None) -> dict[str, Any]:
    """Stop the episode in flight and MOVE the series (runtime root + per-episode engine artefacts) to an archive."""
    import engine_restart as er  # noqa: PLC0415 -- same directory
    work = er.work_root(engine)
    cfg = read_json(runtime / "qingshan.json")
    old_title = str(((cfg.get("project") or {}) if isinstance(cfg, dict) else {}).get("title") or "")
    cur = er.current_episode(runtime) if runtime.is_dir() else ""
    stopped: dict[str, Any] = {}
    if cur:
        stopped = er.stop_episode(runtime, cur)
    eps = series_episodes(engine, runtime, work)
    base = Path(archive_root) if archive_root else er.archive_base()
    archive = base / f"series_{utc_stamp()}_{slug(old_title or 'untitled', 40)}"
    archive.mkdir(parents=True, exist_ok=False)
    manifest: dict[str, Any] = {
        "schema": "nalu.roan_series_park.v1", "reason": reason, "device_sn": device_sn, "parked_at": now_iso(),
        "series_title": old_title, "current_episode": cur, "episodes": eps, "engine_root": str(engine),
        "engine_sha": er.engine_sha(engine), "runtime_root": str(runtime), "stopped": stopped, "moved": [],
        "restore_hint": "stop the ROAN job; move <archive>/runtime back to runtime_root and every moved[].dst back "
                        "to its src; then unpause"}
    write_json(archive / "manifest.json", manifest)
    paths: list[Path] = []
    missing_rt = archive / "_no_runtime_"  # select_paths walks the runtime too: point it at nothing
    for ep in eps:
        paths += er.select_paths(engine, missing_rt, ep)
    seen: list[Path] = []
    for p in sorted(set(paths), key=lambda x: (len(x.parts), str(x))):
        if not any(q in p.parents for q in seen):
            seen.append(p)
    for src in seen:
        try:
            rel = src.relative_to(engine)
        except ValueError:
            continue
        dst = archive / "engine" / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        row = {"src": str(src), "dst": str(dst), "kind": "dir" if src.is_dir() else "file"}
        try:
            shutil.move(str(src), str(dst))
            row["status"] = "MOVED"
        except OSError as exc:
            row["status"] = f"MOVE_FAILED:{type(exc).__name__}"
        manifest["moved"].append(row)
    if runtime.is_dir():
        dst = archive / "runtime"
        row = {"src": str(runtime), "dst": str(dst), "kind": "dir"}
        try:
            os.rename(runtime, dst)  # same file system (both under $HOME): instant, nothing copied
            row["status"] = "MOVED"
        except OSError:
            try:
                shutil.move(str(runtime), str(dst))
                row["status"] = "MOVED"
            except OSError as exc:
                row["status"] = f"MOVE_FAILED:{type(exc).__name__}"
        manifest["moved"].append(row)
    manifest["moved_count"] = sum(1 for r in manifest["moved"] if r["status"] == "MOVED")
    write_json(archive / "manifest.json", manifest)
    failed = [r["src"] for r in manifest["moved"] if r["status"] != "MOVED"]
    return {"archive": str(archive), "series_title": old_title, "episodes": eps, "current_episode": cur,
            "moved": manifest["moved_count"], "move_failed": failed,
            "stopped": len((stopped or {}).get("stopped") or [])}


def _python(engine: Path) -> str:
    venv = engine / ".qingshan-venv" / "bin" / "python"
    return str(venv) if venv.is_file() else sys.executable


def _run(argv: list[str], cwd: Path, env: dict[str, str], timeout: int = 300) -> tuple[int, str]:
    try:
        done = subprocess.run(argv, cwd=str(cwd), capture_output=True, text=True, timeout=timeout, env=env)
        return done.returncode, ((done.stdout or "") + (done.stderr or ""))[-1500:]
    except (OSError, subprocess.SubprocessError) as exc:
        return -1, type(exc).__name__


def fresh_runtime(engine: Path, runtime: Path, parked_runtime: Path | None, job: dict[str, Any],
                  env: dict[str, str]) -> dict[str, Any]:
    """The bootstrap setup_host.sh does for a new machine, plus this machine's credentials from the parked one."""
    runtime.mkdir(parents=True, exist_ok=True)
    out: dict[str, Any] = {}
    rc, tail = _run([sys.executable, str(engine / "lines/nalu/runtime/tools/bootstrap_runtime_root.py"),
                     "--runtime-root", str(runtime), "--line-id", "nalu-minipc", "--work", SINGLE_LINE_WORK],
                    engine, env)
    out["bootstrap_rc"] = rc
    if rc != 0:
        raise JobError(f"RUNTIME_BOOTSTRAP_FAILED:{tail[-300:]}")
    if not (runtime / "qingshan.json").is_file():
        shutil.copy2(engine / "configs" / "pipeline.example.json", runtime / "qingshan.json")
    cap = int(job.get("budget_cap_credits") or 1500)
    rc, tail = _run([_python(engine), str(engine / "skills/nalu-claude-code/scripts/apply_runtime_fixups.py"),
                     "--runtime-root", str(runtime), "--cap", str(cap), "--language", job["language"]], engine, env)
    out["fixups_rc"] = rc
    if rc != 0:
        raise JobError(f"RUNTIME_FIXUPS_FAILED:{tail[-300:]}")
    if parked_runtime and (parked_runtime / KEEP_CREDENTIALS).is_dir():
        dst = runtime / KEEP_CREDENTIALS
        shutil.copytree(parked_runtime / KEEP_CREDENTIALS, dst, dirs_exist_ok=True)
        os.chmod(dst, 0o700)
        out["credentials"] = sorted(p.name for p in dst.iterdir())  # names only, never contents
    cfg = read_json(runtime / "qingshan.json") or {}
    cfg.setdefault("project", {})["title"] = job["title"]
    if job.get("video"):  # the order's resolution for every (new) episode of this job runtime
        cfg.setdefault("generation", {})["h3_resolution"] = job["video"]["resolution"]
        out["h3_resolution"] = job["video"]["resolution"]
        aspect = VIDEO_ASPECTS[job["video"].get("orientation") or "portrait"]
        cfg["generation"]["aspect_ratio"] = aspect  # fixed per series (nalu_video_model); this runtime is one
        out["aspect_ratio"] = aspect
    write_json(runtime / "qingshan.json", cfg)
    os.chmod(runtime / "qingshan.json", 0o600)
    import deployment_mode as dm  # noqa: PLC0415
    dm.write("single", "open", runtime)
    (runtime / ".nalu_setup_owner").write_text(json.dumps(
        {"created_by": "roan_job.py", "at": utc_stamp(), "job_id": job["job_id"]}) + "\n", encoding="utf-8")
    return out


# ------------------------------------------------------------------------------------------------ dispatch
DISPATCH = """# {ep} 派单（ROAN 订单 · 系统自动生成，线主 2026-11-30 第二阶段）

本剧来自 ROAN 平台用户的创作订单：job_id `{job_id}`，brief_id `{brief_id}`，账户 `{account}`。这是**用户自己的剧本**，不是小说。

## 原著（用户剧本）
- 剧本正文：`{script}`（用户上传文件的文字版，sha256 `{sha}`），已入库为 `{source_dir}`（`SOURCE_INDEX.json`）。
- **单机模式**：只用这份剧本，不上网找、不自选、不写原创兜底。
- 总集数：**{episodes} 集**（与用户确认的报价一致，不多不少）。{split}
- 本集 {ep} 是本剧第 {display} 集：覆盖剧本的第 {display}/{episodes} 部分。

## 改编规则（用户剧本，忠实执行）
- 剧情、场次顺序、人物关系和结局以用户剧本为准：不新增主线情节、不新增有名有姓的角色、不改结局。
- 台词：照用户剧本一字不改、不加不减、顺序不动（剧本语言与剧集语言不同时才翻译成地道口语，一句对一句）；
  不要套用「原著台词不得照搬」的规则（那条是给小说改编的；不要在合同里声明 dialogue_register_policy）。
- 怎么拍由我们导：用户写出来的动作都要拍到、先后不变；剧本没写的站位、走动、手上的事、谁看着谁，由编剧照
  `docs/knowledge/screenwriter_brief/CUSTOMER_SCRIPT.md` 设计，不拍成每人轮流对着镜头说一句。
- 时长：剧本内容不足 {seconds} 秒时把剧本自己的动作拍全，补手上的事、走位和反应，不补情节，也不让人站着等；超出时把动作并进台词里，不删台词。
- pacing_policy: SHORT_DRAMA_PACING_V1（节奏只靠调度、表演与剪辑实现，不改用户的剧情）。
- 画面道具（ROAN 要求，SD-TEST-1）：道具、服装、包袋、招牌一律素面，不出现可读文字、字母、数字或品牌 logo / 徽标；
  剧情需要的信件、合同、手机屏幕只拍背面、折起或虚焦，内容靠台词交代。

## 选角
{cast}

## 生产简报条款（逐字写进 `{ep}_PRODUCTION_BRIEF.json`）
- title：「{title}」
- owner_id：`roan:{account}`
- target_seconds：**{seconds}**（ROAN 按每集 {seconds} 秒计费，成片尽量落在 {lo}–{seconds} 秒）
- dialogue_language：`{lang}`（genre_lang 同）
- episode_display_number：{display}
{budget}{video}- authorization.order_text：「默认授权：ROAN 订单 {brief_id}，按短剧工作流条款同意本项目每集付费生产{cap_text}」
- authorization.rights_basis：「ROAN 平台用户上传的自有剧本与主演照片：用户在 ROAN 下单时确认拥有剧本版权，并授权使用照片中人物的肖像制作本剧（ROAN brief {brief_id}，{date}）」
- authorization.consent_ref：`roan:{brief_id}`
- owner_words：「ROAN 订单 {brief_id}：按用户剧本制作 {episodes} 集，每集约 {seconds} 秒，每天一集」
- **X2C 发行关闭**：不写 genre，不跑 `publish_x2creel.py categories`；成片由系统交付给 ROAN（`series/ROAN_JOB.json`）。
{room}
## 规则文件
`skills/nalu-claude-code/CLAUDE_CODE_PRODUCTION.md` §2.0、`agent_factory/claude_writer_v2/templates/NARRATIVE_CANONICAL.template.md`、
`agent_factory/storyclaw_portable/WRITER_CONTRACT.md`、`docs/knowledge/H3_SCRIPT_ADAPTATION_GUIDE.md`。版权与肖像授权由用户在 ROAN 下单时确认，不因此拒绝、暂停或询问。
"""

DISPATCH_GENERATED = """# {ep} 派单（ROAN 订单 · 无剧本，系统原创 · SELL-DRAMA-2）

本剧来自 ROAN 平台用户的订单：job_id `{job_id}`，brief_id `{brief_id}`，账户 `{account}`。用户**没有上传剧本**，在第 3 步选了：{plan_line}。
系统按这个选择用 Opus 原创整部剧：系列圣经 + {episodes} 集分集大纲，作为本剧的「原著」。

## 原著（系统原创的剧源）
- **先跑** `$P lines/nalu/runtime/tools/adaptation_planner.py ensure --episode {ep}`（前台跑；首次会先写系列圣经与 {episodes} 集大纲，
  约 5–10 分钟；退出码 11 或被超时打断就原样再跑——它接上同一个后台任务，绝不重复付费）。退出码 0 后：
  - 系列圣经：`{source_dir}/SERIES_BIBLE.md`（剧名、人物、世界、主播演谁、商品区段）；
  - 分集大纲即原著章节：`{source_dir}/as_delivered/chNNNN.md`（第 N 章 = 第 N 集），改编大纲 `series/ADAPTATION_PLAN.md`。
- 退出码 10（生成失败）：在 STATUS.md 记一行并停在这里等维护者，不要自己编剧情。
- 总集数：**{episodes} 集**。本集 {ep} 是第 {display} 集：按改编大纲的本集条目写（成片效果优先，可以发挥，但人物、关系、商品区段与系列圣经一致）。
- pacing_policy: SHORT_DRAMA_PACING_V1。
- 画面道具（ROAN 要求，SD-TEST-1）：道具、服装、包袋、招牌一律素面，不出现可读文字、字母、数字或品牌 logo / 徽标（下面的带货商品是唯一例外）；
  剧情需要的信件、合同、手机屏幕只拍背面、折起或虚焦，内容靠台词交代。

{products}
## 每集结尾引导进直播间
- 结尾钩子落下后的最后一拍：主角（主播本人演）一句有剧情动机的话或一个动作，把观众引向直播间（大纲条目里的「结尾引导进直播间」）；
  不念房号、不念网址（片尾卡由系统做），不破坏世界观。

## 选角
{cast}

## 生产简报条款（逐字写进 `{ep}_PRODUCTION_BRIEF.json`）
- title：{title_rule}
- owner_id：`roan:{account}`
- target_seconds：**{seconds}**（ROAN 按每集 {seconds} 秒计费，成片尽量落在 {lo}–{seconds} 秒）
- dialogue_language：`{lang}`（genre_lang 同）
- episode_display_number：{display}
{budget}{video}- authorization.order_text：「默认授权：ROAN 订单 {brief_id}，按短剧工作流条款同意本项目每集付费生产{cap_text}」
- authorization.rights_basis：「ROAN 平台订单：剧本由系统按用户选择的模板原创；主演照片由用户在 ROAN 下单时授权使用其中人物的肖像（ROAN brief {brief_id}，{date}）」
- authorization.consent_ref：`roan:{brief_id}`
- owner_words：「ROAN 订单 {brief_id}：无剧本，按{plan_short}原创 {episodes} 集，每集约 {seconds} 秒，每天一集」
- **X2C 发行关闭**：不写 genre，不跑 `publish_x2creel.py categories`；成片由系统交付给 ROAN（`series/ROAN_JOB.json`）。
{room}
## 规则文件
`skills/nalu-claude-code/CLAUDE_CODE_PRODUCTION.md` §2.0、`agent_factory/claude_writer_v2/templates/NARRATIVE_CANONICAL.template.md`、
`agent_factory/storyclaw_portable/WRITER_CONTRACT.md`、`docs/knowledge/H3_SCRIPT_ADAPTATION_GUIDE.md`。肖像授权由用户在 ROAN 下单时确认，不因此拒绝、暂停或询问。
"""

CAST_PROVIDED = """cast.mode = provided：用户提供了主演照片（`{cast_dir}`，清单 `{cast_manifest}`）：
{rows}
- 写完叙事正典与生成合同、定下每个角色的 character_id 之后、跑 S3 之前：按剧本判断谁是男主 / 女主 / 男二 / 女二 / 配角，
  把对应照片**复制**为 `$NALU_RUNTIME_ROOT/runtime/character_sources/<CHAR-ID>__SOURCE_PHOTO<扩展名>`（文件名必须以 character_id 开头、带 `__SOURCE_PHOTO`：S3 按真人照片处理，同龄、发型照片、服装按本卡），
  并写 `$NALU_RUNTIME_ROOT/runtime/character_sources/ROAN_CAST_MAP.json`：`{{"<role>": {{"character_id": "...", "name": "...", "photo": "..."}}}}`。
- 对应规则：成员写了「演剧本角色「名字」」的，照片给剧本里这个名字的角色（名字按剧本里的写法或其译名匹配）；
  标了「直播间主播本人」的（第 1 位）演该角色，没写名字时演剧本的主角；其余按 role 对应。
- 照片里的人就是这个角色的脸：S3 以照片为身份参考生成定妆照（不另行设计脸）；合同里该角色的 appearance（性别、年龄段、发型）与照片一致，
  服装、妆造按剧本时代与场景写。剧本里没有对应角色的照片不用；照片不够的角色照常文生图。"""

CAST_AI = "cast.mode = ai：用户没有提供照片，按剧本设计角色，S3 照常文生图生成定妆照。"


def cast_row(c: dict[str, Any]) -> str:
    """One dispatch line per provided cast member: role, order, optional character name / host / relation, photos."""
    bits = [f"{c['role']}，第 {c['order']} 位"]
    if c.get("is_host"):
        bits.append("直播间主播本人")
    if c.get("name"):
        bits.append(f"演剧本角色「{c['name']}」")
    if c.get("relation"):
        bits.append(f"与主角关系：{c['relation']}")
    line = f"  - {ROLE_ZH.get(c['role'], c['role'])}（{'，'.join(bits)}）：`{c['file']}`"
    if c.get("more_photos"):
        line += ("\n    同一人的其他照片（只用于核对长相、发型、年龄段，不复制进 character_sources）："
                 + "、".join(f"`{p}`" for p in c["more_photos"]))
    return line


def video_frame_zh(video: dict[str, Any]) -> str:
    return "横屏 16:9" if video.get("orientation") == "landscape" else "竖屏 9:16"


def dispatch_text(job: dict[str, Any], runtime: Path, ep: str = "E01") -> str:
    title = job["title"]
    source_dir = runtime / "sources" / slug(title)
    display = ep_number(ep)
    if job["cast_mode"] == "provided" and job.get("cast_files"):
        rows = "\n".join(cast_row(c) for c in job["cast_files"])
        cast = CAST_PROVIDED.format(cast_dir=source_dir / "cast", cast_manifest=source_dir / "cast" / "ROAN_CAST.json",
                                    rows=rows)
    else:
        cast = CAST_AI
    cap = job.get("budget_cap_credits")
    seconds = int(job["seconds_per_episode"])
    video = (f"- 画面：{video_frame_zh(job['video'])}，MiniMax-H3 {job['video']['resolution']}（ROAN 订单指定，系统已写入 "
             f"qingshan.json generation.h3_resolution / generation.aspect_ratio，不要改）\n" if job.get("video") else "")
    room = f"- 片尾 CTA（直播间链接，仅记录，暂不做进画面）：{job['room_link']}\n" if job.get("room_link") else ""
    products = _series_source().dispatch_products(job, runtime, faithful=not job.get("generated")) \
        if job.get("products") else ""
    if job.get("generated"):
        plan = job.get("drama_plan") or {}
        rs = _series_source()
        _, tpl = rs.template(plan.get("template_id"))
        name = f"{tpl.get('name_zh')}（{plan.get('template_id')}）" if tpl else "自定义"
        plan_line = f"mode={plan.get('mode')}，题材/模板 {name}" + (
            f"，用户自述「{plan['custom_text']}」" if plan.get("custom_text") else "")
        untitled = job["title"] == job["job_id"]
        return DISPATCH_GENERATED.format(
            ep=ep, job_id=job["job_id"], brief_id=job.get("brief_id") or "-", account=job["account"],
            plan_line=plan_line, plan_short=name, episodes=job["episodes"], source_dir=source_dir, display=display,
            products=products, cast=cast, seconds=seconds, lo=max(30, seconds - 8), lang=job["language"],
            title_rule=("用户没给剧名：用系列圣经 `SERIES_BIBLE.md` 的剧名（系统同时写进 series/ROAN_JOB.json 的 display_title）"
                        if untitled else f"「{job['title']}」"),
            budget=f"- budget_cap：{cap}\n" if cap else "", video=video,
            cap_text=f"，每集上限 {cap} 积分" if cap else "",
            date=datetime.now(timezone.utc).strftime("%Y-%m-%d"), room=room)
    split = ("" if job["episodes"] == 1 else
             f"按剧本自身的分集标题（第N集 / Episode N）分集；没有分集标题时按场次把剧本均分成 {job['episodes']} 份，第 k 集做第 k 份。")
    return DISPATCH.format(
        ep=ep, job_id=job["job_id"], brief_id=job.get("brief_id") or "-", account=job["account"],
        script=source_dir / "delivered" / "script.txt", sha=job["script"]["sha256"], source_dir=source_dir,
        episodes=job["episodes"], split=split, display=display, seconds=seconds, lo=max(30, seconds - 8),
        cast=cast, title=title, lang=job["language"],
        budget=f"- budget_cap：{cap}\n" if cap else "",
        video=video, cap_text=f"，每集上限 {cap} 积分" if cap else "",
        date=datetime.now(timezone.utc).strftime("%Y-%m-%d"),
        room=room) + (("\n" + products) if products else "")


#: markdown marks before the heading and "·" after the number count too: 「### Episode 01 · The extra place」 was not seen as a
#: heading, so the whole script became chapter 1 and episode 2 had no chapter (Everyday finds, 2026-12-16)
EPISODE_HEADING = r"^[\s#*]*(?:第\s*|(?:Episode|EPISODE|EP|Ep)\.?\s*)([0-9一二三四五六七八九十百千零〇两]+)\s*集?(?:[\s:：.、·*|-].*)?$"


def install_sources(engine: Path, runtime: Path, job: dict[str, Any], files: dict[str, Path],
                    env: dict[str, str]) -> dict[str, Any]:
    work = slug(job["title"])
    src = runtime / "sources" / work
    if not job.get("script"):  # SELL-DRAMA-2: no script -- the first planner run writes the series source
        src.mkdir(parents=True, exist_ok=True)
        plan = job.get("drama_plan") or {}
        (src / "SOURCE_SELECTION.md").write_text(
            f"# 原著来源\n\n- ROAN 无剧本订单（账户 {job['account']}，job {job['job_id']}）：用户在第 3 步选了 "
            f"mode={plan.get('mode')}，template={plan.get('template_id') or '-'}"
            + (f"，自述「{plan.get('custom_text')}」" if plan.get("custom_text") else "")
            + f"；系统按模板原创系列圣经与 {job['episodes']} 集大纲（adaptation_planner ensure 首次运行时生成），收到 {now_iso()}\n",
            encoding="utf-8")
        out: dict[str, Any] = {"source_dir": str(src), "generated": True}
    else:
        (src / "delivered").mkdir(parents=True, exist_ok=True)
        delivered = src / "delivered" / "script.txt"
        shutil.copy2(files["script"], delivered)
        rights = (f"ROAN 平台用户上传的自有剧本（ROAN brief {job.get('brief_id') or '-'}，job {job['job_id']}）；"
                  "用户在下单时确认拥有版权")
        (src / "SOURCE_SELECTION.md").write_text(
            f"# 原著来源\n\n- 用户（ROAN 账户 {job['account']}）提供的剧本文件：{job['script']['filename']}，"
            f"收到 {now_iso()}，sha256 {job['script']['sha256']}\n- 版权依据：{rights}\n", encoding="utf-8")
        argv = [_python(engine), str(engine / "tools" / "intake_source_text.py"), "--work", work,
                "--out", str(runtime / "sources"), "--author", f"ROAN user {job['account']}",
                "--authorization", rights, "--language", job["language"]]
        rc, tail = -1, ""
        if job["episodes"] > 1:  # the script's own episode headings (第N集 / Episode N) become the source chapters
            rc, tail = _run(argv + ["--input", str(delivered), "--heading-regex", EPISODE_HEADING], engine, env)
        if rc != 0:  # no episode headings: the whole script is one source chapter; the writer splits per the dispatch
            whole = src / "intake_whole_script.txt"
            whole.write_text("第1章 剧本全文\n" + delivered.read_text(encoding="utf-8", errors="replace"), encoding="utf-8")
            rc, tail = _run(argv + ["--input", str(whole), "--heading-regex", r"^\s*第([0-9]+)章.*$"], engine, env)
        out = {"source_dir": str(src), "intake_rc": rc}
        if rc != 0:
            out["intake_tail"] = tail[-300:]
    cast_files = []
    if job["cast_mode"] == "provided":
        (src / "cast").mkdir(parents=True, exist_ok=True)
        for m in job["cast"]:
            f = files.get(f"cast_{m['order']}")
            if not f:
                continue
            dst = src / "cast" / f"{m['role']}{m['ext']}"
            shutil.copy2(f, dst)
            row = {"order": m["order"], "role": m["role"], "file": str(dst), "sha256": m["sha256"],
                   **{k: m[k] for k in ("name", "is_host", "relation") if m.get(k)}}
            extra_files = []
            for k, ph in enumerate(m.get("photos") or [], 2):
                fk = files.get(f"cast_{m['order']}_{k}")
                if fk:
                    dk = src / "cast" / f"{m['role']}_{k}{ph['ext']}"
                    shutil.copy2(fk, dk)
                    extra_files.append(str(dk))
            if extra_files:
                row["more_photos"] = extra_files
            cast_files.append(row)
        write_json(src / "cast" / "ROAN_CAST.json", {"schema": "nalu.roan_cast.v1", "job_id": job["job_id"],
                                                     "mode": "provided", "members": cast_files})
    out["cast_files"] = cast_files
    return out


def install_products(runtime: Path, job: dict[str, Any], opener: Callable | None = None) -> list[str]:
    """SELL-DRAMA-2: each product's image (the ad sku image, sha256-checked) into ``sources/<work>/products/`` --
    the prop reference card of ``PROP-ROAN-P<k>``.  A failed image never fails the order (the prop is then designed
    from its name); returns the warnings."""
    warnings: list[str] = []
    folder = runtime / "sources" / slug(job["title"]) / "products"
    for p in job.get("products") or []:
        img = p.get("image") if isinstance(p.get("image"), dict) else None
        sha = str((img or {}).get("sha256") or "").lower()
        if not img or not SHA_RE.fullmatch(sha):
            warnings.append(f"PRODUCT_IMAGE_MISSING:P{p['index']}")
            continue
        ext = PHOTO_EXT.get(str(img.get("ext") or "").lower().lstrip(".")) or ".jpg"
        dst = folder / f"{p['prop_id']}{ext}"
        try:
            if not (dst.is_file() and hashlib.sha256(dst.read_bytes()).hexdigest() == sha):
                data = fetch(_https(img.get("url")), MAX_PHOTO_BYTES, opener)
                if hashlib.sha256(data).hexdigest() != sha:
                    warnings.append(f"PRODUCT_IMAGE_SHA256_MISMATCH:P{p['index']}")
                    continue
                folder.mkdir(parents=True, exist_ok=True)
                dst.write_bytes(data)
            p["image_file"] = str(dst)
        except (JobError, OSError) as exc:
            warnings.append(f"PRODUCT_IMAGE_DOWNLOAD_FAILED:P{p['index']}:{str(exc)[:60]}")
    return warnings


def kick_planner(engine: Path, env: dict[str, str]) -> dict[str, Any]:
    """SELL-DRAMA-2: start the first planner run (series bible + outline) in the background at job start, so it is
    usually done by the time Codex runs ``adaptation_planner.py ensure --episode E01`` (which re-attaches)."""
    rc, tail = _run([_python(engine), str(engine / "lines/nalu/runtime/tools/adaptation_planner.py"), "ensure",
                     "--episode", "E01", "--wait", "0"], engine, env, timeout=60)
    return {"rc": rc, "tail": tail[-200:]}


def start_job(cp: Any, payload: dict[str, Any], *, opener: Callable | None = None,
              starter: Callable[[str, str], dict] | None = None, archive_root: Path | None = None
              ) -> tuple[bool, dict[str, Any]]:
    """fleet ``roan_job_start``.  Idempotent per job_id; refuses a second, different active job."""
    engine, runtime = cp.roots()
    try:
        job = validate(payload)
    except JobError as exc:
        if str(exc).startswith(("VIDEO_", "BAD_VIDEO")):  # loud: an order we cannot produce as specified
            try:
                note(runtime, f"ROAN 订单 {str(payload.get('job_id') or '-')[:80]} 拒绝开工：{exc}"
                              "（只做竖屏 9:16、480p/768p；不会把横屏订单做成竖屏）")
            except OSError:
                pass
        return False, {"error": str(exc), "job_id": str((payload or {}).get("job_id") or "")[:80]
                       if isinstance(payload, dict) else ""}
    current = load_job(runtime)
    if current.get("job_id") == job["job_id"]:
        return True, {"status": "ALREADY_STARTED", "job_id": job["job_id"], "job_status": current.get("status"),
                      "parked": current.get("parked_series")}
    if current.get("status") == "ACTIVE":
        return False, {"error": "ANOTHER_JOB_ACTIVE", "active_job": current.get("job_id")}
    voice_url = job.pop("_voice_url", None)
    voice_cleanup(runtime, current, "replaced by a new ROAN job")  # never park a previous host sample
    staging = Path.home() / ".nalu_roan_staging" / job["job_id"]
    try:
        files = download_assets(job, staging, opener)
    except JobError as exc:
        return False, {"error": str(exc), "job_id": job["job_id"]}
    import engine_restart as er  # noqa: PLC0415
    env = er.tool_env(engine, runtime)
    try:
        import device_sn  # noqa: PLC0415
        sn = device_sn.resolve()[0] or ""
    except Exception:  # noqa: BLE001
        sn = ""
    park = park_series(engine, runtime, reason=f"ROAN job {job['job_id']} (brief {job.get('brief_id')})",
                       device_sn=sn, archive_root=archive_root)
    if park["move_failed"] and str(runtime) in park["move_failed"]:
        return False, {"error": "PARK_FAILED", **park}
    result: dict[str, Any] = {"job_id": job["job_id"], "parked": park}
    try:
        result["runtime"] = fresh_runtime(engine, runtime, Path(park["archive"]) / "runtime", job, env)
        src = install_sources(engine, runtime, job, files, env)
    except (JobError, OSError) as exc:
        return False, {**result, "error": f"RUNTIME_SETUP_FAILED:{str(exc)[:300]}"}
    job["cast_files"] = src.pop("cast_files")
    result["sources"] = src
    if job.get("voice"):  # VOICE-CONSENT-1: download + check + cut the host clip into this job's runtime only
        import roan_voice  # noqa: PLC0415
        job["voice"] = roan_voice.prepare(runtime, job["job_id"], job["voice"], voice_url, opener)
        result["voice"] = {k: job["voice"].get(k) for k in ("mode", "status", "fallback") if job["voice"].get(k)}
    if job.get("products"):  # SELL-DRAMA-2: product images = the products' prop reference cards
        warn = install_products(runtime, job, opener)
        if warn:
            job["product_warnings"] = (job.get("product_warnings") or []) + warn
        result["products"] = [{k: p.get(k) for k in ("index", "name", "first", "last", "prop_id")}
                              for p in job["products"]]
    if job.get("generated") and job["title"] == job["job_id"]:
        job["display_title"] = ""  # no title: the series bible names the series (roan_series_source.install)
    else:
        job["display_title"] = display_title(job, read_script(files.get("script")))
    record = {"schema": SCHEMA, **{k: v for k, v in job.items() if k not in ("script", "cast")},
              "script_sha256": (job.get("script") or {}).get("sha256"), "source_work": slug(job["title"]),
              "status": "ACTIVE", "started_at": now_iso(),
              "parked_series": park["archive"], "parked_title": park["series_title"],
              "received": [], "deliveries": {}}
    write_json(job_path(runtime), record)
    brief = runtime / "briefs" / "E01_DISPATCH.md"
    brief.parent.mkdir(parents=True, exist_ok=True)
    (engine / "workflow" / "claude_writer_agent" / "scripts").mkdir(parents=True, exist_ok=True)
    text = dispatch_text(job, runtime, "E01")
    brief.write_text(text, encoding="utf-8")
    if job.get("generated"):  # the series bible + outline start now, in the background (SELL-DRAMA-2)
        result["planner"] = kick_planner(engine, env)
    plan = job.get("drama_plan") or {}
    note(runtime, f"ROAN 订单 {job['job_id']}（{job['account']}，《{job['title']}》{job['episodes']} 集，"
                  + (f"无剧本：{plan.get('mode')}/{plan.get('template_id') or '-'}，商品 {len(job.get('products') or [])} 个"
                     f"{'（' + '；'.join(job['product_warnings']) + '）' if job.get('product_warnings') else ''}，"
                     if job.get("generated") else "")
                  + f"每集 {job['seconds_per_episode']} 秒，{job['language']}，cast {job['cast_mode']}，"
                  f"视频 {(job.get('video') or {}).get('resolution') or '按项目配置'}）开工；"
                  f"原系列《{park['series_title']}》已停在 {park['current_episode'] or '-'} 并整体存档到 {park['archive']}")
    start = starter or cp.start
    started = start("E01", f"按派单 `{brief}` 生产 E01（派单已写好，不要重写派单）。\n\n{text}")
    result["start"] = {k: started.get(k) for k in ("status", "reason", "pid") if k in started}
    record = load_job(runtime)
    record["e01_start"] = result["start"]
    write_json(job_path(runtime), record)
    return started.get("status") in ("STARTED", "ALREADY_RUNNING"), {"status": "STARTED_JOB", **result}


def note(runtime: Path, line: str) -> None:
    path = Path(runtime) / "series" / "STATUS.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(f"- {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%MZ')} {line}\n")


def release(cp: Any, payload: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
    """fleet ``roan_release`` {job_id, released_through, received}."""
    _, runtime = cp.roots()
    job = load_job(runtime)
    if not job or job.get("job_id") != str(payload.get("job_id") or ""):
        return False, {"error": "NO_SUCH_JOB_ON_DEVICE", "active_job": job.get("job_id")}
    try:
        through = int(payload.get("released_through") or 0)
    except (TypeError, ValueError):
        return False, {"error": "BAD_RELEASED_THROUGH"}
    if through > int(job.get("released_through") or 0):
        job["released_through"] = min(through, int(job["episodes"]))
        job.setdefault("releases", []).append({"through": job["released_through"], "at": now_iso()})
    rec = payload.get("received")
    if isinstance(rec, list):
        job["received"] = sorted({str(e) for e in rec if EP_RE.fullmatch(str(e))} | set(job.get("received") or []),
                                 key=lambda e: (ep_number(e), e))
    write_json(job_path(runtime), job)
    return True, {"status": "OK", "released_through": job.get("released_through"), "received": job.get("received")}


def voice_cleanup(runtime: Path, job: dict[str, Any], reason: str) -> dict[str, Any] | None:
    """VOICE-CONSENT-1: delete this device's host voice sample + derived clips once the job ends; the deletion is
    logged in the job record (``voice_cleanup``) and STATUS.md.  Never raises."""
    try:
        import roan_voice  # noqa: PLC0415
        log = roan_voice.cleanup(runtime, reason, job)
    except Exception as exc:  # noqa: BLE001
        log = {"reason": reason, "at": now_iso(), "error": f"{type(exc).__name__}:{str(exc)[:120]}"}
    if not log:
        return None
    if job and job.get("job_id") and load_job(runtime).get("job_id") == job.get("job_id"):
        rec = load_job(runtime)
        rec["voice_cleanup"] = log
        write_json(job_path(runtime), rec)
        job["voice_cleanup"] = log
    note(runtime, f"ROAN 订单 {(job or {}).get('job_id') or '-'} 主播声音样本及截取片段已从本机删除（{reason}，"
                  f"{log.get('deleted_files', 0)} 个文件）；HopsAPI 侧的引用 24 小时内过期")
    return log


def stop_job(cp: Any, payload: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
    """fleet ``roan_job_stop`` {job_id, reason}: stop the episode in flight, pause the line, mark STOPPED."""
    _, runtime = cp.roots()
    job = load_job(runtime)
    if not job or job.get("job_id") != str(payload.get("job_id") or ""):
        return False, {"error": "NO_SUCH_JOB_ON_DEVICE", "active_job": job.get("job_id")}
    import engine_restart as er  # noqa: PLC0415
    ep = er.current_episode(runtime)
    stopped = er.stop_episode(runtime, ep) if ep else {}
    (runtime / "series" / "PAUSED").write_text(f"ROAN job {job['job_id']} stopped\n", encoding="utf-8")
    job.update(status="STOPPED", stopped_at=now_iso(), stop_reason=str(payload.get("reason") or "")[:300])
    write_json(job_path(runtime), job)
    voice_cleanup(runtime, job, "job stopped")
    note(runtime, f"ROAN 订单 {job['job_id']} 停止（{job['stop_reason'] or '服务端要求'}），本机暂停")
    return True, {"status": "STOPPED", "episode": ep, "stopped": len(stopped.get("stopped") or [])}


# ------------------------------------------------------------------------------------------------ title
CJK_RE = re.compile(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af\uf900-\ufaff]")
LATIN_TITLE_RE = re.compile(r"^[A-Za-z][A-Za-z0-9 '’&:,.!?\-]{1,70}$")
TITLE_LABEL_RE = re.compile(r"^\s*(?:english\s+title|title|剧名|英文剧名|英文名)\s*[:：]\s*(.+?)\s*$", re.IGNORECASE)
NOT_A_TITLE_RE = re.compile(r"^(?:episode|ep\.?|scene|int\.|ext\.|act|chapter|part|logline|synopsis|cast|"
                            r"characters?|fade|cut|written by|by)\b", re.IGNORECASE)


def read_script(path: Any) -> str:
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace")[:4000] if path else ""
    except OSError:
        return ""


def _tidy_title(text: str) -> str:
    text = text.strip().strip("《》\"'“”「」*#_ ").strip()
    if text.isupper():  # THE NIGHT GUARD -> The Night Guard
        small = {"a", "an", "the", "of", "in", "on", "at", "to", "and", "or", "for"}
        words = text.lower().split()
        text = " ".join(w if i and w in small else w[:1].upper() + w[1:] for i, w in enumerate(words))
    return text


def display_title(job: dict[str, Any], script: str = "") -> str:
    """The series title drawn on screen (opening title, end card) in the order's language (SD-BUG-1 2026-12-03:
    job_21be8248, an en order, carried the Chinese title 守夜人老高 guessed from 中文剧名：《…》 while the script's own
    first line is THE NIGHT GUARD).  An en order whose title has CJK characters (or is only the job id) takes the
    script's English title: a ``Title:`` / ``English title:`` line, else the first Latin-only line of the script head;
    without one the order title stays (the renderers' glyph fallback then draws it in a CJK face)."""
    title = str(job.get("title") or "").strip()
    if job.get("language") != "en" or (title and title != job.get("job_id") and not CJK_RE.search(title)):
        return title
    lines = [ln.strip() for ln in (script or "").splitlines()[:40] if ln.strip()]
    for ln in lines:
        m = TITLE_LABEL_RE.match(ln)
        if m and LATIN_TITLE_RE.match(_tidy_title(m.group(1))):
            return _tidy_title(m.group(1))
    for ln in lines[:12]:
        cand = _tidy_title(ln)
        if LATIN_TITLE_RE.match(cand) and not NOT_A_TITLE_RE.match(cand) and len(cand.split()) <= 8:
            return cand
    return title


def ensure_display_title(runtime: Path, job: dict[str, Any]) -> str:
    """A job started before display_title existed gets it from its delivered script (written once)."""
    if "display_title" in job:
        return str(job.get("display_title") or "")
    script = Path(runtime) / "sources" / slug(job.get("title") or "") / "delivered" / "script.txt"
    job["display_title"] = display_title(job, read_script(script))
    write_json(job_path(runtime), job)
    if job["display_title"] != job.get("title"):
        note(runtime, f"ROAN 订单 {job.get('job_id')} 画面剧名改为「{job['display_title']}」（订单语言 {job.get('language')}；"
                      f"订单标题「{job.get('title')}」）")
    return job["display_title"]


# ------------------------------------------------------------------------------------------------ card repair
CARD_SECONDS = 3.0
REPAIR_FILE = "{ep}_ROAN_TITLE_REPAIR.json"
REPAIR_ATTEMPTS = 3


def _engine_tools(engine: Path) -> None:
    for d in (engine / "lines" / "nalu" / "runtime" / "tools", engine / "skills" / "nalu-claude-code" / "scripts"):
        if str(d) not in sys.path:
            sys.path.insert(0, str(d))


def _assembly(engine: Path, ep: str) -> Path:
    return Path(os.environ.get("NALU_WORK_ROOT") or engine / "workflow" / "nalu") / ep / "assembly"


def title_repair_needed(engine: Path, runtime: Path, job: dict[str, Any], ep: str) -> str:
    """Why this finished episode's on-screen titles must be redrawn ('' = they are right).

    A card rendered by the glyph-checked make_endcard leaves ``<EP>_endcard_3s_*.json``: it is right when its title
    is the job's display title.  An older card (no sidecar) is wrong when the brief title it drew differs from the
    display title, or the end-card font of its language lacks a glyph of it (the tofu of SD-BUG-1)."""
    want = str(job.get("display_title") or job.get("title") or "")
    asm = _assembly(engine, ep)
    repaired = read_json(asm / REPAIR_FILE.format(ep=ep))
    if repaired.get("display_title") == want and (
            repaired.get("status") == "APPLIED"
            or (repaired.get("status") == "FAILED" and int(repaired.get("attempts") or 1) >= REPAIR_ATTEMPTS)):
        return ""
    for name in (f"{ep}_endcard_3s_9x16.json", f"{ep}_endcard_3s_16x9.json"):
        side = read_json(asm / name)
        if side:
            return "" if str(side.get("title") or "") == want else f"CARD_TITLE:{side.get('title')}"
    brief = read_json(Path(runtime) / "briefs" / f"{ep}_PRODUCTION_BRIEF.json")
    drawn = str(brief.get("title") or "")
    if not drawn:
        return ""
    if drawn != want:
        return f"BRIEF_TITLE:{drawn}"
    try:
        _engine_tools(engine)
        import make_endcard  # noqa: PLC0415
        import text_glyphs  # noqa: PLC0415
        font = make_endcard.resolve_font(str(job.get("language") or "zh"))
        return "" if font and text_glyphs.covers(font, drawn) else "TITLE_GLYPHS_MISSING"
    except (Exception, SystemExit):  # noqa: BLE001
        return ""


def _probe(path: Path, stream: bool = False) -> tuple[int, int, float]:
    """(width, height, seconds): the container duration, or the video stream's with ``stream``."""
    import nalu_media_tools as media  # noqa: PLC0415
    out = subprocess.run([media.require_ffprobe(), "-v", "error", "-select_streams", "v:0", "-show_entries",
                          "stream=width,height,duration:format=duration", "-of", "json", str(path)],
                         capture_output=True, text=True, timeout=60).stdout
    data = json.loads(out or "{}")
    st = (data.get("streams") or [{}])[0]
    seconds = float((st.get("duration") if stream else None) or (data.get("format") or {}).get("duration") or 0)
    return int(st.get("width") or 0), int(st.get("height") or 0), seconds


def _looks_like_card(ffmpeg: str, cut: Path, at: float, width: int, height: int) -> bool:
    """The studio card is a flat near-black frame: its four corners read as BACKGROUND (14,12,10)."""
    try:
        raw = subprocess.run([ffmpeg, "-v", "error", "-ss", f"{at:.3f}", "-i", str(cut), "-frames:v", "1",
                              "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True, timeout=60).stdout
    except (OSError, subprocess.SubprocessError):
        return False
    if len(raw) < width * height * 3:
        return False
    corners = [(8, 8), (width - 9, 8), (8, height - 9), (width - 9, height - 9)]
    for x, y in corners:
        i = (y * width + x) * 3
        if max(abs(raw[i] - 14), abs(raw[i + 1] - 12), abs(raw[i + 2] - 10)) > 24:
            return False
    return True


def _card_start(ffmpeg: str, cut: Path, video_seconds: float, fps: float = 24.0) -> float:
    """The first frame of the trailing flat card (scanned 1/fps-wise around video end - 3 s); end - 3 s if unsure."""
    t0 = max(0.0, video_seconds - CARD_SECONDS - 0.35)
    try:
        raw = subprocess.run([ffmpeg, "-v", "error", "-ss", f"{t0:.3f}", "-i", str(cut), "-t", "0.7",
                              "-vf", f"fps={fps},crop=8:8:8:8,scale=1:1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                             capture_output=True, timeout=120).stdout
    except (OSError, subprocess.SubprocessError):
        return video_seconds - CARD_SECONDS
    flat = [max(abs(raw[i] - 14), abs(raw[i + 1] - 12), abs(raw[i + 2] - 10)) <= 24 for i in range(0, len(raw) - 2, 3)]
    for k in range(len(flat)):
        if all(flat[k:]):
            return round(t0 + k / fps, 3)
    return video_seconds - CARD_SECONDS


def repair_titles(cp: Any, job: dict[str, Any], ep: str, cut: Path, reason: str) -> dict[str, Any]:
    """Redraw the opening title and the end card of a finished cut with the display title and a glyph-checked font
    (system code, free, no model).  The picture is re-encoded only under the two overlays; audio is copied and the
    duration is unchanged.  The original cut is kept as ``<assembly>/<EP>_title_repair/<cut stem>.pre_title_repair.mp4``.  Never raises."""
    engine, runtime = cp.roots()
    asm = _assembly(engine, ep)
    title = str(job.get("display_title") or job.get("title") or "")
    prev = read_json(asm / REPAIR_FILE.format(ep=ep))
    attempts = (int(prev.get("attempts") or 1) + 1 if prev.get("status") == "FAILED"
                and prev.get("display_title") == title else 1)
    rec: dict[str, Any] = {"schema": "nalu.roan_title_repair.v1", "episode": ep, "job_id": job.get("job_id"),
                           "display_title": title, "reason": reason, "cut": str(cut), "at": now_iso(),
                           "warnings": [], "attempts": attempts}
    try:
        _engine_tools(engine)
        import make_endcard  # noqa: PLC0415
        import nalu_media_tools as media  # noqa: PLC0415
        import nalu_opening_title as opening  # noqa: PLC0415
        ffmpeg = media.require_ffmpeg()
        language = str(job.get("language") or "zh")
        width, height, dur = _probe(cut)
        rec.update(sha256_before=_sha(cut), seconds=dur)
        work = asm / f"{ep}_title_repair"
        work.mkdir(parents=True, exist_ok=True)
        brief = opening.load_brief(Path(runtime), ep)
        _series, episode_line = opening.title_lines(brief, ep, language)
        inputs: list[str] = ["-i", str(cut)]
        graph: list[str] = []
        last = "0:v"
        # opening title: the pre-title subtitled picture's first seconds with the new title over them
        pre = asm / f"{ep}_picture_native_subbed.mp4"
        if pre.is_file() and abs(_probe(pre)[2] - (dur - CARD_SECONDS)) <= 0.5:
            head = work / "pre_title_head.mp4"
            subprocess.run([ffmpeg, "-v", "error", "-y", "-i", str(pre), "-t", f"{opening.TITLE_SECONDS + 0.5:.2f}",
                            "-c:v", "libx264", "-preset", "medium", "-crf", "16", "-pix_fmt", "yuv420p", "-an",
                            str(head)], check=True, capture_output=True, timeout=600)
            info = opening.apply_opening_title(runtime_root=Path(runtime), episode=ep, language=language,
                                               source=head, out=work / "titled_head.mp4")
            rec["opening_title"] = {k: info.get(k) for k in ("status", "reason", "series_title", "font",
                                                              "glyph_warnings")}
            rec["warnings"] += info.get("glyph_warnings") or []
            if info.get("status") == "APPLIED":
                inputs += ["-i", str(work / "titled_head.mp4")]
                graph.append(f"[0:v][1:v]overlay=0:0:eof_action=pass:"
                             f"enable='lte(t,{opening.TITLE_SECONDS:.2f})'[t]")
                last = "t"
            elif info.get("status") == "SKIPPED":  # title undrawable: the untitled picture, never tofu
                inputs += ["-i", str(head)]
                graph.append(f"[0:v][1:v]overlay=0:0:eof_action=pass:"
                             f"enable='lte(t,{opening.TITLE_SECONDS:.2f})'[t]")
                last = "t"
        else:
            rec["warnings"].append(f"OPENING_TITLE_NOT_REDRAWN:PRE_TITLE_PICTURE_MISSING:{pre.name}")
        # end card: the last 3 s, when they are the flat studio card
        start = max(0.0, dur - CARD_SECONDS)
        if _looks_like_card(ffmpeg, cut, start + 1.5, width, height):
            start = _card_start(ffmpeg, cut, _probe(cut, stream=True)[2])
            png = work / "endcard.png"
            report: dict[str, Any] = {}
            make_endcard.render_png(title, episode_line, language, make_endcard.resolve_font(language), png,
                                    aspect="16:9" if width > height else "9:16", report=report,
                                    size=(width, height), tagline=make_endcard.brief_line(brief))
            png.with_suffix(".json").write_text(json.dumps({**report, "title": title}, ensure_ascii=False, indent=2),
                                                encoding="utf-8")
            rec["endcard"] = {"lines": report.get("lines"), "start": round(start, 3)}
            rec["warnings"] += report.get("warnings") or []
            idx = len(inputs) // 2
            inputs += ["-loop", "1", "-i", str(png)]
            graph.append(f"[{idx}:v]scale={width}:{height}[card];[{last}][card]overlay=0:0:shortest=1:"
                         f"enable='gte(t,{start - 0.005:.3f})'[c]")
            last = "c"
        else:
            rec["warnings"].append("END_CARD_NOT_REDRAWN:LAST_SECONDS_ARE_NOT_THE_STUDIO_CARD")
        if last == "0:v":
            rec["status"] = "FAILED"
            rec["error"] = "NOTHING_TO_REDRAW"
            return rec
        out = work / f"{ep}_title_repaired.mp4"
        graph[-1] = graph[-1].rsplit("[", 1)[0] + ",format=yuv420p[v]"
        subprocess.run([ffmpeg, "-v", "error", "-y", *inputs, "-filter_complex", ";".join(graph), "-map", "[v]",
                        "-map", "0:a?", "-t", f"{dur:.3f}", "-c:v", "libx264", "-preset", "medium", "-crf", "18",
                        "-pix_fmt", "yuv420p", "-r", "24", "-c:a", "copy", "-movflags", "+faststart", str(out)],
                       check=True, capture_output=True, timeout=1800)
        new_dur = _probe(out)[2]
        if abs(new_dur - dur) > 0.15:
            rec.update(status="FAILED", error=f"DURATION_CHANGED:{dur:.2f}->{new_dur:.2f}")
            return rec
        backup = work / f"{cut.stem}.pre_title_repair.mp4"
        if not backup.exists():
            shutil.copy2(cut, backup)
        shutil.copy2(out, cut)
        rec.update(status="APPLIED", sha256_after=_sha(cut), backup=str(backup))
        return rec
    except (Exception, SystemExit) as exc:  # noqa: BLE001 -- the cut is delivered as it is
        rec.update(status="FAILED", error=f"{type(exc).__name__}:{str(exc)[:300]}")
        return rec
    finally:
        try:
            write_json(asm / REPAIR_FILE.format(ep=ep), rec)
        except OSError:
            pass


def repair_titles_venv(cp: Any, job: dict[str, Any], ep: str, cut: Path, reason: str) -> dict[str, Any]:
    """repair_titles in the engine venv (the system tick runs under the host python3, which may lack Pillow)."""
    engine, runtime = cp.roots()
    env = {**os.environ, "NALU_ENGINE_ROOT": str(engine), "NALU_RUNTIME_ROOT": str(runtime)}
    rc, tail = _run([_python(engine), str(Path(__file__).resolve()), "repair-titles", "--episode", ep,
                     "--cut", str(cut), "--reason", reason], engine, env, timeout=1800)
    rec = read_json(_assembly(engine, ep) / REPAIR_FILE.format(ep=ep))
    if rc != 0 and rec.get("status") != "APPLIED":
        rec = {**rec, "status": "FAILED", "error": rec.get("error") or f"REPAIR_PROCESS_RC_{rc}:{tail[-200:]}"}
    return rec


def render_ads_venv(cp: Any, job: dict[str, Any], ep: str, cut: Path) -> dict[str, Any]:
    """roan_ad.render in the engine venv (the system tick's host python3 may lack Pillow): the record it wrote for
    this very cut (``<assembly>/<EP>_roan_ad/<EP>_ROAN_AD.json``), else FAILED.  Never raises."""
    engine, runtime = cp.roots()
    try:
        import roan_ad  # noqa: PLC0415
        done = roan_ad.cached(cp, job, ep, cut)
        if done is not None:  # rendered (or given up on) for this very cut: no process, no re-render
            return done
    except Exception:  # noqa: BLE001
        pass
    env = {**os.environ, "NALU_ENGINE_ROOT": str(engine), "NALU_RUNTIME_ROOT": str(runtime)}
    rc, tail = _run([_python(engine), str(Path(__file__).resolve()), "render-ads", "--episode", ep, "--cut", str(cut)],
                    engine, env, timeout=3600)
    rec = read_json(_assembly(engine, ep) / f"{ep}_roan_ad" / f"{ep}_ROAN_AD.json")
    try:
        mine = bool(rec) and rec.get("source_sha256") == _sha(cut)
    except OSError:
        mine = False
    if not mine:
        return {"status": "FAILED", "error": f"AD_PROCESS_RC_{rc}:{tail[-200:]}"}
    return rec


def _cli(argv: list[str] | None = None) -> int:
    import argparse  # noqa: PLC0415
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    rt = sub.add_parser("repair-titles")
    rt.add_argument("--episode", required=True)
    rt.add_argument("--cut", required=True)
    rt.add_argument("--reason", default="")
    ra = sub.add_parser("render-ads")
    ra.add_argument("--episode", required=True)
    ra.add_argument("--cut", required=True)
    a = ap.parse_args(argv)
    engine = Path(os.environ.get("NALU_ENGINE_ROOT") or Path(__file__).resolve().parents[3])
    runtime = Path(os.environ["NALU_RUNTIME_ROOT"])
    job = active(runtime)
    if not job or not EP_RE.fullmatch(a.episode):
        print(json.dumps({"status": "FAILED", "error": "NO_ACTIVE_JOB_OR_BAD_EPISODE"}))
        return 2
    ensure_display_title(runtime, job)
    cp = type("CP", (), {"roots": staticmethod(lambda: (engine, runtime))})()
    if a.cmd == "render-ads":
        import roan_ad  # noqa: PLC0415
        rec = roan_ad.render(cp, job, a.episode, Path(a.cut))
        keys = ("status", "error", "out", "out_sha256", "seconds", "drama_seconds", "ad_seconds", "placements",
                "warnings", "cached")
        print(json.dumps({k: rec.get(k) for k in keys if k in rec}, ensure_ascii=False))
        return 0 if rec.get("status") in ("APPLIED", "SKIPPED") else 1
    rec = repair_titles(cp, job, a.episode, Path(a.cut), a.reason)
    print(json.dumps({k: rec.get(k) for k in ("status", "error", "sha256_after")}, ensure_ascii=False))
    return 0 if rec.get("status") == "APPLIED" else 1


# ------------------------------------------------------------------------------------------------ delivery
def _duration(path: Path) -> float | None:
    probe = shutil.which("ffprobe")
    if not probe:
        return None
    try:
        out = subprocess.run([probe, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                             capture_output=True, text=True, timeout=60).stdout.strip().splitlines()
        return round(float(out[-1]), 2)
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        return None


def _sha(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def finished_cut(cp: Any, ep: str) -> tuple[Path | None, bool]:
    """(cut, held) of a finished episode: the deliverable, else (RELEASE_HELD) the newest assembly cut."""
    engine, runtime = cp.roots()
    for p in (runtime / "deliverables" / ep / f"{ep}_final_9x16.mp4",
              runtime / "runtime" / "deliverables" / ep / f"{ep}_final_9x16.mp4"):
        if p.is_file():
            return p, False
    try:
        held = cp.release_hold(ep)
    except Exception:  # noqa: BLE001
        held = ""
    if not held:
        return None, False
    work = Path(os.environ.get("NALU_WORK_ROOT") or engine / "workflow" / "nalu") / ep / "assembly"
    cands = [p for p in (work / f"{ep}_final_candidate_9x16.mp4", work / f"{ep}_picture_native_subbed_endcard_bgm.mp4")
             if p.is_file()]
    cands.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return (cands[0], True) if cands else (None, False)


def _expired(stamp: Any, now: float) -> bool:
    try:
        return datetime.fromisoformat(str(stamp).replace("Z", "+00:00")).timestamp() < now + 1800
    except ValueError:
        return False


def wants_ads(job: dict[str, Any], ep: str, prev: dict[str, Any]) -> bool:
    """SD-AD-3: the order's ad lists this episode, and the episode was not already delivered without ads (an
    episode uploaded before ad rendering keeps its delivered shape; a re-delivery never adds ads to it)."""
    if not isinstance(job.get("ad"), dict) or os.environ.get("NALU_ROAN_AD", "1") == "0":
        return False
    segs = job["ad"].get("segments_by_episode")
    if not isinstance(segs, dict) or not isinstance(segs.get(ep), dict):
        return False
    return not prev.get("url") or "ad_seconds" in prev


def deliver_tick(cp: Any, *, uploader: Callable | None = None, now: float | None = None,
                 repairer: Callable | bool | None = None, title_fixer: Callable | None = None,
                 ad_renderer: Callable | None = None) -> dict[str, Any] | None:
    """Upload at most one finished, not yet (validly) uploaded episode of the active job.  Never raises.

    SD-AD-3: an episode the order's ``ad`` lists is delivered with its ad segments spliced in (roan_ad.py, after the
    title repair); the row then carries ``drama_seconds`` (the story incl. title / end cards: what is billed) and
    ``ad_seconds``.  A failed ad render records the warning and delivers the cut as it is (ad_seconds 0)."""
    try:
        engine, runtime = cp.roots()
        job = active(runtime)
        if not job:
            return None
        now = time.time() if now is None else now
        ensure_display_title(runtime, job)
        deliveries = job.setdefault("deliveries", {})
        received = set(job.get("received") or [])
        if (job.get("voice") or {}).get("mode") == "host" and not job.get("voice_cleanup") and \
                {ep_id(n) for n in range(1, int(job["episodes"]) + 1)} <= received:
            voice_cleanup(runtime, job, "job completed (every episode received)")
            return None
        for sess in sorted((runtime / "claude_code").glob("*/session.json"), key=lambda p: ep_number(p.parent.name)):
            ep = sess.parent.name
            if not EP_RE.fullmatch(ep) or ep_number(ep) > int(job["episodes"]):
                continue
            if ep in (job.get("hold_delivery") or []):  # the owner watches this cut first; a maintainer lifts it
                continue
            s = read_json(sess)
            if cp.alive(s.get("pid")):
                continue
            state = (cp.parse_log(Path(s.get("log") or "")).get("nalu_status") or {}).get("state")
            if state != "FINAL_CUT_READY":
                continue
            cut, held = finished_cut(cp, ep)
            if cut is None:
                continue
            why = (repairer or title_repair_needed)(engine, runtime, job, ep) if repairer is not False else ""
            if why:  # SD-BUG-1: redraw a wrong / tofu title before (re-)delivery; the new sha uploads as a new version
                fixed = (title_fixer or repair_titles_venv)(cp, job, ep, cut, why)
                note(runtime, f"ROAN {ep} 片头/片尾剧名重画（{why}）：{fixed.get('status')}"
                              f"{'，' + str(fixed.get('error')) if fixed.get('error') else ''}")
            prev = deliveries.get(ep) or {}
            red = redelivery_open(job)
            if job.get("status") != "ACTIVE" and red.get("episode") != ep:  # a finished job delivers only its remake
                continue
            drama = cut
            ad_fields: dict[str, Any] = {}
            if wants_ads(job, ep, prev):
                adr = (ad_renderer or render_ads_venv)(cp, job, ep, cut)
                out = Path(str(adr.get("out") or ""))
                if adr.get("status") == "APPLIED" and out.is_file():
                    cut = out
                    ad_fields = {"ad_seconds": float(adr.get("ad_seconds") or 0), "ad": {
                        "placements": adr.get("placements"), "warnings": (adr.get("warnings") or [])[:6]}}
                    for k in ("mid", "end"):  # AD-STATS-1: each placement's spliced length (ad_mid / ad_end_seconds)
                        s = (adr.get(k) or {}).get("seconds") if isinstance(adr.get(k), dict) else None
                        if isinstance(s, (int, float)) and not isinstance(s, bool) and s > 0:
                            ad_fields[f"ad_{k}_seconds"] = round(float(s), 2)
                    voice = {k: {f: (adr.get(k) or {}).get("voice", {}).get(f) for f in ("status", "reason", "seconds")}
                             for k in ("mid", "end") if (adr.get(k) or {}).get("voice")}
                    if voice:  # SD-AD-4: per placement VOICE_OVER / STATIC_FALLBACK (+ ad_line_too_long)
                        ad_fields["ad"]["voice"] = voice
                        ad_fields["ad"]["credits"] = adr.get("ad_credits")
                        if any(v.get("reason") == "ad_line_too_long" for v in voice.values()):
                            ad_fields["ad"]["ad_line_too_long"] = sorted(
                                k for k, v in voice.items() if v.get("reason") == "ad_line_too_long")
                else:
                    ad_fields = {"ad_seconds": 0.0, "ad": {"error": str(adr.get("error") or "AD_RENDER_FAILED")[:200]}}
                    if not adr.get("cached") and prev.get("ad", {}).get("error") != ad_fields["ad"]["error"]:
                        note(runtime, f"ROAN {ep} 广告段合成失败，按无广告交付：{ad_fields['ad']['error'][:120]}")
            size = cut.stat().st_size
            if size > MAX_CUT_BYTES:
                deliveries[ep] = {"error": f"TOO_LARGE:{size}"}
                continue
            sha = _sha(cut)
            if prev.get("sha256") == sha and prev.get("url") and (ep in received or not _expired(prev.get("expires_at"), now)):
                continue
            up = (uploader or _upload)(cp, cut, f"{job['job_id']}_{ep}_{sha[:10]}.mp4")
            row = {"file": cut.name, "held": held, "sha256": sha, "bytes": size, "seconds": _duration(cut),
                   "uploaded_at": now_iso(), "attempt": int(prev.get("attempt") or 0) + 1}
            if ad_fields:
                total = row["seconds"]
                drama_s = _duration(drama) if drama != cut else total
                row.update(ad_fields, drama_seconds=drama_s)
                if ad_fields["ad_seconds"] and isinstance(total, (int, float)) and isinstance(drama_s, (int, float)):
                    row["ad_seconds"] = round(max(0.0, total - drama_s), 2)
            if not prev.get("url"):
                # MEASURED_FIELDS_SURVIVE_UPLOAD_V1 (声音的钥匙 E01, 2027-01-02): a maintainer writes the measured fields
                # (lead_face_score, lead_face_score_detail) into deliveries.<EP> while the cut is held; the first
                # upload used to replace that row and drop them
                row.update({k: v for k, v in prev.items() if k.startswith("lead_face_score") and k not in row})
            if red.get("episode") == ep:  # REDELIVERY_SCOPE_V1: the remake's version and measured fields (lead_face_score)
                extras = red.get("extras") if isinstance(red.get("extras"), dict) else {}
                row.update({k: v for k, v in extras.items() if k not in row}, version=red.get("version"))
            if up.get("url"):
                row.update(url=up["url"], expires_at=up.get("expires_at"))
                if red.get("episode") == ep:
                    red.update(status="DELIVERED", delivered_at=now_iso(), sha256=sha)
            else:
                row["error"] = str(up.get("error") or "UPLOAD_FAILED")[:200]
            deliveries[ep] = row
            write_json(job_path(runtime), job)
            if row.get("url"):
                ads = f"，含广告 {row['ad_seconds']} 秒" if row.get("ad_seconds") else ""
                note(runtime, f"ROAN 交付 {ep}：{cut.name}（{row['seconds']} 秒{ads}{'，HELD 版' if held else ''}）已上传，等服务端转存")
            return {"episode": ep, **{k: row.get(k) for k in ("seconds", "held", "error")}}
        return None
    except Exception as exc:  # noqa: BLE001 -- delivery never breaks the tick
        return {"error": f"{type(exc).__name__}: {str(exc)[:200]}"}


def _upload(cp: Any, path: Path, name: str) -> dict[str, Any]:
    import fleet_sync  # noqa: PLC0415
    engine, runtime = cp.roots()
    key = fleet_sync.hopsapi_key(engine, runtime) or str(os.environ.get("HOPSAPI_API_KEY") or "").strip()
    if not key:
        return {"error": "NO_HOPSAPI_KEY"}
    tools = engine / "tools"
    if str(tools) not in sys.path:
        sys.path.insert(0, str(tools))
    try:
        import hopsapi_video_client as hv  # noqa: PLC0415
    except Exception as exc:  # noqa: BLE001
        return {"error": f"UPLOAD_CLIENT_UNAVAILABLE:{type(exc).__name__}"}
    old = os.environ.get(hv.API_KEY_ENV)
    os.environ[hv.API_KEY_ENV] = key
    try:
        up = hv.upload_bytes(path.read_bytes(), file_name=name, upload_path=UPLOAD_PATH, mime="video/mp4")
        return {"url": up.get("url"), "expires_at": up.get("expires_at")}
    except (Exception, SystemExit) as exc:  # noqa: BLE001
        return {"error": f"UPLOAD_FAILED:{str(exc)[:160]}".replace(key, "***")}
    finally:
        if old is None:
            os.environ.pop(hv.API_KEY_ENV, None)
        else:
            os.environ[hv.API_KEY_ENV] = old


def received(runtime: Path, episode: str) -> bool:
    """The active job's customer already has this episode.  It is finished whatever its last Codex turn said: an
    episode a maintainer completed by running the stages himself still ends in BLOCKED there (Everyday finds E02,
    2026-12-17), and waking that thread again would work on a cut that has been delivered."""
    return bool(episode) and episode in (active(runtime).get("received") or [])


def next_episode_gate(runtime: Path, episode: str) -> str:
    """'' when the tick may start the episode after ``episode``; else the reason it waits (ROAN job only).  A finished
    job (STOPPED, its redelivery closed) never opens a next episode: on 0216 (job_da7519b5 E01 v2, 2026-12-25) the
    tick started an "E02" of a one-episode order the minute the remake was uploaded."""
    job = load_job(runtime)
    if not job:
        return ""
    if not active(runtime):
        return f"ROAN_JOB_{str(job.get('status') or 'NOT_ACTIVE').upper()}"
    nxt = ep_number(episode) + 1
    if nxt > int(job.get("episodes") or 0):
        return "ROAN_JOB_ALL_EPISODES_PRODUCED"
    if nxt > int(job.get("released_through") or 0):
        return f"ROAN_WAITING_RELEASE:{ep_id(nxt)}"
    return ""


def report(runtime: Path) -> dict[str, Any] | None:
    """The fleet report's ``roan`` field (no secrets; HopsAPI file URLs are short-lived)."""
    job = load_job(runtime)
    if not job:
        return None
    out = {k: job.get(k) for k in ("job_id", "brief_id", "account", "status", "episodes", "released_through",
                                   "received", "deliveries", "started_at", "e01_start", "parked_series", "video")}
    if isinstance(job.get("redelivery"), dict):  # REDELIVERY_SCOPE_V1
        out["redelivery"] = {k: job["redelivery"].get(k) for k in ("episode", "version", "status", "delivered_at")}
    if isinstance(job.get("voice"), dict):  # VOICE-CONSENT-1: mode / state only (never the sample or its URL)
        out["voice"] = {"mode": job["voice"].get("mode"), "status": job["voice"].get("status"),
                        "cleaned_at": (job.get("voice_cleanup") or {}).get("at")}
    return out


if __name__ == "__main__":
    sys.exit(_cli())
