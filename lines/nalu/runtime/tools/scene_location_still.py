#!/usr/bin/env python3
"""SCENE_LOCATION_STILL_V1 -- one people-free location still per scene place, made in S5 (owner-approved small cost).

Device 1101 E24 (2026-11-23): every unit of a teahouse / rouge-shop / boat episode rendered the series' standing
"mountain gate and spirit fields"; VU-004 jumped from the teahouse interior to the field inside one clip.  H3 had no
picture of the scene's place beside the opening frame: the NALU line never produces the stage-3(a) location plate
(``asset_library.assets.scenes`` stays empty, the keyframes draw on the topology render), so
``scene_location_lock.location_reference_for_unit`` only ever found a same-scene keyframe -- and none at all for a
unit whose cast differs from the scene's other shots.

This module closes that gap with the existing image path (tools/hopsapi_image_client, the durable transaction store
the budget ledger reads):

* ``plan``   (free)  one row per scene LOCATION that has neither a LOCKED stage-3(a) plate nor a READY still: the
                     source is the scene's Q1-admitted keyframe showing the fewest people (earliest first);
* ``generate`` (paid, run by S5 through ``Ctx.paid_step`` after Q1 + start-frame evidence) one image-to-image
                     request per row: "this exact place with every person removed".  Durable intent before the POST,
                     never resent after a lost response, at most ``MAX_ATTEMPTS`` creates per location (the first + the
                     existing one-redo rule for an uncharged failure).  The still is normalised to the episode aspect (9:16, or 16:9 in a landscape series) and registered
                     in ``<runtime>/preproduction/<EP>/scene_location_stills/scene_location_stills.json`` (sha-bound).

``registered_still`` is what the H3 compile (build_nalu_preproduction._locked_scene_plate) reads: the LOCKED plate
wins, else the READY still, else the scene keyframe fallback.  Cost: gpt-image-2 at the per-image planning rate
(~1.2 credits) per location -- one to three per episode.  Never blocks S5: any failure leaves the unit on the
keyframe fallback exactly as before.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))
import scene_location_lock as _sll  # noqa: E402
import render_style as _render_style  # noqa: E402  (episode frame aspect words, 2026-12-02)

SCHEMA = "nalu.scene_location_stills.v1"
POLICY = "SCENE_LOCATION_STILL_V1"
DIRNAME = "scene_location_stills"
REGISTRY_NAME = "scene_location_stills.json"
IMAGE_STORE_DIRNAME = "giggle_submit_transactions"  # the store nalu_budget_ledger reads (provider_cost_credits)
TASK_PREFIX = "scene_location_still"
MAX_ATTEMPTS = 2
DEFAULT_WAIT_SECONDS = 300.0
POLL_SECONDS = 6.0
READY = "READY"
ROLE = "SCENE_LOCATION_STILL"


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read_json(path: Path, default: Any = None) -> Any:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def atomic_json(path: Path, payload: Any) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".part")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def stills_dir(runtime_root: Path | str, episode: str) -> Path:
    return Path(runtime_root) / "preproduction" / episode / DIRNAME


def registry_path(runtime_root: Path | str, episode: str) -> Path:
    return stills_dir(runtime_root, episode) / REGISTRY_NAME


def safe_key(location_id: str) -> str:
    return "".join(ch if ch.isalnum() or ch in "-_" else "-" for ch in str(location_id)).strip("-") or "LOC"


def _ready_path(row: Any) -> Path | None:
    if not isinstance(row, dict) or row.get("status") != READY:
        return None
    path = Path(str(row.get("path") or ""))
    if path.is_file() and row.get("sha256") and sha256_file(path) == row["sha256"]:
        return path
    return None


def _series_rows(location_id: str, *, episode: str, runtime_root: Path | str) -> list[dict[str, Any]]:
    """This episode's registry row of ``location_id`` first, then the other episodes' of the series (newest first)."""
    base = Path(runtime_root) / "preproduction"
    episodes = [episode] + sorted((p.name for p in base.iterdir() if p.is_dir() and p.name != episode),
                                  reverse=True) if base.is_dir() else [episode]
    out = []
    for ep in episodes:
        row = ((read_json(registry_path(runtime_root, ep), {}) or {}).get("locations") or {}).get(str(location_id))
        if isinstance(row, dict):
            out.append(row)
    return out


def registered_still(location_id: str, *, episode: str, runtime_root: Path | str) -> Path | None:
    """The READY still of ``location_id`` whose bytes still match the registry sha; None otherwise.  ACTION_COVERAGE_V1
    (2026-12-09): one still per location per SERIES -- another episode's READY still of the same location is reused,
    so a recurring room is made once and every episode shows the same room."""
    for row in _series_rows(location_id, episode=episode, runtime_root=runtime_root):
        path = _ready_path(row)
        if path is not None:
            return path
    return None


def _locked_plate(library: dict[str, Any], location_id: str) -> bool:
    scenes = ((library or {}).get("assets") or {}).get("scenes") or {}
    row = scenes.get(location_id) or next(
        (r for r in scenes.values() if isinstance(r, dict)
         and location_id in {str(r.get(k) or "") for k in ("location_id", "contract_asset_id", "entity_id")}), {})
    if not isinstance(row, dict) or row.get("status") != "LOCKED" or (row.get("qa") or {}).get("status") != "PASS":
        return False
    # a row locked on the top-down topology diagram (library_lock_non_plate) is no plate: the location still is made
    return any(isinstance(a, dict) and Path(str(a.get("path") or "")).is_file() and not _sll.is_topology_diagram(a)
               for a in row.get("artifacts") or [])


def plan(editorial: dict[str, Any], keyframe_dir: Path, *, episode: str, runtime_root: Path | str,
         library: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Locations that need a still, with their source keyframe.  Pure apart from reading files.  A location with a
    LOCKED plate or a READY still, or whose scenes have no keyframe on disk yet, gets no row."""
    by_location: dict[str, dict[str, Any]] = {}
    for index, shot in enumerate(editorial.get("shots") or []):
        if not isinstance(shot, dict):
            continue
        spec = shot.get("prompt_spec") if isinstance(shot.get("prompt_spec"), dict) else {}
        location = str(((spec.get("space") or {}) if isinstance(spec.get("space"), dict) else {}).get("location") or "")
        if not location or location.upper() in {"UNKNOWN_LOCATION", "UNSPECIFIED"}:
            continue
        frame = _sll._latest_keyframe(Path(keyframe_dir), str(shot.get("shot_id") or ""))
        row = by_location.setdefault(location, {"location_id": location, "scene_ids": [], "candidates": []})
        scene = str(shot.get("scene_id") or "")
        if scene and scene not in row["scene_ids"]:
            row["scene_ids"].append(scene)
        if frame is not None:
            row["candidates"].append((len(_sll._visible_ids(spec)), index, str(shot.get("shot_id")), frame, spec))
    out = []
    for location, row in by_location.items():
        if _locked_plate(library or {}, location) or registered_still(location, episode=episode,
                                                                       runtime_root=runtime_root):
            continue
        if not row["candidates"]:
            continue
        people, _, shot_id, frame, spec = sorted(row["candidates"], key=lambda c: (c[0], c[1]))[0]
        pieces = required_set_pieces(location, episode=episode, runtime_root=runtime_root)
        out.append({"location_id": location, "scene_ids": row["scene_ids"], "source_shot_id": shot_id,
                    **({"set_pieces": pieces} if pieces else {}),
                    "source_keyframe": str(frame), "source_keyframe_sha256": sha256_file(frame),
                    "people_in_source": people, "location_words": _location_words(spec),
                    **({"plate_en": _plate_en(editorial, row["scene_ids"])} if _plate_en(editorial, row["scene_ids"])
                       else {})})
    return out


