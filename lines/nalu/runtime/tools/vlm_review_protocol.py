#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""vlm_review_protocol.py — the machine-review contract for the nalu line.

Why this exists
---------------
Roger's standing policy is that the line runs continuously with a human check
only after a finished episode.  Every per-asset QA therefore has to be a MACHINE
review.  Where the engine owns a deterministic measurer (insightface cosine,
RapidOCR, ffmpeg/ffprobe, faster-whisper) that measurer runs for real.  What no
measurer can answer — "is this the entry_state and not the completion_state?",
"is the declared cast exactly what is visible?" — is answered by a Claude
reviewer process that actually LOOKS at the image or the contact sheet and fills
in a closed questionnaire.

This module is the contract between the pipeline and that reviewer:

    request  — the pipeline writes a review request: the media paths (with their
               exact sha256), the AUTHORITATIVE expectations read out of the
               authored layers, and a closed questionnaire with enumerated
               answers.  Nothing in the request is derived from the media.
    submit   — the reviewer's answers are validated (every item answered, only
               enumerated values, a real free-text observation per item, an
               explicit defect list) and then materialised into ENGINE-FORMAT
               evidence by the per-kind materialiser (identity_qa_lock.py,
               keyframe_q1_builder.py, start_frame_evidence_writer.py,
               post_generation_qa_runner.py).

Honesty rules that are enforced in code, not by convention:
  * ``reviewer`` must be exactly ``claude-code-nalu-vlm``.
  * the answers must be bound to the request's exact sha256.
  * ``--example-answers`` emits a template whose every value is ``null`` and
    which carries a refusal marker, so it can never be mistaken for a review;
    ``submit`` rejects that marker and rejects any remaining ``null``.
  * an item with any FAIL answer, or any P0/P1 defect, is a FAIL/REJECT and
    produces a reroll request.  A PASS cannot be written without answers.
  * a free-text observation shorter than 20 characters is not an observation.

CLI
---
  request         --kind identity|keyframe|start_frame|post_gen_plot|video_q2 --episode EP
                  [--items <json>] [--out <path>]
  example-answers --request <file> [--out <path>]
  submit          --request <file> --answers <json> [--out <path>]
                  [--no-materialise]
  questionnaire   --kind <kind>

Exit codes
----------
  0  request written / answers valid and materialised, every item PASS
  2  invalid answers (validation failure) — nothing materialised
  3  materialisation error
  5  answers valid but at least one item FAILed → reroll requested
