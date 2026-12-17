#!/usr/bin/env python3
"""Submit a batch of image tasks concurrently with gate evidence (HopsAPI gpt-image-2, or Giggle).

Image provider (owner 2026-10-30): tools/hopsapi_image_client.py resolves ``image_provider`` (env
NALU_IMAGE_PROVIDER > qingshan.json generation.image_provider > hopsapi when HOPSAPI_API_KEY is
set).  Every gate, the reviewed-request digest and the fingerprint store are provider-independent;
only the transport after them changes, and a bound task is recovered whichever provider is active."""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import re
import sys
import time
import tempfile
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

try:
    from tools.image_model_policy import ACTIVE_IMAGE_MODEL, ACTIVE_IMAGE_RESOLUTION
except ModuleNotFoundError:
    from image_model_policy import ACTIVE_IMAGE_MODEL, ACTIVE_IMAGE_RESOLUTION

try:
    from giggle_api_client import (_image_list, _request, durable_generation_context,
                                   reference_encoding_notes, REFERENCE_COMPRESS_THRESHOLD_BYTES)
    from giggle_credit_statements import fetch_pay_statements, reconcile_rows
    from shot_space_camera_constraint_gate import evaluate_task as evaluate_spatial_task
    from global_space_layout_gate import evaluate_batch as evaluate_global_space_map
    from shot_media_admission_gate import precheck_submission_inputs
    from image_model_adapter import require_paid_image_model_contract
    from retry_cap_gate import validate_submission_attempt
    from role_semantic_prompt_gate import validate_role_semantics, validate_role_semantics_structure
    from provider_scope_projection import is_single_subject_mode
    from giggle_api_client import encode_reference_images
    from provider_request_digest import (
        require_no_silent_resubmission, require_reviewed_request,
        sent_image_sha256, task_request_digest,
    )
    import hopsapi_image_client as image_client
    from keyframe_entry_state_gate import (
        evaluate_task as evaluate_keyframe_entry_task,
        keyframe_entry_contract_required,
    )
except ModuleNotFoundError:  # Imported as tools.submit_giggle_image_manifest.
    from tools.giggle_api_client import (_image_list, _request, durable_generation_context,
                                        reference_encoding_notes, REFERENCE_COMPRESS_THRESHOLD_BYTES)
    from tools.giggle_credit_statements import fetch_pay_statements, reconcile_rows
    from tools.shot_space_camera_constraint_gate import evaluate_task as evaluate_spatial_task
    from tools.global_space_layout_gate import evaluate_batch as evaluate_global_space_map
    from tools.shot_media_admission_gate import precheck_submission_inputs
    from tools.image_model_adapter import require_paid_image_model_contract
    from tools.retry_cap_gate import validate_submission_attempt
    from tools.role_semantic_prompt_gate import validate_role_semantics, validate_role_semantics_structure
    from tools.keyframe_entry_state_gate import (
        evaluate_task as evaluate_keyframe_entry_task,
        keyframe_entry_contract_required,
    )
    from tools.provider_scope_projection import is_single_subject_mode
    from tools.giggle_api_client import encode_reference_images
    from tools.provider_request_digest import (
        require_no_silent_resubmission, require_reviewed_request,
        sent_image_sha256, task_request_digest,
    )
    from tools import hopsapi_image_client as image_client
try:
    from provider_reference_exclusions import transmitted_bindings
except ModuleNotFoundError:
    from tools.provider_reference_exclusions import transmitted_bindings


ROOT = Path(__file__).resolve().parents[1]


def portable_path(path: Path) -> str:
    try:
        return str(path.relative_to(ROOT))
    except ValueError:
        return str(path)


class DuplicateSubmissionBlocked(RuntimeError):
    """Raised when a prior charged or unresolved intent cannot be resubmitted safely."""


