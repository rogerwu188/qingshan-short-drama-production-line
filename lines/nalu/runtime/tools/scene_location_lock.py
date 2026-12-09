#!/usr/bin/env python3
"""SCENE_LOCATION_LOCK_V1 -- one scene, one place (pure, free, no provider call).

Line owner 2026-11-22 (JA-01 anime E08, device 1485): a three-person back-and-forth conversation where every
speaker's shots had a different background -- council hall with a banner, market with an awning, courtyard with
bunting.  The script had split the continuing conversation over scene_ids with different location_ids (the S1 check
for that is ``script_pacing_check.CONVERSATION_SPLIT_ACROSS_LOCATIONS``).  This module holds the downstream half:

* :func:`scene_location_receipt` -- every editorial shot of one scene_id carries that scene's location and scene
  state (``prompt_spec.space.location`` / ``prompt_spec.scene_state`` come from the scene's ``scene_states`` row;
  only a declared ``shot_scene_overrides`` cross-cut may differ).  The receipt names any shot whose place was not
  taken from its scene -- the engine invariant the keyframe scene plate and the H3 setting text rely on.
* :func:`location_reference_for_unit` -- EVERY video unit (H3_LOCATION_FIRST, device 1101 E24 2026-11-23: a teahouse
  unit jumped to the series' paddy field inside one clip; until then only a unit whose predecessor tail was rejected,
  #286) keeps the scene's place through one "background / location only" reference: the scene's LOCKED location
  plate (stage 3(a), no people; never the top-down topology diagram, :func:`is_topology_diagram`) or the engine's
  S5 location still (scene_location_still.py), else the earliest
  keyframe of the same scene that shows nobody outside this unit's cast (never another character's face: that is
  what made H3 morph one speaker into the other in #286).
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Callable

SCHEMA = "nalu.scene_location_lock.v1"
POLICY = "SCENE_LOCATION_LOCK_V1"
#: reference role of the scene's location image on a tail-rejected unit (no entity binding: it identifies nobody)
LOCATION_REFERENCE_ROLE = "SCENE_LOCATION_REFERENCE"
TAIL_REJECTED_START_FRAME_SOURCE = "OWN_KEYFRAME_TAIL_REJECTED"
#: scene-state keys the scene row owns (a shot may only change them through shot_scene_overrides)
STATE_KEYS = ("time", "weather", "lighting")


def _clean(value: Any) -> str:
    return str(value or "").strip()


#: artifact roles / file names of the TOP-DOWN TOPOLOGY diagrams (render_global_space_map_assets): a labelled floor
#: plan, never a picture of the place.  library_lock_non_plate locks a scene row on this diagram when no establishing
#: plate exists, and it reached H3 as the "location reference" of every unit (Mac line L02 E02, H3 A/B 2026-12-08:
#: Picture 4 = GSM-NALU-YIGUAN-WEST-WALL_V1.png; the clips cut to an invented red-gate set).
TOPOLOGY_ROLES = frozenset({"PLACE_TOP_DOWN_COMPLETE_SPACE_MAP", "EPISODE_GLOBAL_SPACE_MAP", "GLOBAL_SPACE_MAP",
                            "SUBSPACE_LAYOUT", "SHOT_SUBSPACE_LAYOUT", "episode_global_space_map", "global_space_map",
                            "subspace_layout"})
_TOPOLOGY_NAME = re.compile(r"^(?:E?GSM-|SUBSPACE-)|_EPISODE_GLOBAL_SPACE_MAP|GLOBAL_SPACE_MAP_V\d", re.I)


def is_topology_diagram(artifact: Any) -> bool:
    """A space-map diagram (by artifact role, or by its GSM- / EGSM- / SUBSPACE- file name or space_map_assets
    folder) -- never a location reference for a picture model."""
    if isinstance(artifact, dict):
        if str(artifact.get("role") or "") in TOPOLOGY_ROLES:
            return True
        artifact = artifact.get("path") or ""
    path = Path(str(artifact or ""))
    return bool(_TOPOLOGY_NAME.search(path.name)) or "space_map_assets" in path.parts


def scene_location_receipt(shots: list[dict[str, Any]], overrides: dict[str, Any] | None = None) -> dict[str, Any]:
    """{schema, policy, scenes {scene_id: location}, violations [...]} over editorial shots (episode order).  A shot
    whose location / scene state differs from its scene's first shot without a declared override is a violation."""
    overrides = overrides if isinstance(overrides, dict) else {}
    first: dict[str, dict[str, str]] = {}
    violations: list[str] = []
    for shot in shots or []:
        spec = shot.get("prompt_spec") if isinstance(shot.get("prompt_spec"), dict) else {}
        scene = _clean(shot.get("scene_id"))
        sid = _clean(shot.get("shot_id"))
        state = spec.get("scene_state") if isinstance(spec.get("scene_state"), dict) else {}
        row = {"location": _clean((spec.get("space") or {}).get("location")),
               **{k: _clean(state.get(k)) for k in STATE_KEYS}}
        if sid in overrides:
            continue  # a declared cross-cut keeps its own place
        if scene not in first:
            first[scene] = row
            continue
        for key, value in row.items():
            if value != first[scene][key]:
                violations.append(f"SCENE_{key.upper()}_NOT_SHARED:{scene}:{sid}:{value or '-'}!={first[scene][key] or '-'}")
    return {"schema": SCHEMA, "policy": POLICY, "scenes": {k: v["location"] for k, v in first.items()},
            "violations": violations}