#: a still made from text before any keyframe of its location exists (owner 2026-12-09, Mac line L03 E02)
SOURCE_TEXT = "TEXT_BEFORE_KEYFRAMES"
#: STILL_SET_PIECES_V1 (Mac line L02 E04, 2026-12-09): the series-reused still of the Yiguan west wall (made in E03
#: from a keyframe that showed only lantern-lit steps) had no red pillar and no wall gap; E04's script kicks Lu Jingye
#: into "the redwood pillar", so every pull-back wide invented a new wall around a pillar (6 backdrops in one scene).
#: The still must show every fixed set piece the episode's script uses for the place (the writer's set_pieces,
#: asset_requirements key_fixed_elements); a reused still that lacks one is refreshed ONCE per episode (Img2Img from
#: the old still: the same room with the missing pieces added).  A failed refresh keeps the old still (never a block).
SOURCE_FEATURE_REFRESH = "SET_PIECE_REFRESH"
MAX_SET_PIECES = 8


_PLACEHOLDER_PIECE = re.compile(r"固定参照物|[｜|]|\b(?:LOC|CHAR|PROP)-[A-Z0-9-]+")


def required_set_pieces(location_id: str, *, episode: str, runtime_root: Path | str) -> list[str]:
    """The fixed set pieces this episode's script uses at ``location_id`` (asset_requirements key_fixed_elements of
    the place's establishing reference), in the writer's order, at most MAX_SET_PIECES; [] when unknown."""
    data = read_json(Path(runtime_root) / "preproduction" / episode / "asset_requirements.json", {}) or {}
    found: list[str] = []

    def specs(node: Any, depth: int = 0):
        if depth > 4:
            return
        if isinstance(node, dict):
            if isinstance(node.get("specification"), dict):
                yield node["specification"]
            for value in node.values():
                if isinstance(value, (dict, list)):
                    yield from specs(value, depth + 1)
        elif isinstance(node, list):
            for value in node:
                yield from specs(value, depth + 1)

    for spec in specs(data):
        if str(spec.get("location_id") or "") != str(location_id):
            continue
        for item in spec.get("key_fixed_elements") or []:
            text = str(item or "").strip()
            # extend_global_space_map's stand-in 「<label>｜固定参照物」 (a place with no authored set pieces, Mac line
            # L03 E04 2026-12-09) and bare entity ids are no set piece: they triggered a useless refresh
            if _PLACEHOLDER_PIECE.search(text):
                continue
            if text and text not in found:
                found.append(text)
    return found[:MAX_SET_PIECES]


def set_pieces_clause(pieces: list[str]) -> str:
    return ("" if not pieces else " The plate must clearly show every one of these fixed set pieces of the place, each "
            "fully visible in the frame: " + "; ".join(pieces) + ".")


def _still_set_pieces(location_id: str, *, episode: str, runtime_root: Path | str) -> list[str] | None:
    """The set pieces the READY still in use was made to show (None: made before STILL_SET_PIECES_V1, unknown)."""
    for row in _series_rows(location_id, episode=episode, runtime_root=runtime_root):
        if _ready_path(row) is not None:
            pieces = row.get("set_pieces")
            return [str(x) for x in pieces] if isinstance(pieces, list) else None
    return None


