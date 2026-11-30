#!/usr/bin/env python3
"""PRE_VIDEO_STORYBOARD_REVIEW_V1 -- one VLM read of the episode's keyframes BEFORE any paid H3 video, cheap repairs.

Line owner 2026-11-30 (1205 E18): "男女主一会儿在车里，一会在公交车里 ... 这个审核应该独立出来，在生成视频之前审一次，
不然生成出来的一定是错的，再重新生成视频不划算".  E18's S01 / S03 ("stationary passenger car", four people) were drawn
as a car, a minivan and a city-bus interior across one scene, and S03's family stood inside the bus instead of outside
the car window.  Every check that could see it ran on the finished cut, where the fix is a paid video redo.

Where it runs: S5, after the keyframes are harvested and renamed and BEFORE Q1 (``nalu_pipeline.s5_storyboard_review``,
through ``Ctx.paid_step``), once per episode.  A repaired keyframe replaces the shot's keyframe file in place (the
original is kept under ``<preproduction>/storyboard_review/originals/``), so Q1, the start-frame evidence, the scene
location stills and S6 all read the repaired picture through their usual paths.

``run`` (paid, ~10 credits at most):

1. review   ONE Gemini ``generateContent`` call (HopsAPI, the final review's key and endpoint; default
            ``gemini-3.8-flash``, ``NALU_STORYBOARD_REVIEW_MODEL``) with every keyframe in shot order, each labelled
            with its scene, planned place, cast in frame and action, plus the free text leads of
            ``location_specificity`` (an ambiguous place, an action that leaves the interior).  Per scene: what place
            the frames show, whether every frame shows the SAME place (vehicle kind / size / seat layout, interior vs
            exterior, light), and the frame that best matches the plan (the reference).  Per shot: ok, classes
            (LOCATION_MISMATCH, CAST_MISMATCH, PROP_MISMATCH, LIGHT_MISMATCH, AXIS_FLIP, STORY_CONTINUITY,
            TEXT_AMBIGUOUS), what it shows and how to fix it.  Between shots / scenes: story continuity breaks.
2. repair   each failing shot whose defect is in the picture's surroundings (place / light / prop) and whose scene has
            a passing reference frame: one gpt-image-2 Img2Img edit (image 1 = the shot, image 2 = the reference:
            "keep the people, put them in this place"), through the durable image path of the scene location stills
            (``scene_location_still.generate_one``: intent before the POST, never resent after a lost response).  At
            most ``MAX_REPAIRS`` images and never past the budget (``NALU_STORYBOARD_REVIEW_BUDGET``, default 10).
3. re-check ONE more call over the repaired frames next to their references.  A repair the re-check does not pass is
            reverted to the original (Q1 then judges the frame it would have judged anyway).

Never a gate: no key, an HTTP error, an unparsable answer, an image failure -- all are recorded and S5 goes on.  The
remaining findings (``remaining``) are read by the final review (``nalu_qa_defect_checklist.measure_storyboard_review``)
so the same problems are checked on the cut.  Record: ``<preproduction>/storyboard_review/<EP>_STORYBOARD_REVIEW.json``.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import io
import json
import os
import shutil
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))

SCHEMA = "nalu.storyboard_review.v1"
POLICY = "PRE_VIDEO_STORYBOARD_REVIEW_V1"
TOOL_ID = "storyboard_review.v1"
DIRNAME = "storyboard_review"
TASK_PREFIX = "storyboard_repair"
MODEL_ENV = "NALU_STORYBOARD_REVIEW_MODEL"
BUDGET_ENV = "NALU_STORYBOARD_REVIEW_BUDGET"
MODE_ENV = "NALU_STORYBOARD_REVIEW"          # "off" disables the step
DEFAULT_MODEL = "gemini-3.8-flash"
DEFAULT_BUDGET = 10.0
MAX_REPAIRS = 6
IMAGE_CREDITS = 1.4                          # gpt-image-2 Img2Img at the HopsAPI planning rate (rounded up)
MAX_IMAGES = 48                              # keyframes sent in one review call
IMAGE_SIDE = 640                             # long side of each JPEG sent to the reviewer
MAX_OUTPUT_TOKENS = 12288
THINKING_BUDGET = 2048
EXPECTED_OUTPUT_TOKENS = 3500
HTTP_TIMEOUT_S = 300.0
RETRY_STATUSES = (0, 429, 500, 502, 503, 504)
RETRY_BACKOFF_S = (8.0, 25.0)
DONE_STATES = ("REVIEWED", "NO_FINDINGS", "NOT_APPLICABLE", "SKIPPED_NO_KEY", "REVIEW_FAILED", "DISABLED")

CLASSES = ("LOCATION_MISMATCH", "CAST_MISMATCH", "PROP_MISMATCH", "LIGHT_MISMATCH", "AXIS_FLIP", "STORY_CONTINUITY",
           "TEXT_AMBIGUOUS", "OTHER")
#: defects of the picture's surroundings: an Img2Img edit that keeps the people can fix them
REPAIRABLE = ("LOCATION_MISMATCH", "LIGHT_MISMATCH", "PROP_MISMATCH")
SEVERITIES = ("P0", "P1", "P2", "P3")
CLASS_TEXT = {
    "LOCATION_MISMATCH": "the frame shows a different place from the plan or from the scene's other frames (a bus "
                         "instead of a car, a different room, inside instead of outside, different seats / layout)",
    "CAST_MISMATCH": "a planned person is missing, an unplanned person is there, or a person is on the wrong side "
                     "(inside vs outside, front vs back seat) compared with the plan and the previous frames",
    "PROP_MISMATCH": "a planned prop is missing / different, or a prop changed between frames of the scene",
    "LIGHT_MISMATCH": "time of day, light direction or colour differs from the plan or the scene's other frames",
    "AXIS_FLIP": "screen direction flips: two people swap left / right between consecutive frames of a conversation",
    "STORY_CONTINUITY": "the frames do not follow from each other: who is where, who holds what, cause -> effect "
                        "between consecutive shots / scenes, a character acting on something they cannot know",
    "TEXT_AMBIGUOUS": "the planned text itself is ambiguous or contradictory (puts a person in two places, names a "
                      "place that can be drawn two ways)",
    "OTHER": "anything else a viewer would notice that breaks the storyboard",
}


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _clean(value: Any, limit: int = 0) -> str:
    text = " ".join(str(value if value is not None else "").split())
    return text[:limit] if limit else text


def read_json(path: Any, default: Any = None) -> Any:
    try:
        return json.loads(Path(str(path)).read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return default


def atomic_json(path: Path, payload: Any) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".part")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def record_path(preprod: Path | str, episode: str) -> Path:
    return Path(preprod) / DIRNAME / f"{episode}_STORYBOARD_REVIEW.json"


def budget(environ: dict[str, str] | None = None) -> float:
    env = os.environ if environ is None else environ
    try:
        return max(0.0, float(env.get(BUDGET_ENV) or DEFAULT_BUDGET))
    except ValueError:
        return DEFAULT_BUDGET


def enabled(environ: dict[str, str] | None = None) -> bool:
    env = os.environ if environ is None else environ
    return str(env.get(MODE_ENV) or "").strip().lower() not in ("off", "0", "false", "no")


# ------------------------------------------------------------------------------------------------ the storyboard
def _short_scene(scene_id: str) -> str:
    return scene_id.split("-")[-1] if scene_id else ""


def _place_of(spec: dict[str, Any], scene_place: str) -> str:
    space = spec.get("space") if isinstance(spec.get("space"), dict) else {}
    for key in ("location_en", "location_name", "location_label"):
        value = _clean(space.get(key))
        if value:
            return value
    if scene_place:
        return scene_place
    raw = _clean(space.get("location"))
    import re  # noqa: PLC0415
    return " ".join(w for w in re.split(r"[-_\s]+", re.sub(r"^LOC[-_]", "", raw, flags=re.IGNORECASE)) if w).lower()


def collect(editorial: dict[str, Any], contract: dict[str, Any] | None, keyframe_dir: Path) -> dict[str, Any]:
    """The ordered storyboard: shots with a keyframe on disk + the scene table.  Pure apart from reading files."""
    import location_specificity as _ls  # noqa: PLC0415
    import scene_location_lock as _sll  # noqa: PLC0415

    contract = contract or {}
    sp_scenes = [r for r in ((contract.get("screenplay_v1") or {}).get("scenes") or []) if isinstance(r, dict)]
    scene_rows = {str(r.get("scene_id")): r for r in sp_scenes}
    states = {str(r.get("scene_id")): r for r in contract.get("scene_states") or [] if isinstance(r, dict)}
    source_shots = [s for s in (editorial.get("shots") or []) if isinstance(s, dict)] or \
        [s for s in contract.get("shots") or [] if isinstance(s, dict)]
    shots: list[dict[str, Any]] = []
    scenes: dict[str, dict[str, Any]] = {}
    for shot in source_shots:
        sid = _clean(shot.get("shot_id"))
        spec = shot.get("prompt_spec") if isinstance(shot.get("prompt_spec"), dict) else {}
        scene = _clean(shot.get("scene_id"))
        space = spec.get("space") if isinstance(spec.get("space"), dict) else {}
        loc = _clean(space.get("location") or shot.get("location_id"))
        srow = scene_rows.get(scene) or {}
        place = _place_of(spec, _ls.place_words(srow) if srow else "")
        state = spec.get("scene_state") if isinstance(spec.get("scene_state"), dict) else {}
        entry = scenes.setdefault(scene, {
            "scene": _short_scene(scene), "scene_id": scene, "location_id": loc, "place": place,
            "time": _clean(state.get("time") or (states.get(scene) or {}).get("time_of_day_state")),
            "light": _clean(state.get("light") or (states.get(scene) or {}).get("lighting")),
            "present": [str(c) for c in srow.get("present") or []], "shot_ids": []})
        entry["shot_ids"].append(sid)
        frame = _sll._latest_keyframe(Path(keyframe_dir), sid) if sid else None
        if frame is None:
            continue
        cast = [_clean(m.get("character") or m.get("character_id")) for m in spec.get("cast") or []
                if isinstance(m, dict) and _clean(m.get("face_visibility")).upper() != "OFFSCREEN_VOICE_ONLY"]
        action = (spec.get("action") or {}) if isinstance(spec.get("action"), dict) else {}
        text = _clean(action.get("primary_action") or shot.get("frame_content") or shot.get("blocking"), 220)
        speaker = ""
        for row in spec.get("dialogue") or []:
            if isinstance(row, dict) and _clean(row.get("speaker") or row.get("speaker_name")):
                speaker = _clean(row.get("speaker_name") or row.get("speaker"))
                break
        blocking = _continuity_label(spec)
        shots.append({"shot_id": sid, "scene_id": scene, "scene": _short_scene(scene), "location_id": loc,
                      **({"blocking": blocking} if blocking else {}),
                      "place": place, "subspace": _clean(space.get("subspace")), "cast": [c for c in cast if c],
                      "action": text, "speaker": speaker, "keyframe": str(frame), "keyframe_sha256": sha256_file(frame)})
    leads = _ls.scene_findings(sp_scenes) if sp_scenes else []
    return {"shots": shots, "scenes": scenes, "text_leads": leads}


def jpeg_bytes(path: Path, side: int = IMAGE_SIDE) -> bytes:
    """A small JPEG of the keyframe (Pillow when present, else the original bytes)."""
    try:
        from PIL import Image  # noqa: PLC0415
        with Image.open(path) as image:
            image = image.convert("RGB")
            image.thumbnail((side, side))
            out = io.BytesIO()
            image.save(out, format="JPEG", quality=82)
            return out.getvalue()
    except Exception:  # noqa: BLE001
        return Path(path).read_bytes()


def _mime(data: bytes) -> str:
    return "image/png" if data[:8] == b"\x89PNG\r\n\x1a\n" else "image/jpeg"


# ------------------------------------------------------------------------------------------------ prompts
def review_prompt(board: dict[str, Any]) -> str:
    scenes = [{k: v for k, v in row.items() if k in ("scene", "place", "time", "light", "present")}
              for row in board["scenes"].values()]
    leads = [{k: v for k, v in row.items() if k in ("scene_id", "place", "kind", "reasons", "shot_id", "phrase")}
             for row in board.get("text_leads") or []]
    lines = [
        "You are the storyboard supervisor of a vertical 9:16 short drama.  The images that follow are the episode's "
        "keyframes IN SHOT ORDER; each image is preceded by its label (shot id, scene, the PLANNED place, who is "
        "planned in frame, the planned action).  Nothing has been filmed yet: a problem found now is fixed by editing "
        "one still image, a problem found later costs a whole video re-render.",
        "",
        "Check, scene by scene and shot by shot:",
        "1. PLACE: every frame of one scene must show the SAME place, and the place in the plan.  For a vehicle: the "
        "same kind and size (car vs van vs bus vs train), seat layout and number of rows, interior vs exterior, the "
        "same windows / colours.  For a room: the same architecture, furniture and wall colours.",
        "2. CAST: who is planned in frame is there; nobody unplanned; each person on the side the plan and the previous "
        "frames put them (inside vs outside, front vs back seat).",
        "3. PROPS, LIGHT and SCREEN DIRECTION stay consistent inside a scene (time of day, light direction, who is "
        "left / right in a conversation).",
        "4. STORY CONTINUITY between consecutive shots and scenes: who is where, who holds what, cause -> effect, "
        "nobody acting on something they cannot know.  Also report when the planned text itself is ambiguous or puts "
        "a person in two places (TEXT_AMBIGUOUS).",
        "",
        "Classes (use only these): " + "; ".join(f"{k}: {v}" for k, v in CLASS_TEXT.items()),
        "",
        "Scenes (planned place, time, light, who is present): " + json.dumps(scenes, ensure_ascii=False),
    ]
    if leads:
        lines += ["Free text-check leads on the plan (hints, confirm or ignore): " + json.dumps(leads, ensure_ascii=False)]
    lines += [
        "",
        "For each scene give the place the frames actually show, whether all its frames show the same place, and the "
        "ONE shot whose frame best matches the planned place (reference_shot; null when none does).  For every shot "
        "give ok (true when nothing in this list is wrong), the failed classes, severity (P0 the viewer will see the "
        "story break, P1 clearly wrong, P2 noticeable, P3 minor), what the frame shows (<= 20 words) and, when not ok, "
        "fix: one instruction (<= 30 words) for an image editor that keeps the people and changes the frame so it "
        "matches the reference / the plan.",
        "Answer ONLY JSON: {\"scenes\":[{\"scene\":\"S01\",\"place_seen\":\"...\",\"consistent\":true,"
        "\"reference_shot\":\"<shot id or null>\"}],\"shots\":[{\"shot\":\"<shot id>\",\"ok\":true,\"classes\":[],"
        "\"severity\":\"P3\",\"seen\":\"...\",\"fix\":\"\"}],\"continuity\":[{\"shots\":[\"<id>\",\"<id>\"],"
        "\"class\":\"STORY_CONTINUITY\",\"severity\":\"P1\",\"note\":\"...\"}]}  One row per shot, none skipped.",
    ]
    return "\n".join(lines)


def _continuity_label(spec: dict[str, Any]) -> str:
    """CONTINUITY_V1: the planned positions / posture and where each prop is at the shot's first frame (English
    twins), so the review can flag a seated <-> standing flip or a prop that changed between frames."""
    block = spec.get("continuity") if isinstance(spec.get("continuity"), dict) else {}
    names = {_clean(m.get("character_id")): _clean(m.get("character")) for m in spec.get("cast") or []
             if isinstance(m, dict)}
    bits = [f"{names.get(cid) or cid} {_clean(state.get('where_en') or state.get('posture'))}"
            for cid, state in (block.get("people") or {}).items() if isinstance(state, dict)]
    for row in (block.get("props") or []) + (block.get("held") or []):
        start = row.get("start") or {}
        where = (f"in {names.get(start['holder']) or start['holder']}'s {start.get('hand') or ''} hand"
                 if start.get("holder") else _clean(start.get("place_en") or start.get("place")))
        bits.append(f"{_clean(row.get('what_en') or row.get('name'))} {where}".strip())
    return _clean("; ".join(b for b in bits if b), 260)


def shot_label(row: dict[str, Any]) -> str:
    return (f"[{row['shot_id']}] scene {row['scene']} | planned place: {row['place'] or '?'}"
            + (f" ({row['subspace']})" if row.get("subspace") else "")
            + f" | in frame: {', '.join(row['cast']) or 'nobody'}"
            + (f" | speaking: {row['speaker']}" if row.get("speaker") else "")
            + f" | action: {row['action'] or '-'}"
            + (f" | planned blocking / props: {row['blocking']}" if row.get("blocking") else ""))


def recheck_prompt(pairs: list[dict[str, Any]]) -> str:
    return ("Each pair below is a REFERENCE keyframe of a scene followed by an EDITED keyframe of the same scene.  For "
            "each edited keyframe answer: does it now show the same place as the reference (same kind of vehicle / "
            "room, layout, interior vs exterior, light) AND the planned people, with no new defect (faces melted, "
            "extra people, text in the image)?\n"
            "Answer ONLY JSON: {\"shots\":[{\"shot\":\"<edited shot id>\",\"ok\":true,\"note\":\"<= 20 words\"}]}\n"
            + json.dumps([{"shot": p["shot_id"], "reference": p["reference_shot"], "place": p["place"]}
                          for p in pairs], ensure_ascii=False))


def repair_prompt(row: dict[str, Any], fix: str) -> str:
    return ("Edit image 1.  Keep the people of image 1 exactly as they are: the same faces, hair, clothes, body pose, "
            "expression, hands, framing, camera angle and lens.  Change only the place around them so it is exactly "
            f"the place shown in image 2: {row['place'] or 'the same place as image 2'} -- the same kind of space, "
            "layout, seats, windows, materials, colours, time of day and light as image 2.  Image 2 is a reference "
            "for the place only: do not copy its people.  "
            + (f"{_clean(fix, 240)}  " if _clean(fix) else "")
            + "Do not add or remove any person.  No text, letters, captions or logos anywhere.")


# ------------------------------------------------------------------------------------------------ the VLM call
def estimate_credits(model: str, *, images: int, prompt_chars: int, res: str = "LOW") -> float:
    from gemini_review_passes import IMAGE_TOKENS, MODEL_PRICES, THINKING_TOKENS  # noqa: PLC0415
    price_in, price_out = MODEL_PRICES.get(model) or max(MODEL_PRICES.values())
    tokens_in = images * IMAGE_TOKENS.get(res, 1120) + prompt_chars // 3 + 200
    tokens_out = EXPECTED_OUTPUT_TOKENS + THINKING_TOKENS.get(model, THINKING_BUDGET)
    return round((tokens_in * price_in + tokens_out * price_out) / 1_000_000, 3)


def actual_credits(model: str, usage: dict[str, Any]) -> float:
    from gemini_review_passes import MODEL_PRICES  # noqa: PLC0415
    price_in, price_out = MODEL_PRICES.get(model) or max(MODEL_PRICES.values())
    tokens_in = int(usage.get("promptTokenCount") or 0)
    tokens_out = int(usage.get("candidatesTokenCount") or 0) + int(usage.get("thoughtsTokenCount") or 0)
    return round((tokens_in * price_in + tokens_out * price_out) / 1_000_000, 3)


def request_body(parts: list[dict[str, Any]], *, res: str, model: str) -> dict[str, Any]:
    from gemini_review_passes import MEDIA_RESOLUTION, PRO_MODEL  # noqa: PLC0415
    config: dict[str, Any] = {"temperature": 0.2, "responseMimeType": "application/json",
                              "maxOutputTokens": MAX_OUTPUT_TOKENS}
    if MEDIA_RESOLUTION.get(res):
        config["mediaResolution"] = MEDIA_RESOLUTION[res]
    if model != PRO_MODEL:
        config["thinkingConfig"] = {"thinkingBudget": THINKING_BUDGET}
    return {"contents": [{"role": "user", "parts": parts}], "generationConfig": config}


def image_part(data: bytes) -> dict[str, Any]:
    return {"inline_data": {"mime_type": _mime(data), "data": base64.b64encode(data).decode()}}


def call_vlm(parts: list[dict[str, Any]], *, model: str, res: str, key: str, base_url: str,
             post: Callable[..., tuple[int, bytes]] | None = None,
             sleep: Callable[[float], None] = time.sleep) -> dict[str, Any]:
    """One generateContent call with the final review's retry rule.  {status, text, usage, credits, http_status}."""
    import gemini_video_review as _gvr  # noqa: PLC0415
    post = post or _gvr.http_post
    body = json.dumps(request_body(parts, res=res, model=model)).encode()
    url = f"{base_url.rstrip('/')}/models/{model}:generateContent"
    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
    tries, status, raw = 0, 0, b""
    while True:
        try:
            status, raw = post(url, body, headers, HTTP_TIMEOUT_S)
        except Exception as exc:  # noqa: BLE001 -- a network error is a status-0 retry
            status, raw = 0, str(exc).encode()
        if status == 200 or status not in RETRY_STATUSES or tries >= len(RETRY_BACKOFF_S):
            break
        sleep(RETRY_BACKOFF_S[tries])
        tries += 1
    try:
        payload = json.loads(raw.decode("utf-8", errors="replace") or "{}")
    except ValueError:
        payload = {}
    usage = payload.get("usageMetadata") if isinstance(payload, dict) else {}
    out = {"http_status": status, "retries": tries, "usage": usage or {},
           "credits": actual_credits(model, usage or {}) if usage else 0.0}
    if status != 200:
        return {**out, "status": "HTTP_ERROR",
                "error": raw.decode("utf-8", errors="replace")[:300].replace(key, "<redacted>") if key else ""}
    return {**out, "status": "OK", "text": _gvr.response_text(payload)}


