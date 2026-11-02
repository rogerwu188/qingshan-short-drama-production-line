"""Project explicit character-owned entry appearance into one still frame.

The optional field reuses the authored state ledger's typed character row:
``characters[].entry_state.appearance``. It is a short visual state, not an
identity replacement. Untyped props, exit states, unit envelopes and scene
population are deliberately not alternative sources.
"""

from copy import deepcopy


def project_entry_appearance(role, *, unit, shot_id, visible_character_ids,
                             known_character_ids):
    """Return a role copy with only this shot's visible entry appearance.

    Missing optional fields preserve legacy output. Explicit but ambiguous or
    malformed author data fails closed; it is never interpreted by name.
    """
    result = deepcopy(role)
    rows = (unit or {}).get("shot_state_contracts") or []
    matches = [row for row in rows if row.get("shot_id") == shot_id]
    if not matches:
        return result
    if len(matches) != 1:
        raise ValueError(f"KEYFRAME_APPEARANCE_SHOT_AMBIGUOUS:{shot_id}")
    shot = matches[0]
    characters = (shot.get("persistent_state_contract") or {}).get("characters") or []
    appearances = [row for row in characters
                   if "appearance" in (row.get("entry_state") or {})]
    if not appearances:
        return result
    if not shot.get("author") or not shot.get("source_ref"):
        raise ValueError(f"KEYFRAME_APPEARANCE_AUTHOR_REQUIRED:{shot_id}")

    known, visible = set(known_character_ids), set(visible_character_ids)
    seen = set()
    for row in characters:
        entity_id = row.get("character_id") or row.get("entity_id")
        if not isinstance(entity_id, str) or not entity_id.strip():
            raise ValueError(f"KEYFRAME_APPEARANCE_ENTITY_INVALID:{shot_id}")
        if row.get("character_id") and row.get("entity_id") and row["character_id"] != row["entity_id"]:
            raise ValueError(f"KEYFRAME_APPEARANCE_ENTITY_AMBIGUOUS:{shot_id}")
        if entity_id in seen:
            raise ValueError(f"KEYFRAME_APPEARANCE_ENTITY_DUPLICATE:{shot_id}:{entity_id}")
        seen.add(entity_id)

    states = dict(result.get("entity_states") or {})
    for row in appearances:
        entity_id = row.get("character_id") or row.get("entity_id")
        if entity_id not in known:
            raise ValueError(f"KEYFRAME_APPEARANCE_ENTITY_UNKNOWN:{shot_id}:{entity_id}")
        appearance = row["entry_state"]["appearance"]
        if not isinstance(appearance, str) or not appearance.strip():
            raise ValueError(f"KEYFRAME_APPEARANCE_TEXT_REQUIRED:{shot_id}:{entity_id}")
        if entity_id not in visible:
            continue  # Physical story presence is not permission to render it.
        appearance = appearance.strip()
        previous = str(states.get(entity_id) or "").strip()
        if appearance not in previous:
            states[entity_id] = f"{previous}；{appearance}" if previous else appearance
    if states != (result.get("entity_states") or {}):
        result["entity_states"] = states
    return result
