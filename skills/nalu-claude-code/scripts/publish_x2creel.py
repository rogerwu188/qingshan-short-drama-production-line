#!/usr/bin/env python3
"""Distribute finished NALU episodes to X2C (x2creel.ai) through its open API.

Workflow (https://www.x2creel.ai/api-docs, 分发 API):
  distribution/categories -> distribution/upload-url -> HTTP PUT the files -> distribution/publish
  (first episode creates the project) / distribution/add-episodes (every later episode) ->
  distribution/query.  Developer-JWT publishing (3.5) is not used.

  publish_x2creel.py categories [--lang zh|en]      (zh / en = the series' language)
  publish_x2creel.py publish --episode E01 --title <剧名> --description <简介> --category <X2C 列表里的 name（显示名）或 id> --lang <剧集语言 zh|en>
                             [--video <mp4>] [--cover <jpg/png>]
  publish_x2creel.py status
  publish_x2creel.py forget --episode E02     (drop one episode's local record, backed up, so it can be re-sent)

State lives in $NALU_RUNTIME_ROOT/distribution/x2creel.json: the project id, the category, and every
episode already sent (with the video SHA-256), so a re-run never publishes or appends an episode
twice (the key is the video SHA-256; to re-send the same cut, ``forget`` the episode first).

Pending-review guard: X2C numbers an appended episode as (approved episodes + 1), so appending while an
earlier episode is still ``pending_review`` silently gives the new one the SAME number and replaces it.
``publish`` therefore queries the project first and returns DEFERRED_PENDING_REVIEW (exit 0, nothing
sent) while ``pending_videos`` is non-empty; the caller retries on a later heartbeat.  A number already
held by another local episode is reported as EPISODE_NUMBER_COLLISION.  The first ``publish`` creates the project; every later episode is appended to it.  The default
video is the tail-ad version $NALU_RUNTIME_ROOT/deliverables/<EP>/<EP>_final_9x16_AD.mp4 when S7 produced
one (and it is not older than the final), else <EP>_final_9x16.mp4; the result and the state record which
file was sent (``published_variant`` AD|FINAL).  The default cover is the series poster
($NALU_RUNTIME_ROOT/series/cover/cover.jpg, tools/series_poster.py), else a frame taken from it with ffmpeg.

Matrix mode (DEFAULT since 2026-11-06; a series already sent through the old open-api keeps it until it ends) every
command is handled by publish_x2c_matrix.py (X2C "StoryClaw 设备矩阵 API"; see that file); X2C_API_MODE=open
keeps this legacy open-api flow, and so does a single-machine deployment (``qingshan.json`` ``deployment.mode:
single``, deployment_mode.py), where the matrix-only ``list`` / ``close`` / ``creative-context`` return SKIPPED.

The API key is read from $X2C_API_KEY, else $NALU_RUNTIME_ROOT/credentials/x2c_api_key (mode 600).
It is never printed.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

API = os.environ.get("X2C_API_URL", "https://ukbyfmmerxhlghlhbxtz.supabase.co/functions/v1/open-api")
UA = "nalu-short-drama-workflow/1.0"


def runtime() -> Path:
    return Path(os.environ.get("NALU_RUNTIME_ROOT") or "~/nalu_runtime").expanduser()


def state_path() -> Path:
    return runtime() / "distribution" / "x2creel.json"


def load_state() -> dict[str, Any]:
    try:
        return json.loads(state_path().read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"schema": "nalu.x2creel_distribution.v1", "project_id": None, "episodes": {}}


def save_state(state: dict[str, Any]) -> None:
    path = state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def api_key() -> str:
    key = os.environ.get("X2C_API_KEY", "").strip()
    if not key:
        f = runtime() / "credentials" / "x2c_api_key"
        key = f.read_text(encoding="utf-8").strip() if f.is_file() else ""
    if not key:
        raise SystemExit(json.dumps({"status": "BLOCKED", "reason": "X2C_API_KEY_MISSING",
                                     "hint": "write the key to $NALU_RUNTIME_ROOT/credentials/x2c_api_key (chmod 600)"}))
    return key


def call(action: str, **payload: Any) -> dict[str, Any]:
    body = json.dumps({"action": action, **payload}, ensure_ascii=False).encode("utf-8")
    for attempt in range(5):
        req = urllib.request.Request(API, data=body, method="POST", headers={
            "X-API-Key": api_key(), "Content-Type": "application/json", "User-Agent": UA})
        try:
            with urllib.request.urlopen(req, timeout=120) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            text = exc.read().decode("utf-8", "replace")[:500]
            if exc.code == 429 or exc.code >= 500:
                time.sleep(15 * (attempt + 1))
                continue
            raise SystemExit(json.dumps({"status": "ERROR", "action": action, "http": exc.code, "body": text},
                                        ensure_ascii=False))
        except urllib.error.URLError:
            time.sleep(15 * (attempt + 1))
            continue
        if not data.get("success"):
            raise SystemExit(json.dumps({"status": "ERROR", "action": action, "response": data}, ensure_ascii=False))
        return data
    raise SystemExit(json.dumps({"status": "ERROR", "action": action, "reason": "RETRIES_EXHAUSTED"}))


def put_file(upload: dict[str, Any], path: Path) -> None:
    headers = {k: v for k, v in (upload.get("upload_headers") or {}).items() if k.lower() != "host"}
    for attempt in range(4):
        req = urllib.request.Request(upload["upload_url"], data=path.read_bytes(),
                                     method=upload.get("upload_method") or "PUT", headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=900) as resp:
                if 200 <= resp.status < 300:
                    return
        except (urllib.error.HTTPError, urllib.error.URLError):
            time.sleep(20 * (attempt + 1))
    raise SystemExit(json.dumps({"status": "ERROR", "reason": "UPLOAD_FAILED", "file": path.name}))


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def cover_from_video(video: Path) -> Path:
    out = Path(tempfile.mkdtemp()) / "cover.jpg"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", "1.5", "-i", str(video), "-frames:v", "1", "-q:v", "2",
                    str(out)], check=True)
    return out


def series_poster_cover(title: str | None = None) -> Path | None:
    """$NALU_RUNTIME_ROOT/series/cover/cover.jpg (tools/series_poster.py) when it exists and was typeset
    for this series' title; None otherwise."""
    cover = runtime() / "series" / "cover" / "cover.jpg"
    if not cover.is_file() or not 0 < cover.stat().st_size <= 5 * 1024 * 1024:
        return None
    try:
        meta = json.loads((cover.parent / "cover.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if title and str(meta.get("title") or "").strip()[:100] != str(title).strip()[:100]:
        return None
    return cover


def pick_cover(explicit: str, video: Path, title: str | None = None) -> tuple[Path, str]:
    """(cover, source): --cover, else the series poster, else a frame 1.5 s into the video."""
    if explicit:
        return Path(explicit).expanduser(), "EXPLICIT"
    poster = series_poster_cover(title)
    if poster is not None:
        return poster, "SERIES_POSTER"
    return cover_from_video(video), "FRAME_GRAB"


def mime(path: Path) -> str:
    return {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp",
            ".mp4": "video/mp4", ".mov": "video/quicktime", ".webm": "video/webm"}.get(path.suffix.lower(),
                                                                                     "application/octet-stream")


def _lang_code(value: str) -> str:
    """X2C groups categories by target_language ("zh" / "en"); accept zh-CN / en-US style values."""
    return str(value or "zh").strip().lower().split("-")[0] or "zh"


def resolve_category(category: str, lang: str = "zh") -> str:
    """Exact match against X2C's own category list for the series' language — never a guess.

    The category decides where X2C files the series, so an unmatched value is an error that lists
    what X2C offers; there is no fallback category.  ``lang`` is the series' language: the chosen
    category must carry the same ``target_language`` (an English series cannot be filed under a
    Chinese category).  Only the display ``name`` or the ``id`` identify a category — X2C's English
    list has ``name_key`` values that do not belong to their rows (2026-10-20), so name_key is not
    trusted.  Pick the value from ``categories --lang <series language>`` first."""
    lang = _lang_code(lang)
    cats = call("distribution/categories", lang=lang).get("categories") or []
    wanted = category.strip()
    for c in cats:
        if wanted and wanted in (c.get("id"), c.get("name")):
            target = c.get("target_language")
            if target and _lang_code(target) != lang:
                raise SystemExit(json.dumps({"status": "ERROR", "reason": f"CATEGORY_LANGUAGE_MISMATCH:{category}",
                                             "series_lang": lang, "category_target_language": target},
                                            ensure_ascii=False))
            return c["id"]
    raise SystemExit(json.dumps({"status": "ERROR", "reason": f"CATEGORY_NOT_IN_X2C_LIST:{category}",
                                 "lang": lang,
                                 "available": [{"name": c.get("name"), "target_language": c.get("target_language")}
                                               for c in cats]},
                                ensure_ascii=False))


def episode_aspect(episode: str) -> str:
    """The episode's frame aspect from its lock (``preproduction/<EP>/video_model.json`` ``aspect_ratio``,
    owner 2026-12-02); '9:16' when absent or unreadable.  The file names stay ``_final_9x16`` (path contract)."""
    try:
        lock = json.loads((runtime() / "preproduction" / episode / "video_model.json").read_text(encoding="utf-8"))
        value = str(lock.get("aspect_ratio") or "9:16").strip().lower().replace("x", ":")
        return "16:9" if value == "16:9" else "9:16"
    except Exception:  # noqa: BLE001
        return "9:16"


def aspect_fields(episode: str) -> dict[str, str]:
    """{'aspect_ratio': '16:9'} for a landscape episode; {} for portrait (its records keep their historical keys)."""
    aspect = episode_aspect(episode)
    return {} if aspect == "9:16" else {"aspect_ratio": aspect}


def default_video(episode: str) -> tuple[Path, str]:
    """(video, variant): the S7 tail-ad version <EP>_final_9x16_AD.mp4 when present and not older than
    the final (an AD left over from an earlier cut is never sent), else <EP>_final_9x16.mp4."""
    folder = runtime() / "deliverables" / episode
    final = folder / f"{episode}_final_9x16.mp4"
    ad = folder / f"{episode}_final_9x16_AD.mp4"
    if ad.is_file() and (not final.is_file() or ad.stat().st_mtime >= final.stat().st_mtime):
        return ad, "AD"
    return final, "FINAL"


def with_music_credits(description: str, episode: str, limit: int = 2000) -> str:
    """The description plus the attribution line of the episode's library music (deliverables/<EP>/
    <EP>_MUSIC_CREDITS.json, bgm_library.py) when a licence asks for one.  The synopsis gives way at the length
    limit, never the credit; without credits the description is unchanged."""
    description = str(description or "").strip()
    try:
        record = json.loads((runtime() / "deliverables" / episode / f"{episode}_MUSIC_CREDITS.json")
                            .read_text(encoding="utf-8"))
        line = str(record.get("short_line") or "").strip()
    except (OSError, ValueError, AttributeError):
        line = ""
    if not line or line in description:
        return description[:limit]
    line = line[:limit // 2]
    return f"{description[:limit - len(line) - 2].rstrip()}\n\n{line}".strip()


def cmd_publish(a: argparse.Namespace) -> dict[str, Any]:
    state = load_state()
    if a.video:
        video, variant = Path(a.video).expanduser(), "EXPLICIT"
    else:
        video, variant = default_video(a.episode)
    if not video.is_file():
        return {"status": "BLOCKED", "reason": f"FINAL_CUT_MISSING:{video}"}
    digest = sha256(video)
    done = state["episodes"].get(a.episode)
    known = {digest}
    if variant == "AD":  # sent before its tail-ad version existed: still the same episode
        final = video.with_name(f"{a.episode}_final_9x16.mp4")
        if final.is_file():
            known.add(sha256(final))
    if done and done.get("video_sha256") in known:
        return {"status": "ALREADY_PUBLISHED", "episode": a.episode, "project_id": state["project_id"],
                "episode_number": done.get("episode_number"),
                "published_video": done.get("published_video"), "published_variant": done.get("published_variant")}

    if not state.get("project_id") and not (a.title and a.description and a.category):
        return {"status": "BLOCKED", "reason": "FIRST_PUBLISH_NEEDS_TITLE_DESCRIPTION_CATEGORY"}
    files = [{"file_type": "video", "file_name": f"{a.episode}.mp4", "content_type": mime(video)}]
    cover = None
    if not state.get("project_id"):
        cover, _source = pick_cover(a.cover, video, a.title)
        files.insert(0, {"file_type": "cover", "file_name": f"cover{cover.suffix or '.jpg'}", "content_type": mime(cover)})
    if state.get("project_id"):
        remote = call("distribution/query", project_id=state["project_id"])
        pending = remote.get("pending_videos") or []
        if pending:
            return {"status": "DEFERRED_PENDING_REVIEW", "episode": a.episode, "project_id": state["project_id"],
                    "pending_videos": pending, "approved_episodes": remote.get("total_episodes"),
                    "note": "an earlier episode is still pending review; appending now would reuse its number. "
                            "Nothing was sent; retry on a later heartbeat."}
    # resolve the category before anything is uploaded, so a wrong genre costs nothing
    cat = None if state.get("project_id") else resolve_category(a.category, getattr(a, "lang", "zh") or "zh")
    up = call("distribution/upload-url", files=files)
    urls: dict[str, str] = {}
    for row in up.get("uploads") or []:
        path = cover if row.get("file_type") == "cover" else video
        put_file(row, path)
        urls[row["file_type"]] = row["public_url"]

    now = datetime.now(timezone.utc).isoformat()
    if not state.get("project_id"):
        res = call("distribution/publish", title=a.title[:100], description=with_music_credits(a.description, a.episode), category_id=cat,
                   cover_url=urls["cover"], video_urls=[urls["video"]], enable_prediction=False)
        state.update(project_id=res["project_id"], tag_id=res.get("tag_id"), category_id=cat,
                     title=a.title[:100], created_at=now)
        number = ((res.get("episodes") or [{}])[0]).get("episode_number", 1)
        status = res.get("status")
    else:
        res = call("distribution/add-episodes", project_id=state["project_id"], video_urls=[urls["video"]])
        number = ((res.get("new_episodes") or [{}])[0]).get("episode_number")
        status = res.get("routed_to")
    clash = sorted(ep for ep, row in state["episodes"].items()
                   if ep != a.episode and number is not None and row.get("episode_number") == number)
    state["episodes"][a.episode] = {"episode_number": number, "video_sha256": digest, "video_url": urls["video"],
                                    "sent_at": now, "status": status, "published_video": str(video),
                                    "published_variant": variant, **aspect_fields(a.episode)}
    if clash:
        state["episodes"][a.episode]["collides_with"] = clash
    save_state(state)
    return {"status": "EPISODE_NUMBER_COLLISION" if clash else "PUBLISHED", "episode": a.episode,
            "project_id": state["project_id"], "episode_number": number, "x2c_status": status,
            "published_video": str(video), "published_variant": variant, **aspect_fields(a.episode),
            **({"collides_with": clash,
                "note": "X2C gave this episode a number another local episode already holds; that episode "
                        "was probably replaced. Check `status` and re-send it after this one is approved."}
               if clash else {})}


def cmd_forget(a: argparse.Namespace) -> dict[str, Any]:
    state = load_state()
    row = state["episodes"].pop(a.episode, None)
    if row is None:
        return {"status": "NOT_FOUND", "episode": a.episode}
    backup = state_path().with_name(f"x2creel.{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}.bak.json")
    backup.write_text(state_path().read_text(encoding="utf-8"), encoding="utf-8")
    save_state(state)
    return {"status": "FORGOTTEN", "episode": a.episode, "removed": row, "backup": str(backup)}


def main() -> int:
    import publish_x2c_matrix as mx  # noqa: E402  (same folder; matrix mode replaces every command)
    if mx.matrix_mode():
        return mx.main()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("categories"); c.add_argument("--lang", default="zh")
    p = sub.add_parser("publish")
    p.add_argument("--episode", required=True); p.add_argument("--title", default="")
    p.add_argument("--description", default=""); p.add_argument("--category", default="")
    p.add_argument("--video", default=""); p.add_argument("--cover", default="")
    p.add_argument("--lang", default="zh", help="the series' language (zh|en); the category must have this target_language")
    sub.add_parser("status")
    f = sub.add_parser("forget"); f.add_argument("--episode", required=True)
    # matrix-only commands: a clean no-op in open-api mode (single-machine deployments), never an argparse error
    for name in ("list", "close", "creative-context"):
        m = sub.add_parser(name); m.add_argument("--series", default=None); m.add_argument("--episode", default=None)
        m.add_argument("--dry-run", action="store_true"); m.add_argument("--force", action="store_true")
    a = ap.parse_args()
    if a.cmd in ("list", "close", "creative-context"):
        out = {"status": "SKIPPED", "reason": "X2C_OPEN_API_MODE", "command": a.cmd,
               "note": "device-matrix-only command; this deployment publishes through the X2C open-api"}
    elif a.cmd == "categories":
        out = {"status": "OK", "lang": a.lang, "categories": [{"id": x["id"], "name": x["name"], "target_language": x.get("target_language")}
                                              for x in call("distribution/categories", lang=a.lang).get("categories") or []]}
    elif a.cmd == "publish":
        out = cmd_publish(a)
    elif a.cmd == "forget":
        out = cmd_forget(a)
    else:
        state = load_state()
        numbers: dict[Any, list[str]] = {}
        for ep, row in state["episodes"].items():
            numbers.setdefault(row.get("episode_number"), []).append(ep)
        dupes = {str(n): eps for n, eps in numbers.items() if n is not None and len(eps) > 1}
        out = {"status": "NO_PROJECT_YET", "state": state} if not state.get("project_id") else {
            "status": "OK", "local": state, "local_number_collisions": dupes,
            "remote": call("distribution/query", project_id=state["project_id"])}
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if out["status"] not in ("BLOCKED", "ERROR") else 3


if __name__ == "__main__":
    sys.exit(main())
