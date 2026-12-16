#!/usr/bin/env python3
"""contract_shapes.py -- one reader for the shapes a shot's ``props`` and ``sound`` can have in a generation contract.

SCRIPT_GIVEN_CONTRACT_SHAPES_V1 (ROAN order 《Everyday finds》 E01, device 0430, 2026-12-16).  Our own series get their
contract from ``screenplay_compile.py``: ``prompt_spec.props`` is a list of rows ``{"prop_id", "prop", ...}`` and
``prompt_spec.sound`` uses ``sfx`` / ``ambience``.  An order with a given script has no screenplay: the producer writes
the contract by hand, S1 and S2 accept it, and every S5-S8 reader that iterated ``props`` as rows met other shapes:

* ``{"reference_cards": ["PROP-TABLE", ...]}`` -- the episode-level shape used on a shot (the Q1 request crashed with
  ``'str' object has no attribute 'get'``; the S7 drift check would have crashed adding a dict to a list);
* ``["PROP-TABLE", ...]`` -- plain ids;
* ``sound.effects`` / ``sound.ambient`` -- read by nobody, so an authored effect was silently lost.

A prop given as a bare card id only says which card belongs to the shot, not that the prop is in frame (that shot list
holds the door that is only heard), so such a row carries ``"reference_only": True`` and is never "required visible".
Pure, free, never raises on a malformed value.
"""
from __future__ import annotations

from typing import Any

REFERENCE_ONLY = "reference_only"


def card_index(contract: Any) -> dict[str, dict[str, Any]]:
    """The episode's prop cards by id: ``props.reference_cards`` (or a plain ``props`` list), then
    ``non_character_entities``."""
    contract = contract if isinstance(contract, dict) else {}
    props = contract.get("props")
    cards = props.get("reference_cards") if isinstance(props, dict) else props
    out: dict[str, dict[str, Any]] = {}
    for row in [*(cards if isinstance(cards, list) else []),
                *(contract.get("non_character_entities") if isinstance(contract.get("non_character_entities"), list)
                  else [])]:
        if not isinstance(row, dict):
            continue
        for key in ("prop_id", "entity_id", "id", "asset_id"):
            if row.get(key):
                out.setdefault(str(row[key]), row)
    return out


def prop_rows(value: Any, cards: dict[str, dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """A shot's ``props`` value as rows.  Authored rows are returned as they are (same objects); ids become
    ``{"prop_id", "prop", "note", "reference_only": True}`` named from the episode's card when it is known."""
    if isinstance(value, dict):
        if isinstance(value.get("reference_cards"), list):
            value = value["reference_cards"]
        elif any(value.get(k) for k in ("prop_id", "prop", "entity_id")):
            value = [value]
        else:
            return []
    elif isinstance(value, str):
        value = [value]
    out: list[dict[str, Any]] = []
    for row in value if isinstance(value, (list, tuple)) else []:
        if isinstance(row, dict):
            out.append(row)
            continue
        pid = str(row or "").strip() if isinstance(row, (str, int)) else ""
        if not pid:
            continue
        card = (cards or {}).get(pid) or {}
        note = str(card.get("description_en") or card.get("description") or card.get("note") or "").strip()
        out.append({"prop_id": pid, "prop": str(card.get("name") or card.get("canonical_name") or pid),
                    **({"note": note} if note else {}), REFERENCE_ONLY: True})
    return out


def sound_rows(sound: Any, *keys: str) -> Any:
    """The first non-empty value of ``keys`` in a shot's ``sound`` block (None when there is none)."""
    if not isinstance(sound, dict):
        return None
    return next((sound[k] for k in keys if sound.get(k)), None)


def normalise(contract: Any) -> dict[str, Any]:
    """``contract`` with every shot's ``prompt_spec.props`` as rows.  The input is never changed; a contract that
    already has the standard shape comes back as the same object."""
    if not isinstance(contract, dict):
        return {}
    shots = contract.get("shots")
    if not isinstance(shots, list):
        return contract
    cards: dict[str, dict[str, Any]] | None = None
    out, changed = [], False
    for shot in shots:
        spec = shot.get("prompt_spec") if isinstance(shot, dict) else None
        props = spec.get("props") if isinstance(spec, dict) else None
        if props is None or (isinstance(props, list) and all(isinstance(r, dict) for r in props)):
            out.append(shot)
            continue
        cards = card_index(contract) if cards is None else cards
        out.append({**shot, "prompt_spec": {**spec, "props": prop_rows(props, cards)}})
        changed = True
    return {**contract, "shots": out} if changed else contract
