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
IMAGE_CREDITS = 2.22                         # one Img2Img edit on the default HopsAPI image model (flat)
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
           "STATE_MISMATCH", "GAZE_AT_LENS", "IMPOSSIBLE_FRAME", "TEXT_AMBIGUOUS", "OTHER")
#: defects of the picture's surroundings: an Img2Img edit that keeps the people can fix them
REPAIRABLE = ("LOCATION_MISMATCH", "LIGHT_MISMATCH", "PROP_MISMATCH", "STATE_MISMATCH", "GAZE_AT_LENS",
              "IMPOSSIBLE_FRAME")
#: STATE_LEDGER (CONTINUITY_V1, owner review of the E20 demo 2026-11-30): H3 continues whatever the first frame holds
#: (a scroll already on the shelf, the door already shut, a face turned to the lens).  A frame that does not match its
#: shot's planned START state is edited against the ledger (no reference frame needed) and re-checked, up to
#: MAX_STATE_ROUNDS edits per shot.
#: IMPOSSIBLE_FRAME (owner review of the v2 demo, 2026-11-30): an Img2Img state edit drew the old man's hand reaching
#: into empty air beside a scroll hanging off the shelf edge; the state check passed it because every prop was "in its
#: place".  A frame must also be physically possible before H3 animates it.
STATE_CLASSES = ("STATE_MISMATCH", "GAZE_AT_LENS", "IMPOSSIBLE_FRAME")
MAX_STATE_ROUNDS = 2
#: deterministic gaze check: a detected face turned less than this many degrees from the lens (|yaw|) while the plan
#: has that shot's people looking at someone / something else
LENS_YAW_DEG = 12.0
YAW_CHECK_ENV = "NALU_STORYBOARD_YAW_CHECK"  # "off" disables the InsightFace head-pose check
PHYSICS_CHECK_ENV = "NALU_STORYBOARD_PHYSICS_CHECK"  # "off" disables the per-frame hands / props physics pass
PHYSICS_IMAGE_SIDE = 1024
#: one frame per call, hands traced shoulder -> fingers: the batched board review saw the v2 S04-02 frame (the old
#: man's arm coming out from behind his own back to a scroll at the shelf edge) as "reaches back to the shelf" and
#: passed it; this focused pass flagged it and passed the other 4 frames of the lab set (2026-11-30, ~0.15 cr/frame).
PHYSICS_PROMPT = (
    "You check one still frame that a video model will animate from.  Ignore story, place and style; judge only "
    "physical possibility.\n"
    "For EVERY visible hand: trace it from the owner's shoulder along the upper arm and forearm to the wrist and "
    "fingers.  Say which person it belongs to, whether the whole path is visible or plausibly hidden by something in "
    "front of it, and whether that path is anatomically natural for how the body faces (an arm cannot come out from "
    "behind the person's own back or over the far shoulder while the chest faces away from what the hand touches; a "
    "hand cannot appear without a forearm that leads to a shoulder).\n"
    "For EVERY prop: is it resting on a surface it visibly touches, or gripped by fingers?  A prop hanging off an "
    "edge with no support, hovering, or touched only by fingertips in the air is floating.\n"
    "Report impossible=true when any hand or prop fails.\n"
    "Answer ONLY JSON: {\"hands\":[{\"owner\":\"...\",\"path\":\"<= 15 words\",\"natural\":true}],"
    "\"props\":[{\"prop\":\"...\",\"support\":\"surface|grip|floating\"}],\"impossible\":false,"
    "\"problem\":\"<= 25 words\",\"fix\":\"<= 30 words for an image editor\"}")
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
    "STATE_MISMATCH": "the frame does not show the shot's planned START state: a prop in the wrong place or hand (e.g. "
                      "a scroll on the shelf that should be EMPTY, a prop that appears twice), a door open that should be "
                      "closed or the reverse, a person in the wrong position or posture",
    "GAZE_AT_LENS": "a person looks into the camera although the plan has them looking at another person or object",
    "IMPOSSIBLE_FRAME": "the picture is physically impossible: a prop floating in the air (neither resting on a surface "
                        "nor gripped by fingers), a hand reaching or closing on empty air where it should hold the prop, "
                        "a hand or arm that cannot connect to its owner's shoulder (bent backwards, through the body, "
                        "from behind the back), extra / missing hands or fingers, two people or objects merged",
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
        ledger = ((spec.get("continuity") or {}).get("state") or {}) if isinstance(spec.get("continuity"), dict) else {}
        start_en = [_clean(x) for x in ledger.get("start_en") or [] if _clean(x)]
        # a frontal face is right when the plan wants the lens, in a point-of-view insert (the face in the mirror) and
        # when the person looks at an over-the-shoulder listener whose back sits between them and the lens (lab E20
        # 2026-11-30: both were head-yaw false positives)
        ots = {_clean(m.get("character_id")) for m in spec.get("cast") or [] if isinstance(m, dict)
               and any(k in _clean(m.get("face_visibility")).upper() for k in ("BACK", "OTS"))}
        people = (ledger.get("start") or {}).get("people") or {}
        pov = ((spec.get("continuity") or {}).get("key_moment") or {}).get("role") == "POV_INSERT"
        lens_ok = pov or any(((row or {}).get("gaze") or {}).get("kind") == "lens" for row in people.values()) or \
            any(((row or {}).get("gaze") or {}).get("id") in ots for cid, row in people.items() if cid not in ots)
        shots.append({"shot_id": sid, "scene_id": scene, "scene": _short_scene(scene), "location_id": loc,
                      **({"blocking": blocking} if blocking and not start_en else {}),
                      **({"start_state": start_en, "lens_gaze_planned": lens_ok} if start_en else {}),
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
def _framing(aspect: Any) -> str:
    """'vertical 9:16' (default, unchanged) or 'horizontal 16:9' for a landscape episode (owner 2026-12-02)."""
    return "horizontal 16:9" if str(aspect or "9:16").strip().lower().replace("x", ":") == "16:9" else "vertical 9:16"


def episode_aspect(episode: str) -> str:
    try:
        import gemini_review_passes as _gp  # noqa: PLC0415
        return _gp.episode_aspect(episode)
    except Exception:  # noqa: BLE001
        return "9:16"


def review_prompt(board: dict[str, Any], aspect: str = "9:16") -> str:
    scenes = [{k: v for k, v in row.items() if k in ("scene", "place", "time", "light", "present")}
              for row in board["scenes"].values()]
    leads = [{k: v for k, v in row.items() if k in ("scene_id", "place", "kind", "reasons", "shot_id", "phrase")}
             for row in board.get("text_leads") or []]
    lines = [
        f"You are the storyboard supervisor of a {_framing(aspect)} short drama.  The images that follow are the episode's "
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
        "5. START STATE: when a label gives the planned START state, the frame must show exactly it -- every prop in "
        "the named hand or place and only once, every place called empty really empty, every door open / closed as "
        "stated, each person in the stated position and posture with the head turned toward whom / what they look at "
        "(STATE_MISMATCH); anybody looking into the camera who should look at someone or something else is "
        "GAZE_AT_LENS.  The fix then names the exact change (e.g. remove the scroll from the shelf; turn her head "
        "toward the old man in three-quarter profile).",
        "6. PHYSICS: look at every hand and every prop.  A prop is either resting on a surface it visibly touches or "
        "gripped by the fingers of a hand; a held prop is in a hand whose arm runs to its owner's shoulder by a "
        "natural path; no hand reaches into or grips empty air.  Anything else is IMPOSSIBLE_FRAME (P0), even when "
        "the prop is in the planned place; the fix names the physical correction (e.g. his right arm reaches in "
        "front of his body and his fingers close around the scroll lying on the shelf).",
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
            + (f" | planned blocking / props: {row['blocking']}" if row.get("blocking") else "")
            + (f" | planned START state: {'; '.join(row['start_state'])}" if row.get("start_state") else ""))


def recheck_prompt(pairs: list[dict[str, Any]]) -> str:
    return ("Each EDITED keyframe below follows the REFERENCE keyframe of its scene when there is one.  For "
            "each edited keyframe answer: does it now show the same place as the reference (same kind of vehicle / "
            "room, layout, interior vs exterior, light) AND the planned people AND, when given, exactly the planned "
            "START state (props in the stated hand or place and only once, empty places empty, doors as stated, "
            "nobody looking into the camera unless stated) AND is physically possible (every prop rests on a surface "
            "or is gripped by fingers of a hand whose arm runs naturally to its owner's shoulder; no floating prop, no "
            "hand on empty air), with no new defect (faces melted, extra people, text in the image)?  When not ok, note says exactly what is still wrong.\n"
            "Answer ONLY JSON: {\"shots\":[{\"shot\":\"<edited shot id>\",\"ok\":true,\"note\":\"<= 20 words\"}]}\n"
            + json.dumps([{"shot": p["shot_id"], "reference": p["reference_shot"], "place": p["place"],
                           **({"start_state": p["start_state"]} if p.get("start_state") else {})}
                          for p in pairs], ensure_ascii=False))


def state_repair_prompt(row: dict[str, Any], fix: str) -> str:
    """Edit a keyframe to its shot's planned START state (STATE_LEDGER): props / door / positions / gaze."""
    return ("Edit image 1.  Keep the same place, light, camera angle, framing and lens, and keep every person's face, "
            "hair and clothes.  "
            + ("Make the picture show exactly this starting moment: " + "; ".join(row["start_state"]) + ".  "
               if row.get("start_state") else "")
            + (f"Specifically: {_clean(fix, 300)}  " if _clean(fix) else "")
            + "Each object appears only once, in the place or hand stated; places stated as empty are empty.  Every "
            "prop either rests on a surface it touches or is gripped by the fingers of a hand whose arm runs naturally "
            "to its owner's shoulder; nothing floats and no hand closes on empty air.  Nobody "
            "looks into the camera; each person's head is turned toward whom or what they look at.  "
            + ("Image 2 shows the same place for reference only; do not copy its people.  " if row.get("reference_keyframe")
               else "")
            + "Do not add or remove any person.  No text, letters, captions or logos anywhere.")


def repair_prompt(row: dict[str, Any], fix: str) -> str:
    classes = set(row.get("classes") or [])
    if classes & set(STATE_CLASSES) and (row.get("start_state") or "IMPOSSIBLE_FRAME" in classes):
        return state_repair_prompt(row, fix)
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
        state = (bool(set(row["classes"]) & set(STATE_CLASSES)) and bool(shot.get("start_state"))) \
            or "IMPOSSIBLE_FRAME" in row["classes"]
        if (not ref or ref == sid) and not state:
            continue
        if ref == sid:
            ref = None
        out.append({"shot_id": sid, "scene_id": shot["scene_id"], "place": shot["place"], "reference_shot": ref,
                    "reference_keyframe": by_id[ref]["keyframe"] if ref else None, "keyframe": shot["keyframe"],
                    "keyframe_sha256": shot["keyframe_sha256"], "classes": row["classes"],
                    "severity": row["severity"], "fix": row["fix"],
                    **({"start_state": shot["start_state"]} if shot.get("start_state") else {})})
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
               episode: str, save: Callable[[], None], generate: Callable[..., dict[str, Any]] | None = None,
               round_no: int = 1) -> dict[str, Any]:
    """One Img2Img edit [shot, reference] -> ``<out_dir>/repaired/<shot>.png`` (not yet swapped in)."""
    import scene_location_still as _sls  # noqa: PLC0415
    generate = generate or _sls.generate_one
    suffix = "" if round_no <= 1 else f"__r{round_no}"
    target = out_dir / "repaired" / f"{_sls.safe_key(row['shot_id'])}{suffix}.png"
    target.parent.mkdir(parents=True, exist_ok=True)
    job = {"location_id": f"{row['shot_id']}{suffix}", "scene_ids": [row["scene_id"]], "source_shot_id": row["shot_id"],
           "source_keyframe": row["keyframe"], "source_keyframe_sha256": row["keyframe_sha256"]}
    result = generate(job, registry, client=client, engine_root=engine_root, out_dir=target.parent, episode=episode,
                      save=save, prompt=repair_prompt(row, row.get("fix") or ""),
                      task_key=f"{TASK_PREFIX}__{_sls.safe_key(row['shot_id'])}{suffix}", out_path=target,
                      intent_extra={"storyboard_repair": True, "shot_id": row["shot_id"],
                                    "reference_shot_id": row["reference_shot"]},
                      reference_paths=[row["keyframe"]] + ([row["reference_keyframe"]] if row.get("reference_keyframe")
                                                           else []))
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


# ------------------------------------------------------------------------------------------------ gaze (deterministic)
_FACE_APP: Any = None


def face_yaws(path: Path) -> list[dict[str, float]] | None:
    """[{yaw, pitch, width_ratio}] of the faces InsightFace finds (head pose from its 3D landmarks); None when
    InsightFace / cv2 is not installed or the image cannot be read (the VLM check still runs)."""
    global _FACE_APP
    try:
        import cv2  # noqa: PLC0415
        if _FACE_APP is None:
            from insightface.app import FaceAnalysis  # noqa: PLC0415
            app = FaceAnalysis(name="buffalo_l", allowed_modules=["detection", "landmark_3d_68"],
                               providers=["CPUExecutionProvider"])
            app.prepare(ctx_id=-1, det_size=(640, 640))
            _FACE_APP = app
        img = cv2.imread(str(path))
        if img is None:
            return None
        out = []
        for face in _FACE_APP.get(img):
            pose = getattr(face, "pose", None)
            if pose is None:
                continue
            pitch, yaw, _roll = (float(v) for v in pose)
            out.append({"yaw": round(yaw, 1), "pitch": round(pitch, 1),
                        "width_ratio": round(float(face.bbox[2] - face.bbox[0]) / img.shape[1], 3)})
        return out
    except Exception:  # noqa: BLE001 -- optional dependency, never a failure
        return None


def lens_gaze_findings(board: dict[str, Any], environ: dict[str, str] | None = None,
                       yaws: Callable[[Path], list[dict[str, float]] | None] = face_yaws) -> dict[str, dict[str, Any]]:
    """{shot_id: finding}: a face turned to the lens (|yaw| < LENS_YAW_DEG, |pitch| < 20, face >= 6 % of the width)
    in a shot whose ledger has nobody looking at the lens.  Empty when disabled or InsightFace is missing."""
    env = os.environ if environ is None else environ
    if _clean(env.get(YAW_CHECK_ENV)).lower() == "off":
        return {}
    out: dict[str, dict[str, Any]] = {}
    for row in board.get("shots") or []:
        if not row.get("start_state") or row.get("lens_gaze_planned"):
            continue
        faces = yaws(Path(row["keyframe"]))
        if not faces:
            continue
        frontal = [f for f in faces if abs(f["yaw"]) < LENS_YAW_DEG and abs(f["pitch"]) < 20
                   and f["width_ratio"] >= 0.06]
        if frontal:
            out[row["shot_id"]] = {"faces": faces, "frontal": frontal}
    return out


def merge_gaze(review: dict[str, Any], gaze: dict[str, dict[str, Any]]) -> None:
    """The deterministic lens-gaze finding joins the VLM's verdict on that shot (GAZE_AT_LENS, P1)."""
    for sid, finding in gaze.items():
        row = review["shots"].setdefault(sid, {"shot_id": sid, "ok": True, "classes": [], "severity": "P3",
                                               "seen": "", "fix": ""})
        if "GAZE_AT_LENS" not in row["classes"]:
            row["classes"].append("GAZE_AT_LENS")
        row["ok"] = False
        row["severity"] = "P1" if row["severity"] in ("P2", "P3") else row["severity"]
        yaw = finding["frontal"][0]["yaw"]
        row["fix"] = _clean(f"{row.get('fix') or ''} Turn the face that looks into the camera (head yaw {yaw:g} deg) "
                            "three-quarter toward the person or object it should look at.", 300)
        row["head_pose"] = finding["faces"]


def physics_verdict(answer: dict[str, Any]) -> dict[str, Any] | None:
    """The physics pass's JSON -> a finding when any hand path is unnatural, any prop floats, or impossible=true."""
    hands = [h for h in answer.get("hands") or [] if isinstance(h, dict)]
    props = [p for p in answer.get("props") or [] if isinstance(p, dict)]
    bad_hands = [h for h in hands if h.get("natural") is False]
    floating = [p for p in props if _clean(p.get("support")).lower() == "floating"]
    if not (bad_hands or floating or answer.get("impossible") is True):
        return None
    problem = _clean(answer.get("problem"), 200) or "; ".join(
        [f"{_clean(h.get('owner'))}: {_clean(h.get('path'))}" for h in bad_hands]
        + [f"{_clean(p.get('prop'))} floating" for p in floating])
    return {"problem": problem, "fix": _clean(answer.get("fix"), 240), "hands": bad_hands, "floating": floating}


#: PARALLEL_PHYSICS_V1 (ROAN job_da7519b5, 2026-12-23: the board call plus 8 one-frame physics calls one after another
#: took 14 of the step's 20 min): the per-frame calls are independent, so they run side by side -- at most 4, each
#: start staggered 2 s (the multi-pass final review already runs up to 6 Gemini calls this way, gemini_review_passes),
#: with call_vlm's own 429 / 5xx retries.  Same frames, same prompt, same calls; findings in shot order.
PHYSICS_WORKERS_ENV = "NALU_STORYBOARD_PHYSICS_WORKERS"
DEFAULT_PHYSICS_WORKERS = 4
PHYSICS_STAGGER_S = 2.0


def physics_workers(environ: dict[str, str] | None = None) -> int:
    env = os.environ if environ is None else environ
    try:
        return max(1, min(6, int(str(env.get(PHYSICS_WORKERS_ENV) or DEFAULT_PHYSICS_WORKERS))))
    except ValueError:
        return DEFAULT_PHYSICS_WORKERS


def physics_findings(shots: list[dict[str, Any]], call: Callable[[list[dict[str, Any]]], dict[str, Any]],
                     environ: dict[str, str] | None = None, *, workers: int = 1,
                     sleep: Callable[[float], None] = time.sleep) -> tuple[dict[str, dict[str, Any]], float]:
    """({shot_id: finding}, credits): the per-frame hands / props physics pass (IMPOSSIBLE_FRAME).  ``workers`` > 1
    runs the frames side by side (PARALLEL_PHYSICS_V1); the result does not depend on the order they answer in."""
    env = os.environ if environ is None else environ
    if _clean(env.get(PHYSICS_CHECK_ENV)).lower() == "off":
        return {}, 0.0
    jobs: list[tuple[dict[str, Any], bytes]] = []
    for row in shots:
        try:
            jobs.append((row, jpeg_bytes(Path(row["keyframe"]), side=PHYSICS_IMAGE_SIDE)))
        except Exception:  # noqa: BLE001 -- a missing frame is the board review's business
            continue
    parallel = workers > 1 and len(jobs) > 1

    def one(index: int, data: bytes) -> dict[str, Any]:
        if parallel and index:
            sleep(PHYSICS_STAGGER_S * (index % workers))
        return call([{"text": PHYSICS_PROMPT}, image_part(data)])

    if parallel:
        from concurrent.futures import ThreadPoolExecutor  # noqa: PLC0415
        with ThreadPoolExecutor(max_workers=min(workers, len(jobs))) as pool:
            futures = [pool.submit(one, i, data) for i, (_row, data) in enumerate(jobs)]
            answers = [f.result() for f in futures]
    else:
        answers = [one(i, data) for i, (_row, data) in enumerate(jobs)]
    out: dict[str, dict[str, Any]] = {}
    credits = 0.0
    for (row, _data), answer in zip(jobs, answers):
        credits += float(answer.get("credits") or 0.0)
        if answer.get("status") != "OK":
            continue
        finding = physics_verdict(parse_json(answer.get("text") or ""))
        if finding:
            out[row["shot_id"]] = finding
    return out, round(credits, 3)


def merge_physics(review: dict[str, Any], found: dict[str, dict[str, Any]]) -> None:
    """A physics finding joins the VLM's verdict on that shot as IMPOSSIBLE_FRAME, P0."""
    for sid, finding in found.items():
        row = review["shots"].setdefault(sid, {"shot_id": sid, "ok": True, "classes": [], "severity": "P3",
                                               "seen": "", "fix": ""})
        if "IMPOSSIBLE_FRAME" not in row["classes"]:
            row["classes"].append("IMPOSSIBLE_FRAME")
        row["ok"] = False
        row["severity"] = "P0"
        row["fix"] = _clean(f"{finding.get('fix') or finding['problem']} {row.get('fix') or ''}", 300)
        row["physics"] = finding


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
    try:
        import llm_spend  # noqa: PLC0415 -- same directory; the VLM calls below are charged to this episode
        llm_spend.set_episode(episode, TOOL_ID, env)
    except Exception:  # noqa: BLE001
        pass
    path = record_path(preprod, episode)
    existing = read_json(path, {}) or {}
    if existing.get("status") in DONE_STATES:
        return {**existing, "reused": True}
    record: dict[str, Any] = {"schema": SCHEMA, "policy": POLICY, "tool": TOOL_ID, "episode": episode,
                              "started_at": utc_now(), "authority": "ADVISORY_NOT_A_GATE: never blocks S5 or S6",
                              "budget_credits": budget(env), "credits": {"review": 0.0, "physics": 0.0, "repair": 0.0,
                                                                         "recheck": 0.0}}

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
    aspect = episode_aspect(episode)
    prompt = review_prompt(board) if aspect == "9:16" else review_prompt(board, aspect)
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
    gaze = lens_gaze_findings(board, env)
    merge_gaze(review, gaze)

    def vlm(parts: list[dict[str, Any]]) -> dict[str, Any]:
        return call_vlm(parts, model=model, res="DEFAULT", key=key, base_url=base_url, post=post, sleep=sleep)

    physics, record["credits"]["physics"] = physics_findings(shots, vlm, env, workers=physics_workers(env),
                                                             sleep=sleep)
    merge_physics(review, physics)
    record["physics_check"] = {"shots_flagged": sorted(physics),
                               "enabled": _clean(env.get(PHYSICS_CHECK_ENV)).lower() != "off"}
    record["head_pose_check"] = {"shots_flagged": sorted(gaze), "enabled": _clean(env.get(YAW_CHECK_ENV)).lower() != "off"}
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
    by_id = {row["shot_id"]: row for row in board["shots"]}
    repairs: list[dict[str, Any]] = []
    for round_no in range(1, MAX_STATE_ROUNDS + 1):
        if not planned:
            break
        this_round: list[dict[str, Any]] = []
        for row in planned:
            result = repair_one(row, registry, client=client, engine_root=engine_root, out_dir=path.parent,
                                episode=episode, save=lambda: atomic_json(registry_file, registry),
                                generate=generate, round_no=round_no)
            record["credits"]["repair"] = round(record["credits"]["repair"] + float(result.get("cost_credits") or 0.0),
                                                3)
            entry = {**{k: row.get(k) for k in ("shot_id", "scene_id", "reference_shot", "classes", "severity", "fix",
                                                 "keyframe", "keyframe_sha256")},
                     "round": round_no, "image_status": result.get("status"), "task_id": result.get("task_id"),
                     "cost_credits": result.get("cost_credits")}
            if result.get("status") == "READY" and result.get("path"):
                entry.update(swap_in(row, Path(result["path"]), originals))
                entry["outcome"] = "SWAPPED_PENDING_RECHECK"
            else:
                entry["outcome"] = "IMAGE_FAILED"
            this_round.append(entry)
        swapped = [r for r in this_round if r["outcome"] == "SWAPPED_PENDING_RECHECK"]
        if swapped:
            pairs = [{**r, "place": by_id[r["shot_id"]]["place"],
                      **({"start_state": by_id[r["shot_id"]]["start_state"]}
                         if by_id[r["shot_id"]].get("start_state") else {})} for r in swapped]
            rparts: list[dict[str, Any]] = [{"text": recheck_prompt(pairs)}]
            for r in pairs:
                if r.get("reference_shot"):
                    rparts += [{"text": f"REFERENCE [{r['reference_shot']}]"},
                               image_part(jpeg_bytes(Path(by_id[r["reference_shot"]]["keyframe"])))]
                rparts += [{"text": f"EDITED [{r['shot_id']}]"}, image_part(jpeg_bytes(Path(r["keyframe"])))]
            # every edited frame must also be physically possible (an edit can create a floating prop): that pass
            # always runs on the swapped frames, so it runs beside the re-check (PARALLEL_PHYSICS_V1)
            from concurrent.futures import ThreadPoolExecutor  # noqa: PLC0415
            with ThreadPoolExecutor(max_workers=1) as side:
                physics_future = side.submit(physics_findings, [by_id[r["shot_id"]] for r in swapped], vlm, env,
                                             workers=physics_workers(env), sleep=sleep)
                again = call_vlm(rparts, model=model, res=res, key=key, base_url=base_url, post=post, sleep=sleep)
                still_impossible, spent = physics_future.result()
            record["credits"]["recheck"] = round(record["credits"]["recheck"] + (again.get("credits") or 0.0), 3)
            verdicts = {_clean(x.get("shot")): x for x in (parse_json(again.get("text") or "").get("shots") or [])
                        if isinstance(x, dict)} if again.get("status") == "OK" else {}
            record[f"recheck_call{'' if round_no == 1 else f'_round{round_no}'}"] = {
                k: again.get(k) for k in ("status", "http_status", "retries", "usage", "error")}
            fixed_again = lens_gaze_findings({"shots": [by_id[r["shot_id"]] for r in swapped]}, env)
            record["credits"]["physics"] = round(record["credits"].get("physics", 0.0) + spent, 3)
            for r in swapped:
                verdict = verdicts.get(r["shot_id"])
                if verdict is None and again.get("status") != "OK":
                    r["outcome"] = "REPAIRED"  # the re-check itself failed: keep the edit the reviewer asked for
                    r["recheck"] = "RECHECK_UNAVAILABLE"
                elif verdict is not None and verdict.get("ok") and r["shot_id"] not in fixed_again \
                        and r["shot_id"] not in still_impossible:
                    r["outcome"], r["recheck"] = "REPAIRED", _clean(verdict.get("note"), 160)
                else:
                    r["outcome"] = "REVERTED" if revert(r, originals) else "REVERT_FAILED"
                    r["recheck"] = (f"IMPOSSIBLE: {still_impossible[r['shot_id']]['problem']}"
                                    if r["shot_id"] in still_impossible
                                    else _clean((verdict or {}).get("note"), 160) or (
                                        "STILL_LOOKS_AT_LENS" if r["shot_id"] in fixed_again else "NOT_CONFIRMED"))
        repairs.extend(this_round)
        # STATE_LEDGER: a start-state / gaze edit the re-check did not confirm gets one more ledger edit (<= 2)
        left = cap - sum(v for k, v in record["credits"].items() if k != "total")
        retry_ids = [r["shot_id"] for r in this_round if r["outcome"] in ("REVERTED", "IMAGE_FAILED")
                     and set(r.get("classes") or []) & set(STATE_CLASSES)]
        notes = {r["shot_id"]: r.get("recheck") or "" for r in this_round}
        planned = [{**row, "fix": _clean(f"{row.get('fix') or ''} {notes.get(row['shot_id'], '')}", 300)}
                   for row in planned if row["shot_id"] in retry_ids][:int(max(0.0, left) // IMAGE_CREDITS)]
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
