#!/usr/bin/env python3
"""Episode-agnostic nalu preproduction builder.

One CLI that turns a writer ``generation_contract`` plus a locked
``episode_global_space_map`` into the whole offline video-unit chain:

  a. per-shot subspace plan (E-2) -> render subspace assets -> SCENE-AUTHORITY-LOCK gate
  b. generation contract -> SD2 editorial seedance manifest (E-4 / E-5)
  c. grouping spec -> transition contracts (E-6) -> compiled video-unit plan -> grouping gate
  d. per-unit start_frame_semantic_contract skeletons (E-7)
  e. video-unit anchor plan (+ anchor-count gate)
  f. machine_gate_reports bundle, transaction manifest, video-preflight attempt, report

Nothing here invents plot.  Every prompt field is composed from fields that
already exist in the generation contract, the audio contract, the visual
culture contract, or the global space map.  No network call, no paid POST and
no fabricated media, QA receipt or gate PASS is ever produced: a stage is PASS
only when the real engine gate function returned PASS.
"""

from __future__ import annotations

import sys as _sys, pathlib as _pathlib
_sys.path.insert(0, str(_pathlib.Path(__file__).resolve().parents[0]))  # nalu_paths lives in tools/
import nalu_paths as _np  # portable ENGINE_ROOT / RUNTIME_ROOT / VENV_PYTHON (env or auto-detect)
import studio_asset_resolve as _studio  # studio asset library: recorded sha256 -> local original (S6 video refs)
import nalu_policy_profile as _policy_profile
import nalu_series_scope as _series_scope
import nalu_prompt_rules as _npr
import lang_profile as _lang  # zh/en/ja/ko dialogue-language profile
import render_style as _render_style  # per-series live_action | anime
if str(_pathlib.Path(__file__).resolve().parents[4] / "tools") not in _sys.path:
    _sys.path.append(str(_pathlib.Path(__file__).resolve().parents[4] / "tools"))
import voice_over_narration as _vo  # V.O. narration: VOICE_ONLY_NO_PLATE lines stay out of the video
import performance_variety as _pv  # PERFORMANCE_VARIETY_V1: varied physical business per dialogue beat
import face_hair_crop as _face_hair_crop  # WORN_CLOTHES_REFERENCE_V1: no picture of clothes taken off earlier
import scene_location_lock as _sll  # SCENE_LOCATION_LOCK_V1: one scene, one place (JA-01 E08)
import hero_props as _hero  # HERO_PROP_PLATE_V1: signature weapon / mask cards (Mac line L02 E03, 2026-12-09)
from tools import steady_take as _take  # STEADY_TAKE_V1: map slots follow the writer's sides
import location_kind as _location_kind  # OPEN_LOCATION_WORDING_V1 / EXTERIOR_LOCATION_STILL_V1: open-place test
import argparse
import copy
import hashlib
import json
import math
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SCHEMA_PREFIX = "qingshan"
TOOL_ID = "build_nalu_preproduction.v1"
RESOLUTION_ORDER = [
    "EPISODE_GLOBAL_SPACE_MAP",
    "GLOBAL_SPACE_MAP",
    "SHOT_SUBSPACE_LAYOUT",
    "CHARACTER_PROP_BLOCKING",
]
VIDEO_MODEL_CONTRACTS = {
    "seedance-2.0-pro": {
        "model": "seedance-2.0-pro",
        "model_registry_key": "SEEDANCE_2_STANDARD_GIGGLE",
        "resolution": "720p",
        "native_raster": "720x1280",
        "aspect_ratio": "9:16",
        "route": "STANDARD_MULTI_REFERENCE",
    },
    # configs/VIDEO_MODEL_CAPABILITY_REGISTRY_v1.json MINIMAX_H3_GIGGLE: 480p/768p, 3-15 s, <=9 images,
    # audio references as public HTTPS URLs only.  The final cut is still rendered at 720x1280.
    # resolution / native_raster below are the legacy (768p) values; select_video_model() overwrites them with
    # the episode's own fixed resolution (nalu_video_model.episode_video_resolution, owner 2026-11-12: 480p
    # from each device's next episode, 768p for every episode already started).
    "MiniMax-H3": {
        "model": "MiniMax-H3",
        "model_registry_key": "MINIMAX_H3_GIGGLE",
        "resolution": "768p",
        "native_raster": "768x1344",  # as delivered on E02 (2026-10-14); earlier H3 builders assumed 768x1366
        "aspect_ratio": "9:16",
        "route": "STANDARD_MULTI_REFERENCE",
    },
}
# Selected per episode in main() (select_video_model); module default keeps legacy behaviour.
MODEL_CONTRACT = dict(VIDEO_MODEL_CONTRACTS["seedance-2.0-pro"])


def video_space_scene_override(task_map: dict[str, Any]) -> dict[str, str]:
    """Carry a cross-cut shot's ``space_scene_id`` from its rendered subspace task into the S6 video task.

    The video task copies the override scene's global map / room / zone, and
    tools/global_space_layout_gate.py resolves the mapping by ``space_scene_id or scene_id``;
    without it the complete-map gate checks those ids against the narrative scene and fails
    (field E06 2026-11-12, VU014).
    """
    value = str(task_map.get("space_scene_id") or "")
    return {"space_scene_id": value} if value else {}


def select_video_model(episode: str) -> dict[str, Any]:
    """The episode's video model, chosen once and then sticky (nalu_video_model.py).

    Line owner 2026-10-13: new episodes generate video with MiniMax-H3 (qingshan.json
    ``generation.video_model``).  The first preproduction build of an episode records the choice in
    ``preproduction/<EP>/video_model.json``; an episode already built before that file existed keeps the
    model of its existing editorial manifest.  Changing the config never re-models an episode whose
    units, prompts or paid tasks already exist.

    K145: no default model.  A new episode without an explicit, supported ``generation.video_model``, or an
    episode whose lock / manifest is unreadable, invalid or conflicting, stops here before anything is
    compiled or locked (nalu_video_model.VideoModelSelectionError).

    The H3 resolution is locked the same way (owner 2026-11-12): the lock records ``resolution`` from
    ``generation.h3_resolution`` (default 480p) at the first build; an episode started before keeps 768p
    whatever the engine version or config, so a mid-episode engine update or S2/S6 recompile never mixes.
    """
    import nalu_video_model as _vm
    try:
        chosen = _vm.recorded_video_model(episode) or _vm.configured_video_model()
        if chosen not in VIDEO_MODEL_CONTRACTS:
            raise SystemExit(f"video_model={chosen!r} for {episode} is not one of {sorted(VIDEO_MODEL_CONTRACTS)}")
        # Always claim: the first write is atomic and exclusive, and an existing lock (also one another
        # build wrote after the read above) wins and is re-checked against the editorial manifest.
        chosen = _vm.claim_video_model(episode, chosen)
        resolution = _vm.episode_video_resolution(episode)
        aspect = _vm.episode_aspect_ratio(episode)  # fixed per series (owner 2026-12-02); 9:16 unless opted in
    except _vm.VideoModelSelectionError as exc:
        raise SystemExit(f"VIDEO_MODEL_SELECTION_BLOCKED {exc}") from exc
    MODEL_CONTRACT.clear()
    MODEL_CONTRACT.update(VIDEO_MODEL_CONTRACTS[chosen])
    if chosen == _vm.H3:
        # the episode's fixed resolution (recorded at its first S2 build; 768p for an episode started before)
        MODEL_CONTRACT["resolution"] = resolution
        MODEL_CONTRACT["native_raster"] = _vm.H3_NATIVE_RASTERS[resolution]
        if aspect != _vm.PORTRAIT:
            MODEL_CONTRACT["aspect_ratio"] = aspect
            MODEL_CONTRACT["native_raster"] = _vm.h3_native_raster(resolution, aspect)
        if MODEL_CONTRACT["native_raster"] is None:
            MODEL_CONTRACT["native_short_edge"] = _vm.H3_NATIVE_SHORT_EDGE[resolution]
            MODEL_CONTRACT["native_raster_rule"] = ("provider 9:16 portrait output, short edge "
                                                    f"{_vm.H3_NATIVE_SHORT_EDGE[resolution]}px; exact height "
                                                    "observed and recorded by post-generation QA")
    return MODEL_CONTRACT
_OPPOSITE_FACING = {
    "north": "south", "south": "north", "east": "west", "west": "east",
    "northeast": "southwest", "southwest": "northeast",
    "northwest": "southeast", "southeast": "northwest",
}
# Translation verbs only.  Rotations ("转身", "抬头") change facing, not world
# position, so they must not synthesise a travel trajectory.
TRAVEL_TERMS = ("走", "穿过", "跑", "奔", "追", "离开", "进入", "跨", "行进",
                "出门", "上街", "上前", "退", "追出", "来回")


# --------------------------------------------------------------------------- #
# small helpers
# --------------------------------------------------------------------------- #
#: Spellings writers and adapters use for "this beat is a fight".  The plan
#: compiler and the physical-continuity contract only recognise COMBAT, so every
#: other spelling silently classified a fight as ordinary drama.
COMBAT_ACTION_KIND_ALIASES = {"COMBAT", "ACTION_COMBAT", "FIGHT", "COMBAT_IMPULSE", "COMBAT_EXCHANGE"}


def normalize_action_kind(value: Any) -> str:
    """One action-kind vocabulary for the plan compiler: COMBAT or NON_COMBAT.

    An undeclared kind stays NON_COMBAT (the historical value), so contracts
    that never declared one compile byte-for-byte as before.
    """
    text = str(value or "").strip().upper()
    if not text:
        return "NON_COMBAT"
    return "COMBAT" if text in COMBAT_ACTION_KIND_ALIASES else "NON_COMBAT"


