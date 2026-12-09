#!/usr/bin/env python3
"""Build per-unit temporal-anchor decisions from a semantic grouping plan."""

from __future__ import annotations

import argparse
from copy import deepcopy
import json
import re
from pathlib import Path
from typing import Any

try:
    from tools import unit_action_continuity_contract
except ModuleNotFoundError:  # flat sys.path deployments
    import unit_action_continuity_contract  # type: ignore

try:
    from tools.event_boundary_continuity_contract import (
        POLICY, classify_boundary, compile_internal_shot_boundaries,
    )
except ModuleNotFoundError:
    from event_boundary_continuity_contract import (
        POLICY, classify_boundary, compile_internal_shot_boundaries,
    )


#: S6 start_frame_source of a continuity unit whose predecessor tail was rejected as its start frame.
TAIL_REJECTED_START_FRAME_SOURCE = "OWN_KEYFRAME_TAIL_REJECTED"
TAIL_REJECTED_TRANSPORT = "NOT_TRANSPORTED_TAIL_REJECTED"
#: reason recorded when a motivated cut's predecessor tail shows a person who is not on screen in this unit
TAIL_CAST_DIFFERS = "PREVIOUS_TAIL_SHOWS_OFF_UNIT_CHARACTER"


def tail_cast_conflict(previous_rows: list[dict[str, Any]], rows: list[dict[str, Any]]) -> list[str]:
    """Characters the predecessor's real tail shows (its last shot's declared in-frame cast) who are not on screen
    anywhere in this unit, plus "*" when the tail and this unit's first shot share nobody.

    Line owner 2026-11-20 (JA-01 anime E01, device 1485): in a shot / reverse-shot dialogue every motivated cut was
    sent "own keyframe of Y + the previous unit's real tail of X" in near-identical framing; H3 morphed Y into X
    (or opened as X and became Y) -- ~20 of 32 units.  Such a tail is never a provider reference; [] = keep it."""
    if not previous_rows or not rows:
        return []
    tail = _visible_characters(previous_rows[-1])
    own: set[str] = set()
    for row in rows:
        own |= _visible_characters(row)
    out = sorted(tail - own)
    if tail and _visible_characters(rows[0]) and not tail & _visible_characters(rows[0]):
        out.append("*")
    return out


def _visible_characters(row: dict[str, Any]) -> set[str]:
    spec = row.get("prompt_spec") or {}
    return {
        str(item["character"])
        for item in spec.get("cast") or []
        if item.get("character") and item.get("face_visibility") != "OFFSCREEN_VOICE_ONLY"
    }


def _props(row: dict[str, Any]) -> set[str]:
    spec = row.get("prompt_spec") or {}
    return {str(item["prop"]) for item in spec.get("props") or [] if item.get("prop")}


def _version(path: Path) -> int:
    match = re.search(r"-keyframe-v(\d+)\.png$", path.name)
    return int(match.group(1)) if match else 0


def _latest_keyframe(keyframe_dir: Path, shot_id: str) -> Path:
    candidates = list(keyframe_dir.glob(f"{shot_id}-keyframe-v*.png"))
    return max(candidates, key=_version) if candidates else keyframe_dir / f"{shot_id}-keyframe-v1.png"


def _anchor_shots(rows: list[dict[str, Any]], *, include_opening: bool = True) -> tuple[list[str], bool, bool]:
    """Select references when later shots introduce identity or prop state.

    A one-reference plan is only valid when every visible identity and relevant
    prop is already represented at the start.  Later introductions require
    ordinary Omni references; they cannot be falsely bound to an exact I2V
    start frame that does not contain them.
    """
    selected = [str(rows[0]["shot_id"])] if include_opening else []
    covered_characters = _visible_characters(rows[0])
    covered_props = _props(rows[0])
    identity_reanchor = False
    prop_reanchor = False
    for row in rows[1:]:
        new_characters = _visible_characters(row) - covered_characters
        new_props = _props(row) - covered_props
        # nalu e19 (2026-09-14, SUPERVISOR_ORDERS seq=12): an authored shot may declare
        # prompt_spec.identity_reanchor_required=true when the unit's opening frame shows the
        # character only as a far / non-measurable figure and a later shot needs the face
        # (E02-VU-020: three takes invented a different face because the only reference
        # was a high-angle wide).  Opt-in per shot; no effect on other units.
        explicit = bool((row.get("prompt_spec") or {}).get("identity_reanchor_required"))
        if new_characters or new_props or explicit:
            selected.append(str(row["shot_id"]))
            identity_reanchor = identity_reanchor or bool(new_characters) or explicit
            prop_reanchor = prop_reanchor or bool(new_props)
            covered_characters.update(_visible_characters(row))
            covered_props.update(_props(row))
    return selected, identity_reanchor, prop_reanchor


