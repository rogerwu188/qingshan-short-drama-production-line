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


def build(
    grouping: dict[str, Any], editorial: dict[str, Any], keyframe_dir: Path,
    *, full_grouping: dict[str, Any] | None = None,
) -> dict[str, Any]:
    shots = {str(row["shot_id"]): row for row in editorial.get("shots") or []}
    units: list[dict[str, Any]] = []
    missing: list[str] = []
    classes: set[str] = set()
    if ".partial_ready" in str(grouping.get("schema") or "") and full_grouping is None:
        raise ValueError("WAVE_ANCHOR_FULL_GROUPING_REQUIRED")
    if (full_grouping is not None and grouping.get("episode")
            and grouping.get("episode") != full_grouping.get("episode")):
        raise ValueError("WAVE_ANCHOR_FULL_EPISODE_MISMATCH")
    full_units = (full_grouping or grouping).get("units") or []
    full_by_id = {str(row["unit_id"]): row for row in full_units}
    predecessor_by_id = {
        str(row["unit_id"]): full_units[index - 1] if index else None
        for index, row in enumerate(full_units)
    }
    previous_unit: dict[str, Any] | None = None
    for unit in grouping.get("units") or []:
        if full_grouping is not None:
            original = full_by_id.get(str(unit.get("unit_id")))
            if original is None or any(unit.get(key) != original.get(key) for key in (
                    "editorial_shot_ids", "real_tail_dependency", "event_boundary_contract")):
                raise ValueError(f"WAVE_ANCHOR_FULL_PLAN_MISMATCH:{unit.get('unit_id')}")
            previous_unit = predecessor_by_id[str(unit["unit_id"])]
        dependency = unit.get("real_tail_dependency") or {}
        if dependency and (previous_unit or {}).get("unit_id") != dependency.get("previous_unit_id"):
            raise ValueError(f"CONTINUOUS_COVERAGE_PREDECESSOR_MISMATCH:{unit['unit_id']}")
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
        if boundary["status"] != "PASS":
            raise ValueError(";".join(boundary["failures"]))
        action_continuity = unit_action_continuity_contract.evaluate(previous_unit, unit)
        if action_continuity["status"] == "FAIL":
            raise ValueError(";".join(action_continuity["failures"]))
        previous_unit_id = boundary.get("previous_unit_id")
        boundary_class = str(boundary["boundary_class"])
        if dependency and boundary_class != "HARD_CONTINUATION":
            raise ValueError(f"CONTINUOUS_COVERAGE_REQUIRES_UNCHANGED_CAMERA:{unit['unit_id']}")
        if dependency:
            boundary["real_tail_dependency"] = deepcopy(dependency)
        independent_opening = boundary_class in {"NEW_EVENT_ANCHOR", "MOTIVATED_CUT"}
        # CAMERA_GRAMMAR_V1 (2026-10-24): S6 rejected this continuity unit's tail start frame (speaker missing /
        # at the edge / extra face; start_frame_source recorded in the S6 wave state, copied onto the grouping
        # unit by build_nalu_preproduction).  Only a motivated-cut opener can drop the tail state reference.
        tail_rejected = (boundary_class == "MOTIVATED_CUT"
                         and unit.get("start_frame_source") == TAIL_REJECTED_START_FRAME_SOURCE)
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
        paths = [_latest_keyframe(keyframe_dir, shot_id) for shot_id in anchor_shots]
        missing.extend(shot_id for shot_id, path in zip(anchor_shots, paths) if not path.is_file())
        previous_final = unit.get("previous_unit_final_frame") or {}
        # CAMERA_GRAMMAR_V1: an own-keyframe start-frame decision withholds the tail from the grouping unit; a hard
        # continuation still opens on it, and a rejected tail stays on record as audit evidence.
        withheld = unit.get("withheld_previous_unit_final_frame") or {}
        if withheld and not previous_final and (boundary_class == "HARD_CONTINUATION" or tail_rejected):
            previous_final = withheld
        if (previous_final and (dependency or previous_final.get("previous_unit_id"))
                and previous_final.get("previous_unit_id") != previous_unit_id):
            raise ValueError(f"PREVIOUS_FINAL_FRAME_PREDECESSOR_MISMATCH:{unit['unit_id']}")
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
            "editorial_shot_ids": deepcopy(unit.get("editorial_shot_ids") or []),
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
                    "rejected_tail_sha256": previous_final.get("sha256")} if tail_rejected else {}),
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
    parser.add_argument("--full-grouping-plan", type=Path,
                        help="Full episode grouping required when compiling a ready-unit subset")
    args = parser.parse_args()
    plan = build(
        json.loads(args.grouping_plan.read_text(encoding="utf-8")),
        json.loads(args.editorial_manifest.read_text(encoding="utf-8")),
        args.keyframe_dir,
        full_grouping=(json.loads(args.full_grouping_plan.read_text(encoding="utf-8"))
                       if args.full_grouping_plan else None),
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
