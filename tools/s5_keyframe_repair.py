"""Bind an explicit, execution-only S5 repair to actual failed visual evidence.

This is not an authorisation or a reviewer.  It selects only named repairs and
retains the canonical task keys, references and authored entry contracts.  The
normal S5 submitter still owns prechecks, prompt-batch QA, paid authority,
budget reservations, retry caps and durable POST recovery.
"""
from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path

SCHEMA = "qingshan.s5_execution_repair_plan.v1"


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read(path: Path) -> dict:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"S5_REPAIR_NOT_OBJECT:{path}")
    return value


def require(condition: bool, code: str) -> None:
    if not condition:
        raise ValueError("S5_REPAIR_" + code)


def bound(ref: dict, label: str) -> Path:
    path = Path(str(ref.get("path") or ""))
    require(path.is_absolute() and path.is_file(), label + "_FILE_MISSING")
    require(bool(ref.get("sha256")) and sha(path) == ref["sha256"], label + "_SHA_MISMATCH")
    return path.resolve()


def failure_evidence(ref: dict, task: dict, image_sha: str, image_path: Path) -> dict:
    """Use a submitted Q1 OR SFE verdict; never manufacture a Q1 rejection."""
    receipt = read(bound(ref, "FAILED_REVIEW"))
    require(receipt.get("schema") == "nalu.vlm_review_submitted.v1"
            and receipt.get("kind") in {"keyframe", "start_frame"}
            and receipt.get("episode") == task.get("episode")
            and receipt.get("validation", {}).get("status") == "PASS"
            and not receipt.get("validation", {}).get("failures")
            and bool(receipt.get("reviewer")) and bool(receipt.get("reviewed_at")),
            "FAILED_REVIEW_INVALID")
    request_path = bound({"path": receipt.get("request_path"),
                          "sha256": receipt.get("request_sha256")}, "REVIEW_REQUEST")
    answers_path = bound({"path": receipt.get("answers_path"),
                          "sha256": receipt.get("answers_sha256")}, "REVIEW_ANSWERS")
    request, answers = read(request_path), read(answers_path)
    require(request.get("kind") == receipt["kind"]
            and request.get("episode") == task.get("episode")
            and request.get("request_id") == receipt.get("request_id")
            and answers.get("request_sha256") == receipt["request_sha256"]
            and answers.get("reviewer") == receipt["reviewer"], "REVIEW_BINDING_MISMATCH")
    item_id = task["shot_id"] if receipt["kind"] == "keyframe" else task["video_unit_id"]
    verdicts = [r for r in receipt.get("items", []) if r.get("item_id") == item_id]
    inputs = [r for r in request.get("items", []) if r.get("item_id") == item_id]
    authored = [r for r in answers.get("items", []) if r.get("item_id") == item_id]
    require(len(verdicts) == len(inputs) == len(authored) == 1, "REVIEW_ITEM_MISSING_OR_DUPLICATE")
    verdict, item, answer = verdicts[0], inputs[0], authored[0]
    require(verdict.get("verdict") == "REJECT" and not verdict.get("validation_failures")
            and verdict.get("request_item") == item
            and all(verdict.get(k) == answer.get(k)
                    for k in ("answers", "observed", "observation", "defects")),
            "NO_ACTUAL_FAILED_REVIEW")
    # A failed item must have an actual recorded failed/uncertain answer or a
    # blocking defect.  The plan cannot change a PASS receipt into a failure.
    require(bool(verdict.get("failed_answers") or verdict.get("uncertain_answers")
                 or verdict.get("blocking_defects")) and bool(verdict.get("defects")),
            "FAILURE_EVIDENCE_EMPTY")
    require(item.get("shot_id") == task["shot_id"], "REVIEW_SHOT_MISMATCH")
    role = "KEYFRAME" if receipt["kind"] == "keyframe" else "START_FRAME_KEYFRAME"
    media = [m for m in item.get("media", []) if m.get("role") == role]
    require(len(media) == 1 and media[0].get("sha256") == image_sha
            and Path(str(media[0].get("path") or "")).resolve() == image_path,
            "REVIEW_IMAGE_MISMATCH")
    return {"path": str(Path(ref["path"]).resolve()), "sha256": ref["sha256"],
            "kind": receipt["kind"], "item_id": item_id,
            "defects": copy.deepcopy(verdict["defects"])}


