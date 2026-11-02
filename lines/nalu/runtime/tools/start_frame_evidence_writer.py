#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""start_frame_evidence_writer.py — D-5: the start-frame observation receipt.

``grouped_anchor_semantic_contract.validate_start_anchor_semantics``, reached
from ``compile_grouped_seedance_manifest.py:849-859``, re-reads a
``qingshan.start_frame_semantic_evidence.v1`` file named by the contract's
``evidence_ref`` and cross-checks it against the contract byte for byte:

    payload.status                        == "PASS"
    payload.reference_path                == the admitted first reference's path
    payload.reference_sha256              == that reference's sha256
    sorted(set(observed_visible_characters)) == the contract's own
    sorted(set(observed_visible_props))      == the contract's own
    list(dict.fromkeys(observed_space_anchors)) == the contract's own
    camera_start_framing_match / space_match / empty_establishing_frame
                                          are compared with ``is`` (identity)

and the contract's observed lists must in turn be supersets of the SCRIPT's
expectations (``_visible_characters`` / ``_visible_props`` of the first shot's
prompt_spec, plus the mapped start-space anchors).

The only existing writers are zero-argument builders hardcoded to E43/E44 whose
``review_method`` is an explicit human contact-sheet review.  This one is
parameterised by episode and its ``review_method`` is
``CLAUDE_VLM_STRUCTURED_REVIEW``: the observed lists and the three booleans come
from a submitted ``start_frame`` review in which a Claude reviewer compared the
real keyframe against the unit's ``entry_state``.  Nothing here is inferred from
the expectations — a receipt is only written when the reviewer reported it.

