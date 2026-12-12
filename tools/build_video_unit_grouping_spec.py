#!/usr/bin/env python3
"""Build semantic, scene-local video units from an editorial-shot manifest."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
from pathlib import Path
from typing import Any

try:
    from tools import speaking_unit_duration as _sud
except ModuleNotFoundError:  # pragma: no cover - flat sys.path deployments
    import speaking_unit_duration as _sud  # type: ignore


ROOT = Path(__file__).resolve().parents[1]
MAX_BEATS_PER_UNIT: int | None = 3


def scene_key(shot: dict[str, Any]) -> str:
    if shot.get("scene_id"):
        return str(shot["scene_id"])
    match = re.match(r"E\d+-(S\d+)-", str(shot.get("shot_id") or ""), re.I)
    if match:
        return match.group(1).upper()
    prompt = shot.get("prompt_spec") or {}
    space = prompt.get("space") or {}
    return "|".join(str(value) for value in (space.get("global"), space.get("location")))


def _unit_duration_policy() -> tuple[float, float, float, float]:
    """(hard_min, preferred_min, preferred_max, hard_max) in seconds.

    Defaults are the ROGER-20260825 policy (3 / 5 / 8 / 12).  nalu e16 (Roger 2026-09-13,
    SUPERVISOR_ORDERS seq=7 PACING_E02_PLUS): a production line may narrow the window with
    QINGSHAN_UNIT_PREFERRED_SECONDS="4,6", QINGSHAN_UNIT_MAX_SECONDS="7" and
    QINGSHAN_UNIT_MIN_SECONDS="4" (= the SD2 request floor, so no authored unit is padded)."""
    pref = os.environ.get("QINGSHAN_UNIT_PREFERRED_SECONDS", "5,8")
    try:
        pmin, pmax = (float(x) for x in pref.split(","))
    except ValueError:
        pmin, pmax = 5.0, 8.0
    hmax = float(os.environ.get("QINGSHAN_UNIT_MAX_SECONDS", "12") or 12)
    hmin = float(os.environ.get("QINGSHAN_UNIT_MIN_SECONDS", "3") or 3)
    return min(hmin, pmin), pmin, pmax, max(hmax, pmax)


def duration_cost(duration: float) -> float:
    hmin, pmin, pmax, hmax = _unit_duration_policy()
    if pmin <= duration <= pmax:
        return 1.0
    if hmin <= duration < pmin:
        return 4.0 + (pmin - duration)
    if pmax < duration <= hmax:
        return 3.0 + (duration - pmax)
    return 1000.0


# CAMERA_GRAMMAR_V1 (line owner 2026-10-22, tightened 2026-10-26, monologue groups 2026-11-01): every authored
# cut is a unit boundary (authored_cut), a speaking unit holds only on-screen lines of ONE speaker -- a single line,
# or that speaker's consecutive lines in one unchanged locked setup grouped up to 12 s (monologue_continues) -- and
# no unit shows more than two distinct visible subjects, so the provider never performs a scripted cut on its own.
# Only an authored continuous take (or an unauthored boundary with unchanged cast) shares a unit.
CUT_MODES = {"MOTIVATED_CUT", "REACTION_CUT", "MATCH_CUT", "HARD_CUT"}
MAX_VISIBLE_SUBJECTS = 2
PROVIDER_MAX_SECONDS = 15.0  # MiniMax-H3 / SD2 request window (video_execution_plan_compiler)
MULTI_SHOT_MAX_SECONDS = 8.0


def cut_grammar_active(manifest: dict[str, Any]) -> bool:
    """The editorial manifest of a CAMERA_GRAMMAR_V1 contract (build_nalu_preproduction.build_editorial)."""
    if str(manifest.get("camera_grammar_policy") or "").upper() == "CAMERA_GRAMMAR_V1":
        return True
    return any(((shot.get("prompt_spec") or {}).get("camera_plan") or {}).get("camera_grammar") == "CAMERA_GRAMMAR_V1"
               for shot in manifest.get("shots") or [])


def provider_min_seconds(model: str | None) -> float:
    """Shortest provider request.  Only CAMERA_GRAMMAR_V1 plans call this.  MiniMax-H3 was 3 s on Giggle;
    the HopsAPI router (owner 2026-10-29) accepts integer 4-15 s, so every stamped unit -- speaking units
    4-5 s, silent inserts -- is at least 4 s (a shorter authored shot is PROVIDER_MINIMUM_PADDED to 4 s and
    the S7 head/tail trim removes the handle).  The floor is one knob, tools/h3_limits.py (default 4; the owner
    lowers it to 2 when the router accepts it)."""
    try:
        from tools import h3_limits as _limits  # noqa: PLC0415
    except ModuleNotFoundError:  # pragma: no cover - flat sys.path deployments
        import h3_limits as _limits  # type: ignore  # noqa: PLC0415
    # the grouping floor (unit_floor_seconds), not the provider minimum: H3 taking 2 s must not regroup LEGACY
    # units into 2 s pieces; only director short units (short_unit_minimum) are requested shorter
    return float(_limits.unit_floor_seconds())


def short_unit_minimum(group: list[dict[str, Any]]) -> float | None:
    """A lone silent shot the BILI_V1 director pass timed as a short reaction / insert (prompt_spec.director.short_unit,
    written only when H3 accepts <= 2 s): its own provider minimum (h3_limits.min_unit_seconds).  Otherwise None."""
    if len(group) != 1:
        return None
    shot = group[0]
    director = (shot.get("prompt_spec") or {}).get("director")
    marked = isinstance(shot.get("director_short_unit"), dict) or (
        isinstance(director, dict) and isinstance(director.get("short_unit"), dict))
    if not marked or on_screen_speaking(shot):
        return None
    try:
        from tools import h3_limits as _limits  # noqa: PLC0415
    except ModuleNotFoundError:  # pragma: no cover - flat sys.path deployments
        import h3_limits as _limits  # type: ignore  # noqa: PLC0415
    minimum = float(_limits.min_unit_seconds())
    return minimum if minimum < float(_limits.unit_floor_seconds()) else None


def visible_subjects(shot: dict[str, Any]) -> set[str]:
    if isinstance(shot.get("visible_subject_ids"), list):
        return {str(value) for value in shot["visible_subject_ids"] if value}
    return {str(row.get("character_id") or row.get("character") or "")
            for row in (shot.get("prompt_spec") or {}).get("cast") or []
            if (row.get("character_id") or row.get("character"))
            and str(row.get("face_visibility") or "") != "OFFSCREEN_VOICE_ONLY"}


#: close scales: an empty frame at one of these is an insert of a thing, not an empty room a person walks into
_INSERT_SCALES = {"EXTREME_CLOSE_UP", "ECU", "CLOSE_UP", "CU", "MEDIUM_CLOSE_UP", "MCU", "INSERT"}


def _faces_shown(shot: dict[str, Any]) -> bool:
    """Someone's face can be in frame (a cast member that is neither offscreen nor a face-out-of-frame part)."""
    for row in (shot.get("prompt_spec") or {}).get("cast") or []:
        value = str((row or {}).get("face_visibility") or "").upper()
        if not (row or {}).get("character_id") and not (row or {}).get("character"):
            continue
        if value == "OFFSCREEN_VOICE_ONLY" or value.endswith("FACE_OUT_OF_FRAME") or (
                value.endswith("_ONLY") and not value.startswith("BACK")):
            continue
        return True
    return False


