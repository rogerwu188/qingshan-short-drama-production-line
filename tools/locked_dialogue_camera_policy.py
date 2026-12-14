#!/usr/bin/env python3
"""LOCKED_DIALOGUE_CAMERA_V1 switch (line owner 2026-10-30, E12 成片审看 item 2).

Dialogue units default to a locked-off camera; a move needs the writer's own camera text to ask for
one, and a move never reverses direction inside a unit.  Never retroactive: an episode is under the
policy only when its generation contract declares ``locked_dialogue_camera_policy =
LOCKED_DIALOGUE_CAMERA_V1`` or configs/LOCKED_DIALOGUE_CAMERA_V1.json lists the episode.  Camera plans
built under the policy carry ``camera_policy = LOCKED_DIALOGUE_CAMERA_V1`` so the renderer and the
prompt lints can recognise them without an episode id.

Effects (each site documents its own branch):
  * adapt_v4_layers_to_runtime: dialogue shots default LOCKED/NONE unless the directing slug authors a
    move; one direction per family per scene (no PUSH_IN/PULL_OUT alternation between adjacent shots)
  * static_design_gate: R1/R2/R3/R4/R6 (forced motion) are advisories; R9 (dialogue shot moving without
    an authored move) and R10 (opposite directions of one family inside a scene) BLOCK
  * h3_provider_prompt_renderer: a LOCKED plan renders the fixed-camera sentence; a moving plan says
    "one direction only, never reverses"; every beat of a dialogue unit that has no dialogue literal
    carries an explicit no-speech instruction; a short line gets breathing room
  * prompt_batch_qa: vp_dialogue_unit_locked_camera / vp_camera_move_single_direction /
    vp_silent_beats_declared lints
  * a contract stamped ``locked_dialogue_writer_motive: true`` (nalu adapter from E13) additionally gets
    static_design_gate R11: a dialogue move in the writer's camera text without 「动机：…」 BLOCKs
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

POLICY_ID = "LOCKED_DIALOGUE_CAMERA_V1"
FIELD = "locked_dialogue_camera_policy"
PLAN_FIELD = "camera_policy"
#: contract flag stamped by a line's own adapter (nalu: E13 onward) — the writing layer owns the default, so a
#: dialogue move written in the camera text must carry its motive 「动机：…」 (static_design_gate R11)
WRITER_MOTIVE_FIELD = "locked_dialogue_writer_motive"
POLICY_PATH = Path(__file__).resolve().parents[1] / "configs" / "LOCKED_DIALOGUE_CAMERA_V1.json"


#: the series the bare episode ids of the config belong to when the config does not say (the 2026-10-30 E12 review)
LEGACY_PROJECT_ID = "NALU-YEWUJIANG"


def listed(policy: dict[str, Any], episode: str | None, project_id: str | None) -> bool:
    """EPISODE_SCOPE_V1 (焚骨宴 E12, 2026-12-14): the config listed bare 「E12」 from another series' review, so every
    series' E12 came under the policy.  An entry 「<project_id>:E12」 names one series; a bare 「E12」 applies only to
    the config's ``enabled_project_ids`` (default :data:`LEGACY_PROJECT_ID`).  A contract without a project id is the
    default (legacy) scope, as before."""
    match = re.match(r"E\d+", str(episode or "").strip().upper())
    if not match:
        return False
    ep = match.group(0)
    project = str(project_id or "").strip().upper() or LEGACY_PROJECT_ID
    owners = {str(v).strip().upper() for v in (policy.get("enabled_project_ids") or [LEGACY_PROJECT_ID])}
    for value in policy.get("enabled_episodes") or []:
        scope, sep, entry = str(value).strip().upper().rpartition(":")
        if sep and entry == ep and scope == project:
            return True
        if not sep and entry == ep and project in owners:
            return True
    return False


def active(contract: dict[str, Any] | None, *, episode: str | None = None, project_id: str | None = None) -> bool:
    declared = str((contract or {}).get(FIELD) or "").strip().upper()
    if declared:
        return declared == POLICY_ID
    try:
        policy = json.loads(POLICY_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        policy = {}
    return listed(policy if isinstance(policy, dict) else {}, episode or (contract or {}).get("episode"),
                  project_id or (contract or {}).get("project_id"))


def writer_motive_required(contract: dict[str, Any] | None) -> bool:
    return bool((contract or {}).get(WRITER_MOTIVE_FIELD) is True) and active(contract)


def plan_under_policy(plan: dict[str, Any] | None) -> bool:
    """A camera plan stamped by a builder/adapter running under the policy."""
    return str((plan or {}).get(PLAN_FIELD) or "").strip().upper() == POLICY_ID


def stamp_plan(plan: dict[str, Any]) -> dict[str, Any]:
    if isinstance(plan, dict):
        plan[PLAN_FIELD] = POLICY_ID
    return plan