def prepare(plan_path: Path, *, episode: str, contract_path: Path,
            manifest_path: Path, keyframe_dir: Path, transaction_dir: Path,
            harvest_status_path: Path, at_submit_task_key: str | None = None) -> tuple[dict, dict]:
    """Read/validate everything before the caller writes the execution manifest.

    The base manifest and prior harvest report are immutable snapshots, not the
    mutable output paths. Old image bytes must also remain available (normally
    an archived copy). New prompts are separate reviewed files: no original
    prompt is overwritten and no unselected task is recompiled.
    """
    try:
        from tools.submit_giggle_image_manifest import submission_fingerprint, transaction_path
        from tools.retry_cap_gate import max_creative_attempts, validate_submission_attempt
    except ModuleNotFoundError:  # Direct tools/*.py CLI, without repository PYTHONPATH.
        from submit_giggle_image_manifest import submission_fingerprint, transaction_path
        from retry_cap_gate import max_creative_attempts, validate_submission_attempt

    plan_path = plan_path.resolve()
    plan = read(plan_path)
    require(plan.get("schema") == SCHEMA and plan.get("episode") == episode
            and bool(plan.get("repair_id")), "PLAN_SCHEMA_OR_EPISODE")
    contract_sha = sha(contract_path)
    require(plan.get("contract_sha256") == contract_sha, "CONTRACT_SHA_MISMATCH")
    base_path = bound(plan.get("base_manifest") or {}, "BASE_MANIFEST")
    prior_harvest_path = bound(plan.get("prior_harvest_report") or {}, "PRIOR_HARVEST")
    require(base_path != manifest_path.resolve()
            and prior_harvest_path != harvest_status_path.resolve(), "IMMUTABLE_SNAPSHOT_REQUIRED")
    base, prior_harvest = read(base_path), read(prior_harvest_path)
    require(base.get("episode") == episode, "BASE_EPISODE_MISMATCH")
    tasks = base.get("tasks") or []
    by_key = {t.get("task_key"): t for t in tasks}
    require(bool(tasks) and len(by_key) == len(tasks), "BASE_TASKS_INVALID")
    require(all(t.get("episode") == episode and t.get("source_script_sha256") == contract_sha
                for t in tasks), "BASE_CONTRACT_MISMATCH")
    repairs = plan.get("repairs") or []
    keys = [r.get("task_key") for r in repairs]
    require(bool(repairs) and len(set(keys)) == len(keys) and set(keys) <= set(by_key),
            "SELECTED_TASKS_INVALID")
    result = copy.deepcopy(base)
    result["s5_execution_repair"] = {"path": str(plan_path), "sha256": sha(plan_path),
                                     "repair_id": plan["repair_id"],
                                     "contract_path": str(contract_path.resolve()),
                                     "manifest_path": str(manifest_path.resolve()),
                                     "keyframe_dir": str(keyframe_dir.resolve()),
                                     "harvest_status_path": str(harvest_status_path.resolve())}
    changed = {t["task_key"]: t for t in result["tasks"]}
    completed, resume, new = [], [], []
    current_harvest = read(harvest_status_path) if harvest_status_path.is_file() else {}
    for repair in repairs:
        key = repair["task_key"]
        task = by_key[key]
        require(task.get("tool_type") == "image_generation"
                and task.get("image_purpose") == "SHOT_KEYFRAME", "NOT_KEYFRAME_IMAGE_TASK")
        require(repair.get("shot_id") == task.get("shot_id")
                and repair.get("video_unit_id") == task.get("video_unit_id"), "TASK_SCOPE_MISMATCH")
        require(bool(str(repair.get("material_change") or "").strip()), "MATERIAL_CHANGE_REQUIRED")
        old_prompt = bound(repair.get("old_prompt") or {}, "OLD_PROMPT")
        new_prompt = bound(repair.get("new_prompt") or {}, "NEW_PROMPT")
        require(sha(old_prompt) == task.get("prompt_sha256"), "ORIGINAL_PROMPT_MISMATCH")
        require(new_prompt != old_prompt and sha(new_prompt) != sha(old_prompt), "PROMPT_NOT_REDESIGNED")
        image = bound(repair.get("old_image") or {}, "OLD_IMAGE")
        image_sha = sha(image)
        filename = Path(str((task.get("output_contract") or {}).get("expected_output_path") or ""))
        destination = (filename if filename.is_absolute() else keyframe_dir / filename).resolve()
        require(bool(filename.name) and destination.parent == keyframe_dir.resolve(), "OUTPUT_NAME_INVALID")
        require(image != destination, "ARCHIVED_OLD_IMAGE_REQUIRED")
        evidence = failure_evidence(repair.get("failed_review") or {}, task, image_sha, destination)
        old_fp = submission_fingerprint(task)
        old_tx_path = transaction_path(transaction_dir, task)
        require(old_tx_path.is_file(), "ORIGINAL_TRANSACTION_MISSING")
        old_tx = read(old_tx_path)
        require(old_tx.get("task_key") == key and old_tx.get("submission_fingerprint") == old_fp
                and old_tx.get("prompt_sha256") == task["prompt_sha256"]
                and old_tx.get("state") == "SUBMITTED_TASK_ID_BOUND" and bool(old_tx.get("task_id")),
                "ORIGINAL_TRANSACTION_INVALID")
        source_harvest = (read(bound(repair["prior_harvest_report"], "ITEM_PRIOR_HARVEST"))
                          if repair.get("prior_harvest_report") else prior_harvest)
        produced = [r for r in source_harvest.get("results", []) if r.get("task_key") == key
                    and r.get("task_id") == old_tx["task_id"] and r.get("sha256") == image_sha
                    and r.get("remote_status") == "completed"]
        require(len(produced) == 1, "ORIGINAL_IMAGE_TASK_BINDING_MISMATCH")
        target = changed[key]
        target["prompt_file"], target["prompt_sha256"] = str(new_prompt), sha(new_prompt)
        # A review of the original request cannot authorise redesigned bytes.
        target.pop("reviewed_request_sha256", None)
        target.pop("request_review_receipt", None)
        review_ref = repair.get("request_review_receipt")
        if review_ref is not None:
            try:
                from tools.provider_request_digest import task_request_digest
            except ModuleNotFoundError:
                from provider_request_digest import task_request_digest
            receipt_path = bound(review_ref, "REQUEST_REVIEW")
            receipt = read(receipt_path)
            require(receipt.get("schema") == "qingshan.provider_request_review.v1"
                    and receipt.get("task_key") == key and receipt.get("episode") == episode
                    and receipt.get("verdict") == "PASS", "REQUEST_REVIEW_INVALID")
            require(all(isinstance(receipt.get(f), str) and receipt[f].strip()
                        for f in ("reviewer", "review_method", "reviewed_at", "observation")),
                    "REQUEST_REVIEW_METADATA_MISSING")
            evidence_rows = receipt.get("evidence")
            require(isinstance(evidence_rows, list) and bool(evidence_rows),
                    "REQUEST_REVIEW_EVIDENCE_MISSING")
            for evidence_ref in evidence_rows:
                bound(evidence_ref, "REQUEST_REVIEW_EVIDENCE")
            engine_root = transaction_dir.parents[3]
            references = [Path(p) if Path(p).is_absolute() else engine_root / p
                          for p in target.get("reference_images") or []]
            digest = task_request_digest(target, prompt_text=new_prompt.read_text(encoding="utf-8"),
                                         reference_paths=references)["request_sha256"]
            require(receipt.get("request_sha256") == digest, "REQUEST_CHANGED_SINCE_REVIEW")
            target["reviewed_request_sha256"] = digest
            target["request_review_receipt"] = {**review_ref, "reviewer": receipt["reviewer"]}
        if "scene_state_projection_ref" in repair:
            # A reviewed excerpt changes only the execution prompt's scene
            # projection, never the sealed source. Re-read on every prepare,
            # including the submitter boundary, rather than trusting a marker.
            try:
                from tools.keyframe_entry_scene_projection import validate_projection
            except ModuleNotFoundError:
                from keyframe_entry_scene_projection import validate_projection
            projection_ref = repair["scene_state_projection_ref"]
            require(isinstance(projection_ref, dict), "SCENE_PROJECTION_REF_INVALID")
            projection = read(bound(projection_ref, "SCENE_PROJECTION"))
            contract = read(contract_path)
            require(contract.get("episode") == episode and projection.get("episode") == episode,
                    "SCENE_PROJECTION_EPISODE_MISMATCH")
            require(projection.get("contract_sha256") == contract_sha,
                    "SCENE_PROJECTION_CONTRACT_MISMATCH")
            shots = [s for s in contract.get("shots", []) if s.get("shot_id") == task["shot_id"]]
            require(len(shots) == 1, "SCENE_PROJECTION_SHOT_MISSING_OR_DUPLICATE")
            shot = shots[0]
            scenes = [s for s in contract.get("scene_states", [])
                      if s.get("scene_id") == shot.get("scene_id")]
            require(len(scenes) == 1, "SCENE_PROJECTION_SCENE_MISSING_OR_DUPLICATE")
            validate_projection(projection_ref, shot=shot, scene=scenes[0],
                                prompt_text=new_prompt.read_text(encoding="utf-8"))
            target["scene_state_projection_ref"] = copy.deepcopy(projection_ref)
        new_fp = submission_fingerprint(target)
        history = []
        current_tx = None
        for path in sorted(transaction_dir.glob(key + "__*.json")):
            tx = read(path)
            require(tx.get("task_key") == key and bool(tx.get("submission_fingerprint")),
                    "TRANSACTION_HISTORY_INVALID")
            require(path.name == f"{key}__{tx['submission_fingerprint'][:16]}.json",
                    "TRANSACTION_FILENAME_MISMATCH")
            if tx["submission_fingerprint"] == new_fp:
                require(current_tx is None and tx.get("prompt_sha256") == target["prompt_sha256"],
                        "CURRENT_TRANSACTION_BINDING_MISMATCH")
                current_tx = tx
            else:
                require(tx.get("state") in {"SUBMITTED_TASK_ID_BOUND", "NOT_CHARGED_RETRYABLE"},
                        "UNRESOLVED_PRIOR_TRANSACTION")
                if tx.get("state") == "SUBMITTED_TASK_ID_BOUND":
                    require(bool(tx.get("task_id")) and bool(tx.get("prompt_sha256")), "HISTORY_TASK_ID_MISSING")
                    history.append(tx)
        require(len({h["submission_fingerprint"] for h in history}) == len(history), "DUPLICATE_HISTORY")
        prior_prompts = list(task.get("prior_prompt_sha256") or [])
        for h in history:
            if h["prompt_sha256"] not in prior_prompts:
                prior_prompts.append(h["prompt_sha256"])
        attempt = max(int(task.get("retry_attempt") or 1), len(history)) + 1
        require(target["prompt_sha256"] not in prior_prompts, "PROMPT_ALREADY_ATTEMPTED")
        target.update(retry_attempt=attempt, creative_attempt_ordinal=attempt,
                      media_type="IMAGE",
                      # Explicit replacement of validated bound transactions,
                      # not permission to erase history or evade retry limits.
                      supersedes_submission_fingerprints=[h["submission_fingerprint"] for h in history],
                      prior_prompt_sha256=prior_prompts,
                      failure_memory=[evidence], material_change_from_prior_attempt=repair["material_change"],
                      no_further_automatic_retry=True,
                      s5_execution_repair=copy.deepcopy(result["s5_execution_repair"]))
        require(attempt <= max_creative_attempts(target), "RETRY_CAP_EXCEEDED")
        require(not validate_submission_attempt(target), "RETRY_CONTRACT_INVALID")
        # A sibling may have recorded INTENT between batch validation and this
        # worker's POST. Its in-flight state is not a failure of this task. A
        # whole-stage resume still checks every selected transaction below.
        if at_submit_task_key is not None and key != at_submit_task_key:
            continue
        current_sha = sha(destination) if destination.is_file() else None
        if current_tx:
            require(current_tx.get("state") in {"SUBMITTED_TASK_ID_BOUND", "NOT_CHARGED_RETRYABLE"},
                    "CURRENT_TRANSACTION_UNRESOLVED")
        bound_current = bool(current_tx and current_tx.get("state") == "SUBMITTED_TASK_ID_BOUND"
                             and current_tx.get("task_id"))
        downloaded = [r for r in current_harvest.get("results", [])
                      if r.get("task_key") == key and bound_current
                      and r.get("task_id") == current_tx["task_id"]
                      and r.get("remote_status") == "completed" and r.get("sha256") == current_sha]
        if current_sha and len(downloaded) == 1:
            completed.append(key)
        elif current_sha != image_sha:
            require(False, "CURRENT_IMAGE_CHANGED_WITHOUT_BOUND_REPAIR")
        elif bound_current:
            resume.append(key)
        else:
            new.append(key)

    # A rerun must see either the exact original snapshot or this exact overlay.
    # Unknown changes (including another plan or reference/model changes) fail
    # closed rather than being overwritten by stale preparation.
    current = read(manifest_path)
    require(current == base or current == result, "CURRENT_MANIFEST_DRIFT")
    return result, {"status": "BOUND_NOT_AUTHORIZED", "plan": result["s5_execution_repair"],
                    "selected_task_keys": keys, "completed_task_keys": completed,
                    "resume_task_keys": resume, "new_submission_task_keys": new,
                    # Keep the selected repair cohort in a partial harvest:
                    # already-bound rows recover without POST. Otherwise a
                    # subset harvest would overwrite completion evidence for
                    # an earlier completed member. An entirely completed cohort
                    # does not submit or harvest at all.
                    "execution_task_keys": keys if resume or new else [],
                    "unchanged_sibling_task_keys": [k for k in by_key if k not in set(keys)]}