"""

from __future__ import annotations
import sys as _sys, pathlib as _pathlib
_sys.path.insert(0, str(_pathlib.Path(__file__).resolve().parents[0]))  # nalu_paths lives in tools/
import nalu_paths as _np  # portable ENGINE_ROOT / RUNTIME_ROOT / VENV_PYTHON (env or auto-detect)

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

from nalu_qa_common import (  # noqa: E402
    GENERATED_TARGET, KINDS, MIN_OBSERVATION_CHARS, REVIEWER_ID, REVIEW_METHOD,
    REVIEWS_ROOT, REVIEW_REFERENCE_ROLES, SCHEMA_ANSWERS, SCHEMA_REQUEST,
    SCHEMA_SUBMITTED, TEMPLATE_MARKER,
    Expectations, QaPaths, canonical_sha256, engine_module, find_scoped_operator_source,
    manifest_reference_index, manifest_references_for, now, read_json, review_role,
    run_id, sha256_file, write_json,
)

import render_style as _render_style  # noqa: E402  per-series live_action | anime

TOOL_ID = "vlm_review_protocol.v1"
EXISTING_IDENTITY_SCHEMA = "nalu.existing_identity_views.v1"
EXISTING_IDENTITY_VIEWS = {"FRONT_NEUTRAL_HEADSHOT", "THREE_QUARTER_BUST"}


def existing_identity_media(intake_path: Path, p: QaPaths,
                            subjects: dict[str, dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    """Bind already-scoped references, not new provider output, into a new request.

    These declarations are review INPUTS, never approval or a substitute for
    the existing visual questionnaire, view count, or identity measurements.
    The original file is neither renamed nor copied to the generation plates.
    """
    path = Path(intake_path).resolve()
    data = read_json(path, {})
    if (not isinstance(data, dict) or data.get("schema") != EXISTING_IDENTITY_SCHEMA
            or data.get("episode") != p.episode or data.get("scope_id") != p.scope_id):
        raise ValueError("EXISTING_IDENTITY_INTAKE_SCOPE_OR_SCHEMA_MISMATCH")
    items = data.get("items")
    if not isinstance(items, list) or not items:
        raise ValueError("EXISTING_IDENTITY_INTAKE_ITEMS_REQUIRED")
    generated = {sha256_file(f) for f in p.plates.glob("*") if f.is_file()}
    bound: dict[str, list[dict[str, Any]]] = {}
    seen_sha: set[str] = set()
    for item in items:
        if not isinstance(item, dict) or set(item) != {
                "character_id", "path", "sha256", "declared_view", "source_kind"}:
            raise ValueError("EXISTING_IDENTITY_INTAKE_FIELDS_INVALID")
        if not all(isinstance(value, str) and value for value in item.values()):
            raise ValueError("EXISTING_IDENTITY_INTAKE_VALUES_INVALID")
        cid, view = item["character_id"], item["declared_view"]
        subject = subjects.get(cid, {})
        if (subject.get("category") != "characters" or view not in EXISTING_IDENTITY_VIEWS
                or view not in (subject.get("expectations") or {}).get("card_deliverables", [])):
            raise ValueError(f"EXISTING_IDENTITY_SUBJECT_OR_VIEW_INVALID:{cid}:{view}")
        if item["source_kind"] not in {"HISTORICAL_GENERATED_IDENTITY", "HISTORICAL_IDENTITY_DERIVATIVE"}:
            raise ValueError(f"EXISTING_IDENTITY_SOURCE_KIND_INVALID:{cid}")
        image_path = Path(str(item["path"]))
        # Directory admission is already character-scoped; resolving symlinks
        # before checking prevents another character's file being borrowed.
        roots = (p.character_sources / cid,
                 p.character_sources.parent / "staged_asset_intake/characters" / cid / "images")
        if (not image_path.is_absolute()
                or not any(image_path.resolve().is_relative_to(root.resolve()) for root in roots)):
            raise ValueError(f"EXISTING_IDENTITY_CHARACTER_PATH_MISMATCH:{cid}")
        if not image_path.is_file():
            raise ValueError(f"EXISTING_IDENTITY_FILE_MISSING:{cid}")
        digest = sha256_file(image_path)
        if digest != item["sha256"]:
            raise ValueError(f"EXISTING_IDENTITY_SHA_MISMATCH:{cid}")
        if digest in generated:
            raise ValueError(f"EXISTING_IDENTITY_CURRENT_GENERATION_NOT_REFERENCE:{cid}")
        if digest in seen_sha:
            raise ValueError(f"EXISTING_IDENTITY_DUPLICATE_SHA:{cid}")
        seen_sha.add(digest)
        try:
            from PIL import Image
            with Image.open(image_path) as image:
                width, height = image.size
                image.verify()
        except ImportError as exc:
            raise ValueError("ADAPTER_REQUIRED:PIL_FOR_EXISTING_IDENTITY") from exc
        except Exception as exc:
            raise ValueError(f"EXISTING_IDENTITY_IMAGE_INVALID:{cid}") from exc
        row = _media_row(image_path.resolve(), "IDENTITY_PLATE")
        row.update({"character_id": cid, "declared_view": view,
                    "source_kind": item["source_kind"],
                    "width": width, "height": height,
                    "existing_reference_intake": {"path": str(path), "sha256": sha256_file(path),
                                                   "schema": EXISTING_IDENTITY_SCHEMA}})
        bound.setdefault(cid, []).append(row)
    return bound


def validate_existing_identity_media(items: list[dict[str, Any]], p: QaPaths) -> None:
    """Revalidate explicit rows at submission/locking, including changed bytes.

    Only requests using the new input are affected; old request bytes and
    generated filename semantics stay unchanged.
    """
    subjects = {row["item_id"]: row for row in items}
    caches: dict[str, dict[str, list[dict[str, Any]]]] = {}
    for item in items:
        for media in item.get("media") or []:
            ref = media.get("existing_reference_intake")
            if not ref and "declared_view" not in media:
                continue
            if (not isinstance(ref, dict) or ref.get("schema") != EXISTING_IDENTITY_SCHEMA
                    or not ref.get("path") or not Path(ref["path"]).is_file()
                    or sha256_file(Path(ref["path"])) != ref.get("sha256")):
                raise ValueError("EXISTING_IDENTITY_INTAKE_BINDING_INVALID")
            if ref["path"] not in caches:
                caches[ref["path"]] = existing_identity_media(Path(ref["path"]), p, subjects)
            expected = caches[ref["path"]].get(item["item_id"], [])
            if media not in expected:
                raise ValueError(f"EXISTING_IDENTITY_MEDIA_BINDING_MISMATCH:{item['item_id']}")

PASS_ANSWERS = {"PASS", "YES", "NOT_APPLICABLE"}
FAIL_ANSWERS = {"FAIL", "NO"}
from visual_review_policy import (
    advisory_questions, selected_profile, policy_snapshot, resolve_profile)
#: UNCERTAIN is never a pass.  A reviewer that cannot tell has found a defect in
#: the asset's legibility, and the item is rejected so a human or a reroll
#: resolves it rather than the pipeline guessing.
UNCERTAIN_ANSWERS = {"UNCERTAIN"}

PF = ["PASS", "FAIL", "UNCERTAIN"]
PFN = ["PASS", "FAIL", "NOT_APPLICABLE", "UNCERTAIN"]
YN = ["YES", "NO", "UNCERTAIN"]

SEVERITIES = ("P0", "P1", "P2")

# --------------------------------------------------------------------------- #
# the questionnaires — closed, contract-derived, one per kind
# --------------------------------------------------------------------------- #
# ``maps_to`` records which registered engine gate / evidence field each answer
# feeds, so the materialisers never have to guess and an auditor can trace a
# PASS back to the question that earned it.
QUESTIONNAIRES: dict[str, dict[str, dict[str, Any]]] = {
    "identity": {
        "appearance_matches_script": {
            "enum": PF, "maps_to": ["asset_library.qa.checks.APPEARANCE"],
            "question": "Do the plates show the person/object described in expectations.appearance "
                        "(face, hair, build, distinguishing features), with no contradiction?"},
        "apparent_age_in_declared_range": {
            "enum": PFN, "maps_to": ["asset_library.qa.checks.AGE"],
            "question": "Is the apparent age inside expectations.apparent_age_range? "
                        "NOT_APPLICABLE only for a non-character asset."},
        "sex_presentation_matches": {
            "enum": PFN, "maps_to": ["asset_library.qa.checks.SEX"],
            "question": "Does the presented sex match expectations.sex? "
                        "NOT_APPLICABLE only for a non-character asset."},
        "all_required_views_present": {
            "enum": PF, "maps_to": ["asset_library.qa.checks.CARD_DELIVERABLES"],
            "question": "Is every view in expectations.card_deliverables actually present "
                        "among the supplied plates?"},
        "single_subject_no_clone_no_extra_person": {
            "enum": PF, "maps_to": ["asset_library.qa.checks.SINGLE_SUBJECT"],
            "question": "Does each plate show exactly one subject, with no duplicated/cloned "
                        "face and no additional person in frame?"},
        "identity_consistent_across_views": {
            "enum": PF, "maps_to": ["asset_library.qa.checks.CROSS_VIEW_IDENTITY"],
            "question": "Is it the same individual in every view (face geometry, hair, "
                        "skin tone, build), not a family resemblance?"},
        "wardrobe_matches_bible": {
            "enum": PFN, "maps_to": ["asset_library.qa.checks.WARDROBE"],
            "question": "Does the clothing match expectations.wardrobe "
                        "(outer_layer, inner_layer, colours, material, condition, footwear)?"},
        "palette_and_lighting_match_visual_culture": {
            "enum": PF, "maps_to": ["asset_library.qa.checks.VISUAL_CULTURE"],
            "question": "Do palette, skin rendering and lighting match "
                        "expectations.visual_culture_palette?"},
        "no_forbidden_influence_visible": {
            "enum": PF, "maps_to": ["asset_library.qa.checks.FORBIDDEN_INFLUENCE"],
            "question": "Is every item in expectations.forbidden_influences absent from every plate?"},
        "no_text_logo_watermark_or_subtitle": {
            "enum": PF, "maps_to": ["asset_library.qa.checks.NO_BURNED_TEXT"],
            "question": "Is the plate free of burned-in text, captions, logos, watermarks and "
                        "signatures?"},
        "framing_and_aspect_ratio_correct": {
            "enum": PF, "maps_to": ["asset_library.qa.checks.FRAMING"],
            "question": "Is the aspect ratio expectations.aspect_ratio and is the subject framed "
                        "as the named deliverable requires (headshot / bust / full body)?"},
        "face_unobstructed_and_in_focus": {
            "enum": PFN, "maps_to": ["asset_library.qa.checks.FACE_USABLE",
                                     "CHARACTER-IDENTITY-ADMISSION.canonical_reference_usability"],
            "question": "Is the face unobstructed, in focus and large enough to be a canonical "
                        "identity reference?  NOT_APPLICABLE only for a non-character asset."},
        "plate_is_photographic_not_illustrated": {
            "enum": PF, "maps_to": ["asset_library.qa.checks.REALISM"],
            "question": "Is the plate photographic (real skin microtexture, natural asymmetry, "
                        "motivated light) rather than illustrated, plastic or beauty-filtered?"},
    },
    "keyframe": {
        "shows_entry_state_only": {
            "enum": PF, "maps_to": ["ACTION-SHOT-DESIGN-AND-STATE-HANDOFF"],
            "question": "Does the frame show expectations.entry_state ONLY, with "
                        "expectations.forbidden_completion_state not yet visible "
                        "(see expectations.still_prompt_contract)?"},
        "cast_exactly_as_declared": {
            "enum": PF, "maps_to": ["ACTION-SHOT-DESIGN-AND-STATE-HANDOFF",
                                    "CHARACTER-IDENTITY-ADMISSION"],
            "question": "Is every character in expectations.required_visible_characters visible, "
                        "and is NO undeclared person visible?"},
        "screen_slots_and_depth_planes_match": {
            "enum": PFN, "maps_to": ["ACTION-SHOT-DESIGN-AND-STATE-HANDOFF"],
            "question": "Does each cast member occupy the declared screen_slot and depth_plane?"},
        "props_exactly_as_declared": {
            "enum": PF, "maps_to": ["ACTION-SHOT-DESIGN-AND-STATE-HANDOFF"],
            "question": "Is every prop in expectations.required_visible_props visible, and is no "
                        "undeclared story prop present?"},
        "space_anchors_match": {
            "enum": PF, "maps_to": ["SCENE-AUTHORITY-LOCK"],
            "question": "Is the depicted place the declared expectations.space "
                        "(location + subspace), with the mapped fixed elements in their "
                        "mapped relationship?"},
        "camera_framing_and_axis_match": {
            "enum": PF, "maps_to": ["SCENE-AUTHORITY-LOCK",
                                    "ACTION-SHOT-DESIGN-AND-STATE-HANDOFF"],
            "question": "Do shot size, angle and axis match expectations.camera / shot_size / axis?"},
        "lighting_palette_and_time_match": {
            "enum": PF, "maps_to": ["SCENE-AUTHORITY-LOCK"],
            "question": "Do the lighting, palette, time of day and weather match "
                        "expectations.scene_state / key_light / palette / atmosphere?"},
        "wardrobe_matches_bible": {
            "enum": PFN, "maps_to": ["ACTION-SHOT-DESIGN-AND-STATE-HANDOFF"],
            "question": "Does each visible character's clothing match expectations.wardrobe?"},
        "no_anachronism_from_closed_set": {
            "enum": PF, "maps_to": ["PERIOD-ANACHRONISM-LOCK"],
            "question": "Is every term in closed_vocabulary.forbidden_terms absent from the frame?"},
        "no_burned_in_text_or_subtitle": {
            "enum": PF, "maps_to": ["PERIOD-ANACHRONISM-LOCK", "FINAL-OCR-POLICY"],
            "question": "Is the frame free of burned-in text, subtitles, logos and watermarks?"},
        "each_visible_character_identity_recognisable": {
            "enum": PFN, "maps_to": ["CHARACTER-IDENTITY-ADMISSION"],
            "question": "Is each visible character recognisably the locked identity plate person? "
                        "NOT_APPLICABLE when no character is declared visible."},
        "action_role_topology_readable": {
            "enum": PFN, "maps_to": ["ACTION-SHOT-DESIGN-AND-STATE-HANDOFF",
                                     "qingshan.exact_output_action_role_verification.v1"],
            "question": "Can the initiator, the target and the prop owner be read off the frame "
                        "without ambiguity?  NOT_APPLICABLE for a unit with no physical "
                        "interaction."},
        "no_freeze_reset_or_replay_cue": {
            "enum": PF, "maps_to": ["ACTION-SHOT-DESIGN-AND-STATE-HANDOFF"],
            "question": "Is the frame a genuine single-beat start (no mid-action freeze, no "
                        "reset to a previous state, no replay of an earlier beat)?"},
        "no_p0_defect_present": {
            "enum": PF, "maps_to": ["DEFECT-TIER-TOLERANCE"],
            "question": "Is the frame free of any P0 defect (wrong person, wrong place, "
                        "anachronism, burned-in text, anatomical break, cloned face)?"},
    },
    "start_frame": {
        "entry_state_only": {
            "enum": PF, "maps_to": ["start_frame_semantic_evidence.entry_state"],
            "question": "Does the frame show expectations.entry_state ONLY "
                        "(see expectations.start_frame_must_show_only_entry_state)?"},
        "camera_start_framing_match": {
            "enum": YN, "maps_to": ["start_frame_semantic_evidence.camera_start_framing_match"],
            "question": "Does the frame's opening framing match "
                        "expectations.camera_start_framing?"},
        "space_match": {
            "enum": YN, "maps_to": ["start_frame_semantic_evidence.space_match"],
            "question": "Is the frame in the mapped start space, i.e. every anchor in "
                        "expectations.required_space_anchors is actually visible/identifiable?"},
        "empty_establishing_frame": {
            "enum": YN, "maps_to": ["start_frame_semantic_evidence.empty_establishing_frame"],
            "question": "Is this an empty establishing frame with NO living character visible? "
                        "Answer YES only when no person is visible at all."},
        "all_required_characters_visible": {
            "enum": PFN, "maps_to": ["start_frame_semantic_evidence.observed_visible_characters"],
            "question": "Is every name in expectations.required_visible_characters visible? "
                        "NOT_APPLICABLE when that list is empty."},
        "all_required_props_visible": {
            "enum": PFN, "maps_to": ["start_frame_semantic_evidence.observed_visible_props"],
            "question": "Is every name in expectations.required_visible_props visible? "
                        "NOT_APPLICABLE when that list is empty."},
    },
    "action_role": {
        # shot_media_admission_gate._validate_action_role_verification: interaction_state,
        # initiator_entity_id, target_entity_id, forbidden_role_reversal, prop_ownership
        "interaction_state": {
            "enum": ["PRE_CONTACT", "CONTACT_RESULT", "BRIDGE_STATE_NO_ACTION_OWNER_VISIBLE", "UNCERTAIN"],
            "maps_to": ["action_role_verification.interaction_state"],
            "question": "At this START frame, has the unit's expectations.primary_action already "
                        "made contact?  PRE_CONTACT = not yet (entry state); CONTACT_RESULT = the "
                        "contact/result is already visible; BRIDGE_STATE_NO_ACTION_OWNER_VISIBLE = "
                        "no character who could own the action is visible (empty or bridge frame)."},
        "initiator_is_expected_entity": {
            "enum": PFN, "maps_to": ["action_role_verification.initiator_entity_id"],
            "question": "Is the entity positioned/poised to perform expectations.primary_action "
                        "the declared expectations.initiator_entity_id (same person as the locked "
                        "identity, not another character)?  NOT_APPLICABLE when initiator_kind is "
                        "ENVIRONMENT or the initiator is declared not visible at entry."},
        "target_is_expected_entity": {
            "enum": PFN, "maps_to": ["action_role_verification.target_entity_id"],
            "question": "Is the receiver of the action the declared expectations.target_entity_id "
                        "(a character, or the mapped fixed element / space)?  NOT_APPLICABLE when "
                        "the target is not visible at entry by contract."},
        "no_role_reversal": {
            "enum": PF, "maps_to": ["action_role_verification.forbidden_role_reversal"],
            "question": "Are the roles NOT reversed — the frame does not show the target acting on "
                        "the initiator, nor a different character owning the action or the props?"},
        "prop_ownership_as_expected": {
            "enum": PFN, "maps_to": ["action_role_verification.prop_ownership"],
            "question": "For every entry in expectations.props, is the prop held / carried / "
                        "positioned by the character the entry_state and primary_action imply "
                        "(list who owns what in observed_prop_owners)?  NOT_APPLICABLE when "
                        "expectations.props is empty."},
        "creature_locomotion_matches_card": {
            "enum": PFN, "maps_to": ["ACTION-SHOT-DESIGN-AND-STATE-HANDOFF"],
            "question": "If a creature with a card is in the frame (expectations.creature_cards), does "
                        "its locomotion (biped / quadruped) and eye colour match the card?  "
                        "NOT_APPLICABLE when no carded creature is in the frame."},
    },
    "post_gen_plot": {
        # exactly the five checks post_generation_qa_scope_gate.py ALLOWS as
        # basic-plot checks — no sixth, and nothing from its forbidden list.
        "episode_scene_correspondence": {
            "enum": PF, "maps_to": ["post_generation_qa.basic_plot.episode_scene_correspondence"],
            "question": "Does the clip depict expectations.scene_id / narrative_beat, i.e. the "
                        "scene the script assigns to this unit and not another scene?"},
        "principal_character_presence": {
            "enum": PFN, "maps_to": ["post_generation_qa.basic_plot.principal_character_presence"],
            "question": "Is every name in expectations.principal_characters present in the clip? "
                        "NOT_APPLICABLE for a unit with no character."},
        "major_event_presence": {
            "enum": PF, "maps_to": ["post_generation_qa.basic_plot.major_event_presence"],
            "question": "Does every ordered_beats primary_action actually happen, ending in its "
                        "completion_state?  A beat with action_kind COMBAT happens only if (1) its "
                        "contact_and_force (or the declared evasion) is visible on screen, (2) after the "
                        "contact the bodies keep moving into outcome_state instead of holding a pose for "
                        "more than about one second, (3) the fighters are blocked as opponents, never "
                        "standing side by side with both faces to the lens, and (4) every weapon keeps one "
                        "shape for the whole clip; otherwise answer FAIL and name which of the four broke."},
        "major_dialogue_presence": {
            "enum": PFN, "maps_to": ["post_generation_qa.basic_plot.major_dialogue_presence"],
            "question": "Is every line in expectations.expected_dialogue spoken by the right "
                        "character?  NOT_APPLICABLE for a unit with no dialogue."},
        "chronological_unit_order": {
            "enum": PF, "maps_to": ["post_generation_qa.basic_plot.chronological_unit_order"],
            "question": "Do the beats run in the script's order (expectations.ordered_beats), with "
                        "no reordering, loop or replay, consistent with "
                        "expectations.chronological_position?"},
        # seq=19 (E04 review): "does the contract hold up" questions the audience answers in
        # 3 seconds.  Automatic detection is NOT_IMPLEMENTED; the reviewer answers from the clip.
        "action_outcome_visible": {
            "enum": PFN, "maps_to": ["post_generation_qa.basic_plot.action_outcome_visible"],
            "question": "If this unit ends an ACTION beat (expectations.beat_type == action), is the "
                        "declared outcome (expectations.action_outcome: hit / injury / escape / loss / "
                        "win) actually visible on screen by the end of the clip, so a viewer knows what "
                        "the action achieved?  NOT_APPLICABLE when the unit is not an action beat."},
        "antagonist_motive_readable": {
            "enum": PFN, "maps_to": ["post_generation_qa.basic_plot.antagonist_motive_readable"],
            "question": "If an antagonist group acts for the first time in this unit "
                        "(expectations.antagonist_first_action), can a first-time viewer tell WHO they "
                        "are and WHY they act, from what the episode has shown or said so far?  "
                        "NOT_APPLICABLE otherwise."},
        "new_entity_purpose_readable": {
            "enum": PFN, "maps_to": ["post_generation_qa.basic_plot.new_entity_purpose_readable"],
            "question": "If an entity (person, creature, animal, prop) appears for the first time in "
                        "this unit (expectations.new_entities), does the clip or the episode so far make "
                        "its purpose readable (set-up or pay-off), rather than looking like footage "
                        "from another story?  NOT_APPLICABLE when nothing new appears."},
    },
    # ----------------------------------------------------------- Q2 video
    # The Q2 VIDEO_ASSEMBLY content review (D-7).  shot_media_admission_gate.py
    # in VIDEO_ASSEMBLY mode needs a VLM_STRUCTURED_STATE_QA_V1 objective block
    # for ACTION-SHOT-DESIGN-AND-STATE-HANDOFF and a closed-set anachronism
    # answer for PERIOD-ANACHRONISM-LOCK, and a SCENE-AUTHORITY-LOCK finding.
    # Every question below is inside post_generation_qa_scope_gate.py's allowed
    # scope: none of its sixteen FORBIDDEN_POST_GENERATION_CHECKS (gesture,
    # microexpression, choreography, prop trajectory, camera action detail,
    # optical flow, motion energy, velocity, freeze-ratio families) is asked.
    # Reviewed at ORIGINAL RESOLUTION: the request carries the 720x1280 mp4
    # itself plus the extracted original-resolution frames, not only a sheet.
    "video_q2": {
        "cast_exactly_as_declared": {
            "enum": PF, "maps_to": ["ACTION-SHOT-DESIGN-AND-STATE-HANDOFF",
                                    "CHARACTER-IDENTITY-ADMISSION"],
            "question": "Across the whole clip, is exactly the declared cast present — every "
                        "name in expectations.required_visible_characters visible and NO "
                        "additional or duplicated person?"},
        "each_visible_character_identity_recognisable": {
            "enum": PFN, "maps_to": ["CHARACTER-IDENTITY-ADMISSION"],
            "question": "Is every visible character the same person as its canonical identity "
                        "plate for the entire clip (no face swap, no age/sex drift, no "
                        "double)?  "
                        "NOT_APPLICABLE only for a unit with no declared visible character."},
        "space_anchors_match": {
            "enum": PF, "maps_to": ["SCENE-AUTHORITY-LOCK"],
            "question": "Do the mapped space anchors in expectations.required_space_anchors stay "
                        "the declared place for the whole clip, with no cut to another location?"},
        "camera_axis_stable_and_declared": {
            "enum": PF, "maps_to": ["SCENE-AUTHORITY-LOCK",
                                    "ACTION-SHOT-DESIGN-AND-STATE-HANDOFF"],
            "question": "Does the clip keep the declared camera axis and framing "
                        "(expectations.camera / camera_start_framing) without an axis jump or a "
                        "180-degree flip?  This asks about the AXIS only, not motion detail."},
        "lighting_palette_and_time_match": {
            "enum": PF, "maps_to": ["SCENE-AUTHORITY-LOCK"],
            "question": "Do key light, palette and time-of-day match expectations.key_light / "
                        "palette / scene_state for the whole clip?"},
        "declared_state_handoff_completes": {
            "enum": PF, "maps_to": ["ACTION-SHOT-DESIGN-AND-STATE-HANDOFF"],
            "question": "Does the clip START in expectations.entry_state and END in "
                        "expectations.required_completion_state, running the ordered_beats "
                        "primary_action in between?  This asks WHETHER the declared state "
                        "handoff happens, never how well any gesture is performed."},
        "props_present_and_end_state_as_declared": {
            "enum": PFN, "maps_to": ["ACTION-SHOT-DESIGN-AND-STATE-HANDOFF"],
            "question": "Is every prop in expectations.required_visible_props present, in the "
                        "declared count, and in its declared end state?  This asks about "
                        "PRESENCE, COUNT and END STATE only — not trajectory precision.  "
                        "NOT_APPLICABLE for a unit with no declared prop."},
        "wardrobe_matches_bible": {
            "enum": PFN, "maps_to": ["ACTION-SHOT-DESIGN-AND-STATE-HANDOFF"],
            "question": "Does every visible character wear the wardrobe_bible garment in "
                        "expectations.wardrobe throughout, with no mid-clip change?  "
                        "NOT_APPLICABLE for a unit with no visible character."},
        "no_anachronism_from_closed_set": {
            "enum": PF, "maps_to": ["PERIOD-ANACHRONISM-LOCK"],
            "question": "Is every term in closed_vocabulary.forbidden_terms absent from every "
                        "frame of the clip (no modern object, no out-of-period material)?"},
        "no_burned_in_text_or_subtitle": {
            "enum": PF, "maps_to": ["PERIOD-ANACHRONISM-LOCK"],
            "question": "Is the clip free of any burned-in caption, subtitle, watermark, logo, "
                        "pseudo-glyph or Latin lettering in every frame?"},
        "no_extra_scene_or_replayed_beat": {
            "enum": PF, "maps_to": ["ACTION-SHOT-DESIGN-AND-STATE-HANDOFF"],
            "question": "Does the clip contain only this unit's declared beats — no invented "
                        "extra scene, no beat replayed, no reset back to the entry state?"},
        # seq=19 (E04 review): perceived state / count / creature form are answered by the
        # reviewer from the clip; the engine cannot measure them (NOT_IMPLEMENTED).
        "perceived_life_state_matches_declared": {
            "enum": PFN, "maps_to": ["ACTION-SHOT-DESIGN-AND-STATE-HANDOFF"],
            "question": "For every visible character, does the state a viewer READS from the clip "
                        "(alive / injured / unconscious / dead — a motionless body with blood reads "
                        "as dead) match expectations.life_states?  NOT_APPLICABLE when no character "
                        "is visible."},
        "visible_group_count_matches_declared": {
            "enum": PFN, "maps_to": ["ACTION-SHOT-DESIGN-AND-STATE-HANDOFF"],
            "question": "Is the number of people of each declared group (expectations.group_counts) "
                        "exactly as declared throughout the clip — no extra body, no missing member?  "
                        "NOT_APPLICABLE when no group count is declared."},
        "creature_locomotion_matches_card": {
            "enum": PFN, "maps_to": ["ACTION-SHOT-DESIGN-AND-STATE-HANDOFF"],
            "question": "If a creature with a card is visible (expectations.creature_cards), does its "
                        "locomotion (biped / quadruped) and eye colour match the card in every frame?  "
                        "NOT_APPLICABLE when no carded creature is visible."},
        "no_p0_or_p1_defect": {
            "enum": PF, "maps_to": ["DEFECT-TIER-TOLERANCE"],
            "question": "Is the clip free of any blocking (P0/P1) defect?  Answer FAIL and list "
                        "every defect with its severity, its 1-based shot_index inside "
                        "expectations.editorial_shot_ids and its at_seconds timestamp — "
                        "defect_tolerance_gate.py needs the location of every P2."},
    },
}

#: SCRIPT-STAGE independent read (line owner 2026-11-01).  Before the script is
#: locked and before any paid prep, a reviewer that did not write it reads an
#: ANONYMISED synopsis and answers these from the text alone.  Nothing here asks
#: for a score, and a FAIL answer is not a rejection: it is a confusion point the
#: writer must answer (script_review.py).  The questions describe what a reader
#: needs from a script, not a quota of hooks, fights or turns.
QUESTIONNAIRES["script_review"] = {
    "can_state_each_goal": {
        "enum": PF, "maps_to": ["script_review.reader_goal"],
        "question": "From the text alone, can you state what each principal character wants "
                    "in this episode, and are those wants different from each other?"},
    "cause_and_effect_followable": {
        "enum": PF, "maps_to": ["script_review.causal_chain"],
        "question": "Does every event follow from the one before it, so you can say why a "
                    "character did what they did without being told by narration?"},
    "conflict_arrives_in_time": {
        "enum": PF, "maps_to": ["script_review.conflict_timing"],
        "question": "Does the episode's central conflict or pressure begin early enough that "
                    "the text holds your attention, rather than after a long stretch of "
                    "introduction?  Answer in terms of scenes, not seconds."},
    "payoff_is_felt": {
        "enum": PFN, "maps_to": ["script_review.delivery"],
        "question": "Does the episode deliver something the reader can feel (a choice, a "
                    "reveal, a loss, a turn in a relationship)?  NOT_APPLICABLE only when this "
                    "episode is deliberately quiet — say so and why in the observation."},
    "end_leaves_a_live_question": {
        "enum": PFN, "maps_to": ["script_review.continuation"],
        "question": "Does the end leave a question you actually want answered next episode — "
                    "one the text earned, not one raised and answered inside the same scene?  "
                    "NOT_APPLICABLE when the episode deliberately closes."},
    "no_hidden_knowledge_trick": {
        "enum": PF, "maps_to": ["qingshan.adaptation_policy_v1.forbidden"],
        "question": "Is every character who appears already knowable to the audience — no "
                    "tension created by withholding a name or fact the viewpoint character "
                    "already knows?"},
    "names_and_places_clear": {
        "enum": PFN, "maps_to": ["script_review.clarity"],
        "question": "Can you tell the people and places apart as the text introduces them, "
                    "without a cast list?  NOT_APPLICABLE when the episode is a single "
                    "character in a single place."},
    "no_p0_p1_confusion": {
        "enum": PF, "maps_to": ["script_review.confusion"],
        "question": "Is the text free of a blocking confusion — a scene you cannot follow at "
                    "all, a contradiction with an earlier scene in the same episode, or a "
                    "character doing something the text has not made possible?  Answer FAIL and "
                    "list every point in confusion_points with its scene label."},
}

#: structured observed lists the reviewer must fill, per kind.  Values are
#: checked against the request's own closed vocabulary; anything genuinely
#: unexpected is reported with the ``UNDECLARED:`` prefix, never silently.
OBSERVED_FIELDS: dict[str, dict[str, str]] = {
    "identity": {
        "observed_views": "views",
        "observed_text_strings": "free",
    },
    "keyframe": {
        "observed_visible_characters": "characters",
        "observed_visible_props": "props",
        "observed_space_anchors": "space_anchors",
        "observed_text_strings": "free",
    },
    "start_frame": {
        "observed_visible_characters": "characters",
        "observed_visible_props": "props",
        "observed_space_anchors": "space_anchors",
    },
    "action_role": {
        "observed_initiator": "entities",
        "observed_target": "entities",
        "observed_prop_owners": "free",
    },
    "post_gen_plot": {
        "observed_principal_characters": "characters",
        "observed_missing_beats": "free",
        "observed_spoken_lines": "free",
    },
    "video_q2": {
        "observed_visible_characters": "characters",
        "observed_visible_props": "props",
        "observed_space_anchors": "space_anchors",
        "observed_text_strings": "free",
    },
    "script_review": {
        # the synopsis is anonymised, so the ONLY thing expected here is what the
        # reader actually read, in their own words.
        "observed_read_scenes": "free",
    },
}

UNDECLARED_PREFIX = "UNDECLARED:"


# --------------------------------------------------------------------------- #
# request
# --------------------------------------------------------------------------- #

def plates_for_asset(folder: Path, asset_id: str) -> list[Path]:
    """Plates whose file name carries exactly this asset id.  A bare substring glob let PROP-BAMBOO pick up
    PROP-BAMBOO-SPLIT's plate (field device …1324 E02, 2026-11-07: the identity review got two different props
    under one id and stopped).  Ids are upper-case with hyphens, so a match must not continue with an id
    character or a ``-<UPPER/DIGIT>`` segment; ``-plate-v1`` / ``_tsk_…`` / ``__VIEW`` still match."""
    if not folder.is_dir():
        return []
    pattern = re.compile(rf"(?<![A-Za-z0-9-]){re.escape(asset_id)}(?![A-Za-z0-9]|-[A-Z0-9])")
    return sorted(item for item in folder.glob(f"*{asset_id}*") if pattern.search(item.name))

def _media_row(path: Any, role: str) -> dict[str, Any]:
    path = Path(str(path)) if path else None
    return {
        "role": role,
        "path": str(path) if path else None,
        "exists": bool(path and path.is_file()),
        "sha256": sha256_file(path) if path else None,
        "media_type": ("VIDEO" if path and path.suffix.lower() in {".mp4", ".mov", ".mkv"}
                       else "IMAGE" if path else None),
    }


RUNTIME_PREPRODUCTION = Path(f"{_np.RUNTIME_ROOT}/preproduction")


#: Kinds whose item is a GENERATED asset judged against references the provider
#: was also given.  A reviewer that cannot see those references cannot honestly
#: claim "this is the locked person / the mapped place" — it can only see whether
#: the frame is plausible.  Line owner 2026-11-01 item 4.
REFERENCE_AWARE_KINDS = ("keyframe", "start_frame", "video_q2", "action_role")


def derived_start_frame_references(row: dict[str, Any], *, episode: str) -> list[dict[str, Any]] | None:
    """Identity/prop references for a continuity-derived start frame.

    A derived start frame is the previous unit's real tail, so it has no task in the
    keyframe manifest.  Its reference set is rebuilt from the episode's start-frame
    semantic contract plus the character identity plates the asset library locks for
    every character the contract declares visible.  Returns None when the contract says
    nothing about the unit, so the caller still reports NOT_DECLARED rather than
    inventing references.
    """
    unit_id = str(row.get("unit_id") or row.get("item_id") or "")
    if not unit_id:
        return None
    try:
        contracts = read_json(QaPaths(str(episode)).start_frames, {}) or {}
    except Exception:  # noqa: BLE001 - a missing contract is NOT_DECLARED, not a crash
        return None
    contract = next((u for u in contracts.get("units") or [] if str(u.get("unit_id")) == unit_id), None)
    if not contract:
        return None
    refs: list[dict[str, Any]] = []
    # A derived unit's contract declares the required cast by NAME (the id list is the
    # keyframe-task shape); resolve names through the contract's own character table.
    wanted_ids = [str(v) for v in contract.get("required_visible_character_ids") or []]
    if not wanted_ids:
        name_to_id = {str(e.get("canonical_name") or ""): str(e.get("character_id") or "")
                      for e in (Expectations(str(episode)).contract.get("character_entities") or [])}
        wanted_ids = [name_to_id[n] for n in (contract.get("required_visible_characters") or [])
                      if name_to_id.get(n)]
    for character_id in wanted_ids:
        plate = _locked_plate_path(str(character_id), episode=str(episode))
        if plate:
            refs.append({"role": "IDENTITY", "path": str(plate), "entity_id": str(character_id),
                         "sub_label": "FRONT_NEUTRAL_HEADSHOT",
                         "declared_by": "START_FRAME_SEMANTIC_CONTRACT+LOCKED_PLATE"})
    return refs or None


def _locked_plate_path(character_id: str, *, episode: str) -> Path | None:
    """The locked identity plate the paid request would carry for this character."""
    try:
        import build_nalu_preproduction as _bp  # the same resolver the video task uses
        return _bp._locked_identity_plate(character_id, episode=episode)
    except Exception:  # noqa: BLE001 - no plate resolvable means the review says so
        return None


def review_reference_rows(references: list[dict[str, Any]] | None,
                          *, sha_cache: dict[str, str | None] | None = None) -> list[dict[str, Any]]:
    """The identity / wardrobe / space / prop references, labelled for the reviewer.

    Each row carries its role, its authored sub-label (the view or kind, which is
    its VERSION: a FRONT_NEUTRAL_HEADSHOT plate is not the same reference as a
    THREE_QUARTER_BUST plate), the source sha256 (the file the review reads) and
    the transport sha256 (what the submitter will encode — unknown at review
    time, so it is present and null, never absent).

    A reference the manifest names but the file system no longer has is listed as
    MISSING.  It is never dropped: omitting it would let the reviewer answer an
    identity question without ever being told the identity reference is gone.
    """
    out: list[dict[str, Any]] = []
    for index, row in enumerate(references or [], 1):
        if not isinstance(row, dict):
            continue
        role = review_role(row.get("role"))
        if role in {GENERATED_TARGET} or role not in REVIEW_REFERENCE_ROLES:
            continue
        path = row.get("path")
        exists = bool(path) and Path(str(path)).is_file()
        # One plate is routinely shared by a batch of frames; hash each file once
        # per request (item 5: cheap per task, no repeated work).
        cache = sha_cache if sha_cache is not None else {}
        key = str(path) if path else ""
        if exists:
            if key not in cache:
                cache[key] = sha256_file(Path(str(path)))
            on_disk = cache[key]
        else:
            on_disk = None
        declared = str(row.get("sha256") or "").strip().lower() or None
        if exists and declared and on_disk and declared != on_disk:
            status, reason = "CHANGED_SINCE_AUTHORED", "ON_DISK_SHA_DIFFERS_FROM_MANIFEST"
            source = declared
        elif exists:
            status, reason, source = "PRESENT", None, declared or on_disk
        else:
            status = "MISSING"
            reason = "REFERENCE_FILE_NOT_ON_DISK" if path else "NO_REFERENCE_PATH_DECLARED"
            source = declared
        out.append({
            "index": index,
            "role": role,
            "declared_role": row.get("role"),
            "entity_id": row.get("entity_id") or row.get("character_id") or row.get("prop_id"),
            "entity_name": row.get("entity_name"),
            "version": (str(row.get("view") or row.get("kind") or row.get("state") or "")
                        or (f"sha256:{(source or '')[:12]}" if source else None)),
            "path": str(path) if path else None,
            "status": status,
            "missing_reason": reason,
            "source_sha256": source,
            "transport_sha256": row.get("transport_sha256") or None,
            "transport_sha256_note": None if row.get("transport_sha256")
                                     else "NOT_ENCODED_YET__SOURCE_SHA_IS_WHAT_WAS_REVIEWED",
        })
    return out


def reference_status(rows: list[dict[str, Any]]) -> str:
    """PRESENT / MISSING / PARTIAL / NOT_DECLARED, from the reviewer's own rows."""
    if not rows:
        return "NOT_DECLARED"
    present = [row for row in rows if row["status"] == "PRESENT"]
    if not present:
        return "MISSING"
    return "PRESENT" if len(present) == len(rows) else "PARTIAL"