def insert_shot(shot: dict[str, Any]) -> bool:
    """A shot with no face in frame that shows a thing: a CONTINUITY_V1 point-of-view insert
    (continuity.key_moment.role POV_INSERT), an INSERT beat, or an empty cast at a close scale.  A hands-only member
    (PARTIAL_BODY_INSERT_V1: the fingertip on the mark) keeps it an insert."""
    if _faces_shown(shot):
        return False
    if visible_subjects(shot) and not ((shot.get("prompt_spec") or {}).get("continuity") or {}).get(
            "key_moment", {}).get("role") == "POV_INSERT" and str(
            (shot.get("prompt_spec") or {}).get("beat_role") or "").upper() != "INSERT":
        return False
    spec = shot.get("prompt_spec") or {}
    cont = spec.get("continuity") if isinstance(spec.get("continuity"), dict) else {}
    if (cont.get("key_moment") or {}).get("role") == "POV_INSERT" or str(spec.get("beat_role") or "").upper() == "INSERT":
        return True
    scale = str((spec.get("camera_plan") or {}).get("shot_scale") or shot.get("shot_size") or "").upper()
    return scale in _INSERT_SCALES


def insert_with_people(group: list[dict[str, Any]]) -> bool:
    """INSERT_OWN_UNIT_V1 (焚骨宴 E10-VU-014, 2026-12-11): an empty-frame insert never shares a unit with a shot that
    shows a person.  One unit is one fixed-camera take that starts on the FIRST shot's keyframe: the insert's frame
    has nobody in it, so a following reaction's person can neither be in <Picture 1> nor appear without a cut (the
    unit asked for "Ashi facing the camera" in the first frame of an object close-up)."""
    return len(group) > 1 and any(insert_shot(s) for s in group) and any(_faces_shown(s) for s in group)


def authored_cut(shot: dict[str, Any]) -> bool:
    """CAMERA_GRAMMAR_V1 (line owner 2026-10-26, lab Holmes E05): an explicitly authored cut into ``shot``
    (MOTIVATED_CUT / REACTION_CUT / MATCH_CUT / HARD_CUT or any other ``*_CUT`` mode) is always a unit
    boundary, whatever the cast: one unit is one fixed-camera take.  Same-take modes (CONTINUOUS_ACTION,
    CAMERA_REFRAME, PAN_REVEAL, OCCLUSION_REVEAL) and an unauthored (empty) mode may still share a unit."""
    mode = str(shot.get("incoming_transition_mode") or "").strip().upper()
    return mode in CUT_MODES or mode.endswith("_CUT")


