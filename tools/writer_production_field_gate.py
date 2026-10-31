#!/usr/bin/env python3
"""Validate that writer/director production fields survive into the contract.

This gate runs before a new four-layer writer seal.  It does not require model
syntax, but it prevents downstream builders from reconstructing omitted camera,
performance, environment, weather, sound or action-space meaning with generic
templates.
"""

from __future__ import annotations

from typing import Any
import re

try:
    from tools.grouped_performance_contract import validate_grouped_beat_contract
    from tools.visual_culture_contract import validate_visual_culture_contract
    from tools.character_entity_contract import validate_character_entity_contract
    from tools.keyframe_entry_state_gate import compile_keyframe_state_contract
    from tools.grouped_camera_contract import validate_camera_plan
except ModuleNotFoundError:
    from grouped_performance_contract import validate_grouped_beat_contract
    from visual_culture_contract import validate_visual_culture_contract
    from character_entity_contract import validate_character_entity_contract
    from keyframe_entry_state_gate import compile_keyframe_state_contract
    from grouped_camera_contract import validate_camera_plan


def _text(value: Any) -> str:
    return str(value or "").strip()


def _episode_number(value: Any) -> int:
    match = re.match(r"E(\d+)", _text(value).upper())
    return int(match.group(1)) if match else 0


MIN_STATE_BLOCKING_CHARS = 6  # mirrors grouped_transition_contract blocking minimum