def parse_json(text: str) -> dict[str, Any]:
    text = (text or "").strip()
    if text.startswith("```"):
        text = text.strip("`")
        text = text[text.find("{"):]
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return {}
    try:
        value = json.loads(text[start:end + 1])
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def normalise_review(answer: dict[str, Any], board: dict[str, Any]) -> dict[str, Any]:
    """Keep only well-formed rows for shots / scenes of this board."""
    ids = {row["shot_id"] for row in board["shots"]}
    scene_by_short = {row["scene"]: sid for sid, row in board["scenes"].items()}
    scenes: dict[str, dict[str, Any]] = {}
    for row in answer.get("scenes") or []:
        if not isinstance(row, dict):
            continue
        key = _clean(row.get("scene"))
        sid = key if key in board["scenes"] else scene_by_short.get(key) or scene_by_short.get(_short_scene(key))
        if not sid:
            continue
        ref = _clean(row.get("reference_shot"))
        scenes[sid] = {"scene_id": sid, "place_seen": _clean(row.get("place_seen"), 160),
                       "consistent": bool(row.get("consistent", True)),
                       "reference_shot": ref if ref in ids else None}
    shots: dict[str, dict[str, Any]] = {}
    for row in answer.get("shots") or []:
        if not isinstance(row, dict) or _clean(row.get("shot")) not in ids:
            continue
        classes = [c for c in (_clean(x).upper() for x in row.get("classes") or []) if c in CLASSES]
        ok = bool(row.get("ok")) and not classes
        sev = _clean(row.get("severity")).upper()
        shots[_clean(row["shot"])] = {"shot_id": _clean(row["shot"]), "ok": ok, "classes": classes,
                                      "severity": sev if sev in SEVERITIES else ("P3" if ok else "P2"),
                                      "seen": _clean(row.get("seen"), 200), "fix": _clean(row.get("fix"), 300)}
    continuity = []
    for row in answer.get("continuity") or []:
        if not isinstance(row, dict):
            continue
        cls = _clean(row.get("class")).upper()
        continuity.append({"shots": [s for s in (_clean(x) for x in row.get("shots") or []) if s in ids],
                           "class": cls if cls in CLASSES else "STORY_CONTINUITY",
                           "severity": _clean(row.get("severity")).upper() or "P2",
                           "note": _clean(row.get("note"), 300)})
    return {"scenes": scenes, "shots": shots, "continuity": continuity,
            "unanswered_shots": sorted(ids - set(shots))}