def on_screen_speaking(shot: dict[str, Any]) -> bool:
    """A spoken line whose speaker is on screen (an OFFSCREEN_VOICE_ONLY speaker does not count; the same
    rule as build_nalu_preproduction._speaking_shot_duration)."""
    spec = shot.get("prompt_spec") or {}
    if not str(spec.get("dialogue") or shot.get("dialogue") or "").strip():
        return False
    role = spec.get("role_semantic_disambiguation") or {}
    speaker = str(role.get("lip_owner_id") or role.get("dialogue_speaker_id") or "")
    offscreen = {str(m.get("character_id") or "") for m in spec.get("cast") or []
                 if str(m.get("face_visibility") or "") == "OFFSCREEN_VOICE_ONLY"}
    return not (speaker and speaker in offscreen)


#: a speaking unit runs one short line, at most this long (tools/speaking_unit_duration.MAX_SECONDS)
SPEAKING_UNIT_MAX_SECONDS = float(_sud.MAX_SECONDS)
#: one speaker's consecutive lines group into one take up to this long (owner 2026-11-01, lab E12 long take)
MONOLOGUE_GROUP_MAX_SECONDS = float(_sud.GROUP_MAX_SECONDS)


def speaker_id(shot: dict[str, Any]) -> str:
    """The on-screen speaker of a shot's line (lip owner, else dialogue speaker id, else the ``Name：`` prefix)."""
    spec = shot.get("prompt_spec") or {}
    role = spec.get("role_semantic_disambiguation") or {}
    value = str(role.get("lip_owner_id") or role.get("dialogue_speaker_id") or "").strip()
    if value:
        return value
    raw = str(spec.get("dialogue") or shot.get("dialogue") or "").strip()
    return raw.partition("：")[0].strip() if "：" in raw else ""


def monologue_continues(previous: dict[str, Any], shot: dict[str, Any]) -> bool:
    """CAMERA_GRAMMAR_V1 (owner 2026-11-01, lab E12: one continuous 12-14 s take of a speaker's consecutive lines
    played far better than one shot per line): ``shot`` continues ``previous``'s take when both carry an on-screen
    line of the same speaker, the cast is unchanged, no cut is authored between them and both keep the same
    locked camera setup (tools/speaking_unit_duration.setup_key).  Anything else is a unit boundary."""
    if not (on_screen_speaking(previous) and on_screen_speaking(shot)):
        return False
    if authored_cut(shot) or visible_subjects(previous) != visible_subjects(shot):
        return False
    who = speaker_id(previous)
    if not who or who != speaker_id(shot):
        return False
    plans = [(s.get("prompt_spec") or {}).get("camera_plan") or {} for s in (previous, shot)]
    return all(_sud.locked_setup(p) for p in plans) and _sud.setup_key(plans[0]) == _sud.setup_key(plans[1])


def cast_changing_cut(previous: dict[str, Any], shot: dict[str, Any]) -> bool:
    """An authored (or unauthored) cut into a shot whose visible cast differs from the previous shot's."""
    if visible_subjects(previous) == visible_subjects(shot):
        return False
    mode = str(shot.get("incoming_transition_mode") or "").strip().upper()
    return not mode or mode in CUT_MODES


def cut_grammar_target(model: str | None) -> tuple[float, float, float]:
    """(preferred_min, preferred_max, multi_shot_max): the line's preferred window clamped to floor-8 s."""
    _hmin, pmin, pmax, hmax = _unit_duration_policy()
    floor = provider_min_seconds(model)
    target_min = max(floor, min(pmin, floor))  # = the provider floor (4 s today, tools/h3_limits.py)
    target_max = max(target_min, min(pmax, MULTI_SHOT_MAX_SECONDS))
    return target_min, target_max, max(target_max, min(hmax, MULTI_SHOT_MAX_SECONDS))


def _cut_grammar_cost(duration: float, shot_count: int, internal_cuts: int, model: str | None,
                      monologue: bool = False) -> float:
    provider_min = provider_min_seconds(model)
    if monologue:  # one speaker's lines in one take (<= MONOLOGUE_GROUP_MAX_SECONDS): one unit is the goal
        return 1.0
    target_min, target_max, multi_max = cut_grammar_target(model)
    cost = 20.0 * internal_cuts
    if shot_count > 1 and duration > multi_max:
        cost += 100.0 + duration  # only when a sub-minimum shot leaves no other choice
    if duration < provider_min:
        return cost + 10.0 + provider_min - duration  # padded to the provider minimum; cheaper than a cut
    if duration < target_min:
        return cost + 4.0 + (target_min - duration)
    if duration > target_max and shot_count > 1:
        return cost + 3.0 + (duration - target_max)
    return cost + 1.0  # an authored single shot may run to the provider maximum


