"""SCENE_CHUNK unit model: whole-scene MiniMax-H3 generation (owner 2026-11-30, 「改吧」).

Lab evidence: ``~/nalu_lab/continuity_lab`` v3 / v4 (0899 《焚骨宴》 E20 S03-S04), notes in
``NALU短剧工作文件/评审与测试/分镜连贯性改版/说明.md``.  Per-line 4 s single-speaker units (``LINE_UNIT``) re-imagine
the room, the door, the props and the gaze at every cut; one multi-shot H3 call per 10-15 s of a scene keeps them,
because inside one generation there is no "next shot" that re-invents the door.

The model:

* **chunks** -- a *chain* is a run of consecutive scenes in one location (a later scene joins the run when it opens
  with a ``@过场`` bridge, i.e. a time cut in the same room).  Each chain is cut at shot (line / beat) boundaries
  into chunks of 10-15 s (H3 range 4-15), <= 3 people on screen and <= 3 speakers per chunk.  Every chunk is one
  H3 call with several ``[Shot N] At MM:SS.mmm`` shots, stable speaker ids ``(S1)..`` and one ``<Audio N>`` voice
  reference per speaker.
* **start frames** -- chunk 1 of a chain opens on its own ledger-drawn keyframe (STATE_LEDGER, #378); chunk k > 1
  opens on chunk k-1's real last frame (texture-normalised #344, checked IMPOSSIBLE_FRAME + ledger).  Chains are
  independent (parallel); chunks of one chain are sequential.
* **pictures** -- <= 5 per call: start frame + the faces of the people on screen + 1-2 location plates of the
  room (the empty master and consistency-checked angle plates, ``scene_location_still`` angle set).  Every shot
  names "the same room as <Picture n>" and is only planned toward an angle a plate covers.
* **prompt** -- the official reference format (``tools/h3_official_ref_prompt`` sections, #359); per shot: props that
  stay visible and where, what changes (scripted hand-overs / doors only), who stands where, every gaze target
  (never the lens unless scripted), time cuts keep light / colour.  Dialogue only inside ``<d>``, no inner state
  (#373), no text negatives beyond the official grammar.
* **QA** (:func:`line_rows`, :func:`chunk_line_qa`) -- per LINE: ASR precision / recall on the line's own window
  (split by ASR word timings), the line's F0 against its own speaker's anchor, cut count vs plan.  Redo = one chunk.
* **S7** (:func:`planned_cut_times`) -- the planned internal cuts come from the prompt's shot timings (scdet misses
  cuts between similar framings); ``h3_internal_cut_trim`` never trims a planned cut.

Switch: ``h3_unit_model`` = ``SCENE_CHUNK`` | ``LINE_UNIT`` -- env ``QINGSHAN_H3_UNIT_MODEL``, else the generation
contract / production brief / runtime ``qingshan.json`` ``project.h3_unit_model``, else ``SCENE_CHUNK`` for the BILI_V1
craft profile and ``LINE_UNIT`` otherwise.  A scene the chunker cannot plan falls back to LINE_UNIT on its own.

Pure stdlib; no I/O except the optional runtime lookups in :func:`resolve_unit_model`.
"""
from __future__ import annotations

import copy
import json
import math
import os
import re
import sys
from pathlib import Path
from typing import Any, Callable, Iterable

try:
    from tools import steady_take as _take
except ModuleNotFoundError:  # pragma: no cover - flat engine tools/ on sys.path
    import steady_take as _take  # type: ignore

SCHEMA = "nalu.scene_chunk.v1"
FIELD = "h3_unit_model"
ENV = "QINGSHAN_H3_UNIT_MODEL"
SCENE_CHUNK = "SCENE_CHUNK"
LINE_UNIT = "LINE_UNIT"
MODELS = (SCENE_CHUNK, LINE_UNIT)

#: chunk window (seconds of planned content); H3 request range is integer 4-15
CHUNK_MIN_SECONDS = 10.0
CHUNK_TARGET_SECONDS = 12.5
CHUNK_MAX_SECONDS = 15.0
PROVIDER_MIN_SECONDS = 4
PROVIDER_MAX_SECONDS = 15
#: STEADY_TAKE_V1: per shot of a chunk, True where the picture of the shot before goes on (absent: every shot is a cut)
HELD_FIELD = "held"
#: <= 5 pictures per call (more costs ~0.16 credit/s per picture and the 6-picture v4 call 424'd twice)
MAX_PICTURES = 5
MAX_PEOPLE_PER_CHUNK = 3
MAX_SPEAKERS_PER_CHUNK = 3
#: per-shot natural timing (lab v4: the planned cut times H3 honoured to within 0-0.5 s)
LINE_PAD_SECONDS = 0.5
LEAD_IN_REACTION_SECONDS = 1.5
ENTRANCE_SECONDS = 2.5
POV_INSERT_SECONDS = 2.0
SILENT_SHOT_SECONDS = 2.5
MIN_SHOT_SECONDS = 1.5

PLATE_ROLE = "SCENE_ANGLE_PLATE"
LOCATION_ROLE = "SCENE_LOCATION_REFERENCE"
ANGLES = ("MASTER", "SIDE", "REVERSE", "CLOSE")


# =========================================================================== switch
def normalise(value: Any) -> str | None:
    text = re.sub(r"[^A-Z_]", "", str(value or "").strip().upper().replace("-", "_"))
    return text if text in MODELS else None


def _pick(source: Any) -> Any:
    if not isinstance(source, dict):
        return None
    if source.get(FIELD):
        return source[FIELD]
    project = source.get("project")
    if isinstance(project, dict) and project.get(FIELD):
        return project[FIELD]
    craft = source.get("craft")
    if isinstance(craft, dict) and craft.get(FIELD):
        return craft[FIELD]
    return None


def resolve_unit_model(contract: Any = None, *, craft_profile: str | None = None, brief: Any = None,
                       config: Any = None, environ: dict[str, str] | None = None) -> str:
    """env > contract > brief > runtime config > (BILI_V1 -> SCENE_CHUNK, else LINE_UNIT)."""
    env = (environ if environ is not None else os.environ).get(ENV)
    for value in (env, _pick(contract), _pick(brief), _pick(config)):
        picked = normalise(value)
        if picked:
            return picked
    return SCENE_CHUNK if str(craft_profile or "").strip().upper() == "BILI_V1" else LINE_UNIT


def resolve_runtime(episode: str | None = None, *, contract: Any = None, craft_profile: str | None = None,
                    runtime_root: Path | str | None = None) -> str:
    """:func:`resolve_unit_model` with the episode brief and the runtime ``qingshan.json`` read from disk."""
    brief = config = None
    root = Path(runtime_root) if runtime_root else None
    if root is None:
        raw = os.environ.get("NALU_RUNTIME_ROOT") or os.environ.get("QINGSHAN_RUNTIME_ROOT")
        root = Path(raw) if raw else Path.home() / "nalu_runtime"
    try:
        if episode:
            path = root / "briefs" / f"{episode}_PRODUCTION_BRIEF.json"
            brief = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None
        cfg = root / "qingshan.json"
        config = json.loads(cfg.read_text(encoding="utf-8")) if cfg.is_file() else None
    except (OSError, ValueError):
        pass
    return resolve_unit_model(contract, craft_profile=craft_profile, brief=brief, config=config)


def is_chunk_unit(unit: Any) -> bool:
    if not isinstance(unit, dict):
        return False
    if normalise(unit.get(FIELD)) == SCENE_CHUNK:
        return True
    machine = unit.get("machine_contract")
    return isinstance(machine, dict) and normalise(machine.get(FIELD)) == SCENE_CHUNK


def chunk_block(unit: Any) -> dict[str, Any]:
    if not isinstance(unit, dict):
        return {}
    block = unit.get("scene_chunk")
    if not isinstance(block, dict):
        block = (unit.get("machine_contract") or {}).get("scene_chunk") if isinstance(
            unit.get("machine_contract"), dict) else None
    return block if isinstance(block, dict) else {}


# =========================================================================== shot facts
def _spec(shot: dict[str, Any]) -> dict[str, Any]:
    return shot.get("prompt_spec") or {}


def _cont(shot: dict[str, Any]) -> dict[str, Any]:
    block = _spec(shot).get("continuity")
    return block if isinstance(block, dict) else {}


def shot_location(shot: dict[str, Any]) -> str:
    space = _spec(shot).get("space") or {}
    return str(shot.get("location_id") or space.get("location") or "").strip()


def shot_scene(shot: dict[str, Any]) -> str:
    if shot.get("scene_id"):
        return str(shot["scene_id"])
    match = re.match(r"(E\d+|LAB)-(S\d+)-", str(shot.get("shot_id") or ""), re.I)
    return f"{match.group(1)}-{match.group(2)}" if match else ""


def shot_dialogue(shot: dict[str, Any]) -> str:
    return str(_spec(shot).get("dialogue") or shot.get("dialogue") or "").strip()


def shot_speaker(shot: dict[str, Any]) -> str:
    role = _spec(shot).get("role_semantic_disambiguation") or {}
    value = str(role.get("lip_owner_id") or role.get("dialogue_speaker_id") or "").strip()
    if value:
        return value
    raw = shot_dialogue(shot)
    return raw.partition("：")[0].strip() if "：" in raw else ""


def shot_people(shot: dict[str, Any]) -> list[str]:
    out: list[str] = []
    for row in _spec(shot).get("cast") or []:
        cid = str(row.get("character_id") or row.get("character") or "")
        if cid and str(row.get("face_visibility") or "") != "OFFSCREEN_VOICE_ONLY" and cid not in out:
            out.append(cid)
    return out


#: the per-row fields the S1 gates read on every cast row (continuity_state_contract_gate LIFE_STATE / costume
#: inheritance, character_entity_contract, the keyframe wardrobe) -- an engine-added row carries them like an authored one
_ROW_SKIP = {"face_visibility", "director_added", "room_presence", "where_en", "screen_slot", "depth_plane"}


def cast_row_for(shots: list[dict[str, Any]], cid: str, shot: dict[str, Any], *,
                 entities: list[dict[str, Any]] | None = None, name: str = "", **overrides: Any) -> dict[str, Any]:
    """A cast row for ``cid`` that an engine pass adds to ``shot`` (director master / OTS listener, SCENE_CHUNK room
    presence): the character's own authored row from the nearest shot (same scene first) -- life_state, wardrobe,
    every other per-row field -- else built from the character entity (life_state / life_state_default, wardrobe
    garments; living by default, as screenplay_compile writes living cast).  ``overrides`` win (face_visibility,
    markers).  0899 E22 S1 (2026-12-01): the director's master row had no life_state -> LIFE_STATE_UNDECLARED."""
    try:
        here = shots.index(shot)
    except ValueError:
        here = 0
    scene = shot_scene(shot)
    template: dict[str, Any] = {}
    best = None
    for index, other in enumerate(shots):
        if other is shot:
            continue
        for row in ((other.get("prompt_spec") or {}).get("cast") or []):
            if not isinstance(row, dict) or str(row.get("character_id") or "") != cid or not row.get("life_state"):
                continue
            if row.get("director_added") or row.get(ROOM_PRESENCE_FIELD):
                continue
            rank = (0 if shot_scene(other) == scene else 1, abs(index - here))
            if best is None or rank < best:
                best, template = rank, row
    entity = next((e for e in entities or [] if isinstance(e, dict)
                   and str(e.get("character_id") or e.get("entity_id") or "") == cid), {})
    row = {k: copy.deepcopy(v) for k, v in template.items() if k not in _ROW_SKIP}
    row["character_id"] = cid
    row["character"] = row.get("character") or name or str(entity.get("canonical_name") or entity.get("name") or cid)
    if not row.get("life_state"):
        row["life_state"] = str(entity.get("life_state") or entity.get("life_state_default") or "alive")
    if not row.get("wardrobe_garments") and isinstance(entity.get("wardrobe_garments"), dict):
        row["wardrobe_garments"] = copy.deepcopy(entity["wardrobe_garments"])
    row.setdefault("first_frame_visible", True)
    row.update(overrides)
    return row


ROOM_PRESENCE_FIELD = "room_presence"
ROOM_PRESENCE_VISIBILITY = "SOFT_PROFILE"


