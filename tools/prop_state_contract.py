#!/usr/bin/env python3
"""Stateful-prop ownership and visibility rules for generated video beats."""

from __future__ import annotations

from copy import deepcopy
import hashlib
import json
from pathlib import Path
from typing import Any


REQUIRED_FIELDS = ("owner", "hand", "position", "disposition")
PROP_OBSERVATIONS_SCHEMA = "qingshan.start_frame_prop_state_observations.v1"
PROP_EVIDENCE_SCHEMA = "qingshan.start_frame_prop_state_evidence.v1"


def entry_state_sha256(prop: dict[str, Any]) -> str:
    state = prop.get("state") or prop.get("prop_state") or {}
    entry = state.get("entry") or prop.get("entry_state") or {}
    return hashlib.sha256(json.dumps(entry, sort_keys=True, ensure_ascii=False,
                                     separators=(",", ":")).encode("utf-8")).hexdigest()


def prop_evidence_path(root: Path, unit_id: str) -> Path:
    if not unit_id or Path(unit_id).name != unit_id or unit_id in {".", ".."}:
        raise ValueError("PROP_OBSERVATION_INVALID_UNIT_ID")
    return root / "reports/prop_state_evidence" / f"{unit_id}_prop_state_evidence.json"


def validate_prop_observations(observations: dict[str, Any], *, root: Path,
                               episode: str, unit_id: str, shot_id: str,
                               spec: dict[str, Any], reference: dict[str, Any],
                               sfe_ref: str) -> list[dict[str, Any]]:
    """Validate an independent visual review, never infer state from presence.

    The human/AI reviewer decides the visible-state match.  This function only
    binds that decision to the exact image, admitted SFE and authored entry.
    Future movement, internal contents and mental state remain outside scope.
    """
    def path(value: str) -> Path:
        p = Path(value)
        return p if p.is_absolute() else root / p

    def require(condition: bool, code: str) -> None:
        if not condition:
            raise ValueError(f"PROP_OBSERVATION_{code}:{unit_id}")

    require(observations.get("schema") == PROP_OBSERVATIONS_SCHEMA, "SCHEMA")
    for key, expected in (("episode", episode), ("unit_id", unit_id), ("shot_id", shot_id)):
        require(bool(expected) and observations.get(key) == expected, key.upper() + "_MISMATCH")
    require(observations.get("scope") == "VISIBLE_START_STATE_ONLY", "SCOPE")
    for key in ("reviewer", "review_method", "reviewed_at"):
        require(isinstance(observations.get(key), str) and bool(observations[key].strip()), "REVIEW_IDENTITY")
    image = path(str(reference.get("path") or ""))
    require(image.is_file(), "IMAGE_MISSING")
    image_sha = hashlib.sha256(image.read_bytes()).hexdigest()
    require(path(str(observations.get("reference_path") or "")).resolve() == image.resolve()
            and observations.get("reference_sha256") == reference.get("sha256") == image_sha,
            "IMAGE_BINDING_MISMATCH")
    sfe_path = path(sfe_ref)
    require(sfe_path.is_file() and path(str(observations.get("sfe_evidence_ref") or "")).resolve()
            == sfe_path.resolve(), "SFE_MISSING_OR_WRONG")
    require(observations.get("sfe_evidence_sha256") == hashlib.sha256(sfe_path.read_bytes()).hexdigest(),
            "SFE_SHA_MISMATCH")
    sfe = json.loads(sfe_path.read_text(encoding="utf-8"))
    require(sfe.get("status") in {"PASS", "ACCEPTED_BY_LINE_OWNER_ORDER", "ADMITTED_BY_STANDING_POLICY"}
            and sfe.get("episode") == episode and sfe.get("unit_id") == unit_id
            and sfe.get("shot_id") == shot_id and sfe.get("reference_sha256") == image_sha
            and path(str(sfe.get("reference_path") or "")).resolve() == image.resolve(), "SFE_BINDING_MISMATCH")
    require("START_FRAME_NOT_ENTRY_STATE_ONLY" not in (sfe.get("blockers") or []), "ENTRY_NOT_CONFIRMED")
    props = {str(p.get("prop_id") or ""): p for p in spec.get("props") or []}
    rows = observations.get("props")
    require(isinstance(rows, list) and bool(rows), "EMPTY")
    seen = set()
    for row in rows:
        require(isinstance(row, dict), "ROW_FORMAT")
        prop_id = str(row.get("prop_id") or "")
        require(prop_id in props and prop_id not in seen, "UNKNOWN_OR_DUPLICATE_PROP")
        seen.add(prop_id)
        prop = props[prop_id]
        require(prop_visible_at_entry(prop), "HIDDEN_PROP_NOT_VISUALLY_VERIFIABLE")
        name = str(prop.get("prop") or prop.get("name") or prop_id)
        require(row.get("prop_name") == name and name in (sfe.get("observed_visible_props") or []),
                "PROP_NOT_OBSERVED")
        require(row.get("authored_entry_state_sha256") == entry_state_sha256(prop), "ENTRY_SHA_MISMATCH")
        require(row.get("verdict") in {"PASS", "FAIL", "UNCERTAIN"}, "VERDICT")
        state = row.get("observed_state")
        require(isinstance(state, dict) and all(isinstance(state.get(k), str) and state[k].strip()
                                               for k in REQUIRED_FIELDS), "STATE_FIELDS")
        require(isinstance(row.get("not_claimed"), list)
                and all(isinstance(v, str) and v.strip() for v in row["not_claimed"]), "OBSERVATION_SCOPE")
    return rows


