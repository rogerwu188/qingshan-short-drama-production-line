#!/usr/bin/env python3
"""Aggregate exact-SHA keyframe/video content evidence into honest admissions.

This is not a new quality gate.  It is a fail-closed aggregator for already
registered gates so advisory reports and technical decode checks cannot be
misrepresented as content admission.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path
from typing import Any

try:
    from tools.provider_scope_projection import binding_role_for, has_known_namespace
except ModuleNotFoundError:  # pragma: no cover - flat sys.path deployments
    from provider_scope_projection import binding_role_for, has_known_namespace


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_REGISTRY = ROOT / "configs/GATE_REGISTRY_v3_20260716.json"
KEYFRAME_REQUIRED_GATES = (
    "CHARACTER-IDENTITY-ADMISSION",
    "SCENE-AUTHORITY-LOCK",
    "ACTION-SHOT-DESIGN-AND-STATE-HANDOFF",
    "PERIOD-ANACHRONISM-LOCK",
)
VIDEO_REQUIRED_GATES = (*KEYFRAME_REQUIRED_GATES, "DEFECT-TIER-TOLERANCE")
P0_OBJECTIVE_GATES = frozenset({
    "CHARACTER-IDENTITY-ADMISSION",
    "ACTION-SHOT-DESIGN-AND-STATE-HANDOFF",
    "PERIOD-ANACHRONISM-LOCK",
})
P0_OBJECTIVE_METHODS = {
    "CHARACTER-IDENTITY-ADMISSION": "INSIGHTFACE_COSINE_V1",
    "ACTION-SHOT-DESIGN-AND-STATE-HANDOFF": "VLM_STRUCTURED_STATE_QA_V1",
    "PERIOD-ANACHRONISM-LOCK": "CLOSED_SET_ANACHRONISM_OCR_V1",
}
NO_CHARACTER_IDENTITY_METHOD = "STRUCTURED_NO_VISIBLE_CHARACTER_V1"
POSE_EXEMPT_STILL_IDENTITY_METHOD = "REVIEWER_STRUCTURED_IDENTITY_POSE_EXEMPT_D16"  # nalu e14
#: render_style=anime (owner + boss 2026-11-19): InsightFace cannot separate anime characters, so the identity
#: P0 evidence is the reviewer's structured anime character-consistency review (render_style.py)
ANIME_VLM_IDENTITY_METHOD = "VLM_ANIME_CHARACTER_CONSISTENCY_V1"
ANIME_VLM_IDENTITY_QUESTION = "anime_character_design_matches_card"
ADVISORY_STATUSES = {"ADVISORY", "ADVISORY_NOT_A_GATE", "DIAGNOSTIC", "WARNING"}
PASS_STATUSES = {"PASS", "PASS_EXACT_SHA", "PASS_ORIGINAL_RESOLUTION"}
FAILURE_ATTRIBUTIONS = frozenset({
    "MISSING_REFERENCE_ANCHOR",
    "PROMPT_SEMANTICS",
    "SPACE_CHAIN_MISMATCH",
    "CANONICAL_MISMATCH",
    "MODEL_STOCHASTIC",
})
ATTRIBUTION_REQUIRED_CHANGE = {
    "MISSING_REFERENCE_ANCHOR": "REFERENCE_ANCHORS",
    "PROMPT_SEMANTICS": "PROMPT",
    "SPACE_CHAIN_MISMATCH": "SPACE_CHAIN",
    "CANONICAL_MISMATCH": "QA_TARGET",
    "MODEL_STOCHASTIC": "NONE",
}
# Variables an attribution has already cleared.  MODEL_STOCHASTIC says the
# reference anchor, the space chain and the QA target were all correct, so a
# reroll may re-sample the prompt but must not move any of those.
SETTLED_VARIABLES = frozenset({"REFERENCE_ANCHORS", "SPACE_CHAIN", "QA_TARGET"})


def _switch_coverage_declared(task: dict[str, Any]) -> bool:
    """Whether a repeated-attribution retry carries a redesign contract.

    SWITCH_COVERAGE_REQUIRED used to fire on the second same-attribution attempt
    with no way to satisfy it, so the code was unreachable-in-practice.  The
    coverage-redesign contract that answers it already exists in
    retry_cap_gate; this reuses that contract rather than adding a second one.
    """
    for key in ("coverage_redesign_contract", "execution_prompt_redesign_contract"):
        contract = task.get(key)
        if isinstance(contract, dict) and str(contract.get("status") or "").upper() == "PASS":
            return True
    return False
CHARACTER_ROLES = frozenset({"CHARACTER", "IDENTITY", "CHARACTER_REFERENCE", "SPEAKER"})
PROP_ROLES = frozenset({"PROP", "PROP_REFERENCE", "OBJECT", "OBJECT_REFERENCE"})
ACTION_ROLE_VERIFICATION_SCHEMA = "qingshan.exact_output_action_role_verification.v1"
ACTION_ROLE_STATES = frozenset({
    "PRE_CONTACT",
    "CONTACT_RESULT",
    "BRIDGE_STATE_NO_ACTION_OWNER_VISIBLE",
})
POPULATION_VERIFICATION_SCHEMA = "qingshan.exact_output_population_scope_verification.v1"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _resolve(value: Any, root: Path) -> Path:
    path = Path(str(value or ""))
    return path if path.is_absolute() else root / path


_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


def _technical_qa_line_owner_accepted(technical: dict[str, Any], declared_asset_sha: str) -> bool:
    """A raw TECHNICAL_FAIL may only be admitted on a genuine, sha-bound, never-
    self-issued line-owner order (roger_gate_acceptance.acceptance_record shape,
    e.g. nalu D-72).  Verified here independently, not trusted blind from the
    caller: this gate is the one place that guards against a forged/stale claim.
    """
    acceptance = technical.get("line_owner_acceptance")
    if not isinstance(acceptance, dict):
        return False
    if acceptance.get("self_issued") is not False:
        return False
    if not str(acceptance.get("issued_by") or "").strip():
        return False
    media_sha = str(acceptance.get("media_sha256") or "")
    bound_sha = str(acceptance.get("media_sha256_bound_by_order") or "")
    if not _SHA256_RE.match(media_sha) or media_sha != bound_sha:
        return False
    if media_sha != declared_asset_sha:
        return False
    if not acceptance.get("order_seq") or not acceptance.get("order_id"):
        return False
    return True


def _registered_gate_ids(registry: dict[str, Any]) -> set[str]:
    return {str(row.get("gate_id")) for row in registry.get("gates") or [] if row.get("gate_id")}


def _gate_parameters(registry: dict[str, Any], gate_id: str) -> dict[str, Any]:
    for row in registry.get("gates") or []:
        if row.get("gate_id") == gate_id:
            return row.get("parameters") or {}
    return {}


def _objective_p0_pass(
    gate_id: str, payload: dict[str, Any], registry: dict[str, Any]
) -> tuple[bool, str]:
    verification = payload.get("objective_verification") or {}
    method = str(verification.get("method") or "")
    expected = P0_OBJECTIVE_METHODS.get(gate_id)
    if gate_id == "CHARACTER-IDENTITY-ADMISSION" and method == "REVIEWER_STRUCTURED_BACK_CONTINUITY_D16_V1":
        try:
            try:
                from tools import keyframe_review_semantics as semantics
            except ModuleNotFoundError:
                import keyframe_review_semantics as semantics
            if (verification.get("measurement_scope") != "SINGLE_STILL_PER_KEYFRAME"
                    or payload.get("kind", "") not in ("", "KEYFRAME_VIDEO_SUBMIT")
                    or verification.get("decision") != "PASS"
                    or verification.get("face_verified") is not False
                    or verification.get("face_identity_review_answer") != "NOT_APPLICABLE"
                    or verification.get("face_measurement_status") != "NOT_APPLICABLE_BY_AUTHORED_BACK_VIEW"):
                raise ValueError("back_review_scope_or_decision_invalid")
            checks = verification.get("checks") or []
            if (len(checks) != 2 or {r.get("question_id") for r in checks}
                    != {"cast_exactly_as_declared", semantics.BACK_QUESTION}
                    or any(r.get("answer") != "PASS" for r in checks)):
                raise ValueError("back_review_checks_incomplete")
            proof = verification.get("back_view_review_proof") or {}
            rebuilt = semantics.validate_back_review(proof.get("request_item") or {}, proof,
                                                      verification.get("output_sha256"))
            if proof != rebuilt:
                raise ValueError("back_review_proof_mismatch")
            authored = proof["request_item"]["expectations"]["authored_back_view_review"]["authored_cast"]
            if set(verification.get("canonical_characters") or []) != {r["character_id"] for r in authored}:
                raise ValueError("back_review_cast_mismatch")
            return True, ""
        except (ValueError, OSError, KeyError, TypeError) as exc:
            return False, f"p0_authored_back_review_invalid:{exc}"
    if (
        gate_id == "CHARACTER-IDENTITY-ADMISSION"
        and method == NO_CHARACTER_IDENTITY_METHOD
    ):
        checks = verification.get("checks") or []
        if verification.get("canonical_characters") not in ([], None):
            return False, "p0_no_character_scope_has_canonical_character"
        if not checks or any(
            str(row.get("answer") or row.get("status") or "").upper() != "PASS"
            for row in checks
        ):
            return False, "p0_no_character_structured_checks_not_pass"
        return True, ""
    if (
        gate_id == "CHARACTER-IDENTITY-ADMISSION"
        and method == ANIME_VLM_IDENTITY_METHOD
    ):
        # only an anime evidence row, with declared characters and the anime question itself answered PASS
        if str(verification.get("render_style") or "").lower() != "anime":
            return False, "p0_anime_vlm_identity_requires_render_style_anime"
        if not list(verification.get("canonical_characters") or []):
            return False, "p0_anime_vlm_identity_requires_declared_characters"
        checks = verification.get("checks") or []
        anime_rows = [row for row in checks if row.get("question_id") == ANIME_VLM_IDENTITY_QUESTION]
        if not anime_rows:
            return False, "p0_anime_vlm_identity_evidence_missing"
        if any(str(row.get("reviewer_answer") or row.get("answer") or "").upper() not in {"PASS", "YES"}
               for row in anime_rows):
            return False, "p0_anime_vlm_identity_not_confirmed"
        if any(str(row.get("answer") or row.get("status") or "").upper() != "PASS" for row in checks):
            return False, "p0_anime_vlm_identity_structured_checks_not_pass"
        if str(verification.get("decision") or "").upper() != "PASS":
            return False, "p0_objective_decision_not_pass"
        return True, ""
    if (
        gate_id == "CHARACTER-IDENTITY-ADMISSION"
        and method == POSE_EXEMPT_STILL_IDENTITY_METHOD
    ):
        # nalu engine patch e14 (2026-09-13, SUPERVISOR_ORDERS seq=6 / D-16): a STILL keyframe
        # whose every declared visible character carries a non-frontal face_visibility reason
        # (profile, closed/lying eyes, back, far, hands-only) cannot be measured by frontal-plate
        # cosine; the reviewer's structured identity checks are the P0 evidence for that frame.
        # Scoped to KEYFRAME_VIDEO_SUBMIT; cosine thresholds and the video (multi-frame) route
        # are untouched.  A frame with any frontal measurable face still requires the cosine method.
        scope = str(verification.get("measurement_scope") or "")
        kind = str(payload.get("kind") or "")
        # the evidence row carries no request kind; this scope value is only ever written
        # by the nalu video_q2_builder for a VIDEO_ASSEMBLY unit
        video_exempt = scope == "VIDEO_UNIT_ALL_DECLARED_NOT_MEASURABLE_BY_POSE_D16"
        # nalu e14b (2026-09-13): the same D-16 exemption for a VIDEO unit in which every
        # declared character is non-frontal in every shot (OTS back, hands-only, far, profile).
        if not video_exempt and kind != "KEYFRAME_VIDEO_SUBMIT" and scope != "SINGLE_STILL_PER_KEYFRAME":
            return False, "p0_pose_exempt_only_for_still_keyframes_or_fully_exempt_video_units"
        declared = list(verification.get("canonical_characters") or [])
        exempt = verification.get("not_measurable_by_pose") or {}
        if not declared:
            return False, "p0_pose_exempt_requires_declared_characters"
        if any(not str(exempt.get(char_id) or "").strip() for char_id in declared):
            return False, "p0_pose_exempt_reason_missing_for_declared_character"
        checks = verification.get("checks") or []
        if not checks or any(
            str(row.get("answer") or row.get("status") or "").upper() != "PASS"
            for row in checks
        ):
            return False, "p0_pose_exempt_structured_checks_not_pass"
        if str(verification.get("decision") or "").upper() != "PASS":
            return False, "p0_objective_decision_not_pass"
        return True, ""
    if method != expected:
        return False, f"p0_objective_method_invalid:{method or 'MISSING'}"
    if str(verification.get("decision") or "").upper() != "PASS":
        return False, "p0_objective_decision_not_pass"
    if gate_id == "CHARACTER-IDENTITY-ADMISSION":
        return _declared_identity_measurements_pass(verification, registry)
    else:
        checks = verification.get("checks") or []
        if not checks or any(str(row.get("answer") or row.get("status") or "").upper() != "PASS" for row in checks):
            return False, "p0_structured_checks_not_pass"
    return True, ""


def _declared_identity_measurements_pass(verification: dict[str, Any], registry: dict[str, Any]) -> tuple[bool, str]:
    """Check declared subjects only; this never upgrades the overall identity result."""
    parameters = _gate_parameters(registry, "CHARACTER-IDENTITY-ADMISSION")
    if float(verification.get("pass_threshold", -1)) != float(
        parameters.get("embedding_cosine_pass_threshold", -2)
    ):
        return False, "p0_identity_threshold_not_registry_bound"
    decisions = verification.get("decisions") or []
    if not decisions or any(str(row.get("decision") or "") != "PASS" for row in decisions):
        return False, "p0_identity_sample_decision_not_pass"
    expected_entities = {
        str(value) for value in verification.get("canonical_characters") or [] if value
    }
    verified_entities = {
        str(row.get("character_id") or row.get("entity_id") or "")
        for row in decisions if isinstance(row, dict)
    }
    if expected_entities and not expected_entities.issubset(verified_entities):
        return False, "p0_identity_canonical_character_coverage_incomplete"
    output_sha = str(verification.get("output_sha256") or "")
    if output_sha and any(
        str(row.get("output_sha256") or output_sha) != output_sha
        for row in decisions if isinstance(row, dict)
    ):
        return False, "p0_identity_decision_output_sha_mismatch"
    if int(verification.get("canonical_views_min") or 0) < int(parameters.get("canonical_views_min", 3)):
        return False, "p0_identity_canonical_views_below_registry"
    if int(verification.get("sample_frames_per_source_min") or 0) < int(
        parameters.get("sample_frames_per_source_min", 3)
    ):
        return False, "p0_identity_samples_below_registry"
    return True, ""


def _entity_ids(rows: Any, key: str) -> set[str]:
    if not isinstance(rows, list):
        return set()
    values: set[str] = set()
    for row in rows:
        value = row.get(key) if isinstance(row, dict) else row
        if value:
            values.add(str(value))
    return values


def _canonical_entities(task: dict[str, Any]) -> tuple[set[str], set[str]]:
    """Return the exact characters/props declared visible in this unit.

    The function intentionally does not mine free-form prompt text.  A paid
    task must carry a mechanical canonical declaration (directly, through its
    prompt contract, or through the locked blocking plan).
    """
    contract = task.get("prompt_contract") or {}
    exempt = {
        str(value) for value in (task.get("identity_authority_exempt_character_ids") or []) if value
    }
    characters = set(map(str, task.get("canonical_characters") or []))
    characters.update(map(str, task.get("visible_characters") or []))
    characters.update(map(str, contract.get("visible_characters") or []))
    props = set(map(str, task.get("canonical_props") or []))
    props.update(map(str, contract.get("canonical_props") or []))
    # Blocking also carries offscreen dialogue owners for action continuity.
    # Only an explicit offscreen declaration in EVERY authored cast occurrence
    # can exclude that ledger row. Explicit canonical/visible declarations above
    # still win, and a later visible appearance still requires an image anchor.
    cast_visibility: dict[str, list[bool]] = {}
    for spec in task.get("ordered_prompt_specs") or []:
        for member in spec.get("cast") or []:
            cid = str(member.get("character_id") or "")
            if cid:
                cast_visibility.setdefault(cid, []).append(
                    member.get("face_visibility") == "OFFSCREEN_VOICE_ONLY")
    offscreen_only = {cid for cid, flags in cast_visibility.items() if all(flags)}
    for key in ("blocking", "action_end_blocking"):
        block = task.get(key) or {}
        characters.update(_entity_ids(block.get("characters"), "character_id") - offscreen_only)
        props.update(_entity_ids(block.get("props"), "prop_id"))
    return {value for value in characters if value and value not in exempt}, {value for value in props if value}


def _normalize_reference_path(value: Any, root: Path) -> str:
    path = Path(str(value or ""))
    return str((path if path.is_absolute() else root / path).resolve()) if value else ""


def _transmitted_reference_paths(task: dict[str, Any], root: Path) -> set[str]:
    rows = task.get("reference_image_sequence")
    if isinstance(rows, list) and rows:
        return {
            _normalize_reference_path(row.get("path") or row.get("asset_path"), root)
            for row in rows if isinstance(row, dict) and (row.get("path") or row.get("asset_path"))
        }
    return {_normalize_reference_path(value, root) for value in task.get("reference_images") or [] if value}


def _reference_bindings(task: dict[str, Any]) -> list[dict[str, Any]]:
    sequence = task.get("reference_image_sequence")
    if isinstance(sequence, list) and sequence:
        return [row for row in sequence if isinstance(row, dict)]
    rows = task.get("reference_bindings")
    if not isinstance(rows, list):
        rows = (task.get("prompt_contract") or {}).get("reference_bindings")
    if not isinstance(rows, list):
        rows = task.get("reference_entity_bindings")
    return [row for row in (rows or []) if isinstance(row, dict)]


def _requires_exact_action_role_evidence(task: dict[str, Any]) -> bool:
    """Return whether a video start frame must prove physical role topology.

    Identity/scene admission cannot establish who initiates an interaction,
    who receives it, or who owns a weapon/prop.  Physical-interaction and
    combat units therefore opt into a separate exact-output proof that is
    checked before any paid provider submission.
    """
    machine_contract = task.get("machine_contract") or {}
    topology = (
        task.get("interaction_topology_contract")
        or machine_contract.get("interaction_topology_contract")
        or {}
    )
    combat = task.get("combat_contract") or machine_contract.get("combat_contract") or {}
    return bool(
        task.get("require_exact_output_action_role_evidence") is True
        or (isinstance(topology, dict) and topology.get("required") is True)
        or (isinstance(combat, dict) and combat.get("required") is True)
        or task.get("combat_unit") is True
    )


def _validate_action_role_verification(
    verification: Any,
    *,
    expected_sha: str,
) -> list[str]:
    failures: list[str] = []
    if not isinstance(verification, dict):
        return ["Q1_ACTION_ROLE_VERIFICATION_MISSING"]
    if verification.get("schema") != ACTION_ROLE_VERIFICATION_SCHEMA:
        failures.append("Q1_ACTION_ROLE_VERIFICATION_INVALID")
    # A line-owner default acceptance (nalu action_role_evidence_writer, pseudo-gate ACTION-ROLE-EVIDENCE)
    # keeps the review's real FAIL answers and waives exactly the blockers its sha-bound order names.
    accepted: set[str] = set()
    status = str(verification.get("status") or "").upper()
    if status == "ACCEPTED_BY_LINE_OWNER_ORDER":
        record = verification.get("line_owner_acceptance")
        if (not isinstance(record, dict) or record.get("self_issued") is not False
                or record.get("gate_id") != "ACTION-ROLE-EVIDENCE" or record.get("gate_status_kept") != "FAIL"
                or not record.get("order_seq") or not expected_sha
                or record.get("media_sha256") != expected_sha
                or record.get("media_sha256_bound_by_order") != expected_sha):
            failures.append("Q1_ACTION_ROLE_VERIFICATION_INVALID")
        else:
            unit = str(verification.get("unit_id") or record.get("media_item_id") or "")
            accepted = {str(d).split(":", 1)[1].split(":")[0] for d in record.get("accepted_detectors") or []
                        if str(d).startswith(f"{unit}:")}
    elif status != "PASS":
        failures.append("Q1_ACTION_ROLE_VERIFICATION_INVALID")
    reviewed_sha = str(verification.get("reviewed_asset_sha256") or "")
    if not expected_sha or reviewed_sha != expected_sha:
        failures.append("Q1_ACTION_ROLE_SHA_MISMATCH")
    if (str(verification.get("interaction_state") or "").upper() not in ACTION_ROLE_STATES
            and "INTERACTION_STATE_NOT_DECIDED" not in accepted):
        failures.append("Q1_ACTION_ROLE_VERIFICATION_INVALID")
    if not str(verification.get("initiator_entity_id") or ""):
        failures.append("Q1_ACTION_ROLE_INITIATOR_MISSING")
    if not str(verification.get("target_entity_id") or ""):
        failures.append("Q1_ACTION_ROLE_TARGET_MISSING")
    if verification.get("forbidden_role_reversal") is not True and "ROLE_REVERSAL_NOT_EXCLUDED" not in accepted:
        failures.append("Q1_ACTION_ROLE_REVERSAL_NOT_FORBIDDEN")
    if not isinstance(verification.get("prop_ownership"), list):
        failures.append("Q1_ACTION_ROLE_VERIFICATION_INVALID")
    return list(dict.fromkeys(failures))


def _validate_population_scope_verification(
    verification: Any, *, expected_sha: str, expected_total: int, expected_background: int = 0,
) -> list[str]:
    if not isinstance(verification, dict):
        return ["Q1_POPULATION_SCOPE_VERIFICATION_MISSING"]
    failures: list[str] = []
    if verification.get("schema") != POPULATION_VERIFICATION_SCHEMA:
        failures.append("Q1_POPULATION_SCOPE_VERIFICATION_INVALID")
    if str(verification.get("status") or "").upper() != "PASS":
        failures.append("Q1_POPULATION_SCOPE_VERIFICATION_INVALID")
    if str(verification.get("reviewed_asset_sha256") or "") != expected_sha:
        failures.append("Q1_POPULATION_SCOPE_SHA_MISMATCH")
    if verification.get("expected_visible_living_entity_count") != expected_total:
        failures.append("Q1_POPULATION_SCOPE_EXPECTED_COUNT_MISMATCH")
    if verification.get("observed_visible_living_entity_count") != expected_total:
        failures.append("Q1_POPULATION_SCOPE_OBSERVED_COUNT_MISMATCH")
    # An unbound entity is any living thing in frame with no identity binding.
    # The projection declares how many of those the unit expects, so observing
    # fewer is as much a mismatch as observing more.
    declared_unbound = verification.get("expected_unbound_living_entity_count")
    if declared_unbound is not None and declared_unbound != expected_background:
        failures.append("Q1_POPULATION_SCOPE_EXPECTED_UNBOUND_MISMATCH")
    if verification.get("observed_unbound_living_entity_count") != expected_background:
        failures.append("Q1_POPULATION_SCOPE_UNBOUND_ENTITY_COUNT_MISMATCH")
    return list(dict.fromkeys(failures))


def population_scope_from_q1(
    q1_dir: Path, *, episode: str, unit_id: str, expected_sha: str,
    projection: dict[str, Any], entity_contract: dict[str, Any], root: Path = ROOT,
) -> dict[str, Any]:
    """Project existing exact-image Q1 observations, never planned counts, into S6.

    This is not a new review or an acceptance override.  In particular a tolerated
    extra shoulder/person remains an observed unbound entity and FAIL here.  The
    caller may still advance other ready units; it must not manufacture a clean
    population from the Q1's overall ADMITTED_WITH_P2 result.
    """
    result: dict[str, Any] = {
        "schema": POPULATION_VERIFICATION_SCHEMA, "episode": episode, "unit_id": unit_id,
        "status": "FAIL", "reviewed_asset_sha256": expected_sha,
        "expected_visible_living_entity_count": projection.get("visible_living_entity_instance_total"),
        "expected_unbound_living_entity_count": projection.get("background_population_count", 0),
        "observed_visible_living_entity_count": None,
        "observed_unbound_living_entity_count": None,
        "method": "EXACT_Q1_CLOSED_SCOPE_OBSERVATION_PROJECTION_V1",
        "not_a_new_visual_review": True, "failures": [],
    }
    failures = result["failures"]
    try:
        request_path = q1_dir / "admission_request.json"
        request = json.loads(request_path.read_text(encoding="utf-8"))
        if (request.get("episode") != episode or request.get("unit_id") != unit_id
                or request.get("asset_sha256") != expected_sha):
            raise ValueError("Q1_POPULATION_REQUEST_BINDING_MISMATCH")
        asset = _resolve(request.get("asset_path"), root)
        if not expected_sha or not asset.is_file() or sha256_file(asset) != expected_sha:
            raise ValueError("Q1_POPULATION_CURRENT_ASSET_SHA_MISMATCH")
        evidence_rows = [r for r in request.get("evidence", [])
                         if r.get("gate_id") == "ACTION-SHOT-DESIGN-AND-STATE-HANDOFF"]
        if len(evidence_rows) != 1:
            raise ValueError("Q1_POPULATION_SOURCE_EVIDENCE_MISSING")
        row = evidence_rows[0]
        evidence_path = _resolve(row.get("evidence_path"), root)
        if sha256_file(evidence_path) != row.get("evidence_sha256"):
            raise ValueError("Q1_POPULATION_SOURCE_EVIDENCE_SHA_MISMATCH")
        evidence = json.loads(evidence_path.read_text(encoding="utf-8"))
        if (evidence.get("episode") != episode or evidence.get("unit_id") != unit_id
                or evidence.get("reviewed_asset_sha256") != expected_sha
                or row.get("reviewed_asset_sha256") != expected_sha):
            raise ValueError("Q1_POPULATION_SOURCE_ASSET_MISMATCH")
        verification = evidence.get("objective_verification") or {}
        if verification.get("method") != "VLM_STRUCTURED_STATE_QA_V1":
            raise ValueError("Q1_POPULATION_SOURCE_METHOD_INVALID")
        review_path = _resolve(verification.get("review_file"), root)
        if sha256_file(review_path) != verification.get("review_file_sha256"):
            raise ValueError("Q1_POPULATION_REVIEW_SHA_MISMATCH")
        review = json.loads(review_path.read_text(encoding="utf-8"))
        if review.get("episode") != episode or review.get("kind") != "keyframe":
            raise ValueError("Q1_POPULATION_REVIEW_SCOPE_MISMATCH")
        source_items = [item for item in review.get("items", [])
                        if item.get("item_id") == request.get("shot_id")
                        and (item.get("request_item") or {}).get("unit_id") == unit_id]
        if len(source_items) != 1:
            raise ValueError("Q1_POPULATION_REVIEW_ITEM_MISSING")
        item = source_items[0]
        media = [m for m in item["request_item"].get("media", []) if m.get("role") == "KEYFRAME"]
        if (len(media) != 1 or media[0].get("sha256") != expected_sha
                or _resolve(media[0].get("path"), root).resolve() != asset.resolve()):
            raise ValueError("Q1_POPULATION_REVIEW_MEDIA_MISMATCH")
        observed = item.get("observed") or {}
        if observed != verification.get("observed"):
            raise ValueError("Q1_POPULATION_OBSERVATION_CONTENT_MISMATCH")
        checks = {c.get("question_id"): c.get("reviewer_answer", c.get("answer"))
                  for c in verification.get("checks", [])}
        for name in ("cast_exactly_as_declared", "props_exactly_as_declared"):
            if checks.get(name) != (item.get("answers") or {}).get(name):
                raise ValueError("Q1_POPULATION_CHECK_CONTENT_MISMATCH:" + name)
            # This projection proves living-entity cardinality. A prop detail
            # failure remains in the independent action/state admission gate;
            # it cannot erase an explicit, resolved observation here. Missing
            # or extra creatures still fail the exact entity counts below.
            if name == "cast_exactly_as_declared" and checks.get(name) != "PASS":
                failures.append("Q1_POPULATION_REVIEW_NOT_PASS:" + name)
        result.update({
            "reviewer": verification.get("reviewer"), "review_method": verification.get("review_method"),
            "reviewed_at": evidence.get("reviewed_at"), "observation": item.get("observation"),
            "source_q1_request": {"path": str(request_path), "sha256": sha256_file(request_path)},
            "source_q1_evidence": {"path": str(evidence_path), "sha256": row["evidence_sha256"]},
            "source_review": {"path": str(review_path), "sha256": verification["review_file_sha256"]},
            "source_checks": checks, "source_observed": observed,
        })
        character_names: dict[str, set[str]] = {}
        prop_names: dict[str, set[str]] = {}
        living_props: set[str] = set()
        for entity in entity_contract.get("character_entities", []):
            eid = str(entity.get("character_id") or "")
            for name in [eid, entity.get("canonical_name"), *(entity.get("aliases") or [])]:
                if name and eid:
                    character_names.setdefault(str(name), set()).add(eid)
        for entity in entity_contract.get("non_character_entities", []):
            eid = str(entity.get("entity_id") or "")
            for name in [eid, entity.get("name"), *(entity.get("aliases") or [])]:
                if name and eid:
                    prop_names.setdefault(str(name), set()).add(eid)
            if str(entity.get("kind") or "").upper() in {"ANIMAL", "CREATURE"}:
                living_props.add(eid)
        counts: dict[str, int] = {}
        unbound: list[str] = []
        # Optional explicit visual classification, bound to the same review SHA.
        # Never infer nonliving from a prop-check waiver or from missing identity.
        nonliving = observed.get("observed_nonliving_props", [])
        if (not isinstance(nonliving, list)
                or any(not isinstance(v, str) or v not in observed.get("observed_visible_props", [])
                       for v in nonliving)):
            raise ValueError("Q1_POPULATION_NONLIVING_OBSERVATION_INVALID")
        for field, names, only_living in (
            ("observed_visible_characters", character_names, False),
            ("observed_visible_props", prop_names, True),
        ):
            values = observed.get(field)
            if not isinstance(values, list):
                raise ValueError("Q1_POPULATION_OBSERVATION_LIST_MISSING:" + field)
            for value in values:
                matches = names.get(str(value), set())
                if only_living and value in nonliving:
                    if matches & living_props or character_names.get(str(value)):
                        failures.append("Q1_POPULATION_NONLIVING_CLASSIFICATION_CONFLICT:" + str(value))
                    elif not matches and str(value).startswith("UNDECLARED:"):
                        continue
                if not only_living and str(value).startswith("UNDECLARED:"):
                    unbound.append(str(value))
                    continue
                if len(matches) != 1:
                    failures.append("Q1_POPULATION_OBSERVED_ENTITY_UNRESOLVED:" + str(value))
                    continue
                eid = next(iter(matches))
                if not only_living or eid in living_props:
                    counts[eid] = counts.get(eid, 0) + 1
        expected_counts = projection.get("visible_entity_instance_counts")
        if not isinstance(expected_counts, dict) or any(type(n) is not int or n != 1 for n in expected_counts.values()):
            # A presence list cannot prove a multi-instance group or its cardinality.
            failures.append("Q1_POPULATION_EXPLICIT_INSTANCE_REVIEW_REQUIRED")
        elif counts != expected_counts:
            failures.append("Q1_POPULATION_OBSERVED_ENTITY_COUNTS_MISMATCH")
        result.update({
            "observed_visible_living_entity_counts": counts,
            "observed_visible_living_entity_count": sum(counts.values()) + len(unbound),
            "observed_unbound_living_entity_count": len(unbound),
            "observed_unbound_living_entities": unbound,
        })
        if result["observed_visible_living_entity_count"] != result["expected_visible_living_entity_count"]:
            failures.append("Q1_POPULATION_SCOPE_OBSERVED_COUNT_MISMATCH")
        if result["observed_unbound_living_entity_count"] != result["expected_unbound_living_entity_count"]:
            failures.append("Q1_POPULATION_SCOPE_UNBOUND_ENTITY_COUNT_MISMATCH")
        if not failures:
            result["status"] = "PASS"
    except (OSError, ValueError, KeyError, TypeError) as exc:
        failures.append(str(exc))
    return result


def precheck_submission_inputs(
    task: dict[str, Any],
    asset_catalog: dict[str, Any] | None = None,
    *,
    enforce: bool = True,
    root: Path = ROOT,
) -> dict[str, Any]:
    """Check canonical entity anchors before any paid image/video POST."""
    characters, props = _canonical_entities(task)
    contract = task.get("prompt_contract") or {}
    declaration_present = any(
        key in task for key in (
            "canonical_characters", "visible_characters", "canonical_props",
            "blocking", "action_end_blocking",
        )
    ) or any(key in contract for key in ("visible_characters", "canonical_props"))
    transmitted = _transmitted_reference_paths(task, root)
    bindings = _reference_bindings(task)
    bound_characters: set[str] = set()
    bound_props: set[str] = set()
    reference_semantics_failures: list[str] = []
    path_to_identity_entities: dict[str, set[str]] = {}
    declared_entities = characters | props | {
        str(value) for value in (task.get("identity_authority_exempt_character_ids") or []) if value
    }
    for row in bindings:
        entity_id = str(row.get("entity_id") or "")
        role = str(row.get("role") or "").upper()
        path = _normalize_reference_path(row.get("path") or row.get("asset_path"), root)
        # A catalog entry or manifest binding is not enough: the referenced
        # file must also be in the exact sequence sent to the provider.
        if not entity_id or not path or (transmitted and path not in transmitted):
            continue
        binding_role = binding_role_for(entity_id, role)
        # The declared role and the machine id namespace have to agree.  A
        # scene/location plate labelled as an identity, or a character plate
        # labelled as scenery, is a slot that got swapped somewhere upstream;
        # nothing downstream used to notice, because only role-less ids and
        # file SHAs were ever compared.
        namespace_role = binding_role_for(entity_id, None)
        # An id with no recognised namespace carries no claim to contradict.  Location ids are authored
        # free-form (the scene binding's entity_id is the script's location_id), so a scene plate of
        # ROYAL_HALL was read as an identity id and failed every S5 precheck of a new series (fleet device
        # ...1485 JA-01 E01, 2026-11-19).  Only a declared non-identity role is trusted this way, and never
        # for an id the unit declares as one of its characters or props.
        if (binding_role == "NON_IDENTITY" and not has_known_namespace(entity_id)
                and entity_id not in declared_entities):
            namespace_role = binding_role
        if binding_role != namespace_role:
            # The role claim and the id namespace disagree about what this
            # plate is.  An explicit role that contradicts the namespace is the
            # swapped-slot signature, whichever way round it goes.
            reference_semantics_failures.append("REFERENCE_ROLE_NAMESPACE_CONFLICT:" + entity_id)
        if role in CHARACTER_ROLES and namespace_role != "IDENTITY":
            reference_semantics_failures.append("REFERENCE_IDENTITY_ROLE_NOT_A_CHARACTER:" + entity_id)
        if binding_role == "IDENTITY":
            path_to_identity_entities.setdefault(path, set()).add(entity_id)
        if role in CHARACTER_ROLES or entity_id.startswith("CHAR-"):
            bound_characters.add(entity_id)
        if role in PROP_ROLES or entity_id.startswith("PROP-"):
            bound_props.add(entity_id)
    # One image may legitimately serve several roles only when they are not
    # identity roles: two different characters cannot share one face plate.
    for path, entities in path_to_identity_entities.items():
        if len(entities) > 1:
            reference_semantics_failures.append(
                "REFERENCE_IDENTITY_PLATE_SHARED_BY:" + ",".join(sorted(entities))
            )
    # Provider reference exclusion (tools/provider_reference_exclusions.py): a prop plate the provider
    # refuses may be declared transmitted=false with a reason; its binding still names the prop, so it is
    # bound by declaration, not missing.  Identity plates can never be excluded.
    for row in task.get("reference_bindings") or []:
        if (isinstance(row, dict) and row.get("transmitted") is False
                and str(row.get("transport_excluded_reason") or "").strip()
                and (str(row.get("role") or "").upper() in PROP_ROLES or str(row.get("entity_id") or "").startswith("PROP-"))):
            bound_props.add(str(row.get("entity_id") or ""))
    missing_characters = sorted(characters - bound_characters)
    missing_props = sorted(props - bound_props)
    catalog = asset_catalog or task.get("anchor_asset_catalog") or {}
    available = catalog.get("entities") if isinstance(catalog, dict) else {}
    if not isinstance(available, dict):
        available = {}
    missing = missing_characters + missing_props
    media_stage = str(task.get("media_stage") or "KEYFRAME").upper()
    semantic_policy_declared = "require_semantic_anchor_evidence" in task
    semantic_policy = (
        True if media_stage == "VIDEO"
        else bool(task.get("require_semantic_anchor_evidence"))
    )
    semantic_policy_failures: list[str] = []
    if media_stage == "VIDEO" and not semantic_policy_declared:
        semantic_policy_failures.append("SEMANTIC_ANCHOR_POLICY_NOT_DECLARED")
    elif media_stage == "VIDEO" and task.get("require_semantic_anchor_evidence") is not True:
        semantic_policy_failures.append("SEMANTIC_ANCHOR_POLICY_DISABLED_FOR_VIDEO")
    semantic_evidence_missing: list[str] = []
    semantic_evidence_invalid: list[str] = []
    action_role_evidence_required = (
        media_stage == "VIDEO" and _requires_exact_action_role_evidence(task)
    )
    action_role_evidence_failures: list[str] = []
    population_evidence_failures: list[str] = []
    start_frame_admission: dict[str, Any] | None = None
    if semantic_policy and media_stage == "VIDEO":
        admission_value = task.get("start_frame_admission_ref") or task.get("q1_admission_result")
        admission_path = _resolve(admission_value, root)
        if not admission_value or not admission_path.is_file():
            semantic_evidence_missing.append("Q1_ADMITTED_START_FRAME")
        else:
            try:
                start_frame_admission = json.loads(admission_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                semantic_evidence_invalid.append("Q1_ADMISSION_UNREADABLE")
            if start_frame_admission is not None:
                status = str(start_frame_admission.get("status") or "")
                downstream = str(start_frame_admission.get("downstream_status") or "")
                admitted_sha = str(start_frame_admission.get("asset_sha256") or "")
                expected_sha = str(task.get("exact_first_frame_sha256") or task.get("start_frame_sha256") or "")
                # A start frame the line owner admitted by a GATE_FAIL_ACCEPTANCE order (nalu
                # accept_q1_row) keeps the engine's FAIL beside it and is admitted only for the exact
                # still its acceptance record is bound to (miniPC 400334 《画皮》 E01-VU-015, 2026-10-16).
                owner = start_frame_admission.get("line_owner_acceptance") or {}
                owner_admitted = (status == "ADMITTED_BY_LINE_OWNER_ORDER" and isinstance(owner, dict)
                                  and bool(expected_sha) and str(owner.get("media_sha256") or "") == expected_sha)
                if status not in {"ADMITTED", "ADMITTED_WITH_P2"} and not owner_admitted:
                    semantic_evidence_invalid.append("Q1_START_FRAME_NOT_ADMITTED")
                if downstream and downstream != "ADMITTED_FOR_VIDEO_SUBMIT":
                    semantic_evidence_invalid.append("Q1_DOWNSTREAM_STATUS_INVALID")
                if not expected_sha or admitted_sha != expected_sha:
                    semantic_evidence_invalid.append("Q1_START_FRAME_SHA_MISMATCH")
                if start_frame_admission.get("standing_policy_admission") is not None:
                    try:
                        try:
                            from tools.minor_composition_policy import verify_admission
                        except ModuleNotFoundError:
                            from minor_composition_policy import verify_admission
                        verify_admission(start_frame_admission["standing_policy_admission"],
                                         episode=str(task.get("episode") or ""),
                                         unit_id=str(task.get("unit_id") or task.get("task_key") or ""),
                                         asset_sha256=expected_sha)
                    except (OSError, ValueError, KeyError, TypeError) as exc:
                        semantic_evidence_invalid.append("Q1_STANDING_POLICY_INVALID:" + str(exc))
                if action_role_evidence_required:
                    action_role_evidence_failures.extend(
                        _validate_action_role_verification(
                            start_frame_admission.get("action_role_verification"),
                            expected_sha=expected_sha,
                        )
                    )
                episode_match = re.match(r"E(\d+)", str(task.get("episode") or "").upper())
                projection = task.get("provider_scope_projection") or {}
                # A unit only has a population to verify when its projection
                # declares one.  The episode threshold alone meant the check was
                # dead for every episode below it regardless of what the unit
                # actually declared, which is how the field stayed empty.
                population_policy_active = bool(
                    projection.get("population_scope_verification_required")
                ) or (episode_match and int(episode_match.group(1)) >= 57)
                if population_policy_active and projection:
                    population_evidence_failures.extend(
                        _validate_population_scope_verification(
                            start_frame_admission.get("population_scope_verification"),
                            expected_sha=expected_sha,
                            expected_total=int(projection.get("visible_living_entity_instance_total") or 0),
                            expected_background=int(projection.get("background_population_count") or 0),
                        )
                    )
    elif semantic_policy:
        entity_rows: dict[str, list[dict[str, Any]]] = {}
        # A prop plate withheld from the provider (transmitted=false, declared reason) is not in
        # reference_image_sequence, so `bindings` does not carry it; its retained binding is still the
        # prop's authority and holds the evidence (device ...0736 E09 S5, 2026-11-13: the anchor check
        # above accepted the excluded mask, this loop then reported its evidence missing).
        excluded_prop_rows = [
            row for row in task.get("reference_bindings") or []
            if isinstance(row, dict) and row.get("transmitted") is False
            and str(row.get("transport_excluded_reason") or "").strip()
            and (str(row.get("role") or "").upper() in PROP_ROLES
                 or str(row.get("entity_id") or "").startswith("PROP-"))
        ]
        for row in [*bindings, *excluded_prop_rows]:
            entity_id = str(row.get("entity_id") or "")
            if entity_id in characters or entity_id in props:
                entity_rows.setdefault(entity_id, []).append(row)
        for entity_id in sorted(characters | props):
            rows = entity_rows.get(entity_id) or []
            valid = False
            for row in rows:
                source_value = row.get("source_component_path") or row.get("path") or row.get("asset_path")
                source_path = _resolve(source_value, root)
                declared_source_sha = str(row.get("source_component_sha256") or row.get("sha256") or "")
                qa_value = row.get("qa_report") or row.get("semantic_qa_report")
                origin = str(row.get("asset_origin") or "")
                if (
                    source_value and source_path.is_file()
                    and declared_source_sha == sha256_file(source_path)
                    and qa_value and _resolve(qa_value, root).is_file()
                    and origin in {
                        "CANONICAL_NATIVE_REGISTRY", "CANONICAL_PROP_REGISTRY",
                        "ADMITTED_PRIOR_EPISODE_NATIVE", "EPISODE_NEW_ASSET",
                    }
                ):
                    valid = True
                    break
            if not valid:
                semantic_evidence_missing.append(entity_id)
    failures: list[str] = list(semantic_policy_failures)
    if not declaration_present:
        failures.append("CANONICAL_ENTITY_DECLARATION_MISSING")
    if reference_semantics_failures:
        failures.append("REFERENCE_ROLE_SEMANTICS_INVALID")
    if missing:
        failures.append("MISSING_ANCHOR_FOR_CANONICAL_ENTITY")
    if semantic_evidence_missing:
        failures.append("SEMANTIC_ANCHOR_EVIDENCE_MISSING")
    if semantic_evidence_invalid:
        failures.append("SEMANTIC_ANCHOR_EVIDENCE_INVALID")
    failures.extend(reference_semantics_failures)
    failures.extend(action_role_evidence_failures)
    failures.extend(population_evidence_failures)
    status = "PASS" if not failures else ("FAIL" if enforce else "WARNING")
    # An attribution alone cannot tell a determinate machine finding apart from
    # a reviewer's hunch, and the retry rules treat those differently.  Record
    # how confident this gate is in its own cause: DETERMINATE findings come
    # from a comparison that cannot be wrong (a missing file, a SHA mismatch, a
    # role/namespace conflict), INFERRED ones from a rule this gate applied.
    cause_confidence = (
        "DETERMINATE"
        if (
            missing or semantic_evidence_missing or semantic_evidence_invalid
            or reference_semantics_failures
        )
        else "INFERRED" if failures else "NOT_APPLICABLE"
    )
    return {
        "schema": "qingshan.submission_input_precheck.v2",
        "gate_id": "CHARACTER-IDENTITY-ADMISSION",
        "check_stage": "BEFORE_PAID_SUBMIT",
        "status": status,
        "failure_code": failures[0] if failures else None,
        "failure_attribution": (
            "MISSING_REFERENCE_ANCHOR"
            if missing or semantic_evidence_missing or semantic_evidence_invalid
            else "CANONICAL_MISMATCH" if failures else None
        ),
        "cause_confidence": cause_confidence,
        "reference_role_semantics_failures": reference_semantics_failures,
        "failures": failures,
        "canonical_entity_declaration_present": declaration_present,
        "canonical_characters": sorted(characters),
        "canonical_props": sorted(props),
        "bound_characters": sorted(bound_characters),
        "bound_props": sorted(bound_props),
        "missing_characters": missing_characters,
        "missing_props": missing_props,
        "available_library_anchors": {
            entity_id: available.get(entity_id) for entity_id in missing if available.get(entity_id)
        },
        "media_stage": media_stage,
        "semantic_anchor_policy_enforced": semantic_policy,
        "semantic_anchor_policy_declared": semantic_policy_declared,
        "semantic_evidence_missing": semantic_evidence_missing,
        "semantic_evidence_invalid": semantic_evidence_invalid,
        "action_role_evidence_required": action_role_evidence_required,
        "action_role_evidence_status": (
            "PASS" if action_role_evidence_required and not action_role_evidence_failures
            else "FAIL" if action_role_evidence_required
            else "NOT_REQUIRED"
        ),
        "action_role_evidence_failures": action_role_evidence_failures,
        "population_scope_evidence_status": (
            "PASS" if not population_evidence_failures else "FAIL"
        ),
        "population_scope_evidence_failures": population_evidence_failures,
        "enforced": enforce,
    }


def compute_input_template_id(task: dict[str, Any]) -> str:
    """Stable grouping key; computing it never serializes provider submits."""
    characters, _props = _canonical_entities(task)
    payload = {
        "space_chain_id": task.get("space_chain_id") or task.get("global_space_map_id"),
        "reference_spec": [
            {"role": row.get("role"), "entity_id": row.get("entity_id")}
            for row in _reference_bindings(task)
        ],
        "prompt_template": task.get("prompt_template_id") or task.get("prompt_contract_version"),
        "character_group": sorted(characters),
    }
    return hashlib.sha256(
        json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


def aggregate_template_defects(tasks: list[dict[str, Any]]) -> dict[str, Any]:
    """Find repeated same-cause failures without introducing a canary wait."""
    groups: dict[tuple[str, str], list[str]] = {}
    for task in tasks:
        state = str(task.get("state") or "")
        if state and state not in {
            "retry_pending", "submit_failed", "submit_failed_terminal",
            "qa_failed_terminal", "remote_failed_terminal", "template_defect_pending",
        }:
            continue
        attribution = str(task.get("failure_attribution") or "")
        if attribution not in FAILURE_ATTRIBUTIONS:
            continue
        template_id = str(task.get("input_template_id") or compute_input_template_id(task))
        groups.setdefault((template_id, attribution), []).append(
            str(task.get("task_key") or task.get("unit_id") or "UNKNOWN")
        )
    defects = [
        {"input_template_id": template_id, "failure_attribution": attribution,
         "status": "TEMPLATE_DEFECT", "affected_task_keys": sorted(keys)}
        for (template_id, attribution), keys in sorted(groups.items()) if len(keys) >= 2
    ]
    return {
        "status": "TEMPLATE_DEFECT" if defects else "PASS_NO_TEMPLATE_DEFECT",
        "template_defects": defects,
        "serial_wait_introduced": False,
    }


def validate_retry_change(task: dict[str, Any]) -> dict[str, Any]:
    attribution = str(task.get("failure_attribution") or "")
    changed = {str(value).upper() for value in task.get("changed_variables") or []}
    failures: list[str] = []
    if attribution not in FAILURE_ATTRIBUTIONS:
        failures.append("FAILURE_ATTRIBUTION_INVALID")
    else:
        required = ATTRIBUTION_REQUIRED_CHANGE[attribution]
        if required != "NONE" and required not in changed:
            failures.append("RETRY_CHANGED_WRONG_VARIABLE")
        # MODEL_STOCHASTIC is the provider's own sampling being the cause, so
        # the retry is a re-sample: same inputs, new dice.  Any declared change
        # means the builder is guessing instead of re-rolling, hence rejected.
        if attribution == "MODEL_STOCHASTIC" and changed:
            failures.append("RETRY_CHANGED_WRONG_VARIABLE")
        if attribution == "CANONICAL_MISMATCH":
            failures.append("CANONICAL_MISMATCH_MEDIA_RETRY_FORBIDDEN")
    same_count = int(task.get("same_attribution_consecutive_count") or 0)
    if same_count >= 2 and not _switch_coverage_declared(task):
        failures.append("SWITCH_COVERAGE_REQUIRED")
    # Provider entrypoints also enforce this in retry_cap_gate.  Keep the
    # admission-level diagnostic so builders fail before they can reach a
    # paid submission: after one video content failure, wording-only prompt
    # edits are forbidden and the whole coverage design must be rebuilt.
    if int(task.get("retry_attempt") or 1) > 1 and str(task.get("media_type") or "VIDEO").upper() != "IMAGE":
        try:
            from tools.retry_cap_gate import validate_video_coverage_redesign
        except ModuleNotFoundError:
            from retry_cap_gate import validate_video_coverage_redesign
        failures.extend(validate_video_coverage_redesign(task))
    return {
        "status": "PASS" if not failures else "FAIL",
        "failure_attribution": attribution,
        "required_changed_variable": ATTRIBUTION_REQUIRED_CHANGE.get(attribution),
        "changed_variables": sorted(changed),
        "failures": failures,
    }


def evaluate(
    admission: dict[str, Any], registry: dict[str, Any], root: Path = ROOT
) -> dict[str, Any]:
    kind = str(admission.get("kind") or "").upper()
    failures: list[str] = []
    diagnostics: list[str] = []
    if kind not in {"KEYFRAME_VIDEO_SUBMIT", "VIDEO_ASSEMBLY"}:
        failures.append("admission_kind_invalid")
    required = KEYFRAME_REQUIRED_GATES if kind == "KEYFRAME_VIDEO_SUBMIT" else VIDEO_REQUIRED_GATES

    asset_path = _resolve(admission.get("asset_path"), root)
    declared_asset_sha = str(admission.get("asset_sha256") or "")
    actual_asset_sha = sha256_file(asset_path) if asset_path.is_file() else ""
    if not asset_path.is_file():
        failures.append(f"asset_missing:{asset_path}")
    elif not declared_asset_sha or declared_asset_sha != actual_asset_sha:
        failures.append("asset_sha256_mismatch")

    standing_admission = admission.get("standing_policy_admission")
    reviewed_non_plot = False
    if standing_admission is not None:
        try:
            try:
                from tools.minor_composition_policy import verify_admission, NON_PLOT_ADMISSION_SCHEMA
            except ModuleNotFoundError:
                from minor_composition_policy import verify_admission, NON_PLOT_ADMISSION_SCHEMA
            verify_admission(standing_admission, episode=str(admission.get("episode") or ""),
                             unit_id=str(admission.get("unit_id") or ""),
                             asset_sha256=declared_asset_sha)
            reviewed_non_plot = standing_admission.get("schema") == NON_PLOT_ADMISSION_SCHEMA
        except (OSError, ValueError, KeyError, TypeError) as exc:
            failures.append("standing_policy_invalid:" + str(exc))

    registered = _registered_gate_ids(registry)
    passing: set[str] = set()
    conditional_p2: set[str] = set()
    p2_defects: list[dict[str, Any]] = []
    original_resolution_review = False
    evidence_rows = admission.get("evidence")
    if not isinstance(evidence_rows, list):
        evidence_rows = []
        failures.append("evidence_missing")
    for index, row in enumerate(evidence_rows, 1):
        gate_id = str(row.get("gate_id") or "")
        status = str(row.get("status") or "").upper()
        reviewer_type = str(row.get("reviewer_type") or "").upper()
        prefix = f"evidence_{index}:{gate_id or 'UNKNOWN'}"
        if gate_id not in registered:
            diagnostics.append(f"{prefix}:unregistered_gate_downgraded_to_diagnostic")
            continue
        if status in ADVISORY_STATUSES or row.get("advisory_only") is True:
            diagnostics.append(f"{prefix}:advisory_not_admission")
            continue
        reviewed_sha = str(row.get("reviewed_asset_sha256") or "")
        if reviewed_sha != declared_asset_sha:
            failures.append(f"{prefix}:reviewed_asset_sha256_mismatch")
            continue
        evidence_path = _resolve(row.get("evidence_path"), root)
        if not evidence_path.is_file():
            failures.append(f"{prefix}:evidence_file_missing")
            continue
        evidence_sha = str(row.get("evidence_sha256") or "")
        if not evidence_sha or evidence_sha != sha256_file(evidence_path):
            failures.append(f"{prefix}:evidence_sha256_mismatch")
            continue
        if reviewed_non_plot:
            refs = [r for r in standing_admission.get("q1_evidence") or [] if r.get("gate_id") == gate_id]
            if len(refs) != 1 or Path(refs[0]["path"]).resolve() != evidence_path.resolve() or refs[0]["sha256"] != evidence_sha:
                failures.append(f"{prefix}:evidence_not_bound_to_non_plot_policy")
                continue
        try:
            evidence_payload = json.loads(evidence_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            failures.append(f"{prefix}:evidence_json_unreadable")
            continue
        declared_gate = str(evidence_payload.get("gate_id") or evidence_payload.get("registered_gate_id") or "")
        if declared_gate and declared_gate != gate_id:
            failures.append(f"{prefix}:evidence_gate_id_mismatch")
            continue
        declared_status = str(evidence_payload.get("status") or "").upper()
        if declared_status and declared_status not in PASS_STATUSES and status in PASS_STATUSES:
            failures.append(f"{prefix}:evidence_payload_not_pass:{declared_status}")
            continue
        if gate_id in P0_OBJECTIVE_GATES and status in PASS_STATUSES:
            # Reviewer labels never substitute for the registered objective
            # method.  Human involvement is useful for boundary arbitration,
            # but "HUMAN_AND_AI" must not become a self-asserted P0 bypass.
            if reviewer_type not in {"HUMAN", "AI_VISUAL", "HUMAN_AND_AI"}:
                failures.append(f"{prefix}:p0_verifier_missing:{reviewer_type or 'MISSING'}")
                continue
            objective_ok, reason = _objective_p0_pass(gate_id, evidence_payload, registry)
            if not objective_ok:
                failures.append(f"{prefix}:{reason}")
                continue
        defect_tier = str(row.get("defect_tier") or "").upper()
        p2_within_budget = row.get("p2_within_budget") is True
        if status in PASS_STATUSES:
            passing.add(gate_id)
        elif defect_tier == "P2" and p2_within_budget:
            if reviewed_non_plot:
                if gate_id not in {"CHARACTER-IDENTITY-ADMISSION", "ACTION-SHOT-DESIGN-AND-STATE-HANDOFF", "SCENE-AUTHORITY-LOCK"}:
                    failures.append(f"{prefix}:non_plot_policy_cannot_waive_gate")
                    continue
                if gate_id == "CHARACTER-IDENTITY-ADMISSION":
                    measured_ok, reason = _declared_identity_measurements_pass(
                        evidence_payload.get("objective_verification") or {}, registry)
                    if not measured_ok:
                        failures.append(f"{prefix}:{reason}")
                        continue
            conditional_p2.add(gate_id)
            p2_defects.append({
                "gate_id": gate_id,
                "evidence_path": str(evidence_path),
                "defect": row.get("defect") or row.get("finding"),
            })
        else:
            defect_tier = defect_tier or "UNCLASSIFIED"
            failures.append(f"{prefix}:registered_gate_not_pass:{status}:{defect_tier}")
        if row.get("original_resolution_review") is True and reviewer_type in {
            "HUMAN", "AI_VISUAL", "HUMAN_AND_AI"
        }:
            original_resolution_review = True

    for gate_id in required:
        if gate_id not in passing and gate_id not in conditional_p2:
            failures.append(f"required_registered_gate_not_pass:{gate_id}")
    if not original_resolution_review:
        failures.append("original_resolution_content_review_missing")

    technical = admission.get("technical_qa") or {}
    if reviewed_non_plot and (kind != "KEYFRAME_VIDEO_SUBMIT"
                             or technical.get("status") != "TECHNICAL_PASS_CONTENT_REVIEWED"
                             or technical.get("reviewed_asset_sha256") != declared_asset_sha):
        failures.append("reviewed_non_plot_requires_keyframe_technical_pass")
    if kind == "VIDEO_ASSEMBLY":
        if technical.get("status") != "TECHNICAL_PASS_CONTENT_UNREVIEWED" \
                and not _technical_qa_line_owner_accepted(technical, declared_asset_sha):
            failures.append("technical_qa_status_missing_or_dishonest")
        if str(technical.get("reviewed_asset_sha256") or "") != declared_asset_sha:
            failures.append("technical_qa_asset_sha256_mismatch")
    elif technical.get("status") in {"PASS", "QA_PASS", "ADMITTED_FOR_ASSEMBLY"}:
        failures.append("keyframe_technical_status_misrepresented_as_content_admission")

    downstream_status = (
        "ADMITTED_FOR_VIDEO_SUBMIT" if kind == "KEYFRAME_VIDEO_SUBMIT"
        else "ADMITTED_FOR_ASSEMBLY"
    )
    status = "FAIL"
    if not failures:
        status = "ADMITTED_WITH_P2" if conditional_p2 else "ADMITTED"
    return {
        "schema": "qingshan.shot_media_admission.v2",
        "kind": kind,
        "asset_path": str(asset_path),
        "asset_sha256": declared_asset_sha,
        **({"episode": admission.get("episode"), "unit_id": admission.get("unit_id"),
            "standing_policy_admission": standing_admission} if standing_admission is not None else {}),
        "status": status,
        "downstream_status": downstream_status if not failures else "FAIL_NOT_ADMITTED",
        "required_registered_gates": list(required),
        "passing_registered_gates": sorted(passing),
        "conditional_p2_registered_gates": sorted(conditional_p2),
        "p2_defect_ledger": p2_defects,
        "original_resolution_content_review": original_resolution_review,
        "failures": failures,
        "diagnostics": diagnostics,
        "policy": {
            "technical_pass_is_not_content_pass": True,
            "advisory_is_not_admission": True,
            "unregistered_criteria_are_diagnostic_only": True,
            "exact_asset_sha_binding_required": True,
            "p0_requires_objective_verification_not_blanket_human_review": True,
            "p0_machine_boundary_requires_human_arbitration": True,
        },
    }


def evaluate_path(path: str | Path, root: Path = ROOT) -> dict[str, Any]:
    source = _resolve(path, root)
    registry = json.loads(DEFAULT_REGISTRY.read_text(encoding="utf-8"))
    return evaluate(json.loads(source.read_text(encoding="utf-8")), registry, root)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--admission", required=True, type=Path)
    parser.add_argument("--registry", type=Path, default=DEFAULT_REGISTRY)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    result = evaluate(
        json.loads(args.admission.read_text(encoding="utf-8")),
        json.loads(args.registry.read_text(encoding="utf-8")),
        ROOT,
    )
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"status": result["status"], "failures": result["failures"]}, ensure_ascii=False))
    return 0 if result["status"] in {"ADMITTED", "ADMITTED_WITH_P2"} else 2


if __name__ == "__main__":
    raise SystemExit(main())