def validate_execution_task(task: dict, engine_root: Path) -> None:
    """Recheck at the submitter boundary; no metadata-only repair permission."""
    marker = task.get("s5_execution_repair")
    if marker is None:
        return
    require(isinstance(marker, dict), "MARKER_INVALID")
    plan_path = bound(marker, "PLAN")
    for field in ("contract_path", "manifest_path", "keyframe_dir", "harvest_status_path"):
        require(Path(str(marker.get(field) or "")).is_absolute(), "MARKER_PATH_INVALID:" + field)
    episode = str(task.get("episode") or "")
    manifest, _ = prepare(
        plan_path, episode=episode, contract_path=Path(marker["contract_path"]),
        manifest_path=Path(marker["manifest_path"]), keyframe_dir=Path(marker["keyframe_dir"]),
        transaction_dir=engine_root / "workflow/tasks/giggle_submit_transactions" / episode,
        harvest_status_path=Path(marker["harvest_status_path"]),
        at_submit_task_key=task.get("task_key"))
    matches = [t for t in manifest["tasks"] if t.get("task_key") == task.get("task_key")]
    require(len(matches) == 1 and matches[0].get("s5_execution_repair") == marker,
            "TASK_NOT_SELECTED_IN_PLAN")
    # Only the established D-11 materialiser may add these payment fields.
    # Their authority is independently checked by the existing submitter.
    d11_fields = {"status", "provider_post_allowed", "maximum_new_submissions", "authorization_ref", "blocking_note"}
    require({k: v for k, v in task.items() if k not in d11_fields}
            == {k: v for k, v in matches[0].items() if k not in d11_fields},
            "EXECUTION_TASK_DRIFT")