def reference_section(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """The whole reference block a reference-aware request carries."""
    return {
        "references": rows,
        "status": reference_status(rows),
        "roles": list(REVIEW_REFERENCE_ROLES),
        "missing": [{"index": row["index"], "role": row["role"],
                     "entity_id": row.get("entity_id"), "path": row.get("path"),
                     "reason": row.get("missing_reason")}
                    for row in rows if row["status"] != "PRESENT"],
        "shown_to_reviewer": True,
        "not_a_reference": {"role": GENERATED_TARGET,
                            "note": "the reviewed asset itself is the TARGET, never a reference"},
    }


def identity_claim_rule(rows: list[dict[str, Any]]) -> str:
    """The answer rule that forbids claiming identity agreement from pixels alone.

    It is stated in the request itself (``answer_rules``), not only enforced in a
    materialiser, so a reviewer reads it before answering.  The materialisers
    enforce the same rule, and the request carries the status they will check.
    """
    status = reference_status(rows)
    missing_identity = [row for row in rows
                        if row["role"] == "IDENTITY" and row["status"] != "PRESENT"]
    if status == "NOT_DECLARED":
        return ("No identity / wardrobe / space / prop reference was declared for this task, so no "
                "reference was shown.  You may judge whether the generated asset is PLAUSIBLE, and "
                "you must NOT claim it agrees with a locked identity plate, an authored wardrobe, a "
                "mapped place or a named prop: nothing in this request can support that claim.")
    if status == "MISSING" or missing_identity:
        names = ", ".join(f"references[{row['index']}] ({row['role']}, "
                          f"{row.get('entity_id') or 'unknown entity'})"
                          for row in rows if row["status"] != "PRESENT") or "an identity reference"
        return (f"{names} is MISSING from this request (see reference_media.missing).  You may NOT "
                "answer that a character matches the locked identity, or that wardrobe / place / "
                "prop agree with their reference, when the reference was not shown to you: answer "
                "UNCERTAIN and record a P1 defect MISSING_REVIEW_REFERENCE.  A frame that merely "
                "looks plausible is not agreement.")
    if status == "PARTIAL":
        return ("Some references are MISSING (see reference_media.missing).  A question about a "
                "role whose reference is MISSING may not be answered from the generated asset alone: "
                "answer UNCERTAIN and record a P1 defect MISSING_REVIEW_REFERENCE for that role.")
    return ("The references above are the ones this task was given.  Compare the asset against "
            "them; do not claim agreement with any reference that is not listed here.")


#: CAMERA_GRAMMAR_V1 keyframes (line owner 2026-10-24, lab Holmes E03): the fixed-element requirement follows
#: the shot size, exactly as the keyframe prompt states it (expectations.fixed_element_rule).  Only requests
#: whose items carry that rule (stamped contracts) use this wording; every other request is unchanged.
SCALE_AWARE_SPACE_ANCHORS_QUESTION = (
    "Is the depicted place the declared expectations.space (location + subspace), with the fixed elements "
    "shown as expectations.fixed_element_rule allows? If its mode is AUTHOR_FRAME_SCOPE, the mapped list "
    "is location context, NOT an all-visible requirement: judge visibility by its authored_start_framing; "
    "explicitly required elements must show and explicitly offscreen elements must stay offscreen. "
    "Do not demand a wider frame to include map elements. Otherwise, the legacy scale rules apply: "
    "Close scales (CLOSE_UP / EXTREME_CLOSE_UP / "
    "MEDIUM_CLOSE_UP) require NO mapped fixed element: a frame filled by the person, with at most one or two "
    "elements partly or softly behind, is PASS; MEDIUM needs at most two; wider scales need the mapped fixed "
    "elements in their mapped relationship.  A shown element must not contradict its mapped position.")


def _script_reviewer_contract() -> dict[str, Any]:
    """The reviewer contract for a SCRIPT read.  Same identity and sha binding as
    every other review; the rules differ because a synopsis has no pixels and a
    script review never admits anything — it raises questions for the writer."""
    return {
        "reviewer": REVIEWER_ID,
        "review_method": "AI_REVIEW",
        "who_reviews": "A reviewer that did not write this script reads the anonymised synopsis "
                       "and answers from the text alone.",
        "rules": [
            "Read the synopsis end to end before answering anything.",
            "FAIL means the text did not give you what the question asks for; it is a finding "
            "for the writer to answer, never a rejection of the script.",
            "List every point that confused you in confusion_points, with its scene label, the "
            "question in your own words and why the text left it open.",
            "Do not score the script and do not count questions the text raises and then "
            "answers inside the same scene.",
        ],
    }


def build_request(kind: str, episode: str, *, items_filter: list[str] | None = None,
                  media_override: dict[str, list[dict[str, Any]]] | None = None,
                  identity_intake: Path | None = None,
                  prop_component_clarifications: Path | None = None,
                  out: Path | None = None, **kwargs: Any) -> dict[str, Any]:
    """Build a review request.

    ``**kwargs`` carries kind-specific inputs that are not media (currently only
    ``narrative=`` for ``script_review``); every other kind ignores them.
    """
    if kind not in KINDS:
        raise SystemExit(f"--kind must be one of {list(KINDS)}")
    exp = Expectations(episode)
    p = QaPaths(episode)
    # Which references each paid task will actually carry, read from the two
    # authoring manifests.  A missing manifest yields no index: the request then
    # says NOT_DECLARED rather than inventing an empty reference set.
    def _manifest_index(attribute: str) -> dict[str, list[dict[str, Any]]]:
        path = getattr(p, attribute, None)
        return manifest_reference_index(read_json(path, {}) or {}) if path else {}

    keyframe_refs = _manifest_index("keyframe_manifest")
    video_refs = _manifest_index("grouped_seedance")
    if identity_intake is not None and kind != "identity":
        raise ValueError("IDENTITY_INTAKE_ONLY_FOR_IDENTITY_REVIEW")
    if prop_component_clarifications is not None and kind != "keyframe":
        raise ValueError("PROP_COMPONENT_CLARIFICATION_ONLY_FOR_KEYFRAME")
    # render_style=anime: the photographic-realism question becomes the art-style question and the anime character-
    # consistency question is added (the identity evidence InsightFace cannot give for anime faces)
    style = _render_style.resolve_runtime(episode, contract=getattr(exp, "contract", None))
    questionnaire = _render_style.style_questionnaire(kind, QUESTIONNAIRES[kind], style)
    if identity_intake is not None:
        # Historical reference inputs keep their verified native dimensions;
        # the requested output ratio still applies to every generated plate.
        # Importing a reference never asserts its framing or facial usability.
        questionnaire = {**questionnaire, "framing_and_aspect_ratio_correct": {
            **questionnaire["framing_and_aspect_ratio_correct"],
            "question": (
                "Do all generated plates have expectations.aspect_ratio and the required framing? "
                "For explicit existing_reference_intake media, retain the verified native width/height "
                "rather than requiring a newly generated output ratio; does the original genuinely "
                "show declared_view with the complete face clearly visible? No cropping, stretching, "
                "or automatic approval is implied by importing it."
            )}}
    vocabulary = {
        "characters": exp.character_ids() + sorted(exp.character_name_to_id()),
        "props": sorted({str(row.get("prop"))
                         for shot in exp.shots.values()
                         for row in ((shot.get("prompt_spec") or {}).get("props") or [])
                         if row.get("prop")} | {
                             # Naming an observed registered entity does not
                             # permit it in this shot. Per-shot expectations
                             # still determine props_exactly_as_declared.
                             str(row["name"])
                             for row in exp.contract.get("non_character_entities", [])
                             if row.get("name")}),
        "space_anchors": sorted({str(value)
                                 for shot in exp.shots.values()
                                 for value in ((shot.get("prompt_spec") or {}).get("space") or {}).values()
                                 if value}),
        "forbidden_terms": exp.forbidden_terms(),
        # action-role initiator/target vocabulary: characters (ids + names), prop ids,
        # the environment/space pseudo-entities the contract uses as receivers
        "entities": exp.character_ids() + sorted(exp.character_name_to_id())
                    + sorted({str(row.get("prop_id"))
                              for shot in exp.shots.values()
                              for row in ((shot.get("prompt_spec") or {}).get("props") or [])
                              if row.get("prop_id")})
                    + sorted({f"SPACE-{shot.get('scene_id')}" for shot in exp.shots.values()
                              if shot.get("scene_id")})
                    # E04: creature subjects (e.g. the mutant beast) have a locked card but the engine's
                    # editorial prop scan never lists them on a shot → include every locked prop/set id
                    + sorted({str(k) for k in ((exp.library.get("assets") or {}).get("props") or {}).keys()})
                    + ["ENVIRONMENT", "NONE_VISIBLE"],
        "views": sorted({str(value)
                         for row in exp.identity_subjects()
                         for value in row["expectations"]["card_deliverables"]}),
    }

    if kind == "identity":
        rows = exp.identity_subjects()
        # the authoritative subject list is the identity plan the engine compiled
        # (18 groups for E01: 6 characters + props); anything else in the library
        # is not a plate subject for this episode.
        plan = read_json(p.identity / "character_asset_plan.json", {}) or {}
        planned = {str(row.get("id")) for row in plan.get("new_asset_groups") or []}
        # a subject matched to an operator source reference is NOT in
        # new_asset_groups (nothing is generated for it) but it still needs
        # identity QA before it can be LOCKED, so both sets are reviewed.
        match = read_json(p.identity / "source_match_report.json", {}) or {}
        planned |= {str(value) for value in match.get("subjects_with_sources") or []}
        # E03+ cross-episode reuse (D-33): a subject whose requirement row is REUSED_FROM_PRIOR_LIBRARY has no
        # plates in this episode (library_lock_non_plate copies the prior LOCKED row); it is not a review item
        # even when it also has an operator source photo (秦铭 in E03).
        req_rows = (read_json(RUNTIME_PREPRODUCTION / episode / "asset_requirements.json", {}) or {}).get("assets") or {}
        reused = {str(row.get("asset_id")) for cat in req_rows.values() if isinstance(cat, list) for row in cat
                  if str(((row.get("reuse") or {}).get("status")) or "") == "REUSED_FROM_PRIOR_LIBRARY"}
        planned -= reused
        # Apply the filter whenever the plan was readable, even when the result is EMPTY.
        # An episode whose every requirement row is REUSED_FROM_PRIOR_LIBRARY generates no
        # plate of its own, so its reviewable set is the empty set — and gating this on
        # `if planned:` silently dropped the filter exactly then, putting all 26 subjects
        # into the request with 23 of them pointing at plate paths that do not exist in
        # this episode (E11, 2026-10-05, the first all-reuse episode).  With no plan file
        # at all the filter is still skipped, which keeps the old permissive behaviour.
        if plan:
            rows = [row for row in rows if row["asset_id"] in planned]
        if identity_intake is not None and items_filter:
            rows = [row for row in rows if row["item_id"] in set(items_filter)]
        existing = (existing_identity_media(identity_intake, p, {r["item_id"]: r for r in rows})
                    if identity_intake is not None else {})
        for row in rows:
            plates = plates_for_asset(p.plates, row["asset_id"])
            # an H3 multi-view reference sheet (character_reference_sheet.py) shows several faces of one person: it
            # is not an identity plate and never enters the identity lock / InsightFace single-face measurement
            plates = [item for item in plates if "__MULTIVIEW_REFERENCE_SHEET" not in item.name]
            source = find_scoped_operator_source(row["asset_id"], p.character_sources)
            # A source-matched subject has no provider-generated plate by
            # design.  Review the real operator source as the canonical
            # identity plate instead of inventing a missing placeholder path.
            imported = existing.get(row["asset_id"], [])
            row["media"] = ([_media_row(item, "IDENTITY_PLATE") for item in plates] + imported
                            or ([_media_row(source, "IDENTITY_PLATE")] if source else
                                [_media_row(p.plates / f"{row['asset_id']}-plate-v1.png", "IDENTITY_PLATE")]))
            if source is not None:
                row["media"].append(_media_row(source, "OPERATOR_SOURCE_REFERENCE"))
        if style == _render_style.ANIME:
            # anime cast distinctness (line owner 2026-11-19): the descriptive question compares each character with
            # the other characters' plates, so each character item also carries one plate per peer character
            first_plate = {row["asset_id"]: next((m for m in row["media"] if m.get("role") == "IDENTITY_PLATE"
                                                  and Path(str(m.get("path") or "")).is_file()), None)
                           for row in rows if str(row.get("asset_id") or "").startswith("CHAR-")}
            for row in rows:
                if row["asset_id"] not in first_plate:
                    continue
                for peer, media in first_plate.items():
                    if peer != row["asset_id"] and media:
                        row["media"].append({**media, "role": "PEER_CHARACTER_PLATE", "peer_character_id": peer})
    elif kind == "keyframe":
        rows = exp.keyframe_items()
        semantics = engine_module("keyframe_review_semantics")
        for row in rows:
            row["media"] = [_media_row(row.pop("media_path"), "KEYFRAME")]
            back = (row.get("expectations") or {}).get("authored_back_view_review") or {}
            for ref in back.get("reference_media") or []:
                row["media"].append({**_media_row(ref["path"], "LOCKED_ROLE_CONTINUITY_REFERENCE"),
                                     "character_id": ref["character_id"]})
        if any("prop_visibility_review" in (row.get("expectations") or {}) for row in rows):
            questionnaire = {**questionnaire, "props_exactly_as_declared": {
                **questionnaire["props_exactly_as_declared"],
                "question": "Inspect actual story props: every required_visible_prop must appear; "
                "every forbidden_visible_prop must be absent; every observed story prop must be "
                "in allowed_visible_props. Optional allowed props need not appear. Empty required "
                "is not itself a ban, nor permission for undeclared props. Hidden props stay hidden. "
                "If no prop_visibility_review exists, use the original per-shot props contract."}}
        if any("authored_back_view_review" in (row.get("expectations") or {}) for row in rows):
            questionnaire = {**questionnaire,
                "each_visible_character_identity_recognisable": {
                    **questionnaire["each_visible_character_identity_recognisable"],
                    "question": "Do visible faces match their locked identities? For a request-bound "
                    "authored_back_view_review, answer NOT_APPLICABLE: no face was verified; the "
                    "separate back-view continuity review is mandatory. Otherwise retain the "
                    "original identity requirement; ambiguity is UNCERTAIN, not a pose exemption."},
                semantics.BACK_QUESTION: {"enum": PFN, "maps_to": ["CHARACTER-IDENTITY-ADMISSION"],
                    "question": "Only for authored_back_view_review: open the actual keyframe and "
                    "each locked role reference. Can distinguishing visible non-face features "
                    "establish role continuity? Record back_view_continuity_evidence with schema, "
                    "output_sha256, face_verified=false and one characters row per role containing "
                    "character_id, decision, observed_features and exact references. Clothing "
                    "similarity alone is not sufficient; ambiguity is UNCERTAIN. Without this "
                    "request-bound contract answer NOT_APPLICABLE."}}
        if any("fixed_element_rule" in (row.get("expectations") or {}) for row in rows):
            questionnaire = {**questionnaire, "space_anchors_match": {
                **questionnaire["space_anchors_match"], "question": SCALE_AWARE_SPACE_ANCHORS_QUESTION}}
    elif kind == "start_frame":
        rows = exp.start_frame_items()
        for row in rows:
            row["media"] = [_media_row(row.pop("media_path"), "START_FRAME_KEYFRAME")]
    elif kind == "action_role":
        rows = exp.action_role_items()
        for row in rows:
            row["media"] = [_media_row(row.pop("media_path"), "START_FRAME_KEYFRAME")]
    elif kind == "video_q2":
        # Q2 VIDEO_ASSEMBLY: the reviewer must see the ORIGINAL-RESOLUTION asset,
        # because shot_media_admission_gate.py:628-637 requires at least one
        # evidence row with original_resolution_review true.  The request
        # therefore carries the 720x1280 mp4 itself, every original-resolution
        # frame video_q2_builder.py extracted from it (run `prepare` first), and
        # the 2-fps contact sheet as a navigation aid.
        rows = exp.video_unit_items()
        for row in rows:
            unit_id = row["unit_id"]
            media = media_override.get(unit_id) if media_override else None
            if media:
                row["media"] = media
                continue
            clip = p.video_media / f"{unit_id}.mp4"
            frame_dir = p.q2_dir / unit_id / "frames"
            frames = sorted(frame_dir.glob("*.png")) if frame_dir.is_dir() else []
            sheet = p.postgen_dir / unit_id / "contact_sheet_2fps.png"
            row["media"] = [_media_row(clip, "UNIT_VIDEO")]
            row["media"] += [_media_row(item, "ORIGINAL_RESOLUTION_FRAME") for item in frames]
            row["media"].append(_media_row(sheet, "CONTACT_SHEET_2FPS"))
    elif kind == "script_review":
        # SCRIPT-STAGE read (line owner 2026-11-01): one item, the anonymised
        # synopsis.  Anonymisation lives in script_review.py so this module keeps
        # knowing nothing about narratives; only the binding is here.
        import script_review as _script_review
        synopsis_path, anon, narrative_path = _script_review.synopsis_for(
            episode, kwargs.get("narrative"))
        rows = [{
            "item_id": "SYNOPSIS",
            "media": [_media_row(synopsis_path, "ANONYMISED_SYNOPSIS")],
            "scene_labels": anon["scene_labels"],
            "anonymisation": {
                "narrative_path": narrative_path,
                "narrative_sha256": sha256_file(Path(narrative_path)),
                "synopsis_path": str(synopsis_path),
                "synopsis_sha256": sha256_file(synopsis_path),
                "dropped_preamble_lines": anon["dropped_preamble_lines"],
                "what_was_replaced": ["episode number", "version", "chapter number",
                                      "season position", "thread label", "location/time ids"],
            },
        }]
        for row in rows:
            row["closed_vocabulary"] = {}
    else:  # post_gen_plot
        rows = exp.unit_plot_items()
        for row in rows:
            unit_id = row["unit_id"]
            media = media_override.get(unit_id) if media_override else None
            if media:
                row["media"] = media
            else:
                clip = p.video_media / f"{unit_id}.mp4"
                sheet = p.postgen_dir / unit_id / "contact_sheet_2fps.png"
                row["media"] = [_media_row(clip, "UNIT_VIDEO"),
                                _media_row(sheet, "CONTACT_SHEET_2FPS")]

    if items_filter:
        wanted = set(items_filter)
        rows = [row for row in rows if row["item_id"] in wanted or row.get("unit_id") in wanted]
        if not rows:
            raise SystemExit(f"--items matched nothing for kind={kind}: {sorted(wanted)}")

    for row in rows:
        if prop_component_clarifications is not None:
            semantics = engine_module("keyframe_review_semantics")
            proof = semantics.project_prop_components(
                semantics.bound_file(prop_component_clarifications), episode=episode,
                shot_id=row["item_id"], contract_ref=semantics.bound_file(exp.p.contract),
                image_ref={k: row["media"][0][k] for k in ("path", "sha256")})
            if proof:
                row["expectations"]["prop_component_clarification"] = proof
        row["closed_vocabulary"] = {
            key: vocabulary[key] for key in OBSERVED_FIELDS[kind].values() if key in vocabulary}
        if kind == "keyframe":
            prop_key = OBSERVED_FIELDS[kind]["observed_visible_props"]
            row["closed_vocabulary"][prop_key] = sorted(set(
                row["closed_vocabulary"].get(prop_key) or []) | set(
                (row.get("expectations") or {}).get("allowed_visible_props") or []))
            proof = (row.get("expectations") or {}).get("prop_component_clarification")
            if proof:
                row["closed_vocabulary"][prop_key] = sorted(set(row["closed_vocabulary"][prop_key]) |
                    {proof["declaration"]["parent_prop"]["prop"]})
        if kind in {"keyframe", "video_q2"}:
            row["closed_vocabulary"]["forbidden_terms"] = vocabulary["forbidden_terms"]

    # Reference media (line owner 2026-11-01 item 4): the exact identity /
    # wardrobe / space / prop images this task's paid request will carry, each
    # labelled with role + version + source sha.  Only for the media kinds whose
    # item IS a generated asset; an identity review's plates are its subject.
    reference_media = None
    if kind in REFERENCE_AWARE_KINDS and rows:
        sha_cache: dict[str, str | None] = {}
        for row in rows:
            if kind == "keyframe":
                declared = manifest_references_for(
                    keyframe_refs, row["item_id"], row.get("shot_id"), row.get("unit_id"))
                if declared is None:
                    # A continuity-derived start frame is the previous unit's real tail, so it is
                    # NOT a task in the keyframe manifest and has no reference list there.  Reading
                    # only that manifest left the six derived-frame reviews of E14 with
                    # reference_media NOT_DECLARED, and the reviewer could not answer the identity
                    # question at all (UNCERTAIN -> reject) even though the plate exists on disk.
                    declared = derived_start_frame_references(row, episode=episode)
            else:
                declared = manifest_references_for(
                    video_refs, row.get("unit_id"), row.get("item_id"), row.get("shot_id"))
            reference_rows = review_reference_rows(declared, sha_cache=sha_cache)
            row["reference_media"] = reference_section(reference_rows)
        every = [item for row in rows for item in (row.get("reference_media") or {}).get("references") or []]
        reference_media = {
            "per_item": True,
            "status": reference_status(every),
            "identity_rule": identity_claim_rule(every),
            "roles": list(REVIEW_REFERENCE_ROLES),
            "source": {"keyframe_manifest": str(getattr(p, "keyframe_manifest", "") or "") or None,
                       "keyframe_manifest_sha256": sha256_file(getattr(p, "keyframe_manifest", None))
                       if getattr(p, "keyframe_manifest", None) else None,
                       "grouped_seedance_manifest": str(getattr(p, "grouped_seedance", "") or "") or None,
                       "grouped_seedance_manifest_sha256": sha256_file(getattr(p, "grouped_seedance", None))
                       if getattr(p, "grouped_seedance", None) else None},
            "missing_count": sum(1 for row in every if row["status"] != "PRESENT"),
        }
    if prop_component_clarifications is not None:
        questionnaire = {**questionnaire, "props_exactly_as_declared": {
            **questionnaire["props_exactly_as_declared"],
            "question": questionnaire["props_exactly_as_declared"]["question"] +
            " A bound prop_component_clarification allows ONLY its named attachments, not the parent "
            "body or contents. Keep the parent in observed_visible_props when its attachment is seen; "
            "also record observed.prop_component_observations: parent_prop, visible_components, "
            "parent_body_visible (boolean), contents_visible (boolean), and actual observation. "
            "A visible parent body, contents, other component, or uncertainty cannot use this exception."}}

    request_id = f"{episode}-{kind}-{run_id()}"
    if not out:
        # two requests of one kind built in the same second must not overwrite each other (lab E11)
        base, n = request_id, 2
        while (REVIEWS_ROOT / episode / f"{request_id}_request.json").exists():
            request_id, n = f"{base}-{n}", n + 1
    out = Path(out) if out else REVIEWS_ROOT / episode / f"{request_id}_request.json"
    visual_qa_profile = selected_profile() if kind == 'keyframe' else 'STRICT'
    payload = {
        "schema": SCHEMA_REQUEST,
        "request_id": request_id,
        "kind": kind,
        "episode": episode,
        "created_at": now(),
        "created_by": TOOL_ID,
        "visual_post_qa_profile": visual_qa_profile,
        "visual_post_qa_policy": policy_snapshot(visual_qa_profile),
        **({"render_style": _render_style.ANIME} if style == _render_style.ANIME else {}),
        "reviewer_contract": _script_reviewer_contract() if kind == "script_review" else {
            "reviewer": REVIEWER_ID,
            "review_method": REVIEW_METHOD,
            "who_reviews": "The named reviewer actually opens every media path "
                           "listed below and answers the questionnaire from what it sees.",
            "rules": [
                "Look at the media.  Every answer must be grounded in the pixels, not in the "
                "expectations block — the expectations are what SHOULD be there.",
                f"Answer every question of every item with one of its enumerated values.",
                f"Write a free-text observation of at least {MIN_OBSERVATION_CHARS} characters per "
                "item, describing what you actually saw, including what was right.",
                "List every defect you found with a code, a severity (P0/P1/P2) and a "
                f"description of at least {MIN_OBSERVATION_CHARS} characters.",
                "UNCERTAIN is not a pass: use it when the media does not let you decide, and the "
                "item will be rejected for human arbitration or a reroll.",
                "Fill the observed_* lists from the closed_vocabulary.  If you see something that "
                f"is not in the vocabulary, write '{UNDECLARED_PREFIX}<what you saw>'.",
                "Never copy an expectation into an observed_* list without seeing it.",
            ],
        },
        "questionnaire": {
            key: {"question": row["question"], "enum": row["enum"], "maps_to": row["maps_to"]}
            for key, row in questionnaire.items()},
        "observed_fields": OBSERVED_FIELDS[kind],
        "identity_measurement_decision": ({
            "decision_ref": "SUPERVISOR_ORDERS seq=4 / D-13 operator call 2026-09-09",
            "decided_by": "line owner (Roger), recorded by Claude Code as operator",
            "decision_text": "For STILL keyframes (S5 Q1) identity is measured as a "
                             "single-still cosine between the keyframe face crop and the "
                             "LOCKED identity plate embedding, sample_frames_per_source_min "
                             "= 1, InsightFace thresholds unchanged; no corpus scoping. "
                             "Video units (S6 Q2) keep the engine's 3-frame minimum.",
            "affects": "the CHARACTER-IDENTITY-ADMISSION objective_verification block only; "
                       "it does not change what the reviewer is asked",
        } if kind == "keyframe" else None),
        "answer_rules": {
            "pass_answers": sorted(PASS_ANSWERS),
            "fail_answers": sorted(FAIL_ANSWERS),
            "uncertain_answers": sorted(UNCERTAIN_ANSWERS),
            "defect_severities": list(SEVERITIES),
            "min_observation_chars": MIN_OBSERVATION_CHARS,
            "item_verdict_rule": "PASS iff no FAIL answer, no UNCERTAIN answer and no P0/P1 "
                                 "defect.  Otherwise REJECT.",
            **({"identity_claim_requires_reference": reference_media["identity_rule"],
                "identity_claim_reference_status": reference_media["status"]}
               if reference_media else {}),
        },
        "item_count": len(rows),
        "items": rows,
        **({"reference_media": reference_media} if reference_media else {}),
        "answers_schema": SCHEMA_ANSWERS,
        "next_commands": {
            "template": f"{TOOL_ID} example-answers --request <this file>",
            "submit": f"{TOOL_ID} submit --request <this file> --answers <answers.json>",
        },
    }
    write_json(out, payload)
    payload["_written_to"] = str(out)
    return payload


# --------------------------------------------------------------------------- #
# example answers (all null — cannot be mistaken for a review)
# --------------------------------------------------------------------------- #
def example_answers(request: dict[str, Any]) -> dict[str, Any]:
    kind = request["kind"]
    return {
        "schema": SCHEMA_ANSWERS,
        TEMPLATE_MARKER: True,
        "_refusal": "This is an EMPTY TEMPLATE, not a review.  Every value is null.  "
                    "vlm_review_protocol.py submit rejects this file until a reviewer has "
                    "actually looked at every media path and replaced every null.",
        "request_path": None,
        "request_sha256": None,
        "reviewer": None,
        "reviewed_at": None,
        "items": [
            {
                "item_id": row["item_id"],
                "media_reviewed": [media["path"] for media in row.get("media") or []],
                "answers": {key: None for key in request["questionnaire"]},
                "observed": {field: None for field in OBSERVED_FIELDS[kind]},
                "observation": None,
                "defects": None,
            }
            for row in request["items"]
        ],
    }


# --------------------------------------------------------------------------- #
# submit — validation
# --------------------------------------------------------------------------- #
#: Which answer each reference role is the only evidence for.  A PASS on one of
#: these while that role's reference is MISSING is a claim the request cannot
#: support, so it is refused (item 4).  Questions not listed here are unaffected.
REFERENCE_CLAIM_QUESTIONS: dict[str, dict[str, tuple[str, ...]]] = {
    "keyframe": {
        # render_style=anime adds the character-consistency question: an identity claim, so it needs the plates too
        "IDENTITY": ("each_visible_character_identity_recognisable", "anime_character_design_matches_card"),
        "WARDROBE": ("wardrobe_matches_bible",),
        "SPACE": ("space_anchors_match",),
        "PROP": ("props_exactly_as_declared",),
    },
    "video_q2": {
        # render_style=anime adds the character-consistency question: an identity claim, so it needs the plates too
        "IDENTITY": ("each_visible_character_identity_recognisable", "anime_character_design_matches_card"),
        "WARDROBE": ("wardrobe_matches_bible",),
        "SPACE": ("space_anchors_match",),
        "PROP": ("props_present_and_end_state_as_declared",),
    },
    "start_frame": {
        "IDENTITY": ("all_required_characters_visible",),
        "SPACE": ("space_match",),
        "PROP": ("all_required_props_visible",),
    },
    "action_role": {
        "PROP": ("prop_ownership_as_expected",),
    },
}


def review_media_policy() -> dict[str, Any]:
    """The review-side switches, read from the ONE binding policy config.

    ``tools/provider_request_digest.py`` owns that file; this asks it rather than
    carrying a second copy of the defaults.  If it cannot be imported (an
    out-of-repo installation), the strict defaults apply — the same values the
    config ships with, so a missing module cannot loosen a rule.
    """
    try:
        digest = engine_module("provider_request_digest")
        return dict(digest.review_media_policy())
    except Exception:  # noqa: BLE001 — a missing tool must not weaken the rule
        return {"identity_claim_requires_reference": True}


def reference_claim_failures(kind: str, request_item: dict[str, Any],
                             answers: dict[str, Any]) -> list[str]:
    """Failures for a claim about a reference the reviewer was never shown.

    Silent on every request that carries no ``reference_media`` block, so a
    request written before this rule existed is judged exactly as before.
    """
    media = request_item.get("reference_media")
    if not isinstance(media, dict) or not media.get("per_item"):
        return []
    policy = review_media_policy()
    if not policy["identity_claim_requires_reference"]:
        return []
    questions = REFERENCE_CLAIM_QUESTIONS.get(kind) or {}
    missing: dict[str, list[str]] = {}
    for row in media.get("references") or []:
        if row.get("status") != "PRESENT":
            missing.setdefault(str(row.get("role")), []).append(
                f"references[{row.get('index')}]")
    out: list[str] = []
    for role, keys in missing.items():
        for key in questions.get(role, ()):
            value = str(answers.get(key) or "")
            if value in PASS_ANSWERS:
                out.append(f"reference_claim_without_reference:{key}:{role}_MISSING"
                           f"({','.join(keys)})")
    return out


def validate_answers(request: dict[str, Any], request_sha: str,
                     answers: dict[str, Any]) -> tuple[list[str], list[dict[str, Any]]]:
    """Return (failures, per-item verdict rows).  Empty failures == valid."""
    failures: list[str] = []
    kind = request["kind"]
    questions = request["questionnaire"]
    observed_fields = OBSERVED_FIELDS[kind]
    if kind == "identity" and any(
            "existing_reference_intake" in media or "declared_view" in media
            for item in request["items"] for media in item.get("media") or []):
        try:
            validate_existing_identity_media(request["items"], QaPaths(request["episode"]))
        except (ValueError, OSError) as exc:
            failures.append(str(exc))

    visual_qa_profile, policy_error = resolve_profile(request)
    if policy_error:
        failures.append(f"visual_post_qa_policy_invalid:{policy_error}")
        visual_qa_profile = 'STRICT'

    if answers.get("schema") != SCHEMA_ANSWERS:
        failures.append(f"answers_schema_invalid:{answers.get('schema')}")
    if answers.get(TEMPLATE_MARKER):
        failures.append("answers_are_the_untouched_template_no_review_happened")
    if str(answers.get("reviewer") or "") != REVIEWER_ID:
        failures.append(f"reviewer_not_{REVIEWER_ID}:{answers.get('reviewer')}")
    if not str(answers.get("reviewed_at") or "").strip():
        failures.append("reviewed_at_missing")
    declared_sha = str(answers.get("request_sha256") or "")
    if declared_sha != request_sha:
        failures.append(f"request_sha256_mismatch:declared={declared_sha or 'MISSING'}")

    rows = answers.get("items")
    if not isinstance(rows, list) or not rows:
        failures.append("answer_items_missing")
        return failures, []

    expected_ids = [row["item_id"] for row in request["items"]]
    seen: list[str] = []
    verdicts: list[dict[str, Any]] = []
    by_id = {row["item_id"]: row for row in request["items"]}

    for index, row in enumerate(rows, 1):
        item_id = str(row.get("item_id") or "")
        prefix = f"item_{index}:{item_id or 'UNKNOWN'}"
        if item_id not in by_id:
            failures.append(f"{prefix}:unknown_item_id")
            continue
        if item_id in seen:
            failures.append(f"{prefix}:duplicate_item")
            continue
        seen.append(item_id)
        item_failures: list[str] = []

        given = row.get("answers")
        if not isinstance(given, dict):
            item_failures.append("answers_not_object")
            given = {}
        for key, spec in questions.items():
            if key not in given:
                item_failures.append(f"answer_missing:{key}")
                continue
            value = given[key]
            if value is None:
                item_failures.append(f"answer_null:{key}")
            elif str(value) not in spec["enum"]:
                item_failures.append(f"answer_not_enumerated:{key}={value!r}")
        for key in set(given) - set(questions):
            item_failures.append(f"answer_unknown_question:{key}")

        observation = str(row.get("observation") or "").strip()
        if len(observation) < MIN_OBSERVATION_CHARS:
            item_failures.append(
                f"observation_too_short:{len(observation)}<{MIN_OBSERVATION_CHARS}")

        obs = row.get("observed")
        if not isinstance(obs, dict):
            item_failures.append("observed_not_object")
            obs = {}
        vocabulary = by_id[item_id].get("closed_vocabulary") or {}
        for field, vocab_key in observed_fields.items():
            if field not in obs or obs[field] is None:
                item_failures.append(f"observed_missing:{field}")
                continue
            values = obs[field]
            if not isinstance(values, list):
                item_failures.append(f"observed_not_list:{field}")
                continue
            allowed = vocabulary.get(vocab_key)
            if vocab_key == "free" or allowed is None:
                continue
            for value in values:
                text = str(value)
                if text not in allowed and not text.startswith(UNDECLARED_PREFIX):
                    item_failures.append(f"observed_outside_closed_vocabulary:{field}:{text}")

        if kind == "keyframe":
            semantics = engine_module("keyframe_review_semantics")
            expected = by_id[item_id].get("expectations") or {}
            if given.get("props_exactly_as_declared") == "PASS":
                item_failures.extend(semantics.prop_observation_failures(
                    expected, obs, request_item=by_id[item_id]))
            back_question = semantics.BACK_QUESTION
            if expected.get("authored_back_view_review"):
                if back_question not in questions:
                    item_failures.append("BACK_REVIEW_QUESTION_REQUIRED")
                if given.get(back_question) == "NOT_APPLICABLE":
                    item_failures.append("BACK_REVIEW_CONTINUITY_REQUIRED")
                if given.get(back_question) == "PASS":
                    try:
                        media = [m for m in by_id[item_id].get("media") or []
                                 if m.get("role") == "KEYFRAME"]
                        semantics.validate_back_review(by_id[item_id], row,
                                                       media[0].get("sha256") if media else "")
                    except (ValueError, OSError, KeyError, TypeError) as exc:
                        item_failures.append(str(exc))
            elif back_question in questions and given.get(back_question) != "NOT_APPLICABLE":
                item_failures.append("BACK_REVIEW_NOT_AUTHORED")

        defects = row.get("defects")
        if defects is None or not isinstance(defects, list):
            item_failures.append("defects_missing_use_empty_list_when_none")
            defects = []
        for d_index, defect in enumerate(defects, 1):
            if not isinstance(defect, dict):
                item_failures.append(f"defect_{d_index}_not_object")
                continue
            if not str(defect.get("code") or "").strip():
                item_failures.append(f"defect_{d_index}_code_missing")
            if str(defect.get("severity") or "") not in SEVERITIES:
                item_failures.append(
                    f"defect_{d_index}_severity_invalid:{defect.get('severity')}")
            if len(str(defect.get("description") or "").strip()) < MIN_OBSERVATION_CHARS:
                item_failures.append(f"defect_{d_index}_description_too_short")

        # descriptive yes/no questions: "NO" is an observation, not a failure (e.g. a frame
        # with a character is correctly NOT an empty establishing frame)
        descriptive = {"empty_establishing_frame", "interaction_state"}
        failed_answers = sorted(key for key, value in given.items() if key not in descriptive
                                if str(value) in FAIL_ANSWERS)
        uncertain = sorted(key for key, value in given.items()
                           if str(value) in UNCERTAIN_ANSWERS)
        blocking_defects = [d for d in defects if isinstance(d, dict)
                            and str(d.get("severity")) in {"P0", "P1"}]
        p2_defects = [d for d in defects if isinstance(d, dict)
                      and str(d.get("severity")) == "P2"]
        if (failed_answers or uncertain) and not defects:
            item_failures.append("fail_or_uncertain_answer_without_a_defect_entry")

        advisory = advisory_questions({'answers': given, 'defects': defects}, visual_qa_profile)
        # A claim about a reference the reviewer was NOT shown cannot be earned
        # from the generated asset alone (item 4).  Enforced only when this item
        # carries the reference block, so a request written before it existed is
        # unaffected; the per-role status is what the request itself stated.
        item_failures.extend(reference_claim_failures(kind, by_id[item_id], given))
        verdict = "PASS"
        if set(failed_answers) - advisory or uncertain or blocking_defects:
            verdict = "REJECT"
        elif p2_defects:
            verdict = "PASS_WITH_P2"

        failures.extend(f"{prefix}:{value}" for value in item_failures)
        verdicts.append({
            "item_id": item_id,
            "verdict": verdict,
            "answers": given,
            "observed": obs,
            "observation": observation,
            "defects": defects,
            "failed_answers": failed_answers,
            "advisory_questions": sorted(advisory),
            "uncertain_answers": uncertain,
            "blocking_defects": blocking_defects,
            "p2_defects": p2_defects,
            "validation_failures": item_failures,
            **({"back_view_continuity_evidence": row["back_view_continuity_evidence"]}
               if "back_view_continuity_evidence" in row else {}),
        })

    for item_id in expected_ids:
        if item_id not in seen:
            failures.append(f"item_not_answered:{item_id}")
    return failures, verdicts


def review_output_path(request_path: Path, suffix: str, out: Path | None = None,
                       protected: tuple[Path, ...] = ()) -> Path:
    """Arbitrary request names must never cause an audit input to be overwritten."""
    request_path = Path(request_path)
    stem = request_path.stem.removesuffix("_request")
    target = Path(out) if out is not None else request_path.with_name(stem + suffix + ".json")
    for source in (request_path, *protected):
        source = Path(source)
        if (target.resolve() == source.resolve()
                or (target.exists() and source.exists() and target.samefile(source))):
            raise ValueError("REVIEW_OUTPUT_WOULD_OVERWRITE_INPUT")
    return target


def submit(request_path: Path, answers_path: Path, *, out: Path | None = None,
           materialise: bool = True) -> tuple[int, dict[str, Any]]:
    request = read_json(request_path)
    if not isinstance(request, dict) or request.get("schema") != SCHEMA_REQUEST:
        raise SystemExit(f"not a {SCHEMA_REQUEST}: {request_path}")
    request_sha = sha256_file(request_path)
    answers = read_json(answers_path)
    if not isinstance(answers, dict):
        raise SystemExit(f"unreadable answers: {answers_path}")

    if request.get("kind") == "script_review":
        # a script review is validated by the script rules (no PASS/REJECT), but
        # everything else — the sha binding, the identity, the record — is here.
        import script_review as _script_review
        failures, verdicts = _script_review.validate(request, request_sha, answers)
    else:
        failures, verdicts = validate_answers(request, request_sha, answers)
    episode, kind = request["episode"], request["kind"]
    out = review_output_path(request_path, "_submitted", out, (answers_path,))
    record = {
        "schema": SCHEMA_SUBMITTED,
        "request_id": request["request_id"],
        "kind": kind,
        "episode": episode,
        "reviewer": answers.get("reviewer"),
        "review_method": REVIEW_METHOD,
        "reviewed_at": answers.get("reviewed_at"),
        "submitted_at": now(),
        "submitted_by": TOOL_ID,
        "request_path": str(request_path),
        "request_sha256": request_sha,
        "answers_path": str(answers_path),
        "answers_sha256": sha256_file(answers_path),
        "questionnaire": request["questionnaire"],
        **({"render_style": request["render_style"]} if request.get("render_style") else {}),
        "visual_post_qa_profile": request.get('visual_post_qa_profile', 'STRICT'),
        "visual_post_qa_policy": request.get('visual_post_qa_policy'),
        "validation": {
            "status": "PASS" if not failures else "FAIL",
            "failure_count": len(failures),
            "failures": failures,
        },
        "items": verdicts,
        "verdict_counts": {},
        "materialisation": None,
    }
    if failures:
        record["verdict_counts"] = {"VALIDATION_FAILED": len(verdicts)}
        write_json(out, record)
        record["_written_to"] = str(out)
        return 2, record

    counts: dict[str, int] = {}
    for row in verdicts:
        counts[row["verdict"]] = counts.get(row["verdict"], 0) + 1
    record["verdict_counts"] = counts
    # bind the request items alongside the verdicts so a materialiser never has
    # to re-read the request (and can never drift from what was reviewed)
    by_id = {row["item_id"]: row for row in request["items"]}
    for row in record["items"]:
        row["request_item"] = by_id[row["item_id"]]
    write_json(out, record)

    exit_code = 0 if not counts.get("REJECT") else 5
    def persist_materialisation():
        if kind in {"keyframe", "start_frame"}:
            # Q1/SFE evidence already binds the submitted bytes. Appending its own
            # result here would immediately invalidate that review SHA.
            sidecar = out.with_name(out.stem + "_materialisation.json")
            write_json(sidecar, {"schema": f"nalu.{kind}_materialisation_receipt.v1",
                "submitted_path": str(out), "submitted_sha256": sha256_file(out),
                "materialisation": record["materialisation"], "recorded_at": now()})
        else:
            write_json(out, record)
    if materialise:
        try:
            record["materialisation"] = materialise_kind(kind, episode, record, out)
        except Exception as exc:  # noqa: BLE001 — report, never half-write a verdict
            record["materialisation"] = {
                "status": "MATERIALISATION_ERROR",
                "error": f"{type(exc).__name__}: {exc}",
            }
            persist_materialisation()
            record["_written_to"] = str(out)
            return 3, record
        persist_materialisation()
    record["_written_to"] = str(out)
    return exit_code, record


def keyframe_review_context(submitted: dict[str, Any], item: dict[str, Any],
                            submitted_path: Path) -> dict[str, Any]:
    """Resolve one item's ORIGINAL review policy, never a merged batch's policy.

    Merged rows are exact copies of SHA-bound source receipts. Legacy STRICT
    receipts without external request files remain readable; WEAK requires the
    actual request binding, so aggregation cannot manufacture a weaker policy.
    """
    source, source_path = submitted, Path(submitted_path)
    sources = submitted.get("_item_review_sources")
    if sources is not None:
        ref = sources.get(str(item.get("item_id"))) if isinstance(sources, dict) else None
        if not isinstance(ref, dict) or not ref.get("review_path"):
            raise ValueError("Q1_ITEM_REVIEW_SOURCE_MISSING")
        source_path = Path(ref["review_path"])
        if not source_path.is_file() or sha256_file(source_path) != ref.get("review_sha256"):
            raise ValueError("Q1_ITEM_REVIEW_SOURCE_SHA_MISMATCH")
        source = read_json(source_path, {}) or {}
        if (source.get("_item_review_sources") is not None or source.get("kind") != "keyframe"
                or source.get("episode") != submitted.get("episode")
                or (source.get("validation") or {}).get("status") != "PASS"):
            raise ValueError("Q1_ITEM_REVIEW_SOURCE_INVALID")
        matches = [r for r in source.get("items") or [] if r.get("item_id") == item.get("item_id")]
        if len(matches) != 1 or matches[0] != item:
            raise ValueError("Q1_ITEM_REVIEW_CONTENT_MISMATCH")
    profile, error = resolve_profile(source)
    if error or profile not in {"STRICT", "WEAK"}:
        raise ValueError(f"Q1_ITEM_REVIEW_POLICY_INVALID:{error or profile}")
    request_path, request_sha = source.get("request_path"), source.get("request_sha256")
    if request_path or request_sha:
        if not request_path or not Path(request_path).is_file() or sha256_file(request_path) != request_sha:
            raise ValueError("Q1_ITEM_REQUEST_SHA_MISMATCH")
        request = read_json(request_path, {}) or {}
        matches = [r for r in request.get("items") or [] if r.get("item_id") == item.get("item_id")]
        request_profile, request_error = resolve_profile(request)
        if (len(matches) != 1 or matches[0] != item.get("request_item")
                or request_profile != profile or request_error
                or request.get("visual_post_qa_policy") != source.get("visual_post_qa_policy")
                or request.get("episode") not in (None, source.get("episode"))
                or request.get("kind") not in (None, "keyframe")
                or request.get("questionnaire") != source.get("questionnaire")):
            raise ValueError("Q1_ITEM_REQUEST_CONTENT_OR_POLICY_MISMATCH")
    elif profile != "STRICT":
        raise ValueError("Q1_WEAK_REVIEW_REQUEST_BINDING_REQUIRED")
    if profile == "WEAK" and not source.get("visual_post_qa_policy"):
        raise ValueError("Q1_WEAK_REVIEW_POLICY_SNAPSHOT_REQUIRED")
    answers_path = source.get("answers_path")
    if answers_path and (not Path(answers_path).is_file()
                         or sha256_file(answers_path) != source.get("answers_sha256")):
        raise ValueError("Q1_ITEM_ANSWERS_SHA_MISMATCH")
    media = [r for r in (item.get("request_item") or {}).get("media") or []
             if r.get("role") == "KEYFRAME"]
    if (len(media) != 1 or not media[0].get("path") or not media[0].get("sha256")
            or not Path(media[0]["path"]).is_file()
            or sha256_file(media[0]["path"]) != media[0]["sha256"]):
        raise ValueError("Q1_ITEM_CURRENT_MEDIA_SHA_MISMATCH")
    return {"submitted": source, "review_path": str(source_path),
            "review_sha256": sha256_file(source_path), "profile": profile,
            "policy": source.get("visual_post_qa_policy"),
            "questionnaire": source.get("questionnaire") or {},
            "reviewed_at": source.get("reviewed_at"),
            "request_path": request_path, "request_sha256": request_sha}


def materialise_kind(kind: str, episode: str, submitted: dict[str, Any],
                     submitted_path: Path) -> dict[str, Any]:
    """Dispatch to the per-kind ENGINE-FORMAT evidence materialiser."""
    if kind == "identity":
        import identity_qa_lock
        return identity_qa_lock.materialise(episode, submitted, submitted_path)
    if kind == "keyframe":
        import keyframe_q1_builder
        return keyframe_q1_builder.materialise(episode, submitted, submitted_path)
    if kind == "start_frame":
        import start_frame_evidence_writer
        return start_frame_evidence_writer.materialise(episode, submitted, submitted_path)
    if kind == "action_role":
        import action_role_evidence_writer
        return action_role_evidence_writer.materialise(episode, submitted, submitted_path)
    if kind == "post_gen_plot":
        import post_generation_qa_runner
        return post_generation_qa_runner.materialise_plot(episode, submitted, submitted_path)
    if kind == "video_q2":
        import video_q2_builder
        return video_q2_builder.materialise(episode, submitted, submitted_path)
    if kind == "script_review":
        import script_review
        return script_review.materialise(episode, submitted, submitted_path)
    raise ValueError(f"unknown kind {kind}")


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)

    req = sub.add_parser("request", help="write a review request file")
    req.add_argument("--kind", required=True, choices=list(KINDS))
    req.add_argument("--episode", required=True)
    req.add_argument("--items", help='JSON list of item ids to restrict the request to, '
                                     'e.g. \'["E01-S01-01"]\'')
    req.add_argument("--media", help="JSON {unit_id: [media rows]} override (post_gen_plot)")
    req.add_argument("--identity-intake", type=Path,
                     help="existing scoped identity views JSON; additive review inputs, not approval")
    req.add_argument("--out", type=Path)
    req.add_argument("--prop-component-clarifications", type=Path,
                     help="SHA-bound review-only component visibility clarification; keyframes only")

    tpl = sub.add_parser("example-answers", help="emit an all-null answers template")
    tpl.add_argument("--request", required=True, type=Path)
    tpl.add_argument("--out", type=Path)

    sbm = sub.add_parser("submit", help="validate answers and materialise the evidence")
    sbm.add_argument("--request", required=True, type=Path)
    sbm.add_argument("--answers", required=True, type=Path)
    sbm.add_argument("--out", type=Path)
    sbm.add_argument("--no-materialise", action="store_true")

    qst = sub.add_parser("questionnaire", help="print the closed questionnaire for a kind")
    qst.add_argument("--kind", required=True, choices=list(KINDS))

    args = parser.parse_args()

    if args.command == "questionnaire":
        print(json.dumps({"kind": args.kind,
                          "questionnaire": QUESTIONNAIRES[args.kind],
                          "observed_fields": OBSERVED_FIELDS[args.kind]},
                         ensure_ascii=False, indent=2))
        return 0

    if args.command == "request":
        items = json.loads(args.items) if args.items else None
        media = json.loads(args.media) if args.media else None
        payload = build_request(args.kind, args.episode, items_filter=items,
                                media_override=media, identity_intake=args.identity_intake,
                                prop_component_clarifications=args.prop_component_clarifications, out=args.out)
        missing = [media_row["path"] for row in payload["items"]
                   for media_row in row.get("media") or [] if not media_row["exists"]]
        print(json.dumps({
            "status": "REVIEW_REQUIRED",
            "request": payload["_written_to"],
            "request_sha256": sha256_file(payload["_written_to"]),
            "kind": args.kind, "episode": args.episode,
            "items": payload["item_count"],
            "media_missing": len(missing),
            "media_missing_examples": missing[:3],
        }, ensure_ascii=False))
        return 0

    if args.command == "example-answers":
        request = read_json(args.request)
        if not isinstance(request, dict) or request.get("schema") != SCHEMA_REQUEST:
            raise SystemExit(f"not a {SCHEMA_REQUEST}: {args.request}")
        out = review_output_path(args.request, "_answers_TEMPLATE", args.out)
        write_json(out, example_answers(request))
        print(json.dumps({"status": "TEMPLATE_ONLY_NOT_A_REVIEW", "out": str(out),
                          "items": len(request["items"]),
                          "questions_per_item": len(request["questionnaire"])},
                         ensure_ascii=False))
        return 0

    code, record = submit(args.request, args.answers, out=args.out,
                          materialise=not args.no_materialise)
    print(json.dumps({
        "status": record["validation"]["status"],
        "exit": code,
        "verdicts": record["verdict_counts"],
        "validation_failures": record["validation"]["failures"][:8],
        "submitted": record["_written_to"],
        "materialisation": (record.get("materialisation") or {}).get("status"),
    }, ensure_ascii=False))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