def _visible_ids(spec: dict[str, Any]) -> set[str]:
    return {_clean(m.get("character_id") or m.get("character")) for m in spec.get("cast") or []
            if isinstance(m, dict) and _clean(m.get("face_visibility")).upper() != "OFFSCREEN_VOICE_ONLY"
            and _clean(m.get("character_id") or m.get("character"))}


def _latest_keyframe(keyframe_dir: Path, shot_id: str) -> Path | None:
    candidates = list(Path(keyframe_dir).glob(f"{shot_id}-keyframe-v*.png"))

    def version(path: Path) -> int:
        match = re.search(r"-keyframe-v(\d+)\.png$", path.name)
        return int(match.group(1)) if match else 0

    best = max(candidates, key=version) if candidates else None
    return best if best is not None and best.is_file() else None


def tail_rejected(unit: dict[str, Any]) -> bool:
    return _clean((unit.get("opening_anchor_contract") or {}).get("start_frame_source")) == \
        TAIL_REJECTED_START_FRAME_SOURCE


def location_reference_for_unit(unit: dict[str, Any], unit_shot_ids: list[str], editorial: dict[str, Any], *,
                                scene_plate: Callable[[str], Path | None] | None = None,
                                keyframe_dir: Path | None = None, room_first: bool = False) -> dict[str, Any] | None:
    """The scene location reference of one unit (any unit, tail-rejected or not), or None.

    {path, source: LOCKED_SCENE_PLATE | SCENE_KEYFRAME | SCENE_FIRST_KEYFRAME, location_id, scene_id, source_shot_id?}.  ``scene_plate``
    resolves a location id to its LOCKED plate (None = no plate); ``keyframe_dir`` (default: the directory of the
    unit's opening reference) holds ``<shot>-keyframe-vN.png``.  A keyframe is used only when everyone it shows is
    on screen in this unit (an empty establishing view qualifies)."""
    shots = [s for s in editorial.get("shots") or [] if isinstance(s, dict)]
    by_id = {_clean(s.get("shot_id")): s for s in shots}
    own = [by_id[sid] for sid in unit_shot_ids if sid in by_id]
    if not own:
        return None
    scene_id = _clean(own[0].get("scene_id"))
    location = _clean(((own[0].get("prompt_spec") or {}).get("space") or {}).get("location"))
    existing = {str(p) for p in unit.get("reference_image_paths") or []}
    if scene_plate is not None and location:
        plate = scene_plate(location)
        if plate is not None and str(plate) not in existing and not is_topology_diagram(plate):
            return {"path": str(plate), "source": "LOCKED_SCENE_PLATE", "location_id": location, "scene_id": scene_id}
    paths = [p for p in unit.get("reference_image_paths") or [] if p]
    folder = Path(keyframe_dir) if keyframe_dir is not None else (Path(str(paths[0])).parent if paths else None)
    if folder is None or not folder.is_dir():
        return None
    cast: set[str] = set()
    for shot in own:
        cast |= _visible_ids(shot.get("prompt_spec") or {})
    same_place: list[tuple[str, Path, dict[str, Any]]] = []
    for shot in shots:
        sid = _clean(shot.get("shot_id"))
        if _clean(shot.get("scene_id")) != scene_id:
            continue
        spec = shot.get("prompt_spec") or {}
        if _clean((spec.get("space") or {}).get("location")) != location:
            continue  # a cross-cut shot of the scene shows another place
        frame = _latest_keyframe(folder, sid)
        if frame is not None and str(frame) not in existing and not is_topology_diagram(frame):
            same_place.append((sid, frame, spec))
    if room_first:
        # ACTION_COVERAGE_V1 location lock (owner 2026-12-09, Mac line L03 E02): in a fight scene every unit takes the
        # scene's FIRST generated keyframe as its room until the people-free still exists -- not a later keyframe that
        # may itself have drifted (S01-10 had invented an EXIT room).  The unit opening on that very frame needs none.
        first = next(((sid, frame, spec) for sid, frame, spec in same_place if not is_derived_tail(frame)), None)
        first_any = next((sid for sid in (_clean(s.get("shot_id")) for s in shots
                                          if _clean(s.get("scene_id")) == scene_id)
                          if _latest_keyframe(folder, sid) is not None
                          and not is_derived_tail(_latest_keyframe(folder, sid))), None)
        if first is None or first[0] != first_any:
            return None  # the scene's first keyframe is this unit's own start frame
        sid, frame, spec = first
        return {"path": str(frame), "source": SCENE_FIRST_KEYFRAME, "location_id": location, "scene_id": scene_id,
                "source_shot_id": sid, "people_shown": sorted(_visible_ids(spec))}
    # 1) a keyframe of the scene that shows nobody outside this unit's cast (#286: never another character's face);
    #    a generated keyframe before a previous unit's real tail (a tail may already have drifted to another room)
    for generated_only in (True, False):
        for sid, frame, spec in same_place:
            if sid in unit_shot_ids or not _visible_ids(spec) <= cast:
                continue
            if generated_only and is_derived_tail(frame):
                continue
            return {"path": str(frame), "source": "SCENE_KEYFRAME", "location_id": location, "scene_id": scene_id,
                    "source_shot_id": sid}
    return None


#: a location reference that is the scene's first generated keyframe (people in it; the room until a still exists)
SCENE_FIRST_KEYFRAME = "SCENE_FIRST_KEYFRAME"


def is_derived_tail(frame: Path | str) -> bool:
    """A keyframe file that is a copy of a previous unit's real tail (``<shot>-keyframe-vN.derived.json`` beside it)."""
    path = Path(str(frame))
    return path.with_suffix(".derived.json").is_file()