def _dialogue_speaker(shot: dict[str, Any]) -> str:
    raw = str(
        (shot.get("prompt_spec") or {}).get("dialogue")
        or shot.get("dialogue")
        or ""
    ).strip()
    if not raw:
        return ""
    speaker, separator, words = raw.partition("：")
    if not separator or not speaker.strip() or not words.strip():
        raise ValueError(f"dialogue must use speaker：text format: {raw}")
    return speaker.strip()


def _group_camera_direction(group: list[dict[str, Any]]) -> str | None:
    """Predict the motion_direction derive_camera_plan will assign this group,
    without running full semantic derivation.

    Only a director-authored explicit camera_plan on the first shot is
    predictable here (derive_camera_plan returns it verbatim). A group whose
    first shot has no explicit camera_plan returns None: semantic derivation
    decides later and already alternates its own choice against
    previous_dynamic_direction, so it needs no additional grouping-time
    accounting.
    """
    explicit = (group[0].get("prompt_spec") or {}).get("camera_plan")
    if not explicit or explicit.get("camera_grammar") == "CAMERA_GRAMMAR_V1":
        return None  # CAMERA_GRAMMAR_V1 plans are exempt from the direction caps
    direction = str(explicit.get("motion_direction") or "")
    return direction if direction and direction != "NONE" else None


def partition_scene(
    shots: list[dict[str, Any]], *, model: str | None = None,
    recent_directions: list[str] | None = None, cut_grammar: bool = False,
) -> list[list[dict[str, Any]]]:
    """Partition by duration, continuity, native-dialogue isolation, and camera rhythm.

    MiniMax-H3 speaker changes are hard paid-task boundaries. Its image,
    speaker and audio references have independent ordinal namespaces, so one
    H3 task must never ask the provider to switch the speaking identity. SD2
    retains its existing grouping behavior.

    ``recent_directions`` carries the trailing (up to 4) director-authored
    motion_direction values already placed by earlier scenes in this episode,
    so a scene boundary does not reset camera-rhythm accounting. A candidate
    group whose predicted direction (see _group_camera_direction) would
    repeat the immediately preceding direction, or would make any direction
    appear more than twice within its trailing 5-unit window, is rejected —
    mirroring tools/grouped_camera_contract.validate_camera_sequence exactly,
    but at grouping time instead of as a late validation failure.

    Camera rhythm is a preference, never a reason a scene fails to partition:
    if no duration-valid partition also satisfies it, this retries once with
    the camera constraint dropped, so duration/beat/dialogue feasibility
    (the pre-existing hard requirements) always wins.
    """
    if cut_grammar:
        return _partition_scene(shots, model=model, recent_directions=None, enforce_camera=False,
                                cut_grammar=True)
    try:
        return _partition_scene(shots, model=model, recent_directions=recent_directions,
                                enforce_camera=True)
    except ValueError:
        return _partition_scene(shots, model=model, recent_directions=recent_directions,
                                enforce_camera=False)


def _partition_scene(
    shots: list[dict[str, Any]], *, model: str | None, recent_directions: list[str] | None,
    enforce_camera: bool, cut_grammar: bool = False,
) -> list[list[dict[str, Any]]]:
    count = len(shots)
    seed_tail = list(recent_directions or [])[-4:]
    best: list[tuple[float, list[list[dict[str, Any]]], list[str]] | None] = [None] * (count + 1)
    best[0] = (0.0, [], seed_tail)
    h3 = str(model or "").strip().lower() in {"minimax-h3", "h3"}
    max_duration = PROVIDER_MAX_SECONDS if cut_grammar else 12
    for end in range(1, count + 1):
        duration = 0.0
        dialogue_count = 0
        dialogue_speakers: set[str] = set()
        subjects: set[str] = set()
        internal_cuts = 0
        speaking = False
        monologue = False
        for start in range(end - 1, -1, -1):
            duration = round(duration + float(shots[start]["duration_seconds"]), 6)
            prompt_spec = shots[start].get("prompt_spec") or {}
            dialogue_count += 1 if str(prompt_spec.get("dialogue") or shots[start].get("dialogue") or "").strip() else 0
            if cut_grammar:
                subjects |= visible_subjects(shots[start])
                speaking = speaking or on_screen_speaking(shots[start])
                if start < end - 1:
                    # one unit = one take: never across an authored cut; a spoken line shares its unit only
                    # with the same speaker's next lines in the same locked setup, up to 12 s (owner
                    # 2026-11-01), never with a silent shot.  Every condition only grows with the group.
                    if authored_cut(shots[start + 1]):
                        break
                    if speaking:
                        if (not monologue_continues(shots[start], shots[start + 1])
                                or duration > MONOLOGUE_GROUP_MAX_SECONDS + 1e-9):
                            break
                        monologue = True
                    elif dialogue_count > 1:
                        break
                    internal_cuts += cast_changing_cut(shots[start], shots[start + 1])
                    if len(subjects) > MAX_VISIBLE_SUBJECTS:
                        break
            speaker = _dialogue_speaker(shots[start]) if h3 else ""
            if speaker:
                dialogue_speakers.add(speaker)
            if duration > max_duration:
                break
            if cut_grammar and insert_with_people(shots[start:end]):
                break  # INSERT_OWN_UNIT_V1 (a short unit is padded to the provider floor); only grows with the group
            # Required SD2/H3 semantic fields are fail-closed and may not be
            # dropped merely to fit the provider prompt limit.  Bound semantic
            # density here so a later compiler can serialize every beat.  A
            # fourth editorial beat always starts a new unit regardless of
            # aggregate duration. Combat-heavy three-beat units remain subject
            # to the exact compiled-length gate and must be split if they still
            # exceed the provider ceiling.
            if (
                (MAX_BEATS_PER_UNIT is not None and end - start > MAX_BEATS_PER_UNIT and not monologue)
                or (dialogue_count > 2 and not monologue)
                or (h3 and len(dialogue_speakers) > 1)
            ):
                continue
            if best[start] is None:
                continue
            cost = (_cut_grammar_cost(duration, end - start, internal_cuts, model, monologue)
                    if cut_grammar else duration_cost(duration))
            whole_scene = start == 0 and end == count
            if cost >= 1000 and not whole_scene:
                continue
            candidate_group = shots[start:end]
            direction = _group_camera_direction(candidate_group) if enforce_camera else None
            tail = best[start][2]
            new_tail = tail
            if direction:
                window = (tail + [direction])[-5:]
                repeats_previous = bool(tail) and tail[-1] == direction
                over_window = window.count(direction) > 2
                if (repeats_previous or over_window) and not whole_scene:
                    continue
                new_tail = (tail + [direction])[-4:]
            candidate = (best[start][0] + cost, best[start][1] + [candidate_group], new_tail)
            if best[end] is None or candidate[0] < best[end][0]:
                best[end] = candidate
    if best[count] is None:
        raise ValueError(f"scene {scene_key(shots[0])} cannot be partitioned within the unit duration policy (see QINGSHAN_UNIT_*_SECONDS)")
    return best[count][1]