def attach_prop_visual_evidence(spec: dict[str, Any], *, root: Path, episode: str,
                               unit_id: str, shot_id: str, reference: dict[str, Any],
                               semantic_contract: dict[str, Any]) -> dict[str, Any]:
    """Strict compile bridge for the first beat only; source inputs stay intact."""
    receipt_path = prop_evidence_path(root, unit_id)
    if not receipt_path.is_file():
        return spec  # Existing missing-evidence gate remains authoritative.
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    source = Path(str(receipt.get("observations_file") or ""))
    if not source.is_absolute():
        source = root / source
    if (receipt.get("schema") != PROP_EVIDENCE_SCHEMA or not source.is_file()
            or receipt.get("observations_file_sha256") != hashlib.sha256(source.read_bytes()).hexdigest()):
        raise ValueError(f"PROP_OBSERVATION_SOURCE_CHANGED:{unit_id}")
    observations = json.loads(source.read_text(encoding="utf-8"))
    rows = validate_prop_observations(observations, root=root, episode=episode, unit_id=unit_id,
                                     shot_id=shot_id, spec=spec, reference=reference,
                                     sfe_ref=str(semantic_contract.get("evidence_ref") or ""))
    if receipt.get("observations") != observations:
        raise ValueError(f"PROP_OBSERVATION_RECEIPT_MISMATCH:{unit_id}")
    result = deepcopy(spec)
    by_prop = {row["prop_id"]: row for row in rows}
    for prop in result.get("props") or []:
        row = by_prop.get(prop.get("prop_id"))
        if row is None:
            continue
        if row["verdict"] != "PASS":
            raise ValueError(f"PROP_OBSERVATION_NOT_PASS:{unit_id}:{prop.get('prop_id')}:{row['verdict']}")
        prop["start_frame_visual_confirmation"] = {
            "status": "PASS", "scope": "VISIBLE_START_STATE_ONLY",
            "evidence_ref": str(receipt_path),
            "evidence_sha256": hashlib.sha256(receipt_path.read_bytes()).hexdigest(),
            "reference_sha256": reference["sha256"],
            "sfe_evidence_sha256": observations["sfe_evidence_sha256"],
            "observations_file_sha256": receipt["observations_file_sha256"],
            "authored_entry_state_sha256": row["authored_entry_state_sha256"],
            "observed_state": deepcopy(row["observed_state"]), "not_claimed": list(row["not_claimed"]),
        }
    return result


def prop_visible_at_entry(prop: dict[str, Any]) -> bool:
    """Use the authored entry visibility, shared by image compilation and QA.

    A missing annotation retains the historical visible-at-start requirement.
    Do not infer visibility from prop names, action text or observed pixels.
    """
    scope = str(prop.get("visibility_scope") or
                (prop.get("state") or {}).get("visibility_scope") or "VISIBLE_AT_START")
    if scope == "VISIBLE_AT_START":
        return True
    if scope in {"HIDDEN_UNTIL_ACTION", "APPEARS_LATER", "OFFSCREEN_PRESENT",
                 "OFFSCREEN", "REFERENCE_ONLY", "ABSENT_REFERENCE_ONLY"}:
        return False
    raise ValueError(f"PROP_ENTRY_VISIBILITY_UNKNOWN:{prop.get('prop_id')}:{scope}")