def validate_generation_contract(payload: dict[str, Any]) -> dict[str, Any]:
    episode = _text(payload.get("episode")) or "UNKNOWN"
    failures: list[str] = []
    culture = validate_visual_culture_contract(payload)
    failures.extend(culture["failures"])
    identity = validate_character_entity_contract(payload)
    failures.extend(identity["failures"])
    registered_character_ids = {
        _text(row.get("character_id")) for row in payload.get("character_entities") or []
        if _text(row.get("character_id"))
    }
    registered_entity_ids = registered_character_ids | {
        _text(row.get("entity_id")) for row in payload.get("non_character_entities") or []
        if _text(row.get("entity_id"))
    }
    scenes = payload.get("scene_states") or []
    scenes_by_id = {_text(row.get("scene_id")): row for row in scenes}
    shots = payload.get("shots") or []
    if not scenes:
        failures.append("SCENE_STATES_MISSING")
    if not shots:
        failures.append("SHOTS_MISSING")
    for scene in scenes:
        scene_id = _text(scene.get("scene_id")) or "UNKNOWN_SCENE"
        for field in (
            "location_id", "time_of_day_state", "weather_state", "visual_zone",
            "interior_exterior", "palette_temperature",
        ):
            if not _text(scene.get(field)):
                failures.append(f"{scene_id}_{field.upper()}_MISSING")
        ambient = scene.get("ambient_life")
        if not isinstance(ambient, dict):
            failures.append(f"{scene_id}_AMBIENT_LIFE_MISSING")
        else:
            if _text(ambient.get("grade")) not in {"A", "B", "C"}:
                failures.append(f"{scene_id}_AMBIENT_LIFE_GRADE_INVALID")
            for field in ("motion_trend", "first_frame_state", "reaction_progression"):
                if not _text(ambient.get(field)):
                    failures.append(f"{scene_id}_AMBIENT_LIFE_{field.upper()}_MISSING")
        weather = scene.get("weather_provenance")
        if not isinstance(weather, dict):
            failures.append(f"{scene_id}_WEATHER_PROVENANCE_MISSING")
        else:
            for field in ("source_type", "source_ref", "visibility_mode"):
                if not _text(weather.get(field)):
                    failures.append(f"{scene_id}_WEATHER_PROVENANCE_{field.upper()}_MISSING")
        # Plan §3: scene director intent must be declared for new-flow contracts.
        # Contracts without previs_policy or contract_version < v1.12 are exempt.
        require_intent = (payload.get("previs_policy") == "EPISODE_PREVIS_V1"
                          or (payload.get("contract_version") or "").startswith("v1.1")
                          and int((payload.get("contract_version") or "v1.0").split(".")[-1]) >= 12)
        intent = scene.get("scene_intent")
        if require_intent:
            if not isinstance(intent, dict):
                failures.append(f"{scene_id}_SCENE_INTENT_MISSING")
            else:
                for field in ("scene_goal", "information_change", "character_goal_and_obstacle",
                              "dramatic_beats", "attention_targets", "visible_audible_evidence",
                              "scene_end_state"):
                    if not _text(intent.get(field)):
                        failures.append(f"{scene_id}_SCENE_INTENT_{field.upper()}_MISSING")

    for shot in shots:
        shot_id = _text(shot.get("shot_id")) or "UNKNOWN_SHOT"
        for field in (
            "scene_id", "first_frame_motion_state", "camera", "subspace_id",
            "frame_content", "shot_treatment", "expression_arc",
        ):
            if not _text(shot.get(field)):
                failures.append(f"{shot_id}_{field.upper()}_MISSING")
        action = shot.get("action_visualization")
        if not isinstance(action, dict):
            failures.append(f"{shot_id}_ACTION_VISUALIZATION_MISSING")
        else:
            for field in ("purpose_and_stake", "invisible_factor", "visible_phenomenon", "readability_self_check"):
                if not _text(action.get(field)):
                    failures.append(f"{shot_id}_ACTION_VISUALIZATION_{field.upper()}_MISSING")
        negatives = shot.get("negative_prompts")
        if not isinstance(negatives, list) or not negatives or any(not _text(value) for value in negatives):
            failures.append(f"{shot_id}_NEGATIVE_PROMPTS_MISSING")

        # The writer is the source of creative decisions.  A downstream
        # builder may serialize or regroup them, but may not invent a missing
        # action/performance/camera/role/sound contract from a generic template.
        spec = shot.get("prompt_spec")
        if not isinstance(spec, dict):
            failures.append(f"{shot_id}_PROMPT_SPEC_MISSING")
            continue
        try:
            validate_grouped_beat_contract(spec, source_id=shot_id)
        except ValueError as exc:
            failures.append(f"{shot_id}_PROMPT_SPEC_INVALID:{exc}")
        # 2026-09-22: S2's director-authored transition contracts copy the last shot's
        # action.completion_state / next shot's action.start_state into
        # source_terminal_state.blocking / target_initial_state.blocking, which
        # grouped_transition_contract requires to be >= MIN_STATE_BLOCKING_CHARS.  A one- or
        # two-word state passed this gate and failed S2 as PREPRODUCTION_FAILED (device-2
        # 《佛本是道》 E01 finding #15); reject it at the writer gate instead.
        action_contract = spec.get("action") if isinstance(spec.get("action"), dict) else {}
        for field in ("start_state", "completion_state"):
            if 0 < len(_text(action_contract.get(field))) < MIN_STATE_BLOCKING_CHARS:
                failures.append(f"{shot_id}_ACTION_{field.upper()}_TOO_SHORT_MIN_{MIN_STATE_BLOCKING_CHARS}")
        # 2026-09-22 (device-2 findings #18/#29): S2 validates every shot's camera_plan and S5
        # projects every action into a keyframe entry/target contract; run the same functions
        # here so an incomplete camera plan or a missing typed state delta fails at verify
        # instead of crashing S2 (KeyError end_framing) or S5 (KEYFRAME_TARGET_STATE_DELTA_MISSING).
        try:
            validate_camera_plan(spec.get("camera_plan"), source_id=shot_id)
        except (ValueError, KeyError, TypeError) as exc:
            failures.append(f"{shot_id}_CAMERA_PLAN_INVALID:{exc}")
        try:
            compile_keyframe_state_contract(action_contract)
        except (ValueError, KeyError, TypeError) as exc:
            failures.append(f"{shot_id}_KEYFRAME_STATE_CONTRACT_INVALID:{exc}")
        # build_nalu_preproduction takes the editorial beat endpoints from the SHOT-level
        # entry_state / completion_state (not prompt_spec.action), so those are the values that
        # reach the transition contract's blocking fields; check them to the same minimum.
        for field in ("entry_state", "completion_state"):
            if 0 < len(_text(shot.get(field))) < MIN_STATE_BLOCKING_CHARS:
                failures.append(f"{shot_id}_{field.upper()}_TOO_SHORT_MIN_{MIN_STATE_BLOCKING_CHARS}")
        for field, source_field in (
            ("writer_camera_instruction", "camera"),
            ("writer_shot_treatment", "shot_treatment"),
            ("writer_expression_arc", "expression_arc"),
            ("source_first_frame_motion_state", "first_frame_motion_state"),
        ):
            if _text(spec.get(field)) != _text(shot.get(source_field)):
                failures.append(f"{shot_id}_{field.upper()}_SOURCE_BINDING_MISMATCH")
        if _text(spec.get("dialogue")) != _text(shot.get("dialogue")):
            failures.append(f"{shot_id}_DIALOGUE_SOURCE_BINDING_MISMATCH")
        if list(spec.get("negative_prompts") or []) != list(negatives or []):
            failures.append(f"{shot_id}_NEGATIVE_PROMPT_SOURCE_BINDING_MISMATCH")
        space = spec.get("space") or {}
        if _text(space.get("subspace")) != _text(shot.get("subspace_id")):
            failures.append(f"{shot_id}_SUBSPACE_SOURCE_BINDING_MISMATCH")
        if not _text(space.get("global")) or not _text(space.get("location")):
            failures.append(f"{shot_id}_COMPLETE_MAP_SPACE_BINDING_MISSING")
        scene = scenes_by_id.get(_text(shot.get("scene_id"))) or {}
        scene_state = spec.get("scene_state") or {}
        if _text(scene_state.get("weather")) != _text(scene.get("weather_state")):
            failures.append(f"{shot_id}_WEATHER_SOURCE_BINDING_MISMATCH")
        if _text(scene_state.get("time")) != _text(scene.get("time_of_day_state")):
            failures.append(f"{shot_id}_TIME_SOURCE_BINDING_MISMATCH")
        if scene_state.get("ambient_life") != scene.get("ambient_life"):
            failures.append(f"{shot_id}_AMBIENT_LIFE_SOURCE_BINDING_MISMATCH")
        if scene_state.get("weather_provenance") != scene.get("weather_provenance"):
            failures.append(f"{shot_id}_WEATHER_PROVENANCE_SOURCE_BINDING_MISMATCH")
        role = spec.get("role_semantic_disambiguation")
        if not isinstance(role, dict) or role.get("status") != "PASS":
            failures.append(f"{shot_id}_ROLE_SEMANTIC_DISAMBIGUATION_MISSING")
        if _episode_number(episode) >= 57:
            referents = spec.get("referent_resolution_contract")
            if not isinstance(referents, dict):
                failures.append(f"{shot_id}_REFERENT_RESOLUTION_CONTRACT_MISSING")
            else:
                if referents.get("status") != "PASS" or referents.get("source_scan_complete") is not True:
                    failures.append(f"{shot_id}_REFERENT_RESOLUTION_NOT_PASS")
                if referents.get("unresolved_source_referents"):
                    failures.append(f"{shot_id}_UNRESOLVED_SOURCE_REFERENTS")
                mentions = referents.get("resolved_source_referents")
                if not isinstance(mentions, list):
                    failures.append(f"{shot_id}_RESOLVED_SOURCE_REFERENTS_INVALID")
                else:
                    for index, mention in enumerate(mentions, 1):
                        surface = _text((mention or {}).get("surface_form"))
                        entity_id = _text((mention or {}).get("entity_id"))
                        if not surface:
                            failures.append(f"{shot_id}_REFERENT_{index}_SURFACE_FORM_MISSING")
                        if entity_id not in registered_entity_ids:
                            failures.append(f"{shot_id}_REFERENT_{index}_ENTITY_ID_UNREGISTERED:{entity_id or 'NONE'}")
        if _text(spec.get("audio_contract")) not in {
            "SAME_VIDEO_TASK_NATIVE_AUDIO",
            "DIEGETIC_OR_SILENT_NO_TTS",
            "SAME_VIDEO_TASK_NATIVE_DIALOGUE_AMBIENCE_FOLEY_ACTION_SOUND",
        }:
            failures.append(f"{shot_id}_AUDIO_CONTRACT_INVALID")

    audio = payload.get("audio_contract") or {}
    if "bgm" not in audio:
        failures.append("AUDIO_BGM_CREATIVE_DECISION_MISSING")
    ambient_by_scene = audio.get("ambient_by_scene")
    if not isinstance(ambient_by_scene, dict):
        failures.append("AUDIO_AMBIENT_BY_SCENE_MISSING")
    else:
        scene_ids = {_text(scene.get("scene_id")) for scene in scenes}
        if set(ambient_by_scene) != scene_ids:
            failures.append("AUDIO_AMBIENT_SCENE_COVERAGE_MISMATCH")
        if any(not isinstance(value, dict) for value in ambient_by_scene.values()):
            failures.append("AUDIO_AMBIENT_SCENE_VALUE_MUST_BE_STRUCTURED_NOT_WEATHER_STRING")
    return {
        "schema": "qingshan.writer_production_field_gate.v1",
        "status": "PASS" if not failures else "FAIL",
        "episode": episode,
        "scene_count": len(scenes),
        "shot_count": len(shots),
        "failures": failures,
    }