def now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def sha256_file(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def write_json(path: Path, payload: Any) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def portable(path: Path, root: Path) -> str:
    path = Path(path)
    try:
        return str(path.resolve().relative_to(root.resolve()))
    except ValueError:
        return str(path)


def find_engine_root(*candidates: Path) -> Path:
    marker = Path("tools") / "global_space_layout_gate.py"
    for candidate in candidates:
        current = Path(candidate).resolve()
        for parent in [current, *current.parents]:
            if (parent / marker).is_file():
                return parent
    raise SystemExit("cannot locate the engine clone; pass --engine-root")


def core_name(value: str) -> str:
    """Strip parenthetical annotations from a Chinese GSM label."""
    text = re.split(r"[（(]", str(value or ""), maxsplit=1)[0].strip()
    return re.split(r"[区]$", text)[0].strip() or text


def name_keys(value: str) -> set[str]:
    core = core_name(value)
    keys = {core}
    if len(core) >= 2:
        keys.add(core[-2:])
    if len(core) == 2:
        keys.add(core[-1])
    return {key for key in keys if key}


def bbox(polygon: list[list[float]]) -> tuple[float, float, float, float]:
    xs = [float(point[0]) for point in polygon]
    ys = [float(point[1]) for point in polygon]
    return min(xs), min(ys), max(xs), max(ys)


def rect(x0: float, y0: float, x1: float, y1: float) -> list[list[float]]:
    return [[round(x0, 3), round(y0, 3)], [round(x1, 3), round(y0, 3)],
            [round(x1, 3), round(y1, 3)], [round(x0, 3), round(y1, 3)]]


#: STAGING_SPACING_V1 (Mac line L01 E01 S01-01 / S03-02, 2026-12-08): people in one shot stand at most this far apart
#: (metres) unless placed by the map; an even spread over a 48 m wasteland zone put the hunt leader 16 m from the man
#: whose throat his blade touches, and a sleeve-grabbing drinker 16 m from his table mate
PERSON_SPACING_M = 1.2
_METRE_UNITS = {"meter", "metre", "meters", "metres", "m", "米"}


def slot_point(polygon: list[list[float]], index: int, total: int, max_step: float | None = None) -> list[float]:
    """The ``index``-th of ``total`` evenly spaced slots along the zone's long axis, centred; ``max_step`` caps the
    gap between neighbours (people at staging distance, not spread across the whole zone)."""
    x0, y0, x1, y1 = bbox(polygon)
    total = max(1, total)
    horizontal = (x1 - x0) >= (y1 - y0)
    lo, hi = (x0, x1) if horizontal else (y0, y1)
    step = (hi - lo) / (total + 1)
    if max_step and step > max_step:
        step = max_step
    at = (lo + hi) / 2 + step * (index - (total - 1) / 2)
    return [round(at, 2), round((y0 + y1) / 2, 2)] if horizontal else [round((x0 + x1) / 2, 2), round(at, 2)]


def person_spacing(index: "SpaceIndex", room_id: str) -> float | None:
    """PERSON_SPACING_M when the room's map is in metres (the unit the keyframe prompt states), else no cap."""
    place = index.places.get(index.room_place.get(room_id, "")) or {}
    unit = str(((place.get("coordinate_system") or {}).get("unit")) or "meter").strip().lower()
    return PERSON_SPACING_M if unit in _METRE_UNITS else None


def offscreen_voice_anchor(block: dict[str, Any] | None, task: dict[str, Any] | None) -> dict[str, Any] | None:
    """Where an off-screen voice owner sits on the map: zone_id / position / facing.

    The space gate (global_space_layout_gate.evaluate_task) requires every blocking row to carry a
    zone inside the subspace, a position and a facing.  A voice-only speaker has no slot of his own,
    so he borrows one: a visible character's, else a visible prop's, else the camera's own position
    in the task's primary zone.  The last two cover an empty insert (no visible cast) that carries
    an off-screen line: with nobody to borrow from, the row used to be written without a zone and
    the unit blocked at video preflight with id_zone_position_or_facing_invalid (field device 1144
    E02-VU-029, 2026-11-13).
    """
    block = block or {}
    for collection in ("characters", "props"):
        for row in block.get(collection) or []:
            if row.get("zone_id") and row.get("position") and row.get("facing"):
                return {key: copy.deepcopy(row[key]) for key in ("zone_id", "position", "facing")}
    task = task or {}
    layout = task.get("subspace_layout") or {}
    zone_id = task.get("zone_id") or next(iter(layout.get("zone_ids") or []), None)
    position = layout.get("camera_position")
    if not position and layout.get("polygon"):
        position = slot_point(layout["polygon"], 0, 1)
    facing = layout.get("camera_facing")
    if zone_id and position and facing:
        return {"zone_id": zone_id, "position": copy.deepcopy(position), "facing": facing}
    return None


def first_clause(text: str) -> str:
    parts = [row for row in re.split(r"[，。？！、；：\n“”‘’\"']+", str(text or "")) if row.strip()]
    return max(parts, key=len).strip() if parts else str(text or "").strip()


# --------------------------------------------------------------------------- #
# engine binding
# --------------------------------------------------------------------------- #
class Engine:
    def __init__(self, root: Path) -> None:
        self.root = Path(root).resolve()
        for entry in (str(self.root), str(self.root / "tools")):
            if entry not in sys.path:
                sys.path.insert(0, entry)
        from tools.render_global_space_map_assets import build as render_build
        from tools.global_space_layout_gate import evaluate_batch as space_gate
        from tools.build_video_unit_grouping_spec import build as grouping_build
        from tools.compile_video_unit_plan import compile_grouping_spec
        from tools.video_unit_grouping_gate import evaluate as grouping_gate
        from tools.build_video_unit_anchor_plan import build as anchor_build
        from tools.video_unit_anchor_count_gate import evaluate as anchor_gate
        from tools.grouped_performance_contract import validate_grouped_beat_contract
        from tools.grouped_transition_contract import boundary_id
        from tools.multimodal_character_binding_guard import (
            DIALOGUE_CHARACTER_LIMIT, _dialogue_length, dialogue_limit,
        )

        self.render_build = render_build
        self.space_gate = space_gate
        self.grouping_build = grouping_build
        self.compile_grouping_spec = compile_grouping_spec
        self.grouping_gate = grouping_gate
        self.anchor_build = anchor_build
        self.anchor_gate = anchor_gate
        self.validate_beat = validate_grouped_beat_contract
        self.boundary_id = boundary_id
        self.dialogue_limit = DIALOGUE_CHARACTER_LIMIT
        self.dialogue_length = _dialogue_length
        self._dialogue_limit_for = dialogue_limit
        self.language = "zh"

    def set_dialogue_language(self, language: str) -> None:
        """English dialogue counts words (limit 20) instead of characters (limit 30); Japanese counts
        characters and Korean syllables at their own limits (multimodal_character_binding_guard.dialogue_limit)."""
        self.language = language
        if language != "zh":
            self.dialogue_limit = self._dialogue_limit_for(language)
            base_length = self.dialogue_length
            self.dialogue_length = lambda text: base_length(text, language)

    def python(self) -> str:
        return sys.executable


# --------------------------------------------------------------------------- #
# global space map index
# --------------------------------------------------------------------------- #
class SpaceIndex:
    def __init__(self, gsm: dict[str, Any]) -> None:
        self.gsm = gsm
        self.episode_map_id = str(gsm.get("episode_global_space_map_id") or "")
        self.places: dict[str, dict[str, Any]] = {}
        self.rooms: dict[str, dict[str, Any]] = {}
        self.room_place: dict[str, str] = {}
        self.zones: dict[str, dict[str, Any]] = {}
        self.zone_room: dict[str, str] = {}
        self.angles: dict[str, dict[str, Any]] = {}
        self.angle_room: dict[str, str] = {}
        self.axes: dict[str, dict[str, Any]] = {}
        self.scene_map: dict[str, dict[str, Any]] = {}
        for place in gsm.get("space_maps") or []:
            place_id = str(place.get("global_space_map_id") or "")
            self.places[place_id] = place
            for room in place.get("rooms") or []:
                room_id = str(room.get("room_id") or "")
                self.rooms[room_id] = room
                self.room_place[room_id] = place_id
                for zone in room.get("zones") or []:
                    self.zones[str(zone["zone_id"])] = zone
                    self.zone_room[str(zone["zone_id"])] = room_id
                for axis in room.get("axes") or []:
                    self.axes[str(axis["axis_id"])] = axis
                for camera in room.get("camera_positions") or []:
                    self.angles[str(camera["angle_id"])] = camera
                    self.angle_room[str(camera["angle_id"])] = room_id
            for mapping in place.get("scene_mappings") or []:
                self.scene_map[str(mapping["scene_id"])] = {**mapping, "global_space_map_id": place_id}

    def angle_shot_hints(self) -> dict[str, list[str]]:
        """Map angle_id -> shot-id suffixes named in the authored angle label."""
        hints: dict[str, list[str]] = {}
        for angle_id, camera in self.angles.items():
            found = re.findall(r"S\d+-\d+", str(camera.get("name") or ""))
            hints[angle_id] = list(dict.fromkeys(found))
        return hints

    def elements(self, room_id: str) -> list[dict[str, Any]]:
        return list((self.rooms.get(room_id) or {}).get("fixed_elements") or [])


def choose_angle(shot: dict[str, Any], index: SpaceIndex, mapping: dict[str, Any],
                 hints: dict[str, list[str]], used: dict[str, int]) -> tuple[str, str]:
    """Pick the authored camera angle for one shot; returns (angle_id, basis)."""
    room_id = str(mapping.get("room_id") or "")
    room_angles = [angle_id for angle_id, owner in index.angle_room.items() if owner == room_id]
    place_id = index.room_place.get(room_id, "")
    place_angles = [angle_id for angle_id, owner in index.angle_room.items()
                    if index.room_place.get(owner) == place_id]
    shot_id = str(shot["shot_id"])
    suffix_match = re.search(r"(S\d+-\d+)$", shot_id)
    suffix = suffix_match.group(1) if suffix_match else shot_id

    exact = [angle_id for angle_id in room_angles if suffix in hints.get(angle_id, [])]
    if exact:
        return exact[0], "GSM_CAMERA_POSITION_NAME_DECLARES_THIS_SHOT_ID"
    exact_place = [angle_id for angle_id in place_angles if suffix in hints.get(angle_id, [])]
    if exact_place:
        return exact_place[0], "GSM_CAMERA_POSITION_NAME_DECLARES_THIS_SHOT_ID_IN_SAME_PLACE_MAP"

    text = " ".join(str(shot.get(field) or "") for field in ("camera", "shot_size", "axis", "blocking"))
    scored: list[tuple[int, str]] = []
    for angle_id in room_angles or place_angles:
        label = core_name((index.angles[angle_id].get("name") or ""))
        score = sum(1 for token in re.findall(r"[㐀-鿿]{2,}", label) if token in text)
        scored.append((score, angle_id))
    scored.sort(key=lambda row: (-row[0], row[1]))
    if scored and scored[0][0] > 0:
        return scored[0][1], "GSM_CAMERA_POSITION_LABEL_TEXT_MATCHES_SHOT_CAMERA_FIELDS"
    pool = room_angles or place_angles
    if not pool:
        raise SystemExit(f"{shot_id}: the global space map declares no camera position for {room_id}")
    turn = used.get(room_id, 0)
    used[room_id] = turn + 1
    return sorted(pool)[turn % len(pool)], "DETERMINISTIC_ROTATION_OVER_DECLARED_ROOM_ANGLES"


def shot_text(shot: dict[str, Any]) -> str:
    spec = shot.get("prompt_spec") or {}
    return " ".join(str(value or "") for value in (
        shot.get("blocking"), shot.get("entry_state"), shot.get("completion_state"),
        shot.get("camera"), shot.get("axis"), shot.get("shot_size"),
        (spec.get("action") or {}).get("primary_action"),
    ))


def bind_entry_supports(characters, props, bindings):
    """Align a declared movable support with its seated owner, without editing the map."""
    result = copy.deepcopy(props)
    owners = {r['character_id']: r for r in characters}
    supports = {r['prop_id']: r for r in result}
    for prop_id, owner_id in bindings.items():
        if owner_id not in owners or prop_id not in supports:
            raise ValueError(f'ENTRY_SUPPORT_BINDING_UNRESOLVED:{prop_id}:{owner_id}')
        owner, prop = owners[owner_id], supports[prop_id]
        prop.update(position=list(owner['position']), zone_id=owner['zone_id'],
                    support_owner_id=owner_id, derived_from='EXPLICIT_ENTRY_SUPPORT_BINDING')
    return result


def blocking_cast(spec: dict[str, Any]) -> list[dict[str, Any]]:
    """Cast rows that get a blocking slot (and so a keyframe plate and an allowed-in-frame entry).

    Not a person hidden at entry, and not an AUTHORED offscreen speaker: bind_dialogue_cast adds an
    offscreen speaker after this point, but a writer may keep the row in cast with
    face_visibility=OFFSCREEN_VOICE_ONLY (field E11 2026-11-15, device 1101: the keyframe of an object
    insert then allowed her in frame and kf_visible_cast_equals_contract could never pass)."""
    return [row for row in spec.get("cast") or []
            if row.get("character_id") and row.get("first_frame_visible", True) is not False
            and str(row.get("face_visibility") or "") != "OFFSCREEN_VOICE_ONLY"]


def build_subspace_tasks(contract: dict[str, Any], index: SpaceIndex,
                         episode: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    hints = index.angle_shot_hints()
    used: dict[str, int] = {}
    scenes = {str(row["scene_id"]): row for row in contract.get("scene_states") or []}
    props = [row for row in contract.get("non_character_entities") or []
             if str(row.get("entity_id") or "").startswith(("PROP-", "SET-", "CREATURE-", "ANIMAL-"))  # SET-*: fixed-set plates (火泉) bind like props
             or str(row.get("kind") or "").strip().upper() in {"CREATURE", "ANIMAL"}]  # registered beings (lab 化神 E01 白鹤)
    tasks: list[dict[str, Any]] = []
    rows: list[dict[str, Any]] = []
    for shot in contract.get("shots") or []:
        shot_id = str(shot["shot_id"])
        scene_id = str(shot["scene_id"])
        # a cross-cut shot borrows another scene's space mapping (contract.shot_scene_overrides[shot].space_scene_id)
        _ov_scene = str(((contract.get("shot_scene_overrides") or {}).get(shot_id) or {}).get("space_scene_id") or "")
        mapping = index.scene_map.get(_ov_scene or scene_id)
        if not mapping:
            raise SystemExit(f"{shot_id}: scene {_ov_scene or scene_id} is not mapped by the global space map")
        place_id = str(mapping["global_space_map_id"])
        room_id = str(mapping["room_id"])
        declared_zones = [str(value) for value in mapping.get("zone_ids") or []]
        angle_id, angle_basis = choose_angle(shot, index, mapping, hints, used)
        camera = index.angles[angle_id]
        axis_id = str(camera.get("axis_id") or "")
        primary_zone = str(camera.get("zone_id") or "")
        if primary_zone not in declared_zones:
            primary_zone = declared_zones[0]

        text = shot_text(shot)
        selected = [primary_zone]
        for zone_id in declared_zones:
            if zone_id in selected:
                continue
            keys = set(name_keys((index.zones[zone_id].get("name") or "")))
            for element in index.elements(room_id):
                if str(element.get("zone_id")) == zone_id:
                    keys |= name_keys((element.get("name") or ""))
            if any(key in text for key in keys):
                selected.append(zone_id)
        polygons = [index.zones[zone_id]["polygon"] for zone_id in selected]
        boxes = [bbox(polygon) for polygon in polygons]
        polygon = rect(min(row[0] for row in boxes), min(row[1] for row in boxes),
                       max(row[2] for row in boxes), max(row[3] for row in boxes))
        visible = [str(element["element_id"]) for element in index.elements(room_id)
                   if str(element.get("zone_id")) in selected]
        if not visible:
            visible = [str(element["element_id"]) for element in index.elements(room_id)]

        cast = blocking_cast(shot.get("prompt_spec") or {})
        facing = _OPPOSITE_FACING.get(str(camera.get("facing") or "north"), "south")
        slots = _take.map_slots(shot.get("prompt_spec") or {}, [str(row["character_id"]) for row in cast],
                                camera.get("facing"))
        char_rows = [{
            "character_id": str(row["character_id"]),
            "character": str(row.get("character") or ""),
            "zone_id": primary_zone,
            "position": slot_point(index.zones[primary_zone]["polygon"], slots[order], len(cast),
                                   max_step=person_spacing(index, room_id)),
            "facing": facing,
            "derived_from": "GENERATION_CONTRACT_CAST_AND_SHOT_BLOCKING_TEXT",
        } for order, row in enumerate(cast)]
        prop_rows: list[dict[str, Any]] = []
        # CREATURE_BINDING_V1 (Mac line L01 E02, 2026-12-09): the writer calls 禁地守门魔物 「魔物」 in every line, so the
        # full-name match bound the creature to no shot -- no creature card in any H3 unit and the exchange camera made
        # a disciple the roar's origin.  A prop the contract shot declares, or one named by an alias, is bound too.
        declared_props = {str((row or {}).get("prop_id") or (row or {}).get("entity_id") or "")
                          for row in ((shot.get("prompt_spec") or {}).get("props") or []) if isinstance(row, dict)}
        for prop in props:
            labels = [str(prop.get("name") or "")] + [str(a) for a in prop.get("aliases") or [] if len(str(a)) >= 2]
            if not any(label and label in text for label in labels) and str(prop.get("entity_id")) not in declared_props:
                continue
            element = next((row for row in index.elements(room_id)
                            if str(row.get("zone_id")) in selected
                            and any(key in str(prop.get("name") or "") or key in str(row.get("name") or "")
                                    for key in name_keys(row.get("name") or ""))), None)
            zone_id = str(element.get("zone_id")) if element else primary_zone
            position = list(element.get("position")) if element else slot_point(
                index.zones[primary_zone]["polygon"], len(char_rows) + len(prop_rows), len(char_rows) + 2)
            prop_rows.append({
                "prop_id": str(prop["entity_id"]),
                "prop": str(prop.get("name") or ""),
                "zone_id": zone_id,
                "position": position,
                "facing": facing,
                "derived_from": "NON_CHARACTER_ENTITY_NAME_PRESENT_IN_SHOT_TEXT",
            })
        prop_rows = bind_entry_supports(char_rows, prop_rows,
            (shot.get('prompt_spec') or {}).get('entry_support_bindings') or {})
        end_chars: list[dict[str, Any]] = []
        overlays: list[dict[str, Any]] = []
        axis = index.axes.get(axis_id) or {}
        zone_polygon = index.zones[primary_zone]["polygon"]
        x0, y0, x1, y1 = bbox(zone_polygon)
        span = max(1e-6, ((x1 - x0) ** 2 + (y1 - y0) ** 2) ** 0.5)
        vector = (0.0, 0.0)
        if axis.get("endpoint_a") and axis.get("endpoint_b"):
            ax, ay = float(axis["endpoint_a"][0]), float(axis["endpoint_a"][1])
            bx, by = float(axis["endpoint_b"][0]), float(axis["endpoint_b"][1])
            length = max(1e-6, ((bx - ax) ** 2 + (by - ay) ** 2) ** 0.5)
            vector = ((bx - ax) / length, (by - ay) / length)
        for order, row in enumerate(char_rows):
            travels = any(term in text for term in TRAVEL_TERMS) and str(row["character"]) in text
            start = list(row["position"])
            if travels and vector != (0.0, 0.0):
                end = [round(min(max(start[0] + vector[0] * span * 0.3, x0), x1), 2),
                       round(min(max(start[1] + vector[1] * span * 0.3, y0), y1), 2)]
            else:
                end = list(start)
            end_chars.append({**row, "position": end,
                              "movement": "AXIS_ALIGNED_TRAVEL" if end != start else "NO_WORLD_TRANSLATION"})
            if end != start:
                overlays.append({"entity_id": row["character_id"], "kind": "CHARACTER_TRAVEL",
                                 "start": start, "waypoints": [], "end": end,
                                 "derived_from": "shot blocking text declares translation along the mapped axis"})
        if not overlays:
            actor = char_rows[0] if char_rows else None
            target = (char_rows[1]["position"] if len(char_rows) > 1
                      else (prop_rows[0]["position"] if prop_rows
                            else (index.elements(room_id)[0].get("position")
                                  if index.elements(room_id) else None)))
            if actor and target:
                overlays.append({"entity_id": actor["character_id"], "kind": "CONTACT_OR_GAZE_VECTOR",
                                 "start": list(actor["position"]), "waypoints": [], "end": list(target),
                                 "derived_from": "no world translation in this shot; vector points at the declared contact/reaction target"})
            else:
                anchor_element = index.elements(room_id)[0] if index.elements(room_id) else None
                overlays.append({
                    "entity_id": str(anchor_element.get("element_id")) if anchor_element else primary_zone,
                    "kind": "ENVIRONMENT_STATE_CHANGE_VECTOR",
                    "start": [round((x0 + x1) / 2, 2), round(y0, 2)],
                    "waypoints": [], "end": [round((x0 + x1) / 2, 2), round(y1, 2)],
                    "derived_from": "empty shot; vector marks the environment change axis inside the subspace"})

        subspace_id = f"SUBSPACE-{shot_id}"
        space_chain_id = f"SPACECHAIN-{episode}-{place_id}-{room_id}"
        tasks.append({
            "task_key": f"{shot_id}-SUBSPACE-V1",
            "unit_id": shot_id,
            "tool_type": "image_generation",
            "spatial_layout_stage": "SHOT_KEYFRAME",
            "scene_id": scene_id,
            **({"space_scene_id": _ov_scene} if _ov_scene else {}),
            "episode": episode,
            "episode_global_space_map_id": index.episode_map_id,
            "global_space_map_id": place_id,
            "room_id": room_id,
            "zone_id": primary_zone,
            "angle_id": angle_id,
            "resolution_order": list(RESOLUTION_ORDER),
            "subspace_layout": {
                "subspace_id": subspace_id,
                "derived_from_episode_global_space_map_id": index.episode_map_id,
                "derived_from_global_space_map_id": place_id,
                "room_id": room_id,
                "zone_ids": selected,
                "angle_id": angle_id,
                "camera_position_id": angle_id,
                "axis_id": axis_id,
                "visible_fixed_element_ids": visible,
                "polygon": polygon,
                "angle_selection_basis": angle_basis,
                "camera_position": camera.get("position"),
                "camera_facing": camera.get("facing"),
                "screen_direction": camera.get("screen_direction"),
                "authored_camera_note": camera.get("name"),
            },
            "blocking": {
                "resolved_after_subspace_lock": True,
                "characters": char_rows,
                "props": prop_rows,
            },
            "action_end_blocking": {"characters": end_chars, "props": prop_rows},
            "trajectory_overlays": overlays,
            "space_chain_id": space_chain_id,
            "entity_reference_bindings": [],
            "source_shot_contract": {
                "shot_id": shot_id,
                "camera": shot.get("camera"),
                "axis": shot.get("axis"),
                "entry_state": shot.get("entry_state"),
                "completion_state": shot.get("completion_state"),
                "keyframe_source": shot.get("keyframe_source"),
            },
        })
        rows.append({
            "shot_id": shot_id, "scene_id": scene_id, "location_id": (scenes.get(scene_id) or {}).get("location_id"),
            "global_space_map_id": place_id, "room_id": room_id, "zone_id": primary_zone,
            "zone_ids": selected, "angle_id": angle_id, "axis_id": axis_id,
            "subspace_id": subspace_id, "angle_selection_basis": angle_basis,
            "space_chain_id": space_chain_id,
            "cast_ids": [row["character_id"] for row in char_rows],
            "prop_ids": [row["prop_id"] for row in prop_rows],
        })
    return tasks, rows


# --------------------------------------------------------------------------- #
# editorial seedance manifest (E-4 / E-5 / E-10)
# --------------------------------------------------------------------------- #
def _speaker_partition(line: str, language: str = "zh") -> tuple[str, str, str]:
    """``speaker：text``; English / Japanese / Korean dialogue may also use an ASCII colon."""
    speaker, separator, spoken = line.partition("：")
    if not separator and language in ("en", "ja", "ko", "es"):
        speaker, separator, spoken = line.partition(":")
    return speaker, separator, spoken


def split_dialogue(dialogue: str, limit: int, length: Any,
                   language: str = "zh") -> tuple[str, list[dict[str, Any]]]:
    """Split any over-limit dialogue LINE at a punctuation boundary.

    Not one character of the authored text changes: the same speaker prefix is
    repeated and the original line is cut at an existing punctuation mark
    (English also splits at ASCII , . ; ! ?).
    """
    if not dialogue:
        return dialogue, []
    output: list[str] = []
    splits: list[dict[str, Any]] = []
    for line in str(dialogue).split("\n"):
        speaker, separator, spoken = _speaker_partition(line, language)
        if not separator or length(spoken) <= limit:
            output.append(line)
            continue
        marks_pattern = r"[，、；。！？,.;!?]" if language in ("en", "ja", "ko", "es") else r"[，、；。！？]"
        marks = [match.end() for match in re.finditer(marks_pattern, spoken)]
        target = len(spoken) / 2
        cut = min(marks, key=lambda value: abs(value - target)) if marks else None
        if cut is None or cut >= len(spoken):
            output.append(line)
            splits.append({
                "line": line, "spoken_length": length(spoken), "limit": limit,
                "status": "BLOCKED_NO_PUNCTUATION_BOUNDARY_AVAILABLE",
            })
            continue
        head, tail = spoken[:cut], spoken[cut:]
        spaced = language == "en" or _lang.profile(language).joiner == " "  # en / ko write spaces between words
        if spaced:
            # keep the authored text exactly; only the inter-word space moves to the line break
            head, tail = head.rstrip(" "), spoken[len(head.rstrip(" ")):].lstrip(" ")
        output.append(f"{speaker}：{head}")
        output.append(f"{speaker}：{tail}")
        splits.append({
            "speaker": speaker, "original_spoken": spoken,
            "original_spoken_length": length(spoken), "limit": limit,
            "split_at_character_index": cut,
            "resulting_lines": [f"{speaker}：{head}", f"{speaker}：{tail}"],
            "resulting_spoken_lengths": [length(head), length(tail)],
            "text_preserved_exactly": (head + tail == spoken if not spaced
                                       else " ".join((head + " " + tail).split()) == " ".join(spoken.split())),
            "status": "SPLIT_AT_EXISTING_PUNCTUATION_BOUNDARY",
        })
    return "\n".join(output), splits


#: 左/右 followed by one of these is a body part or a hand (「Crusher 的左手把服务门往怀里拉」), never a screen side
#: (Mac line L03 E03 Q1: Crusher's left hand made him SCREEN_LEFT against the writer's 画面右)
_BODY_SIDE = "手脚肩臂腿腕肘膝拳掌眼耳脸颊胸腰胯侧小大"
#: the writer's explicit side in a person's start ``where`` (「@站位 Crusher=画面右，…」)
_AUTHORED_WHERE_SIDE = re.compile(r"画面(左|右)|画(左|右)侧|\b(?:screen|frame)[- ](left|right)\b", re.I)


def authored_where_slot(character_id: str, spec: dict[str, Any] | None) -> str:
    """SCREEN_LEFT / SCREEN_RIGHT from the shot's continuity ``people[<id>].where`` when the writer named the side."""
    people = ((spec or {}).get("continuity") or {}).get("people") if isinstance((spec or {}).get("continuity"), dict) else None
    row = (people or {}).get(character_id) if isinstance(people, dict) else None
    where = str((row or {}).get("where") or "") if isinstance(row, dict) else str(row or "")
    m = _AUTHORED_WHERE_SIDE.search(where)
    if not m:
        return ""
    word = (m.group(1) or m.group(2) or m.group(3) or "").lower()
    return "SCREEN_LEFT" if word in ("左", "left") else "SCREEN_RIGHT"


def screen_slot(name: str, shot: dict[str, Any], order: int, character_id: str = "",
                spec: dict[str, Any] | None = None) -> str:
    authored = authored_where_slot(character_id, spec) if character_id else ""
    if authored:
        return authored
    text = f"{shot.get('axis') or ''} {shot.get('blocking') or ''}"
    for pattern, slot in (
        (rf"{re.escape(name)}[^，。；]{{0,4}}(?:在|自|向)?左(?![{_BODY_SIDE}])", "SCREEN_LEFT"),
        (rf"{re.escape(name)}[^，。；]{{0,4}}(?:在|自|向)?右(?![{_BODY_SIDE}])", "SCREEN_RIGHT"),
    ):
        if re.search(pattern, text):
            return slot
    if f"{name}面向镜头右" in text:
        return "SCREEN_LEFT"
    if f"{name}面向镜头左" in text:
        return "SCREEN_RIGHT"
    return f"SLOT_{order + 1}"


def authored_wardrobe_rows(requirements: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    """owner_character_id -> the authored WARDROBE_STATE_REFERENCE row (asset_requirements)."""
    rows: dict[str, dict[str, Any]] = {}
    for row in ((requirements or {}).get("assets") or {}).get("wardrobe") or []:
        spec = row.get("specification") or {}
        owner = str(spec.get("owner_character_id") or "")
        if owner and str(spec.get("description") or "").strip():
            rows[owner] = {"asset_id": row.get("asset_id"), "description": str(spec["description"]).strip(),
                           "period_constraints": spec.get("period_constraints")}
    return rows


def _wardrobe_layers_from_description(description: str) -> tuple[str, str]:
    """Outer / inner layer read off the authored description — never a location string."""
    outer = None
    positive = description.replace("无外披兽皮", "")
    for token in ("陈旧兽皮大衣", "兽皮大衣", "兽皮小披", "兽皮外披", "旧兽皮"):
        if token in positive:
            outer = "陈旧兽皮大衣" if "大衣" in token else "旧兽皮小披"
            break
    if outer is None:
        outer = "无外披，粗布棉衣即为外层" if ("无外披" in description or "棉衣" in description or "棉袄" in description) else "剧本未指定"
    inner = "粗布棉袄" if "棉袄" in description else "粗布棉衣" if "棉衣" in description else "剧本未指定"
    return outer, inner



def build_internal_transition_contracts(group: dict[str, Any], by_shot: dict[str, Any],
                                       authored: dict[tuple[str, str], dict[str, Any]],
                                       allow_migration_defaults: bool = False) -> list[dict[str, Any]]:
    try:
        from tools.grouped_internal_continuity_contract import (
            _visible_characters, _space, _props, _sound, internal_boundary_id)
    except ModuleNotFoundError:
        from grouped_internal_continuity_contract import (  # type: ignore
            _visible_characters, _space, _props, _sound, internal_boundary_id)
    shot_ids = list(group.get("editorial_shot_ids") or [])
    rows: list[dict[str, Any]] = []
    for a, b in zip(shot_ids, shot_ids[1:]):
        row = authored.get((a, b))
        prev, cur = by_shot[a]["prompt_spec"], by_shot[b]["prompt_spec"]
        if not row and allow_migration_defaults:
            prev_camera = prev.get("camera_plan") or {}
            cur_camera = cur.get("camera_plan") or {}
            row = {
                "transition_mode": "MOTIVATED_CUT" if prev_camera != cur_camera else "CONTINUOUS_ACTION",
                "authorship": "EDITOR_AUTHORED",
                "camera_change_reason": "迁移旧生产线分组后新增的相邻镜头边界，按当前机位计划明确承接",
            }
        if not row:
            continue
        rows.append({
            "boundary_id": internal_boundary_id(str(group["unit_id"]), a, b),
            "from_shot_id": a, "to_shot_id": b,
            "transition_mode": row["transition_mode"],
            "authorship": row.get("authorship") or "DIRECTOR_AUTHORED",
            "cast_bridge": {"from_visible_characters": _visible_characters(prev),
                            "to_visible_characters": _visible_characters(cur),
                            "identity_preservation": row.get("identity_preservation") or "角色、服装与脸部身份沿承，不重置",
                            "entry_exit_or_reveal": row.get("entry_exit_or_reveal") or "保持同一角色连续；新增角色必须明确入画或切换承接"},
            "scene_bridge": {"from_space": _space(prev), "to_space": _space(cur),
                             "continuity": row.get("scene_continuity") or "地图空间、光向与人物位置连续"},
            "prop_bridge": {"from_props": _props(prev), "to_props": _props(cur),
                            "ownership_or_handoff": row.get("prop_handoff") or "道具归属与位置保持连续，不交换"},
            "sound_bridge": {"from_sound": _sound(prev), "to_sound": _sound(cur), "bridge": row.get("sound_bridge") or "现场声从上一拍连续过渡到下一拍"},
            "camera_bridge": {"axis_strategy": row.get("axis_strategy") or "沿既定轴线保持方向，不越轴", "transition_execution": row.get("transition_execution") or row.get("camera_change_reason") or "按承接机位完成一次明确转场"},
            "camera_change_reason": row.get("camera_change_reason") or row.get("plot_motivation") or row.get("transition_execution") or "按承接机位完成一次明确转场",
            "action_bridge": row.get("action_bridge") or f"上一拍终态「{(prev.get('action') or {}).get('completion_state','')}」→ 下一拍起态「{(cur.get('action') or {}).get('start_state','')}」，动作连续不复位",
            "reference_bridge": {"entity_mapping": row.get("entity_mapping") or "按角色实体ID逐一对应，禁止换人",
                                 "different_character_same_slot_forbidden": True,
                                 "same_slot_reuse_allowed": bool(row.get("same_slot_reuse_allowed", False))},
            "authoring_source": "generation_contract.internal_transition_authoring",
        })
    return rows


def _being_fields(entity: dict[str, Any]) -> dict[str, Any]:
    """kind/creature_card of a non-character being (CREATURE / ANIMAL / any card); {} for a plain prop."""
    kind = str(entity.get("kind") or "").strip().upper()
    card = entity.get("creature_card")
    if kind not in {"CREATURE", "ANIMAL"} and not isinstance(card, dict):
        return {}
    return {"kind": kind or "CREATURE", **({"creature_card": copy.deepcopy(card)} if isinstance(card, dict) else {})}


def wardrobe_bible(contract: dict[str, Any], episode: str,
                   requirements: dict[str, Any] | None = None) -> dict[str, Any]:
    """Itemized wardrobe bible.

    Authority order: the authored WARD-* rows in asset_requirements.json (the same
    text the paid identity prompts were compiled from) > the character's own
    appearance_ch1.  The visual-culture production_design string is NOT split
    into garments any more: it lists buildings and food too, and an earlier
    version of this function put "茅草与木板屋顶压雪" into outer_layer.  Fields
    the authored text does not decide are left null and are skipped by every
    consumer (keyframe prompt lines, review expectations).
    """
    authored = authored_wardrobe_rows(requirements)
    vcc = contract.get("visual_culture_contract") or {}
    design = str(vcc.get("production_design") or "")
    palette = vcc.get("palette_system") or {}
    del design  # production_design is art-department prose, not a garment list
    rows: list[dict[str, Any]] = []
    for order, entity in enumerate(contract.get("character_entities") or []):
        name = str(entity.get("canonical_name") or "")
        character_id = str(entity.get("character_id") or "")
        appearance = str(entity.get("appearance_ch1") or "")
        ward = authored.get(character_id)
        description = ward["description"] if ward else ""
        basis_text = description or appearance
        outer, inner = _wardrobe_layers_from_description(basis_text)
        row = {
            "character": name,
            "character_id": character_id,
            "social_tier": entity.get("social_tier") or None,
            "role_basis": f"依据剧本人物描写：{appearance}",
            "authored_description": description or None,
            "authored_wardrobe_asset_id": (ward or {}).get("asset_id"),
            "silhouette": None,
            "outer_layer": outer,
            "inner_layer": inner,
            "primary_color": None,
            "secondary_color": None,
            "material": None,
            "material_justification": "依据作者层服装描述" if description else "依据人物外貌描写",
            "pattern": None,
            "belt_or_fastening": ("麻布腰带" if "麻布腰带" in basis_text else
                                  "腰间麻绳" if "麻绳" in basis_text else
                                  "布带系束" if "布带" in basis_text else None),
            "footwear": None,
            "accessory": ("麻布头巾" if "头巾" in basis_text else None),
            "condition": None,
            "continuity_key": f"WARDROBE-{episode}-{character_id}-V1",
            "derivation": {
                "script_authored_fields": ["role_basis", "authored_description", "outer_layer",
                                           "inner_layer", "belt_or_fastening", "accessory"],
                "null_means": "the authored wardrobe text does not decide this field; consumers skip it",
                "authority": ("asset_requirements.assets.wardrobe[owner_character_id]."
                              "specification.description" if description else
                              "character_entities[].appearance_ch1"),
                "production_design_no_longer_split_into_garments": True,
            },
            "appearance_ch1": appearance,
        }
        # 2026-09-12: structured garment fields authored in the generation contract
        # (character_entities[].wardrobe_garments, from the LOCKED plates + ch1) override the
        # heuristics above; tools/wardrobe_identity_contract.py requires them non-null.
        garments = entity.get("wardrobe_garments") or {}
        for field in ("silhouette", "outer_layer", "inner_layer", "primary_color", "secondary_color",
                      "material", "pattern", "belt_or_fastening", "footwear", "accessory", "condition"):
            if str(garments.get(field) or "").strip():
                row[field] = str(garments[field]).strip()
        if garments:
            row["derivation"]["structured_fields_authority"] = "generation_contract.character_entities[].wardrobe_garments"
        rows.append(row)
    return {
        "schema": "qingshan.wardrobe_identity_contract.v1_role_and_peer_distinction",
        "bible_id": f"WARDROBE-BIBLE-{episode}-V1",
        "episode": episode,
        "animal_characters": [],
        "palette_reference": palette,
        "characters": rows,
    }


def bind_dialogue_cast(dialogue, cast, entities, language="zh"):
    """Resolve speakers by registered identity, not display-name inequality."""
    names = {}
    for cid, entity in entities.items():
        for name in [entity.get("canonical_name"), *(entity.get("aliases") or [])]:
            if not name:
                continue
            if name in names and names[name] != cid:
                raise ValueError(f"DIALOGUE_ALIAS_COLLISION:{name}")
            names[name] = cid
    result = copy.deepcopy(cast)
    known_ids = {c.get("character_id") for c in result}
    lines = []
    for line in dialogue.splitlines():
        speaker, separator, spoken = _speaker_partition(line, language)
        if not separator or not speaker.strip():
            raise ValueError("DIALOGUE_SPEAKER_UNRESOLVED")
        if language in ("en", "ja", "ko", "es"):
            spoken = spoken.lstrip(" ")
        cid = names.get(speaker.strip())
        if not cid:
            raise ValueError(f"DIALOGUE_SPEAKER_UNREGISTERED:{speaker.strip()}")
        canonical = entities[cid]["canonical_name"]
        lines.append(f"{canonical}：{spoken}")
        if cid not in known_ids:
            result.append({"character": canonical, "character_id": cid,
                           "screen_slot": "OFFSCREEN", "depth_plane": "OFFSCREEN_SOURCE",
                           "face_visibility": "OFFSCREEN_VOICE_ONLY", "identity_card_required": False})
            known_ids.add(cid)
    return "\n".join(lines), result


def migrate_shot_camera_state(legacy_state, shot):
    """Legacy ledgers supply continuity, not authority over current camera plans."""
    result = copy.deepcopy(legacy_state)
    spec = shot.get('prompt_spec') or {}
    plan = spec.get('camera_plan') or {}
    space = spec.get('space') or {}
    camera = result.setdefault('camera_state', {})
    before = copy.deepcopy(camera)
    for key in ('shot_scale', 'lens_intent', 'motion_family'):
        if plan.get(key):
            camera[key] = plan[key]
    for key, source in (('camera_position_id', 'angle_id'), ('axis_id', 'axis_id')):
        value = shot.get(source) or space.get(source)
        if value:
            camera[key] = value
    if before != camera:
        result['camera_projection'] = {'source': 'CURRENT_SHOT_PROMPT_SPEC',
                                       'legacy_camera_state': before}
    return result


def scoped_interaction(source_action, subject, target, delta_text):
    """Do not turn solo performance into an invented contact event."""
    contact = source_action.get("contact_point") or ("" if source_action.get("interaction_mode") == "NONE" else
        f"{subject}与{target}的接触/反应落点：{delta_text}" if target else "")
    result = {"contact_point": contact}
    if source_action.get("interaction_mode"):
        result["interaction_mode"] = source_action["interaction_mode"]
    elif not target and not contact:
        result["interaction_mode"] = "NONE"
    return result


def constrain_noncontact_sound(sound, action):
    """An explicit no-contact action must not inherit template impact cues."""
    evidence = str(action.get("physical_causality") or "")
    explicit_none = str(action.get("interaction_mode") or "").upper() == "NONE"
    if action.get("contact_point") or not (explicit_none or any(term in evidence for term in ("未触碰", "不接触", "没有接触", "没有触碰"))):
        return copy.deepcopy(sound)
    result = copy.deepcopy(sound)
    result["foley"] = "仅保留已声明动作实际产生的衣料及道具拟音，不添加人物之间的触碰、撞击或未发生的脚步声"
    old = str(result.get("action_sound") or "")
    # Preserve authored audio/BGM policy following the generated cue.
    policy = old.partition("一次因果接触声；")[2] if old.startswith("只强化「") else old
    cue = "本拍人物之间未发生接触，不添加人物接触音效；已声明的笔纸等道具接触拟音保留"
    for previous_cue in (cue, "本拍人物之间未发生接触，不生成接触音效"):
        if policy.startswith(previous_cue):
            policy = policy[len(previous_cue):].lstrip("；")
    result["action_sound"] = cue + ("；" + policy if policy else "")
    return result


def scope_shot_sound(sound, shot_id):
    """Keep local Foley/impact instructions local when the renderer merges sounds."""
    result = copy.deepcopy(sound)
    prefix = f"仅分镜{shot_id}适用："
    for key in ("foley", "action_sound"):
        value = str(result.get(key) or "")
        if value and not value.startswith(prefix):
            result[key] = prefix + value
    return result


def _speaking_shot_duration(shot: dict[str, Any], separated_row: tuple[str, list[dict[str, Any]]] | None,
                            language: str, authored: float, report: list[dict[str, Any]]) -> float:
    """CAMERA_GRAMMAR_V1 speaking-shot duration (tools/speaking_unit_duration.py); appends its report row.

    Only an on-screen line counts: voice-over narration and an offscreen (voice-only) speaker keep the
    authored duration."""
    import speaking_unit_duration as _sud
    spec = shot.get("prompt_spec") or {}
    in_video = (separated_row or (str(spec.get("dialogue") or ""), []))[0]
    lines = [line for line in str(in_video or "").splitlines() if line.strip()]
    if not lines:
        return authored
    role = spec.get("role_semantic_disambiguation") or {}
    speaker = str(role.get("lip_owner_id") or role.get("dialogue_speaker_id") or "")
    offscreen = {str(m.get("character_id") or "") for m in spec.get("cast") or []
                 if str(m.get("face_visibility") or "") == "OFFSCREEN_VOICE_ONLY"}
    if not speaker or speaker in offscreen:
        return authored
    row = _sud.speaking_duration(authored, lines, language, shot.get("dialogue_delivery"))
    if row["action"] != "UNCHANGED" or row.get("advisory"):  # a short-line advisory is reported too
        report.append({"shot_id": str(shot.get("shot_id")), **row})
    return float(row["duration_seconds"])


def monologue_group_durations(contract: dict[str, Any], separated: dict[str, tuple[str, list[dict[str, Any]]]],
                              language: str) -> dict[str, dict[str, Any]]:
    """CAMERA_GRAMMAR_V1 (owner 2026-11-02, lab 化神 E01-VU-002): one speaker's consecutive on-screen lines joined by
    an authored CONTINUOUS_ACTION in one unchanged locked setup are one take.  The 4 s HopsAPI floor is the unit's,
    not each line's: the group's shots run the line estimates back to back (speaking_unit_duration.
    monologue_group_durations), so the prompt's per-line windows carry no multi-second slack.
    Returns shot_id -> report row (with ``duration_seconds``) for every shot of a group of two or more."""
    import speaking_unit_duration as _sud
    modes = {(str(r.get("from_shot_id")), str(r.get("to_shot_id"))): str(r.get("transition_mode") or "").upper()
             for r in contract.get("internal_transition_authoring") or [] if isinstance(r, dict)}

    def speaking(shot: dict[str, Any]) -> tuple[str, list[str]] | None:
        spec = shot.get("prompt_spec") or {}
        in_video = (separated.get(str(shot.get("shot_id"))) or (str(spec.get("dialogue") or ""), []))[0]
        lines = [line for line in str(in_video or "").splitlines() if line.strip()]
        role = spec.get("role_semantic_disambiguation") or {}
        who = str(role.get("lip_owner_id") or role.get("dialogue_speaker_id") or "")
        offscreen = {str(m.get("character_id") or "") for m in spec.get("cast") or []
                     if str(m.get("face_visibility") or "") == "OFFSCREEN_VOICE_ONLY"}
        return (who, lines) if lines and who and who not in offscreen else None

    groups: list[list[dict[str, Any]]] = []
    previous = None
    for shot in contract.get("shots") or []:
        current = speaking(shot)
        plan = (shot.get("prompt_spec") or {}).get("camera_plan") or {}
        joins = (previous is not None and current is not None and groups
                 and current[0] == previous[0][0]
                 and modes.get((str(previous[1].get("shot_id")), str(shot.get("shot_id")))) == "CONTINUOUS_ACTION"
                 and _sud.locked_setup(plan)
                 and _sud.setup_key(plan) == _sud.setup_key((previous[1].get("prompt_spec") or {}).get("camera_plan")))
        if joins:
            groups[-1].append(shot)
        elif current is not None:
            groups.append([shot])
        previous = (current, shot) if current is not None else None
    out: dict[str, dict[str, Any]] = {}
    for group in groups:
        if len(group) < 2:
            continue
        estimates = [_sud.estimated_line_seconds(speaking(s)[1], language, s.get("dialogue_delivery")) for s in group]
        durations = _sud.monologue_group_durations(estimates)
        for shot, estimate, seconds in zip(group, estimates, durations):
            out[str(shot["shot_id"])] = {
                "authored_seconds": float(shot["target_seconds"]), "estimated_line_seconds": estimate,
                "duration_seconds": seconds, "action": "MONOLOGUE_GROUP_BACK_TO_BACK",
                "group_shot_ids": [str(s["shot_id"]) for s in group],
                "group_seconds": round(sum(durations), 3)}
    return out


#: EXTERIOR_LOCATION_STILL_V1: an authored location kind that says outright whether the place is outdoors
_EXTERIOR_KIND = re.compile(r"EXT|OUTDOOR|OUTSIDE|OPEN|室外|户外|外景", re.I)
_INTERIOR_KIND = re.compile(r"INT(?:ERIOR)?\b|INDOOR|INSIDE|室内|内景", re.I)


def location_is_exterior(location: Any, space: dict[str, Any] | None = None) -> bool:
    """EXTERIOR_LOCATION_STILL_V1 (US cartoon "Ransom of Red Chief" E01 2026-12-15: LOC-HILL-PATH -- "a gravel and
    dry-grass path climbing a wooded hill two miles outside town" -- got the series' town production_design, so the
    cave at 78.7 s stood on a town street and Dorset Lane was still drawn as a room).  A place is an exterior when its
    id says so (…-EXT), when its own authored kind says outdoors, or when its own English words name an open place
    (the shared OPEN_LOCATION_WORDING_V1 test, tools/location_kind.py) -- never by the id suffix alone."""
    if str(location or "").strip().upper().endswith("-EXT"):
        return True
    space = space if isinstance(space, dict) else {}
    kind = " ".join(str(space.get(k) or "") for k in ("location_kind", "kind", "interior_exterior")).strip()
    if kind:
        if _INTERIOR_KIND.search(kind):
            return False
        if _EXTERIOR_KIND.search(kind):
            return True
    words = " ".join(str(space.get(k) or "") for k in ("location_en", "location_description_en", "subspace_en"))
    return _location_kind.open_location_text(words)


def location_materials(location: Any, vcc: dict[str, Any], element_names: list[str],
                       zone_names: list[str], space: dict[str, Any] | None = None) -> list[str]:
    """材质细节 for one shot.

    production_design verbatim on a forest-edge scene handed the image model 木构屋架、瓦顶、夯土院墙
    and drew a hut where the space map declares no man-made object (E14 S11-03), so an exterior never
    takes the built-interior clauses.  It used to get a fixed snow/forest/period list instead, which
    put 积雪、松针、粗布 into a contemporary chapel entrance (Abandoned at the Altar E01-S03).  An
    exterior now takes only what its own space map declares for the shot's zones.  ``space``: the shot's
    authored space (location_en / kind), read by ``location_is_exterior`` (EXTERIOR_LOCATION_STILL_V1).
    """
    if location_is_exterior(location, space):
        declared = [name for name in dict.fromkeys(element_names + zone_names) if name]
        return [f"{name}的真实材质" for name in declared[:4]] or ["场景已声明的室外真实材质"]
    return [value.strip() for value in re.split(r"[、，；]", str(vcc.get("production_design") or ""))
            if value.strip()][:4] or ["夯土与粗布材质"]


def performance_variety_grandfathered(editorial_path: Path) -> bool:
    """True when this episode's editorial manifest was already built without PERFORMANCE_VARIETY_V1 (before the layer
    ran on every path): the layer stays off for it, so its prompts -- and any take already paid against them -- keep
    their bytes.  A first build, or a manifest that already carries the layer, is not grandfathered."""
    try:
        previous = json.loads(Path(editorial_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if not isinstance(previous, dict) or not previous.get("shots"):
        return False
    return "performance_variety" not in previous


def _bili_v1(contract: dict[str, Any], episode: str) -> bool:
    """The series runs the BILI_V1 craft profile (craft_profile.py: contract -> brief -> runtime qingshan.json)."""
    try:
        import craft_profile as _cp  # noqa: PLC0415
        return _cp.is_bili_v1(contract, episode=episode)
    except Exception:  # noqa: BLE001 - an unreadable profile is LEGACY
        return False


H3_UNIT_MODEL_PIN = "H3_UNIT_MODEL.json"


def _scene_chunk_module():
    try:
        from tools import h3_scene_chunk as _hc  # noqa: PLC0415
    except ModuleNotFoundError:  # pragma: no cover
        import h3_scene_chunk as _hc  # type: ignore  # noqa: PLC0415
    return _hc


def resolve_h3_unit_model(contract: dict[str, Any], episode: str, out_dir: Path, prefix: str) -> dict[str, Any]:
    """SCENE_CHUNK | LINE_UNIT for this episode, pinned in ``<preprod>/H3_UNIT_MODEL.json`` at its first S2 so a later
    switch flip (qingshan.json / env) never regroups an episode in flight.  An episode whose grouping plan predates the
    pin (compiled by an engine without SCENE_CHUNK) stays LINE_UNIT.  Only MiniMax-H3 lines chunk."""
    _hc = _scene_chunk_module()
    pin = out_dir / H3_UNIT_MODEL_PIN
    env = _hc.normalise(os.environ.get(_hc.ENV))
    try:
        pinned = json.loads(pin.read_text(encoding="utf-8")) if pin.is_file() else {}
    except (OSError, ValueError):
        pinned = {}
    if env:  # lab / emergency override, never written to the pin
        return {"h3_unit_model": env, "source": "env"}
    if _hc.normalise(pinned.get("h3_unit_model")):
        return {"h3_unit_model": _hc.normalise(pinned.get("h3_unit_model")), "source": "pin", "pin": str(pin)}
    if (out_dir / f"{prefix}VIDEO_UNIT_GROUPING_PLAN_V1.json").is_file():
        model, source = _hc.LINE_UNIT, "grandfathered_episode_compiled_before_scene_chunk"
    elif MODEL_CONTRACT.get("model") != "MiniMax-H3":
        model, source = _hc.LINE_UNIT, "video_model_not_h3"
    else:
        model = _hc.resolve_runtime(episode, contract=contract,
                                    craft_profile="BILI_V1" if _bili_v1(contract, episode) else "LEGACY")
        source = "resolved"
    try:
        write_json(pin, {"schema": "nalu.h3_unit_model_pin.v1", "episode": episode, "h3_unit_model": model,
                         "source": source, "recorded_at": now()})
    except OSError:
        pass
    return {"h3_unit_model": model, "source": source, "pin": str(pin)}


def apply_scene_chunk_durations(editorial: dict[str, Any], language: str) -> list[dict[str, Any]]:
    """SCENE_CHUNK: every editorial shot plays its natural in-chunk time (line + pad, lead-in reaction, entrance,
    2 s insert; tools/h3_scene_chunk.natural_shot_seconds) instead of the 4 s single-unit floor."""
    _hc = _scene_chunk_module()
    rows = []
    for shot in editorial.get("shots") or []:
        before = float(shot.get("duration_seconds") or 0)
        after = _hc.natural_shot_seconds(shot, language)
        shot["duration_seconds"] = after
        rows.append({"shot_id": shot.get("shot_id"), "line_unit_seconds": before, "scene_chunk_seconds": after})
    editorial["runtime_seconds"] = round(sum(float(s["duration_seconds"]) for s in editorial.get("shots") or []), 3)
    editorial["h3_unit_model"] = "SCENE_CHUNK"
    editorial["dialogue_language"] = language
    editorial["scene_chunk_durations"] = rows
    return rows


def _bili_field_sources(source_action: dict[str, Any]) -> dict[str, str]:
    """BILI_V1: "authored" | "fallback" per template-backed action field (tools/bili_carry.FALLBACK_FIELDS)."""
    return {field: ("authored" if str(source_action.get(field) or "").strip() else "fallback")
            for field in ("motion_direction", "physical_causality", "microexpression_design",
                          "physical_action_design", "contact_point")}


def _bili_prop_fields(entity: dict[str, Any], spec: dict[str, Any], prop_id: str) -> dict[str, Any]:
    """BILI_V1: the prop's English name / description and its holder + hand (shot prop row wins over the entity)."""
    shot_row = next((r for r in spec.get("props") or [] if isinstance(r, dict)
                     and str(r.get("prop_id") or "") == prop_id), {})
    out: dict[str, Any] = {}
    for key in ("english_name", "description_en", "holder_id", "owner_id", "held_by", "hand"):
        value = shot_row.get(key) or entity.get(key)
        if value:
            out[key] = value
    return out


def empty_frame_entry(spec: dict[str, Any], entry: str, completion: str) -> str:
    """continuity_plan.empty_frame_entry (INSERT_NO_CARRIED_BODY_V1 at S2; shared with prompt_batch_qa)."""
    import continuity_plan as _cp  # noqa: PLC0415 -- same directory
    return _cp.empty_frame_entry(spec, entry, completion)


def build_editorial(contract: dict[str, Any], plan_rows: list[dict[str, Any]],
                    index: SpaceIndex, engine: Engine, episode: str,
                    contract_path: Path, gsm_path: Path,
                    root: Path, requirements: dict[str, Any] | None = None,
                    variety_grandfathered: bool = False,
                    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    # dialogue language set by main() via Engine.set_dialogue_language (stand-in engines: zh)
    language = getattr(engine, "language", "zh")
    try:  # SET_STATE_FROM_ACTION_V1 at S2: doors / windows follow what a frozen in-flight contract's shots do to them
        import continuity_plan as _cp_sets  # noqa: PLC0415 -- same directory
        _cp_sets.refresh_set_states(contract.get("shots") or [])
    except Exception:  # noqa: BLE001 -- the ledger refresh never breaks S2
        pass
    vcc = contract.get("visual_culture_contract") or {}
    palette = vcc.get("palette_system") or {}
    audio = contract.get("audio_contract") or {}
    ambient = audio.get("ambient_by_scene") or {}
    bgm_value = audio.get("bgm")
    bgm_rule = str((bgm_value.get("declaration") if isinstance(bgm_value, dict) else bgm_value) or "")
    scenes = {str(row["scene_id"]): row for row in contract.get("scene_states") or []}
    by_shot = {str(row["shot_id"]): row for row in plan_rows}
    entities = {str(row["character_id"]): row for row in contract.get("character_entities") or []}
    props_by_id = {str(row["entity_id"]): row for row in contract.get("non_character_entities") or []}
    bible = wardrobe_bible(contract, episode, requirements)
    bible_by_name = {row["character"]: row for row in bible["characters"]}
    forbidden = [str(row) for row in vcc.get("forbidden_influences") or []]
    # CAMERA_GRAMMAR_V1: mark camera plans so the grouped direction caps relax and the H3 camera clause
    # adds film-grammar wording; episodes outside the policy keep their plans byte-identical.
    import camera_grammar_policy as _camera_grammar
    camera_grammar = _camera_grammar.active(contract, episode=episode)
    bili = _bili_v1(contract, episode)  # BILI_V1 craft profile (CHANGE_SPEC WP4); LEGACY keeps every field below
    import character_reference_sheet as _reference_sheet
    _REFERENCE_SHEET_POLICY["active"] = bool(camera_grammar and MODEL_CONTRACT["model"] == "MiniMax-H3"
                                             and _reference_sheet.active(contract, episode=episode))
    if camera_grammar:
        _H3_ENGLISH_NAMES.update({str(row.get("character_id")): str(row.get("english_name") or "").strip()
                                  for row in contract.get("character_entities") or []
                                  if str(row.get("english_name") or "").strip()})

    # V.O. narration (tools/voice_over_narration.py): a line whose speaker is a VOICE_ONLY_NO_PLATE
    # character never reaches the video model.  It is moved to prompt_spec.voice_over here; S4
    # synthesizes it, S7 mixes and captions it.  No V.O. speaker -> nothing below changes.
    vo_ids = _vo.voice_over_character_ids(entities)
    separated: dict[str, tuple[str, list[dict[str, Any]]]] = {}
    if vo_ids:
        window_rows: list[dict[str, Any]] = []
        clock = 0.0
        for shot in contract.get("shots") or []:
            sid = str(shot["shot_id"])
            in_video, vo_rows = _vo.separate_voice_over(
                str((shot.get("prompt_spec") or {}).get("dialogue") or ""), entities, language, vo_ids=vo_ids)
            separated[sid] = (in_video, vo_rows)
            window_rows.append({"shot_id": sid, "start": round(clock, 3),
                                "has_in_video": bool(in_video.strip()), "voice_over": vo_rows})
            clock = round(clock + float(shot["target_seconds"]), 3)
        for check in _vo.window_failures(
                window_rows, clock, lambda text: _npr.min_dialogue_seconds(text, None, language)):
            if check["status"] != "PASS":
                raise ValueError(
                    f"VOICE_OVER_WINDOW_TOO_SHORT:{check['shot_id']}:{check['need']:.2f}:{check['have']:.2f}")

    shots: list[dict[str, Any]] = []
    all_splits: list[dict[str, Any]] = []
    cursor = 0.0
    duration_report: list[dict[str, Any]] = []
    # CAMERA_GRAMMAR_V1 grouping inputs: the authored incoming transition (top-level list row, else the
    # shot's own internal_transition_authoring) and the visible subjects, so grouping can cut where the
    # writer cut.  Episodes outside the policy get neither field.
    authored_modes = {(str(r.get("from_shot_id")), str(r.get("to_shot_id"))): str(r.get("transition_mode") or "")
                      for r in contract.get("internal_transition_authoring") or [] if isinstance(r, dict)}
    previous_shot_id = ""
    group_rows = monologue_group_durations(contract, separated, language) if camera_grammar else {}
    for shot in contract.get("shots") or []:
        shot_id = str(shot["shot_id"])
        scene_id = str(shot["scene_id"])
        scene = scenes.get(scene_id) or {}
        # A cross-cut scene (E15 S03 2026-11-09: inside the hut ↔ Qinming behind a rock ↔ the mastiff by the
        # lean-to) has shots in another space.  ``shot_scene_overrides[shot_id]`` replaces that shot's
        # location / weather / lighting / palette only; every other shot keeps its scene row unchanged.
        override = (contract.get("shot_scene_overrides") or {}).get(shot_id) or {}
        if override:
            scene = {**scene, **{k: v for k, v in override.items()
                                 if k in {"location_id", "weather", "lighting", "palette", "weather_provenance"} and v}}
        row = by_shot[shot_id]
        duration = float(shot["target_seconds"])
        if shot_id in group_rows:  # monologue group: lines back to back, the 4 s floor is the unit's
            duration = float(group_rows[shot_id]["duration_seconds"])
            duration_report.append({"shot_id": shot_id, **group_rows[shot_id]})
        elif camera_grammar:  # CAMERA_GRAMMAR_V1: a speaking shot runs line + 0.5 s (3-5 s), reported, never blocked
            duration = _speaking_shot_duration(shot, separated.get(shot_id), language, duration, duration_report)
        start_seconds = round(cursor, 3)
        cursor = round(cursor + duration, 3)
        spec = shot.get("prompt_spec") or {}
        role = spec.get("role_semantic_disambiguation") or {}
        source_dialogue, voice_over = separated.get(shot_id) or (str(spec.get("dialogue") or ""), [])
        if voice_over and str(role.get("dialogue_speaker_id") or "") in vo_ids:
            # The authored speaker role names the narrator.  In the video the speaker (if any) is the
            # first in-video line's; a V.O.-only shot has no on-screen speaker and no lip owner.
            role = copy.deepcopy(role)
            first = _vo.partition_line((source_dialogue.splitlines() or [""])[0], language)[0].strip()
            first_id = _vo.speaker_index(entities).get(first, "") if first else ""
            visible_ids = {str(member.get("character_id") or "") for member in spec.get("cast") or []
                           if str(member.get("face_visibility") or "") != "OFFSCREEN_VOICE_ONLY"}
            role["dialogue_speaker"] = str((entities.get(first_id) or {}).get("canonical_name") or "")
            role["dialogue_speaker_id"] = first_id
            role["lip_owner_id"] = first_id if first_id in visible_ids else ""
            role["voice_over_speaker_ids"] = sorted({line["character_id"] for line in voice_over})
        source_action = spec.get("action") or {}
        combat = source_action.get("combat_choreography") if isinstance(
            source_action.get("combat_choreography"), dict) else None
        # COMBAT_UNIT_DIRECTION_V1 (Roger 2026-11-06, E15 成片审看：打斗像静态 PPT): every fallback below
        # used to end a COMBAT beat on 「…并保持 / 随后保持 / 停在」, so a 1.5–2.5 s exchange was told three
        # times to settle and hold.  A COMBAT beat gets real-time wording instead; authored text still wins.
        combat_beat = normalize_action_kind(source_action.get("action_kind")) == "COMBAT"
        entry = str(shot.get("entry_state") or "")
        completion = str(shot.get("completion_state") or "")
        primary = str(source_action.get("primary_action") or "")
        # Historical E01 contracts predate explicit beat endpoints.  Preserve
        # their replay compatibility, but never synthesize those authored facts
        # for a new portable production merely to satisfy a downstream gate.
        missing_endpoints = [
            name for name, value in (
                ("entry_state", entry), ("completion_state", completion)
            ) if not value
        ]
        if missing_endpoints and _policy_profile.is_current():
            raise RuntimeError(
                "CURRENT_PORTABLE_SHOT_ENDPOINTS_REQUIRED:"
                f"{shot_id}:{','.join(missing_endpoints)}"
            )
        if not entry:
            entry = "动作开始前：主体处于初始状态"
        if not completion:
            completion = f"动作完成后：{primary or '主体保持当前状态'}"
        carried_entry = entry
        entry = empty_frame_entry(spec, entry, completion)
        evidence = shot.get("state_delta_evidence") or {}
        dims = [str(value) for value in shot.get("state_delta_dimensions") or []]
        first_dim = dims[0] if dims else ""
        first_ev = evidence.get(first_dim) or {}
        arc_entry = str(first_ev.get("entry") or entry)
        if entry != carried_entry and arc_entry == carried_entry:
            arc_entry = entry
        arc_exit = str(first_ev.get("exit") or completion)
        delta_text = "；".join(
            f"{name}：{(evidence.get(name) or {}).get('entry')}→{(evidence.get(name) or {}).get('exit')}"
            for name in dims
        ) or f"{entry}→{completion}"

        dialogue, splits = split_dialogue(source_dialogue,
                                         engine.dialogue_limit, engine.dialogue_length,
                                         language)
        for entry_row in splits:
            all_splits.append({"shot_id": shot_id, **entry_row})

        room_id = str(row["room_id"])
        room = index.rooms.get(room_id) or {}
        element_names = [core_name(element.get("name") or "") for element in index.elements(room_id)
                         if str(element.get("zone_id")) in row["zone_ids"]]
        zone_names = [core_name((index.zones[zone_id].get("name") or "")) for zone_id in row["zone_ids"]]

        cast_rows = spec.get("cast") or []
        cast: list[dict[str, Any]] = []
        for order, member in enumerate(cast_rows):
            name = str(member.get("character") or "")
            cast.append({
                "character": name,
                "character_id": str(member.get("character_id") or ""),
                "screen_slot": str(member.get("screen_slot") or screen_slot(
                    name, shot, order, str(member.get("character_id") or ""), spec)),  # authored slot wins
                "depth_plane": "PRIMARY_ACTION_PLANE" if order < 2 else "REACTION_PLANE",
                "face_visibility": ("ENTERS_IN_SHOT_NOT_IN_FIRST_FRAME" if member.get("first_frame_visible", True) is False
                                    else str(member.get("face_visibility") or "VISIBLE_PER_FRAME_CONTENT")),
                "identity_card_required": True,
                "entity_presence": (role.get("entity_presence") or {}).get(str(member.get("character_id") or "")),
            })
        dialogue, cast = bind_dialogue_cast(dialogue, cast, entities, language)
        declared_beings = {str(p.get("prop_id") or "") for p in spec.get("props") or []
                           if isinstance(p, dict) and str(p.get("kind") or "").upper() in {"CREATURE", "ANIMAL"}}
        # Roger 2026-11-07 (E15 fight redesign ①): a contract prop row flagged video_reference_card asks for
        # the prop's LOCKED card as an @Image reference of the video unit (append_h3_prop_plates).
        card_props = {str(p.get("prop_id") or "") for p in spec.get("props") or []
                      if isinstance(p, dict) and p.get("video_reference_card")}
        props = [{
            "prop": str(props_by_id[prop_id].get("name") or prop_id),
            "prop_id": prop_id,
            "anchor": "PRIMARY_ACTION_PLANE",
            "continuity_scope": "SCENE_OR_RECURRING_PROP",
            "note": str(props_by_id[prop_id].get("note") or ""),
            **({"video_reference_card": True} if prop_id in card_props else {}),
            # CAMERA_GRAMMAR_V1 director prompt: a creature/animal card is a visible subject, not a prop.
            # A contract shot that itself marks the prop row kind CREATURE/ANIMAL gets the same treatment
            # (nalu E13: the spiked leopard was counted as a prop and the unit said "exactly 1 living entity").
            **(_being_fields(props_by_id[prop_id]) if camera_grammar or prop_id in declared_beings else {}),
            # BILI_V1 (WP4 item 5): the English description and who holds it reach the H3 roster
            **(_bili_prop_fields(props_by_id[prop_id], spec, prop_id) if bili else {}),
        } for prop_id in row["prop_ids"] if prop_id in props_by_id]

        subject = str(role.get("primary_actor") or "")
        patient = str(role.get("action_patient") or "")
        actor_kind = str(role.get("primary_actor_kind") or "CHARACTER").upper()
        if not subject:
            subject = "环境本身（无人物空镜）" if actor_kind == "ENVIRONMENT" else (
                cast[0]["character"] if cast else "画内主体")
        target = patient or (element_names[0] if element_names else str(row["zone_id"]))

        intensity = 1 + (1 if cast_rows else 0) + (1 if dialogue else 0)
        intensity += 1 if "！" in dialogue else 0
        intensity += 1 if len(dims) >= 3 else 0
        intensity = max(1, min(5, intensity))

        actor_performance: dict[str, Any] = {}
        for member in cast:
            state = (role.get("entity_states") or {}).get(member["character_id"]) or completion
            actor_performance[member["character"]] = {
                "expression_arc": f"{arc_entry}→{arc_exit}",
                "continuous_micro_action": (
                    f"呼吸连续；{member['character']}的眼神先于头部改变一次，"
                    f"眼睑与下颌只在因果点响应"),
                "event_reaction": (
                    f"接触瞬间被「{primary or entry}」的力道带动一次，身体继续移动到「{state}」，不摆姿势"
                    if combat_beat else
                    f"只对「{primary or entry}」发生一次可见反应，随后保持「{state}」"),
                "body_sync": (
                    f"重心先动，手臂与兵器随后，接触后肩背吸收冲击并继续移动到「{state}」，不定格不复位"
                    if combat_beat else
                    f"视线先动，下颌与肩颈随后，重心最后完成并停在「{state}」，不复位不重演"),
                "state_authority": state,
            }

        delivery = None
        if dialogue:
            spoken_all = dialogue.partition("：")[2]
            first_line_spoken = dialogue.split("\n")[0].partition("：")[2]
            emphasis = first_clause(first_line_spoken) or first_line_spoken.strip()
            if emphasis not in spoken_all:
                emphasis = first_line_spoken.strip()
            delivery = {
                "pace": "自然克制，按原文停连，不均匀播报",
                "pause_map": "只在原文逗号、问号、感叹号处短停；句末留半拍给对方反应",
                "emphasis_words": [emphasis],
                "volume_arc": "贴近现场音量起句，重音轻抬，句末收回，不喊叫",
                "breath_pattern": "开口前一次短吸气，长句在原文停连处补气，不切断词组",
                "delivery_transition": f"由「{arc_entry}」的心理起点讲到「{arc_exit}」的明确落点",
                "line_count": len(dialogue.split("\n")),
                "character_limit_per_line": engine.dialogue_limit,
                "spoken_lengths": [engine.dialogue_length(line.partition("：")[2])
                                   for line in dialogue.split("\n")],
            }

        depth_layers = [
            f"前景：{element_names[0] if element_names else zone_names[0]}（{row['zone_id']} 内已声明的固定物）",
            # no-cast mid layer: the shot's own subject (a creature, or the environment), never 夜无疆's snow
            f"中景：{'、'.join(member['character'] for member in cast) or subject}执行「{primary or entry}」",
            f"背景：{room.get('name') or room_id} 的 {'、'.join(zone_names)} 纵深",
        ]
        if len(element_names) > 1:
            depth_layers.append(f"纵深补充：{element_names[1]}")
        materials = location_materials(row.get("location_id") or row.get("location"), vcc,
                                       element_names, zone_names, spec.get("space"))
        env_motion = [
            f"天候：{scene.get('weather')}（只做连续微动，不做特效）",
            f"光源微动：{scene.get('lighting')}",
        ]
        if ambient.get(scene_id):
            env_motion.append(f"与现场声一致的可见微动：{ambient.get(scene_id)}")

        visual = {
            "depth_layers": depth_layers,
            "scale_anchor": (
                f"以 {element_names[0] if element_names else zone_names[0]} 与人物肩宽保持真实比例；"
                f"place map {row['global_space_map_id']} 的坐标单位为米"),
            "key_light": f"{scene.get('lighting')}；{vcc.get('lighting_language')}",
            "atmosphere": f"{scene.get('weather')}；{vcc.get('image_texture')}",
            "environmental_motion": env_motion,
            "material_detail": materials,
            "still_prompt_contract": (
                f"首帧只表现 entry_state「{entry}」；严禁出现 completion_state「{completion}」"),
            "video_motion_contract": (
                f"从「{entry}」经「{primary or delta_text}」到「{completion}」实时完成，接触后继续位移，不定格不慢放"
                if combat_beat else
                f"从「{entry}」经「{primary or delta_text}」到「{completion}」一次完成并保持结果态"),
            "palette": {
                "dominant": str(palette.get("base") or "靛黑夜色"),
                "contrast": str(palette.get("skin") or "冷白肤色"),
                "accent": str(palette.get("accent") or "橘红太阳石"),
            },
        }
        sound = {
            "ambience": str(ambient.get(scene_id) or f"{scene.get('weather')}的现场底声"),
            "foley": (
                f"近景真实接触声，来自「{shot.get('blocking')}」中的衣料、脚步与"
                f"{'、'.join(item['prop'] for item in props) or '固定物'}"),
            "action_sound": f"只强化「{primary or entry}」一次因果接触声；{bgm_rule}",
        }
        sound = constrain_noncontact_sound(sound, source_action)
        sound = scope_shot_sound(sound, shot_id)
        negatives = [*forbidden,
                     "冻结帧、速度斜坡或慢动作",
                     "首帧出现 completion_state",
                     "外置配乐、旁白或字幕",
                     "跨镜头动作循环或复位重演"]

        prompt_spec = {
            "space": {
                "global": index.episode_map_id,
                # Transition contracts require a stable non-empty location;
                # legacy scene rows may omit location_id, so use the authored
                # room identity as the canonical fallback.
                "location": str(scene.get("location_id") or row.get("room_id") or row.get("global_space_map_id") or "UNKNOWN_LOCATION"),
                "subspace": str(row["subspace_id"]),
                # EXTERIOR_LOCATION_STILL_V1 (US cartoon E01 2026-12-15): the authored place words travel with the
                # id, so scene_location_words / the location still say "a gravel and dry-grass path climbing a
                # wooded hill…" instead of the id made readable ("Hill path") read as a room
                **{key: str(value) for key, value in ((spec.get("space") or {}).items()
                                                      if isinstance(spec.get("space"), dict) else ())
                   if key in ("location_name", "location_en", "location_kind") and str(value or "").strip()},
            },
            "scene_state": {
                "time": str(scene.get("time_id") or ""),
                "weather": str(scene.get("weather") or ""),
                "lighting": str(scene.get("lighting") or ""),
                # A room scene must not inherit the episode-level outdoor colour cast.  The
                # contract's ``palette_system.base`` is the whole episode's answer ("靛黑夜色、
                # 雪面月色青蓝、林木深青灰"), and every INTERIOR_NO_WEATHER scene was handing it to
                # the provider as 「综合色调=…」 — E11-VU-030's reverse shot then drifted outdoors
                # (雪地、木栅栏、白桦林) inside a 堂屋 dialogue.  An interior scene carries its own
                # authoring; only a scene that admits the weather keeps the episode palette.
                "palette": str(scene.get("palette")
                               or ("" if "INTERIOR" in str(scene.get("weather_provenance") or "").upper()
                                   or str(scene.get("weather_provenance") or "").endswith("NO_WEATHER")
                                   else palette.get("base") or "")),
                # writer production fields required by tools/sd2_background_ecology_contract.py
                # (BEAT_n_WRITER_AMBIENT_LIFE_MISSING / BEAT_n_WEATHER_PROVENANCE_MISSING); passed
                # through verbatim from the generation contract, never synthesised here.
                "ambient_life": scene.get("ambient_life"),
                "weather_provenance": scene.get("weather_provenance"),
            },
            "cast": cast,
            "props": props,
            "camera": (
                f"{shot.get('shot_size')}／{shot.get('camera')}；机位 {row['angle_id']}，"
                f"轴线 {row['axis_id']}，子空间 {row['subspace_id']}"),
            "action": {
                "t0_seconds": start_seconds,
                "t1_seconds": round(start_seconds + duration, 3),
                "start_state": entry,
                "primary_action": primary or entry,
                "completion_state": completion,
                **scoped_interaction(source_action, subject, target, delta_text),
                "motion_direction": (
                    f"沿已声明轴线「{shot.get('axis')}」（{row['axis_id']}）单一方向"
                    f"由「{entry}」到「{completion}」，不反向复位"),
                "physical_causality": source_action.get('physical_causality') or (
                    f"{subject}发起「{primary or entry}」→ {target} 承受 → 结果停在「{completion}」；"
                    f"接触先发生，眼神与下颌随后，肩颈与重心最后完成" if target else
                    f"{subject}完成本镜动作「{primary or entry}」，到达「{completion}」；不增加接触对象"),
                "freeze_or_speed_ramp_forbidden": True,
                # A combat beat owes the engine three more facts than an ordinary beat: where the
                # force comes from, what the single contact does to the receiving body, and the
                # authored attack/defence chain itself.  tools/grouped_performance_contract rejects
                # a COMBAT beat without them, and tools/performance_tempo_gate then prices the
                # action windows as real-time fighting instead of a silent pose slideshow.
                **({"force_origin": combat["attack_defense_chain"]}
                   if combat else {}),
                **({"primary_feedback": combat["contact_and_force"],
                    "contact_point": combat["contact_and_force"]}
                   if combat else {}),
                # When in the beat the single contact lands.  Authored as an offset from the beat's
                # own start; the gate reads it against the beat's absolute start inside the unit and
                # requires it inside 25%–75% of the beat and within 1.2 s of the beat start.
                # The writer authors an offset inside the beat; the contract records it in episode
                # seconds plus the basis, and the exec-plan compiler rebases it onto the unit
                # (the gate's contact window is unit-relative).
                **({"contact_time_seconds": round(start_seconds + float(source_action["contact_time_seconds"]), 3),
                    "contact_time_basis": "EPISODE_ABSOLUTE"}
                   if isinstance(source_action.get("contact_time_seconds"), (int, float)) else {}),
                # CAMERA_GRAMMAR_V1: carry the writer's performance (emotion / delivery_en) through so the
                # H3 renderer can direct the line; other contracts keep their action mapping byte-identical.
                **({"performance": source_action["performance"]}
                   if (camera_grammar or bili) and isinstance(source_action.get("performance"), dict) else {}),
                # optional authored listener behaviour (English) for DIRECTOR_PROMPT_V2; absent == unchanged
                **({"listener_reaction_en": source_action["listener_reaction_en"]}
                   if source_action.get("listener_reaction_en") else {}),
                # who reacts (Mac line L01 E01 2026-12-08): without the owner list the renderers gave the leader's
                # knife push to every listener and 商余烬's coughing to the speaking Hunt Leader
                # ACTION_BEATS_V1 (Mac line L02): a fight beat keeps its own playing time and beat index
                **({"action_beat": dict(source_action["action_beat"])}
                   if isinstance(source_action.get("action_beat"), dict) else {}),
                # ACTION_AFTER_LINE_V1 (焚骨宴 E12 VU-005): the compiler's "written after the line" mark reaches the
                # renderer -- it was dropped here and the basket went onto the cart before the line again
                **({"after_line": True} if source_action.get("after_line") is True else {}),
                **({key: list(source_action[key]) for key in ("listener_reaction_by", "lead_in_reaction_by",
                                                              "co_actor_ids")
                    if isinstance(source_action.get(key), list) and source_action.get(key)}),
                # BILI_V1 (WP4 item 4): the writer's lead-in reaction / business twins, and which template-backed
                # fields the writer authored (the V2 prompt states authored facts; WP7 reports the fallback share)
                **({key: source_action[key] for key in ("lead_in_reaction_en", "business_en")
                    if source_action.get(key)} if bili else {}),
                **({"field_sources": _bili_field_sources(source_action)} if bili else {}),
                "microexpression_design": source_action.get('microexpression_design') or (
                    "眼神盯住对手的兵器，接触瞬间咬牙发力，受力后呼吸加重；表情随动作连续变化，不停顿摆姿势"
                    if cast_rows and combat_beat else
                    f"眼神先于头部改变一次，呼吸与下颌在因果点响应，随后保持「{arc_exit}」"
                    if cast_rows else
                    # 2026-10-16 (miniPC 《画皮》 E01 S5): the no-cast fallback spelled 夜无疆's snow, so a
                    # dry-weather scene got snowfall and a creature shot read "no one acts"; it now names only
                    # the registered subject and the scene's own weather/light.
                    f"无真人表情；只表现本镜已登记主体的动作，环境微变化限于「{scene.get('weather') or '本场天气'}」下的"
                    f"光影与空气，不新增天气或物件"),
                # Authored design wins; the template is only a fallback.  Before
                # this, an authored physical_action_design was silently replaced.
                "physical_action_design": source_action.get('physical_action_design') or (
                    f"「{primary or entry}」实时完成：起势→接触或闪避→受力反馈→移到新位置「{completion}」；"
                    f"接触后身体继续移动，禁止定格、摆姿势或慢动作"
                    if combat_beat else
                    f"「{primary or entry}」一次完成并停在「{completion}」；"
                    f"尾帧保留呼吸、衣料与道具惯性微动，禁止循环、复位或另起动作"),
                # Was hard-coded NON_COMBAT.  is_combat_unit trusts declared kinds
                # once every beat has one, so the constant classified every unit
                # on this line as non-combat and skipped every combat check.  The
                # authored kind passes through; a contract that declares none
                # keeps NON_COMBAT exactly as before.
                "action_kind": normalize_action_kind(source_action.get("action_kind")),
                **({"state_delta_mode": str(source_action["state_delta_mode"]).strip().upper()}
                   if source_action.get("state_delta_mode") else {}),
                **({"state_delta_semantics": str(source_action["state_delta_semantics"]).strip().upper()}
                   if source_action.get("state_delta_semantics") else {}),
                "subject_id": str(source_action.get("subject_id") or ""),
                "patient_id": str(source_action.get("patient_id") or ""),
                # CREATURE_BINDING_V1: who starts the move and who takes it (a creature's roar, an array laid around
                # the creature) -- the exchange camera's origin and receiver; dropped here before
                **({"initiator_entity_id": str(source_action["initiator_entity_id"])}
                   if source_action.get("initiator_entity_id") else {}),
                **({"target_entity_id": str(source_action["target_entity_id"])}
                   if source_action.get("target_entity_id") else {}),
                "state_delta_dimensions": dims,
                "state_delta_evidence": evidence,
            },
            "performance": {
                "psychological_state": (
                    f"只处理当前一拍「{primary or entry}」，不预演后续情节"),
                "emotion": (
                    "情绪外露但仍克制" if "！" in dialogue else
                    "试探与追问" if "？" in dialogue else
                    "克制而有明确因果落点" if cast_rows else
                    "无人物情绪，只有环境压迫感"),
                "emotion_intensity": intensity,
                "expression_arc": f"{arc_entry}→{arc_exit}",
                "continuous_micro_action": (
                    "呼吸连续，眼神先动，眼睑与下颌只在因果点变化一次"
                    if cast_rows else "本镜已登记主体与场景光影保持连续微动，不新增天气或物件"),
                "event_reaction": (spec.get('performance') or {}).get('event_reaction') or (
                    f"接触瞬间被「{primary or entry}」的力道带动，继续移动到「{completion}」，不摆姿势"
                    if combat_beat else
                    f"对「{primary or entry}」只发生一次可见反应，随后保持「{completion}」"),
                "body_sync": (spec.get('performance') or {}).get('body_sync') or (
                    "重心先动，手臂与兵器随后，接触后肩背吸收冲击并继续移动，不定格"
                    if cast_rows and combat_beat else
                    "视线先行，下颌与肩颈随后，手部或重心最后完成并保持"
                    if cast_rows else
                    # A no-cast COMBAT beat (a tree crashing down mid-fight) is still a fight beat: it must not
                    # end on 「并保持」 (E15 VU-028 2026-11-09, blind prompt review: "complete one change … and hold").
                    "环境力学按同一方向完成一次变化，余势继续，不定格"
                    if combat_beat else "环境力学按同一方向完成一次变化并保持"),
                "actor_performance": actor_performance,
            },
            "dialogue": dialogue,
            **({"voice_over": voice_over} if voice_over else {}),
            # authored delivery rate (tools/dialogue_cut_safety.py reads
            # spec.dialogue_delivery.chinese_characters_per_second); passed through verbatim
            # (only when in-video dialogue remains: a narration-only shot is silent picture, and
            # grouped_performance_contract forbids dialogue_delivery on a shot with no dialogue)
            **({"dialogue_delivery": shot["dialogue_delivery"]}
               if dialogue and isinstance(shot.get("dialogue_delivery"), dict) else {}),
            "visual_design": visual,
            # The authored combat chain travels at spec level too: the compiler requires it on any
            # beat declared COMBAT (tools/grouped_performance_contract).
            **({"combat_choreography": combat} if combat else {}),
            # Writer-declared wuxia profile signals (tools/wuxia_combat_profile_selector): the compiler
            # lifts them onto the unit, so a unit can opt out of an inferred PRIMARY_ACTION profile.
            **({"wuxia_combat_profile_signals": spec["wuxia_combat_profile_signals"]}
               if isinstance(spec.get("wuxia_combat_profile_signals"), dict) else {}),
            # COMBAT_EXCHANGE_V1 is opt-in by declaration on the prompt spec (configs/COMBAT_EXCHANGE_V1.json);
            # the projection dropped it, so the exchange gate silently stayed NOT_ACTIVE on E15 (2026-11-07).
            **({"combat_exchange_policy": str(spec["combat_exchange_policy"])}
               if str(spec.get("combat_exchange_policy") or "").strip() else {}),
            "sound_design": sound,
            "audio_contract": "SAME_VIDEO_TASK_NATIVE_AUDIO" if dialogue else "DIEGETIC_OR_SILENT_NO_TTS",
            "negative_prompts": negatives,
            "referent_resolution_contract": spec.get("referent_resolution_contract"),
            # director-authored camera plan (generation contract prompt_spec.camera_plan) — the
            # grouping builder treats a first-shot camera_plan as authoritative
            **({"camera_plan": ({**spec["camera_plan"], "camera_grammar": "CAMERA_GRAMMAR_V1"}
                                if camera_grammar else spec["camera_plan"])}
               if isinstance(spec.get("camera_plan"), dict) else {}),
            **({"wardrobe_state_overrides": spec["wardrobe_state_overrides"]} if isinstance(spec.get("wardrobe_state_overrides"), dict) else {}),
            **({"wardrobe_reference_exclusions": spec["wardrobe_reference_exclusions"]} if isinstance(spec.get("wardrobe_reference_exclusions"), dict) else {}),
            "role_semantic_disambiguation": role,
            "keyframe_source": str(shot.get("keyframe_source") or "entry_state"),
            "expected_keyframe_filename": f"{shot_id}-keyframe-v1.png",
            # seq=12 / engine e19: an authored per-shot identity re-anchor request is passed through verbatim
            **({"identity_reanchor_required": True, "identity_reanchor_reason": spec.get("identity_reanchor_reason")}
               if spec.get("identity_reanchor_required") else {}),
            # CONTINUITY_V1 ledger (screenplay_compile): who stands where, each staged prop's description + holder /
            # place, door state.  The H3 renderers read it off the unit's ordered_prompt_specs; dropping it here left
            # the SCENE_CHUNK prompt with no prop description (焚骨宴 E01 2026-12-04: the writer's 粗陶洗衣盆 at 阿拾's
            # hand became a white enamel basin in the middle of the yard).  Passed through without ``present``: that
            # key drives h3_scene_chunk.inject_room_presence, which adds cast rows the editorial actor_performance
            # does not cover (validate_beat failed 4.0 and S2 fell back to LINE_UNIT on 焚骨宴 E02, 2026-12-04) and
            # was never live in production; turning room presence on is its own change.
            # a customer's script: the time S1 gave this shot's action (staging_review.fit_timing)
            # STEADY_TAKE_V1: ``same_take`` -- this shot goes on in the picture of the one before
            **{k: spec[k] for k in ("action_seconds", "action_lead_seconds", "same_take") if spec.get(k)},
            **({"continuity": {k: copy.deepcopy(v) for k, v in spec["continuity"].items() if k != "present"}}
               if isinstance(spec.get("continuity"), dict) else {}),
        }
        if entry != carried_entry and isinstance(prompt_spec.get("continuity"), dict):
            # INSERT_NO_CARRIED_BODY_V1: the carried previous body action leaves the empty frame's ledger too
            for key in ("entry", "entry_en", "entry_carried_from"):
                prompt_spec["continuity"].pop(key, None)
        if delivery is not None:
            prompt_spec["dialogue_delivery"] = delivery
            # merge the authored rate (contract shot.dialogue_delivery) so
            # tools/dialogue_cut_safety.py reads chinese_characters_per_second
            if isinstance(shot.get("dialogue_delivery"), dict):
                prompt_spec["dialogue_delivery"].update(
                    {key: value for key, value in shot["dialogue_delivery"].items() if value is not None})

        visible_names = [member["character"] for member in cast
                         if member["face_visibility"] != "OFFSCREEN_VOICE_ONLY"]
        shots.append({
            "shot_id": shot_id,
            "scene_id": scene_id,
            "duration_seconds": duration,
            "start_seconds": start_seconds,
            "model": MODEL_CONTRACT["model"],
            "resolution": MODEL_CONTRACT["resolution"],
            "aspect_ratio": MODEL_CONTRACT["aspect_ratio"],
            "shot_size": shot.get("shot_size"),
            "axis": shot.get("axis"),
            "blocking": shot.get("blocking"),
            "entry_state": entry,
            "completion_state": completion,
            "angle_id": row["angle_id"],
            "axis_id": row["axis_id"],
            "subspace_id": row["subspace_id"],
            "room_id": room_id,
            "zone_id": row["zone_id"],
            "global_space_map_id": row["global_space_map_id"],
            "prompt_spec": prompt_spec,
            # BILI_V1 director short reaction / insert unit (director_pass._apply_short_units, H3 <= 2 s): the
            # grouping builder requests it at the provider minimum instead of padding it to the unit floor
            **({"director_short_unit": dict(spec["director"]["short_unit"])}
               if isinstance(spec.get("director"), dict) and isinstance(spec["director"].get("short_unit"), dict)
               else {}),
            "wardrobe_contract": {
                "schema": bible["schema"],
                "episode_bible_id": bible["bible_id"],
                "animal_characters": [],
                "characters": [copy.deepcopy(bible_by_name[name]) for name in visible_names
                               if name in bible_by_name],
            },
        })
        if camera_grammar:
            own = shot.get("internal_transition_authoring")
            shots[-1]["incoming_transition_mode"] = (
                authored_modes.get((previous_shot_id, shot_id))
                or str((own if isinstance(own, dict) else {}).get("transition_mode") or ""))
            shots[-1]["visible_subject_ids"] = [
                member["character_id"] or member["character"] for member in cast
                if member["face_visibility"] != "OFFSCREEN_VOICE_ONLY"] + [
                prop_id for prop_id in row["prop_ids"]
                if str((props_by_id.get(prop_id) or {}).get("kind") or "").upper() in {"CREATURE", "ANIMAL"}]
        previous_shot_id = shot_id

    # PERFORMANCE_VARIETY_V1 (line owner 2026-11-20, JA-01 E02: talking without small movements, always the same
    # both-palms-out gesture): every on-screen speaker gets one concrete, beat-motivated business, never the same
    # gesture family within 4 dialogue units or more than twice per scene (whoever speaks); listeners get reactive
    # business.  ALL paths since 2026-11-22 (JA-01 E08, device 1485: the episode was outside CAMERA_GRAMMAR_V1, its V1
    # prompts carried "<Name> delivers the line with a clear anime gesture" on every line and H3 raised the same
    # index finger each time) -- both H3 renderers read the English fields.  An episode whose editorial manifest was
    # already built without the layer keeps it off (its prompts, and any paid take bound to them, never move).
    variety = None
    if camera_grammar or not variety_grandfathered:
        # the writer files performance under prompt_spec.action.performance or beside it (prompt_spec.performance,
        # JA E09/E10: business_en / body_action live there) -- read both, the action's own fields win
        performance_by_shot = {}
        for s in contract.get("shots") or []:
            spec = (s.get("prompt_spec") or {}) if isinstance(s, dict) else {}
            act = spec.get("action") if isinstance(spec.get("action"), dict) else {}
            merged = {**(spec.get("performance") if isinstance(spec.get("performance"), dict) else {}),
                      **(act.get("performance") if isinstance(act.get("performance"), dict) else {})}
            if bili and act.get("business_en") and not merged.get("business_en"):
                merged["business_en"] = act["business_en"]  # BILI_V1: the primary action's English twin
            if merged:
                performance_by_shot[str(s.get("shot_id"))] = merged
        variety = _pv.assign_episode(shots, entities, performance_by_shot=performance_by_shot)
    manifest = {
        "schema": "qingshan.editorial_seedance_manifest.v2_performance_complete",
        "episode": episode,
        "generated_by": TOOL_ID,
        "generated_at": now(),
        # build_video_unit_grouping_spec reads the top-level model (H3: one speaker per unit)
        "model": MODEL_CONTRACT["model"],
        "source_generation_contract": portable(contract_path, root),
        "source_generation_contract_sha256": sha256_file(contract_path),
        "source_episode_global_space_map": portable(gsm_path, root),
        "source_episode_global_space_map_sha256": sha256_file(gsm_path),
        "episode_global_space_map_id": index.episode_map_id,
        "model_contract": dict(MODEL_CONTRACT),
        "field_rename_note": "generation_contract.target_seconds -> duration_seconds (E-5)",
        "dialogue_character_limit": engine.dialogue_limit,
        "runtime_seconds": round(sum(float(row["duration_seconds"]) for row in shots), 3),
        "wardrobe_bible": bible,
        **({"camera_grammar_policy": "CAMERA_GRAMMAR_V1"} if camera_grammar else {}),
        **({"speaking_unit_duration_report": {
            "schema": "qingshan.speaking_unit_duration.v1", "source": "tools/speaking_unit_duration.py",
            "rule": "speaking shot = estimated line + 0.5 s, 4-5 s, whole seconds; longer lines: writer splits; "
                    "lines under 2.8 s carry the advisory SHORT_LINE_OK_S7_CUTS_TO_PERFORMANCE; a monologue group's "
                    "lines run back to back (lead 0.2 s, gaps 0.3 s, tail 0.5 s; the 4 s floor is the unit's)",
            "rows": duration_report}} if duration_report else {}),
        "shots": shots,
        **({"performance_variety": variety} if variety else {}),
        **({"performance_variety_grandfathered": "EDITORIAL_BUILT_BEFORE_ALL_PATH_VARIETY"}
           if variety is None and variety_grandfathered else {}),
        # SCENE_LOCATION_LOCK_V1 (JA-01 E08): every shot of a scene takes its place from the scene row; the marker
        # also opts the episode into the tail-rejected unit's scene location reference (append_h3_scene_location_
        # references).  Grandfathered episodes keep their reference sets.
        **({"scene_location_lock": _sll.scene_location_receipt(shots, contract.get("shot_scene_overrides"))}
           if not variety_grandfathered else {}),
    }
    if any(shot["prompt_spec"].get("voice_over") for shot in shots):
        manifest["voice_over_character_ids"] = sorted(vo_ids)
        manifest["voice_over_policy"] = {
            "source": "tools/voice_over_narration.py",
            "rule": ("VOICE_ONLY_NO_PLATE speaker lines never reach the video model; "
                     "S4 synthesizes them, S7 mixes and captions them"),
            "lead_in_seconds": _vo.LEAD_IN_SECONDS, "line_gap_seconds": _vo.LINE_GAP_SECONDS,
        }
    return manifest, all_splits


# --------------------------------------------------------------------------- #
# transition contracts (E-6)
# --------------------------------------------------------------------------- #
def _boundary_space(space: dict[str, Any]) -> dict[str, Any]:
    """The three ids a transition state may carry (tools/grouped_transition_contract.SPACE_KEYS).  The shot's space also
    holds the place's words since EXTERIOR_LOCATION_STILL_V1, and the copy stopped every new screenplay episode at S2
    (焚骨宴 E14, 2026-12-15: "space must contain exactly global/location/subspace")."""
    return {key: space.get(key) for key in ("global", "location", "subspace")}


def build_transition(engine: Engine, previous_group: dict[str, Any], group: dict[str, Any],
                     left: dict[str, Any], right: dict[str, Any],
                     ambient: dict[str, Any]) -> dict[str, Any]:
    left_spec, right_spec = left["prompt_spec"], right["prompt_spec"]
    left_space, right_space = left_spec["space"], right_spec["space"]
    same_subspace = left_space["subspace"] == right_space["subspace"]
    same_location = left_space["location"] == right_space["location"]
    angle_changed = left.get("angle_id") != right.get("angle_id")
    left_dialogue = bool(str(left_spec.get("dialogue") or "").strip())
    right_dialogue = bool(str(right_spec.get("dialogue") or "").strip())
    left_props = {row["prop"] for row in left_spec.get("props") or []}
    right_props = {row["prop"] for row in right_spec.get("props") or []}
    source_state = str(left_spec["action"]["completion_state"])
    target_state = str(right_spec["action"]["start_state"])

    if same_subspace:
        space_relation = "SAME_SUBSPACE"
        cut_reason = ("REACTION_CUT" if (left_dialogue or right_dialogue)
                      else "CONTINUOUS_ACTION" if not angle_changed else "SAME_SPACE_COVERAGE")
    elif same_location:
        space_relation = "SAME_LOCATION_NEW_SUBSPACE"
        cut_reason = "NEW_SPACE_MATCH_CUT"
    else:
        space_relation = "NEW_LOCATION_SAME_GLOBAL"
        cut_reason = ("NEW_SPACE_ESTABLISH" if not (right_spec.get("cast") or [])
                      else "SOUND_BRIDGE_NEW_SPACE")

    if not same_location:
        device = "SOUND_BRIDGE" if right_dialogue or left_dialogue else "ENVIRONMENT_BRIDGE"
    elif angle_changed:
        device = "GAZE_MATCH" if (left_dialogue or right_dialogue) else "MOTIVATED_CUT"
    elif left_props & right_props:
        device = "PROP_MATCH"
    else:
        device = "ACTION_MATCH"

    left_ambient = str(ambient.get(left["scene_id"]) or "")
    right_ambient = str(ambient.get(right["scene_id"]) or "")
    visible = sorted({row["character"] for row in right_spec.get("cast") or []
                      if row.get("face_visibility") != "OFFSCREEN_VOICE_ONLY"})
    return {
        "boundary_id": engine.boundary_id(previous_group["unit_id"], group["unit_id"]),
        "from_unit_id": previous_group["unit_id"],
        "to_unit_id": group["unit_id"],
        "authorship": "DIRECTOR_AUTHORED",
        "cut_reason": cut_reason,
        "space_relation": space_relation,
        "transition_device": device,
        "outgoing_handle_seconds": 0.8,
        "incoming_handle_seconds": 0.8,
        "plot_motivation": (
            f"由「{source_state}」这一结果推动「{target_state}」的下一拍，不插入无关空镜或重复交代"),
        "visual_bridge": (
            f"上一段以{previous_group['camera_plan']['end_framing']}停在「{source_state}」，"
            f"下一段以{group['camera_plan']['start_framing']}从「{target_state}」承接"),
        "action_bridge": (
            f"「{source_state}」→「{target_state}」；动作因果不断裂，不复位不重演"),
        "sound_bridge": (
            f"{left_ambient or '现场底声'}的声尾跨过切点，{right_ambient or '现场底声'}的首个真实声接管；"
            f"人声不得截断"),
        "axis_strategy": (
            f"从 {left.get('axis_id')} 切到 {right.get('axis_id')}；"
            + ("同轴不越轴，保持既定屏幕方向"
               if left.get("axis_id") == right.get("axis_id")
               else "换轴后先以地图内固定物重建方向再进入新轴")),
        "continuity_intent": "剧情、人物身份、服装、道具、地图坐标、光向与现场声全部连续，不因换镜复位",
        "source_terminal_state": {
            "scene_id": left["scene_id"],
            "space": _boundary_space(left_space),
            "camera_framing": previous_group["camera_plan"]["end_framing"],
            "camera_side": previous_group["camera_plan"]["camera_side"],
            "blocking": source_state,
        },
        "target_initial_state": {
            "scene_id": right["scene_id"],
            "space": _boundary_space(right_space),
            "camera_framing": group["camera_plan"]["start_framing"],
            "camera_side": group["camera_plan"]["camera_side"],
            "blocking": target_state,
        },
        "anchor_semantic_requirements": {
            "target_visible_characters": visible,
            "target_visible_props": sorted(right_props),
            "target_space_anchors": [right_space["location"], right_space["subspace"]],
            "empty_establishing_frame_allowed": not visible,
        },
        "derived_from": {
            "source_shot_id": left["shot_id"], "target_shot_id": right["shot_id"],
            "authority": "adjacent shots completion_state/entry_state + scene change + axis + ambient_by_scene",
        },
    }


# --------------------------------------------------------------------------- #
# start frame semantic contracts (E-7)
# --------------------------------------------------------------------------- #
def tail_rejected_start_frame_units(out_dir: Path, episode: str, contract: dict[str, Any]) -> set[str]:
    """Units that open on their own keyframe: CAMERA_GRAMMAR_V1 units recorded by S6 as start_frame_source
    OWN_KEYFRAME_TAIL_REJECTED (measured), plus explicit line-owner decisions (``decided_by: LINE_OWNER``,
    honoured on every episode -- 2026-10-29)."""
    import camera_grammar_policy as _cg
    measured_allowed = _cg.active(contract, episode=episode)
    path = out_dir / "reports" / f"{episode}_S6_WAVE_STATE.json"
    try:
        state = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    except (OSError, ValueError):
        return set()
    # a Q2 redo's own-keyframe switch (redo_start_frame_switch) is the same decision as start_frame_source; the
    # pipeline already reads both (bind_harvested_own_keyframes), the compiler read only the first, so a hard
    # continuation switched by a redo kept being bound to the predecessor's tail (Mac line L02 E01 VU-010,
    # 2026-12-08: the reviewed own keyframe vs a tail-bound start-frame contract)
    rows = {**(state.get("redo_start_frame_switch") or {}), **(state.get("start_frame_source") or {})}
    return {str(uid) for uid, row in rows.items()
            if isinstance(row, dict) and row.get("start_frame_source") == "OWN_KEYFRAME_TAIL_REJECTED"
            and (measured_allowed or row.get("decided_by") == "LINE_OWNER")}


def submitted_without_tail_units(out_dir: Path, episode: str, contract: dict[str, Any]) -> set[str]:
    """CAMERA_GRAMMAR_V1 units whose clip on disk was produced by a bound submission that opened on the unit's
    own keyframe without the predecessor tail (``start_frame_as_submitted`` in the S6 wave state, rewritten by
    nalu_pipeline on every S6 pass from the durable transaction store).  A recompile must keep that decision:
    re-attaching the tail would materialize a prompt that was never submitted (lab Holmes E05/E06 2026-10-26)."""
    import camera_grammar_policy as _cg
    if not _cg.active(contract, episode=episode):
        return set()
    path = out_dir / "reports" / f"{episode}_S6_WAVE_STATE.json"
    try:
        rows = json.loads(path.read_text(encoding="utf-8")).get("start_frame_as_submitted") or {} if path.is_file() else {}
    except (OSError, ValueError):
        return set()
    return {str(uid) for uid, row in rows.items()
            if isinstance(row, dict) and row.get("predecessor_tail_submitted") is False}


def as_submitted_start_frame(out_dir: Path, episode: str, unit_id: str,
                             search_dirs: list[Path]) -> dict[str, Any] | None:
    """The image a bound take actually opened on (its first bound reference sha, ``start_frame_as_submitted``
    in the S6 wave state), found by exact sha among ``search_dirs``.  A hard-continuation unit whose take was
    submitted with an OLDER predecessor tail (the predecessor was redone afterwards) must keep opening on that
    image, not on the new tail: the Q1 admission is bound to the old sha (fleet device 1101 E04 VU-020,
    2026-11-12: Q1_ASSET_SHA_MISMATCH after the auto-redo of VU-019)."""
    path = out_dir / "reports" / f"{episode}_S6_WAVE_STATE.json"
    try:
        rows = json.loads(path.read_text(encoding="utf-8")).get("start_frame_as_submitted") or {} if path.is_file() else {}
    except (OSError, ValueError):
        return None
    row = rows.get(unit_id)
    refs = [str(v) for v in (row or {}).get("reference_sha256") or []] if isinstance(row, dict) else []
    if not refs:
        return None
    # the old tail of a redone predecessor is parked under real_final_frames/_superseded_*/ (searched after the
    # live folders: same sha, same image)
    parked = [sub for folder in search_dirs if folder and folder.is_dir() for sub in sorted(folder.iterdir())
              if sub.is_dir() and sub.name.startswith(("_superseded", "_parked", "_archive", "_rejected"))]
    for folder in [*search_dirs, *parked]:
        if not folder or not folder.is_dir():
            continue
        for candidate in sorted(folder.glob("*.png")):
            if sha256_file(candidate) == refs[0]:
                return {"path": str(candidate), "sha256": refs[0], "source": "BOUND_SUBMISSION_FIRST_REFERENCE",
                        "task_id": row.get("task_id"), "transaction": row.get("transaction")}
    return None


def withhold_own_start_tail(unit: dict[str, Any], prev_id: str, tails: Path, out_dir: Path, episode: str,
                            keyframe_dir: Path, tail_rejected_units: set[str]) -> None:
    """Record the predecessor tail on an own-start unit as withheld audit evidence (never a provider reference),
    with the image its bound take was actually submitted with, when known."""
    tail = tails / f"{prev_id}.png"
    if not tail.is_file():
        return
    uid = unit["unit_id"]
    unit["withheld_previous_unit_final_frame"] = {
        "path": str(tail), "sha256": sha256_file(tail), "previous_unit_id": prev_id,
        "source": "REAL_FINAL_FRAME_OF_HARVESTED_VIDEO",
        "reason": "TAIL_REJECTED" if uid in tail_rejected_units else "SUBMITTED_WITHOUT_PREDECESSOR_TAIL"}
    if uid not in tail_rejected_units:
        submitted = as_submitted_start_frame(out_dir, episode, uid, [keyframe_dir, tails])
        if submitted:
            unit["withheld_previous_unit_final_frame"]["as_submitted_start_frame"] = submitted


def q2_redo_prompt_findings(out_dir: Path, episode: str, contract: dict[str, Any]) -> dict[str, list[str]]:
    """CAMERA_GRAMMAR_V1: unit -> ``h3_redo_findings`` of units the engine redid after an objective Q2 FAIL whose
    redo prompt states the measured problem (push-in; lab E08, owner 2026-10-29).  Read from the S6 wave state
    ``q2_auto_redo`` record, which is never removed, so a recompile after the redo keeps the submitted prompt."""
    import camera_grammar_policy as _cg
    if not _cg.active(contract, episode=episode):
        return {}
    import q2_auto_redo as _redo
    path = out_dir / "reports" / f"{episode}_S6_WAVE_STATE.json"
    try:
        state = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    except (OSError, ValueError):
        return {}
    out = {}
    for uid in (state.get(_redo.STATE_KEY) or {}):
        findings = _redo.redo_findings(state, str(uid))
        if findings:
            out[str(uid)] = findings
    return out


def q2_redo_prompt_revisions(out_dir: Path, episode: str) -> dict[str, dict]:
    """unit -> ``h3_redo_revision`` {findings, sentences} of units the engine redid after a Q2 / post-gen failure
    (owner 2026-12-06: a quality redo changes the prompt -- tools/redo_prompt_revision.py).  Every render style; read
    from the S6 wave state ``q2_auto_redo`` record, which is never removed, so a recompile keeps the submitted
    prompt."""
    path = out_dir / "reports" / f"{episode}_S6_WAVE_STATE.json"
    try:
        state = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    except (OSError, ValueError):
        return {}
    try:
        from tools import redo_prompt_revision as _rev
    except ModuleNotFoundError:  # pragma: no cover
        import redo_prompt_revision as _rev  # type: ignore
    uids = set(state.get("q2_auto_redo") or {}) | set(state.get("s6_burn_retry") or {})
    out = {}
    for uid in uids:
        rev = _rev.s6_unit_revision(state, str(uid))
        if rev:
            out[str(uid)] = rev
    return out


def s6_burn_retry_indices(out_dir: Path, episode: str) -> dict[str, int]:
    """unit -> ``h3_burn_retry`` index of units the engine retried after S6 detected model-burned text (line owner
    2026-11-19; tools/h3_burn_retry.py).  Read from the S6 wave state ``s6_burn_retry`` record, which is never
    removed, so a recompile after the retry keeps the prompt the retry was submitted with.  Every render style."""
    path = out_dir / "reports" / f"{episode}_S6_WAVE_STATE.json"
    try:
        state = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    except (OSError, ValueError):
        return {}
    out = {}
    for uid, row in (state.get("s6_burn_retry") or {}).items():
        attempts = (row or {}).get("attempts") or []
        if attempts:
            out[str(uid)] = len(attempts)
    return out


def s6_sheet_retry_units(out_dir: Path, episode: str) -> set[str]:
    """Units whose latest S6 burn retry followed a REFERENCE-SHEET leak (tools/h3_reference_sheet_guard, JA-01 E04
    VU-007 2026-11-21): the task carries ``h3_reference_sheet_crop`` -- the sheet retry sentence and, at send time,
    each identity sheet as its front-view crop.  Read from the S6 wave state, which is never removed."""
    path = out_dir / "reports" / f"{episode}_S6_WAVE_STATE.json"
    try:
        state = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    except (OSError, ValueError):
        return set()
    out = set()
    for uid, row in (state.get("s6_burn_retry") or {}).items():
        attempts = (row or {}).get("attempts") or []
        if attempts and isinstance(attempts[-1], dict) and attempts[-1].get("reference_sheet_leak"):
            out.add(str(uid))
    return out


def s6_wobble_retry_units(out_dir: Path, episode: str) -> set[str]:
    """Units whose latest S6 retry followed a CAMERA WOBBLE (tools/h3_camera_wobble, KO E05 2026-11-21: the set moved
    with the actor on a locked-off unit): the task carries ``h3_camera_wobble_retry`` -- the locked-off retry
    sentence.  Read from the S6 wave state, which is never removed."""
    path = out_dir / "reports" / f"{episode}_S6_WAVE_STATE.json"
    try:
        state = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    except (OSError, ValueError):
        return set()
    out = set()
    for uid, row in (state.get("s6_burn_retry") or {}).items():
        attempts = (row or {}).get("attempts") or []
        if attempts and isinstance(attempts[-1], dict) and attempts[-1].get("camera_wobble"):
            out.add(str(uid))
    return out


#: tools/video_live_binding.PARKED_DIR_PREFIXES (kept literal: the builder reads the clip folders only)
PARKED_CLIP_DIR_PREFIXES = ("_superseded", "_rejected", "_parked", "_archive")


def long_take_take_indices(out_dir: Path, unit_ids: list[str]) -> dict[str, int]:
    """LONG_TAKE_FIGHT_V1 rerolls (Mac lab A/B 2026-12-09: an identical H3 request returns a byte-identical clip):
    unit -> how many different clips of it were parked for a redo (``video*/_superseded*|_rejected*|_parked*|
    _archive*/<unit>.mp4``, distinct content).  The take index changes the long take's camera words and segment
    timing (h3_scene_chunk.long_take_timing), so a redo never resubmits the parked request.  A crash re-entry parks
    nothing, so it keeps the same index and the same prompt."""
    work = Path(out_dir).parent
    wanted = set(unit_ids)
    seen: dict[str, set[str]] = {}
    for name in ("video", "video_ab"):
        root = work / name
        if not root.is_dir():
            continue
        for sub in root.iterdir():
            if not (sub.is_dir() and sub.name.startswith(PARKED_CLIP_DIR_PREFIXES)):
                continue
            for clip in sub.glob("*.mp4"):
                if clip.stem not in wanted:
                    continue
                try:
                    digest = hashlib.sha256(clip.read_bytes()).hexdigest()
                except OSError:
                    continue
                seen.setdefault(clip.stem, set()).add(digest)
    return {uid: len(shas) for uid, shas in seen.items() if shas}


def final_fix_redo_fields(out_dir: Path, episode: str) -> dict[str, dict[str, Any]]:
    """unit -> ``h3_final_fix`` {round, kind, kinds, sentence} of units the final fix round (owner 2026-11-20,
    final_fix_round.py) parked for one paid redo.  Read from ``reports/<EP>_FINAL_FIX_REDO.json``, which is never
    removed, so a recompile after the redo keeps the prompt the redo was submitted with."""
    path = out_dir / "reports" / f"{episode}_FINAL_FIX_REDO.json"
    try:
        state = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    except (OSError, ValueError):
        return {}
    out = {}
    for uid, row in ((state or {}).get("units") or {}).items():
        if isinstance(row, dict) and row.get("sentence"):
            out[str(uid)] = {"round": int(row.get("round") or 1), "kind": row.get("kind"),
                             "kinds": list(row.get("kinds") or [row.get("kind")]), "sentence": str(row["sentence"]),
                             # burned-text retry n of the redo (2026-11-20): the submitter's stronger perturbation
                             **({"burn_retry": int(row["burn_retry"])} if int(row.get("burn_retry") or 0) else {}),
                             # the burn escalation (final_fix_round v7, 2026-11-27): the clean re-rendered first
                             # frame the submitter sends as @Image1 instead of a perturbed copy
                             **({"clean_start_frame": {k: row["clean_start_frame"].get(k)
                                                       for k in ("path", "sha256", "source_sha256")}}
                                if isinstance(row.get("clean_start_frame"), dict)
                                and row["clean_start_frame"].get("path") else {})}
    return out


def finalization_receipt_for(out_dir: Path, uid: str, prompt_sha256: str | None) -> Path | None:
    """The reviewed incremental-finalization receipt binding exactly ``prompt_sha256``: the reviewer's
    ``<unit>.json`` first, then the engine's burn-retry receipt ``<unit>.burn_retry.json`` (nalu_pipeline
    s6_burn_retry_finalization_receipts: approved prompt + exactly the retry sentence), then the engine's final-fix
    receipt ``<unit>.final_fix.json`` (approved prompt + exactly the final-fix redo sentence)."""
    for name in (f"{uid}.json", f"{uid}.burn_retry.json", f"{uid}.final_fix.json"):
        receipt_path = out_dir / "prompt_batch_finalization" / name
        if not receipt_path.is_file():
            continue
        try:
            receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            continue
        if receipt.get("status") == "PASS" and prompt_sha256 and receipt.get("final_prompt_sha256") == prompt_sha256:
            return receipt_path
    return None


def _tail_start_frame(unit: dict[str, Any], tails_dir: Path | None) -> Path | None:
    """A hard-continuation unit's start frame: the previous unit's real final frame, when it exists on disk
    (the wave unit's previous_unit_final_frame, else <tails_dir>/<prev>.png from a "<prev>:REAL_FINAL_FRAME"
    reference key).  Fleet device …1101 E04 S6: the full plan carried no path for VU-012/020/023, so the
    action-role review read null media although the tails were already extracted."""
    row = unit.get("previous_unit_final_frame") or {}
    if row.get("path") and Path(str(row["path"])).is_file():
        return Path(str(row["path"]))
    if tails_dir is None:
        return None
    for key in unit.get("reference_image_task_keys") or []:
        prev, _, kind = str(key).partition(":")
        if kind == "REAL_FINAL_FRAME" and (tails_dir / f"{prev}.png").is_file():
            return tails_dir / f"{prev}.png"
    return None


def wave_start_frame_overrides(wave_rows: list[dict[str, Any]]) -> dict[str, str]:
    """unit -> start frame of the wave contract, for every wave unit whose start frame exists on disk."""
    return {str(row["unit_id"]): str(row["reference_path"]) for row in wave_rows or []
            if row.get("reference_path") and Path(str(row["reference_path"])).is_file()}


ADMITTED_START_FRAME_FALLBACK_POLICY = "START_FRAME_RESOLVES_TO_ADMITTED_KEYFRAME_V1"
_KEYFRAME_OPENING_SOURCES = ("NEW_EVENT_GENERATED_KEYFRAME", "CONTINUITY_DERIVED_KEYFRAME")


def admitted_keyframe_shas(out_dir: Path) -> set[str]:
    """sha256 of every keyframe image a Q1 admission admitted for video submit (any unit of the episode)."""
    shas: set[str] = set()
    for path in sorted((out_dir / "reports" / "qa" / "q1").glob("*/admission_result.json")):
        try:
            row = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if row.get("downstream_status") == "ADMITTED_FOR_VIDEO_SUBMIT" and row.get("asset_sha256"):
            shas.add(str(row["asset_sha256"]))
    return shas


def _shot_scene(shot: dict[str, Any]) -> str:
    scene = shot.get("scene_id") or (shot.get("prompt_spec") or {}).get("scene_id")
    if scene:
        return str(scene)
    match = re.match(r"^(.*-S\d+)-\d+$", str(shot.get("shot_id") or ""))
    return match.group(1) if match else ""


def resolve_start_keyframe_fallbacks(anchor_plan: dict[str, Any], editorial: dict[str, Any], keyframe_dir: Path,
                                     admitted_shas: set[str], full_grouping: dict[str, Any] | None = None,
                                     exclude_units: set[str] | None = None,
                                     start_frame_overrides: dict[str, str] | None = None) -> list[dict[str, Any]]:
    """START_FRAME_RESOLVES_TO_ADMITTED_KEYFRAME_V1 (fleet .23 E01, 2026-12-29): the S6 rebuild re-groups the units
    with the engine on disk.  An engine update between S5 and S6 (#737 changed action_beats) merged S03's chunks
    differently, so VU-005 / VU-008 opened on S03-03 / S03-12 -- keyframes S5 never drew, for a grouping it never
    saw -- and S6 stopped on ARE_START_FRAME_MEDIA_NOT_BOUND although every drawn frame was admitted.  After S5 no
    stage draws a unit's new-event keyframe, so a unit that opens on a keyframe that is not on disk opens on the
    nearest ADMITTED keyframe of its own scene instead: earlier shots first (an earlier state, never one the unit has
    not reached), then shots inside the unit; never a frame another unit already opens on.  The unit's own entry
    state stays the semantic contract, so the start-frame / action-role reviews judge the image against it.
    Units in ``exclude_units`` (own keyframe drawn by S6 itself) and units without an admitted candidate keep the
    missing keyframe (still blocked, as before).  Mutates ``anchor_plan``; returns one row per re-pointed unit."""
    exclude = exclude_units or set()
    overrides = start_frame_overrides or {}
    shots = [row for row in editorial.get("shots") or [] if row.get("shot_id")]
    index = {str(row["shot_id"]): i for i, row in enumerate(shots)}
    scene_of = {str(row["shot_id"]): _shot_scene(row) for row in shots}
    sha_cache: dict[str, str] = {}

    def admitted(path: Path) -> bool:
        if not path.is_file():
            return False
        key = str(path)
        if key not in sha_cache:
            sha_cache[key] = sha256_file(path)
        return sha_cache[key] in admitted_shas

    def frame(shot_id: str) -> Path:
        return keyframe_dir / f"{shot_id}-keyframe-v1.png"

    order = [str(u.get("unit_id")) for u in (full_grouping or anchor_plan).get("units") or []]
    first_shot = {str(u.get("unit_id")): str((u.get("editorial_shot_ids") or [""])[0])
                  for u in (full_grouping or {}).get("units") or []}
    used: set[str] = set()
    for unit in anchor_plan.get("units") or []:
        paths = unit.get("reference_image_paths") or []
        if paths and paths[0] and Path(str(paths[0])).is_file():
            used.add(str(Path(str(paths[0])).name))
    for uid, shot_id in first_shot.items():
        if shot_id and frame(shot_id).is_file():
            used.add(frame(shot_id).name)
    used.update(Path(p).name for p in overrides.values())

    needing = []
    for unit in anchor_plan.get("units") or []:
        uid = str(unit.get("unit_id"))
        opening = unit.get("opening_anchor_contract") or {}
        paths = unit.get("reference_image_paths") or []
        keys = [str(k) for k in unit.get("reference_image_task_keys") or []]
        if (uid in exclude or uid in overrides or not paths or not keys or keys[0] not in index
                or opening.get("source") not in _KEYFRAME_OPENING_SOURCES or Path(str(paths[0])).is_file()):
            continue
        needing.append(unit)
    needing.sort(key=lambda u: order.index(str(u["unit_id"])) if str(u["unit_id"]) in order else len(order))

    rows: list[dict[str, Any]] = []
    for unit in needing:
        missing_shot = str(unit["reference_image_task_keys"][0])
        scene = scene_of.get(missing_shot, "")
        own = [str(s) for s in unit.get("editorial_shot_ids") or []] or \
            [str(s) for g in (full_grouping or {}).get("units") or [] if str(g.get("unit_id")) == str(unit["unit_id"])
             for s in g.get("editorial_shot_ids") or []]
        at = index[missing_shot]
        candidates = []
        for shot_id, i in index.items():
            if shot_id == missing_shot or scene_of.get(shot_id) != scene or frame(shot_id).name in used:
                continue
            if i > at and shot_id not in own:
                continue  # a later shot outside the unit shows a state the unit never reaches
            if admitted(frame(shot_id)):
                candidates.append((0 if i < at else 1, abs(i - at), shot_id))
        if not candidates:
            continue
        _, _, chosen = min(candidates)
        path = frame(chosen)
        used.add(path.name)
        unit["reference_image_paths"] = [str(path), *list(unit["reference_image_paths"])[1:]]
        opening = unit.setdefault("opening_anchor_contract", {})
        if opening.get("materialized_path"):
            opening["materialized_path"] = str(path)
        row = {"policy": ADMITTED_START_FRAME_FALLBACK_POLICY, "unit_id": str(unit["unit_id"]),
               "missing_shot_id": missing_shot, "fallback_shot_id": chosen, "fallback_path": str(path),
               "fallback_sha256": sha_cache.get(str(path)), "scene_id": scene,
               "relation": "EARLIER_SHOT_SAME_SCENE" if index[chosen] < at else "LATER_SHOT_SAME_UNIT"}
        unit["start_keyframe_fallback"] = row
        rows.append(row)
    if rows:
        still_missing = set()
        for unit in anchor_plan.get("units") or []:
            for key, value in zip(unit.get("reference_image_task_keys") or [], unit.get("reference_image_paths") or []):
                if str(key) in index and not (value and Path(str(value)).is_file()):
                    still_missing.add(str(key))
        anchor_plan["missing_anchor_shot_ids"] = [s for s in anchor_plan.get("missing_anchor_shot_ids") or []
                                                  if s in still_missing]
        anchor_plan["start_keyframe_fallbacks"] = rows
    return rows


def build_start_frame_contracts(anchor_plan: dict[str, Any], editorial: dict[str, Any],
                                root: Path, grouping: dict[str, Any] | None = None,
                                tails_dir: Path | None = None,
                                start_frame_overrides: dict[str, str] | None = None) -> list[dict[str, Any]]:
    """``start_frame_overrides`` (unit -> image path): the start frame the rolling wave's own contract binds for
    that unit, i.e. the image the compiled video task opens on.  The canonical (FULL-plan) contract is what the
    review requests read; without the override an own-keyframe unit kept the predecessor's tail there while the
    task opened on the unit's keyframe, so the action-role receipt could never match the task (fleet device
    0301 E03 VU-002, 2026-12-05)."""
    overrides = start_frame_overrides or {}
    by_shot = {str(row["shot_id"]): row for row in editorial["shots"]}
    grouping_first = {str(u.get("unit_id")): str((u.get("editorial_shot_ids") or [""])[0])
                      for u in (grouping or {}).get("units") or []}
    rows: list[dict[str, Any]] = []
    for unit in anchor_plan.get("units") or []:
        # a hard-continuation unit's first key names the PREVIOUS unit's real tail
        # ("E04-VU-011:REAL_FINAL_FRAME"), not a shot: the first shot is the first key that is an
        # editorial shot, else the grouping plan's first shot; never the episode's first shot
        # (E04 VU-012/020/023 bound to S01-01's entry state, fleet device 1101, 2026-11-11)
        keys = [str(k).split(":")[0] for k in unit.get("reference_image_task_keys") or []]
        shot_id = next((k for k in keys if k in by_shot), "") or grouping_first.get(str(unit.get("unit_id")), "") \
            or (keys[0] if keys else "")
        first_shot = by_shot.get(str((unit.get("editorial_shot_ids") or [shot_id])[0])) or by_shot.get(shot_id)
        # START_FRAME_RESOLVES_TO_ADMITTED_KEYFRAME_V1: a re-pointed start frame is judged as what it was drawn and
        # admitted for -- its own shot's entry state, cast, props and space (the compile validates the same)
        fallback_shot = str((unit.get("start_keyframe_fallback") or {}).get("fallback_shot_id") or "")
        if fallback_shot in by_shot:
            shot_id, first_shot = fallback_shot, by_shot[fallback_shot]
        if first_shot is None:
            first_shot = by_shot[sorted(by_shot)[0]]
        spec = first_shot["prompt_spec"]
        reference_value = str((unit.get("reference_image_paths") or [""])[0])
        override = overrides.get(str(unit.get("unit_id")))
        if override and Path(override).is_file():
            reference_value = override
        reference_path = Path(reference_value) if reference_value else None
        exists = bool(reference_path and reference_path.is_file())
        if not exists:
            tail = _tail_start_frame(unit, tails_dir)
            if tail is not None:
                reference_path, reference_value, exists = tail, str(tail), True
        required_characters = sorted({row["character"] for row in spec.get("cast") or []
                                      if row.get("face_visibility") != "OFFSCREEN_VOICE_ONLY"})
        required_props = sorted({row["prop"] for row in spec.get("props") or []} - _take.props_out_of_frame(spec))
        required_anchors = [spec["space"]["location"], spec["space"]["subspace"]]
        pending: list[str] = []
        if not exists:
            pending.append(f"KEYFRAME_MISSING:{reference_value or 'UNRESOLVED'}")
        # --- read-only pickup of the start-frame observation receipt (D-5) -----
        # The receipt is authored OUTSIDE this compiler by
        # runtime/tools/start_frame_evidence_writer.py from a submitted
        # CLAUDE_VLM_STRUCTURED_REVIEW.  This block only READS it at the path
        # this file already declares in ``expected_evidence_ref`` below, and
        # only adopts values the receipt itself states.  Nothing is inferred:
        # a missing, non-PASS or sha-stale receipt leaves the contract BLOCKED
        # exactly as before, and compile_grouped_seedance_manifest re-verifies
        # every adopted field against this receipt anyway
        # (grouped_anchor_semantic_contract.validate_start_anchor_semantics).
        expected_ref = f"reports/start_frame_evidence/{unit['unit_id']}_start_frame_evidence.json"
        receipt_path = root / expected_ref
        receipt: dict[str, Any] | None = None
        if receipt_path.is_file():
            try:
                candidate = json.loads(receipt_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                candidate = None
                pending.append("START_FRAME_OBSERVATION_EVIDENCE_RECEIPT_UNREADABLE")
            if isinstance(candidate, dict):
                receipt_sha = str(candidate.get("reference_sha256") or "")
                actual_sha = sha256_file(reference_path) if exists else None
                accepted = (candidate.get("status") == "ACCEPTED_BY_LINE_OWNER_ORDER"
                            and isinstance(candidate.get("line_owner_acceptance"), dict))
                if candidate.get("status") != "PASS" and not accepted:
                    pending.append("START_FRAME_OBSERVATION_EVIDENCE_RECEIPT_NOT_PASS")
                elif (str(candidate.get("reference_path") or "") != (reference_value or "")
                      and not (actual_sha and receipt_sha == actual_sha)):
                    # The review request may name the keyframe while the compiler
                    # resolves the byte-identical tail copy in real_final_frames/;
                    # the exact-SHA binding is the real guarantee, so a path
                    # difference only blocks when the bytes differ too.
                    pending.append("START_FRAME_OBSERVATION_EVIDENCE_RECEIPT_PATH_MISMATCH")
                elif not actual_sha or receipt_sha != actual_sha:
                    pending.append("START_FRAME_OBSERVATION_EVIDENCE_RECEIPT_SHA_STALE")
                else:
                    receipt = candidate
        if receipt is None:
            pending.append("START_FRAME_OBSERVATION_EVIDENCE_RECEIPT_MISSING")
        rows.append({
            "unit_id": unit["unit_id"],
            "status": (("ACCEPTED_BY_LINE_OWNER_ORDER" if receipt.get("status") == "ACCEPTED_BY_LINE_OWNER_ORDER"
                        else "PASS") if receipt is not None and not pending
                       else "BLOCKED_UNTIL_EXACT_SHA_START_FRAME_SEMANTIC_EVIDENCE_PASS"),
            **({"line_owner_acceptance": receipt["line_owner_acceptance"]}
               if receipt is not None and receipt.get("line_owner_acceptance") else {}),
            "derived_from": {
                "shot_id": first_shot["shot_id"],
                "entry_state": spec["action"]["start_state"],
                "keyframe_source": spec.get("keyframe_source"),
                "camera_start_framing": (unit.get("event_boundary_decision") or {}).get("boundary_class"),
            },
            **({"start_keyframe_fallback": unit["start_keyframe_fallback"]}
               if fallback_shot in by_shot else {}),
            "reference_path": reference_value or None,
            "reference_sha256": sha256_file(reference_path) if exists else None,
            "evidence_ref": expected_ref if receipt is not None else None,
            **({"evidence_reference_path": receipt.get("reference_path")}
               if receipt is not None and str(receipt.get("reference_path") or "") != (reference_value or "")
               else {}),
            "expected_evidence_ref": expected_ref,
            "required_visible_characters": required_characters,
            "required_visible_props": required_props,
            "required_space_anchors": required_anchors,
            "observed_visible_characters": (
                receipt.get("observed_visible_characters") or [] if receipt else []),
            "observed_visible_props": (
                receipt.get("observed_visible_props") or [] if receipt else []),
            "observed_space_anchors": (
                receipt.get("observed_space_anchors") or [] if receipt else []),
            "camera_start_framing_match": (
                receipt.get("camera_start_framing_match") if receipt else None),
            "space_match": receipt.get("space_match") if receipt else None,
            "empty_establishing_frame": (
                receipt.get("empty_establishing_frame") if receipt
                else not required_characters),
            "evidence_review_method": receipt.get("review_method") if receipt else None,
            "evidence_reviewer": receipt.get("reviewer") if receipt else None,
            "evidence_sha256": (
                hashlib.sha256(receipt_path.read_bytes()).hexdigest() if receipt else None),
            "start_frame_must_show_only_entry_state": spec["visual_design"]["still_prompt_contract"],
            "pending_inputs": pending,
            "authoring_note": (
                "Every derivable field is authored here from the unit's first shot entry_state. "
                "status may only become PASS after the real keyframe exists and a real "
                "observation receipt (evidence_ref) records the same observed characters, props, "
                "space anchors and camera-start-framing match. No receipt is fabricated."),
        })
    return rows


# --------------------------------------------------------------------------- #
# stage runner
# --------------------------------------------------------------------------- #
def run_cli(engine: Engine, argv: list[str], cwd: Path) -> dict[str, Any]:
    env = dict(os.environ)
    env.pop("GIGGLE_API_KEY", None)
    env["PYTHONPATH"] = os.pathsep.join([str(engine.root), str(engine.root / "tools")])
    completed = subprocess.run(
        [engine.python(), *argv], cwd=str(cwd), env=env,
        capture_output=True, text=True,
    )
    return {
        "argv": argv, "returncode": completed.returncode,
        "stdout": completed.stdout.strip()[-4000:], "stderr": completed.stderr.strip()[-4000:],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Build the offline nalu preproduction chain.")
    parser.add_argument("--episode", required=True)
    parser.add_argument("--contract", required=True)
    parser.add_argument("--manifest", required=True)
    parser.add_argument("--gsm", required=True)
    parser.add_argument("--out-dir", required=True)
    parser.add_argument("--keyframe-dir")
    parser.add_argument("--ready-units", help="JSON list of unit ids for a rolling wave: stages 4.3+ run on a "
                        ".partial_ready. grouping restricted to these units (engine compile_manifest partial mode)")
    parser.add_argument("--real-final-frames", help="directory of <unit_id>.png real final frames extracted from "
                        "harvested videos; injected as previous_unit_final_frame for successors")
    parser.add_argument("--asset-requirements",
                        help="preproduction/<EP>/asset_requirements.json — its authored WARD-* rows are "
                             "the wardrobe bible authority (same text the identity prompts use)")
    parser.add_argument("--legacy-plan", help="optional prior production grouping plan used to migrate authored internal transitions")
    parser.add_argument("--state-authoring", help="contract-SHA-bound new-episode state attachment; incompatible with legacy ledgers")
    parser.add_argument("--engine-root")
    parser.add_argument("--shot-scope-policy",
                        help="override configs/PROMPT_SHOT_SCOPE_POLICY_V1.json (offline what-if only; "
                             "the committed config stays the production switch)")
    parser.add_argument("--language", choices=("zh", "en", "ja", "ko", "es"), default="zh",
                        help="episode dialogue language resolved by nalu_pipeline (default zh)")
    args = parser.parse_args()

    if os.environ.get("GIGGLE_API_KEY", "").strip():
        raise SystemExit("GIGGLE_API_KEY must stay unset for this offline builder")

    contract_path = Path(args.contract).expanduser().resolve()
    manifest_path = Path(args.manifest).expanduser().resolve()
    gsm_path = Path(args.gsm).expanduser().resolve()
    out_dir = Path(args.out_dir).expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    reports_dir = out_dir / "reports"
    reports_dir.mkdir(parents=True, exist_ok=True)
    root = Path(args.engine_root).expanduser().resolve() if args.engine_root else find_engine_root(
        contract_path, out_dir, Path(__file__))
    engine = Engine(root)
    engine.set_dialogue_language(args.language)
    episode = str(args.episode)
    select_video_model(episode)
    prefix = f"{episode}_"
    stages: list[dict[str, Any]] = []
    gate_reports: list[dict[str, Any]] = []

    def stage(name: str, status: str, **extra: Any) -> None:
        stages.append({"stage": name, "status": status, **extra})

    contract = json.loads(contract_path.read_text(encoding="utf-8"))
    writer_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    gsm = json.loads(gsm_path.read_text(encoding="utf-8"))
    requirements = (json.loads(Path(args.asset_requirements).expanduser().read_text(encoding="utf-8"))
                    if args.asset_requirements else None)
    if str(contract.get("episode")) != episode:
        raise SystemExit(f"contract episode {contract.get('episode')} != --episode {episode}")
    if str(gsm.get("episode")) != episode:
        raise SystemExit(f"global space map episode {gsm.get('episode')} != --episode {episode}")
    index = SpaceIndex(gsm)

    # ---------------------------------------------------------------- stage a
    tasks, plan_rows = build_subspace_tasks(contract, index, episode)
    template = write_json(out_dir / f"{prefix}SUBSPACE_SHOT_PLAN_TEMPLATE_V1.json", {
        "schema": "qingshan.complete_map_shot_plan.v1",
        "episode": episode, "generated_by": TOOL_ID,
        "global_space_map_gate_required": True,
        "episode_global_space_map_id": index.episode_map_id,
        "tasks": tasks,
    })
    assets = out_dir / "space_map_assets"
    locked, rendered, receipt = engine.render_build(gsm, json.loads(template.read_text(encoding="utf-8")), assets)
    authority_path = write_json(out_dir / f"{prefix}EPISODE_GLOBAL_SPACE_MAP_AUTHORITY_LOCKED_V1.json", locked)
    rendered_path = write_json(out_dir / f"{prefix}SUBSPACE_SHOT_PLAN_LOCKED_V1.json", rendered)
    receipt["authority_path"] = portable(authority_path, root)
    receipt["authority_sha256"] = sha256_file(authority_path)
    receipt["shot_plan_path"] = portable(rendered_path, root)
    receipt["shot_plan_sha256"] = sha256_file(rendered_path)
    write_json(reports_dir / f"{prefix}SUBSPACE_RENDER_RECEIPT_V1.json", receipt)

    space_report = engine.space_gate(locked, rendered["tasks"], episode=episode, required=True)
    space_report_path = write_json(reports_dir / f"{prefix}GLOBAL_SPACE_LAYOUT_GATE_V1.json", space_report)
    stage("1.4_subspace_plan_and_space_gate", space_report["status"],
          subspaces=receipt["subspace_count"],
          authority_status=space_report.get("authority_status"),
          failures=space_report.get("failures") or [],
          report=portable(space_report_path, root),
          topology_sha256=locked.get("topology_sha256"),
          source_topology_sha256=gsm.get("topology_sha256"))
    if space_report["status"] == "PASS":
        gate_reports.append({"gate_id": space_report["gate_id"], "path": portable(space_report_path, root)})
    else:
        write_json(out_dir / f"{prefix}PREPRODUCTION_REPORT.json", {
            "schema": "qingshan.nalu_preproduction_report.v1", "episode": episode,
            "status": "BLOCKED", "stages": stages, "recorded_at": now()})
        print(json.dumps({"status": "BLOCKED", "stage": "1.4"}, ensure_ascii=False))
        return 2

    # ---------------------------------------------------------------- stage b
    editorial, splits = build_editorial(contract, plan_rows, index, engine, episode,
                                        contract_path, gsm_path, root,
                                        requirements=requirements,
                                        variety_grandfathered=performance_variety_grandfathered(
                                            out_dir / f"{prefix}EDITORIAL_SEEDANCE_MANIFEST_V1.json"))
    # SCENE_CHUNK unit model (tools/h3_scene_chunk.py, owner 2026-11-30): pinned per episode at its first S2
    unit_model = resolve_h3_unit_model(contract, episode, out_dir, prefix)
    # H3_SIX_SECTION_V1: decided before this build writes the grouping plan, for a LINE_UNIT episode too
    _scene_chunk_module().six_section_planning(editorial["shots"])
    if unit_model["h3_unit_model"] == "SCENE_CHUNK":
        # everyone the ledger has in the room joins each shot as a silent room presence (face ref, named, counted)
        presence = _scene_chunk_module().inject_room_presence(editorial["shots"], {
            str(e.get("character_id")): str(e.get("canonical_name") or e.get("character_id"))
            for e in contract.get("character_entities") or []}, contract.get("character_entities") or [])
        chunk_rows = apply_scene_chunk_durations(editorial, getattr(engine, "language", "zh") or "zh")
        stage("4.0p_scene_chunk_room_presence", "PASS", added=len(presence), rows=presence[:40])
        stage("4.0s_scene_chunk_durations", "PASS", unit_model=unit_model, shots=len(chunk_rows),
              runtime_seconds=editorial["runtime_seconds"])
    beat_failures: list[str] = []
    for shot in editorial["shots"]:
        try:
            engine.validate_beat(shot["prompt_spec"], source_id=shot["shot_id"])
        except ValueError as exc:
            beat_failures.append(str(exc))
    editorial_path = write_json(out_dir / f"{prefix}EDITORIAL_SEEDANCE_MANIFEST_V1.json", editorial)
    stage("4.0_editorial_seedance_manifest", "PASS" if not beat_failures else "FAIL",
          shots=len(editorial["shots"]), runtime_seconds=editorial["runtime_seconds"],
          grouped_beat_contract_failures=beat_failures,
          dialogue_splits=len(splits), path=portable(editorial_path, root),
          writer_manifest_ref=portable(manifest_path, root),
          writer_manifest_sha256=sha256_file(manifest_path),
          writer_manifest_schema=writer_manifest.get("schema"))
    write_json(reports_dir / f"{prefix}DIALOGUE_CAP_REPORT_V1.json", {
        "schema": "qingshan.dialogue_character_limit_report.v1",
        "episode": episode, "limit": engine.dialogue_limit,
        "counting_authority": "tools/multimodal_character_binding_guard.py:_dialogue_length",
        "dialogue_splits": splits,
        "lines": [
            {"shot_id": shot["shot_id"], "line": line,
             "spoken_length": engine.dialogue_length(line.partition("：")[2]),
             "raw_length": len(line.partition("：")[2])}
            for shot in editorial["shots"]
            for line in str(shot["prompt_spec"].get("dialogue") or "").split("\n") if line
        ],
    })
    if beat_failures:
        write_json(out_dir / f"{prefix}PREPRODUCTION_REPORT.json", {
            "schema": "qingshan.nalu_preproduction_report.v1", "episode": episode,
            "status": "BLOCKED", "stages": stages, "recorded_at": now()})
        print(json.dumps({"status": "BLOCKED", "stage": "4.0"}, ensure_ascii=False))
        return 2

    # ---------------------------------------------------------------- stage c
    source_sha = sha256_file(editorial_path)
    production, spec = engine.grouping_build(editorial, source_sha)
    production["source"] = {
        "script_sha256": source_sha,
        "editorial_seedance_manifest": portable(editorial_path, root),
        "generation_contract": portable(contract_path, root),
        "generation_contract_sha256": sha256_file(contract_path),
    }
    production["production_overlay"] = {
        "model": MODEL_CONTRACT["model"], "resolution": MODEL_CONTRACT["resolution"],
        "aspect_ratio": MODEL_CONTRACT["aspect_ratio"], "route": MODEL_CONTRACT["route"],
        "complete_map_mode_required": True,
        "authorization_ref": "PENDING_PRIVATE_LINE_OWNER_PAID_AUTHORIZATION",
        "paid_post_allowed": False,
    }
    by_shot = {str(row["shot_id"]): row for row in editorial["shots"]}
    ambient = (contract.get("audio_contract") or {}).get("ambient_by_scene") or {}
    authored_internal = {
        (str(row.get("from_shot_id")), str(row.get("to_shot_id"))): row
        for row in contract.get("internal_transition_authoring") or []}
    # v4 contracts may author internal transitions while still omitting the
    # legacy persistent/shot state ledgers required by the paid storyboard
    # gate.  Always use the dedicated E59 legacy plan as a state-source
    # fallback; it never overrides an authored transition.
    if args.legacy_plan:
        legacy = json.loads(Path(args.legacy_plan).expanduser().resolve().read_text(encoding="utf-8"))
        legacy_units = {str(unit.get("unit_id")): unit for unit in legacy.get("units") or []}
        legacy_shot_states = {
            str(row.get("shot_id")): row
            for unit in legacy.get("units") or []
            for row in unit.get("shot_state_contracts") or []
            if row.get("shot_id")
        }
        for group in spec.get("groups") or []:
            prior = legacy_units.get(str(group.get("unit_id")))
            migrated_states = [migrate_shot_camera_state(legacy_shot_states[sid], by_shot[sid])
                               for sid in group.get("editorial_shot_ids") or []
                               if sid in legacy_shot_states]
            if len(migrated_states) == len(group.get("editorial_shot_ids") or []):
                group["shot_state_contracts"] = migrated_states
                first = migrated_states[0].get("persistent_state_contract") or {}
                last = migrated_states[-1].get("persistent_state_contract") or {}
                group["persistent_state_contract"] = {
                    "status": "PASS", "characters": [],
                    "no_character_state_reason": "migrated legacy state chain",
                    "props": {}, "environment": {
                        "entry_state": copy.deepcopy((first.get("environment") or {}).get("entry_state") or {}),
                        "exit_state": copy.deepcopy((last.get("environment") or {}).get("exit_state") or {}),
                    },
                }
        for legacy_unit in legacy.get("units") or []:
            for row in legacy_unit.get("internal_transition_contracts") or []:
                key = (str(row.get("from_shot_id")), str(row.get("to_shot_id")))
                if all(key):
                    authored_internal.setdefault(key, row)

    if args.state_authoring:
        from tools.authored_shot_state_attachment import apply_authored_states
        supplied = apply_authored_states(spec, by_shot,
            json.loads(Path(args.state_authoring).read_text(encoding="utf-8")),
            contract_sha256=sha256_file(contract_path), episode=episode)
        for key, value in supplied.items():
            if key in authored_internal and authored_internal[key] != value:
                raise ValueError(f"INTERNAL_TRANSITION_AUTHORITY_CONFLICT:{key}")
            authored_internal[key] = value

    # v4 adapters may provide a valid per-shot camera sequence whose grouped
    # unit anchors collide after semantic grouping (the grouping contract uses
    # the first shot of each unit as its camera authority).  Repair only
    # adapter-generated anchors, never director-authored overlays, and retain
    # a receipt in the unit so the transformation is auditable.
    motion_dirs = {
        "PAN": ["LEFT_TO_RIGHT", "RIGHT_TO_LEFT"],
        "TRACK": ["LEFT_TO_RIGHT", "RIGHT_TO_LEFT"],
        "DOLLY": ["PUSH_IN", "PULL_OUT"],
        "CRANE": ["RISE", "FALL"],
        "ARC": ["CLOCKWISE", "COUNTERCLOCKWISE"],
    }
    motion_order = ["PAN", "TRACK", "DOLLY", "CRANE", "ARC"]
    previous_signature = None
    for group in spec.get("groups") or []:
        camera = group.get("camera_plan") or {}
        signature = (camera.get("motion_family"), camera.get("motion_direction"))
        authored = str(camera.get("authorship") or "")
        if previous_signature and signature == previous_signature and authored.startswith("V4_ADAPTER_"):
            for family in motion_order:
                for direction in motion_dirs[family]:
                    if (family, direction) != previous_signature and direction != previous_signature[1]:
                        camera["motion_family"] = family
                        camera["motion_direction"] = direction
                        camera["signature"] = f"{family}:{direction}"
                        camera["authorship"] = "V4_ADAPTER_GROUP_SEQUENCE_REPAIR"
                        signature = (family, direction)
                        break
                if signature != previous_signature:
                    break
        previous_signature = signature
    for order, group in enumerate(spec["groups"]):
        # 2026-09-12: bind the director-authored internal transitions (generation contract
        # internal_transition_authoring[]) to the two beat specs exactly as
        # tools/grouped_internal_continuity_contract.validate_internal_transition_contract expects.
        # A multi-shot group without an authored boundary keeps an empty list and the strict
        # compile fails on it honestly — nothing is templated here.
        group["internal_transition_contracts"] = build_internal_transition_contracts(
            group, by_shot, authored_internal, allow_migration_defaults=bool(args.legacy_plan))
        if order == 0:
            continue
        previous_group = spec["groups"][order - 1]
        left = by_shot[previous_group["editorial_shot_ids"][-1]]
        right = by_shot[group["editorial_shot_ids"][0]]
        group["transition_contract"] = build_transition(engine, previous_group, group, left, right, ambient)
    spec["transition_authoring_required"] = [
        {"from_unit_id": row["from_unit_id"], "to_unit_id": row["to_unit_id"], "status": "AUTHORED"}
        for row in spec.get("transition_authoring_required") or []
    ]
    production_path = write_json(out_dir / f"{prefix}EDITORIAL_PRODUCTION_MANIFEST_V1.json", production)
    spec_path = write_json(out_dir / f"{prefix}VIDEO_UNIT_GROUPING_SPEC_V1.json", spec)
    spec_loaded = json.loads(spec_path.read_text(encoding="utf-8"))
    spec_loaded["grouping_spec_sha256"] = sha256_file(spec_path)
    try:
        plan = engine.compile_grouping_spec(json.loads(production_path.read_text(encoding="utf-8")), spec_loaded)
        compile_error = None
    except ValueError as exc:
        plan, compile_error = None, str(exc)
    if plan is None:
        stage("4.2_compile_video_unit_plan", "FAIL", error=compile_error)
        write_json(out_dir / f"{prefix}PREPRODUCTION_REPORT.json", {
            "schema": "qingshan.nalu_preproduction_report.v1", "episode": episode,
            "status": "BLOCKED", "stages": stages, "recorded_at": now()})
        print(json.dumps({"status": "BLOCKED", "stage": "4.2", "error": compile_error}, ensure_ascii=False))
        return 2
    plan["wardrobe_bible"] = editorial["wardrobe_bible"]
    plan_path = write_json(out_dir / f"{prefix}VIDEO_UNIT_GROUPING_PLAN_V1.json", plan)
    stage("4.1_grouping_spec", "PASS", units=len(spec["groups"]),
          transitions_authored=sum(1 for row in spec["groups"] if row.get("transition_contract")),
          path=portable(spec_path, root))
    stage("4.2_compile_video_unit_plan", "PASS",
          video_unit_count=plan["video_unit_count"],
          editorial_shot_count=plan["editorial_shot_count"],
          runtime_seconds=plan["runtime_seconds"],
          unit_durations=[row["duration_seconds"] for row in plan["units"]],
          path=portable(plan_path, root))

    grouping_report = engine.grouping_gate(plan)
    grouping_report.setdefault("schema", "qingshan.video_unit_grouping_gate.v1")
    grouping_report["gate_id"] = "VIDEO-UNIT-SEMANTIC-GROUPING"
    grouping_report["recorded_at"] = now()
    grouping_report_path = write_json(reports_dir / f"{prefix}VIDEO_UNIT_GROUPING_GATE_V1.json", grouping_report)
    # ---- provider slot projection (seq=29 half-second shot lengths -> unit sums like 6.5 s; the
    # provider takes integer seconds and the unified engine (2026-09-18) validates
    # duration_authority: slot - authorized_content - tail_handle <= 0.05 and recompiles the prompt
    # from the task's integer duration).  The editorial sums stay on record as
    # authorized_content_seconds (the cut length); the slot is the ceiling; the difference is the
    # declared trim handle.  Applied AFTER the engine grouping gate validated the editorial sums.
    plan = project_provider_slots(plan)
    # Shot-scope upgrade (configs/PROMPT_SHOT_SCOPE_POLICY_V1.json): from the line's active episode
    # every multi-shot unit takes the per-shot camera path, so shot 2..n camera/axis text reaches the
    # provider prompt instead of only the first shot's.  Inactive episodes are left byte-identical.
    from tools.sd2_shot_camera_adapter import scope_grouping_plan_cameras
    from tools.prompt_shot_scope_policy import load_policy
    per_shot_camera_units = scope_grouping_plan_cameras(
        plan, episode=episode, model=MODEL_CONTRACT["model"],
        policy=load_policy(Path(args.shot_scope_policy).expanduser().resolve()) if args.shot_scope_policy else None)
    if per_shot_camera_units:
        stage("4.2c_per_shot_camera_scope", "PASS", units=per_shot_camera_units)
    plan_path = write_json(out_dir / f"{prefix}VIDEO_UNIT_GROUPING_PLAN_V1.json", plan)
    stage("4.2b_video_unit_grouping_gate", grouping_report["status"],
          failures=grouping_report.get("failures") or [], report=portable(grouping_report_path, root))
    if grouping_report["status"] == "PASS":
        gate_reports.append({"gate_id": grouping_report["gate_id"], "path": portable(grouping_report_path, root)})

    # ---------------------------------------------------------------- stage e
    keyframe_dir = Path(args.keyframe_dir).expanduser().resolve() if args.keyframe_dir else out_dir / "keyframes"
    # Rolling wave (2026-09-13): 17/27 E01 units take the PREVIOUS unit's real final frame as a
    # binding reference (anchor role PREVIOUS_REAL_TAIL_STATE_AUTHORITY), so video is produced in
    # waves.  With --ready-units the grouping used from 4.3 onward is the engine's
    # ".partial_ready." shape (video_unit_count / runtime_seconds of the subset,
    # planned_video_unit_count of the full plan) and every ready unit whose predecessor tail
    # exists under --real-final-frames gets previous_unit_final_frame {path, sha256}.
    full_plan_path = plan_path
    tail_rejected_units = tail_rejected_start_frame_units(out_dir, episode, contract)
    # CAMERA_GRAMMAR_V1: own-keyframe start-frame decisions (S6 tail rejection, or the bound take that was
    # submitted without the predecessor tail) never get the tail re-attached on a recompile; the tail is kept
    # on the unit only as withheld audit evidence (never a provider reference).
    as_submitted_own_units = submitted_without_tail_units(out_dir, episode, contract)
    own_start_units = tail_rejected_units | as_submitted_own_units
    if args.ready_units:
        ready = [str(x) for x in json.loads(args.ready_units)]
        tails = Path(args.real_final_frames).expanduser().resolve() if args.real_final_frames else None
        full = json.loads(plan_path.read_text(encoding="utf-8"))
        order = [u["unit_id"] for u in full["units"]]
        # CONTINUITY_V1 STATE_LEDGER (owner 2026-11-30): only a same-setup cut-on-action continuation opens on the
        # previous tail; every other ledger shot opens on its own keyframe drawn from its START state
        try:
            import continuity_plan as _cont  # noqa: PLC0415
            ledger_own = _cont.ledger_own_start_units(full["units"], contract)
            ledger_tail_of = _cont.ledger_tail_sources(full["units"], contract)
        except Exception:  # noqa: BLE001 -- no ledger, the wave keeps its tail rule
            ledger_own, ledger_tail_of = set(), {}
        own_start_units = own_start_units | ledger_own
        wave_units = []
        for unit in full["units"]:
            if unit["unit_id"] not in ready:
                continue
            unit = copy.deepcopy(unit)
            idx = order.index(unit["unit_id"])
            prev_id = order[idx - 1] if idx > 0 else None
            prev_id = ledger_tail_of.get(unit["unit_id"], prev_id)  # a return from a POV cutaway
            if prev_id and tails is not None:
                tail = tails / f"{prev_id}.png"
                if tail.is_file():
                    if unit["unit_id"] in own_start_units:
                        withhold_own_start_tail(unit, prev_id, tails, out_dir, episode, keyframe_dir,
                                                tail_rejected_units)
                    else:
                        unit["previous_unit_final_frame"] = {
                            "path": str(tail), "sha256": sha256_file(tail), "previous_unit_id": prev_id,
                            "source": "REAL_FINAL_FRAME_OF_HARVESTED_VIDEO"}
            wave_units.append(unit)
        wave = copy.deepcopy(full)
        wave["schema"] = str(full.get("schema") or "qingshan.video_unit_grouping_plan.v1") + ".partial_ready.wave"
        wave["source_grouping_plan"] = portable(plan_path, root)
        wave["planned_video_unit_count"] = len(full["units"])
        wave["video_unit_count"] = len(wave_units)
        wave["runtime_seconds"] = round(sum(float(u["duration_seconds"]) for u in wave_units), 6)
        wave["units"] = wave_units
        wave["wave"] = {"ready_units": [u["unit_id"] for u in wave_units],
                        "with_previous_final_frame": [u["unit_id"] for u in wave_units if u.get("previous_unit_final_frame")],
                        "real_final_frames_dir": str(tails) if tails else None}
        plan_path = write_json(out_dir / f"{prefix}VIDEO_UNIT_GROUPING_PLAN_WAVE_V1.json", wave)
        plan = wave
        stage("4.2w_rolling_wave_grouping", "PASS", units=len(wave_units), path=portable(plan_path, root),
              ready_units=wave["wave"]["ready_units"], with_previous_final_frame=wave["wave"]["with_previous_final_frame"])
    def build_anchor_outputs(plan_path_x: Path, suffix: str, start_frame_overrides: dict[str, str] | None = None):
        grouping_x = json.loads(plan_path_x.read_text(encoding="utf-8"))
        # CAMERA_GRAMMAR_V1 (2026-10-24): a unit whose tail start frame S6 rejected opens on its own keyframe and
        # the rejected tail is not bound as a reference (start_frame_source in the S6 wave state).
        for unit in grouping_x.get("units") or []:
            if unit.get("unit_id") in own_start_units:
                unit["start_frame_source"] = "OWN_KEYFRAME_TAIL_REJECTED"
        # the FULL plan carries no tail rows, so an own-start unit fell back to <tails>/<prev>.png and its canonical
        # start-frame contract (read by review requests and the evidence writer) bound the predecessor's NEW tail
        # while the wave contract bound the as-submitted image: one receipt could never satisfy both (fleet device
        # 1284 E06 VU-006, 2026-11-12).  Withhold the tail here exactly as the wave does.
        if args.real_final_frames:
            _order = [str(u.get("unit_id")) for u in json.loads(full_plan_path.read_text(encoding="utf-8"))["units"]]
            for unit in grouping_x.get("units") or []:
                uid = str(unit.get("unit_id"))
                if (uid in own_start_units and uid in _order and _order.index(uid) > 0
                        and not unit.get("previous_unit_final_frame")
                        and not unit.get("withheld_previous_unit_final_frame")):
                    withhold_own_start_tail(unit, _order[_order.index(uid) - 1],
                                            Path(args.real_final_frames).expanduser().resolve(),
                                            out_dir, episode, keyframe_dir, tail_rejected_units)
        # A rolling wave is a SUBSET of the episode's units: pass the full plan so the
        # predecessor of its first (and of every non-adjacent) unit is the true predecessor,
        # not "none"/"the previous wave member".  Without this the wave classified every unit
        # as NEW_EVENT_ANCHOR and silently dropped the predecessor tail state reference that
        # was just attached above (E14 wave 6).
        _full = json.loads(full_plan_path.read_text(encoding="utf-8")) if args.ready_units else None
        anchor_plan = engine.anchor_build(grouping_x, editorial, keyframe_dir, full_grouping=_full)
        if args.ready_units:
            # S6 rebuild: S5 is over, so a start keyframe the current grouping names but S5 never drew resolves to
            # the nearest admitted keyframe of the scene (START_FRAME_RESOLVES_TO_ADMITTED_KEYFRAME_V1)
            resolve_start_keyframe_fallbacks(
                anchor_plan, editorial, keyframe_dir, admitted_keyframe_shas(out_dir),
                full_grouping=_full or grouping_x,
                # only units whose own keyframe S6 itself draws (tail rejected).  The CONTINUITY_V1 ledger's
                # own-start units open on S5 keyframes, which S6 never draws (.23 E01: the ledger listed every unit,
                # so #739 re-pointed nothing); a unit submitted without the tail opened on the image this same
                # deterministic fallback chose (.23 E01: once VU-005/008 were submitted, #740 excluded them and the
                # re-entry rebuild lost their start frames again -> ARE_START_FRAME_MEDIA_NOT_BOUND)
                exclude_units=set(tail_rejected_units),
                start_frame_overrides=start_frame_overrides)
        anchor_plan["video_unit_grouping_plan_sha256"] = sha256_file(plan_path_x)
        anchor_plan["keyframe_dir"] = str(keyframe_dir)
        anchor_plan["keyframe_dir_exists"] = keyframe_dir.is_dir()
        anchor_plan["expected_keyframe_filenames"] = [
            f"{shot['shot_id']}-keyframe-v1.png" for shot in editorial["shots"]]
        anchor_plan["expected_keyframe_filenames_for_planned_anchors"] = sorted({
            f"{Path(value).name}" for unit in anchor_plan["units"]
            for value in unit["reference_image_paths"] if value and value.endswith(".png")})

        start_frames = build_start_frame_contracts(
            anchor_plan, editorial, root, grouping_x,
            Path(args.real_final_frames).expanduser().resolve() if args.real_final_frames else None,
            start_frame_overrides)
        by_unit = {row["unit_id"]: row for row in start_frames}
        for unit in anchor_plan["units"]:
            unit["start_frame_semantic_contract"] = by_unit[unit["unit_id"]]
            # compile_grouped_seedance_manifest.py:875 reads the FIRST unit's required start-space
            # anchors from this unit-level key (later units take them from their transition contract)
            unit["required_start_space_anchors"] = list(
                (by_unit[unit["unit_id"]] or {}).get("required_space_anchors") or [])
        anchor_path = write_json(out_dir / f"{prefix}VIDEO_UNIT_ANCHOR_PLAN{suffix}_V1.json", anchor_plan)
        start_frame_path = write_json(out_dir / f"{prefix}START_FRAME_SEMANTIC_CONTRACTS{suffix}_V1.json", {
            "schema": "qingshan.start_frame_semantic_contract_set.v1",
            "episode": episode, "generated_by": TOOL_ID, "recorded_at": now(),
            "authority": "compile_grouped_seedance_manifest.py:849-859 + grouped_anchor_semantic_contract.py",
            "units": start_frames,
        })
        return anchor_plan, anchor_path, start_frames, start_frame_path

    if args.ready_units:
        # canonical (un-suffixed) anchor plan + start-frame contracts always describe the FULL
        # grouping — the wave scheduler, the review requests (Expectations) and every later
        # wave read them; the wave's own subset goes to the _WAVE files used for this compile.
        # the wave is built first: its contract binds the start frame each compiled task opens on, and the
        # canonical contract takes that same image for the wave's units (wave_start_frame_overrides)
        anchor_plan, anchor_path, start_frames, start_frame_path = build_anchor_outputs(plan_path, "_WAVE")
        _full_anchor = build_anchor_outputs(full_plan_path, "", wave_start_frame_overrides(start_frames))
    else:
        _full_anchor = None
        anchor_plan, anchor_path, start_frames, start_frame_path = build_anchor_outputs(plan_path, "")
    anchor_report = engine.anchor_gate(json.loads(anchor_path.read_text(encoding="utf-8")))
    if _full_anchor is not None and anchor_report.get("failures"):
        # the uniform-count audit judges the whole episode's anchor design; an automatically scheduled wave is an
        # arbitrary subset whose class mix is accidental (lab 化神 E01: 4 silent prop units in one wave).  Keep
        # every per-unit failure; take the uniformity verdict from the FULL plan.
        full_report = engine.anchor_gate(json.loads(_full_anchor[1].read_text(encoding="utf-8")))
        full_uniform = [f for f in full_report.get("failures") or [] if str(f.get("code", "")).startswith("UNIFORM_COUNT_")]
        kept = [f for f in anchor_report["failures"] if not str(f.get("code", "")).startswith("UNIFORM_COUNT_")]
        anchor_report["failures"] = kept + full_uniform
        anchor_report["status"] = "FAIL" if anchor_report["failures"] else "PASS"
        anchor_report["uniform_count_judged_on"] = "FULL_EPISODE_PLAN"
    anchor_report["gate_id"] = "VIDEO-UNIT-ANCHOR-COUNT"
    anchor_report_path = write_json(reports_dir / f"{prefix}ANCHOR_COUNT_GATE_V1.json", anchor_report)
    stage("4.3_video_unit_anchor_plan",
          "PASS" if not anchor_plan["missing_anchor_shot_ids"] else "BLOCKED_MISSING_KEYFRAMES",
          units=len(anchor_plan["units"]),
          planned_reference_image_count=anchor_plan["planned_reference_image_count"],
          missing_anchor_shot_ids=anchor_plan["missing_anchor_shot_ids"],
          keyframe_dir=str(keyframe_dir), keyframe_dir_exists=keyframe_dir.is_dir(),
          expected_keyframe_filenames=anchor_plan["expected_keyframe_filenames_for_planned_anchors"],
          path=portable(anchor_path, root))
    stage("4.3b_anchor_count_gate", anchor_report["status"],
          failures=anchor_report.get("failures") or [], report=portable(anchor_report_path, root))
    if anchor_report["status"] == "PASS":
        gate_reports.append({"gate_id": anchor_report["gate_id"], "path": portable(anchor_report_path, root)})
    # MiniMax-H3: the grouped compile reads a copy of the gated anchor plan whose units also carry the
    # locked identity plates (entity-bound).  The anchor-count gate judges semantic anchors only, so the
    # plates never enter the gated plan; plan_compile.sh uses the same copy.
    compile_anchor_path = anchor_path
    if MODEL_CONTRACT["model"] == "MiniMax-H3":
        compile_anchor = json.loads(anchor_path.read_text(encoding="utf-8"))
        missing_plates = append_h3_identity_plates(
            compile_anchor, json.loads(plan_path.read_text(encoding="utf-8")), editorial, episode=episode)
        compile_anchor["h3_identity_plates_missing"] = missing_plates
        missing_cards = append_h3_prop_plates(
            compile_anchor, json.loads(plan_path.read_text(encoding="utf-8")), editorial, episode=episode)
        compile_anchor["h3_prop_reference_cards_missing"] = missing_cards
        compile_anchor["h3_scene_location_references"] = append_h3_scene_location_references(
            compile_anchor, json.loads(plan_path.read_text(encoding="utf-8")), editorial, episode=episode)
        compile_anchor["source_gated_anchor_plan_sha256"] = sha256_file(anchor_path)
        compile_anchor["planned_reference_image_count"] = sum(
            int(u.get("planned_reference_image_count") or 0) for u in compile_anchor.get("units") or [])
        compile_anchor_path = write_json(anchor_path.with_name(anchor_path.name.replace(
            "ANCHOR_PLAN", "ANCHOR_PLAN_H3_COMPILE")), compile_anchor)
        if _full_anchor is not None:
            # A rolling wave rewrites the FULL grouping plan and the FULL gated anchor plan on every run, but
            # the full compile copy (read by plan_compile.sh and the fight-scope compile) was written only by
            # S2.  When the grouping moved after S5 that copy still described the old units, so the planning
            # compile failed with H3_SPEAKER_SUBJECT_BINDING_MISSING and the planning manifest could not be
            # brought back in line with the grouping (fleet device 1101 E15, 2026-11-17).  Keep it current.
            write_full_h3_compile_anchor(_full_anchor[1], full_plan_path, editorial, episode=episode)
        stage("4.3h_h3_identity_references", "PASS" if not (missing_plates or missing_cards) else "BLOCKED",
              blocking_check=(f"H3_LOCKED_IDENTITY_PLATE_MISSING:{','.join(missing_plates)}" if missing_plates
                              else f"H3_LOCKED_PROP_CARD_MISSING:{','.join(missing_cards)}" if missing_cards else None),
              path=portable(compile_anchor_path, root))
    stage("4.3c_start_frame_semantic_contracts",
          "PASS" if all(row["status"] in ("PASS", "ACCEPTED_BY_LINE_OWNER_ORDER") for row in start_frames)
          else "BLOCKED_MISSING_KEYFRAME_EVIDENCE",
          units=len(start_frames), path=portable(start_frame_path, root),
          pending_inputs=sorted({value.split(":")[0] for row in start_frames for value in row["pending_inputs"]}))

    # ---------------------------------------------------------------- stage f
    bundle_path = write_json(out_dir / f"{prefix}MACHINE_GATE_REPORTS_V1.json", {
        "schema": "qingshan.machine_gate_report_bundle.v1",
        "episode": episode, "recorded_at": now(),
        "policy": "Only gate functions that actually returned PASS are listed here.",
        "reports": gate_reports,
    })
    prompt_dir = out_dir / "video_prompts"
    transaction_tasks: list[dict[str, Any]] = []
    for unit in anchor_plan["units"]:
        first_shot = by_shot[unit_first_shot(plan, unit["unit_id"])]
        task_map = next(row for row in rendered["tasks"] if row["unit_id"] == first_shot["shot_id"])
        transaction_tasks.append({
            "task_key": unit["unit_id"],
            "unit_id": unit["unit_id"],
            "episode": episode,
            "semantic_video_unit": True,
            "tool_type": "video_generation",
            "spatial_layout_stage": "VIDEO_GENERATION",
            "scene_id": unit["scene_id"],
            **video_space_scene_override(task_map),
            "episode_global_space_map_id": index.episode_map_id,
            "global_space_map_id": task_map["global_space_map_id"],
            "room_id": task_map["room_id"],
            "zone_id": task_map["zone_id"],
            "angle_id": task_map["angle_id"],
            "resolution_order": list(RESOLUTION_ORDER),
            "subspace_layout": copy.deepcopy(task_map["subspace_layout"]),
            "blocking": copy.deepcopy(task_map["blocking"]),
            "action_end_blocking": copy.deepcopy(task_map["action_end_blocking"]),
            "trajectory_overlays": copy.deepcopy(task_map["trajectory_overlays"]),
            "space_chain_id": task_map["space_chain_id"],
            "reference_bindings": copy.deepcopy(task_map["reference_bindings"]),
            "model": MODEL_CONTRACT["model"],
            "resolution": MODEL_CONTRACT["resolution"],
            "aspect_ratio": MODEL_CONTRACT["aspect_ratio"],
            # provider slot = integer seconds >= the authorised content (seq=29 half-second units:
            # round() is banker's rounding, 6.5 -> 6 < content -> AUTHORIZED_CONTENT_EXCEEDS_PROVIDER_SLOT)
            "duration_seconds": int(math.ceil(float(
                next(row for row in plan["units"] if row["unit_id"] == unit["unit_id"])["duration_seconds"]) - 1e-9)),
            "source_duration_seconds": next(row for row in plan["units"] if row["unit_id"] == unit["unit_id"]).get(
                "authorized_content_seconds"),
            "authorized_content_seconds": next(row for row in plan["units"] if row["unit_id"] == unit["unit_id"]).get(
                "authorized_content_seconds"),
            "authorized_tail_handle_seconds": next(row for row in plan["units"] if row["unit_id"] == unit["unit_id"]).get(
                "authorized_tail_handle_seconds"),
            "editorial_shot_ids": next(
                row for row in plan["units"] if row["unit_id"] == unit["unit_id"])["editorial_shot_ids"],
            "prompt_file": portable(prompt_dir / f"{unit['unit_id']}.txt", root),
            "prompt_sha256": None,
            "prompt_status": "NOT_COMPILED_STAGE_4_4_BLOCKED_ON_KEYFRAMES",
            "reference_images": [value for value in unit["reference_image_paths"] if value],
            "reference_sha256": [],
            "reference_roles": list(unit["anchor_count_decision"]["anchor_roles"]),
            "start_frame_semantic_contract": unit["start_frame_semantic_contract"],
            "opening_anchor_contract": unit["opening_anchor_contract"],
            "event_boundary_decision": unit["event_boundary_decision"],
            "submission_status": "NOT_AUTHORIZED_UNTIL_KEYFRAMES_AND_IDENTITY_CARDS_ADMITTED",
        })
    transaction = {
        "schema": "qingshan.giggle_video_transaction_manifest.v1",
        "episode": episode, "generated_by": TOOL_ID, "recorded_at": now(),
        # K145 binding: the roots whose video_model lock / editorial manifest this manifest was built
        # against; submit_giggle_video_manifest_v2.nalu_production_scope cross-checks them before any POST.
        "production_scope": {"line": "nalu", "episode": episode,
                             "runtime_root": str(Path(_np.RUNTIME_ROOT).expanduser().resolve()),
                             "work_root": str(Path(_np.WORK_ROOT).expanduser().resolve())},
        "episode_global_space_map_ref": portable(authority_path, root),
        "global_space_map_gate_required": True,
        "allowed_video_models": [MODEL_CONTRACT["model"]],
        "format_contract": dict(MODEL_CONTRACT),
        "authorization_ref": "PENDING_PRIVATE_LINE_OWNER_PAID_AUTHORIZATION",
        "provider_post_allowed": False,
        "maximum_new_submissions": 0,
        "machine_gate_reports": [row["path"] for row in gate_reports],
        "blocking_note": (
            "Keyframes and character/prop identity cards do not exist yet; prompt files are "
            "compiled by stage 4.4 which cannot run without admitted anchors."),
        "tasks": transaction_tasks,
    }
    transaction_path = write_json(out_dir / f"{prefix}VIDEO_TRANSACTION_MANIFEST_V1.json", transaction)

    def _fight_scope_args(plan_x: dict[str, Any], out_dir_x: Path, prefix_x: str) -> list[str]:
        if not plan_x.get("wave"):
            return []
        full_plan = out_dir_x / f"{prefix_x}VIDEO_UNIT_GROUPING_PLAN_V1.json"
        full_anchor = out_dir_x / f"{prefix_x}VIDEO_UNIT_ANCHOR_PLAN_H3_COMPILE_V1.json"
        if not full_anchor.is_file():
            full_anchor = out_dir_x / f"{prefix_x}VIDEO_UNIT_ANCHOR_PLAN_V1.json"
        if not (full_plan.is_file() and full_anchor.is_file()):
            return []
        return ["--fight-scope-grouping-plan", str(full_plan), "--fight-scope-anchor-plan", str(full_anchor)]

    compile_argv = [
        str(root / "tools" / "compile_grouped_seedance_manifest.py"),
        "--grouping-plan", str(plan_path), "--anchor-plan", str(compile_anchor_path),
        "--editorial-seedance-manifest", str(editorial_path),
        # The grouped compiler owns the visual-culture and character contracts;
        # pass the same v4 generation contract used by this builder instead of
        # silently compiling a contract-less prompt set.
        "--generation-contract", str(contract_path),
        "--out", str(out_dir / f"{prefix}GROUPED_SEEDANCE_MANIFEST_V1.json"),
        "--final-prompt-dir", str(prompt_dir),  # nalu e13b: strict final prompts + index
        *(["--dialogue-language", args.language] if args.language != "zh" else []),
        # render_style=anime (render_style.py): stamped onto every unit's visual_culture_contract, so every H3 render
        # of the unit (compile, finalize, submit) writes the anime prompt; live-action passes nothing (unchanged)
        *(["--render-style", "anime"] if _render_style.resolve_runtime(
            str(args.episode), contract=contract) == _render_style.ANIME else []),
        # the anime-family look (render_style.LOOKS): only us_tv_cartoon is passed (jp_tv_anime units unchanged)
        *(["--anime-look", _render_style.US_TV_CARTOON] if _render_style.resolve_runtime(
            str(args.episode), contract=contract) == _render_style.ANIME and _render_style.is_us_cartoon(
            _render_style.resolve_look_runtime(str(args.episode), contract=contract)) else []),
        # A rolling wave is a slice of the episode: COMBAT_EXCHANGE_V1 adds a declared fight up over the
        # full grouping plan (planning-only compile), not over the few units in the wave (E15 2026-11-07).
        *_fight_scope_args(plan, out_dir, prefix),
    ]
    compile_attempt = run_cli(engine, compile_argv, root)

    def _neighbour_planning_compile(out_path: Path) -> bool:
        # the same compiler, planning-only, over the FULL current grouping (free, no network): beat specs for every
        # unit, for the read-only neighbours of a rolling wave (NEIGHBOUR_CONTEXT_MATCHES_CURRENT_GROUPING_V1)
        full_anchor_x = out_dir / f"{prefix}VIDEO_UNIT_ANCHOR_PLAN_H3_COMPILE_V1.json"
        if not full_anchor_x.is_file():
            full_anchor_x = out_dir / f"{prefix}VIDEO_UNIT_ANCHOR_PLAN_V1.json"
        argv = list(compile_argv)
        swap = {"--grouping-plan": str(full_plan_path), "--anchor-plan": str(full_anchor_x), "--out": str(out_path)}
        for flag, value in swap.items():
            argv[argv.index(flag) + 1] = value
        for flag in ("--final-prompt-dir", "--fight-scope-grouping-plan", "--fight-scope-anchor-plan"):
            if flag in argv:
                i = argv.index(flag)
                del argv[i:i + 2]
        return run_cli(engine, [*argv, "--planning-only"], root)["returncode"] == 0
    stage("4.4_compile_grouped_seedance_manifest",
          "PASS" if compile_attempt["returncode"] == 0 else "BLOCKED",
          blocking_check=last_error(compile_attempt), attempt=compile_attempt)
    final_index_path = out_dir / f"{prefix}GROUPED_SEEDANCE_MANIFEST_V1.final_prompts.json"
    if compile_attempt["returncode"] == 0 and final_index_path.is_file():
        final_rows = {row["unit_id"]: row for row in (json.loads(final_index_path.read_text(encoding="utf-8")).get("rows") or [])}
        compiled_units = {u["unit_id"]: u for u in (json.loads(
            (out_dir / f"{prefix}GROUPED_SEEDANCE_MANIFEST_V1.json").read_text(encoding="utf-8")).get("units") or [])}
        finalize_video_tasks(transaction, compiled_units, final_rows, rendered=rendered, contract=contract,
                             out_dir=out_dir, prefix=prefix, root=root, episode=episode,
                             ready_units=(json.loads(args.ready_units) if args.ready_units else None),
                             global_grouping_plan_path=full_plan_path,
                             # Planning manifest = every unit WITH ordered_prompt_specs.
                             # Only used to give a read-only neighbour the beat specs the
                             # grouping plan does not carry; per-unit camera/scene are taken
                             # from the grouping plan itself.
                             context_units_path=(write_neighbour_context_units(
                                                     out_dir, prefix, full_plan_path,
                                                     planning_compile=_neighbour_planning_compile)
                                                 if args.ready_units else
                                                 out_dir / f"{prefix}GROUPED_SEEDANCE_MANIFEST_PLANNING_V1.json"))
        transaction["blocking_note"] = "prompt files compiled by stage 4.4 (strict) for every task in this manifest"
        if MODEL_CONTRACT["model"] == "MiniMax-H3":
            h3 = render_h3_final_prompts(transaction, out_dir=out_dir, root=root, episode=episode,
                                         final_index_path=final_index_path)
            stage("4.5_h3_final_prompts_from_finalized_tasks", h3["status"],
                  blocking_check=h3["blocking_check"], rendered=h3["rendered"], pending=h3["pending"])
        transaction_path = write_json(out_dir / f"{prefix}VIDEO_TRANSACTION_MANIFEST_V1.json", transaction)

    preflight_out = reports_dir / f"{prefix}VIDEO_PREFLIGHT_V1.json"
    preflight = run_cli(engine, [
        "-m", "qingshan_engine.cli", "video-preflight",
        "--manifest", str(transaction_path), "--out", str(preflight_out),
        "--project-root", str(root),
    ], root)
    stage("5_video_preflight", "PASS" if preflight["returncode"] == 0 else "BLOCKED",
          blocking_check=last_error(preflight), attempt=preflight)
    precheck = run_cli(engine, [
        str(root / "tools" / "submit_giggle_video_manifest_v2.py"),
        "--manifest", str(transaction_path),
        "--out", str(reports_dir / f"{prefix}VIDEO_PRECHECK_V1.json"),
        "--precheck-only", "--project-root", str(root),
    ], root)
    stage("5b_submit_giggle_video_manifest_v2_precheck_only",
          "PASS" if precheck["returncode"] == 0 else "BLOCKED",
          blocking_check=last_error(precheck), attempt=precheck)

    report = {
        "schema": "qingshan.nalu_preproduction_report.v1",
        "episode": episode,
        "generated_by": TOOL_ID,
        "recorded_at": now(),
        "engine_root": str(root),
        "out_dir": str(out_dir),
        "out_dir_gitignored": git_ignored(out_dir, root),
        "inputs": {
            "generation_contract": {"path": portable(contract_path, root), "sha256": sha256_file(contract_path)},
            "writer_manifest": {"path": portable(manifest_path, root), "sha256": sha256_file(manifest_path)},
            "episode_global_space_map": {"path": portable(gsm_path, root), "sha256": sha256_file(gsm_path)},
        },
        "model_contract": dict(MODEL_CONTRACT),
        "status": "PASS" if all(row["status"] == "PASS" for row in stages) else "PARTIAL_BLOCKED",
        "video_unit_count": plan["video_unit_count"],
        "video_unit_durations": [row["duration_seconds"] for row in plan["units"]],
        "video_units": [{
            "unit_id": row["unit_id"], "scene_id": row["scene_id"],
            "duration_seconds": row["duration_seconds"],
            "editorial_shot_ids": row["editorial_shot_ids"],
            "boundary_class": next((unit["event_boundary_decision"]["boundary_class"]
                                    for unit in anchor_plan["units"] if unit["unit_id"] == row["unit_id"]), None),
            "planned_reference_image_count": next((unit["planned_reference_image_count"]
                                                   for unit in anchor_plan["units"]
                                                   if unit["unit_id"] == row["unit_id"]), None),
        } for row in plan["units"]],
        "runtime_seconds": plan["runtime_seconds"],
        "dialogue_splits": splits,
        "machine_gate_reports": gate_reports,
        "machine_gate_report_bundle": portable(bundle_path, root),
        "artifacts": {
            "subspace_shot_plan": portable(rendered_path, root),
            "episode_global_space_map_authority": portable(authority_path, root),
            "editorial_seedance_manifest": portable(editorial_path, root),
            "production_manifest": portable(production_path, root),
            "grouping_spec": portable(spec_path, root),
            "grouping_plan": portable(plan_path, root),
            "anchor_plan": portable(anchor_path, root),
            "start_frame_semantic_contracts": portable(start_frame_path, root),
            "video_transaction_manifest": portable(transaction_path, root),
        },
        "stages": stages,
        "remaining_blockers": [
            {"id": "KEYFRAMES", "detail": "flat directory of {shot_id}-keyframe-v1.png files",
             "expected_directory": str(keyframe_dir),
             "expected_filenames": anchor_plan["expected_keyframe_filenames_for_planned_anchors"]},
            {"id": "IDENTITY_CARDS",
             "detail": "character/prop identity plates are still unproduced (stage-map blocker E-3)"},
            {"id": "START_FRAME_EVIDENCE",
             "detail": "start_frame_semantic_contract needs a real observation receipt per unit"},
        ],
    }
    report_path = write_json(out_dir / f"{prefix}PREPRODUCTION_REPORT.json", report)
    write_json(out_dir / "PREPRODUCTION_REPORT.json", report)
    print(json.dumps({
        "status": report["status"],
        "video_unit_count": report["video_unit_count"],
        "runtime_seconds": report["runtime_seconds"],
        "dialogue_splits": len(splits),
        "machine_gate_reports": len(gate_reports),
        "report": portable(report_path, root),
        "stages": [{"stage": row["stage"], "status": row["status"]} for row in stages],
    }, ensure_ascii=False, indent=1))
    return 0


def unit_first_shot(plan: dict[str, Any], unit_id: str) -> str:
    for unit in plan.get("units") or []:
        if unit["unit_id"] == unit_id:
            return str(unit["editorial_shot_ids"][0])
    raise KeyError(unit_id)


def last_error(attempt: dict[str, Any]) -> str:
    if attempt["returncode"] == 0:
        return "NONE"
    for channel in ("stderr", "stdout"):
        lines = [row for row in (attempt.get(channel) or "").splitlines() if row.strip()]
        if lines:
            return lines[-1]
    return "UNKNOWN"


def git_ignored(path: Path, root: Path) -> bool:
    completed = subprocess.run(
        ["git", "check-ignore", "-q", str(path)], cwd=str(root),
        capture_output=True, text=True)
    return completed.returncode == 0



# --------------------------------------------------------------------------- #
# stage 4.4b — complete, submit-shaped video tasks (nalu line, 2026-09-13)
# --------------------------------------------------------------------------- #
def _split_windows(phases: list[dict[str, Any]], maximum: float = 1.2) -> list[dict[str, Any]]:
    """tools/submit_giggle_video_manifest_v2.validate_task refuses any atomic action window
    longer than 1.2 s and tools/performance_tempo_gate.py requires the grouped beat windows to
    be contiguous and <=3 s.  The compiled action_timeline phases are <=3 s real-time beats;
    each is cut into equal sub-windows of <=1.2 s carrying the same action text.  This does
    not alter the provider prompt (tools/video_prompt_compiler.py never reads the windows)."""
    windows = []
    for index, phase in enumerate(phases, 1):
        start, end = float(phase["start_seconds"]), float(phase["end_seconds"])
        label = str((phase.get("actions") or [phase.get("state_change") or "CONTINUOUS_PERFORMANCE"])[0])[:160]
        span = end - start
        parts = max(1, int(-(-span // maximum)))  # ceil
        step = span / parts
        for sub in range(parts):
            windows.append({"start_seconds": round(start + sub * step, 3),
                            "end_seconds": round(end if sub == parts - 1 else start + (sub + 1) * step, 3),
                            "action": label, "phase_index": index, "sub_index": sub + 1, "sub_count": parts})
    return windows


def _spec_dialogue_rows(specs: list[dict[str, Any]], shot_ids: list[str]) -> list[dict[str, str]]:
    rows = []
    for shot_id, spec in zip(shot_ids, specs):
        value = spec.get("dialogue")
        lines = value if isinstance(value, list) else ([value] if value else [])
        for line in lines:
            if isinstance(line, dict):
                speaker, text = str(line.get("speaker") or ""), str(line.get("spoken_text") or line.get("text") or "")
            else:
                text = str(line)
                speaker, sep, spoken = text.partition("：")
                if not sep:
                    speaker, spoken = "", text
                text = _join_continuation_lines(speaker.strip(), spoken)
            if text.strip():
                rows.append({"shot_id": shot_id, "speaker": speaker.strip(), "spoken_text": text.strip()})
    return rows


def _join_continuation_lines(speaker: str, spoken: str) -> str:
    """One utterance from same-speaker continuation lines: drop the repeated ``speaker：`` labels and join the
    fragments exactly as the H3 renderer does (tools/h3_provider_prompt_renderer._dialogue_partition; no
    separator in Chinese, a space otherwise).  Field device …1324 E04-VU-010: the renderer stripped the label
    but the transaction kept it, and the S6 submitter's native-dialogue check failed on the mismatch."""
    if "\n" not in spoken:
        return spoken
    fragments = []
    for line in spoken.splitlines():
        line = line.strip()
        for sep in ("：", ":"):
            if speaker and line.startswith(speaker + sep):
                line = line[len(speaker) + len(sep):].strip()
                break
        if line:
            fragments.append(line)
    han = any("\u4e00" <= ch <= "\u9fff" for ch in "".join(fragments))
    # Japanese joins without a space like Chinese (kana-only fragments have no Han); Korean keeps the space
    joined = "".join(fragments)
    kana = bool(_lang.KANA_RE.search(joined))
    hangul = bool(_lang.HANGUL_RE.search(joined))
    return ("" if (han or kana) and not hangul else " ").join(fragments)


_ASSET_LIBRARY_CACHE: dict[str, dict[str, Any]] = {}


def _studio_view(path: Path, sha: Any) -> Path:
    """The recorded identity view when it is still on disk; else a copy of the studio library original with the
    same sha256; else the recorded path unchanged (the caller's own is_file check then drops it, as before)."""
    if path.is_file() or not sha:
        return path
    found = _studio.resolve(path, sha)
    return found if found is not None else path


def _scoped_asset_library_path(episode: str) -> Path:
    scope = _series_scope.resolve_scope(episode)
    library = Path(scope["asset_library"])
    return library if library.is_file() else Path(scope["asset_library_seed"])


def _locked_identity_plate(character_id: str, *, episode: str) -> Path | None:
    """Return a LOCKED identity plate from this episode's series authority.

    Episode ids repeat across productions, so falling back to the historical
    ``runtime/asset_library.json`` here could bind a new E01 to another show's
    actor.  The cache is keyed by the resolved path to remain safe when one
    process builds more than one scope.
    """
    library_path = _scoped_asset_library_path(episode)
    scope = _series_scope.resolve_scope(episode)
    cache_key = str(library_path.resolve())
    if cache_key not in _ASSET_LIBRARY_CACHE:
        _ASSET_LIBRARY_CACHE[cache_key] = (
            json.loads(library_path.read_text(encoding="utf-8"))
            if library_path.is_file() else {})
    library = _ASSET_LIBRARY_CACHE[cache_key]
    if library and str(library.get("project_id") or "") != str(scope["series_id"]):
        raise RuntimeError(
            f"SCOPED_ASSET_LIBRARY_PROJECT_MISMATCH:{library_path}:"
            f"{library.get('project_id')}!={scope['series_id']}")
    row = (((library.get("assets") or {}).get("characters") or {}).get(character_id)) or {}
    from tools.original_identity_authority import original_reference
    original = original_reference(row)
    if original is not None:
        return Path(original["path"])
    if str(row.get("status") or "") != "LOCKED":
        return None
    identity_lock = (row.get("lock") or {}).get("identity_lock") or {}
    views = [Path(v) for v in identity_lock.get("canonical_view_paths") or []] if isinstance(identity_lock, dict) else []
    view_shas = (identity_lock.get("canonical_view_sha256") or {}) if isinstance(identity_lock, dict) else {}
    views = [_studio_view(v, view_shas.get(str(v))) for v in views]   # studio asset library (S6 video references)
    views = [v for v in views if v.is_file()]
    if not views:
        return locked_artifact_headshot(row)
    if not views:
        return None
    front = [v for v in views if "FRONT_NEUTRAL_HEADSHOT" in v.name]
    return (front or views)[0]


#: CAMERA_GRAMMAR_V1 H3 units: the character's registered multi-view reference sheet replaces the headshot as its
#: one H3 face-and-body reference (character_reference_sheet.py).  Set per build in build_editorial.
_REFERENCE_SHEET_POLICY: dict[str, Any] = {"active": False}


def unit_reference_states(specs: list[dict[str, Any]]) -> dict[str, str]:
    """cast[].reference_state per character over a unit's specs (first declaration wins)."""
    states: dict[str, str] = {}
    for spec in specs or []:
        for member in (spec or {}).get("cast") or []:
            cid, state = str(member.get("character_id") or ""), str(member.get("reference_state") or "").strip()
            if cid and state:
                states.setdefault(cid, state)
    return states


def _h3_reference_plate(character_id: str, *, episode: str, state: str | None = None) -> Path | None:
    """The plate H3 receives for a character: its reference sheet (declared state first) when the policy is
    on and a sheet is registered, otherwise the locked identity plate exactly as before."""
    if _REFERENCE_SHEET_POLICY.get("active"):
        import character_reference_sheet as _sheet
        _locked_identity_plate(character_id, episode=episode)  # loads + validates the scoped library
        library = _ASSET_LIBRARY_CACHE.get(str(_scoped_asset_library_path(episode).resolve())) or {}
        if not _has_original_authority(library, character_id):
            row = (((library.get("assets") or {}).get("characters") or {}).get(character_id)) or {}
            sheet = (_sheet.registered_sheet(row, state) if state else None) or _sheet.registered_sheet(row)
            if sheet is not None:
                return sheet
    return _locked_identity_plate(character_id, episode=episode)


def _has_original_authority(library: dict[str, Any], character_id: str) -> bool:
    row = (((library.get("assets") or {}).get("characters") or {}).get(character_id)) or {}
    from tools.original_identity_authority import original_reference
    return original_reference(row) is not None


def locked_artifact_headshot(row):
    """Read the current artifact schema without inventing legacy lock data."""
    if row.get("status") != "LOCKED" or (row.get("qa") or {}).get("status") != "PASS":
        return None
    authority = (row.get("qa") or {}).get("authority") or {}
    if authority.get("review_file"):
        review = Path(authority["review_file"])
        if not review.is_file() or sha256_file(review) != authority.get("review_file_sha256"):
            raise ValueError("IDENTITY_ARTIFACT_REVIEW_SHA_MISMATCH")
    heads = []
    for artifact in row.get("artifacts") or []:
        path = Path(str(artifact.get("path") or ""))
        if "FRONT_NEUTRAL_HEADSHOT" not in str(artifact.get("role") or "") and "FRONT_NEUTRAL_HEADSHOT" not in path.name:
            continue
        if not path.is_file() and artifact.get("sha256"):
            path = _studio_view(path, artifact.get("sha256"))   # studio asset library: same bytes, same sha256
        if not path.is_file() or sha256_file(path) != artifact.get("sha256"):
            raise ValueError(f"IDENTITY_ARTIFACT_SHA_MISMATCH:{path}")
        if path not in heads:
            heads.append(path)
    if len(heads) > 1:
        raise ValueError("IDENTITY_ARTIFACT_HEADSHOT_AMBIGUOUS")
    return heads[0] if heads else None


VIDEO_REFERENCE_MAX = 9   # submit_giggle_video_manifest_v2 refuses > 9 reference images


def entity_scoped_trajectory(entity_id, specs, shot_ids, name2char, name2prop):
    """Scope state text to shots containing the entity, never the whole unit.

    This is shot-scoped evidence, not proof that every verb in a multi-person
    shot belongs to this entity. Preserve that distinction for downstream QA.
    """
    relevant = []
    for sid, spec in zip(shot_ids, specs):
        ids = {str(c.get("character_id") or name2char.get(str(c.get("character")), ""))
               for c in spec.get("cast") or []}
        ids.update(str(p.get("prop_id") or name2prop.get(str(p.get("prop")), ""))
                   for p in spec.get("props") or [])
        if entity_id in ids:
            relevant.append((sid, spec.get("action") or {}))
    if not relevant:
        raise ValueError(f"ENTITY_TRAJECTORY_SOURCE_MISSING:{entity_id}")
    return {
        "entity_id": entity_id,
        "from": str(relevant[0][1].get("start_state") or ""),
        "to": str(relevant[-1][1].get("completion_state") or ""),
        "action": " → ".join(str(a.get("primary_action") or a.get("description") or a.get("action") or
                                a.get("start_state") or "") for _, a in relevant),
        "visible_consequence": str(relevant[-1][1].get("completion_state") or ""),
        "source_shot_ids": [sid for sid, _ in relevant],
        "state_scope": "ENTITY_PRESENT_SHOTS_ONLY",
        "action_subjects_by_shot": [
            {"shot_id": sid, "subject_id": a.get("subject_id"),
             "patient_id": a.get("patient_id")}
            for sid, a in relevant],
    }


# CAMERA_GRAMMAR_V1 contracts: the author's character_entities[].english_name is the one English name
# the whole prompt uses (cast roster, beats, identity references); filled in main(), empty otherwise.
_H3_ENGLISH_NAMES: dict[str, str] = {}


def h3_identity_label(character_id: str) -> str:
    """ASCII provider label for an H3 identity reference (H3 forbids CJK outside dialogue)."""
    authored = _H3_ENGLISH_NAMES.get(str(character_id), "")
    if authored and authored.isascii():
        return authored
    return re.sub(r"[^A-Za-z0-9]+", " ", str(character_id).replace("CHAR-", "", 1)).strip().title() or "Character"


def faceless_character_ids(editorial: dict[str, Any]) -> set[str]:
    """Characters that appear in shots but whose face is NOT_MEASURABLE (back, hands, feet) in every one."""
    seen: dict[str, bool] = {}
    for row in editorial.get("shots") or []:
        for member in ((row.get("prompt_spec") or {}).get("cast") or []):
            cid = str(member.get("character_id") or "")
            if not cid:
                continue
            faceless = str(member.get("face_visibility") or "").upper().endswith("NOT_MEASURABLE") or \
                str(member.get("face_visibility") or "").upper().endswith("FACE_OUT_OF_FRAME")
            seen[cid] = seen.get(cid, True) and faceless
    return {cid for cid, faceless in seen.items() if faceless}


def write_full_h3_compile_anchor(full_anchor_path: Path, full_plan_path: Path, editorial: dict[str, Any],
                                 *, episode: str) -> Path:
    """Rewrite ``<EP>_VIDEO_UNIT_ANCHOR_PLAN_H3_COMPILE_V1.json`` from the current FULL gated anchor plan
    and the current FULL grouping plan (same content rules as the wave copy)."""
    compile_anchor = json.loads(Path(full_anchor_path).read_text(encoding="utf-8"))
    full_plan = json.loads(Path(full_plan_path).read_text(encoding="utf-8"))
    compile_anchor["h3_identity_plates_missing"] = append_h3_identity_plates(
        compile_anchor, full_plan, editorial, episode=episode)
    compile_anchor["h3_prop_reference_cards_missing"] = append_h3_prop_plates(
        compile_anchor, full_plan, editorial, episode=episode)
    compile_anchor["h3_scene_location_references"] = append_h3_scene_location_references(
        compile_anchor, full_plan, editorial, episode=episode)
    compile_anchor["source_gated_anchor_plan_sha256"] = sha256_file(Path(full_anchor_path))
    compile_anchor["planned_reference_image_count"] = sum(
        int(u.get("planned_reference_image_count") or 0) for u in compile_anchor.get("units") or [])
    full_anchor_path = Path(full_anchor_path)
    return write_json(full_anchor_path.with_name(full_anchor_path.name.replace(
        "ANCHOR_PLAN", "ANCHOR_PLAN_H3_COMPILE")), compile_anchor)


def chunk_background_people(unit: dict[str, Any], shot_ids: list[str], specs: list[dict[str, Any]],
                            plate_order: list[str]) -> list[str]:
    """FACE_CAP_V1: the people of a SCENE_CHUNK unit beyond the 3-face cap (the anchor plan's h3_background_people,
    same ranking as append_h3_identity_plates); [] for any other unit or on error."""
    if not isinstance((unit or {}).get("scene_chunk"), dict):
        return []
    try:
        hc = _scene_chunk_module()
        shots = [{"shot_id": sid, "prompt_spec": spec} for sid, spec in zip(shot_ids, specs) if isinstance(spec, dict)]
        priority = hc.chunk_face_people(shots, cap=99)
        ranked = [c for c in priority if c in plate_order] + [c for c in plate_order if c not in priority]
        keep = set(ranked[:hc.chunk_face_cap(shots)])  # CREATURE_PLATE_V1
        return [c for c in plate_order if c not in keep]
    except Exception:  # noqa: BLE001 -- the unit keeps every plate
        return []


def _sheet_clothes_taken_off(specs: list[dict[str, Any]], character_id: str) -> bool:
    """WORN_CLOTHES_REFERENCE_V1: the person's wardrobe state in this unit replaces the clothes the sheet shows."""
    from tools.h3_provider_prompt_renderer import wardrobe_state_override  # noqa: PLC0415
    return bool(wardrobe_state_override({"ordered_prompt_specs": specs}, character_id))


def append_h3_identity_plates(anchor_plan: dict[str, Any], plan: dict[str, Any], editorial: dict[str, Any],
                              *, episode: str) -> list[str]:
    """MiniMax-H3 renders identity, speaker and voice bindings from the unit's own references, so the
    locked identity plate of every visible character (speakers first) joins the unit's anchors before
    the grouped compile, with an aligned ``reference_entity_bindings`` row.  SD2 units are untouched
    (their plates are added by finalize_video_tasks).  Returns characters without a locked plate."""
    shots = {str(row.get("shot_id")): row for row in editorial.get("shots") or []}
    shot_ids_by_unit = {str(u.get("unit_id")): list(u.get("editorial_shot_ids") or []) for u in plan.get("units") or []}
    # a V.O. narrator (VOICE_ONLY_NO_PLATE) has no plate and never appears in the video
    voice_over_ids = {str(cid) for cid in editorial.get("voice_over_character_ids") or []}
    # K075: a person whose face is never shown gets no face plate.  A plate tells H3 "lock this entity's
    # face", which invites the model to turn him to camera (nalu E14 巡山者乙, back/side only in every
    # shot).  Only a character marked NOT_MEASURABLE in EVERY shot of the episode is skipped; anyone whose
    # face is shown once (E14 巡山者甲 in S10-02) keeps the plate everywhere.
    never_face = faceless_character_ids(editorial)
    missing: list[str] = []
    _hc_mod = _scene_chunk_module()
    chunk_by_unit = {str(u.get("unit_id")): u.get("scene_chunk") for u in plan.get("units") or []
                     if isinstance(u.get("scene_chunk"), dict)}
    variants_missing: list[dict[str, Any]] = []
    for unit in anchor_plan.get("units") or []:
        speakers: list[str] = []
        visible: list[str] = []
        for sid in shot_ids_by_unit.get(str(unit.get("unit_id")), []):
            spec = (shots.get(sid) or {}).get("prompt_spec") or {}
            name_to_id = {str(m.get("character") or ""): str(m.get("character_id") or "")
                          for m in spec.get("cast") or []}
            speaker = str(spec.get("dialogue") or "").partition("：")[0].strip()
            if speaker and name_to_id.get(speaker) and name_to_id[speaker] not in speakers:
                speakers.append(name_to_id[speaker])
            for member in spec.get("cast") or []:
                cid = str(member.get("character_id") or "")
                if cid and str(member.get("face_visibility") or "") != "OFFSCREEN_VOICE_ONLY" and cid not in visible:
                    visible.append(cid)
        order = [cid for cid in speakers + [cid for cid in visible if cid not in speakers]
                 if cid not in voice_over_ids and cid not in never_face]
        if str(unit.get("unit_id")) in chunk_by_unit:  # FACE_CAP_V1: <= 3 faces per SCENE_CHUNK call
            priority = _hc_mod.chunk_face_people(
                [shots[sid] for sid in shot_ids_by_unit.get(str(unit.get("unit_id")), []) if sid in shots], cap=99)
            ranked = [c for c in priority if c in order] + [c for c in order if c not in priority]
            # CREATURE_PLATE_V1: a carded creature in the chunk takes one of the picture slots
            capped = ranked[:_hc_mod.chunk_face_cap(
                [shots[sid] for sid in shot_ids_by_unit.get(str(unit.get("unit_id")), []) if sid in shots])]
            if len(order) > len(capped):
                unit["h3_background_people"] = [c for c in order if c not in capped]
            order = [c for c in ranked if c in capped]
        states = unit_reference_states([(shots.get(sid) or {}).get("prompt_spec") or {}
                                        for sid in shot_ids_by_unit.get(str(unit.get("unit_id")), [])])
        # MOVEMENT_EXCHANGE_V1: a masked fighter's exchange unit takes the MASK_WORN sheet when the series has one; a
        # missing one is listed (the S3 sheet plan makes it once per series), the default sheet stays meanwhile
        if (chunk_by_unit.get(str(unit.get("unit_id"))) or {}).get("movement_exchange"):
            unit_masked = _hc_mod.masked_movement_characters(
                [shots[sid] for sid in shot_ids_by_unit.get(str(unit.get("unit_id")), []) if sid in shots])
            for cid in unit_masked:
                if cid in states:
                    continue
                if _has_mask_sheet(cid, episode=episode):
                    states[cid] = _hc_mod.MASK_WORN_STATE
                else:
                    variants_missing.append({"character_id": cid, "state": _hc_mod.MASK_WORN_STATE,
                                             "unit_id": str(unit.get("unit_id")), **unit_masked[cid]})
        paths = list(unit.get("reference_image_paths") or [])
        decision = unit.setdefault("anchor_count_decision", {})
        roles = list(decision.get("anchor_roles") or [])
        keys = list(unit.get("reference_image_task_keys") or [])
        entities: list[Any] = [None] * len(paths)
        unit_specs = [(shots.get(sid) or {}).get("prompt_spec") or {}
                      for sid in shot_ids_by_unit.get(str(unit.get("unit_id")), [])]
        for cid in order:
            plate = _h3_reference_plate(cid, episode=episode, state=states.get(cid))
            if plate is not None and paths and str(unit.get("unit_id")) not in chunk_by_unit \
                    and _sheet_clothes_taken_off(unit_specs, cid):
                headshot = _locked_identity_plate(cid, episode=episode)
                crops = Path(f"{_np.RUNTIME_ROOT}/preproduction") / episode / "face_hair_crops"
                plate = (_face_hair_crop.face_and_hair(headshot, crops) if headshot is not None else None) or plate
            if plate is None:
                missing.append(cid)
                continue
            if str(plate) in paths or len(paths) >= VIDEO_REFERENCE_MAX:
                continue
            paths.append(str(plate)); roles.append("CHARACTER_IDENTITY_REFERENCE")
            keys.append(f"IDENTITY_PLATE:{cid}")
            entities.append({"entity_id": cid, "provider_entity_label": h3_identity_label(cid)})
        unit["reference_image_paths"] = paths
        unit["reference_image_task_keys"] = keys
        unit["planned_reference_image_count"] = len(paths)
        decision["anchor_roles"] = roles
        decision["planned_reference_image_count"] = len(paths)
        unit["reference_entity_bindings"] = entities
    if variants_missing:
        seen = {(r.get("character_id"), r.get("state")) for r in anchor_plan.get("h3_identity_variants_required") or []}
        anchor_plan["h3_identity_variants_required"] = list(anchor_plan.get("h3_identity_variants_required") or []) + [
            r for r in variants_missing if (r["character_id"], r["state"]) not in seen
            and not seen.add((r["character_id"], r["state"]))]
    return sorted(set(missing))


def _has_mask_sheet(character_id: str, *, episode: str) -> bool:
    """The series library holds a registered MASK_WORN identity sheet for this character."""
    try:
        import character_reference_sheet as _sheet  # noqa: PLC0415
        _locked_identity_plate(character_id, episode=episode)  # loads + validates the scoped library
        library = _ASSET_LIBRARY_CACHE.get(str(_scoped_asset_library_path(episode).resolve())) or {}
        row = (((library.get("assets") or {}).get("characters") or {}).get(character_id)) or {}
        return _sheet.registered_sheet(row, _scene_chunk_module().MASK_WORN_STATE) is not None
    except Exception:  # noqa: BLE001 - no sheet: the default reference stays
        return False


#: H3 reference role of a prop card: provider_scope_projection classifies it PROP (geometry, material and
#: scale only, may_define_identity False) and the renderer prints it as a declared-role reference.
H3_PROP_PLATE_ROLE = "PROP_REFERENCE"


def h3_prop_label(prop_id: str) -> str:
    """ASCII provider label for an H3 prop reference (PROP-FUENTAO-SABRE -> "Fuentao Sabre")."""
    return (re.sub(r"[^A-Za-z0-9]+", " ", re.sub(r"^(PROP|OBJ|SET|CREATURE|ANIMAL)-", "", str(prop_id)))
            .strip().title() or "Prop")


#: machine id namespaces provider_scope_projection.binding_role_for classifies as PROP (never an identity)
_PROP_ENTITY_PREFIXES = ("PROP-", "OBJ-", "SET-", "CREATURE-", "ANIMAL-")


def _override_names_a_prop(extra: dict[str, Any]) -> bool:
    return str(extra.get("character_id") or "").strip().upper().startswith(_PROP_ENTITY_PREFIXES)


def override_reference_role(extra: dict[str, Any]) -> str:
    """reference_roles entry of one identity_reference_overrides.json row.  The declared role wins; the
    default follows the entity namespace, so a prop row is never labelled an identity plate."""
    return str(extra.get("role") or (H3_PROP_PLATE_ROLE if _override_names_a_prop(extra)
                                     else "CHARACTER_IDENTITY_REFERENCE"))


def override_reference_binding(extra: dict[str, Any], *, path: str, sha256: str,
                               english_names: bool) -> dict[str, Any]:
    """Entity binding of one identity_reference_overrides.json row.  The file was written for characters
    and every row was bound CHARACTER_REFERENCE; a row naming a prop (fleet device ...1342 E04-VU-011,
    PROP-TABLE, 2026-11-14: the prop's shot has no keyframe among the unit's references, so the locked
    prop card was added through this file) then failed shot_media_admission_gate with
    REFERENCE_ROLE_NAMESPACE_CONFLICT at every S6 precheck.  The binding role follows the id namespace."""
    entity_id = extra["character_id"]
    if _override_names_a_prop(extra):
        return {"entity_id": entity_id, "role": H3_PROP_PLATE_ROLE, "path": path,
                **({"provider_entity_label": h3_prop_label(entity_id)} if english_names else {}),
                "sha256": sha256, "source": "REFERENCE_OVERRIDE_LOCKED_PROP_CARD"}
    return {"entity_id": entity_id, "role": "CHARACTER_REFERENCE", "path": path,
            **({"provider_entity_label": h3_identity_label(entity_id)} if english_names else {}),
            "sha256": sha256, "source": "IDENTITY_REFERENCE_OVERRIDE_LOCKED_PLATE"}


def _locked_prop_plate(prop_id: str, *, episode: str) -> Path | None:
    """The LOCKED (qa PASS) card of a prop from this episode's scoped asset library, sha-verified; None
    when the prop has no such card.  Nothing is fabricated: an unverifiable artifact is a missing card."""
    library_path = _scoped_asset_library_path(episode)
    cache_key = str(library_path.resolve())
    if cache_key not in _ASSET_LIBRARY_CACHE:
        _ASSET_LIBRARY_CACHE[cache_key] = (
            json.loads(library_path.read_text(encoding="utf-8")) if library_path.is_file() else {})
    row = (((_ASSET_LIBRARY_CACHE[cache_key].get("assets") or {}).get("props") or {}).get(prop_id)) or {}
    if str(row.get("status") or "") != "LOCKED" or str((row.get("qa") or {}).get("status") or "") != "PASS":
        return None
    for artifact in row.get("artifacts") or []:
        if not isinstance(artifact, dict):
            continue
        path = Path(str(artifact.get("path") or ""))
        declared = str(artifact.get("sha256") or "")
        if path.is_file() and declared and sha256_file(path) == declared:
            return path
    return None


def _hero_prop_plate(prop_id: str, *, episode: str) -> Path | None:
    """HERO_PROP_PLATE_V1: the LOCKED card of a hero prop (its library row's specification carries ``hero_prop``),
    sha-verified; None for any other prop or when the card failed / was never made."""
    plate = _locked_prop_plate(prop_id, episode=episode)
    if plate is None:
        return None
    library = _ASSET_LIBRARY_CACHE.get(str(_scoped_asset_library_path(episode).resolve())) or {}
    row = ((library.get("assets") or {}).get("props") or {}).get(prop_id) or {}
    return plate if (row.get("specification") or {}).get(_hero.SPEC_FLAG) else None


def _hero_prop_ids(*, episode: str) -> list[str]:
    """Every hero prop id of this episode's scoped asset library (LOCKED or not)."""
    try:
        library_path = _scoped_asset_library_path(episode)
        cache_key = str(library_path.resolve())
        if cache_key not in _ASSET_LIBRARY_CACHE:
            _ASSET_LIBRARY_CACHE[cache_key] = (
                json.loads(library_path.read_text(encoding="utf-8")) if library_path.is_file() else {})
        props = (_ASSET_LIBRARY_CACHE[cache_key].get("assets") or {}).get("props") or {}
        return [pid for pid, row in props.items() if isinstance(row, dict)
                and (row.get("specification") or {}).get(_hero.SPEC_FLAG)]
    except Exception:  # noqa: BLE001 -- no library: no hero cards
        return []


def _locked_scene_plate(location_id: str, *, episode: str) -> Path | None:
    """The LOCKED (qa PASS) stage-3(a) location plate of ``location_id`` from this episode's scoped asset library,
    sha-verified (the plate the keyframes of that scene were drawn on); None when there is none."""
    library_path = _scoped_asset_library_path(episode)
    cache_key = str(library_path.resolve())
    if cache_key not in _ASSET_LIBRARY_CACHE:
        _ASSET_LIBRARY_CACHE[cache_key] = (
            json.loads(library_path.read_text(encoding="utf-8")) if library_path.is_file() else {})
    scenes = (_ASSET_LIBRARY_CACHE[cache_key].get("assets") or {}).get("scenes") or {}
    row = scenes.get(location_id) or next(
        (r for r in scenes.values() if isinstance(r, dict)
         and location_id in {str(r.get(k) or "") for k in ("location_id", "contract_asset_id", "entity_id")}), {})
    if isinstance(row, dict) and str(row.get("status") or "") == "LOCKED" \
            and str((row.get("qa") or {}).get("status") or "") == "PASS":
        for artifact in row.get("artifacts") or []:
            if not isinstance(artifact, dict) or _sll.is_topology_diagram(artifact):
                continue  # a scene row locked on its top-down topology diagram has no plate (H3 A/B 2026-12-08)
            path = Path(str(artifact.get("path") or ""))
            declared = str(artifact.get("sha256") or "")
            if path.is_file() and declared and sha256_file(path) == declared:
                return path
    # SCENE_LOCATION_STILL_V1 (device 1101 E24): no stage-3(a) plate -> the engine's S5 people-free location still
    try:
        import scene_location_still as _sls  # noqa: PLC0415
        return _sls.registered_still(location_id, episode=episode, runtime_root=_np.RUNTIME_ROOT)
    except Exception:  # noqa: BLE001 - a missing still keeps the scene-keyframe fallback
        return None


def append_h3_scene_location_references(anchor_plan: dict[str, Any], plan: dict[str, Any],
                                        editorial: dict[str, Any], *, episode: str) -> list[dict[str, Any]]:
    """SCENE_LOCATION_LOCK_V1 (JA-01 E08 2026-11-22: shot / reverse-shot of one conversation showed three different
    places).  EVERY unit (H3_LOCATION_FIRST, device 1101 E24 2026-11-23: a teahouse unit cut to the series' paddy field
    inside one clip; before, only a unit whose predecessor tail was rejected, #286) gets one "background / location
    only" reference after its identity and prop plates -- the scene's LOCKED location plate or the engine's S5
    location still, else the scene's own keyframe that shows nobody outside this unit's cast
    (scene_location_lock.location_reference_for_unit).  No entity binding (it identifies
    nobody), never over the provider's reference cap.  Only episodes whose editorial carries the
    ``scene_location_lock`` marker (built by this engine); returns the rows attached."""
    if "scene_location_lock" not in (editorial or {}):
        return []
    shot_ids_by_unit = {str(u.get("unit_id")): list(u.get("editorial_shot_ids") or []) for u in plan.get("units") or []}
    chunk_by_unit = {str(u.get("unit_id")): u["scene_chunk"] for u in plan.get("units") or []
                     if u.get("h3_unit_model") == "SCENE_CHUNK" and isinstance(u.get("scene_chunk"), dict)}
    # ACTION_COVERAGE_V1: a chain with a movement exchange is a fight scene -- all its units share the scene's room
    fight_chains = {str(c.get("chain_id") or "") for c in chunk_by_unit.values() if c.get("movement_exchange")}
    attached: list[dict[str, Any]] = []
    for unit in anchor_plan.get("units") or []:
        uid = str(unit.get("unit_id"))
        paths = list(unit.get("reference_image_paths") or [])
        if len(paths) >= VIDEO_REFERENCE_MAX:
            continue
        if uid in chunk_by_unit and _chunk_face_count(chunk_by_unit[uid], editorial) + 2 > \
                _scene_chunk_module().MAX_PICTURES:
            continue  # SCENE_CHUNK: a present person's face goes before the location plate (<= 5 pictures)
        ref = _sll.location_reference_for_unit(
            unit, shot_ids_by_unit.get(uid, []), editorial,
            scene_plate=lambda location: _locked_scene_plate(location, episode=episode),
            room_first=str((chunk_by_unit.get(uid) or {}).get("chain_id") or "") in fight_chains)
        if not ref:
            continue
        decision = unit.setdefault("anchor_count_decision", {})
        roles = list(decision.get("anchor_roles") or [])
        keys = list(unit.get("reference_image_task_keys") or [])
        entities: list[Any] = list(unit.get("reference_entity_bindings") or [])
        entities += [None] * (len(paths) - len(entities))
        paths.append(ref["path"]); roles.append(_sll.LOCATION_REFERENCE_ROLE)
        keys.append(f"SCENE_LOCATION:{ref['scene_id']}:{ref.get('source_shot_id') or ref['location_id']}")
        entities.append(None)
        unit["reference_image_paths"] = paths
        unit["reference_image_task_keys"] = keys
        unit["planned_reference_image_count"] = len(paths)
        decision["anchor_roles"] = roles
        decision["planned_reference_image_count"] = len(paths)
        unit["reference_entity_bindings"] = entities
        unit["scene_location_reference"] = ref
        attached.append({"unit_id": uid, **ref})
        chunk = chunk_by_unit.get(uid)
        if chunk:  # SCENE_CHUNK: the angle plates this chunk's shots look toward, within <= 5 pictures per call
            attached.extend(_attach_chunk_angle_plates(unit, chunk, editorial, ref, episode=episode))
    return attached


def _chunk_face_count(chunk: dict[str, Any], editorial: dict[str, Any]) -> int:
    """People of a chunk that get a face reference: everyone on screen or present in the room in any of its shots."""
    _hc = _scene_chunk_module()
    shots = {str(s.get("shot_id")): s for s in editorial.get("shots") or []}
    faces: list[str] = []
    for sid in chunk.get("shot_ids") or []:
        faces += [c for c in _hc.shot_people(shots.get(sid) or {}) if c not in faces]
    rows = [shots.get(sid) or {} for sid in chunk.get("shot_ids") or []]
    # FACE_CAP_V1: the rest are background, no face picture; CREATURE_PLATE_V1: a carded creature's card counts
    return min(len(faces), _hc.chunk_face_cap(rows)) + len(_hc.chunk_creatures(rows))


def _attach_chunk_angle_plates(unit: dict[str, Any], chunk: dict[str, Any], editorial: dict[str, Any],
                               ref: dict[str, Any], *, episode: str) -> list[dict[str, Any]]:
    _hc = _scene_chunk_module()
    try:
        import scene_location_still as _sls  # noqa: PLC0415
        plates = _sls.angle_plates(str(chunk.get("location_id") or ref.get("location_id") or ""), episode=episode,
                                   runtime_root=_np.RUNTIME_ROOT)
    except Exception:  # noqa: BLE001 - no angle plate: the chunk stays on the master plate
        return []
    room = _hc.MAX_PICTURES - 1 - _chunk_face_count(chunk, editorial) - 1  # start, faces, the master plate
    room -= len(unit.get("h3_hero_prop_cards") or [])  # HERO_PROP_PLATE_V1: a hero prop card took a free slot
    out = []
    paths = list(unit.get("reference_image_paths") or [])
    decision = unit.setdefault("anchor_count_decision", {})
    roles = list(decision.get("anchor_roles") or [])
    keys = list(unit.get("reference_image_task_keys") or [])
    entities: list[Any] = list(unit.get("reference_entity_bindings") or [])
    for angle in dict.fromkeys(a for a in chunk.get("angles") or [] if a != "MASTER"):
        plate = plates.get(angle)
        if room <= 0 or plate is None or str(plate) in paths:
            continue
        paths.append(str(plate)); roles.append(_hc.PLATE_ROLE); entities.append(None)
        keys.append(f"SCENE_ANGLE_PLATE:{chunk.get('location_id')}:{angle}")
        out.append({"unit_id": unit.get("unit_id"), "angle": angle, "path": str(plate)})
        room -= 1
    if out:
        unit["reference_image_paths"] = paths
        unit["reference_image_task_keys"] = keys
        unit["planned_reference_image_count"] = len(paths)
        decision["anchor_roles"] = roles
        decision["planned_reference_image_count"] = len(paths)
        unit["reference_entity_bindings"] = entities
    return out


def _creature_prop(prop: dict[str, Any]) -> bool:
    return str(prop.get("kind") or "").strip().upper() in {"CREATURE", "ANIMAL"} or \
        isinstance(prop.get("creature_card"), dict)


def append_h3_prop_plates(anchor_plan: dict[str, Any], plan: dict[str, Any], editorial: dict[str, Any],
                          *, episode: str) -> list[str]:
    """Roger 2026-11-07 (E15 fight redesign ①, seq=7 c6 "关键道具出参考卡…挂进视频参考列表"): a prop whose
    contract row carries ``video_reference_card`` joins its unit's H3 references as the LOCKED prop card,
    after the identity plates, with an aligned entity binding (binding_role PROP: geometry, material and
    scale only, never a face).  Opt-in per shot, so units the writer leaves unflagged keep their reference
    set and prompt sha.  Returns ``"<unit>:<prop>"`` for every flagged prop without a LOCKED card."""
    shots = {str(row.get("shot_id")): row for row in editorial.get("shots") or []}
    shot_ids_by_unit = {str(u.get("unit_id")): list(u.get("editorial_shot_ids") or []) for u in plan.get("units") or []}
    missing: list[str] = []
    for unit in anchor_plan.get("units") or []:
        unit_id = str(unit.get("unit_id"))
        wanted: list[str] = []
        for sid in shot_ids_by_unit.get(unit_id, []):
            spec = (shots.get(sid) or {}).get("prompt_spec") or {}
            for prop in spec.get("props") or []:
                prop_id = str(prop.get("prop_id") or "")
                # CREATURE_PLATE_V1 (Mac line L01 E02): a visible carded creature always gets its card (H3 invented
                # a new monster per unit without it); other props stay opt-in
                if prop_id and (prop.get("video_reference_card") or _creature_prop(prop)) and prop_id not in wanted:
                    wanted.append(prop_id)
        if not wanted:
            continue
        _bind_prop_plates(unit, wanted, missing, episode=episode)
    try:
        _append_hero_prop_plates(anchor_plan, plan, editorial, episode=episode)
    except Exception:  # noqa: BLE001 -- HERO_PROP_PLATE_V1 never stops the compile: the units keep their references
        pass
    return missing


def _append_hero_prop_plates(anchor_plan: dict[str, Any], plan: dict[str, Any], editorial: dict[str, Any],
                             *, episode: str) -> None:
    """HERO_PROP_PLATE_V1 (Mac line L02 E03, 2026-12-09: the heroine's fan changed design four times in one sword
    fight): a SCENE_CHUNK unit gets the LOCKED card of the hero props its shots hold / wear (the prop the faces of the
    chunk hold first) ONLY in the picture slots left free under the <= 5 cap after the start frame, the faces, a
    creature and the room plate -- those keep priority.  A prop without a LOCKED card is simply not attached."""
    hero_ids = _hero_prop_ids(episode=episode)
    if not hero_ids:
        return
    _hc = _scene_chunk_module()
    shots = {str(row.get("shot_id")): row for row in editorial.get("shots") or []}
    chunk_by_unit = {str(u.get("unit_id")): u["scene_chunk"] for u in plan.get("units") or []
                     if u.get("h3_unit_model") == "SCENE_CHUNK" and isinstance(u.get("scene_chunk"), dict)}
    for unit in anchor_plan.get("units") or []:
        chunk = chunk_by_unit.get(str(unit.get("unit_id")))
        if not chunk:
            continue
        try:
            rows = [shots.get(str(sid)) or {} for sid in chunk.get("shot_ids") or []]
            faces = _hc.chunk_face_people(rows, cap=_hc.chunk_face_cap(rows))
            if chunk.get("movement_exchange"):  # the exchange's actor (then receiver) first
                faces = list(dict.fromkeys([c for c in _hc.exchange_pair(rows) if c in faces] + faces))
            # start + faces (+ creature) + the room plate stay first
            free = _hc.MAX_PICTURES - 1 - _chunk_face_count(chunk, editorial) - 1
            creatures = set(_hc.chunk_creatures(rows))  # already counted with the faces
            free -= len([p for p in unit.get("h3_prop_reference_cards") or [] if p not in creatures])
            if free <= 0:
                continue
            ranked = _hero.chunk_hero_props(rows, hero_ids, faces)
        except Exception:  # noqa: BLE001 -- the unit keeps its references
            continue
        wanted = [pid for pid in ranked if _hero_prop_plate(pid, episode=episode) is not None][:free]
        if wanted:
            bound = _bind_prop_plates(unit, wanted, [], episode=episode)
            if bound:
                unit["h3_hero_prop_cards"] = bound


def _bind_prop_plates(unit: dict[str, Any], wanted: list[str], missing: list[str], *, episode: str) -> list[str]:
    """Append the LOCKED card of each prop in ``wanted`` to the unit's references (entity-bound, role PROP)."""
    unit_id = str(unit.get("unit_id"))
    paths = list(unit.get("reference_image_paths") or [])
    decision = unit.setdefault("anchor_count_decision", {})
    roles = list(decision.get("anchor_roles") or [])
    keys = list(unit.get("reference_image_task_keys") or [])
    entities: list[Any] = list(unit.get("reference_entity_bindings") or [])
    entities += [None] * (len(paths) - len(entities))
    bound: list[str] = []
    for prop_id in wanted:
        plate = _locked_prop_plate(prop_id, episode=episode)
        if plate is None:
            missing.append(f"{unit_id}:{prop_id}")
            continue
        if str(plate) in paths:
            continue
        if len(paths) >= VIDEO_REFERENCE_MAX:
            unit.setdefault("prop_reference_dropped_over_cap", []).append(prop_id)
            continue
        paths.append(str(plate)); roles.append(H3_PROP_PLATE_ROLE)
        keys.append(f"PROP_PLATE:{prop_id}")
        entities.append({"entity_id": prop_id, "provider_entity_label": h3_prop_label(prop_id)})
        bound.append(prop_id)
    unit["reference_image_paths"] = paths
    unit["reference_image_task_keys"] = keys
    unit["planned_reference_image_count"] = len(paths)
    decision["anchor_roles"] = roles
    decision["planned_reference_image_count"] = len(paths)
    unit["reference_entity_bindings"] = entities
    if bound:
        unit["h3_prop_reference_cards"] = list(dict.fromkeys(
            [*(unit.get("h3_prop_reference_cards") or []), *bound]))
    return bound


def identity_plate_reference_rows(character_ids: list[str], plate_lookup, *, existing_paths: list[str],
                                  cap: int = VIDEO_REFERENCE_MAX) -> tuple[list[dict[str, Any]], list[str], list[str]]:
    """Roger 2026-09-18 (identity chain ③): one front-neutral-headshot plate per visible character,
    appended after the semantic (keyframe / tail) references, in cast order, never duplicated,
    capped so the unit stays within the provider's reference limit.  Returns (rows, dropped_over_cap,
    missing_locked_plate)."""
    rows: list[dict[str, Any]] = []
    dropped: list[str] = []
    missing: list[str] = []
    seen = {str(p) for p in existing_paths}
    for cid in character_ids:
        plate = plate_lookup(cid)
        if plate is None:
            missing.append(cid)
            continue
        if str(plate) in seen:
            continue
        if len(seen) >= cap:
            dropped.append(cid)
            continue
        rows.append({"character_id": cid, "path": str(plate), "sha256": sha256_file(Path(plate)),
                     "view": ("FRONT_NEUTRAL_HEADSHOT" if "FRONT_NEUTRAL_HEADSHOT" in Path(plate).name
                              else "MULTIVIEW_REFERENCE_SHEET" if "__MULTIVIEW_REFERENCE_SHEET" in Path(plate).name
                              else "IDENTITY_REFERENCE_VIEW_UNSPECIFIED"),
                     "role": "CHARACTER_IDENTITY_REFERENCE"})
        seen.add(str(plate))
    return rows, dropped, missing


def project_provider_slots(plan: dict[str, Any]) -> dict[str, Any]:
    """Integer provider slot per unit (ceil of the editorial sum) + declared content/tail handle."""
    for unit in plan.get("units") or []:
        content = float(unit["duration_seconds"])
        slot = int(math.ceil(content - 1e-9))
        if unit.get("duration_exception_reason") == "PROVIDER_MINIMUM_PADDED":  # CAMERA_GRAMMAR_V1 short shot
            # a director short reaction / insert unit carries its own (2 s) provider minimum; others the plan floor
            minimum = unit.get("provider_minimum_seconds") or (plan.get("duration_policy_seconds") or {}).get("minimum")
            slot = max(slot, int(math.ceil(float(minimum or 3))))
        unit["authorized_content_seconds"] = round(content, 3)
        unit["authorized_tail_handle_seconds"] = round(max(0.25, slot - content), 3)
        unit["provider_slot_projection"] = ("CEIL_TO_INTEGER_PROVIDER_SECONDS" if slot != content
                                            else "INTEGER_ALREADY")
        unit["duration_seconds"] = slot
    plan["editorial_runtime_seconds"] = plan.get("runtime_seconds")
    plan["runtime_seconds"] = round(sum(float(u["duration_seconds"]) for u in plan.get("units") or []), 6)
    return plan


def render_h3_final_prompts(transaction: dict[str, Any], *, out_dir: Path, root: Path, episode: str,
                            final_index_path: Path) -> dict[str, Any]:
    """MiniMax-H3: render each finalized task's provider prompt with the paid boundary's own compiler input
    (submit_giggle_video_manifest_v2.provider_prompt_unit), after the identity plates, reference sequence
    and voice URLs are attached, so the boundary's exact-text check passes.  The English contract is bound
    to that same input (tools/h3_english_contract_io); missing/stale translations are written to
    ``<EP>_H3_ENGLISH_CONTRACTS.REQUEST.json`` and the stage reports H3_ENGLISH_CONTRACT_REQUIRED."""
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    from tools.h3_english_contract_io import apply_answers, bind_or_request  # noqa: F401
    from tools.submit_giggle_video_manifest_v2 import provider_prompt_unit
    from tools.video_prompt_compiler import compile_model_prompt
    answers_path = out_dir / f"{episode}_H3_ENGLISH_CONTRACTS.json"
    try:
        answers = json.loads(answers_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        answers = {}
    index = json.loads(final_index_path.read_text(encoding="utf-8")) if final_index_path.is_file() else {"rows": []}
    index_rows = {row.get("unit_id"): row for row in index.get("rows") or []}
    pending, rendered, failed = [], [], []
    for task in transaction.get("tasks") or []:
        if str(task.get("model") or "") != "MiniMax-H3" or not task.get("prompt_file"):
            continue
        uid = str(task.get("unit_id") or task.get("task_key"))
        try:
            unit = provider_prompt_unit(task)
            row = apply_answers(unit, answers)
            if row:
                pending.append(row)
                continue
            task["h3_provider_english_contract"] = unit["h3_provider_english_contract"]
            if os.environ.get("QINGSHAN_KNOWLEDGE_RUN_LOCK"):
                # Collective learning (opt-in): amend the bound English contract the paid boundary
                # re-renders from, so the written prompt and the boundary's expectation stay equal.
                from tools.collective_learning import runtime_wiring
                runtime_wiring.apply_to_h3_task(
                    task, lambda t: compile_model_prompt(provider_prompt_unit(t)),
                    capability_unit=provider_prompt_unit(task))
            text = compile_model_prompt(provider_prompt_unit(task))
        except Exception as exc:  # noqa: BLE001 - reported as a blocker, never a silent PASS
            failed.append(f"{uid}:{type(exc).__name__}:{str(exc)[:300]}")
            continue
        prompt_path = Path(task["prompt_file"])
        prompt_path = prompt_path if prompt_path.is_absolute() else root / prompt_path
        prompt_path.write_text(text, encoding="utf-8")
        task["prompt_sha256"] = sha256_file(prompt_path)
        task["h3_final_prompt_render"] = "PROVIDER_PROMPT_UNIT_AFTER_FINALIZE"
        # finalize_video_tasks attached the reviewed incremental-finalization receipt against the 4.4 prompt
        # sha; this render changed the sha, so re-attach by the SAME exact rule against the final one (and
        # drop a receipt that no longer binds).  Without this S6 asked for the same review forever (E02).
        task.pop("prompt_batch_finalization", None)
        receipt_path = finalization_receipt_for(out_dir, uid, task["prompt_sha256"])
        if receipt_path is not None:
            task["prompt_batch_finalization"] = {"path": portable(receipt_path, root),
                                                 "sha256": sha256_file(receipt_path)}
        if uid in index_rows:
            index_rows[uid]["sha256"] = task["prompt_sha256"]
            index_rows[uid]["runes"] = len(text)
            index_rows[uid]["h3_final_prompt_render"] = "PROVIDER_PROMPT_UNIT_AFTER_FINALIZE"
        rendered.append(uid)
    if index_rows:
        final_index_path.write_text(json.dumps(index, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    request_path = answers_path.with_name(answers_path.stem + ".REQUEST.json")
    if pending:
        from tools.h3_english_contract_io import ANSWERS_SCHEMA, BEAT_TEXT_RULE, REQUEST_SCHEMA
        existing = json.loads(request_path.read_text(encoding="utf-8")) if request_path.is_file() else {}
        keep = [r for r in existing.get("units") or [] if r.get("answer_key") not in {p["answer_key"] for p in pending}]
        request_path.write_text(json.dumps({
            "schema": REQUEST_SCHEMA, "answers_file": str(answers_path), "answers_schema": ANSWERS_SCHEMA,
            "instructions": existing.get("instructions") or (
                "Fill `english` for every unit (same shape, non-empty, no Chinese), store it in the answers file "
                "under its answer_key with execution_semantics_sha256 copied, keep existing entries, re-run. "
                + BEAT_TEXT_RULE),
            "units": keep + pending}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    status = "PASS" if not pending and not failed else "BLOCKED"
    blocking = []
    if pending:
        blocking.append(f"H3_ENGLISH_CONTRACT_REQUIRED:{len(pending)}_units:{request_path}")
    blocking.extend(f"H3_FINAL_PROMPT_RENDER_FAILED:{row}" for row in failed)
    return {"status": status, "rendered": rendered, "pending": [p["answer_key"] for p in pending],
            "blocking_check": ";".join(blocking) or None}


def offscreen_only_speaker_ids(specs: list[dict[str, Any]], name2char: dict[str, str] | None = None) -> list[str]:
    """Cast members a unit only ever hears: OFFSCREEN_VOICE_ONLY in a shot and shown in none.

    finalize_video_tasks keeps such a speaker in both blocking ledgers (the action contract needs every
    declared entity there) but leaves her out of canonical_characters, the keyframe bindings and the
    identity plates, and shot_media_admission_gate reads the blocking ledgers too -- so the unit stopped
    at video preflight with MISSING_ANCHOR_FOR_CANONICAL_ENTITY for a person who is never in frame
    (field E11-VU-005, device 1101, 2026-11-15: an object insert with an offscreen line).  She is
    declared exempt from identity authority, the gate's existing field, like a never-face character."""
    name2char = name2char or {}

    def cid(member: dict[str, Any]) -> str:
        return str(member.get("character_id") or name2char.get(str(member.get("character")), "") or "")

    def offscreen(member: dict[str, Any]) -> bool:
        return str(member.get("face_visibility") or "") == "OFFSCREEN_VOICE_ONLY"

    rows = [member for spec in specs or [] for member in (spec.get("cast") or []) if isinstance(member, dict)]
    shown = {cid(member) for member in rows if not offscreen(member)}
    return sorted({cid(member) for member in rows if offscreen(member)} - shown - {""})


def semantic_refs_by_shot(refs: list[dict[str, Any]], shot_ids: list[str]) -> dict[str, dict[str, Any]]:
    """The semantic reference image of each shot: its own keyframe, and for a hard-continuation unit
    the previous unit's real final frame stands in for the first shot, whose keyframe S5 deferred to
    that tail.  Fleet device …1101 E04 VU-012/020/023 (2026-11-11): only "<shot>-keyframe" names were
    matched, so the tail bound nothing and the submitter precheck raised
    MISSING_ANCHOR_FOR_CANONICAL_ENTITY for the opening shot's character and props."""
    ref_by_shot: dict[str, dict[str, Any]] = {}
    for r in refs:
        m = re.match(r"(E\d+-S\d+-\d+)-keyframe", Path(str(r["path"])).name)
        if m:
            ref_by_shot.setdefault(m.group(1), r)
    if shot_ids and shot_ids[0] not in ref_by_shot:
        tail = next((r for r in refs if str(r.get("role") or "") == "PREVIOUS_UNIT_REAL_FINAL_FRAME"), None)
        if tail is not None:
            ref_by_shot[shot_ids[0]] = tail
    return ref_by_shot


def finalize_video_tasks(transaction: dict[str, Any], compiled_units: dict[str, dict[str, Any]],
                         final_rows: dict[str, dict[str, Any]], *, rendered: dict[str, Any],
                         contract: dict[str, Any], out_dir: Path, prefix: str, root: Path,
                         episode: str, ready_units: list[str] | None,
                         source_grouped_path: Path | None = None,
                         action_role_evidence_dir: Path | None = None,
                         global_grouping_plan_path: Path | None = None,
                         context_units_path: Path | None = None) -> None:
    """Turn every stage-4.4-compiled unit into the task shape the engine's own
    compile_grouped_seedance_transaction_manifest.py produces and its submitter validates
    (validate_task / validate_grouped_creative_task / action contract / tempo gate /
    layout gate / input-completeness precheck).  Evidence is embedded, never invented:
    the Q1 admission result of the start keyframe (reports/qa/q1/<unit>/admission_result.json)
    and, when present and still matching the keyframe, the reviewer's action-role
    verification (reports/action_role_evidence/<unit>_action_role_verification.json)."""
    sys.path.insert(0, str(root))
    from tools.shot_media_admission_gate import compute_input_template_id  # engine, read-only
    name2char = {e["canonical_name"]: e["character_id"] for e in contract.get("character_entities") or []}
    name2prop = {e["name"]: e["entity_id"] for e in contract.get("non_character_entities") or []}
    admission_dir = out_dir / "video_admission"
    admission_dir.mkdir(parents=True, exist_ok=True)
    q1_dir = out_dir / "reports" / "qa" / "q1"
    action_role_dir = (action_role_evidence_dir if action_role_evidence_dir is not None
                       else root / "reports" / "action_role_evidence")
    redo_findings = q2_redo_prompt_findings(out_dir, episode, contract)
    redo_revisions = q2_redo_prompt_revisions(out_dir, episode)
    burn_retries = s6_burn_retry_indices(out_dir, episode)
    sheet_retries = s6_sheet_retry_units(out_dir, episode)
    wobble_retries = s6_wobble_retry_units(out_dir, episode)
    final_fixes = final_fix_redo_fields(out_dir, episode)
    # K075 is an episode-wide judgement (a face shown once keeps the plate everywhere), so it reads the
    # full editorial manifest, never the wave subset.
    editorial_path = out_dir / f"{prefix}EDITORIAL_SEEDANCE_MANIFEST_V1.json"
    episode_never_face = (faceless_character_ids(json.loads(editorial_path.read_text(encoding="utf-8")))
                          if editorial_path.is_file() else set())
    for task in transaction["tasks"]:
        uid = task["unit_id"]
        row = final_rows.get(uid)
        cu = compiled_units.get(uid)
        if not row or not cu:
            continue
        task["prompt_sha256"] = row["sha256"]
        task["prompt_status"] = "COMPILED_STRICT_4_4"
        # re-attach a reviewed incremental-finalization receipt (prompt_batch_finalize.py) when
        # it binds exactly this final prompt; the manifest is rebuilt on every wave re-entry
        receipt_path = finalization_receipt_for(out_dir, uid, row["sha256"])
        if receipt_path is not None:
            task["prompt_batch_finalization"] = {"path": portable(receipt_path, root),
                                                 "sha256": sha256_file(receipt_path)}
        # ---- the compiled unit IS the creative contract: spread it (engine: task = {**original, ...})
        space_map_bindings = copy.deepcopy(task.get("reference_bindings") or [])
        keyframe_overlays = copy.deepcopy(task.get("trajectory_overlays") or [])
        for key, value in cu.items():
            if key in {"unit_id", "reference_images", "submission_status", "remote_task_id", "paid_attempt",
                       "duration_seconds"}:  # the task keeps its provider INTEGER duration
                continue
            task[key] = copy.deepcopy(value)
        refs = list(cu.get("reference_images") or [])
        specs = cu.get("ordered_prompt_specs") or []
        shot_ids = list(cu.get("editorial_shot_ids") or task.get("editorial_shot_ids") or [])
        # ---- storyboard contract (unified engine 2026-09-18, action_video_prompt_compiler
        # .validate_action_contract): a semantic_video_unit task is validated per shot — every
        # ordered_prompt_spec must carry its shot_id and the shot-local space.blocking /
        # space.action_end_blocking, and each entity the spec casts (cast[].character_id,
        # props[].prop_id) must appear in BOTH blocks.  The rows come from the stage-4.1 rendered
        # keyframe tasks (the same subspace blocking the keyframe was generated from), never invented.
        by_shot_map = {str(r.get("unit_id")): r for r in (rendered.get("tasks") or [])}
        for index_, spec in enumerate(specs):
            sid = spec.get("shot_id") or (shot_ids[index_] if index_ < len(shot_ids) else None)
            if not sid:
                continue
            spec["shot_id"] = sid
            shot_map = by_shot_map.get(str(sid)) or {}
            space = spec.setdefault("space", {})
            if shot_map.get("blocking"):
                space["blocking"] = copy.deepcopy(shot_map["blocking"])
            if shot_map.get("action_end_blocking"):
                space["action_end_blocking"] = copy.deepcopy(shot_map["action_end_blocking"])
            # Complete the shot-local storyboard ledger for off-screen voice
            # owners as well.  They remain OFFSCREEN in the provider prompt,
            # but the action contract still requires every declared entity in
            # both state blocks.
            for phase in ("blocking", "action_end_blocking"):
                block = space.setdefault(phase, {"characters": [], "props": []})
                block.setdefault("characters", []); block.setdefault("props", [])
            local_cast = [m for m in spec.get("cast") or [] if m.get("character_id")]
            for member in local_cast:
                eid = str(member["character_id"])
                anchor = offscreen_voice_anchor(space["blocking"], shot_map)
                for phase in ("blocking", "action_end_blocking"):
                    if any(str(r.get("character_id")) == eid for r in space[phase]["characters"]):
                        continue
                    row = {"character_id": eid,
                           "screen_slot": str(member.get("screen_slot") or "OFFSCREEN"),
                           "depth_plane": str(member.get("depth_plane") or "DEFINED_BY_EDITORIAL_BEAT"),
                           "entity_presence": str(member.get("entity_presence") or "VISIBLE_AND_IDENTITY_LOCKED"),
                           "map_presence": "OFFSCREEN_VOICE_ONLY"}
                    if anchor:
                        row.update({k: copy.deepcopy(anchor[k]) for k in ("zone_id", "position", "facing")})
                    space[phase]["characters"].append(row)
        task["ordered_prompt_specs"] = copy.deepcopy(specs)  # the task's copy was taken before enrichment
        # ---- duration authority (engine video_execution_plan_compiler: underfill = provider slot -
        # authorized_content - tail_handle must be <= 0.05 s).  seq=29 units are half-second sums of
        # line-derived shot lengths; the provider slot is the integer ceiling, and the difference is the
        # editorial trim handle (cut at the authorised content, never a hold).  Declared, not defaulted.
        _content = float(task.get("authorized_content_seconds") or task.get("source_duration_seconds")
                         or cu.get("duration_seconds") or task["duration_seconds"])
        _slot = int(task["duration_seconds"])
        task["authorized_content_seconds"] = round(_content, 3)
        task["authorized_tail_handle_seconds"] = round(max(0.25, _slot - _content), 3)
        task["reference_images"] = [str(r["path"]) for r in refs]
        task["reference_sha256"] = [str(r["sha256"]) for r in refs]
        task["reference_roles"] = [str(r.get("role") or "SEMANTIC_REFERENCE") for r in refs]
        # ---- canonical entities (engine: cast minus OFFSCREEN_VOICE_ONLY, all props)
        chars = sorted({str(c.get("character_id") or name2char.get(str(c.get("character")), ""))
                        for spec in specs for c in spec.get("cast") or []
                        if str(c.get("face_visibility") or "") != "OFFSCREEN_VOICE_ONLY"} - {""})
        # K075 (E10 VU-020, GUIDANCE_ONLY until now): when several cast members each contribute an
        # identity plate, the plate of the character the unit puts in front of the camera goes
        # first.  This list is alphabetical by character_id, so E11-VU-015 shipped
        # [CHAR-QINMING, CHAR-XUYUEPING] while 许岳平 was the primary actor, speaker and anchor of
        # the unit — and the model handed 陆泽's/秦铭's plate face to the speaking man.  Only the
        # plate order changes here; ``chars`` itself keeps its order for canonical_characters,
        # unbound_canonical_entities and the trajectory walk.
        def _speaker_first(character_ids: list[str]) -> list[str]:
            def key(cid: str) -> tuple[int, int]:
                for index, spec in enumerate(specs):
                    role = spec.get("role_semantic_disambiguation") or {}
                    if str(role.get("dialogue_speaker_id") or "") == cid and str(role.get("dialogue_speaker") or ""):
                        return (0, index)
                for index, spec in enumerate(specs):
                    role = spec.get("role_semantic_disambiguation") or {}
                    actor_id = str(role.get("primary_actor_id") or "")
                    actor_name = str(role.get("primary_actor") or "")
                    if actor_id == cid or (actor_name and name2char.get(actor_name) == cid):
                        return (1, index)
                return (2, character_ids.index(cid))
            return sorted(character_ids, key=key)
        plate_order = _speaker_first(list(chars))
        # K075: append_h3_identity_plates already leaves out the plate of a character whose face is
        # never shown in the episode, but the seq=7 C4 pass below re-added it, so H3 got
        # "lock this entity's face" for a man filmed only from behind (nalu E14 VU-023 巡山者乙,
        # 2026-11-04).  Such a character stays in the cast and blocking; it is declared exempt
        # from identity authority (the admission gate's existing field) instead of bound to a face.
        never_face_ids = sorted(cid for cid in plate_order if cid in episode_never_face)
        plate_order = [cid for cid in plate_order if cid not in episode_never_face]
        if never_face_ids:
            task["identity_authority_exempt_character_ids"] = never_face_ids
        # an offscreen-only speaker is in the blocking ledgers but never in frame: no face to anchor
        offscreen_speaker_ids = offscreen_only_speaker_ids(specs, name2char)
        if offscreen_speaker_ids:
            task["identity_authority_exempt_character_ids"] = sorted(set(never_face_ids) | set(offscreen_speaker_ids))
        # FACE_CAP_V1 (Mac line L03 E02 VU-001): a SCENE_CHUNK call names at most 3 faces; the anchor plan leaves the
        # rest as background (no face picture), but this seq=7 C4 pass re-added their headshots -- 8 pictures, six
        # named faces, and the 1200-character exchange prompt lost its gun throw to make room.  The same ranking
        # (h3_scene_chunk.chunk_face_people) keeps the faces; the background people are exempt from identity authority.
        background_ids = chunk_background_people(cu, shot_ids, specs, plate_order)
        if background_ids:
            plate_order = [cid for cid in plate_order if cid not in background_ids]
            task["h3_background_people"] = background_ids
            task["identity_authority_exempt_character_ids"] = sorted(
                set(task.get("identity_authority_exempt_character_ids") or []) | set(background_ids))
        unit_states = unit_reference_states(specs)
        props = sorted({str(p.get("prop_id") or name2prop.get(str(p.get("prop")), ""))
                        for spec in specs for p in spec.get("props") or []} - {""})
        empty_unit = not chars and not props
        if empty_unit:
            props = [f"SPACE-{cu.get('scene_id')}"]
        # ---- semantic reference bindings: entity -> the keyframe of the shot it appears in
        ref_by_shot = semantic_refs_by_shot(refs, shot_ids)
        bindings, bound = [], set()
        # 2026-10-16 (miniPC 400926 《雨伞缘》 E01 S6): a two-shot keyframe was bound as the
        # CHARACTER_REFERENCE of every face in it, and shot_media_admission_gate rejects one image as
        # the identity of two characters (REFERENCE_IDENTITY_PLATE_SHARED_BY), so no multi-character
        # unit could submit.  A keyframe now identifies one character (speaker first); the others get
        # their locked identity plate below.
        identity_ref_paths: set[str] = set()
        for shot_id, spec in zip(shot_ids, specs):
            ref = ref_by_shot.get(shot_id)
            if not ref:
                continue
            visible = []
            for c in spec.get("cast") or []:
                if str(c.get("face_visibility") or "") == "OFFSCREEN_VOICE_ONLY":
                    continue
                eid = str(c.get("character_id") or name2char.get(str(c.get("character")), ""))
                if eid and eid not in visible:
                    visible.append(eid)
            visible.sort(key=lambda cid: plate_order.index(cid) if cid in plate_order else len(plate_order))
            for eid in visible:
                if eid in bound or str(ref["path"]) in identity_ref_paths:
                    continue
                bindings.append({"entity_id": eid, "role": "CHARACTER_REFERENCE", "path": str(ref["path"]),
                                 "sha256": str(ref["sha256"]), "source_shot_id": shot_id}); bound.add(eid)
                identity_ref_paths.add(str(ref["path"]))
            for p in spec.get("props") or []:
                eid = str(p.get("prop_id") or name2prop.get(str(p.get("prop")), ""))
                if eid and eid not in bound:
                    bindings.append({"entity_id": eid, "role": "PROP_REFERENCE", "path": str(ref["path"]),
                                     "sha256": str(ref["sha256"]), "source_shot_id": shot_id}); bound.add(eid)
        if empty_unit and refs:
            bindings.append({"entity_id": props[0], "role": "OBJECT_REFERENCE", "path": str(refs[0]["path"]),
                             "sha256": str(refs[0]["sha256"]), "source_shot_id": shot_ids[0] if shot_ids else None,
                             "note": "empty establishing unit: the scene environment is the acting entity"})
            bound.add(props[0])
        # identity reference overrides (nalu_runtime/preproduction/<EP>/identity_reference_overrides.json):
        # a character who enters mid-unit with no face among the unit's anchors gets the locked
        # identity plate as an extra SD2 subject reference (Q2 wrong-person reroll, 2026-09-13)
        override_path = Path(f"{_np.RUNTIME_ROOT}/preproduction") / episode / "identity_reference_overrides.json"
        overrides = (json.loads(override_path.read_text(encoding="utf-8")).get("units") or {}) if override_path.is_file() else {}
        for extra in overrides.get(uid) or []:
            extra_path = Path(str(extra["path"]))
            if not extra_path.is_file():
                continue
            extra_sha = sha256_file(extra_path)
            if str(extra_path) not in task["reference_images"]:
                task["reference_images"].append(str(extra_path))
                task["reference_sha256"].append(extra_sha)
                task["reference_roles"].append(override_reference_role(extra))
            if extra["character_id"] not in bound:
                bindings.append(override_reference_binding(
                    extra, path=str(extra_path), sha256=extra_sha, english_names=bool(_H3_ENGLISH_NAMES)))
                bound.add(extra["character_id"])
            task.setdefault("identity_reference_overrides", []).append({**extra, "sha256": extra_sha})
        # seq=7 condition 4 (Roger 2026-09-13, E02+) as RE-STATED by Roger 2026-09-18 (identity chain ③):
        # every character whose face is visible in the unit gets the LOCKED front-neutral-headshot
        # plate as a subject reference IN ADDITION to the keyframe / tail semantic references —
        # unconditionally.  The old guard skipped the plate whenever the character already had a
        # keyframe semantic binding, which is every character in every unit; E05 therefore shipped
        # each unit with a single 720p keyframe (face ~80 px) and no identity plate at all.
        # WORN_CLOTHES_REFERENCE_V1: the crop the unit already carries is that person's plate; never the sheet again
        close_crops = {str(r.get("entity_id")): Path(str(r["path"])) for r in refs
                       if r.get("entity_id") and _face_hair_crop.FACE_MARK in Path(str(r.get("path") or "")).name}
        if not _policy_profile.uses_legacy_first_episode_exception(episode):
            plate_rows, plate_dropped, plate_missing = identity_plate_reference_rows(
                plate_order, lambda character_id: close_crops.get(character_id) or _h3_reference_plate(character_id, episode=episode, state=unit_states.get(character_id)),
                existing_paths=task["reference_images"])
            for row in plate_rows:
                task["reference_images"].append(row["path"])
                task["reference_sha256"].append(row["sha256"])
                task["reference_roles"].append("CHARACTER_IDENTITY_REFERENCE")
                bindings.append({"entity_id": row["character_id"], "role": "CHARACTER_REFERENCE", "path": row["path"],
                                 "sha256": row["sha256"], "source": "IDENTITY_PLATE_AUTO_SEQ7_C4"})
                bound.add(row["character_id"])
                task.setdefault("identity_reference_auto", []).append(row)
            if plate_dropped:
                task["identity_reference_dropped_over_cap"] = plate_dropped
            if plate_missing:
                task["identity_reference_missing_locked_plate"] = plate_missing
            # 2026-10-21: identity_plate_reference_rows treats a plate already present in
            # reference_images as "seen" and returns no row for it, so the character never reached
            # ``bound`` and shot_media_admission_gate raised MISSING_ANCHOR_FOR_CANONICAL_ENTITY.
            # A plate that is already in the array still needs its binding row (binding only, the
            # image is not appended twice).
            # The anchor plan may already carry the plate as an entity-bound reference (a reference
            # sheet, not the locked headshot path), so bind the reference that names the character first.
            present_plates = {str(r.get("entity_id")): Path(str(r["path"])) for r in refs if r.get("entity_id")}
            for cid in plate_order:
                if cid in bound:
                    continue
                plate = present_plates.get(cid) or _locked_identity_plate(cid, episode=episode)
                if not plate or str(plate) not in task["reference_images"]:
                    continue
                bindings.append({"entity_id": cid, "role": "CHARACTER_REFERENCE", "path": str(plate),
                                 "sha256": sha256_file(Path(plate)),
                                 "source": "IDENTITY_PLATE_ALREADY_PRESENT_BINDING_ONLY"})
                bound.add(cid)
            if plate_dropped or plate_missing:
                raise ValueError(
                    f"IDENTITY_REFERENCE_BINDING_INCOMPLETE:{uid}:"
                    f"missing={','.join(plate_missing)}:over_cap={','.join(plate_dropped)}")
        else:
            # legacy E01 adds no plates for keyframe-bound faces; a face left unbound because its
            # keyframe already identifies another character still needs its own locked plate
            unbound_faces = [cid for cid in plate_order if cid not in bound]
            plate_rows, _dropped, _missing = identity_plate_reference_rows(
                unbound_faces, lambda character_id: close_crops.get(character_id) or _h3_reference_plate(character_id, episode=episode, state=unit_states.get(character_id)),
                existing_paths=task["reference_images"])
            for row in plate_rows:
                task["reference_images"].append(row["path"])
                task["reference_sha256"].append(row["sha256"])
                task["reference_roles"].append("CHARACTER_IDENTITY_REFERENCE")
                bindings.append({"entity_id": row["character_id"], "role": "CHARACTER_REFERENCE", "path": row["path"],
                                 "sha256": row["sha256"], "source": "IDENTITY_PLATE_FOR_SHARED_KEYFRAME"})
                bound.add(row["character_id"])
                task.setdefault("identity_reference_auto", []).append(row)
        task["unbound_canonical_entities"] = sorted(set(chars + props) - bound)
        task["reference_image_sequence"] = bindings
        task["reference_bindings"] = space_map_bindings + bindings
        task["space_map_reference_bindings"] = space_map_bindings
        task["canonical_characters"] = chars
        task["canonical_props"] = props
        # ---- action contract (tools/action_video_prompt_compiler.validate_action_contract)
        first_action = (specs[0].get("action") or {}) if specs else {}
        last_action = (specs[-1].get("action") or {}) if specs else {}
        kf_vectors = {str(r.get("entity_id")): r for r in keyframe_overlays}
        trajectories = []
        for eid in chars + props:
            if empty_unit:
                # An environment-only establishing shot has no character cast.
                t_row = {"entity_id": eid,
                         "from": str(first_action.get("start_state") or ""),
                         "to": str(last_action.get("completion_state") or ""),
                         "action": str(cu.get("narrative_beat") or ""),
                         "visible_consequence": str(last_action.get("completion_state") or "")}
            else:
                t_row = entity_scoped_trajectory(eid, specs, shot_ids, name2char, name2prop)
            vec = kf_vectors.get(eid)
            if vec:
                t_row.update({k: copy.deepcopy(v) for k, v in vec.items() if k not in t_row})
            trajectories.append(t_row)
        task["keyframe_trajectory_overlays"] = keyframe_overlays
        task["trajectory_overlays"] = trajectories
        start_block = task.get("blocking") or {"characters": [], "props": []}
        last_shot_id = shot_ids[-1] if shot_ids else None
        last_map = next((r for r in rendered["tasks"] if r["unit_id"] == last_shot_id), None)
        end_block = copy.deepcopy((last_map or {}).get("action_end_blocking") or task.get("action_end_blocking")
                                  or {"characters": [], "props": []})
        end_block.setdefault("characters", []); end_block.setdefault("props", [])
        # Off-screen dialogue/action owners are still contract entities.  The
        # authoritative storyboard gate requires their presence in both
        # blocking ledgers, even though they must remain OFFSCREEN in pixels.
        all_cast_rows = [member for spec in specs for member in (spec.get("cast") or [])
                         if str(member.get("character_id") or "")]
        cast_by_id = {}
        for member in all_cast_rows:
            cast_by_id.setdefault(str(member.get("character_id")), member)
        have_c = {str(r.get("character_id")) for r in (start_block.get("characters") or []) + end_block["characters"]}
        have_p = {str(r.get("prop_id")) for r in (start_block.get("props") or []) + end_block["props"]}
        end_block["characters"].extend({"character_id": eid, "screen_slot": "LATER_ORDERED_APPEARANCE",
                                        "depth_plane": "DEFINED_BY_EDITORIAL_BEAT"} for eid in chars if eid not in have_c)
        have_c.update(str(r.get("character_id")) for r in end_block["characters"])
        have_c.update(str(r.get("character_id")) for r in start_block.get("characters") or [])
        for eid, member in cast_by_id.items():
            if eid in have_c:
                continue
            anchor_row = offscreen_voice_anchor(start_block, task)
            row = {"character_id": eid,
                   "screen_slot": str(member.get("screen_slot") or "OFFSCREEN"),
                   "depth_plane": str(member.get("depth_plane") or "DEFINED_BY_EDITORIAL_BEAT"),
                   "entity_presence": str(member.get("entity_presence") or "VISIBLE_AND_IDENTITY_LOCKED"),
                   "map_presence": "OFFSCREEN_VOICE_ONLY"}
            if anchor_row:
                row.update({k: copy.deepcopy(anchor_row[k]) for k in ("zone_id", "position", "facing")})
            start_block["characters"].append(dict(row))
            end_block["characters"].append(dict(row))
        end_block["props"].extend({"prop_id": eid, "screen_slot": "LATER_ORDERED_APPEARANCE"} for eid in props if eid not in have_p)
        end_block["state"] = str(last_action.get("completion_state") or "UNIT_COMPLETION_STATE")
        end_block["source_shot_id"] = last_shot_id
        task["blocking"] = start_block
        task["action_end_blocking"] = end_block
        space = (specs[0].get("space") or {}) if specs else {}
        task["space_chain_ref"] = task.get("space_chain_id")
        task["space_chain_id"] = "->".join(str(space.get(k) or "UNSPECIFIED") for k in ("global", "location", "subspace"))
        # ---- tempo (performance_tempo_gate + submitter 1.2 s rule)
        phases = cu.get("action_timeline") or []
        tempo = dict(cu.get("performance_tempo_contract") or {})
        windows = _split_windows(phases)
        tempo.update({"playback_speed": "REAL_TIME_1X", "atomic_action_windows": windows,
                      "grouped_editorial_beat_count": len(windows), "result_hold_seconds": 0.0,
                      "source": "COMPILED_ACTION_TIMELINE_PHASES_4_4_SPLIT_TO_1P2S_WINDOWS"})
        task["performance_tempo_contract"] = tempo
        task["shot_type"] = "SEMANTIC_GROUPED_SCENE_PERFORMANCE"
        task["action_unit"] = True
        task["fight_or_chase"] = bool(cu.get("fight_or_chase"))
        task["combat_or_chase"] = bool(cu.get("combat_or_chase"))
        # ---- dialogue transport (submitter: speaker_voice_contract vs task.dialogue)
        dialogue_rows = _spec_dialogue_rows(specs, shot_ids)
        lines = [r["spoken_text"] for r in dialogue_rows]
        svc = cu.get("speaker_voice_contract") or {}
        voice_bindings = list(svc.get("bindings") or [])
        task["dialogue"] = dialogue_rows
        if cu.get("dialogue_language"):
            task["dialogue_language"] = cu["dialogue_language"]
        if cu.get("h3_prompt_style"):  # opt-in DIRECTOR_PROMPT_V2; absent == V1 prompt
            task["h3_prompt_style"] = cu["h3_prompt_style"]
        if cu.get("h3_prompt_format"):  # OFFICIAL_REF_V1 / DIRECTOR_V2 (BILI_V1 stamp); absent == V2 text
            task["h3_prompt_format"] = cu["h3_prompt_format"]
        if cu.get("craft_profile"):  # BILI_V1 (grouped compiler stamp); absent on every LEGACY unit
            task["craft_profile"] = cu["craft_profile"]
        if cu.get("h3_unit_model") == "SCENE_CHUNK":  # tools/h3_scene_chunk.py: absent on every LINE_UNIT task
            task["h3_unit_model"] = "SCENE_CHUNK"
            task["scene_chunk"] = scene_chunk_with_start_notes(out_dir, episode, uid, cu["scene_chunk"],
                                                               task.get("reference_images") or [])
            if isinstance((task["scene_chunk"] or {}).get("long_take"), dict):
                # LONG_TAKE_FIGHT_V1: a redo of a long take changes its input (camera words / segment timing)
                take = long_take_take_indices(out_dir, [uid]).get(uid, 0)
                if take:
                    task["h3_take_index"] = take
        if cu.get("h3_constraint_language"):  # opt-in "zh" provider-expert constraint sentences; absent == en
            task["h3_constraint_language"] = cu["h3_constraint_language"]
        if cu.get("h3_camera_lock"):  # declared camera lock (strict|standard); absent == renderer default
            task["h3_camera_lock"] = cu["h3_camera_lock"]
        if redo_findings.get(uid):  # CAMERA_GRAMMAR_V1 engine redo: the prompt states the measured problem
            task["h3_redo_findings"] = list(redo_findings[uid])
        if redo_revisions.get(uid):  # owner 2026-12-06: a quality redo's prompt carries the review's corrections
            task["h3_redo_revision"] = redo_revisions[uid]
        if burn_retries.get(uid):  # S6 burned-text retry n (h3_burn_retry): retry sentence + perturbed @Image1
            task["h3_burn_retry"] = int(burn_retries[uid])
            if uid in sheet_retries:  # ... after a reference-sheet leak: sheet sentence + front-view crop of sheets
                task["h3_reference_sheet_crop"] = True
            elif uid in wobble_retries:  # ... after a camera wobble: the locked-off sentence
                task["h3_camera_wobble_retry"] = True
        if final_fixes.get(uid):  # final fix round redo (final_fix_round.py): the redo sentence + perturbed @Image1
            task["h3_final_fix"] = dict(final_fixes[uid])
        task["dialogue_lines"] = lines
        task["native_dialogue_required"] = bool(lines)
        task["dialogue_transport"] = "MODEL_NATIVE_TEXT_DIALOGUE" if lines else "SAME_TASK_NATIVE_AMBIENCE_FOLEY_ACTION_SOUND"
        task["model_native_text_dialogue"] = bool(lines)
        task["source_subtitle_policy"] = "FORBID"
        if str(task.get("model") or MODEL_CONTRACT["model"]) == "MiniMax-H3":
            # H3 takes audio references only as public HTTPS URLs (S4 stores remote_url = upload file_url)
            task["reference_audio_asset_ids"] = []
            task["reference_audio_urls"] = [str(b.get("voice_reference_url") or "") for b in voice_bindings]
        else:
            task["reference_audio_asset_ids"] = [str(b.get("voice_reference_asset_id") or "") for b in voice_bindings]
        expected_speakers = list(dict.fromkeys(r["speaker"] for r in dialogue_rows if r["speaker"]))
        task["speaker_order_matches_voice_contract"] = (
            [str(b.get("speaker") or "") for b in voice_bindings] == expected_speakers)
        # ---- start-frame admission evidence (embedded, never fabricated)
        first_ref = refs[0] if refs else {}
        q1 = q1_dir / uid / "admission_result.json"
        q1_payload = json.loads(q1.read_text(encoding="utf-8")) if q1.is_file() else {}
        admission = {
            "schema": "qingshan.video_start_frame_admission.v1",
            "episode": episode, "unit_id": uid,
            "status": q1_payload.get("status") or "Q1_ADMISSION_RESULT_MISSING",
            "downstream_status": q1_payload.get("downstream_status") or "FAIL_NOT_ADMITTED",
            "asset_path": str(first_ref.get("path") or ""),
            "asset_sha256": str(first_ref.get("sha256") or ""),
            "q1_asset_sha256": q1_payload.get("asset_sha256"),
            "q1_asset_matches_first_reference": bool(first_ref) and q1_payload.get("asset_sha256") == first_ref.get("sha256"),
            "source_q1_ref": portable(q1, root) if q1.is_file() else None,
            "source_q1_sha256": sha256_file(q1) if q1.is_file() else None,
            "recorded_at": now(), "recorded_by": TOOL_ID,
        }
        # a still admitted by a line-owner order: carry its acceptance record so the admission gate
        # can bind it to this exact start frame (#87; 400334 《画皮》 E01-VU-015)
        if isinstance(q1_payload.get("line_owner_acceptance"), dict):
            admission["line_owner_acceptance"] = q1_payload["line_owner_acceptance"]
            admission["engine_status"] = q1_payload.get("engine_status")
        if not admission["q1_asset_matches_first_reference"]:
            admission["status"] = "Q1_ASSET_SHA_MISMATCH"
            admission["downstream_status"] = "FAIL_NOT_ADMITTED"
        ar_path = action_role_dir / f"{uid}_action_role_verification.json"
        ar = json.loads(ar_path.read_text(encoding="utf-8")) if ar_path.is_file() else {}
        # ACCEPTED_BY_LINE_OWNER_ORDER (action_role_evidence_writer, #71) is a valid verdict the admission gate
        # checks itself (_validate_action_role_verification); dropping it here failed the unit as missing
        # evidence (400334 《画皮》 / 400030 / 400926 E01 S6, 2026-10-16)
        if (ar and ar.get("status") in ("PASS", "ACCEPTED_BY_LINE_OWNER_ORDER")
                and ar.get("reviewed_asset_sha256") == first_ref.get("sha256")):
            admission["action_role_verification"] = ar
            admission["action_role_evidence_ref"] = portable(ar_path, root)
            task["action_role_evidence_status"] = "PRESENT"
        else:
            task["action_role_evidence_status"] = ("STALE_OR_FAILED" if ar else "MISSING")
        admission_path = write_json(admission_dir / f"{uid}_START_FRAME_ADMISSION_V1.json", admission)
        task["start_frame_sha256"] = str(first_ref.get("sha256") or "")
        task["start_frame_admission_ref"] = portable(admission_path, root)
        # ---- transport / policy fields (engine compile_grouped_seedance_transaction_manifest.py)
        task.update({
            "provider": "giggle",
            "media_stage": "VIDEO",
            "require_semantic_anchor_evidence": True,
            "source_duration_seconds": task.get("source_duration_seconds") or cu.get("duration_seconds"),
            "retry_attempt": 1, "creative_attempt_ordinal": 1, "paid_attempt": 0,
            "provider_post_allowed": False,
            # field name kept (path contract); a landscape episode records its real aspect here (2026-12-02)
            "vertical_short_drama_contract": ({"required": True, "aspect_ratio": "9:16",
                                               "all_reference_images_portrait": True}
                                              if MODEL_CONTRACT["aspect_ratio"] == "9:16" else
                                              {"required": False, "aspect_ratio": MODEL_CONTRACT["aspect_ratio"],
                                               "all_reference_images_portrait": False}),
            "video_transport": {"mode": "standard_multi_reference", "endpoint": "/api/v1/generation/omni-video"},
        })
        machine = dict(task.get("machine_contract") or {})
        if task.get("h3_unit_model") == "SCENE_CHUNK":
            machine["h3_unit_model"] = "SCENE_CHUNK"
            machine["scene_chunk"] = task["scene_chunk"]
        machine.update({
            "scene_id": cu.get("scene_id"), "camera_plan": cu.get("camera_plan"),
            "ordered_prompt_specs": specs, "editorial_shot_ids": shot_ids,
            "incoming_transition_contract": cu.get("incoming_transition_contract"),
            "outgoing_transition_contract": cu.get("outgoing_transition_contract"),
            "internal_transition_contracts": cu.get("internal_transition_contracts"),
            "start_frame_semantic_contract": cu.get("start_frame_semantic_contract"),
            "speaker_voice_contract": svc,
            "authorized_content_seconds": task["authorized_content_seconds"],
            "authorized_tail_handle_seconds": task["authorized_tail_handle_seconds"],
        })
        # Preserve explicit source policies at the paid-boundary projection.
        # Omitting these silently restores unit-wide camera/timeline defaults.
        _copy_compiled_transport_policies(machine, cu)
        task["machine_contract"] = machine
        if isinstance(cu.get("knowledge_lock"), dict):
            # Collective learning (opt-in): the run lock and compile-time adoption evidence travel
            # with the task so the paid boundary re-verifies the lock and binds the sent request.
            task["knowledge_lock"] = cu["knowledge_lock"]
            task["knowledge_adoption"] = {k: v for k, v in (cu.get("knowledge_adoption") or {}).items()
                                          if not k.startswith("pristine_")}
        task["input_template_id"] = compute_input_template_id(task)
    transaction["provider"] = "giggle"
    transaction["video_unit_count"] = len(transaction["tasks"])
    transaction["runtime_seconds"] = sum(int(t.get("duration_seconds") or 0) for t in transaction["tasks"])
    transaction["reference_image_count"] = sum(len(t.get("reference_images") or []) for t in transaction["tasks"])
    grouped_path = (source_grouped_path if source_grouped_path is not None
                    else out_dir / f"{prefix}GROUPED_SEEDANCE_MANIFEST_V1.json")
    transaction["source_grouped_manifest"] = portable(grouped_path, root)
    transaction["source_grouped_manifest_sha256"] = sha256_file(grouped_path)
    if ready_units is not None:
        # a rolling wave is non-contiguous in episode order; the submitter then validates
        # per-task contracts and reads only-read neighbours from the full grouping plan to
        # check the boundaries this wave actually touches (CC_H3 audit 2026-10-26 §四-缺口E:
        # the old policy text promised a deferred check that never ran on a staged wave that
        # never reached a "final full compile" — most wave-produced units never get one).
        scope: dict[str, Any] = {
            "kind": "ROLLING_WAVE_PARTIAL_READY", "unit_ids": [t["unit_id"] for t in transaction["tasks"]],
            "policy": "cross-task camera/transition sequence validated against read-only global neighbours",
        }
        if global_grouping_plan_path is not None and Path(global_grouping_plan_path).is_file():
            scope["global_grouping_plan"] = portable(Path(global_grouping_plan_path), root)
            scope["global_grouping_plan_sha256"] = sha256_file(Path(global_grouping_plan_path))
        if context_units_path is not None and Path(context_units_path).is_file():
            # The grouping plan carries the neighbour's camera and transition but
            # NOT its ordered_prompt_specs, and the boundary check binds the target
            # requirements to the neighbour's first/last beat.  Record the plan that
            # does carry them so the neighbour can be validated, not just skipped.
            scope["global_context_units"] = portable(Path(context_units_path), root)
            scope["global_context_units_sha256"] = sha256_file(Path(context_units_path))
        transaction["staged_generation_scope"] = scope

NEIGHBOUR_CONTEXT_POLICY = "NEIGHBOUR_CONTEXT_MATCHES_CURRENT_GROUPING_V1"


def write_neighbour_context_units(out_dir: Path, prefix: str, full_plan_path: Path,
                                  planning_compile: Any = None) -> Path:
    """NEIGHBOUR_CONTEXT_MATCHES_CURRENT_GROUPING_V1 (fleet .23 E01, 2026-12-29): the paid submitter validates a
    rolling wave's boundaries against read-only neighbours whose beat specs come from this context file.  It used
    to be the S2 PLANNING manifest; after an engine update re-grouped S03 (10 -> 8 units) that file still held the
    old units, so re-submitting VU-006 alone checked its inbound transition against the OLD VU-005 (S03-02..04)
    and failed "source space is not bound to predecessor terminal beat".  The context now holds, per unit of the
    CURRENT full grouping, the strict compile's row (else the planning row) -- only when the row's
    editorial_shot_ids equal the unit's current shots.  A neighbour with no matching row is left out, so the
    submitter stops on missing specs instead of validating against another grouping."""
    full = json.loads(Path(full_plan_path).read_text(encoding="utf-8"))
    current = {str(u.get("unit_id")): [str(x) for x in u.get("editorial_shot_ids") or []]
               for u in full.get("units") or []}
    rows: dict[str, Any] = {}
    dropped: list[str] = []
    # a one-unit redo wave (.23 E01 Q2 redo of VU-007) leaves the strict compile with that unit alone and the S2
    # planning rows are of the old grouping: the missing units then come from a planning-only compile of the FULL
    # current grouping (``planning_compile(out_path) -> bool``, free)
    private = out_dir / f"{prefix}GROUPED_SEEDANCE_NEIGHBOUR_PLANNING_V1.json"
    names = [f"{prefix}GROUPED_SEEDANCE_MANIFEST_PLANNING_V1.json", private.name,
             f"{prefix}GROUPED_SEEDANCE_MANIFEST_V1.json"]

    def _matched(name: str) -> set[str]:
        try:
            units = json.loads((out_dir / name).read_text(encoding="utf-8")).get("units") or []
        except (OSError, ValueError):
            return set()
        return {str(r.get("unit_id")) for r in units
                if [str(x) for x in r.get("editorial_shot_ids") or []] == current.get(str(r.get("unit_id")))}

    covered = _matched(names[0]) | _matched(names[2])
    if planning_compile is not None and set(current) - covered:
        if private.is_file():
            private.unlink()
        try:
            planning_compile(private)
        except Exception:  # noqa: BLE001 -- the neighbours stay missing; the submitter stops on missing specs
            pass
    for name in names:
        path = out_dir / name
        if not path.is_file():
            continue
        try:
            units = json.loads(path.read_text(encoding="utf-8")).get("units") or []
        except (OSError, ValueError):
            continue
        for row in units:
            uid = str(row.get("unit_id") or "")
            if uid in current and [str(x) for x in row.get("editorial_shot_ids") or []] == current[uid]:
                rows[uid] = row  # the strict compile (read last) wins
            elif uid:
                dropped.append(f"{name}:{uid}")
    return write_json(out_dir / f"{prefix}GROUPED_SEEDANCE_NEIGHBOUR_CONTEXT_V1.json", {
        "schema": "qingshan.neighbour_context_units.v1", "policy": NEIGHBOUR_CONTEXT_POLICY,
        "full_grouping_plan_sha256": sha256_file(Path(full_plan_path)),
        "units": [rows[uid] for uid in current if uid in rows],
        "dropped_rows_from_other_groupings": sorted(set(dropped)),
    })


SCENE_CHUNK_START_NOTES = "scene_chunk_start_notes.json"


def scene_chunk_with_start_notes(out_dir: Path, episode: str, uid: str, chunk: dict[str, Any],
                                 references: list[Any]) -> dict[str, Any]:
    """The chunk plan + the S6 real-tail check's small ledger differences for THIS start frame (sha-bound), which
    the prompt then describes instead of the planned state (lab v4: the mirror lay face up, not face down)."""
    out = copy.deepcopy(chunk)
    notes = (read_json_quiet(out_dir / SCENE_CHUNK_START_NOTES).get("units") or {}).get(uid) or {}
    first = str(references[0]) if references else ""
    if notes.get("notes_en") and first and Path(first).is_file() and notes.get("sha256") == sha256_file(Path(first)):
        out["start_frame_notes_en"] = list(notes["notes_en"])
    return out


def read_json_quiet(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(Path(path).read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def _copy_compiled_transport_policies(machine: dict[str, Any], compiled: dict[str, Any]) -> None:
    """Carry only declared policies; never invent defaults or retain stale ones."""
    for key in ("camera_scope_policy", "camera_time_coordinate", "timeline_policy"):
        if key in compiled:
            machine[key] = copy.deepcopy(compiled[key])
        else:
            machine.pop(key, None)


if __name__ == "__main__":
    raise SystemExit(main())
