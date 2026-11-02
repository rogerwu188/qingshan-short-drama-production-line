"""Narrow, revocable admission of reviewed non-plot P2, not a QA PASS.

Opt-in: NALU_MINOR_COMPOSITION_POLICY_RECEIPT names a separately authored
policy receipt. Its source is a real delegation receipt, NOT per-image owner
approval. Both original STRICT questionnaires/answers, media and objective Q1
evidence are re-read on every consumption. Nothing here edits those facts,
creates authority, changes STRICT/WEAK, authorises payment or writes a file.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
from typing import Any

ENV = "NALU_MINOR_COMPOSITION_POLICY_RECEIPT"
SCHEMA = "qingshan.minor_composition_standing_policy.v1"
NON_PLOT_SCHEMA = "qingshan.reviewed_non_plot_p2_standing_policy.v1"
ADMISSION_SCHEMA = "qingshan.minor_composition_policy_admission.v1"
NON_PLOT_ADMISSION_SCHEMA = "qingshan.reviewed_non_plot_p2_policy_admission.v1"
ADMITTED = "ADMITTED_BY_STANDING_POLICY"
AUTHORITY = "DELEGATED_PRODUCTION_JUDGMENT"
CAMERA_Q1 = "camera_framing_and_axis_match"
CAMERA_SFE = "camera_start_framing_match"
# Exact synonyms in existing pixel reviews, not additional defect classes.
CODES = {"SHOT_SIZE_TOO_WIDE", "FRAMING_WIDER_THAN_AUTHORED_MCU",
         "EYELINE_NEAR_LENS", "EYELINE_NEAR_CAMERA"}
SFE_BLOCKERS = {"VLM_REVIEW_REJECT", "CAMERA_START_FRAMING_NOT_VERIFIED"}
ID_GATE = "CHARACTER-IDENTITY-ADMISSION"
PERIOD_GATE = "PERIOD-ANACHRONISM-LOCK"
ACTION_GATE = "ACTION-SHOT-DESIGN-AND-STATE-HANDOFF"
SCENE_GATE = "SCENE-AUTHORITY-LOCK"
GATES = {ID_GATE, PERIOD_GATE, ACTION_GATE, SCENE_GATE}
CAST_Q1 = "cast_exactly_as_declared"
IDENTITY_Q1 = "each_visible_character_identity_recognisable"
INCIDENTAL_CODES = {"UNDECLARED_FOREGROUND_PERSON", "OFFSCREEN_LISTENER_INTRUDES",
                    "EXTRA_FOREGROUND_PARTIAL_PERSON", "UNDECLARED_VISIBLE_PERSON"}
# These are reviewed defect *classes*, not generic permission for other P2.
NON_PLOT_QUESTIONS = {
    **{code: {CAMERA_Q1} for code in CODES},
    **{code: {CAST_Q1, IDENTITY_Q1, CAMERA_Q1} for code in INCIDENTAL_CODES},
    "GROUND_WEATHER_MISMATCH": {"lighting_palette_and_time_match"},
    "ROBE_DAMAGE_LOCATION_DRIFT": {"wardrobe_matches_bible"},
}
VIDEO_RECHECKS = {"DECLARED_CAST_IDENTITY", "NO_NEW_STORY_ROLE_OR_DIALOGUE",
                  "AUTHORED_ACTION_AND_DIALOGUE", "ADJACENT_CONTINUITY"}
REQUIRED_QUESTIONS = {
    "keyframe": {"shows_entry_state_only", "cast_exactly_as_declared", "screen_slots_and_depth_planes_match",
                 "props_exactly_as_declared", "space_anchors_match", CAMERA_Q1,
                 "lighting_palette_and_time_match", "wardrobe_matches_bible",
                 "no_anachronism_from_closed_set", "no_burned_in_text_or_subtitle",
                 "each_visible_character_identity_recognisable", "action_role_topology_readable",
                 "no_freeze_reset_or_replay_cue", "no_p0_defect_present"},
    "start_frame": {"entry_state_only", CAMERA_SFE, "space_match", "empty_establishing_frame",
                    "all_required_characters_visible", "all_required_props_visible"},
}


def _require(value: Any, reason: str) -> None:
    if not value:
        raise ValueError("MINOR_COMPOSITION_POLICY:" + reason)


def file_ref(path: Path) -> dict[str, str]:
    # Preserve the review's absolute locator (a runtime may intentionally use
    # symlinked storage). The bytes, not a rewritten path spelling, are bound.
    path = path.absolute()
    return {"path": str(path), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}


def _read(ref: Any) -> dict[str, Any]:
    _require(isinstance(ref, dict), "REFERENCE_MISSING")
    path = Path(str(ref.get("path") or ""))
    _require(path.is_absolute() and path.is_file(), "REFERENCE_MISSING_OR_RELATIVE")
    _require(file_ref(path)["sha256"] == ref.get("sha256"), "REFERENCE_SHA_MISMATCH")
    value = json.loads(path.read_text(encoding="utf-8"))
    _require(isinstance(value, dict), "REFERENCE_NOT_OBJECT")
    return value


def _one(rows: Any, key: str, value: str) -> dict[str, Any]:
    matches = [row for row in rows or [] if isinstance(row, dict) and row.get(key) == value]
    _require(len(matches) == 1, "ITEM_MISSING_OR_DUPLICATED:" + value)
    return matches[0]


def _submitted_matches(binding: dict[str, Any], submitted: dict[str, Any],
                       item: dict[str, Any], req: dict[str, Any], ans: dict[str, Any],
                       kind: str, episode: str, *, allow_sfe_p2: bool = False) -> None:
    """Compare immutable review inputs, without re-entering policy validation."""
    validation = submitted.get("validation") or {}
    _require(validation.get("status") == "PASS" and not validation.get("failures")
             and not validation.get("failure_count")
             and submitted.get("episode") == episode and submitted.get("kind") == kind,
             "SUBMITTED_QA_NOT_VALIDATED")
    for field, key in (("request_path", "request"), ("answers_path", "answers")):
        _require(submitted.get(field) == binding[key]["path"]
                 and submitted.get(field.replace("_path", "_sha256")) == binding[key]["sha256"],
                 "SUBMITTED_QA_REFERENCE_MISMATCH")
    verdicts = {"REJECT", "PASS_WITH_P2"} if allow_sfe_p2 and kind == "start_frame" else {"REJECT"}
    _require(item.get("item_id") == ans.get("item_id") and item.get("request_item") == req
             and item.get("verdict") in verdicts and not item.get("validation_failures"),
             "SUBMITTED_ITEM_MISMATCH")
    for key in ("answers", "observed", "defects", "observation"):
        _require(item.get(key) == ans.get(key), "SUBMITTED_" + key.upper() + "_MISMATCH")


def _review(binding: dict[str, Any], kind: str, episode: str, unit: str,
            asset: dict[str, str], non_plot: dict[str, Any] | None = None
            ) -> tuple[dict[str, Any], dict[str, Any]]:
    request, answers = _read(binding.get("request")), _read(binding.get("answers"))
    _require(request.get("episode") == episode and request.get("kind") == kind, "QA_SCOPE_MISMATCH")
    _require(answers.get("request_sha256") == binding["request"]["sha256"], "ANSWERS_REQUEST_SHA_MISMATCH")
    req = _one(request.get("items"), "unit_id", unit)
    ans = _one(answers.get("items"), "item_id", req.get("item_id"))
    _require(ans.get("unit_id", unit) == unit, "QA_UNIT_MISMATCH")
    role = "KEYFRAME" if kind == "keyframe" else "START_FRAME_KEYFRAME"
    media = _one(req.get("media"), "role", role)
    _require(all(media.get(k) == asset[k] for k in ("path", "sha256")), "QA_MEDIA_MISMATCH")
    _require(asset["path"] in (ans.get("media_reviewed") or []), "MEDIA_NOT_REVIEWED")
    if "media_sha256" in ans:
        # An explicit empty, malformed or mismatched declaration never falls back.
        reviewed = _one(ans.get("media_sha256"), "path", asset["path"])
        _require(reviewed.get("sha256") == asset["sha256"], "REVIEWED_MEDIA_SHA_MISMATCH")
    else:
        # Older valid answers bind media through the formally submitted request.
        # Require that separately SHA-bound receipt, exact original inputs/items,
        # and the current image bytes. Never amend answers or manufacture a PASS.
        submitted = _read(binding.get("submitted"))
        _require(submitted.get("schema") == "nalu.vlm_review_submitted.v1", "SUBMITTED_SCHEMA_INVALID")
        item = _one(submitted.get("items"), "item_id", ans.get("item_id"))
        _submitted_matches(binding, submitted, item, req, ans, kind, episode, allow_sfe_p2=non_plot is not None)
        path = Path(asset["path"])
        _require(path.is_absolute() and path.is_file(), "MEDIA_MISSING_OR_RELATIVE")
        _require(file_ref(path) == asset, "MEDIA_SHA_MISMATCH")
    qa = ans.get("answers") or {}
    questionnaire = request.get("questionnaire") or {}
    _require(REQUIRED_QUESTIONS[kind] <= set(questionnaire) and set(qa) == set(questionnaire), "QUESTIONS_INCOMPLETE")
    camera = CAMERA_Q1 if kind == "keyframe" else CAMERA_SFE
    if non_plot is not None:
        _review_non_plot(binding, req, ans, kind, non_plot)
    else:
        _require(qa.get(camera) == ("FAIL" if kind == "keyframe" else "NO"), "NOT_CAMERA_FAILURE")
    for key, answer in qa.items():
        _require(answer in (questionnaire[key].get("enum") or []), "ANSWER_ENUM_INVALID:" + key)
        if non_plot is not None:
            continue  # Exact permitted failures are checked, not erased, above.
        if key == camera:
            continue
        if kind == "start_frame" and key == "empty_establishing_frame":
            _require(answer in {"YES", "NO"}, "EMPTY_FRAME_UNCERTAIN")
        else:
            _require(answer in {"PASS", "YES", "NOT_APPLICABLE"}, "OTHER_QUESTION_NOT_PASS:" + key)
    defects = ans.get("defects") or []
    _require(bool(defects), "P2_CLASSIFICATION_MISSING")
    for defect in ([] if non_plot is not None else defects):
        _require(defect.get("severity") == "P2" and defect.get("code") in CODES,
                 "DEFECT_OUTSIDE_CAMERA_P2")
        _require(not defect.get("question_ids") or set(defect["question_ids"]) <= {camera},
                 "DEFECT_OTHER_QUESTION")
    if kind == "start_frame":
        expected, observed = req.get("expectations") or {}, ans.get("observed") or {}
        for wanted, seen in (("required_visible_characters", "observed_visible_characters"),
                             ("required_visible_props", "observed_visible_props"),
                             ("required_space_anchors", "observed_space_anchors")):
            _require(set(expected.get(wanted) or []) <= set(observed.get(seen) or []), "OBSERVATION_GAP:" + wanted)
        if expected.get("required_visible_characters"):
            _require(qa.get("empty_establishing_frame") == "NO", "CAST_REQUIRED_IN_EMPTY_FRAME")
    expected_chars = set((req.get("expectations") or {}).get("required_visible_characters") or [])
    extras = {r["observed_label"] for r in non_plot["incidental_presence"]} if non_plot is not None else set()
    _require(set((ans.get("observed") or {}).get("observed_visible_characters") or []) == expected_chars | extras,
             "CAST_OBSERVATION_NOT_EXACT")
    return req, ans


def _review_non_plot(binding: dict[str, Any], req: dict[str, Any], ans: dict[str, Any],
                     kind: str, review: dict[str, Any]) -> None:
    """A separately authored observation classifies every original defect/failure.

    No text inference: unknown people stay UNVERIFIED. This proof only concerns
    this still; their future video behaviour is explicitly not yet verified.
    """
    classification = binding.get("non_plot_classification") or {}
    _require(bool(str(classification.get("observed_facts") or "").strip()), "PIXEL_OBSERVATION_MISSING")
    accepted = classification.get("accepted_defects") or []
    defects = ans.get("defects") or []
    codes = [d.get("code") for d in defects]
    _require(bool(codes) and len(set(codes)) == len(codes)
             and len(accepted) == len(codes) and {d.get("code") for d in accepted} == set(codes),
             "DEFECT_CLASSIFICATION_NOT_EXACT")
    qa = ans["answers"]
    covered: set[str] = set()
    for defect in defects:
        code = defect.get("code")
        classification = _one(accepted, "code", code)
        _require(defect.get("severity") == "P2" and classification.get("severity") == "P2"
                 and code in NON_PLOT_QUESTIONS, "DEFECT_OUTSIDE_REVIEWED_NON_PLOT_P2")
        _require(bool(str(classification.get("non_plot_impact_reason") or "").strip()), "NON_PLOT_REASON_MISSING")
        allowed = NON_PLOT_QUESTIONS[code] if kind == "keyframe" else (
            {CAMERA_SFE} if CAMERA_Q1 in NON_PLOT_QUESTIONS[code] else set())
        questions = set(classification.get("covered_questions") or [])
        _require(questions <= allowed and set(defect.get("question_ids") or []) <= allowed,
                 "DEFECT_OTHER_QUESTION")
        covered |= questions
    failures = {k for k, v in qa.items() if v not in {"PASS", "YES", "NOT_APPLICABLE"}
                and k != "empty_establishing_frame"}
    _require(failures == covered, "FAILURE_COVERAGE_NOT_EXACT")
    if kind == "keyframe":
        _require(qa.get(CAST_Q1) == "FAIL" and qa.get(IDENTITY_Q1) == "UNCERTAIN",
                 "NOT_INCIDENTAL_IDENTITY_UNCERTAINTY")
        _require(all(v == "FAIL" for k, v in qa.items() if k in failures - {IDENTITY_Q1}),
                 "UNKNOWN_NON_PLOT_FAILURE")
    else:
        _require(qa.get("empty_establishing_frame") == "NO"
                 and qa.get("entry_state_only") == "PASS" and qa.get("space_match") == "YES"
                 and qa.get("all_required_characters_visible") == "PASS"
                 and failures <= {CAMERA_SFE} and qa.get(CAMERA_SFE) in {"YES", "NO"}, "SFE_OTHER_GAP")
    expected = req.get("expectations") or {}
    subjects = review["declared_subjects"]
    _require({s["character"] for s in subjects} == set(expected.get("required_visible_characters") or []),
             "DECLARED_SUBJECT_SCOPE_MISMATCH")
    # Existing SFE requests declare names, not IDs. Their exact shot is bound
    # to the same source contract; Q1 must still carry all measurable IDs.
    if kind == "keyframe" or "required_visible_character_ids" in expected:
        _require({s["character_id"] for s in subjects} == set(expected.get("required_visible_character_ids") or []),
                 "DECLARED_SUBJECT_ID_SCOPE_MISMATCH")
    incidental = review["incidental_presence"]
    _require(bool(set(codes) & INCIDENTAL_CODES), "INCIDENTAL_CLASSIFICATION_MISSING")
    for person in incidental:
        background = person["visibility"] == "BACKGROUND_EXTRA"
        _require(("UNDECLARED_VISIBLE_PERSON" in codes) if background else bool(set(codes) & (
            INCIDENTAL_CODES - {"UNDECLARED_VISIBLE_PERSON"})), "INCIDENTAL_CLASS_MISMATCH")


def _non_plot_review(row: dict[str, Any], episode: str, asset: dict[str, str]) -> dict[str, Any]:
    review = row.get("non_plot_review") or {}
    _require(bool(review.get("reviewed_by")) and review.get("human_viewed_asset") is False
             and review.get("asset_sha256") == asset["sha256"], "NON_PLOT_REVIEWER_OR_MEDIA_MISSING")
    _require(review.get("future_video_behavior_verified") is False
             and VIDEO_RECHECKS <= set(review.get("must_recheck_in_video") or []), "VIDEO_NOT_YET_VERIFIED")
    subjects = review.get("declared_subjects") or []
    _require(bool(subjects) and len({s.get("character_id") for s in subjects}) == len(subjects),
             "DECLARED_SUBJECTS_MISSING_OR_DUPLICATE")
    for subject in subjects:
        _require(bool(subject.get("character_id")) and bool(subject.get("character"))
                 and subject.get("face_observed") is True
                 and subject.get("identity_measurement_decision") == "PASS", "DECLARED_SUBJECT_NOT_VERIFIED")
    contract = _read(review.get("source_contract"))
    _require(contract.get("episode") == episode, "SOURCE_CONTRACT_EPISODE_MISMATCH")
    shot = _one(contract.get("shots"), "shot_id", review.get("source_contract_shot_id"))
    cast = [r for r in (shot.get("prompt_spec") or {}).get("cast") or []
            if r.get("first_frame_visible") is not False and r.get("face_visibility") != "OFFSCREEN_VOICE_ONLY"]
    _require({(s["character_id"], s["character"]) for s in subjects}
             == {(c.get("character_id"), c.get("character")) for c in cast}, "SOURCE_CONTRACT_CAST_MISMATCH")
    for kind in ("keyframe", "start_frame"):
        request = _read((row.get(kind) or {}).get("request"))
        req = _one(request.get("items"), "unit_id", row["unit_id"])
        _require(req.get("shot_id") == shot["shot_id"], "SOURCE_CONTRACT_SHOT_MISMATCH")
        submitted = _read((row.get(kind) or {}).get("submitted"))
        ans = _one(_read(row[kind].get("answers")).get("items"), "item_id", req.get("item_id"))
        item = _one(submitted.get("items"), "item_id", req.get("item_id"))
        _require(submitted.get("schema") == "nalu.vlm_review_submitted.v1", "SUBMITTED_SCHEMA_INVALID")
        _submitted_matches(row[kind], submitted, item, req, ans, kind, episode, allow_sfe_p2=True)
    incidental = review.get("incidental_presence") or []
    _require(bool(incidental) and len({p.get("observed_label") for p in incidental}) == len(incidental),
             "INCIDENTAL_OBSERVATIONS_MISSING_OR_DUPLICATE")
    for person in incidental:
        _require(str(person.get("observed_label") or "").startswith("UNDECLARED:")
                 and person.get("visibility") in {"SHOULDER_ONLY", "BACK_OF_HEAD", "BLURRED_PARTIAL_HEAD", "BACKGROUND_EXTRA"}
                 and bool(person.get("region")) and bool(person.get("actual_pixels_observed"))
                 and person.get("named_identity") == "UNVERIFIED"
                 and person.get("story_role") == "NON_PLOT"
                 and person.get("speech_and_action") == "NOT_VERIFIED_IN_STILL",
                 "INCIDENTAL_NOT_REVIEWED_NON_PLOT_PRESENCE")
    return review


def _policy(ref: dict[str, str], episode: str, unit: str,
            asset: dict[str, str]) -> tuple[dict[str, Any], dict[str, Any]]:
    policy = _read(ref)
    _require(policy.get("schema") in {SCHEMA, NON_PLOT_SCHEMA} and policy.get("status") == "ACTIVE", "POLICY_INACTIVE")
    _require(policy.get("episode") == episode and policy.get("authority_type") == AUTHORITY,
             "POLICY_SCOPE_OR_AUTHORITY_INVALID")
    _require(policy.get("human_viewed_asset") is False, "NOT_A_HUMAN_ASSET_APPROVAL")
    source_ref = policy.get("source_receipt")
    source = _read(source_ref)
    _require(source.get("schema") == "storyclaw.asset_plan_confirmation_receipt.v1"
             and source.get("status") == "CONFIRMED", "DELEGATION_SOURCE_INVALID")
    _require(source.get("episode") == episode and bool(policy.get("issuer"))
             and source.get("line_owner_id") == policy["issuer"], "DELEGATION_SOURCE_SCOPE_MISMATCH")
    for key in ("verbatim", "message_or_event_id"):
        _require(bool(source_ref.get(key)) and source_ref[key] == source.get(key), "DELEGATION_SOURCE_" + key.upper())
    # The policy is explicitly derived by an agent; the asset-plan confirmation
    # itself is never relabelled as a visual waiver or as a new owner message.
    _require(policy.get("source_is_delegation_not_visual_approval") is True,
             "DELEGATION_MISREPRESENTED_AS_VISUAL_APPROVAL")
    row = _one(policy.get("items"), "unit_id", unit)
    _require(row.get("asset") == asset and row.get("non_plot_impact") is True, "ASSET_OR_NON_PLOT_SCOPE_INVALID")
    _require(file_ref(Path(asset["path"])) == asset, "MEDIA_SHA_MISMATCH")
    non_plot = _non_plot_review(row, episode, asset) if policy["schema"] == NON_PLOT_SCHEMA else None
    for kind in ("keyframe", "start_frame"):
        _review(row.get(kind) or {}, kind, episode, unit, asset, non_plot)
    return policy, row


def _objective(refs: list[dict[str, Any]], episode: str, unit: str,
               asset: dict[str, str], non_plot_row: dict[str, Any] | None = None) -> None:
    _require(len(refs) == 4 and {r.get("gate_id") for r in refs} == GATES, "Q1_GATES_INCOMPLETE")
    for ref in refs:
        payload = _read(ref)
        gate = ref["gate_id"]
        _require(payload.get("gate_id") == gate and payload.get("episode") == episode
                 and payload.get("unit_id") == unit
                 and payload.get("reviewed_asset_sha256") == asset["sha256"], "Q1_EVIDENCE_SCOPE_MISMATCH")
        verification = payload.get("objective_verification") or {}
        if non_plot_row is not None and gate != PERIOD_GATE:
            _non_plot_objective(payload, gate, non_plot_row, asset)
            continue
        if gate in {ID_GATE, PERIOD_GATE}:
            _require(payload.get("status") == "PASS_ORIGINAL_RESOLUTION"
                     and verification.get("decision") == "PASS" and not verification.get("failures"),
                     "OBJECTIVE_GATE_NOT_PASS:" + gate)
        if gate == ID_GATE:
            _require(verification.get("method") in {"INSIGHTFACE_COSINE_V1", "STRUCTURED_NO_VISIBLE_CHARACTER_V1"},
                     "IDENTITY_NOT_OBJECTIVELY_VERIFIED")
            decisions = verification.get("decisions") or []
            if verification.get("canonical_characters"):
                _require(bool(decisions), "IDENTITY_MEASUREMENTS_MISSING")
            for decision in decisions:
                _require(decision.get("decision") == "PASS"
                         and decision.get("engine_decision", "PASS") == "PASS", "IDENTITY_MACHINE_NOT_PASS")
            if verification.get("method") == "INSIGHTFACE_COSINE_V1":
                _require(bool(decisions), "IDENTITY_MEASUREMENTS_MISSING")
                _read({"path": verification.get("engine_report"),
                       "sha256": verification.get("engine_report_sha256")})
        if gate == PERIOD_GATE:
            _require(verification.get("method") == "CLOSED_SET_ANACHRONISM_OCR_V1", "PERIOD_METHOD_INVALID")
            _read({"path": verification.get("ocr_report"), "sha256": verification.get("ocr_report_sha256")})
        if gate in {ID_GATE, PERIOD_GATE}:
            checks = verification.get("checks") or []
            _require(bool(checks) and all(c.get("answer") == "PASS" for c in checks),
                     "OBJECTIVE_CHECK_NOT_PASS:" + gate)
        if gate == ACTION_GATE:
            _require(verification.get("decision") == "FAIL"
                     and set(verification.get("failures") or []) == {CAMERA_Q1}, "ACTION_HAS_OTHER_FAILURE")
        if gate in {ACTION_GATE, SCENE_GATE}:
            _require(payload.get("status") == "FAIL_NOT_ADMITTED", "ORIGINAL_CAMERA_FAILURE_NOT_PRESERVED")


def _non_plot_objective(payload: dict[str, Any], gate: str, row: dict[str, Any],
                        asset: dict[str, str]) -> None:
    """The overall identity FAIL is retained; only declared faces have PASS proof."""
    qa_item = _one(_read(row["keyframe"]["answers"])["items"], "item_id",
                   row["non_plot_review"]["source_contract_shot_id"])
    qa = qa_item["answers"]
    question_sets = {
        ID_GATE: {CAST_Q1, IDENTITY_Q1},
        ACTION_GATE: {"shows_entry_state_only", CAST_Q1, "screen_slots_and_depth_planes_match",
                      "props_exactly_as_declared", CAMERA_Q1, "wardrobe_matches_bible",
                      "action_role_topology_readable", "no_freeze_reset_or_replay_cue", "creature_locomotion_matches_card"},
        SCENE_GATE: {"space_anchors_match", CAMERA_Q1, "lighting_palette_and_time_match"},
    }
    expected_failures = {k for k in question_sets[gate] & qa.keys()
                         if qa[k] not in {"PASS", "YES", "NOT_APPLICABLE"}}
    _require(payload.get("status") == ("FAIL_NOT_ADMITTED" if expected_failures else "PASS_ORIGINAL_RESOLUTION"),
             "ORIGINAL_NON_PLOT_RESULT_NOT_PRESERVED")
    if gate == SCENE_GATE:
        # Scene evidence has no objective_verification; the bound Q1 checks are
        # its source. Entry/space/time failures outside the named P2 were denied above.
        _require(not payload.get("objective_verification"), "UNKNOWN_SCENE_VERIFICATION")
        return
    verification = payload.get("objective_verification") or {}
    _require(verification.get("decision") == ("FAIL" if expected_failures else "PASS")
             and set(verification.get("failures") or []) == expected_failures, "UNCLASSIFIED_OBJECTIVE_FAILURE")
    checks = verification.get("checks") or []
    _require(len(checks) == len(question_sets[gate] & qa.keys())
             and {c.get("question_id") for c in checks} == question_sets[gate] & qa.keys(), "OBJECTIVE_CHECKS_INCOMPLETE")
    for check in checks:
        answer = qa[check["question_id"]]
        _require(check.get("answer") == ("PASS" if answer in {"PASS", "YES", "NOT_APPLICABLE"} else answer),
                 "OBJECTIVE_CHECK_NOT_ORIGINAL")
    if gate != ID_GATE:
        _require(verification.get("method") == "VLM_STRUCTURED_STATE_QA_V1", "ACTION_METHOD_INVALID")
        return
    _require(verification.get("method") == "INSIGHTFACE_COSINE_V1"
             and verification.get("output_sha256") == asset["sha256"], "IDENTITY_NOT_OBJECTIVELY_VERIFIED")
    subjects = row["non_plot_review"]["declared_subjects"]
    ids = {s["character_id"] for s in subjects}
    decisions = verification.get("decisions") or []
    _require(set(verification.get("canonical_characters") or []) == ids
             and len(decisions) == len(ids) and {d.get("character_id") for d in decisions} == ids,
             "DECLARED_IDENTITY_COVERAGE_INCOMPLETE")
    report = _read({"path": verification.get("engine_report"), "sha256": verification.get("engine_report_sha256")})
    report_verification = report.get("objective_verification") or {}
    _require(report_verification.get("method") == "INSIGHTFACE_COSINE_V1"
             and report_verification.get("pass_threshold") == verification.get("pass_threshold"),
             "IDENTITY_REPORT_METHOD_OR_THRESHOLD_MISMATCH")
    source_id = payload["episode"] + ":STILL:" + qa_item["item_id"]
    measured = [d for d in report_verification.get("decisions") or [] if d.get("source_id") == source_id]
    _require(len(measured) == len(ids) and {d.get("character_id") for d in measured} == ids,
             "IDENTITY_REPORT_COVERAGE_INCOMPLETE")
    for decision in decisions:
        cid = decision["character_id"]
        _require(_one(subjects, "character_id", cid).get("measurement") == decision, "DECLARED_MEASUREMENT_NOT_EXACT")
        source = _one(measured, "character_id", cid)
        scores = source.get("sample_scores") or []
        _require(source.get("decision") == decision.get("decision") == "PASS" and bool(scores)
                 and source.get("aggregate_median") == decision.get("aggregate_median")
                 and scores[0] == decision.get("cosine_vs_locked_plate")
                 and source.get("canonical_view_count") == decision.get("canonical_view_count")
                 and len(scores) == decision.get("sample_frame_count"), "IDENTITY_REPORT_DECISION_MISMATCH")
        score = decision.get("aggregate_median", decision.get("cosine_vs_canonical", decision.get("cosine_vs_locked_plate")))
        threshold = verification.get("pass_threshold")
        _require(isinstance(score, (float, int)) and not isinstance(score, bool) and math.isfinite(score)
                 and isinstance(threshold, (float, int)) and math.isfinite(threshold) and score >= threshold
                 and decision.get("decision") == "PASS" and decision.get("engine_decision", "PASS") == "PASS"
                 and decision.get("output_sha256") == asset["sha256"], "DECLARED_IDENTITY_MACHINE_NOT_PASS")
        crop = Path(str(decision.get("sample_frame_path") or ""))
        _require(crop.is_absolute() and crop.is_file() and file_ref(crop)["sha256"]
                 == decision.get("sample_frame_sha256"), "IDENTITY_CROP_SHA_MISMATCH")


def verify_admission(record: Any, *, episode: str, unit_id: str,
                     asset_sha256: str) -> dict[str, Any]:
    """Revalidate live policy/source/QA/media/evidence; raises on revocation/drift."""
    _require(isinstance(record, dict) and record.get("schema") in {ADMISSION_SCHEMA, NON_PLOT_ADMISSION_SCHEMA}, "ADMISSION_MISSING")
    _require(record.get("status") == ADMITTED and record.get("episode") == episode
             and record.get("unit_id") == unit_id and record.get("human_viewed_asset") is False
             and record.get("original_review_verdict") == "REJECT"
             and record.get("authority_type") == AUTHORITY, "ADMISSION_SCOPE_INVALID")
    asset = record.get("asset") or {}
    _require(bool(asset_sha256) and asset.get("sha256") == asset_sha256, "ADMISSION_MEDIA_MISMATCH")
    policy, row = _policy(record.get("policy_receipt"), episode, unit_id, asset)
    is_non_plot = policy["schema"] == NON_PLOT_SCHEMA
    _require(record["schema"] == (NON_PLOT_ADMISSION_SCHEMA if is_non_plot else ADMISSION_SCHEMA), "POLICY_SCHEMA_MISMATCH")
    if is_non_plot:
        _require(record.get("automatic_paid_regeneration") is False, "POLICY_CANNOT_AUTHORIZE_PAYMENT")
    _objective(record.get("q1_evidence") or [], episode, unit_id, asset, row if is_non_plot else None)
    return record


def assert_submitted_matches(record: dict[str, Any], submitted: dict[str, Any],
                             item: dict[str, Any], kind: str) -> None:
    """A caller cannot mix a genuine policy with different in-memory QA results."""
    policy, row = _policy(record["policy_receipt"], record["episode"], record["unit_id"], record["asset"])
    binding = row[kind]
    req, ans = _review(binding, kind, record["episode"], record["unit_id"], record["asset"],
                       row["non_plot_review"] if policy["schema"] == NON_PLOT_SCHEMA else None)
    _submitted_matches(binding, submitted, item, req, ans, kind, record["episode"],
                       allow_sfe_p2=policy["schema"] == NON_PLOT_SCHEMA)


def create_admission(*, episode: str, unit_id: str, asset: Path,
                     evidence: list[dict[str, Any]], submitted: dict[str, Any],
                     item: dict[str, Any], root: Path) -> dict[str, Any] | None:
    """No config => no new behaviour. Invalid configured policy never grants admission."""
    configured = os.environ.get(ENV)
    if not configured:
        return None
    policy_path = Path(configured)
    _require(policy_path.is_absolute(), "POLICY_PATH_NOT_ABSOLUTE")
    policy_ref, asset_ref = file_ref(policy_path), file_ref(asset)
    policy = _read(policy_ref)
    # An opt-in receipt may cover only some units. Others retain their STRICT
    # verdict and normal gates, without a blanket policy or an invented waiver.
    if not any(row.get("unit_id") == unit_id for row in policy.get("items") or []):
        return None
    refs = []
    for row in evidence:
        path = Path(str(row.get("evidence_path") or ""))
        path = path if path.is_absolute() else root / path
        refs.append({**file_ref(path), "gate_id": row.get("gate_id")})
    record = {"schema": NON_PLOT_ADMISSION_SCHEMA if policy.get("schema") == NON_PLOT_SCHEMA else ADMISSION_SCHEMA,
              "status": ADMITTED,
              "episode": episode, "unit_id": unit_id, "asset": asset_ref,
              "policy_receipt": policy_ref, "q1_evidence": refs,
              "human_viewed_asset": False, "original_review_verdict": "REJECT",
              "authority_type": AUTHORITY, "automatic_paid_regeneration": False}
    verify_admission(record, episode=episode, unit_id=unit_id, asset_sha256=asset_ref["sha256"])
    assert_submitted_matches(record, submitted, item, "keyframe")
    return record


def conditional_gates(record: dict[str, Any]) -> set[str]:
    """Call only after verify_admission; never alter an original QA result."""
    return {ACTION_GATE, SCENE_GATE, ID_GATE} if record.get("schema") == NON_PLOT_ADMISSION_SCHEMA else {ACTION_GATE, SCENE_GATE}


def start_frame_blockers(record: dict[str, Any]) -> set[str]:
    policy, row = _policy(record["policy_receipt"], record["episode"], record["unit_id"], record["asset"])
    if policy["schema"] == SCHEMA:
        return SFE_BLOCKERS
    _, ans = _review(row["start_frame"], "start_frame", record["episode"], record["unit_id"], record["asset"], row["non_plot_review"])
    submitted = _read(row["start_frame"]["submitted"])
    item = _one(submitted["items"], "item_id", ans["item_id"])
    return ({"VLM_REVIEW_REJECT"} if item["verdict"] == "REJECT" else set()) | (
        {"CAMERA_START_FRAMING_NOT_VERIFIED"} if ans["answers"][CAMERA_SFE] == "NO" else set())


def verify_start_frame(payload: dict[str, Any]) -> dict[str, Any]:
    """No missing required cast/entry/space exception; incidental people stay unknown."""
    _require(payload.get("status") == ADMITTED
             and payload.get("space_match") is True, "SFE_OTHER_GAP")
    record = verify_admission(payload.get("standing_policy_admission"),
                              episode=payload.get("episode"), unit_id=payload.get("unit_id"),
                              asset_sha256=payload.get("reference_sha256"))
    _require(payload.get("reference_path") == record["asset"]["path"], "SFE_MEDIA_PATH_MISMATCH")
    _require(set(payload.get("blockers") or []) == start_frame_blockers(record), "SFE_OTHER_GAP")
    policy, row = _policy(record["policy_receipt"], record["episode"], record["unit_id"], record["asset"])
    _, ans = _review(row["start_frame"], "start_frame", record["episode"], record["unit_id"], record["asset"],
                    row["non_plot_review"] if policy["schema"] == NON_PLOT_SCHEMA else None)
    original_verdict = "REJECT"
    if policy["schema"] == NON_PLOT_SCHEMA:
        submitted = _read(row["start_frame"]["submitted"])
        original_verdict = _one(submitted["items"], "item_id", ans["item_id"])["verdict"]
    _require(payload.get("original_review_verdict") == original_verdict, "SFE_ORIGINAL_VERDICT_MISMATCH")
    _require(payload.get("camera_start_framing_match") is (ans["answers"][CAMERA_SFE] == "YES"), "SFE_CAMERA_FLAG_MISMATCH")
    for key in ("observed_visible_characters", "observed_visible_props", "observed_space_anchors"):
        values = (ans.get("observed") or {}).get(key, [])
        expected = list(dict.fromkeys(values)) if key == "observed_space_anchors" else sorted(set(values))
        _require(payload.get(key) == expected, "SFE_OBSERVATION_MISMATCH:" + key)
    _require(payload.get("empty_establishing_frame") is (ans["answers"]["empty_establishing_frame"] == "YES"),
             "SFE_EMPTY_FLAG_MISMATCH")
    _require(payload.get("defects") == ans.get("defects"), "SFE_DEFECTS_MISMATCH")
    return record