Path convention.  ``build_nalu_preproduction.py:1006-1007`` authors
``expected_evidence_ref = "reports/start_frame_evidence/<UNIT>_start_frame_evidence.json"``
and ``grouped_anchor_semantic_contract._resolve`` resolves a relative
``evidence_ref`` against the ENGINE root.  This tool writes exactly there (and
mirrors a copy next to the episode's other reports for the pipeline receipts).

CLI
---
  write  --episode EP --review <submitted start_frame review>
  verify --episode EP
  status --episode EP
"""

from __future__ import annotations

import argparse
import fcntl
import json
import shutil
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

from nalu_qa_common import (  # noqa: E402
    ENGINE, REVIEWER_ID, REVIEW_METHOD, START_FRAME_EVIDENCE_RELDIR, Expectations,
    QaPaths, engine_module, now, read_json, sha256_file, write_json,
)

TOOL_ID = "start_frame_evidence_writer.v1"

#: Line-owner default acceptance of a start frame that does not show the unit's entry state (2026-10-14).
#: A derived start frame is the previous unit's REAL tail; when the video model ends the previous unit off
#: script (character turned away or out of frame, prop gone) the receipt FAILs and the line stops for good,
#: although the production contract says quality never blocks.  An active, source-receipted
#: GATE_FAIL_ACCEPTANCE order for this pseudo-gate, naming EVERY blocker of the unit as
#: "<unit_id>:<blocker>[:<item>]" and binding the start frame's exact sha256 (media_sha256_by_item keyed by
#: unit id), turns the receipt into ACCEPTED_BY_LINE_OWNER_ORDER.  The observations stay as reviewed (a
#: missing character is NOT listed as observed); the blockers stay on the receipt; the engine validator
#: (grouped_anchor_semantic_contract) waives exactly the accepted gaps.  Integrity blockers — a missing
#: keyframe or one changed since review — are never acceptable.
START_FRAME_GATE_ID = "START-FRAME-SEMANTIC-EVIDENCE"
NEVER_ACCEPTABLE_BLOCKERS = ("KEYFRAME_MISSING", "KEYFRAME_CHANGED_SINCE_REVIEW")
AUTH_ENV = {"orders_path": "NALU_SUPERVISOR_ORDERS_PATH", "latest_order_seq": "NALU_LATEST_ORDER_SEQ",
            "line_owner_id": "NALU_LINE_OWNER_ID"}


def blocker_detectors(unit_id: str, blockers: list[str]) -> list[str]:
    """One detector per accepted gap: list-valued blockers are split per item."""
    out: list[str] = []
    for blocker in blockers:
        code, sep, items = blocker.partition(":")
        if sep and code.startswith("REQUIRED_") and items:
            out.extend(f"{unit_id}:{code}:{item}" for item in items.split(",") if item)
        else:
            out.append(f"{unit_id}:{blocker}")
    return sorted(set(out))


def line_owner_orders() -> tuple[list[dict[str, Any]], str]:
    """The private, source-receipted order inbox named by qingshan.json ``authorization`` (or NALU_* env)."""
    import os
    import nalu_paths as _np
    import roger_gate_acceptance as _rga
    cfg = read_json(Path(f"{_np.RUNTIME_ROOT}") / "qingshan.json", {}) or {}
    raw = cfg.get("authorization") if isinstance(cfg.get("authorization"), dict) else {}
    path = os.environ.get(AUTH_ENV["orders_path"]) or raw.get("supervisor_orders_path") or ""
    issuer = str(os.environ.get(AUTH_ENV["line_owner_id"]) or raw.get("line_owner_id") or "").strip()
    try:
        latest = int(os.environ.get(AUTH_ENV["latest_order_seq"]) or raw.get("latest_order_seq") or 0)
    except (TypeError, ValueError):
        latest = 0
    if not path or not issuer or latest < 1 or not Path(str(path)).is_absolute():
        return [], issuer
    return _rga._orders(Path(str(path)), expected_latest_seq=latest, engine_root=ENGINE), issuer


def start_frame_acceptance(episode: str, unit_id: str, blockers: list[str], reference_sha: str | None,
                           orders: list[dict[str, Any]], issuer: str) -> dict[str, Any] | None:
    """The acceptance record for a failing start-frame receipt, or None (stays FAIL)."""
    import roger_gate_acceptance as _rga
    if not blockers or not reference_sha or not orders or not issuer:
        return None
    if any(b.split(":")[0] in NEVER_ACCEPTABLE_BLOCKERS for b in blockers):
        return None
    detectors = blocker_detectors(unit_id, blockers)
    order = _rga.find_acceptance(orders, episode=episode, gate_id=START_FRAME_GATE_ID, failing=detectors,
                                 media_sha256=reference_sha, media_item_id=unit_id, expected_issuer=issuer,
                                 engine_root=ENGINE)
    if order is None:
        return None
    record = _rga.acceptance_record(order, episode=episode, gate_id=START_FRAME_GATE_ID, failing=detectors,
                                    media_sha256=reference_sha, media_item_id=unit_id,
                                    gate_result_path=str(evidence_path(episode, unit_id)))
    record["accepted_blockers"] = list(blockers)
    return record
EVIDENCE_SCHEMA = "qingshan.start_frame_semantic_evidence.v1"


def evidence_path(episode: str, unit_id: str) -> Path:
    return ENGINE / START_FRAME_EVIDENCE_RELDIR / f"{unit_id}_start_frame_evidence.json"


def _bool(value: Any) -> bool | None:
    text = str(value).upper()
    if text in {"YES", "PASS", "TRUE"}:
        return True
    if text in {"NO", "FAIL", "FALSE"}:
        return False
    return None


def provider_request_binding(episode: str, submitted: dict[str, Any], *,
                             unit_id: str, submitted_path: Path) -> dict[str, Any]:
    """The provider-request block this start-frame receipt carries.

    One binder, not a second one: ``keyframe_q1_builder.provider_request_binding``
    already reads the authoring manifest and stamps the review request sha, and
    the record shape must be identical for ``provider_request_digest.py
    bind-receipt`` to find ``provider_request.request_sha256`` in both.  A start
    frame is a DERIVED asset, so its provider row is the video unit's; when the
    grouped manifest is absent the block says so rather than guessing a keyframe.
    """
    import keyframe_q1_builder as _q1
    binding = _q1.provider_request_binding(
        episode, submitted, submitted_path=submitted_path, unit_id=unit_id, task_key=unit_id)
    request = binding.get("provider_request") or {}
    if not request.get("manifest_task_key"):
        p = QaPaths(episode)
        grouped = read_json(getattr(p, "grouped_seedance", None) or "", {}) or {}
        for row in grouped.get("units") or []:
            if isinstance(row, dict) and str(row.get("unit_id") or "") == str(unit_id):
                binding["provider_request"].update({
                    "manifest_task_key": row.get("unit_id"),
                    # a grouped unit's prompt is compiled at S6; the manifest names
                    # the file, not its sha, and a sha is never invented here
                    "model": row.get("model"),
                    "prompt_file": None,
                    "prompt_sha256": None,
                    "reviewed_request_sha256": row.get("reviewed_request_sha256"),
                })
                binding["nulls"].pop("provider_request", None)
                binding["nulls"]["provider_request.prompt_sha256"] = (
                    "VIDEO_PROMPT_COMPILED_AT_S6_NOT_AT_START_FRAME_REVIEW")
                break
    return binding


def _q1_binding_summary(episode: str, rows: list[dict[str, Any]]) -> dict[str, Any]:
    """The same roll-up the Q1 index uses, so the two records read alike."""
    import keyframe_q1_builder as _q1
    return _q1.binding_summary(episode, rows)


ADMITTED_STATUSES = {"PASS", "ACCEPTED_BY_LINE_OWNER_ORDER", "ADMITTED_BY_STANDING_POLICY"}
REVIEW_BINDINGS = ("review_file", "review_request_file", "review_answers_file")


def _index_binding_failure(row: dict[str, Any], episode: str) -> str | None:
    path, sha = row.get("reference_path"), row.get("reference_sha256")
    if not path or not sha or sha256_file(path) != sha:
        return "MEDIA_SHA"
    path, sha = row.get("evidence_path"), row.get("evidence_sha256")
    if not path or not sha or sha256_file(path) != sha:
        return "EVIDENCE_SHA"
    payload = read_json(path, {}) or {}
    if any(payload.get(key) != row.get(key) for key in
           ("unit_id", "reference_path", "reference_sha256")) or payload.get("episode") != episode:
        return "EVIDENCE_BINDING"
    if row.get("shot_id") and payload.get("shot_id") != row["shot_id"]:
        return "UNIT_SHOT"
    for key in REVIEW_BINDINGS:
        # Older index rows carry provenance only in their SHA-bound receipt.
        path, sha = payload.get(key), payload.get(key + "_sha256")
        if (path or sha) and (not path or not sha or sha256_file(path) != sha):
            return key.upper() + "_SHA"
        if key in row and (row[key] != path or row.get(key + "_sha256") != sha):
            return key.upper() + "_BINDING"
    return None


def merge_sfe_index_units(existing: dict[str, Any], updates: list[dict[str, Any]],
                          episode: str) -> list[dict[str, Any]]:
    """Upsert only reviewed units; keep unrelated receipts, never their stale admission."""
    if existing and existing.get("episode") != episode:
        raise ValueError("SFE_INDEX_EPISODE_MISMATCH")
    prior = existing.get("units") or []
    by_unit = {row["unit_id"]: dict(row) for row in prior}
    if len(by_unit) != len(prior):
        raise ValueError("SFE_INDEX_DUPLICATE_UNIT")
    seen = set()
    for row in updates:
        uid = row.get("unit_id")
        if not uid or uid in seen or not row.get("shot_id"):
            raise ValueError("SFE_UPDATE_DUPLICATE_OR_MISSING_UNIT_SHOT")
        seen.add(uid)
        old = by_unit.get(uid) or {}
        old_payload = read_json(old["evidence_path"], {}) if old.get("evidence_path") else {}
        old_shot = old.get("shot_id") or (old_payload or {}).get("shot_id")
        if old_shot and old_shot != row["shot_id"]:
            raise ValueError("SFE_UPDATE_UNIT_SHOT_MISMATCH")
        failure = _index_binding_failure(row, episode)
        if failure:
            raise ValueError(f"SFE_UPDATE_CURRENT_{failure}_MISMATCH")
        by_unit[uid] = dict(row)
    for uid, row in by_unit.items():
        if uid in seen:
            continue
        failure = _index_binding_failure(row, episode)
        if failure and row.get("status") in ADMITTED_STATUSES:
            row["prior_admission_status"] = row["status"]
            row["status"] = "STALE_MEDIA_REVIEW_REQUIRED" if failure == "MEDIA_SHA" else "STALE_REVIEW_REQUIRED"
            row["blockers"] = list(row.get("blockers") or []) + [f"SFE_INDEX_{failure}_STALE"]
        # Backfill provenance from this row's own receipt, never the latest batch.
        payload = read_json(row.get("evidence_path") or "", {}) or {}
        if row.get("evidence_sha256") and sha256_file(row["evidence_path"]) == row["evidence_sha256"]:
            for key in ("shot_id", *REVIEW_BINDINGS, *(k + "_sha256" for k in REVIEW_BINDINGS)):
                if key not in row and key in payload:
                    row[key] = payload[key]
    return [by_unit[uid] for uid in sorted(by_unit)]


def write_merged_sfe_index(path: Path, update: dict[str, Any]) -> dict[str, Any]:
    """Lock read/upsert/atomic-write; a scoped review never becomes a whole-episode review."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.with_suffix(".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        existing = read_json(path) if path.exists() else {}
        if not isinstance(existing, dict):
            raise ValueError("SFE_EXISTING_INDEX_UNREADABLE")
        rows = merge_sfe_index_units(existing, update["units"], update["episode"])
        passing = sum(row.get("status") in ADMITTED_STATUSES for row in rows)
        record = {**update, "units": rows, "unit_count": len(rows), "pass_count": passing,
                  "provider_request_binding_summary": _q1_binding_summary(update["episode"], rows),
                  "updated_unit_ids": [row["unit_id"] for row in update["units"]],
                  "review_scope": "PER_UNIT_ORIGINAL_REVIEW_PROVENANCE",
                  "status": ("PASS" if rows and passing == len(rows)
                             else f"PARTIAL_{passing}_OF_{len(rows)}" if rows else "NO_ITEMS")}
        for key in ("review_file", "review_file_sha256"):
            if key in record:
                record["last_update_" + key] = record.pop(key)
        write_json(path, record)
        return record


def materialise(episode: str, submitted: dict[str, Any],
                submitted_path: Path) -> dict[str, Any]:
    p = QaPaths(episode)
    exp = Expectations(episode)
    review_sha = sha256_file(submitted_path)
    persisted = read_json(submitted_path)
    if not review_sha or not isinstance(persisted, dict) or any(
            persisted.get(key) != submitted.get(key) for key in
            ("episode", "kind", "items", "request_path", "request_sha256", "answers_path", "answers_sha256")):
        raise ValueError("SFE_REVIEW_FILE_CONTENT_MISMATCH")
    if submitted.get("episode") != episode or submitted.get("kind") != "start_frame":
        raise ValueError("SFE_REVIEW_EPISODE_OR_KIND_MISMATCH")
    for key in ("request", "answers"):
        source, sha = submitted.get(key + "_path"), submitted.get(key + "_sha256")
        if (source or sha) and (not source or not sha or sha256_file(source) != sha):
            raise ValueError(f"SFE_REVIEW_{key.upper()}_SHA_MISMATCH")
    contracts = read_json(p.start_frames, {}) or {}
    by_unit = {str(row.get("unit_id")): row for row in contracts.get("units") or []}

    rows: list[dict[str, Any]] = []
    orders, issuer = line_owner_orders()
    for item in submitted.get("items") or []:
        unit_id = item["item_id"]
        contract = by_unit.get(unit_id) or {}
        request_item = item.get("request_item") or {}
        expectations = request_item.get("expectations") or {}
        media = [row for row in request_item.get("media") or []
                 if row.get("role") == "START_FRAME_KEYFRAME"]
        reference_value = contract.get("reference_path") or (
            media[0].get("path") if media else None)
        reference_path = Path(str(reference_value)) if reference_value else None
        reference_sha = sha256_file(reference_path) if reference_path else None

        answers = item.get("answers") or {}
        observed = item.get("observed") or {}
        blockers: list[str] = []
        if reference_path is None or not reference_path.is_file():
            blockers.append(f"KEYFRAME_MISSING:{reference_value}")
        if media and media[0].get("sha256") and media[0]["sha256"] != reference_sha:
            blockers.append("KEYFRAME_CHANGED_SINCE_REVIEW")
        if item["verdict"] not in {"PASS", "PASS_WITH_P2"}:
            blockers.append(f"VLM_REVIEW_{item['verdict']}")

        observed_characters = sorted(set(str(value) for value in
                                         observed.get("observed_visible_characters") or []))
        observed_props = sorted(set(str(value) for value in
                                    observed.get("observed_visible_props") or []))
        observed_space: list[str] = list(dict.fromkeys(
            str(value) for value in observed.get("observed_space_anchors") or []))

        camera_match = _bool(answers.get("camera_start_framing_match"))
        space_match = _bool(answers.get("space_match"))
        empty_frame = _bool(answers.get("empty_establishing_frame"))
        for name, value in (("camera_start_framing_match", camera_match),
                            ("space_match", space_match),
                            ("empty_establishing_frame", empty_frame)):
            if value is None:
                blockers.append(f"REVIEWER_UNCERTAIN:{name}")

        # the engine's own supersets — checked here so a receipt is never written
        # that compile_grouped_seedance_manifest would raise on later.
        required_chars = list(expectations.get("required_visible_characters") or [])
        required_props = list(expectations.get("required_visible_props") or [])
        required_anchors = list(expectations.get("required_space_anchors") or [])
        missing_chars = sorted(set(required_chars) - set(observed_characters))
        missing_props = sorted(set(required_props) - set(observed_props))
        missing_anchors = sorted(set(required_anchors) - set(observed_space))
        if missing_chars:
            blockers.append("REQUIRED_CHARACTER_NOT_OBSERVED:" + ",".join(missing_chars))
        if missing_props:
            blockers.append("REQUIRED_PROP_NOT_OBSERVED:" + ",".join(missing_props))
        if missing_anchors:
            blockers.append("REQUIRED_SPACE_ANCHOR_NOT_OBSERVED:" + ",".join(missing_anchors))
        if required_chars and empty_frame is not False:
            blockers.append("EMPTY_FRAME_CLAIMED_BUT_CAST_REQUIRED")
        if str(answers.get("entry_state_only")) != "PASS":
            blockers.append("START_FRAME_NOT_ENTRY_STATE_ONLY")
        if camera_match is not True:
            blockers.append("CAMERA_START_FRAMING_NOT_VERIFIED")
        if space_match is not True:
            blockers.append("MAPPED_START_SPACE_NOT_VERIFIED")

        acceptance = (start_frame_acceptance(episode, unit_id, blockers, reference_sha, orders, issuer)
                      if blockers else None)
        standing_admission, standing_error = None, None
        if not acceptance:
            composition = engine_module("minor_composition_policy")
            q1 = read_json(p.q1_dir / unit_id / "admission_result.json", {}) or {}
            if q1.get("standing_policy_admission") is not None:
                try:
                    if (q1.get("status") != "ADMITTED_WITH_P2"
                            or q1.get("downstream_status") != "ADMITTED_FOR_VIDEO_SUBMIT"
                            or q1.get("asset_sha256") != reference_sha):
                        raise ValueError("Q1_NOT_ADMITTED_OR_SFE_HAS_OTHER_GAP")
                    standing_admission = composition.verify_admission(
                        q1["standing_policy_admission"], episode=episode,
                        unit_id=unit_id, asset_sha256=reference_sha)
                    if set(blockers) != composition.start_frame_blockers(standing_admission):
                        raise ValueError("SFE_HAS_UNCLASSIFIED_GAP")
                    composition.assert_submitted_matches(standing_admission, submitted, item, "start_frame")
                except (OSError, ValueError, KeyError, TypeError) as exc:
                    standing_admission, standing_error = None, str(exc)
                    if not blockers:
                        blockers.append("STANDING_POLICY_REVALIDATION_FAILED")
        status = "PASS" if not blockers else ("ACCEPTED_BY_LINE_OWNER_ORDER" if acceptance else "FAIL")
        # Items 1-2: which provider request this receipt belongs to.  The derived
        # start frame is materialised from the previous unit's real tail, so the
        # provider row this receipt describes is the VIDEO unit's, not a keyframe's;
        # task_id stays null with its reason until a receipt is bound.
        binding = provider_request_binding(episode, submitted, unit_id=unit_id,
                                           submitted_path=submitted_path)
        reference_media = request_item.get("reference_media") or {}
        if reference_media:
            binding["review_reference_media"] = {
                "status": reference_media.get("status"),
                "missing": reference_media.get("missing") or [],
                "source_shas": [{"index": row.get("index"), "role": row.get("role"),
                                 "source_sha256": row.get("source_sha256"),
                                 "version": row.get("version")}
                                for row in reference_media.get("references") or []],
            }
        if standing_admission:
            status = composition.ADMITTED
        payload = {
            "schema": EVIDENCE_SCHEMA,
            "episode": episode,
            "unit_id": unit_id,
            "shot_id": request_item.get("shot_id"),
            "status": status,
            "reference_path": str(reference_value) if reference_value else None,
            "reference_sha256": reference_sha,
            "observed_visible_characters": observed_characters,
            "observed_visible_props": observed_props,
            "observed_space_anchors": observed_space,
            "camera_start_framing_match": camera_match,
            "space_match": space_match,
            "empty_establishing_frame": empty_frame,
            "required_visible_characters": sorted(set(required_chars)),
            "required_visible_props": sorted(set(required_props)),
            "required_space_anchors": list(dict.fromkeys(required_anchors)),
            "entry_state": expectations.get("entry_state"),
            "start_frame_must_show_only_entry_state":
                expectations.get("start_frame_must_show_only_entry_state"),
            "review_method": REVIEW_METHOD,
            "reviewer": REVIEWER_ID,
            "reviewer_type": "AI_VISUAL",
            "review_file": str(submitted_path),
            "review_file_sha256": review_sha,
            "review_request_file": submitted.get("request_path"),
            "review_request_file_sha256": submitted.get("request_sha256"),
            "review_answers_file": submitted.get("answers_path"),
            "review_answers_file_sha256": submitted.get("answers_sha256"),
            "reviewed_at": submitted.get("reviewed_at"),
            "observation": item.get("observation"),
            "defects": item.get("defects") or [],
            "blockers": blockers,
            "original_review_verdict": item["verdict"],
            **({"line_owner_acceptance": acceptance} if acceptance else {}),
            "provider_request_binding": binding,
            **({"standing_policy_admission": standing_admission} if standing_admission else {}),
            **({"standing_policy_refusal": standing_error} if standing_error else {}),
            "recorded_at": now(),
            "recorded_by": TOOL_ID,
            "consumed_by": "tools/grouped_anchor_semantic_contract.py"
                           " via compile_grouped_seedance_manifest.py:849-859",
        }
        target = evidence_path(episode, unit_id)
        write_json(target, payload)
        p.start_frame_evidence_mirror.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(target, p.start_frame_evidence_mirror / target.name)
        rows.append({
            "unit_id": unit_id,
            "shot_id": request_item.get("shot_id"),
            "status": status,
            "evidence_ref": f"{START_FRAME_EVIDENCE_RELDIR}/{target.name}",
            "evidence_path": str(target),
            "evidence_sha256": sha256_file(target),
            "reference_path": payload["reference_path"],
            "reference_sha256": reference_sha,
            **{key: payload.get(key) for key in
               (*REVIEW_BINDINGS, *(k + "_sha256" for k in REVIEW_BINDINGS))},
            "blockers": blockers,
            "provider_request_binding": binding,
        })

    passing = [row for row in rows if row["status"] in
               ("PASS", "ACCEPTED_BY_LINE_OWNER_ORDER", "ADMITTED_BY_STANDING_POLICY")]
    record = {
        "schema": "nalu.start_frame_evidence_index.v1",
        "episode": episode,
        "recorded_at": now(),
        "recorded_by": TOOL_ID,
        "reviewer": REVIEWER_ID,
        "review_method": REVIEW_METHOD,
        "review_file": str(submitted_path),
        "review_file_sha256": review_sha,
        "evidence_dir": str(ENGINE / START_FRAME_EVIDENCE_RELDIR),
        "evidence_ref_convention": f"{START_FRAME_EVIDENCE_RELDIR}/<UNIT_ID>_start_frame_evidence.json"
                                   "  (relative to the engine root, which is how "
                                   "grouped_anchor_semantic_contract._resolve reads it)",
        "status": ("PASS" if rows and len(passing) == len(rows)
                   else f"PARTIAL_{len(passing)}_OF_{len(rows)}" if rows else "NO_ITEMS"),
        "unit_count": len(rows),
        "pass_count": len(passing),
        "units": rows,
        # One roll-up, computed after every unit: ENFORCED / UNENFORCED for the
        # policy, and how many receipts actually know their provider task id.
        "provider_request_binding_summary": _q1_binding_summary(episode, rows),
        "next": "re-run build_nalu_preproduction.py (S6 rebuild): build_start_frame_contracts "
                "picks the receipt up from expected_evidence_ref and 4.4 "
                "compile_grouped_seedance_manifest re-verifies every field.",
    }
    out = p.preprod_reports / f"{episode}_START_FRAME_EVIDENCE_INDEX.json"
    record = write_merged_sfe_index(out, record)
    record["_written_to"] = str(out)
    return record


def verify(episode: str) -> dict[str, Any]:
    """Re-run the ENGINE's own validator against the current contracts + receipts."""
    p = QaPaths(episode)
    contracts = read_json(p.start_frames, {}) or {}
    editorial = read_json(p.editorial, {}) or {}
    shots = {str(row.get("shot_id")): row for row in editorial.get("shots") or []}
    try:
        validator = engine_module("grouped_anchor_semantic_contract")
    except Exception as exc:  # noqa: BLE001
        return {"status": "VALIDATOR_UNAVAILABLE", "error": str(exc)}
    rows = []
    for contract in contracts.get("units") or []:
        unit_id = str(contract.get("unit_id"))
        shot_id = str((contract.get("derived_from") or {}).get("shot_id") or "")
        spec = (shots.get(shot_id) or {}).get("prompt_spec") or {}
        reference_value = contract.get("reference_path")
        first_reference = {"path": reference_value,
                           "sha256": sha256_file(reference_value) if reference_value else None}
        try:
            validator.validate_start_anchor_semantics(
                contract, unit_id=unit_id, first_reference=first_reference,
                first_prompt_spec=spec, camera_plan={"start_framing": None},
                required_space_anchors=contract.get("required_space_anchors") or [],
                root=ENGINE)
            rows.append({"unit_id": unit_id, "status": "PASS"})
        except Exception as exc:  # noqa: BLE001 — the validator raises with the reason
            rows.append({"unit_id": unit_id, "status": "FAIL", "reason": str(exc)})
    passing = sum(1 for row in rows if row["status"] == "PASS")
    return {
        "schema": "nalu.start_frame_evidence_verify.v1",
        "episode": episode,
        "validator": "grouped_anchor_semantic_contract.validate_start_anchor_semantics",
        "status": "PASS" if rows and passing == len(rows) else "FAIL",
        "unit_count": len(rows), "pass_count": passing, "units": rows,
    }


def route_status(episode: str) -> dict[str, Any]:
    p = QaPaths(episode)
    contracts = read_json(p.start_frames, {}) or {}
    units = contracts.get("units") or []
    present = [row for row in units
               if evidence_path(episode, str(row.get("unit_id"))).is_file()]
    return {
        "writer": f"{__file__} write --episode {episode} --review <submitted review>",
        "evidence_schema": EVIDENCE_SCHEMA,
        "evidence_dir": str(ENGINE / START_FRAME_EVIDENCE_RELDIR),
        "evidence_ref_convention": f"{START_FRAME_EVIDENCE_RELDIR}/<UNIT_ID>_start_frame_evidence.json",
        "review_method": REVIEW_METHOD,
        "unit_count": len(units),
        "receipts_present": len(present),
        "contracts_pass": sum(1 for row in units if row.get("status") == "PASS"),
        "pending_inputs": sorted({str(value).split(":")[0]
                                  for row in units
                                  for value in row.get("pending_inputs") or []}),
    }


def materialise_prop_states(episode: str, review_path: Path) -> dict[str, Any]:
    """Append a separately sourced per-prop review, leaving SFE/policy immutable."""
    props = engine_module("prop_state_contract")
    observations = read_json(review_path, {}) or {}
    unit_id = str(observations.get("unit_id") or "")
    p = QaPaths(episode)
    contracts = read_json(p.start_frames, {}) or {}
    contract = next((row for row in contracts.get("units") or []
                     if row.get("unit_id") == unit_id), None)
    if contract is None:
        raise ValueError(f"PROP_OBSERVATION_UNIT_NOT_IN_START_FRAMES:{unit_id}")
    shot_id = str((contract.get("derived_from") or {}).get("shot_id") or "")
    editorial = read_json(p.editorial, {}) or {}
    shot = next((row for row in editorial.get("shots") or [] if row.get("shot_id") == shot_id), None)
    if shot is None:
        raise ValueError(f"PROP_OBSERVATION_SHOT_NOT_IN_EDITORIAL:{shot_id}")
    reference = {"path": contract.get("reference_path"),
                 "sha256": sha256_file(contract["reference_path"])}
    rows = props.validate_prop_observations(
        observations, root=ENGINE, episode=episode, unit_id=unit_id, shot_id=shot_id,
        spec=shot.get("prompt_spec") or {}, reference=reference,
        sfe_ref=str(evidence_path(episode, unit_id)))
    if observations.get("reviewer") != REVIEWER_ID or observations.get("review_method") != REVIEW_METHOD:
        raise ValueError("PROP_OBSERVATION_REVIEWER_ENV_MISMATCH")
    out = props.prop_evidence_path(ENGINE, unit_id)
    record = {"schema": props.PROP_EVIDENCE_SCHEMA,
              "status": "PASS" if all(row["verdict"] == "PASS" for row in rows) else "FAIL",
              "episode": episode, "unit_id": unit_id,
              "observations_file": str(review_path.resolve()),
              "observations_file_sha256": sha256_file(review_path),
              "observations": observations, "recorded_by": TOOL_ID, "recorded_at": now()}
    write_json(out, record)
    return {"status": record["status"], "unit_id": unit_id, "prop_count": len(rows), "out": str(out)}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    wr = sub.add_parser("write")
    wr.add_argument("--episode", required=True)
    wr.add_argument("--review", required=True, type=Path)
    ps = sub.add_parser("write-prop-states")
    ps.add_argument("--episode", required=True)
    ps.add_argument("--review", required=True, type=Path)
    vf = sub.add_parser("verify")
    vf.add_argument("--episode", required=True)
    st = sub.add_parser("status")
    st.add_argument("--episode", required=True)
    args = parser.parse_args()

    if args.command == "write-prop-states":
        record = materialise_prop_states(args.episode, args.review)
        print(json.dumps(record, ensure_ascii=False))
        return 0 if record["status"] == "PASS" else 2
    if args.command == "status":
        print(json.dumps(route_status(args.episode), ensure_ascii=False, indent=2))
        return 0
    if args.command == "verify":
        record = verify(args.episode)
        print(json.dumps(record, ensure_ascii=False, indent=2)[:4000])
        return 0 if record.get("status") == "PASS" else 2

    submitted = read_json(args.review)
    if not isinstance(submitted, dict) or submitted.get("kind") != "start_frame":
        raise SystemExit(f"not a start_frame review: {args.review}")
    if submitted.get("validation", {}).get("status") != "PASS":
        raise SystemExit(f"review did not validate: {args.review}")
    record = materialise(args.episode, submitted, args.review)
    print(json.dumps({"status": record["status"], "units": record["unit_count"],
                      "pass": record["pass_count"], "out": record["_written_to"]},
                     ensure_ascii=False))
    return 0 if record["status"] == "PASS" else 2


if __name__ == "__main__":
    raise SystemExit(main())