def narrative_beat(group: list[dict[str, Any]]) -> str:
    beats: list[str] = []
    for shot in group:
        prompt = shot.get("prompt_spec") or {}
        action = prompt.get("action") or {}
        value = action.get("primary_action") or prompt.get("dialogue") or shot.get("shot_id")
        if value and str(value) not in beats:
            beats.append(str(value).strip())
    return " → ".join(beats)


def derive_camera_plan(
    group: list[dict[str, Any]], *, unit_index: int, previous_dynamic_direction: str | None
) -> tuple[dict[str, str], str | None]:
    """Create a conservative, motivated camera plan from editorial semantics.

    Dialogue and small prop interactions default to a locked composition.  A
    moving camera is admitted only when the authored action contains physical
    travel or a reveal, and its direction alternates against the previous
    dynamic unit.  A human-authored ``camera_plan`` on the first shot remains
    authoritative and is validated downstream.
    """
    explicit = (group[0].get("prompt_spec") or {}).get("camera_plan")
    if explicit:
        direction = str(explicit.get("motion_direction") or "")
        return dict(explicit), direction if direction != "NONE" else None

    specs = []
    for shot in group:
        prompt_spec = shot.get("prompt_spec")
        if prompt_spec:
            specs.append(prompt_spec)
            continue
        # Writer generation contracts keep performance fields at shot level;
        # normalize them instead of treating the misleading legacy ``camera``
        # action slug as cinematography.
        specs.append({
            "action": {"primary_action": shot.get("frame_content") or ""},
            "dialogue": shot.get("dialogue") or "",
            "cast": shot.get("cast") or [],
            "props": shot.get("props") or [],
        })
    actions = [str((spec.get("action") or {}).get("primary_action") or "") for spec in specs]
    dialogue = [str(spec.get("dialogue") or "").strip() for spec in specs]
    text = " ".join(actions + dialogue).lower()
    cast = {
        str(row.get("character") or "").strip()
        for spec in specs for row in spec.get("cast") or [] if row.get("character")
    }
    props = {
        str(row.get("prop") or "").strip()
        for spec in specs for row in spec.get("props") or [] if row.get("prop")
    }
    travel_terms = ("走", "穿过", "跑", "奔", "追", "离开", "进入", "跨", "行进", "walk", "run", "cross", "enter", "leave")
    reveal_terms = ("揭开", "掀开", "挑开", "打开", "抬头", "显出", "露出", "看见", "reveal", "open", "discover")
    has_dialogue = any(dialogue)
    has_travel = any(term in text for term in travel_terms)
    has_reveal = any(term in text for term in reveal_terms)

    axis = "保持既定人物视线轴，不越轴"
    if has_travel:
        direction = "RIGHT_TO_LEFT" if previous_dynamic_direction == "LEFT_TO_RIGHT" else "LEFT_TO_RIGHT"
        start = "人物进入通道并保留前方空间"
        end = "人物抵达动作终点且行进方向仍清楚"
        return ({
            "shot_scale": "MEDIUM_WIDE",
            "lens_intent": "35mm交代人物与行进空间",
            "camera_height": "EYE_LEVEL",
            "camera_side": "AXIS_A" if unit_index % 2 else "AXIS_B",
            "axis_relation": axis,
            "motion_family": "TRACK",
            "motion_direction": direction,
            "start_framing": start,
            "end_framing": end,
            "motivation": "只为保持人物真实行进及其空间终点连续可读",
            "authorship": "SEMANTIC_MOTIVATED_DERIVATION",
        }, direction)

    if has_reveal:
        direction = "PULL_OUT" if previous_dynamic_direction == "PUSH_IN" else "PUSH_IN"
        return ({
            "shot_scale": "MEDIUM",
            "lens_intent": "50mm以主体反应带出揭示信息",
            "camera_height": "EYE_LEVEL",
            "camera_side": "AXIS_A",
            "axis_relation": axis,
            "motion_family": "DOLLY",
            "motion_direction": direction,
            "start_framing": "主体动作与被遮蔽信息同框",
            "end_framing": "揭示对象清晰进入构图并停稳",
            "motivation": "只在揭示发生时移动一次以呈现新增叙事信息",
            "authorship": "SEMANTIC_MOTIVATED_DERIVATION",
        }, direction)

    if has_dialogue or props:
        framing = "双人腰部与视线关系" if len(cast) > 1 else "人物胸像与手部动作"
        return ({
            "shot_scale": "MEDIUM" if len(cast) > 1 else "MEDIUM_CLOSE_UP",
            "lens_intent": "50mm自然透视",
            "camera_height": "EYE_LEVEL",
            "camera_side": "AXIS_A",
            "axis_relation": axis,
            "motion_family": "LOCKED",
            "motion_direction": "NONE",
            "start_framing": framing,
            "end_framing": framing,
            "motivation": "让对白、眼神和手部表演在稳定构图内自行发生",
            "authorship": "SEMANTIC_SAFE_DEFAULT",
        }, None)

    framing = "人物与主要环境关系"
    return ({
        "shot_scale": "MEDIUM_WIDE" if cast else "WIDE",
        "lens_intent": "40mm自然空间关系",
        "camera_height": "EYE_LEVEL",
        "camera_side": "NEUTRAL" if not cast else "AXIS_A",
        "axis_relation": axis,
        "motion_family": "LOCKED",
        "motion_direction": "NONE",
        "start_framing": framing,
        "end_framing": framing,
        "motivation": "让场面调度和环境变化在稳定构图内自行发生",
        "authorship": "SEMANTIC_SAFE_DEFAULT",
    }, None)