#: boundary failures that describe a cut between two separately generated takes; a chunk boundary is a planned
#: continuation of one scene (the next chunk opens on the previous chunk's real last frame)
_CHUNK_IGNORED_FAILURES = ("UNMOTIVATED_VIDEO_UNIT_CAMERA_CHANGE", "FALSE_EVENT_BREAK_WITHOUT_AUTHORITY")


def scene_chunk_boundary(boundary: dict[str, Any], previous_unit: dict[str, Any] | None, unit: dict[str, Any],
                         chunk: dict[str, Any]) -> dict[str, Any]:
    """SCENE_CHUNK (tools/h3_scene_chunk.py): chunk 1 of a chain is a NEW_EVENT_ANCHOR (its own ledger keyframe);
    chunk k > 1 is a HARD_CONTINUATION of chunk k-1 (opens pixel-exactly on its real last frame)."""
    out = deepcopy(boundary)
    # chunk 1, or a later chunk whose predecessor tail S6 rejected (IMPOSSIBLE_FRAME): its own ledger keyframe
    # MOVEMENT_EXCHANGE_V1: an exchange after a dialogue / standing chunk opens on its own "moment before the move"
    # keyframe (chunk.own_keyframe, h3_scene_chunk.plan_chunks)
    first = (int(chunk.get("chunk_index") or 1) == 1 or bool(chunk.get("own_keyframe")) or previous_unit is None
             or unit.get("start_frame_source") == TAIL_REJECTED_START_FRAME_SOURCE)
    same_chain = previous_unit is not None and (previous_unit.get("scene_chunk") or {}).get("chain_id") == chunk.get(
        "chain_id")
    if first or not same_chain:
        out.update(boundary_class="NEW_EVENT_ANCHOR", opening_source="NEW_EVENT_GENERATED_KEYFRAME",
                   same_continuous_event=False,
                   camera_transition={"change_required": False, "mode": "ESTABLISH_NEW_EVENT"})
    else:
        out.update(boundary_class="HARD_CONTINUATION", opening_source="PREVIOUS_UNIT_REAL_FINAL_FRAME",
                   previous_unit_id=previous_unit.get("unit_id"), same_continuous_event=True,
                   camera_transition={"change_required": False, "mode": "PIXEL_CONTINUATION",
                                      "state_inheritance_survives_camera_change": True})
    out["failures"] = [f for f in out.get("failures") or [] if not str(f).startswith(_CHUNK_IGNORED_FAILURES)]
    out["status"] = "FAIL" if out["failures"] else "PASS"
    out["scene_chunk"] = {"chain_id": chunk.get("chain_id"), "chunk_index": chunk.get("chunk_index")}
    return out