def inject_room_presence(shots: list[dict[str, Any]], names: dict[str, str] | None = None,
                         entities: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """SCENE_CHUNK: everyone the CONTINUITY_V1 ledger has in the room during a shot (``continuity.present``) but the
    shot's cast leaves out joins that cast as a silent, visible room presence (``room_presence``: named with position
    and gaze in the chunk prompt, a face reference, counted for the chunk's people cap).  Lab E20 chunk C: the old man
    stood in the start frame but no shot named him, so H3 was free to drop or morph him.  A point-of-view insert shows
    nobody and is left alone.  In place; returns the rows added."""
    added = []
    for shot in shots:
        spec = shot.get("prompt_spec") if isinstance(shot.get("prompt_spec"), dict) else None
        if spec is None:
            continue
        cont = spec.get("continuity") if isinstance(spec.get("continuity"), dict) else {}
        if (cont.get("key_moment") or {}).get("role") == "POV_INSERT" or spec.get("beat_role") == "INSERT":
            continue
        cast = spec.setdefault("cast", [])
        have = {str(r.get("character_id") or "") for r in cast}
        for cid, row in (cont.get("present") or {}).items():
            if not cid or cid in have or not str(cid).startswith("CHAR-"):
                continue
            entry = cast_row_for(shots, cid, shot, entities=entities, name=(names or {}).get(cid) or "",
                                 face_visibility=ROOM_PRESENCE_VISIBILITY, **{ROOM_PRESENCE_FIELD: True},
                                 **({"where_en": row["where_en"]} if isinstance(row, dict) and row.get("where_en")
                                    else {}))
            cast.append(entry)
            role = spec.get("role_semantic_disambiguation")
            if isinstance(role, dict) and isinstance(role.get("entity_presence"), dict):
                role["entity_presence"].setdefault(cid, "VISIBLE_AND_IDENTITY_LOCKED")
            if isinstance(shot.get("visible_subject_ids"), list) and cid not in shot["visible_subject_ids"]:
                shot["visible_subject_ids"].append(cid)
            added.append({"shot_id": shot.get("shot_id"), "character_id": cid})
    return added


def is_room_presence(row: dict[str, Any]) -> bool:
    return bool((row or {}).get(ROOM_PRESENCE_FIELD))


def spoken_text(dialogue: str) -> str:
    return dialogue.partition("：")[2].strip() if "：" in dialogue else dialogue.strip()


def estimated_speech_seconds(text: str, language: str = "zh") -> float:
    try:
        from tools import speaking_unit_duration as _sud  # noqa: PLC0415
    except ModuleNotFoundError:  # pragma: no cover - flat sys.path deployments
        import speaking_unit_duration as _sud  # type: ignore  # noqa: PLC0415
    return float(_sud.estimated_line_seconds(text, language=language))


def _half_up(value: float) -> float:
    return math.ceil(value * 2 - 1e-9) / 2


def _positive(value: Any) -> float:
    try:
        return max(0.0, float(value or 0))
    except (TypeError, ValueError):
        return 0.0


def reflects_a_face(seen: str) -> bool:
    """POV_GLASS_IS_NOT_A_MIRROR_V1 (ROAN order E01-VU-008, 2026-12-23): a point-of-view insert shows the seer's own face
    only in a mirror / reflection / water -- or in glass where a face is seen.  「the mixing console behind the glass
    lights up」 got "Inside it is the face of <Subject 1>, reflected"."""
    text = str(seen or "")
    return bool(re.search(r"\b(?:mirror|reflect\w*|water)\b", text, re.I)
                or (re.search(r"\bglass\b", text, re.I) and re.search(r"\bfaces?\b", text, re.I)))


def natural_shot_seconds(shot: dict[str, Any], language: str = "zh") -> float:
    """The shot's own playing time inside a chunk (not the 4 s single-unit floor): the line + a pad, plus the
    authored lead-in reaction / entrance; a point-of-view insert 2 s; a silent beat 2.5 s.  Rounded up to 0.5 s."""
    spec = _spec(shot)
    cont = _cont(shot)
    action = spec.get("action") or {}
    key = cont.get("key_moment") or {}
    if key.get("role") == "POV_INSERT" or spec.get("beat_role") == "INSERT":
        return POV_INSERT_SECONDS
    dialogue = shot_dialogue(shot)
    beat = action.get("action_beat") if isinstance(action.get("action_beat"), dict) else {}
    silent = SILENT_SHOT_SECONDS
    shared = exchange_beat_seconds(beat) if beat and not dialogue and exchange_active() else None
    if shared is not None:  # MOVEMENT_EXCHANGE_V1: the beats of one engine-split exchange share its 4 s call
        return shared
    if not dialogue and not beat and _positive(spec.get("action_seconds")):  # a customer's script (staging_review.fit_timing)
        return max(MIN_SHOT_SECONDS, _half_up(_positive(spec.get("action_seconds"))))
    if beat and not dialogue:  # ACTION_BEATS_V1 (Mac line L02): a fight beat plays its moves, not a 2.5 s pose
        try:
            silent = max(MIN_SHOT_SECONDS, float(beat.get("seconds") or SILENT_SHOT_SECONDS))
        except (TypeError, ValueError):
            silent = SILENT_SHOT_SECONDS
    seconds = estimated_speech_seconds(dialogue, language) + LINE_PAD_SECONDS if dialogue else silent
    if dialogue and (action.get("lead_in_reaction") or key.get("role") == "REACTION"):
        seconds += LEAD_IN_REACTION_SECONDS
    if dialogue:
        seconds += _positive(spec.get("action_lead_seconds"))
    if cont.get("entrance"):
        seconds += ENTRANCE_SECONDS
    return max(MIN_SHOT_SECONDS, _half_up(seconds))


# =========================================================================== chains + chunks
def chains(shots: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    """Consecutive shots of one location; a new scene in the same location joins the run only when it opens with a
    scene bridge (``@过场``: a time cut in the same room), else it starts its own chain."""
    out: list[list[dict[str, Any]]] = []
    for shot in shots:
        if out:
            last = out[-1][-1]
            same_scene = shot_scene(shot) == shot_scene(last)
            same_place = shot_location(shot) and shot_location(shot) == shot_location(last)
            bridged = bool(_cont(shot).get("bridge") or _cont(shot).get("bridge_en"))
            if same_scene or (same_place and bridged):
                out[-1].append(shot)
                continue
        out.append([shot])
    return out


def _chunk_cost(seconds: float, crosses_scene: bool) -> float:
    if seconds > CHUNK_MAX_SECONDS + 1e-9:
        return 1e9
    cost = 1.0  # fewer calls first
    if seconds < CHUNK_MIN_SECONDS:
        cost += 3.0 * (CHUNK_MIN_SECONDS - seconds) + 2.0
    else:
        cost += 0.3 * abs(seconds - CHUNK_TARGET_SECONDS)
    if seconds < PROVIDER_MIN_SECONDS:
        cost += 10.0
    if crosses_scene:
        cost += 0.5
    return cost


def max_shots_per_unit(environ: dict[str, str] | None = None) -> int | None:
    """``qingshan.json`` ``generation.h3_max_shots_per_unit`` (env NALU_H3_MAX_SHOTS_PER_UNIT first): the most shots one
    clip may hold, None (the default) = no limit.  Blind-reviewed clips showed about one wrong prop or person per cut
    inside a clip (焚骨宴 E14, 2026-12-16); fewer shots per clip costs more start frames and makes a redo cheaper."""
    env = os.environ if environ is None else environ
    value: Any = env.get("NALU_H3_MAX_SHOTS_PER_UNIT")
    path = env.get("QINGSHAN_CONFIG") or (str(Path(env["NALU_RUNTIME_ROOT"]) / "qingshan.json")
                                          if env.get("NALU_RUNTIME_ROOT") else "")
    if not value and path:
        try:
            value = (json.loads(Path(path).read_text(encoding="utf-8")).get("generation") or {}).get(
                "h3_max_shots_per_unit")
        except (OSError, ValueError, AttributeError):
            value = None
    try:
        return int(value) if int(value) >= 1 else None
    except (TypeError, ValueError):
        return None


#: what splitting a held take over two calls costs the plan: more than any odd clip length
TAKE_SPLIT_COST = 200.0


def plan_chain(shots: list[dict[str, Any]], seconds: list[float], *, max_shots: int | None = None) -> list[list[int]]:
    """Optimal contiguous partition of one chain (indices), 10-15 s per chunk where possible, never > 15 s, never
    more than 3 people on screen or 3 speakers.  A single shot longer than 15 s stays alone (the writer split
    feedback is unchanged)."""
    n = len(shots)
    best: list[tuple[float, list[list[int]]] | None] = [None] * (n + 1)
    best[0] = (0.0, [])
    for end in range(1, n + 1):
        total = 0.0
        people: set[str] = set()
        speakers: set[str] = set()
        scenes: set[str] = set()
        for start in range(end - 1, -1, -1):
            total += seconds[start]
            people |= set(shot_people(shots[start]))
            if shot_speaker(shots[start]) and shot_dialogue(shots[start]):
                speakers.add(shot_speaker(shots[start]))
            scenes.add(shot_scene(shots[start]))
            single = start == end - 1
            if max_shots and sum(1 for k in range(start, end) if k == start or not _take.held(shots[k])) > max_shots:
                break
            if not single and (total > CHUNK_MAX_SECONDS + 1e-9 or len(people) > MAX_PEOPLE_PER_CHUNK
                               or len(speakers) > MAX_SPEAKERS_PER_CHUNK):
                break
            if best[start] is None:
                continue
            cost = best[start][0] + (_chunk_cost(min(total, CHUNK_MAX_SECONDS), len(scenes) > 1))
            if start and _take.held(shots[start]):  # STEADY_TAKE_V1: a take is one call unless it is longer than one
                cost += TAKE_SPLIT_COST
            if best[end] is None or cost < best[end][0]:
                best[end] = (cost, best[start][1] + [list(range(start, end))])
    assert best[n] is not None
    return best[n][1]


def shot_timeline(seconds: list[float]) -> list[float]:
    out, at = [], 0.0
    for value in seconds:
        out.append(round(at, 3))
        at += value
    return out


def stamp(seconds: float) -> str:
    whole = int(seconds)
    millis = int(round((seconds - whole) * 1000))
    if millis == 1000:
        whole, millis = whole + 1, 0
    return f"{whole // 60:02d}:{whole % 60:02d}.{millis:03d}"


def request_seconds(content: float) -> int:
    return int(min(PROVIDER_MAX_SECONDS, max(PROVIDER_MIN_SECONDS, math.ceil(content - 1e-9))))


def angle_for(shot: dict[str, Any], order: list[str]) -> str:
    """Which covered direction the shot looks: the master direction for wides / two-shots / entrances and the
    first-blocked person's singles; the SIDE plate for singles of the people blocked opposite; CLOSE for a
    point-of-view insert of a thing (falls back to the master when that plate is missing)."""
    spec = _spec(shot)
    cont = _cont(shot)
    if (cont.get("key_moment") or {}).get("role") == "POV_INSERT" or spec.get("beat_role") == "INSERT":
        return "CLOSE"
    scale = str((spec.get("camera_plan") or {}).get("shot_scale") or shot.get("shot_size") or "").upper()
    people = shot_people(shot)
    if _take.placed(shot, people):  # STEADY_TAKE_V1: the writer put them on sides; the camera stays on one side of them
        return "MASTER"
    if cont.get("master") or cont.get("entrance") or scale in {"WIDE", "MEDIUM_WIDE", "FULL", "EXTREME_WIDE"}:
        return "MASTER"
    speaker = shot_speaker(shot) if shot_dialogue(shot) else ""
    if speaker in people:  # a single on the speaker (the listener soft in the foreground)
        people = [speaker]
    if len(people) != 1:
        return "MASTER"
    return "SIDE" if order and people[0] != order[0] else "MASTER"


def plan_chunks(shots: list[dict[str, Any]], *, language: str = "zh") -> list[dict[str, Any]]:
    """Editorial shots (episode order) -> chunk rows ``{shot_ids, seconds, starts, content_seconds,
    request_seconds, chain_id, chunk_index, chunk_count, scene_ids, location_id, angles, time_cuts}``.

    MOVEMENT_EXCHANGE_V1: a fight's movement exchanges (:func:`exchange_parts`) are chunks of their own -- one
    continuous ~4 s call each, ``movement_exchange`` true, the start-frame rule in ``exchange_start`` -- and only the
    runs between them are cut into 10-15 s chunks as before."""
    rows: list[dict[str, Any]] = []
    fights = fight_scene_ids(shots) if exchange_active() else set()
    six = six_section_planning(shots)  # H3_SIX_SECTION_V1: None unless the series' prompt writer is on
    six_fights = _six_writes_fights(six, shots)
    for chain in chains(shots):
        secs = [natural_shot_seconds(s, language) for s in chain]
        first_cont = _cont(chain[0])
        order = list(first_cont.get("master_people") or (first_cont.get("people") or {}).keys())
        if not order:
            for s in chain:
                order += [c for c in shot_people(s) if c not in order]
        parts, exchanges = exchange_parts(chain, secs, fights) if fights else (
            plan_chain(chain, secs, max_shots=max_shots_per_unit()), set())
        long_meta: dict[int, dict[str, Any]] = {}
        if exchanges and long_take_active():  # LONG_TAKE_FIGHT_V1
            parts, exchanges, long_meta = merge_long_takes(chain, parts, exchanges,
                                                           max_actions=2 if six_fights else None)
        chain_id = shot_scene(chain[0]) or str(chain[0].get("shot_id"))
        previous_angles: list[str] = []
        previous_group: list[dict[str, Any]] = []
        previous_exchange = False
        states = exchange_prop_states(chain) if exchanges else []
        for k, idx in enumerate(parts, 1):
            group = [chain[i] for i in idx]
            group_secs = [secs[i] for i in idx]
            long_take = long_meta.get(k - 1)
            segments: list[dict[str, Any]] = []
            if long_take:
                beats = long_take["beats"]
                pace = SIX_SECTION_BEAT_SECONDS if six_fights else LONG_TAKE_BEAT_SECONDS
                segments = long_take_segments([[str(chain[i]["shot_id"]) for i in b] for b in beats],
                                              close=bool(long_take["close"]) and not six_fights, beat_seconds=pace)
                group_secs = long_take_shot_seconds(beats, segments, beat_seconds=pace)
            content = round(sum(group_secs), 3)
            time_cuts = {}
            for i in idx:
                if i and shot_scene(chain[i]) != shot_scene(chain[i - 1]):
                    time_cuts[str(chain[i]["shot_id"])] = str(_cont(chain[i]).get("bridge_en") or "")
            starts = shot_timeline(group_secs)
            lines = []
            for shot, at, dur in zip(group, starts, group_secs):
                if not shot_dialogue(shot):
                    continue
                action = _spec(shot).get("action") or {}
                lead = LEAD_IN_REACTION_SECONDS if (action.get("lead_in_reaction") or (
                    _cont(shot).get("key_moment") or {}).get("role") == "REACTION") else 0.0
                lead += ENTRANCE_SECONDS if _cont(shot).get("entrance") else 0.0
                lead += _positive(_spec(shot).get("action_lead_seconds"))
                lines.append({"shot_id": str(shot["shot_id"]), "speaker_id": shot_speaker(shot),
                              "text": spoken_text(shot_dialogue(shot)), "start": round(at + min(lead, dur - 1.0), 3),
                              "end": round(at + dur, 3)})
            angles = [angle_for(s, order) for s in group]
            held = [i > 0 and _take.held(s) for i, s in enumerate(group)]  # STEADY_TAKE_V1: no cut at these
            exchange = k - 1 in exchanges
            # MOVEMENT_EXCHANGE_V1: an exchange right after another exchange opens on its real tail (the bind / the
            # recovery is the next move's ready pose); after a dialogue / standing chunk it opens on its own
            # "moment before the move" keyframe (A/B 2026-12-08: a standing tail cost the clip its first seconds)
            own_keyframe = exchange and k > 1 and (k - 2) not in exchanges
            own_reason = "AFTER_NON_EXCHANGE" if own_keyframe else ""
            if k > 1 and not own_keyframe and exchanges and previous_group:
                # START_FRAME_CAST_V1 (owner 2026-12-09): a fight unit never opens on a tail that shows other people
                # than the ones it needs (H3 turned the person in the frame into the new character) or on a crowd
                own_reason = tail_start_refusal(previous_group, previous_exchange, group, exchange)
                own_keyframe = bool(own_reason)
            if six is not None and k > 1 and not own_keyframe and not exchange and previous_group \
                    and not _take.held(group[0]) and not six.same_view(previous_group[-1], group[0]):
                # a cut to another angle: a start frame drawn for that angle, never the last frame of the old one
                own_keyframe, own_reason = True, "NEW_ANGLE"
            previous_group, previous_exchange = group, exchange
            if k > 1 and previous_angles and not own_keyframe:  # opens on the previous chunk's last frame
                angles[0] = previous_angles[-1]
            for i in range(1, len(group)):
                if held[i]:
                    angles[i] = angles[i - 1]
            previous_angles = angles
            row = {
                "schema": SCHEMA, FIELD: SCENE_CHUNK, "lines": lines, "opens_on_previous_tail": k > 1 and not own_keyframe,
                "chain_id": chain_id, "chunk_index": k, "chunk_count": len(parts),
                "shot_ids": [str(s["shot_id"]) for s in group],
                "seconds": group_secs, "starts": starts,
                "content_seconds": content, "request_seconds": request_seconds(content),
                "scene_ids": list(dict.fromkeys(shot_scene(s) for s in group)),
                "location_id": shot_location(group[0]),
                "angles": angles,
                "blocking_order": order,
                **({HELD_FIELD: held} if any(held) and not exchange else {}),
                **({"time_cuts": time_cuts} if time_cuts else {}),
            }
            if own_keyframe:
                row["own_keyframe"] = True
                row["own_keyframe_reason"] = own_reason
            if exchange:
                row[EXCHANGE_FIELD] = True
                row["exchange_policy"] = EXCHANGE_POLICY
                row["exchange_start"] = ("OWN_KEYFRAME" if k == 1 else
                                         "MOMENT_BEFORE_KEYFRAME" if own_keyframe else "PREVIOUS_EXCHANGE_TAIL")
                prop_state = states[idx[-1]] if idx and idx[-1] < len(states) else {}
                if prop_state:
                    row["prop_states"] = dict(prop_state)
                if long_take:
                    # the folding props' state on the first frame (the end state can differ inside a long take)
                    before = states[idx[0] - 1] if idx and 0 < idx[0] <= len(states) else {}
                    row[LONG_TAKE_FIELD] = {
                        "policy": LONG_TAKE_POLICY, "beats": len(long_take["beats"]), "segments": segments,
                        "close": any(s["kind"] == SEGMENT_CLOSE for s in segments),
                        **({"prop_states_start": dict(before)} if before else {})}
            rows.append(row)
    if fights:
        plan_action_coverage(rows, shots)
    return rows


# =========================================================================== START_FRAME_CAST_V1
#: Owner 2026-12-09 (Mac line L03 E02, "trade a little cost for readability"): VU-003 opened on VU-002's tail (Graziana,
#: Gunnar) for Santos -> Diego and H3 gave Crusher Gunnar's face; VU-006 opened on Raul + Crusher for Gunnar's line and
#: Raul became "Gunnar"; S01-01 opened on six people.  H3 trusts the picture over the face plates: when the frame it
#: starts on shows other people than the ones the unit needs, it turns the person in the frame into the new character.
#: Such a unit of a fight scene gets its own "moment before the move" keyframe (~6-11 credits) instead of the tail.
#: The people a frame of a fight unit SHOWS: an exchange frames its pair (ACTION_COVERAGE_V1 two-shot); a crowd is more
#: than the pair and one more.
CROWDED_FRAME_PEOPLE = 3
TAIL_CAST_CHANGE = "TAIL_SHOWS_OTHER_CAST"
TAIL_CROWDED = "CROWDED_TAIL"


def framed_people(group: list[dict[str, Any]], exchange: bool, *, at_end: bool) -> list[str]:
    """The people a fight unit's frame shows at its end (``at_end``) or its start: an exchange its pair, any other unit
    the people of its last / first shot."""
    if exchange:
        pair = exchange_pair(group)
        if pair:
            return pair
    shot = group[-1] if at_end else group[0]
    return shot_people(shot) if group else []


def tail_start_refusal(previous: list[dict[str, Any]], previous_exchange: bool, group: list[dict[str, Any]],
                       exchange: bool) -> str:
    """'' when a fight-scene unit may open on the previous unit's real tail; else why it gets its own keyframe:
    TAIL_SHOWS_OTHER_CAST -- someone the unit needs at its start is not in the tail while the tail shows someone the
    unit does not use (the swap H3 makes); CROWDED_TAIL -- an exchange would open on more than CROWDED_FRAME_PEOPLE."""
    if not previous or not group:
        return ""
    tail = framed_people(previous, previous_exchange, at_end=True)
    needed = framed_people(group, exchange, at_end=False)
    unit_people: set[str] = set()
    for shot in group:
        unit_people |= set(shot_people(shot))
    if tail and needed and set(needed) - set(tail) and set(tail) - unit_people:
        return TAIL_CAST_CHANGE
    if exchange and len(tail) > CROWDED_FRAME_PEOPLE:
        return TAIL_CROWDED
    return ""


# =========================================================================== ACTION_COVERAGE_V1
#: Owner 2026-12-09 (Mac line L03 E02 gunfight clip): "real action now, but the camera is stiff and a viewer cannot
#: follow who does what to whom".  Every exchange was a tight single on one actor, thrower and target never shared a
#: frame, nothing established the room and the camera held one framing.  Fight-coverage practice (geography-first
#: coverage -- The Raid / John Wick / Hong Kong 分段拍摄 -- not fast tight cutting; wide -> medium -> close opening
#: ladder; one exchange = wind-up -> contact -> reaction in one two-shot; re-establish the space every 10-15 s and
#: after a repositioning; hold the 180-degree line; stop-hit-stop rhythm; camera moves that follow the attack from
#: origin to target; push-in on the decisive impact) mapped onto the 4 s single-exchange H3 units.  Kind-agnostic:
#: the same grammar for firearm, blade / sword, hand-to-hand, thrown and energy / spell exchanges; only the
#: motivated move follows the kind.  Pure planning words in the prompt: no image, no credit, no gate.
COVERAGE_POLICY = "ACTION_COVERAGE_V1"
COVERAGE_FIELD = "coverage"
#: re-establish the room when this many seconds of exchanges ran since the last wide (10-15 s practice)
REESTABLISH_SECONDS = 12.0
#: stop-hit-stop: after this many consecutive fast exchanges the next one ends on a breath
FAST_RUN_MAX = 3
LADDER_ESTABLISH = "ESTABLISH"
LADDER_REESTABLISH = "REESTABLISH"
LADDER_EXCHANGE = "EXCHANGE"
LADDER_RESOLUTION = "RESOLUTION"
SIDE_LEFT, SIDE_RIGHT = "left", "right"


def exchange_pair(shots: list[dict[str, Any]]) -> list[str]:
    """[actor, receiver] of an exchange (receiver may be missing): the subject of its first beat that acts on a named
    person and that person; else the first beat's subject with its first listener / other person on screen."""
    if not shots:
        return []
    people: list[str] = []
    for shot in shots:
        people += [c for c in shot_people(shot) if c not in people]
    fallback: list[str] = []
    named: list[tuple[int, int, list[str]]] = []
    for index, shot in enumerate(shots):  # beats that act ON someone (L03 E02 VU-003: Diego's run, then Santos' throw)
        action = _shot_action(shot)
        actor = str(action.get("subject_id") or action.get("initiator_entity_id") or "") or (
            shot_people(shot)[0] if shot_people(shot) else "")
        if not actor:
            continue
        receiver = _named_receiver(shot, actor)
        lead = _impact_clause_actor(shot, actor)
        if lead:  # the contact is another person's clause of the same written line (L03 E03 S01-13)
            named.append((-2, index, [lead, actor]))
            continue
        if receiver:
            named.append((-_impact_score(shot), index, [actor, receiver]))
            continue
        if not fallback:
            listener = next((str(c) for c in action.get("listener_reaction_by") or [] if str(c) != actor
                             and str(c) in people), "")
            other = listener or next((c for c in people if c != actor), "")
            fallback = [actor] + ([other] if other else [])
    if named:
        # the beat with the contact leads (Mac line L03 E03 VU-010: 「Crusher 弯腰够枪；Graziana 连开两枪打在他胸口」
        # was framed "from Crusher into Graziana" off the reach, the shooter and the man shot reversed)
        return sorted(named, key=lambda row: (row[0], row[1]))[0][2]
    return fallback


def _impact_clause_actor(shot: dict[str, Any], actor: str) -> str:
    """Another on-screen person who opens the clause (。；) of this shot that lands the hit, when the shot's own
    subject's clause does not (「Crusher 弯下腰去够枪；Graziana 的右手…连开两枪，两枪都打在 Crusher 胸口」: the
    contact is Graziana's); '' otherwise."""
    module = _action_kinds()
    if module is None:
        return ""
    text = str(_shot_action(shot).get("primary_action") or "")
    clauses = [c.strip() for c in re.split(r"[；;。]", text) if c.strip()]
    if len(clauses) < 2:
        return ""
    names: dict[str, str] = {}
    for row in _spec(shot).get("cast") or []:
        cid = str((row or {}).get("character_id") or "")
        full = str((row or {}).get("character") or "").strip()
        for key in {full, full.split(" ")[0]} if full else set():
            if key:
                names[key] = cid
    try:
        if module.has_hit(clauses[0]) or set(module.classify(clauses[0], fight=True)) & {"firearm", "blade", "thrown"}:
            return ""
        for clause in clauses[1:]:
            who = next((cid for key, cid in sorted(names.items(), key=lambda kv: -len(kv[0]))
                        if clause.startswith(key)), "")
            if who and who != actor and module.has_hit(clause):
                return who
    except Exception:  # noqa: BLE001
        return ""
    return ""


def _impact_score(shot: dict[str, Any]) -> int:
    """2 = the beat lands a hit on a body, 1 = an impact move (shot, blow, cut, spell), 0 = anything else."""
    module = _action_kinds()
    if module is None:
        return 0
    action = _shot_action(shot)
    text = " ".join(str(action.get(k) or "") for k in ("primary_action", "completion_state"))
    try:
        if module.has_hit(text):
            return 2
        return 1 if set(module.classify(text, fight=True)) & set(module.IMPACT_KINDS) else 0
    except Exception:  # noqa: BLE001
        return 0


def _named_receiver(shot: dict[str, Any], actor: str) -> str:
    """The person an action is done to: the declared target / patient, else the first other on-screen person the
    writer's action text names (L03 E02 VU-001: "Crusher ... flings a handgun ..., Gunnar ... catches it")."""
    action = _shot_action(shot)
    creatures = chunk_creatures([shot])  # CREATURE_PLATE_V1: the carded beast can be the one hit
    for key in ("target_entity_id", "patient_id"):
        value = str(action.get(key) or "")
        if (value.startswith("CHAR-") or value in creatures) and value != actor:
            return value
    text = " ".join(str(action.get(k) or "") for k in ("primary_action", "business_en", "action_en"))
    best: tuple[int, str] = (10 ** 9, "")
    for row in _spec(shot).get("cast") or []:
        cid = str((row or {}).get("character_id") or "")
        if not cid or cid == actor:
            continue
        names = {str(row.get("character") or "").strip()}
        names |= {n.split()[0] for n in names if " " in n}
        for name in (n for n in names if len(n) >= 2):
            at = text.find(name)
            if 0 <= at < best[0]:
                best = (at, cid)
    return best[1]


def scene_screen_sides(pairs: list[list[str]]) -> dict[str, str]:
    """The 180-degree line of one fight scene: {character_id: left | right} for its two principals.  The person who
    takes part in most exchanges is the screen-left anchor; their most frequent opponent is screen-right.  Derived
    once per scene from the staging of its exchanges and carried by every unit (a deliberate crossing is the writer's
    to stage, never the camera's).  Ties go to the one who initiates more exchanges (the protagonist side)."""
    count: dict[str, int] = {}
    acts: dict[str, int] = {}
    for pair in pairs:
        for cid in pair:
            count[cid] = count.get(cid, 0) + 1
        if pair:
            acts[pair[0]] = acts.get(pair[0], 0) + 1
    if not count:
        return {}
    # CREATURE_SIDE_V1 (Mac line L01 E02, 2026-12-09): the gate monster is in every exchange, so it became the
    # screen-left anchor and every prompt said "the beast's side left, Jun Lichen's right" against the keyframes'
    # axis (people left, the beast right).  A person anchors the line; a creature / prop is the opposite side.
    people = [c for c in count if str(c).startswith("CHAR-")]
    pool = people or list(count)
    first = sorted(pool, key=lambda c: (-count[c], -acts.get(c, 0),
                                        next(i for i, p in enumerate(pairs) if c in p)))[0]
    against: dict[str, int] = {}
    for pair in pairs:
        if first in pair:
            for cid in pair:
                if cid != first:
                    against[cid] = against.get(cid, 0) + 1
    if not against:
        return {first: SIDE_LEFT}
    second = sorted(against, key=lambda c: (-against[c], -count.get(c, 0)))[0]
    return {first: SIDE_LEFT, second: SIDE_RIGHT}


#: CUT_ON_ACTION_V1 (owner 2026-12-09, "two cameras on the same fight"): a continuing exchange opens on the previous
#: unit's motion (a frame before its freeze, never the frozen last frame or a posed stance) and cuts at once to a
#: second camera, so the cut sits inside the motion.  The S7 side (trim of the previous unit to that frame, the head
#: up to the in-clip cut) reads ``real_final_frames/<unit>.motion_tail.json``.
CUT_ON_ACTION_POLICY = "CUT_ON_ACTION_V1"
CUT_ON_ACTION_FIELD = "cut_on_action"
#: the second camera of consecutive continuing exchanges, in turn ({a} actor, {b} receiver); all on the same side of
#: the 180-degree line (the screen direction sentence stays)
CUT_ANGLES = ("low and close beside {b}", "over {a}'s shoulder toward {b}", "square from the side of the gap between them")


#: the writer's own screen side for a person (「@站位 Graziana=画面左，…」, "frame left"): it wins over the derived one
_AUTHORED_SIDE = re.compile(r"画面(?P<zh>左|右)|画(?P<zh2>左|右)侧|\b(?:screen|frame)[- ](?P<en>left|right)\b", re.I)


def authored_screen_sides(derived: dict[str, str], shots: list[dict[str, Any]]) -> dict[str, str]:
    """The scene's sides with the writer's explicit screen side applied (Mac line L03 E03: the dispatch put Graziana
    left and Crusher right, the derived axis flipped it).  Read from the people's start ``where`` in the shots'
    continuity; one authored side puts the other principal opposite.  ``derived`` unchanged without one."""
    authored: dict[str, str] = {}
    for shot in shots:
        people = ((_cont(shot).get("people") or {}) if isinstance(_cont(shot).get("people"), dict) else {})
        for cid, row in people.items():
            where = str((row or {}).get("where") or "") if isinstance(row, dict) else str(row or "")
            m = _AUTHORED_SIDE.search(where)
            if m and cid not in authored:
                word = (m.group("zh") or m.group("zh2") or m.group("en") or "").lower()
                authored[cid] = SIDE_LEFT if word in ("左", "left") else SIDE_RIGHT
    if not authored:
        return derived
    out = dict(derived)
    principals = list(derived)
    for cid, side in authored.items():
        out[cid] = side
        for other in principals:
            if other != cid and other not in authored:
                out[other] = SIDE_RIGHT if side == SIDE_LEFT else SIDE_LEFT
    return out


def plan_action_coverage(rows: list[dict[str, Any]], shots: list[dict[str, Any]]) -> None:
    """Stamp ``coverage`` on every movement-exchange row of a fight chain (in place): the exchange pair, the scene's
    screen sides, the ladder step (ESTABLISH the room on the scene's first exchange, REESTABLISH after
    REESTABLISH_SECONDS of exchanges or when the cast moves to a new pair, RESOLUTION on its last exchange), the
    people of the frame it opens on when that is the previous unit's tail (the hand-off the camera must connect), and
    the stop-hit-stop breath after FAST_RUN_MAX fast exchanges."""
    by_id = {str(s.get("shot_id")): s for s in shots if isinstance(s, dict)}
    chains_rows: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        chains_rows.setdefault(str(row.get("chain_id")), []).append(row)
    for chain_rows in chains_rows.values():
        exchanges = [r for r in chain_rows if r.get(EXCHANGE_FIELD)]
        if not exchanges:
            continue
        pairs = [exchange_pair([by_id[s] for s in r["shot_ids"] if s in by_id]) for r in exchanges]
        sides = authored_screen_sides(scene_screen_sides([p for p in pairs if p]),
                                      [by_id[s] for r in chain_rows for s in r["shot_ids"] if s in by_id])
        since_wide = 0.0
        fast_run = 0
        cut_run = 0
        previous: dict[str, Any] | None = None
        previous_pair: list[str] = []
        for row in chain_rows:
            if not row.get(EXCHANGE_FIELD):
                if previous is not None and row.get("opens_on_previous_tail"):
                    last = by_id.get(str((previous.get("shot_ids") or [""])[-1])) or {}
                    row["tail_people"] = shot_people(last)
                since_wide += float(row.get("content_seconds") or 0.0)
                fast_run = 0
                previous = row
                continue
            pair = pairs[exchanges.index(row)]
            tail_people: list[str] = []
            if previous is not None and row.get("opens_on_previous_tail"):
                last = by_id.get(str((previous.get("shot_ids") or [""])[-1])) or {}
                tail_people = shot_people(last)
            new_pair = bool(previous_pair) and not (set(pair) & set(previous_pair))
            if row is exchanges[0]:
                ladder = LADDER_ESTABLISH
            elif row is exchanges[-1] and len(exchanges) > 1:
                ladder = LADDER_RESOLUTION
            elif since_wide >= REESTABLISH_SECONDS or (new_pair and not (set(tail_people) & set(pair))):
                ladder = LADDER_REESTABLISH
            else:
                ladder = LADDER_EXCHANGE
            if ladder in (LADDER_ESTABLISH, LADDER_REESTABLISH):
                since_wide = 0.0
            fast_run += 1
            breath = fast_run >= FAST_RUN_MAX and ladder != LADDER_RESOLUTION
            if breath:
                fast_run = 0
            row[COVERAGE_FIELD] = {
                "policy": COVERAGE_POLICY, "ladder": ladder, "pair": pair,
                "sides": {c: s for c, s in sides.items()},
                "tail_people": tail_people,
                "handoff": [c for c in tail_people if c not in pair],
                "breath_after": breath,
            }
            # CUT_ON_ACTION_V1: an exchange that carries the previous exchange's fight on (same people, real tail) is
            # the same fight seen by a second camera -- it opens mid-move on the previous unit's motion frame
            # (S6 motion tail) and cuts at once to another angle on the same side of the line
            if previous is not None and previous.get(EXCHANGE_FIELD) and row.get("opens_on_previous_tail") \
                    and set(pair) & set(previous_pair):
                row[COVERAGE_FIELD][CUT_ON_ACTION_FIELD] = {
                    "policy": CUT_ON_ACTION_POLICY, "angle": CUT_ANGLES[cut_run % len(CUT_ANGLES)],
                    "previous_shot_id": str((previous.get("shot_ids") or [""])[-1])}
                cut_run += 1
            else:
                cut_run = 0
            since_wide += float(row.get("content_seconds") or 0.0)
            previous = row
            previous_pair = pair


# =========================================================================== MOVEMENT_EXCHANGE_V1
#: Mac lab A/B 2026-12-08 (L02 E02 sword duel, ``NALU短剧工作文件/评审与测试/Mac多线测试_成片/H3动作提示词AB``):
#: a short, motion-first, single-exchange prompt on a "moment before the move" start frame rendered 3/3 beats
#: (the long preservation-heavy multi-shot unit 1/3), prop / mask errors ~0.5/3 (3/3), motion share 40-60 % (30-35 %).
EXCHANGE_POLICY = "MOVEMENT_EXCHANGE_V1"
EXCHANGE_FIELD = "movement_exchange"
#: ``off`` keeps every fight shot inside the 10-15 s chunks (the pre-A/B behaviour)
EXCHANGE_ENV = "NALU_H3_MOVEMENT_EXCHANGE"
#: one exchange = one H3 call of 4 s: in the A/B every clip's motion sat in its first 2.5-3 s and H3 froze into a
#: held bind after the first contact (the 6 s clips were half freeze), so 4 s = wind-up 0-0.5 s, contact ~1.2 s,
#: consequence to ~3 s, ~1 s cutting handle; 5 s would only buy more freeze
EXCHANGE_SECONDS = 4
#: owner 2026-12-09 (Mac clips): units opened on a posed stance or a look into the lens, H3's pre-motion settle -- an
#: exchange is already moving on its first frame (the cut lands inside the motion) and nobody looks at the camera
EXCHANGE_IN_MOTION = ("Already in motion on the very first frame: no settling, no held pose, no pause before the move; "
                      "nobody looks at the camera.")
#: the A/B cap (1200) plus the in-motion sentence, so it never costs the location or motion words.  #552 grew it by
#: 130 for ROOM_FROM_STILL_V1 / NO_RETURN_TO_START_V1 and the room's tone words ("night, clear weather, palette of
#: black and cold blue-gray stone") came back into the prompts, pushing H3 toward moonlight -- reverted (2026-12-09)
EXCHANGE_PROMPT_MAX = 1200 + len(EXCHANGE_IN_MOTION) + 1
#: ACTION_COVERAGE_V1 (2026-12-09): the coverage camera paragraph (two-shot, motivated move, screen direction,
#: establishing / hand-off) is longer than the old one-line camera; the cap grows by exactly that difference (at most
#: this much), so every other part -- above all the written motion -- is kept or cut exactly as before
COVERAGE_CAMERA_MAX_EXTRA = 600
#: an engine-split beat inside one exchange never plays shorter than the S7 minimum shot (s7_edit_invariants)
EXCHANGE_MIN_BEAT_SECONDS = 1.2
#: writer beat tags of a silent movement shot in a fight scene (#攻击 / #爽点:CONFRONTATION ...)
MOVE_ROLES = frozenset({"ATTACK", "PAYOFF", "CONFRONTATION", "CLIMAX", "ACTION", "CHASE"})


def exchange_active(environ: dict[str, str] | None = None) -> bool:
    value = str((environ if environ is not None else os.environ).get(EXCHANGE_ENV) or "").strip().lower()
    return value not in {"off", "0", "false", "no", "legacy"}


def exchange_beat_seconds(beat: dict[str, Any]) -> float | None:
    """Seconds of one beat of an ENGINE-split exchange (ACTION_BEATS_V1 ``source: engine_split``, ``of`` > 1): the
    exchange's 4 s shared out evenly (0.1 s grid, earlier beats get the remainder, never below 1.2 s).  None for a
    writer-authored beat (it is a whole exchange of its own) or a beat without a split."""
    try:
        of, index = int(beat.get("of") or 1), int(beat.get("index") or 1)
    except (TypeError, ValueError):
        return None
    if of < 2 or str(beat.get("source") or "") != "engine_split" or not 1 <= index <= of:
        return None
    group, position = _exchange_slot(of, index)
    if group < 2:
        return None  # a lone beat of a long line keeps its own time (it is an exchange of its own)
    tenths = int(EXCHANGE_SECONDS * 10)
    base = max(int(EXCHANGE_MIN_BEAT_SECONDS * 10), tenths // group)
    extra = max(0, tenths - base * group)
    return round((base + (1 if position <= extra else 0)) / 10, 1)


def _clip_clause(text: str, limit: int) -> str:
    """``text`` cut to at most ``limit`` characters on a clause boundary (a comma / semicolon), else on a word
    boundary, never mid-word and never ending on a dangling article / preposition (Mac line L03 E02: the tight
    exchange setting line ended "with a liquor cabinet besi" and "in the foreground a")."""
    text = str(text or "").strip()
    if len(text) <= limit:
        return text
    head = text[:limit]
    cut = max(head.rfind(","), head.rfind(";"))
    head = head[:cut] if cut >= 12 else head.rsplit(" ", 1)[0]
    words = head.rstrip(" ,;").split(" ")
    while len(words) > 2 and words[-1].lower() in _DANGLING_WORDS:
        words.pop()
    return " ".join(words).rstrip(" ,;")


_DANGLING_WORDS = {"a", "an", "the", "with", "and", "of", "in", "on", "at", "to", "by", "beside", "behind", "its",
                   "their", "his", "her", "from", "into", "for", "or"}


#: at most this many engine-split beats make one exchange (the move and the answer it meets: ONE contact); a longer
#: line is several.  Owner 2026-12-09 (Mac line L03 E02 VU-003 packed rise / throw / aim in one 4 s unit and H3 played
#: only the first contact): 3 -> 2, so a third beat (the counter, the second contact) is an exchange of its own.
EXCHANGE_MAX_BEATS = 2


def _exchange_sizes(of: int) -> list[int]:
    """How the ``of`` beats of one written line fall into exchanges of <= 2 (3 -> 2+1, 4 -> 2+2, 5 -> 2+2+1)."""
    parts = max(1, math.ceil(of / EXCHANGE_MAX_BEATS))
    return [of // parts + (1 if k < of % parts else 0) for k in range(parts)]


def _exchange_slot(of: int, index: int) -> tuple[int, int]:
    """(size of the exchange holding beat ``index`` of ``of``, its 1-based position inside it)."""
    at = 0
    for size in _exchange_sizes(of):
        if index <= at + size:
            return size, index - at
        at += size
    return 1, 1


def _shot_action(shot: dict[str, Any]) -> dict[str, Any]:
    action = _spec(shot).get("action")
    return action if isinstance(action, dict) else {}


def _non_action_shot(shot: dict[str, Any]) -> bool:
    spec = _spec(shot)
    role = str(spec.get("beat_role") or "").upper()
    return bool(shot_dialogue(shot)) or role in {"REACTION", "INSERT", "MUSIC_PASSAGE", "LINE"} or \
        (_cont(shot).get("key_moment") or {}).get("role") == "POV_INSERT"


def is_fight_shot(shot: dict[str, Any]) -> bool:
    """A silent shot that is a fight move: an ACTION_BEATS_V1 beat, or a move the ACTION_KINDS_V1 layer classifies
    (blade, thrown, hand-to-hand, firearm, energy) from the writer's own words."""
    if _non_action_shot(shot):
        return False
    action = _shot_action(shot)
    if _fight_beat(action):
        return True
    module = _action_kinds()
    if module is None:
        return False
    try:
        return bool(set(module.classify(str(action.get("primary_action") or ""))) & set(module.IMPACT_KINDS))
    except Exception:  # noqa: BLE001
        return False


def fight_scene_ids(shots: list[dict[str, Any]]) -> set[str]:
    return {shot_scene(s) for s in shots if is_fight_shot(s)}


def is_movement_shot(shot: dict[str, Any], fights: set[str] | None = None) -> bool:
    """A movement beat: a fight move (:func:`is_fight_shot`), or -- inside a fight scene -- a silent action shot (an
    untagged one, or one the writer tagged attack / payoff: the vault onto the steps, the leap onto the wall)."""
    if is_fight_shot(shot):
        return True
    if _non_action_shot(shot) or shot_scene(shot) not in (fights or set()):
        return False
    role = str(_spec(shot).get("beat_role") or "").upper()  # the editorial copy may not carry the writer's tag
    return (not role or role in MOVE_ROLES) and bool(str(_shot_action(shot).get("primary_action") or "").strip())


def _same_exchange(a: dict[str, Any], b: dict[str, Any]) -> bool:
    """Two consecutive beats the engine split from ONE written line (strike / block / bind) are one exchange."""
    ba = _shot_action(a).get("action_beat") if isinstance(_shot_action(a).get("action_beat"), dict) else {}
    bb = _shot_action(b).get("action_beat") if isinstance(_shot_action(b).get("action_beat"), dict) else {}
    if not (ba and bb) or not (str(ba.get("source")) == str(bb.get("source")) == "engine_split") or \
            ba.get("line_no") != bb.get("line_no") or shot_scene(a) != shot_scene(b) or \
            int(bb.get("index") or 0) != int(ba.get("index") or 0) + 1:
        return False
    try:
        of = int(ba.get("of") or 1)
        _, position = _exchange_slot(of, int(bb.get("index") or 0))
    except (TypeError, ValueError):
        return False
    return position > 1  # the next beat opens a new exchange when the line holds more than three


def exchange_parts(chain: list[dict[str, Any]], secs: list[float], fights: set[str]
                   ) -> tuple[list[list[int]], set[int]]:
    """(parts, exchange part indexes): every movement exchange of the chain is a part of its own (one shot, or the
    engine-split beats of one written line); the runs between them are partitioned by :func:`plan_chain`."""
    parts: list[list[int]] = []
    exchanges: set[int] = set()
    run: list[int] = []

    def flush() -> None:
        if run:
            sub = plan_chain([chain[i] for i in run], [secs[i] for i in run], max_shots=max_shots_per_unit())
            parts.extend([[run[j] for j in p] for p in sub])
            run.clear()

    i = 0
    while i < len(chain):
        if not is_movement_shot(chain[i], fights):
            run.append(i)
            i += 1
            continue
        flush()
        group = [i]
        while i + 1 < len(chain) and _same_exchange(chain[i], chain[i + 1]):
            i += 1
            group.append(i)
        exchanges.add(len(parts))
        parts.append(group)
        i += 1
    flush()
    return parts, exchanges


# =========================================================================== LONG_TAKE_FIGHT_V1
#: Mac lab A/B 2026-12-09 (L02 E04 VU-005..008, ``NALU短剧工作文件/评审与测试/Mac多线测试_成片/H3长镜头时间码AB/结论.md``):
#: one 15 s H3 take with contiguous ``[Xs-Ys]`` segments (B15) held ONE room the whole time, played 4/4 scripted beats,
#: kept both fighters side-on in frame and read best -- against the 4 s exchange chain (A: a freeze every 4 s, a seam
#: per exchange) and the intern's six-part 8 s with hard cuts to 100 mm / 18 mm (C: the hard cut re-built the room).
#: Same price per second.  Consecutive exchanges that continue one fight (the next would open on the previous tail)
#: become one long unit of 2-4 exchange beats; the 4 s exchange stays for a lone exchange and behind the switch.
LONG_TAKE_POLICY = "LONG_TAKE_FIGHT_V1"
LONG_TAKE_FIELD = "long_take"
#: ``off`` keeps every exchange its own 4 s call (MOVEMENT_EXCHANGE_V1 as before)
LONG_TAKE_ENV = "NALU_H3_LONG_TAKE_FIGHT"
#: seconds budget: an opening that is already moving (B15 lost 3 s to a bind at 0 s), ~3 s per exchange beat (B15:
#: every 3 s segment played its move), a 2 s push-in close on the run's last unit; H3's maximum is 15 s
LONG_TAKE_OPEN_SECONDS = 1
LONG_TAKE_BEAT_SECONDS = 3
LONG_TAKE_CLOSE_SECONDS = 2
#: H3_SIX_SECTION_V1: two actions in 8 s were filmed as a held pose and one slow sweep (L02 E06 VU-003, 2026-12-15);
#: a two-action clip is 1 s of wind-up and 2 s an action, 5 s in all, without the 2 s close
SIX_SECTION_BEAT_SECONDS = 2
LONG_TAKE_MAX_BEATS = 4
LONG_TAKE_MIN_BEATS = 2
SEGMENT_OPEN, SEGMENT_BEAT, SEGMENT_CLOSE = "OPEN", "BEAT", "CLOSE"
#: the take index of a long unit (number of its clips parked for a redo, stamped by the S5 task build): take k >= 1
#: changes the camera words and the segment timing, never an identical resubmission
LONG_TAKE_TAKE_FIELD = "h3_take_index"


def long_take_active(environ: dict[str, str] | None = None) -> bool:
    value = str((environ if environ is not None else os.environ).get(LONG_TAKE_ENV) or "").strip().lower()
    return value not in {"off", "0", "false", "no", "legacy"}


def six_section_planning(shots: list[dict[str, Any]]) -> Any:
    """The H3_SIX_SECTION_V1 module when this episode is planned for model-written prompts, else None."""
    try:
        try:
            from tools import h3_six_section as _six  # noqa: PLC0415
        except ModuleNotFoundError:  # pragma: no cover - flat sys.path deployments
            import h3_six_section as _six  # type: ignore  # noqa: PLC0415
        if not _six.writer():
            return None
        episode = str((shots[0] if shots else {}).get("shot_id") or "").split("-", 1)[0]
        return _six if _six.episode_planning(episode) else None
    except Exception:  # noqa: BLE001 -- planning as before
        return None


def _six_writes_fights(six: Any, shots: list[dict[str, Any]]) -> bool:
    """False with the writer off and for a new series' ``auto``: its fight clips stay the LONG_TAKE_FIGHT_V1 ones."""
    return six is not None and six.fights_planned(str((shots[0] if shots else {}).get("shot_id") or "").split("-", 1)[0])


def six_section_fight_seconds(shots: list[dict[str, Any]], *, language: str = "zh") -> dict[str, float]:
    """{shot id: its seconds in a fight clip} of an episode planned for model-written prompts, whose fight clips are
    shorter than the shots' natural times; {} for every other episode.  The S1 runtime estimate reads it, so the script
    is written to the episode's target."""
    if not _six_writes_fights(six_section_planning(shots), shots):
        return {}
    try:
        return {sid: float(sec) for row in plan_chunks(shots, language=language) if row.get(EXCHANGE_FIELD)
                for sid, sec in zip(row["shot_ids"], row["seconds"])}
    except Exception:  # noqa: BLE001 -- the natural times
        return {}


def long_take_sizes(beats: int, most: int = LONG_TAKE_MAX_BEATS) -> list[int]:
    """How a run of ``beats`` continuing exchanges falls into long units of <= 4 (as even as possible): 2 -> [2],
    4 -> [4], 5 -> [3, 2], 6 -> [3, 3], 7 -> [4, 3], 9 -> [3, 3, 3].  A lone exchange stays a 4 s exchange ([1])."""
    if beats <= 1:
        return [max(0, beats)]
    units = math.ceil(beats / most)
    return [beats // units + (1 if k < beats % units else 0) for k in range(units)]


def long_take_seconds(beats: int, *, close: bool) -> int:
    """The request seconds of a long unit of ``beats`` exchange beats (<= 15)."""
    total = LONG_TAKE_OPEN_SECONDS + LONG_TAKE_BEAT_SECONDS * beats
    if close and total + LONG_TAKE_CLOSE_SECONDS <= PROVIDER_MAX_SECONDS:
        total += LONG_TAKE_CLOSE_SECONDS
    return min(PROVIDER_MAX_SECONDS, total)


def long_take_segments(groups: list[list[str]], *, close: bool,
                       beat_seconds: int = LONG_TAKE_BEAT_SECONDS) -> list[dict[str, Any]]:
    """Contiguous ``[t0, t1)`` segments of one long unit (integer seconds from 0): OPEN, one BEAT per exchange (its
    shot ids), CLOSE when ``close`` fits the 15 s.  The OPEN segment is the first beat's wind-up, already moving."""
    segments = [{"kind": SEGMENT_OPEN, "t0": 0, "t1": LONG_TAKE_OPEN_SECONDS, "shot_ids": list(groups[0])}]
    at = LONG_TAKE_OPEN_SECONDS
    for group in groups:
        segments.append({"kind": SEGMENT_BEAT, "t0": at, "t1": at + beat_seconds, "shot_ids": list(group)})
        at += beat_seconds
    if close and at + LONG_TAKE_CLOSE_SECONDS <= PROVIDER_MAX_SECONDS:
        segments.append({"kind": SEGMENT_CLOSE, "t0": at, "t1": at + LONG_TAKE_CLOSE_SECONDS,
                         "shot_ids": list(groups[-1])})
    return segments


def long_take_shot_seconds(groups: list[list[int]], segments: list[dict[str, Any]],
                           beat_seconds: int = LONG_TAKE_BEAT_SECONDS) -> list[float]:
    """Seconds per shot of a long unit (shot order): each beat's seconds shared by its shots, the opening added to the
    first shot and the close to the last -- they sum to the request seconds."""
    out: list[float] = []
    for group in groups:
        tenths = beat_seconds * 10
        out += [(tenths // len(group) + (1 if k < tenths % len(group) else 0)) / 10 for k in range(len(group))]
    out[0] += sum(s["t1"] - s["t0"] for s in segments if s["kind"] == SEGMENT_OPEN)
    out[-1] += sum(s["t1"] - s["t0"] for s in segments if s["kind"] == SEGMENT_CLOSE)
    return [round(v, 1) for v in out]


def merge_long_takes(chain: list[dict[str, Any]], parts: list[list[int]], exchanges: set[int],
                     max_actions: int | None = None) -> tuple[list[list[int]], set[int], dict[int, dict[str, Any]]]:
    """LONG_TAKE_FIGHT_V1: (parts, exchange part indexes, {part index: {beats, close}}) with every run of
    consecutive exchanges that CONTINUE one fight merged into long units of 2-4 beats (:func:`long_take_sizes`).  An
    exchange continues the previous one when it would open on that exchange's real tail (no START_FRAME_CAST_V1
    refusal: same people, no crowd); a long unit never shows more people than one chunk may name (FACE_CAP_V1 with
    the creature slot).  A run of one stays a 4 s exchange.  ``max_actions`` (H3_SIX_SECTION_V1): a unit holds at most
    that many written actions (shots), so a longer fight becomes more, shorter clips."""
    runs: list[list[int]] = []
    for k, idx in enumerate(parts):
        if k not in exchanges:
            runs.append([k])
            continue
        if runs and runs[-1][-1] in exchanges and runs[-1][-1] == k - 1:
            previous = [chain[i] for i in parts[k - 1]]
            group = [chain[i] for i in idx]
            if not tail_start_refusal(previous, True, group, True):
                runs[-1].append(k)
                continue
        runs.append([k])
    out_parts: list[list[int]] = []
    out_exchanges: set[int] = set()
    long_beats: dict[int, dict[str, Any]] = {}
    def people_of(members: list[int]) -> tuple[set[str], list[dict[str, Any]]]:
        shots = [chain[i] for k in members for i in parts[k]]
        people: set[str] = set()
        for shot in shots:
            people |= set(shot_people(shot))
        return people, shots

    # an exchange that alone shows more people than one call may name stays a 4 s exchange and splits the run
    split: list[list[int]] = []
    for run in runs:
        if run[0] not in exchanges:
            split.append(run)
            continue
        current: list[int] = []
        for k in run:
            people, shots = people_of([k])
            if len(people) > chunk_face_cap(shots):
                if current:
                    split.append(current)
                split.append([k])
                current = []
            else:
                current.append(k)
        if current:
            split.append(current)
    runs = split
    for run in runs:
        if run[0] not in exchanges or len(run) < LONG_TAKE_MIN_BEATS:
            for k in run:
                if k in exchanges:
                    out_exchanges.add(len(out_parts))
                out_parts.append(parts[k])
            continue
        at = 0
        sizes = long_take_sizes(len(run), min(LONG_TAKE_MAX_BEATS, max_actions or LONG_TAKE_MAX_BEATS))
        for n, size in enumerate(sizes):
            members = run[at:at + size]
            at += size
            people, shots = people_of(members)
            if len(members) < LONG_TAKE_MIN_BEATS or len(people) > chunk_face_cap(shots) \
                    or (max_actions and len(shots) > max_actions):
                for k in members:  # too many faces for one call: the exchanges stay 4 s calls
                    out_exchanges.add(len(out_parts))
                    out_parts.append(parts[k])
                continue
            out_exchanges.add(len(out_parts))
            # the close (push-in on both) ends the run's last unit; an earlier unit hands its motion to the next
            long_beats[len(out_parts)] = {"beats": [list(parts[k]) for k in members], "close": n == len(sizes) - 1}
            out_parts.append([i for k in members for i in parts[k]])
    return out_parts, out_exchanges, long_beats


#: the identity-sheet state of a character whose face is masked in a movement exchange (character_reference_sheet)
MASK_WORN_STATE = "MASK_WORN"


def masked_movement_characters(shots: list[dict[str, Any]]) -> dict[str, dict[str, str]]:
    """{character_id: {prop_id, name, name_en}} of everyone who wears a prop over the FACE (the ledger place
    "<name>.脸") in a movement exchange of these shots -- their H3 identity reference for those units should show the
    mask worn (A/B 2026-12-08: the sheet's mask hanging at the waist was drawn as a second mask)."""
    if not exchange_active():
        return {}
    fights = fight_scene_ids(shots)
    out: dict[str, dict[str, str]] = {}
    for shot in shots:
        if not is_movement_shot(shot, fights):
            continue
        names = {str(r.get("character") or "").strip(): str(r.get("character_id") or "")
                 for r in _spec(shot).get("cast") or [] if isinstance(r, dict)}
        rows = {str(r.get("prop_id") or ""): r for r in _held_rows(shot)}
        start = ((_cont(shot).get("state") or {}).get("start") or {})
        for pid, st in ((start.get("props") or {}) if isinstance(start.get("props"), dict) else {}).items():
            m = WORN_PLACE.match(str((st or {}).get("place") or ""))
            if not m or WORN_PART_EN.get(m.group("part")) != "face":
                continue
            cid = names.get(m.group("who").strip(), "")
            if cid and cid not in out:
                row = rows.get(str(pid)) or {}
                out[cid] = {"prop_id": str(pid), "name": str(row.get("name") or ""),
                            "name_en": _en(row.get("name_en")) or _en(row.get("what_en"))}
    return out


def mask_state_description(prop: dict[str, str]) -> str:
    """The S3 sheet-state words (Chinese, like the sheet prompt) of the masked identity variant."""
    name = prop.get("name") or "面具"
    return (f"脸上一直戴着{name}，面具完整遮住面部，只露出眼睛；全身只有这一个面具，腰间、手里和身上任何地方都不再另挂"
            f"或另拿第二个面具")


def chunk_face_people(shots: list[dict[str, Any]], cap: int = MAX_PEOPLE_PER_CHUNK) -> list[str]:
    """FACE_CAP_V1: the people of a chunk who get a face picture -- speakers, then the action's subject and target,
    then the rest in cast order -- at most ``cap`` (start + 3 faces + the location plate = 5 pictures).  A single shot
    the chunker cannot split may show more people; the rest are its background (no face, never a named subject)."""
    order: list[str] = []
    people: list[str] = []
    for shot in shots:
        people += [c for c in shot_people(shot) if c not in people]
    for shot in shots:
        if shot_dialogue(shot) and shot_speaker(shot) in people and shot_speaker(shot) not in order:
            order.append(shot_speaker(shot))
    for shot in shots:
        action = _shot_action(shot)
        for key in ("subject_id", "initiator_entity_id", "patient_id", "target_entity_id"):
            cid = str(action.get(key) or "")
            if cid in people and cid not in order:
                order.append(cid)
    order += [c for c in people if c not in order]
    return order[:cap]


#: CREATURE_PLATE_V1 (Mac line L01 E02, 2026-12-09): a carded creature (CAST_PROPS ``kind: CREATURE`` / ``ANIMAL``,
#: the gate beast "about three storeys tall") had no reference picture in its H3 units -- only CHAR-* faces were
#: bound -- so H3 invented a different monster in every unit.  One creature takes one picture slot of the <= 5
#: (start + faces + creature + room): the face cap of such a chunk is one lower.
CREATURE_KINDS = frozenset({"CREATURE", "ANIMAL"})
MAX_CREATURES_PER_CHUNK = 1


def _creature_row(row: Any) -> bool:
    return isinstance(row, dict) and (str(row.get("kind") or "").strip().upper() in CREATURE_KINDS
                                      or isinstance(row.get("creature_card"), dict))


def chunk_creatures(shots: list[dict[str, Any]]) -> list[str]:
    """The carded creatures visible in these shots (their prop ids; an action's actor / target first), at most
    :data:`MAX_CREATURES_PER_CHUNK`."""
    carded: list[str] = []
    for shot in shots:
        for row in _spec(shot).get("props") or []:
            pid = str(row.get("prop_id") or row.get("entity_id") or "") if isinstance(row, dict) else ""
            if pid and _creature_row(row) and pid not in carded:
                carded.append(pid)
    order: list[str] = []
    for shot in shots:
        action = _shot_action(shot)
        for key in ("initiator_entity_id", "subject_id", "target_entity_id", "patient_id"):
            value = str(action.get(key) or "")
            if value in carded and value not in order:
                order.append(value)
    order += [c for c in carded if c not in order]
    return order[:MAX_CREATURES_PER_CHUNK]


def face_cap_with_creatures(creatures: int) -> int:
    """FACE_CAP_V1 with CREATURE_PLATE_V1: 3 faces, fewer only when start + faces + creatures would pass MAX_PICTURES.
    CREATURE_FACE_SLOT_V1 (Mac line L01 E02, 2026-12-09): the card used to cost a face (3 -> 2), so the third
    disciple 云锦恒 -- named, locked in the keyframe, hit by the roar -- lost his identity picture and his line;
    start + 3 faces + the beast is exactly 5 pictures.  A present person's face goes before the location plate (the
    room plate is the one dropped, as for any full SCENE_CHUNK call)."""
    return max(1, min(MAX_PEOPLE_PER_CHUNK, MAX_PICTURES - 1 - creatures))


def chunk_face_cap(shots: list[dict[str, Any]]) -> int:
    """FACE_CAP_V1 with CREATURE_PLATE_V1 (see :func:`face_cap_with_creatures`)."""
    return face_cap_with_creatures(len(chunk_creatures(shots)))


def creature_rows(shots_or_specs: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """{prop_id: props row} of the carded creatures in these shots (or prompt specs)."""
    out: dict[str, dict[str, Any]] = {}
    for item in shots_or_specs:
        spec = _spec(item) if isinstance(item, dict) and "prompt_spec" in item else item
        for row in (spec or {}).get("props") or []:
            pid = str(row.get("prop_id") or row.get("entity_id") or "") if isinstance(row, dict) else ""
            if pid and _creature_row(row):
                out.setdefault(pid, row)
    return out


def creature_label(row: dict[str, Any] | None, fallback: str = "the creature") -> str:
    """A short English name of a creature card: its ``english_name``, else the head of its ``description_en``
    ("a four-legged beast about three storeys tall, ..." -> "the four-legged beast")."""
    row = row if isinstance(row, dict) else {}
    name = _en(row.get("english_name") or row.get("name_en"))
    if not name:
        desc = _en(row.get("description_en") or row.get("note"))
        head = re.split(r",|;|\s+(?:about|with|built|whose|that|which|in|of)\s+", desc, maxsplit=1)[0].strip()
        name = re.sub(r"^(?:a|an|the)\s+", "", head, flags=re.I) if head and len(head.split()) <= 5 else ""
    return f"the {name}" if name else fallback


#: HERO_PROP_PLATE_V1 (Mac line L02 E03, 2026-12-09): a signature weapon / mask with a LOCKED card (role PROP_REFERENCE,
#: bound to its PROP-* id) -- the card fills a picture slot left free after the faces, creature and room
PROP_PICTURE_ROLE = "PROP_REFERENCE"


def is_prop_picture(cid: str, role: str, creatures: dict[str, Any] | Iterable[str]) -> bool:
    return bool(cid) and cid not in creatures and (role == PROP_PICTURE_ROLE or cid.startswith(("PROP-", "OBJ-")))


def prop_picture_line(name: str, index: int, state: str = "") -> str:
    """'The folding fan from <Picture 4>: the same design, colour and size in every frame, closed.'"""
    name = _stateless(_noun_only(re.sub(r"^(?:a|an|the)\s+", "", (name or "prop").strip(), flags=re.I))) or "prop"
    word = {"open": "fully open", "closed": "closed"}.get(state, "")
    return (f"The {name} from <Picture {index}>: the same design, colour and size in every frame"
            + (f", {word} here" if word else "") + ".")


def background_sentence(labels: Iterable[str]) -> str:
    names = [n for n in labels if n]
    if not names:
        return ""
    who = ", ".join(names[:-1]) + f" and {names[-1]}" if len(names) > 1 else names[0]
    return (f"{who} stay in the background, small and soft-focus behind the people named above, faces turned away "
            "from the camera, never in the foreground")


def opens_on_own_keyframe(chunk: dict[str, Any] | None) -> bool:
    """A chunk that opens on its own keyframe: a chain's first chunk, or an exchange after a non-exchange chunk."""
    chunk = chunk if isinstance(chunk, dict) else {}
    return int(chunk.get("chunk_index") or 1) == 1 or bool(chunk.get("own_keyframe"))


#: a folding / lidded prop's state from the writer's words (the fan is open in the block, closed for the parry)
PROP_OPEN = re.compile(r"展开|打开|张开|撑开|抖开|开扇|(?:扇面|伞面)[^，。；]{0,3}(?:展|张|开)|"
                       r"\b(?:opens?|opened|snaps? open|flicks? open|unfurls?|spreads? (?:open|wide))\b", re.I)
PROP_CLOSE = re.compile(r"合扇|合拢|合上|合起|收扇|收拢|折起|收伞|"
                        r"\b(?:closes?|closed|snaps? shut|folds? (?:shut|closed|up))\b", re.I)
_FOLDING = re.compile(r"\b(?:fan|umbrella|parasol|book|box|chest|case|scroll|lid|lantern)\b", re.I)


def _held_rows(shot: dict[str, Any]) -> list[dict[str, Any]]:
    cont = _cont(shot)
    return [r for r in (cont.get("held") or []) + (cont.get("props") or []) if isinstance(r, dict)]


def exchange_prop_states(chain: list[dict[str, Any]]) -> list[dict[str, str]]:
    """The open / closed state of each folding prop (fan, umbrella, box ...) after every shot of the chain, carried
    from shot to shot: a clause that names the prop (its last character, 玉骨扇 -> 扇) and an open / close verb sets
    it; the English name's own adjective ("closed folding fan") is the state until the text changes it."""
    names: dict[str, tuple[str, str]] = {}
    for shot in chain:
        for row in _held_rows(shot):
            pid, zh = str(row.get("prop_id") or ""), str(row.get("name") or "").strip()
            en = _en(row.get("name_en")) or _en(row.get("what_en"))
            if pid and zh and _FOLDING.search(en) and pid not in names:
                names[pid] = (zh[-1], en)
    state: dict[str, str] = {}
    for pid, (_, en) in names.items():
        state[pid] = "open" if re.match(r"^(?:an?\s+|the\s+)?open", en, re.I) else \
            "closed" if re.match(r"^(?:an?\s+|the\s+)?(?:closed|folded)", en, re.I) else ""
    out: list[dict[str, str]] = []
    for shot in chain:
        action = _shot_action(shot)
        text = " ".join(str(action.get(k) or "") for k in ("primary_action", "completion_state"))
        for clause in re.split(r"[，,；;。.!！？?]", text):
            for pid, (key, _) in names.items():
                if key and key in clause:
                    opened, closed = PROP_OPEN.search(clause), PROP_CLOSE.search(clause)
                    if opened and (not closed or opened.start() > closed.start()):
                        state[pid] = "open"
                    elif closed:
                        state[pid] = "closed"
        out.append({k: v for k, v in state.items() if v})
    return out


def chunk_summary(rows: list[dict[str, Any]]) -> list[str]:
    return [f"{r['chain_id']}#{r['chunk_index']}/{r['chunk_count']} {r['content_seconds']}s "
            f"{','.join(s.split('-', 1)[-1] for s in r['shot_ids'])}" for r in rows]


# =========================================================================== pictures (<= 5)
def select_pictures(start: Any, faces: list[tuple[str, Any]], plates: list[tuple[str, Any]],
                    cap: int = MAX_PICTURES) -> dict[str, Any]:
    """start frame + every face (everyone present in the room: identity is never dropped) + plates to fill the cap,
    MASTER first.  Plates go before a face; only a single unsplittable shot with more people than the cap allows
    leaves ``over_cap`` (the chunk planner splits every longer run at MAX_PEOPLE_PER_CHUNK)."""
    pictures = [("START", start)]
    pictures += [(f"FACE:{cid}", path) for cid, path in faces]
    ordered = sorted(plates, key=lambda row: (ANGLES.index(row[0]) if row[0] in ANGLES else 9))
    room = max(0, cap - len(pictures))
    chosen = ordered[:room]
    pictures += [(f"PLATE:{angle}", path) for angle, path in chosen]
    return {"pictures": pictures, "plates": [a for a, _ in chosen], "dropped_plates": [a for a, _ in ordered[room:]],
            "over_cap": len(pictures) > cap}


# =========================================================================== prompt composition
_SCALE = {"EXTREME_CLOSE_UP": "extreme close-up", "CLOSE_UP": "close-up", "MEDIUM_CLOSE_UP": "medium close-up",
          "MEDIUM": "medium shot", "MEDIUM_WIDE": "medium-wide shot", "MEDIUM_FULL": "medium-full shot",
          "FULL": "full shot", "WIDE": "wide shot", "EXTREME_WIDE": "extreme wide shot"}
_ANGLE_EN = {"MASTER": "toward the master direction of the room", "SIDE": "across the room toward the side wall",
             "REVERSE": "toward the opposite side of the room", "CLOSE": "close on the set piece"}
_INNER = re.compile(r"\b(?:feels?|felt|thinks?|thought|wonders?|remembers?|realis\w+|realiz\w+|decides?|"
                    r"knows?|hopes?|fears?|wants? to|inner|heart (?:sinks|races))\b"
                    # INSIDE_NOT_INNER_V1 (焚骨宴 E12 VU-004): 「从怀里抽出那张纸」 -> "pulls the paper from inside her
                    # clothing" was dropped as inner-state prose and the shot's beat came out empty; inside her robe /
                    # sleeve / clothing is a place
                    r"|\binside (?:her|him)\b(?!\s+(?:own\s+)?(?:cloth\w*|robes?|jackets?|sleeves?|coats?|shirts?|tunics?|"
                    r"pockets?|garments?|collars?|lapels?|bags?|satchels?|cloaks?|vests?|bodices?|belts?|sashes?|"
                    r"purses?|pouch\w*|bosom|waistband|front|clothes))", re.I)
_CJK = re.compile(r"[㐀-鿿豈-﫿]")
LANG_TAG = {"zh": "Chinese", "en": "English", "ja": "Japanese", "ko": "Korean", "es": "Spanish"}


def _en(value: Any) -> str:
    text = " ".join(str(value or "").split()).strip()
    return "" if _CJK.search(text) else text


def _sentence(text: str) -> str:
    text = text.strip().rstrip(";,")
    if not text:
        return ""
    text = text[0].upper() + text[1:]
    return text if text[-1] in ".!?" or text.endswith("</d>") else text + "."


def _no_inner(text: str) -> str:
    """#373: no inner-state prose reaches H3 -- a sentence that narrates a feeling / thought is dropped."""
    parts = re.split(r"(?<=[.!?])\s+", text)
    return " ".join(p for p in parts if p and not _INNER.search(p))


#: the compiler's dialogue-only primary action ("刘嬷嬷对阿拾说出「…」"): the shot's visible business is then the
#: writer's own @演 做 / 收 (authored), never the S2 English paraphrase of the filler ("Matron Liu speaks to Ashi.")
_ZH_FILLER = re.compile(r"^[^，。；「」]{1,16}对[^，。；「」]{1,16}说出「")
#: an English beat that only says who talks to whom (S2 paraphrase of the filler, 焚骨宴 E02 2026-12-05)
_EN_SPEAKS_ONLY = re.compile(r"^(?:[A-Z][\w'-]*\s+){1,3}speaks?(?:\s+(?:to|toward|towards|at)\s+(?:the\s+)?"
                             r"(?:[A-Z][\w'-]*)(?:\s+[A-Z][\w'-]*){0,2})?\.?$")
#: a person changing place inside the shot (enters / walks to / steps back / stands by the window / leaves):
#: 焚骨宴 E02 VU-006 / VU-010 / VU-012 -- the prompt kept stating the scene's opening position for the mover
#: ("Madam Shen is at the center in front of the couch" + "the mistress enters from outside the door") and H3 kept
#: the stated position, so the planned move never happened
_MOVE_ZH = re.compile(r"走进|进门|进来|闯进|跨进|踏进|走到|走向|走过去|走过来|走出|走开|迈出|迈步|往前迈|挪到|挪向|挪过去|"
                      r"退到|退开|退出|退至|往后退|后退|穿过|来到|回到|坐到|离开|出门|散了|"
                      r"从[^，。；]{0,8}(?:走|进|出)|"
                      # an action beat's rise / rush / dive (Mac line L03 E02 2026-12-08: 「Diego 从椅子上弹起来往门口冲」
                      # got "Diego stays seated" for the whole chunk)
                      r"起身|站起|弹起|跳起|跃起|蹿起|冲向|冲到|冲出|冲过|往[^，。；]{0,6}冲|扑向|扑到|扑上|扑过|"
                      r"翻过|滚到|滚向|撞进|撞向|"
                      # MOVER_KNEEL_CLIMB_V1 (焚骨宴 E12 VU-006/009/010, 2026-12-14): she climbed onto the cart / knelt
                      # at the steps / he stepped down two steps, yet the opening "standing beside the basket" /
                      # "standing below the steps" was restated after the move
                      r"爬上|爬到|爬进|蜷在|蜷进|钻进|跪下|跪进|跪到|跪倒|膝盖落|跨下|走下|迈下|跳下|下了")
#: "立在窗边" is a move only when the place is not where the scene card already has the person ("立在门内正中")
_AT_ZH = re.compile(r"(?:立在|站在|站到|坐在)(?!原地|原处|那里|这里|当地)([^，。；]{1,12})")


def _zh_clauses(text: str) -> list[str]:
    return [c for c in re.split(r"[，。；！？,;!?]", str(text or "")) if c.strip()]


def shot_movers(spec: dict[str, Any], zh_names: dict[str, str]) -> list[str]:
    """Character ids who change place in this shot -- from the writer's own Chinese (the shot's authored action,
    the speaker's @演 做 / 收, the cut-on-action exit).  A clause names its mover; a clause without a name belongs
    to the action's subject (authored action) or the speaker (@演).  Pure."""
    action = spec.get("action") or {}
    perf = action.get("performance") if isinstance(action.get("performance"), dict) else {}
    authored = perf.get("authored") if isinstance(perf.get("authored"), dict) else {}
    speaker = str((spec.get("role_semantic_disambiguation") or {}).get("dialogue_speaker_id") or "")
    subject = str(action.get("subject_id") or speaker or "")
    primary = str(action.get("primary_action") or "")
    sources: list[tuple[str, str]] = []
    if primary and not _ZH_FILLER.search(primary):
        sources.append((primary, subject))
    for key in ("visible", "end"):
        if str(authored.get(key) or "").strip() not in ("", "-"):
            sources.append((str(authored[key]), speaker or subject))
    cont = spec.get("continuity") if isinstance(spec.get("continuity"), dict) else {}
    if cont.get("exit"):
        sources.append((str(cont["exit"]), subject))
    homes = {str(cid): str((row or {}).get("where") or "") for key in ("people", "present")
             for cid, row in (cont.get(key) or {}).items() if isinstance(row, dict)}
    out: list[str] = []
    for text, default in sources:
        current = default
        for clause in _zh_clauses(text):
            named = [cid for cid, name in zh_names.items() if name and name in clause]
            if named:  # the clause's first-named person is its subject
                current = min(named, key=lambda c: clause.index(zh_names[c]))
            at = _AT_ZH.search(clause)
            moved = bool(_MOVE_ZH.search(clause)) or bool(
                at and current and at.group(1).strip("，。 ") not in homes.get(current, "")
                and homes.get(current, "") not in at.group(1)) or bool(
                current and re.search(r"跪在|跪坐", clause) and "跪" not in homes.get(current, ""))
            if moved and current and current not in out:
                out.append(current)
    return out


def _speaks_only(act: str) -> bool:
    return bool(_EN_SPEAKS_ONLY.match(" ".join(str(act or "").split())))


def _names_absent(text: str, zh_names: dict[str, str], present: Iterable[str]) -> bool:
    """A Chinese stage text that names a person who is not on screen in this chunk (焚骨宴 E02 VU-001: 「秋雁把针线篓
    往怀里又抱紧一层」 rendered as Ashi's reaction while Qiuyan was not in the chunk -- H3 handed Qiuyan's basket to the
    nearest woman)."""
    present = set(present)
    body = str(text or "").split("：", 1)[-1]
    return any(name and name in body for cid, name in zh_names.items() if cid not in present)


def _listener_reactions(value: Any, in_shot: list[str], labels: dict[str, str]) -> list[str]:
    """0899 E25: listener_reaction_en is a text or a {character_id: reaction} map.  The map is written per listener
    in this shot (keyed by id or label); a listener not in the shot is dropped -- never a raw Python dict."""
    if not isinstance(value, dict):
        text = _en(value)
        return [text] if text else []
    out = []
    for cid in in_shot:
        label = labels.get(cid, "")
        text = _en(value.get(cid) or (value.get(label) if label else ""))
        if text and label:
            out.append(text if text.lower().startswith(label.lower()) else f"{label}: {text}")
    return out


class ChunkPrompt:
    """Collects the per-call facts and writes the six official sections."""

    def __init__(self, *, duration: int, look: str, setting: str, time_light: str, language: str,
                 anime: bool = False, framing: str = "vertical 9:16", anime_kind: str = "anime") -> None:
        self.duration = duration
        self.framing = framing  # "vertical 9:16" | "horizontal 16:9" (frame_aspect.framing_phrase)
        self.look = look
        self.setting = setting
        self.time_light = time_light
        self.language = language
        self.anime = anime
        self.anime_kind = anime_kind  # "anime" (jp_tv_anime) | "2D cartoon" (us_tv_cartoon)
        self.place_noun = "room"  # "place" for an outdoor / vehicle chunk (OPEN_LOCATION_WORDING_V1)
        self.subjects: list[dict[str, Any]] = []   # {cid, label, picture, wardrobe, speaker}
        self.plates: list[dict[str, Any]] = []     # {angle, picture, note}
        self.start_note = ""
        self.audios: list[dict[str, Any]] = []     # {audio, cid}
        self.shots: list[dict[str, Any]] = []
        self.holds: list[str] = []
        self.props = ""                            # "Props: the ... -- at X's right hand; ..." (chunk_props)
        self.notes: list[str] = []                 # whole-clip sentences after the holds (engine redo findings)
        self.sound = ""
        self.content = 0.0
        self.speaker_ids: dict[str, str] = {}

    @property
    def open_place(self) -> bool:
        """An outdoor / vehicle chunk: the sentences that bind the location pictures name no room and no wall (El
        hombre de España E01 S6, 2026-12-15: they are only written once a real location picture is bound)."""
        return self.place_noun == "place"

    # ----------------------------------------------------------------- labels
    def subject_no(self, cid: str) -> int | None:
        for i, s in enumerate(self.subjects, 1):
            if s["cid"] == cid:
                return i
        return None

    def room_no(self) -> int:
        return len(self.subjects) + 1

    def label(self, cid: str) -> str:
        for s in self.subjects:
            if s["cid"] == cid:
                return s["label"]
        return cid

    def plate_picture(self, angle: str) -> int | None:
        for p in self.plates:
            if p["angle"] == angle:
                return p["picture"]
        return self.plates[0]["picture"] if self.plates else None

    def speaker(self, cid: str) -> str:
        if cid not in self.speaker_ids:
            self.speaker_ids[cid] = f"S{len(self.speaker_ids) + 1}"
        return self.speaker_ids[cid]

    # ----------------------------------------------------------------- sections
    def render(self) -> str:
        room = self.room_no()
        defs: list[str] = []
        for i, s in enumerate(self.subjects, 1):
            dress = s.get("wardrobe") or ""
            dress = dress[:1].lower() + dress[1:] if dress[:2] != dress[:2].upper() else dress
            wardrobe = f", wearing {dress.rstrip('.')}" if dress else ""
            original = f", {s['original']}," if s.get("original") else ","  # LIKENESS_GUARD_V1
            defs.append(f"<Subject {i}> is {s['label']}{original} whose face, hair and build come from "
                        f"<Picture {s['picture']}>{wardrobe}.")
        if self.plates:
            plate_txt = " and ".join(f"<Picture {p['picture']}> ({p['note']})" for p in self.plates)
            noun = "plate" if len(self.plates) == 1 else "plates"
            empty = "empty " if all(p.get("empty", True) for p in self.plates) else ""
            defs.append(f"<Subject {room}> is the {self.place_noun}: {self.setting.rstrip('.')}, defined by the {empty}location "
                        f"{noun} {plate_txt}. {self.time_light.rstrip('.')}.")
        else:
            defs.append(f"<Subject {room}> is the {self.place_noun}: {self.setting.rstrip('.')}. {self.time_light.rstrip('.')}.")
        defs.append(f"<Picture 1> is the first frame of [Shot 1]: {self.start_note.rstrip('.')}.")
        for a in self.audios:
            sid = self.speaker_ids.get(a['cid']) or self.speaker(a['cid'])
            # 0899 E24 (owner 2026-12-03): the landlord sounded like two different men in two chunks -- every chunk
            # names the same voice in the same words (gender + age, as the LINE_UNIT prompt does) and says the one
            # voice holds for every line of the speaker
            voice = f", {a['voice']}" if a.get("voice") else ""
            defs.append(f"<Audio {a['audio']}> is the voice-timbre reference for <Subject {self.subject_no(a['cid'])}> "
                        f"({sid}){voice}; every line {sid} speaks uses this one voice, with the same timbre, pitch "
                        "and age.")
        for sex, noun in (("female", "women"), ("male", "men")):
            alike = [self.speaker_ids.get(a["cid"]) or self.speaker(a["cid"]) for a in self.audios if a.get("sex") == sex]
            if len(alike) > 1:
                defs.append(same_sex_voices_sentence(alike, noun))
        kind = self.anime_kind if self.anime else "live-action"
        speakers = [f"<Subject {self.subject_no(c)}> ({sid})" for c, sid in self.speaker_ids.items()
                    if self.subject_no(c)]
        voices = " and ".join(f"<Audio {a['audio']}>" for a in self.audios)
        summary = (f"[keyframe completion + reference generation + audio reference] A {self.duration}-second "
                   f"{self.framing} {kind} scene in "
                   + ("one continuous shot" if len(self.shots) == 1 and self.shots[0].get("beats") else
                      f"{len(self.shots)} shots")
                   + (f" ({self.content:g} seconds of action)" if self.content and self.content != self.duration else "")
                   + f" inside <Subject {room}>, starting on <Picture 1>."
                   + (f" {', '.join(speakers)} speak in turn; {voices} give the voices." if speakers else ""))
        retention = ["<Picture 1> ([Shot 1] first frame): fully_preserved - the video opens exactly on this frame."]
        for p in self.plates:
            used = [f"[Shot {i}]" for i, sh in enumerate(self.shots, 1) if sh.get("plate") == p["picture"]]
            where = f"background of {', '.join(used)}" if used else f"{self.place_noun} reference"
            retention.append(f"<Picture {p['picture']}> ({where}): fully_preserved - "
                             + ("the same place, fixed features and light." if self.open_place
                                else "the same walls, fixtures and light."))
        people_known = any(sh.get("people") for sh in self.shots)
        for i, s in enumerate(self.subjects, 1):
            shots = [f"[Shot {k}]" for k, sh in enumerate(self.shots, 1) if s["cid"] in sh.get("people", [])]
            if not shots and people_known:
                # 焚骨宴 E09 VU-002 (2026-12-10): a subject in no shot is an offscreen voice; "appears in all shots"
                # turned its identity reference into an order to draw it in every shot
                retention.append(f"<Subject {i}> (never on screen in this scene: an offscreen voice only): reference - "
                                 f"{s['label']} is heard, never drawn; no shot shows {s['label']}.")
                continue
            retention.append(f"<Subject {i}> (appears in {', '.join(shots) or 'all shots'}): fully_preserved - "
                             f"{s['label']}'s face, hair and clothing.")
        for a in self.audios:
            retention.append(f"<Audio {a['audio']}>: reference - only {self.label(a['cid'])}'s voice timbre is "
                             f"followed, unchanged from {self.label(a['cid'])}'s first line to the last; the reference "
                             "recording's own words are not spoken.")
        detail = [self._opening()] + [self._shot(i, sh) for i, sh in enumerate(self.shots, 1)]
        return "\n\n".join([
            "subject_definitions:\n" + "\n".join(defs),
            "summary:\n" + summary,
            "retention_analysis:\n" + "\n".join(retention),
            "detailed_description:\n" + "\n".join(detail),
            "overall_soundscape:\n" + (self.sound.rstrip(".") + "." if self.sound else
                                       "Quiet natural ambience throughout." if self.open_place else
                                       "Quiet room tone throughout.")
            + (" " + PERFORMED_VOICES if self.audios else ""),
            "non_diegetic_music:\nN/A",
        ])

    def _opening(self) -> str:
        time_cut = any(sh.get("time_cut") is not None for sh in self.shots)
        out = [f"The target video is a {self.look}; the light, colour and exposure stay the same in every shot"
               + (", before and after the time cut" if time_cut else "") + "."]
        plates = sorted({sh["plate"] for sh in self.shots if sh.get("plate")})
        if plates:
            out.append(f"Every shot is in the same {self.place_noun} as "
                       + " and ".join(f"<Picture {p}>" for p in plates)
                       + "; the camera only looks in the directions these pictures show, never "
                       + ("toward any other side." if self.open_place else "at any other wall."))
        if self.props:
            out.append(self.props.rstrip(".") + ".")
        if self.holds:
            out.append("In every shot " + "; ".join(h.rstrip(".") for h in self.holds)
                       + "; nothing appears or disappears except the scripted hand-overs described below.")
        if self.subjects:
            out.append(ONE_BODY_SENTENCE)
        out.extend(n.rstrip(".") + "." for n in self.notes if n)
        return " ".join(out)

    def _shot(self, index: int, sh: dict[str, Any]) -> str:
        parts: list[str] = []
        room = f", the same {self.place_noun} as <Picture {sh['plate']}>" if sh.get("plate") else ""
        if index == 1 and sh.get("tail_start") and sh.get("push"):
            # the scene's one push-in (director pass) on a chunk that opens on the previous chunk's last frame: it
            # was dropped here ("keeps its framing"), so a continuation chunk never moved (焚骨宴 E02 2026-12-05:
            # 9 s of locked-off wide across a chunk boundary).  The push starts from the inherited framing.
            parts.append(f"[Shot 1] The shot begins exactly on <Picture 1> from its camera position, then the camera "
                         f"pushes in slowly and steadily toward a {sh['framing']}{room}.")
        elif index == 1 and sh.get("tail_start") and sh.get("pov"):
            # a continuation chunk whose first shot is an author's point-of-view insert: it opens on the inherited
            # tail frame, then goes in to the insert.  "keeps its camera position and framing" dropped the insert
            # entirely (焚骨宴 E05 VU-010 2026-12-06: the token on the desk edge under the marquis's fingertips
            # never reached H3 -- the shot only held the previous medium composition and the ambience).
            parts.append(f"[Shot 1] The shot begins exactly on <Picture 1> from its camera position, then the camera "
                         f"moves straight in to a {sh['framing']}{room}.")
        elif index == 1 and sh.get("tail_start"):
            # opens on the previous chunk's tail frame from the same camera position, but the shot is still named
            # (its scale and who is in it), as every other first shot is; the body carries its action and lines
            parts.append(f"[Shot 1] The shot begins exactly on <Picture 1> from its camera position, a static "
                         f"{sh['framing']}{room}.")
        elif index == 1:
            parts.append(f"[Shot 1] The shot begins exactly on <Picture 1>, {_move(sh)} {sh['framing']}{room}.")
        elif sh.get("time_cut") is not None:
            later = sh["time_cut"].rstrip(".") if sh["time_cut"] else ""
            parts.append(f"[Shot {index}] At {stamp(sh['start'])}, the shot cuts forward in time to {_move(sh)} "
                         f"{sh['framing']}{room}. "
                         + (f"Only these things are different: {later}. " if later else "")
                         + "The light, colour and exposure are exactly the same as before the cut.")
        else:
            parts.append(f"[Shot {index}] At {stamp(sh['start'])}, the shot cuts to {_move(sh)} {sh['framing']}{room}.")
        for text in sh.get("body") or []:
            parts.append(_sentence(text))
        for beat in sh.get("beats") or []:  # STEADY_TAKE_V1
            parts.append(f"From {stamp(beat['start'])} the same shot goes on without a cut, from the same camera side"
                         + (", the camera moving in slowly and steadily:" if beat.get("push") else ":"))
            for text in beat["body"]:
                parts.append(_sentence(text))
        return " ".join(p for p in parts if p)


def _move(sh: dict[str, Any]) -> str:
    """The scene's one slow push (director pass) where the shot carries it; every other shot is locked off."""
    return "a slow push-in on a" if sh.get("push") else "a static"


#: director_pass.TWO_SHOT_LISTENER: the listener of a vertical speaking two-shot, in profile, lips closed
TWO_SHOT_LISTENER = "PROFILE_LISTENER"


#: above this many runes the cross-gender lock sentences are left out (provider limit 10 000)
LOCK_RUNE_BUDGET = 9_800


def chunk_speaker_genders(unit: dict[str, Any], speaker_ids: Iterable[str]) -> dict[str, str]:
    """speaker -> "female" / "male" of the chunk's speakers ('' unknown)."""
    out: dict[str, str] = {}
    for cid in dict.fromkeys(c for c in speaker_ids if c):
        try:
            out[cid] = str(_v2().speaker_voice_gender(unit, cid) or "")
        except Exception:  # noqa: BLE001
            out[cid] = ""
    return out


def cross_gender_lock_sentence(label: str, cid: str, audio: int, genders: dict[str, str]) -> str:
    """A chunk whose speakers are men AND women: each line names its own voice's gender and audio (no trailing
    period); "" otherwise.  焚骨宴 E06 VU-004 (2026-12-07): the Marquis's 「住手。」 -- a man walking in from the gate,
    a two-character line between two women's lines -- came out in Lady Liu's 305 Hz voice in both takes, although
    <Audio 2> was his own male reference and every mapping was right; nothing in the line's sentence said whose
    gender of voice it was."""
    mine = genders.get(cid) or ""
    others = {g for c, g in genders.items() if c != cid and g}
    if mine not in ("female", "male") or not others - {mine}:
        return ""
    return f"{label}'s line is in a {'man' if mine == 'male' else 'woman'}'s voice, from <Audio {audio}>"


def wrong_voice_lock_sentence(label: str, audio: int, voice: str, heard_label: str = "") -> str:
    """The redo sentence of a line the S6 line QA heard in another speaker's voice (WRONG_VOICE_REDO_V1, owner
    2026-12-08; 焚骨宴 E07: five identical-prompt re-rolls, 55 cr, 0 fixed): the line's own voice, its gender / age /
    persona words (voice_words) and its <Audio N>, whatever the chunk's genders (no trailing period)."""
    words = f" -- {voice}" if voice else ""
    not_other = f", never in {heard_label}'s voice" if heard_label and heard_label != label else ""
    return f"{label}'s line is spoken in {label}'s own voice{words}, from <Audio {audio}>{not_other}"


def two_shot_listener_sentence(label: str) -> str:
    """The listener of a speaking two-shot (no trailing period)."""
    return (f"{label} only listens: {label}'s lips stay closed for the whole shot and {label}'s jaw does not move; "
            f"{label} does not speak")


def gaze_sentence(label: str, target: str) -> str:
    if target == "LENS":
        return f"{label} looks straight into the lens"
    if target:
        return f"{label}'s eyes stay on {target}, never on the lens"
    return f"{label} never looks at the lens"


def speech_eyeline(target: str) -> str:
    """SPEECH_EYELINE_V1 (Mac line L03 E03 VU-011, 2026-12-09): the episode's last line was delivered straight into
    the camera although the shot said "eyes stay on Crusher, never on the lens" a few sentences earlier -- H3 obeys
    the gaze words that sit IN the line's own sentence.  The on-screen speaker's clause (no trailing comma):
    "addressing <target> with eyes on <target>, never into the lens"; "" for a deliberate look into the lens
    (gaze kind ``lens``).  It rides inside the speech sentence, so no rune-budget trim can drop it without the line."""
    if target == "LENS":
        return ""
    if target and not target.startswith("the "):
        return f"addressing {target} with eyes on {target}, never into the lens"
    return "never looking into the lens"


def short_speech_eyeline(clause: str) -> str:
    """The compact clause used first when a chunk runs over the rune budget (before any motion row is dropped)."""
    m = re.match(r"addressing (.+) with eyes on \1, never into the lens$", clause)
    return f"eyes on {m.group(1)}, not the lens" if m else clause


def _trimmed_runes(text: str) -> int:
    """Runes of ``text`` once the regular restatement / boilerplate trims (tools/h3_prompt_fit.TRIMS, the #640
    ADDITION_RESERVE_V1 ones included) have run to the first-take budget -- what the base prompt will really weigh
    when the renderer's _fit_reserve has compiled it.  Never the last-resort trims."""
    try:
        from tools import h3_prompt_fit as _fit
    except ModuleNotFoundError:  # pragma: no cover - flat tools/ on sys.path
        import h3_prompt_fit as _fit  # type: ignore
    if len(text) <= LOCK_RUNE_BUDGET:
        return len(text)
    return len(_fit.fit_to_limit(text, min(LOCK_RUNE_BUDGET, _fit.first_take_budget()))[0])


def lock_drop_order(locks: Iterable[str]) -> list[str]:
    """The order lock sentences give way in when one must: the majority gender's cross-gender locks first (the lone
    man among women is the voice H3 absorbs -- 焚骨宴 E06 VU-004), the WRONG_VOICE_REDO_V1 lock -- the redo's whole
    point -- last.  Stable otherwise."""
    locks = list(dict.fromkeys(locks))

    def gender(lock: str) -> str:
        return "man" if "in a man's voice" in lock else "woman" if "in a woman's voice" in lock else ""
    count = {g: sum(1 for x in locks if gender(x) == g) for g in ("man", "woman")}
    return sorted(locks, key=lambda x: (0 if gender(x) else 1, -count.get(gender(x), 0)))


def fit_chunk_text(text: str, eyelines: Iterable[str], kind_rows: Iterable[str], locks: Iterable[str]) -> str:
    """VOICE_LOCK_LAST_V1 (焚骨宴 E13, 2026-12-15): the chunk's own over-budget steps, each judged on the length AFTER
    the regular restatement / boilerplate trims (h3_prompt_fit, run downstream by _fit_reserve) -- not on the raw
    render.  E13 VU-005 / VU-006 rendered 10 749 / 10 791 raw runes, so the man / woman voice-lock sentences were
    deleted although the restatement trims alone brought both under 9 800; VU-008 then came out in the wrong voice (a
    paid redo).  Order: restatement trims (downstream, counted here) -> eyeline clauses compact -> ACTION_KINDS_V1
    rows -> the lock sentences, last and only while the trimmed prompt is still over LOCK_RUNE_BUDGET.  A lock may
    use part of the 600-rune addition reserve.  Returns the (untrimmed) text: _fit_reserve applies the trims."""
    eyelines, kind_rows, locks = list(eyelines), list(kind_rows), list(locks)
    if len(text) <= LOCK_RUNE_BUDGET or not (eyelines or kind_rows or locks):
        return text
    if eyelines and _trimmed_runes(text) > LOCK_RUNE_BUDGET:  # SPEECH_EYELINE_V1 compacts before any row goes
        for clause in dict.fromkeys(eyelines):
            text = text.replace(f", {clause}, in the voice", f", {short_speech_eyeline(clause)}, in the voice")
    if kind_rows and _trimmed_runes(text) > LOCK_RUNE_BUDGET:  # ACTION_KINDS_V1 detail before anything authored
        for row in reversed(kind_rows):
            if _trimmed_runes(text) <= LOCK_RUNE_BUDGET:
                break
            text = text.replace(f" {_sentence(row)}", "", 1)
    if locks and _trimmed_runes(text) > LOCK_RUNE_BUDGET:  # last resort: the provider limit is 10 000 runes
        for lock in lock_drop_order(locks):
            if _trimmed_runes(text) <= LOCK_RUNE_BUDGET:
                break
            text = text.replace(f" {lock}.", "")
    return text


def coverage(text: str, lines: list[dict[str, Any]], shots: int, audios: int) -> dict[str, Any]:
    """The chunk's own coverage receipt: every line verbatim inside one ``<d>``, every shot marker, every voice."""
    failures: list[str] = []
    for row in lines:
        if f"] {row['text']}</d>" not in text:
            failures.append(f"SCENE_CHUNK_LINE_MISSING:{row['shot_id']}")
    for k in range(2, shots + 1):
        if f"[Shot {k}] At " not in text:
            failures.append(f"SCENE_CHUNK_SHOT_MARKER_MISSING:{k}")
    for a in range(1, audios + 1):
        if f"<Audio {a}>" not in text:
            failures.append(f"SCENE_CHUNK_AUDIO_MISSING:{a}")
    if text.count("<d>") != len(lines):
        failures.append(f"SCENE_CHUNK_SPEECH_COUNT:{text.count('<d>')}!={len(lines)}")
    outside = re.sub(r"<d>.*?</d>", "", text, flags=re.S)
    if _CJK.search(outside):
        failures.append("SCENE_CHUNK_CJK_OUTSIDE_DIALOGUE")
    return {"schema": SCHEMA + ".coverage", "status": "PASS" if not failures else "FAIL", "failures": failures,
            "lines": len(lines), "shots": shots}


# =========================================================================== QA helpers (S6, per chunk)
def line_rows(unit_or_block: dict[str, Any]) -> list[dict[str, Any]]:
    """Planned lines of a chunk: ``[{shot_id, speaker_id, text, start, end}]`` (planned window, seconds)."""
    block = chunk_block(unit_or_block) if "scene_chunk" in unit_or_block or "machine_contract" in unit_or_block \
        else unit_or_block
    return [dict(r) for r in block.get("lines") or []]


def _norm(text: str) -> str:
    return re.sub(r"[\s\W_]+", "", str(text or "")).lower()


def _fold_es(text: str) -> str:
    """Spanish comparison form: accents / tildes folded (ASR and writer disagree on "esta" / "está")."""
    import unicodedata  # noqa: PLC0415
    value = unicodedata.normalize("NFKD", str(text or ""))
    return "".join(ch for ch in value if not unicodedata.combining(ch))


def _to_simplified(text: str) -> str:
    """zh T->S (faster-whisper often answers in traditional characters, #376): opencc, else the vendored table."""
    try:
        import opencc  # type: ignore  # noqa: PLC0415
        return opencc.OpenCC("t2s").convert(text)
    except Exception:  # noqa: BLE001
        pass
    try:
        try:
            from tools import lang_profile as _lang  # type: ignore  # noqa: PLC0415
        except ModuleNotFoundError:  # pragma: no cover
            import lang_profile as _lang  # type: ignore  # noqa: PLC0415
        return _lang.t2s(text)
    except Exception:  # noqa: BLE001
        return text


def _lcs(a: str, b: str) -> int:
    if not a or not b:
        return 0
    prev = [0] * (len(b) + 1)
    for ch in a:
        cur = [0]
        for j, other in enumerate(b, 1):
            cur.append(prev[j - 1] + 1 if ch == other else max(prev[j], cur[-1]))
        prev = cur
    return prev[-1]


def _sound_lcs(a: str, b: str) -> int:
    try:
        try:
            from tools import zh_homophone as _zh  # noqa: PLC0415
        except ModuleNotFoundError:  # pragma: no cover - flat sys.path
            import zh_homophone as _zh  # type: ignore  # noqa: PLC0415
        return _zh.sound_lcs(a, b)
    except Exception:  # noqa: BLE001 - the strict count stays
        return 0


def split_asr_by_lines(words: list[dict[str, Any]], lines: list[dict[str, Any]]) -> list[str]:
    """Assign every ASR word (``{text|word, start, end}``) to the planned line whose window holds its midpoint
    (else the nearest window); returns the heard text per line."""
    heard = ["" for _ in lines]
    if not lines:
        return heard
    for w in words or []:
        token = str(w.get("text") or w.get("word") or "")
        try:
            mid = (float(w.get("start")) + float(w.get("end"))) / 2
        except (TypeError, ValueError):
            continue
        best, gap = 0, None
        for i, row in enumerate(lines):
            s, e = float(row["start"]), float(row["end"])
            d = 0.0 if s <= mid <= e else min(abs(mid - s), abs(mid - e))
            if gap is None or d < gap:
                best, gap = i, d
        heard[best] += token
    return heard


def line_precision_recall(expected: str, heard: str, language: str = "zh") -> dict[str, float]:
    exp = _norm(_to_simplified(expected) if language == "zh" else _fold_es(expected) if language == "es" else expected)
    got = _norm(_to_simplified(heard) if language == "zh" else _fold_es(heard) if language == "es" else heard)
    common = _lcs(exp, got)
    if language == "zh" and common < min(len(exp), len(got)):
        # HOMOPHONE_LINE_MATCH_V1 (焚骨宴 E11 VU-007: 「按府规」 heard 「案服归」 -> LINE_MISSING, a paid S6 redo of a
        # delivered line): a same-sounding character is the planned one misheard, never a missing / extra word
        common = max(common, _sound_lcs(exp, got))
    return {"recall": round(common / len(exp), 3) if exp else 1.0,
            "precision": round(common / len(got), 3) if got else (1.0 if not exp else 0.0)}


def nearest_speaker(f0: float | None, anchors: dict[str, float]) -> str | None:
    """The speaker whose voice anchor F0 is nearest (log scale); None when unmeasured."""
    if not f0 or not anchors:
        return None
    return min(anchors, key=lambda cid: abs(math.log(f0) - math.log(max(1.0, float(anchors[cid])))))


#: two speakers' reference F0 must be at least this far apart (ratio) before a line's median F0 can say which of
#: them voiced it.  焚骨宴 E06 (2026-12-07): Ashi's reference is 257 Hz and Matron Liu's 236 Hz (8 % apart); Ashi's
#: persona ("low, husky, more breath than sound") made H3 perform her lines at 207-240 Hz, so every Ashi line came
#: out "in Matron Liu's voice" -- in chunks where Matron Liu was not even present -- and 4 paid re-rolls (51 cr)
#: could not change it.  resemblyzer on the same lines: Ashi's own ref won every time.  Performed F0 spreads
#: -30 % / +15 % around the reference, so same-gender speakers are not separable by F0 at all.
VOICE_F0_SEPARABLE_RATIO = 1.25
#: and the line must sit clearly nearer the other speaker: distance to the other anchor <= this share of the
#: distance to its own (log scale).  Zhumu performed at 185 Hz against her 268 Hz ref is nearer the 147 Hz male
#: anchor, but only 0.63 of the way -- a soft delivery, not the marquis's voice.
VOICE_F0_CONFIDENT_SHARE = 0.5


def voice_owner_verdict(f0: float | None, own: str | None, anchors: dict[str, float]) -> tuple[str | None, str]:
    """(nearest anchor, verdict) for one line: ``WRONG`` only when the nearest anchor is another speaker of THIS
    chunk whose reference F0 is separable from the line owner's (>= VOICE_F0_SEPARABLE_RATIO apart) and the line
    is clearly nearer it (VOICE_F0_CONFIDENT_SHARE); ``AMBIGUOUS`` when another speaker is nearest but F0 cannot
    tell them apart (advisory only, never a paid redo); ``OK``; ``NOT_MEASURED``."""
    owner = nearest_speaker(f0, anchors)
    if not owner or not own or own not in anchors:
        return owner, "NOT_MEASURED"
    if owner == own:
        return owner, "OK"
    log_f0 = math.log(float(f0))
    a_own, a_other = math.log(max(1.0, float(anchors[own]))), math.log(max(1.0, float(anchors[owner])))
    separable = abs(a_own - a_other) >= math.log(VOICE_F0_SEPARABLE_RATIO)
    clear = abs(log_f0 - a_other) <= VOICE_F0_CONFIDENT_SHARE * abs(log_f0 - a_own)
    return owner, "WRONG" if separable and clear else "AMBIGUOUS"


#: per-line thresholds (lab v3/v4: homophone-only WER 0-12.5 %, 0 extra words, F0 within its own speaker)
LINE_RECALL_MIN = 0.6
LINE_PRECISION_MIN = 0.6


def chunk_line_qa(lines: list[dict[str, Any]], words: list[dict[str, Any]], *, f0_by_line: list[float | None]
                  | None = None, anchors: dict[str, float] | None = None, language: str = "zh",
                  measured_cuts: list[float] | None = None, planned_cuts: list[float] | None = None,
                  cut_tolerance: float = 0.8) -> dict[str, Any]:
    """Per-LINE ASR precision / recall (split by ASR timings), per-line voice owner (F0 vs the anchors of the chunk's
    own speakers, :func:`voice_owner_verdict`; an F0 that cannot separate the speakers is advisory), cut count vs plan
    (advisory: scdet misses same-room cuts).  ``redo`` is True on a missing / extra-speech line or a line voiced
    by the wrong speaker; one redo per chunk is the caller's budget."""
    heard = split_asr_by_lines(words, lines)
    rows, findings, advisory = [], [], []
    # a line can only come out in the voice of a speaker whose reference is attached to THIS chunk: the anchors are
    # the chunk's own speakers, never the whole cast (焚骨宴 E06: "Matron Liu's voice" in chunks without her)
    chunk_speakers = {str(r.get("speaker_id")) for r in lines if r.get("speaker_id")}
    chunk_anchors = {cid: a for cid, a in (anchors or {}).items() if cid in chunk_speakers}
    for i, row in enumerate(lines):
        pr = line_precision_recall(row["text"], heard[i], language)
        out = {"shot_id": row.get("shot_id"), "speaker_id": row.get("speaker_id"), "expected": row["text"],
               "heard": heard[i], **pr}
        if pr["recall"] < LINE_RECALL_MIN:
            findings.append(f"LINE_MISSING:{row.get('shot_id')}")
        if heard[i] and pr["precision"] < LINE_PRECISION_MIN:
            findings.append(f"LINE_EXTRA_SPEECH:{row.get('shot_id')}")
        f0 = (f0_by_line or [None] * len(lines))[i] if f0_by_line and i < len(f0_by_line) else None
        owner, verdict = voice_owner_verdict(f0, row.get("speaker_id"), chunk_anchors)
        out.update(f0=f0, voice_owner=owner, voice_verdict=verdict)
        if verdict == "WRONG":
            findings.append(f"LINE_WRONG_VOICE:{row.get('shot_id')}:{owner}")
        elif verdict == "AMBIGUOUS":
            advisory.append(f"VOICE_F0_AMBIGUOUS:{row.get('shot_id')}:{owner}")
        rows.append(out)
    if planned_cuts is not None and measured_cuts is not None:
        extra = [c for c in measured_cuts if not any(abs(c - p) <= cut_tolerance for p in planned_cuts)]
        if extra:
            advisory.append(f"UNPLANNED_CUT:{','.join(f'{c:.2f}' for c in extra)}")
    return {"schema": SCHEMA + ".line_qa", "status": "FAIL" if findings else "PASS", "redo": bool(findings),
            "findings": findings, "advisory": advisory, "lines": rows}


# =========================================================================== S7 helpers
def planned_cut_times(unit_or_block: dict[str, Any]) -> list[float]:
    """Internal cut times the prompt planned (the [Shot N] At times, N >= 2)."""
    block = chunk_block(unit_or_block) or unit_or_block
    if block.get(EXCHANGE_FIELD):  # MOVEMENT_EXCHANGE_V1: one continuous shot, no internal cut
        return []
    held = block.get(HELD_FIELD) or []
    return [float(t) for i, t in enumerate(block.get("starts") or []) if i and not (i < len(held) and held[i])]


def protect_planned_cuts(measured: Iterable[float], planned: Iterable[float], tolerance: float = 0.8) -> list[float]:
    """Measured cuts minus the planned ones (H3 cuts 0-0.5 s early, lab v3/v4): what is left is unplanned."""
    planned = list(planned)
    return [c for c in measured if not any(abs(float(c) - p) <= tolerance for p in planned)]


def boundary_kind(unit_ids: list[str], blocks: dict[str, dict[str, Any]], index: int) -> str:
    """S7: the cut after ``unit_ids[index]``: ``CHUNK_CHAIN`` (next chunk of the same chain -- a J-cut point),
    ``CHAIN_END`` (the chain ends: scene change), ``NOT_CHUNK``."""
    here = blocks.get(unit_ids[index]) or {}
    nxt = blocks.get(unit_ids[index + 1]) if index + 1 < len(unit_ids) else None
    if not here:
        return "NOT_CHUNK"
    if nxt and nxt.get("chain_id") == here.get("chain_id"):
        return "CHUNK_CHAIN"
    return "CHAIN_END"


# =========================================================================== production renderer (unit -> prompt)
#: ACTION_COVERAGE_V1 location lock: a same-scene keyframe used as the room (people in it) -- never "empty"
PEOPLE_PLATE_NOTE = ("the same room: its walls, furniture and light; the people in it only show where everyone "
                     "stands, faces come from the face pictures")
_PLATE_NOTE = {"MASTER": "the empty room from the master camera position",
               "SIDE": "the same empty room seen across toward the side wall",
               "REVERSE": "the same empty room seen toward the opposite side",
               "CLOSE": "a close view of the same set piece"}
# OPEN_LOCATION_WORDING_V1 (El hombre de España E01, 2026-12-15): an outdoor location (a cobbled parking spot on
# Las Ramblas) got "seen across the room toward the side wall" and "the empty room" -- a room and a wall the place
# does not have.  A chunk whose location text names an outdoor place and no indoor one gets place wording; every
# other chunk keeps the room wording byte for byte.
OPEN_PEOPLE_PLATE_NOTE = ("the same place: its ground, landmarks and light; the people in it only show where everyone "
                          "stands, faces come from the face pictures")
_OPEN_PLATE_NOTE = {"MASTER": "the empty location from the master camera position",
                    "SIDE": "the same empty location seen from the side",
                    "REVERSE": "the same empty location seen toward the opposite side",
                    "CLOSE": "a close view of the same set piece"}
OPEN_SIDE_FRAMING = ", seen from the side camera position"
ROOM_SIDE_FRAMING = ", seen across the room toward the side wall"
try:
    from tools import location_kind as _location_kind  # noqa: E402
except ModuleNotFoundError:  # pragma: no cover - flat tools/ on sys.path
    import location_kind as _location_kind  # type: ignore  # noqa: E402
try:
    from tools import wardrobe_text as _wardrobe_text  # noqa: E402  OPTIONAL_GARMENT_RESOLVED_V1 / WARDROBE_NOT_LEDGER_PROP_V1
except ModuleNotFoundError:  # pragma: no cover - flat tools/ on sys.path
    import wardrobe_text as _wardrobe_text  # type: ignore  # noqa: E402
_INDOOR_CUE = _location_kind.INDOOR_CUE
_OUTDOOR_CUE = _location_kind.OUTDOOR_CUE


#: VEHICLE_WINDOW_HOLD_V1 (El hombre de España E01 43-74 s): the car's window view jumped between a sunset, a stone
#: wall, an open road and an orange wall; every shot of a chunk inside a vehicle keeps one window view
VEHICLE_WINDOW_HOLD = ("the view through the vehicle's windows stays the same soft, out-of-focus outside in the same "
                       "light in every shot; it never changes to another place or time of day")


def vehicle_interior(specs: list[dict[str, Any]], english: dict[str, Any] | None = None) -> bool:
    """True when the chunk plays inside a vehicle (seats, windshield, 'inside the car') -- VEHICLE_WINDOW_HOLD_V1."""
    return _location_kind.vehicle_interior_text(_location_text(specs, english))


def _location_text(specs: list[dict[str, Any]], english: dict[str, Any] | None = None) -> str:
    parts = [str(((sp.get("space") or {}) if isinstance(sp.get("space"), dict) else {}).get(key) or "")
             for sp in specs or [] if isinstance(sp, dict) for key in ("location_en", "subspace_en")]
    for sp in specs or []:
        cont = sp.get("continuity") if isinstance(sp, dict) and isinstance(sp.get("continuity"), dict) else {}
        for row in list((cont.get("people") or {}).values()) + list(sp.get("cast") or []):
            if isinstance(row, dict) and row.get("where_en"):
                parts.append(str(row["where_en"]))
    v2e = (english or {}).get("director_v2") if isinstance(english, dict) else None
    if isinstance(v2e, dict):
        parts.append(str(v2e.get("setting") or ""))
    return " ".join(p for p in parts if p)


def open_location(specs: list[dict[str, Any]], english: dict[str, Any] | None = None) -> bool:
    """True when the chunk's location text names an outdoor place or a vehicle and no room (OPEN_LOCATION_WORDING_V1).

    The text is the H3 English contract's ``director_v2.setting`` (what the prompt itself says the place is -- a
    compiled unit's specs carry only the location ids, El hombre de España E01 VU-003) plus any authored
    ``space.location_en`` / ``subspace_en``."""
    parts = [str(((sp.get("space") or {}) if isinstance(sp.get("space"), dict) else {}).get(key) or "")
             for sp in specs or [] if isinstance(sp, dict) for key in ("location_en", "subspace_en")]
    # where the people stand (「on the second stone step outside the hotel entrance」, El hombre de España VU-007):
    # the setting line may only describe the light
    for sp in specs or []:
        cont = sp.get("continuity") if isinstance(sp, dict) and isinstance(sp.get("continuity"), dict) else {}
        for row in list((cont.get("people") or {}).values()) + list(sp.get("cast") or []):
            if isinstance(row, dict) and row.get("where_en"):
                parts.append(str(row["where_en"]))
    v2e = (english or {}).get("director_v2") if isinstance(english, dict) else None
    if isinstance(v2e, dict):
        parts.append(str(v2e.get("setting") or ""))
    return _location_kind.open_location_text(" ".join(p for p in parts if p))


#: OPEN_LOCATION_WORDING_V1: the whole-clip object hold for an outdoor / vehicle chunk (no "room", no "furnishings")
OPEN_NO_NEW_OBJECTS = ("no object appears beyond the props listed here and the location's fixed features in the "
                       "pictures; nothing is brought in to receive an action or its result")


def _v2():
    try:
        from tools import h3_director_prompt_v2 as v2  # noqa: PLC0415
    except ModuleNotFoundError:  # pragma: no cover
        import h3_director_prompt_v2 as v2  # type: ignore  # noqa: PLC0415
    return v2


def _delivery(text: str) -> str:
    text = _en(text)
    if not text:
        return ""
    try:
        v2 = _v2()
        text = v2._DELIVERY_POINTS_AT_WORDS.sub("", text)
        text = ", ".join(p.strip() for p in re.split(r"[,;]", text) if p.strip() and not v2._DELIVERY_META.search(p))
    except Exception:  # noqa: BLE001
        pass
    return text.strip(" ,.;")[:160]


#: overall_soundscape (owner 2026-12-03, 0899 E24 "voices have flat emotion"): said once per chunk -- the per-line
#: Delivery sentences carry each line's emotion; this asks for acted (not read) speech and one voice per person
PERFORMED_VOICES = ("The dialogue is acted, not read: every line carries its emotion in the voice, with clear changes "
                    "in pitch, pace and volume; each person keeps one unchanged voice from the first line to the last.")
#: the compiler's filler for a line without a vocal note ("No vocal quality is specified.", "clear and natural, the
#: voice unchanged") -- read by H3 as a flat, neutral read; dropped (the emotion word, when the writer gave one, stays)
_FILLER_DELIVERY = re.compile(r"no vocal quality|not specified|clear and natural|the voice unchanged", re.I)


def delivery_sentence(perf: Any) -> str:
    """``Delivery: <emotion / contour>.`` for one chunk line (h3_director_prompt_v2.stamped_delivery: the writer's
    voice contour, meta and word-pointing clauses removed), or "" when the writer gave no vocal note and no emotion
    of its own (a defaulted emotion word is not one: E28 review)."""
    if not isinstance(perf, dict):
        return ""
    try:
        v2 = _v2()
        text, _redo = v2.stamped_delivery(perf)
    except Exception:  # noqa: BLE001
        text = ""
    body = re.sub(r"^Delivery:\s*", "", text).strip(" .")
    if body and _FILLER_DELIVERY.search(body):
        emotion = []
        if str(perf.get("emotion_basis") or "") not in ("", "default"):
            try:
                emotion = _v2()._emotion_words(perf.get("emotion"))
            except Exception:  # noqa: BLE001
                emotion = []
        body = (" and ".join(emotion[:2]) + ", the pitch and volume rising and falling with the meaning"
                if emotion else "")
    if not body or _CJK.search(body):
        return ""
    return f"Delivery: {body[0].upper()}{body[1:]}."


_AGE = re.compile(r"(\d{1,2})\s*[-–—~～至到]\s*(\d{1,2})")


def _fight_beat(action: dict[str, Any]) -> bool:
    """ACTION_BEATS_V1: a silent shot that is a fight beat (the compiler marked it, or its action is a fight move)."""
    module = _runtime_module("action_beats")
    combat = bool(module is not None and module.is_combat(str(action.get("primary_action") or "")))
    beat = action.get("action_beat") if isinstance(action.get("action_beat"), dict) else None
    if beat and str(beat.get("source") or "") != "writer":
        return True  # the compiler split a fight paragraph into its moves
    # NONCOMBAT_BUSINESS_V1 (焚骨宴 E10-VU-001/003, 2026-12-12): a one-beat "writer" mark from a contract compiled before
    # the fix (侧身让出半步 read as a fight move) is not a fight beat unless its action really is one
    return combat


def _action_kinds():
    return _runtime_module("action_kinds")


def _lower_first_en(text: str) -> str:
    return text[:1].lower() + text[1:] if text[:2] != text[:2].upper() else text


def _content_intensity(unit: dict[str, Any]) -> str:
    """ACTION_KINDS_V1: 'full' | 'platform' (env > unit > runtime qingshan.json project.content_intensity)."""
    module = _action_kinds()
    if module is None:
        return "platform"
    try:
        return module.intensity(unit)
    except Exception:  # noqa: BLE001
        return "platform"


def _action_kind_rows(spec: dict[str, Any], action: dict[str, Any], perf: dict[str, Any], act: str, listen_zh: str,
                      changes: list[str], said: set[str], level: str, soften: bool) -> list[str]:
    """The ACTION_KINDS_V1 sentences of one shot ([] when it is no action beat).  Classified on the writer's own
    words (zh action + reaction + visible business), the English only when there are none.  Never raises."""
    module = _action_kinds()
    if module is None:
        return []
    try:
        authored = perf.get("authored") if isinstance(perf.get("authored"), dict) else {}
        zh = " ".join(str(x) for x in (action.get("primary_action"), listen_zh, authored.get("visible"),
                                       authored.get("end")) if x)
        en = " ".join([act or "", _en(action.get("listener_reaction_en")) if isinstance(
            action.get("listener_reaction_en"), str) else "", " ".join(changes)])
        texts = (zh,) if _CJK.search(zh or "") else (en,)
        if str(spec.get("dialogue") or "").strip():
            # SPOKEN_LINE_NO_KIND_V1 (Mac line L01 E02 VU-009, 2026-12-09): 「不想死就滚！」 got a generic "Energy strike"
            # because its business looks at "the trembling pillar of light" -- on a spoken line only the line's own
            # written action (quotes dropped) can start a kind; the listener's reaction still tells a hit
            own = re.sub(r"「[^」]*」|“[^”]*”", "", str(action.get("primary_action") or ""))
            if not module.classify(own if _CJK.search(own) else (act or ""), fight=False):
                return []
        kinds = module.classify(*texts, fight=_fight_beat(action) and not str(spec.get("dialogue") or "").strip())
        if not kinds:
            return []
        fires = module.fired(*texts) if hasattr(module, "fired") else True
        return module.shot_sentences(kinds, hit=module.has_hit(*texts), level=level, soft=soften, said=said,
                                     fires=fires)
    except Exception:  # noqa: BLE001 -- motion words never break a render
        return []


def _likeness_risk(label: str, zh_name: str = "") -> str:
    """LIKENESS_GUARD_V1: the subject clause for a character whose name is a famous role / a public figure."""
    module = _runtime_module("likeness_guard")
    try:
        return module.video_note() if module is not None and module.check(label, [zh_name] if zh_name else []) \
            else ""
    except Exception:  # noqa: BLE001
        return ""


def _runtime_module(name: str):
    """A lines/nalu/runtime/tools module by name, or None where it is not shipped."""
    import importlib  # noqa: PLC0415
    try:
        return importlib.import_module(name)
    except ModuleNotFoundError:
        runtime_tools = Path(__file__).resolve().parents[1] / "lines/nalu/runtime/tools"
        if runtime_tools.is_dir() and str(runtime_tools) not in sys.path:
            sys.path.append(str(runtime_tools))
        try:
            return importlib.import_module(name)
        except ModuleNotFoundError:  # pragma: no cover
            return None


def _persona_module():
    """lines/nalu/runtime/tools/voice_persona.py, or None where it is not shipped."""
    try:
        import voice_persona as module  # type: ignore
        return module
    except ModuleNotFoundError:
        runtime_tools = Path(__file__).resolve().parents[1] / "lines/nalu/runtime/tools"
        if runtime_tools.is_dir() and str(runtime_tools) not in sys.path:
            sys.path.append(str(runtime_tools))
        try:
            import voice_persona as module  # type: ignore
            return module
        except ModuleNotFoundError:  # pragma: no cover
            return None


def _entity(unit: dict[str, Any], cid: str) -> dict[str, Any]:
    return next((r for r in unit.get("character_entities") or []
                 if isinstance(r, dict) and str(r.get("character_id") or "") == str(cid)), {})


def persona_words(unit: dict[str, Any], cid: str) -> str:
    """The speaker's voice persona in English ("low, hoarse and rasping, slow and venomous, a sneer under every
    word"; owner 2026-12-04, 焚骨宴 E01) -- "" when the character has none, or is the active ROAN job's host (the host's
    own voice is the timbre: VOICE-CONSENT-1)."""
    vp = _persona_module()
    if vp is None:
        return ""
    row = next((r for r in unit.get("character_entities") or []
                if isinstance(r, dict) and str(r.get("character_id") or "") == str(cid)), {})
    words = vp.prompt_words(row)
    if words and str(cid) in vp.host_character_ids():
        return ""
    return words


def _speaker_sex(unit: dict[str, Any], cid: str) -> str:
    try:
        return str(_v2().speaker_voice_gender(unit, cid) or "")
    except Exception:  # noqa: BLE001
        return ""


def accent_words(unit: dict[str, Any], cid: str, said: str = "") -> str:
    """"a Southern British English accent": the locked voice's accent (lines/nalu/runtime/tools/voice_accent.py), ""
    when unknown or when ``said`` (the persona words) already names one."""
    if _persona_module() is None or re.search(r"\baccent", said, re.I):  # also puts the runtime tools on the path
        return ""
    import voice_accent  # type: ignore  # noqa: PLC0415
    return voice_accent.clause(voice_accent.prompt_accent(unit, cid))


def same_sex_voices_sentence(sids: list[str], noun: str) -> str:
    """Two women (or two men) speak in one clip: E03 of ROAN "Everyday finds" gave the British woman's line to the
    American one in three takes out of three.  Said once, right after the voice definitions."""
    return f"{', '.join(sids[:-1])} and {sids[-1]} are different {noun}: each keeps their own voice and accent."


def voice_words(unit: dict[str, Any], cid: str) -> str:
    """"a 45-to-55-year-old man's voice" (gender + the registered apparent age) for a speaker, followed by the
    character's voice persona when the series bible gives one and the locked voice's accent -- the same words in every
    chunk of the episode; "" when nothing is known."""
    try:
        gender = _v2().speaker_voice_gender(unit, cid)
    except Exception:  # noqa: BLE001
        gender = None
    row = next((r for r in unit.get("character_entities") or []
                if isinstance(r, dict) and str(r.get("character_id") or "") == str(cid)), {})
    age = _AGE.search(str(row.get("apparent_age_range") or ""))
    noun = "woman" if gender == "female" else "man" if gender == "male" else ""
    persona = persona_words(unit, cid)
    accent = accent_words(unit, cid, persona)
    tail = (f", {persona}" if persona else "") + (f", with {accent}" if accent else "")
    if age and noun:
        lo, hi = int(age.group(1)), int(age.group(2))
        if lo < 18:
            noun = "girl" if noun == "woman" else "boy"
        article = "an" if lo in (8, 11, 18) or 80 <= lo <= 89 else "a"
        return f"{article} {lo}-to-{hi}-year-old {noun}'s voice{tail}"
    if noun:
        return f"a {noun}'s voice{tail}"
    if persona:
        return f"a voice that is {persona}" + (f", with {accent}" if accent else "")
    return f"a voice with {accent}" if accent else ""


def _labels(unit: dict[str, Any], plan: dict[str, Any], ids: Iterable[str]) -> dict[str, str]:
    out = {}
    for cid in ids:
        try:
            out[cid] = _v2().subject_label(unit, plan, cid)
        except Exception:  # noqa: BLE001
            row = next((r for r in unit.get("character_entities") or [] if r.get("character_id") == cid), {})
            out[cid] = _en(row.get("english_name")) or cid
    return out


def _target(gaze: Any, labels: dict[str, str], prop_names: dict[str, str]) -> str:
    gaze = gaze if isinstance(gaze, dict) else {}
    if gaze.get("kind") == "lens":
        return "LENS"
    if gaze.get("kind") == "person":
        return labels.get(str(gaze.get("id")), "")
    if gaze.get("kind") == "prop" and gaze.get("id"):
        name = prop_names.get(str(gaze["id"]))
        return f"the {name}" if name else ""
    return ""


def short_prop_name(what: str) -> str:
    """The noun phrase a description starts with ("narrow, straight sword with ..." -> "narrow, straight sword with
    ...", never the lone adjective "narrow": Mac line L02 read "the narrow is now in Su Ran's left hand")."""
    what = re.sub(r"^(?:a|an|the)\s+", "", _en(what), flags=re.I)
    chunks = [c.strip() for c in re.split(r"[,;]|\.(?:\s|$)", what) if c.strip()]
    if not chunks:
        return ""
    name = NOUN_VERB_CUT.split(chunks[0], maxsplit=1)[0].strip() or chunks[0]  # PROP_NOUN_BEFORE_VERB_V1
    if len(name.split()) == 1 and len(chunks) > 1:
        name = f"{name}, {chunks[1]}"
    return name


def _prop_names(specs: list[dict[str, Any]]) -> dict[str, str]:
    names: dict[str, str] = {}
    for spec in specs:
        cont = spec.get("continuity") or {}
        for row in (cont.get("props") or []) + (cont.get("held") or []):
            what = _en(row.get("name_en")) or short_prop_name(row.get("what_en"))
            if row.get("prop_id") and what:
                names.setdefault(str(row["prop_id"]), re.sub(r"^(?:a|an|the)\s+", "", what, flags=re.I))
        for row in spec.get("props") or []:
            what = short_prop_name(row.get("english_name") or row.get("description_en"))
            if row.get("prop_id") and what:
                names.setdefault(str(row["prop_id"]), what)
    return names


#: PROP_HANDOVER_V1 (Mac line L02 E01, owner review 2026-12-08): a hand-held object written into the wardrobe ("a
#: black-lacquered longbow in his left hand") came back in every chunk after the bow was thrown down -- what a hand
#: holds belongs to the prop ledger, never to the costume
WARDROBE_HELD = re.compile(r"(?i)\b(?:in|holding|holds|carrying|carries|gripping|grips|clutching)\b[^;,]*\bhands?\b|"
                           r"\b(?:left|right) hand\b")
#: a prop worn on the body (the ledger place "<name>.脸"): it stays there in every shot unless a shot moves it
WORN_PLACE = re.compile(r"^(?P<who>[^.]+)\.(?P<part>脸|面|脸上|头|头上|发|发间|颈|脖子|腰|腰间|背|背上|身上)$")
WORN_PART_EN = {"脸": "face", "面": "face", "脸上": "face", "头": "head", "头上": "head", "发": "hair", "发间": "hair",
                "颈": "neck", "脖子": "neck", "腰": "waist", "腰间": "waist", "背": "back", "背上": "back",
                "身上": "body"}
#: a silent fight beat (ACTION_BEATS_V1): the path of the move and its contact, never a held pose
FIGHT_MOTION_SENTENCE = ("This is a fight beat in continuous motion, never a held pose: the move starts in the first "
                         "instant, travels its whole path, its contact lands around the middle of the shot, and the "
                         "body or weapon it meets is driven back or knocked aside before the cut")


def wardrobe_without_held(text: str, prop_names: Iterable[str] = (), action_text: str = "") -> str:
    """The costume words without any clause about what a hand holds (the prop ledger states that), without any clause
    naming a ledger prop of the unit (``prop_names``, WARDROBE_NOT_LEDGER_PROP_V1) and with an optional / occasional
    garment resolved to not worn unless ``action_text`` names it (OPTIONAL_GARMENT_RESOLVED_V1, tools/wardrobe_text.py)."""
    parts = [p for p in re.split(r"\s*;\s*", _en(text)) if p.strip()]
    out = []
    for part in parts:
        clauses = [c for c in re.split(r"\s*,\s*", part) if c.strip() and not WARDROBE_HELD.search(c)]
        if clauses:
            out.append(", ".join(clauses))
    words = "; ".join(out)
    if not words:
        return words
    # WARDROBE_NOT_LEDGER_PROP_V1 (El hombre de España E01 ~60-66 s, two pens at once: "a black pen in the chest
    # pocket" in the costume while the ledger's PROP-PEN was in her hand) / OPTIONAL_GARMENT_RESOLVED_V1 (Red Chief
    # E01 64.7-78.7 s: "a soft-brimmed fedora that he seldom wears" -> Sam's hat on / off / on / off)
    return _wardrobe_text.clean_costume_en(words, prop_names=prop_names, action_text=action_text) or words


def costume_prop_names(specs: list[dict[str, Any]]) -> list[str]:
    """WARDROBE_NOT_LEDGER_PROP_V1: the unit's ledger props a costume must not restate -- every prop of the unit's
    shots except one worn on the body at the unit's first frame (a mask on the face stays part of the look)."""
    worn: set[str] = set()
    first = (((specs[0].get("continuity") or {}).get("state") or {}).get("start") or {}) if specs else {}
    for pid, st in ((first.get("props") or {}) if isinstance(first.get("props"), dict) else {}).items():
        if WORN_PLACE.match(str((st or {}).get("place") or "")):
            worn.add(str(pid))
    names: list[str] = []
    for spec in specs:
        cont = spec.get("continuity") if isinstance(spec.get("continuity"), dict) else {}
        for row in (cont.get("props") or []) + (cont.get("held") or []) + (spec.get("props") or []):
            if not isinstance(row, dict) or str(row.get("prop_id") or "") in worn:
                continue
            for key in ("name_en", "what_en", "english_name", "description_en"):
                value = _en(row.get(key))
                if value and value not in names:
                    names.append(value)
    return names


#: PROP_NOUN_BEFORE_VERB_V1 (El hombre de España E01): a prop description written as a sentence names the prop up to
#: its verb ("hotel note has only ..." -> "hotel note"); = continuity_plan.NOUN_VERB_CUT
NOUN_VERB_CUT = re.compile(r"\s+(?:has|have|had|is|are|was|were|bears|shows|carries|lies|sits|reads|stays|remains"
                           r"|looks|appears|becomes|gets)\b", re.I)


def _noun_only(name: str) -> str:
    """'paper packet containing fine white powder ...' -> 'paper packet' (the hands sentence names, never describes)."""
    head = re.split(r"\s+(?:with|containing|that|which|whose|made of|its|wound|on|in|from|kept)\b", name, maxsplit=1)[0]
    return NOUN_VERB_CUT.split(head, maxsplit=1)[0].strip() or head


def hands_sentence(starts: dict[str, dict[str, str]], people: list[str], label_of: Any,
                   names: dict[str, str]) -> str:
    """'At the first frame Luo Ming holds the sword in the right hand, the left hand empty; Su Changjin's hands are
    empty': who holds what in which hand, and whose hands are empty (PROP_HANDOVER_V1)."""
    parts = []
    for cid in people:
        held = [(str(st.get("hand") or ""), _noun_only(names.get(pid) or "prop")) for pid, st in starts.items()
                if str(st.get("holder") or "") == cid]
        label = label_of(cid)
        if not label:
            continue
        if not held:
            parts.append(f"{label}'s hands are empty")
            continue
        both = [n for h, n in held if h == "both"]
        if both:
            parts.append(f"{label} holds the {both[0]} in both hands")
            continue
        rows = [f"the {n} in the {h} hand" if h in ("left", "right") else f"the {n}" for h, n in held]
        used = {h for h, _ in held}
        free = [h for h in ("right", "left") if h not in used]
        tail = f", the {free[0]} hand empty" if len(held) == 1 and free else ""
        parts.append(f"{label} holds " + " and ".join(rows) + tail)
    return ("At the first frame " + "; ".join(parts) + "; nobody holds anything else") if parts else ""


#: ONE_BODY_PER_SHOT_V1 (Red Chief E01 final review, 2026-12-15: the driver twice in one frame at 71.5 s, a hat that
#: came and went, an eye injury reset between shots): every chunk with people, every render style.  A compact
#: negative; a base still over the first-take budget once every restatement is spent shrinks it to 45 runes
#: (h3_prompt_fit ONE_BODY_COMPACT).
ONE_BODY_SENTENCE = ("Each person is in the frame at most once, never twinned; a prop, garment or injury shown "
                     "earlier in the scene stays as it was.")


#: every chunk (owner 2026-12-04, after 焚骨宴 E01 VU-004 where H3 invented a white enamel basin in the yard): the
#: frame holds only the people, the listed props and the room's fixed set dressing
NO_NEW_OBJECTS = ("no object appears beyond the props listed here and the room's fixed furnishings in the pictures; "
                  "nothing is brought in to receive an action or its result")
PROP_HAND_EN = {"left": "left hand", "right": "right hand", "both": "both hands"}


def _place_holder(place: str, zh_names: dict[str, str] | None) -> str:
    """'秋雁.怀中' -> the id of 秋雁 (a prop placed on a person), else ''."""
    head = str(place or "").split(".", 1)[0].strip()
    return next((cid for cid, name in (zh_names or {}).items() if name and head == name), "") if "." in str(
        place or "") else ""


def chunk_props(specs: list[dict[str, Any]], label_of: Any, *, on_screen: Iterable[str] | None = None,
                zh_names: dict[str, str] | None = None, movers: Iterable[str] = ()
                ) -> tuple[str, dict[str, dict[str, str]]]:
    """('Props: the hard wooden staff ..., in Zhao Liu's both hands; the coarse earthen washing basin ..., at Ashi's
    right hand, behind the washbasin at the far edge under the corridor', {prop_id: start state}): every prop the
    chunk's shots stage (CONTINUITY_V1 ``continuity.props``: description ``what_en`` + start holder / hand / place),
    described once, where it is at the first frame.  The holder's own position (``continuity.people`` /
    ``present`` ``where_en``) places a held or hand-side object in the room.  ``label_of(cid)`` -> English label.

    ``on_screen`` (焚骨宴 E02 VU-001 / VU-004, 2026-12-05): a prop whose holder is not on screen in this chunk is
    not listed -- "the sewing basket -- in Qiuyan's arms" with no Qiuyan in the chunk made H3 put the basket in the
    nearest woman's hands (a prop jump at the next cut).  A prop an on-screen person carries without the shot naming
    it (``continuity.held``: the basin in Ashi's hand while she grinds petals) IS listed, so it is not swapped for
    another object.  ``movers``: people who change place in the chunk -- their hand props are placed by the hand
    only, never at the opening position they leave."""
    rows: dict[str, dict[str, Any]] = {}
    changes: dict[str, str] = {}  # PROP_LIFECYCLE_STATE_V1: the shot of the chunk that changes a prop's state
    where: dict[str, str] = {}
    present = set(on_screen) if on_screen is not None else None
    moving = set(movers or ())
    for spec in specs:
        cont = spec.get("continuity") if isinstance(spec.get("continuity"), dict) else {}
        for key in ("present", "people"):
            for cid, row in (cont.get(key) or {}).items():
                if isinstance(row, dict) and _en(row.get("where_en")):
                    where.setdefault(str(cid), _en(row["where_en"]).rstrip("."))
        for row in cont.get("props") or []:
            if isinstance(row, dict) and row.get("prop_id"):
                rows.setdefault(str(row["prop_id"]), row)
                if row.get("state_phase") == "changing" and _en(row.get("change_en")):
                    changes.setdefault(str(row["prop_id"]), _en(row["change_en"]))
        if present is not None:
            for row in cont.get("held") or []:
                holder = str(((row or {}).get("start") or {}).get("holder") or "") if isinstance(row, dict) else ""
                if isinstance(row, dict) and row.get("prop_id") and holder in present:
                    rows.setdefault(str(row["prop_id"]), row)
    parts: list[str] = []
    starts: dict[str, dict[str, str]] = {}
    for pid, row in rows.items():
        what = re.sub(r"^(?:a|an|the)\s+", "", _en(row.get("what_en")) or _en(row.get("name_en")), flags=re.I)
        if not what:
            continue
        start = row.get("start") if isinstance(row.get("start"), dict) else {}
        holder = str(start.get("holder") or "") or _place_holder(str(start.get("place") or ""), zh_names)
        if present is not None and holder and holder not in present:
            continue  # with its holder, off screen
        starts[pid] = {k: str(v) for k, v in start.items()}
        label = label_of(holder) if holder and start.get("holder") else ""
        if label:
            pos = f"at {label}'s {PROP_HAND_EN.get(str(start.get('hand') or ''), 'hand')}"
            if where.get(holder) and holder not in moving:
                pos += f", {where[holder][:1].lower() + where[holder][1:]}"
        else:
            pos = _en(start.get("place_en")).rstrip(".")
            pos = pos[:1].lower() + pos[1:] if pos else ""
        change = changes.get(pid, "") if row.get("state_phase") in ("before", "changing") else ""
        parts.append(f"the {what[:1].lower() + what[1:].rstrip('.')}" + (f" -- {pos}" if pos else "")
                     + (f" (only later in this part, {change.rstrip('.')})" if change else ""))
    return ("Props: " + "; ".join(parts)) if parts else "", starts


def _redo_sentences(unit: dict[str, Any]) -> list[str]:
    """The engine redo's measured problem in plain words (q2_auto_redo ``h3_redo_findings``), so a chunk redo is not
    the same request again (h3_provider_english_contract.REDO_FINDING_SENTENCES)."""
    try:
        try:
            from tools import h3_provider_english_contract as _ec  # noqa: PLC0415
        except ImportError:  # pragma: no cover - flat sys.path deployments
            import h3_provider_english_contract as _ec  # type: ignore  # noqa: PLC0415
        return list(_ec.redo_finding_sentences(unit))
    except Exception:  # noqa: BLE001
        return []


def sid_of(spec: dict[str, Any]) -> str:
    return str((spec.get("role_semantic_disambiguation") or {}).get("dialogue_speaker_id")
               or (spec.get("action") or {}).get("subject_id") or "")


def _person_fact(text: str, labels: Iterable[str]) -> bool:
    """A position / gaze fact ("Ashi is seated ..."), not a prop one ("Ashi's right hand holds the pouch")."""
    return any(text.startswith(label + " is ") for label in labels if label)


_FILLER = re.compile(r"\bsays the line to\b|\bspeaks the line\b|\bsays (?:her|his|their) line\b|"
                     # FILLER_SPEAKS_LINE_V1 (焚骨宴 E13 VU-005, 2026-12-15): the English contract's paraphrase "Ashi
                     # speaks her line to Du Tuiguan." -- the whole sentence only, never a real action that speaks
                     r"^(?-i:[A-Z][\w'-]*(?: [A-Z][\w'-]*){0,3}) speaks (?:her|his|their) line"
                     r"(?: to [^.;,]{1,60})?\.?$", re.I)
#: the filler's two names (speaker, addressee): "<who> says the line to <whom>" / "<who> speaks her line to <whom>"
_FILLER_NAMES = re.compile(r"^(?P<who>[^.;,]{1,60}?) (?P<verb>(?:says|speaks) (?:the|her|his|their) line)"
                           r"(?: to (?P<whom>[^.;,]{1,60}?))?(?P<end>\.?)$", re.I)


_NAME_ONLY = re.compile(r"(?:the )?[A-Z][\w'-]*(?: [A-Z][\w'-]*){0,3}")


def filler_with_labels(act: str, speaker: str, listener: str) -> str:
    """FILLER_NAMES_V1 (焚骨宴 E13 VU-005, 2026-12-15): a filler that stays (the writer authored no business for the
    shot) names its people with the prompt's own English labels.  The screenplay compiler builds it from the cast
    row's english_name (screenplay_compile._en_name: "Du Tuiguan", "Liu Mama") while every other sentence of the
    prompt uses the English contract's subject labels ("Judge Du", "Matron Liu") -- two names for one person.
    ``speaker`` / ``listener`` are those labels ("" = keep the written name).  Not a filler: unchanged."""
    m = _FILLER_NAMES.match(str(act or "").strip())
    if not m or not _FILLER.search(act) or not all(
            _NAME_ONLY.fullmatch(g) for g in (m.group("who"), m.group("whom")) if g is not None):
        return act  # an action around the filler words ("Ashi bows and says the line to ...") is left as written
    who = speaker or m.group("who")
    whom = (listener or m.group("whom")) if m.group("whom") else ""
    return f"{who} {m.group('verb')}" + (f" to {whom}" if whom else "") + m.group("end")


def _content_bigrams(text: str) -> set[tuple[str, str]]:
    words = [w for w in re.findall(r"[a-z]{3,}", str(text or "").lower())
             if w not in {"the", "and", "with", "while", "then", "her", "his", "their", "from", "into", "she", "him"}]
    return set(zip(words, words[1:]))


def authored_business_rows(perf: dict[str, Any], act: str, label: str) -> list[str]:
    """CHUNK_AUTHORED_BUSINESS_V1 (Mac line L03 E01 S03-18..21, 2026-12-08): the writer's @演 做 (visible) and 收 (end)
    for the speaker, rendered next to the shot's chosen action -- they were consulted only when that action was a
    filler, so a real lead action (raises the gun) dropped the trigger pull, the knife cut and the closing eyes.
    A row already said by the chosen action (most of its words in it) is not repeated."""
    authored = perf.get("authored_en") if isinstance(perf.get("authored_en"), dict) else {}
    if not label or not authored:
        return []
    said = _content_bigrams(act)
    out: list[str] = []
    for key in ("visible", "end"):
        text = _no_inner(_en(authored.get(key))).strip().rstrip(".")
        pairs = _content_bigrams(text)
        if not text or (pairs and len(pairs & said) >= 0.6 * len(pairs)) or (not pairs and text.lower() in act.lower()):
            continue
        lead = f"While {label} speaks" if key == "visible" else f"By the end of {label}'s line"
        keep = text.lower().startswith(label.lower()) or text[:2].isupper()
        out.append(f"{lead}, {text if keep else text[:1].lower() + text[1:]}.")
    return out


def posture_holds(specs: list[dict[str, Any]], subjects_order: list[str], first_move: Iterable[str],
                  labels: dict[str, str]) -> list[str]:
    """"<label> stays <posture>" for each on-screen person whose posture is one value across the chunk, who does
    not move in it and whose posture no shot declares changing."""
    out: list[str] = []
    first_move = set(first_move)
    postures: dict[str, set[str]] = {}
    changed: set[str] = set()
    for spec in specs:
        # a posture change the contract declares in any shot of the chunk (姿=Diego=站→跪地) is never a whole-chunk
        # hold, even when the start state carries no posture for him (Mac line L03 E01 VU-003: "Diego stays
        # kneeling" in every shot while a knee strike drops him to his knees)
        for cid, change in (((spec.get("continuity") or {}).get("posture_changes") or {}).items()):
            if isinstance(change, dict) and change.get("from") != change.get("to"):
                changed.add(str(cid))
        st = (spec.get("continuity") or {}).get("state") or {}
        for side in ("start", "end"):
            for cid, row in ((st.get(side) or {}).get("people") or {}).items():
                if row.get("posture"):
                    postures.setdefault(cid, set()).add(row["posture"])
    homes_zh = {str(cid): str((row or {}).get("where") or "") for spec in specs
                for cid, row in (((spec.get("continuity") or {}).get("people") or {}).items()) if isinstance(row, dict)}
    for cid in subjects_order:
        if len(postures.get(cid, set())) == 1 and cid not in first_move and cid not in changed:
            posture = next(iter(postures[cid]))
            if posture == "leaning" and "靠" in homes_zh.get(cid, "") and not re.search(
                    r"靠(?:着|在|墙|柱|椅背|枕|引枕|门框|榻背|床头)|倚", homes_zh.get(cid, "")):
                continue  # 靠门 / 最靠里 is a place (near the door, innermost), not a lean
            out.append(f"{labels[cid]} stays {posture}")
    return out


def render_unit(unit: dict[str, Any], plan: dict[str, Any], english: dict[str, Any],
                crossmodal_rows: list[dict[str, Any]]) -> tuple[str, dict[str, Any]]:
    """The SCENE_CHUNK prompt of one compiled chunk unit (official reference format, several shots, one voice per
    speaker).  Raises ValueError with an ``H3_SCENE_CHUNK_*`` code when the unit cannot be rendered."""
    uid = str(plan.get("unit_id") or unit.get("unit_id"))
    block = chunk_block(unit)
    specs = [s for s in unit.get("ordered_prompt_specs") or [] if isinstance(s, dict)]
    if not block or not specs:
        raise ValueError(f"{uid}:H3_SCENE_CHUNK_BLOCK_MISSING")
    if block.get(EXCHANGE_FIELD) and exchange_active():
        return render_exchange(unit, plan, english)
    starts = list(block.get("starts") or [])
    angles = list(block.get("angles") or [])
    shot_ids = list(block.get("shot_ids") or [])
    held = list(block.get(HELD_FIELD) or [])
    if len(starts) != len(specs):
        raise ValueError(f"{uid}:H3_SCENE_CHUNK_SHOT_COUNT:{len(starts)}!={len(specs)}")
    language = str(unit.get("dialogue_language") or "zh")
    tag = LANG_TAG.get(language, "Chinese")
    refs = [r if isinstance(r, dict) else {"path": str(r)} for r in unit.get("reference_images") or []]
    identity = {int(r["reference_index"]): r for r in (unit.get("provider_scope_projection") or {})
                .get("reference_identity_bindings") or [] if r.get("reference_index") is not None}
    face_picture: dict[str, int] = {}
    creature_picture: dict[str, int] = {}  # CREATURE_PLATE_V1
    creatures = creature_rows([s for s in unit.get("ordered_prompt_specs") or [] if isinstance(s, dict)])
    prop_picture: dict[str, int] = {}  # HERO_PROP_PLATE_V1
    plates: list[dict[str, Any]] = []
    for index, ref in enumerate(refs, 1):
        bound = identity.get(index) or {}
        cid = str(bound.get("entity_id") or ref.get("entity_id") or "")
        role = str(ref.get("role") or "")
        if index > 1 and cid in creatures and cid not in creature_picture:
            creature_picture[cid] = index
        elif index > 1 and cid.startswith("CHAR-") and cid not in face_picture:
            face_picture[cid] = index
        elif index > 1 and is_prop_picture(cid, role, creatures) and cid not in prop_picture:
            prop_picture[cid] = index  # HERO_PROP_PLATE_V1
        elif index > 1 and role in (PLATE_ROLE, LOCATION_ROLE):
            named = re.search(r"_ANGLE_([A-Z]+)\.", str(ref.get("path") or ""))
            angle = str(ref.get("angle") or (named.group(1) if named and role == PLATE_ROLE else "MASTER")).upper()
            if not any(p["angle"] == angle for p in plates):
                empty = role == PLATE_ROLE or location_reference_is_empty(ref)
                notes, people_note = ((_OPEN_PLATE_NOTE, OPEN_PEOPLE_PLATE_NOTE) if open_location(specs, english)
                                      else (_PLATE_NOTE, PEOPLE_PLATE_NOTE))
                plates.append({"angle": angle, "picture": index, "empty": empty,
                               "note": _en(ref.get("note_en")) or (notes.get(angle, notes["MASTER"]) if empty
                                                                   else people_note)})
    # people / speakers
    people: list[str] = []
    for spec in specs:
        for row in spec.get("cast") or []:
            cid = str(row.get("character_id") or "")
            if cid and row.get("face_visibility") != "OFFSCREEN_VOICE_ONLY" and cid not in people:
                people.append(cid)
    voice_of = {str(r.get("character_id")): r for r in crossmodal_rows or [] if r.get("character_id")}
    order: list[str] = []
    for spec in specs:
        sid = str((spec.get("role_semantic_disambiguation") or {}).get("dialogue_speaker_id") or "")
        if str(spec.get("dialogue") or "").strip() and sid and sid not in order:
            order.append(sid)
    subjects_order = order + [c for c in people if c not in order]
    labels = _labels(unit, plan, subjects_order)
    # WRONG_VOICE_REDO_V1 (owner 2026-12-08): the S6 redo of a chunk whose line QA heard a line in another speaker's
    # voice binds exactly those lines to their own voice (redo_prompt_revision.wrong_voice_lines)
    wrong_voice = {str(r.get("shot_id")): str(r.get("heard") or "")
                   for r in ((unit.get("h3_redo_revision") or {}).get("voice_lines") or []) if isinstance(r, dict)}
    zh_names: dict[str, str] = {}
    for spec in specs:
        for row in spec.get("cast") or []:
            if row.get("character_id") and str(row.get("character") or "").strip():
                zh_names.setdefault(str(row["character_id"]), str(row["character"]).strip())
    for row in unit.get("character_entities") or []:
        if isinstance(row, dict) and row.get("character_id") and str(row.get("canonical_name") or "").strip():
            zh_names.setdefault(str(row["character_id"]), str(row["canonical_name"]).strip())
    # who changes place in which shot (first shot index per person): their opening position is not restated from
    # that shot on, they hold no posture for the whole clip, and their hand props are placed by the hand only
    first_move: dict[str, int] = {}
    for i, spec in enumerate(specs):
        for cid in shot_movers(spec, zh_names):
            first_move.setdefault(cid, i)
    v2e = english.get("director_v2") if isinstance(english.get("director_v2"), dict) else {}
    wardrobe = (v2e.get("subjects") or {}) if isinstance(v2e.get("subjects"), dict) else {}
    anime = False
    cartoon = False  # anime_look=us_tv_cartoon
    try:
        try:
            from tools import render_style as _rs  # noqa: PLC0415
        except ModuleNotFoundError:  # pragma: no cover
            import render_style as _rs  # type: ignore  # noqa: PLC0415
        anime = bool(_rs.is_anime(unit))
        cartoon = anime and _rs.is_us_cartoon(_rs.look_of(unit))
    except Exception:  # noqa: BLE001
        anime = False
    try:
        period = bool(_v2().period_setting(unit))
    except Exception:  # noqa: BLE001
        period = False
    try:
        try:
            from tools import frame_aspect as _fa  # noqa: PLC0415
        except ImportError:
            import frame_aspect as _fa  # type: ignore  # noqa: PLC0415
        framing = _fa.framing_phrase(_fa.unit_aspect(unit))
    except Exception:  # noqa: BLE001
        framing = "vertical 9:16"
    orient = "vertical " if framing == "vertical 9:16" else "horizontal 16:9 "
    look = ("anime-style " + orient if anime else "live-action cinematic " + orient) + \
           ("period drama" if period else "drama") + \
           (" with natural matte skin and a muted palette" if not anime else " with clean line art and soft colour")
    if cartoon:  # an original American adult animated-sitcom 2D TV-cartoon look (render_style.US_TEXT)
        look = ("2D TV-cartoon " + orient + ("period sitcom" if period else "sitcom")
                + " with flat colours, thick clean outlines, exaggerated cartoon proportions and expressions and "
                  "natural varied skin tones; not Japanese anime, not photorealistic, not 3D")
    setting = scrub_machine_ids(_en(v2e.get("setting")) or _en(((specs[0].get("space") or {}).get("location_en")))) \
        or "the location"
    time_light = scrub_machine_ids(_en(english.get("space_weather_fact"))) or "Natural light"
    cp = ChunkPrompt(duration=int(unit.get("duration_seconds") or block.get("request_seconds") or
                                  request_seconds(sum(block.get("seconds") or [0]))),
                     look=look, setting=setting, time_light=time_light, language=language, anime=anime,
                     framing=framing, anime_kind="2D cartoon" if cartoon else "anime")
    cp.content = round(float(block.get("content_seconds") or 0.0), 1)
    if open_location(specs, english):
        cp.place_noun = "place"
    # FACE_CAP_V1 (Mac line L03 E02 VU-001, 2026-12-08: six people in one shot got six faces = 7 pictures): beyond
    # the 3-face cap the people without a face picture are the room's background, never named subjects
    background = [c for c in subjects_order if c not in face_picture and c not in order] \
        if len(subjects_order) > face_cap_with_creatures(len(creature_picture)) else []
    subjects_order = [c for c in subjects_order if c not in background]
    missing_faces = [c for c in subjects_order if c not in face_picture]
    if missing_faces:
        raise ValueError(f"{uid}:H3_SCENE_CHUNK_FACE_PICTURE_MISSING:{','.join(missing_faces)}")
    costume_props = costume_prop_names(specs)  # WARDROBE_NOT_LEDGER_PROP_V1
    costume_action = json.dumps(english.get("beats") or [], ensure_ascii=False)  # OPTIONAL_GARMENT_RESOLVED_V1
    for cid in subjects_order:
        row = wardrobe.get(cid) or wardrobe.get(labels[cid]) or {}
        cp.subjects.append({"cid": cid, "label": labels[cid], "picture": face_picture[cid],
                            "wardrobe": wardrobe_without_held(row.get("wardrobe") if isinstance(row, dict) else "",
                                                              costume_props, costume_action),
                            "original": _likeness_risk(labels[cid], zh_names.get(cid, ""))})
    cp.plates = plates
    for cid, index in creature_picture.items():  # CREATURE_PLATE_V1: the carded creature, drawn from its card
        cp.notes.append(f"{creature_label(creatures[cid]).capitalize()} is drawn from <Picture {index}>: one single "
                        "creature, the same body, size, colour and markings as its picture in every frame.")
    if prop_picture:  # HERO_PROP_PLATE_V1: the signature weapon / mask drawn from its card
        unit_props = _prop_names([s for s in unit.get("ordered_prompt_specs") or [] if isinstance(s, dict)])
        unit_states = block.get("prop_states") if isinstance(block.get("prop_states"), dict) else {}
        for pid, index in prop_picture.items():
            cp.notes.append(prop_picture_line(unit_props.get(pid) or "", index, str(unit_states.get(pid) or "")))
    for cid in order:
        cp.speaker(cid)
        row = voice_of.get(cid)
        if not row:
            raise ValueError(f"{uid}:H3_SCENE_CHUNK_VOICE_MISSING:{cid}")
        match = re.search(r"(\d+)$", str(row.get("audio_slot") or ""))
        cp.audios.append({"audio": int(match.group(1)) if match else len(cp.audios) + 1, "cid": cid,
                          "voice": voice_words(unit, cid), "sex": _speaker_sex(unit, cid)})
    prop_names = _prop_names(specs)
    beats_en = english.get("beats") or []
    lines: list[dict[str, Any]] = []
    first_state = ((specs[0].get("continuity") or {}).get("state") or {})
    # the real tail's small differences from the plan (S6 tail check): set and prop facts only -- who is where is what
    # the frame itself shows, and a checker naming people mixes them up (lab C tail: the old man read as Chenqi)
    adapt = [_en(x) for x in block.get("start_frame_notes_en") or [] if _en(x)
             and not any(re.search(rf"\b{re.escape(label)}\b", _en(x), re.I) for label in labels.values())]
    # START_NOTE_PLANNED_PROP_STATE_V1 (El hombre de España E01 VU-005: the tail check measured "the note has multiple
    # lines of handwriting written on it" on a take that had drawn the note too early, and the next chunk was told it
    # as fact -- before she wrote): a measured fact about a prop whose planned state has not changed yet is dropped;
    # the prop is said to be unchanged instead
    unchanged = {pid: _noun_only(prop_names.get(pid) or "") for row in ((specs[0].get("continuity") or {})
                                                                         .get("props") or [])
                 if isinstance(row, dict) and row.get("state_phase") in ("before", "changing")
                 for pid in [str(row.get("prop_id") or "")] if pid and prop_names.get(pid)}
    if unchanged and adapt:
        heads = {pid: noun.split()[-1].lower() for pid, noun in unchanged.items() if noun.split()}
        hit = {pid for pid, head in heads.items() for x in adapt if re.search(rf"\b{re.escape(head)}s?\b", x, re.I)}
        adapt = [x for x in adapt if not any(re.search(rf"\b{re.escape(heads[pid])}s?\b", x, re.I) for pid in hit)]
        adapt += [f"the {unchanged[pid]} has not changed yet: it is exactly as the Props sentence describes" for pid in hit]
    if adapt:  # the real last frame of the previous chunk: its own people, plus the set / prop facts measured on it
        cp.start_note = "the last frame of the previous part of this scene, exactly as it is; " + "; ".join(adapt)
    else:
        # the chunk's own people where they are; props are described once in the Props sentence, doors in the holds
        cp.start_note = "; ".join(x for x in (_en(t) for t in first_state.get("start_en") or [])
                                  if x and _person_fact(x, [labels[c] for c in subjects_order])) \
            or "the opening state of [Shot 1]"
    # ACTION_COVERAGE_V1 identity (Mac line L03 E02 VU-006): a chunk of a fight scene that opens on the previous
    # unit's real tail showing OTHER people was told "<Picture 1> ... Gunnar is standing at the head of the table"
    # while the frame showed Raul -- H3 kept the man in the frame and called him Gunnar.  The note now says who the
    # frame really shows and that they keep their own faces.
    tail_people = [c for c in block.get("tail_people") or [] if c]
    strangers = [c for c in tail_people if c not in subjects_order]
    if block.get("opens_on_previous_tail") and strangers:
        names = _labels(unit, plan, strangers)
        shown = _names([names.get(c, c) for c in strangers][:3])
        cp.start_note = (f"the previous moment's last frame, which shows {shown}, who keep their own faces and turn "
                         "into nobody else; the shot moves from them to the people named for [Shot 1], who come from "
                         "their own face pictures -- " + cp.start_note)
    # global holds: doors, postures, single props
    last_state = ((specs[-1].get("continuity") or {}).get("state") or {})
    start_set = (first_state.get("start") or {}).get("set") or {}
    end_set = (last_state.get("end") or {}).get("set") or {}
    for key, value in start_set.items():
        door = "door"
        for spec in specs:
            door = _en(((spec.get("continuity") or {}).get("set_en") or {}).get(key)) or door
        if door == "door":
            # set_en is on the scene's first shot only; an English description names itself (E02 of "Everyday finds":
            # "the door stays open; the door stays closed; the door stays closed")
            door = _en(((first_state.get("start") or {}).get("set_desc") or {}).get(key)) or door
        # set_en is sometimes a position phrase ("At the wooden door."): the object only
        door = re.sub(r"^(?:at|by|beside|near)\s+", "", door.strip().rstrip("."), flags=re.I)
        door = re.sub(r"^(?:a|an|the)\s+", "", door, flags=re.I) or "door"
        try:  # SET_STATE_FROM_ACTION_V1: the noun never narrates a state of its own ("gate, being pushed open")
            door = _runtime_module("continuity_plan").set_noun_en(door) or door
        except Exception:  # noqa: BLE001
            pass
        if end_set.get(key, value) == value:
            cp.holds.append(f"the {door} stays {value}")
        else:
            opened = next((i for i, s in enumerate(specs, 1) if ((((s.get("continuity") or {}).get("state") or {})
                                                                   .get("end") or {}).get("set") or {}).get(key)
                           != value), len(specs))
            opened -= sum(1 for h in held[:opened] if h)  # its [Shot N], not its row
            cp.holds.append(f"the {door} is {value} until Shot {opened}, then {end_set.get(key)} to the end")
    cp.holds.extend(posture_holds(specs, subjects_order, first_move, labels))
    # the chunk's props, described once with where they are (CONTINUITY_V1 ledger), and the general object rule
    def _label_of(cid: str) -> str:
        if cid in labels:
            return labels[cid]
        try:
            return _labels(unit, plan, [cid]).get(cid, "")
        except Exception:  # noqa: BLE001
            return ""
    cp.props, prop_starts = chunk_props(specs, _label_of, on_screen=subjects_order, zh_names=zh_names,
                                        movers=first_move)
    # PROP_HANDOVER_V1: who holds what in which hand at the first frame, whose hands are empty; a worn prop (the
    # mask on her face) stays worn unless a shot of this chunk moves it
    hands = hands_sentence(prop_starts, subjects_order, _label_of, prop_names)
    if hands and cp.props:
        cp.props = cp.props.rstrip(".") + ". " + hands
    for pid, st in prop_starts.items():
        m = WORN_PLACE.match(str(st.get("place") or ""))
        holder = _place_holder(str(st.get("place") or ""), zh_names) if m else ""
        moved_later = any(str(((((sp.get("continuity") or {}).get("state") or {}).get("end") or {}).get("props") or {})
                              .get(pid, {}).get("place") or "") != str(st.get("place") or "") for sp in specs)
        if m and holder and not moved_later and prop_names.get(pid) and _label_of(holder):
            cp.holds.append(f"the {prop_names[pid]} stays on {_label_of(holder)}'s {WORN_PART_EN[m.group('part')]}")
    if prop_names:
        cp.holds.append("each prop is one single object" + ("" if cp.props else " (" + ", ".join(
            f"one {n}" for n in prop_names.values()) + ")"))
    if background:
        cp.holds.append(background_sentence(_labels(unit, plan, background).values()))
    cp.holds.append(OPEN_NO_NEW_OBJECTS if cp.place_noun == "place" else NO_NEW_OBJECTS)
    if vehicle_interior(specs, english):  # VEHICLE_WINDOW_HOLD_V1
        cp.holds.append(VEHICLE_WINDOW_HOLD)
    # CARRIED_BODY_MARKS_V1 (Red Chief E01 64.5 s: the eye a brick hit was clean in the next shot): an injury dealt
    # earlier stays on that person in every shot of this chunk
    for mark in dict.fromkeys(_en(m) for m in ((specs[0].get("continuity") or {}).get("marks_en") or []) if _en(m)):
        cp.holds.append(mark.rstrip(".") + " (from earlier; it stays)")
    cp.notes.extend(_redo_sentences(unit))
    # shots
    previous_where: dict[str, str] = {}
    sound = [_en(x) for x in ((english.get("sounds") or {}).get("ambience") or []) if _en(x)]
    cp.sound = "; ".join(dict.fromkeys(sound))
    genders = chunk_speaker_genders(unit, [sid_of(sp) for sp in specs if str(sp.get("dialogue") or "").strip()])
    locks: list[str] = []
    kinds_said: set[str] = set()
    kind_rows: list[str] = []
    eyelines: list[str] = []
    intensity_level = _content_intensity(unit)
    redo = unit.get("h3_redo_revision") if isinstance(unit.get("h3_redo_revision"), dict) else {}
    soften = bool(unit.get("action_soften") or redo.get("action_soften"))
    for i, spec in enumerate(specs):
        cont = spec.get("continuity") or {}
        state = cont.get("state") or {}
        start = state.get("start") or {}
        cam = spec.get("camera_plan") or {}
        action = spec.get("action") or {}
        perf = action.get("performance") or {}
        key = cont.get("key_moment") or {}
        angle = angles[i] if i < len(angles) else "MASTER"
        plate = cp.plate_picture(angle) if plates else None
        if angle == "CLOSE" and not any(p["angle"] == "CLOSE" for p in plates):
            plate = None  # a point-of-view insert of a thing: no wall in frame
        in_shot = [c for c in subjects_order if any(str(r.get("character_id")) == c and
                                                    r.get("face_visibility") != "OFFSCREEN_VOICE_ONLY"
                                                    and not is_room_presence(r) for r in spec.get("cast") or [])]
        room_people = [c for c in subjects_order if c not in in_shot and any(
            str(r.get("character_id")) == c and is_room_presence(r) for r in spec.get("cast") or [])]
        scale = _SCALE.get(str(cam.get("shot_scale") or "").upper(), "medium shot")
        body: list[str] = []
        pov = key.get("role") == "POV_INSERT"
        two_shot = False
        if pov:
            seen = _en(key.get("seen_en")) or _en(cam.get("start_framing_en")) or "the thing seen"
            framing = f"close point-of-view insert of {seen.rstrip('.')}"
            seer = str(key.get("seer") or "")
            if seer in labels and reflects_a_face(seen):
                body.append(f"Inside it is the face of <Subject {cp.subject_no(seer)}>, reflected; no other "
                            "person's face appears in it")
            body.append(f"Nobody speaks; only the {cp.place_noun} is heard")
            in_shot = []
        else:
            who = " and ".join(labels[c] for c in in_shot) or f"the {cp.place_noun}"
            vis = {str(r.get("character_id")): str(r.get("face_visibility") or "") for r in spec.get("cast") or []}
            backs = [c for c in in_shot if vis.get(c) in ("BACK_AND_SHOULDERS_ONLY", "OVER_SHOULDER", "BACK",
                                                          "OTS_LISTENER")]
            faces = [c for c in in_shot if c not in backs]
            # 焚骨宴 E09 S01-05 (2026-12-10): when every person in the frame is seen from behind (an OTS listener to an
            # offscreen voice), the fallback made the same person both the subject and "<X>'s back and shoulder in the
            # near foreground" -- a self over-the-shoulder.  They are the subject, seen from behind; no foreground back.
            from_behind = not faces and bool(in_shot)
            if from_behind:
                faces, backs = list(in_shot), []
            who = " and ".join(labels[c] for c in faces)
            # 0899 E25: never invent a table -- three or more faces are named, their places come from where_en
            framing = f"{scale} of {who}" if len(faces) <= 2 else \
                f"{scale} of {', '.join(labels[c] for c in faces[:-1])} and {labels[faces[-1]]}"
            if backs:
                framing += ", " + " and ".join(labels[c] for c in backs) + "'s back and shoulder soft in the near " \
                    "foreground"
            if from_behind:
                framing += ", seen from behind: back and shoulders toward the camera"
            speaker_cid = sid_of(spec)
            profile = [c for c in faces if vis.get(c) == TWO_SHOT_LISTENER and c != speaker_cid]
            two_shot = bool(profile) and speaker_cid in faces and len(faces) == 2 and bool(spoken_text(
                str(spec.get("dialogue") or "")).strip())
            if two_shot:
                # director coverage mix (owner 2026-12-04, lab 对话镜头多样化 clip b): a vertical speaking two-shot;
                # only the speaker's mouth moved when the listener was in profile with the lips named closed
                framing = (f"{re.sub(r' shot$', '', scale)} two-shot of {labels[speaker_cid]} and {labels[profile[0]]}, stacked in depth: "
                           f"{labels[speaker_cid]} in the middle ground, three-quarter toward the camera, face and "
                           f"mouth clearly visible; {labels[profile[0]]} nearer the camera, seen in profile, facing "
                           f"{labels[speaker_cid]}")
            if angle == "SIDE":
                framing += OPEN_SIDE_FRAMING if open_location(specs, english) else ROOM_SIDE_FRAMING
            for cid in in_shot:
                row = (start.get("people") or {}).get(cid) or {}
                where = _en(((cont.get("people") or {}).get(cid) or {}).get("where_en"))
                if cid in first_move and i >= first_move[cid]:
                    where = ""  # moving in this shot or already moved: the action says where, not the scene card
                if where and previous_where.get(cid) != where:
                    body.append(f"{labels[cid]} is {where.rstrip('.')}")
                    previous_where[cid] = where
                body.append(gaze_sentence(labels[cid], _target(row.get("gaze"), labels, prop_names)))
            for cid in room_people:  # in the room, not in this shot's action: stays where he is, silent
                where = next((_en(r.get("where_en")) for r in spec.get("cast") or []
                              if str(r.get("character_id")) == cid and _en(r.get("where_en"))), "")
                look = next((labels.get(str(x.get("character_id"))) for x in spec.get("cast") or []
                             if str(x.get("character_id")) == sid_of(spec) and sid_of(spec) in labels), "")
                body.append(f"{labels[cid]} is still in the {cp.place_noun}" + (f", {where.rstrip('.')}" if where else "")
                            + ", silent and keeping still"
                            + (f"; {gaze_sentence(labels[cid], look)}" if look else f"; {labels[cid]} never looks at "
                               "the lens"))
            lead = _en(action.get("lead_in_reaction_en"))
            if lead:
                body.append(_no_inner(lead))
            beat = beats_en[i] if i < len(beats_en) and isinstance(beats_en[i], dict) else {}
            after_line_rows: list[str] = []
            act = _en(perf.get("business_en")) or _en(action.get("action_en")) or _en(beat.get("primary_action"))
            filler_zh = bool(_ZH_FILLER.search(str(action.get("primary_action") or "")))
            if not act or _FILLER.search(act) or (filler_zh and _speaks_only(act)):
                # the compiler's "X says the line to Y" (or S2's paraphrase "X speaks to Y."): the writer's visible
                # business -- 焚骨宴 E02 VU-006 lost 「从人缝里穿过去…人在榻前三步站定」 to "Ashi speaks to Matron Liu."
                authored = perf.get("authored_en") if isinstance(perf.get("authored_en"), dict) else {}
                business = "; ".join(_en(authored.get(k)).rstrip(".") for k in ("visible", "end")
                                     if _en(authored.get(k)))
                if business:
                    act = f"{labels.get(sid_of(spec), '')}: {business}" if sid_of(spec) in labels else business
                elif act and _FILLER.search(act):
                    rsd = spec.get("role_semantic_disambiguation") or {}
                    act = filler_with_labels(act, labels.get(sid_of(spec), ""),
                                             labels.get(str(rsd.get("dialogue_listener_id") or ""), ""))
            planned = bool(act) and not filler_zh and not _FILLER.search(act) and bool(
                str(action.get("primary_action") or "").strip())
            if act and planned:
                # the shot's planned action is its main visible event: stated first, right after the framing, and
                # before the line (焚骨宴 E01 VU-012 / E02 VU-006 / VU-010: the beat sat after positions, gazes and
                # inside the line's window, and H3 played the line and skipped the beat)
                head = "Before anyone speaks, " if str(spec.get("dialogue") or "").strip() else ""
                if head and action.get("after_line") is True:
                    # ACTION_AFTER_LINE_V1 (焚骨宴 E12 VU-005): the writer put the action after the line -- played
                    # before it, the basket went onto the cart and was then "lifted off the ground" during the line
                    head = "After the line, "
                text = _no_inner(act)
                if head and re.match(r"^(?:The|A|An|She|He|They|Her|His|Their|It|Everyone|Nobody)\b", text):
                    text = text[:1].lower() + text[1:]
                if head == "After the line, ":
                    after_line_rows.append(head + text)
                else:
                    body.insert(0, head + text)
                    if lead and _no_inner(lead) in body:
                        # LEAD_IN_FIRST_V1 (焚骨宴 E12 VU-006): the lead-in reaction (her hand slides off his shoulder,
                        # she lunges and picks up the paper) happens BEFORE the shot's own action (climbs onto the
                        # cart); placed after it, she climbed first and then replayed the lunge
                        body.remove(_no_inner(lead))
                        body.insert(0, _no_inner(lead))
                if not str(spec.get("dialogue") or "").strip() and _fight_beat(action):
                    body.insert(1, FIGHT_MOTION_SENTENCE)
            elif act:
                body.append(_no_inner(act))
            body.extend(authored_business_rows(perf, act, labels.get(sid_of(spec), "")
                                               if sid_of(spec) in labels and sid_of(spec) in in_shot else ""))
            texture = perf.get("vocal_texture") if isinstance(perf.get("vocal_texture"), dict) else {}
            if _en(texture.get("action_en")) and sid_of(spec) in labels and sid_of(spec) in in_shot:
                # the vocal texture's visible action (哭腔 -> tears, chin trembling; lab 2026-12-04): H3 voices what
                # it sees the face and body do
                body.append(f"{labels[sid_of(spec)]}: {_en(texture['action_en']).rstrip('.')}")
            dialogue = str(spec.get("dialogue") or "").strip()
            sid = str((spec.get("role_semantic_disambiguation") or {}).get("dialogue_speaker_id") or "")
            if dialogue and sid in cp.speaker_ids:
                words = spoken_text(dialogue)
                delivery = delivery_sentence(perf)
                vp = _persona_module()
                if vp is not None:  # the character's attitude leads the line (owner 2026-12-04, 焚骨宴 E01)
                    delivery = vp.with_attitude(delivery, _entity(unit, sid))
                audio = next(a["audio"] for a in cp.audios if a["cid"] == sid)
                if delivery:  # its own sentence (was "speaking His voice drops ..." -- broken English H3 skipped)
                    body.append(delivery)
                if two_shot:
                    body.append(f"Only {labels[sid]} speaks")
                lock = cross_gender_lock_sentence(labels[sid], sid, audio, genders)
                shot_now = shot_ids[i] if i < len(shot_ids) else ""
                if shot_now in wrong_voice:  # WRONG_VOICE_REDO_V1: this line came out in another speaker's voice
                    heard = wrong_voice[shot_now]
                    lock = wrong_voice_lock_sentence(labels[sid], audio, voice_words(unit, sid),
                                                     labels.get(heard, "") if heard != sid else "")
                if lock:
                    body.append(lock)
                    locks.append(lock)
                eyeline = ""
                if sid in in_shot:  # SPEECH_EYELINE_V1: an on-screen speaker talks to someone, never to the lens
                    gaze = _target(((start.get("people") or {}).get(sid) or {}).get("gaze"), labels, prop_names)
                    rsd = spec.get("role_semantic_disambiguation") or {}
                    listener = labels.get(str(rsd.get("dialogue_listener_id") or ""), "")
                    eyeline = speech_eyeline("LENS" if gaze == "LENS" else
                                             (gaze if gaze in labels.values() and gaze != labels[sid] else listener))
                    if eyeline:
                        eyelines.append(eyeline)
                body.append(f"<Subject {cp.subject_no(sid)}> ({cp.speaker_ids[sid]}), "
                            + (f"{eyeline}, " if eyeline else "")
                            + f"in the voice referenced from <Audio {audio}>, says, <d>[{tag}] {words}</d>")
                if two_shot:
                    body.append(two_shot_listener_sentence(labels[profile[0]]))
                elif (spec.get("director") or {}).get("take") or (i < len(held) and held[i]) or (i + 1 < len(held) and held[i + 1]):
                    quiet = [labels[c] for c in faces if c != sid]
                    if sid in faces and quiet:  # STEADY_TAKE_V1: both mouths are in the picture, one at a time moves
                        body.append(f"Only {labels[sid]} speaks now; {' and '.join(quiet)} listen{'s' if len(quiet) == 1 else ''} "
                                    "with closed lips")
                lines.append({"shot_id": shot_ids[i] if i < len(shot_ids) else "", "speaker_id": sid,
                              "text": words})
            listen_zh = action.get("listener_reaction")
            listen_zh = " ".join(str(v) for v in listen_zh.values()) if isinstance(listen_zh, dict) else str(
                listen_zh or "")
            authored_zh = perf.get("authored") if isinstance(perf.get("authored"), dict) else {}
            listen_zh = (listen_zh + " " + str(authored_zh.get("listener") or "")).strip()
            for listen in ([] if _names_absent(listen_zh, zh_names, in_shot + room_people) else
                           _listener_reactions(action.get("listener_reaction_en"), in_shot, labels)):
                body.append(_no_inner(listen))
            body.extend(after_line_rows)
            # a prop that has moved since the chunk's first frame (the chunk-level Props sentence says where it began)
            moved = []
            for pid, now in ((start.get("props") or {}) if isinstance(start.get("props"), dict) else {}).items():
                first = prop_starts.get(str(pid))
                now = {k: str(v) for k, v in (now or {}).items() if v}
                if first is None or not now or {k: v for k, v in first.items() if k in ("holder", "hand", "place")} \
                        == {k: v for k, v in now.items() if k in ("holder", "hand", "place")}:
                    continue
                name = prop_names.get(str(pid)) or "prop"
                holder = _label_of(now.get("holder", "")) if now.get("holder") else ""
                if holder:
                    moved.append(f"the {name} is now in {holder}'s "
                                 f"{PROP_HAND_EN.get(now.get('hand', ''), 'hand')}")
            if moved:
                # PROP_STATE_AT_CUT_V1 (焚骨宴 E12 VU-003/008): where a prop is when this shot BEGINS goes first --
                # after the action it read as the prop jumping back ("the tally is now in Chen Qi's hand" after she
                # had laid it on her knee)
                body.insert(0, ("" if i < len(held) and held[i] else "At the cut, ") + "; ".join(moved))
            for sentence in state.get("handovers_en") or []:  # PROP_HANDOVER_V1: the hand-over is an action
                body.append(_en(sentence).rstrip("."))
            changes = [re.sub(r"\s+by the end$", "", _en(t).rstrip(".")) for t in state.get("end_changes_en") or []
                       if _en(t)]
            if changes:
                more = i + 1 < len(held) and held[i + 1]  # STEADY_TAKE_V1: the shot is not over yet
                body.append(("By then " if more else "By the end of the shot ") + "; ".join(c.rstrip(".") for c in changes))
            # ACTION_KINDS_V1 (Mac line L03 E01, owner 2026-12-08): the beat's kind of motion (gun, thrown weapon,
            # blade, hand-to-hand, energy, fall) and its injury per the series content_intensity; each kind once
            # per chunk; dropped first when the prompt runs over the rune budget
            for sentence in _action_kind_rows(spec, action, perf, act, listen_zh, changes, kinds_said,
                                              intensity_level, soften):
                body.append(sentence)
                kind_rows.append(sentence)
            result = spec.get("scene_result") if isinstance(spec.get("scene_result"), dict) else {}
            result_en = _en(result.get("en"))
            if result_en and _CJK.search(result_en) is None and _action_kinds() is not None and \
                    _action_kinds().is_aftermath(f"{result.get('zh') or ''} {result_en}"):
                # the scene card's result_shot is the action's aftermath: the scene's last shot ends on it
                body.append(f"The shot ends on this image: {_lower_first_en(result_en.rstrip('.'))}")
        push = str(cam.get("motion_direction") or "").upper() == "PUSH_IN" or str(
            cam.get("motion_family") or "").upper() in ("PUSH_IN", "SLOW_PUSH")
        sides = "" if pov else _take.side_words(spec, in_shot, labels)
        if sides:
            framing += f", {sides}"
        goes_on = bool(i < len(held) and held[i])
        if goes_on and cp.shots:  # STEADY_TAKE_V1: one picture, several beats
            said = [*cp.shots[-1]["body"], *(b for beat in cp.shots[-1].get("beats") or [] for b in beat["body"])]
            cp.shots[-1].setdefault("beats", []).append({"start": float(starts[i]), "push": push,
                                                         "body": [b for b in body if b and b not in said]})
            cp.shots[-1]["people"] = list(dict.fromkeys(cp.shots[-1]["people"] + in_shot + room_people))
            continue
        cp.shots.append({"start": float(starts[i]), "framing": framing, "plate": plate,
                         "people": in_shot + room_people,
                         "push": push and not pov, "pov": pov, "tail_start": i == 0 and bool(block.get("opens_on_previous_tail")),
                         "time_cut": (block.get("time_cuts") or {}).get(shot_ids[i] if i < len(shot_ids) else "")
                         if shot_ids and i and shot_ids[i] in (block.get("time_cuts") or {}) else None,
                         "body": [b for b in body if b]})
    text = fit_chunk_text(cp.render(), eyelines, kind_rows, locks)
    receipt = coverage(text, lines, len(cp.shots), len(cp.audios))
    if receipt["status"] != "PASS":
        raise ValueError(f"{uid}:" + ";".join(receipt["failures"]))
    return text, {"scene_chunk_coverage": receipt, "pictures": len(refs), "speakers": dict(cp.speaker_ids),
                  "plates": [p["angle"] for p in plates]}


# =========================================================================== MOVEMENT_EXCHANGE_V1 renderer
#: the one physical consequence of each kind (the A/B B prompts: sparks off the contact, a step back, wood chips)
CONSEQUENCE_EN = {
    "blade": "the blade lands hard on its contact point and the impact jolts through both bodies",
    "hand": "the blow lands and the receiver's head and body recoil from it",
    "thrown": "the thrown object flies a visible path and strikes its target",
    "firearm": "the muzzle flashes, the recoil kicks the arm, and the person hit jerks back",
    "firearm_aim": "the muzzle snaps onto its target and holds steady",
    "energy": ("the strike gathers light at its origin, crosses the gap as one visible stream and throws its target "
               "back in a burst of dust and debris where it lands"),
    # SPELL_BLADE_KINDS_V1 (2026-12-09): each spell kind has its own path and its own target result
    "shockwave": ("a ring of wind, dust and light spreads out from its origin and lifts everyone it reaches off their "
                  "feet, throwing them away from it"),
    # SPELL_TEMPLATE_FOLLOWS_TEXT_V1 (Mac line L01 E02, 2026-12-09): a formation is written in stages (lines spread,
    # the figure closes, pillars rise); the generic "closes ... clamps the target in place" ran the later stages early
    "array": "the glowing lines spread across the ground exactly as far as the move takes them, no further",
    "barrier": "the blow hits the glowing barrier, the light ripples and flares at the contact and holds",
    "beast": ("the creature's whole mass swings through a wide arc and whatever it strikes is thrown clear by the "
              "weight of it"),
    "transform": ("light outlines the body and the body visibly changes shape in stages into its new form, in the same "
                  "place, without a cut"),
    "fall": "the body is driven with the force, staggers and drops",
}
#: a gun that is FIRED in the exchange (not only drawn, aimed or thrown): only then the muzzle-flash consequence
#: (Mac line L03 E02 VU-001: a gun flung to Gunnar and his aim down the table got "the muzzle flashes ... the person
#: hit jerks back" -- a shot nobody fires)
FIRING = re.compile(r"开枪|开火|扣[下动]?扳机|扣下去|扳机扣|枪响|枪声|射击|中弹|连开|开了?[一两三几]枪|子弹|"
                    r"\b(?:fires?|firing|fired|shoots?|shooting|shot|opens? fire|gunfire|gunshots?|pulls? the trigger|"
                    r"squeezes? the trigger|trigger|bullets?)\b", re.I)
def kind_consequence(kind: str, text: str) -> str:
    """The exchange's one physical consequence for its first impact kind; a firearm that is only drawn, aimed or
    thrown (no firing word in ``text``) holds its aim instead of flashing."""
    if kind == "firearm" and not FIRING.search(str(text or "")):
        return CONSEQUENCE_EN["firearm_aim"]
    return CONSEQUENCE_EN.get(kind, "")


#: visible debris the writer named -> its English consequence
DEBRIS_EN = ((re.compile(r"火星|火花|\bsparks?\b", re.I), "sparks burst off the contact"),
             (re.compile(r"木屑|碎木|\bsplinters?\b|wood chips", re.I), "wood chips burst out"),
             (re.compile(r"碎石|石屑|尘土|灰尘|\bdust\b", re.I), "dust and grit kick up"))
EXCHANGE_SOUND = ("Sound: impact sound effects synced to each contact, footsteps and hard breathing; no music, no speech. "
                  "Real-time speed, no slow motion.")
#: SPELL_BLADE_KINDS_V1: the sound clause follows the exchange's kinds (a roar, a wind, an energy hum, a steel ring),
#: the "no music, no speech, real time" tail unchanged
EXCHANGE_SOUND_BY_KIND = (
    ("beast", "the creature's roar and the heavy thud of its body"),
    ("shockwave", "a deep rushing boom and roaring wind"),
    ("array", "a rising crystalline hum as the formation lights and a low thrum when it locks"),
    ("barrier", "a sharp ringing crack where the blow meets the barrier"),
    ("energy", "a charging energy hum and a crackling burst on impact"),
    ("transform", "a low resonant hum while the body changes"),
    ("blade", "the ring and scrape of steel on each contact"),
)


def exchange_sound(kinds: Iterable[str] = ()) -> str:
    """The exchange's sound clause: :data:`EXCHANGE_SOUND`, with the first two kind-specific sounds in front of the
    footsteps (a firearm / hand-to-hand exchange keeps the plain clause)."""
    kinds = set(kinds or ())
    extra = [words for kind, words in EXCHANGE_SOUND_BY_KIND if kind in kinds][:2]
    if not extra:
        return EXCHANGE_SOUND
    return ("Sound: " + ", ".join(extra) + ", impact sound effects synced to each contact, footsteps and hard "
            "breathing; no music, no speech. Real-time speed, no slow motion.")
#: portable things that must not ride along in the setting line (a "fallen torch" there made H3 open on torches)
_MOVABLE_EN = re.compile(r"\b(?:torch(?:es)?|candles?|bottles?|cups?|bowls?|baskets?|boxes|box|bags?|swords?|blades?|"
                         r"knives|knife|spears?|bows?|arrows?|fans?|masks?|books?|scrolls?|weapons?|fallen|dropped|"
                         r"scattered|stamped out|lying)\b", re.I)
#: a registry id or a "｜" layout tag never reaches the provider (Mac line L02 E03: "Setting: Yiguan west wall, in the
#: foreground is LOC-YIGUAN-WEST-WALL｜center" -- the S6 final-prompt contract refused it as a machine-contract dump)
_MACHINE_ID_EN = re.compile(r"\b(?:LOC|CHAR|PROP|SET|SUBSPACE|SUB|ZONE|PF|GSM|GLOBAL-SPACE|E\d{2,3})-[A-Z0-9-]+|｜")


def scrub_machine_ids(text: str) -> str:
    """``text`` without the clauses that carry a registry id (LOC- / ZONE- / SUBSPACE- ... or a "｜" tag): the
    provider boundary refuses them (Mac line L02 E03 VU-011: "in the foreground is the fixed reference object at
    LOC-YIGUAN-WEST-WALL, inside ZONE-..." and "Within the same SUBSPACE-E03-S01-15" in the room subject)."""
    text = str(text or "")
    if not _MACHINE_ID_EN.search(text):
        return text
    out: list[str] = []
    for sentence in re.split(r"(?<=[.!?])\s+", text):
        pieces = re.split(r"(\s*[;,]\s*)", sentence)
        kept = [p for i, p in enumerate(pieces) if i % 2 == 0 and p.strip() and not _MACHINE_ID_EN.search(p)]
        if kept:
            joined = "; ".join(k.strip().rstrip(".") for k in kept)
            out.append(joined + ("." if sentence.rstrip().endswith(".") else ""))
    return " ".join(out).strip()
_THEN = re.compile(r",?\s+(?:and\s+)?then\s+|\s*;\s*then\s+", re.I)


def _no_then(text: str) -> str:
    """One exchange, no chained ``then`` actions: the sequence word goes, the clauses stay one motion."""
    return re.sub(r"\s+", " ", _THEN.sub("; ", text)).strip()


_COMPASS_EN = re.compile(r"(?i)\b(?:north|south|east|west)(?:ern|ward|wards|-?side)?\b")
#: with a compass word, a clause about where things lie relative to the view (not a place's name like "west wall")
_DEPTH_EN = re.compile(r"(?i)\b(?:reced\w*|background|foreground|depth|distance|behind|beyond|far|approach|toward|"
                       r"facing|looks?|view)\b")


def _setting_line(setting: str) -> str:
    """The location in one line: the first sentence of the setting, its clauses that name a movable thing dropped."""
    first = re.split(r"(?<=[.!?])\s+", _en(setting).strip())[0].rstrip(".") if _en(setting) else ""
    head, sep, rest = first.partition(":")
    pieces = [p for p in re.split(r",\s*|;\s*|\s+with\s+", rest if sep else first) if p.strip()]
    # SETTING_NO_COMPASS_V1 (Mac line L01 E02 VU-004, 2026-12-09): "the southern approach receding into the
    # background" is the map's axis, not this shot's view -- the keyframe faced north, so the setting line put the
    # southern road behind the fight against the camera.  A compass-direction clause never enters the setting line;
    # where things stand on screen comes from Picture 1 / the room picture.
    kept = [p.strip() for p in pieces if not _MOVABLE_EN.search(p) and not _MACHINE_ID_EN.search(p)
            and not (_COMPASS_EN.search(p) and _DEPTH_EN.search(p))]
    body = ", ".join(kept)
    return (f"{head.strip()}: {body}" if sep and body else head.strip() if sep else body) or "the location"


def _light_line(fact: str) -> str:
    """'The same X throughout these five shots; clear night, in ... gray.' -> 'clear night, in ... gray'."""
    text = _en(fact).rstrip(".")
    if ";" in text:
        text = text.split(";", 1)[1].strip()
    if re.search(r"\bthroughout\b|\bthese \w+ shots\b", text, re.I):
        return ""
    return "" if _MOVABLE_EN.search(text) else text


def _wardrobe_short(text: str, worn_names: Iterable[str], limit: int = 90) -> str:
    """Costume words without held things, without the worn prop (its own clause says how it is worn), <= limit."""
    words = wardrobe_without_held(text)
    clauses = [c.strip() for c in re.split(r"\s*[,;]\s*|\s+and\s+(?=a |an |the )", words) if c.strip()]
    keys = [w.split()[-1].lower() for w in worn_names if w.split()]
    clauses = [c for c in clauses if not any(k and k in c.lower() for k in keys)]
    out = ""
    for clause in clauses:
        nxt = f"{out}, {clause}" if out else clause
        if len(nxt) > limit:
            break
        out = nxt
    if not out and clauses:  # the first clause alone is too long: its leading words
        out = clauses[0][:limit].rsplit(" ", 1)[0] if len(clauses[0]) > limit else clauses[0]
        if len(clauses[0]) > limit:
            # a cut prepositional tail ("black night-travel clothing with tied", Mac line L02 E03) goes whole
            head = re.split(r"\s+(?:with|and|of|in|on|at|to)\s+", out)[0]
            out = head if len(head.split()) >= 2 else out
        out = re.sub(r"\s+(?:with|and|of|in|on|to|the|a|an)$", "", out)
    return re.sub(r"^(?:a|an)\s+", "", out.rstrip("."), flags=re.I)


def _stateless(name: str) -> str:
    return re.sub(r"^(?:closed|open|opened|folded|unfolded)\s+", "", name.strip(), flags=re.I)


def exchange_worn_masks(specs: list[dict[str, Any]], zh_names: dict[str, str]) -> dict[str, str]:
    """{character_id: prop_id} of a prop worn over the FACE at the exchange's first frame (the mask)."""
    first = (((specs[0].get("continuity") or {}).get("state") or {}).get("start") or {}) if specs else {}
    out: dict[str, str] = {}
    for pid, st in ((first.get("props") or {}) if isinstance(first.get("props"), dict) else {}).items():
        place = str((st or {}).get("place") or "")
        m = WORN_PLACE.match(place)
        if m and WORN_PART_EN.get(m.group("part")) == "face":
            holder = _place_holder(place, zh_names)
            if holder:
                out[holder] = str(pid)
    return out


def worn_mask_comes_off(specs: list[dict[str, Any]], pid: str) -> bool:
    """MASK_COMES_OFF_V1: the face-worn prop leaves the face inside the unit -- a later shot's start or any shot's end
    state puts it anywhere but on a face (cut loose, knocked to the ground, taken in a hand).  Its line then never says
    "worn ... the whole time" against the written beat (Mac line L02 E06 VU-005: the mask ties cut, the mask hits the
    bluestone)."""
    for spec in specs:
        state = (spec.get("continuity") or {}).get("state") or {}
        for side in ("start", "end"):
            props = (state.get(side) or {}).get("props") if isinstance(state.get(side), dict) else None
            st = props.get(pid) if isinstance(props, dict) else None
            if not isinstance(st, dict):
                continue
            if st.get("holder"):
                return True
            place = str(st.get("place") or "")
            m = WORN_PLACE.match(place)
            if place and not (m and WORN_PART_EN.get(m.group("part")) == "face"):
                return True
    return False


def _worn_name_from_start(first: dict[str, Any], label: str) -> str:
    """'the silver-black fanged ghost mask exposing only both eyes is On Su Changjin's face' -> the mask's name."""
    for line in first.get("start_en") or []:
        m = re.match(rf"^(?:the\s+)?(.+?)\s+is\s+on\s+{re.escape(label)}'s\s+face", _en(line), re.I)
        if m:
            return m.group(1).strip()
    return ""


def location_reference_is_empty(ref: dict[str, Any] | str) -> bool:
    """A location reference that shows the room without people: an angle plate or the S5 people-free location still
    (…_LOCATION_STILL.png).  A same-scene keyframe reused as the location reference (scene_location_lock
    SCENE_KEYFRAME) shows people -- calling it "the empty set" contradicted the picture (Mac line L03 E02 VU-001)."""
    row = ref if isinstance(ref, dict) else {"path": str(ref)}
    if str(row.get("role") or "") == PLATE_ROLE:
        return True
    path = Path(str(row.get("path") or ""))
    name = path.name.upper()
    return ("LOCATION_STILL" in name or "EMPTY" in name or "PLATE" in name
            or "scene_location_still" in str(path.parent).lower())


def _names(labels: list[str]) -> str:
    labels = [x for x in labels if x]
    return ", ".join(labels[:-1]) + f" and {labels[-1]}" if len(labels) > 1 else (labels[0] if labels else "")


GUN_WORDS = re.compile(r"gun|pistol|rifle|revolver|firearm|枪", re.I)
BLADE_WORDS = re.compile(r"sword|blade|knife|dagger|saber|sabre|axe|spear|glaive|halberd|machete|katana|刀|剑|匕|斧|枪|矛",
                         re.I)


THROW_WORDS = re.compile(r"\b(?:flings?|flung|throws?|threw|thrown|toss(?:es|ed)?|hurls?|hurled|lobs?)\b|甩|扔|抛|掷",
                         re.I)


def _owns(names: list[str], words: Any) -> bool:
    """The actor carries a prop of this kind (``words`` None: any kind needs no weapon -- hand, thrown, energy)."""
    return True if words is None else any(words.search(n) for n in names)


#: kinds whose path spans the space (origin and impact far apart, or a creature many times human size)
WIDE_KINDS = frozenset({"energy", "shockwave", "array", "beast"})


def coverage_move(kind: str, a: str, b: str, *, fires: bool, armed: bool) -> str:
    """ACTION_COVERAGE_V1: the camera move the exchange's first impact kind motivates -- it travels the attack's path
    from the actor to the receiver (kind-agnostic grammar; the kind only picks what the camera rides)."""
    to = f" to {b}" if b else ""
    if kind == "thrown":
        return f"the camera pans with the thrown object from {a}'s hand{to} and arrives with it on the hit"
    if kind == "firearm" and armed:
        if fires:
            return f"a fast whip-pan from {a} along the line of fire{to} as the shot lands"
        return f"the camera tracks from {a} along the aim{to}"
    if kind == "blade" and armed:
        return f"moderate handheld that follows the blade's path from {a}{to}"
    if kind == "energy":
        return f"the camera rides the strike from where it starts at {a} across the gap{to} and onto where it lands"
    # SPELL_BLADE_KINDS_V1: each spell / beast kind is followed along its own path
    if kind == "shockwave":
        return (f"the camera holds {a} at the origin and is rocked as the blast ring sweeps outward{to}, "
                "keeping both the origin and the thrown bodies in frame")
    if kind == "array":
        return (f"the camera rises with the glowing lines as they spread from {a} across the ground{to} "
                "and settles where they stop")
    if kind == "barrier":
        return f"the camera holds on the barrier as the blow strikes it, {a} braced behind the light"
    if kind == "beast":
        return (f"the camera swings with the creature's full arc from {a}{to}, wide enough to keep its whole body "
                "and the person it hits in frame")
    return f"moderate handheld that follows the move from {a}" + (f" into {b}" if b else "")


def coverage_camera(cov: dict[str, Any], label_of: Callable[[str], str], *, seconds: int, kind: str, fires: bool,
                    armed: bool, hit: bool, short: bool = False) -> str:
    """ACTION_COVERAGE_V1 camera paragraph of one exchange: the opening (establish / re-establish / hand-off from the
    previous tail), a medium-wide two-shot that keeps actor AND receiver in frame, the motivated move, the push-in on
    impact, the scene's screen direction, and the resolution wide / stop-hit-stop breath.  ``short`` drops the
    resolution wide and the breath (the prompt-length fallback); the opening, hand-off and two-shot always stay."""
    pair = [c for c in cov.get("pair") or [] if c]
    a = label_of(pair[0]) if pair else "the fighters"
    b = label_of(pair[1]) if len(pair) > 1 else ""
    both = _names([a, b])
    ladder = str(cov.get("ladder") or LADDER_EXCHANGE)
    sides = cov.get("sides") if isinstance(cov.get("sides"), dict) else {}
    out = [f"One continuous {seconds}-second shot starting on <Picture 1>."]
    cut = cov.get(CUT_ON_ACTION_FIELD) if isinstance(cov.get(CUT_ON_ACTION_FIELD), dict) else {}
    if cut and b:
        # NO_CUT_OPENING_V1 (reference-order A/B on real H3, Mac line L02 E04 VU-005..007, 2026-12-09): the old
        # "Cut on action: ... at once the picture cuts to a second camera" sentence made H3 play a montage of the
        # pictures -- ~0.7 s of the empty room still, the move against the identity sheets' grey studio backdrop
        # (the "other room"), then a frozen copy of <Picture 1> to the end (the snap-back) -- whatever the picture
        # order (b/c/d all did it).  Stating that the shot's first frame IS <Picture 1> and there is no cut kept every
        # unit in the right room from frame 0 with the move on screen.  The successor still opens on the
        # predecessor's motion frame (S6 motion tail), so the edit stays a cut on action.
        out = [f"One continuous {seconds}-second shot starting on <Picture 1> as its very first frame: the motion "
               f"already under way in <Picture 1> carries straight on from that frame, no cut and no other shot."]
    handoff = [label_of(c) for c in cov.get("handoff") or [] if c]
    shown = _names(handoff[:3] + (["the others"] if len(handoff) > 3 else []))
    if handoff:
        out.append(f"<Picture 1> is the previous moment, showing {shown}, who keep their own faces and turn into "
                   "nobody named below.")
    if ladder == LADDER_ESTABLISH:
        out.append(f"The opening view stays wide enough to show where everyone stands and closes in on {both}.")
    elif ladder == LADDER_REESTABLISH:
        out.append(f"The camera pulls back to a quick wide of where everyone now stands and moves in to {both}.")
    elif handoff:
        out.append(f"The camera moves across the room to {both}.")
    # SPELL_BLADE_KINDS_V1: a spell, a formation, a shockwave or a giant beast spans the space -- origin AND impact
    # (the caster and the beast six times her height) only fit a wide two-shot
    scale = "Wide" if kind in WIDE_KINDS else "Medium-wide"
    framing = (f"{scale} two-shot, {a} and {b} both in frame with the space between them" if b
               else f"{scale} shot of {a} with the room around")
    move = coverage_move(kind, a, b, fires=fires, armed=armed)
    out.append(f"{framing}; {move}" + ("; a quick push-in on the impact." if hit else "."))
    left = next((c for c, s in sides.items() if s == SIDE_LEFT), "")
    right = next((c for c, s in sides.items() if s == SIDE_RIGHT), "")
    if left and right:
        out.append(f"Screen direction for the whole fight: {label_of(left)}'s side left of frame, "
                   f"{label_of(right)}'s side right.")
    if not short:
        if ladder == LADDER_RESOLUTION and b and hit:
            out.append(f"Decisive blow: a heavier wind-up, and the camera eases back to a wide of {a} over {b}.")
        elif ladder == LADDER_RESOLUTION:
            out.append("At the end the camera eases back to a wide that shows where both end up.")
        elif cov.get("breath_after"):
            out.append("After the contact both hold one breath, reassessing.")
    return " ".join(out)


def look_short(text: str, limit: int = 60) -> str:
    """The distinguishing physical words of a person (hair, beard, build, skin, tattoos, scars) from the director's
    appearance line, <= limit: two men in the same black vest are told apart by "bald, neck tattoos, heavy build"
    against "gray stubble, brow scar" (Mac line L03 E02 VU-003 / VU-006 face swaps)."""
    keys = re.compile(r"\b(?:hair|bald|shaved|beard|stubble|mustache|moustache|curls?|ponytail|bun|braid|build|"
                      r"tattoo\w*|scar\w*|skin|gray|grey|blond\w*|tall|stocky|lean|heavy|broad)\b", re.I)
    clauses = [re.sub(r"^(?:and|with|plus)\s+", "", c.strip().rstrip("."), flags=re.I)
               for c in re.split(r"\s*[,;.]\s*", _en(text)) if c.strip()]
    out = ""
    for clause in clauses:
        if not keys.search(clause):
            continue
        nxt = f"{out}, {clause}" if out else clause
        if len(nxt) > limit:
            if not out:  # one long clause ("long dark brown hair in a high ponytail with ..."): its leading words
                out = re.sub(r"\s+(?:with|and|of|in|on|at|to|the|a|an)$", "", clause[:limit].rsplit(" ", 1)[0])
            break
        out = nxt
    return out[:1].lower() + out[1:] if out[:2] != out[:2].upper() else out


#: WRITTEN_RESULT_V1: the written result of an exchange is at most this long (a clause boundary); the sentence that
#: carries it is at most RESULT_SENTENCE_MAX
RESULT_MAX_CHARS = 200
RESULT_SENTENCE_MAX = RESULT_MAX_CHARS + len("By the last frame: .")


def result_sentence(result: str) -> str:
    return _sentence(f"By the last frame: {result}") if result else ""


def written_result(specs: list[dict[str, Any]]) -> str:
    """WRITTEN_RESULT_V1: the English exit (the writer's 出=) of an exchange's last beat -- what the move leaves in
    frame -- '' without one or when it only holds a pose."""
    for spec in reversed(specs or []):
        cont = spec.get("continuity") if isinstance(spec.get("continuity"), dict) else {}
        text = _en(cont.get("exit_en")).rstrip(" .")
        if text:
            if re.match(r"^(?:The|A|An|His|Her|Their|Its|Both|Each|They|He|She)\b", text):
                text = text[:1].lower() + text[1:]
            return "" if _HELD_EXIT.search(text) else _clip_clause(text, RESULT_MAX_CHARS)
        if cont.get("exit"):
            return ""  # the last beat's exit has no English: nothing is guessed
    return ""


#: an exit that only holds still (continuity_plan.HELD_POSE in English) is no result
_HELD_EXIT = re.compile(r"^(?:\w+\s+){0,4}(?:freezes|holds still|stays still|stops|stands still)$", re.I)


# --------------------------------------------------------------------------- LONG_TAKE_FIGHT_V1 prompt pieces
#: the intern benchmark's opening (lab C started moving at 0.25 s; B / B15 without it ground a bind for 3 s)
LONG_TAKE_OPENER = ("The first frame begins a {n}-second continuous performance, with no preliminary recap, title card "
                    "or neutral waiting pose. Use <Picture 1> ONCE at 00:00.000 ONLY.")
LONG_TAKE_MOTION = "Realistic motion blur, no slow or floating movement; real-time speed."
#: editing words never reach a long take (lab C: "hard cut to 18mm" made H3 build another room; B: H3's own cut moved
#: the fight to a red colonnade).  The verb "cuts open the sleeve" is a move, not an edit.
LONG_TAKE_CUT_WORDS = re.compile(r"\b(?:hard[- ]cuts?|jump[- ]cuts?|smash[- ]cuts?|match[- ]cuts?|cut[- ]?aways?|"
                                 r"cuts? (?:back |straight |away )?to\b|cutting (?:back )?to\b|cut on (?:the )?action|"
                                 r"no cuts?\b|without (?:a )?cuts?\b|second camera|another camera|other camera|"
                                 r"new shot|another shot|other shot|reverse shot|shot ?/ ?reverse|"
                                 r"1[0-9] ?mm|[2-9]\d ?mm|\d{3} ?mm|extreme[- ]wide)", re.I)
LONG_TAKE_SEGMENT = re.compile(r"^\[(\d+)s-(\d+)s\] ", re.M)
#: a small result a medium-wide cannot show (lab A / e: the sleeve cut was unreadable): the same camera pushes in
SMALL_RESULT = re.compile(r"袖|衣角|衣襟|发丝|发带|发髻|纽扣|划破|割破|割开|划开|擦破|擦过|点穴|穴道|血痕|血线|血珠|伤口|指尖|"
                          r"\b(?:sleeves?|hem|collar|strand|hairpin|button|nick(?:s|ed)?|graze[sd]?|scratch(?:es|ed)?|"
                          r"pressure point|cuts? open|slices? open|tears? open|thin (?:red )?line|wound)\b", re.I)
_SMALL_THING = ((re.compile(r"袖|\bsleeves?\b", re.I), "the torn sleeve"),
                (re.compile(r"发|\bhair|\bstrand", re.I), "the cut strand of hair"),
                (re.compile(r"点穴|穴道|pressure point", re.I), "the struck point"),
                (re.compile(r"血|伤口|\bwound|\bnick|\bgraze|\bscratch|thin (?:red )?line", re.I), "the fresh wound"))
#: the sound each kind adds to its segment (the steel ring, the gunshot crack, the roar ...)
SOUND_HINT = {"blade": "a sharp ring of steel", "firearm": "a hard gunshot crack", "firearm_aim": "the click of the "
              "hammer", "hand": "the heavy thud of the blow", "thrown": "a whoosh and a hard thud",
              "energy": "a charging hum and a crackling burst", "shockwave": "a deep rushing boom",
              "array": "a rising crystalline hum", "barrier": "a sharp ringing crack", "beast": "a roar and a heavy thud",
              "transform": "a low resonant hum", "fall": "a heavy thud"}
SPELL_KINDS = frozenset({"energy", "shockwave", "array", "barrier"})
#: the camera words of a reroll (a re-sent identical request renders a byte-identical clip): take k uses row k % 3
LONG_TAKE_CAMERA_WORDS = (
    {"dolly": "dollies", "ease": "eases in", "push": "pushes in", "follow": "follows"},
    {"dolly": "tracks alongside", "ease": "drifts in", "push": "moves in close", "follow": "rides with"},
    {"dolly": "glides with", "ease": "creeps in", "push": "closes in", "follow": "travels with"},
)
WEAPON_WORDS = re.compile(r"sword|blade|knife|dagger|saber|sabre|axe|spear|glaive|halberd|machete|katana|jian|dao|"
                          r"gun|pistol|rifle|revolver|shotgun|firearm|fan|staff|whip|bow|crossbow|club|bat|cudgel|"
                          r"hammer|stick|rod|pole|chain|flail|knuckle|shield|cleaver|sickle|scythe|"
                          r"刀|剑|匕|斧|枪|矛|扇|棍|鞭|弓|锤|棒|戟|镰", re.I)
_COUNT_WORDS = {0: "NO", 1: "ONE", 2: "TWO", 3: "THREE", 4: "FOUR", 5: "FIVE", 6: "SIX"}
_WORD_COUNT = {v: k for k, v in _COUNT_WORDS.items()}


def long_take_timing(segments: list[dict[str, Any]], take: int = 0) -> list[tuple[int, int]]:
    """The ``(t0, t1)`` of every segment; a reroll (take k >= 1) moves one second from one beat to the next, so the
    request is never identical to a parked take (lab A/B: identical input -> byte-identical clip).  Contiguous, the
    total unchanged, no beat under 2 s."""
    lengths = [int(s["t1"]) - int(s["t0"]) for s in segments]
    beats = [i for i, s in enumerate(segments) if s.get("kind") == SEGMENT_BEAT]
    if take > 0 and len(beats) >= 2:
        give, get = beats[(take - 1) % len(beats)], beats[take % len(beats)]
        if give != get and lengths[give] > 2:
            lengths[give] -= 1
            lengths[get] += 1
    out, at = [], int(segments[0]["t0"]) if segments else 0
    for length in lengths:
        out.append((at, at + length))
        at += length
    return out


def long_take_text_failures(text: str, seconds: int | float | None = None) -> list[str]:
    """QA of a long-take prompt: the ``[Xs-Ys]`` segments start at 0, run on without gap or overlap and end at the
    request seconds; no editing word (cut / second camera / a lens length / extreme wide)."""
    failures: list[str] = []
    spans = [(int(a), int(b)) for a, b in LONG_TAKE_SEGMENT.findall(str(text or ""))]
    if not spans:
        return ["LONG_TAKE_SEGMENTS_MISSING"]
    at = 0
    for a, b in spans:
        if a != at:
            failures.append(f"LONG_TAKE_SEGMENT_GAP:{at}->{a}" if a > at else f"LONG_TAKE_SEGMENT_OVERLAP:{a}<{at}")
        if b <= a:
            failures.append(f"LONG_TAKE_SEGMENT_EMPTY:{a}-{b}")
        at = b
    if seconds is not None and at != int(round(float(seconds))):
        failures.append(f"LONG_TAKE_SEGMENTS_END:{at}!={int(round(float(seconds)))}")
    for m in LONG_TAKE_CUT_WORDS.finditer(str(text or "")):
        failures.append(f"LONG_TAKE_CUT_WORD:{m.group(0)}")
    return failures


def is_long_take_text(text: str) -> bool:
    return str(text or "").startswith("The first frame begins a ") and bool(LONG_TAKE_SEGMENT.search(str(text)))


def _no_cut_words(text: str) -> str:
    """The writer's words with an editing phrase neutralised (a move keeps its verb)."""
    return re.sub(r"\s{2,}", " ", LONG_TAKE_CUT_WORDS.sub(lambda m: "" if re.match(r"(?i)no |without", m.group(0))
                                                          else "the camera moves", text)).strip()


def long_take_camera(kind: str, a: str, b: str, *, fires: bool, armed: bool, small: str, hit: bool,
                     words: dict[str, str]) -> str:
    """The one camera move of a segment -- a dolly / follow along the attack's path, a push-in on a small result,
    never an edit."""
    to = f" to {b}" if b else ""
    if kind == "blade" and armed:
        move = f"the camera {words['dolly']} the blade's path from {a}{to}"
    elif kind == "firearm" and armed:
        move = (f"the camera {words['follow']} the line of fire from {a}{to}" if fires
                else f"the camera {words['follow']} the aim from {a}{to}")
    elif kind == "thrown":
        move = f"the camera {words['follow']} the thrown object from {a}'s hand{to}"
    elif kind in SPELL_KINDS:
        # SPELL_TEMPLATE_FOLLOWS_TEXT_V1: the source is where the writer puts it (the beast's mouth, a palm, a sword
        # tip) -- never "the actor's hands" by default
        move = f"the camera {words['follow']} the spell from where it starts at {a} along its path{to}"
    elif kind == "beast":
        move = (f"the camera {words['follow']} the creature's whole arc from {a}{to}, keeping its whole body and "
                f"{b or 'its target'} in the frame" if b else
                f"the camera {words['follow']} the creature's whole arc, keeping its whole body in the frame")
    else:
        move = f"the camera {words['follow']} the move from {a}" + (f" into {b}" if b else "")
    if small:
        move += f", then the same camera {words['push']} on {small} without stopping"
    elif hit:
        move += ", with a jolt of shake on the impact"
    return move


#: SPELL source -> path -> impact of one segment, per spell kind (the same visible path the 4 s exchange's consequence
#: names, written as three steps so H3 plays all three inside the segment)
SPELL_PATH = {
    "energy": "Source, path and impact all play inside these seconds: the light gathers where {a}'s move starts, "
              "crosses the gap as one visible stream and bursts on {b}.",
    # SPELL_TEMPLATE_FOLLOWS_TEXT_V1: only this segment's written stage of the formation, never the next one
    "array": "Source and path play inside these seconds: the glowing lines start where {a}'s move starts and spread "
             "across the ground only as far as this moment's written stage; no later stage of the formation plays.",
    "shockwave": "Source, path and impact all play inside these seconds: the blast bursts out of {a}, rolls outward "
                 "across the ground as a visible ring and slams into {b}.",
    "barrier": "Source, path and impact all play inside these seconds: the barrier flares up in front of {a}, the blow "
               "travels into it and the light ripples where it hits.",
}


def spell_path_sentence(kind: str, a: str, b: str) -> str:
    return SPELL_PATH.get(kind, SPELL_PATH["energy"]).format(a=a, b=b)


def _small_thing(text: str) -> str:
    if not SMALL_RESULT.search(text):
        return ""
    return next((name for rx, name in _SMALL_THING if rx.search(text)), "the mark it leaves")


def weapon_rule(weapons: list[tuple[str, str]], spell: bool) -> str:
    """STRICT N-WEAPON RULE over the unit's weapons [("ONE sword" / "TWO knives", owner label)] (lab C's rule,
    generalised to N)."""
    if not weapons:
        rule = "STRICT NO-WEAPON RULE: nobody holds a weapon in the whole take" + (
            "" if spell else "; every blow is a bare hand, arm or foot")
    else:
        total = sum(_WORD_COUNT.get(words.split(" ", 1)[0], 1) for words, _ in weapons)
        counted = _names([f"{words} ({owner}'s)" if owner else f"{words} (in nobody's hand at the start)"
                          for words, owner in weapons])
        rule = (f"STRICT {_COUNT_WORDS.get(total, str(total))}-WEAPON RULE: only {counted} exist in the whole take")
    tail = "sparks, dust, light and motion blur are never extra weapons"
    if spell:
        tail = "the spell's light is energy, never a solid weapon; " + tail
    return f"{rule}; {tail}."


def render_exchange(unit: dict[str, Any], plan: dict[str, Any], english: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """MOVEMENT_EXCHANGE_V1: the ~4 s single-exchange prompt (<= 1200 chars), five parts in a fixed order --
    (1) the motion and its physical consequence, (2) the camera (one continuous handheld medium close-up starting on
    <Picture 1>), (3) one line per character: costume and props with their STATE (fan open / closed, the mask worn),
    (4) one location line, (5) the sound clause.  No retention section, no per-shot constraints, no boilerplate, no
    props inside the ambience, no chained "then" actions."""
    uid = str(plan.get("unit_id") or unit.get("unit_id"))
    block = chunk_block(unit)
    specs = [s for s in unit.get("ordered_prompt_specs") or [] if isinstance(s, dict)]
    refs = [r if isinstance(r, dict) else {"path": str(r)} for r in unit.get("reference_images") or []]
    identity = {int(r["reference_index"]): r for r in (unit.get("provider_scope_projection") or {})
                .get("reference_identity_bindings") or [] if r.get("reference_index") is not None}
    face_picture: dict[str, int] = {}
    creature_picture: dict[str, int] = {}  # CREATURE_PLATE_V1
    creatures = creature_rows(specs)
    prop_picture: dict[str, int] = {}  # HERO_PROP_PLATE_V1
    location_picture = 0
    location_empty = True
    for index, ref in enumerate(refs, 1):
        bound = identity.get(index) or {}
        cid = str(bound.get("entity_id") or ref.get("entity_id") or "")
        role = str(ref.get("role") or "")
        if index > 1 and cid in creatures and cid not in creature_picture:
            creature_picture[cid] = index
        elif index > 1 and cid.startswith("CHAR-") and cid not in face_picture:
            face_picture[cid] = index
        elif index > 1 and is_prop_picture(cid, role, creatures) and cid not in prop_picture:
            prop_picture[cid] = index  # HERO_PROP_PLATE_V1
        elif index > 1 and role in (PLATE_ROLE, LOCATION_ROLE) and not location_picture:
            location_picture = index
            location_empty = location_reference_is_empty(ref)
    people: list[str] = []
    zh_names: dict[str, str] = {}
    for spec in specs:
        for row in spec.get("cast") or []:
            cid = str(row.get("character_id") or "")
            if cid and row.get("face_visibility") != "OFFSCREEN_VOICE_ONLY" and cid not in people:
                people.append(cid)
            if cid and str(row.get("character") or "").strip():
                zh_names.setdefault(cid, str(row["character"]).strip())
    for row in unit.get("character_entities") or []:
        if isinstance(row, dict) and row.get("character_id") and str(row.get("canonical_name") or "").strip():
            zh_names.setdefault(str(row["character_id"]), str(row["canonical_name"]).strip())
    face_cap = face_cap_with_creatures(len(creature_picture))  # a creature takes one slot (CREATURE_PLATE_V1)
    background = [c for c in people if c not in face_picture] if len(people) > face_cap else []
    people = [c for c in people if c not in background]  # FACE_CAP_V1
    missing = [c for c in people if c not in face_picture]
    if missing:
        raise ValueError(f"{uid}:H3_SCENE_CHUNK_FACE_PICTURE_MISSING:{','.join(missing)}")
    labels = _labels(unit, plan, people)
    seconds = int(unit.get("duration_seconds") or block.get("request_seconds") or EXCHANGE_SECONDS)
    beats_en = english.get("beats") or []
    # (1) motion: every beat of the exchange as one motion, in the writer's order, the sequence word removed
    moves: list[str] = []
    zh_text: list[str] = []
    for i, spec in enumerate(specs):
        action = spec.get("action") or {}
        perf = action.get("performance") or {}
        beat = beats_en[i] if i < len(beats_en) and isinstance(beats_en[i], dict) else {}
        act = _en(perf.get("business_en")) or _en(action.get("action_en")) or _en(action.get("business_en")) or \
            _en(beat.get("primary_action"))
        if act and not _FILLER.search(act):
            moves.append(_no_inner(_no_then(act)).rstrip("."))
        zh_text.append(" ".join(str(action.get(k) or "") for k in ("primary_action", "completion_state")))
    for i, move in enumerate(moves[1:], 1):
        if re.match(r"^(?:The|A|An|His|Her|Their|Its|Both|Each|They|He|She)\b", move):
            moves[i] = move[:1].lower() + move[1:]
    motion = "; ".join(m for m in moves if m) or "The two fighters trade one fast exchange"
    blob = " ".join(zh_text + moves)
    consequence: list[str] = []
    for rx, words in DEBRIS_EN:
        if rx.search(blob) and not re.search(words.split()[0].rstrip("s"), motion, re.I):
            consequence.append(words)
    kinds: list[str] = []
    module = _action_kinds()
    if module is not None:
        try:
            kinds = list(module.classify(" ".join(zh_text) if _CJK.search(" ".join(zh_text)) else motion, fight=True))
        except Exception:  # noqa: BLE001
            kinds = []
    impact = [k for k in kinds if module is not None and k in module.IMPACT_KINDS]
    # SPELL_WRITTEN_PATH_V1 for the 4 s exchange (Mac line L01 E02 VU-004, 2026-12-09): a spell the writer spelled out
    # ("the wind blade clips a horn ... its head snaps aside") keeps its own result -- the generic energy consequence
    # "throws its target back ... where it lands" turned a head-snap into the whole beast hurled
    written_spell = bool(impact) and impact[0] in SPELL_KINDS and len(motion) >= 40
    if impact and impact[0] in CONSEQUENCE_EN and not consequence and not written_spell and \
            not re.search(r"\b(?:sparks?|chips|splinters|dust)\b", motion, re.I):
        consequence.append(kind_consequence(impact[0], blob))
    if not consequence and not written_spell:
        consequence.append("each contact visibly shakes the body it meets")
    # WRITTEN_RESULT_V1 (Mac lines L02 E04 VU-005/006/009/011 and L03 E03 VU-009, 2026-12-09): the writer's 出= (the
    # sleeve hanging open, his back against the pillar, the thread wound three times round the blade, her lying on the
    # wall top) never reached the exchange prompt -- H3 played the first contact, cut to a wide and fell back to
    # <Picture 1>'s pose, and S7 kept that.  The last beat's written exit is the state the 4 s lands on.
    result = written_result(specs)
    injury = ""
    if module is not None:
        try:
            if module.has_hit(" ".join(zh_text)):
                injury = module.injury_sentence(_content_intensity(unit))
        except Exception:  # noqa: BLE001
            injury = ""
    # (2) camera -- ACTION_COVERAGE_V1 (owner 2026-12-09, L03 E02): a two-shot of actor AND receiver, the move that
    # carries the attack from one to the other, the scene's screen direction, the establishing / re-establishing wide
    # and the hand-off from a previous tail that shows other people.  A row planned before the coverage pass keeps
    # the old single camera sentence.
    cov = block.get(COVERAGE_FIELD) if isinstance(block.get(COVERAGE_FIELD), dict) else {}
    camera = (f"One continuous {seconds}-second shot starting on <Picture 1>, handheld camera at medium close-up that "
              "follows their weight and jolts on each impact.")
    legacy_camera = camera_short = camera
    if cov:
        cov_ids = list(dict.fromkeys([c for c in (cov.get("pair") or []) + (cov.get("handoff") or [])
                                      + list((cov.get("sides") or {}).keys()) if c]))
        cov_labels = {**_labels(unit, plan, [c for c in cov_ids if c not in creatures]), **labels,
                      **{c: creature_label(creatures[c]) for c in cov_ids if c in creatures}}
        label_of = lambda cid: cov_labels.get(cid) or cid  # noqa: E731
        pair0 = (cov.get("pair") or [""])[0]
        first_props = ((((specs[0].get("continuity") or {}).get("state") or {}).get("start") or {}).get("props")
                       if specs else {}) or {}
        owner_names = {n for n in (zh_names.get(pair0, ""), labels.get(pair0, ""), cov_labels.get(pair0, "")) if n}
        owner_names |= {n.split()[0] for n in owner_names if " " in n}
        names_of_props = _prop_names(specs)
        owned = [str(names_of_props.get(str(pid)) or pid) for pid, st in
                 (first_props.items() if isinstance(first_props, dict) else [])
                 if isinstance(st, dict) and (str(st.get("holder") or "") == pair0
                                              or str(st.get("place") or "").split(".", 1)[0].strip() in owner_names)]
        fires = bool(FIRING.search(blob))
        hit = False
        if module is not None:
            try:
                hit = bool(module.has_hit(" ".join(zh_text) or motion))
            except Exception:  # noqa: BLE001
                hit = False
        # the kind the camera rides: a shot that is fired, else a thrown object, else the first impact kind
        kind = ("firearm" if fires and "firearm" in impact and _owns(owned, GUN_WORDS) else
                "thrown" if "thrown" in impact else impact[0] if impact else (kinds[0] if kinds else "hand"))
        if kind == "firearm" and not fires and THROW_WORDS.search(blob):
            kind = "thrown"  # a gun flung to an ally (L03 E02 VU-001) travels like any thrown object
        armed = _owns(owned, GUN_WORDS if kind == "firearm" else BLADE_WORDS if kind == "blade" else None)
        camera = coverage_camera(cov, label_of, seconds=seconds, kind=kind, fires=fires, armed=armed, hit=hit)
        camera_short = coverage_camera(cov, label_of, seconds=seconds, kind=kind, fires=fires, armed=armed, hit=hit,
                                       short=True)
    appearance = {cid: look_short((wardrobe_row.get("appearance") if isinstance(wardrobe_row, dict) else ""))
                  for cid, wardrobe_row in (((english.get("director_v2") or {}).get("subjects") or {})
                                            if isinstance((english.get("director_v2") or {}).get("subjects"), dict)
                                            else {}).items()}
    # (3) one line per character: costume, worn mask, held props with their state
    v2e = english.get("director_v2") if isinstance(english.get("director_v2"), dict) else {}
    wardrobe = (v2e.get("subjects") or {}) if isinstance(v2e.get("subjects"), dict) else {}
    prop_names = _prop_names(specs)
    states = block.get("prop_states") if isinstance(block.get("prop_states"), dict) else {}
    masks = exchange_worn_masks(specs, zh_names)
    first_state = ((specs[0].get("continuity") or {}).get("state") or {}) if specs else {}
    first = first_state.get("start") or {}
    start_props = first.get("props") if isinstance(first.get("props"), dict) else {}
    variants = dict(unit.get("h3_identity_variants") or {}) if isinstance(unit.get("h3_identity_variants"), dict) else {}
    for cid, index in face_picture.items():  # the masked identity sheet (character_reference_sheet state MASK_WORN)
        if f"__{MASK_WORN_STATE}" in str(refs[index - 1].get("path") or ""):
            variants.setdefault(cid, MASK_WORN_STATE)
    def character_lines(limit: int) -> list[str]:
        lines = [_character_line(cid, limit) for cid in people]
        # CREATURE_PLATE_V1: the carded creature is drawn from its card, one and the same beast in every unit
        lines += [f"{creature_label(creatures[cid]).capitalize()} (from <Picture {index}>): one single creature, "
                  "the same body, size, colour and markings as its picture in every frame." for cid, index in
                  creature_picture.items()]
        # HERO_PROP_PLATE_V1: the signature weapon / mask drawn from its card, its state kept
        lines += [prop_picture_line(prop_names.get(pid) or "", index, str(states.get(pid) or ""))
                  for pid, index in prop_picture.items()]
        return lines or ["Nobody else is in the frame."]

    def _character_line(cid: str, limit: int) -> str:
        row = wardrobe.get(cid) or wardrobe.get(labels[cid]) or {}
        worn_name = (_noun_only(prop_names.get(masks[cid], "")) or _worn_name_from_start(first_state, labels[cid])
                     or "mask") if cid in masks else ""
        worn_name = re.split(r"\s+(?:exposing|covering|showing|leaving)\b", worn_name)[0]
        costume = _wardrobe_short(row.get("wardrobe") if isinstance(row, dict) else "", [worn_name] if worn_name else [],
                                  limit)
        costume = costume[:1].lower() + costume[1:] if costume[:2] != costume[:2].upper() else costume
        # ACTION_COVERAGE_V1 identity: hair / build words beside the face picture tell two people in the same black
        # vest apart (Mac line L03 E02: Gunnar's face on Crusher in VU-003)
        look = (appearance.get(cid, "") if limit >= 90 else look_short(appearance.get(cid, ""), 40)) if cov else ""
        parts = [f"{labels[cid]} (face from <Picture {face_picture[cid]}>" + (f"; {look}" if look else "") + ")"
                 + (f" in {costume}" if costume else "")]
        if worn_name:
            if worn_mask_comes_off(specs, masks[cid]):
                parts.append(f"the {worn_name} worn over the face at the start, until it comes off in the action"
                             + ("" if variants.get(cid) else ", no second mask anywhere"))
            else:
                parts.append(f"the {worn_name} worn over the face the whole time"
                             + ("" if variants.get(cid) else ", no second mask anywhere"))
        for pid, st in start_props.items():
            st = st if isinstance(st, dict) else {}
            if str(st.get("holder") or "") != cid:
                continue
            name = _stateless(_noun_only(prop_names.get(str(pid)) or "prop"))
            state = {"open": "fully open", "closed": "closed"}.get(str(states.get(str(pid)) or ""), "")
            hand = PROP_HAND_EN.get(str(st.get("hand") or ""), "hand")
            parts.append(f"one {name}" + (f", {state}," if state else "") + f" in the {hand}")
        for pid, st in start_props.items():  # carried on the body (a sheathed sword at the waist)
            place = str((st or {}).get("place") or "") if isinstance(st, dict) else ""
            m = WORN_PLACE.match(place)
            part = WORN_PART_EN.get(m.group("part"), "") if m else ""
            if part and part != "face" and _place_holder(place, zh_names) == cid and prop_names.get(str(pid)):
                parts.append(f"the {_stateless(_noun_only(prop_names[str(pid)]))} at the {part}")
        return ", ".join(parts) + "."

    # (4) location
    setting = _setting_line(_en(v2e.get("setting")) or _en(((specs[0].get("space") or {}).get("location_en"))))
    # the room picture carries the light; the weather / palette words ("night, clear, cold blue-gray") only pulled H3
    # toward a moonlit backdrop the still does not have (Mac line L02 E04 #552 lab, 2026-12-09)
    light = "" if location_picture else _light_line(english.get("space_weather_fact") or "")
    # ROOM_FROM_STILL_V1 (Mac line L02 E04, 2026-12-09): every unit got the people-free still as its room picture, but
    # the text said "the same place and light as <Picture 1>" first -- Picture 1 is the previous unit's tail, so once
    # one unit drifted (VU-006/007: lantern-lit steps -> a bright moonlit tiled wall) every later unit inherited the
    # drift (6 backdrops in one scene).  With a room picture the ROOM comes from it; Picture 1 only places the people.
    if location_picture:
        room = (f"the empty set of <Picture {location_picture}>" if location_empty else
                f"the walls, furniture and light of <Picture {location_picture}> without its people")
        tail = f": walls and light as in {room}; <Picture 1> only places the people."
        short_tail = f": the room and light of <Picture {location_picture}>; <Picture 1> only places the people."
    else:
        tail = short_tail = ", the same place and light as <Picture 1>."
    redo = [s for s in (_redo_sentences(unit) or []) if s]

    long_take = block.get(LONG_TAKE_FIELD) if isinstance(block.get(LONG_TAKE_FIELD), dict) else {}
    if long_take.get("segments"):
        # LONG_TAKE_FIGHT_V1: the character lines show the props as they are on the FIRST frame (a fan opened in
        # segment 3 is "closed" here, its opening is written in segment 3)
        states = dict(long_take.get("prop_states_start") or {})  # read by _character_line
        return _render_long_take(
            uid=uid, unit=unit, plan=plan, block=block, specs=specs, english=english, labels=labels,
            character_lines=character_lines(90), setting=setting, location_tail=tail, light=light, redo=redo,
            cov=cov, label_of=(lambda cid: (cov_labels.get(cid) if cov else None) or labels.get(cid)
                               or (creature_label(creatures[cid]) if cid in creatures else cid)),
            zh_names=zh_names, prop_names=prop_names, creatures=creatures, module=module,
            receipt_base={"pictures": len(refs), "plates": ["MASTER"] if location_picture else [],
                          "masked": sorted(masks), "mask_variant": sorted(c for c in masks if variants.get(c)),
                          "start": block.get("exchange_start")})

    def compose(motion_text: str, cons: list[str], inj: str, notes: list[str], tight: bool = False,
                tighter: bool = False, short_cam: bool = False) -> str:
        head = _sentence(motion_text.rstrip(".") + (", and " + ", and ".join(cons) if cons else ""))
        if result:
            head += " " + result_sentence(result)
        place = setting if not tight else setting.split(":", 1)[0] if ":" in setting else _clip_clause(setting, 90)
        location = f"Setting: {place}" + (f", {light}" if light and not tight else "") + (short_tail if tighter
                                                                                           else tail)
        extras = [_sentence(background_sentence(_labels(unit, plan, background).values()))] \
            if background and not tighter else []
        body = [head] + ([_sentence(inj)] if inj else []) + \
            [(camera_short if short_cam else camera) + " " + EXCHANGE_IN_MOTION] + \
            character_lines(45 if tight else 90) + \
            extras + [location] + [_sentence(n) for n in notes] + [exchange_sound(kinds)]
        return "\n".join(b for b in body if b)

    look_extra = sum(len(appearance.get(c, "")) + 2 for c in people if appearance.get(c)) if cov else 0
    limit = EXCHANGE_PROMPT_MAX + min(COVERAGE_CAMERA_MAX_EXTRA,
                                      max(0, len(camera) - len(legacy_camera)) + look_extra)
    # WRITTEN_RESULT_V1: the cap grows by exactly the result sentence, so every other part is kept or cut as before
    limit += len(result_sentence(result)) + 1 if result else 0
    # over 1200 characters: the injury words go first, then the extra consequences, then the costume / setting detail,
    # then the motion's later clauses (the move and its contact stay), then the redo notes
    text = compose(motion, consequence, injury, redo)
    if len(text) > limit:
        text = compose(motion, consequence, "", redo)
    if len(text) > limit:
        text = compose(motion, consequence[:1], "", redo)
    if len(text) > limit:
        text = compose(motion, consequence[:1], "", redo, tight=True)
    # Mac line L03 E02 VU-001: the written motion is the unit's story event (Crusher's gun throw) -- the location
    # reference wording, the background sentence and the generic consequence go before any motion clause does
    if len(text) > limit:
        text = compose(motion, consequence[:1], "", redo, tight=True, tighter=True)
    if len(text) > limit:
        text = compose(motion, [], "", redo, tight=True, tighter=True)
    # Mac line L02 E03 Q2 redo (VU-004 / VU-008): the redo's correction notes pushed the prompt over 1200 and the
    # motion was cut ("Lu Jingye turns his wrist, pulls back his sword." lost the backbend the redo was for;
    # "... to wrap around the.").  The written motion stays whole; the redo notes are kept in order while they fit.
    if len(text) > limit and redo:
        kept: list[str] = []
        for note_ in redo:
            if len(compose(motion, [], "", kept + [note_], tight=True, tighter=True)) <= limit:
                kept.append(note_)
        text = compose(motion, [], "", kept, tight=True, tighter=True)
        redo = kept
    if len(text) > limit and camera_short != camera:  # ACTION_COVERAGE_V1: the resolution / breath words go first
        text = compose(motion, [], "", redo, tight=True, tighter=True, short_cam=True)
    if len(text) > limit and result:  # WRITTEN_RESULT_V1: the result sentence goes before any motion word does
        limit -= len(result_sentence(result)) + 1
        result = ""
        text = compose(motion, [], "", redo, tight=True, tighter=True, short_cam=camera_short != camera)
    clipped = motion
    if len(text) > limit:  # the motion keeps its first clauses (the move and its contact)
        room = limit - (len(text) - len(motion)) - 1
        clipped = _clip_clause(motion, max(80, room)).rstrip(" ,;")
        text = compose(clipped, [], "", redo, tight=True, tighter=True, short_cam=True)
    if len(text) > limit:
        text = compose(clipped, [], "", [], tight=True, tighter=True, short_cam=True)
    receipt = coverage(text, [], 1, 0)
    if len(text) > limit:
        receipt = {**receipt, "status": "FAIL", "failures": receipt["failures"] + [f"EXCHANGE_PROMPT_OVER:{len(text)}"]}
    if receipt["status"] != "PASS":
        raise ValueError(f"{uid}:" + ";".join(receipt["failures"]))
    return text, {"scene_chunk_coverage": receipt, "pictures": len(refs), "speakers": {},
                  "plates": ["MASTER"] if location_picture else [], "movement_exchange": {
                      "policy": EXCHANGE_POLICY, "chars": len(text), "kinds": kinds,
                      "start": block.get("exchange_start"), "masked": sorted(masks),
                      "mask_variant": sorted(c for c in masks if variants.get(c)),
                      **({"coverage": {"policy": COVERAGE_POLICY, "ladder": cov.get("ladder"),
                                       "pair": cov.get("pair"), "sides": cov.get("sides"),
                                       "handoff": cov.get("handoff")}} if cov else {})}}


def _segment_specs(specs: list[dict[str, Any]], shot_ids: list[str], wanted: list[str]) -> list[dict[str, Any]]:
    by_id = dict(zip(shot_ids, specs))
    return [by_id[s] for s in wanted if s in by_id]


#: a body place of a carried weapon beyond WORN_PART_EN (the knives at the belt, the gun at the calf: Mac line L03 E03)
_CARRIED_PART_EN = (("腰带", "belt"), ("腰", "waist"), ("小腿", "calf"), ("腿", "leg"), ("靴", "boot"), ("背", "back"),
                    ("肩", "shoulder"), ("怀", "chest"), ("袖", "sleeve"), ("腕", "wrist"), ("手", "hand"))


def _carried_part(place: str) -> str:
    m = WORN_PLACE.match(place)
    if m:
        return WORN_PART_EN.get(m.group("part"), "body")
    part = place.split(".", 1)[1] if "." in place else ""
    return next((en for zh, en in _CARRIED_PART_EN if zh in part), "body")


def _owner_of_place(place: str, zh_names: dict[str, str]) -> str:
    owner = _place_holder(place, zh_names)
    if owner or "." not in place:
        return owner
    head = place.split(".", 1)[0].strip()
    return next((cid for cid, name in zh_names.items() if name and head and name.split()[0] == head.split()[0]), "")


def _pid_core(pid: str) -> str:
    """PROP-KNIFE-1 / PROP-KNIFE-2 -> KNIFE (numbered copies of one kind of prop)."""
    return re.sub(r"-\d+$", "", re.sub(r"^(?:PROP|OBJ)-", "", str(pid)))


def _prop_word(pid: str, prop_names: dict[str, str]) -> str:
    """The prop's short English name without an ordinal ("first slender throwing knife" -> "slender throwing knife");
    a numbered copy without a name of its own takes its sibling's (PROP-KNIFE-2 <- PROP-KNIFE-1)."""
    name = _stateless(_noun_only(prop_names.get(pid) or ""))
    if not name:
        core = _pid_core(pid)
        name = next((_stateless(_noun_only(n)) for other, n in sorted(prop_names.items())
                     if other != pid and _pid_core(other) == core and n), "")
        if not name and core and not re.search(r"\d", core):
            name = core.split("-")[-1].lower()  # PROP-KNIFE -> knife
    return re.sub(r"\b(?:first|second|third|fourth|other|another)\s+", "", name, flags=re.I).strip()


def _plural(name: str, n: int) -> str:
    if n <= 1:
        return name
    if name.endswith("knife"):
        return name[:-5] + "knives"
    return name if name.endswith("s") else name + "s"


#: a prop place that says the thing does not exist yet / is not anywhere (白桃断刃「未断，仍在白桃佩剑上」)
_NOT_YET_PLACE = re.compile(r"^\s*(?:未|尚未|还没|没有|无|不在场|-|—)")


#: a weapon part doing the striking (剑尖一挑 / 刀锋劈下 / 枪尖刺入): a beat with one is never a mere object look
_WIELDED_STRIKE_ZH = re.compile(r"(?:剑|刀|刃|锋|尖|枪|鞭|扇)[^。；;]{0,8}(?:挑|劈|刺|砍|斩|削|割|扫|戳|抽)")


def _long_take_weapons(specs: list[dict[str, Any]], prop_names: dict[str, str], zh_names: dict[str, str],
                       label_of: Callable[[str], str], owners: set[str] | None = None
                       ) -> tuple[dict[str, list[str]], list[tuple[str, str]]]:
    """({character_id: WEAPON LOCK clauses}, [(weapon words, owner label)]) from the props' places over every shot of
    the unit (start then end state): what each hand holds (the first holder owns it) and every weapon carried on a
    body (a sword at the waist, knives at the belt) -- a weapon drawn or thrown later in the take is the same one.

    LONG_TAKE_LOOSE_WEAPONS_V1 (Mac line L02 E06 VU-002): a weapon lying loose at the take's first frame (on the
    ground, in the air) that moves in the take is counted too -- as the hand's weapon once someone picks it up
    mid-take ("empty-handed at first"), else as a loose one (kicked up, flung into a pillar) -- and while such a
    weapon is in play nobody's free hand is locked "empty" (the opponent catches the kicked-up saber with his left
    palm).  A dropped weapon that stays where it lies changes nothing."""
    held: dict[str, dict[str, Any]] = {}
    carried: dict[str, dict[str, str]] = {}
    loose: dict[str, str] = {}
    seen: set[str] = set()
    for at, spec in enumerate(specs):
        state = ((spec.get("continuity") or {}).get("state") or {})
        for side in ("start", "end"):
            snap = state.get(side) if isinstance(state.get(side), dict) else {}
            props = snap.get("props") if isinstance(snap.get("props"), dict) else {}
            for pid, st in props.items():
                st = st if isinstance(st, dict) else {}
                pid = str(pid)
                if pid in held or pid in carried:
                    continue
                holder = str(st.get("holder") or "")
                place = str(st.get("place") or "")
                # LONG_TAKE_WEAPON_STATE_V1 (Mac line L01 E02 VU-001, 2026-12-09): an empty state (the ledger did not
                # place the sword in 白桃's 双手 for the first shots) is unknown, not "loose" -- it made the lock say
                # "empty-handed at first, then ... once picked up" for a sword she holds from frame 0; and a piece
                # that does not exist yet (白桃断刃 「未断」) is no second weapon lying in the room at the start
                if not holder and not place:
                    continue
                if not holder and _NOT_YET_PLACE.match(place):
                    continue
                if owners is not None and holder and holder not in owners:
                    seen.add(pid)
                    continue  # a weapon of someone outside the take (the faces of this call) is not counted
                if holder.startswith("CHAR-"):
                    held[pid] = {"owner": holder, "hand": PROP_HAND_EN.get(str(st.get("hand") or ""), "hand"),
                                 "late": pid in seen}
                    loose.pop(pid, None)
                    seen.add(pid)
                    continue
                if pid in seen:
                    continue  # seen loose before: stays loose unless a hand takes it
                seen.add(pid)
                owner = _owner_of_place(place, zh_names)
                if owners is not None and owner and owner not in owners:
                    continue  # on the body of someone outside the take
                part = _carried_part(place) if owner else ""
                if owner and part != "face":
                    carried[pid] = {"owner": owner, "part": part}
                elif not owner and place and "." not in place and at == 0 and side == "start":
                    loose[pid] = place  # on the ground / in the air / stuck in the set
    locks: dict[str, list[str]] = {}
    counts: dict[tuple[str, str], int] = {}
    hands: dict[str, set[str]] = {}
    for pid, row in held.items():
        name = _prop_word(pid, prop_names) or "prop"
        if row["late"]:
            locks.setdefault(row["owner"], []).append(f"empty-handed at first, then strictly ONE {name} in the "
                                                      f"{row['hand']} once picked up")
        else:
            locks.setdefault(row["owner"], []).append(f"strictly ONE {name} in the {row['hand']}")
        hands.setdefault(row["owner"], set()).add(row["hand"])
        if WEAPON_WORDS.search(name):
            counts[(name, row["owner"])] = counts.get((name, row["owner"]), 0) + 1
    carried_by: dict[tuple[str, str, str], int] = {}
    for pid, row in carried.items():
        name = _prop_word(pid, prop_names)
        if name and WEAPON_WORDS.search(name):
            key = (name, row["owner"], row["part"])
            carried_by[key] = carried_by.get(key, 0) + 1
            counts[(name, row["owner"])] = counts.get((name, row["owner"]), 0) + 1
    for (name, owner, part), n in carried_by.items():
        locks.setdefault(owner, []).append(f"{_COUNT_WORDS.get(n, str(n))} {_plural(name, n)} at the {part}, the "
                                           + ("same ones" if n > 1 else "same one") + " once drawn")
    moved = {pid for pid, place in loose.items()  # a loose weapon that stays put (a dropped blade) plays no part
             if any(isinstance(((((sp.get("continuity") or {}).get("state") or {}).get(side) or {}).get("props") or {})
                               .get(pid), dict)
                    and str(((((sp.get("continuity") or {}).get("state") or {}).get(side) or {}).get("props") or {})
                            [pid].get("place") or "") != place
                    for sp in specs for side in ("start", "end"))}
    loose_weapons = [n for n in (_prop_word(pid, prop_names) for pid in loose if pid in moved)
                     if n and WEAPON_WORDS.search(n)]
    for name in loose_weapons:
        counts[(name, "")] = counts.get((name, ""), 0) + 1
    free_grab = bool(loose_weapons) or any(row["late"] for row in held.values())
    # a two-handed grip the writer wrote (「双手握着白桃佩剑」, Mac line L01 E02 VU-001) never gets "left hand empty"
    two_handed = {cid for cid, name in (zh_names or {}).items() if name and any(
        re.search(re.escape(name) + r"[^。；;]{0,6}(?:双手|两手)", str((sp.get("action") or {}).get("primary_action") or ""))
        for sp in specs)}
    for owner, used in hands.items():
        if "both hands" in used or free_grab or owner in two_handed:
            continue
        if used == {"right hand"}:
            locks[owner].append("left hand empty")
        elif used == {"left hand"}:
            locks[owner].append("right hand empty")
    weapons = [(f"{_COUNT_WORDS.get(n, str(n))} {_plural(name, n)}", label_of(owner) if owner else "")
               for (name, owner), n in counts.items()]
    return locks, weapons


def _render_long_take(*, uid: str, unit: dict[str, Any], plan: dict[str, Any], block: dict[str, Any],
                      specs: list[dict[str, Any]], english: dict[str, Any], labels: dict[str, str],
                      character_lines: list[str], setting: str, location_tail: str, light: str, redo: list[str],
                      cov: dict[str, Any], label_of: Callable[[str], str], zh_names: dict[str, str],
                      prop_names: dict[str, str], creatures: dict[str, Any], module: Any,
                      receipt_base: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """LONG_TAKE_FIGHT_V1 prompt (lab B15 + the intern benchmark's opening and weapon lock): the opening sentence and
    "Use <Picture 1> ONCE", one continuous take from one camera (medium-wide, side-on, both fighters in frame, never
    small), one line per character with its WEAPON LOCK, the STRICT N-WEAPON RULE, the room, then contiguous
    ``[Xs-Ys]`` segments -- one move, one camera move (dolly / follow / push-in), the consequence, a sound and the
    Handoff each -- and the motion / sound tail.  No editing word anywhere."""
    lt = block[LONG_TAKE_FIELD]
    seconds = int(unit.get("duration_seconds") or block.get("request_seconds") or 0)
    shot_ids = [str(s) for s in block.get("shot_ids") or []]
    take = 0
    try:
        take = max(0, int(unit.get(LONG_TAKE_TAKE_FIELD) or 0))
    except (TypeError, ValueError):
        take = 0
    words = LONG_TAKE_CAMERA_WORDS[take % len(LONG_TAKE_CAMERA_WORDS)]
    segments = [dict(s) for s in lt["segments"]]
    timing = long_take_timing(segments, take)
    beats_en = english.get("beats") or []
    pair = [c for c in (cov.get("pair") or []) if c] if cov else []
    if not pair:
        pair = exchange_pair([{"prompt_spec": s, "shot_id": sid} for sid, s in zip(shot_ids, specs)])
    a_id = pair[0] if pair else ""
    b_id = pair[1] if len(pair) > 1 else ""
    a, b = (label_of(a_id) if a_id else "the fighters"), (label_of(b_id) if b_id else "")
    both = _names([a, b])
    sides = (cov.get("sides") if isinstance(cov.get("sides"), dict) else {}) if cov else {}
    left = next((c for c, s in sides.items() if s == SIDE_LEFT), "")
    right = next((c for c, s in sides.items() if s == SIDE_RIGHT), "")
    all_kinds: list[str] = []
    seg_lines: list[str] = []
    rendered: list[dict[str, Any]] = []
    first_props = {}
    for spec in specs:
        start = (((spec.get("continuity") or {}).get("state") or {}).get("start") or {})
        for pid, st in ((start.get("props") or {}) if isinstance(start.get("props"), dict) else {}).items():
            first_props.setdefault(str(pid), st if isinstance(st, dict) else {})
    beast = bool(set(pair) & set(creatures))  # a creature in the fight: its whole body fits the frame
    for seg, (t0, t1) in zip(segments, timing):
        kind_label = seg.get("kind")
        seg_specs = _segment_specs(specs, shot_ids, [str(s) for s in seg.get("shot_ids") or []])
        stamp_ = f"[{t0}s-{t1}s] "
        if kind_label == SEGMENT_OPEN:
            line = (f"{stamp_}From <Picture 1> {both or a} are already in motion, {a} pressing straight into the "
                    f"first attack" + (f" on {b}" if b else "") + f"; the camera {words['ease']} from the side. "
                    "Handoff: the first attack is already under way.")
            seg_lines.append(line)
            rendered.append({"kind": kind_label, "t0": t0, "t1": t1})
            continue
        if kind_label == SEGMENT_CLOSE:
            # LONG_TAKE_CLOSE_RESULT_V1 (Mac line L01 E02 VU-001, 2026-12-09): the close used to force "a close two-shot
            # of Bai Tao and the beast" right after Bai Tao was hurled out of the fight -- it undid the written
            # result.  The close stays on where the last move left everyone; nobody comes back into frame for it.
            line = (f"{stamp_}The last move carries through to its result, breathing hard and weight still shifting; "
                    f"the camera {words['push']} on where that move left them, dust still drifting in the light; "
                    "whoever the move threw or drove out of frame stays out of it. Handoff: the take ends on that "
                    "result, still moving.")
            seg_lines.append(line)
            rendered.append({"kind": kind_label, "t0": t0, "t1": t1})
            continue
        # BEAT: the writer's move(s) of this exchange as one motion
        moves: list[str] = []
        zh_text: list[str] = []
        for spec in seg_specs:
            action = spec.get("action") or {}
            perf = action.get("performance") or {}
            pos = specs.index(spec)
            beat = beats_en[pos] if pos < len(beats_en) and isinstance(beats_en[pos], dict) else {}
            act = _en(perf.get("business_en")) or _en(action.get("action_en")) or _en(action.get("business_en")) or \
                _en(beat.get("primary_action"))
            if act and not _FILLER.search(act):
                moves.append(_no_inner(_no_then(act)).rstrip("."))
            zh_text.append(" ".join(str(action.get(k) or "") for k in ("primary_action", "completion_state")))
        for i, move in enumerate(moves[1:], 1):
            if re.match(r"^(?:The|A|An|His|Her|Their|Its|Both|Each|They|He|She)\b", move):
                moves[i] = move[:1].lower() + move[1:]
        motion = _no_cut_words("; ".join(m for m in moves if m) or f"{a} and {b} trade one fast exchange")
        zh = " ".join(zh_text)
        blob = f"{zh} {motion}"
        kinds: list[str] = []
        if module is not None:
            try:
                kinds = list(module.classify(zh if _CJK.search(zh) else motion, fight=True))
            except Exception:  # noqa: BLE001
                kinds = []
        all_kinds += [k for k in kinds if k not in all_kinds]
        impact = [k for k in kinds if module is not None and k in module.IMPACT_KINDS]
        fires = bool(FIRING.search(blob))
        kind = ("firearm" if fires and "firearm" in impact else "thrown" if "thrown" in impact else
                impact[0] if impact else kinds[0] if kinds else "hand")
        seg_pair = exchange_pair([{"prompt_spec": s, "shot_id": ""} for s in seg_specs]) or pair
        if kind == "beast" and len(seg_pair) > 1 and seg_pair[0] not in creatures and seg_pair[1] in creatures:
            seg_pair = [seg_pair[1], seg_pair[0]]  # the creature's arc starts at the creature
        sa = label_of(seg_pair[0]) if seg_pair else a
        sb = label_of(seg_pair[1]) if len(seg_pair) > 1 else (b if sa != b else a)
        owned = [prop_names.get(pid, pid) for pid, st in first_props.items()
                 if str(st.get("holder") or "") == (seg_pair[0] if seg_pair else a_id)]
        armed = _owns(owned, GUN_WORDS if kind == "firearm" else BLADE_WORDS if kind == "blade" else None)
        hit = False
        if module is not None:
            try:
                hit = bool(module.has_hit(zh or motion))
            except Exception:  # noqa: BLE001
                hit = False
        # LONG_TAKE_OBJECT_BEAT_V1 (Mac line L01 E02 VU-001 4-7 s): 「半截亮银断刃直插在黑石缝里…」 names nobody -- it is a
        # look at the result, but it got "the camera follows the move from Bai Tao into the beast; the blade lands
        # hard ... jolts through both bodies", a new strike.  A beat whose written action names no person and no
        # creature is an object beat: the camera closes on it, nobody strikes.
        names = [n for n in zh_names.values() if n] + [str(r.get(k) or "") for r in creatures.values()
                                                       if isinstance(r, dict) for k in ("prop", "name") if r.get(k)]
        aliases = [str(a_) for r in creatures.values() if isinstance(r, dict) for a_ in (r.get("aliases") or [])]
        # the writer's short name of a creature is the tail of its card name (禁地守门魔物 -> 魔物 / 守门魔物)
        aliases += [str(r.get("prop") or "")[-k:] for r in creatures.values() if isinstance(r, dict)
                    for k in (2, 3, 4) if len(str(r.get("prop") or "")) > k]
        own_zh = " ".join(str((sp.get("action") or {}).get("primary_action") or "") for sp in seg_specs)
        # ... unless a wielded weapon strikes in it (Mac line L02 E06 VU-005 「剑尖越过刀身往上一挑，挑断面具系结…」:
        # the sword cutting the mask ties is the climax strike, its wielder only implied)
        if (_CJK.search(own_zh) and not any(n and n in own_zh for n in names + aliases)
                and not _WIELDED_STRIKE_ZH.search(own_zh)):
            result = written_result(seg_specs)
            line = (f"{stamp_}{_sentence(motion)} The camera {words['push']} on it for a short close look; nobody "
                    f"strikes in this moment. Handoff: {(result or 'the fight goes straight on').rstrip('.')}.")
            seg_lines.append(_no_cut_words(line) if LONG_TAKE_CUT_WORDS.search(line) else line)
            rendered.append({"kind": kind_label, "t0": t0, "t1": t1, "shot_ids": seg.get("shot_ids"),
                             "move_kind": "object", "push_in": True})
            continue
        beast = beast or kind == "beast"
        small = _small_thing(blob)
        written_spell = kind in SPELL_KINDS and len(motion) >= 40 and bool(moves)  # SPELL_WRITTEN_PATH_V1
        camera = (f"the camera {words['follow']} the light along the path written above, keeping "
                  f"{_names([sa, sb]) if sb else sa} in frame" if written_spell else
                  long_take_camera(kind, sa, sb, fires=fires, armed=armed, small=small, hit=hit, words=words))
        consequence = [w for rx, w in DEBRIS_EN if rx.search(blob) and not re.search(w.split()[0].rstrip("s"),
                                                                                     motion, re.I)][:1]
        # SPELL_WRITTEN_PATH_V1 (Mac line L01 E02 VU-007, 2026-12-09): a spell beat the writer spelled out (the star
        # closing, six pillars rising) plays its own words -- the generic source -> path sentence and consequence
        # re-drew the ground lines from Ling Yao in the pillar stage.  The template stays only for a bare spell beat.
        if not consequence and kind in CONSEQUENCE_EN and not written_spell:
            consequence = [kind_consequence(kind, blob)]
        spell = ""
        if kind in SPELL_KINDS and not written_spell:  # source -> path -> impact inside the one segment
            spell = " " + spell_path_sentence(kind, sa, sb or "its target")
        sound = SOUND_HINT.get("firearm_aim" if kind == "firearm" and not fires else kind, "a heavy thud")
        result = written_result(seg_specs)
        handoff = result or "both keep moving straight into the next exchange"
        line = (f"{stamp_}{_sentence(motion)}{spell} {_sentence(camera)} "
                + (_sentence(f"{consequence[0]}, with {sound}") if consequence else _sentence(f"With {sound}"))
                + f" Handoff: {handoff.rstrip('.')}.")
        seg_lines.append(_no_cut_words(line) if LONG_TAKE_CUT_WORDS.search(line) else line)
        rendered.append({"kind": kind_label, "t0": t0, "t1": t1, "shot_ids": seg.get("shot_ids"), "move_kind": kind,
                         "push_in": bool(small), **({"spell": True} if spell or written_spell else {})})
    # (2) one take, one camera: medium-wide, side-on, both in frame, never small (lab C's 18 mm wide shrank them)
    if beast:  # the creature many times human size: its whole body and its opponent, still never tiny figures
        who = f"medium-wide side-on framing wide enough for the creature's whole body, {both} both in frame"
    else:
        who = "medium-wide side-on framing, " + (f"{both} both in frame from head to knees" if b
                                                  else f"{a} from head to knees")
    framing = (f"One continuous {seconds}-second take starting on <Picture 1> as its very first frame, filmed by one "
               f"single camera that stays with the fight the whole time: {who}, close to the camera, never small in "
               "frame; nobody looks at the camera.")
    present = set(pair)
    for spec in specs:
        present |= {str(r.get("character_id") or "") for r in spec.get("cast") or [] if isinstance(r, dict)}
    if left and right and left in present and right in present:
        framing += f" {label_of(left)} stays on the left of frame, {label_of(right)} on the right."
    locks, weapons = _long_take_weapons(specs, prop_names, zh_names, label_of,
                                        owners=set(labels) | set(creatures))
    lines_out: list[str] = []
    for line in character_lines:
        owner = next((cid for cid, lab in labels.items() if line.startswith(f"{lab} (face from")), "")
        if owner:
            lock = locks.get(owner) or ["bare hands, no weapon"]
            line = f"{line.rstrip('.')}. WEAPON LOCK: {'; '.join(lock)}."
        lines_out.append(line)
    spell_any = bool(set(all_kinds) & SPELL_KINDS)
    place = f"Setting: {setting}" + (f", {light}" if light else "") + location_tail
    body = ([LONG_TAKE_OPENER.format(n=seconds), framing] + lines_out + [weapon_rule(weapons, spell_any), place]
            + seg_lines + [_sentence(n) for n in redo] + [LONG_TAKE_MOTION, exchange_sound(all_kinds)])
    # a registry id never reaches the provider (scrubbed line by line: the segments keep their own lines)
    text = "\n".join(scrub_machine_ids(b_) if _MACHINE_ID_EN.search(b_) else b_ for b_ in body if b_)
    failures = long_take_text_failures(text, seconds)
    receipt = coverage(text, [], 1, 0)
    if failures:
        receipt = {**receipt, "status": "FAIL", "failures": list(receipt.get("failures") or []) + failures}
    if receipt["status"] != "PASS":
        raise ValueError(f"{uid}:" + ";".join(receipt["failures"]))
    return text, {"scene_chunk_coverage": receipt, "pictures": receipt_base.get("pictures"), "speakers": {},
                  "plates": receipt_base.get("plates") or [], "movement_exchange": {
                      "policy": EXCHANGE_POLICY, "chars": len(text), "kinds": all_kinds,
                      "start": receipt_base.get("start"), "masked": receipt_base.get("masked") or [],
                      "mask_variant": receipt_base.get("mask_variant") or [],
                      **({"coverage": {"policy": COVERAGE_POLICY, "ladder": cov.get("ladder"), "pair": cov.get("pair"),
                                       "sides": cov.get("sides"), "handoff": cov.get("handoff")}} if cov else {})},
                  LONG_TAKE_FIELD: {"policy": LONG_TAKE_POLICY, "take": take, "seconds": seconds,
                                    "segments": rendered, "weapons": [w for w, _ in weapons]}}