def scene_reference(review: dict[str, Any], board: dict[str, Any], scene_id: str) -> str | None:
    """The scene's reference frame: the reviewer's pick when that frame passed, else the scene's first passing frame
    (live E18 check 2026-11-30: the reviewer named a failing S03 frame as the reference while S03-03 passed)."""
    in_scene = [row["shot_id"] for row in board["shots"] if row["scene_id"] == scene_id]
    passing = [sid for sid in in_scene if (review["shots"].get(sid) or {}).get("ok", False)]
    pick = (review["scenes"].get(scene_id) or {}).get("reference_shot")
    if pick in passing:
        return pick
    return passing[0] if passing else None


def plan_repairs(review: dict[str, Any], board: dict[str, Any], *, max_images: int) -> list[dict[str, Any]]:
    """Failing shots with a repairable class whose scene has a passing reference frame; location first, then by
    severity, then in shot order.  A scene's reference frame is never itself repaired."""
    by_id = {row["shot_id"]: row for row in board["shots"]}
    order = {row["shot_id"]: i for i, row in enumerate(board["shots"])}
    out = []
    for sid, row in review["shots"].items():
        if row["ok"] or not set(row["classes"]) & set(REPAIRABLE):
            continue
        shot = by_id[sid]
        ref = scene_reference(review, board, shot["scene_id"])
        if not ref or ref == sid:
            continue
        out.append({"shot_id": sid, "scene_id": shot["scene_id"], "place": shot["place"], "reference_shot": ref,
                    "reference_keyframe": by_id[ref]["keyframe"], "keyframe": shot["keyframe"],
                    "keyframe_sha256": shot["keyframe_sha256"], "classes": row["classes"],
                    "severity": row["severity"], "fix": row["fix"]})
    out.sort(key=lambda r: (0 if "LOCATION_MISMATCH" in r["classes"] else 1, SEVERITIES.index(r["severity"]),
                            order.get(r["shot_id"], 0)))
    return out[:max(0, max_images)]


