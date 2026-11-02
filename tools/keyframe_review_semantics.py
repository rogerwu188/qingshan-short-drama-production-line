"""Request-bound prop visibility and explicitly authored back-view review.

No pixels or author intent are inferred here. Old requests keep their old
semantics. References are inputs to a real review, never an automatic pass.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

try:
    from tools.prop_state_contract import prop_visible_at_entry
except ModuleNotFoundError:
    from prop_state_contract import prop_visible_at_entry

PROP_SCHEMA = "nalu.prop_visibility_review.v1"
COMPONENT_SCHEMA = "nalu.prop_component_clarification.v1"
BACK_SCHEMA = "nalu.authored_back_continuity_review.v1"
BACK_METHOD = "REVIEWER_STRUCTURED_BACK_CONTINUITY_D16_V1"
BACK_QUESTION = "authored_back_view_role_continuity"
# Deliberately narrower than the old D16 pose vocabulary. Out-of-frame,
# undetected/profile faces and far silhouettes do not acquire this route.
BACK_MARKERS = {"BACK_VIEW", "INTENTIONAL_BACK_VIEW", "INTENTIONAL_DEPARTING_BACK_VIEW"}


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def bound_file(path):
    path = Path(path).resolve()
    return {"path": str(path), "sha256": digest(path)}


def read_bound(ref):
    if not isinstance(ref, dict) or not ref.get("path") or not Path(ref["path"]).is_absolute():
        raise ValueError("REVIEW_SOURCE_REFERENCE_INVALID")
    if not Path(ref["path"]).is_file() or digest(ref["path"]) != ref.get("sha256"):
        raise ValueError("REVIEW_SOURCE_SHA_MISMATCH")
    return json.loads(Path(ref["path"]).read_text(encoding="utf-8"))


def project_prop_visibility(spec):
    """Only explicit per-shot declarations may add optional story props.

    A prop omitted from required is not necessarily forbidden, but neither is
    every globally known prop allowed. Hidden/offscreen props remain forbidden.
    """
    required, forbidden = set(), set()
    for row in spec.get("props") or []:
        name = str(row.get("prop") or "").strip()
        visible = prop_visible_at_entry(row)
        if name:
            (required if visible else forbidden).add(name)
    extension = spec.get("prop_visibility_review")
    optional = []
    if extension is not None:
        if not isinstance(extension, dict) or extension.get("schema") != PROP_SCHEMA:
            raise ValueError("PROP_VISIBILITY_REVIEW_SCHEMA_INVALID")
        optional = extension.get("optional_visible_props", [])
        if not isinstance(optional, list):
            raise ValueError("OPTIONAL_PROP_DECLARATIONS_INVALID")
        for row in optional:
            if (not isinstance(row, dict) or not all(isinstance(row.get(k), str) and row[k].strip()
                    for k in ("prop", "prop_id", "source_ref"))):
                raise ValueError("OPTIONAL_PROP_AUTHOR_SOURCE_REQUIRED")
    allowed = required | {row["prop"].strip() for row in optional}
    if allowed & forbidden:
        raise ValueError("PROP_VISIBILITY_DECLARATIONS_CONFLICT")
    return {"prop_visibility_review": {"schema": PROP_SCHEMA,
                                      "optional_visible_props": optional},
            "required_visible_props": sorted(required),
            "allowed_visible_props": sorted(allowed),
            "forbidden_visible_props": sorted(forbidden)}


def project_prop_components(clarification_ref, *, episode, shot_id, contract_ref, image_ref):
    """Bind an explicit review clarification, never infer one from pixels/prose.

    The source contract and already authorised repair plan remain immutable.
    A visible attachment does not make the parent body or its contents allowed.
    This records technical interpretation, not owner approval or a visual PASS.
    """
    image_ref = {"path": str(Path(image_ref["path"]).resolve()), "sha256": image_ref["sha256"]}
    data = read_bound(clarification_ref)
    if data.get("schema") != COMPONENT_SCHEMA or data.get("episode") != episode:
        raise ValueError("PROP_COMPONENT_CLARIFICATION_SCOPE_INVALID")
    author = data.get("clarified_by") or {}
    if (author.get("type") != "AI_ORCHESTRATOR" or not author.get("id")
            or author.get("human_viewed") is not False or not data.get("authorization_basis")):
        raise ValueError("PROP_COMPONENT_CLARIFIER_REQUIRED")
    if data.get("source_contract") != contract_ref:
        raise ValueError("PROP_COMPONENT_SOURCE_CONTRACT_MISMATCH")
    source = read_bound(contract_ref)
    rows = data.get("items")
    if not isinstance(rows, list) or any(not isinstance(r, dict) for r in rows):
        raise ValueError("PROP_COMPONENT_ITEMS_INVALID")
    ids = [r.get("shot_id") for r in rows]
    if len(set(ids)) != len(ids):
        raise ValueError("PROP_COMPONENT_DUPLICATE_SHOT")
    matches = [r for r in rows if r.get("shot_id") == shot_id]
    if not matches:
        return None
    row = matches[0]
    shots = [r for r in source.get("shots") or [] if r.get("shot_id") == shot_id]
    if len(shots) != 1 or row.get("image") != image_ref:
        raise ValueError("PROP_COMPONENT_SHOT_OR_IMAGE_MISMATCH")
    # Validate binary/text bindings without interpreting them as JSON.
    for ref in (image_ref, row.get("approved_prompt")):
        if (not isinstance(ref, dict) or not ref.get("path")
                or not Path(ref["path"]).is_absolute()
                or not Path(ref["path"]).is_file() or digest(ref["path"]) != ref.get("sha256")):
            raise ValueError("PROP_COMPONENT_MEDIA_OR_PROMPT_SHA_MISMATCH")
    plan = read_bound(data.get("repair_plan"))
    planned = [r for r in plan.get("repairs") or [] if r.get("shot_id") == shot_id]
    if (plan.get("episode") != episode or plan.get("contract_sha256") != contract_ref["sha256"]
            or len(planned) != 1 or planned[0].get("new_prompt") != row["approved_prompt"]):
        raise ValueError("PROP_COMPONENT_REPAIR_PLAN_MISMATCH")
    shot = shots[0]
    spec = shot.get("prompt_spec") or {}
    parent = row.get("parent_prop") or {}
    declared = [r for r in spec.get("continuity_reference_props") or []
                if r.get("prop_id") == parent.get("prop_id") and r.get("prop") == parent.get("prop")]
    if (not parent.get("prop_id") or not parent.get("prop") or len(declared) != 1
            or declared[0].get("reference_scope") != "OFFSCREEN_CONTINUITY_ONLY_NOT_REQUIRED_IN_FRAME"
            or row.get("source_entry_state") != shot.get("entry_state") or not shot.get("entry_state")
            or any(r.get("prop_id") == parent["prop_id"] or r.get("prop") == parent["prop"]
                   for r in spec.get("props") or [])):
        raise ValueError("PROP_COMPONENT_SOURCE_DECLARATION_MISMATCH")
    components = row.get("allowed_components")
    if (not isinstance(components, list) or not components
            or any(not isinstance(c, str) or not c.strip() or c == parent["prop"] for c in components)
            or row.get("parent_body_visible") is not False or row.get("contents_visible") is not False
            or len(str(row.get("rationale") or "").strip()) < 20):
        raise ValueError("PROP_COMPONENT_NARROW_SCOPE_REQUIRED")
    return {"schema": COMPONENT_SCHEMA, "clarification_ref": clarification_ref,
            "episode": episode, "shot_id": shot_id, "source_contract": contract_ref,
            "image": image_ref, "declaration": row}


def component_observation_failures(proof, observed):
    """Return errors and parent labels qualified by actual component observations."""
    if not proof:
        if observed.get("prop_component_observations"):
            return ["PROP_COMPONENT_UNDECLARED"], set()
        return [], set()
    try:
        rebuilt = project_prop_components(proof["clarification_ref"], episode=proof["episode"],
            shot_id=proof["shot_id"], contract_ref=proof["source_contract"], image_ref=proof["image"])
        if proof.get("schema") != COMPONENT_SCHEMA or rebuilt != proof:
            raise ValueError("PROP_COMPONENT_PROOF_MISMATCH")
    except (ValueError, OSError, KeyError, TypeError) as exc:
        return [str(exc)], set()
    declaration = proof["declaration"]
    parent = declaration["parent_prop"]
    rows = observed.get("prop_component_observations", [])
    if not isinstance(rows, list) or len(rows) > 1:
        return ["PROP_COMPONENT_OBSERVATIONS_INVALID"], set()
    qualified = set()
    for row in rows:
        if (not isinstance(row, dict) or row.get("parent_prop") != parent
                or not isinstance(row.get("visible_components"), list) or not row["visible_components"]
                or any(c not in declaration["allowed_components"] for c in row["visible_components"])
                or row.get("parent_body_visible") is not False or row.get("contents_visible") is not False
                or len(str(row.get("observation") or "").strip()) < 20
                or parent["prop"] not in (observed.get("observed_visible_props") or [])):
            return ["PROP_COMPONENT_OBSERVATION_OUTSIDE_SCOPE"], set()
        qualified.add(parent["prop"])
    return [], qualified


def prop_observation_failures(expectations, observed, *, request_item=None):
    if (expectations.get("prop_visibility_review") or {}).get("schema") != PROP_SCHEMA:
        return []  # legacy requests are not reinterpreted
    lists = [expectations.get(key) for key in ("required_visible_props", "allowed_visible_props",
                                               "forbidden_visible_props")]
    lists.append(observed.get("observed_visible_props"))
    if any(not isinstance(xs, list) or any(not isinstance(x, str) for x in xs) for xs in lists):
        return ["PROP_REVIEW_LIST_INVALID"]
    required = set(expectations.get("required_visible_props") or [])
    allowed = set(expectations.get("allowed_visible_props") or [])
    forbidden = set(expectations.get("forbidden_visible_props") or [])
    seen = set(observed.get("observed_visible_props") or [])
    failures, component_parents = component_observation_failures(
        expectations.get("prop_component_clarification"), observed)
    proof = expectations.get("prop_component_clarification")
    if proof:
        item = request_item or {}
        media = [r for r in item.get("media") or [] if r.get("role") == "KEYFRAME"]
        if (len(media) != 1 or item.get("item_id") != proof.get("shot_id")
                or {"path": str(Path(media[0].get("path") or "").resolve()),
                    "sha256": media[0].get("sha256")} != proof.get("image")):
            failures.append("PROP_COMPONENT_REQUEST_IMAGE_MISMATCH")
            component_parents = set()
    if not required <= allowed or allowed & forbidden:
        failures.append("PROP_REVIEW_SET_CONFLICT")
    failures += [f"REQUIRED_PROP_NOT_OBSERVED:{x}" for x in sorted(required - seen)]
    failures += [f"FORBIDDEN_PROP_OBSERVED:{x}" for x in sorted(seen & forbidden)]
    failures += [f"UNDECLARED_PROP_OBSERVED:{x}" for x in sorted(seen - allowed - forbidden - component_parents)]
    return failures


def back_cast(spec):
    visible = [r for r in spec.get("cast") or []
               if r.get("face_visibility") != "OFFSCREEN_VOICE_ONLY"]
    if not visible or any(r.get("face_visibility") not in BACK_MARKERS
                          or not r.get("character_id") for r in visible):
        return []
    return [{"character_id": r["character_id"], "face_visibility": r["face_visibility"]}
            for r in visible]


def project_back_review(spec, *, shot_id, editorial_path, library_path):
    """Bind the author snapshot and locked reference bytes, without judging them."""
    cast = back_cast(spec)
    if not cast:
        return None
    editorial_ref, library_ref = bound_file(editorial_path), bound_file(library_path)
    library = read_bound(library_ref)
    refs = []
    for row in cast:
        cid = row["character_id"]
        asset = ((library.get("assets") or {}).get("characters") or {}).get(cid) or {}
        lock = (asset.get("lock") or {}).get("identity_lock") or {}
        if asset.get("status") != "LOCKED" or (asset.get("qa") or {}).get("status") != "PASS":
            continue  # missing approved evidence stays explicit, never synthetic
        for path in lock.get("canonical_view_paths") or []:
            sha = (lock.get("canonical_view_sha256") or {}).get(path)
            if sha and Path(path).is_file() and digest(path) == sha:
                refs.append({"character_id": cid, "path": str(Path(path).resolve()), "sha256": sha})
    return {"schema": BACK_SCHEMA, "shot_id": shot_id, "authored_cast": cast,
            "editorial_ref": editorial_ref, "identity_library_ref": library_ref,
            "reference_media": refs, "face_verified": False,
            "face_measurement_status": "NOT_APPLICABLE_BY_AUTHORED_BACK_VIEW"}


def validate_back_review(request_item, answer_item, asset_sha):
    """Validate limited, actual non-face review evidence. Return the bound proof.

    This never decides that clothes prove a face. The reviewer must describe
    distinguishing visible features for each role; ambiguity remains UNCERTAIN.
    """
    exp = request_item.get("expectations") or {}
    contract = exp.get("authored_back_view_review")
    if not isinstance(contract, dict) or contract.get("schema") != BACK_SCHEMA:
        raise ValueError("BACK_REVIEW_CONTRACT_REQUIRED")
    source = read_bound(contract.get("editorial_ref"))
    matches = [r for r in source.get("shots") or [] if r.get("shot_id") == request_item.get("item_id")]
    if len(matches) != 1 or contract.get("shot_id") != request_item.get("item_id"):
        raise ValueError("BACK_REVIEW_AUTHOR_SHOT_MISMATCH")
    rebuilt = project_back_review(matches[0].get("prompt_spec") or {},
        shot_id=request_item["item_id"], editorial_path=contract["editorial_ref"]["path"],
        library_path=contract["identity_library_ref"]["path"])
    if rebuilt != contract:
        raise ValueError("BACK_REVIEW_AUTHOR_OR_REFERENCE_MISMATCH")
    declared = {r["character_id"] for r in contract["authored_cast"]}
    if set(exp.get("required_visible_character_ids") or []) != declared:
        raise ValueError("BACK_REVIEW_CAST_COVERAGE_MISMATCH")
    cast = {r.get("character_id"): r.get("face_visibility") for r in exp.get("cast") or []
            if r.get("face_visibility") != "OFFSCREEN_VOICE_ONLY"}
    if cast != {r["character_id"]: r["face_visibility"] for r in contract["authored_cast"]}:
        raise ValueError("BACK_REVIEW_REQUEST_POSE_MISMATCH")
    media = [r for r in request_item.get("media") or [] if r.get("role") == "KEYFRAME"]
    if len(media) != 1 or media[0].get("sha256") != asset_sha or digest(media[0]["path"]) != asset_sha:
        raise ValueError("BACK_REVIEW_MEDIA_SHA_MISMATCH")
    answers = answer_item.get("answers") or {}
    if (answers.get("cast_exactly_as_declared") != "PASS"
            or answers.get("each_visible_character_identity_recognisable") != "NOT_APPLICABLE"
            or answers.get(BACK_QUESTION) != "PASS"):
        raise ValueError("BACK_REVIEW_ANSWERS_NOT_VERIFIED")
    review = answer_item.get("back_view_continuity_evidence")
    if (not isinstance(review, dict) or review.get("schema") != BACK_SCHEMA
            or review.get("output_sha256") != asset_sha or review.get("face_verified") is not False):
        raise ValueError("BACK_REVIEW_EVIDENCE_REQUIRED")
    rows = review.get("characters") or []
    if len(rows) != len(declared) or {r.get("character_id") for r in rows} != declared:
        raise ValueError("BACK_REVIEW_EVIDENCE_COVERAGE_MISMATCH")
    for row in rows:
        refs = row.get("references") or []
        allowed = [r for r in contract["reference_media"] if r["character_id"] == row["character_id"]]
        if (row.get("decision") != "PASS" or len(str(row.get("observed_features") or "").strip()) < 20
                or not refs or any(r not in allowed for r in refs)):
            raise ValueError("BACK_REVIEW_CHARACTER_EVIDENCE_INCOMPLETE")
        for ref in refs:
            if not Path(ref["path"]).is_file() or digest(ref["path"]) != ref["sha256"]:
                raise ValueError("BACK_REVIEW_REFERENCE_SHA_MISMATCH")
    return {"schema": BACK_SCHEMA, "request_item": request_item,
            "answers": answers, "back_view_continuity_evidence": review,
            "output_sha256": asset_sha, "face_verified": False}