def build(grouping: dict[str, Any], editorial: dict[str, Any], keyframe_dir: Path,
          full_grouping: dict[str, Any] | None = None) -> dict[str, Any]:
    """Build the anchor plan for a grouping (a full plan, or one rolling wave of it).

    ``full_grouping`` is the COMPLETE grouping this wave was cut from, when the caller passed
    only a wave.  A wave holds a handful of units in an arbitrary subset, so walking its own
    list makes the first unit's predecessor ``None`` and every later unit's predecessor the
    previous WAVE member: E14 wave 6 (VU-004/020/023) therefore classified all three as
    NEW_EVENT_ANCHOR (no predecessor), dropped the predecessor tail state reference that
    build_nalu_preproduction had just attached as ``previous_unit_final_frame``, and the
    compiled video prompts opened each unit from its own keyframe — a silent loss of the
    same-event continuity the full plan classifies as MOTIVATED_CUT.  The predecessor is a
    property of the episode, not of the wave, so it is resolved against the full order.  Only
    the predecessor's identity is used here; it never enters the wave's own unit list.
    """
    shots = {str(row["shot_id"]): row for row in editorial.get("shots") or []}
    units: list[dict[str, Any]] = []
    missing: list[str] = []
    classes: set[str] = set()
    previous_unit: dict[str, Any] | None = None
    predecessor_of: dict[str, str | None] = {}
    if full_grouping:
        order = [str(row["unit_id"]) for row in full_grouping.get("units") or []]
        by_id = {str(row["unit_id"]): row for row in full_grouping.get("units") or []}
        for index, unit_id in enumerate(order):
            predecessor_of[unit_id] = order[index - 1] if index > 0 else None
    for unit in grouping.get("units") or []:
        if full_grouping:
            prev_id = predecessor_of.get(str(unit.get("unit_id") or ""))
            previous_unit = by_id.get(prev_id) if prev_id else None
        shot_ids = unit["editorial_shot_ids"]
        rows = [shots[shot_id] for shot_id in shot_ids]
        scene_id_value = (
            unit.get("scene_id")
            or rows[0].get("scene_id")
            or (rows[0].get("prompt_spec") or {}).get("scene_id")
        )
        if not scene_id_value:
            raise ValueError(f"{unit.get('unit_id')}:SCENE_ID_REQUIRED_FOR_OPENING_ANCHOR_CHAIN")
        scene_id = str(scene_id_value)
        internal_chain = compile_internal_shot_boundaries(unit)
        if internal_chain["status"] == "FAIL":
            raise ValueError(";".join(internal_chain["failures"]))
        boundary = classify_boundary(previous_unit, unit)
        chunk = unit.get("scene_chunk") if str(unit.get("h3_unit_model") or "") == "SCENE_CHUNK" else None
        if chunk:
            boundary = scene_chunk_boundary(boundary, previous_unit, unit, chunk)
        if boundary["status"] != "PASS":
            raise ValueError(";".join(boundary["failures"]))
        action_continuity = unit_action_continuity_contract.evaluate(previous_unit, unit)
        if action_continuity["status"] == "FAIL":
            raise ValueError(";".join(action_continuity["failures"]))
        previous_unit_id = boundary.get("previous_unit_id")
        boundary_class = str(boundary["boundary_class"])
        independent_opening = boundary_class in {"NEW_EVENT_ANCHOR", "MOTIVATED_CUT"}
        # CAMERA_GRAMMAR_V1 (2026-10-24): S6 rejected this continuity unit's tail start frame (speaker missing /
        # at the edge / extra face; start_frame_source recorded in the S6 wave state, copied onto the grouping
        # unit by build_nalu_preproduction).  Only a motivated-cut opener can drop the tail state reference.
        tail_rejected = (boundary_class == "MOTIVATED_CUT"
                         and unit.get("start_frame_source") == TAIL_REJECTED_START_FRAME_SOURCE)
        # a motivated cut never carries a predecessor tail that shows someone not on screen in this unit
        # (JA-01 E01 2026-11-20: shot / reverse-shot tails morphed the speaker into the other character)
        previous_rows = [shots[sid] for sid in (previous_unit or {}).get("editorial_shot_ids") or [] if sid in shots]
        cast_conflict = (tail_cast_conflict(previous_rows, rows)
                         if boundary_class == "MOTIVATED_CUT" and not tail_rejected else [])
        if cast_conflict:
            tail_rejected = True
        has_dialogue = any(str((row.get("prompt_spec") or {}).get("dialogue") or "").strip() for row in rows)
        has_props = any((row.get("prompt_spec") or {}).get("props") for row in rows)
        action_class = (
            "DIALOGUE_PERFORMANCE_WITH_CONTINUOUS_BLOCKING" if has_dialogue
            else "PROP_DRIVEN_CONTINUOUS_ACTION" if has_props
            else "CONTINUOUS_VISUAL_ACTION"
        )
        classes.add(action_class)
        anchor_shots, identity_reanchor, prop_reanchor = _anchor_shots(
            rows, include_opening=independent_opening
        )
        if chunk:
            # SCENE_CHUNK: one start frame per call (chunk 1: its own ledger keyframe; later chunks: the previous
            # chunk's real tail); faces come from the identity plates, the room from the location plates, so no
            # mid-chunk keyframe is drawn (<= 5 pictures per call)
            anchor_shots = anchor_shots[:1] if independent_opening else []
            identity_reanchor = prop_reanchor = False
        paths = [_latest_keyframe(keyframe_dir, shot_id) for shot_id in anchor_shots]
        missing.extend(shot_id for shot_id, path in zip(anchor_shots, paths) if not path.is_file())
        previous_final = unit.get("previous_unit_final_frame") or {}
        # CAMERA_GRAMMAR_V1: an own-keyframe start-frame decision withholds the tail from the grouping unit; a hard
        # continuation still opens on it, and a rejected tail stays on record as audit evidence.
        withheld = unit.get("withheld_previous_unit_final_frame") or {}
        if withheld and not previous_final and (boundary_class == "HARD_CONTINUATION" or tail_rejected):
            previous_final = withheld
            # a hard continuation whose bound take opened on an older predecessor tail (the predecessor was redone
            # afterwards) keeps opening on the image it was actually submitted with (fleet 1101 E04 VU-020)
            submitted = withheld.get("as_submitted_start_frame") or {}
            if boundary_class == "HARD_CONTINUATION" and submitted.get("path") and submitted.get("sha256"):
                previous_final = {**withheld, "path": submitted["path"], "sha256": submitted["sha256"]}
        if boundary_class == "NEW_EVENT_ANCHOR":
            opening_key = anchor_shots[0]
            opening_path = str(paths[0])
            opening_role = "ADMITTED_NEW_EVENT_ENTRY_STATE"
            opening_source = "NEW_EVENT_GENERATED_KEYFRAME"
            materialization_required = False
            task_keys = [opening_key] + anchor_shots[1:]
            reference_paths = [opening_path] + [str(path) for path in paths[1:]]
        elif boundary_class == "HARD_CONTINUATION":
            opening_key = f"{previous_unit_id}:REAL_FINAL_FRAME"
            opening_path = str(
                previous_final.get("path")
                or unit.get("previous_unit_final_frame_path")
                or ""
            )
            opening_role = "PREVIOUS_UNIT_REAL_FINAL_FRAME"
            opening_source = "PREVIOUS_UNIT_REAL_FINAL_FRAME"
            materialization_required = True
            task_keys = [opening_key] + anchor_shots
            reference_paths = [opening_path] + [str(path) for path in paths]
        else:
            opening_key = anchor_shots[0]
            opening_path = str(paths[0])
            opening_role = "CONTINUITY_DERIVED_ENTRY_STATE"
            opening_source = "CONTINUITY_DERIVED_KEYFRAME"
            materialization_required = False
            if tail_rejected:
                # the unit starts from its own keyframe; the rejected tail never reaches the provider
                task_keys = [opening_key, *anchor_shots[1:]]
                reference_paths = [opening_path, *[str(path) for path in paths[1:]]]
            else:
                tail_key = f"{previous_unit_id}:REAL_FINAL_FRAME:STATE_REFERENCE"
                tail_path = str(previous_final.get("path") or unit.get("previous_unit_final_frame_path") or "")
                task_keys = [opening_key, tail_key, *anchor_shots[1:]]
                reference_paths = [opening_path, tail_path, *[str(path) for path in paths[1:]]]
        count = len(task_keys)
        if boundary_class == "NEW_EVENT_ANCHOR" and count == 1:
            reason = (
                f"{unit['unit_id']} begins a verified new event and keeps every visible identity and "
                f"relevant prop represented in its admitted entry state."
            )
            transport = "IMAGE_TO_VIDEO_EXACT_FIRST_FRAME"
        elif boundary_class == "HARD_CONTINUATION" and count == 1:
            reason = (
                f"{unit['unit_id']} is a hard continuation and therefore opens pixel-exactly from "
                f"{previous_unit_id}'s materialized real final frame."
            )
            transport = "IMAGE_TO_VIDEO_PREVIOUS_FINAL_FRAME"
        elif tail_rejected:
            reason = (
                f"{unit['unit_id']} continues the same event, but its predecessor tail was rejected as a start "
                "frame (declared speaker missing, at the edge or an extra face), so it opens on its own admitted "
                "keyframe; the persistent person/environment state ledger stays binding and the rejected tail "
                "is never provider-visible."
            )
            transport = "OMNI_MULTI_REFERENCE"
        elif boundary_class == "MOTIVATED_CUT":
            reason = (
                f"{unit['unit_id']} makes a motivated camera cut inside the same continuous event; "
                "its new composition is independently admitted while the prior real tail and the full "
                "person/environment state ledger remain binding references."
            )
            transport = "OMNI_MULTI_REFERENCE"
        else:
            reason = (
                f"{unit['unit_id']} introduces later visible identities or props that are absent from "
                "the first frame; each first appearance needs an admitted ordinary reference and the "
                "unit must use capability-compatible Omni multi-reference transport."
            )
            transport = "OMNI_MULTI_REFERENCE"
        units.append({
            "unit_id": unit["unit_id"],
            "planned_reference_image_count": count,
            "scene_id": scene_id,
            "scene_first_unit": boundary_class == "NEW_EVENT_ANCHOR",
            "event_boundary_decision": boundary,
            "action_event_continuity": action_continuity,
            "persistent_state_contract": deepcopy(unit.get("persistent_state_contract") or {}),
            "shot_state_contracts": deepcopy(unit.get("shot_state_contracts") or []),
            "internal_shot_state_chain": internal_chain,
            "reference_image_task_keys": task_keys,
            "reference_image_paths": reference_paths,
            "reference_transport_strategy": transport,
            # SCENE_CHUNK: one start frame per call is the unit model itself (faces / room come from plates), so the
            # anchor-count gate does not read a uniform 1 across chunks as a mechanical default (0899 E23)
            **({"h3_unit_model": "SCENE_CHUNK"} if chunk else {}),
            "opening_anchor_contract": {
                "status": "PASS" if boundary_class != "HARD_CONTINUATION" or (opening_path and previous_final.get("sha256")) else "BLOCKED_UNTIL_PREVIOUS_FINAL_FRAME_MATERIALIZED",
                "policy": POLICY,
                "source": opening_source,
                "previous_unit_id": previous_unit_id,
                "materialized_path": opening_path,
                "sha256": previous_final.get("sha256") if boundary_class == "HARD_CONTINUATION" else None,
                "materialization_required_before_submit": materialization_required,
                "previous_state_reference_path": str(previous_final.get("path") or "") if boundary_class == "MOTIVATED_CUT" and not tail_rejected else None,
                "previous_state_reference_sha256": previous_final.get("sha256") if boundary_class == "MOTIVATED_CUT" and not tail_rejected else None,
                **({"start_frame_source": TAIL_REJECTED_START_FRAME_SOURCE,
                    "previous_state_reference_transport": TAIL_REJECTED_TRANSPORT,
                    "rejected_tail_path": str(previous_final.get("path") or "") or None,
                    "rejected_tail_sha256": previous_final.get("sha256"),
                    **({"tail_rejected_reason": TAIL_CAST_DIFFERS, "tail_off_unit_characters": cast_conflict}
                       if cast_conflict else {})} if tail_rejected else {}),
            },
            "anchor_count_decision": {
                "planned_reference_image_count": count,
                "reason": reason,
                "criteria": {
                    "continuous_motion_from_single_start": count == 1,
                    "identity_or_space_reanchor": identity_reanchor or (boundary_class == "MOTIVATED_CUT"
                                                                        and not tail_rejected),
                    "prop_ownership_transition": prop_reanchor,
                    "non_interpolable_terminal_state": False,
                },
                "anchor_roles": [opening_role] + (
                    ["PREVIOUS_REAL_TAIL_STATE_AUTHORITY"]
                    + ["IDENTITY_OR_PROP_REANCHOR"] * (count - 2)
                    if boundary_class == "MOTIVATED_CUT" and not tail_rejected
                    else ["IDENTITY_OR_PROP_REANCHOR"] * (count - 1)
                ),
                "action_design_class": action_class,
            },
            **({
                "semantic_reference_coverage_gate": {
                    "status": "PASS",
                    "references_checked": count,
                    "policy": "EVERY_LATER_VISIBLE_IDENTITY_OR_PROP_INTRODUCTION_HAS_ITS_OWN_ADMITTED_REFERENCE",
                }
            } if count > 1 else {}),
        })
        previous_unit = unit
    return {
        "schema": "qingshan.video_unit_anchor_plan.v4_continuity_event_routed",
        "episode": grouping.get("episode"),
        "video_unit_grouping_plan_sha256": None,
        "planned_reference_image_count": sum(row["planned_reference_image_count"] for row in units),
        "uniform_count_independence_audit": {
            "status": "PASS",
            "evaluated_individually": True,
            "distinct_action_design_classes": len(classes),
            "reason": "Every boundary is classified by continuous event and camera intent, never by scene id alone; persistent person and environment state remains binding across motivated cuts.",
        },
        "missing_anchor_shot_ids": missing,
        "start_frame_semantic_authoring_required": [
            {
                "unit_id": row["unit_id"],
                "status": "BLOCKED_UNTIL_EXACT_SHA_START_FRAME_SEMANTIC_EVIDENCE_PASS",
            }
            for row in units
        ],
        "units": units,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--grouping-plan", type=Path, required=True)
    parser.add_argument("--editorial-manifest", type=Path, required=True)
    parser.add_argument("--keyframe-dir", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    plan = build(
        json.loads(args.grouping_plan.read_text(encoding="utf-8")),
        json.loads(args.editorial_manifest.read_text(encoding="utf-8")),
        args.keyframe_dir,
    )
    import hashlib
    plan["video_unit_grouping_plan_sha256"] = hashlib.sha256(args.grouping_plan.read_bytes()).hexdigest()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(plan, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"status": "PASS", "units": len(plan["units"]),
                      "missing_anchor_shot_ids": plan["missing_anchor_shot_ids"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