# ------------------------------------------------------------------------------------------------ repairs
def _image_client(engine_root: Path):
    if str(engine_root) not in sys.path:
        sys.path.insert(0, str(engine_root))
    from tools import hopsapi_image_client  # noqa: PLC0415
    return hopsapi_image_client


def repair_one(row: dict[str, Any], registry: dict[str, Any], *, client: Any, engine_root: Path, out_dir: Path,
               episode: str, save: Callable[[], None], generate: Callable[..., dict[str, Any]] | None = None
               ) -> dict[str, Any]:
    """One Img2Img edit [shot, reference] -> ``<out_dir>/repaired/<shot>.png`` (not yet swapped in)."""
    import scene_location_still as _sls  # noqa: PLC0415
    generate = generate or _sls.generate_one
    target = out_dir / "repaired" / f"{_sls.safe_key(row['shot_id'])}.png"
    target.parent.mkdir(parents=True, exist_ok=True)
    job = {"location_id": f"{row['shot_id']}", "scene_ids": [row["scene_id"]], "source_shot_id": row["shot_id"],
           "source_keyframe": row["keyframe"], "source_keyframe_sha256": row["keyframe_sha256"]}
    result = generate(job, registry, client=client, engine_root=engine_root, out_dir=target.parent, episode=episode,
                      save=save, prompt=repair_prompt(row, row.get("fix") or ""),
                      task_key=f"{TASK_PREFIX}__{_sls.safe_key(row['shot_id'])}", out_path=target,
                      intent_extra={"storyboard_repair": True, "shot_id": row["shot_id"],
                                    "reference_shot_id": row["reference_shot"]},
                      reference_paths=[row["keyframe"], row["reference_keyframe"]])
    return {**result, "path": str(target) if result.get("status") == "READY" else None}