def _scene_chunk_module():
    try:
        from tools import h3_scene_chunk as _hc  # noqa: PLC0415
    except ModuleNotFoundError:  # pragma: no cover - flat sys.path deployments
        import h3_scene_chunk as _hc  # type: ignore  # noqa: PLC0415
    return _hc


def scene_chunk_active(manifest: dict[str, Any]) -> bool:
    """SCENE_CHUNK unit model (tools/h3_scene_chunk.py): stamped on the editorial manifest by the S2 compile."""
    return str(manifest.get("h3_unit_model") or "").strip().upper() == "SCENE_CHUNK"


def build_scene_chunks(manifest: dict[str, Any], source_sha: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """SCENE_CHUNK (owner 2026-11-30): one unit per 10-15 s chunk of a scene chain (h3_scene_chunk.plan_chunks).
    The editorial shot durations are already the shots' natural in-chunk times (S2 sets them), so a unit's
    duration is the sum of its shots, as for every other plan."""
    _hc = _scene_chunk_module()
    shots = manifest["shots"]
    by_id = {str(shot["shot_id"]): shot for shot in shots}
    rows = _hc.plan_chunks(shots, language=str(manifest.get("dialogue_language") or "zh"))
    # LONG_TAKE_SECONDS_V1 (Mac line L01 E02, 2026-12-09): a long-take unit's shots play the take's own segment times
    # (1 s open + 3 s per beat + 2 s close), not their natural editorial seconds -- VU-001 was planned 9.5 -> 10 s
    # while its timecoded segments ran to 12 s and the compiler stopped (LONG_TAKE_SEGMENTS_END:12!=10)
    long_take_field = getattr(_hc, "LONG_TAKE_FIELD", "long_take")
    for row in rows:
        if isinstance(row.get(long_take_field), dict) and len(row.get("seconds") or []) == len(row["shot_ids"]):
            for sid, sec in zip(row["shot_ids"], row["seconds"]):
                by_id[str(sid)]["duration_seconds"] = float(sec)
    episode = str(manifest.get("episode") or "")
    production = {
        "episode": episode,
        "runtime_seconds": round(sum(float(shot["duration_seconds"]) for shot in shots), 6),
        "source": {"script_sha256": source_sha},
        "shots": [{"shot_id": shot["shot_id"], "scene_id": scene_key(shot), "duration_seconds": shot["duration_seconds"]}
                  for shot in shots],
    }
    groups = []
    previous_dynamic_direction: str | None = None
    for index, row in enumerate(rows, start=1):
        group = [by_id[sid] for sid in row["shot_ids"]]
        duration = round(sum(float(shot["duration_seconds"]) for shot in group), 6)
        camera_plan, new_direction = derive_camera_plan(group, unit_index=index,
                                                        previous_dynamic_direction=previous_dynamic_direction)
        if new_direction:
            previous_dynamic_direction = new_direction
        unit = {
            "unit_id": f"{episode}-VU-{index:03d}",
            "editorial_shot_ids": [shot["shot_id"] for shot in group],
            "duration_seconds": duration,
            "action_unit": any((shot.get("prompt_spec") or {}).get("action") for shot in group),
            "narrative_beat": narrative_beat(group),
            "camera_plan": camera_plan,
            "h3_unit_model": "SCENE_CHUNK",
            "scene_chunk": row,
        }
        if not _hc.CHUNK_MIN_SECONDS <= duration <= _hc.CHUNK_MAX_SECONDS:
            unit["duration_exception_reason"] = ("SCENE_CHUNK_REMAINDER" if duration < _hc.CHUNK_MIN_SECONDS
                                                 else "SCENE_CHUNK_SINGLE_LONG_SHOT")
            if duration < _hc.PROVIDER_MIN_SECONDS:
                unit["duration_exception_reason"] = "PROVIDER_MINIMUM_PADDED"
        groups.append(unit)
    spec = {
        "episode": episode,
        "source_script_sha256": source_sha,
        "grouping_policy": "SCENE_CHUNK",
        "duration_policy_seconds": {"minimum": float(_hc.PROVIDER_MIN_SECONDS), "maximum": float(_hc.CHUNK_MAX_SECONDS),
                                    "authority": "SCENE_CHUNK provider window (owner 2026-11-30)"},
        "preferred_duration_seconds": {"minimum": _hc.CHUNK_MIN_SECONDS, "maximum": _hc.CHUNK_MAX_SECONDS},
        "groups": groups,
        "transition_authoring_required": [
            {"from_unit_id": groups[i - 1]["unit_id"], "to_unit_id": groups[i]["unit_id"],
             "status": "BLOCKED_UNTIL_DIRECTOR_OR_EDITOR_AUTHORS_TRANSITION_CONTRACT"}
            for i in range(1, len(groups))
        ],
    }
    return production, spec


def build(manifest: dict[str, Any], source_sha: str) -> tuple[dict[str, Any], dict[str, Any]]:
    shots = manifest.get("shots") or []
    if not shots:
        raise ValueError("manifest has no editorial shots")
    if scene_chunk_active(manifest):
        return build_scene_chunks(manifest, source_sha)
    groups: list[list[dict[str, Any]]] = []
    recent_directions: list[str] = []
    cut_grammar = cut_grammar_active(manifest)
    start = 0
    while start < len(shots):
        key = scene_key(shots[start])
        end = start + 1
        while end < len(shots) and scene_key(shots[end]) == key:
            end += 1
        scene_groups = partition_scene(shots[start:end], model=manifest.get("model"),
                                       recent_directions=recent_directions, cut_grammar=cut_grammar)
        for group in scene_groups:
            direction = _group_camera_direction(group)
            if direction:
                recent_directions = (recent_directions + [direction])[-4:]
        groups.extend(scene_groups)
        start = end

    episode = str(manifest.get("episode") or "")
    production = {
        "episode": episode,
        "runtime_seconds": round(sum(float(shot["duration_seconds"]) for shot in shots), 6),
        "source": {"script_sha256": source_sha},
        "shots": [
            {"shot_id": shot["shot_id"], "scene_id": scene_key(shot),
             "duration_seconds": shot["duration_seconds"]}
            for shot in shots
        ],
    }
    spec_groups = []
    previous_dynamic_direction: str | None = None
    for index, group in enumerate(groups, start=1):
        duration = round(sum(float(shot["duration_seconds"]) for shot in group), 6)
        camera_plan, new_dynamic_direction = derive_camera_plan(
            group, unit_index=index, previous_dynamic_direction=previous_dynamic_direction
        )
        if new_dynamic_direction:
            previous_dynamic_direction = new_dynamic_direction
        row = {
            "unit_id": f"{episode}-VU-{index:03d}",
            "editorial_shot_ids": [shot["shot_id"] for shot in group],
            "duration_seconds": duration,
            "action_unit": any((shot.get("prompt_spec") or {}).get("action") for shot in group),
            "narrative_beat": narrative_beat(group),
            "camera_plan": camera_plan,
        }
        _hmin, _pmin, _pmax, _hmax = _unit_duration_policy()
        if cut_grammar:
            _pmin, _pmax, _multi_max = cut_grammar_target(manifest.get("model"))
        if not _pmin <= duration <= _pmax:
            row["duration_exception_reason"] = (
                "SCENE_LOCAL_REMAINDER" if duration < _pmin else "CONTINUOUS_CAUSAL_ACTION"
            )
            if cut_grammar:
                short_min = short_unit_minimum(group)
                if short_min is not None:
                    row["provider_minimum_seconds"] = short_min
                row["duration_exception_reason"] = (
                    "PROVIDER_MINIMUM_PADDED" if duration < provider_min_seconds(manifest.get("model"))
                    else "AUTHORED_CUT_BOUNDARY" if duration < _pmin
                    else "AUTHORED_SINGLE_SHOT" if len(group) == 1 else "CONTINUOUS_CAUSAL_ACTION")
        speaking_shots = [shot for shot in group if on_screen_speaking(shot)] if cut_grammar else []
        if len(group) > 1 and speaking_shots:
            # one speaker's consecutive lines in one take (owner 2026-11-01): never blocks
            row["speaking_group"] = {"speaker_id": speaker_id(group[0]), "line_count": len(group)}
            if not _pmin <= duration <= _pmax:
                row["duration_exception_reason"] = "MONOLOGUE_SPEAKING_GROUP"
        elif speaking_shots:
            lines = str(((speaking_shots[0].get("prompt_spec") or {}).get("dialogue")
                         or speaking_shots[0].get("dialogue") or "")).splitlines()
            if duration > float(_sud.max_seconds_for(lines)) + 1e-9:
                # the line(s) do not fit 5 s / 12 s (speaking_unit_duration WRITER_SPLIT_REQUIRED): never blocks
                row["duration_exception_reason"] = "SPEAKING_LINE_WRITER_SPLIT_REQUIRED"
        if speaking_shots:
            # the same speaker's previous speaking unit in this scene with the same locked setup: this unit
            # continues that take after a cutaway and reuses its keyframe (build_keyframe_manifest); with no
            # unit between them the writer still owes the cutaway (non-blocking)
            setup = _sud.setup_key((group[0].get("prompt_spec") or {}).get("camera_plan"))
            for earlier_index in range(len(spec_groups) - 1, -1, -1):
                earlier = groups[earlier_index]
                if scene_key(earlier[0]) != scene_key(group[0]):
                    break
                if not on_screen_speaking(earlier[0]):
                    continue
                if (speaker_id(earlier[0]) == speaker_id(group[0])
                        and visible_subjects(earlier[0]) == visible_subjects(group[0])
                        and _sud.locked_setup((group[0].get("prompt_spec") or {}).get("camera_plan"))
                        and _sud.setup_key((earlier[0].get("prompt_spec") or {}).get("camera_plan")) == setup):
                    row["same_setup_as_unit"] = spec_groups[earlier_index]["unit_id"]
                    if earlier_index == len(spec_groups) - 1:
                        row["writer_warning"] = "MONOLOGUE_CUTAWAY_REQUIRED"
                break
        spec_groups.append(row)
    spec = {
        "episode": episode,
        "source_script_sha256": source_sha,
        "duration_policy_seconds": {"minimum": _unit_duration_policy()[0], "maximum": _unit_duration_policy()[3],
                                    "authority": "ROGER-20260825" if _unit_duration_policy()[3] == 12 else "ROGER-20260825 + nalu e16 env override"},
        "preferred_duration_seconds": {"minimum": _unit_duration_policy()[1], "maximum": _unit_duration_policy()[2]},
        "groups": spec_groups,
        "transition_authoring_required": [
            {
                "from_unit_id": spec_groups[index - 1]["unit_id"],
                "to_unit_id": spec_groups[index]["unit_id"],
                "status": "BLOCKED_UNTIL_DIRECTOR_OR_EDITOR_AUTHORS_TRANSITION_CONTRACT",
            }
            for index in range(1, len(spec_groups))
        ],
    }
    if cut_grammar:
        _pmin, _pmax, _multi_max = cut_grammar_target(manifest.get("model"))
        spec["grouping_policy"] = "CAMERA_GRAMMAR_V1"
        spec["duration_policy_seconds"] = {"minimum": provider_min_seconds(manifest.get("model")),
                                           "maximum": PROVIDER_MAX_SECONDS,
                                           "authority": "CAMERA_GRAMMAR_V1 provider window"}
        spec["preferred_duration_seconds"] = {"minimum": _pmin, "maximum": _pmax}
    return production, spec


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--editorial-manifest", required=True)
    parser.add_argument("--production-out", required=True)
    parser.add_argument("--grouping-spec-out", required=True)
    args = parser.parse_args()
    source = Path(args.editorial_manifest)
    source = source if source.is_absolute() else ROOT / source
    manifest = json.loads(source.read_text(encoding="utf-8"))
    source_sha = hashlib.sha256(source.read_bytes()).hexdigest()
    production, spec = build(manifest, source_sha)
    for name, payload in ((args.production_out, production), (args.grouping_spec_out, spec)):
        path = Path(name)
        path = path if path.is_absolute() else ROOT / path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"status": "PASS", "editorial_shots": len(production["shots"]),
                      "video_units": len(spec["groups"]), "runtime_seconds": production["runtime_seconds"]}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