def refresh_rows(editorial: dict[str, Any], keyframe_dir: Path, *, episode: str, runtime_root: Path | str,
                 library: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """STILL_SET_PIECES_V1: places whose READY (usually series-reused) still lacks a set piece this episode's script
    uses -- one Img2Img refresh per place per episode, only before any keyframe of the place exists (a refresh after
    keyframes would change the room under them).  A LOCKED library plate is never refreshed here."""
    by_location: dict[str, dict[str, Any]] = {}
    for shot in editorial.get("shots") or []:
        if not isinstance(shot, dict):
            continue
        spec = shot.get("prompt_spec") if isinstance(shot.get("prompt_spec"), dict) else {}
        location = str(((spec.get("space") or {}) if isinstance(spec.get("space"), dict) else {}).get("location") or "")
        if not location or location.upper() in {"UNKNOWN_LOCATION", "UNSPECIFIED"}:
            continue
        row = by_location.setdefault(location, {"scene_ids": [], "spec": spec, "has_keyframe": False,
                                                "first_shot_id": str(shot.get("shot_id") or "")})
        scene = str(shot.get("scene_id") or "")
        if scene and scene not in row["scene_ids"]:
            row["scene_ids"].append(scene)
        if _sll._latest_keyframe(Path(keyframe_dir), str(shot.get("shot_id") or "")) is not None:
            row["has_keyframe"] = True
    own = (read_json(registry_path(runtime_root, episode), {}) or {}).get("locations") or {}
    out = []
    for location, row in by_location.items():
        if row["has_keyframe"] or _locked_plate(library or {}, location):
            continue
        if str((own.get(location) or {}).get("source") or "") == SOURCE_FEATURE_REFRESH:
            continue  # once per place per episode, whatever its outcome
        still = registered_still(location, episode=episode, runtime_root=runtime_root)
        needed = required_set_pieces(location, episode=episode, runtime_root=runtime_root)
        if still is None or not needed:
            continue
        have = _still_set_pieces(location, episode=episode, runtime_root=runtime_root)
        missing = [p for p in needed if p not in (have or [])]
        if not missing:
            continue
        out.append({"location_id": location, "scene_ids": row["scene_ids"], "source": SOURCE_FEATURE_REFRESH,
                    "source_shot_id": row["first_shot_id"], "source_keyframe": str(still),
                    "source_keyframe_sha256": sha256_file(still), "location_words": _location_words(row["spec"]),
                    "set_pieces": needed, "missing_set_pieces": missing})
    return out


def refresh_prompt(row: dict[str, Any]) -> str:
    place = f" The place is the {row['location_words']}." if row.get("location_words") else ""
    return ("Edit this image: keep exactly the same place -- the same architecture, walls, floor, materials, light, "
            "time of day and camera position -- and add the fixed set pieces it is missing so that they stand in this "
            "same place, clearly visible: " + "; ".join(row.get("missing_set_pieces") or []) + "." + place
            + set_pieces_clause(row.get("set_pieces") or [])
            + " Change nothing else. No people, no figures, no hands or body parts, no reflections of people, no text, "
            "letters, captions or logos. Keep the period of the place exactly as shown; add no modern object. Keep "
            "the image's own visual style and light.")


def plan_first(editorial: dict[str, Any], keyframe_dir: Path, *, episode: str, runtime_root: Path | str,
               library: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """LOCATION_STILL_FIRST (owner 2026-12-09, Mac line L03 E02): the locations whose still must exist BEFORE the
    keyframe batch -- no LOCKED plate, no READY still in the series, and no keyframe on disk for any of its shots yet
    (one that has a keyframe goes the image-to-image :func:`plan` path).  On a first S5 run the keyframes of one batch
    cannot see each other, so each re-invented the room (red-black club room, grey office, bar, EXIT room); a
    text-made people-free still of the place, made first, is the scene slot of every keyframe and every H3 unit.
    The row carries the scene's own words (place, light, palette, the scene's first-frame state, its fixed set
    pieces); ``source_keyframe`` is empty (Txt2Img).  Pure apart from reading files."""
    by_location: dict[str, dict[str, Any]] = {}
    for shot in editorial.get("shots") or []:
        if not isinstance(shot, dict):
            continue
        spec = shot.get("prompt_spec") if isinstance(shot.get("prompt_spec"), dict) else {}
        location = str(((spec.get("space") or {}) if isinstance(spec.get("space"), dict) else {}).get("location") or "")
        if not location or location.upper() in {"UNKNOWN_LOCATION", "UNSPECIFIED"}:
            continue
        row = by_location.setdefault(location, {"location_id": location, "scene_ids": [], "specs": [],
                                                "has_keyframe": False, "first_shot_id": str(shot.get("shot_id") or "")})
        scene = str(shot.get("scene_id") or "")
        if scene and scene not in row["scene_ids"]:
            row["scene_ids"].append(scene)
        row["specs"].append(spec)
        if _sll._latest_keyframe(Path(keyframe_dir), str(shot.get("shot_id") or "")) is not None:
            row["has_keyframe"] = True
    out = []
    for location, row in by_location.items():
        if row["has_keyframe"] or _locked_plate(library or {}, location) or \
                registered_still(location, episode=episode, runtime_root=runtime_root):
            continue
        spec = row["specs"][0]
        pieces = required_set_pieces(location, episode=episode, runtime_root=runtime_root)
        out.append({"location_id": location, "scene_ids": row["scene_ids"], "source": SOURCE_TEXT,
                    **({"set_pieces": pieces} if pieces else {}),
                    "source_shot_id": row["first_shot_id"], "source_keyframe": "", "source_keyframe_sha256": "",
                    "location_words": _location_words(spec), "place_zh": _place_zh(row["specs"]),
                    **({"open_place": _open_kind(row["specs"])} if _open_kind(row["specs"]) else {}),
                    **({"plate_en": _plate_en(editorial, row["scene_ids"])} if _plate_en(editorial, row["scene_ids"])
                       else {})})
    return out


def _location_kind_module() -> Any:
    try:
        engine = Path(os.environ.get("QINGSHAN_ENGINE_ROOT") or Path(__file__).resolve().parents[4])
        if str(engine) not in sys.path:
            sys.path.insert(0, str(engine))
        from tools import location_kind  # noqa: PLC0415  OPEN_LOCATION_WORDING_V1
        return location_kind
    except Exception:  # noqa: BLE001
        return None


#: EXTERIOR_LOCATION_STILL_V1: an authored location kind that says the place is outdoors / indoors
_KIND_OUT = re.compile(r"EXT|OUTDOOR|OUTSIDE|OPEN|室外|户外|外景", re.I)
_KIND_IN = re.compile(r"INT(?:ERIOR)?\b|INDOOR|INSIDE|室内|内景", re.I)
_VEHICLE = re.compile(r"\b(?:cars?|vehicles?|cab|taxi|carriages?|wagons?|coach|bus|van|truck|train|boat|ship|yacht)\b",
                      re.I)


def _open_kind(specs: list[dict[str, Any]]) -> str:
    """EXTERIOR_LOCATION_STILL_V1 (US cartoon "Ransom of Red Chief" E01 2026-12-15: the location still of LOC-HILL-PATH
    -- "a gravel and dry-grass path climbing a wooded hill two miles outside town" -- asked for "the whole room -- its
    walls, floor, doors and windows" plus the series' town materials, and the street at Dorset Lane was drawn as a
    room).  "OUTDOOR" / "VEHICLE" when the location's own id, authored kind or English words name an open place (the
    shared OPEN_LOCATION_WORDING_V1 test), else "" (a room, the wording unchanged)."""
    spec = specs[0] if specs else {}
    space = spec.get("space") if isinstance(spec.get("space"), dict) else {}
    words = " ".join(str(space.get(k) or "") for k in ("location_en", "location_description_en", "subspace_en"))
    kind = " ".join(str(space.get(k) or "") for k in ("location_kind", "kind", "interior_exterior")).strip()
    if kind and _KIND_IN.search(kind):
        return ""
    lk = _location_kind_module()
    is_open = (str(space.get("location") or "").strip().upper().endswith("-EXT")
               or bool(kind and _KIND_OUT.search(kind))
               or bool(lk is not None and lk.open_location_text(words)))
    if not is_open:
        return ""
    return "VEHICLE" if _VEHICLE.search(words) and not (lk is not None and lk.OUTSIDE_OF.search(words)) else "OUTDOOR"


def _place_zh(specs: list[dict[str, Any]]) -> str:
    """The scene's own words for its place (no person, no action): light, palette, time / weather, the first-frame
    state of the room and its atmosphere -- what a keyframe of the scene would say about the room.  An open place
    (EXTERIOR_LOCATION_STILL_V1) keeps its own description: no 材质细节 (the series' town / interior materials
    contradicted a wooded hill path, US cartoon E01 2026-12-15) and no "room" label."""
    spec = specs[0] if specs else {}
    open_place = bool(_open_kind(specs))
    state = spec.get("scene_state") if isinstance(spec.get("scene_state"), dict) else {}
    design = spec.get("visual_design") if isinstance(spec.get("visual_design"), dict) else {}
    life = state.get("ambient_life") if isinstance(state.get("ambient_life"), dict) else {}
    parts = []
    for label, value in (("时间", state.get("time")), ("天气", state.get("weather")), ("光线", state.get("lighting")),
                         ("主色", state.get("palette")),
                         ("场景起始状态" if open_place else "房间起始状态", life.get("first_frame_state")),
                         ("空气与质感", design.get("atmosphere"))):
        text = str(value or "").strip()
        if text and text.lower() not in {"none", "null", "unspecified"}:
            parts.append(f"{label}：{text}")
    detail = design.get("material_detail")
    if isinstance(detail, list) and detail and not open_place:
        parts.append("材质细节：" + "、".join(str(x) for x in detail[:6] if str(x).strip()))
    return "；".join(parts)


def first_still_prompt(row: dict[str, Any], *, anime: bool = False, anime_look: str | None = None) -> str:
    """The Txt2Img prompt of a still made before any keyframe: the place in the series' look, eye-level, empty."""
    place = row.get("location_words") or row.get("location_id") or "the place"
    style = (_render_style.look_text("LOCATION_OUTPUT_ZH", anime_look) if anime else
             "Photographic live-action film still, real materials and real light, natural colour grade.")
    # EXTERIOR_LOCATION_STILL_V1 (US cartoon E01 2026-12-15): an open place is never asked for a room
    whole = {"OUTDOOR": " showing the whole place out in the open -- the ground underfoot, the sky, the surrounding "
                        "landmarks and fixed set pieces, its light and time of day -- from a normal standing camera "
                        "height; outdoors, no room, no walls or ceiling around the camera.",
             "VEHICLE": " showing the whole place as described -- the vehicle, its seats and windows and what is seen "
                        "through them, its light and time of day -- from a normal camera height; no room around it."
             }.get(str(row.get("open_place") or ""),
                   " showing the whole room -- its walls, floor, doors and windows, fixed furniture and set dressing, "
                   "its light sources and time of day -- from a normal standing camera height.")
    return ("An empty location plate for a vertical short drama: one wide eye-level view of the " + str(place)
            + whole
            + (f" Scene facts: {row['place_zh']}." if row.get("place_zh") else "")
            + (f" {row['plate_en']}" if row.get("plate_en") else "")
            + set_pieces_clause(row.get("set_pieces") or [])  # STILL_SET_PIECES_V1
            + " " + style
            + " No people, no figures, no hands or body parts, no reflections of people, no text, letters, captions,"
            " signs with words or logos; not a map, floor plan, diagram or drawing with lines or labels.")


def _location_words(spec: dict[str, Any]) -> str:
    try:
        engine = Path(os.environ.get("QINGSHAN_ENGINE_ROOT") or Path(__file__).resolve().parents[4])
        if str(engine) not in sys.path:
            sys.path.insert(0, str(engine))
        from tools.h3_director_prompt_v2 import scene_location_words  # noqa: PLC0415
        words = scene_location_words({"ordered_prompt_specs": [spec]})
    except Exception:  # noqa: BLE001
        words = ""
    return "" if any("㐀" <= ch <= "鿿" for ch in words) else words


def _plate_en(editorial: dict[str, Any], scene_ids: list[str]) -> str:
    """CONTINUITY_V1 STATE_LEDGER: the scene's empty-plate brief (no movable props, doors in their default state)."""
    for shot in editorial.get("shots") or []:
        spec = shot.get("prompt_spec") if isinstance(shot, dict) and isinstance(shot.get("prompt_spec"), dict) else {}
        block = spec.get("continuity") if isinstance(spec.get("continuity"), dict) else {}
        if block.get("plate_en") and str(shot.get("scene_id") or "") in scene_ids:
            return str(block["plate_en"])
    return ""


def still_prompt(row: dict[str, Any]) -> str:
    place = f" The place is the {row['location_words']}." if row.get("location_words") else ""
    return ("Edit this image: show exactly the same place -- the same architecture, furniture, set dressing, materials, "
            "light, time of day and camera position -- with every person removed, as an empty location plate." + place
            + (f" {row['plate_en']}" if row.get("plate_en") else "")
            + set_pieces_clause(row.get("set_pieces") or [])  # STILL_SET_PIECES_V1
            + " No people, no figures, no hands or body parts, no reflections of people, no text, letters, captions or "
            "logos. Keep the period of the place exactly as shown; add no modern object. Keep the image's own visual "
            "style and light.")


def _attempt_finished(tx: dict[str, Any]) -> str | None:
    """FAILED_UNCHARGED (a redo may follow), LOST (never resend) or None (bound / in progress)."""
    state = str(tx.get("state") or "")
    if state == "NOT_CHARGED_RETRYABLE":
        return "FAILED_UNCHARGED"
    if state == "SUBMITTED_TASK_ID_BOUND":
        remote = str(tx.get("remote_terminal_state") or tx.get("provider_remote_status") or "").lower()
        if remote in ("failed", "cancelled") and not tx.get("provider_cost_credits"):
            return "FAILED_UNCHARGED"
        return None
    return "LOST"


def _normalise_landed(client: Any, out_path: Path, aspect: str) -> None:
    """Crop the landed image to the episode aspect: 9:16 as before; 16:9 for a landscape episode (2026-12-02)."""
    if aspect == "9:16":
        client.normalise_portrait_9_16(out_path, square_cover=True)  # SQUARE_COVER_CROP_V1
    else:
        client.normalise_to_aspect(out_path, aspect, square_cover=True)


def _poll(client: Any, tx_path: Path, out_path: Path, *, wait_seconds: float,
          sleep: Callable[[float], None], clock: Callable[[], float], aspect: str = "9:16") -> dict[str, Any]:
    tx = read_json(tx_path, {}) or {}
    task_id = str(tx.get("task_id") or "")
    deadline = clock() + max(0.0, wait_seconds)
    while True:
        try:
            status = client.query_task(task_id)
        except Exception as exc:  # noqa: BLE001 -- a GET; the next S5 run polls again
            return {"status": "PENDING", "task_id": task_id, "error": type(exc).__name__}
        remote = str(status.get("remote_status") or "unknown")
        if remote == "completed" and status.get("urls"):
            client.record_settlement(tx_path, task_id, status, now=utc_now())
            try:
                landed = client.download_image(status["urls"][0], out_path)
            except Exception as exc:  # noqa: BLE001 -- paid: retry the download next run
                return {"status": "DOWNLOAD_PENDING", "task_id": task_id, "error": str(exc)[:200]}
            try:
                _normalise_landed(client, out_path, aspect)
            except Exception:  # noqa: BLE001 -- a non-9:16 still is still a usable background reference
                pass
            tx = read_json(tx_path, {}) or {}
            return {"status": READY, "task_id": task_id, "sha256": sha256_file(out_path),
                    "cost_credits": tx.get("provider_cost_credits"), "landed": landed}
        if remote in ("failed", "cancelled"):
            client.record_settlement(tx_path, task_id, status, now=utc_now())
            return {"status": "TASK_FAILED", "task_id": task_id, "error": str(status.get("error") or "")[:200]}
        if clock() >= deadline:
            return {"status": "PENDING", "task_id": task_id, "remote_status": remote}
        sleep(POLL_SECONDS)


def generate_one(row: dict[str, Any], registry: dict[str, Any], *, client: Any, engine_root: Path,
                 out_dir: Path, episode: str, wait_seconds: float = DEFAULT_WAIT_SECONDS,
                 sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.monotonic,
                 save: Callable[[], None] = lambda: None, prompt: str | None = None, task_key: str | None = None,
                 out_path: Path | None = None, intent_extra: dict[str, Any] | None = None,
                 reference_paths: list[Path | str] | None = None,
                 aspect_ratio: str | None = None) -> dict[str, Any]:
    """Resume / submit / poll one location.  ``registry`` is mutated (the caller persists it via ``save``).

    ``prompt`` / ``task_key`` / ``out_path`` / ``intent_extra`` let another single-image Img2Img job reuse the same
    durable path (burn_clean_start_frame.py, 2026-11-27); omitted, everything is exactly the location still.
    ``reference_paths`` (storyboard_review.py, 2026-11-30): the images sent, in order (default: the source keyframe
    alone); their shas are bound into the fingerprint and the intent.
    ``aspect_ratio`` (2026-12-02): the frame requested and landed; default the episode's recorded aspect (9:16 unless
    the series is landscape)."""
    aspect = _render_style.frame_aspect(aspect_ratio or _render_style.episode_aspect(episode))
    if not reference_paths and not row.get("source_keyframe"):
        refs, ref_shas = [], []  # LOCATION_STILL_FIRST: Txt2Img, made before any keyframe of the place
    else:
        refs = [Path(str(r)) for r in reference_paths] if reference_paths else [Path(row["source_keyframe"])]
        ref_shas = ([row["source_keyframe_sha256"]] if not reference_paths
                    else [sha256_file(r) for r in refs])
    location = row["location_id"]
    entry = registry.setdefault("locations", {}).setdefault(location, {"attempts": []})
    entry.update({k: row[k] for k in ("scene_ids", "source_shot_id", "source_keyframe", "source_keyframe_sha256")})
    if row.get("source"):
        entry["source"] = row["source"]
    if isinstance(row.get("set_pieces"), list):  # STILL_SET_PIECES_V1: what this still was made to show
        entry["set_pieces"] = list(row["set_pieces"])
    out_path = Path(out_path) if out_path is not None else out_dir / f"{episode}_{safe_key(location)}_LOCATION_STILL.png"
    attempts = entry["attempts"]
    if attempts:
        tx_path = Path(attempts[-1]["transaction"])
        finished = _attempt_finished(read_json(tx_path, {}) or {})
        if finished is None:
            result = _poll(client, tx_path, out_path, wait_seconds=wait_seconds, sleep=sleep, clock=clock,
                           aspect=aspect)
            if result["status"] != "TASK_FAILED":
                if result["status"] == READY:
                    entry.update({"status": READY, "path": str(out_path), "sha256": result["sha256"],
                                  "cost_credits": result.get("cost_credits"), "ready_at": utc_now()})
                else:
                    entry["status"] = "SUBMITTED"
                save()
                return {"location_id": location, **result}
            finished = "FAILED_UNCHARGED"
        attempts[-1]["outcome"] = finished
        if finished == "LOST":
            entry["status"] = "RESPONSE_LOST"
            save()
            return {"location_id": location, "status": "RESPONSE_LOST",
                    "note": "no idempotency key: never resent; reconcile on the HopsAPI console"}
        if len(attempts) >= MAX_ATTEMPTS:
            entry["status"] = "FAILED"
            save()
            return {"location_id": location, "status": "FAILED", "attempts": len(attempts)}
    attempt_no = len(attempts) + 1
    prompt = prompt or still_prompt(row)
    prompt_sha = hashlib.sha256(prompt.encode("utf-8")).hexdigest()
    task_key = task_key or f"{TASK_PREFIX}__{safe_key(location)}"
    try:
        prepared = client.prepare_request(prompt=prompt, reference_paths=[str(r) for r in refs], aspect_ratio=aspect,
                                          task_key=task_key)
    except Exception as exc:  # noqa: BLE001 -- pre-intent: nothing POSTed, nothing charged
        return {"location_id": location, "status": "PREPARE_FAILED", "error": f"{type(exc).__name__}: {str(exc)[:200]}"}
    fingerprint = hashlib.sha256(json.dumps({"task": task_key, "prompt_sha256": prompt_sha, "attempt": attempt_no,
                                             "reference_sha256": ref_shas,
                                             "model": getattr(client, "serving_model", lambda: client.MODEL)(),
                                             "resolution": prepared["resolution"]},
                                            sort_keys=True).encode("utf-8")).hexdigest()
    tx_path = Path(engine_root) / "workflow" / "tasks" / IMAGE_STORE_DIRNAME / episode / f"{task_key}__{fingerprint[:16]}.json"
    intent = {
        "schema": "qingshan.giggle_submit_transaction.v1", "episode": episode, "task_key": task_key,
        "attempt_id": str(uuid.uuid4()), "submission_fingerprint": fingerprint, "state": "INTENT_RECORDED",
        "intent_recorded_at": utc_now(), "model": getattr(client, "LOGICAL_MODEL", client.MODEL),
        "prompt_sha256": prompt_sha, "reference_image_sha256s": ref_shas,
        "endpoint": "hopsapi:/router/task/create", "retry_guard": "DO_NOT_RESUBMIT_UNTIL_LEDGER_RECONCILED",
        **({"scene_location_still": True, "location_id": location} if intent_extra is None else dict(intent_extra)),
        "still_attempt": attempt_no, **client.intent_fields(prepared),
    }
    atomic_json(tx_path, intent)
    attempts.append({"attempt": attempt_no, "transaction": str(tx_path), "intent_recorded_at": intent["intent_recorded_at"]})
    entry.update({"status": "SUBMITTING", "prompt": prompt, "prompt_sha256": prompt_sha})
    save()  # durable before the POST
    previous = os.environ.get("QINGSHAN_DURABLE_SUBMITTER_CONTEXT")
    os.environ["QINGSHAN_DURABLE_SUBMITTER_CONTEXT"] = "1"
    try:
        response = client.create_image_task(prepared["payload"])
    except client.hops.HopsapiNotCharged as exc:
        intent.update({"state": "NOT_CHARGED_RETRYABLE", "credit_status": "NOT_CHARGED_RETRYABLE",
                       "response_received_at": utc_now(), "error": str(exc)[:500],
                       "retry_guard": "RETRY_ALLOWED_NEW_ATTEMPT"})
        atomic_json(tx_path, intent)
        attempts[-1]["outcome"] = "FAILED_UNCHARGED"
        entry["status"] = "SUBMIT_DECLINED"
        save()
        return {"location_id": location, "status": "SUBMIT_DECLINED", "error": str(exc)[:200]}
    except (Exception, SystemExit) as exc:  # noqa: BLE001 -- may have been charged: never resend
        intent.update({"state": "RESPONSE_LOST_PENDING_LEDGER_RECONCILIATION", "error": str(exc)[:500],
                       "response_lost_at": utc_now(),
                       "operator_note": "HopsAPI has no idempotency key: check the console before any new POST"})
        atomic_json(tx_path, intent)
        attempts[-1]["outcome"] = "LOST"
        entry["status"] = "RESPONSE_LOST"
        save()
        return {"location_id": location, "status": "RESPONSE_LOST", "transaction": str(tx_path)}
    finally:
        if previous is None:
            os.environ.pop("QINGSHAN_DURABLE_SUBMITTER_CONTEXT", None)
        else:
            os.environ["QINGSHAN_DURABLE_SUBMITTER_CONTEXT"] = previous
    intent.update({"state": "SUBMITTED_TASK_ID_BOUND", "task_id": str(response["task_id"]),
                   "provider_response": response, "response_recorded_at": utc_now()})
    atomic_json(tx_path, intent)
    entry["status"] = "SUBMITTED"
    save()
    result = _poll(client, tx_path, out_path, wait_seconds=wait_seconds, sleep=sleep, clock=clock,
                           aspect=aspect)
    if result["status"] == READY:
        entry.update({"status": READY, "path": str(out_path), "sha256": result["sha256"],
                      "cost_credits": result.get("cost_credits"), "ready_at": utc_now()})
        save()
    return {"location_id": location, **result}


def _image_client(engine_root: Path):
    if str(engine_root) not in sys.path:
        sys.path.insert(0, str(engine_root))
    from tools import hopsapi_image_client  # noqa: PLC0415
    return hopsapi_image_client


# =========================================================================== SCENE_CHUNK angle plates
#: SCENE_CHUNK (tools/h3_scene_chunk.py, lab E20 v4 2026-11-30): beside the empty master, each location gets a small
#: set of angle plates -- gpt-image-2 edits of the master from other camera positions, consistency-checked by a VLM
#: (the v4 reverse plate invented a pillar and an arch and was rejected).  A chunk only plans shots toward a covered
#: direction and names "the same room as <Picture n>" in every shot.  ``NALU_PLATE_ANGLES`` (comma list) overrides.
ANGLE_ROLE = "SCENE_ANGLE_PLATE"
DEFAULT_ANGLES = ("SIDE", "CLOSE")
ANGLE_COMMON = (" It is exactly the same room as image 1: the same walls, floor and ceiling materials, the same fixed "
                "furniture, the same doors and windows, the same light sources, light and colour.  Do not add any "
                "architecture that image 1 does not show (no new pillars, arches, doors, windows or walls).  Empty: no "
                "people, no hands, no movable objects except what image 1 shows fixed in place.  Vertical 9:16 "
                "photorealistic film still in the same style as image 1.  Nothing is written anywhere.")
#: anime-family series (render_style=anime, any look): the angle plate is a drawn frame, never "photorealistic"
_ANGLE_PHOTO = "photorealistic film still in the same style as image 1"
_ANGLE_DRAWN = "2D animation background frame drawn in exactly the same art style as image 1 (not photorealistic, not 3D)"


def angle_common(anime: bool = False) -> str:
    """ANGLE_COMMON (live-action, verbatim) or its anime-family wording."""
    return ANGLE_COMMON.replace(_ANGLE_PHOTO, _ANGLE_DRAWN) if anime else ANGLE_COMMON


ANGLE_PROMPTS = {
    "SIDE": ("New camera angle in the room of image 1: the camera stands at the left side of the room and looks right, "
             "across the middle of the room, at the side wall on the right of image 1's view; the far end of image "
             "1's view is just visible at the left edge, far back."),
    "REVERSE": ("New camera angle in the room of image 1: the camera stands at the far end of image 1's view and "
                "looks back toward where image 1's camera stood."),
    "CLOSE": ("New camera angle in the room of image 1: a close, slightly high view of the main work surface or table "
              "of image 1 (the main set piece in the middle of the room), the room soft behind it."),
}
CONSISTENCY_PROMPT = (
    "Image 1 is the master view of an empty film set.  Image 2 should be the SAME room from another camera angle.  "
    "Check: same wall / floor materials and colours, same fixed furniture, same light and colour temperature, nothing "
    "added that image 1 does not support (an extra pillar, arch, door, window or wall), no people, no text.  Answer "
    "ONLY JSON {\"same_room\": true|false, \"problems\": \"...\"}.")


def angle_list(environ: dict[str, str] | None = None) -> list[str]:
    env = os.environ if environ is None else environ
    raw = str(env.get("NALU_PLATE_ANGLES") or "").strip()
    picked = [a.strip().upper() for a in raw.split(",") if a.strip()] if raw else list(DEFAULT_ANGLES)
    return [a for a in picked if a in ANGLE_PROMPTS]


def angle_plates(location_id: str, *, episode: str, runtime_root: Path | str) -> dict[str, Path]:
    """{angle: path} of READY (consistency-checked) angle plates whose bytes match the registry."""
    rows = _series_rows(location_id, episode=episode, runtime_root=runtime_root)
    row = next((r for r in rows if (r.get("angles") or {})), rows[0] if rows else None)
    out: dict[str, Path] = {}
    for angle, plate in ((row or {}).get("angles") or {}).items() if isinstance(row, dict) else []:
        if not isinstance(plate, dict) or plate.get("status") != READY:
            continue
        path = Path(str(plate.get("path") or ""))
        if path.is_file() and plate.get("sha256") and sha256_file(path) == plate["sha256"]:
            out[str(angle)] = path
    return out


def angles_plan(episode: str, runtime_root: Path | str, environ: dict[str, str] | None = None) -> list[dict[str, Any]]:
    """Angle plates still owed: every location with a READY master still and no final angle row."""
    registry = read_json(registry_path(runtime_root, episode), {}) or {}
    out = []
    for location, row in (registry.get("locations") or {}).items():
        master = registered_still(location, episode=episode, runtime_root=runtime_root)
        if master is None:
            continue
        for angle in angle_list(environ):
            done = ((row.get("angles") or {}).get(angle) or {}).get("status") in (READY, "REJECTED", "FAILED",
                                                                                  "RESPONSE_LOST")
            if not done:
                out.append({"location_id": location, "angle": angle, "master": str(master),
                            "master_sha256": sha256_file(master)})
    return out


def consistency_check(master: Path, plate: Path, environ: dict[str, str] | None = None) -> dict[str, Any]:
    """VLM: is ``plate`` the same room as ``master``?  A check that cannot run never rejects."""
    try:
        import gemini_video_review as _gvr  # noqa: PLC0415
        import storyboard_review as _sbr  # noqa: PLC0415
        env = dict(os.environ if environ is None else environ)
        key, _src = _gvr.resolve_key(env)
        if not key:
            return {"status": "NOT_MEASURED", "reason": "NO_KEY"}
        answer = _sbr.call_vlm([{"text": CONSISTENCY_PROMPT}, _sbr.image_part(_sbr.jpeg_bytes(master)),
                                _sbr.image_part(_sbr.jpeg_bytes(plate))], model=_sbr.DEFAULT_MODEL, res="DEFAULT",
                               key=key, base_url=env.get("HOPSAPI_BASE_URL") or _gvr.DEFAULT_BASE_URL)
        if answer.get("status") != "OK":
            return {"status": "NOT_MEASURED", "reason": answer.get("status"), "credits": answer.get("credits")}
        verdict = _sbr.parse_json(answer.get("text") or "")
        return {"status": "PASS" if verdict.get("same_room") is True else "FAIL",
                "problems": str(verdict.get("problems") or "")[:300], "credits": answer.get("credits")}
    except Exception as exc:  # noqa: BLE001
        return {"status": "NOT_MEASURED", "reason": f"{type(exc).__name__}: {str(exc)[:160]}"}


#: PARALLEL_ANGLE_PLATES_V1 (ROAN job_da7519b5, 2026-12-23: 6 plates one after another took 941 s of S5): the plates
#: of an episode are independent edits of their masters, so they run side by side -- at most the keyframe batch's own
#: concurrency (submit_giggle_image_manifest --concurrency 6), each start staggered 2 s like the multi-pass review.
#: The same requests, the same transactions, the same consistency check; only the waiting overlaps.
ANGLE_WORKERS_ENV = "NALU_PLATE_WORKERS"
DEFAULT_ANGLE_WORKERS = 6
ANGLE_STAGGER_S = 2.0


def angle_workers(environ: dict[str, str] | None = None) -> int:
    env = os.environ if environ is None else environ
    try:
        return max(1, min(DEFAULT_ANGLE_WORKERS, int(str(env.get(ANGLE_WORKERS_ENV) or DEFAULT_ANGLE_WORKERS))))
    except ValueError:
        return DEFAULT_ANGLE_WORKERS


def generate_angles(rows: list[dict[str, Any]], registry: dict[str, Any], *, client: Any, engine_root: Path,
                    out_dir: Path, episode: str, save: Callable[[], None], wait_seconds: float = DEFAULT_WAIT_SECONDS,
                    check: Callable[[Path, Path], dict[str, Any]] = consistency_check,
                    anime: bool | None = None, workers: int | None = None,
                    sleep: Callable[[float], None] = time.sleep) -> list[dict[str, Any]]:
    """One gpt-image-2 edit of the master per (location, angle), through the durable single-image path; a READY
    plate is kept only when the consistency check does not FAIL.  Jobs run side by side (PARALLEL_ANGLE_PLATES_V1):
    each works on its own copy of its transaction row and every write to the shared registry (and its ``save``)
    happens under one lock; results come back in ``rows`` order."""
    import copy  # noqa: PLC0415
    import threading  # noqa: PLC0415
    if anime is None:
        anime = _render_style.resolve_runtime(episode) == _render_style.ANIME
    common = angle_common(anime)
    lock = threading.Lock()
    sub = registry.setdefault("angle_jobs", {})
    workers = angle_workers() if workers is None else max(1, int(workers))
    parallel = workers > 1 and len(rows) > 1

    def one(index: int, row: dict[str, Any]) -> dict[str, Any]:
        location, angle = row["location_id"], row["angle"]
        key = f"{location}#{angle}"
        with lock:
            entry = registry.setdefault("locations", {}).setdefault(location, {})
            scene_ids = list(entry.get("scene_ids") or [])
            mine: dict[str, Any] = {"locations": {key: copy.deepcopy(sub[key])} if key in sub else {}}

        def save_mine() -> None:
            with lock:
                if key in mine["locations"]:
                    sub[key] = copy.deepcopy(mine["locations"][key])
                save()

        if parallel and index:
            sleep(ANGLE_STAGGER_S * (index % workers))
        out_path = out_dir / f"{episode}_{safe_key(location)}_ANGLE_{angle}.png"
        job_row = {"location_id": key, "scene_ids": scene_ids, "source_shot_id": "",
                   "source_keyframe": row["master"], "source_keyframe_sha256": row["master_sha256"]}
        result = generate_one(job_row, mine, client=client, engine_root=engine_root, out_dir=out_dir,
                              episode=episode, wait_seconds=wait_seconds, save=save_mine,
                              prompt=ANGLE_PROMPTS[angle] + _render_style.aspect_header(
                                  common, _render_style.episode_aspect(episode)),
                              task_key=f"{TASK_PREFIX}__{safe_key(location)}__angle_{angle.lower()}",
                              out_path=out_path, intent_extra={"scene_location_angle_plate": True,
                                                               "location_id": location, "angle": angle})
        plate = {"status": result["status"], "task_id": result.get("task_id")}
        if result["status"] == READY:
            verdict = check(Path(row["master"]), out_path)
            plate.update(path=str(out_path), sha256=sha256_file(out_path), consistency=verdict,
                         status=READY if verdict.get("status") != "FAIL" else "REJECTED",
                         cost_credits=result.get("cost_credits"))
        elif result["status"] in ("PENDING", "SUBMITTED", "DOWNLOAD_PENDING"):
            plate["status"] = "SUBMITTED"
        with lock:
            if key in mine["locations"]:
                sub[key] = copy.deepcopy(mine["locations"][key])
            registry["locations"][location].setdefault("angles", {})[angle] = plate
            save()
        return {"location_id": location, "angle": angle, **plate}

    if not parallel:
        return [one(i, row) for i, row in enumerate(rows)]
    from concurrent.futures import ThreadPoolExecutor  # noqa: PLC0415
    # the submit guard env var is set once for the whole pool: each job's own set/restore then never removes it
    # while another job is between its intent and its POST
    previous = os.environ.get("QINGSHAN_DURABLE_SUBMITTER_CONTEXT")
    os.environ["QINGSHAN_DURABLE_SUBMITTER_CONTEXT"] = "1"
    try:
        with ThreadPoolExecutor(max_workers=min(workers, len(rows))) as pool:
            futures = [pool.submit(one, i, row) for i, row in enumerate(rows)]
            return [f.result() for f in futures]
    finally:
        if previous is None:
            os.environ.pop("QINGSHAN_DURABLE_SUBMITTER_CONTEXT", None)
        else:
            os.environ["QINGSHAN_DURABLE_SUBMITTER_CONTEXT"] = previous


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("command", choices=("plan", "generate", "angles-plan", "angles", "plan-first",
                                            "generate-first"))
    parser.add_argument("--episode", required=True)
    parser.add_argument("--editorial", required=True)
    parser.add_argument("--keyframe-dir", required=True)
    parser.add_argument("--runtime-root", required=True)
    parser.add_argument("--engine-root", required=True)
    parser.add_argument("--asset-library", default="")
    parser.add_argument("--max", type=int, default=3, help="at most this many new stills per run")
    parser.add_argument("--wait-seconds", type=float, default=DEFAULT_WAIT_SECONDS)
    args = parser.parse_args(argv)
    editorial = read_json(Path(args.editorial), {}) or {}
    library = read_json(Path(args.asset_library), {}) if args.asset_library else {}
    reg_path = registry_path(args.runtime_root, args.episode)
    registry = read_json(reg_path, {}) or {"schema": SCHEMA, "policy": POLICY, "episode": args.episode, "locations": {}}
    if args.command in ("angles-plan", "angles"):  # SCENE_CHUNK angle plates of every READY master
        rows = angles_plan(args.episode, args.runtime_root)[:max(0, args.max * 3)]
        if args.command == "angles-plan" or not rows:
            print(json.dumps({"schema": SCHEMA, "status": "PLANNED", "episode": args.episode, "rows": rows,
                              "images": len(rows)}, ensure_ascii=False))
            return 0
        engine = Path(args.engine_root)
        client = _image_client(engine)
        if client.resolve_image_provider().get("provider") != client.PROVIDER_HOPSAPI:
            print(json.dumps({"schema": SCHEMA, "status": "SKIPPED_PROVIDER_NOT_HOPSAPI"}))
            return 0
        out_dir = stills_dir(args.runtime_root, args.episode)
        out_dir.mkdir(parents=True, exist_ok=True)
        results = generate_angles(rows, registry, client=client, engine_root=engine, out_dir=out_dir,
                                  episode=args.episode, wait_seconds=args.wait_seconds,
                                  save=lambda: atomic_json(reg_path, registry),
                                  anime=_render_style.resolve_runtime(
                                      args.episode, runtime_root=args.runtime_root) == _render_style.ANIME)
        registry["updated_at"] = utc_now()
        atomic_json(reg_path, registry)
        print(json.dumps({"schema": SCHEMA, "status": "DONE", "episode": args.episode, "results": results},
                         ensure_ascii=False))
        return 3 if any(r.get("status") == "RESPONSE_LOST" for r in results) else 0
    pending = [loc for loc, row in (registry.get("locations") or {}).items()
               if isinstance(row, dict) and row.get("status") in {"SUBMITTING", "SUBMITTED"}]
    first = args.command in ("plan-first", "generate-first")
    rows = (plan_first if first else plan)(editorial, Path(args.keyframe_dir), episode=args.episode,
                                           runtime_root=args.runtime_root, library=library)
    if first:  # STILL_SET_PIECES_V1: a reused still missing a set piece of this episode is refreshed once, first
        rows += refresh_rows(editorial, Path(args.keyframe_dir), episode=args.episode,
                             runtime_root=args.runtime_root, library=library)
    rows = [r for r in rows if r["location_id"] not in pending][:max(0, args.max)] + \
        [r for r in rows if r["location_id"] in pending]
    if args.command in ("plan", "plan-first"):
        print(json.dumps({"schema": SCHEMA, "status": "PLANNED", "episode": args.episode, "rows": rows,
                          "images": len(rows)}, ensure_ascii=False))  # one line: Ctx.qa_json reads the tail
        return 0
    engine = Path(args.engine_root)
    client = _image_client(engine)
    provider = client.resolve_image_provider().get("provider")
    if provider != client.PROVIDER_HOPSAPI:
        print(json.dumps({"schema": SCHEMA, "status": "SKIPPED_PROVIDER_NOT_HOPSAPI", "provider": provider}))
        return 0
    out_dir = stills_dir(args.runtime_root, args.episode)
    out_dir.mkdir(parents=True, exist_ok=True)
    anime = _render_style.is_anime(_render_style.resolve_runtime(args.episode, runtime_root=args.runtime_root)) \
        if first else False
    look = _render_style.resolve_look_runtime(args.episode, runtime_root=args.runtime_root) if anime else None
    results = [generate_one(row, registry, client=client, engine_root=engine, out_dir=out_dir, episode=args.episode,
                            wait_seconds=args.wait_seconds, save=lambda: atomic_json(reg_path, registry),
                            prompt=(first_still_prompt(row, anime=anime, anime_look=look) if row.get("source") == SOURCE_TEXT else
                                    refresh_prompt(row) if row.get("source") == SOURCE_FEATURE_REFRESH else None))
               for row in rows]
    registry["updated_at"] = utc_now()
    atomic_json(reg_path, registry)
    print(json.dumps({"schema": SCHEMA, "status": "DONE", "episode": args.episode,
                      "results": [{k: r.get(k) for k in ("location_id", "status", "task_id", "cost_credits", "error")}
                                  for r in results], "registry": str(reg_path)}, ensure_ascii=False))
    # a lost create response may have been charged: a non-zero exit keeps the S5 budget reservation held
    return 3 if any(r.get("status") == "RESPONSE_LOST" for r in results) else 0


if __name__ == "__main__":
    raise SystemExit(main())