def swap_in(row: dict[str, Any], repaired: Path, originals: Path) -> dict[str, Any]:
    """Keep the original under ``originals`` and put the repaired bytes at the keyframe's own path."""
    keyframe = Path(row["keyframe"])
    originals.mkdir(parents=True, exist_ok=True)
    backup = originals / keyframe.name
    if not backup.is_file():
        shutil.copyfile(keyframe, backup)
    shutil.copyfile(repaired, keyframe)
    return {"original": str(backup), "original_sha256": sha256_file(backup), "sha256": sha256_file(keyframe)}


def revert(row: dict[str, Any], originals: Path) -> bool:
    backup = originals / Path(row["keyframe"]).name
    if backup.is_file():
        shutil.copyfile(backup, row["keyframe"])
        return True
    return False


# ------------------------------------------------------------------------------------------------ run
def remaining_findings(review: dict[str, Any], repairs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """What the final review should look for on the cut: every failing shot not repaired + continuity breaks."""
    fixed = {r["shot_id"] for r in repairs if r.get("outcome") == "REPAIRED"}
    out = [{"shot_id": sid, "classes": row["classes"], "severity": row["severity"], "seen": row["seen"],
            "fix": row["fix"]} for sid, row in review.get("shots", {}).items() if not row["ok"] and sid not in fixed]
    out += [{"shots": row["shots"], "classes": [row["class"]], "severity": row["severity"], "seen": row["note"]}
            for row in review.get("continuity") or []]
    return out


def run(*, episode: str, editorial: dict[str, Any], contract: dict[str, Any] | None, keyframe_dir: Path,
        preprod: Path, engine_root: Path, environ: dict[str, str] | None = None,
        post: Callable[..., tuple[int, bytes]] | None = None, client: Any = None,
        generate: Callable[..., dict[str, Any]] | None = None, sleep: Callable[[float], None] = time.sleep
        ) -> dict[str, Any]:
    env = dict(os.environ if environ is None else environ)
    path = record_path(preprod, episode)
    existing = read_json(path, {}) or {}
    if existing.get("status") in DONE_STATES:
        return {**existing, "reused": True}
    record: dict[str, Any] = {"schema": SCHEMA, "policy": POLICY, "tool": TOOL_ID, "episode": episode,
                              "started_at": utc_now(), "authority": "ADVISORY_NOT_A_GATE: never blocks S5 or S6",
                              "budget_credits": budget(env), "credits": {"review": 0.0, "repair": 0.0, "recheck": 0.0}}

    def finish(status: str, **extra: Any) -> dict[str, Any]:
        record.update(extra)
        record.update({"status": status, "finished_at": utc_now()})
        record["credits"]["total"] = round(sum(v for k, v in record["credits"].items() if k != "total"), 3)
        atomic_json(path, record)
        return record

    if not enabled(env):
        return finish("DISABLED")
    board = collect(editorial, contract, keyframe_dir)
    record["shots"] = [{k: r[k] for k in ("shot_id", "scene_id", "place", "keyframe", "keyframe_sha256")}
                       for r in board["shots"]]
    record["text_leads"] = board["text_leads"]
    if len(board["shots"]) < 2:
        return finish("NOT_APPLICABLE", reason="FEWER_THAN_TWO_KEYFRAMES")
    import gemini_video_review as _gvr  # noqa: PLC0415
    key, key_source = _gvr.resolve_key(env)
    record["key_source"] = key_source
    if not key:
        return finish("SKIPPED_NO_KEY", remaining=[{"classes": ["TEXT_AMBIGUOUS"], "severity": "P2",
                                                   "seen": f"{r['kind']} {r.get('reasons') or r.get('phrase')}",
                                                   "shots": [r.get("shot_id")] if r.get("shot_id") else []}
                                                  for r in board["text_leads"]])
    model = _clean(env.get(MODEL_ENV)) or DEFAULT_MODEL
    base_url = _clean(env.get("HOPSAPI_BASE_URL")) or _gvr.DEFAULT_BASE_URL
    shots = board["shots"][:MAX_IMAGES]
    prompt = review_prompt(board)
    cap = budget(env)
    res = "DEFAULT" if estimate_credits(model, images=len(shots), prompt_chars=len(prompt), res="DEFAULT") <= cap / 3 \
        else "LOW"
    parts: list[dict[str, Any]] = [{"text": prompt}]
    for row in shots:
        parts += [{"text": shot_label(row)}, image_part(jpeg_bytes(Path(row["keyframe"])))]
    record.update({"model": model, "media_resolution": res, "images_sent": len(shots),
                   "estimated_review_credits": estimate_credits(model, images=len(shots), prompt_chars=len(prompt),
                                                                res=res)})
    answer = call_vlm(parts, model=model, res=res, key=key, base_url=base_url, post=post, sleep=sleep)
    record["credits"]["review"] = answer.get("credits") or 0.0
    record["review_call"] = {k: answer.get(k) for k in ("status", "http_status", "retries", "usage", "error")}
    parsed = parse_json(answer.get("text") or "") if answer.get("status") == "OK" else {}
    if not parsed:
        return finish("REVIEW_FAILED", remaining=[])
    review = normalise_review(parsed, board)
    record["review"] = {"scenes": review["scenes"], "shots": review["shots"], "continuity": review["continuity"],
                        "unanswered_shots": review["unanswered_shots"]}
    left = cap - record["credits"]["review"] - estimate_credits(model, images=4, prompt_chars=800, res=res)
    max_images = min(MAX_REPAIRS, int(max(0.0, left) // IMAGE_CREDITS))
    planned = plan_repairs(review, board, max_images=max_images)
    record["repair_cap_images"] = max_images
    repairs: list[dict[str, Any]] = []
    originals = path.parent / "originals"
    if planned:
        try:
            client = client or _image_client(engine_root)
            provider = client.resolve_image_provider().get("provider") if hasattr(client, "resolve_image_provider") \
                else "hopsapi"
        except Exception as exc:  # noqa: BLE001
            provider, record["image_client_error"] = None, f"{type(exc).__name__}: {str(exc)[:160]}"
        if provider != getattr(client, "PROVIDER_HOPSAPI", "hopsapi"):
            record["repairs_skipped"] = f"IMAGE_PROVIDER_NOT_HOPSAPI:{provider}"
            planned = []
    registry_file = path.parent / f"{episode}_STORYBOARD_REPAIR_TRANSACTIONS.json"
    registry = read_json(registry_file, {}) or {"schema": SCHEMA + ".repairs", "episode": episode, "locations": {}}
    for row in planned:
        result = repair_one(row, registry, client=client, engine_root=engine_root, out_dir=path.parent,
                            episode=episode, save=lambda: atomic_json(registry_file, registry), generate=generate)
        record["credits"]["repair"] = round(record["credits"]["repair"] + float(result.get("cost_credits") or 0.0), 3)
        entry = {**{k: row[k] for k in ("shot_id", "scene_id", "reference_shot", "classes", "severity", "fix",
                                        "keyframe", "keyframe_sha256")},
                 "image_status": result.get("status"), "task_id": result.get("task_id"),
                 "cost_credits": result.get("cost_credits")}
        if result.get("status") == "READY" and result.get("path"):
            entry.update(swap_in(row, Path(result["path"]), originals))
            entry["outcome"] = "SWAPPED_PENDING_RECHECK"
        else:
            entry["outcome"] = "IMAGE_FAILED"
        repairs.append(entry)
    swapped = [r for r in repairs if r["outcome"] == "SWAPPED_PENDING_RECHECK"]
    if swapped:
        by_id = {row["shot_id"]: row for row in board["shots"]}
        pairs = [{**r, "place": by_id[r["shot_id"]]["place"]} for r in swapped]
        rparts: list[dict[str, Any]] = [{"text": recheck_prompt(pairs)}]
        for r in pairs:
            rparts += [{"text": f"REFERENCE [{r['reference_shot']}]"},
                       image_part(jpeg_bytes(Path(by_id[r["reference_shot"]]["keyframe"]))),
                       {"text": f"EDITED [{r['shot_id']}]"}, image_part(jpeg_bytes(Path(r["keyframe"])))]
        again = call_vlm(rparts, model=model, res=res, key=key, base_url=base_url, post=post, sleep=sleep)
        record["credits"]["recheck"] = again.get("credits") or 0.0
        verdicts = {_clean(x.get("shot")): x for x in (parse_json(again.get("text") or "").get("shots") or [])
                    if isinstance(x, dict)} if again.get("status") == "OK" else {}
        record["recheck_call"] = {k: again.get(k) for k in ("status", "http_status", "retries", "usage", "error")}
        for r in swapped:
            verdict = verdicts.get(r["shot_id"])
            if verdict is None and again.get("status") != "OK":
                r["outcome"] = "REPAIRED"  # the re-check itself failed: keep the edit the reviewer asked for
                r["recheck"] = "RECHECK_UNAVAILABLE"
            elif verdict is not None and verdict.get("ok"):
                r["outcome"], r["recheck"] = "REPAIRED", _clean(verdict.get("note"), 160)
            else:
                r["outcome"] = "REVERTED" if revert(r, originals) else "REVERT_FAILED"
                r["recheck"] = _clean((verdict or {}).get("note"), 160) or "NOT_CONFIRMED"
    record["repairs"] = repairs
    remaining = remaining_findings(review, repairs)
    status = "REVIEWED" if remaining or repairs else "NO_FINDINGS"
    lost = any(r.get("image_status") == "RESPONSE_LOST" for r in repairs)
    return finish(status, remaining=remaining, response_lost=lost)


def summary(record: dict[str, Any]) -> dict[str, Any]:
    repairs = record.get("repairs") or []
    return {"schema": SCHEMA, "status": record.get("status"), "episode": record.get("episode"),
            "failing_shots": sum(1 for r in ((record.get("review") or {}).get("shots") or {}).values() if not r["ok"]),
            "repaired": [r["shot_id"] for r in repairs if r.get("outcome") == "REPAIRED"],
            "reverted": [r["shot_id"] for r in repairs if r.get("outcome") == "REVERTED"],
            "remaining": len(record.get("remaining") or []), "credits": (record.get("credits") or {}).get("total"),
            "reused": bool(record.get("reused"))}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("command", choices=("plan", "run"))
    parser.add_argument("--episode", required=True)
    parser.add_argument("--editorial", required=True)
    parser.add_argument("--contract", default="")
    parser.add_argument("--keyframe-dir", required=True)
    parser.add_argument("--preproduction-dir", required=True)
    parser.add_argument("--engine-root", required=True)
    args = parser.parse_args(argv)
    editorial = read_json(args.editorial, {}) or {}
    contract = read_json(args.contract, {}) if args.contract else {}
    if args.command == "plan":
        board = collect(editorial, contract, Path(args.keyframe_dir))
        existing = read_json(record_path(args.preproduction_dir, args.episode), {}) or {}
        print(json.dumps({"schema": SCHEMA, "status": "PLANNED", "episode": args.episode,
                          "keyframes": len(board["shots"]), "scenes": len(board["scenes"]),
                          "text_leads": len(board["text_leads"]), "budget_credits": budget(),
                          "already_done": existing.get("status") in DONE_STATES}, ensure_ascii=False))
        return 0
    try:
        record = run(episode=args.episode, editorial=editorial, contract=contract, keyframe_dir=Path(args.keyframe_dir),
                     preprod=Path(args.preproduction_dir), engine_root=Path(args.engine_root))
    except Exception as exc:  # noqa: BLE001 -- never blocks S5
        record = {"status": "ERROR", "episode": args.episode, "error": f"{type(exc).__name__}: {str(exc)[:300]}"}
        try:
            atomic_json(record_path(args.preproduction_dir, args.episode).with_suffix(".error.json"), record)
        except OSError:
            pass
    print(json.dumps(summary(record), ensure_ascii=False))
    # a lost create response may have been charged: a non-zero exit keeps the S5 budget reservation held
    return 3 if record.get("response_lost") else 0


if __name__ == "__main__":
    raise SystemExit(main())
