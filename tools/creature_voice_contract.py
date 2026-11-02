"""Separate a non-human visual reference from its native, diegetic voice.

VOICE_ONLY_NO_PLATE retains its CURRENT_PORTABLE narration meaning. A speaking
creature instead declares CREATURE_REFERENCE + an explicit PROP visual entity,
and NATIVE_DIEGETIC_OFFSCREEN. No species guessing, human face exemption, or
automatic substitution of TTS for native dialogue is permitted.
"""
from __future__ import annotations

from typing import Any

CREATURE_REFERENCE = "CREATURE_REFERENCE"
NATIVE_DIEGETIC_OFFSCREEN = "NATIVE_DIEGETIC_OFFSCREEN"


def native_creature_references(entities: Any) -> dict[str, str]:
    rows = entities.values() if isinstance(entities, dict) else entities or []
    result: dict[str, str] = {}
    for row in rows:
        source = row.get("identity_source") or {}
        mode, route = source.get("mode"), row.get("audio_route")
        if mode != CREATURE_REFERENCE and route != NATIVE_DIEGETIC_OFFSCREEN:
            continue
        cid, visual = str(row.get("character_id") or ""), str(source.get("visual_entity_id") or "")
        species = str(row.get("species") or "").strip().lower()
        if (mode != CREATURE_REFERENCE or route != NATIVE_DIEGETIC_OFFSCREEN
                or not cid or not visual.startswith("PROP-")
                or not species or species in {"human", "person", "人", "人类"}):
            raise ValueError(f"CREATURE_NATIVE_VOICE_DECLARATION_INVALID:{cid or 'UNKNOWN'}")
        if cid in result or visual in result.values():
            raise ValueError(f"CREATURE_NATIVE_VISUAL_BINDING_NOT_ONE_TO_ONE:{cid}:{visual}")
        result[cid] = visual
    return result


def needs_human_identity_plate(entity: dict[str, Any]) -> bool:
    """Explicit no-face routes only; a species label alone never skips a gate."""
    creature = native_creature_references([entity])
    if (entity.get("identity_source") or {}).get("mode") == "VOICE_ONLY_NO_PLATE":
        return False
    return not bool(creature)


def validate_native_creature_contract(payload: dict[str, Any]) -> list[str]:
    try:
        bindings = native_creature_references(payload.get("character_entities") or [])
    except ValueError as exc:
        return [str(exc)]
    if not bindings:
        return []
    nonchars = {str(r.get("entity_id") or ""): r for r in payload.get("non_character_entities") or []}
    failures: list[str] = []
    for cid, visual in bindings.items():
        prop = nonchars.get(visual) or {}
        if str(prop.get("kind") or "").upper() not in {"CREATURE", "ANIMAL"} or not prop.get("creature_card"):
            failures.append(f"CREATURE_NATIVE_VISUAL_CARD_MISSING:{cid}:{visual}")
    specs = payload.get("ordered_prompt_specs") or [r.get("prompt_spec") or {} for r in payload.get("shots") or []]
    for index, spec in enumerate(specs):
        sid = str(spec.get("shot_id") or index)
        for member in spec.get("cast") or []:
            cid = str(member.get("character_id") or "")
            if cid in bindings and str(member.get("face_visibility") or "") != "OFFSCREEN_VOICE_ONLY":
                failures.append(f"CREATURE_NATIVE_VOICE_IN_HUMAN_VISIBLE_CAST:{sid}:{cid}")
        role = spec.get("role_semantic_disambiguation") or {}
        cid = str(role.get("dialogue_speaker_id") or "")
        if cid in bindings and spec.get("dialogue"):
            if (role.get("entity_presence") or {}).get(cid) != "OFFSCREEN_VOICE_ONLY":
                failures.append(f"CREATURE_NATIVE_VOICE_PRESENCE_REQUIRED:{sid}:{cid}")
            if role.get("lip_owner_id") or role.get("lip_owner"):
                failures.append(f"CREATURE_NATIVE_VOICE_LIP_OWNER_FORBIDDEN:{sid}:{cid}")
    return failures