def compile_prop_states(spec: dict[str, Any], *, source_id: str, preproduction_only: bool = False) -> tuple[list[dict[str, Any]], list[str]]:
    failures: list[str] = []
    states: list[dict[str, Any]] = []
    action_kind = str((spec.get("action") or {}).get("action_kind") or "").upper()
    for index, prop in enumerate(spec.get("props") or [], 1):
        prop_id = str(prop.get("prop_id") or prop.get("prop") or f"PROP_{index}")
        state = prop.get("state") or prop.get("prop_state") or {}
        entry = deepcopy(state.get("entry") or prop.get("entry_state") or {})
        exit_state = deepcopy(state.get("exit") or prop.get("exit_state") or {})
        # v4 contracts authored recurring props as a binding plus the beat's
        # action.start_state/end_state.  Materialise the same structured state
        # here instead of treating that valid v4 form as missing data.  Values
        # are intentionally opaque authored text; no new story event is inferred.
        #
        # Ownership and authorization are bound to the source field only when
        # explicitly present; do not fabricate writer_authored or visual PASS
        # from the compiler's own inference.
        action = spec.get("action") or {}
        if not entry and not exit_state and (prop.get("binding") or prop.get("note") or action.get("start_state")):
            # Bind owner to source field only; do not invent it from subject_id
            owner_field = prop.get("owner") or action.get("prop_owner")
            if not owner_field:
                # Leave owner empty if not explicitly authored; downstream will report MISSING
                owner_field = ""
            anchor = str(prop.get("anchor") or "PRIMARY_ACTION_PLANE")
            entry = {"owner": owner_field, "hand": "按动作合同声明的手部/持有关系",
                     "position": anchor, "disposition": str(action.get("start_state") or prop.get("binding"))}
            exit_state = {"owner": owner_field, "hand": "按动作合同声明的手部/持有关系",
                          "position": anchor, "disposition": str(action.get("end_state") or action.get("primary_action") or prop.get("binding"))}
            # Only set state fields that are actually bound to source; do not
            # modify the input dict or fabricate authorization/visual status.
            # Authorization and visual confirmation must come from the source
            # contract; the compiler does not grant them.
        if not entry or not exit_state:
            failures.append(f"PROP_STATE_MISSING:{source_id}:{prop_id}")
            continue
        for endpoint, values in (("ENTRY", entry), ("EXIT", exit_state)):
            missing = [field for field in REQUIRED_FIELDS if not str(values.get(field) or "").strip()]
            if missing:
                failures.append(f"PROP_STATE_FIELDS_MISSING:{source_id}:{prop_id}:{endpoint}:{','.join(missing)}")
        ownership_changed = any(entry.get(field) != exit_state.get(field) for field in ("owner", "hand", "disposition"))
        authorization = prop.get("transition_authorization") or state.get("transition_authorization") or {}
        if ownership_changed and authorization.get("writer_authored") is not True:
            failures.append(f"PROP_OWNERSHIP_CHANGE_NOT_WRITER_AUTHORED:{source_id}:{prop_id}")
        if action_kind == "DIALOGUE" and ownership_changed and authorization.get("writer_authored") is not True:
            failures.append(f"DIALOGUE_PROP_OWNERSHIP_CHANGE_FORBIDDEN:{source_id}:{prop_id}")
        visual = prop.get("start_frame_visual_confirmation") or state.get("start_frame_visual_confirmation") or {}
        # Time-scope check: only require visual confirmation at the beat where
        # the prop first enters the action plane. If the prop is declared hidden
        # or appears later, defer to the source contract's visibility scope.
        visibility = prop.get("visibility_scope") or state.get("visibility_scope") or "VISIBLE_AT_START"
        if not preproduction_only and visibility == "VISIBLE_AT_START":
            if visual.get("status") != "PASS" or not visual.get("evidence_ref"):
                failures.append(f"START_FRAME_PROP_STATE_NOT_VISUALLY_CONFIRMED:{source_id}:{prop_id}")
        elif visibility in ("HIDDEN_UNTIL_ACTION", "APPEARS_LATER"):
            # These scopes defer visual confirmation to the action/beat where the
            # prop enters the frame; do not require it at the segment start frame.
            pass
        states.append({
            "prop_id": prop_id,
            "entry": entry,
            "exit": exit_state,
            "ownership_changed": ownership_changed,
            "transition_authorization": deepcopy(authorization),
            "start_frame_visual_confirmation": deepcopy(visual),
        })
    return states, failures
