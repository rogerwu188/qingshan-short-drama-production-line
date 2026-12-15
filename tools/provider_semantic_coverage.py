#!/usr/bin/env python3
"""Fail-closed provider semantic coverage receipts.

The shared execution SHA proves that both renderers received the same plan.  It
does not prove that either renderer emitted every required fact.  This module
checks the rendered text itself and records one row per required execution
fact, keyed by a model-neutral fact id.
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any

try:
    from tools import spatial_dialogue_contract
except ModuleNotFoundError:
    import spatial_dialogue_contract  # type: ignore


SCHEMA = "qingshan.provider_semantic_coverage.v1_rendered_clause_evidence"


def _sha(value: object) -> str:
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _normal(value: object) -> str:
    return re.sub(r"\s+", "", str(value or "")).strip()


def required_fact_ids(plan: dict[str, Any]) -> list[str]:
    ids = ["ANCHOR.IDENTITY_PROP", "ANCHOR.SPACE_WEATHER", "CAMERA.PLAN"]
    if ('authorized_content_seconds' in (plan.get('duration_authority') or {})
            and abs(float(plan['duration_authority']['authorized_content_seconds']) - float(plan['duration_seconds'])) > 1e-6):
        ids.append('PACING.CONTENT_WINDOW')
    if plan.get("interaction_topology_required"):
        ids.append("PHYSICAL.INTERACTION_TOPOLOGY")
    if plan.get("combat_execution_required"):
        ids.append("COMBAT.EXECUTION_RULE")
    profile = plan.get("wuxia_combat_profile_selection") or {}
    if profile.get("status") == "SELECTED":
        ids.append("COMBAT.WUXIA_PROFILE_MODULE")
    transition = plan.get("transition") or {}
    if transition.get("incoming"):
        ids.append("TRANSITION.INCOMING")
    if transition.get("outgoing"):
        ids.append("TRANSITION.OUTGOING")
    beats = (plan.get("action_ir") or {}).get("causal_chains") or plan.get("beats") or []
    for index, beat in enumerate(beats, 1):
        prefix = f"BEAT.{index}"
        ids.extend((
            f"{prefix}.ENTRY", f"{prefix}.FORCE_ORIGIN", f"{prefix}.ACTION",
            f"{prefix}.EXIT",
        ))
        if str(beat.get("interaction_mode") or "NONE") != "NONE":
            ids.append(f"{prefix}.INTERACTION_MODE")
        if beat.get("contact_time_seconds") is not None:
            ids.append(f"{prefix}.CONTACT_TIME")
        if beat.get("contact_point"):
            ids.append(f"{prefix}.CONTACT_POINT")
        if beat.get("primary_feedback"):
            ids.append(f"{prefix}.PRIMARY_FEEDBACK")
        for secondary_index, _ in enumerate(beat.get("secondary_feedback") or [], 1):
            ids.append(f"{prefix}.SECONDARY_FEEDBACK.{secondary_index}")
        if beat.get("dialogue"):
            ids.append(f"{prefix}.DIALOGUE")
            if (beat.get("dialogue_delivery") or {}).get("chinese_characters_per_second") is not None:
                ids.append(f"{prefix}.DIALOGUE_DELIVERY")
        if beat.get("microexpression_cue"):
            ids.append(f"{prefix}.MICROEXPRESSION")
        if beat.get("body_sync_cue"):
            ids.append(f"{prefix}.BODY_SYNC")
        if beat.get("internal_transition_after"):
            ids.append(f"{prefix}.INTERNAL_TRANSITION_AFTER")
    for key in ("ambience", "foley", "action_sound"):
        for index, _ in enumerate((plan.get("sounds") or {}).get(key) or [], 1):
            ids.append(f"SOUND.{key.upper()}.{index}")
    for index, _ in enumerate(plan.get("environment_motion") or [], 1):
        ids.append(f"ENVIRONMENT_MOTION.{index}")
    for index, _ in enumerate(plan.get("voice_bindings") or [], 1):
        ids.append(f"VOICE_BINDING.{index}")
    # This admission is for the H3 projection. Do not silently change SD2's
    # historical coverage contract while repairing the two H3 renderers.
    if plan.get("model_family") == "MINIMAX_H3":
        for index, role in enumerate(plan.get("role_bindings") or [], 1):
            for key in spatial_dialogue_contract.declared(role.get("spatial_dialogue") or {}):
                ids.append(f"SPATIAL_DIALOGUE.{index}.{key.upper()}")
    return ids


DIRECTOR_PROMPT_V2 = "DIRECTOR_PROMPT_V2"


def director_v2_omitted_fact_ids(plan: dict[str, Any]) -> list[str]:
    """Facts a DIRECTOR_PROMPT_V2 prompt states another way, so they carry no clause of their own.

    Per beat: the microexpression / body-sync cues (replaced by what each subject in frame does, speaker
    and listeners), and -- only for a beat with no combat, no contact time and no evasion/threat mode --
    the interaction label, contact point and feedback rows (the adapter's "soles contact the floor" /
    "dialogue pressure triggers this body action" fillers).  Every other fact keeps its clause; the
    receipt lists what was omitted so it is auditable, never silent.
    """
    omitted: list[str] = []
    combat = bool(plan.get("combat_execution_required"))
    beats = (plan.get("action_ir") or {}).get("causal_chains") or plan.get("beats") or []
    for index, beat in enumerate(beats, 1):
        prefix = f"BEAT.{index}"
        omitted += [f"{prefix}.MICROEXPRESSION", f"{prefix}.BODY_SYNC"]
        mode = str(beat.get("interaction_mode") or "NONE")
        if combat or beat.get("contact_time_seconds") is not None or mode in {"EVASION", "THREAT_THRESHOLD"}:
            continue
        omitted += [f"{prefix}.INTERACTION_MODE", f"{prefix}.CONTACT_POINT", f"{prefix}.PRIMARY_FEEDBACK"]
        omitted += [f"{prefix}.SECONDARY_FEEDBACK.{k}" for k, _ in enumerate(beat.get("secondary_feedback") or [], 1)]
    return omitted


def build_semantic_coverage_receipt(
    *,
    plan: dict[str, Any],
    prompt_text: str,
    model_family: str,
    clause_evidence: dict[str, str],
    prompt_style: str | None = None,
) -> dict[str, Any]:
    required = required_fact_ids(plan)
    omitted: list[str] = []
    if prompt_style == DIRECTOR_PROMPT_V2:
        candidates = set(director_v2_omitted_fact_ids(plan))
        omitted = [fact_id for fact_id in required if fact_id in candidates]
        required = [fact_id for fact_id in required if fact_id not in candidates]
    rows = []
    failures = []
    normalized_prompt = _normal(prompt_text)
    for fact_id in required:
        evidence = str(clause_evidence.get(fact_id) or "").strip()
        covered = bool(evidence) and _normal(evidence) in normalized_prompt
        if not covered:
            failures.append(f"PROVIDER_SEMANTIC_FACT_UNCOVERED:{plan.get('unit_id')}:{fact_id}")
        rows.append({
            "fact_id": fact_id,
            "provider_clause_id": fact_id,
            "evidence_sha256": _sha(evidence) if evidence else None,
            "covered": covered,
        })
    fact_set = sorted(required)
    style = {"prompt_style": prompt_style, "style_omitted_fact_ids": omitted} if prompt_style else {}
    return {
        "schema": SCHEMA,
        "status": "PASS" if not failures else "FAIL",
        "unit_id": str(plan.get("unit_id") or "UNKNOWN"),
        "model_family": model_family,
        "execution_semantics_sha256": plan.get("execution_semantics_sha256"),
        "required_fact_count": len(required),
        "covered_fact_count": sum(row["covered"] for row in rows),
        "required_fact_set_sha256": _sha(fact_set),
        "coverage_rows": rows,
        "failures": failures,
        **style,
    }


def assert_equivalent_required_fact_sets(*receipts: dict[str, Any]) -> None:
    hashes = {row.get("required_fact_set_sha256") for row in receipts}
    if len(hashes) != 1 or any(row.get("status") != "PASS" for row in receipts):
        raise ValueError("PROVIDER_SEMANTIC_COVERAGE_SET_MISMATCH")