def atomic_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                     prefix=path.name + ".", suffix=".part", delete=False) as handle:
        temporary = Path(handle.name)
        json.dump(payload, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
    try:
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def submission_fingerprint(task: dict[str, Any]) -> str:
    contract = {
        "task_key": task.get("task_key"),
        "prompt_sha256": task.get("prompt_sha256"),
        "references": [row.get("sha256") for row in transmitted_bindings(task.get("reference_bindings"))],
        "model": task.get("model", ACTIVE_IMAGE_MODEL),
        "aspect_ratio": task.get("aspect_ratio", "9:16"),
        "resolution": task.get("resolution", "1K"),
    }
    return hashlib.sha256(json.dumps(contract, sort_keys=True).encode("utf-8")).hexdigest()


def transaction_path(transaction_dir: Path, task: dict[str, Any]) -> Path:
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", str(task.get("task_key") or "")):
        raise ValueError("task_key must be a portable identifier, not a path")
    fingerprint = submission_fingerprint(task)
    return transaction_dir / f"{task['task_key']}__{fingerprint[:16]}.json"


WRITTEN_OFF_STATE = "CHARGED_WRITTEN_OFF_BY_ORDER"
WRITTEN_OFF_ARCHIVE_SUFFIX = ".charged_written_off.1"


def written_off_retry_open(path: Path, row: dict[str, Any]) -> bool:
    """True when a written-off image attempt may be followed by its ONE new attempt.

    Line owner ruling A (2026-11-11): a lost response whose task id can never be recovered is written
    off (K073, tools/write_off_charged_losses.py) and the task is submitted once more as a new attempt
    inside the episode cap.  The video submitter got this path on 2026-11-14; the image submitter did
    not (field E14 2026-11-15, one S5 keyframe after an HTTP 502): the task keeps its fingerprint, so
    the written-off row refused it for good.

    Same rule as submit_giggle_video_manifest_v2.written_off_retry_open: the written-off row is kept
    verbatim beside the transaction (not ``*.json``, so no store scan reads it as a live row), and
    that archive is what limits this to one retry -- it names the attempt that was written off, and a
    row written off AGAIN (another attempt id / write-off time) is refused.  A run that stops before
    its intent record uses nothing up.  No write-off time or an unreadable archive fails closed.
    """
    stamp = str(row.get("written_off_at") or "")
    if row.get("state") != WRITTEN_OFF_STATE or not stamp:
        return False
    identity = [row.get("attempt_id"), stamp]
    archive = path.with_name(path.name + WRITTEN_OFF_ARCHIVE_SUFFIX)
    if archive.is_file():
        try:
            kept = json.loads(archive.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return False
        return isinstance(kept, dict) and [kept.get("attempt_id"), str(kept.get("written_off_at") or "")] == identity
    temporary = archive.with_name(archive.name + ".part")
    temporary.write_text(json.dumps(row, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(archive)
    return True


def lost_response_retry_open(path: Path, row: dict[str, Any]) -> bool:
    """tools/hopsapi_usage.auto_retry_open: ONE new attempt per auto-reconciled lost HopsAPI create."""
    try:
        import hopsapi_usage  # noqa: PLC0415
    except ImportError:  # imported as tools.<module>
        from tools import hopsapi_usage  # noqa: PLC0415
    return hopsapi_usage.auto_retry_open(path, row)


def prior_submission_result(task: dict[str, Any], transaction_dir: Path) -> dict[str, Any] | None:
    path = transaction_path(transaction_dir, task)
    current_fingerprint = submission_fingerprint(task)
    task_key = task["task_key"]

    # Plan §5.4: supersede old transactions when contract changes.
    # Scan all transactions with this task_key; mark those with a different fingerprint as superseded.
    if transaction_dir.is_dir():
        for old_tx_path in transaction_dir.glob(f"{task_key}__*.json"):
            if old_tx_path == path:
                continue
            try:
                old_tx = json.loads(old_tx_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            old_fp = old_tx.get("submission_fingerprint")
            if old_fp and old_fp != current_fingerprint and not old_tx.get("superseded_by"):
                old_tx["superseded_by"] = current_fingerprint
                old_tx["superseded_at"] = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
                atomic_json(old_tx_path, old_tx)

    if not path.is_file():
        return None
    transaction = json.loads(path.read_text(encoding="utf-8"))
    if transaction.get("submission_fingerprint") != current_fingerprint:
        raise DuplicateSubmissionBlocked(
            f"{task_key} has a transaction with a different submission fingerprint"
        )
    if image_client.retire_terminal_failed(path, transaction) is not None:
        # a HopsAPI task that settled failed/cancelled (status 3/4, not charged, no image): the
        # record is kept beside it for the ledger and this fingerprint may POST a new attempt
        return None
    state = transaction.get("state")
    if state == "SUBMITTED_TASK_ID_BOUND" and transaction.get("task_id"):
        if transaction.get("receipt") and transaction.get("provider_response"):
            receipt = resolve(transaction["receipt"])
            if not receipt.is_file():
                atomic_json(receipt, transaction["provider_response"])
        return {
            "task_key": task_key,
            "beat_id": task.get("beat_id"),
            "task_id": transaction["task_id"],
            "status": "submitted",
            "receipt": transaction.get("receipt"),
            "transaction": portable_path(path),
            "recovered_from_transaction": True,
            **({"provider": transaction["provider"]} if transaction.get("provider") else {}),
        }
    # VERIFIED_ZERO_NO_REMOTE_TASK: a lost HopsAPI response the billing usage API proved created no
    # billed task (tools/hopsapi_usage.py reconcile); a new attempt may POST.
    if state == WRITTEN_OFF_STATE:
        # Written off by order: one new attempt, then never again (written_off_retry_open).
        if written_off_retry_open(path, transaction):
            return None
        raise DuplicateSubmissionBlocked(
            f"{task_key} duplicate submit blocked by transaction state {state} "
            "(the one new attempt after a write-off is already used)"
        )
    if state in {"VERIFIED_ZERO_NO_REMOTE_TASK", "WRITTEN_OFF_UNATTRIBUTABLE_RETRYABLE"}:
        # Settled by the lost-response reconciliation (ruling A): ONE new attempt per lost transaction; a resubmit
        # that lost its response again is written off (counted) but never resubmitted by itself.
        if lost_response_retry_open(path, transaction):
            return None
        raise DuplicateSubmissionBlocked(
            f"{task_key} duplicate submit blocked by transaction state {state} "
            "(the one automatic new attempt after a lost response is already used)"
        )
    if state != "NOT_CHARGED_RETRYABLE":
        raise DuplicateSubmissionBlocked(
            f"{task_key} duplicate submit blocked by transaction state {state}"
        )
    return None


def resolve(path: str | Path) -> Path:
    value = Path(path)
    return value if value.is_absolute() else ROOT / value


def validate_gate(path: str) -> dict[str, Any]:
    report_path = resolve(path)
    if not report_path.is_file():
        raise ValueError(f"Missing gate report: {path}")
    report = json.loads(report_path.read_text(encoding="utf-8"))
    if report.get("status") != "PASS":
        raise ValueError(f"Gate is not PASS: {path}")
    return {
        "path": path,
        "status": "PASS",
        "schema": report.get("schema"),
        "gate_id": report.get("gate_id"),
        "reviewed_manifest_sha256": report.get("reviewed_manifest_sha256"),
    }


def validate_submission_authority(
    manifest: dict[str, Any],
    tasks: list[dict[str, Any]],
    gates: list[dict[str, Any]],
    manifest_path: Path,
) -> None:
    """Fail closed before paid POST when a precheck-only manifest is misused."""
    if manifest.get("provider_post_allowed") is not True:
        raise ValueError("manifest provider_post_allowed must be true for paid submission")
    maximum = manifest.get("maximum_new_submissions")
    if not isinstance(maximum, int) or maximum < len(tasks):
        raise ValueError("manifest maximum_new_submissions is below the selected task count")
    if not manifest.get("authorization_ref"):
        raise ValueError("manifest authorization_ref is required for paid submission")
    for task in tasks:
        if task.get("status") != "READY_TO_SUBMIT":
            raise ValueError(f"{task.get('task_key')} is not READY_TO_SUBMIT")
        if task.get("provider_post_allowed") is not True:
            raise ValueError(f"{task.get('task_key')} provider_post_allowed must be true")
        if task.get("maximum_new_submissions") != 1:
            raise ValueError(f"{task.get('task_key')} maximum_new_submissions must equal 1")
    manifest_sha = hashlib.sha256(manifest_path.read_bytes()).hexdigest()
    budget_gates = [gate for gate in gates if gate.get("gate_id") == "GIGGLE-REROLL-COST-GUARD"]
    if len(budget_gates) != 1:
        raise ValueError("paid submission requires exactly one registered GIGGLE-REROLL-COST-GUARD report")
    if budget_gates[0].get("reviewed_manifest_sha256") != manifest_sha:
        raise ValueError("GIGGLE-REROLL-COST-GUARD does not bind the exact submission manifest SHA")


def validate_anchor_count_gate_requirement(
    manifest: dict[str, Any], gates: list[dict[str, Any]]
) -> None:
    tasks = manifest.get("tasks") or []
    if not any(task.get("video_unit_id") for task in tasks):
        return
    accepted_anchor_schemas = {
        "qingshan.video_unit_anchor_count_gate.v2_previous_final_frame_chain",
    }
    if not any(gate.get("schema") in accepted_anchor_schemas for gate in gates):
        raise ValueError(
            "Video-unit image batches require a passing previous-final-frame-chain anchor report; "
            "independently generated same-scene opening keyframes are forbidden."
        )

    consumer = manifest.get("consumer_contract") or {}
    planned = consumer.get("planned_anchor_count")
    if not isinstance(planned, int) or planned <= len(tasks):
        return
    dependent = manifest.get("dependent_anchor_specs") or []
    if len(dependent) != planned - len(tasks):
        raise ValueError(
            "Partial anchor batches must declare every dependent anchor before initial submit"
        )
    initial_keys = {task.get("task_key") for task in tasks}
    dependent_keys = {row.get("task_key") for row in dependent}
    if None in dependent_keys or len(dependent_keys) != len(dependent):
        raise ValueError("Dependent anchor task keys must be present and unique")
    if any(row.get("depends_on_task_key") not in initial_keys for row in dependent):
        raise ValueError("Every dependent anchor must name an initial task dependency")
    if set(manifest.get("blocked_tasks") or []) != dependent_keys:
        raise ValueError("blocked_tasks must exactly match declared dependent anchors")


def validate_mask_transport(task: dict[str, Any]) -> None:
    """Fail closed when a manifest claims mask semantics the endpoint cannot enforce.

    The current Giggle image-to-image request carries every input through
    ``reference_images``. A binding named ``edit_mask`` is therefore only a
    visual reference; its SHA does not make it a provider-native edit mask.
    """
    mask_bindings = [
        row for row in task.get("reference_bindings") or []
        if row.get("role") == "edit_mask"
    ]
    if not mask_bindings:
        return
    transport = task.get("mask_transport") or {}
    if transport.get("mode") != "provider_native":
        raise ValueError(
            f"{task.get('task_key', 'UNKNOWN')} edit_mask is reference-only; "
            "exact mask submission requires provider-native mask transport"
        )
    raise ValueError(
        f"{task.get('task_key', 'UNKNOWN')} provider-native mask transport is not implemented "
        "for /api/v1/generation/image-to-image"
    )


def validate_positive_single_subject_provider_scope(
    task: dict[str, Any], prompt_text: str
) -> list[str]:
    """Keep the full role graph machine-side without leaking absent roles.

    A provider-facing keyframe prompt may intentionally name just one visible
    subject.  The ordinary role gate requires every conversational role in the
    prose, which can make image/video models render a negated off-screen role.
    This narrow mode preserves all structural checks, then proves that the
    provider projection and prompt expose exactly the one visible identity.
    """
    failures = validate_role_semantics_structure(task)
    projection = task.get("provider_scope_projection") or {}
    contract = task.get("prompt_contract") or {}
    visible_ids = list(projection.get("visible_character_ids") or [])
    visible_names = list(contract.get("visible_character_names") or [])
    if len(visible_ids) != 1 or len(visible_names) != 1:
        failures.append("POSITIVE_SINGLE_SUBJECT_EXACTLY_ONE_VISIBLE_IDENTITY_REQUIRED")
        return failures
    if projection.get("exclusive_visible_living_entity_set") is not True:
        failures.append("POSITIVE_SINGLE_SUBJECT_EXCLUSIVE_SET_MISSING")
    if int(projection.get("visible_living_entity_instance_total") or 0) != 1:
        failures.append("POSITIVE_SINGLE_SUBJECT_VISIBLE_TOTAL_NOT_ONE")
    if int(projection.get("background_population_count") or 0) != 0:
        failures.append("POSITIVE_SINGLE_SUBJECT_BACKGROUND_POPULATION_NOT_ZERO")
    if visible_names[0] not in prompt_text:
        failures.append(f"POSITIVE_SINGLE_SUBJECT_VISIBLE_NAME_MISSING:{visible_names[0]}")

    visible_name_set = set(visible_names)
    for row in (task.get("role_semantic_disambiguation") or {},):
        for field, id_field in (
            ("primary_actor", "primary_actor_id"),
            ("dialogue_speaker", "dialogue_speaker_id"),
            ("dialogue_listener", "dialogue_listener_id"),
            ("action_patient", "action_patient_id"),
            ("first_person_pronoun", "first_person_pronoun_id"),
            ("second_person_pronoun", "second_person_pronoun_id"),
            ("action_pronoun_referent", "action_pronoun_referent_id"),
            ("action_counterparty_referent", "action_counterparty_referent_id"),
            ("dialogue_third_person_referent", "dialogue_third_person_referent_id"),
            ("body_part_owner", "body_part_owner_id"),
        ):
            value = str(row.get(field) or "").strip()
            entity_id = str(row.get(id_field) or "").strip()
            same_visible_alias = any(
                value and (value in visible_name or visible_name in value)
                for visible_name in visible_name_set
            )
            if entity_id in visible_ids or same_visible_alias:
                continue
            if value and value not in visible_name_set and value in prompt_text:
                failures.append(f"POSITIVE_SINGLE_SUBJECT_HIDDEN_ROLE_LEAK:{field}:{value}")
    return failures


def validate_reference_count(task: dict[str, Any]) -> None:
    references = task.get("reference_images")
    if not isinstance(references, list) or not 1 <= len(references) <= 10:
        raise ValueError(
            f"{task.get('task_key', 'UNKNOWN')} image reference count must be 1..10; "
            "recompile reference bindings and prompt indices, never silently truncate"
        )


def validate_task(task: dict[str, Any]) -> None:
    validate_reference_count(task)
    retry_failures = validate_submission_attempt(task)
    if retry_failures:
        raise ValueError(
            f"{task.get('task_key')} BLOCK_RETRY_CAP_GATE: {','.join(retry_failures)}"
        )
    episode_match = re.match(r"E(\d+)", str(task.get("episode") or "").upper())
    for field in ("task_key", "prompt_file", "reference_images"):
        if not task.get(field):
            raise ValueError(f"{task.get('task_key', 'UNKNOWN')} missing {field}")
    if task.get("tool_type") != "image_generation":
        raise ValueError(f"{task['task_key']} is not an image_generation task")
    if keyframe_entry_contract_required(task):
        entry_report = evaluate_keyframe_entry_task(task)
        if entry_report["status"] != "PASS":
            raise ValueError(";".join(entry_report["failures"]))
    validate_mask_transport(task)
    prompt_path = resolve(task["prompt_file"])
    if not prompt_path.is_file():
        raise ValueError(f"Missing prompt: {task['prompt_file']}")
    actual_prompt_sha = hashlib.sha256(prompt_path.read_bytes()).hexdigest()
    if actual_prompt_sha != task.get("prompt_sha256"):
        raise ValueError(f"{task['task_key']} prompt SHA mismatch")
    contract = task.get("prompt_contract") or {}
    if contract.get("schema") != "qingshan.image_prompt_contract.v2" or contract.get("status") != "PASS":
        raise ValueError(f"{task['task_key']} prompt contract is not PASS v2")
    if contract.get("shot_id") != task.get("shot_id") or contract.get("source_script_sha256") != task.get("source_script_sha256"):
        raise ValueError(f"{task['task_key']} prompt contract source binding mismatch")
    if contract.get("source_action_sha256") != hashlib.sha256(str(contract.get("source_action", "")).encode("utf-8")).hexdigest():
        raise ValueError(f"{task['task_key']} source action SHA mismatch")
    prompt_text = prompt_path.read_text(encoding="utf-8")
    scope_mode = str(task.get("provider_prompt_scope_mode") or contract.get("provider_prompt_scope_mode") or "")
    if not scope_mode:
        # The projection, the image gate and the video submitter each spelled
        # this flag differently.  Accept any of the known spellings, from the
        # task or from the projection the task carries.
        scope_mode = str(
            task.get("provider_scope_prompt_mode")
            or (task.get("provider_scope_projection") or {}).get("provider_scope_prompt_mode")
            or ""
        )
    role_failures = (
        validate_positive_single_subject_provider_scope(task, prompt_text)
        if is_single_subject_mode(scope_mode)
        else validate_role_semantics(task, prompt_text)
    )
    if role_failures:
        raise ValueError(
            f"{task['task_key']} character-role ambiguity gate failed: "
            + ",".join(role_failures)
        )
    if episode_match and int(episode_match.group(1)) >= 40:
        require_paid_image_model_contract(
            task, str(task.get("episode")), prompt_text=prompt_text
        )
    if contract.get("source_action") not in prompt_text:
        raise ValueError(f"{task['task_key']} prompt omits exact source action")
    spatial = evaluate_spatial_task(task, prompt_text)
    if spatial["status"] != "PASS":
        codes = ", ".join(row["code"] for row in spatial["failures"])
        raise ValueError(f"{task['task_key']} spatial/camera gate failed: {codes}")
    bindings = task.get("reference_bindings") or []
    if bindings != contract.get("reference_bindings"):
        raise ValueError(f"{task['task_key']} reference bindings differ from prompt contract")
    character_ids = [row.get("entity_id") for row in bindings if row.get("role") == "character"]
    visible_characters = list(contract.get("visible_characters") or [])
    exempt_background_ids = list(task.get("identity_authority_exempt_character_ids") or [])
    # A visible background/functional character may be intentionally omitted
    # from the flat identity transport cap.  It must still be present in the
    # authored visible-character contract, and the omission must be explicit.
    if set(character_ids) | set(exempt_background_ids) != set(visible_characters):
        raise ValueError(f"{task['task_key']} visible-character/reference mismatch")
    if len(set(exempt_background_ids)) != len(exempt_background_ids) or any(
        value not in visible_characters or value in character_ids
        for value in exempt_background_ids
    ):
        raise ValueError(f"{task['task_key']} invalid identity-authority exemption")
    if any(row.get("qa_status") != "PASS" for row in bindings if row.get("role") == "character"):
        raise ValueError(f"{task['task_key']} has an unverified character identity asset")
    if len([row for row in bindings if row.get("role") in {"scene", "destination_scene"}]) != 1:
        raise ValueError(f"{task['task_key']} must have exactly one scene reference")
    for binding in bindings:
        path = resolve(binding["path"])
        if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != binding.get("sha256"):
            raise ValueError(f"{task['task_key']} reference binding SHA mismatch: {binding.get('path')}")
    # Provider reference exclusion: a binding marked transmitted=false stays as spatial authority but is
    # never sent; it must carry its declared reason, and the transported array must be exactly the
    # transmitted bindings' files (legacy bindings carry no flag: unchanged).
    transmitted = transmitted_bindings(bindings)
    excluded = [row for row in bindings if row not in transmitted]
    if any(not str(row.get("transport_excluded_reason") or "").strip() for row in excluded):
        raise ValueError(f"{task['task_key']} reference excluded from transport without a declared reason")
    if any(str(row.get("role") or "").lower() in {"character", "character_reference", "identity"}
           for row in excluded):
        raise ValueError(f"{task['task_key']} a character identity plate cannot be excluded from transport")
    transport_rows = task.get("reference_image_sequence") or transmitted
    if excluded and any(row.get("transmitted") is False for row in transport_rows):
        raise ValueError(f"{task['task_key']} reference_image_sequence carries an excluded reference")
    bound_transport_paths = list(dict.fromkeys(row["path"] for row in transport_rows))
    if task.get("reference_images") != bound_transport_paths:
        raise ValueError(f"{task['task_key']} reference image order differs from bound contract")
    if excluded and set(bound_transport_paths) != {row["path"] for row in transmitted}:
        raise ValueError(f"{task['task_key']} transported references differ from the transmitted bindings")
    input_precheck = precheck_submission_inputs(task)
    if input_precheck["status"] != "PASS":
        missing = input_precheck["missing_characters"] + input_precheck["missing_props"]
        raise ValueError(
            f"{task['task_key']} submission input precheck failed: "
            + ", ".join(missing or input_precheck["failures"])
        )


def _submit_one_locked(task: dict[str, Any], receipt_dir: Path, transaction_dir: Path,
                       provider: str | None = None) -> dict[str, Any]:
    recovered = prior_submission_result(task, transaction_dir)
    if recovered:
        return recovered
    provider = provider or image_client.image_provider()
    try:
        from tools.episode_prompt_batch_gate import require_generation_batch
    except ModuleNotFoundError:
        from episode_prompt_batch_gate import require_generation_batch
    require_generation_batch(task, ROOT, artifact_kind='keyframe_prompt')
    # Re-run immediately before transaction creation/provider POST.  A batch
    # may sit between manifest validation and dispatch, so this is deliberately
    # not treated as a one-time compile check.
    input_precheck = precheck_submission_inputs(task)
    if input_precheck["status"] != "PASS":
        missing = input_precheck["missing_characters"] + input_precheck["missing_props"]
        raise ValueError(
            f"{task['task_key']} submission input precheck failed before POST: "
            + ", ".join(missing or input_precheck["failures"])
        )
    prompt = resolve(task["prompt_file"]).read_text(encoding="utf-8")
    if hashlib.sha256(prompt.encode("utf-8")).hexdigest() != task.get("prompt_sha256"):
        raise ValueError(f"{task['task_key']} prompt SHA changed at paid boundary")
    episode_match = re.match(r"E(\d+)", str(task.get("episode") or "").upper())
    if episode_match and int(episode_match.group(1)) >= 40:
        # Repeat at the paid boundary. A prior batch-level validation is not
        # sufficient because manifests may wait before dispatch.
        require_paid_image_model_contract(
            task, str(task.get("episode")), prompt_text=prompt
        )
    validate_reference_count(task)
    references = [str(resolve(path)) for path in task["reference_images"]]
    if provider == image_client.PROVIDER_HOPSAPI:
        return _submit_one_hopsapi(task, receipt_dir, transaction_dir, prompt, references)
    # Notes are returned per call: the module-global notes list was shared by
    # up to six POST threads, so one task could record another task's encoding.
    encoded_references, encoding_notes = encode_reference_images(references)
    # SUPERVISOR_ORDERS seq=21: a reference body that is too large loses the response (E10-VU-020
    # at ~51 MB / HTTP 524; E11-S02-01 at ~22 MB / broken pipe).  _image_list re-encodes oversized
    # references at ENCODE time, so the shas the pipeline binds still describe the files on disk.
    # Record what was sent, so "why did the body shrink" is answerable from the transaction alone.
    reference_encoding = [row for row in encoding_notes if row.get("compressed")] or \
                         [{"all_below_threshold": True,
                           "threshold_bytes": REFERENCE_COMPRESS_THRESHOLD_BYTES}]
    payload = {
        "prompt": prompt,
        "reference_images": encoded_references,
        "generate_count": 1,
        "model": task.get("model", ACTIVE_IMAGE_MODEL),
        "aspect_ratio": task.get("aspect_ratio", "9:16"),
        "resolution": task.get("resolution", "1K"),
        "watermark": False,
    }
    # Plan §7: the review binds the request as sent — this prompt text, these
    # parameters, these references in this order.  Checked before the intent
    # record, so a refusal is NOT_CHARGED_NO_INTENT_RECORDED with zero POSTs.
    request_binding = require_reviewed_request(task, task_request_digest(
        task, prompt_text=prompt, reference_paths=[Path(p) for p in references],
    )["request_sha256"])
    require_no_silent_resubmission(task, transaction_dir, submission_fingerprint(task))
    transaction = transaction_path(transaction_dir, task)
    intent = {
        "schema": "qingshan.giggle_submit_transaction.v1",
        "request_binding": request_binding,
        "sent_reference_sha256": sent_image_sha256(encoded_references),
        "task_key": task["task_key"],
        "attempt_id": str(uuid.uuid4()),
        "submission_fingerprint": submission_fingerprint(task),
        "state": "INTENT_RECORDED",
        "intent_recorded_at": utc_now(),
        "model": payload["model"],
        "prompt_sha256": task.get("prompt_sha256"),
        "reference_sha256": [row.get("sha256") for row in transmitted_bindings(task.get("reference_bindings"))],
        "reference_encoding": reference_encoding,
        "estimated_credits": 11,
        "retry_guard": "DO_NOT_RESUBMIT_UNTIL_LEDGER_RECONCILED",
    }
    atomic_json(transaction, intent)
    try:
        with durable_generation_context():
            response = _request("/api/v1/generation/image-to-image", payload)
    except (Exception, SystemExit) as exc:
        intent.update({
            "state": "RESPONSE_LOST_PENDING_LEDGER_RECONCILIATION",
            "response_lost_at": utc_now(),
            "error": str(exc),
        })
        atomic_json(transaction, intent)
        raise
    task_id = (response.get("data") or {}).get("task_id")
    if not task_id:
        intent.update({
            "state": "RESPONSE_LOST_PENDING_LEDGER_RECONCILIATION",
            "response_lost_at": utc_now(),
            "error": "Submit response missing data.task_id",
            "provider_response": response,
        })
        atomic_json(transaction, intent)
        raise RuntimeError("Submit response missing data.task_id")
    receipt = receipt_dir / f"{task['task_key']}_submit_receipt.json"
    intent.update({
        "state": "SUBMITTED_TASK_ID_BOUND",
        "response_recorded_at": utc_now(),
        "task_id": task_id,
        "receipt": portable_path(receipt),
        "provider_response": response,
    })
    atomic_json(transaction, intent)
    atomic_json(receipt, response)
    return {
        "task_key": task["task_key"],
        "beat_id": task.get("beat_id"),
        "task_id": task_id,
        "status": "submitted",
        "receipt": portable_path(receipt),
        "transaction": portable_path(transaction),
        "recovered_from_transaction": False,
    }


#: CONTEXT_REFERENCE_DOWNSCALE_V1 (cost, 2026-12-09; tools/hopsapi_image_client.py): identity roles keep full size.
IDENTITY_TRANSPORT_ROLES = {"character", "character_reference", "identity"}


def reference_long_sides(task: dict[str, Any], references: list[str]) -> list[int | None]:
    """Per sent reference: None (as on disk) for a character face plate, else the context long side.  A file that
    serves any identity binding stays full size."""
    cap = image_client.context_reference_long_side()
    if cap is None:
        return [None] * len(references)
    identity = {str(row.get("path") or "") for row in task.get("reference_bindings") or []
                if isinstance(row, dict) and (str(row.get("role") or "").lower() in IDENTITY_TRANSPORT_ROLES
                                              or str(row.get("kind") or "") == "CHARACTER_IDENTITY_PLATE")}
    resolved = {str(resolve(path)) for path in identity if path}
    return [None if (str(ref) in identity or str(resolve(ref)) in resolved) else cap for ref in references]


def _submit_one_hopsapi(task: dict[str, Any], receipt_dir: Path, transaction_dir: Path, prompt: str,
                        references: list[str]) -> dict[str, Any]:
    """HopsAPI gpt-image-2 Img2Img: the reviewed-request digest and the silent-resubmission guard run
    exactly as on the Giggle path (they bind the request the engine reviewed: prompt, logical model,
    aspect, resolution, reference shas in order); then preprocess + upload (free, pre-intent) ->
    intent -> ONE create POST -> bind.  Failures are classified per attempt (no Giggle statement)."""
    request_binding = require_reviewed_request(task, task_request_digest(
        task, prompt_text=prompt, reference_paths=[Path(p) for p in references],
    )["request_sha256"])
    require_no_silent_resubmission(task, transaction_dir, submission_fingerprint(task))
    prepared = image_client.prepare_request(
        prompt=prompt, reference_paths=references, aspect_ratio=task.get("aspect_ratio", "9:16"),
        resolution=task.get("resolution", "1K"), task_key=task["task_key"],
        reference_long_sides=reference_long_sides(task, references))
    transaction = transaction_path(transaction_dir, task)
    intent = {
        "schema": "qingshan.giggle_submit_transaction.v1",
        "request_binding": request_binding,
        "task_key": task["task_key"],
        "attempt_id": str(uuid.uuid4()),
        "submission_fingerprint": submission_fingerprint(task),
        "state": "INTENT_RECORDED",
        "intent_recorded_at": utc_now(),
        "model": task.get("model", ACTIVE_IMAGE_MODEL),
        "prompt_sha256": task.get("prompt_sha256"),
        "reference_sha256": [row.get("sha256") for row in transmitted_bindings(task.get("reference_bindings"))],
        "retry_guard": "DO_NOT_RESUBMIT_UNTIL_LEDGER_RECONCILED",
        **image_client.intent_fields(prepared),
    }
    atomic_json(transaction, intent)
    try:
        with durable_generation_context():
            response = image_client.create_image_task(prepared["payload"])
    except image_client.hops.HopsapiNotCharged as exc:
        intent.update({
            "state": "NOT_CHARGED_RETRYABLE", "credit_status": "NOT_CHARGED_RETRYABLE",
            "response_received_at": utc_now(), "error": str(exc), "provider_response": exc.response,
            "provider_http_status": exc.http_status, "retry_guard": "RETRY_ALLOWED_NEW_ATTEMPT",
            "reconciliation": {"rule": "HopsAPI create provably created no task (not sent, or an explicit "
                                       "4xx / code!=200 refusal without task_id)", "credit": 0},
        })
        atomic_json(transaction, intent)
        raise RuntimeError(f"{task['task_key']} HopsAPI create declined (not charged): {exc}") from None
    except (Exception, SystemExit) as exc:
        intent.update({"state": "RESPONSE_LOST_PENDING_LEDGER_RECONCILIATION", "response_lost_at": utc_now(),
                       "error": str(exc),
                       "operator_note": "HopsAPI has no idempotency key: check the HopsAPI console for a task "
                                        "created at intent_recorded_at before any new POST"})
        atomic_json(transaction, intent)
        raise
    task_id = str(response["task_id"])
    receipt = receipt_dir / f"{task['task_key']}_submit_receipt.json"
    intent.update({"state": "SUBMITTED_TASK_ID_BOUND", "response_recorded_at": utc_now(), "task_id": task_id,
                   "receipt": portable_path(receipt), "provider_response": response})
    atomic_json(transaction, intent)
    atomic_json(receipt, response)
    return {"task_key": task["task_key"], "beat_id": task.get("beat_id"), "task_id": task_id,
            "status": "submitted", "provider": image_client.PROVIDER_HOPSAPI,
            "receipt": portable_path(receipt), "transaction": portable_path(transaction),
            "recovered_from_transaction": False}


def submit_one(task: dict[str, Any], receipt_dir: Path, transaction_dir: Path,
               provider: str | None = None) -> dict[str, Any]:
    transaction = transaction_path(transaction_dir, task)
    transaction.parent.mkdir(parents=True, exist_ok=True)
    with transaction.with_suffix(".lock").open("a") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        row = _submit_one_locked(task, receipt_dir, transaction_dir, provider)
    aspect = str(task.get("aspect_ratio") or "9:16").strip().lower().replace("x", ":")
    if aspect != "9:16" and isinstance(row, dict):
        # a landscape keyframe (2026-12-02): harvest crops the landed image to the row's aspect; portrait rows are
        # unchanged (no field -> 9:16)
        row = {**row, "aspect_ratio": aspect}
    return row


def _task_reference_shas(task: dict[str, Any]) -> set[str]:
    shas = {str(row.get("sha256")) for row in transmitted_bindings(task.get("reference_bindings")) if row.get("sha256")}
    return shas or {str(path) for path in task.get("reference_images") or []}


def prior_provider_rejections(task: dict[str, Any], transaction_dir: Path) -> list[str]:
    """Task ids of this task_key's earlier attempts (any fingerprint, retired ``.terminal-*`` records
    included) that settled as the uncharged 424.  Free: reads the local transaction store only."""
    task_ids = []
    for path in sorted(Path(transaction_dir).glob(f"{task['task_key']}__*.json")):
        try:
            row = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(row, dict) and image_client.is_provider_error_failure(row):
            task_ids.append(str(row.get("task_id") or path.stem))
    return task_ids


def _next_probe(remaining: list[dict[str, Any]], avoid_refs: set[str]) -> dict[str, Any]:
    """The pending task least like the rejected ones: fewest shared references (e.g. without the failed
    task's character headshot), manifest order breaking ties."""
    if not avoid_refs:
        return remaining[0]
    def overlap(item: tuple[int, dict[str, Any]]) -> tuple[float, int]:
        refs = _task_reference_shas(item[1])
        return (len(refs & avoid_refs) / max(1, len(refs)), item[0])
    return min(enumerate(remaining), key=overlap)[1]


def run_health_probe(transaction_dir: Path) -> dict[str, Any]:
    """ONE neutral reference-free Txt2Img (image_client.health_probe_request, ~0.1-0.2 credits) through the
    same guarded transport and durable ledger as a keyframe: intent -> ONE create POST -> bind -> canary
    poll (free GETs) -> settlement.  Serialised by a store-wide lock and served from the store's cached
    verdict (image_client.cached_health_probe) while it is fresh, so repeated runs never spam it.  The
    probe transaction lives in this episode's store (the budget ledger counts it) and is flagged
    ``hopsapi_health_probe``; a lost response is never re-POSTed and reads as not healthy."""
    store_root = Path(transaction_dir).parent
    store_root.mkdir(parents=True, exist_ok=True)
    with (store_root / ".hopsapi_image_health_probe.lock").open("a") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        cached = image_client.cached_health_probe(store_root)
        if cached is not None:
            return cached
        prepared = image_client.health_probe_request()
        attempt_id = str(uuid.uuid4())
        key = image_client.HEALTH_PROBE_TASK_KEY
        transaction = Path(transaction_dir) / f"{key}__{attempt_id.replace('-', '')[:16]}.json"
        row: dict[str, Any] = {
            "schema": "qingshan.giggle_submit_transaction.v1", "task_key": key, "hopsapi_health_probe": True,
            "health_probe_prompt": image_client.HEALTH_PROBE_PROMPT, "attempt_id": attempt_id,
            "state": "INTENT_RECORDED", "intent_recorded_at": utc_now(), "model": ACTIVE_IMAGE_MODEL,
            "retry_guard": "DO_NOT_RESUBMIT_UNTIL_LEDGER_RECONCILED",
            **image_client.intent_fields(prepared, estimated_credits=image_client.HEALTH_PROBE_ESTIMATED_CREDITS),
        }
        atomic_json(transaction, row)

        def decided(outcome: str, **extra: Any) -> dict[str, Any]:
            current = json.loads(transaction.read_text(encoding="utf-8"))
            current.update({"health_probe_outcome": outcome, "health_probe_decided_at": utc_now(), **extra})
            atomic_json(transaction, current)
            return {"outcome": outcome, "healthy": outcome == "HEALTHY", "task_id": current.get("task_id"),
                    "transaction": portable_path(transaction), "decided_at": current["health_probe_decided_at"],
                    "provider_request_id": image_client.provider_request_id(current.get("provider_failure")),
                    "cached": False}

        try:
            with durable_generation_context():
                response = image_client.create_image_task(prepared["payload"])
        except image_client.hops.HopsapiNotCharged as exc:
            return decided("NOT_SENT", state="NOT_CHARGED_RETRYABLE", credit_status="NOT_CHARGED_RETRYABLE",
                           response_received_at=utc_now(), error=str(exc)[:500],
                           retry_guard="RETRY_ALLOWED_NEW_ATTEMPT")
        except (Exception, SystemExit) as exc:
            return decided("RESPONSE_LOST", state="RESPONSE_LOST_PENDING_LEDGER_RECONCILIATION",
                           response_lost_at=utc_now(), error=str(exc)[:500],
                           operator_note="HopsAPI has no idempotency key: check the console before any new POST")
        task_id = str(response["task_id"])
        row.update({"state": "SUBMITTED_TASK_ID_BOUND", "response_recorded_at": utc_now(), "task_id": task_id,
                    "provider_response": response})
        atomic_json(transaction, row)
        last: dict[str, Any] = {}

        def query(probe_task_id: str) -> dict[str, Any]:
            status = image_client.query_task(probe_task_id)
            last.clear()
            last.update(status)
            return status

        canary = image_client.canary_check(task_id, transaction, query=query)
        if last.get("remote_status") == "completed":
            image_client.record_settlement(transaction, task_id, last, now=utc_now())
        return decided(canary["outcome"])


def channel_health(transaction_dir: Path) -> dict[str, Any]:
    """Is the HopsAPI image channel working NOW?  Healthy on evidence: a HopsAPI image task in the store
    (any task, any episode) completed within the window -- no probe; else the (cached) neutral health
    probe passed.  Called at most once per batch decision."""
    store_root = Path(transaction_dir).parent
    success = image_client.recent_successful_task(store_root)
    if success is not None:
        return {"healthy": True, "evidence": "RECENT_SUCCESSFUL_TASK", "recent_success": success}
    probe = run_health_probe(transaction_dir)
    return {"healthy": bool(probe.get("healthy")),
            "evidence": ("HEALTH_PROBE_" + ("CACHED_" if probe.get("cached") else "")
                         + ("PASS" if probe.get("healthy") else "FAIL")),
            "recent_success": None, "health_probe": probe}


def submit_all(
    tasks: list[dict[str, Any]], receipt_dir: Path, transaction_dir: Path, concurrency: int,
    provider: str | None = None, deferred: list[dict[str, Any]] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Submit every item and preserve isolated client exits as item failures.

    HopsAPI with more than one task: tasks are POSTed one at a time until a NEW binding (a recovered
    binding is not a probe), which is the canary (image_client.canary_check, free GETs).  Tasks with
    an earlier uncharged 424 in the store are probed last.  When a canary settles as the uncharged 424
    "Provider error" the NEXT probe is a DIFFERENT pending task, the one sharing the fewest references
    with the rejected ones (device …1324 E01 S5, 2026-11-06: the provider's content filter rejected one
    task with a 424 every time and the batch waited on it forever).  A different task passing = no
    outage: the batch is released and each rejected probe becomes a PROVIDER_REJECTED_TASK failure
    (credit 0, request id).  Once ``OUTAGE_MIN_DISTINCT_TASKS`` different tasks failed with 424 the
    channel is checked ONCE (channel_health): a HopsAPI image task completed in the store within the
    window, else the cached neutral health probe.  Only a broken channel holds the rest as the outage:
    they come back in ``deferred`` (credit 0, never a failure: no intent was recorded for them).  A
    healthy channel keeps rotating (every 424 is that task's rejection) up to ``MAX_REJECTED_PROBES``
    rejected probes, then POSTs the rest anyway (a rejection costs 0), so every pending task is POSTed
    once per run unless the channel is down (device …1324 E01 S5 rerun: two content-rejected probes
    held 19 untried tasks as an outage).  ``deferred`` also carries ``{"canary": ...}`` per probe and one
    ``{"canary_rotation": ...}`` summary."""
    results: list[dict[str, Any]] = []
    failures: list[dict[str, Any]] = []
    extra = {"provider": provider} if provider else {}
    remaining = list(tasks)
    if provider == image_client.PROVIDER_HOPSAPI and len(remaining) > 1 and deferred is not None:
        prior = {task["task_key"]: prior_provider_rejections(task, transaction_dir) for task in remaining}
        remaining.sort(key=lambda task: bool(prior[task["task_key"]]))  # stable: manifest order otherwise
        avoid_refs: set[str] = set().union(*(_task_reference_shas(task) for task in remaining
                                            if prior[task["task_key"]]))
        rejected: list[tuple[dict[str, Any], dict[str, Any], dict[str, Any]]] = []
        probes: list[dict[str, Any]] = []
        outcome = "NO_NEW_BINDING"
        needed = max(1, image_client._int_setting("HOPSAPI_IMAGE_OUTAGE_MIN_DISTINCT_TASKS",
                                                  image_client.OUTAGE_MIN_DISTINCT_TASKS))
        probe_cap = max(1, image_client._int_setting("HOPSAPI_IMAGE_MAX_REJECTED_PROBES",
                                                     image_client.MAX_REJECTED_PROBES))
        channel: dict[str, Any] | None = None
        while remaining:
            task = _next_probe(remaining, avoid_refs)
            remaining.remove(task)
            try:
                row = submit_one(task, receipt_dir, transaction_dir, **extra)
            except (Exception, SystemExit) as exc:
                failures.append({
                    "task_key": task["task_key"], "status": "submit_response_lost", "credit": None,
                    "credit_status": "PENDING_LEDGER_RECONCILIATION", "error": str(exc),
                    "transaction": portable_path(transaction_path(transaction_dir, task)),
                })
                continue
            if row.get("recovered_from_transaction"):
                results.append(row)
                continue
            canary = image_client.canary_check(row["task_id"], resolve(row["transaction"]))
            canary["task_key"] = task["task_key"]
            canary["prior_provider_rejections"] = len(prior[task["task_key"]])
            probes.append(canary)
            deferred.append({"canary": canary})
            if canary["outcome"] != "PROVIDER_ERROR":
                results.append(row)
                outcome = "RELEASED_AFTER_ROTATION" if rejected else "RELEASED"
                break
            rejected.append((task, row, canary))
            avoid_refs |= _task_reference_shas(task)
            if channel is None and len({item[0]["task_key"] for item in rejected}) >= needed:
                channel = channel_health(transaction_dir)
                if not channel["healthy"]:
                    outcome = "PROVIDER_OUTAGE"
                    results.extend(item[1] for item in rejected)
                    deferred.extend({"task_key": other["task_key"], "status": "NOT_POSTED_PROVIDER_OUTAGE",
                                     "credit": 0, "credit_status": "NOT_CHARGED_NO_INTENT_RECORDED"}
                                    for other in remaining)
                    remaining = []
                    break
            if channel is not None and len(rejected) >= probe_cap:
                # the channel works and each rejection is free: stop probing, POST the rest in one go
                outcome = "RELEASED_AFTER_PROBE_CAP"
                break
        if not remaining and rejected and channel is not None and channel["healthy"] \
                and not outcome.startswith("RELEASED"):
            outcome = "REJECTED_CHANNEL_HEALTHY"  # every pending task was probed; the channel works
        if outcome.startswith("RELEASED") or outcome == "REJECTED_CHANNEL_HEALTHY":
            for task, row, canary in rejected:
                failures.append({
                    "task_key": task["task_key"], "beat_id": task.get("beat_id"),
                    "status": "PROVIDER_REJECTED_TASK", "credit": 0,
                    "credit_status": "NOT_CHARGED_PROVIDER_REJECTED_424",
                    "provider": image_client.PROVIDER_HOPSAPI, "task_id": row["task_id"],
                    "provider_code": canary.get("provider_code"),
                    "provider_request_id": canary.get("provider_request_id"),
                    "error": canary.get("error"), "transaction": row["transaction"],
                    "prior_provider_rejections": prior[task["task_key"]],
                    "next_action": ("a different task passed or the channel is proven healthy: this task's "
                                    "prompt/references were rejected (content filter or parameters), not an "
                                    "outage -- rewrite this task's prompt neutrally and rerun the stage"),
                })
        elif rejected and outcome != "PROVIDER_OUTAGE":
            # no other new task could be probed (the rest were recovered bindings or lost responses):
            # unproven either way -- keep the rows as bound tasks, the harvest settles them
            results.extend(item[1] for item in rejected)
            outcome = "UNDECIDED_SINGLE_TASK_424"
        deferred.append({"canary_rotation": {
            "outcome": outcome, "probes_tried": len(probes),
            "probes": [{key: probe.get(key) for key in ("task_key", "task_id", "outcome", "provider_code",
                                                        "provider_request_id", "prior_provider_rejections")}
                       for probe in probes],
            "rejected_task_keys": [item[0]["task_key"] for item in rejected],
            "deprioritized_task_keys": sorted(key for key, ids in prior.items() if ids),
            "outage_min_distinct_tasks": needed,
            "max_rejected_probes": probe_cap,
            "channel_health": channel,
        }})
    if not remaining:
        return results, failures
    with ThreadPoolExecutor(max_workers=max(1, concurrency)) as pool:
        futures = {pool.submit(submit_one, task, receipt_dir, transaction_dir, **extra): task
                   for task in remaining}
        for future in as_completed(futures):
            task = futures[future]
            try:
                results.append(future.result())
            except (Exception, SystemExit) as exc:
                failures.append({
                    "task_key": task["task_key"],
                    "status": "submit_response_lost",
                    "credit": None,
                    "credit_status": "PENDING_LEDGER_RECONCILIATION",
                    "error": str(exc),
                    "transaction": portable_path(transaction_path(transaction_dir, task)),
                })
    return results, failures


def fallback_pass(tasks: list[dict[str, Any]], results: list[dict[str, Any]], failures: list[dict[str, Any]],
                  deferred: list[dict[str, Any]], receipt_dir: Path, transaction_dir: Path, concurrency: int,
                  provider: str) -> dict[str, Any] | None:
    """IMAGE_FALLBACK_V1: what the main model just refused goes to the series' checked fallback model, in place in
    ``results`` / ``failures`` / ``deferred``.  None = not used (no fallback named, nothing refused, or the main model
    has not been refusing long enough).

    One picture is never bought on both models: both go through the same per-task transaction (the fingerprint does not
    contain the model), so a task bound on either is only harvested, and a new create needs the last one settled
    unpaid.  Never raises: without the fallback the run is the outage it was."""
    try:
        model = image_client.fallback_model()
        if model == image_client.serving_model():  # the series' own model already refused these: nothing to fall back to
            return None
        keys = {row["task_key"] for row in deferred if row.get("status") == "NOT_POSTED_PROVIDER_OUTAGE"}
        keys |= {row["task_key"] for row in failures if image_client.model_refused(row.get("error"))}
        waited = image_client.refusing_minutes(transaction_dir.parent) if model and keys else 0.0
        if not waited or waited < image_client.fallback_after_minutes():
            return None
        report: dict[str, Any] = {"model": model, "main_model": image_client.MODEL,
                                  "main_refusing_minutes": round(waited), "tasks": sorted(keys)}
        held: list[dict[str, Any]] = []
        with image_client.serving(model):
            if image_client.recent_provider_outage(transaction_dir.parent):
                return {**report, "outcome": "FALLBACK_MODEL_DOWN_TOO"}
            got, lost = submit_all([t for t in tasks if t["task_key"] in keys], receipt_dir, transaction_dir,
                                   concurrency, provider, deferred=held)
        held = [row for row in held if "task_key" in row]
        failures[:] = [row for row in failures if row["task_key"] not in keys] + lost
        deferred[:] = [row for row in deferred if row["task_key"] not in keys] + held
        results.extend({**row, "image_model": model} for row in got)
        return {**report, "outcome": "FALLBACK_MODEL_DOWN_TOO" if held else "USED", "submitted": len(got), "failed": len(lost)}
    except Exception as exc:  # noqa: BLE001
        return {"outcome": "ERROR", "error": f"{type(exc).__name__}:{str(exc)[:200]}"}


def _provider_declined(failure: dict[str, Any], transaction_dir: Path | None = None) -> bool:
    """True when the recorded provider response is an explicit non-200 failure (no task_id).

    The marker list must stay in step with the video path's
    ``submit_giggle_video_manifest_v2._provider_declined``: K054 (e24, 2026-09-17) settled that a
    transport failure with no task_id AND a credit window whose pay rows equal the task ids we
    already hold means nothing was bought, and the video submitter implements it.  This image
    submitter was written 2026-09-05, before that rule existed, and only ever recognised an
    explicit provider decline — so the same class of failure that the video path retries landed
    here as CHARGE_STATE_UNRESOLVED_BATCH and quarantined the episode (nalu E11 S5, 2026-10-07:
    two HTTP 524s out of 50, window 48 rows == 48 bound task ids, 528 charged, batch halted).
    A Cloudflare 5xx or a dropped connection is not an accept-into-charge: the provider answers
    only a request it processed, and the window is what proves whether it did.
    """
    text = str(failure.get("provider_response") or "")
    if not text and transaction_dir is not None and failure.get("transaction"):
        path = transaction_dir / Path(failure["transaction"]).name
        if path.is_file():
            try:
                text = str(json.loads(path.read_text(encoding="utf-8")).get("provider_response") or "")
            except Exception:  # noqa: BLE001
                text = ""
    text = text or str(failure.get("error") or "")
    return ("task_id" not in text or "missing data.task_id" in text) and any(
        marker in text for marker in ("'code': 500", '"code":500', '"code": 500', "payment failed",
                                      "status: 500", "status: 4",
                                      "NETWORK:", "Broken pipe", "HTTP 524", "HTTP 502", "HTTP 503",
                                      "timed out", "Connection reset")
    )


def classify_ambiguous_failures(
    failures: list[dict[str, Any]],
    *,
    known_submitted: int,
    matched_ledger_rows: int,
    transaction_dir: Path,
) -> str:
    """Classify response-loss rows without pretending that an HTTP timeout means zero cost."""
    ambiguous = len(failures)
    extra_charges = matched_ledger_rows - known_submitted
    if ambiguous == 0:
        return "NO_AMBIGUOUS_SUBMISSIONS"
    if ambiguous == 1 and extra_charges == 1:
        state = "CHARGED_TASK_ID_MISSING"
        status = "CHARGED_TASK_ID_MISSING"
        credit = None
        summary = "ONE_CHARGED_RESPONSE_LOSS_REQUIRES_TASK_HISTORY_RECOVERY"
    elif extra_charges == 0 and all(
        _provider_declined(f, transaction_dir) for f in failures
    ):
        # nalu e18 (2026-09-13): the provider answered with an explicit non-charging failure
        # (HTTP/JSON code != 200, e.g. "payment failed ... 500") AND the ledger shows no pay row
        # beyond the task ids we hold — nothing was bought; the attempt may be retried.
        state = "NOT_CHARGED_RETRYABLE"
        status = "NOT_CHARGED_RETRYABLE"
        credit = 0
        summary = "PROVIDER_DECLINED_AND_LEDGER_ROWS_EQUAL_KNOWN_TASK_IDS"
    else:
        state = "CHARGE_STATE_UNRESOLVED_BATCH"
        status = "CHARGE_STATE_UNRESOLVED_BATCH"
        credit = None
        summary = "BATCH_RESPONSE_LOSSES_QUARANTINED_PENDING_TASK_HISTORY_RECOVERY"
    for failure in failures:
        failure["status"] = "submit_failed" if state == "NOT_CHARGED_RETRYABLE" else "submit_quarantined"
        failure["credit"] = credit
        failure["credit_status"] = status
        path = transaction_dir / Path(failure["transaction"]).name
        if not path.is_file():
            # nalu e17: the item failed BEFORE its intent record was written (batch gate / input
            # precheck / prompt sha / reference read) — no POST was attempted, nothing was charged.
            failure["status"] = "submit_failed_before_intent"
            failure["credit"] = 0
            failure["credit_status"] = "NOT_CHARGED_NO_INTENT_RECORDED"
            continue
        transaction = json.loads(path.read_text(encoding="utf-8"))
        if transaction.get("state") == "SUBMITTED_TASK_ID_BOUND" and transaction.get("task_id"):
            failure["task_id"] = transaction["task_id"]
            failure["credit_status"] = "BOUND_TASK_RECEIPT_RECOVERY_REQUIRED"
            continue
        transaction.update({
            "state": state,
            "ledger_reconciled_at": utc_now(),
            "batch_known_task_ids": known_submitted,
            "batch_ledger_pay_rows": matched_ledger_rows,
            "batch_unmapped_pay_rows": max(0, extra_charges),
            "retry_guard": (
                "RETRY_ALLOWED_NEW_ATTEMPT" if state == "NOT_CHARGED_RETRYABLE"
                else "DO_NOT_RESUBMIT_RECOVER_TASK_ID_FROM_PROVIDER_HISTORY"
            ),
        })
        atomic_json(path, transaction)
    return summary


def hopsapi_credit_summary(results: list[dict[str, Any]], failures: list[dict[str, Any]],
                           transaction_dir: Path) -> tuple[dict[str, Any], str]:
    """HopsAPI images are billed per task (``cost`` at status 2, written onto the transaction by the
    harvester, counted by nalu_budget_ledger.py), never through Giggle's credit statements.  Each
    failure was classified at its own attempt; read that state back without rewriting it."""
    for failure in failures:
        failure["provider"] = image_client.PROVIDER_HOPSAPI
        if failure.get("status") == "PROVIDER_REJECTED_TASK":
            continue  # settled by its canary: the uncharged 424, classified in submit_all
        path = transaction_dir / Path(failure["transaction"]).name
        if not path.is_file():
            failure.update({"status": "submit_failed_before_intent", "credit": 0,
                            "credit_status": "NOT_CHARGED_NO_INTENT_RECORDED"})
            continue
        state = str(json.loads(path.read_text(encoding="utf-8")).get("state") or "UNKNOWN")
        failure["credit_status"] = state
        if state == "NOT_CHARGED_RETRYABLE":
            failure.update({"status": "submit_failed", "credit": 0})
        elif state != "SUBMITTED_TASK_ID_BOUND":
            failure["status"] = "submit_quarantined"
    fresh = [row for row in results if row.get("status") == "submitted" and not row.get("recovered_from_transaction")]
    summary = {
        "status": "PASS_BOUNDED", "provider": image_client.PROVIDER_HOPSAPI,
        "method": "HOPSAPI_PER_TASK_COST_RECORDED_AT_SETTLEMENT", "charged_credits": None,
        "known_task_id_count": len(fresh),
        "recovered_task_id_count": sum(bool(row.get("recovered_from_transaction")) for row in results),
        "newly_bound_task_ids": sorted(str(row["task_id"]) for row in fresh),
        "estimated_credits": image_client.estimated_batch_credits(len(fresh)),
        "ambiguous_response_count": sum(f.get("credit_status") == "RESPONSE_LOST_PENDING_LEDGER_RECONCILIATION"
                                        for f in failures),
        "note": "cost is known at status 2: harvest_giggle_image_batch.py writes provider_cost_credits onto "
                "each transaction and nalu_budget_ledger.py counts it; until then the estimate is exposure",
    }
    if not failures:
        ambiguity = "NO_AMBIGUOUS_SUBMISSIONS"
    elif summary["ambiguous_response_count"]:
        ambiguity = "HOPSAPI_RESPONSE_LOST_QUARANTINED_CHECK_CONSOLE"
    else:
        ambiguity = "HOPSAPI_PER_ATTEMPT_CLASSIFIED"
    return summary, ambiguity


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--concurrency", type=int, default=6)
    parser.add_argument("--precheck-only", action="store_true")
    parser.add_argument("--task-key", action="append", default=[], help="Submit only the named task key; repeat as needed")
    parser.add_argument(
        "--reconcile-unresolved-report",
        help="Offline, evidence-bound reconciliation of unresolved timeout transactions; never POSTs",
    )
    args = parser.parse_args()

    if args.reconcile_unresolved_report:
        # Offline reclassification of a batch's quarantined response-loss rows.  This never POSTs a
        # generation: it re-fetches the credit window and runs the SAME classifier the submit path
        # runs, so a timeout the provider never charged settles and a charge is never hidden.  It
        # exists because the submit path only classifies on the way out of a run, and a run whose
        # stage is already BLOCKED cannot get there — the ledger's own UNRECONCILED_TRANSACTIONS
        # check refuses to start it again (nalu E11 S5, 2026-10-07: two HTTP 524s out of 50 left
        # the episode unable to re-enter S5 to reach its own recovery path).
        report_path = resolve(args.reconcile_unresolved_report)
        report = json.loads(report_path.read_text(encoding="utf-8"))
        failures = list(report.get("failures") or [])
        if not failures:
            raise SystemExit("reconcile report has no failures to reclassify")
        known = int((report.get("credit_reconciliation") or {}).get("known_task_id_count")
                    or report.get("newly_submitted") or report.get("submitted") or 0)
        window = report.get("credit_reconciliation") or {}
        start = window.get("window_start_utc") or report.get("recorded_at")
        end = window.get("window_end_utc") or report.get("recorded_at")
        model = str((report.get("results") or [{}])[0].get("model") or ACTIVE_IMAGE_MODEL)
        fresh = reconcile_rows(
            fetch_pay_statements(),
            start=datetime.fromisoformat(str(start).replace("Z", "+00:00")) - timedelta(seconds=10),
            end=datetime.fromisoformat(str(end).replace("Z", "+00:00")) + timedelta(minutes=10),
            expected_count=int(window.get("expected_count") or known),
            event_description="SingleGenerateImage",
            model=model,
        )
        matched = int(fresh.get("matched_count", 0))
        transaction_dir = resolve(
            report.get("transaction_dir")
            or f"workflow/tasks/giggle_submit_transactions/{report.get('episode') or ''}"
        )
        summary = classify_ambiguous_failures(
            failures, known_submitted=known, matched_ledger_rows=matched,
            transaction_dir=transaction_dir,
        )
        result = {
            "schema": "qingshan.giggle_image_reconcile.v1", "report": portable_path(report_path),
            "known_task_id_count": known, "matched_ledger_rows": matched,
            "charged_credits": fresh.get("charged_credits"),
            "summary": summary,
            "rows": [{"task_key": f.get("task_key"), "credit_status": f.get("credit_status")}
                     for f in failures],
            "posted": 0,
        }
        atomic_json(resolve(args.out), result)
        print(json.dumps(result, ensure_ascii=False))
        return 0

    manifest_path = resolve(args.manifest)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    all_tasks = manifest.get("tasks") or []
    if not all_tasks:
        raise SystemExit("Image manifest contains zero tasks")
    gates = [validate_gate(path) for path in manifest.get("machine_gate_reports") or []]
    if not gates:
        raise SystemExit("Image manifest has no machine_gate_reports")
    validate_anchor_count_gate_requirement(manifest, gates)
    global_space_map_gate = evaluate_global_space_map(
        manifest.get("episode_global_space_map_ref"),
        all_tasks,
        episode=manifest.get("episode"),
        required=manifest.get("global_space_map_gate_required"),
    )
    if global_space_map_gate.get("status") == "FAIL":
        codes = sorted({
            f"{row.get('check')}:{row.get('reason')}"
            for row in global_space_map_gate.get("failures") or []
        })
        raise ValueError(
            "SCENE-AUTHORITY-LOCK global space-map component failed: "
            + ", ".join(codes)
        )
    tasks = all_tasks
    if args.task_key:
        requested = set(args.task_key)
        available = {task.get("task_key") for task in all_tasks}
        unknown = sorted(requested - available)
        if unknown:
            raise SystemExit(f"Unknown image task keys: {', '.join(unknown)}")
        tasks = [task for task in all_tasks if task.get("task_key") in requested]
    if not args.precheck_only:
        validate_submission_authority(manifest, tasks, gates, manifest_path)
    for task in tasks:
        validate_task(task)
    provider = image_client.image_provider()
    if not args.precheck_only:
        key_env = image_client.required_key_env(provider)
        if not os.environ.get(key_env, "").strip():
            raise SystemExit(f"{key_env} is not set")

    out = resolve(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    receipt_dir = out.parent / f"{out.stem}_receipts"
    receipt_dir.mkdir(parents=True, exist_ok=True)
    episode_key = str(manifest.get("episode") or "UNKNOWN").replace("/", "-")
    transaction_dir = ROOT / "workflow" / "tasks" / "giggle_submit_transactions" / episode_key
    transaction_dir.mkdir(parents=True, exist_ok=True)
    results: list[dict[str, Any]] = []
    failures: list[dict[str, Any]] = []
    submit_started_at = datetime.now(timezone.utc)
    deferred: list[dict[str, Any]] = []
    provider_outage = None
    store_outage_overridden = None
    if not args.precheck_only and provider == image_client.PROVIDER_HOPSAPI:
        # free, pre-intent: an unbroken run of upstream 424s in the store = no POST until it cools down
        provider_outage = image_client.recent_provider_outage(transaction_dir.parent)
        if provider_outage:
            # a trailing 424 run across different tasks is an outage only when the channel is broken NOW
            # (device …1324 E01: content rejections of a sensitive story looked like an outage)
            health = channel_health(transaction_dir)
            if health["healthy"]:
                store_outage_overridden = {**provider_outage, "channel_health": health}
                provider_outage = None
            else:
                provider_outage["channel_health"] = health
    if args.precheck_only:
        results = [{"task_key": task["task_key"], "beat_id": task.get("beat_id"), "status": "precheck_pass"} for task in tasks]
    elif provider_outage:
        deferred = [{"task_key": task["task_key"], "status": "NOT_POSTED_PROVIDER_OUTAGE", "credit": 0,
                     "credit_status": "NOT_CHARGED_NO_INTENT_RECORDED"} for task in tasks]
    else:
        results, failures = submit_all(tasks, receipt_dir, transaction_dir, args.concurrency, provider,
                                       deferred=deferred if provider == image_client.PROVIDER_HOPSAPI else None)
    canary = next((row["canary"] for row in deferred if "canary" in row), None)
    canary_rotation = next((row["canary_rotation"] for row in deferred if "canary_rotation" in row), None)
    deferred = [row for row in deferred if "canary" not in row and "canary_rotation" not in row]
    model_fallback = (fallback_pass(tasks, results, failures, deferred, receipt_dir, transaction_dir, args.concurrency,
                                    provider)
                      if not args.precheck_only and provider == image_client.PROVIDER_HOPSAPI else None)
    if (model_fallback or {}).get("outcome") == "USED":
        provider_outage = None
        print(f"HOPSAPI_IMAGE_FALLBACK: {image_client.MODEL} has refused for {model_fallback['main_refusing_minutes']} "
              f"min; {model_fallback['submitted']} task(s) drawn with {model_fallback['model']}", file=sys.stderr)
    if deferred and not provider_outage:
        provider_outage = {"blocker": "HOPSAPI_IMAGE_PROVIDER_OUTAGE", "canary": canary,
                           "canary_rotation": canary_rotation,
                           "channel_health": (canary_rotation or {}).get("channel_health"),
                           "rule": "canary tasks of different requests all settled as the uncharged 424 "
                                   "'Provider error', no HopsAPI image task completed within the window and "
                                   "the neutral health probe failed: the channel is down; the other tasks "
                                   "were not POSTed"}
    rejected_tasks = [row for row in failures if row.get("status") == "PROVIDER_REJECTED_TASK"]
    if rejected_tasks:
        print(f"HOPSAPI_IMAGE_TASK_REJECTED: {', '.join(row['task_key'] for row in rejected_tasks)} settled as the "
              "uncharged 424 while a different task passed or the channel was proven healthy (recent success / "
              "health probe) -- that task's prompt/references were rejected (content "
              "filter or parameters), NOT an outage; the rest of the batch was submitted. Rewrite the rejected "
              "task prompt(s) neutrally and rerun the same stage.", file=sys.stderr)
    if provider_outage:
        print(f"HOPSAPI_IMAGE_PROVIDER_OUTAGE: {len(deferred)} task(s) not POSTed (0 credits); upstream "
              f"gpt-image-2 is returning 424 'Provider error' — not a reference/prompt defect. Wait until "
              f"{provider_outage.get('retry_after_utc') or 'the cooldown passes'} and rerun the same stage.",
              file=sys.stderr)
    submit_finished_at = datetime.now(timezone.utc)

    results.sort(key=lambda row: row["task_key"])
    failures.sort(key=lambda row: row["task_key"])
    credit_reconciliation = None
    ambiguity_resolution = "NOT_APPLICABLE"
    if not args.precheck_only and provider == image_client.PROVIDER_HOPSAPI:
        credit_reconciliation, ambiguity_resolution = hopsapi_credit_summary(results, failures, transaction_dir)
        atomic_json(out.parent / f"{out.stem}_credit_statement.json", credit_reconciliation)
    elif not args.precheck_only:
        newly_submitted = sum(
            row["status"] == "submitted" and not row.get("recovered_from_transaction")
            for row in results
        )
        recovered_submitted = sum(bool(row.get("recovered_from_transaction")) for row in results)
        maximum_possible_charges = newly_submitted + len(failures)
        if maximum_possible_charges == 0:
            credit_reconciliation = {
                "status": "PASS_REUSED_TRANSACTIONS",
                "method": "NO_NEW_POST_REUSED_DURABLE_TASK_ID_BINDINGS",
                "newly_submitted": 0,
                "recovered_task_ids": recovered_submitted,
                "charged_credits_this_run": 0,
            }
            matched = 0
        else:
            for attempt in range(7):
                credit_reconciliation = reconcile_rows(
                    fetch_pay_statements(),
                    start=submit_started_at - timedelta(seconds=10),
                    end=datetime.now(timezone.utc) + timedelta(seconds=10),
                    expected_count=maximum_possible_charges,
                    event_description="SingleGenerateImage",
                    model=str(tasks[0].get("model", ACTIVE_IMAGE_MODEL)),
                )
                matched = int(credit_reconciliation.get("matched_count", 0))
                if matched >= newly_submitted or attempt == 6:
                    break
                time.sleep(5)
            if newly_submitted <= matched <= maximum_possible_charges:
                credit_reconciliation["status"] = "PASS_BOUNDED"
                credit_reconciliation["known_task_id_count"] = newly_submitted
                credit_reconciliation["recovered_task_id_count"] = recovered_submitted
                credit_reconciliation["ambiguous_response_count"] = len(failures)
                credit_reconciliation["unmapped_pay_row_count"] = matched - newly_submitted
        ambiguity_resolution = classify_ambiguous_failures(
            failures,
            known_submitted=newly_submitted,
            matched_ledger_rows=matched,
            transaction_dir=transaction_dir,
        )
        credit_out = out.parent / f"{out.stem}_credit_statement.json"
        atomic_json(credit_out, credit_reconciliation)

    generation_pass = len(results) == len(tasks) and not failures and not deferred
    cost_pass = args.precheck_only or (credit_reconciliation or {}).get("status") in {
        "PASS", "PASS_BOUNDED", "PASS_REUSED_TRANSACTIONS"
    }
    report = {
        "schema": "qingshan.giggle_image_batch_submit.v2",
        "episode": manifest.get("episode"),
        "manifest": portable_path(manifest_path),
        "recorded_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "precheck_only": args.precheck_only,
        "concurrency": max(1, args.concurrency),
        "task_filter": sorted(args.task_key),
        "machine_gates": gates,
        "global_space_map_gate": global_space_map_gate,
        "status": "PASS" if generation_pass and cost_pass else "FAIL",
        "submitted": sum(row["status"] == "submitted" for row in results),
        "newly_submitted": sum(
            row["status"] == "submitted" and not row.get("recovered_from_transaction")
            for row in results
        ),
        "recovered_task_ids": sum(bool(row.get("recovered_from_transaction")) for row in results),
        "precheck_pass": sum(row["status"] == "precheck_pass" for row in results),
        "failed": len(failures),
        "results": results,
        "failures": failures,
        "not_posted": deferred,
        "provider_outage": provider_outage,
        "store_outage_overridden": store_outage_overridden,
        "model_fallback": model_fallback,
        "canary": canary,
        "canary_rotation": canary_rotation,
        "provider_rejected_tasks": [
            {key: row.get(key) for key in ("task_key", "task_id", "provider_request_id", "provider_code")}
            for row in rejected_tasks],
        "credit_reconciliation": credit_reconciliation,
        "ambiguity_resolution": ambiguity_resolution,
        "transaction_dir": portable_path(transaction_dir),
        "duplicate_submit_policy": "TASK_FINGERPRINT_TRANSACTION_GUARD",
        "image_provider": provider,
    }
    atomic_json(out, report)
    print(json.dumps({key: report[key] for key in ("status", "submitted", "precheck_pass", "failed")}, ensure_ascii=False))
    return 0 if report["status"] == "PASS" else 2


if __name__ == "__main__":
    raise SystemExit(main())
